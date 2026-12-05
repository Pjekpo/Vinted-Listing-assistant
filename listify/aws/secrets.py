"""
Load secrets from SSM Parameter Store at cold start.

Secrets (OPENAI_API_KEY, LISTIFY_API_TOKEN) live as SecureString parameters under
LISTIFY_SSM_PREFIX, e.g. /listify/prod/OPENAI_API_KEY. They are read once per
cold start and never stored in the Lambda configuration or the CloudFormation template.
"""
from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)
SECRET_NAMES = ("OPENAI_API_KEY", "LISTIFY_API_TOKEN")


def load_ssm_secrets(client: Any | None = None) -> list[str]:
    prefix = os.getenv("LISTIFY_SSM_PREFIX", "").rstrip("/")
    if not prefix:
        return []
    if client is None:
        import boto3

        client = boto3.client("ssm")

    loaded: list[str] = []
    paginator = client.get_paginator("get_parameters_by_path")
    for page in paginator.paginate(Path=prefix, WithDecryption=True, Recursive=False):
        for parameter in page.get("Parameters", []):
            name = parameter["Name"].rsplit("/", 1)[-1]
            if name in SECRET_NAMES and not os.getenv(name):
                os.environ[name] = parameter["Value"]
                loaded.append(name)
    missing = [name for name in SECRET_NAMES if not os.getenv(name)]
    if missing:
        logger.warning("Secrets not found under %s: %s", prefix, ", ".join(missing))
    return loaded
