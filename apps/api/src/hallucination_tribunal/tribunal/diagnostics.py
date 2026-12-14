"""Development-only tribunal diagnostics (Phase E.4 / E.4.1, hardened in RH2).

Disabled by default. Authorization is fail closed and requires all of:

1. ``TRIBUNAL_DEV_DIAGNOSTICS`` is true.
2. ``APP_ENV`` was explicitly provided (environment variable or ``.env`` file;
   the Settings default does not count) and normalizes to an allowed local value.
3. No hosting-platform indicator variable is present in the process environment.

The indicator list is defense in depth, not proof that execution is local.

Raw artifacts are written only by ``_write_artifact``: path-aware containment,
exclusive descriptor-relative creation, no symlink following, owner-only file
mode, and a refusal to use an existing directory that is accessible to other
users. Existing directory permissions are never changed implicitly. Platforms
without the required POSIX primitives get no raw file diagnostics at all.
"""

from __future__ import annotations

import json
import os
import re
import stat
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from hallucination_tribunal.constants.diagnostics import (
    DIAGNOSTIC_ALLOWED_APP_ENVS,
    DIAGNOSTIC_ARTIFACT_NAME_PATTERN,
    DIAGNOSTIC_DEPLOYMENT_INDICATORS,
    DIAGNOSTIC_DIRECTORY_FORBIDDEN_MODE_BITS,
    DIAGNOSTIC_DIRECTORY_MODE,
    DIAGNOSTIC_FILE_MODE,
    DIAGNOSTIC_MAX_CREATE_ATTEMPTS,
    DIAGNOSTIC_PREFIX_REJECTED_CLAIM,
    DIAGNOSTIC_PREFIX_REVISION_EXTRACT,
    DIAGNOSTIC_PREFIX_REVISION_SEMANTIC,
    DiagnosticDenialReason,
)
from hallucination_tribunal.core.config import Settings, get_settings
from hallucination_tribunal.core.logging import get_logger
from hallucination_tribunal.tribunal.validation_logging import current_correlation_id

logger = get_logger(__name__)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ARTIFACT_NAME_RE = re.compile(DIAGNOSTIC_ARTIFACT_NAME_PATTERN)

# Denials and platform limits are logged once per distinct cause per process.
_logged_causes: set[tuple[str, ...]] = set()


class DiagnosticStorageError(OSError):
    """Diagnostic storage is unsafe or unavailable; callers must isolate it."""


@dataclass(frozen=True)
class DiagnosticAuthorization:
    allowed: bool
    reason: DiagnosticDenialReason | None = None
    indicators: tuple[str, ...] = ()


def _log_once(event: str, *cause: str, **fields: Any) -> None:
    key = (event, *cause)
    if key in _logged_causes:
        return
    _logged_causes.add(key)
    logger.warning(event, **fields)


def authorize_diagnostics(
    settings: Settings,
    environ: Mapping[str, str] | None = None,
) -> DiagnosticAuthorization:
    """Decide whether development diagnostics are authorized (pure decision)."""
    env = os.environ if environ is None else environ
    if not getattr(settings, "tribunal_dev_diagnostics", False):
        return DiagnosticAuthorization(False, DiagnosticDenialReason.FLAG_DISABLED)

    # Present-but-empty indicators are treated as present (conservative).
    indicators = tuple(
        name for name in DIAGNOSTIC_DEPLOYMENT_INDICATORS if name in env
    )
    if indicators:
        return DiagnosticAuthorization(
            False, DiagnosticDenialReason.DEPLOYMENT_INDICATOR, indicators
        )

    explicit = "app_env" in getattr(settings, "model_fields_set", frozenset())
    if not explicit:
        return DiagnosticAuthorization(False, DiagnosticDenialReason.APP_ENV_NOT_EXPLICIT)

    normalized = (settings.app_env or "").strip().lower()
    if normalized not in DIAGNOSTIC_ALLOWED_APP_ENVS:
        return DiagnosticAuthorization(False, DiagnosticDenialReason.APP_ENV_NOT_ALLOWED)
    return DiagnosticAuthorization(True)


def diagnostics_enabled() -> bool:
    """Return True only for explicitly authorized local development diagnostics."""
    settings = get_settings()
    decision = authorize_diagnostics(settings)
    if not decision.allowed and decision.reason is not DiagnosticDenialReason.FLAG_DISABLED:
        _log_once(
            "tribunal_diagnostics_blocked",
            decision.reason.value if decision.reason else "",
            *decision.indicators,
            reason=decision.reason.value if decision.reason else None,
            indicators=list(decision.indicators),
        )
    return decision.allowed


def file_diagnostics_supported() -> bool:
    """True only when the secure POSIX filesystem primitives are available."""
    required_flags = ("O_NOFOLLOW", "O_DIRECTORY", "O_EXCL", "O_CREAT")
    return (
        all(hasattr(os, flag) for flag in required_flags)
        and hasattr(os, "geteuid")
        and os.open in os.supports_dir_fd
        and os.unlink in os.supports_dir_fd
    )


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


# --- Raw artifact storage ----------------------------------------------------


def _is_within(root: Path, candidate: Path) -> bool:
    """Path-aware containment (never a string-prefix comparison)."""
    return candidate == root or root in candidate.parents


