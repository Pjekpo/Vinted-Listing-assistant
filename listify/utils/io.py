"""
IO helpers for loading listings from YAML or JSON.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from ..models.listing import Listing


def load_listing(path: str | Path) -> Listing:
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Listing file not found: {file_path}")
    content: Any
    if file_path.suffix.lower() in {".yaml", ".yml"}:
        content = yaml.safe_load(file_path.read_text(encoding="utf-8"))
    else:
        content = json.loads(file_path.read_text(encoding="utf-8"))
    return Listing(**content)
