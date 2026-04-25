"""
Configuration handling for Listify.
"""
from functools import lru_cache
from pathlib import Path

from typing import Any

from dotenv import load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    LISTIFY_MEDIA_DIR: Path = Path("./media")
    DEFAULT_CURRENCY: str = "USD"
    LOG_LEVEL: str = "INFO"
    LISTIFY_ALLOWED_ORIGINS: list[str] = Field(
        default_factory=lambda: ["http://127.0.0.1:8000", "http://localhost:8000"]
    )
    LISTIFY_ALLOWED_HOSTS: list[str] = Field(default_factory=lambda: ["127.0.0.1", "localhost", "testserver"])
    LISTIFY_API_TOKEN: str | None = None
    LISTIFY_ENABLE_DOCS: bool = False
    LISTIFY_MAX_UPLOAD_BYTES: int = Field(default=5_000_000, ge=1, le=50_000_000)
    LISTIFY_MAX_UPLOAD_FILES: int = Field(default=5, ge=1, le=20)
    LISTIFY_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, ge=1, le=3600)
    LISTIFY_RATE_LIMIT_UPLOADS_PER_WINDOW: int = Field(default=20, ge=1, le=500)
    LISTIFY_RATE_LIMIT_GENERATIONS_PER_WINDOW: int = Field(default=10, ge=1, le=500)
    LISTIFY_REMOTE_MEDIA_MAX_BYTES: int = Field(default=8_000_000, ge=1, le=50_000_000)

    @field_validator("LISTIFY_ALLOWED_ORIGINS", "LISTIFY_ALLOWED_HOSTS", mode="before")
    @classmethod
    def split_csv_values(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Load settings from environment (.env is supported).
    """
    load_dotenv(dotenv_path=Path(".env"))
    return Settings()
