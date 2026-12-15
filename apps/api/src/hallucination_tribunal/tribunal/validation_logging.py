"""Sanitized structured logging for Tribunal validation and stage telemetry.

Console events use application-generated descriptions. Warning messages,
document text, questions, prompts, and model responses are never emitted.
"""

from __future__ import annotations

import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

from hallucination_tribunal.constants.tribunal import (
    WARNING_CLAIM_EXTRACTION_CORRECTED,
    WARNING_PROSECUTOR_ZERO_OBJECTIONS,
    WARNING_REVISION_CONSERVATIVE_FALLBACK,
    WARNING_REVISION_CORRECTION_APPLIED,
)
from hallucination_tribunal.core.logging import get_logger
from hallucination_tribunal.models.domain import ValidationWarning

logger = get_logger(__name__)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")

_correlation_id: ContextVar[str | None] = ContextVar(
    "tribunal_log_correlation_id", default=None
)
_tribunal_result_id: ContextVar[str | None] = ContextVar(
    "tribunal_log_result_id", default=None
)
_stage: ContextVar[str | None] = ContextVar("tribunal_log_stage", default=None)
_correction_attempt: ContextVar[int | None] = ContextVar(
    "tribunal_log_correction_attempt", default=None
)
_logged_warning_ids: ContextVar[set[int] | None] = ContextVar(
    "tribunal_log_warning_ids", default=None
)
_logged_warnings: ContextVar[list[ValidationWarning] | None] = ContextVar(
    "tribunal_log_warnings", default=None
)
_stage_warning_counts: ContextVar[dict[str, int] | None] = ContextVar(
    "tribunal_log_stage_warning_counts", default=None
)

_INFO_WARNING_CODES = frozenset(
    {
        WARNING_PROSECUTOR_ZERO_OBJECTIONS,
        WARNING_CLAIM_EXTRACTION_CORRECTED,
        WARNING_REVISION_CORRECTION_APPLIED,
    }
)

_WARNING_DESCRIPTIONS = {
    "CLAIM_EXTRACTION_UNFAITHFUL": "Claim extraction was assessed as unfaithful.",
    "CLAIM_EXTRACTION_INCOMPLETE": "Claim extraction was assessed as incomplete.",
    "CLAIM_EXTRACTION_EMPTY": "Claim extraction returned no claims for a factual answer.",
    "CLAIM_EXTRACTION_ORIGIN_INVALID": "A claim was dropped because its originating span was invalid.",
    "CLAIM_EXTRACTION_EXPANSION": "A claim was dropped because it expanded beyond the source answer.",
    "CLAIM_EXTRACTION_CORRECTED": "Claim extraction correction succeeded.",
    "PROSECUTOR_INVALID_OBJECTION_TYPE": "A prosecutor objection was rejected for an invalid type.",
    "PROSECUTOR_ZERO_OBJECTIONS": "The prosecutor returned zero objections.",
    "PROSECUTOR_ALL_OBJECTIONS_REJECTED": "All prosecutor objections were rejected.",
    "PROSECUTOR_LLM_FAILED": "Prosecutor generation failed after the application retry.",
    "PROSECUTOR_MALFORMED_OBJECTION": "A prosecutor objection payload was malformed.",
    "DUPLICATE_OBJECTION": "A duplicate prosecutor objection was dropped.",
    "JUDGE_LLM_FAILED": "Judge generation failed after the application retry.",
    "JUDGE_MALFORMED_VERDICT": "A judge verdict entry was malformed.",
    "DUPLICATE_VERDICT": "A duplicate judge verdict was dropped.",
    "MISSING_VERDICT": "A claim was missing a judge verdict.",
    "UNKNOWN_CLAIM_ID": "An unknown claim identifier was rejected.",
    "MALFORMED_CLAIM_ID": "A malformed claim identifier was rejected.",
    "UNKNOWN_CHUNK_ID": "An unknown evidence chunk identifier was rejected.",
    "UNAUTHORIZED_CHUNK_ID": "An unauthorized evidence chunk identifier was rejected.",
    "MALFORMED_CHUNK_ID": "A malformed evidence chunk identifier was rejected.",
    "MISSING_CITATION": "A verdict lacked a required authorized citation.",
    "DUPLICATE_CITATION": "A duplicate citation identifier was dropped.",
    "DOCUMENT_SCOPE_VIOLATION": "Evidence outside the authorized document scope was dropped.",
    "EVIDENCE_CATALOG_CONFLICT": "An evidence catalog conflict rejected a chunk.",
    "EVIDENCE_RELEVANCE_UNCERTAIN": "Evidence relevance was insufficient for the claim.",
    "EVIDENCE_ADEQUACY_UNESTABLISHED": "Evidence adequacy was not established for the claim.",
    "OVERFLOW_BATCH_INADEQUATE_EVIDENCE": "Overflow-batch retrieval did not retain adequate evidence.",
    "OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED": "Overflow-batch evidence adequacy remains unverified.",
    "RETRIEVAL_FAILED": "Stage retrieval failed.",
    "EMPTY_RETRIEVAL": "Stage retrieval retained no evidence.",
    "REVISION_NEW_CLAIM": "A revised answer introduced a claim that could not be grounded.",
    "REVISION_INVALID_CITATION": "A revision citation was not authorized.",
    "REVISION_CORRECTION_APPLIED": "Revision correction succeeded.",
    "REVISION_CONSERVATIVE_FALLBACK": "Conservative revision fallback was applied.",
    "REVISION_VALIDATION_FALLBACK": "Revision validation fallback was applied.",
    "REVISION_SEMANTIC_FAILED": "Revision semantic validation failed.",
    "REVISION_EMPTY_EXTRACTION": "Revision claim extraction returned no usable claims.",
    "REVISION_INCONCLUSIVE": "Revision validation was inconclusive.",
    "REVISION_INCOMPLETE_EXTRACTION": "Revision claim extraction was incomplete.",
    "REVISION_PROSE_CITATION": "A revision included an unsupported prose citation.",
    "REVISION_EVIDENCE_TRUNCATED": "Revision evidence was truncated by the evidence budget.",
    "REVISION_NO_CLAIM_LINKED_EVIDENCE": "No claim-linked authorized revision evidence was available.",
    "DIAGNOSTICS_WRITE_FAILED": "Optional diagnostic artifact write failed.",
}


