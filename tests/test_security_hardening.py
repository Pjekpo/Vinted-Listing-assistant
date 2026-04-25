from io import BytesIO
from pathlib import Path
import shutil
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import listify.webapp.app as webapp_module
from listify.config import get_settings
from listify.platforms.facebook_export import FacebookExportAdapter
from listify.security import RateLimiter, validate_http_url
from listify.services.media_uploader import MediaUploader


def make_image_bytes() -> bytes:
    image = Image.new("RGB", (16, 16), color="black")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_remote_access_is_denied_by_default():
    client = TestClient(webapp_module.app, client=("198.51.100.10", 50000))

    response = client.get("/")

    assert response.status_code == 403
    assert response.json()["detail"] == "Remote access is disabled by default."


def test_docs_are_disabled_by_default():
    client = TestClient(webapp_module.app)

    response = client.get("/docs")

    assert response.status_code == 404


def test_root_sets_secure_headers():
    client = TestClient(webapp_module.app)

    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in response.headers["content-security-policy"]


def test_generate_description_hides_internal_errors(monkeypatch):
    client = TestClient(webapp_module.app)

    def fake_generate_description(**kwargs):
        raise RuntimeError("secret internal stack trace")

    monkeypatch.setattr(webapp_module, "generate_description", fake_generate_description)

    response = client.post(
        "/generate-description",
        files={"image": ("tee.png", make_image_bytes(), "image/png")},
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "Description generation failed."
    assert "secret" not in response.text


def test_upload_rejects_non_image_payload():
    client = TestClient(webapp_module.app)

    response = client.post(
        "/upload",
        files={"files": ("not-image.txt", b"hello", "text/plain")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Only image uploads are allowed."


def test_upload_sanitizes_path_traversal_filename():
    temp_dir = Path(f".security-test-{uuid.uuid4().hex}")
    temp_dir.mkdir()
    try:
        uploader = MediaUploader(media_dir=temp_dir)

        stored = uploader.ingest_uploads([("..\\..\\evil.png", make_image_bytes())])

        assert len(stored) == 1
        assert stored[0].resolve().parent == temp_dir.resolve()
        assert ".." not in stored[0].name
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_local_and_private_urls_are_blocked():
    with pytest.raises(ValueError, match="Local and loopback hosts are not allowed"):
        validate_http_url("http://127.0.0.1/image.png")

    with pytest.raises(ValueError, match="Local and loopback hosts are not allowed"):
        validate_http_url("https://localhost/image.png")


def test_rate_limit_blocks_repeated_generation_requests(monkeypatch):
    client = TestClient(webapp_module.app)
    settings = get_settings().model_copy(
        update={
            "LISTIFY_RATE_LIMIT_GENERATIONS_PER_WINDOW": 1,
            "LISTIFY_RATE_LIMIT_WINDOW_SECONDS": 60,
            "LISTIFY_MAX_UPLOAD_BYTES": 1_000_000,
        }
    )

    monkeypatch.setattr(webapp_module, "get_settings", lambda: settings)
    monkeypatch.setattr(webapp_module, "RATE_LIMITER", RateLimiter())
    monkeypatch.setattr(webapp_module, "generate_description", lambda **kwargs: "ok")

    first = client.post(
        "/generate-description",
        files={"image": ("tee.png", make_image_bytes(), "image/png")},
    )
    second = client.post(
        "/generate-description",
        files={"image": ("tee.png", make_image_bytes(), "image/png")},
    )

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["detail"] == "Rate limit exceeded."
    assert "Retry-After" in second.headers


def test_checklist_html_escapes_filenames():
    adapter = FacebookExportAdapter()

    html = adapter._build_checklist_html(listing=None, media_paths=[Path("evil<script>.png")])  # type: ignore[arg-type]

    assert "<script>" not in html
    assert "&lt;script&gt;" in html
