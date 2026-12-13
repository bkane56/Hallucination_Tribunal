"""Phase F: distribution-based overall verdict, distribution, share, contradictions."""

from __future__ import annotations

from fractions import Fraction
from itertools import product

import pytest

from hallucination_tribunal.constants.tribunal import (
    NEE_SHARE_OVERALL_THRESHOLD,
    RELIABILITY_SCORING_VERSION,
)
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    MaterialContradiction,
    VERDICT_SCORES,
    Verdict,
)
from hallucination_tribunal.tribunal.scoring import (
    aggregate_overall_verdict,
    collect_material_contradictions,
    compute_overall_verdict,
    compute_reliability_score,
    compute_unverified_share,
    compute_verdict_distribution,
    summarize_claim_support,
)

S = Verdict.SUPPORTED
P = Verdict.PARTIALLY_SUPPORTED
U = Verdict.UNSUPPORTED
C = Verdict.CONTRADICTED
N = Verdict.NOT_ENOUGH_EVIDENCE
LABELS = (S, P, U, C, N)


def _verdicts(s=0, p=0, u=0, c=0, n=0) -> list[JudgeVerdict]:
    out: list[JudgeVerdict] = []
    index = 0
    for label, count in zip(LABELS, (s, p, u, c, n)):
        for _ in range(count):
            index += 1
            out.append(
                JudgeVerdict(
                    claim_id=f"claim-{index}",
                    verdict=label,
                    confidence=0.5,
                    explanation=f"{label.value} explanation {index}",
                    supporting_sources=[f"chunk-{index}"],
                )
            )
    return out


def _claims_for(verdicts: list[JudgeVerdict]) -> list[Claim]:
    return [
        Claim(claim_id=v.claim_id, claim_text=f"Claim text for {v.claim_id}")
        for v in verdicts
    ]


# --- Legacy numeric score preservation -------------------------------------


def test_legacy_mapping_and_version_are_unchanged():
    assert VERDICT_SCORES == {
        S: 1.0,
        P: 0.6,
        N: 0.4,
        U: 0.0,
        C: 0.0,
    }
    assert RELIABILITY_SCORING_VERSION == "legacy_v1_mean"
    assert NEE_SHARE_OVERALL_THRESHOLD == 0.5


@pytest.mark.parametrize(
    "counts,expected",
    [
        ({"s": 1}, 1.0),
        ({"p": 1}, 0.6),
        ({"n": 1}, 0.4),
        ({"u": 1}, 0.0),
        ({"c": 1}, 0.0),
        ({"s": 1, "u": 1}, 0.5),
        ({"s": 1, "p": 1, "n": 1}, 0.67),  # 2.0 / 3 rounded to 2 decimals
        ({"s": 2, "c": 1}, 0.67),
        ({"p": 1, "n": 1, "u": 1, "c": 1}, 0.25),
    ],
)
def test_legacy_reliability_score_values_and_rounding(counts, expected):
    assert compute_reliability_score(_verdicts(**counts)) == expected


def test_legacy_reliability_score_empty_is_not_applicable():
    assert compute_reliability_score([]) == "Not Applicable"


def test_overall_verdict_is_not_derived_from_numeric_score():
    # Legacy thresholds gave score 0.5 -> Not Enough Evidence for Supported + Unsupported.
    verdicts = _verdicts(s=1, u=1)
    assert compute_reliability_score(verdicts) == 0.5
    assert compute_overall_verdict(verdicts) == Verdict.PARTIALLY_SUPPORTED
    # Legacy thresholds gave score 0.7 -> Partially Supported for Supported + NEE.
    verdicts = _verdicts(s=1, n=1)
    assert compute_reliability_score(verdicts) == 0.7
    assert compute_overall_verdict(verdicts) == Verdict.NOT_ENOUGH_EVIDENCE


# --- Decision table ---------------------------------------------------------

