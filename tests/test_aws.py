"""
Tests for the AWS pieces: S3 storage, presigned uploads, SQS batch jobs, the
worker Lambda, the Mangum API handler and SSM secret loading. AWS is mocked with moto.
"""
from __future__ import annotations

import base64
import json
from io import BytesIO
from types import SimpleNamespace

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws
from PIL import Image

import listify.services.jobs as jobs_module
import listify.services.storage as storage_module
import listify.webapp.app as webapp_module
from listify.config import Settings, get_settings
from listify.services.storage import LocalObjectStore, validate_key, validate_media_key

REGION = "eu-west-2"


def image_bytes(size=(16, 16), fmt="PNG", exif: Image.Exif | None = None) -> bytes:
    image = Image.new("RGB", size, color="black")
    buffer = BytesIO()
    kwargs = {"exif": exif.tobytes()} if exif is not None else {}
    image.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def fake_aws_env(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("LISTIFY_SSM_PREFIX", raising=False)
    storage_module._S3_STORES.clear()
    monkeypatch.setattr(webapp_module, "RATE_LIMITER", webapp_module.RateLimiter())
    yield
    storage_module._S3_STORES.clear()


@pytest.fixture
def fake_ai(monkeypatch):
    calls = []

    def fake_generate_description(**kwargs):
        calls.append(kwargs)
        return f"Title: {kwargs['title']}"

    monkeypatch.setattr(jobs_module, "generate_description", fake_generate_description)
    monkeypatch.setattr(webapp_module, "generate_description", fake_generate_description)
    return calls


@pytest.fixture
def local_settings(tmp_path, monkeypatch):
    settings = Settings(LISTIFY_MEDIA_DIR=tmp_path / "media", LISTIFY_STORAGE_BACKEND="local", LISTIFY_QUEUE_BACKEND="inline")
    monkeypatch.setattr(webapp_module, "get_settings", lambda: settings)
    return settings


@pytest.fixture
def aws_resources():
    with mock_aws():
        s3 = boto3.client("s3", region_name=REGION)
        s3.create_bucket(Bucket="listify-test-media", CreateBucketConfiguration={"LocationConstraint": REGION})
        sqs = boto3.client("sqs", region_name=REGION)
        queue_url = sqs.create_queue(QueueName="listify-test-jobs")["QueueUrl"]
        yield SimpleNamespace(s3=s3, sqs=sqs, bucket="listify-test-media", queue_url=queue_url)


@pytest.fixture
def s3_settings(aws_resources, tmp_path, monkeypatch):
    settings = Settings(
        LISTIFY_MEDIA_DIR=tmp_path / "media",
        LISTIFY_STORAGE_BACKEND="s3",
        LISTIFY_S3_BUCKET=aws_resources.bucket,
        LISTIFY_QUEUE_BACKEND="sqs",
        LISTIFY_SQS_QUEUE_URL=aws_resources.queue_url,
    )
    monkeypatch.setattr(webapp_module, "get_settings", lambda: settings)
    return settings


def sqs_event(sqs, queue_url, receive_count: int = 1) -> dict:
    messages = sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=10).get("Messages", [])
    return {
        "Records": [
            {
                "messageId": m["MessageId"],
                "receiptHandle": m["ReceiptHandle"],
                "body": m["Body"],
                "attributes": {"ApproximateReceiveCount": str(receive_count)},
                "eventSource": "aws:sqs",
            }
            for m in messages
        ]
    }


# --- configuration ---------------------------------------------------------


def test_csv_hosts_and_origins_parse_from_environment(monkeypatch):
    monkeypatch.setenv("LISTIFY_ALLOWED_HOSTS", "*.lambda-url.eu-west-2.on.aws,localhost")
    monkeypatch.setenv("LISTIFY_ALLOWED_ORIGINS", "")
    settings = Settings()
    assert settings.LISTIFY_ALLOWED_HOSTS == ["*.lambda-url.eu-west-2.on.aws", "localhost"]
    assert settings.LISTIFY_ALLOWED_ORIGINS == []


def test_s3_backend_requires_bucket():
    with pytest.raises(ValueError, match="LISTIFY_S3_BUCKET"):
        Settings(LISTIFY_STORAGE_BACKEND="s3")


# --- storage keys ----------------------------------------------------------


@pytest.mark.parametrize("key", ["../etc/passwd", "uploads/../../x", "/abs", "", "uploads/a b.png"])
def test_unsafe_keys_are_rejected(key, tmp_path):
    with pytest.raises(ValueError):
        validate_key(key)
    with pytest.raises(ValueError):
        LocalObjectStore(tmp_path).get_bytes(key, max_bytes=10)


