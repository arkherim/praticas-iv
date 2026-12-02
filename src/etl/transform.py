from numbers import Number

import pandas as pd


MONTHS_PT = {
    "Jan": 1, "Fev": 2, "Mar": 3, "Abr": 4, "Mai": 5, "Jun": 6,
    "Jul": 7, "Ago": 8, "Set": 9, "Out": 10, "Nov": 11, "Dez": 12,
}
MONTHS_CEPEA = {
    "JAN": 1, "FEV": 2, "MAR": 3, "ABR": 4, "MAI": 5, "JUN": 6,
    "JUL": 7, "AGO": 8, "SET": 9, "OUT": 10, "NOV": 11, "DEZ": 12,
}
BRAZIL_UFS = {
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS",
    "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC",
    "SP", "SE", "TO",
}


def _parse_br_number(values: pd.Series, *, currency: bool = False) -> pd.Series:
    def parse_value(value):
        if pd.isna(value):
            return pd.NA
        if isinstance(value, Number):
            return float(value)

        text = str(value).strip()
        if currency:
            text = text.replace("R$", "").strip()
        text = text.replace(".", "").replace(",", ".")
        return pd.to_numeric(text, errors="coerce")

    return pd.to_numeric(values.map(parse_value), errors="coerce")


def transform_lactovision(raw: pd.DataFrame) -> pd.DataFrame:
    columns = {
        "Mês/Ano": "data_texto",
        "Nº Vacas Lactação": "qtd_vacas",
        "Litros no Mês (L)": "litros_mes",
        "Preço Unitário (R$/L)": "preco_unitario",
        "Valor Total Pago (R$)": "valor_total",
    }
    missing = set(columns).difference(raw.columns)
    if missing:
        raise ValueError(f"Colunas ausentes no CSV da propriedade: {sorted(missing)}")

    df = raw.rename(columns=columns)[list(columns.values())].copy()
    period_text = df["data_texto"].astype("string").str.strip()
    month_year = period_text.str.extract(r"^([^/]+)/(\d{4})$")
    month_text = (
        month_year[0]
        .astype("string")
        .str.strip()
        .str.replace(r"\.$", "", regex=True)
        .str[:3]
        .str.capitalize()
    )
    month = month_text.map(MONTHS_PT).astype("float64")
    year = pd.to_numeric(month_year[1], errors="coerce").astype("float64")
    textual_month_start = pd.to_datetime(
        {"year": year, "month": month, "day": 1}, errors="coerce"
    )
    month_start = pd.to_datetime(df["data_texto"], errors="coerce").fillna(
        textual_month_start
    )
    df["ano"] = month_start.dt.year
    df["mes"] = month_start.dt.month
    df["qtd_vacas"] = pd.to_numeric(df["qtd_vacas"], errors="coerce")
    df["litros_mes"] = _parse_br_number(df["litros_mes"])
    df["preco_unitario"] = _parse_br_number(df["preco_unitario"], currency=True)
    df["valor_total"] = _parse_br_number(df["valor_total"], currency=True)

    df = df.dropna(
        subset=["ano", "mes", "qtd_vacas", "litros_mes", "preco_unitario", "valor_total"]
    )
    df["ano"] = df["ano"].astype("int64")
    df["mes"] = df["mes"].astype("int64")
    df["qtd_vacas"] = df["qtd_vacas"].astype("int64")
    df = df.drop(columns="data_texto").drop_duplicates()
    if df.duplicated(["ano", "mes"]).any():
        months = (
            df.loc[df.duplicated(["ano", "mes"], keep=False), ["ano", "mes"]]
            .astype(str)
            .agg("-".join, axis=1)
            .tolist()
        )
        raise ValueError(f"Há mais de um registro da propriedade para o mesmo mês: {months}")
    return df.sort_values(["ano", "mes"]).reset_index(drop=True)


