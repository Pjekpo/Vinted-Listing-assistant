"""
Object storage for uploaded photos and batch job results.

LocalObjectStore keeps everything under LISTIFY_MEDIA_DIR (local dev and Docker).
S3ObjectStore keeps it in an S3 bucket and can hand out presigned POST uploads so
browsers send photos straight to S3 instead of through Lambda's 6 MB payload limit.
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Protocol

from ..config import Settings

UPLOAD_PREFIX = "uploads/"
_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,255}$")
_UPLOAD_KEY_RE = re.compile(r"^uploads/[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
CONTENT_TYPE_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
}


class MediaNotFoundError(ValueError):
    """Raised when a referenced media key does not exist."""


def validate_key(key: str) -> str:
    if not isinstance(key, str) or not _KEY_RE.match(key) or ".." in key.split("/"):
        raise ValueError("Invalid storage key.")
    return key


def validate_media_key(key: str) -> str:
    if not isinstance(key, str) or not _UPLOAD_KEY_RE.match(key):
        raise ValueError("Invalid media key.")
    return key


def new_upload_key(content_type: str) -> str:
    extension = CONTENT_TYPE_EXTENSIONS.get((content_type or "").lower())
    if extension is None:
        allowed = ", ".join(sorted(CONTENT_TYPE_EXTENSIONS))
        raise ValueError(f"Unsupported content type. Allowed: {allowed}.")
    return f"{UPLOAD_PREFIX}{uuid.uuid4().hex}{extension}"


class ObjectStore(Protocol):
    backend: str

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...

    def get_bytes(self, key: str, *, max_bytes: int) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def list_keys(self, prefix: str) -> list[str]: ...

    def presign_upload(self, key: str, *, content_type: str, max_bytes: int, expires_in: int) -> dict[str, Any]: ...


def put_json(store: ObjectStore, key: str, payload: dict[str, Any]) -> None:
    store.put_bytes(key, json.dumps(payload).encode("utf-8"), content_type="application/json")


def get_json(store: ObjectStore, key: str, *, max_bytes: int = 1_000_000) -> dict[str, Any]:
    return json.loads(store.get_bytes(key, max_bytes=max_bytes).decode("utf-8"))


class LocalObjectStore:
    backend = "local"

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        validate_key(key)
        root = self.root.resolve()
        candidate = (root / key).resolve()
        if root not in candidate.parents:
            raise ValueError("Invalid storage key.")
        return candidate

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get_bytes(self, key: str, *, max_bytes: int) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise MediaNotFoundError("Uploaded photo was not found.")
        if path.stat().st_size > max_bytes:
            raise ValueError(f"Stored object exceeds the {max_bytes} byte limit.")
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def list_keys(self, prefix: str) -> list[str]:
        base = self._path(prefix.rstrip("/"))
        if not base.is_dir():
            return []
        root = self.root.resolve()
        return sorted(p.relative_to(root).as_posix() for p in base.rglob("*") if p.is_file())

    def presign_upload(self, key: str, *, content_type: str, max_bytes: int, expires_in: int) -> dict[str, Any]:
        raise ValueError("Direct uploads are only available with S3 storage. Use /upload instead.")


class S3ObjectStore:
    backend = "s3"

    def __init__(self, bucket: str, client: Any | None = None) -> None:
        self.bucket = bucket
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "s3",
                config=Config(
                    signature_version="s3v4",
                    s3={"addressing_style": "virtual"},
                    retries={"max_attempts": 3, "mode": "standard"},
                ),
            )
        return self._client

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        validate_key(key)
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get_bytes(self, key: str, *, max_bytes: int) -> bytes:
        validate_key(key)
        from botocore.exceptions import ClientError

        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404", "NotFound"}:
                raise MediaNotFoundError("Uploaded photo was not found.") from exc
            raise
        body = response["Body"]
        try:
            if int(response.get("ContentLength") or 0) > max_bytes:
                raise ValueError(f"Stored object exceeds the {max_bytes} byte limit.")
            data = body.read(max_bytes + 1)
        finally:
            body.close()
        if len(data) > max_bytes:
            raise ValueError(f"Stored object exceeds the {max_bytes} byte limit.")
        return data

    def exists(self, key: str) -> bool:
        validate_key(key)
        from botocore.exceptions import ClientError

        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404", "NotFound"}:
                return False
            raise

    def list_keys(self, prefix: str) -> list[str]:
        validate_key(prefix.rstrip("/"))
        keys: list[str] = []
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            keys.extend(item["Key"] for item in page.get("Contents", []))
        return sorted(keys)

    def presign_upload(self, key: str, *, content_type: str, max_bytes: int, expires_in: int) -> dict[str, Any]:
        validate_media_key(key)
        # The policy pins the key, content type and size, so the browser cannot
        # upload anything else with this signature.
        return self.client.generate_presigned_post(
            Bucket=self.bucket,
            Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[
                {"Content-Type": content_type},
                ["content-length-range", 1, max_bytes],
            ],
            ExpiresIn=expires_in,
        )


def get_store(settings: Settings) -> ObjectStore:
    if settings.LISTIFY_STORAGE_BACKEND == "s3":
        return _s3_store(settings.LISTIFY_S3_BUCKET or "")
    return LocalObjectStore(Path(settings.LISTIFY_MEDIA_DIR))


_S3_STORES: dict[str, S3ObjectStore] = {}


def _s3_store(bucket: str) -> S3ObjectStore:
    # Reuse one client per bucket across warm Lambda invocations.
    if bucket not in _S3_STORES:
        _S3_STORES[bucket] = S3ObjectStore(bucket)
    return _S3_STORES[bucket]
