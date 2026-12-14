"""Secret Manager loader and active PII redaction (Cloud DLP + regex fallback)."""

import os
import re
from typing import Any


_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,16}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_TOKEN_RE = re.compile(r"\b(?:AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z]{16,}|acct_[0-9A-Za-z]{8,})\b")


def _regex_scrub(text: str) -> str:
    """Deterministic local PII and secret scrubber."""
    redacted = _CARD_RE.sub("[REDACTED_CARD]", text)
    redacted = _SSN_RE.sub("[REDACTED_SSN]", redacted)
    redacted = _EMAIL_RE.sub("[REDACTED_EMAIL]", redacted)
    redacted = _PHONE_RE.sub("[REDACTED_PHONE]", redacted)
    redacted = _TOKEN_RE.sub("[REDACTED_TOKEN]", redacted)
    return redacted


def scrub_pii(text: str) -> str:
    """Redact sensitive PII using Google Cloud DLP (if enabled) plus regex fallback.

    Used across both structured logging and async memory consolidation pipelines.
    """
    if not text:
        return text

    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT")
    use_dlp = os.environ.get("ENABLE_CLOUD_DLP", "false").lower() == "true"
    cleaned = text

    if use_dlp and project_id:
        try:
            from google.cloud import dlp_v2

            dlp_client = dlp_v2.DlpServiceClient()
            parent = f"projects/{project_id}/locations/global"
            inspect_config = {
                "info_types": [
                    {"name": "EMAIL_ADDRESS"},
                    {"name": "PHONE_NUMBER"},
                    {"name": "CREDIT_CARD_NUMBER"},
                    {"name": "US_SOCIAL_SECURITY_NUMBER"},
                ]
            }
            deidentify_config = {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            }
            response = dlp_client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": cleaned},
                }
            )
            cleaned = response.item.value
        except Exception:
            # Always guarantee redaction even if Cloud DLP is offline or unpermitted locally.
            pass

    return _regex_scrub(cleaned)


def scrub_structure(value: Any) -> Any:
    """Recursively scrub PII from dicts, lists, and strings before logging/storage."""
    if isinstance(value, str):
        return scrub_pii(value)
    if isinstance(value, dict):
        return {k: scrub_structure(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_structure(v) for v in value]
    return value


def get_secret(secret_id: str, env_fallback: str) -> str | None:
    """Fetch a secret from Google Cloud Secret Manager with local env fallback.

    Ensures zero hardcoded API keys or credentials exist in source code.
    """
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if project_id and secret_id:
        try:
            from google.cloud import secretmanager

            client = secretmanager.SecretManagerServiceClient()
            name = f"projects/{project_id}/secrets/{secret_id}/versions/latest"
            response = client.access_secret_version(request={"name": name})
            return response.payload.data.decode("utf-8")
        except Exception:
            pass
    return os.environ.get(env_fallback)
