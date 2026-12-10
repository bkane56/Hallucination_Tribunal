"""Phase C: mechanical D2 verdict gates (deterministic; semantic assessment is Judge LLM)."""

from __future__ import annotations

from enum import Enum

from hallucination_tribunal.constants.tribunal import (
    WARNING_EMPTY_RETRIEVAL,
    WARNING_EVIDENCE_RELEVANCE_UNCERTAIN,
    WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
    WARNING_RETRIEVAL_FAILED,
    WARNING_UNKNOWN_CHUNK_ID,
)
from hallucination_tribunal.models.domain import (
    JudgeVerdict,
    ValidationWarning,
    Verdict,
)

# Structured Judge relevance labels (evidence-based; not lexical/filename gates).
RELEVANCE_ON_TOPIC = "on_topic"
RELEVANCE_OFF_TOPIC = "off_topic"
RELEVANCE_UNCERTAIN = "uncertain"

_RELEVANCE_ALIASES = {
    "on_topic": RELEVANCE_ON_TOPIC,
    "ontopic": RELEVANCE_ON_TOPIC,
    "relevant": RELEVANCE_ON_TOPIC,
    "off_topic": RELEVANCE_OFF_TOPIC,
    "offtopic": RELEVANCE_OFF_TOPIC,
    "irrelevant": RELEVANCE_OFF_TOPIC,
    "uncertain": RELEVANCE_UNCERTAIN,
    "ambiguous": RELEVANCE_UNCERTAIN,
    "unknown": RELEVANCE_UNCERTAIN,
}


class ClaimSearchStatus(str, Enum):
    """Mechanical retrieval outcome for a claim (per-claim or covering batch)."""

    ADEQUATE = "adequate"
    OVERFLOW_UNVERIFIED = "overflow_unverified"
    EMPTY = "empty"
    FAILED = "failed"


_SUPPORT_OR_CONFLICT = {
    Verdict.SUPPORTED,
    Verdict.PARTIALLY_SUPPORTED,
    Verdict.CONTRADICTED,
}


def normalize_relevance(value: str | None) -> str | None:
    """Normalize Judge relevance labels; unknown values become uncertain."""
    if value is None:
        return None
    text = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if not text:
        return None
    return _RELEVANCE_ALIASES.get(text, RELEVANCE_UNCERTAIN)


def _force_nee(
    verdict: JudgeVerdict,
    *,
    explanation_suffix: str,
    warnings: list[ValidationWarning] | None,
    warning_code: str,
    warning_message: str,
) -> JudgeVerdict:
    if warnings is not None:
        warnings.append(
            ValidationWarning(
                code=warning_code,
                message=warning_message,
                claim_id=verdict.claim_id,
            )
        )
    return verdict.model_copy(
        update={
            "verdict": Verdict.NOT_ENOUGH_EVIDENCE,
            "supporting_sources": [],
            "explanation": f"{verdict.explanation} {explanation_suffix}".strip(),
        }
    )