DECISION_TABLE = [
    # R0
    (dict(), Verdict.NOT_ENOUGH_EVIDENCE),
    # R1
    (dict(c=1), Verdict.CONTRADICTED),
    (dict(c=3), Verdict.CONTRADICTED),
    # R2 (any NEE share)
    (dict(s=2, c=1), Verdict.PARTIALLY_SUPPORTED),
    (dict(p=1, c=1), Verdict.PARTIALLY_SUPPORTED),
    (dict(s=1, p=1, c=1), Verdict.PARTIALLY_SUPPORTED),
    (dict(s=1, c=1, n=3), Verdict.PARTIALLY_SUPPORTED),
    (dict(s=1, c=1, u=1), Verdict.PARTIALLY_SUPPORTED),
    # R3
    (dict(c=1, u=1), Verdict.CONTRADICTED),
    (dict(c=2, u=1, n=1), Verdict.CONTRADICTED),
    (dict(c=1, n=1), Verdict.NOT_ENOUGH_EVIDENCE),  # share exactly 0.5
    (dict(c=1, n=2), Verdict.NOT_ENOUGH_EVIDENCE),
    (dict(c=1, u=1, n=2), Verdict.NOT_ENOUGH_EVIDENCE),  # share exactly 0.5
    (dict(c=3, n=2), Verdict.CONTRADICTED),  # share 0.4
    (dict(c=2, n=3), Verdict.NOT_ENOUGH_EVIDENCE),  # share 0.6
    # R4
    (dict(u=1), Verdict.UNSUPPORTED),
    (dict(u=3), Verdict.UNSUPPORTED),
    # R5 (includes all NEE)
    (dict(n=1), Verdict.NOT_ENOUGH_EVIDENCE),
    (dict(n=3), Verdict.NOT_ENOUGH_EVIDENCE),
    (dict(s=1, n=1), Verdict.NOT_ENOUGH_EVIDENCE),  # share exactly 0.5
    (dict(s=1, n=2), Verdict.NOT_ENOUGH_EVIDENCE),  # above
    (dict(s=4, n=6), Verdict.NOT_ENOUGH_EVIDENCE),
    (dict(s=5, n=5), Verdict.NOT_ENOUGH_EVIDENCE),
    (dict(p=1, u=1, n=2), Verdict.NOT_ENOUGH_EVIDENCE),  # share exactly 0.5
    (dict(u=1, n=1), Verdict.NOT_ENOUGH_EVIDENCE),  # share exactly 0.5
    (dict(u=1, n=3), Verdict.NOT_ENOUGH_EVIDENCE),
    # R6
    (dict(s=1), Verdict.SUPPORTED),
    (dict(s=3), Verdict.SUPPORTED),
    # R7 (includes all Partially Supported)
    (dict(p=1), Verdict.PARTIALLY_SUPPORTED),
    (dict(p=3), Verdict.PARTIALLY_SUPPORTED),
    (dict(s=3, n=1), Verdict.PARTIALLY_SUPPORTED),  # share 0.25
    (dict(s=6, n=4), Verdict.PARTIALLY_SUPPORTED),  # share 0.4
    (dict(s=2, n=1), Verdict.PARTIALLY_SUPPORTED),  # share 1/3
    (dict(s=1, u=1), Verdict.PARTIALLY_SUPPORTED),
    (dict(p=1, u=2, n=1), Verdict.PARTIALLY_SUPPORTED),  # share 0.25
    (dict(s=1, p=1), Verdict.PARTIALLY_SUPPORTED),
    # R8
    (dict(u=3, n=1), Verdict.UNSUPPORTED),  # share 0.25, no positive support
    (dict(u=2, n=1), Verdict.UNSUPPORTED),  # share 1/3
]


@pytest.mark.parametrize("counts,expected", DECISION_TABLE)
def test_decision_table(counts, expected):
    assert compute_overall_verdict(_verdicts(**counts)) == expected


def test_empty_claims_overall_is_nee_with_not_applicable_score():
    assert compute_overall_verdict([]) == Verdict.NOT_ENOUGH_EVIDENCE
    assert compute_reliability_score([]) == "Not Applicable"


