"""IBM watsonx.ai Granite client with explicit offline fallback handling."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable, Optional

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

from core.config import load_config
from core.logger import get_logger
from services.ibm_iam import IBMAuthError, IBMIAMClient


logger = get_logger(__name__)

WATSONX_API_VERSION = "2024-05-31"


class WatsonxGraniteError(Exception):
    """Raised when an IBM watsonx.ai Granite generation call fails."""


@dataclass(frozen=True)
class GraniteGenerationResult:
    """Result returned by WatsonxGraniteClient with explicit source attribution."""

    text: str
    used_fallback: bool
    source_label: str
    model_id: str
    error_reason: str = ""


class WatsonxGraniteClient:
    """Client for IBM watsonx.ai text generation using IBM Granite foundation models."""

    def __init__(
        self,
        iam_client: Optional[IBMIAMClient] = None,
        watsonx_url: Optional[str] = None,
        project_id: Optional[str] = None,
        model_id: Optional[str] = None,
        timeout_seconds: Optional[int] = None,
    ) -> None:
        config = load_config()
        self.iam_client = iam_client or IBMIAMClient(timeout_seconds=timeout_seconds)
        self.watsonx_url = (watsonx_url or config.watsonx_url).rstrip("/")
        self.project_id = (
            project_id if project_id is not None else os.getenv("WATSONX_PROJECT_ID", "")
        ).strip()
        self.model_id = (model_id or config.watsonx_granite_model_id).strip()
        self.timeout_seconds = timeout_seconds or config.watsonx_timeout_seconds

    @property
    def is_configured(self) -> bool:
        """Return True when both IBM IAM credentials and watsonx project ID are set."""
        return self.iam_client.is_configured and bool(self.project_id)

    def generate_text(
        self,
        prompt: str,
        max_new_tokens: int = 260,
        temperature: float = 0.3,
    ) -> str:
        """Invoke IBM watsonx.ai Granite text generation and return generated text."""
        if not self.is_configured:
            raise WatsonxGraniteError(
                "IBM watsonx.ai credentials (IBM_CLOUD_API_KEY / WATSONX_PROJECT_ID) are not configured."
            )
        if requests is None:
            raise WatsonxGraniteError("The 'requests' library is required for watsonx.ai calls.")

        token = self.iam_client.get_access_token()
        endpoint = f"{self.watsonx_url}/ml/v1/text/generation?version={WATSONX_API_VERSION}"

        body = {
            "model_id": self.model_id,
            "project_id": self.project_id,
            "input": prompt,
            "parameters": {
                "decoding_method": "greedy" if temperature <= 0.1 else "sample",
                "max_new_tokens": int(max_new_tokens),
                "temperature": float(temperature),
                "repetition_penalty": 1.05,
            },
        }

        try:
            response = requests.post(
                endpoint,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json=body,
                timeout=self.timeout_seconds,
            )
        except requests.Timeout as exc:
            logger.warning("watsonx.ai Granite request timed out after %ss.", self.timeout_seconds)
            raise WatsonxGraniteError("IBM watsonx.ai Granite request timed out.") from exc
        except requests.RequestException as exc:
            logger.warning("watsonx.ai Granite network error: %s", exc)
            raise WatsonxGraniteError(f"IBM watsonx.ai network error: {exc}") from exc

        if response.status_code != 200:
            logger.error("watsonx.ai Granite returned HTTP %d.", response.status_code)
            raise WatsonxGraniteError(
                f"IBM watsonx.ai Granite failed with HTTP {response.status_code}."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise WatsonxGraniteError("IBM watsonx.ai returned invalid JSON.") from exc

        results = payload.get("results") or []
        if not results or not str(results[0].get("generated_text") or "").strip():
            raise WatsonxGraniteError("IBM watsonx.ai response contained empty generated_text.")

        return str(results[0]["generated_text"]).strip()

    def generate_with_fallback(
        self,
        prompt: str,
        fallback_builder: Callable[[], str],
        max_new_tokens: int = 260,
        temperature: float = 0.3,
    ) -> GraniteGenerationResult:
        """Call IBM Granite and fall back transparently to deterministic text if unavailable."""
        try:
            generated = self.generate_text(
                prompt=prompt,
                max_new_tokens=max_new_tokens,
                temperature=temperature,
            )
            return GraniteGenerationResult(
                text=generated,
                used_fallback=False,
                source_label=f"IBM watsonx.ai ({self.model_id})",
                model_id=self.model_id,
            )
        except (IBMAuthError, WatsonxGraniteError) as exc:
            logger.info("Using clearly labelled offline fallback instead of Granite: %s", exc)
            return GraniteGenerationResult(
                text=fallback_builder().strip(),
                used_fallback=True,
                source_label="Offline Deterministic Fallback (IBM watsonx.ai unavailable)",
                model_id=self.model_id,
                error_reason=str(exc),
            )
