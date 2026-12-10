"""Phase A: tribunal constants module contracts."""

from hallucination_tribunal.constants.tribunal import (
    DEFAULT_FINAL_K,
    DEFAULT_TRIBUNAL_INDEPENDENT_RETRIEVAL,
    MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL,
    NEE_SHARE_OVERALL_THRESHOLD,
    OVERALL_VERDICT_POLICY_VERSION,
    RELIABILITY_SCORING_VERSION,
    WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE,
)


def test_independent_retrieval_default_is_disabled():
    assert DEFAULT_TRIBUNAL_INDEPENDENT_RETRIEVAL is False


def test_scoring_version_strings_are_distinct():
    assert RELIABILITY_SCORING_VERSION == "legacy_v1_mean"
    assert OVERALL_VERDICT_POLICY_VERSION == "v2_distribution_aggregate_v1"
    assert RELIABILITY_SCORING_VERSION != OVERALL_VERDICT_POLICY_VERSION


def test_retrieval_budget_defaults():
    assert MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL == 8
    assert DEFAULT_FINAL_K == 6
    assert NEE_SHARE_OVERALL_THRESHOLD == 0.5
    assert WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE.startswith("OVERFLOW_")
