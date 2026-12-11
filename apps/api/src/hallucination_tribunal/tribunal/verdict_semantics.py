"""Phase C/D: mechanical D2 verdict gates (deterministic; semantic assessment is Judge LLM).

Citation membership/authorization is handled by ``tribunal.validation`` before gates run.
Gates enforce retrieval adequacy, overflow policy, relevance, and missing-citation NEE.
"""

from __future__ import annotations

from enum import Enum

from hallucination_tribunal.constants.tribunal import (
    WARNING_EMPTY_RETRIEVAL,
    WARNING_EVIDENCE_RELEVANCE_UNCERTAIN,
    WARNING_MISSING_CITATION,
    WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
    WARNING_RETRIEVAL_FAILED,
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
    relevance: str | None = None,
    warnings: list[ValidationWarning] | None = None,
    emit_status_warning: bool = False,
) -> JudgeVerdict:
    """Apply deterministic D2 gates after citation validation.

    ``supporting_sources`` are expected to already be agent-authorized and
    catalog-valid. Gates do not re-authorize or remap chunk IDs.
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

    if verdict.verdict in _SUPPORT_OR_CONFLICT and not verdict.supporting_sources:
        return _force_nee(
            verdict,
            explanation_suffix=(
                "[Mechanical gate: support/conflict verdict without valid "
                "authorized citation; Not Enough Evidence.]"
            ),
            warnings=warnings,
            warning_code=WARNING_MISSING_CITATION,
            warning_message=(
                f"Verdict {verdict.verdict.value} for claim {verdict.claim_id} "
                "lacked valid authorized citations; forced Not Enough Evidence"
            ),
        )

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
