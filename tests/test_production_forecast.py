import tempfile
import unittest
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from src.ml.production_forecast import (
    FEATURE_COLUMNS,
    forecast_next_three,
    prepare_panel,
    train_and_serialize,
)


def production_frame() -> pd.DataFrame:
    dates = pd.date_range("2024-01-01", periods=36, freq="MS")
    rows = []
    for property_number in range(2):
        property_id = f"00000000-0000-0000-0000-{property_number + 1:012d}"
        for index, date in enumerate(dates):
            cows = 10 + index // 12 + property_number
            volume = (
                100
                + property_number * 50
                + index * 2
                + 5 * np.sin(2 * np.pi * date.month / 12)
            )
            rows.append(
                {
                    "id_propriedade": property_id,
                    "ano": date.year,
                    "mes": date.month,
                    "volume_litros": volume,
                    "n_vacas_lactacao": cows,
                    "previsao": 0,
                }
            )
    return pd.DataFrame(rows)


class ProductionPanelTests(unittest.TestCase):
    def test_prepares_official_data_and_excludes_predictions(self):
        frame = production_frame()
        frame.loc[len(frame)] = {
            "id_propriedade": frame.iloc[0]["id_propriedade"],
            "ano": 2027,
            "mes": 1,
            "volume_litros": 9999,
            "n_vacas_lactacao": 99,
            "previsao": 1,
        }

        panel, report = prepare_panel(frame)

        self.assertEqual(len(panel), 72)
        self.assertEqual(report["propriedades"], 2)
        self.assertEqual(panel["previsao"].unique().tolist(), [0])
        self.assertNotIn(9999, panel["volume_litros"].tolist())


class ProductionForecastTests(unittest.TestCase):
    def test_serializes_global_model_and_forecasts_three_months_per_property(self):
        frame = production_frame()
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            artifact_path = root / "models" / "volume_litros_global.joblib"
            processed_dir = root / "processed"

            artifact, forecasts = train_and_serialize(
                frame,
                artifact_path,
                processed_dir,
            )
            restored = joblib.load(artifact_path)
            panel, _ = prepare_panel(frame)
            restored_forecasts = forecast_next_three(panel, restored)

            self.assertEqual(len(forecasts), 6)
            self.assertEqual(forecasts.groupby("id_propriedade").size().tolist(), [3, 3])
            self.assertEqual(
                forecasts.groupby("id_propriedade")["mes"].apply(list).tolist(),
                [[1, 2, 3], [1, 2, 3]],
            )
            self.assertEqual(
                forecasts.groupby("id_propriedade")["n_vacas_lactacao"].nunique().tolist(),
                [1, 1],
            )
            expected_cows = (
                panel.sort_values("periodo")
                .groupby("id_propriedade")["n_vacas_lactacao"]
                .last()
                .tolist()
            )
            self.assertEqual(
                forecasts.groupby("id_propriedade")["n_vacas_lactacao"]
                .first()
                .tolist(),
                expected_cows,
            )
            self.assertEqual(forecasts["previsao"].unique().tolist(), [1])
            self.assertTrue((forecasts["volume_litros"] >= 0).all())
            self.assertEqual(
                artifact["avaliacao"]["folds"],
                restored["avaliacao"]["folds"],
            )
            self.assertTrue(
                (processed_dir / "producao_tratada.csv").is_file()
            )
            self.assertTrue((processed_dir / "producao_eda.json").is_file())
            csv_text = (processed_dir / "producao_tratada.csv").read_text(
                encoding="utf-8"
            )
            self.assertNotIn(frame.iloc[0]["id_propriedade"], csv_text)
            self.assertEqual(len(restored_forecasts), len(forecasts))

    def test_requires_contiguous_official_lags_for_each_property(self):
        frame = production_frame()
        missing_month = frame.index[
            (frame["id_propriedade"] == frame.iloc[0]["id_propriedade"])
            & (frame["ano"] == 2026)
            & (frame["mes"] == 6)
        ]
        panel, _ = prepare_panel(frame.drop(index=missing_month))
        artifact = {
            "horizonte_meses": 3,
            "features": list(FEATURE_COLUMNS),
            "modelos": {"1": None, "2": None, "3": None},
        }

        with self.assertRaisesRegex(ValueError, "falta histórico oficial"):
            forecast_next_three(panel, artifact)


if __name__ == "__main__":
    unittest.main()
