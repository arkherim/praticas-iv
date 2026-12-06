from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import text

from src.database import apply_schema, dispose_engine, get_engine
from src.ml.forecast import save_forecasts, train_and_serialize


ROOT_DIR = Path(__file__).resolve().parents[3]


def main() -> int:
    load_dotenv(ROOT_DIR / ".env")
    engine = get_engine()
    try:
        apply_schema(
            engine,
            ROOT_DIR / "migrations" / "001_create_lactovision_schema.sql",
        )
        with engine.connect() as connection:
            data = pd.read_sql_query(
                text("""
                    SELECT ano, mes, estado, preco_medio, previsao
                    FROM preco_cepea_mensal
                    WHERE estado = 'sc' AND previsao = 0
                    ORDER BY ano, mes
                """),
                connection,
            )

        artifact, forecasts = train_and_serialize(
            data,
            ROOT_DIR / "models" / "preco_cepea_sc.joblib",
            ROOT_DIR / "data" / "processed",
        )
        written = save_forecasts(engine, forecasts)
        print(
            json.dumps(
                {
                    "arquivo_modelo": "models/preco_cepea_sc.joblib",
                    "previsoes_geradas": forecasts.to_dict(orient="records"),
                    "previsoes_gravadas": written,
                    "modelos_selecionados": artifact["avaliacao"][
                        "modelos_selecionados"
                    ],
                    "metricas": artifact["avaliacao"]["metricas"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    finally:
        dispose_engine()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
