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


# F-NB02: each distribution has a rounded Insufficient Evidence Share of exactly 0.5000,
# so only exact integer-count arithmetic separates the verdicts. Rounded-share
# comparison (share >= 0.5 after four-decimal rounding) would classify the first
# row, and a strict-greater comparison would classify the second row, incorrectly.
EXACT_THRESHOLD_CASES = [
    pytest.param(dict(s=5001, n=5000), Verdict.PARTIALLY_SUPPORTED, id="r7-5000-of-10001"),
    pytest.param(dict(s=5000, n=5000), Verdict.NOT_ENOUGH_EVIDENCE, id="r5-5000-of-10000"),
    pytest.param(dict(s=5000, n=5001), Verdict.NOT_ENOUGH_EVIDENCE, id="r5-5001-of-10001"),
    # The same threshold distinction inside the R3 residual contradiction policy
    # (Contradicted mixed with Unsupported and NEE, no positive support).
    pytest.param(dict(c=4001, u=1000, n=5000), Verdict.CONTRADICTED, id="r3-5000-of-10001"),
    pytest.param(dict(c=4000, u=1000, n=5000), Verdict.NOT_ENOUGH_EVIDENCE, id="r3-5000-of-10000"),
    pytest.param(dict(c=4000, u=1000, n=5001), Verdict.NOT_ENOUGH_EVIDENCE, id="r3-5001-of-10001"),
]


@pytest.mark.parametrize("counts,expected", EXACT_THRESHOLD_CASES)
def test_exact_threshold_arithmetic_differs_from_rounded_share(counts, expected):
    verdicts = _verdicts(**counts)
    nee = counts["n"]
    total = len(verdicts)
    assert total in (10000, 10001)
    # The rounded share is 0.5000 in every case, so it cannot decide the verdict.
    assert compute_unverified_share(verdicts) == 0.5
    assert round(nee / total, 4) == 0.5
    assert compute_overall_verdict(verdicts) == expected
    # The exact ratio, not the rounded one, decides.
    assert (Fraction(nee, total) >= Fraction(1, 2)) == (
        expected == Verdict.NOT_ENOUGH_EVIDENCE
    )
    summary = summarize_claim_support(_claims_for(verdicts), verdicts)
    assert summary.overall_verdict == expected
    assert summary.unverified_share == 0.5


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


# --- F-NB01: independently specified label regions -------------------------
#
# Each overall label is specified below as a flat predicate over the five counts.
# The regions are written from the approved policy (R0-R8), use only integer
# arithmetic, and do not apply a first-match ordering. For every count vector
# exactly one region must hold, and the production label must be that region's
# label. This is a specification of the policy, not a copy of the implementation.


def _is_supported(s, p, u, c, n):
    total = s + p + u + c + n
    return total > 0 and s == total


def _is_contradicted(s, p, u, c, n):
    total = s + p + u + c + n
    if total == 0:
        return False
    all_contradicted = c == total
    # R3 residual: contradiction with no positive support and NEE share below 0.5.
    residual = c > 0 and s + p == 0 and 2 * n < total
    return all_contradicted or residual


def _is_partially_supported(s, p, u, c, n):
    total = s + p + u + c + n
    positive = s + p
    # R2: any contradiction alongside positive support, regardless of NEE share.
    contradiction_with_support = c > 0 and positive > 0
    # R7: no contradiction, positive support, NEE share below 0.5, not all Supported.
    uncontradicted_partial = (
        total > 0 and c == 0 and positive > 0 and 2 * n < total and s < total
    )
    return contradiction_with_support or uncontradicted_partial


def _is_unsupported(s, p, u, c, n):
    total = s + p + u + c + n
    # R4 and R8: no contradiction, no positive support, NEE share below 0.5.
    return total > 0 and c == 0 and s + p == 0 and 2 * n < total


def _is_not_enough_evidence(s, p, u, c, n):
    total = s + p + u + c + n
    if total == 0:
        return True  # R0
    # R5 and the R3 NEE outcome: NEE share at least 0.5 when contradiction does not
    # coexist with positive support.
    return 2 * n >= total and (c == 0 or s + p == 0)


REGIONS = {
    Verdict.SUPPORTED: _is_supported,
    Verdict.PARTIALLY_SUPPORTED: _is_partially_supported,
    Verdict.UNSUPPORTED: _is_unsupported,
    Verdict.CONTRADICTED: _is_contradicted,
    Verdict.NOT_ENOUGH_EVIDENCE: _is_not_enough_evidence,
}


def _expected_label(counts) -> Verdict:
    matching = [label for label, region in REGIONS.items() if region(*counts)]
    assert len(matching) == 1, f"regions are not a partition for {counts}: {matching}"
    return matching[0]


def _distribution(counts) -> dict[str, int]:
    return {
        label.value: count
        for label, count in zip((S, P, U, C, N), counts, strict=True)
    }


EXHAUSTIVE_MAX_TOTAL = 8
ALL_VECTORS = list(_all_count_vectors(EXHAUSTIVE_MAX_TOTAL))


def test_label_regions_partition_every_count_vector():
    # Mutually exclusive and collectively exhaustive over every vector checked.
    assert len(ALL_VECTORS) == 1287  # C(8 + 5, 5) vectors with total <= 8
    for counts in ALL_VECTORS:
        _expected_label(counts)


