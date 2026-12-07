from contextlib import asynccontextmanager
from dataclasses import dataclass
import asyncio
import logging
import os
from pathlib import Path
from pathlib import PureWindowsPath
import re
import shutil
from threading import Lock
from typing import Annotated, Callable
from uuid import UUID, uuid4

from dotenv import load_dotenv
from fastapi import (
    BackgroundTasks,
    File,
    FastAPI,
    HTTPException,
    Path as PathParam,
    UploadFile,
)
from fastapi.staticfiles import StaticFiles
from starlette.responses import FileResponse, Response
from fastapi import Cookie
from pydantic import BaseModel, Field
from python_calamine import CalamineError
from sqlalchemy import Uuid, bindparam, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.elements import TextClause

from src.database import apply_schema, dispose_engine, get_engine
from src.etl.pipeline import ETLResult, run_etl


ROOT_DIR = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT_DIR / "src" / "web"
logger = logging.getLogger(__name__)
load_dotenv(ROOT_DIR / ".env")


def _train_models_on_startup() -> None:
    from src.ml.train.cepea import main as train_cepea
    from src.ml.train_production import main as train_production
    from src.ml.train_costs import main as train_costs

    for name, train in (
        ("preço CEPEA", train_cepea),
        ("produção", train_production),
        ("custos", train_costs),
    ):
        logger.info("Iniciando treinamento do modelo de %s.", name)
        train()
        logger.info("Treinamento do modelo de %s concluído.", name)


async def _run_startup_training() -> None:
    try:
        await asyncio.to_thread(_train_models_on_startup)
    except Exception:
        logger.exception("Falha ao treinar modelos durante a inicialização da aplicação.")


@asynccontextmanager
async def lifespan(application: FastAPI):
    apply_schema(
        get_engine(),
        ROOT_DIR / "migrations" / "001_create_lactovision_schema.sql",
    )
    if os.getenv("TRAIN_MODELS_ON_STARTUP", "true").strip().lower() in {
        "1", "true", "yes", "on"
    }:
        application.state.model_training_task = asyncio.create_task(
            _run_startup_training()
        )
    yield
    dispose_engine()


app = FastAPI(title="LACTOVISÃO API", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


@dataclass(slots=True)
class UploadJob:
    property_id: UUID
    status: str
    progress: int
    logs: list[str]
    message: str


_upload_jobs: dict[UUID, UploadJob] = {}
_upload_jobs_lock = Lock()


class ProductionInput(BaseModel):
    liters: float = Field(ge=0)
    lactating_cows: int = Field(ge=0)
    unit_price: float = Field(ge=0)
    total_paid: float = Field(ge=0)


class CostInput(BaseModel):
    feed: float | None = Field(default=None, ge=0)
    veterinarian: float | None = Field(default=None, ge=0)
    other_inputs: float | None = Field(default=None, ge=0)
    energy: float | None = Field(default=None, ge=0)
    labor: float | None = Field(default=None, ge=0)


class RegisterInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)


