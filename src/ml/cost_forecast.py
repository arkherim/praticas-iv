from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID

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


HORIZON = 3
LAGS = tuple(range(1, 13))
CV_TEST_MONTHS = 3
CV_GAP_MONTHS = HORIZON - 1
MAX_CV_SPLITS = 3
COST_COLUMNS = (
    "custo_racao",
    "custo_veterinario",
    "custo_outros_insumos",
    "custo_energia",
    "custo_mao_de_obra",
)
CANDIDATES = ("ridge", "random_forest", "persistence", "seasonal_naive")
FEATURE_COLUMNS = (
    *(f"lag_{lag}" for lag in LAGS),
    *COST_COLUMNS,
    "mes_sin",
    "mes_cos",
    "mes_ordinal",
)


def _property_alias(property_id: str) -> str:
    return hashlib.sha256(property_id.encode("utf-8")).hexdigest()[:16]


def prepare_cost_panel(
    frame: pd.DataFrame,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    required = {"ano", "mes", "id_propriedade", *COST_COLUMNS}
    missing_columns = required - set(frame.columns)
    if missing_columns:
        raise ValueError(f"Colunas ausentes em custo: {sorted(missing_columns)}")

    data = frame.copy()
    data["id_propriedade"] = data["id_propriedade"].astype(str).str.strip()
    if data["id_propriedade"].isin(["", "None", "nan", "<NA>"]).any():
        raise ValueError("Há registros de custo sem id_propriedade.")
    if "previsao" in data.columns:
        flags = pd.to_numeric(data["previsao"], errors="coerce")
        data = data.loc[flags == 0].copy()
    if data.empty:
        raise ValueError("Não há registros oficiais de custos para treinamento.")
    null_counts = {
        column: int(data[column].isna().sum())
        for column in COST_COLUMNS
    }

    for column in ("ano", "mes"):
        data[column] = pd.to_numeric(data[column], errors="coerce")
    if data[["ano", "mes"]].isna().any().any():
        raise ValueError("Os dados oficiais contêm ano ou mês inválido.")

    for column in COST_COLUMNS:
        original = data[column]
        numeric = pd.to_numeric(original, errors="coerce")
        if (original.notna() & numeric.isna()).any():
            raise ValueError(f"A coluna {column} contém valores inválidos.")
        if not np.isfinite(numeric.fillna(0).to_numpy(dtype=float)).all():
            raise ValueError(f"A coluna {column} contém valores não finitos.")
        if (numeric.dropna() < 0).any():
            raise ValueError(f"A coluna {column} contém valores negativos.")
        data[column] = numeric.fillna(0).astype(float)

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
    if data.duplicated(["id_propriedade", "periodo"]).any():
        raise ValueError("Há mais de um registro oficial de custo por propriedade e mês.")

    data["custo_total"] = data[list(COST_COLUMNS)].sum(axis=1).round(2)
    data = data.sort_values(["id_propriedade", "periodo"]).reset_index(drop=True)

    property_reports = []
    total_missing_months = 0
    for property_id, group in data.groupby("id_propriedade", sort=True):
        periods = pd.date_range(group["periodo"].min(), group["periodo"].max(), freq="MS")
        missing_months = periods.difference(pd.DatetimeIndex(group["periodo"]))
        total_missing_months += len(missing_months)
        property_reports.append(
            {
                "propriedade": _property_alias(property_id),
                "registros_oficiais": int(len(group)),
                "inicio": group["periodo"].min().strftime("%Y-%m"),
                "fim": group["periodo"].max().strftime("%Y-%m"),
                "meses_ausentes": [period.strftime("%Y-%m") for period in missing_months],
            }
        )

    report = {
        "propriedades": int(data["id_propriedade"].nunique()),
        "registros_oficiais": int(len(data)),
        "inicio": data["periodo"].min().strftime("%Y-%m"),
        "fim": data["periodo"].max().strftime("%Y-%m"),
        "meses_ausentes_total": int(total_missing_months),
        "nulos_tratados_como_zero": null_counts,
        "custo_total_minimo": float(data["custo_total"].min()),
        "custo_total_maximo": float(data["custo_total"].max()),
        "custo_total_medio": float(data["custo_total"].mean()),
        "por_propriedade": property_reports,
    }
    return data, report


def _features_for_origin(
    history: dict[pd.Timestamp, dict[str, Any]],
    origin: pd.Timestamp,
    horizon: int,
) -> dict[str, float]:
    features = {}
    for lag in LAGS:
        period = origin - pd.DateOffset(months=lag)
        if period not in history:
            raise ValueError(
                f"Histórico mensal ausente para gerar lag {lag} em {origin:%Y-%m}."
            )
        features[f"lag_{lag}"] = float(history[period]["custo_total"])

    target_period = origin + pd.DateOffset(months=horizon)
    features.update(
        {
            column: float(history[origin][column])
            for column in COST_COLUMNS
        }
    )
    features["mes_sin"] = float(np.sin(2 * np.pi * target_period.month / 12))
    features["mes_cos"] = float(np.cos(2 * np.pi * target_period.month / 12))
    features["mes_ordinal"] = float(target_period.year * 12 + target_period.month)
    return features


def _build_samples(panel: pd.DataFrame) -> dict[int, pd.DataFrame]:
    samples = {horizon: [] for horizon in range(1, HORIZON + 1)}
    for property_id, group in panel.groupby("id_propriedade", sort=False):
        history = {
            row.periodo: {
                "custo_total": float(row.custo_total),
                **{column: float(getattr(row, column)) for column in COST_COLUMNS},
            }
            for row in group.itertuples(index=False)
        }
        for origin in history:
            if any(origin - pd.DateOffset(months=lag) not in history for lag in LAGS):
                continue
            for horizon in range(1, HORIZON + 1):
                target_period = origin + pd.DateOffset(months=horizon)
                if target_period not in history:
                    continue
                features = _features_for_origin(history, origin, horizon)
                seasonal_lag = features[f"lag_{12 - horizon}"]
                samples[horizon].append(
                    {
                        "id_propriedade": property_id,
                        "origem": origin,
                        "alvo": history[target_period]["custo_total"],
                        "seasonal_naive": seasonal_lag,
                        **features,
                    }
                )
    return {
        horizon: pd.DataFrame(rows)
        for horizon, rows in samples.items()
    }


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
    scale = np.abs(actual) + np.abs(predicted)
    smape = np.divide(
        2 * np.abs(errors),
        scale,
        out=np.zeros_like(errors, dtype=float),
        where=scale > 0,
    )
    return {
        "mae": float(np.mean(np.abs(errors))),
        "rmse": float(np.sqrt(np.mean(errors**2))),
        "wape": float(
            np.sum(np.abs(errors)) / np.sum(np.abs(actual))
            if np.sum(np.abs(actual)) > 0
            else 0.0
        ),
        "smape": float(np.mean(smape)),
    }


def evaluate_cost_models(panel: pd.DataFrame) -> dict[str, Any]:
    samples_by_horizon = _build_samples(panel)
    scores: dict[str, dict[str, dict[str, float]]] = {
        name: {} for name in CANDIDATES
    }
    property_scores: dict[str, dict[str, dict[str, dict[str, float]]]] = {
        name: {} for name in CANDIDATES
    }
    selected = {}
    split_counts = {}

    for horizon, samples in samples_by_horizon.items():
        if samples.empty:
            raise ValueError(
                f"Histórico insuficiente para criar amostras do horizonte {horizon}."
            )
        origin_months = np.asarray(sorted(samples["origem"].unique()))
        available_splits = (len(origin_months) - CV_GAP_MONTHS - 6) // CV_TEST_MONTHS
        n_splits = min(MAX_CV_SPLITS, available_splits)
        if n_splits < 2:
            raise ValueError(
                "Histórico insuficiente para validação temporal cruzada; "
                "são necessárias ao menos 14 origens mensais com lags completos."
            )
        split_counts[str(horizon)] = n_splits
        splitter = TimeSeriesSplit(
            n_splits=n_splits,
            test_size=CV_TEST_MONTHS,
            gap=CV_GAP_MONTHS,
        )
        fold_results = {name: [] for name in CANDIDATES}
        property_fold_results: dict[str, dict[str, list[dict[str, float]]]] = {
            name: {} for name in CANDIDATES
        }
        features = samples.loc[:, FEATURE_COLUMNS].to_numpy(dtype=float)
        targets = samples["alvo"].to_numpy(dtype=float)
        dates = samples["origem"].to_numpy()

        for train_indices, test_indices in splitter.split(origin_months):
            train_months = origin_months[train_indices]
            test_months = origin_months[test_indices]
            train_mask = np.isin(dates, train_months)
            test_mask = np.isin(dates, test_months)
            if train_mask.sum() < 3 or not test_mask.any():
                raise ValueError(
                    f"Dados insuficientes no fold temporal do horizonte {horizon}."
                )
            test_rows = samples.loc[
                test_mask,
                ["id_propriedade", "alvo", "lag_1", "seasonal_naive"],
            ]

            def record_result(name: str, predictions: np.ndarray) -> None:
                fold_results[name].append(
                    _metrics(targets[test_mask], predictions)
                )
                evaluated = test_rows.copy()
                evaluated["prediction"] = predictions
                for property_id, property_rows in evaluated.groupby(
                    "id_propriedade", sort=True
                ):
                    alias = _property_alias(property_id)
                    property_fold_results[name].setdefault(alias, []).append(
                        _metrics(
                            property_rows["alvo"].to_numpy(dtype=float),
                            property_rows["prediction"].to_numpy(dtype=float),
                        )
                    )

            for name in ("ridge", "random_forest"):
                model = _new_model(name)
                model.fit(features[train_mask], targets[train_mask])
                record_result(name, model.predict(features[test_mask]))
            record_result(
                "persistence",
                test_rows["lag_1"].to_numpy(dtype=float),
            )
            record_result(
                "seasonal_naive",
                test_rows["seasonal_naive"].to_numpy(dtype=float),
            )

        horizon_metrics = {}
        for name, results in fold_results.items():
            per_property = {
                alias: {
                    metric: float(
                        np.mean([result[metric] for result in property_results])
                    )
                    for metric in ("mae", "rmse", "wape", "smape")
                }
                for alias, property_results in property_fold_results[name].items()
            }
            macro_rmse = float(
                np.mean([result["rmse"] for result in per_property.values()])
            )
            horizon_metrics[name] = {
                metric: float(np.mean([result[metric] for result in results]))
                for metric in ("mae", "rmse", "wape", "smape")
            }
            horizon_metrics[name]["rmse_medio_por_propriedade"] = macro_rmse
            property_scores[name][f"{horizon}_meses"] = per_property
        for name in CANDIDATES:
            scores[name][f"{horizon}_meses"] = horizon_metrics[name]
        selected[str(horizon)] = min(
            CANDIDATES,
            key=lambda name: horizon_metrics[name]["rmse_medio_por_propriedade"],
        )

    return {
        "folds": min(split_counts.values()),
        "folds_por_horizonte": split_counts,
        "metricas": scores,
        "metricas_por_propriedade": property_scores,
        "modelos_selecionados": selected,
    }


def train_cost_model(
    frame: pd.DataFrame,
    artifact_path: Path,
    processed_dir: Path,
) -> tuple[dict[str, Any], pd.DataFrame]:
    panel, eda = prepare_cost_panel(frame)
    processed_dir.mkdir(parents=True, exist_ok=True)
    treated = panel[
        ["id_propriedade", "ano", "mes", *COST_COLUMNS, "custo_total"]
    ].copy()
    treated["propriedade"] = treated["id_propriedade"].map(_property_alias)
    treated = treated.drop(columns=["id_propriedade"])
    treated["previsao"] = 0
    treated.to_csv(processed_dir / "custos_tratados.csv", index=False)

    evaluation = evaluate_cost_models(panel)
    artifact: dict[str, Any] = {
        "horizonte_meses": HORIZON,
        "lags": list(LAGS),
        "features": list(FEATURE_COLUMNS),
        "inicio_treinamento": panel["periodo"].min().strftime("%Y-%m"),
        "fim_treinamento": panel["periodo"].max().strftime("%Y-%m"),
        "eda": eda,
        "avaliacao": evaluation,
        "modelos": {},
    }
    samples_by_horizon = _build_samples(panel)
    for horizon_text, name in evaluation["modelos_selecionados"].items():
        if name in ("persistence", "seasonal_naive"):
            artifact["modelos"][horizon_text] = None
            continue
        samples = samples_by_horizon[int(horizon_text)]
        model = _new_model(name)
        model.fit(
            samples.loc[:, FEATURE_COLUMNS].to_numpy(dtype=float),
            samples["alvo"].to_numpy(dtype=float),
        )
        artifact["modelos"][horizon_text] = model

    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, artifact_path)
    (processed_dir / "custos_eda.json").write_text(
        json.dumps(
            {"dados": eda, "avaliacao": evaluation},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return artifact, forecast_costs(panel, artifact)


def forecast_costs(
    panel: pd.DataFrame,
    artifact: dict[str, Any],
) -> pd.DataFrame:
    if int(artifact.get("horizonte_meses", 0)) != HORIZON:
        raise ValueError("O artefato não é compatível com previsões de três meses.")
    if tuple(artifact.get("features", ())) != FEATURE_COLUMNS:
        raise ValueError("O artefato não contém os atributos esperados.")
    models = artifact.get("modelos")
    selected = artifact.get("avaliacao", {}).get("modelos_selecionados")
    if not isinstance(models, dict) or not isinstance(selected, dict):
        raise ValueError("O artefato não contém modelos por horizonte.")

    rows = []
    for property_id, group in panel.groupby("id_propriedade", sort=True):
        history = {
            row.periodo: {
                "custo_total": float(row.custo_total),
                **{column: float(getattr(row, column)) for column in COST_COLUMNS},
            }
            for row in group.itertuples(index=False)
        }
        origin = max(history)
        for lag in LAGS:
            if origin - pd.DateOffset(months=lag) not in history:
                raise ValueError(
                    "Não é possível prever custos para a propriedade "
                    f"{_property_alias(property_id)}: falta histórico oficial "
                    f"contínuo de {lag} meses antes de {origin:%Y-%m}."
                )
        for horizon in range(1, HORIZON + 1):
            horizon_text = str(horizon)
            if horizon_text not in models or horizon_text not in selected:
                raise ValueError(
                    f"O artefato não contém o modelo do horizonte {horizon}."
                )
            features = _features_for_origin(history, origin, horizon)
            model_name = selected[horizon_text]
            model = models[horizon_text]
            if model_name == "persistence":
                prediction = history[origin]["custo_total"]
            elif model_name == "seasonal_naive":
                seasonal_period = origin + pd.DateOffset(months=horizon - 12)
                if seasonal_period not in history:
                    raise ValueError(
                        f"Falta histórico sazonal para o horizonte {horizon}."
                    )
                prediction = history[seasonal_period]["custo_total"]
            elif model is not None:
                prediction = float(
                    model.predict(
                        np.asarray(
                            [[features[column] for column in FEATURE_COLUMNS]],
                            dtype=float,
                        )
                    )[0]
                )
            else:
                raise ValueError(
                    f"O modelo selecionado para o horizonte {horizon} está ausente."
                )

            target_period = origin + pd.DateOffset(months=horizon)
            rows.append(
                {
                    "id_propriedade": property_id,
                    "ano": int(target_period.year),
                    "mes": int(target_period.month),
                    **{column: None for column in COST_COLUMNS},
                    "custo_total": round(max(0.0, prediction), 2),
                    "previsao": 1,
                }
            )
    return pd.DataFrame(rows)


def save_cost_forecasts(engine: Engine, forecasts: pd.DataFrame) -> int:
    if forecasts.empty:
        return 0
    statement = text("""
        INSERT INTO custo (
            id_propriedade, ano, mes, custo_racao, custo_veterinario,
            custo_outros_insumos, custo_energia, custo_mao_de_obra,
            custo_total, previsao
        )
        VALUES (
            :id_propriedade, :ano, :mes, :custo_racao, :custo_veterinario,
            :custo_outros_insumos, :custo_energia, :custo_mao_de_obra,
            :custo_total, 1
        )
        ON CONFLICT (id_propriedade, ano, mes)
        DO UPDATE SET
            custo_racao = EXCLUDED.custo_racao,
            custo_veterinario = EXCLUDED.custo_veterinario,
            custo_outros_insumos = EXCLUDED.custo_outros_insumos,
            custo_energia = EXCLUDED.custo_energia,
            custo_mao_de_obra = EXCLUDED.custo_mao_de_obra,
            custo_total = EXCLUDED.custo_total,
            previsao = 1
        WHERE custo.previsao = 1
    """)
    written = 0
    with engine.begin() as connection:
        for row in forecasts.to_dict(orient="records"):
            record = {
                **row,
                "id_propriedade": UUID(str(row["id_propriedade"])),
            }
            result = connection.execute(statement, record)
            written += max(result.rowcount, 0)
    return written