def sanitize_identifier(value: str | None) -> str | None:
    """Return an identifier only when it matches the safe identifier pattern."""
    if value is None:
        return None
    text = str(value).strip()
    if _SAFE_ID_RE.fullmatch(text):
        return text
    return "redacted"


def controlled_warning_description(code: str, message: str | None = None) -> str:
    """Return an application-generated description for a warning code."""
    if (
        code == WARNING_REVISION_CONSERVATIVE_FALLBACK
        and isinstance(message, str)
        and message.startswith("No claim-linked authorized evidence")
    ):
        return "Conservative fallback returned the insufficient-evidence response."
    return _WARNING_DESCRIPTIONS.get(code, "A validation warning was recorded.")


def begin_execution_logging(correlation_id: str) -> None:
    """Bind correlation context for one Tribunal execution."""
    _correlation_id.set(correlation_id)
    _tribunal_result_id.set(None)
    _stage.set(None)
    _correction_attempt.set(None)
    _logged_warning_ids.set(set())
    _logged_warnings.set([])
    _stage_warning_counts.set({})


def bind_tribunal_result_id(tribunal_result_id: str) -> None:
    _tribunal_result_id.set(tribunal_result_id)


def set_log_stage(stage: str | None) -> None:
    _stage.set(stage)


def set_correction_attempt(attempt: int | None) -> None:
    _correction_attempt.set(attempt)


def stage_warning_count(stage: str) -> int:
    counts = _stage_warning_counts.get() or {}
    return int(counts.get(stage, 0))


def current_correlation_id() -> str | None:
    return _correlation_id.get()


def _safe_call(callback) -> None:
    try:
        callback()
    except Exception as exc:  # noqa: BLE001 - logging must not alter tribunal outcomes
        try:
            logger.error(
                "tribunal_logging_failed",
                error_type=type(exc).__name__,
                correlation_id=_correlation_id.get(),
            )
        except Exception:  # noqa: BLE001 - last-resort isolation
            return


