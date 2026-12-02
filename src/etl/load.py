from uuid import UUID

import pandas as pd
from sqlalchemy import MetaData, Table, func, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine


def _ensure_cepea_table(connection) -> Table:
    connection.execute(text("""
        CREATE TABLE IF NOT EXISTS preco_cepea_mensal (
            ano SMALLINT NOT NULL,
            mes SMALLINT NOT NULL,
            estado VARCHAR(10) NOT NULL CHECK (estado = 'brasil' OR estado ~ '^[a-z]{2}$'),
            preco_medio DOUBLE PRECISION NOT NULL,
            atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (ano, mes, estado)
        )
    """))
    return Table("preco_cepea_mensal", MetaData(), autoload_with=connection)


def _insert_new_cepea_rows(connection, cepea: pd.DataFrame, table: Table) -> int:
    if cepea.empty:
        return 0
    records = cepea.to_dict(orient="records")
    statement = insert(table).values(records)
    statement = statement.on_conflict_do_nothing(
        index_elements=["ano", "mes", "estado"]
    ).returning(table.c.ano)
    return len(connection.execute(statement).fetchall())


def load_cepea_data(engine: Engine, cepea: pd.DataFrame) -> int:
    with engine.begin() as connection:
        table = _ensure_cepea_table(connection)
        return _insert_new_cepea_rows(connection, cepea, table)


def _upsert_monthly_rows(
    connection,
    table_name: str,
    records: list[dict],
    conflict_columns: list[str],
    immutable_columns: set[str],
    preserve_null_columns: set[str] | None = None,
) -> int:
    if not records:
        return 0

    table = Table(table_name, MetaData(), autoload_with=connection)
    statement = insert(table).values(records)
    updates = {}
    for column in table.columns:
        if column.name in immutable_columns:
            continue
        excluded_value = getattr(statement.excluded, column.name)
        if preserve_null_columns and column.name in preserve_null_columns:
            excluded_value = func.coalesce(excluded_value, table.c[column.name])
        updates[column.name] = excluded_value
    statement = statement.on_conflict_do_update(
        index_elements=conflict_columns,
        set_=updates,
    )
    return len(
        connection.execute(statement.returning(table.c[conflict_columns[0]])).fetchall()
    )


def load_cost_data(engine: Engine, costs: pd.DataFrame, property_id: str) -> int:
    property_uuid = UUID(property_id)
    records = []
    for row in costs.to_dict(orient="records"):
        record = {
            column: None if pd.isna(value) else value
            for column, value in row.items()
        }
        record["id_propriedade"] = property_uuid
        records.append(record)

    with engine.begin() as connection:
        return _upsert_monthly_rows(
            connection,
            "custo",
            records,
            ["id_propriedade", "ano", "mes"],
            {"id_custo", "id_propriedade", "ano", "mes"},
        )


def load_monthly_data(
    engine: Engine,
    monthly: pd.DataFrame,
    property_id: str,
) -> tuple[int, int]:
    with engine.begin() as connection:
        property_uuid = UUID(property_id)
        monthly_records = monthly.to_dict(orient="records")
        production_records = [
            {
                "ano": row["ano"],
                "mes": row["mes"],
                "volume_litros": row["litros_mes"],
                "n_vacas_lactacao": row["qtd_vacas"],
                "tipo_alimentacao": None,
                "id_propriedade": property_uuid,
            }
            for row in monthly_records
        ]
        price_records = [
            {
                "ano": row["ano"],
                "mes": row["mes"],
                "preco_litro_propriedade": row["preco_unitario"],
                "valor_total_pago": row["valor_total"],
                "preco_cepea_brasil": (
                    None
                    if pd.isna(row.get("preco_cepea_brasil"))
                    else row["preco_cepea_brasil"]
                ),
                "preco_cepea_estado": (
                    None
                    if pd.isna(row.get("preco_cepea_estado"))
                    else row["preco_cepea_estado"]
                ),
                "id_propriedade": property_uuid,
            }
            for row in monthly_records
        ]
        production_rows = _upsert_monthly_rows(
            connection,
            "producao",
            production_records,
            ["id_propriedade", "ano", "mes"],
            {"id_producao", "id_propriedade", "ano", "mes"},
        )
        price_rows = _upsert_monthly_rows(
            connection,
            "preco",
            price_records,
            ["id_propriedade", "ano", "mes"],
            {"id_preco_mes", "id_propriedade", "ano", "mes"},
            {"preco_cepea_estado", "preco_cepea_brasil"},
        )
    return production_rows, price_rows
