"""
Listify: AI-powered image-to-description helper with optional listing validation.
"""

from importlib import metadata

__all__ = ["__version__"]

try:
    __version__ = metadata.version("listify")
except metadata.PackageNotFoundError:  # pragma: no cover - fallback for editable installs
    __version__ = "0.1.0"
