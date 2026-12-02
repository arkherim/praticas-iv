import argparse
import logging
import sys
from threading import Event, Thread
from pathlib import Path

from dotenv import load_dotenv


ROOT_DIR = Path(__file__).resolve().parent
SRC_DIR = ROOT_DIR / "src"
sys.path.insert(0, str(SRC_DIR))

from etl import run_cepea_etl, run_etl, watch_cepea_files
from database import apply_schema, dispose_engine, get_engine


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    parser = argparse.ArgumentParser(description="Executa o LactoVisão.")
    parser.add_argument(
        "--cepea-only",
        action="store_true",
        help="Executa somente o ETL dos arquivos CEPEA_*.csv ou CEPEA_*.xls em dados/.",
    )
    args = parser.parse_args()
    load_dotenv(ROOT_DIR / ".env")

    try:
        engine = get_engine()
    except ValueError as exc:
        print(f"Configuração inválida: {exc}", file=sys.stderr)
        return 1

    try:
        apply_schema(
            engine,
            ROOT_DIR / "migrations" / "001_create_lactovision_schema.sql",
        )
        if args.cepea_only:
            run_cepea_etl(ROOT_DIR / "dados", engine)
            return 0

        run_etl(ROOT_DIR / "dados", engine)
        cepea_watcher = Thread(
            target=watch_cepea_files,
            args=(ROOT_DIR / "dados", engine),
            name="cepea-file-watcher",
            daemon=True,
        )
        cepea_watcher.start()
        Event().wait()
    except FileNotFoundError as exc:
        print(
            "Não foi possível iniciar o LactoVisão. "
            f"{exc}\nVerifique se o arquivo esperado está na pasta 'dados'.",
            file=sys.stderr,
        )
        return 1
    finally:
        dispose_engine()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
