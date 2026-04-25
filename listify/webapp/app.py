"""
FastAPI application exposing listify functionality.
"""
from __future__ import annotations

import hmac
import logging
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse

from ..config import get_settings
from ..logging_conf import get_correlation_id, set_correlation_id
from ..security import RateLimiter, is_local_host, sanitize_tags, sanitize_text, validate_http_url, validate_image_bytes
from ..services.ai import generate_description
from ..services.media_uploader import MediaUploader

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent
RATE_LIMITER = RateLimiter()
SECURE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "img-src 'self' data: blob:; "
        "style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; "
        "base-uri 'none'; "
        "frame-ancestors 'none'; "
        "form-action 'self'"
    ),
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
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
        for header, value in SECURE_HEADERS.items():
            response.headers.setdefault(header, value)
        return response

    @app.get("/")
    async def ui():
        return FileResponse(BASE_DIR / "static" / "describe.html", media_type="text/html")

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.post("/upload")
    async def upload_media(files: list[UploadFile] = File(...)):
        settings = get_settings()
        if not files:
            raise HTTPException(status_code=400, detail="At least one file is required.")
        if len(files) > settings.LISTIFY_MAX_UPLOAD_FILES:
            raise HTTPException(
                status_code=400,
                detail=f"No more than {settings.LISTIFY_MAX_UPLOAD_FILES} files may be uploaded at once.",
            )

        try:
            payloads = []
            for file in files:
                payloads.append((file.filename or "upload", await _read_upload_bytes(file)))
            uploader = MediaUploader()
            stored = uploader.ingest_uploads(payloads)
            return {"media": [str(path) for path in stored]}
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:  # pragma: no cover - runtime guard
            logger.exception("Upload failed")
            raise HTTPException(status_code=500, detail="Upload failed.") from exc

    @app.post("/generate-description")
    async def generate_description_api(
        title: str = Form("Listing"),
        brand: str | None = Form(None),
        condition: str | None = Form(None),
        material: str | None = Form(None),
        tags: str | None = Form(None),
        image: UploadFile | None = File(None),
        image_url: str | None = Form(None),
    ):
        """
        Generate a description using OpenAI if configured; otherwise, a safe stub.
        Accepts either an uploaded image or image_url; tags are comma-separated.
        """
        settings = get_settings()
        has_upload = image is not None
        has_url = bool(image_url and image_url.strip())
        if has_upload == has_url:
            raise HTTPException(status_code=400, detail="Provide exactly one of image or image_url.")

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
    if request.method == "OPTIONS" or request.url.path == "/health":
        return None

    settings = get_settings()
    client_host = request.client.host if request.client else None
    if is_local_host(client_host):
        return None

    if not settings.LISTIFY_API_TOKEN:
        return 403, "Remote access is disabled by default."

    provided = _extract_api_token(request)
    if not provided or not hmac.compare_digest(provided, settings.LISTIFY_API_TOKEN):
        return 401, "Authentication required."
    return None


def _apply_rate_limit(request: Request) -> JSONResponse | None:
    limits = {
        "/generate-description": get_settings().LISTIFY_RATE_LIMIT_GENERATIONS_PER_WINDOW,
        "/upload": get_settings().LISTIFY_RATE_LIMIT_UPLOADS_PER_WINDOW,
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
    for header, value in SECURE_HEADERS.items():
        response.headers.setdefault(header, value)
    return response


app = create_app()
