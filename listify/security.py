"""
Security helpers for request validation, file handling, and abuse controls.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import threading
import time
import unicodedata
import warnings
from collections import defaultdict, deque
from io import BytesIO
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

from PIL import Image, UnidentifiedImageError
from pydantic import AnyHttpUrl, TypeAdapter, ValidationError

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "BMP"}
FORMAT_EXTENSION_MAP = {
    "BMP": ".bmp",
    "GIF": ".gif",
    "JPEG": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
}
MAX_IMAGE_PIXELS = 40_000_000

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9._-]+")
_HTTP_URL = TypeAdapter(AnyHttpUrl)


def is_local_host(host: str | None) -> bool:
    if not host:
        return False
    normalized = host.strip().lower()
    if normalized in LOCAL_HOSTS:
        return True
    try:
        ip = ipaddress.ip_address(normalized.split("%", 1)[0])
    except ValueError:
        return False
    return ip.is_loopback


def validate_http_url(url: str, *, require_public_host: bool = False) -> str:
    try:
        validated = _HTTP_URL.validate_python(url)
    except ValidationError as exc:
        raise ValueError("Provide a valid http(s) URL.") from exc

    parsed = urlparse(str(validated))
    host = parsed.hostname
    if not host:
        raise ValueError("URL is missing a hostname.")
    if is_local_host(host) or host.endswith(".local"):
        raise ValueError("Local and loopback hosts are not allowed.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip and not ip.is_global:
        raise ValueError("Private or reserved IP addresses are not allowed.")
    if require_public_host:
        _ensure_public_host(host)
    return str(validated)


def sanitize_text(value: str | None, *, field_name: str, max_length: int, allow_empty: bool = True) -> str | None:
    if value is None:
        return None
    normalized = unicodedata.normalize("NFKC", value)
    cleaned = _CONTROL_CHAR_RE.sub("", normalized).strip()
    if not cleaned:
        if allow_empty:
            return None
        raise ValueError(f"{field_name} is required.")
    if len(cleaned) > max_length:
        raise ValueError(f"{field_name} must be {max_length} characters or fewer.")
    return cleaned


def sanitize_tags(raw_tags: str | Iterable[str] | None, *, max_items: int = 10, max_length: int = 40) -> list[str]:
    if raw_tags is None:
        return []
    items = raw_tags.split(",") if isinstance(raw_tags, str) else list(raw_tags)
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in items:
        tag = sanitize_text(raw, field_name="Tag", max_length=max_length)
        if not tag:
            continue
        lowered = tag.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        cleaned.append(tag)
        if len(cleaned) > max_items:
            raise ValueError(f"No more than {max_items} tags are allowed.")
    return cleaned


def sanitize_storage_name(filename: str | None, data: bytes, image_format: str) -> str:
    base_name = Path(filename or "").name
    stem = Path(base_name).stem or "upload"
    safe_stem = _SAFE_TOKEN_RE.sub("-", stem).strip("._-")[:64] or "upload"
    digest = hashlib.sha256(data).hexdigest()[:12]
    suffix = FORMAT_EXTENSION_MAP.get(image_format.upper(), ".img")
    return f"{safe_stem}-{digest}{suffix}"


def validate_image_bytes(data: bytes, *, max_bytes: int) -> str:
    if not data:
        raise ValueError("Upload is empty.")
    if len(data) > max_bytes:
        raise ValueError(f"Upload exceeds the {max_bytes} byte limit.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=sorted(ALLOWED_IMAGE_FORMATS)) as image:
                image.verify()
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=sorted(ALLOWED_IMAGE_FORMATS)) as image:
                width, height = image.size
                image_format = image.format or "JPEG"
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("Image dimensions are too large.") from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ValueError("Unsupported or invalid image upload.") from exc

    if width <= 0 or height <= 0:
        raise ValueError("Image dimensions must be positive.")
    if width * height > MAX_IMAGE_PIXELS:
        raise ValueError("Image dimensions are too large.")
    if image_format.upper() not in ALLOWED_IMAGE_FORMATS:
        raise ValueError("Unsupported image format.")
    return image_format.upper()


def secure_media_target(media_dir: Path, filename: str) -> Path:
    candidate = (media_dir / filename).resolve()
    media_root = media_dir.resolve()
    if candidate.parent != media_root:
        raise ValueError("Invalid upload path.")
    return candidate


def _ensure_public_host(host: str) -> None:
    try:
        results = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError("Could not resolve remote host.") from exc

    for family, _, _, _, sockaddr in results:
        if family == socket.AF_INET6:
            ip_text = sockaddr[0]
        else:
            ip_text = sockaddr[0]
        ip = ipaddress.ip_address(ip_text.split("%", 1)[0])
        if not ip.is_global:
            raise ValueError("Private or reserved IP addresses are not allowed.")


class RateLimiter:
    """
    Simple in-memory fixed-window rate limiter keyed by caller identity.
    """

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            while bucket and now - bucket[0] >= window_seconds:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(window_seconds - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            return True, 0