def log_validation_warning(
    warning: ValidationWarning,
    *,
    stage: str | None = None,
    validation_outcome: str | None = None,
) -> None:
    """Emit one sanitized validation warning event."""

    def _emit() -> None:
        logged = _logged_warning_ids.get()
        marker = id(warning)
        if logged is not None:
            if marker in logged:
                return
            logged.add(marker)
            held = _logged_warnings.get()
            if held is not None:
                held.append(warning)
        event_stage = stage or _stage.get()
        if event_stage:
            counts = _stage_warning_counts.get()
            if counts is not None:
                counts[event_stage] = counts.get(event_stage, 0) + 1
        outcome = validation_outcome or _outcome_for_warning(warning)
        fields = {
            "correlation_id": _correlation_id.get(),
            "tribunal_result_id": _tribunal_result_id.get(),
            "stage": event_stage,
            "warning_code": warning.code,
            "warning_description": controlled_warning_description(
                warning.code, warning.message
            ),
            "claim_id": sanitize_identifier(warning.claim_id),
            "chunk_id": sanitize_identifier(warning.chunk_id),
            "correction_attempt": _correction_attempt.get(),
            "validation_outcome": outcome,
        }
        if warning.code in _INFO_WARNING_CODES or outcome == "expected_abstention":
            logger.info("validation_warning", **fields)
        elif (
            warning.code == WARNING_REVISION_CONSERVATIVE_FALLBACK
            and isinstance(warning.message, str)
            and warning.message.startswith("No claim-linked authorized evidence")
        ):
            logger.info("validation_warning", **fields)
        else:
            logger.warning("validation_warning", **fields)

    _safe_call(_emit)


def _outcome_for_warning(warning: ValidationWarning) -> str:
    if warning.code in _INFO_WARNING_CODES:
        return "accepted"
    if warning.code == WARNING_REVISION_CONSERVATIVE_FALLBACK:
        if isinstance(warning.message, str) and warning.message.startswith(
            "No claim-linked authorized evidence"
        ):
            return "expected_abstention"
        return "fallback"
    return "rejected"


class WarningCollector(list):
    """List that logs each validation warning once when it is recorded."""

    def append(self, item: ValidationWarning) -> None:  # type: ignore[override]
        super().append(item)
        if isinstance(item, ValidationWarning):
            log_validation_warning(item)

    def extend(self, items) -> None:  # type: ignore[override]
        for item in items:
            self.append(item)


def log_correction_started(
    *,
    stage: str,
    attempt: int,
    reason: str,
    affected_claim_count: int | None = None,
) -> None:
    def _emit() -> None:
        set_correction_attempt(attempt)
        logger.info(
            "correction_started",
            correlation_id=_correlation_id.get(),
            tribunal_result_id=_tribunal_result_id.get(),
            stage=stage,
            correction_attempt=attempt,
            correction_reason=reason,
            affected_claim_count=affected_claim_count,
        )

    _safe_call(_emit)


def log_correction_outcome(
    *,
    stage: str,
    attempt: int,
    reason: str,
    succeeded: bool,
    duration_ms: float,
    affected_claim_count: int | None = None,
    unresolved_issue_count: int = 0,
) -> None:
    def _emit() -> None:
        fields = {
            "correlation_id": _correlation_id.get(),
            "tribunal_result_id": _tribunal_result_id.get(),
            "stage": stage,
            "correction_attempt": attempt,
            "correction_reason": reason,
            "affected_claim_count": affected_claim_count,
            "correction_duration_ms": round(duration_ms, 2),
            "correction_outcome": "succeeded" if succeeded else "failed",
            "unresolved_issue_count": unresolved_issue_count,
        }
        if succeeded:
            logger.info("correction_succeeded", **fields)
        else:
            logger.warning("correction_failed", **fields)
        set_correction_attempt(None)

    _safe_call(_emit)


def log_extraction_attempt_summary(
    *,
    attempt: int,
    claim_count: int,
    rejected_origin_invalid: int,
    rejected_lexical_expansion: int,
    assessor_status: str,
    omitted_assertion_count: int,
) -> None:
    """Counts only: no claim text, rejected words, rationale or model output."""

    def _emit() -> None:
        logger.info(
            "claim_extraction_attempt_summary",
            correlation_id=_correlation_id.get(),
            tribunal_result_id=_tribunal_result_id.get(),
            stage="claim_extraction",
            extraction_attempt="correction" if attempt else "initial",
            claim_count=claim_count,
            rejected_origin_invalid=rejected_origin_invalid,
            rejected_lexical_expansion=rejected_lexical_expansion,
            assessor_status=assessor_status,
            omitted_assertion_count=omitted_assertion_count,
        )

    _safe_call(_emit)