class LoginInput(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordInput(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class AdminPropertyInput(BaseModel):
    address: str = Field(min_length=1, max_length=500)
    city: str = Field(min_length=1, max_length=200)
    state: str = Field(min_length=1, max_length=100)
    cows: int = Field(ge=0)
    user_ids: list[UUID] = Field(default_factory=list)


class AdminPropertyUsersInput(BaseModel):
    user_ids: list[UUID]


def _password_hash(password: str) -> str:
    import hashlib
    import secrets

    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return f"scrypt${salt}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    import hashlib
    import hmac

    try:
        algorithm, salt, expected = stored.split("$", 2)
        if algorithm != "scrypt":
            return False
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
        return hmac.compare_digest(actual.hex(), expected)
    except (ValueError, TypeError):
        return False


def _user_session(user_id: UUID) -> str:
    import hashlib
    import hmac
    import os
    import secrets

    secret = os.getenv("SESSION_SECRET")
    if not secret:
        secret = secrets.token_hex(32)
        os.environ["SESSION_SECRET"] = secret
        logger.warning("SESSION_SECRET ausente; sessoes serao invalidadas ao reiniciar.")
    token = f"{user_id}.{secrets.token_urlsafe(32)}"
    signature = hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()
    return f"{token}.{signature}"


def _authenticated_user(session: str | None) -> UUID:
    import hashlib
    import hmac
    import os

    if not session or not os.getenv("SESSION_SECRET"):
        raise HTTPException(status_code=401, detail="Faca login para continuar.")
    try:
        user_id, nonce, supplied = session.split(".", 2)
        token = f"{user_id}.{nonce}"
        expected = hmac.new(os.environ["SESSION_SECRET"].encode(), token.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(supplied, expected):
            raise ValueError("assinatura invalida")
        return UUID(user_id)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Sessao invalida.") from exc


def _upload_kind(filename: str | None) -> str:
    if (
        not filename
        or Path(filename).name != filename
        or PureWindowsPath(filename).name != filename
    ):
        raise HTTPException(status_code=422, detail="Nome de arquivo invalido.")
    if filename == "Entrada_Produtor.xls":
        return "producer"
    if filename == "Custos_Produtor.xls":
        return "costs"
    if re.fullmatch(r"CEPEA_[A-Za-z0-9._-]+\.(csv|xls)", filename, re.IGNORECASE):
        return "cepea"
    raise HTTPException(
        status_code=415,
        detail=(
            "Arquivos aceitos: Entrada_Produtor.xls, Custos_Produtor.xls "
            "e, opcionalmente, CEPEA_*.csv ou CEPEA_*.xls."
        ),
    )


def _validate_upload_set(files: list[UploadFile]) -> list[tuple[UploadFile, str]]:
    if not files:
        raise HTTPException(status_code=422, detail="Selecione ao menos um arquivo.")

    classified = [(upload, _upload_kind(upload.filename)) for upload in files]
    normalized_names = [
        (upload.filename or "").casefold() for upload, _ in classified
    ]
    if len(set(normalized_names)) != len(normalized_names):
        raise HTTPException(status_code=422, detail="Ha nomes de arquivo repetidos.")
    return classified


def _set_upload_job(
    upload_id: UUID,
    *,
    status: str | None = None,
    progress: int | None = None,
    message: str | None = None,
) -> None:
    with _upload_jobs_lock:
        job = _upload_jobs.get(upload_id)
        if job is None:
            raise RuntimeError(f"Upload job {upload_id} nao encontrado.")
        if status is not None:
            job.status = status
        if progress is not None:
            job.progress = progress
        if message is not None:
            job.message = message
            job.logs.append(message)


def _create_upload_job(property_id: UUID, upload_id: UUID) -> None:
    message = "Arquivos recebidos. Aguardando processamento."
    with _upload_jobs_lock:
        _upload_jobs[upload_id] = UploadJob(
            property_id=property_id,
            status="queued",
            progress=25,
            logs=[message],
            message=message,
        )


def _upload_job_snapshot(property_id: UUID, upload_id: UUID) -> dict[str, object]:
    with _upload_jobs_lock:
        job = _upload_jobs.get(upload_id)
        if job is None or job.property_id != property_id:
            raise HTTPException(status_code=404, detail="Upload nao encontrado.")
        return {
            "upload_id": str(upload_id),
            "status": job.status,
            "progress": job.progress,
            "logs": list(job.logs),
            "message": job.message,
        }


def _format_count(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _run_upload_job(
    property_id: UUID,
    upload_id: UUID,
    staging_dir: Path,
) -> None:
    _set_upload_job(
        upload_id,
        status="running",
        message="Iniciando a importacao.",
    )

    def report_progress(progress: int, message: str) -> None:
        mapped_progress = 25 + round(progress * 0.75)
        _set_upload_job(upload_id, progress=mapped_progress, message=message)

    try:
        result = _process_upload_directory(
            property_id,
            upload_id,
            staging_dir,
            progress_callback=report_progress,
        )
    except HTTPException as exc:
        detail = exc.detail
        message = (
            detail.get("message", str(detail))
            if isinstance(detail, dict)
            else str(detail)
        )
        _set_upload_job(upload_id, status="failed", message=message)
        return

    _set_upload_job(
        upload_id,
        status="succeeded",
        progress=100,
        message=str(result["message"]),
    )


def _process_upload_directory(
    property_id: UUID,
    upload_id: UUID,
    staging_dir: Path,
    progress_callback: Callable[[int, str], None] | None = None,
) -> dict[str, object]:
    if not staging_dir.is_dir():
        raise HTTPException(status_code=404, detail="Upload pendente nao encontrado.")

    files = sorted(path for path in staging_dir.iterdir() if path.is_file())
    if not files:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Nenhum arquivo pendente para processar.",
                "upload_id": str(upload_id),
            },
        )
    classified = [(path.name, _upload_kind(path.name)) for path in files]
    file_names = [name for name, _ in classified]

    try:
        if progress_callback:
            progress_callback(5, "Verificando a propriedade selecionada.")
        engine = get_engine()
        with engine.connect() as connection:
            _require_property(connection, property_id)

        if progress_callback:
            progress_callback(8, "Iniciando o processamento das planilhas.")
        etl_result: ETLResult = run_etl(
            staging_dir,
            engine,
            expected_property_id=str(property_id),
            progress_callback=progress_callback,
        )
    except (CalamineError, FileNotFoundError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    f"Importacao nao concluida: {exc} "
                    "Os arquivos foram preservados para nova tentativa."
                ),
                "upload_id": str(upload_id),
            },
        ) from exc
    except SQLAlchemyError as exc:
        logger.exception("Falha no banco durante o upload %s", upload_id)
        raise HTTPException(
            status_code=503,
            detail={
                "message": (
                    "Falha ao gravar os dados no banco. "
                    "Os arquivos foram preservados para nova tentativa."
                ),
                "upload_id": str(upload_id),
            },
        ) from exc

    if progress_callback:
        progress_callback(100, "Finalizando a importacao e limpando os arquivos.")
    for path in staging_dir.iterdir():
        if path.is_file():
            path.unlink()
    staging_dir.rmdir()
    message = (
        f"Importacao concluida. {len(file_names)} arquivo(s) processado(s) "
        f"e removido(s). Linhas lidas: "
        f"{_format_count(etl_result.total_rows_read)} no total "
        f"(producao: {_format_count(etl_result.production_rows_read)}, "
        f"custos: {_format_count(etl_result.cost_rows_read)}, "
        f"CEPEA: {_format_count(etl_result.cepea_rows_read)}). "
        f"Registros gravados/atualizados no banco: "
        f"{_format_count(etl_result.total_database_rows_written)} "
        f"(producao: {_format_count(etl_result.production_rows_written)}, "
        f"precos: {_format_count(etl_result.price_rows_written)}, "
        f"custos: {_format_count(etl_result.cost_rows_written)}; "
        f"CEPEA: {_format_count(etl_result.cepea_rows_inserted)} novos inseridos)."
    )
    return {
        "message": message,
        "files": file_names,
        "rows_read": etl_result.total_rows_read,
        "database_rows_written": etl_result.total_database_rows_written,
        "counts": {
            "production_rows_read": etl_result.production_rows_read,
            "cost_rows_read": etl_result.cost_rows_read,
            "cepea_rows_read": etl_result.cepea_rows_read,
            "production_rows_written": etl_result.production_rows_written,
            "price_rows_written": etl_result.price_rows_written,
            "cost_rows_written": etl_result.cost_rows_written,
            "cepea_rows_inserted": etl_result.cepea_rows_inserted,
        },
    }