def test_media_keys_must_live_under_uploads():
    assert validate_media_key("uploads/abc123.jpg") == "uploads/abc123.jpg"
    with pytest.raises(ValueError):
        validate_media_key("jobs/abc/job.json")


# --- local mode (docker-compose) -------------------------------------------


def test_upload_strips_exif_resizes_and_returns_key(local_settings):
    exif = Image.Exif()
    exif[0x010F] = "SecretCamera"
    client = TestClient(webapp_module.app)

    response = client.post(
        "/upload",
        files={"files": ("jacket.jpg", image_bytes((3000, 1500), "JPEG", exif), "image/jpeg")},
    )

    assert response.status_code == 200
    (key,) = response.json()["media"]
    assert key.startswith("uploads/jacket-") and key.endswith(".jpg")
    stored = (local_settings.LISTIFY_MEDIA_DIR / key).read_bytes()
    with Image.open(BytesIO(stored)) as img:
        assert max(img.size) == 2000
        assert not img.getexif()


def test_generate_description_from_stored_media_key(local_settings, fake_ai):
    client = TestClient(webapp_module.app)
    key = client.post("/upload", files={"files": ("tee.png", image_bytes(), "image/png")}).json()["media"][0]

    response = client.post("/generate-description", data={"media_key": key, "title": "Black tee"})

    assert response.status_code == 200
    assert response.json()["description"] == "Title: Black tee"
    assert fake_ai[0]["image_bytes"]


def test_generate_description_rejects_two_sources(local_settings):
    client = TestClient(webapp_module.app)
    response = client.post(
        "/generate-description",
        data={"media_key": "uploads/a.png", "image_url": "https://example.com/a.png"},
    )
    assert response.status_code == 400


def test_inline_batch_job_runs_to_completion(local_settings, fake_ai):
    client = TestClient(webapp_module.app)
    keys = client.post(
        "/upload",
        files=[
            ("files", ("tee.png", image_bytes(), "image/png")),
            ("files", ("hoodie.png", image_bytes((20, 20)), "image/png")),
        ],
    ).json()["media"]

    created = client.post(
        "/jobs",
        json={"items": [{"media_key": keys[0], "title": "Tee"}, {"media_key": keys[1], "title": "Hoodie", "tags": ["winter"]}]},
    )
    assert created.status_code == 202
    job_id = created.json()["job_id"]

    status = client.get(f"/jobs/{job_id}").json()
    assert status["status"] == "completed"
    assert status["succeeded"] == 2
    assert [item["description"] for item in status["items"]] == ["Title: Tee", "Title: Hoodie"]
    assert fake_ai[1]["tags"] == ["winter"]


def test_job_with_missing_photo_is_rejected(local_settings):
    client = TestClient(webapp_module.app)
    response = client.post("/jobs", json={"items": [{"media_key": "uploads/missing.png"}]})
    assert response.status_code == 400
    assert "not found" in response.json()["detail"]


def test_job_size_limit(local_settings):
    client = TestClient(webapp_module.app)
    items = [{"media_key": f"uploads/p{i}.png"} for i in range(local_settings.LISTIFY_MAX_BATCH_ITEMS + 1)]
    response = client.post("/jobs", json={"items": items})
    assert response.status_code == 400
    assert "No more than" in response.json()["detail"]


def test_job_status_validates_ids(local_settings):
    client = TestClient(webapp_module.app)
    assert client.get("/jobs/not-a-job").status_code == 400
    assert client.get(f"/jobs/{'a' * 32}").status_code == 404


def test_presign_needs_s3(local_settings):
    client = TestClient(webapp_module.app)
    response = client.post("/uploads/presign", json={"files": [{"filename": "a.png", "content_type": "image/png"}]})
    assert response.status_code == 400


# --- auth ------------------------------------------------------------------


def test_ui_is_public_but_api_needs_token_when_token_configured(local_settings, monkeypatch):
    settings = local_settings.model_copy(update={"LISTIFY_API_TOKEN": "s3cret-token"})
    monkeypatch.setattr(webapp_module, "get_settings", lambda: settings)
    client = TestClient(webapp_module.app, client=("198.51.100.10", 50000))

    assert client.get("/").status_code == 200
    assert client.get("/config").status_code == 401
    assert client.post("/jobs", json={"items": [{"media_key": "uploads/a.png"}]}).status_code == 401
    authed = client.get("/config", headers={"X-API-Key": "s3cret-token"})
    assert authed.status_code == 200
    assert authed.json()["storage"] == "local"


