"""IBM Cloud IAM authentication client using the requests library."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Optional

try:
    import requests
except ImportError:  # pragma: no cover - allows stdlib-only unit test discovery
    requests = None  # type: ignore[assignment]

from core.config import load_config
from core.logger import get_logger


logger = get_logger(__name__)


class IBMAuthError(Exception):
    """Raised when IBM Cloud IAM token retrieval fails."""


@dataclass
class _CachedToken:
    access_token: str
    expires_at: float


class IBMIAMClient:
    """Exchanges an IBM Cloud API key for a short-lived IAM Bearer token."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        iam_url: Optional[str] = None,
        timeout_seconds: Optional[int] = None,
    ) -> None:
        config = load_config()
        self._api_key = (
            api_key if api_key is not None else os.getenv("IBM_CLOUD_API_KEY", "")
        ).strip()
        self.iam_url = (iam_url or config.ibm_iam_url).strip()
        self.timeout_seconds = timeout_seconds or config.watsonx_timeout_seconds
        self._cached: Optional[_CachedToken] = None

    @property
    def is_configured(self) -> bool:
        """Return True when an IBM Cloud API key is present in environment variables."""
        return bool(self._api_key)

    def get_access_token(self, force_refresh: bool = False) -> str:
        """Return a valid IBM IAM Bearer token, refreshing automatically when expired."""
        if not self._api_key:
            raise IBMAuthError(
                "IBM_CLOUD_API_KEY is not configured in environment variables."
            )

        if requests is None:
            raise IBMAuthError(
                "The 'requests' library is required for IBM IAM authentication."
            )

        now = time.time()
        if (
            not force_refresh
            and self._cached is not None
            and now < (self._cached.expires_at - 60.0)
        ):
            return self._cached.access_token

        try:
            response = requests.post(
                self.iam_url,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
                data={
                    "grant_type": "urn:ibm:params:oauth:grant-type:apikey",
                    "apikey": self._api_key,
                },
                timeout=self.timeout_seconds,
            )
        except requests.Timeout as exc:
            logger.warning("IBM IAM token request timed out after %ss.", self.timeout_seconds)
            raise IBMAuthError("IBM IAM authentication timed out.") from exc
        except requests.RequestException as exc:
            logger.warning("IBM IAM network failure: %s", exc)
            raise IBMAuthError(f"IBM IAM network error: {exc}") from exc

        if response.status_code != 200:
            logger.error("IBM IAM returned status %d.", response.status_code)
            raise IBMAuthError(
                f"IBM IAM authentication failed with HTTP {response.status_code}."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise IBMAuthError("IBM IAM returned a non-JSON response.") from exc

        token = str(payload.get("access_token") or "").strip()
        if not token:
            raise IBMAuthError("IBM IAM response did not contain an access_token.")

        expires_in = float(payload.get("expires_in") or 3600)
        self._cached = _CachedToken(access_token=token, expires_at=now + expires_in)
        logger.info("Acquired IBM IAM access token (expires_in=%.0fs).", expires_in)
        return token
