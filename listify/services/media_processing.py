"""
In-memory image preparation: validate, strip EXIF (including GPS), fix rotation
and cap the longest edge before a photo is stored or sent to the AI model.
"""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps

from ..models.media import MAX_DIMENSION_PX
from ..security import ALLOWED_IMAGE_FORMATS, sanitize_storage_name, validate_image_bytes

FORMAT_CONTENT_TYPES = {
    "BMP": "image/bmp",
    "GIF": "image/gif",
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}


@dataclass(frozen=True)
class PreparedImage:
    data: bytes
    image_format: str

    @property
    def content_type(self) -> str:
        return FORMAT_CONTENT_TYPES.get(self.image_format, "application/octet-stream")


def prepare_image(data: bytes, *, max_bytes: int, max_dimension: int = MAX_DIMENSION_PX) -> PreparedImage:
    image_format = validate_image_bytes(data, max_bytes=max_bytes)
    with Image.open(BytesIO(data), formats=sorted(ALLOWED_IMAGE_FORMATS)) as img:
        sanitized = ImageOps.exif_transpose(img)
        if image_format == "JPEG" and sanitized.mode not in {"RGB", "L"}:
            sanitized = sanitized.convert("RGB")
        width, height = sanitized.size
        longest_edge = max(width, height)
        if longest_edge > max_dimension:
            scale = max_dimension / float(longest_edge)
            sanitized = sanitized.resize((int(width * scale), int(height * scale)), Image.LANCZOS)
        output = BytesIO()
        save_args = {"quality": 90} if image_format in {"JPEG", "WEBP"} else {}
        clean = sanitized.copy()
        clean.info.pop("exif", None)
        clean.save(output, format=image_format, **save_args)
    return PreparedImage(data=output.getvalue(), image_format=image_format)


def upload_key_for(filename: str | None, original: bytes, prepared: PreparedImage) -> str:
    return "uploads/" + sanitize_storage_name(filename, original, prepared.image_format)
