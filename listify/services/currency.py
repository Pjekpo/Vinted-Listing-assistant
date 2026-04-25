"""
Currency utilities.
"""
from __future__ import annotations

SUPPORTED_CURRENCIES = {"USD", "GBP", "EUR", "CAD", "AUD"}


def is_supported_currency(code: str) -> bool:
    return code.upper() in SUPPORTED_CURRENCIES
