import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pandas as pd
from sqlalchemy.engine import Engine

from .extract import (
    read_cepea_file,
    read_cepea_data,
    read_costs_input,
    read_produtor_input,
    read_property_state,
)
from .load import load_cepea_data, load_cost_data, load_monthly_data
from .transform import (
    build_monthly_dataset,
    transform_cepea,
    transform_costs,
    transform_lactovision,
)

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[int, str], None]


@dataclass(frozen=True, slots=True)
class ETLResult:
    production_rows_read: int = 0
    cost_rows_read: int = 0
    cepea_rows_read: int = 0
    production_rows_written: int = 0
    price_rows_written: int = 0
    cost_rows_written: int = 0
    cepea_rows_inserted: int = 0

    @property
    def total_rows_read(self) -> int:
        return (
            self.production_rows_read
            + self.cost_rows_read
            + self.cepea_rows_read
        )

    @property
    def total_database_rows_written(self) -> int:
        return (
            self.production_rows_written
            + self.price_rows_written
            + self.cost_rows_written
            + self.cepea_rows_inserted
        )


def _report_progress(
    callback: ProgressCallback | None,
    progress: int,
    message: str,
) -> None:
    if callback:
        callback(progress, message)


def _find_cepea_files(data_dir: Path) -> list[Path]:
    return sorted(
        path for path in data_dir.iterdir()
        if path.is_file()
        and path.suffix.lower() in {".csv", ".xls"}
        and path.name.upper().startswith("CEPEA_")
    )


def _wait_until_file_is_stable(path: Path, interval_seconds: float = 1.0) -> bool:
    try:
        previous = path.stat()
        while True:
            time.sleep(interval_seconds)
            current = path.stat()
            if current.st_size > 0 and (
                current.st_size == previous.st_size
                and current.st_mtime_ns == previous.st_mtime_ns
            ):
                return True
            previous = current
    except FileNotFoundError:
        return False


def _read_cepea_files(paths: list[Path]) -> tuple[int, pd.DataFrame]:
    raw_frames = [read_cepea_file(path) for path in paths]
    raw_rows = sum(len(frame) for frame in raw_frames)
    frames = [transform_cepea(frame) for frame in raw_frames]
    if not frames:
        return 0, pd.DataFrame(columns=["ano", "mes", "estado", "preco_medio"])
    cepea = pd.concat(frames, ignore_index=True)
    if cepea.duplicated(["ano", "mes", "estado"]).any():
        raise ValueError("Os arquivos Cepea recebidos contêm mês/estado repetido.")
    return raw_rows, cepea


