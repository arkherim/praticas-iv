import os
from functools import lru_cache
from pathlib import Path

from sqlalchemy import URL, create_engine
from sqlalchemy.engine import Engine


def apply_schema(engine: Engine, migration_path: Path) -> None:
    if not migration_path.is_file():
        raise RuntimeError(f"Arquivo de esquema não encontrado: {migration_path}")

    script = migration_path.read_text(encoding="utf-8")
    connection = engine.raw_connection()
    dbapi_connection = connection.driver_connection
    previous_autocommit = dbapi_connection.autocommit
    try:
        dbapi_connection.autocommit = True
        with dbapi_connection.cursor() as cursor:
            cursor.execute(script)
    except Exception:
        dbapi_connection.rollback()
        raise
    finally:
        dbapi_connection.autocommit = previous_autocommit
        connection.close()


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        return create_engine(database_url, pool_pre_ping=True)

    required = ["PGHOST", "PGDATABASE", "PGUSER", "PGPASSWORD"]
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise ValueError(f"Defina DATABASE_URL ou as variáveis: {', '.join(missing)}.")

    url = URL.create(
        "postgresql+psycopg2",
        username=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        host=os.environ["PGHOST"],
        database=os.environ["PGDATABASE"],
        query={
            "sslmode": os.getenv("PGSSLMODE", "require"),
            "channel_binding": os.getenv("PGCHANNELBINDING", "require"),
        },
    )
    return create_engine(url, pool_pre_ping=True)


def dispose_engine() -> None:
    if get_engine.cache_info().currsize:
        get_engine().dispose()
        get_engine.cache_clear()
