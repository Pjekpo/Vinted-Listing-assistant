"""
FastAPI application exposing listify functionality.
"""
from __future__ import annotations

import hmac
import logging
import os
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..config import get_settings
from ..logging_conf import get_correlation_id, set_correlation_id
from ..security import RateLimiter, is_local_host, sanitize_tags, sanitize_text, validate_http_url, validate_image_bytes
from ..services.ai import generate_description
from ..services.jobs import CreateJobRequest, SqsJobQueue, create_job, get_job_status, process_inline
from ..services.media_processing import prepare_image, upload_key_for
from ..services.storage import MediaNotFoundError, get_store, new_upload_key, validate_media_key

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent
RATE_LIMITER = RateLimiter()
UI_PATHS = {"/"}
PUBLIC_PATHS = {"/health"}


class PresignFile(BaseModel):
    filename: str = Field(default="upload", max_length=200)
    content_type: str = Field(max_length=100)


class PresignRequest(BaseModel):
    files: list[PresignFile] = Field(min_length=1)


BASE_CSP = (
    "default-src 'self'; "
    "img-src 'self' data: blob:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)
SECURE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": BASE_CSP,
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def _security_headers() -> dict[str, str]:
    """
    Secure headers for every response. With S3 storage the browser uploads photos
    straight to the media bucket, so that one bucket origin is added to connect-src.
    """
    settings = get_settings()
    connect_sources = ["'self'"]
    if settings.LISTIFY_STORAGE_BACKEND == "s3" and settings.LISTIFY_S3_BUCKET:
        bucket = settings.LISTIFY_S3_BUCKET
        region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
        if region:
            connect_sources.append(f"https://{bucket}.s3.{region}.amazonaws.com")
        connect_sources.append(f"https://{bucket}.s3.amazonaws.com")
    return {
        **SECURE_HEADERS,
        "Content-Security-Policy": f"{BASE_CSP}; connect-src {' '.join(connect_sources)}",
    }


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Listify Web API",
        version="0.1.0",
        docs_url="/docs" if settings.LISTIFY_ENABLE_DOCS else None,
        openapi_url="/openapi.json" if settings.LISTIFY_ENABLE_DOCS else None,
        redoc_url="/redoc" if settings.LISTIFY_ENABLE_DOCS else None,
    )

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=settings.LISTIFY_ALLOWED_HOSTS or ["127.0.0.1", "localhost"],
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.LISTIFY_ALLOWED_ORIGINS,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
        allow_credentials=False,
        max_age=600,
    )

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        set_correlation_id()
        auth_error = _authorize_request(request)
        if auth_error is not None:
            return _json_error(*auth_error)

        rate_limit_error = _apply_rate_limit(request)
        if rate_limit_error is not None:
            return rate_limit_error

        response = await call_next(request)
        response.headers["X-Correlation-ID"] = get_correlation_id()
        for header, value in _security_headers().items():
            response.headers.setdefault(header, value)
        return response

    @app.get("/")
    async def ui():
        return FileResponse(BASE_DIR / "static" / "describe.html", media_type="text/html")

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/config")
    async def client_config():
        """Non-secret settings the browser UI needs to pick an upload flow."""
        settings = get_settings()
        return {
            "storage": settings.LISTIFY_STORAGE_BACKEND,
            "queue": settings.LISTIFY_QUEUE_BACKEND,
            "max_upload_bytes": (
                settings.LISTIFY_MAX_PRESIGNED_UPLOAD_BYTES
                if settings.LISTIFY_STORAGE_BACKEND == "s3"
                else settings.LISTIFY_MAX_UPLOAD_BYTES
            ),
            "max_batch_items": settings.LISTIFY_MAX_BATCH_ITEMS,
        }

    @app.post("/upload")
    async def upload_media(files: list[UploadFile] = File(...)):
        """Upload photos through the API. They are cleaned (EXIF stripped, resized) and stored."""
        settings = get_settings()
        if not files:
            raise HTTPException(status_code=400, detail="At least one file is required.")
        if len(files) > settings.LISTIFY_MAX_UPLOAD_FILES:
            raise HTTPException(
                status_code=400,
                detail=f"No more than {settings.LISTIFY_MAX_UPLOAD_FILES} files may be uploaded at once.",
            )

        try:
            store = get_store(settings)
            keys = []
            for file in files:
                original = await _read_upload_bytes(file)
                prepared = prepare_image(original, max_bytes=settings.LISTIFY_MAX_UPLOAD_BYTES)
                key = upload_key_for(file.filename or "upload", original, prepared)
                store.put_bytes(key, prepared.data, content_type=prepared.content_type)
                keys.append(key)
            return {"media": keys}
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover - runtime guard
            logger.exception("Upload failed")
            raise HTTPException(status_code=500, detail="Upload failed.") from exc

    @app.post("/uploads/presign")
    async def presign_uploads(payload: PresignRequest):
        """
        Return presigned S3 POST forms so the browser uploads photos straight to S3.
        Each form is locked to one key, one content type and the size limit.
        """
        settings = get_settings()
        if settings.LISTIFY_STORAGE_BACKEND != "s3":
            raise HTTPException(status_code=400, detail="Direct uploads need S3 storage. Use /upload instead.")
        if len(payload.files) > settings.LISTIFY_MAX_BATCH_ITEMS:
            raise HTTPException(
                status_code=400,
                detail=f"No more than {settings.LISTIFY_MAX_BATCH_ITEMS} files may be uploaded at once.",
            )
        try:
            store = get_store(settings)
            uploads = []
            for file in payload.files:
                content_type = file.content_type.strip().lower()
                key = new_upload_key(content_type)
                form = store.presign_upload(
                    key,
                    content_type=content_type,
                    max_bytes=settings.LISTIFY_MAX_PRESIGNED_UPLOAD_BYTES,
                    expires_in=settings.LISTIFY_PRESIGN_EXPIRES_SECONDS,
                )
                uploads.append({"filename": file.filename, "media_key": key, "url": form["url"], "fields": form["fields"]})
            return {"uploads": uploads, "expires_in": settings.LISTIFY_PRESIGN_EXPIRES_SECONDS}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover - runtime guard
            logger.exception("Presign failed")
            raise HTTPException(status_code=500, detail="Could not prepare uploads.") from exc

    @app.post("/jobs", status_code=202)
    async def create_listing_job(payload: CreateJobRequest, background_tasks: BackgroundTasks):
        """Queue a batch of uploaded photos for listing generation (one queue message per photo)."""
        settings = get_settings()
        try:
            store = get_store(settings)
            manifest, messages = create_job(payload, store=store, settings=settings)
            if settings.LISTIFY_QUEUE_BACKEND == "sqs":
                SqsJobQueue(settings.LISTIFY_SQS_QUEUE_URL or "").send(messages)
            else:
                background_tasks.add_task(process_inline, messages, store=store, settings=settings)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Job creation failed")
            raise HTTPException(status_code=500, detail="Could not queue the job.") from exc
        logger.info("Job queued with %s item(s)", manifest["total"], extra={"job_id": manifest["job_id"]})
        return {
            "job_id": manifest["job_id"],
            "status": "queued",
            "total": manifest["total"],
            "status_url": f"/jobs/{manifest['job_id']}",
        }

    @app.get("/jobs/{job_id}")
    async def job_status(job_id: str):
        try:
            return get_job_status(job_id, store=get_store(get_settings()))
        except MediaNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Job not found.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/generate-description")
    async def generate_description_api(
        title: str = Form("Listing"),
        brand: str | None = Form(None),
        condition: str | None = Form(None),
        material: str | None = Form(None),
        tags: str | None = Form(None),
        image: UploadFile | None = File(None),
        image_url: str | None = Form(None),
        media_key: str | None = Form(None),
    ):
        """
        Generate a description using OpenAI if configured; otherwise, a safe stub.
        Accepts exactly one of: an uploaded image, an image_url, or the media_key of a
        stored upload. Tags are comma-separated.
        """
        settings = get_settings()
        has_upload = image is not None
        has_url = bool(image_url and image_url.strip())
        has_key = bool(media_key and media_key.strip())
        if sum((has_upload, has_url, has_key)) != 1:
            raise HTTPException(status_code=400, detail="Provide exactly one of image, image_url or media_key.")

        try:
            title_hint = sanitize_text(title, field_name="Title", max_length=80) or ""
            if title_hint.lower() == "listing":
                title_hint = ""
            brand_hint = sanitize_text(brand, field_name="Brand", max_length=80)
            condition_hint = sanitize_text(condition, field_name="Condition", max_length=40)
            material_hint = sanitize_text(material, field_name="Material", max_length=80)
            tag_list = sanitize_tags(tags)

            image_bytes = None
            validated_image_url = None
            if image:
                image_bytes = await _read_upload_bytes(image)
                validate_image_bytes(image_bytes, max_bytes=settings.LISTIFY_MAX_UPLOAD_BYTES)
                if not title_hint:
                    title_hint = _filename_hint(image.filename)
            elif has_key:
                key = validate_media_key((media_key or "").strip())
                stored = get_store(settings).get_bytes(key, max_bytes=settings.LISTIFY_MAX_PRESIGNED_UPLOAD_BYTES)
                image_bytes = prepare_image(stored, max_bytes=settings.LISTIFY_MAX_PRESIGNED_UPLOAD_BYTES).data
            else:
                validated_image_url = validate_http_url(image_url or "")

            if not title_hint:
                title_hint = "Listing item"

            text = generate_description(
                title=title_hint,
                brand=brand_hint,
                condition=condition_hint,
                material=material_hint,
                tags=tag_list,
                image_bytes=image_bytes,
                image_url=validated_image_url,
            )
            return {"description": text}
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            logger.warning("Description generation failed: %s", exc)
            raise HTTPException(status_code=502, detail="Description generation failed.") from exc
        except Exception as exc:
            logger.exception("Unexpected description generation failure")
            raise HTTPException(status_code=500, detail="Description generation failed.") from exc

    return app