def _delete_processed_files(paths: list[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def run_etl(
    data_dir: Path,
    engine: Engine,
    expected_property_id: str | None = None,
    progress_callback: ProgressCallback | None = None,
) -> ETLResult:
    logger.info("========== INÍCIO DO ETL ==========")
    _report_progress(progress_callback, 5, "Verificando os arquivos para importar.")
    producer_input = data_dir / "Entrada_Produtor.xls"
    costs_input = data_dir / "Custos_Produtor.xls"
    has_production = producer_input.is_file()
    has_costs = costs_input.is_file()
    cepea_files = [
        path for path in _find_cepea_files(data_dir)
        if _wait_until_file_is_stable(path)
    ]
    if not has_production and not has_costs and not cepea_files:
        logger.info("Nenhum arquivo de importação encontrado.")
        return ETLResult()

    property_id: str | None = None
    property_state: str | None = None
    lacto_raw = pd.DataFrame()
    lacto = pd.DataFrame()
    costs_raw = pd.DataFrame()
    costs = pd.DataFrame()

    if has_production:
        _report_progress(progress_callback, 12, "Lendo o arquivo de produção.")
        property_id, lacto_raw, _ = read_produtor_input(data_dir)
        if expected_property_id and property_id != expected_property_id:
            raise ValueError(
                "O arquivo de producao nao pertence a propriedade selecionada."
            )
        lacto = transform_lactovision(lacto_raw)

    if has_costs:
        _report_progress(progress_callback, 30, "Lendo o arquivo de custos.")
        cost_property_id, costs_raw, _ = read_costs_input(data_dir)
        if expected_property_id and cost_property_id != expected_property_id:
            raise ValueError(
                "O arquivo de custos nao pertence a propriedade selecionada."
            )
        if property_id and cost_property_id != property_id:
            raise ValueError(
                "Os arquivos de producao e custos informam IDs de propriedade diferentes."
            )
        property_id = property_id or cost_property_id
        costs = transform_costs(costs_raw)

    if property_id:
        _report_progress(progress_callback, 40, "Validando a propriedade.")
        property_state = read_property_state(engine, property_id)

    cepea_rows_read = 0
    cepea_data = pd.DataFrame(columns=["ano", "mes", "estado", "preco_medio"])
    if cepea_files:
        _report_progress(progress_callback, 48, "Lendo e validando arquivos CEPEA.")
        cepea_rows_read, cepea_data = _read_cepea_files(cepea_files)

    cepea_rows_inserted = 0
    if cepea_files or has_production:
        _report_progress(progress_callback, 58, "Gravando novos preços CEPEA.")
        cepea_rows_inserted = load_cepea_data(engine, cepea_data)

    production_rows_written = 0
    price_rows_written = 0
    if has_production:
        logger.info("Consultando preços CEPEA para a propriedade %s.", property_id)
        _report_progress(progress_callback, 68, "Preparando os registros de produção.")
        cepea = read_cepea_data(engine)
        monthly = build_monthly_dataset(lacto, cepea, property_state or "")
        missing_prices = monthly[["preco_cepea_estado", "preco_cepea_brasil"]].isna()
        if missing_prices.any().any():
            months = []
            missing_rows = monthly.loc[missing_prices.any(axis=1)]
            for row in missing_rows.itertuples(index=False):
                missing = []
                if pd.isna(row.preco_cepea_estado):
                    missing.append(f"UF {property_state}")
                if pd.isna(row.preco_cepea_brasil):
                    missing.append("Brasil")
                months.append(f"{row.ano}-{row.mes:02d} ({', '.join(missing)})")
            logger.warning(
                "Preços CEPEA indisponíveis para a propriedade %s: %s. "
                "Valores já salvos serão preservados; novos registros terão NULL.",
                property_id,
                ", ".join(months),
            )
        _report_progress(progress_callback, 76, "Gravando produção e preços no banco.")
        production_rows_written, price_rows_written = load_monthly_data(
            engine, monthly, property_id or ""
        )

    cost_rows_written = 0
    if has_costs:
        _report_progress(progress_callback, 84, "Gravando custos no banco.")
        cost_rows_written = load_cost_data(engine, costs, property_id or "")

    _report_progress(progress_callback, 94, "Removendo os arquivos processados com sucesso.")
    _delete_processed_files(cepea_files)
    files_to_delete = []
    if has_production:
        files_to_delete.append(producer_input)
    if has_costs:
        files_to_delete.append(costs_input)
    _delete_processed_files(files_to_delete)

    if property_id:
        logger.info(
            "ETL da propriedade %s concluído. Produção: %s linhas lidas, "
            "%s gravadas/atualizadas; custos: %s linhas lidas, "
            "%s gravadas/atualizadas.",
            property_id,
            len(lacto_raw),
            production_rows_written,
            len(costs_raw),
            cost_rows_written,
        )
    if cepea_files:
        logger.info(
            "ETL CEPEA concluído. Arquivos: %s; linhas lidas: %s; "
            "novos registros inseridos: %s.",
            ", ".join(path.name for path in cepea_files),
            cepea_rows_read,
            cepea_rows_inserted,
        )
    _report_progress(progress_callback, 100, "Importação concluída.")
    return ETLResult(
        production_rows_read=len(lacto_raw),
        cost_rows_read=len(costs_raw),
        cepea_rows_read=cepea_rows_read,
        production_rows_written=production_rows_written,
        price_rows_written=price_rows_written,
        cost_rows_written=cost_rows_written,
        cepea_rows_inserted=cepea_rows_inserted,
    )