def _require_property(
    connection: Connection,
    property_id: UUID,
    user_id: UUID | None = None,
) -> None:
    ownership = "" if user_id is None else """
            AND EXISTS (
                SELECT 1 FROM usuario_propriedade up
                WHERE up.id_propriedade = propriedade.id_propriedade
                  AND up.id_usuario = :user_id
            )
    """
    statement = text(f"""
            SELECT 1
            FROM propriedade
            WHERE id_propriedade = :property_id
            {ownership}
        """).bindparams(bindparam("property_id", type_=Uuid(as_uuid=True)))
    if user_id is not None:
        statement = statement.bindparams(bindparam("user_id", type_=Uuid(as_uuid=True)))
    exists = connection.execute(
        statement,
        {"property_id": property_id, **({"user_id": user_id} if user_id else {})},
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(status_code=404, detail="Propriedade nao encontrada.")


def _property_statement(statement: str) -> TextClause:
    return text(statement).bindparams(
        bindparam("property_id", type_=Uuid(as_uuid=True))
    )


def _number(value: object) -> float | None:
    return None if value is None else float(value)


def _property_id_text(value: object) -> str:
    return str(UUID(str(value)))


@app.post("/api/auth/register", status_code=201)
def register(data: RegisterInput, response: Response) -> dict[str, str]:
    import re

    email = data.email.strip().casefold()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(status_code=422, detail="Informe um e-mail valido.")
    with get_engine().begin() as connection:
        exists = connection.execute(text("SELECT 1 FROM usuario WHERE email = :email"), {"email": email}).scalar_one_or_none()
        if exists:
            raise HTTPException(status_code=409, detail="Este e-mail ja possui cadastro.")
        user_id = connection.execute(
            text("INSERT INTO usuario (nome, email, senha_hash) VALUES (:name, :email, :password) RETURNING id_usuario"),
            {"name": data.name.strip(), "email": email, "password": _password_hash(data.password)},
        ).scalar_one()
    response.set_cookie("lactovision_session", _user_session(UUID(str(user_id))), httponly=True, samesite="lax", secure=os.getenv("COOKIE_SECURE", "false").lower() == "true", max_age=60 * 60 * 24 * 7, path="/")
    return {"id": str(user_id), "name": data.name.strip(), "email": email}


@app.post("/api/auth/login")
def login(data: LoginInput, response: Response) -> dict[str, str]:
    email = data.email.strip().casefold()
    with get_engine().connect() as connection:
        user = connection.execute(
            text("SELECT id_usuario, nome, email, senha_hash FROM usuario WHERE email = :email"),
            {"email": email},
        ).mappings().one_or_none()
    if user is None or not _verify_password(data.password, user["senha_hash"]):
        raise HTTPException(status_code=401, detail="E-mail ou senha incorretos.")
    response.set_cookie("lactovision_session", _user_session(UUID(str(user["id_usuario"]))), httponly=True, samesite="lax", secure=os.getenv("COOKIE_SECURE", "false").lower() == "true", max_age=60 * 60 * 24 * 7, path="/")
    return {"id": str(user["id_usuario"]), "name": user["nome"], "email": user["email"]}


@app.get("/api/auth/me")
def current_user(lactovision_session: Annotated[str | None, Cookie()] = None) -> dict[str, object]:
    user_id = _authenticated_user(lactovision_session)
    with get_engine().connect() as connection:
        user = connection.execute(text("SELECT id_usuario, nome, email FROM usuario WHERE id_usuario = :id"), {"id": user_id}).mappings().one_or_none()
        if user is None:
            raise HTTPException(status_code=401, detail="Usuario nao encontrado.")
    return {"id": str(user["id_usuario"]), "name": user["nome"], "email": user["email"]}


@app.post("/api/auth/logout", status_code=204)
def logout(response: Response) -> Response:
    response.delete_cookie("lactovision_session", path="/")
    response.status_code = 204
    return response


@app.post("/api/auth/change-password")
def change_password(
    data: ChangePasswordInput,
    lactovision_session: Annotated[str | None, Cookie()] = None,
) -> dict[str, str]:
    user_id = _authenticated_user(lactovision_session)
    with get_engine().begin() as connection:
        user = connection.execute(text("""
            SELECT senha_hash FROM usuario WHERE id_usuario = :id
        """).bindparams(bindparam("id", type_=Uuid(as_uuid=True))), {"id": user_id}).mappings().one_or_none()
        if user is None or not _verify_password(data.current_password, user["senha_hash"]):
            raise HTTPException(status_code=400, detail="A senha atual esta incorreta.")
        connection.execute(text("""
            UPDATE usuario SET senha_hash = :password WHERE id_usuario = :id
        """).bindparams(bindparam("id", type_=Uuid(as_uuid=True))), {
            "id": user_id, "password": _password_hash(data.new_password),
        })
    return {"message": "Senha alterada com sucesso."}


def _replace_property_users(connection: Connection, property_id: UUID, user_ids: list[UUID]) -> None:
    unique_ids = list(dict.fromkeys(user_ids))
    bind_ids = text("SELECT id_usuario FROM usuario WHERE id_usuario = :id").bindparams(
        bindparam("id", type_=Uuid(as_uuid=True))
    )
    for user_id in unique_ids:
        if connection.execute(bind_ids, {"id": user_id}).scalar_one_or_none() is None:
            raise HTTPException(status_code=422, detail=f"Usuario {user_id} nao encontrado.")
    delete_links = text("DELETE FROM usuario_propriedade WHERE id_propriedade = :id").bindparams(
        bindparam("id", type_=Uuid(as_uuid=True))
    )
    connection.execute(delete_links, {"id": property_id})
    insert_link = text("""
        INSERT INTO usuario_propriedade (id_usuario, id_propriedade)
        VALUES (:user_id, :property_id)
        ON CONFLICT (id_usuario, id_propriedade) DO NOTHING
    """).bindparams(
        bindparam("user_id", type_=Uuid(as_uuid=True)),
        bindparam("property_id", type_=Uuid(as_uuid=True)),
    )
    for user_id in unique_ids:
        connection.execute(insert_link, {"user_id": user_id, "property_id": property_id})


@app.get("/api/admin/users")
def admin_users(lactovision_session: Annotated[str | None, Cookie()] = None) -> list[dict[str, str]]:
    _authenticated_user(lactovision_session)
    with get_engine().connect() as connection:
        rows = connection.execute(text("""
            SELECT id_usuario, nome, email FROM usuario ORDER BY nome, email
        """)).mappings()
        return [{"id": str(row["id_usuario"]), "name": row["nome"], "email": row["email"]} for row in rows]


@app.get("/api/admin/properties")
def admin_properties(lactovision_session: Annotated[str | None, Cookie()] = None) -> list[dict[str, object]]:
    _authenticated_user(lactovision_session)
    with get_engine().connect() as connection:
        rows = connection.execute(text("""
            SELECT p.id_propriedade, p.endereco, p.cidade, p.estado, p.qtd_vacas,
                   up.id_usuario
            FROM propriedade p
            LEFT JOIN usuario_propriedade up ON up.id_propriedade = p.id_propriedade
            ORDER BY p.cidade, p.estado, p.id_propriedade
        """)).mappings()
        result: dict[str, dict[str, object]] = {}
        for row in rows:
            property_id = str(row["id_propriedade"])
            if property_id not in result:
                result[property_id] = {
                    "id": property_id, "address": row["endereco"], "city": row["cidade"],
                    "state": row["estado"], "cows": row["qtd_vacas"], "user_ids": [],
                }
            if row["id_usuario"] is not None:
                result[property_id]["user_ids"].append(str(row["id_usuario"]))
        return list(result.values())


@app.post("/api/admin/properties", status_code=201)
def admin_create_property(
    data: AdminPropertyInput,
    lactovision_session: Annotated[str | None, Cookie()] = None,
) -> dict[str, str]:
    _authenticated_user(lactovision_session)
    with get_engine().begin() as connection:
        property_id = connection.execute(text("""
            INSERT INTO propriedade (endereco, cidade, estado, qtd_vacas)
            VALUES (:address, :city, :state, :cows)
            RETURNING id_propriedade
        """), {
            "address": data.address.strip(), "city": data.city.strip(),
            "state": data.state.strip(), "cows": data.cows,
        }).scalar_one()
        _replace_property_users(connection, UUID(str(property_id)), data.user_ids)
    return {"id": str(property_id), "message": "Propriedade cadastrada."}


@app.put("/api/admin/properties/{property_id}/users")
def admin_set_property_users(
    property_id: UUID,
    data: AdminPropertyUsersInput,
    lactovision_session: Annotated[str | None, Cookie()] = None,
) -> dict[str, object]:
    _authenticated_user(lactovision_session)
    with get_engine().begin() as connection:
        exists = connection.execute(text("""
            SELECT 1 FROM propriedade WHERE id_propriedade = :id
        """).bindparams(bindparam("id", type_=Uuid(as_uuid=True))), {"id": property_id}).scalar_one_or_none()
        if exists is None:
            raise HTTPException(status_code=404, detail="Propriedade nao encontrada.")
        _replace_property_users(connection, property_id, data.user_ids)
    return {"id": str(property_id), "user_ids": [str(user_id) for user_id in dict.fromkeys(data.user_ids)]}


@app.get("/api/properties")
def list_properties(lactovision_session: Annotated[str | None, Cookie()] = None) -> list[dict[str, object]]:
    user_id = _authenticated_user(lactovision_session)
    with get_engine().connect() as connection:
        rows = connection.execute(
            text("""
                SELECT p.id_propriedade, p.cidade, p.estado, p.endereco
                FROM propriedade p
                JOIN usuario_propriedade up ON up.id_propriedade = p.id_propriedade
                WHERE up.id_usuario = :user_id
                ORDER BY p.cidade, p.estado, p.id_propriedade
            """), {"user_id": user_id}
        ).mappings()
        return [
            {
                "id": _property_id_text(row["id_propriedade"]),
                "city": row["cidade"],
                "state": row["estado"],
                "address": row["endereco"],
            }
            for row in rows
        ]


@app.get("/api/properties/{property_id}/dashboard")
def get_dashboard(property_id: UUID, lactovision_session: Annotated[str | None, Cookie()] = None) -> dict[str, object]:
    user_id = _authenticated_user(lactovision_session)
    with get_engine().connect() as connection:
        property_row = connection.execute(text("""
                SELECT p.id_propriedade, p.cidade, p.estado, p.endereco
                FROM propriedade p
                JOIN usuario_propriedade up ON up.id_propriedade = p.id_propriedade
                WHERE p.id_propriedade = :property_id AND up.id_usuario = :user_id
            """).bindparams(
                bindparam("property_id", type_=Uuid(as_uuid=True)),
                bindparam("user_id", type_=Uuid(as_uuid=True)),
            ),
            {"property_id": property_id, "user_id": user_id},
        ).mappings().one_or_none()
        if property_row is None:
            raise HTTPException(status_code=404, detail="Propriedade nao encontrada.")

        rows = connection.execute(
            _property_statement("""
                WITH periods AS (
                    SELECT ano, mes
                    FROM producao
                    WHERE id_propriedade = :property_id
                    UNION
                    SELECT ano, mes
                    FROM preco
                    WHERE id_propriedade = :property_id
                    UNION
                    SELECT ano, mes
                    FROM custo
                    WHERE id_propriedade = :property_id
                )
                SELECT
                    periods.ano,
                    periods.mes,
                    producao.volume_litros,
                    producao.n_vacas_lactacao,
                    COALESCE(producao.previsao, 0) AS previsao,
                    preco.preco_litro_propriedade,
                    preco.valor_total_pago,
                    preco.preco_cepea_estado,
                    preco.preco_cepea_brasil,
                    custo.custo_racao,
                    custo.custo_veterinario,
                    custo.custo_outros_insumos,
                    custo.custo_energia,
                    custo.custo_mao_de_obra,
                    custo.custo_total,
                    producao.id_producao IS NOT NULL
                        AND producao.previsao = 0 AS has_production,
                    producao.id_producao IS NOT NULL
                        AND producao.previsao = 1 AS has_prediction,
                    preco.id_preco_mes IS NOT NULL AS has_price,
                    custo.id_custo IS NOT NULL
                        AND custo.previsao = 0 AS has_cost,
                    custo.id_custo IS NOT NULL
                        AND custo.previsao = 1 AS has_cost_prediction
                FROM periods
                LEFT JOIN producao
                    ON producao.id_propriedade = :property_id
                    AND producao.ano = periods.ano
                    AND producao.mes = periods.mes
                LEFT JOIN preco
                    ON preco.id_propriedade = :property_id
                    AND preco.ano = periods.ano
                    AND preco.mes = periods.mes
                LEFT JOIN custo
                    ON custo.id_propriedade = :property_id
                    AND custo.ano = periods.ano
                    AND custo.mes = periods.mes
                ORDER BY periods.ano, periods.mes
            """),
            {"property_id": property_id},
        ).mappings()

        months = []
        number_columns = (
            "volume_litros",
            "preco_litro_propriedade",
            "valor_total_pago",
            "preco_cepea_estado",
            "preco_cepea_brasil",
            "custo_racao",
            "custo_veterinario",
            "custo_outros_insumos",
            "custo_energia",
            "custo_mao_de_obra",
            "custo_total",
        )
        for row in rows:
            month = {
                "year": row["ano"],
                "month": row["mes"],
                "lactating_cows": row["n_vacas_lactacao"],
                "has_production": bool(row["has_production"]),
                "has_prediction": bool(row["has_prediction"]),
                "has_price": bool(row["has_price"]),
                "has_cost": bool(row["has_cost"]),
                "has_cost_prediction": bool(row["has_cost_prediction"]),
            }
            month.update(
                {column: _number(row[column]) for column in number_columns}
            )
            months.append(month)

        cepea_sc_rows = connection.execute(
            text("""
                SELECT ano, mes, preco_medio, previsao
                FROM preco_cepea_mensal
                WHERE estado = 'sc'
                ORDER BY ano, mes
            """)
        ).mappings()
        cepea_sc = [
            {
                "year": row["ano"],
                "month": row["mes"],
                "price": _number(row["preco_medio"]),
                "prediction": bool(row["previsao"]),
            }
            for row in cepea_sc_rows
        ]

    return {
        "property": {
            "id": _property_id_text(property_row["id_propriedade"]),
            "city": property_row["cidade"],
            "state": property_row["estado"],
            "address": property_row["endereco"],
        },
        "months": months,
        "cepea_sc": cepea_sc,
    }


@app.put("/api/properties/{property_id}/production/{year}/{month}")
def save_production(
    property_id: UUID,
    year: Annotated[int, PathParam(ge=1, le=9999)],
    month: Annotated[int, PathParam(ge=1, le=12)],
    record: ProductionInput,
    lactovision_session: Annotated[str | None, Cookie()] = None,
) -> dict[str, str]:
    user_id = _authenticated_user(lactovision_session)
    with get_engine().begin() as connection:
        _require_property(connection, property_id, user_id)
        connection.execute(
            _property_statement("""
                INSERT INTO producao (
                    id_propriedade, ano, mes, volume_litros, n_vacas_lactacao,
                    previsao
                )
                VALUES (
                    :property_id, :year, :month, :liters, :lactating_cows, 0
                )
                ON CONFLICT (id_propriedade, ano, mes)
                DO UPDATE SET
                    volume_litros = EXCLUDED.volume_litros,
                    n_vacas_lactacao = EXCLUDED.n_vacas_lactacao,
                    previsao = 0
            """),
            {
                "property_id": property_id,
                "year": year,
                "month": month,
                "liters": record.liters,
                "lactating_cows": record.lactating_cows,
            },
        )
        connection.execute(
            _property_statement("""
                INSERT INTO preco (
                    id_propriedade, ano, mes,
                    preco_litro_propriedade, valor_total_pago
                )
                VALUES (
                    :property_id, :year, :month, :unit_price, :total_paid
                )
                ON CONFLICT (id_propriedade, ano, mes)
                DO UPDATE SET
                    preco_litro_propriedade = EXCLUDED.preco_litro_propriedade,
                    valor_total_pago = EXCLUDED.valor_total_pago
            """),
            {
                "property_id": property_id,
                "year": year,
                "month": month,
                "unit_price": record.unit_price,
                "total_paid": record.total_paid,
            },
        )
    return {"message": "Producao salva."}


@app.put("/api/properties/{property_id}/costs/{year}/{month}")
def save_costs(
    property_id: UUID,
    year: Annotated[int, PathParam(ge=1, le=9999)],
    month: Annotated[int, PathParam(ge=1, le=12)],
    record: CostInput,
    lactovision_session: Annotated[str | None, Cookie()] = None,
) -> dict[str, str]:
    user_id = _authenticated_user(lactovision_session)
    values = record.model_dump()
    if all(value is None for value in values.values()):
        raise HTTPException(
            status_code=422,
            detail="Informe ao menos uma categoria de custo.",
        )

    with get_engine().begin() as connection:
        _require_property(connection, property_id, user_id)
        connection.execute(
            _property_statement("""
                INSERT INTO custo (
                    id_propriedade, ano, mes, custo_racao, custo_veterinario,
                    custo_outros_insumos, custo_energia, custo_mao_de_obra,
                    custo_total, previsao
                )
                VALUES (
                    :property_id, :year, :month, :feed, :veterinarian,
                    :other_inputs, :energy, :labor,
                    COALESCE(:feed, 0) + COALESCE(:veterinarian, 0) +
                    COALESCE(:other_inputs, 0) + COALESCE(:energy, 0) +
                    COALESCE(:labor, 0), 0
                )
                ON CONFLICT (id_propriedade, ano, mes)
                DO UPDATE SET
                    custo_racao = EXCLUDED.custo_racao,
                    custo_veterinario = EXCLUDED.custo_veterinario,
                    custo_outros_insumos = EXCLUDED.custo_outros_insumos,
                    custo_energia = EXCLUDED.custo_energia,
                    custo_mao_de_obra = EXCLUDED.custo_mao_de_obra,
                    custo_total = EXCLUDED.custo_total,
                    previsao = 0
            """),
            {
                "property_id": property_id,
                "year": year,
                "month": month,
                **values,
            },
        )
    return {"message": "Custos salvos."}


@app.post("/api/properties/{property_id}/uploads", status_code=202)
def upload_files(
    property_id: UUID,
    background_tasks: BackgroundTasks,
    files: Annotated[
        list[UploadFile],
        File(description="Arquivos de producao, custos ou CEPEA"),
    ],
    lactovision_session: Annotated[str | None, Cookie()] = None,
) -> dict[str, object]:
    user_id = _authenticated_user(lactovision_session)
    classified = _validate_upload_set(files)
    engine = get_engine()
    with engine.connect() as connection:
        _require_property(connection, property_id, user_id)

    data_dir = ROOT_DIR / "dados"
    uploads_dir = data_dir / ".uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    upload_id = uuid4()
    staging_dir = uploads_dir / str(upload_id)
    staging_dir.mkdir()
    try:
        for upload, _ in classified:
            target = staging_dir / (upload.filename or "")
            size = 0
            with target.open("xb") as output:
                while chunk := upload.file.read(64 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=f"{upload.filename} excede o limite de 20 MB.",
                        )
                    output.write(chunk)
            if size == 0:
                raise HTTPException(
                    status_code=422,
                    detail=f"{upload.filename} esta vazio.",
                )
    except (HTTPException, OSError):
        shutil.rmtree(staging_dir)
        raise

    _create_upload_job(property_id, upload_id)
    background_tasks.add_task(
        _run_upload_job,
        property_id,
        upload_id,
        staging_dir,
    )
    return {
        "upload_id": str(upload_id),
        "status": "queued",
        "progress": 25,
    }


@app.get("/api/properties/{property_id}/uploads/{upload_id}")
def upload_status(property_id: UUID, upload_id: UUID, lactovision_session: Annotated[str | None, Cookie()] = None) -> dict[str, object]:
    user_id = _authenticated_user(lactovision_session)
    with get_engine().connect() as connection:
        _require_property(connection, property_id, user_id)
    return _upload_job_snapshot(property_id, upload_id)


@app.post(
    "/api/properties/{property_id}/uploads/{upload_id}/process",
    status_code=202,
)
def retry_upload(
    property_id: UUID,
    upload_id: UUID,
    background_tasks: BackgroundTasks,
    lactovision_session: Annotated[str | None, Cookie()] = None,
) -> dict[str, object]:
    user_id = _authenticated_user(lactovision_session)
    with get_engine().connect() as connection:
        _require_property(connection, property_id, user_id)
    staging_dir = ROOT_DIR / "dados" / ".uploads" / str(upload_id)
    if not staging_dir.is_dir():
        raise HTTPException(status_code=404, detail="Upload pendente nao encontrado.")
    with _upload_jobs_lock:
        job = _upload_jobs.get(upload_id)
        if job is not None and job.property_id != property_id:
            raise HTTPException(status_code=404, detail="Upload nao encontrado.")
        if job is not None and job.status in {"queued", "running"}:
            raise HTTPException(
                status_code=409,
                detail="A importacao desse envio ainda esta em andamento.",
            )
        _upload_jobs[upload_id] = UploadJob(
            property_id=property_id,
            status="queued",
            progress=25,
            logs=["Nova tentativa de importacao solicitada."],
            message="Nova tentativa de importacao solicitada.",
        )
    background_tasks.add_task(
        _run_upload_job,
        property_id,
        upload_id,
        staging_dir,
    )
    return {
        "upload_id": str(upload_id),
        "status": "queued",
        "progress": 25,
    }


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def dashboard_page() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html", media_type="text/html")


@app.get("/admin", include_in_schema=False)
def admin_page() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html", media_type="text/html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(
        WEB_DIR / "favicon.ico",
        media_type="image/x-icon",
        headers={"Cache-Control": "no-cache"},
    )
