import pytest

from hallucination_tribunal.models.domain import Claim, ProsecutorObjection
from hallucination_tribunal.tribunal.query_builder import (
    build_judge_query,
    build_prosecutor_query,
)


def test_build_prosecutor_query_single_claim_includes_question_and_claim():
    claim = Claim(claim_id="c1", claim_text="External APIs require approval.")
    query = build_prosecutor_query("Are external APIs allowed?", [claim])
    assert "Are external APIs allowed?" in query
    assert "External APIs require approval." in query
    assert query.lower().startswith("investigate")
    assert "confirm that" not in query.lower()
    assert "witness" not in query.lower()


def test_build_prosecutor_query_batch_numbers_claims():
    claims = [
        Claim(claim_id="c1", claim_text="Claim one requires approval."),
        Claim(claim_id="c2", claim_text="Claim two is prohibited."),
    ]
    query = build_prosecutor_query("Policy question?", claims)
    assert "(1) Claim one requires approval." in query
    assert "(2) Claim two is prohibited." in query
    assert "Policy question?" in query


def test_build_prosecutor_query_rejects_empty_claims():
    with pytest.raises(ValueError, match="at least one claim"):
        build_prosecutor_query("q", [])


def test_build_prosecutor_query_rejects_blank_claim_text():
    with pytest.raises(ValueError, match="non-empty claim text"):
        build_prosecutor_query("q", [Claim(claim_id="c1", claim_text="  ")])


def test_build_judge_query_is_distinct_from_prosecutor_query():
    claim = Claim(claim_id="c1", claim_text="External APIs require approval.")
    objections = [
        ProsecutorObjection(
            claim_id="c1",
            objection_type="contradicted",
            explanation="Policy prohibits production use.",
        )
    ]
    prosecutor = build_prosecutor_query("Are external APIs allowed?", [claim])
    judge = build_judge_query("Are external APIs allowed?", [claim], objections)
    assert prosecutor != judge
    assert judge.lower().startswith("evaluate evidentiary")
    assert "Claim under adjudication" in judge
    assert "Allegations to verify or refute" in judge
    assert "Investigate whether authorized documents" not in judge


def test_build_judge_query_batch_and_validation():
    claims = [
        Claim(claim_id="c1", claim_text="Claim one."),
        Claim(claim_id="c2", claim_text="Claim two."),
    ]
    query = build_judge_query("Policy question?", claims, [])
    assert "Claims under adjudication" in query
    assert "(1) Claim one." in query
    assert "(2) Claim two." in query
    with pytest.raises(ValueError, match="at least one claim"):
        build_judge_query("q", [])
    with pytest.raises(ValueError, match="non-empty claim text"):
        build_judge_query("q", [Claim(claim_id="c1", claim_text="  ")])
