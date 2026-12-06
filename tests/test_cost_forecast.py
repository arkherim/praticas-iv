import tempfile
import unittest
from pathlib import Path

import joblib
import pandas as pd

from src.ml.cost_forecast import (
    COST_COLUMNS,
    forecast_costs,
    prepare_cost_panel,
    train_cost_model,
)


def cost_frame() -> pd.DataFrame:
    dates = pd.date_range("2020-01-01", periods=84, freq="MS")
    rows = []
    for property_number in range(2):
        property_id = f"00000000-0000-0000-0000-{property_number + 1:012d}"
        for index, date in enumerate(dates):
            rows.append(
                {
                    "id_propriedade": property_id,
                    "ano": date.year,
                    "mes": date.month,
                    "custo_racao": 200 + property_number * 20 + index,
                    "custo_veterinario": None if index == 0 else 30 + index % 5,
                    "custo_outros_insumos": 15 + property_number,
                    "custo_energia": 25 + index % 3,
                    "custo_mao_de_obra": 80 + property_number * 5,
                    "previsao": 0,
                }
            )
    return pd.DataFrame(rows)


class PrepareCostPanelTests(unittest.TestCase):
    def test_treats_null_as_zero_and_excludes_predictions(self):
        frame = cost_frame()
        frame.loc[len(frame)] = {
            "id_propriedade": frame.iloc[0]["id_propriedade"],
            "ano": 2027,
            "mes": 1,
            **{column: 50000 for column in COST_COLUMNS},
            "previsao": 1,
        }

        panel, report = prepare_cost_panel(frame)

        first = panel.loc[
            (panel["id_propriedade"] == frame.iloc[0]["id_propriedade"])
            & (panel["ano"] == 2020)
            & (panel["mes"] == 1)
        ].iloc[0]
        self.assertEqual(len(panel), 168)
        self.assertEqual(first["custo_veterinario"], 0)
        self.assertEqual(
            first["custo_total"],
            sum(float(first[column]) for column in COST_COLUMNS),
        )
        self.assertEqual(panel["previsao"].unique().tolist(), [0])
        self.assertEqual(report["nulos_tratados_como_zero"]["custo_veterinario"], 2)
        self.assertNotIn(50000, panel["custo_total"].tolist())


class CostForecastTests(unittest.TestCase):
    def test_serializes_model_and_forecasts_three_months_per_property(self):
        frame = cost_frame()
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            artifact_path = root / "models" / "custo_total_global.joblib"
            processed_dir = root / "processed"

            artifact, forecasts = train_cost_model(
                frame,
                artifact_path,
                processed_dir,
            )
            restored = joblib.load(artifact_path)
            panel, _ = prepare_cost_panel(frame)
            restored_forecasts = forecast_costs(panel, restored)

            self.assertEqual(len(forecasts), 6)
            self.assertEqual(
                forecasts.groupby("id_propriedade").size().tolist(),
                [3, 3],
            )
            self.assertEqual(
                forecasts.groupby("id_propriedade")["mes"].apply(list).tolist(),
                [[1, 2, 3], [1, 2, 3]],
            )
            self.assertEqual(forecasts["previsao"].unique().tolist(), [1])
            self.assertTrue((forecasts["custo_total"] >= 0).all())
            self.assertTrue(forecasts[list(COST_COLUMNS)].isna().all().all())
            self.assertEqual(
                forecasts["custo_total"].tolist(),
                restored_forecasts["custo_total"].tolist(),
            )
            self.assertEqual(artifact["avaliacao"]["folds"], 3)
            self.assertTrue((processed_dir / "custos_tratados.csv").is_file())
            self.assertTrue((processed_dir / "custos_eda.json").is_file())
            csv_text = (processed_dir / "custos_tratados.csv").read_text(
                encoding="utf-8"
            )
            self.assertNotIn(frame.iloc[0]["id_propriedade"], csv_text)


if __name__ == "__main__":
    unittest.main()