# --- S3 + SQS (AWS mode) ---------------------------------------------------


def test_presigned_post_is_locked_to_key_type_and_size(s3_settings, aws_resources):
    client = TestClient(webapp_module.app)

    response = client.post(
        "/uploads/presign",
        json={"files": [{"filename": "tee.jpg", "content_type": "image/jpeg"}]},
    )

    assert response.status_code == 200
    (upload,) = response.json()["uploads"]
    assert upload["media_key"].startswith("uploads/") and upload["media_key"].endswith(".jpg")
    assert REGION in upload["url"]
    assert upload["fields"]["key"] == upload["media_key"]
    policy = json.loads(base64.b64decode(upload["fields"]["policy"]))
    assert ["content-length-range", 1, s3_settings.LISTIFY_MAX_PRESIGNED_UPLOAD_BYTES] in policy["conditions"]
    assert {"Content-Type": "image/jpeg"} in policy["conditions"]


def test_csp_allows_browser_uploads_to_the_media_bucket_only(s3_settings, aws_resources):
    client = TestClient(webapp_module.app)
    csp = client.get("/health").headers["content-security-policy"]
    assert f"connect-src 'self' https://{aws_resources.bucket}.s3.{REGION}.amazonaws.com" in csp
    assert "*" not in csp


def test_presign_rejects_non_image_types(s3_settings):
    client = TestClient(webapp_module.app)
    response = client.post("/uploads/presign", json={"files": [{"filename": "x.svg", "content_type": "image/svg+xml"}]})
    assert response.status_code == 400


def test_sqs_batch_job_end_to_end(s3_settings, aws_resources, fake_ai, monkeypatch):
    from listify.aws import handlers

    monkeypatch.setattr(handlers, "get_settings", lambda: s3_settings)
    client = TestClient(webapp_module.app)

    # Browser uploads straight to S3 with the presigned form (simulated with boto3).
    uploads = client.post(
        "/uploads/presign",
        json={"files": [{"filename": "a.png", "content_type": "image/png"}, {"filename": "b.png", "content_type": "image/png"}]},
    ).json()["uploads"]
    for upload in uploads:
        aws_resources.s3.put_object(Bucket=aws_resources.bucket, Key=upload["media_key"], Body=image_bytes())

    created = client.post("/jobs", json={"items": [{"media_key": u["media_key"], "title": f"Item {i}"} for i, u in enumerate(uploads)]})
    assert created.status_code == 202
    job_id = created.json()["job_id"]
    assert client.get(f"/jobs/{job_id}").json()["status"] == "queued"

    result = handlers.worker_handler(sqs_event(aws_resources.sqs, aws_resources.queue_url), None)

    assert result == {"batchItemFailures": []}
    status = client.get(f"/jobs/{job_id}").json()
    assert status["status"] == "completed"
    assert sorted(item["description"] for item in status["items"]) == ["Title: Item 0", "Title: Item 1"]
    stored = aws_resources.s3.list_objects_v2(Bucket=aws_resources.bucket, Prefix=f"jobs/{job_id}/results/")
    assert stored["KeyCount"] == 2


def test_worker_retries_transient_errors_and_records_final_failure(s3_settings, aws_resources, monkeypatch):
    from listify.aws import handlers

    monkeypatch.setattr(handlers, "get_settings", lambda: s3_settings)

    def flaky(**kwargs):
        raise RuntimeError("OpenAI timed out")

    monkeypatch.setattr(jobs_module, "generate_description", flaky)
    client = TestClient(webapp_module.app)
    key = "uploads/" + "c" * 32 + ".png"
    aws_resources.s3.put_object(Bucket=aws_resources.bucket, Key=key, Body=image_bytes())
    job_id = client.post("/jobs", json={"items": [{"media_key": key}]}).json()["job_id"]
    body = aws_resources.sqs.receive_message(QueueUrl=aws_resources.queue_url)["Messages"][0]["Body"]

    def event(count):
        return {"Records": [{"messageId": "m1", "body": body, "attributes": {"ApproximateReceiveCount": str(count)}}]}

    # First attempt: retried, nothing recorded yet.
    assert handlers.worker_handler(event(1), None) == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
    assert client.get(f"/jobs/{job_id}").json()["status"] == "queued"

    # Final attempt: still reported (so it lands in the DLQ) but the job finishes.
    assert handlers.worker_handler(event(s3_settings.LISTIFY_MAX_RECEIVE_COUNT), None) == {
        "batchItemFailures": [{"itemIdentifier": "m1"}]
    }
    status = client.get(f"/jobs/{job_id}").json()
    assert status["status"] == "completed_with_errors"
    assert status["items"][0]["error"] == "Generation failed after retries."


