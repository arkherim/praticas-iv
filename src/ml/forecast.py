from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


STATE = "sc"
HORIZON = 3
LAG_COUNT = 12
CV_SPLITS = 5
CANDIDATES = ("ridge", "random_forest")


def prepare_dataset(frame: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    required = {"ano", "mes", "estado", "preco_medio"}
    missing_columns = required - set(frame.columns)
    if missing_columns:
        raise ValueError(f"Colunas ausentes nos dados CEPEA: {sorted(missing_columns)}")

    data = frame.copy()
    data["estado"] = data["estado"].astype(str).str.strip().str.lower()
    data = data.loc[data["estado"] == STATE].copy()
    if "previsao" in data.columns:
        flags = pd.to_numeric(data["previsao"], errors="coerce")
        data = data.loc[flags == 0].copy()
    if data.empty:
        raise ValueError("Não há registros oficiais do CEPEA para Santa Catarina.")

    data["ano"] = pd.to_numeric(data["ano"], errors="coerce")
    data["mes"] = pd.to_numeric(data["mes"], errors="coerce")
    data["preco_medio"] = pd.to_numeric(data["preco_medio"], errors="coerce")
    if data[["ano", "mes", "preco_medio"]].isna().any().any():
        raise ValueError("Os dados oficiais contêm ano, mês ou preço inválido.")
    if not np.isfinite(data["preco_medio"].to_numpy(dtype=float)).all():
        raise ValueError("Os dados oficiais contêm preços não finitos.")
    if (data["preco_medio"] < 0).any():
        raise ValueError("Os dados oficiais contêm preços negativos.")

    data["ano"] = data["ano"].astype(int)
    data["mes"] = data["mes"].astype(int)
    if not data["mes"].between(1, 12).all():
        raise ValueError("Os dados oficiais contêm mês fora do intervalo de 1 a 12.")
    data["periodo"] = pd.to_datetime(
        {"year": data["ano"], "month": data["mes"], "day": 1},
        errors="coerce",
    )
    if data["periodo"].isna().any():
        raise ValueError("Os dados oficiais contêm uma data inválida.")
    if data["periodo"].duplicated().any():
        raise ValueError("Há mais de um registro oficial de Santa Catarina no mesmo mês.")

    data = data.sort_values("periodo").set_index("periodo")
    calendar = pd.date_range(data.index.min(), data.index.max(), freq="MS")
    missing_periods = calendar.difference(data.index)
    monthly = data["preco_medio"].reindex(calendar).ffill()
    if monthly.isna().any():
        raise ValueError("Não foi possível preencher lacunas no início da série.")

    treated = pd.DataFrame(
        {
            "ano": calendar.year,
            "mes": calendar.month,
            "estado": STATE,
            "preco_medio": monthly.to_numpy(dtype=float),
            "imputado": calendar.isin(missing_periods),
            "previsao": 0,
        }
    )
    report = {
        "estado": STATE,
        "registros_oficiais": int(len(data)),
        "meses_imputados": [period.strftime("%Y-%m") for period in missing_periods],
        "inicio": calendar.min().strftime("%Y-%m"),
        "fim": calendar.max().strftime("%Y-%m"),
        "preco_minimo": float(monthly.min()),
        "preco_maximo": float(monthly.max()),
        "preco_medio": float(monthly.mean()),
        "desvio_padrao": float(monthly.std(ddof=1)) if len(monthly) > 1 else 0.0,
        "sazonalidade_mensal": {
            str(month): float(value)
            for month, value in monthly.groupby(calendar.month).mean().items()
        },
    }
    return treated, report


def _features(series: pd.Series, origin: int, horizon: int) -> list[float]:
    target_month = (series.index[origin] + pd.DateOffset(months=horizon)).month
    values = [
        float(series.iloc[origin - lag + 1])
        for lag in range(1, LAG_COUNT + 1)
    ]
    values.extend(
        [
            float(np.sin(2 * np.pi * target_month / 12)),
            float(np.cos(2 * np.pi * target_month / 12)),
            float(origin + horizon),
        ]
    )
    return values


def _supervised_data(
    series: pd.Series,
    horizon: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    origins = np.arange(LAG_COUNT - 1, len(series) - HORIZON)
    features = np.asarray(
        [_features(series, int(origin), horizon) for origin in origins],
        dtype=float,
    )
    targets = np.asarray(
        [series.iloc[int(origin) + horizon] for origin in origins],
        dtype=float,
    )
    return features, targets, origins


def _new_model(name: str):
    if name == "ridge":
        return make_pipeline(StandardScaler(), Ridge(alpha=1.0))
    if name == "random_forest":
        return RandomForestRegressor(
            n_estimators=100,
            min_samples_leaf=2,
            random_state=42,
            n_jobs=1,
        )
    raise ValueError(f"Modelo desconhecido: {name}")


def _metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    errors = actual - predicted
    return {
        "mae": float(np.mean(np.abs(errors))),
        "rmse": float(np.sqrt(np.mean(errors**2))),
    }


def evaluate_models(series: pd.Series) -> dict[str, Any]:
    if len(series) < 48:
        raise ValueError("São necessários pelo menos 48 meses oficiais para treinar.")

    scores: dict[str, dict[str, dict[str, float]]] = {
        name: {} for name in (*CANDIDATES, "seasonal_naive")
    }
    selected: dict[int, str] = {}

    for horizon in range(1, HORIZON + 1):
        features, targets, origins = _supervised_data(series, horizon)
        splitter = TimeSeriesSplit(n_splits=CV_SPLITS, gap=HORIZON - 1)
        fold_results: dict[str, list[dict[str, float]]] = {
            name: [] for name in (*CANDIDATES, "seasonal_naive")
        }

        for train_indices, test_indices in splitter.split(features):
            for name in CANDIDATES:
                model = _new_model(name)
                model.fit(features[train_indices], targets[train_indices])
                predicted = model.predict(features[test_indices])
                fold_results[name].append(
                    _metrics(targets[test_indices], predicted)
                )

            seasonal_predictions = np.asarray(
                [
                    series.iloc[int(origins[index]) + horizon - 12]
                    for index in test_indices
                ],
                dtype=float,
            )
            fold_results["seasonal_naive"].append(
                _metrics(targets[test_indices], seasonal_predictions)
            )

        for name, results in fold_results.items():
            scores[name][f"{horizon}_meses"] = {
                metric: float(np.mean([result[metric] for result in results]))
                for metric in ("mae", "rmse")
            }
        selected[horizon] = min(
            CANDIDATES,
            key=lambda name: scores[name][f"{horizon}_meses"]["rmse"],
        )

    return {
        "folds": CV_SPLITS,
        "metricas": scores,
        "modelos_selecionados": {
            str(horizon): name for horizon, name in selected.items()
        },
    }


def train_and_serialize(
    frame: pd.DataFrame,
    artifact_path: Path,
    processed_dir: Path,
) -> tuple[dict[str, Any], pd.DataFrame]:
    treated, report = prepare_dataset(frame)
    processed_dir.mkdir(parents=True, exist_ok=True)
    treated.to_csv(processed_dir / "preco_cepea_sc_tratado.csv", index=False)
    series = pd.Series(
        treated["preco_medio"].to_numpy(dtype=float),
        index=pd.to_datetime(
            {"year": treated["ano"], "month": treated["mes"], "day": 1}
        ),
        name="preco_medio",
    )

    evaluation = evaluate_models(series)
    artifact = {
        "estado": STATE,
        "horizonte_meses": HORIZON,
        "lags": LAG_COUNT,
        "inicio_treinamento": series.index.min().strftime("%Y-%m"),
        "fim_treinamento": series.index.max().strftime("%Y-%m"),
        "eda": report,
        "avaliacao": evaluation,
        "modelos": {},
    }
    for horizon_text, name in evaluation["modelos_selecionados"].items():
        horizon = int(horizon_text)
        features, targets, _ = _supervised_data(series, horizon)
        model = _new_model(name)
        model.fit(features, targets)
        artifact["modelos"][horizon_text] = model

    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, artifact_path)
    (processed_dir / "preco_cepea_sc_eda.json").write_text(
        json.dumps(
            {
                "dados": report,
                "avaliacao": evaluation,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    forecasts = forecast_next_three(series, artifact)
    return artifact, forecasts


def forecast_next_three(series: pd.Series, artifact: dict[str, Any]) -> pd.DataFrame:
    if artifact.get("estado") != STATE or int(artifact.get("horizonte_meses", 0)) != HORIZON:
        raise ValueError("O artefato não é compatível com a previsão de Santa Catarina.")
    rows = []
    origin = len(series) - 1
    for horizon in range(1, HORIZON + 1):
        model = artifact["modelos"].get(str(horizon))
        if model is None:
            raise ValueError(f"O artefato não contém o modelo do horizonte {horizon}.")
        features = np.asarray([_features(series, origin, horizon)], dtype=float)
        predicted = max(0.0, float(model.predict(features)[0]))
        period = series.index[-1] + pd.DateOffset(months=horizon)
        rows.append(
            {
                "ano": int(period.year),
                "mes": int(period.month),
                "estado": STATE,
                "preco_medio": predicted,
                "previsao": 1,
            }
        )
    return pd.DataFrame(rows)


def save_forecasts(engine: Engine, forecasts: pd.DataFrame) -> int:
    if forecasts.empty:
        return 0
    statement = text("""
        INSERT INTO preco_cepea_mensal
            (ano, mes, estado, preco_medio, previsao, atualizado_em)
        VALUES
            (:ano, :mes, :estado, :preco_medio, 1, NOW())
        ON CONFLICT (ano, mes, estado)
        DO UPDATE SET
            preco_medio = EXCLUDED.preco_medio,
            previsao = 1,
            atualizado_em = NOW()
        WHERE preco_cepea_mensal.previsao = 1
    """)
    written = 0
    with engine.begin() as connection:
        for row in forecasts.to_dict(orient="records"):
            result = connection.execute(statement, row)
            written += max(result.rowcount, 0)
    return written