def test_every_count_vector_receives_exactly_the_specified_label():
    mismatches = [
        (counts, _expected_label(counts), aggregate_overall_verdict(_distribution(counts)))
        for counts in ALL_VECTORS
        if aggregate_overall_verdict(_distribution(counts)) != _expected_label(counts)
    ]
    assert mismatches == []


def test_every_label_is_reachable_in_the_exhaustive_set():
    reached = {_expected_label(counts) for counts in ALL_VECTORS}
    assert reached == set(Verdict)


def test_named_policy_guarantees_over_every_count_vector():
    for counts in ALL_VECTORS:
        s, p, u, c, n = counts
        total = sum(counts)
        result = aggregate_overall_verdict(_distribution(counts))
        # R0: empty distributions are Not Enough Evidence.
        if total == 0:
            assert result == Verdict.NOT_ENOUGH_EVIDENCE
        # All Supported produces Supported, and only all Supported produces Supported.
        assert (result == Verdict.SUPPORTED) == (total > 0 and s == total), counts
        # All Contradicted produces Contradicted.
        if total > 0 and c == total:
            assert result == Verdict.CONTRADICTED
        # Contradiction precedence: Contradicted with positive support is never
        # Contradicted, Supported or NEE; it is Partially Supported.
        if c > 0 and s + p > 0:
            assert result == Verdict.PARTIALLY_SUPPORTED, counts
        # A distribution containing Contradicted can never be Supported or Unsupported.
        if c > 0:
            assert result not in (Verdict.SUPPORTED, Verdict.UNSUPPORTED), counts


@pytest.mark.parametrize("total", range(1, EXHAUSTIVE_MAX_TOTAL + 1))
def test_exact_nee_threshold_over_every_vector_with_no_contradiction(total):
    for counts in ALL_VECTORS:
        s, p, u, c, n = counts
        if sum(counts) != total or c != 0 or s + p == 0:
            continue
        result = aggregate_overall_verdict(_distribution(counts))
        at_or_above = Fraction(n, total) >= Fraction(1, 2)
        if at_or_above:
            assert result == Verdict.NOT_ENOUGH_EVIDENCE, counts
        elif s == total:
            assert result == Verdict.SUPPORTED, counts
        else:
            assert result == Verdict.PARTIALLY_SUPPORTED, counts


def _substitute(label_from: Verdict, label_to: Verdict, applies):
    """Mutant: relabel results of `label_from` as `label_to` on vectors where `applies`."""

    def mutant(distribution: dict[str, int]) -> Verdict:
        result = aggregate_overall_verdict(distribution)
        counts = tuple(distribution[label.value] for label in (S, P, U, C, N))
        if result == label_from and applies(counts):
            return label_to
        return result

    return mutant


MUTANTS = {
    "all-supported-as-partially-supported": _substitute(S, P, lambda c: True),
    "partially-supported-as-supported": _substitute(P, S, lambda c: True),
    "empty-as-unsupported": _substitute(N, U, lambda c: sum(c) == 0),
    "all-contradicted-as-nee": _substitute(C, N, lambda c: c[3] == sum(c)),
    "all-contradicted-as-partially-supported": _substitute(C, P, lambda c: c[3] == sum(c)),
    "residual-contradicted-as-nee": _substitute(C, N, lambda c: c[3] != sum(c)),
    "contradiction-with-support-as-contradicted": _substitute(P, C, lambda c: c[3] > 0),
    "contradiction-with-support-as-nee": _substitute(P, N, lambda c: c[3] > 0),
    "nee-tie-as-partially-supported": _substitute(
        N, P, lambda c: sum(c) > 0 and 2 * c[4] == sum(c) and c[0] + c[1] > 0
    ),
    "nee-majority-as-unsupported": _substitute(N, U, lambda c: 2 * c[4] > sum(c)),
    "unsupported-as-nee": _substitute(U, N, lambda c: True),
    "unsupported-as-contradicted": _substitute(U, C, lambda c: True),
    "all-nee-as-unsupported": _substitute(N, U, lambda c: sum(c) > 0 and c[4] == sum(c)),
}


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_label_substitution_mutants_are_detected(name):
    """The strengthened assertions fail for every incorrect label substitution."""
    mutant = MUTANTS[name]
    detected = [
        counts
        for counts in ALL_VECTORS
        if mutant(_distribution(counts)) != _expected_label(counts)
    ]
    assert detected, f"mutant {name} was not detected by the exhaustive oracle"


def test_invariant_checks_alone_miss_the_all_supported_substitution():
    """Documents F-NB01: the former invariants do not require the exact label.

    An all-Supported distribution relabelled Partially Supported satisfies every
    necessary condition in the old invariant test (Partially Supported only needs
    positive support), while the region oracle rejects it.
    """
    distribution = _distribution((3, 0, 0, 0, 0))
    mutant = MUTANTS["all-supported-as-partially-supported"]
    result = mutant(distribution)
    assert result == Verdict.PARTIALLY_SUPPORTED
    assert (3 + 0) > 0  # old necessary condition for Partially Supported holds
    assert result != _expected_label((3, 0, 0, 0, 0))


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
