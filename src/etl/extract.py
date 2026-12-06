from pathlib import Path
from uuid import UUID

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine


def read_lactovision_xls(path: Path) -> pd.DataFrame:
    return pd.read_excel(
        path,
        sheet_name=0,
        engine="calamine",
        header=3,
        decimal=",",
        thousands=".",
    )


def _read_property_id(path: Path) -> str:
    metadata = pd.read_excel(
        path,
        sheet_name=0,
        engine="calamine",
        header=None,
        nrows=2,
        dtype="string",
        keep_default_na=False,
    )
    if metadata.shape[0] < 2 or metadata.shape[1] < 2:
        raise ValueError("A planilha deve conter o Id da Propriedade em A2 e o valor em B2.")
    if metadata.iat[1, 0].strip().casefold() != "id da propriedade":
        raise ValueError("A célula A2 da planilha deve conter 'Id da Propriedade'.")

    property_id_text = metadata.iat[1, 1].strip()
    try:
        return str(UUID(property_id_text))
    except ValueError as exc:
        raise ValueError("A célula B2 deve conter um UUID válido para a propriedade.") from exc


def read_produtor_input(
    data_dir: Path = Path("dados"),
) -> tuple[str, pd.DataFrame, Path]:
    path = data_dir / "Entrada_Produtor.xls"
    if not path.is_file():
        raise FileNotFoundError(
            f"Arquivo de entrada do produtor não encontrado: {path}"
        )

    return _read_property_id(path), read_lactovision_xls(path), path


def read_costs_input(
    data_dir: Path = Path("dados"),
) -> tuple[str, pd.DataFrame, Path]:
    path = data_dir / "Custos_Produtor.xls"
    if not path.is_file():
        raise FileNotFoundError(f"Arquivo de custos do produtor não encontrado: {path}")

    costs = pd.read_excel(
        path,
        sheet_name=0,
        engine="calamine",
        header=3,
        decimal=",",
        thousands=".",
    )
    return _read_property_id(path), costs, path


def read_cepea_file(path: Path) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"Arquivo de dados do Cepea não encontrado: {path}")
    if path.suffix.lower() == ".csv":
        return pd.read_csv(
            path,
            encoding="utf-8-sig",
            header=3,
            decimal=",",
            thousands=".",
        )
    if path.suffix.lower() == ".xls":
        return pd.read_excel(
            path,
            sheet_name=0,
            engine="calamine",
            header=3,
            decimal=",",
            thousands=".",
        )
    raise ValueError(f"Formato de arquivo CEPEA não suportado: {path.suffix}")


def read_property_state(engine: Engine, property_id: str) -> str:
    with engine.connect() as connection:
        state = connection.execute(
            text("""
                SELECT estado
                FROM propriedade
                WHERE id_propriedade::text = :property_id
            """),
            {"property_id": property_id},
        ).scalar_one_or_none()
    if state is None:
        raise ValueError(f"Propriedade não encontrada no banco: {property_id}")
    return str(state).strip()


def read_cepea_data(engine: Engine) -> pd.DataFrame:
    with engine.connect() as connection:
        cepea = pd.read_sql_query(
            text("""
                SELECT ano, mes, estado, preco_medio
                FROM preco_cepea_mensal
                WHERE previsao = 0
                ORDER BY ano, mes, estado
            """),
            connection,
        )
    return cepea