def _authorize_request(request: Request) -> tuple[int, str] | None:
    if request.method == "OPTIONS" or request.url.path in PUBLIC_PATHS:
        return None

    settings = get_settings()
    client_host = request.client.host if request.client else None
    if is_local_host(client_host):
        return None

    if not settings.LISTIFY_API_TOKEN:
        return 403, "Remote access is disabled by default."

    # The UI page is static HTML with no data in it; it asks for the token and
    # sends it on every API call.
    if request.method == "GET" and request.url.path in UI_PATHS:
        return None

    provided = _extract_api_token(request)
    if not provided or not hmac.compare_digest(provided, settings.LISTIFY_API_TOKEN):
        return 401, "Authentication required."
    return None


def _apply_rate_limit(request: Request) -> JSONResponse | None:
    limits = {
        "/generate-description": get_settings().LISTIFY_RATE_LIMIT_GENERATIONS_PER_WINDOW,
        "/jobs": get_settings().LISTIFY_RATE_LIMIT_GENERATIONS_PER_WINDOW,
        "/upload": get_settings().LISTIFY_RATE_LIMIT_UPLOADS_PER_WINDOW,
        "/uploads/presign": get_settings().LISTIFY_RATE_LIMIT_UPLOADS_PER_WINDOW,
    }
    limit = limits.get(request.url.path)
    if request.method != "POST" or limit is None:
        return None

    client_host = request.client.host if request.client else "unknown"
    key = f"{request.url.path}:{client_host}"
    allowed, retry_after = RATE_LIMITER.hit(
        key,
        limit=limit,
        window_seconds=get_settings().LISTIFY_RATE_LIMIT_WINDOW_SECONDS,
    )
    if allowed:
        return None
    response = _json_error(429, "Rate limit exceeded.")
    response.headers["Retry-After"] = str(retry_after)
    return response


def _extract_api_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    api_key = request.headers.get("X-API-Key", "").strip()
    return api_key or None


async def _read_upload_bytes(file: UploadFile) -> bytes:
    settings = get_settings()
    if file.content_type and not file.content_type.lower().startswith("image/"):
        raise ValueError("Only image uploads are allowed.")

    max_bytes = settings.LISTIFY_MAX_UPLOAD_BYTES
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError(f"Upload exceeds the {max_bytes} byte limit.")
        chunks.append(chunk)
    if not chunks:
        raise ValueError("Upload is empty.")
    return b"".join(chunks)


def _filename_hint(filename: str | None) -> str:
    hint = sanitize_text(
        (Path(filename or "").stem or "Listing item").replace("_", " ").replace("-", " "),
        field_name="Title",
        max_length=80,
    )
    return hint or "Listing item"


def _json_error(status_code: int, detail: str) -> JSONResponse:
    response = JSONResponse(status_code=status_code, content={"detail": detail})
    response.headers["X-Correlation-ID"] = get_correlation_id()
    for header, value in _security_headers().items():
        response.headers.setdefault(header, value)
    return response


app = create_app()
