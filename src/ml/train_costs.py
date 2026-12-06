from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import text

from src.database import apply_schema, dispose_engine, get_engine
from src.ml.cost_forecast import save_cost_forecasts, train_cost_model


ROOT_DIR = Path(__file__).resolve().parents[2]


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
                    SELECT
                        id_propriedade,
                        ano,
                        mes,
                        custo_racao,
                        custo_veterinario,
                        custo_outros_insumos,
                        custo_energia,
                        custo_mao_de_obra,
                        previsao
                    FROM custo
                    WHERE previsao = 0
                    ORDER BY id_propriedade, ano, mes
                """),
                connection,
            )
        artifact, forecasts = train_cost_model(
            data,
            ROOT_DIR / "models" / "custo_total_global.joblib",
            ROOT_DIR / "data" / "processed",
        )
        written = save_cost_forecasts(engine, forecasts)
        print(
            json.dumps(
                {
                    "arquivo_modelo": "models/custo_total_global.joblib",
                    "previsoes_geradas": len(forecasts),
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