def transform_cepea(raw: pd.DataFrame) -> pd.DataFrame:
    columns = {"Ano": "ano", "Mês": "mes_texto", "Estado": "estado", "Preço médio": "preco_medio"}
    missing = set(columns).difference(raw.columns)
    if missing:
        raise ValueError(f"Colunas ausentes no CSV do Cepea: {sorted(missing)}")

    df = raw.rename(columns=columns)[list(columns.values())].copy()
    df["ano"] = pd.to_numeric(df["ano"], errors="coerce")
    df["mes"] = (
        df["mes_texto"].astype("string").str.strip().str.upper().map(MONTHS_CEPEA)
    )
    df["preco_medio"] = _parse_br_number(df["preco_medio"])
    df = df.dropna(subset=["ano", "mes", "estado", "preco_medio"])
    df["ano"] = df["ano"].astype("int64")
    df["mes"] = df["mes"].astype("int64")
    df["estado"] = df["estado"].astype("string").str.strip().str.upper()
    df = df[df["estado"].eq("BRASIL") | df["estado"].isin(BRAZIL_UFS)].copy()
    df["estado"] = df["estado"].str.lower()
    if df.duplicated(["ano", "mes", "estado"]).any():
        raise ValueError("Há mais de um preço Cepea para o mesmo mês e estado.")
    return (
        df[["ano", "mes", "estado", "preco_medio"]]
        .sort_values(["ano", "mes", "estado"])
        .reset_index(drop=True)
    )


def transform_costs(raw: pd.DataFrame) -> pd.DataFrame:
    cost_columns = [
        "custo_racao",
        "custo_veterinario",
        "custo_outros_insumos",
        "custo_energia",
        "custo_mao_de_obra",
    ]
    columns = ["ano", "mes", *cost_columns]
    missing = set(columns).difference(raw.columns)
    if missing:
        raise ValueError(f"Colunas ausentes na planilha de custos: {sorted(missing)}")

    df = raw[columns].copy()
    df["ano"] = pd.to_numeric(df["ano"], errors="coerce")
    df["mes"] = pd.to_numeric(df["mes"], errors="coerce")
    for column in cost_columns:
        df[column] = _parse_br_number(df[column], currency=True)

    invalid_period = df["ano"].isna() | df["mes"].isna()
    has_cost = df[cost_columns].notna().any(axis=1)
    if (invalid_period & has_cost).any():
        rows = (df.index[invalid_period & has_cost] + 5).tolist()
        raise ValueError(f"Período inválido na planilha de custos, linhas: {rows}")
    df = df.loc[~invalid_period].copy()
    df["ano"] = df["ano"].astype("int64")
    df["mes"] = df["mes"].astype("int64")

    invalid_month = ~df["mes"].between(1, 12)
    invalid_year = ~df["ano"].between(1, 9999)
    if invalid_month.any() or invalid_year.any():
        raise ValueError("Ano ou mês fora do intervalo válido na planilha de custos.")
    if (df[cost_columns] < 0).any().any():
        raise ValueError("A planilha de custos contém valores negativos.")
    if df.empty:
        raise ValueError("A planilha de custos não contém meses válidos.")

    df = df.drop_duplicates()
    if df.duplicated(["ano", "mes"]).any():
        months = (
            df.loc[df.duplicated(["ano", "mes"], keep=False), ["ano", "mes"]]
            .astype(str)
            .agg("-".join, axis=1)
            .tolist()
        )
        raise ValueError(f"Há mais de um registro de custos para o mesmo mês: {months}")
    return df.sort_values(["ano", "mes"]).reset_index(drop=True)


def build_monthly_dataset(
    lactovision: pd.DataFrame, cepea: pd.DataFrame, property_state: str
) -> pd.DataFrame:
    state = property_state.strip().upper()
    if state not in BRAZIL_UFS:
        raise ValueError(f"Sigla de estado inválida na propriedade: {property_state!r}")

    cepea_for_property = cepea[cepea["estado"].isin(["brasil", state.lower()])]
    cepea_wide = cepea_for_property.pivot(
        index=["ano", "mes"], columns="estado", values="preco_medio"
    ).reindex(columns=["brasil", state.lower()]).rename(
        columns={
            "brasil": "preco_cepea_brasil",
            state.lower(): "preco_cepea_estado",
        }
    )
    result = lactovision.merge(
        cepea_wide, on=["ano", "mes"], how="left", validate="one_to_one"
    )
    return result.sort_values(["ano", "mes"]).reset_index(drop=True)
