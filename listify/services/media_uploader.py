"""
Media handling utilities.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Iterable, List, Tuple
from urllib.parse import urlparse

import requests
from PIL import Image, ImageOps

from ..config import get_settings
from ..models.media import enforce_max_dimensions
from ..security import (
    ALLOWED_IMAGE_FORMATS,
    sanitize_storage_name,
    secure_media_target,
    validate_http_url,
    validate_image_bytes,
)

logger = logging.getLogger(__name__)


class MediaUploader:
    """
    Handles ingesting local paths and remote URLs into the media directory.
    """

    def __init__(self, media_dir: Path | None = None) -> None:
        settings = get_settings()
        self.settings = settings
        self.media_dir = media_dir or Path(settings.LISTIFY_MEDIA_DIR)
        self.media_dir.mkdir(parents=True, exist_ok=True)

    def ingest(self, uris: Iterable[str]) -> List[Path]:
        stored: List[Path] = []
        for uri in uris:
            if uri.startswith(("http://", "https://")):
                stored.append(self._download(uri))
            else:
                stored.append(self._copy_local(uri))
        enforce_max_dimensions(stored)
        return stored

    def ingest_uploads(self, files: Iterable[Tuple[str, bytes]]) -> List[Path]:
        """
        Ingest uploaded file payloads as (filename, data).
        """
        stored: List[Path] = []
        for name, data in files:
            stored.append(self._store_image(name, data, max_bytes=self.settings.LISTIFY_MAX_UPLOAD_BYTES))
        enforce_max_dimensions(stored)
        return stored

    def _download(self, url: str) -> Path:
        safe_url = validate_http_url(url, require_public_host=True)
        with requests.get(
            safe_url,
            timeout=(5, 30),
            stream=True,
            allow_redirects=False,
            headers={"User-Agent": "listify/0.1"},
        ) as response:
            response.raise_for_status()
            if 300 <= response.status_code < 400:
                raise ValueError("Remote media redirects are not allowed.")
            content_type = (response.headers.get("Content-Type") or "").lower()
            if content_type and not content_type.startswith("image/"):
                raise ValueError("Remote URL did not return an image.")
            data = self._read_limited_response(response, self.settings.LISTIFY_REMOTE_MEDIA_MAX_BYTES)
        filename = Path(urlparse(safe_url).path).name or "media"
        target = self._store_image(filename, data, max_bytes=self.settings.LISTIFY_REMOTE_MEDIA_MAX_BYTES)
        logger.info("Downloaded media to %s", target)
        return target

    def _copy_local(self, path_str: str) -> Path:
        source = Path(path_str).expanduser()
        if not source.exists() or not source.is_file():
            raise FileNotFoundError(f"Media file not found: {path_str}")
        target = self._store_image(source.name, source.read_bytes(), max_bytes=max(source.stat().st_size, 1))
        shutil.copystat(source, target, follow_symlinks=True)
        return target

    def _store_image(self, filename: str, data: bytes, *, max_bytes: int) -> Path:
        image_format = validate_image_bytes(data, max_bytes=max_bytes)
        storage_name = sanitize_storage_name(filename, data, image_format)
        target = secure_media_target(self.media_dir, storage_name)
        target.write_bytes(data)
        self._strip_exif(target)
        return target

    def _read_limited_response(self, response: requests.Response, max_bytes: int) -> bytes:
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Remote media exceeds the {max_bytes} byte limit.")
            chunks.append(chunk)
        return b"".join(chunks)

    def _strip_exif(self, path: Path) -> None:
        with Image.open(path, formats=sorted(ALLOWED_IMAGE_FORMATS)) as img:
            sanitized = ImageOps.exif_transpose(img)
            image_format = img.format or "JPEG"
            if image_format == "JPEG" and sanitized.mode not in {"RGB", "L"}:
                sanitized = sanitized.convert("RGB")
            new_img = sanitized.copy()
            new_img.info.pop("exif", None)
            new_img.save(path, format=image_format)


class S3Uploader:
    """
    Placeholder for S3 integration.
    """

    def __init__(self, bucket: str, base_path: str = "listify/") -> None:
        self.bucket = bucket
        self.base_path = base_path

    def upload(self, paths: Iterable[Path]) -> List[str]:
        raise NotImplementedError("S3 upload is not implemented; provide your own implementation.")
