"""Development-only tribunal diagnostics (Phase E.4 / E.4.1).

Disabled by default. Enabling requires both the diagnostic flag and a
non-production local environment. Setting the flag alone must not activate
diagnostics on Vercel/serverless or when APP_ENV is production/staging.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.logging import get_logger
from hallucination_tribunal.tribunal.validation_logging import current_correlation_id

logger = get_logger(__name__)

_PRODUCTION_ENVS = frozenset({"production", "prod", "staging"})
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def diagnostics_enabled() -> bool:
    """Return True only for explicitly authorized local development diagnostics."""
    settings = get_settings()
    if not getattr(settings, "tribunal_dev_diagnostics", False):
        return False
    if settings.is_serverless:
        logger.warning(
            "tribunal_diagnostics_blocked",
            reason="serverless_or_vercel",
        )
        return False
    env = (settings.app_env or "").strip().lower()
    if env in _PRODUCTION_ENVS:
        logger.warning(
            "tribunal_diagnostics_blocked",
            reason="production_app_env",
            app_env=settings.app_env,
        )
        return False
    return True


def new_correlation_id() -> str:
    return str(uuid4())


def sanitize_correlation_id(correlation_id: str | None) -> str:
    """Return a safe filename fragment; reject path traversal / untrusted IDs."""
    if correlation_id:
        try:
            return str(UUID(str(correlation_id)))
        except (ValueError, TypeError, AttributeError):
            pass
        text = str(correlation_id).strip()
        if _SAFE_ID_RE.fullmatch(text) and ".." not in text and "/" not in text and "\\" not in text:
            return text
    return new_correlation_id()


def record_stage_event(
    *,
    correlation_id: str,
    stage: str,
    latency_ms: float | None = None,
    logical_llm_calls: int | None = None,
    provider_retries: int | None = None,
    **fields: Any,
) -> None:
    """Emit structured stage telemetry when diagnostics are enabled."""
    if not diagnostics_enabled():
        return
    payload = {
        "correlation_id": sanitize_correlation_id(correlation_id),
        "stage": stage,
        "latency_ms": latency_ms,
        "logical_llm_calls": logical_llm_calls,
        "provider_retries": provider_retries,
        **fields,
    }
    logger.info("tribunal_stage_diagnostic", **payload)


def record_revision_extraction_diagnostic(
    *,
    correlation_id: str,
    prompt_name: str,
    provider: str,
    model: str,
    draft_text: str | None,
    extraction_response: Any,
    validation_outcome: str | None = None,
    warning_codes: list[str] | None = None,
    parse_error: str | None = None,
) -> Path | None:
    """Persist revision draft/extraction artifacts for local investigation.

    Returns the written path when a file was created; otherwise None.
    Never attaches content to API responses. Write failures raise OSError
    subclasses for the caller to isolate; path is always under the configured
    diagnostics directory using a sanitized identifier.
    """
    if not diagnostics_enabled():
        return None

    settings = get_settings()
    root = settings.resolve_path(settings.diagnostics_directory).resolve()
    root.mkdir(parents=True, exist_ok=True)
    safe_id = sanitize_correlation_id(correlation_id)
    stamp = int(time.time() * 1000)
    path = (root / f"revision_extract_{safe_id}_{stamp}.json").resolve()
    if not str(path).startswith(str(root)):
        raise ValueError("Diagnostic path escaped configured diagnostics directory")
    payload = {
        "correlation_id": safe_id,
        "prompt_name": prompt_name,
        "provider": provider,
        "model": model,
        "draft_text": draft_text,
        "extraction_response": extraction_response,
        "validation_outcome": validation_outcome,
        "warning_codes": warning_codes or [],
        "parse_error": parse_error,
    }
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    logger.info(
        "tribunal_revision_diagnostic_written",
        correlation_id=safe_id,
        path=str(path),
        prompt_name=prompt_name,
    )
    return path


def record_rejected_claim_diagnostic(
    *,
    stage: str,
    claim_id: str | None,
    claim_text: str,
    extracted_from_sentence: str,
    rejection_reason: str,
    extraction_attempt: str,
    semantic_status: str | None = None,
    semantic_rationale: str | None = None,
) -> Path | None:
    """Persist rejected extraction-claim details for authorized investigation.

    Content stays in the diagnostics directory. Console output records only
    that a diagnostic artifact was written. Failures raise to the caller,
    which must isolate them from Tribunal outcomes.
    """
    if not diagnostics_enabled():
        return None

    correlation_id = current_correlation_id()
    settings = get_settings()
    root = settings.resolve_path(settings.diagnostics_directory).resolve()
    root.mkdir(parents=True, exist_ok=True)
    safe_id = sanitize_correlation_id(correlation_id) if correlation_id else "unbound"
    stamp = int(time.time() * 1000)
    path = (root / f"rejected_claim_{safe_id}_{stamp}_{uuid4().hex[:8]}.json").resolve()
    if not str(path).startswith(str(root)):
        raise ValueError("Diagnostic path escaped configured diagnostics directory")
    payload = {
        "correlation_id": correlation_id,
        "stage": stage,
        "claim_id": claim_id,
        "claim_text": claim_text,
        "extracted_from_sentence": extracted_from_sentence,
        "rejection_reason": rejection_reason,
        "extraction_attempt": extraction_attempt,
        "semantic_status": semantic_status,
        "semantic_rationale": semantic_rationale,
    }
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    logger.info(
        "tribunal_rejected_claim_diagnostic_written",
        correlation_id=correlation_id,
        stage=stage,
        claim_id=claim_id,
        rejection_reason=rejection_reason,
        extraction_attempt=extraction_attempt,
    )
    return path


def record_revision_semantic_diagnostic(
    *,
    correlation_id: str | None,
    revision_attempt: str,
    revised_answer: str,
    extracted_assertions: list[dict[str, Any]],
    revised_claim_ids: list[str],
    candidate_docket_associations: list[dict[str, Any]],
    submitted_primary_associations: list[dict[str, Any]],
    submitted_evidence_identifiers: list[dict[str, Any]],
    semantic_outcomes: list[dict[str, Any]],
    mechanical_ok: bool,
    mechanical_problems: list[str],
    mechanical_warning_codes: list[str],
) -> Path | None:
    """Persist revision semantic assessment details for authorized investigation.

    Content stays in the diagnostics directory. Console output records only
    non-content metadata. Failures raise to the caller, which must isolate them.
    """
    if not diagnostics_enabled():
        return None

    active_correlation = current_correlation_id() or correlation_id
    settings = get_settings()
    root = settings.resolve_path(settings.diagnostics_directory).resolve()
    root.mkdir(parents=True, exist_ok=True)
    safe_id = (
        sanitize_correlation_id(active_correlation) if active_correlation else "unbound"
    )
    stamp = int(time.time() * 1000)
    path = (
        root / f"revision_semantic_{safe_id}_{stamp}_{uuid4().hex[:8]}.json"
    ).resolve()
    if not str(path).startswith(str(root)):
        raise ValueError("Diagnostic path escaped configured diagnostics directory")
    payload = {
        "correlation_id": active_correlation,
        "stage": "revision",
        "revision_attempt": revision_attempt,
        "revised_answer": revised_answer,
        "extracted_assertions": extracted_assertions,
        "revised_claim_ids": revised_claim_ids,
        "candidate_docket_associations": candidate_docket_associations,
        "submitted_primary_associations": submitted_primary_associations,
        "submitted_evidence_identifiers": submitted_evidence_identifiers,
        "semantic_outcomes": semantic_outcomes,
        "mechanical_ok": mechanical_ok,
        "mechanical_problems": mechanical_problems,
        "mechanical_warning_codes": mechanical_warning_codes,
    }
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    logger.info(
        "tribunal_revision_semantic_diagnostic_written",
        correlation_id=active_correlation,
        stage="revision",
        revision_attempt=revision_attempt,
        mechanical_ok=mechanical_ok,
    )
    return path