def apply_mechanical_verdict_gates(
    verdict: JudgeVerdict,
    *,
    search_status: ClaimSearchStatus,
    allowed_chunk_ids: set[str],
    relevance: str | None = None,
    warnings: list[ValidationWarning] | None = None,
    emit_status_warning: bool = False,
) -> JudgeVerdict:
    """Apply deterministic D2 gates. Prefer NEE over manufactured support/conflict.

    ``emit_status_warning`` defaults to False so orchestrator-recorded EMPTY/FAILED
    warnings are not duplicated by the gate.
    """
    if search_status in {ClaimSearchStatus.EMPTY, ClaimSearchStatus.FAILED}:
        if emit_status_warning and warnings is not None:
            code = (
                WARNING_EMPTY_RETRIEVAL
                if search_status == ClaimSearchStatus.EMPTY
                else WARNING_RETRIEVAL_FAILED
            )
            warnings.append(
                ValidationWarning(
                    code=code,
                    message=(
                        "Mechanical retrieval gate forced Not Enough Evidence for "
                        f"claim {verdict.claim_id} (status={search_status.value})"
                    ),
                    claim_id=verdict.claim_id,
                )
            )
        return verdict.model_copy(
            update={
                "verdict": Verdict.NOT_ENOUGH_EVIDENCE,
                "supporting_sources": [],
                "explanation": (
                    f"{verdict.explanation} "
                    f"[Mechanical gate: retrieval {search_status.value}; "
                    "Not Enough Evidence.]"
                ).strip(),
            }
        )

    normalized_relevance = normalize_relevance(relevance)

    # Overflow batch retain does not prove per-claim search adequacy.
    if (
        search_status == ClaimSearchStatus.OVERFLOW_UNVERIFIED
        and verdict.verdict == Verdict.UNSUPPORTED
    ):
        return _force_nee(
            verdict,
            explanation_suffix=(
                "[Mechanical gate: overflow batch evidence not claim-adequate; "
                "Unsupported remapped to Not Enough Evidence.]"
            ),
            warnings=warnings,
            warning_code=WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
            warning_message=(
                f"Overflow-unverified claim {verdict.claim_id} cannot be "
                "Unsupported; forced Not Enough Evidence"
            ),
        )

    # Off-topic or uncertain relevance cannot sustain any confident verdict.
    if normalized_relevance in {RELEVANCE_OFF_TOPIC, RELEVANCE_UNCERTAIN}:
        return _force_nee(
            verdict,
            explanation_suffix=(
                f"[Mechanical gate: evidence relevance={normalized_relevance}; "
                "Not Enough Evidence.]"
            ),
            warnings=warnings,
            warning_code=WARNING_EVIDENCE_RELEVANCE_UNCERTAIN,
            warning_message=(
                f"Claim {verdict.claim_id} relevance={normalized_relevance}; "
                "forced Not Enough Evidence"
            ),
        )

    # Unsupported requires explicit on-topic relevance (confident lack of support).
    if (
        verdict.verdict == Verdict.UNSUPPORTED
        and normalized_relevance != RELEVANCE_ON_TOPIC
    ):
        return _force_nee(
            verdict,
            explanation_suffix=(
                "[Mechanical gate: Unsupported without on_topic relevance; "
                "Not Enough Evidence.]"
            ),
            warnings=warnings,
            warning_code=WARNING_EVIDENCE_RELEVANCE_UNCERTAIN,
            warning_message=(
                f"Unsupported verdict for claim {verdict.claim_id} lacked on_topic "
                "relevance; forced Not Enough Evidence"
            ),
        )

    valid_cites = [
        chunk_id
        for chunk_id in verdict.supporting_sources
        if chunk_id in allowed_chunk_ids
    ]
    dropped = [
        chunk_id
        for chunk_id in verdict.supporting_sources
        if chunk_id not in allowed_chunk_ids
    ]
    if dropped and warnings is not None:
        for chunk_id in dropped:
            warnings.append(
                ValidationWarning(
                    code=WARNING_UNKNOWN_CHUNK_ID,
                    message=(
                        "Dropped Judge supporting_sources entry not present in "
                        f"authorized catalog: {chunk_id!r}"
                    ),
                    claim_id=verdict.claim_id,
                    chunk_id=chunk_id,
                )
            )

    if verdict.verdict in _SUPPORT_OR_CONFLICT and not valid_cites:
        if warnings is not None:
            warnings.append(
                ValidationWarning(
                    code=WARNING_UNKNOWN_CHUNK_ID,
                    message=(
                        f"Verdict {verdict.verdict.value} for claim {verdict.claim_id} "
                        "lacked valid catalog citations; forced Not Enough Evidence"
                    ),
                    claim_id=verdict.claim_id,
                )
            )
        return verdict.model_copy(
            update={
                "verdict": Verdict.NOT_ENOUGH_EVIDENCE,
                "supporting_sources": [],
                "explanation": (
                    f"{verdict.explanation} "
                    "[Mechanical gate: support/conflict verdict without valid "
                    "cited chunk_id; Not Enough Evidence.]"
                ).strip(),
            }
        )

    if valid_cites != list(verdict.supporting_sources):
        return verdict.model_copy(update={"supporting_sources": valid_cites})
    return verdict


def nee_fallback_verdict(claim_id: str, explanation: str) -> JudgeVerdict:
    return JudgeVerdict(
        claim_id=claim_id,
        verdict=Verdict.NOT_ENOUGH_EVIDENCE,
        confidence=0.0,
        explanation=explanation,
        supporting_sources=[],
        recommended_revision=None,
    )