def test_worker_does_not_retry_bad_photos(s3_settings, aws_resources, fake_ai, monkeypatch):
    from listify.aws import handlers

    monkeypatch.setattr(handlers, "get_settings", lambda: s3_settings)
    client = TestClient(webapp_module.app)
    key = "uploads/" + "d" * 32 + ".png"
    aws_resources.s3.put_object(Bucket=aws_resources.bucket, Key=key, Body=b"not an image")
    job_id = client.post("/jobs", json={"items": [{"media_key": key}]}).json()["job_id"]

    result = handlers.worker_handler(sqs_event(aws_resources.sqs, aws_resources.queue_url), None)

    assert result == {"batchItemFailures": []}
    status = client.get(f"/jobs/{job_id}").json()
    assert status["status"] == "completed_with_errors"
    assert status["items"][0]["error"] == "Unsupported or invalid image upload."
    assert fake_ai == []


def test_worker_sends_malformed_messages_to_dlq(s3_settings, monkeypatch):
    from listify.aws import handlers

    monkeypatch.setattr(handlers, "get_settings", lambda: s3_settings)
    event = {"Records": [{"messageId": "bad", "body": "{not json", "attributes": {"ApproximateReceiveCount": "1"}}]}
    assert handlers.worker_handler(event, None) == {"batchItemFailures": [{"itemIdentifier": "bad"}]}


# --- Lambda API handler ----------------------------------------------------


def function_url_event(path: str, method: str = "GET", headers: dict | None = None) -> dict:
    host = "abc123.lambda-url.eu-west-2.on.aws"
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": host, "x-forwarded-proto": "https", "x-forwarded-for": "203.0.113.5", **(headers or {})},
        "requestContext": {
            "accountId": "anonymous",
            "apiId": "abc123",
            "domainName": host,
            "domainPrefix": "abc123",
            "http": {"method": method, "path": path, "protocol": "HTTP/1.1", "sourceIp": "203.0.113.5", "userAgent": "pytest"},
            "requestId": "req-1",
            "routeKey": "$default",
            "stage": "$default",
            "time": "04/Dec/2026:00:00:00 +0000",
            "timeEpoch": 1796342400000,
        },
        "isBase64Encoded": False,
    }


def test_mangum_handler_serves_function_url_events(monkeypatch):
    from mangum import Mangum

    monkeypatch.setenv("LISTIFY_ALLOWED_HOSTS", "*.lambda-url.eu-west-2.on.aws")
    monkeypatch.setenv("LISTIFY_API_TOKEN", "s3cret-token")
    get_settings.cache_clear()
    try:
        handler = Mangum(webapp_module.create_app(), lifespan="off")
        context = SimpleNamespace(aws_request_id="req-1")

        health = handler(function_url_event("/health"), context)
        assert health["statusCode"] == 200
        assert json.loads(health["body"]) == {"status": "ok"}

        # The caller's public IP comes through, so the token is enforced.
        assert handler(function_url_event("/config"), context)["statusCode"] == 401
        authed = handler(function_url_event("/config", headers={"x-api-key": "s3cret-token"}), context)
        assert authed["statusCode"] == 200
    finally:
        get_settings.cache_clear()


def test_api_handler_module_imports():
    from listify.aws import handlers

    assert callable(handlers.api_handler)
    assert callable(handlers.worker_handler)


# --- SSM secrets -----------------------------------------------------------


def test_secrets_load_from_ssm(monkeypatch):
    from listify.aws.secrets import load_ssm_secrets

    monkeypatch.setenv("LISTIFY_SSM_PREFIX", "/listify/test")
    # setenv (not delenv) so monkeypatch removes the values the loader writes.
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("LISTIFY_API_TOKEN", "")
    with mock_aws():
        ssm = boto3.client("ssm", region_name=REGION)
        ssm.put_parameter(Name="/listify/test/OPENAI_API_KEY", Value="sk-test", Type="SecureString")
        ssm.put_parameter(Name="/listify/test/LISTIFY_API_TOKEN", Value="tok", Type="SecureString")
        ssm.put_parameter(Name="/listify/test/UNRELATED", Value="x", Type="String")

        loaded = load_ssm_secrets()

    assert sorted(loaded) == ["LISTIFY_API_TOKEN", "OPENAI_API_KEY"]
    import os

    assert os.environ["OPENAI_API_KEY"] == "sk-test"
    assert "UNRELATED" not in os.environ
