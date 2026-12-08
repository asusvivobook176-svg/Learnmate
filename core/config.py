"""Configuration loader for LearnMate.

Reads settings from environment variables (and `.env` if python-dotenv is installed).
Never hardcodes or exposes secret API keys in frontend code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - fallback when dotenv is not yet installed
    load_dotenv = None


BASE_DIR = Path(__file__).resolve().parent.parent

if load_dotenv is not None:
    load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)


@dataclass(frozen=True)
class AppConfig:
    """Immutable runtime configuration for LearnMate."""

    app_name: str
    app_env: str
    log_level: str
    base_dir: Path
    data_dir: Path
    db_path: Path
    schema_path: Path
    ibm_iam_url: str
    watsonx_url: str
    watsonx_granite_model_id: str
    watsonx_timeout_seconds: int
    has_ibm_credentials: bool
    has_orchestrate_config: bool


def _resolve_path(raw_path: str) -> Path:
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate
    return (BASE_DIR / candidate).resolve()


def _parse_positive_int(raw_value: str, default: int) -> int:
    try:
        parsed = int(raw_value)
        return parsed if parsed > 0 else default
    except (TypeError, ValueError):
        return default


def load_config() -> AppConfig:
    """Load application configuration from environment variables."""
    db_path = _resolve_path(os.getenv("SQLITE_DB_PATH", "database/learnmate.db"))
    schema_path = BASE_DIR / "database" / "schema.sql"
    data_dir = BASE_DIR / "data"

    has_ibm_credentials = bool(
        os.getenv("IBM_CLOUD_API_KEY", "").strip()
        and os.getenv("WATSONX_PROJECT_ID", "").strip()
    )
    has_orchestrate_config = bool(
        os.getenv("WATSONX_ORCHESTRATE_URL", "").strip()
        and os.getenv("WATSONX_ORCHESTRATE_API_KEY", "").strip()
    )

    return AppConfig(
        app_name=os.getenv("APP_NAME", "LearnMate – Agentic Course Pathway Coach"),
        app_env=os.getenv("APP_ENV", "development"),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        base_dir=BASE_DIR,
        data_dir=data_dir,
        db_path=db_path,
        schema_path=schema_path,
        ibm_iam_url=os.getenv("IBM_IAM_URL", "https://iam.cloud.ibm.com/identity/token"),
        watsonx_url=os.getenv("WATSONX_URL", "https://us-south.ml.cloud.ibm.com"),
        watsonx_granite_model_id=os.getenv(
            "WATSONX_GRANITE_MODEL_ID", "ibm/granite-3-8b-instruct"
        ),
        watsonx_timeout_seconds=_parse_positive_int(
            os.getenv("WATSONX_TIMEOUT_SECONDS", "30"), default=30
        ),
        has_ibm_credentials=has_ibm_credentials,
        has_orchestrate_config=has_orchestrate_config,
    )
