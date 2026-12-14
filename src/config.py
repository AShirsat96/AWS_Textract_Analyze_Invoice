"""Application configuration for AWS Textract and validation guardrails."""

from __future__ import annotations

from functools import lru_cache
from typing import Optional

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_PREFIXES = ("your_", "<", "replace_", "changeme", "example")


def _is_real_credential(value: Optional[str]) -> bool:
    if not value:
        return False
    normalized = value.strip().lower()
    if not normalized:
        return False
    return not any(normalized.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


class AppSettings(BaseSettings):
    """Centralized settings loaded from environment variables or a `.env` file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    # AWS Configuration
    aws_region: str = Field(
        default="ap-southeast-1",
        validation_alias=AliasChoices("AWS_DEFAULT_REGION", "AWS_REGION"),
        description="AWS region where Textract AnalyzeExpense is invoked.",
    )
    aws_access_key_id: Optional[str] = Field(
        default=None,
        validation_alias="AWS_ACCESS_KEY_ID",
        description="AWS access key ID (never hardcode or commit).",
    )
    aws_secret_access_key: Optional[str] = Field(
        default=None,
        validation_alias="AWS_SECRET_ACCESS_KEY",
        description="AWS secret access key (never hardcode or commit).",
    )
    aws_session_token: Optional[str] = Field(
        default=None,
        validation_alias="AWS_SESSION_TOKEN",
        description="Optional temporary AWS STS session token.",
    )
    aws_s3_bucket: Optional[str] = Field(
        default=None,
        validation_alias="AWS_S3_BUCKET",
        description="Optional S3 bucket for multi-page or archived expense documents.",
    )

    # Extraction Runtime Modes
    use_mock_fallback: bool = Field(
        default=True,
        validation_alias="TEXTRACT_USE_MOCK_FALLBACK",
        description="Fall back to deterministic offline extraction when AWS credentials are absent.",
    )
    force_mock_mode: bool = Field(
        default=False,
        validation_alias="TEXTRACT_FORCE_MOCK_MODE",
        description="Force offline demo extraction even if AWS credentials exist.",
    )

    # Validation & Guardrail Thresholds
    confidence_threshold: float = Field(
        default=85.0,
        ge=0.0,
        le=100.0,
        validation_alias="CONFIDENCE_THRESHOLD",
        description="Minimum OCR confidence (%) for summary fields before flagging for review.",
    )
    line_item_confidence_threshold: float = Field(
        default=80.0,
        ge=0.0,
        le=100.0,
        validation_alias="LINE_ITEM_CONFIDENCE_THRESHOLD",
        description="Minimum OCR confidence (%) for line items before flagging for review.",
    )
    math_tolerance: float = Field(
        default=0.02,
        ge=0.0,
        validation_alias="MATH_TOLERANCE",
        description="Allowed monetary rounding tolerance for reconciliation checks.",
    )

    # Document Rendering Guardrails
    pdf_render_dpi: int = Field(
        default=200,
        ge=72,
        le=600,
        validation_alias="PDF_RENDER_DPI",
        description="DPI used when converting PDF pages to PNG images for OCR/preview.",
    )
    max_file_size_mb: int = Field(
        default=10,
        ge=1,
        le=50,
        validation_alias="MAX_FILE_SIZE_MB",
        description="Maximum accepted document size in megabytes.",
    )

    @property
    def has_aws_credentials(self) -> bool:
        """Return True only when non-placeholder AWS credentials are configured."""
        return _is_real_credential(self.aws_access_key_id) and _is_real_credential(
            self.aws_secret_access_key
        )


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return cached application settings."""
    return AppSettings()
