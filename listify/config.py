"""
Configuration handling for Listify.
"""
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from dotenv import load_dotenv
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

CsvList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    LISTIFY_MEDIA_DIR: Path = Path("./media")
    DEFAULT_CURRENCY: str = "USD"
    LOG_LEVEL: str = "INFO"
    LOG_FORMAT: Literal["text", "json"] = "text"
    LISTIFY_ALLOWED_ORIGINS: CsvList = Field(
        default_factory=lambda: ["http://127.0.0.1:8000", "http://localhost:8000"]
    )
    LISTIFY_ALLOWED_HOSTS: CsvList = Field(default_factory=lambda: ["127.0.0.1", "localhost", "testserver"])
    LISTIFY_API_TOKEN: str | None = None
    LISTIFY_ENABLE_DOCS: bool = False
    LISTIFY_MAX_UPLOAD_BYTES: int = Field(default=5_000_000, ge=1, le=50_000_000)
    LISTIFY_MAX_UPLOAD_FILES: int = Field(default=5, ge=1, le=20)
    LISTIFY_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, ge=1, le=3600)
    LISTIFY_RATE_LIMIT_UPLOADS_PER_WINDOW: int = Field(default=20, ge=1, le=500)
    LISTIFY_RATE_LIMIT_GENERATIONS_PER_WINDOW: int = Field(default=10, ge=1, le=500)
    LISTIFY_REMOTE_MEDIA_MAX_BYTES: int = Field(default=8_000_000, ge=1, le=50_000_000)

    # Storage: "local" keeps photos and job results on disk, "s3" uses an S3 bucket.
    LISTIFY_STORAGE_BACKEND: Literal["local", "s3"] = "local"
    LISTIFY_S3_BUCKET: str | None = None
    LISTIFY_MAX_PRESIGNED_UPLOAD_BYTES: int = Field(default=10_000_000, ge=1, le=50_000_000)
    LISTIFY_PRESIGN_EXPIRES_SECONDS: int = Field(default=300, ge=30, le=3600)

    # Batch jobs: "inline" processes in-process (local dev), "sqs" sends one message per item.
    LISTIFY_QUEUE_BACKEND: Literal["inline", "sqs"] = "inline"
    LISTIFY_SQS_QUEUE_URL: str | None = None
    LISTIFY_MAX_BATCH_ITEMS: int = Field(default=20, ge=1, le=100)
    LISTIFY_MAX_RECEIVE_COUNT: int = Field(default=3, ge=1, le=10)

    @field_validator("LISTIFY_ALLOWED_ORIGINS", "LISTIFY_ALLOWED_HOSTS", mode="before")
    @classmethod
    def split_csv_values(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def check_backends(self) -> "Settings":
        if self.LISTIFY_STORAGE_BACKEND == "s3" and not self.LISTIFY_S3_BUCKET:
            raise ValueError("LISTIFY_S3_BUCKET is required when LISTIFY_STORAGE_BACKEND=s3.")
        if self.LISTIFY_QUEUE_BACKEND == "sqs" and not self.LISTIFY_SQS_QUEUE_URL:
            raise ValueError("LISTIFY_SQS_QUEUE_URL is required when LISTIFY_QUEUE_BACKEND=sqs.")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    Load settings from environment (.env is supported).
    """
    load_dotenv(dotenv_path=Path(".env"))
    return Settings()