def _require_contained(root: Path, name: str) -> None:
    """Reject any name that is not a single, well-formed artifact file name."""
    if not _ARTIFACT_NAME_RE.fullmatch(name) or Path(name).name != name:
        raise ValueError("Diagnostic artifact name is not a valid single file name")
    # Resolving also exposes a pre-existing symlink planted at the target name.
    if not _is_within(root, (root / name).resolve()):
        raise ValueError("Diagnostic path escaped configured diagnostics directory")


def _check_directory_privacy(info: os.stat_result, root: Path) -> None:
    if not stat.S_ISDIR(info.st_mode):
        raise NotADirectoryError(f"Diagnostics path is not a directory: {root.name}")
    if info.st_uid != os.geteuid():
        raise DiagnosticStorageError(
            "Diagnostics directory is not owned by the current user; "
            "refusing to write raw diagnostic content"
        )
    if info.st_mode & DIAGNOSTIC_DIRECTORY_FORBIDDEN_MODE_BITS:
        raise DiagnosticStorageError(
            "Diagnostics directory is accessible to other users "
            f"(mode {stat.S_IMODE(info.st_mode):04o}); refusing to write raw "
            "diagnostic content. Restrict it yourself, for example "
            f"'chmod 700 <diagnostics directory>'. Permissions are never changed "
            "automatically on an existing directory."
        )


def _open_private_root(root: Path) -> int:
    """Return a directory descriptor for a private diagnostics directory.

    A missing directory is created owner-only. An existing directory is only
    validated, never modified. The descriptor is re-validated after opening so
    the privacy check applies to the directory that is actually used.
    """
    if not root.exists():
        root.parent.mkdir(parents=True, exist_ok=True)
        try:
            # Creation honors the umask, which can only remove permission bits.
            os.mkdir(root, DIAGNOSTIC_DIRECTORY_MODE)
        except FileExistsError:
            pass  # Created concurrently; validated below like any existing directory.
    _check_directory_privacy(root.stat(), root)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _check_directory_privacy(os.fstat(fd), root)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _write_artifact(prefix: str, safe_id: str, payload: dict[str, Any]) -> Path:
    """Write one diagnostic artifact with exclusive, owner-only creation."""
    # Serialize first so a serialization failure never leaves a partial file.
    body = json.dumps(payload, indent=2, default=str)
    settings = get_settings()
    root = settings.resolve_path(settings.diagnostics_directory).resolve()
    root_fd = _open_private_root(root)
    try:
        for _attempt in range(DIAGNOSTIC_MAX_CREATE_ATTEMPTS):
            name = (
                f"{prefix}_{safe_id}_{int(time.time() * 1000)}_{uuid4().hex[:8]}.json"
            )
            _require_contained(root, name)
            try:
                fd = os.open(
                    name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    DIAGNOSTIC_FILE_MODE,
                    dir_fd=root_fd,
                )
            except FileExistsError:
                continue
            try:
                handle = os.fdopen(fd, "w", encoding="utf-8")
            except BaseException:
                os.close(fd)
                _discard(root_fd, name)
                raise
            try:
                with handle:
                    handle.write(body)
            except BaseException:
                _discard(root_fd, name)
                raise
            return root / name
        raise DiagnosticStorageError("Could not create a unique diagnostic artifact")
    finally:
        os.close(root_fd)


def _discard(root_fd: int, name: str) -> None:
    """Best-effort removal of a partially written artifact."""
    try:
        os.unlink(name, dir_fd=root_fd)
    except OSError:
        pass


def _file_diagnostics_available() -> bool:
    if file_diagnostics_supported():
        return True
    _log_once("tribunal_file_diagnostics_unsupported_platform")
    return False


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

    Returns the written path when a file was created; otherwise None (not
    authorized, or the platform lacks secure filesystem primitives). Never
    attaches content to API responses. Storage failures raise OSError
    subclasses for the caller to isolate.
    """
    if not diagnostics_enabled() or not _file_diagnostics_available():
        return None

    safe_id = sanitize_correlation_id(correlation_id)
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
    path = _write_artifact(DIAGNOSTIC_PREFIX_REVISION_EXTRACT, safe_id, payload)
    logger.info(
        "tribunal_revision_diagnostic_written",
        correlation_id=safe_id,
        artifact=path.name,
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
    if not diagnostics_enabled() or not _file_diagnostics_available():
        return None

    correlation_id = current_correlation_id()
    safe_id = sanitize_correlation_id(correlation_id) if correlation_id else "unbound"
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
    path = _write_artifact(DIAGNOSTIC_PREFIX_REJECTED_CLAIM, safe_id, payload)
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
    if not diagnostics_enabled() or not _file_diagnostics_available():
        return None

    active_correlation = current_correlation_id() or correlation_id
    safe_id = (
        sanitize_correlation_id(active_correlation) if active_correlation else "unbound"
    )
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
    path = _write_artifact(DIAGNOSTIC_PREFIX_REVISION_SEMANTIC, safe_id, payload)
    logger.info(
        "tribunal_revision_semantic_diagnostic_written",
        correlation_id=active_correlation,
        stage="revision",
        revision_attempt=revision_attempt,
        mechanical_ok=mechanical_ok,
    )
    return path
