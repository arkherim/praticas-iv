import tempfile
import unittest
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from src.ml.forecast import (
    forecast_next_three,
    prepare_dataset,
    train_and_serialize,
)


class PrepareDatasetTests(unittest.TestCase):
    def test_selects_official_sc_and_fills_missing_months_from_previous_value(self):
        frame = pd.DataFrame(
            [
                {"ano": 2024, "mes": 1, "estado": "SC", "preco_medio": 2.0, "previsao": 0},
                {"ano": 2024, "mes": 2, "estado": "sc", "preco_medio": 2.2, "previsao": 0},
                {"ano": 2024, "mes": 4, "estado": "sc", "preco_medio": 2.5, "previsao": 0},
                {"ano": 2024, "mes": 5, "estado": "sc", "preco_medio": 9.0, "previsao": 1},
                {"ano": 2024, "mes": 1, "estado": "brasil", "preco_medio": 1.5, "previsao": 0},
            ]
        )

        treated, report = prepare_dataset(frame)

        self.assertEqual(treated["preco_medio"].tolist(), [2.0, 2.2, 2.2, 2.5])
        self.assertEqual(treated["imputado"].tolist(), [False, False, True, False])
        self.assertEqual(treated["previsao"].unique().tolist(), [0])
        self.assertEqual(report["meses_imputados"], ["2024-03"])

    def test_rejects_duplicate_official_months(self):
        frame = pd.DataFrame(
            [
                {"ano": 2024, "mes": 1, "estado": "sc", "preco_medio": 2.0},
                {"ano": 2024, "mes": 1, "estado": "sc", "preco_medio": 2.1},
            ]
        )

        with self.assertRaisesRegex(ValueError, "mais de um registro"):
            prepare_dataset(frame)


class ForecastTrainingTests(unittest.TestCase):
    def test_serializes_model_and_forecasts_three_months(self):
        dates = pd.date_range("2018-01-01", periods=96, freq="MS")
        frame = pd.DataFrame(
            {
                "ano": dates.year,
                "mes": dates.month,
                "estado": "sc",
                "preco_medio": [
                    2.5 + index * 0.01 + 0.2 * np.sin(2 * np.pi * date.month / 12)
                    for index, date in enumerate(dates)
                ],
                "previsao": 0,
            }
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            artifact_path = root / "models" / "preco_cepea_sc.joblib"
            processed_dir = root / "processed"
            artifact, forecasts = train_and_serialize(
                frame,
                artifact_path,
                processed_dir,
            )

            restored = joblib.load(artifact_path)
            treated, _ = prepare_dataset(frame)
            series = pd.Series(
                treated["preco_medio"].to_numpy(dtype=float),
                index=pd.to_datetime(
                    {"year": treated["ano"], "month": treated["mes"], "day": 1}
                ),
            )
            restored_forecasts = forecast_next_three(series, restored)

            self.assertEqual(len(forecasts), 3)
            self.assertEqual(forecasts["previsao"].tolist(), [1, 1, 1])
            self.assertEqual(forecasts["estado"].unique().tolist(), ["sc"])
            self.assertEqual(forecasts["mes"].tolist(), [1, 2, 3])
            self.assertTrue((forecasts["preco_medio"] >= 0).all())
            self.assertEqual(
                forecasts["preco_medio"].tolist(),
                restored_forecasts["preco_medio"].tolist(),
            )
            self.assertEqual(artifact["avaliacao"]["folds"], 5)
            self.assertTrue((processed_dir / "preco_cepea_sc_tratado.csv").is_file())
            self.assertTrue((processed_dir / "preco_cepea_sc_eda.json").is_file())


if __name__ == "__main__":
    unittest.main()
