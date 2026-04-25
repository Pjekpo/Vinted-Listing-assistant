from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

import listify.webapp.app as webapp_module

client = TestClient(webapp_module.app)


def make_image_bytes() -> bytes:
    image = Image.new("RGB", (16, 16), color="black")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_generate_description_api_uses_uploaded_filename_as_title_hint(monkeypatch):
    captured = {}

    def fake_generate_description(**kwargs):
        captured.update(kwargs)
        return "Title: Black graphic tee"

    monkeypatch.setattr(webapp_module, "generate_description", fake_generate_description)

    response = client.post(
        "/generate-description",
        data={},
        files={"image": ("black-tee_front.png", make_image_bytes(), "image/png")},
    )

    assert response.status_code == 200
    assert response.json()["description"] == "Title: Black graphic tee"
    assert captured["title"] == "black tee front"
