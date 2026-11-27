
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Thread

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, Response as RawResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.db import pool
from app.errors import (
    APIError,
    api_error_handler,
    validation_error_handler,
    http_error_handler,
    internal_error_handler,
)
from app.ids import new_id
from app.services.dependencies import api_auth
from app.services.generations import (
    create_generation,
    cancel_generation,
    list_generations,
)
from app.services.keys import (
    create_key,
    list_keys,
    revoke_key,
    rotate_key,
)
from app.services.storage import get_storage
from app.services.worker import run_workers
from app.services.webhook_delivery import run_webhook_worker
from app.services.user_auth import (
    signup,
    verify_email,
    login,
    logout,
    get_current_user,
)


SESSION_COOKIE = "sv_session"
SESSION_MAX_AGE = 7 * 24 * 60 * 60

DASHBOARD_FILE = Path(__file__).parent / "static" / "index.html"


def secure_cookie():
    return settings.public_base_url.lower().startswith("https://")


@asynccontextmanager
async def lifespan(app: FastAPI):
    worker_stop, worker_threads = run_workers()

    webhook_thread = Thread(
        target=run_webhook_worker,
        args=(worker_stop,),
        name="soundverse-webhook-worker",
        daemon=True
    )
    webhook_thread.start()

    yield

    worker_stop.set()

    for thread in worker_threads:
        thread.join(timeout=5)

    webhook_thread.join(timeout=5)


app = FastAPI(
    title="Soundverse API",
    description="Developer API for AI music generation.",
    version="1.0.0",
    lifespan=lifespan
)


app.add_exception_handler(APIError, api_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
app.add_exception_handler(StarletteHTTPException, http_error_handler)
app.add_exception_handler(Exception, internal_error_handler)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request.state.request_id = new_id("req")
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    return response


@app.get("/", include_in_schema=False)
@app.get("/verify-email", include_in_schema=False)
def dashboard():
    return FileResponse(DASHBOARD_FILE)


# Request models

class SignupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=1, max_length=500)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class CreateKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    mode: str
    scopes: list[str] = Field(min_length=1)


class KeyActionRequest(BaseModel):
    grace_seconds: int = Field(default=86400, ge=0, le=604800)


class GenerationRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=10000)
    duration_sec: int = Field(ge=1, le=3600)
    license: str = "royalty_free"
    instrumental: bool = False
    metadata: dict = Field(default_factory=dict)


# Health

@app.get("/health")
def health():
    return {"status": "ok"}


# Browser dashboard authentication

@app.post("/v1/auth/signup", status_code=201)
def signup_endpoint(body: SignupRequest):
    return signup(
        name=body.name,
        email=body.email,
        password=body.password
    )


@app.post("/v1/auth/verify-email")
def verify_email_endpoint(body: VerifyEmailRequest):
    return verify_email(body.token)


@app.post("/v1/auth/login")
def login_endpoint(body: LoginRequest, response: Response):
    result = login(
        email=body.email,
        password=body.password
    )

    session_token = result.pop("session_token")

    response.set_cookie(
        key=SESSION_COOKIE,
        value=session_token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=secure_cookie(),
        samesite="lax",
        path="/"
    )

    return result


@app.post("/v1/auth/logout")
def logout_endpoint(
    request: Request,
    response: Response
):
    session_token = request.cookies.get(SESSION_COOKIE)

    result = logout(session_token)

    response.delete_cookie(
        key=SESSION_COOKIE,
        httponly=True,
        secure=secure_cookie(),
        samesite="lax",
        path="/"
    )

    return result


@app.get("/v1/auth/me")
def current_user_endpoint(request: Request):
    session_token = request.cookies.get(SESSION_COOKIE)
    return get_current_user(session_token)


# Dashboard API key management

@app.get("/v1/keys")
def get_api_keys(request: Request):
    user = get_current_user(
        request.cookies.get(SESSION_COOKIE)
    )

    return list_keys(user["account_id"])


@app.post("/v1/keys", status_code=201)
def create_api_key_endpoint(
    body: CreateKeyRequest,
    request: Request
):
    user = get_current_user(
        request.cookies.get(SESSION_COOKIE)
    )

    allowed_scopes = {
        "generations:write",
        "generations:read"
    }

    if not set(body.scopes).issubset(allowed_scopes):
        raise APIError(
            422,
            "invalid_request_error",
            "invalid_scopes",
            "One or more scopes are invalid."
        )

    return create_key(
        account_id=user["account_id"],
        name=body.name,
        mode=body.mode,
        scopes=body.scopes,
        created_by=user["user_id"]
    )


