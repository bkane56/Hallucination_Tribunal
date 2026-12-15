"""Backward compatibility for V1 persisted tribunal payloads and API shapes."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from hallucination_tribunal.api.routes import _tribunal_ask_response
from hallucination_tribunal.models.domain import TribunalResult
from hallucination_tribunal.models.schemas import TribunalAskResponse

FIXTURES = Path(__file__).parent / "fixtures"

_V1_BASE_PAYLOAD = {
    "tribunal_result_id": "r-legacy",
    "question": "q",
    "final_answer": "a",
    "overall_verdict": "Not Enough Evidence",
    "reliability_score": "Not Applicable",
    "retrieved_sources": [],
    "witness_answer": {
        "answer_text": "Insufficient evidence.",
        "citations": [],
    },
    "claims": [],
    "prosecutor_objections": [],
    "judge_verdict": [],
    "created_at": "2026-10-21T12:00:00",
}


def test_legacy_v1_payload_loads_as_tribunal_result():
    raw = json.loads(
        (FIXTURES / "legacy_tribunal_result_v1.json").read_text(encoding="utf-8")
    )
    result = TribunalResult.model_validate(raw)
    assert result.tribunal_result_id == "legacy-result-001"
    assert result.retrieval_traces == []
    assert result.evidence_catalog is None
    assert result.reliability_scoring_version is None
    assert result.overall_verdict_policy_version is None
    assert result.validation_warnings == []
    assert result.effective_configuration is None
    assert result.material_contradictions == []
    # Not recorded (historical), distinct from a computed zero count.
    assert result.material_contradiction_count is None
    assert result.verdict_distribution == {}
    assert result.unverified_share is None
    assert result.final_ruling_validation_status is None


def test_legacy_v1_payload_maps_to_ask_response():
    raw = json.loads(
        (FIXTURES / "legacy_tribunal_result_v1.json").read_text(encoding="utf-8")
    )
    result = TribunalResult.model_validate(raw)
    response = _tribunal_ask_response(result)
    assert isinstance(response, TribunalAskResponse)
    assert response.judge_verdict[0].claim_id == "claim-legacy-1"
    assert response.retrieval_traces == []
    assert response.evidence_catalog is None
    dumped = response.model_dump(mode="json")
    # Required V1 fields remain present
    assert dumped["question"] == "Are external LLM APIs allowed?"
    assert dumped["retrieved_sources"][0]["chunk_id"] == "chunk-legacy-1"


def test_ask_response_accepts_v1_shaped_dict_without_v2_keys():
    response = TribunalAskResponse.model_validate(_V1_BASE_PAYLOAD)
    assert response.material_contradiction_count is None
    assert response.unverified_share is None
    assert response.reliability_scoring_version is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("retrieval_traces", "not-a-list"),
        ("evidence_catalog", "not-an-object"),
        ("validation_warnings", {"code": "x"}),
        ("material_contradictions", "bad"),
        ("material_contradiction_count", "three"),
        ("verdict_distribution", ["Supported"]),
        ("unverified_share", [0.5]),
        ("final_ruling_validation_status", ["validated"]),
        ("effective_configuration", 42),
        ("reliability_scoring_version", ["legacy_v1_mean"]),
    ],
)
def test_malformed_optional_v2_fields_are_rejected(field, value):
    payload = {**_V1_BASE_PAYLOAD, field: value}
    with pytest.raises(ValidationError):
        TribunalAskResponse.model_validate(payload)

    domain_payload = {
        key: value_
        for key, value_ in _V1_BASE_PAYLOAD.items()
        if key != "judge_verdict"
    }
    domain_payload["judge_verdicts"] = _V1_BASE_PAYLOAD["judge_verdict"]
    domain_payload[field] = value
    with pytest.raises(ValidationError):
        TribunalResult.model_validate(domain_payload)
