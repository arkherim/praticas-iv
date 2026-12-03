import argparse
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv


ROOT_DIR = Path(__file__).resolve().parent
SRC_DIR = ROOT_DIR / "src"
sys.path.insert(0, str(SRC_DIR))

from etl import run_etl
from database import apply_schema, dispose_engine, get_engine


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    parser = argparse.ArgumentParser(description="Executa o ETL do LactoVisão.")
    parser.parse_args()
    load_dotenv(ROOT_DIR / ".env")

    try:
        engine = get_engine()
    except ValueError as exc:
        print(f"Configuração inválida: {exc}", file=sys.stderr)
        return 1

    try:
        data_dir = ROOT_DIR / "dados"
        data_dir.mkdir(parents=True, exist_ok=True)
        apply_schema(
            engine,
            ROOT_DIR / "migrations" / "001_create_lactovision_schema.sql",
        )
        apply_schema(engine, ROOT_DIR / "migrations" / "002_create_usuarios.sql")
        apply_schema(engine, ROOT_DIR / "migrations" / "003_link_usuarios_propriedades.sql")
        apply_schema(engine, ROOT_DIR / "migrations" / "004_allow_shared_properties.sql")
        apply_schema(engine, ROOT_DIR / "migrations" / "006_remove_admin_role.sql")
        run_etl(data_dir, engine)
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
