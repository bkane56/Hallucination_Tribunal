import pytest

from hallucination_tribunal.models.domain import Claim
from hallucination_tribunal.tribunal.query_builder import build_prosecutor_query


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
