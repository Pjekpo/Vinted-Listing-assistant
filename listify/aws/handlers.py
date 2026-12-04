"""
Lambda entry points. One container image serves both functions; the SAM template
picks the handler with ImageConfig.Command.

    listify.aws.handlers.api_handler     FastAPI app behind a Lambda function URL
    listify.aws.handlers.worker_handler  SQS consumer for batch listing jobs
"""
from __future__ import annotations

import logging
from typing import Any

from .secrets import load_ssm_secrets

# Secrets must be in the environment before settings are first read.
load_ssm_secrets()

from mangum import Mangum  # noqa: E402

from ..config import get_settings  # noqa: E402
from ..logging_conf import set_correlation_id  # noqa: E402
from ..services.jobs import parse_message_body, process_job_item  # noqa: E402
from ..services.storage import get_store  # noqa: E402
from ..webapp.app import app  # noqa: E402

logger = logging.getLogger(__name__)

api_handler = Mangum(app, lifespan="off")


def worker_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """
    Process a batch of SQS messages, one listing per message.

    Returns a partial batch response so only the failed messages go back on the
    queue (and, after the max receive count, to the dead-letter queue).
    """
    settings = get_settings()
    store = get_store(settings)
    failures: list[dict[str, str]] = []

    for record in event.get("Records", []):
        message_id = record.get("messageId", "unknown")
        receive_count = int(record.get("attributes", {}).get("ApproximateReceiveCount", "1"))
        try:
            message = parse_message_body(record["body"])
        except Exception:
            # A malformed body will never succeed; let it go to the DLQ.
            logger.exception("Malformed job message %s", message_id)
            failures.append({"itemIdentifier": message_id})
            continue

        set_correlation_id(f"{message.job_id}:{message.index}")
        try:
            process_job_item(
                message,
                store=store,
                settings=settings,
                final_attempt=receive_count >= settings.LISTIFY_MAX_RECEIVE_COUNT,
            )
        except Exception:
            failures.append({"itemIdentifier": message_id})

    if failures:
        logger.warning("%s of %s messages failed and will be retried", len(failures), len(event.get("Records", [])))
    return {"batchItemFailures": failures}