@pytest.mark.parametrize("total", [4, 6, 8, 10, 100])
def test_nee_share_boundary_for_even_totals(total):
    """Below / equal / above 0.5 with positively supported remainder."""
    half = total // 2
    below = compute_overall_verdict(_verdicts(s=half + 1, n=total - half - 1))
    equal = compute_overall_verdict(_verdicts(s=half, n=half))
    above = compute_overall_verdict(_verdicts(s=half - 1, n=total - half + 1))
    assert below == Verdict.PARTIALLY_SUPPORTED
    assert equal == Verdict.NOT_ENOUGH_EVIDENCE
    assert above == Verdict.NOT_ENOUGH_EVIDENCE


@pytest.mark.parametrize("total", [3, 5, 7, 9, 101])
def test_nee_share_boundary_for_odd_totals(total):
    minority = total // 2
    majority = total - minority
    assert (
        compute_overall_verdict(_verdicts(s=majority, n=minority))
        == Verdict.PARTIALLY_SUPPORTED
    )
    assert (
        compute_overall_verdict(_verdicts(s=minority, n=majority))
        == Verdict.NOT_ENOUGH_EVIDENCE
    )


def test_threshold_uses_exact_integer_counts_not_rounded_share():
    # 4999 / 10000 is below 0.5 even though its rounded share (0.4999) shows no tie.
    assert compute_overall_verdict(_verdicts(s=5001, n=4999)) == Verdict.PARTIALLY_SUPPORTED
    assert compute_overall_verdict(_verdicts(s=5000, n=5000)) == Verdict.NOT_ENOUGH_EVIDENCE


def _all_count_vectors(max_total: int):
    for counts in product(range(max_total + 1), repeat=5):
        if sum(counts) <= max_total:
            yield counts


def _nee_share_at_least_half(n: int, total: int) -> bool:
    return Fraction(n, total) >= Fraction(1, 2)


@pytest.mark.parametrize("counts", list(_all_count_vectors(6)))
def test_exhaustive_invariants(counts):
    s, p, u, c, n = counts
    total = sum(counts)
    positive = s + p
    result = aggregate_overall_verdict(
        {
            Verdict.SUPPORTED.value: s,
            Verdict.PARTIALLY_SUPPORTED.value: p,
            Verdict.UNSUPPORTED.value: u,
            Verdict.CONTRADICTED.value: c,
            Verdict.NOT_ENOUGH_EVIDENCE.value: n,
        }
    )
    assert isinstance(result, Verdict)
    if total == 0:
        assert result == Verdict.NOT_ENOUGH_EVIDENCE
        return
    # All-Contradicted implies Contradicted (the converse does not hold: R3).
    if c == total:
        assert result == Verdict.CONTRADICTED
    # Contradicted mixed with positive support is always Partially Supported (R2).
    if c > 0 and positive > 0:
        assert result == Verdict.PARTIALLY_SUPPORTED
    # No Contradicted: NEE share at or above the threshold wins (R5), except all-U.
    if c == 0 and u != total:
        assert (result == Verdict.NOT_ENOUGH_EVIDENCE) == _nee_share_at_least_half(
            n, total
        )
    # Label-specific necessary conditions.
    if result == Verdict.SUPPORTED:
        assert s == total
    if result == Verdict.PARTIALLY_SUPPORTED:
        assert positive > 0
    if result == Verdict.UNSUPPORTED:
        assert c == 0 and positive == 0 and u > 0
        assert not _nee_share_at_least_half(n, total)
    if result == Verdict.CONTRADICTED:
        assert c > 0
        if c != total:
            # R3 residual: no positive support and NEE share below threshold.
            assert positive == 0
            assert not _nee_share_at_least_half(n, total)
    if result == Verdict.NOT_ENOUGH_EVIDENCE:
        assert positive == 0 or c == 0
        assert _nee_share_at_least_half(n, total)


