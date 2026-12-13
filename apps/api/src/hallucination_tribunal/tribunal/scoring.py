"""Claim-support scoring: legacy numeric score and distribution-based overall verdict.

All metrics here are derived from one collection: the final, mechanically gated
Judge verdicts. The numeric ``reliability_score`` keeps the legacy mean heuristic
(``legacy_v1_mean``) and is never used to derive the overall verdict.
"""

from dataclasses import dataclass
from fractions import Fraction

from hallucination_tribunal.constants.tribunal import NEE_SHARE_OVERALL_THRESHOLD
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    MaterialContradiction,
    VERDICT_SCORES,
    Verdict,
)

UNVERIFIED_SHARE_DECIMALS = 4


@dataclass(frozen=True)
class ClaimSupportSummary:
    """Distribution-derived metrics computed from one gated verdict collection."""

    overall_verdict: Verdict
    verdict_distribution: dict[str, int]
    unverified_share: float | None
    material_contradictions: list[MaterialContradiction]

    @property
    def material_contradiction_count(self) -> int:
        return len(self.material_contradictions)


def compute_reliability_score(verdicts: list[JudgeVerdict]) -> float | str:
    """Legacy ``legacy_v1_mean`` heuristic: mean of VERDICT_SCORES, 2 decimals."""
    if not verdicts:
        return "Not Applicable"

    total = 0.0
    for verdict in verdicts:
        total += VERDICT_SCORES.get(verdict.verdict, 0.0)
    return round(total / len(verdicts), 2)


def compute_verdict_distribution(verdicts: list[JudgeVerdict]) -> dict[str, int]:
    """Count verdicts per label. All five labels are always present, even at zero."""
    distribution = {label.value: 0 for label in Verdict}
    for verdict in verdicts:
        distribution[verdict.verdict.value] += 1
    return distribution


def compute_unverified_share(verdicts: list[JudgeVerdict]) -> float | None:
    """Final gated Not Enough Evidence count over all adjudicated claims.

    Returns ``None`` for an empty result (not 0.0 and not 1.0). Unsupported claims
    are adjudicated findings and are not part of the numerator.
    """
    if not verdicts:
        return None
    nee = sum(1 for v in verdicts if v.verdict == Verdict.NOT_ENOUGH_EVIDENCE)
    return round(nee / len(verdicts), UNVERIFIED_SHARE_DECIMALS)


def collect_material_contradictions(
    claims: list[Claim], verdicts: list[JudgeVerdict]
) -> list[MaterialContradiction]:
    """Report every gated Contradicted verdict; no additional materiality judgment."""
    claims_by_id = {claim.claim_id: claim for claim in claims}
    contradictions: list[MaterialContradiction] = []
    for verdict in verdicts:
        if verdict.verdict != Verdict.CONTRADICTED:
            continue
        claim = claims_by_id.get(verdict.claim_id)
        if claim is None:
            raise ValueError(
                f"Contradicted verdict references unknown claim_id={verdict.claim_id}"
            )
        contradictions.append(
            MaterialContradiction(
                claim_id=verdict.claim_id,
                claim_text=claim.claim_text,
                explanation=verdict.explanation,
                supporting_sources=list(verdict.supporting_sources),
            )
        )
    return contradictions


def _nee_share_meets_threshold(nee: int, total: int) -> bool:
    # Exact rational comparison on integer counts (no float division).
    return Fraction(nee, total) >= Fraction(NEE_SHARE_OVERALL_THRESHOLD)


def aggregate_overall_verdict(distribution: dict[str, int]) -> Verdict:
    """Apply ``v2_distribution_aggregate_v1`` (first matching rule wins).

    R0: no claims -> Not Enough Evidence
    R1: all Contradicted -> Contradicted
    R2: Contradicted with Supported/Partial -> Partially Supported
    R3: Contradicted, no positive support, mixed: NEE share >= threshold ->
        Not Enough Evidence, else Contradicted
    R4: all Unsupported -> Unsupported
    R5: no Contradicted, NEE share >= threshold -> Not Enough Evidence
    R6: all Supported -> Supported
    R7: no Contradicted, some positive support -> Partially Supported
    R8: no Contradicted, no positive support (Unsupported plus minority NEE)
        -> Unsupported
    """
    supported = distribution[Verdict.SUPPORTED.value]
    partial = distribution[Verdict.PARTIALLY_SUPPORTED.value]
    unsupported = distribution[Verdict.UNSUPPORTED.value]
    contradicted = distribution[Verdict.CONTRADICTED.value]
    nee = distribution[Verdict.NOT_ENOUGH_EVIDENCE.value]
    total = supported + partial + unsupported + contradicted + nee
    positive = supported + partial

    if total == 0:
        return Verdict.NOT_ENOUGH_EVIDENCE
    if contradicted == total:
        return Verdict.CONTRADICTED
    if contradicted > 0:
        if positive > 0:
            return Verdict.PARTIALLY_SUPPORTED
        if _nee_share_meets_threshold(nee, total):
            return Verdict.NOT_ENOUGH_EVIDENCE
        return Verdict.CONTRADICTED
    if unsupported == total:
        return Verdict.UNSUPPORTED
    if _nee_share_meets_threshold(nee, total):
        return Verdict.NOT_ENOUGH_EVIDENCE
    if supported == total:
        return Verdict.SUPPORTED
    if positive > 0:
        return Verdict.PARTIALLY_SUPPORTED
    return Verdict.UNSUPPORTED


def compute_overall_verdict(verdicts: list[JudgeVerdict]) -> Verdict:
    """Overall label from the verdict distribution (not from the numeric score)."""
    return aggregate_overall_verdict(compute_verdict_distribution(verdicts))


def summarize_claim_support(
    claims: list[Claim], verdicts: list[JudgeVerdict]
) -> ClaimSupportSummary:
    """Single entry point so every metric derives from the same verdict collection."""
    distribution = compute_verdict_distribution(verdicts)
    return ClaimSupportSummary(
        overall_verdict=aggregate_overall_verdict(distribution),
        verdict_distribution=distribution,
        unverified_share=compute_unverified_share(verdicts),
        material_contradictions=collect_material_contradictions(claims, verdicts),
    )
