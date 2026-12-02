import logging
import time
from pathlib import Path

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


def run_etl(data_dir: Path, engine: Engine) -> int:
    logger.info("========== INÍCIO DO ETL ==========")
    logger.info("[1/5] Lendo as entradas do produtor e de custos.")
    property_id, lacto_raw, producer_file = read_produtor_input(data_dir)
    cost_property_id, costs_raw, costs_file = read_costs_input(data_dir)
    if cost_property_id != property_id:
        raise ValueError(
            "Os arquivos Entrada_Produtor.xls e Custos_Produtor.xls "
            "informam IDs de propriedade diferentes."
        )
    lacto = transform_lactovision(lacto_raw)
    costs = transform_costs(costs_raw)
    logger.info("[2/5] Consultando estado da propriedade %s.", property_id)
    property_state = read_property_state(engine, property_id)
    cepea_files = [
        path for path in _find_cepea_files(data_dir)
        if _wait_until_file_is_stable(path)
    ]
    logger.info("[3/5] Lendo arquivos CEPEA e dados já armazenados.")
    cepea_lidos, novos_dados_cepea = _read_cepea_files(cepea_files)
    novos_precos_cepea = load_cepea_data(engine, novos_dados_cepea)
    cepea = read_cepea_data(engine)
    monthly = build_monthly_dataset(lacto, cepea, property_state)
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

    logger.info("[4/5] Gravando produção e preços no banco.")
    producao_gravada, precos_gravados = load_monthly_data(
        engine, monthly, property_id
    )
    logger.info("[5/5] Gravando custos no banco.")
    custos_gravados = load_cost_data(engine, costs, property_id)

    _delete_processed_files(cepea_files)
    _delete_processed_files([producer_file, costs_file])

    arquivos_cepea = (
        ", ".join(path.name for path in cepea_files)
        if cepea_files
        else "(nenhum arquivo novo; usando registros existentes no banco)"
    )
    logger.info(
        "\n"
        "========== ETL CONCLUÍDO ==========\n"
        "[PROPRIEDADE]\n"
        "ID: %s\n"
        "Estado: %s\n"
        "Linhas de entrada: %s\n"
        "Meses válidos: %s\n"
        "\n"
        "[CEPEA]\n"
        "Arquivos: %s\n"
        "Linhas lidas dos arquivos: %s\n"
        "Novas linhas válidas: %s\n"
        "Linhas disponíveis no banco: %s\n"
        "Novos preços inseridos: %s\n"
        "\n"
        "[CARGA]\n"
        "Registros em producao gravados/atualizados: %s\n"
        "Registros em preco gravados/atualizados: %s\n"
        "\n"
        "[CUSTOS]\n"
        "Arquivo: %s\n"
        "Linhas de entrada: %s\n"
        "Meses válidos: %s\n"
        "Registros em custo gravados/atualizados: %s\n"
        "===================================",
        property_id,
        property_state,
        len(lacto_raw),
        len(lacto),
        arquivos_cepea,
        cepea_lidos,
        len(novos_dados_cepea),
        len(cepea),
        novos_precos_cepea,
        producao_gravada,
        precos_gravados,
        costs_file.name,
        len(costs_raw),
        len(costs),
        custos_gravados,
    )
    return novos_precos_cepea


def run_cepea_etl(data_dir: Path, engine: Engine) -> tuple[int, int, int]:
    files = _find_cepea_files(data_dir)
    if not files:
        raise FileNotFoundError(
            f"Nenhum arquivo CEPEA_*.csv ou CEPEA_*.xls encontrado em: {data_dir}"
        )

    stable_files = [path for path in files if _wait_until_file_is_stable(path)]
    if not stable_files:
        raise FileNotFoundError(f"Nenhum arquivo Cepea completo foi encontrado em: {data_dir}")

    raw_rows, cepea = _read_cepea_files(stable_files)
    inserted = load_cepea_data(engine, cepea)
    _delete_processed_files(stable_files)
    logger.info(
        "\n"
        "========== ETL CEPEA CONCLUÍDO ==========\n"
        "Arquivos: %s\n"
        "Linhas lidas: %s\n"
        "Linhas válidas: %s\n"
        "Novos preços inseridos: %s\n"
        "=========================================",
        ", ".join(path.name for path in stable_files),
        raw_rows,
        len(cepea),
        inserted,
    )
    return raw_rows, len(cepea), inserted


def watch_cepea_files(
    data_dir: Path,
    engine: Engine,
    poll_interval_seconds: float = 5.0,
) -> None:
    retry_after: dict[Path, float] = {}
    while True:
        for path in _find_cepea_files(data_dir):
            if time.monotonic() < retry_after.get(path, 0):
                continue
            if not _wait_until_file_is_stable(path):
                continue
            try:
                raw_rows, cepea = _read_cepea_files([path])
                inserted = load_cepea_data(engine, cepea)
                path.unlink(missing_ok=True)
                retry_after.pop(path, None)
                logger.info(
                    "\n"
                    "[CEPEA WATCHER] Arquivo processado\n"
                    "Arquivo: %s\n"
                    "Linhas lidas: %s\n"
                    "Linhas válidas: %s\n"
                    "Novos preços inseridos: %s",
                    path.name,
                    raw_rows,
                    len(cepea),
                    inserted,
                )
            except Exception:
                logger.exception("Falha ao processar %s; arquivo mantido para nova tentativa.", path.name)
                retry_after[path] = time.monotonic() + 30
        time.sleep(poll_interval_seconds)
