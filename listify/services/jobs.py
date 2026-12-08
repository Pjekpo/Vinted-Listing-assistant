"""
Batch listing jobs.

A job is a list of uploaded photos. Creating a job writes a manifest to storage and
sends one queue message per photo. Each message is processed independently (by the
SQS worker Lambda in AWS, or in-process locally) and writes one result file, so a
bad photo never blocks the rest of the batch.

Storage layout:
    jobs/<job_id>/job.json              manifest
    jobs/<job_id>/results/<index>.json  one result per item
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Protocol

from pydantic import BaseModel, Field, field_validator

from ..config import Settings
from ..security import sanitize_tags, sanitize_text
from .ai import generate_description
from .media_processing import prepare_image
from .storage import MediaNotFoundError, ObjectStore, get_json, put_json, validate_media_key

logger = logging.getLogger(__name__)
_JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SQS_BATCH_LIMIT = 10


class ListingHints(BaseModel):
    title: str | None = None
    brand: str | None = None
    condition: str | None = None
    material: str | None = None
    tags: list[str] = Field(default_factory=list)

    @field_validator("title", "brand", "material")
    @classmethod
    def _clean_80(cls, value: str | None, info) -> str | None:
        return sanitize_text(value, field_name=info.field_name.title(), max_length=80)

    @field_validator("condition")
    @classmethod
    def _clean_condition(cls, value: str | None) -> str | None:
        return sanitize_text(value, field_name="Condition", max_length=40)

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, value: Any) -> list[str]:
        return sanitize_tags(value)


class JobItemRequest(ListingHints):
    media_key: str

    @field_validator("media_key")
    @classmethod
    def _check_key(cls, value: str) -> str:
        return validate_media_key(value)


class CreateJobRequest(BaseModel):
    items: list[JobItemRequest] = Field(min_length=1)


class JobItemMessage(BaseModel):
    job_id: str
    index: int = Field(ge=0)
    media_key: str
    hints: ListingHints = Field(default_factory=ListingHints)

    @field_validator("job_id")
    @classmethod
    def _check_job_id(cls, value: str) -> str:
        return validate_job_id(value)

    @field_validator("media_key")
    @classmethod
    def _check_key(cls, value: str) -> str:
        return validate_media_key(value)


class JobQueue(Protocol):
    def send(self, messages: list[JobItemMessage]) -> None: ...


class SqsJobQueue:
    def __init__(self, queue_url: str, client: Any | None = None) -> None:
        self.queue_url = queue_url
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("sqs")
        return self._client

    def send(self, messages: list[JobItemMessage]) -> None:
        for start in range(0, len(messages), SQS_BATCH_LIMIT):
            chunk = messages[start : start + SQS_BATCH_LIMIT]
            response = self.client.send_message_batch(
                QueueUrl=self.queue_url,
                Entries=[{"Id": str(m.index), "MessageBody": m.model_dump_json()} for m in chunk],
            )
            failed = response.get("Failed") or []
            if failed:
                raise RuntimeError(f"Failed to enqueue {len(failed)} job item(s).")


def validate_job_id(job_id: str) -> str:
    if not isinstance(job_id, str) or not _JOB_ID_RE.match(job_id):
        raise ValueError("Invalid job id.")
    return job_id


def job_manifest_key(job_id: str) -> str:
    return f"jobs/{job_id}/job.json"


def job_result_key(job_id: str, index: int) -> str:
    return f"jobs/{job_id}/results/{index:04d}.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_job(request: CreateJobRequest, *, store: ObjectStore, settings: Settings) -> tuple[dict[str, Any], list[JobItemMessage]]:
    """Validate the request, write the manifest and return the messages to enqueue."""
    if len(request.items) > settings.LISTIFY_MAX_BATCH_ITEMS:
        raise ValueError(f"No more than {settings.LISTIFY_MAX_BATCH_ITEMS} items may be submitted per job.")
    missing = [item.media_key for item in request.items if not store.exists(item.media_key)]
    if missing:
        raise MediaNotFoundError(f"{len(missing)} uploaded photo(s) were not found. Upload them again.")

    job_id = uuid.uuid4().hex
    messages = [
        JobItemMessage(
            job_id=job_id,
            index=index,
            media_key=item.media_key,
            hints=ListingHints(**item.model_dump(exclude={"media_key"})),
        )
        for index, item in enumerate(request.items)
    ]
    manifest = {
        "job_id": job_id,
        "created_at": _now(),
        "total": len(messages),
        "items": [{"index": m.index, "media_key": m.media_key, "title_hint": m.hints.title} for m in messages],
    }
    put_json(store, job_manifest_key(job_id), manifest)
    return manifest, messages


def process_job_item(message: JobItemMessage, *, store: ObjectStore, settings: Settings, final_attempt: bool = True) -> dict[str, Any]:
    """
    Generate the listing for one photo and store the result.

    Bad input (missing or invalid photo) is recorded as failed straight away because
    retrying cannot fix it. Anything else (OpenAI timeouts, rate limits) is re-raised
    so SQS retries the message; on the final attempt the failure is recorded first so
    the job still finishes before the message moves to the dead-letter queue.
    """
    started = time.monotonic()
    log_extra = {"job_id": message.job_id, "item_index": message.index, "media_key": message.media_key}
    try:
        original = store.get_bytes(message.media_key, max_bytes=settings.LISTIFY_MAX_PRESIGNED_UPLOAD_BYTES)
        prepared = prepare_image(original, max_bytes=settings.LISTIFY_MAX_PRESIGNED_UPLOAD_BYTES)
        hints = message.hints
        description = generate_description(
            title=hints.title or "Listing item",
            brand=hints.brand,
            condition=hints.condition,
            material=hints.material,
            tags=hints.tags,
            image_bytes=prepared.data,
        )
        result = _result(message, "succeeded", description=description)
    except ValueError as exc:
        # Includes MediaNotFoundError and image validation errors: permanent.
        result = _result(message, "failed", error=str(exc))
    except Exception:
        logger.exception("Job item failed", extra={**log_extra, "status": "error"})
        if final_attempt:
            put_json(store, job_result_key(message.job_id, message.index), _result(message, "failed", error="Generation failed after retries."))
        raise

    put_json(store, job_result_key(message.job_id, message.index), result)
    logger.info(
        "Job item %s",
        result["status"],
        extra={**log_extra, "status": result["status"], "duration_ms": int((time.monotonic() - started) * 1000)},
    )
    return result


def _result(message: JobItemMessage, status: str, *, description: str | None = None, error: str | None = None) -> dict[str, Any]:
    return {
        "index": message.index,
        "media_key": message.media_key,
        "status": status,
        "description": description,
        "error": error,
        "finished_at": _now(),
    }


def process_inline(messages: Iterable[JobItemMessage], *, store: ObjectStore, settings: Settings) -> None:
    """Local stand-in for the SQS worker."""
    for message in messages:
        try:
            process_job_item(message, store=store, settings=settings, final_attempt=True)
        except Exception:
            continue


def get_job_status(job_id: str, *, store: ObjectStore) -> dict[str, Any]:
    validate_job_id(job_id)
    manifest = get_json(store, job_manifest_key(job_id))
    results: dict[int, dict[str, Any]] = {}
    for key in store.list_keys(f"jobs/{job_id}/results/"):
        result = get_json(store, key)
        results[int(result["index"])] = result

    items = []
    for entry in manifest["items"]:
        result = results.get(entry["index"])
        if result is None:
            items.append({**entry, "status": "pending", "description": None, "error": None})
        else:
            items.append({**entry, **result})

    succeeded = sum(1 for item in items if item["status"] == "succeeded")
    failed = sum(1 for item in items if item["status"] == "failed")
    total = manifest["total"]
    if succeeded + failed < total:
        status = "running" if results else "queued"
    else:
        status = "completed" if failed == 0 else "completed_with_errors"
    return {
        "job_id": job_id,
        "status": status,
        "created_at": manifest["created_at"],
        "total": total,
        "succeeded": succeeded,
        "failed": failed,
        "items": items,
    }


def parse_message_body(body: str) -> JobItemMessage:
    return JobItemMessage.model_validate(json.loads(body))
