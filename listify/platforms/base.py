"""
Adapter interface for platforms.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any, Dict

from ..models.listing import Listing


class BaseAdapter(ABC):
    platform: str

    def __init__(self, platform: str | None = None) -> None:
        self.platform = platform or self.__class__.__name__.replace("Adapter", "").lower()

    @abstractmethod
    def validate(self, listing: Listing) -> None:
        ...

    @abstractmethod
    def map_fields(self, listing: Listing) -> Dict[str, Any]:
        ...

    @abstractmethod
    def preview_payload(self, listing: Listing) -> str:
        ...

    @abstractmethod
    def publish(self, listing: Listing, dry_run: bool = False) -> Dict[str, Any]:
        ...

    @abstractmethod
    def export(self, listing: Listing, output_dir: str) -> Dict[str, Any]:
        ...

    def pretty_json(self, payload: Dict[str, Any]) -> str:
        return json.dumps(payload, indent=2, ensure_ascii=False)
