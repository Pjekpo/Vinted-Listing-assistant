"""
Media models and utilities.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Sequence

from PIL import Image
from pydantic import BaseModel, Field, HttpUrl, ValidationError, model_validator

from ..security import ALLOWED_IMAGE_FORMATS, validate_http_url

MAX_DIMENSION_PX = 2000


class Media(BaseModel):
    """
    Represents a media asset. Allows local paths or remote URLs.
    """

    uri: str = Field(..., description="File path or URL to the media asset")
    alt_text: str | None = Field(default=None, description="Optional alt text/caption")
    role: str = Field(default="image", description="Media role, e.g., image or gallery")

    @model_validator(mode="after")
    def validate_path_or_url(self) -> "Media":
        value = self.uri
        try:
            HttpUrl(value)  # type: ignore[arg-type]
            self.uri = validate_http_url(value)
            return self
        except ValidationError:
            path = Path(value)
            if not path.exists() or not path.is_file():
                raise ValueError(f"Media path does not exist: {value}")
        return self


def dedupe_media(media_items: Sequence[Media]) -> List[Media]:
    """
    Return media list with unique URIs preserving order.
    """
    seen = set()
    deduped: List[Media] = []
    for item in media_items:
        if item.uri in seen:
            continue
        seen.add(item.uri)
        deduped.append(item)
    return deduped


def enforce_max_dimensions(paths: Iterable[Path], max_dimension: int = MAX_DIMENSION_PX) -> None:
    """
    Downsize images in-place if they exceed the max dimension.
    """
    for path in paths:
        if not path.exists():
            continue
        with Image.open(path, formats=sorted(ALLOWED_IMAGE_FORMATS)) as img:
            width, height = img.size
            longest_edge = max(width, height)
            if longest_edge <= max_dimension:
                continue
            scale = max_dimension / float(longest_edge)
            new_size = (int(width * scale), int(height * scale))
            img = img.resize(new_size, Image.LANCZOS)
            img.save(path, format=img.format or "JPEG")
