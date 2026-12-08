# Smoke-tests a running Listify deployment. Run: python scripts/smoke_test.py --url URL [--token TOKEN] [--full]
"""
Checks, in order:
  1. GET /health returns 200.
  2. GET /config without a token is rejected, proving API auth is on.
  3. With --token: GET /config returns 200 and shows the storage/queue backends.
  4. With --full: uploads a generated test photo (presigned S3 POST when storage is
     s3, /upload otherwise), submits a batch job and polls until it finishes.
     This makes one real OpenAI call when OPENAI_API_KEY is configured.

The token can also come from the LISTIFY_API_TOKEN environment variable.
Exits non-zero on the first failed check.
"""
from __future__ import annotations

import argparse
import io
import os
import sys
import time
from urllib.parse import urlparse

import requests
from PIL import Image


def check(condition: bool, message: str) -> None:
    print(("PASS " if condition else "FAIL ") + message)
    if not condition:
        sys.exit(1)


def test_photo() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), color=(30, 60, 120)).save(buffer, format="PNG")
    return buffer.getvalue()


def upload_photo(session: requests.Session, base: str, storage: str) -> str:
    photo = test_photo()
    if storage == "s3":
        response = session.post(
            f"{base}/uploads/presign",
            json={"files": [{"filename": "smoke-test.png", "content_type": "image/png"}]},
            timeout=30,
        )
        check(response.status_code == 200, f"presign upload ({response.status_code})")
        upload = response.json()["uploads"][0]
        # Straight to S3, no API token: the presigned form is the credential.
        s3 = requests.post(upload["url"], data=upload["fields"], files={"file": ("smoke-test.png", photo, "image/png")}, timeout=60)
        check(s3.status_code in (200, 201, 204), f"direct S3 upload ({s3.status_code})")
        return upload["media_key"]

    response = session.post(f"{base}/upload", files={"files": ("smoke-test.png", photo, "image/png")}, timeout=60)
    check(response.status_code == 200, f"upload through API ({response.status_code})")
    return response.json()["media"][0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", required=True, help="Base URL, e.g. https://abc.lambda-url.eu-west-2.on.aws")
    parser.add_argument("--token", default=os.getenv("LISTIFY_API_TOKEN"), help="API token (default: $LISTIFY_API_TOKEN)")
    parser.add_argument("--full", action="store_true", help="Also run an upload + batch job end to end")
    parser.add_argument("--timeout", type=int, default=180, help="Seconds to wait for the job (default 180)")
    args = parser.parse_args()
    base = args.url.rstrip("/")

    health = requests.get(f"{base}/health", timeout=30)
    check(health.status_code == 200, f"GET /health ({health.status_code})")

    if urlparse(base).hostname in {"localhost", "127.0.0.1", "::1"}:
        # The app trusts loopback callers, so this check only means something remotely.
        print("SKIP auth rejection check (loopback URL)")
    else:
        anonymous = requests.get(f"{base}/config", timeout=30)
        check(anonymous.status_code in (401, 403), f"GET /config without token is rejected ({anonymous.status_code})")

    if not args.token:
        print("SKIP authenticated checks (no --token)")
        return

    session = requests.Session()
    session.headers["X-API-Key"] = args.token
    config = session.get(f"{base}/config", timeout=30)
    check(config.status_code == 200, f"GET /config with token ({config.status_code})")
    settings = config.json()
    print(f"     storage={settings['storage']} queue={settings['queue']}")

    if not args.full:
        return

    media_key = upload_photo(session, base, settings["storage"])
    job = session.post(f"{base}/jobs", json={"items": [{"media_key": media_key, "title": "Smoke test photo"}]}, timeout=30)
    check(job.status_code == 202, f"POST /jobs ({job.status_code})")
    job_id = job.json()["job_id"]

    deadline = time.monotonic() + args.timeout
    status: dict = {}
    while time.monotonic() < deadline:
        status = session.get(f"{base}/jobs/{job_id}", timeout=30).json()
        if status.get("status", "").startswith("completed"):
            break
        time.sleep(3)
    check(status.get("status") == "completed", f"job {job_id} finished as {status.get('status')!r}")
    print("     " + (status["items"][0]["description"] or "").splitlines()[0])


if __name__ == "__main__":
    main()