def test_residual_contradicted_cases_are_distinct_from_all_contradicted():
    # R3 permits a mixed distribution to produce Contradicted.
    mixed = _verdicts(c=2, u=1, n=1)
    assert compute_verdict_distribution(mixed)[Verdict.CONTRADICTED.value] != len(mixed)
    assert compute_overall_verdict(mixed) == Verdict.CONTRADICTED
    # R3 yields NEE when the NEE share reaches the threshold.
    assert compute_overall_verdict(_verdicts(c=1, u=1, n=2)) == Verdict.NOT_ENOUGH_EVIDENCE


# --- Distribution -----------------------------------------------------------


def test_distribution_always_has_all_five_labels_even_when_empty():
    distribution = compute_verdict_distribution([])
    assert distribution == {label.value: 0 for label in LABELS}
    assert list(distribution) == [label.value for label in Verdict]


def test_distribution_counts_each_label():
    distribution = compute_verdict_distribution(_verdicts(s=2, p=1, u=3, c=4, n=5))
    assert distribution == {
        "Supported": 2,
        "Partially Supported": 1,
        "Unsupported": 3,
        "Contradicted": 4,
        "Not Enough Evidence": 5,
    }


# --- Unverified share -------------------------------------------------------


def test_unverified_share_empty_is_none():
    assert compute_unverified_share([]) is None


@pytest.mark.parametrize(
    "counts,expected",
    [
        (dict(s=1), 0.0),
        (dict(n=1), 1.0),
        (dict(s=1, n=1), 0.5),
        (dict(s=2, n=1), 0.3333),
        (dict(s=1, n=2), 0.6667),
        (dict(s=1, n=6), 0.8571),
        # Unsupported is an adjudicated finding, not part of the numerator.
        (dict(u=3, n=1), 0.25),
        (dict(u=2, c=1), 0.0),
    ],
)
def test_unverified_share_uses_nee_numerator_and_four_decimals(counts, expected):
    assert compute_unverified_share(_verdicts(**counts)) == expected


# --- Contradictions ---------------------------------------------------------


def test_material_contradictions_report_every_contradicted_verdict_in_order():
    verdicts = _verdicts(s=1, c=2, n=1)
    claims = _claims_for(verdicts)
    contradictions = collect_material_contradictions(claims, verdicts)
    contradicted = [v for v in verdicts if v.verdict == Verdict.CONTRADICTED]
    assert [item.claim_id for item in contradictions] == [
        v.claim_id for v in contradicted
    ]
    assert contradictions[0] == MaterialContradiction(
        claim_id=contradicted[0].claim_id,
        claim_text=f"Claim text for {contradicted[0].claim_id}",
        explanation=contradicted[0].explanation,
        supporting_sources=list(contradicted[0].supporting_sources),
    )


def test_material_contradictions_empty_without_contradicted_verdicts():
    verdicts = _verdicts(s=2, u=1, n=1)
    assert collect_material_contradictions(_claims_for(verdicts), verdicts) == []


def test_material_contradiction_with_unknown_claim_is_a_visible_error():
    verdicts = _verdicts(c=1)
    with pytest.raises(ValueError, match="unknown claim_id"):
        collect_material_contradictions([], verdicts)


def test_summary_metrics_derive_from_the_same_verdict_collection():
    verdicts = _verdicts(s=1, p=1, u=1, c=2, n=1)
    summary = summarize_claim_support(_claims_for(verdicts), verdicts)
    assert summary.overall_verdict == Verdict.PARTIALLY_SUPPORTED
    assert summary.verdict_distribution["Contradicted"] == 2
    assert summary.material_contradiction_count == 2
    assert summary.material_contradiction_count == (
        summary.verdict_distribution[Verdict.CONTRADICTED.value]
    )
    assert summary.unverified_share == round(1 / 6, 4)
    assert sum(summary.verdict_distribution.values()) == len(verdicts)


def test_summary_for_empty_result_is_computed_zero_not_missing():
    summary = summarize_claim_support([], [])
    assert summary.overall_verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert summary.verdict_distribution == {label.value: 0 for label in LABELS}
    assert summary.unverified_share is None
    assert summary.material_contradictions == []
    assert summary.material_contradiction_count == 0