def log_revision_extraction_attempt_summary(
    *,
    attempt: str,
    raw_claim_count: int,
    accepted_claim_count: int,
    rejected_origin_invalid: int,
    rejected_lexical_expansion: int,
    batch_rejected: bool,
    correction_outcome: str,
) -> None:
    """Counts-only revision extraction telemetry (V2.0.3).

    ``attempt`` is ``initial`` or ``extractor_correction``.
    ``correction_outcome`` is a closed code vocabulary:
    ``not_applicable``, ``not_attempted``, ``succeeded``, ``failed``.
    No claim text, rationale, evidence, or model-generated identifiers.
    """

    def _emit() -> None:
        logger.info(
            "revision_extraction_attempt_summary",
            correlation_id=_correlation_id.get(),
            tribunal_result_id=_tribunal_result_id.get(),
            stage="revision_extraction",
            revision_extraction_attempt=attempt,
            raw_claim_count=raw_claim_count,
            accepted_claim_count=accepted_claim_count,
            rejected_origin_invalid=rejected_origin_invalid,
            rejected_lexical_expansion=rejected_lexical_expansion,
            batch_rejected=batch_rejected,
            correction_outcome=correction_outcome,
        )

    _safe_call(_emit)


def log_revision_attempt_summary(
    *,
    attempt: str,
    factual_claim_count: int,
    feedback_kind_counts: dict[str, int],
) -> None:
    """Counts only: no claim text, rationale, evidence or model-supplied identifiers.

    ``feedback_kind_counts`` keys are the closed ``RevisionFeedbackKind`` values.
    """

    def _emit() -> None:
        logger.info(
            "revision_validation_attempt_summary",
            correlation_id=_correlation_id.get(),
            tribunal_result_id=_tribunal_result_id.get(),
            stage="revision",
            revision_attempt=attempt,
            factual_claim_count=factual_claim_count,
            feedback_count=sum(feedback_kind_counts.values()),
            feedback_kind_counts=dict(feedback_kind_counts),
        )

    _safe_call(_emit)


@contextmanager
def correction_timer() -> Iterator[list[float]]:
    started = time.perf_counter()
    holder = [0.0]
    try:
        yield holder
    finally:
        holder[0] = (time.perf_counter() - started) * 1000


def log_stage_completion(
    *,
    event: str,
    stage: str,
    telemetry: Any,
    warning_count: int,
    status: str,
    extra: dict[str, Any] | None = None,
) -> None:
    """Log stage completion from a persisted telemetry record."""

    def _emit() -> None:
        fields = {
            "correlation_id": _correlation_id.get(),
            "tribunal_result_id": _tribunal_result_id.get(),
            "stage": stage,
            "latency_ms": getattr(telemetry, "latency_ms", None),
            "logical_llm_calls": getattr(telemetry, "logical_llm_calls", None),
            "provider_attempts": getattr(telemetry, "provider_attempts", None),
            "provider_retries": getattr(telemetry, "provider_retries", None),
            "provider_sdk_retries": getattr(telemetry, "provider_sdk_retries", None),
            "correction_attempts": getattr(telemetry, "correction_attempts", None),
            "validation_warning_count": warning_count,
            "stage_status": status,
        }
        if extra:
            fields.update(extra)
        logger.info(event, **fields)

    _safe_call(_emit)


def log_expected_abstention(*, reason: str, empty_evidence: bool = False) -> None:
    def _emit() -> None:
        logger.info(
            "expected_abstention",
            correlation_id=_correlation_id.get(),
            stage=_stage.get(),
            abstention_reason=reason,
            empty_evidence=empty_evidence,
            extraction_outcome="genuine_abstention",
        )

    _safe_call(_emit)


def log_failure_state_ruling(*, failure_cause: str) -> None:
    def _emit() -> None:
        logger.warning(
            "failure_state_final_ruling",
            correlation_id=_correlation_id.get(),
            stage=_stage.get(),
            final_ruling_reason=failure_cause,
        )

    _safe_call(_emit)


def log_extraction_failure_ruling() -> None:
    def _emit() -> None:
        logger.warning(
            "extraction_failure_final_ruling",
            correlation_id=_correlation_id.get(),
            stage=_stage.get(),
            extraction_outcome="extraction_failure",
            final_ruling_reason="claim_extraction_processing_failure",
        )

    _safe_call(_emit)


def log_extraction_failure(*, correction_attempts: int | None) -> None:
    def _emit() -> None:
        logger.warning(
            "claim_extraction_failed",
            correlation_id=_correlation_id.get(),
            stage="claim_extraction",
            extraction_outcome="extraction_failure",
            correction_attempts=correction_attempts,
        )

    _safe_call(_emit)
