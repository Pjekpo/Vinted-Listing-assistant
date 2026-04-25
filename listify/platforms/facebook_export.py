"""
Facebook Marketplace export adapter producing JSON payload and checklist HTML.
"""
from __future__ import annotations

import html
import json
import logging
from pathlib import Path
from typing import Any, Dict

from ..mapping.categories import map_category
from ..mapping.fields import map_listing_fields
from ..models.listing import Listing
from ..services.media_uploader import MediaUploader
from .base import BaseAdapter

logger = logging.getLogger(__name__)


class FacebookExportAdapter(BaseAdapter):
    def __init__(self) -> None:
        super().__init__("facebook")

    def validate(self, listing: Listing) -> None:
        if len(listing.images) < 1:
            raise ValueError("Facebook Marketplace requires at least one image")

    def map_fields(self, listing: Listing) -> Dict[str, Any]:
        mapped = map_listing_fields("facebook", listing)
        mapped["category"] = map_category("facebook", listing.category) or listing.category
        return mapped

    def preview_payload(self, listing: Listing) -> str:
        payload = self._build_payload(listing, [])
        return self.pretty_json(payload)

    def publish(self, listing: Listing, dry_run: bool = False) -> Dict[str, Any]:
        raise NotImplementedError("Facebook Marketplace does not expose a public API; manual posting required.")

    def export(self, listing: Listing, output_dir: str) -> Dict[str, Any]:
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        media_dir = output_path / "facebook_media"
        uploader = MediaUploader(media_dir=media_dir)
        stored_paths = uploader.ingest([m.uri for m in listing.images])

        payload = self._build_payload(listing, stored_paths)
        json_path = output_path / "facebook_listing.json"
        html_path = output_path / "facebook_checklist.html"

        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        html_path.write_text(self._build_checklist_html(listing, stored_paths), encoding="utf-8")
        logger.info("Facebook export written to %s and %s", json_path, html_path)
        return {"json": str(json_path), "checklist": str(html_path), "media_dir": str(media_dir)}

    def _build_payload(self, listing: Listing, media_paths: list[Path]) -> Dict[str, Any]:
        mapped = self.map_fields(listing)
        return {
            "title": mapped["title"],
            "description": mapped["description"],
            "price": mapped["price"],
            "currency": mapped["currency"],
            "category": mapped["category"],
            "condition": mapped["condition"],
            "location": mapped.get("location"),
            "images": [str(path) for path in media_paths],
            "tags": mapped.get("tags", []),
            "attributes": mapped.get("attributes", {}),
        }

    def _build_checklist_html(self, listing: Listing, media_paths: list[Path]) -> str:
        items = "".join(f"<li>{html.escape(path.name)}</li>" for path in media_paths)
        return f"""<!doctype html>
<html>
<head><meta charset="utf-8"><title>Facebook Marketplace Checklist</title></head>
<body>
  <h1>Manual Posting Checklist</h1>
  <ol>
    <li>Open Facebook Marketplace and click "Create new listing".</li>
    <li>Upload the exported images in order:</li>
    <ul>{items}</ul>
    <li>Fill in title, price, category, and condition using the JSON file.</li>
    <li>Copy the description and tags from the JSON payload.</li>
    <li>Set location and delivery methods manually per region.</li>
    <li>Review for policy compliance before publishing.</li>
  </ol>
</body>
</html>"""