@app.post("/v1/keys/{key_id}/revoke")
def revoke_api_key_endpoint(
    key_id: str,
    request: Request
):
    user = get_current_user(
        request.cookies.get(SESSION_COOKIE)
    )

    return revoke_key(
        account_id=user["account_id"],
        key_id=key_id,
        user_id=user["user_id"]
    )


@app.post("/v1/keys/{key_id}/rotate")
def rotate_api_key_endpoint(
    key_id: str,
    request: Request,
    body: KeyActionRequest = KeyActionRequest()
):
    user = get_current_user(
        request.cookies.get(SESSION_COOKIE)
    )

    return rotate_key(
        account_id=user["account_id"],
        key_id=key_id,
        user_id=user["user_id"],
        grace_seconds=body.grace_seconds
    )


# Developer API: API-key authentication

@app.post("/v1/generations", status_code=202)
def submit_generation(
    body: GenerationRequest,
    context: dict = Depends(
        api_auth(required_scope="generations:write")
    ),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key"
    )
):
    return create_generation(
        context=context,
        prompt=body.prompt,
        duration_sec=body.duration_sec,
        license=body.license,
        instrumental=body.instrumental,
        metadata=body.metadata,
        idempotency_key=idempotency_key
    )


@app.get("/v1/generations")
def get_generations(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    context: dict = Depends(
        api_auth(required_scope="generations:read", poll=True)
    )
):
    return list_generations(
        context=context,
        limit=limit,
        offset=offset
    )


@app.get("/v1/generations/{generation_id}")
def get_generation(
    generation_id: str,
    context: dict = Depends(
        api_auth(required_scope="generations:read", poll=True)
    )
):
    with pool().connection() as conn:
        job = conn.execute(
            """
            SELECT
                id,
                status,
                duration_sec,
                license,
                instrumental,
                credits_charged,
                model,
                output_key,
                output_duration_sec,
                output_format,
                error_code,
                created_at,
                started_at,
                completed_at
            FROM jobs
            WHERE id = %s
              AND account_id = %s
            """,
            (generation_id, context["account_id"])
        ).fetchone()

    if not job:
        raise APIError(
            404,
            "resource_error",
            "generation_not_found",
            "Generation not found."
        )

    result = {
        "id": job["id"],
        "status": job["status"],
        "duration_sec": job["duration_sec"],
        "license": job["license"],
        "instrumental": job["instrumental"],
        "credits_charged": job["credits_charged"],
        "model": job["model"],
        "output_duration_sec": job["output_duration_sec"],
        "output_format": job["output_format"],
        "created_at": job["created_at"],
        "started_at": job["started_at"],
        "completed_at": job["completed_at"]
    }

    if job["status"] == "succeeded" and job["output_key"]:
        result["download_url"] = get_storage().signed_url(
            job["output_key"]
        )

    if job["status"] == "failed":
        result["error"] = {
            "code": job["error_code"],
            "message": "Generation failed."
        }

    return result


@app.post("/v1/generations/{generation_id}/cancel")
def cancel_generation_endpoint(
    generation_id: str,
    context: dict = Depends(
        api_auth(required_scope="generations:write")
    )
):
    return cancel_generation(
        context=context,
        job_id=generation_id
    )


# Signed audio downloads

@app.get("/files/{key}")
def download_file(
    key: str,
    expires: int = Query(...),
    signature: str = Query(...)
):
    storage = get_storage()

    try:
        audio = storage.read(key, expires, signature)
    except ValueError:
        raise APIError(
            403,
            "permission_error",
            "invalid_download_signature",
            "The download URL is invalid or expired."
        )
    except FileNotFoundError:
        raise APIError(
            404,
            "resource_error",
            "file_not_found",
            "The requested audio file was not found."
        )

    extension = key.rsplit(".", 1)[-1].lower()

    media_types = {
        "wav": "audio/wav",
        "mp3": "audio/mpeg",
        "ogg": "audio/ogg",
        "flac": "audio/flac"
    }

    media_type = media_types.get(
        extension,
        "application/octet-stream"
    )

    return RawResponse(
        content=audio,
        media_type=media_type,
        headers={
            "Content-Disposition": f'inline; filename="{key}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff"
        }
    )
