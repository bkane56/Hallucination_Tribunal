"""Phase F integration: gated verdicts -> claim-support metrics, persistence, history."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hallucination_tribunal.api.routes import _tribunal_ask_response
from hallucination_tribunal.constants.tribunal import (
    FINAL_RULING_STATUS_CLAIM_EXTRACTION_FAILED,
    FINAL_RULING_STATUS_CONSERVATIVE_FALLBACK,
    FINAL_RULING_STATUS_JUDGE_CITATION_FAILED,
    FINAL_RULING_STATUS_REVISION_VALIDATION_FAILED,
    FINAL_RULING_STATUS_VALIDATED,
    FINAL_RULING_STATUS_VALIDATED_AFTER_CORRECTION,
    OVERALL_VERDICT_POLICY_VERSION,
    RELIABILITY_SCORING_VERSION,
)
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.db import get_database
from hallucination_tribunal.models.domain import (
    Citation,
    Claim,
    RetrievedSource,
    TribunalResult,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.orchestrator import (
    TribunalOrchestrator,
    _final_ruling_validation_status,
)

FIXTURES = Path(__file__).parent / "fixtures"
ALL_LABELS = [label.value for label in Verdict]


def _source(chunk_id: str, text: str = "External APIs require approval.") -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id="doc-a",
        filename="policy.md",
        text=text,
        similarity_score=0.9,
    )


def _set_independent(monkeypatch, enabled: bool) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "true" if enabled else "false")
    get_settings.cache_clear()


CLAIMS = [
    Claim(claim_id="claim-supported", claim_text="Approval is required."),
    Claim(claim_id="claim-contradicted-valid", claim_text="APIs are banned outright."),
    Claim(claim_id="claim-contradicted-bad-cite", claim_text="No review is needed."),
    Claim(claim_id="claim-unsupported-no-adequacy", claim_text="Logs last ten years."),
]

# Judge output before mechanical gating. Two of the four verdicts must be downgraded.
JUDGE_LLM_OUTPUT = {
    "verdicts": [
        {
            "claim_id": "claim-supported",
            "verdict": "Supported",
            "confidence": 0.9,
            "relevance": "on_topic",
            "explanation": "Policy requires approval.",
            "supporting_sources": ["j1"],
        },
        {
            "claim_id": "claim-contradicted-valid",
            "verdict": "Contradicted",
            "confidence": 0.8,
            "relevance": "on_topic",
            "explanation": "Policy permits APIs after approval.",
            "supporting_sources": ["j1"],
        },
        {
            "claim_id": "claim-contradicted-bad-cite",
            "verdict": "Contradicted",
            "confidence": 0.8,
            "relevance": "on_topic",
            "explanation": "Cites a chunk that is not authorized.",
            "supporting_sources": ["fabricated-chunk"],
        },
        {
            "claim_id": "claim-unsupported-no-adequacy",
            "verdict": "Unsupported",
            "confidence": 0.7,
            "relevance": "on_topic",
            "explanation": "Nothing about retention.",
            "supporting_sources": ["j1"],
        },
    ]
}


async def _run_with_real_judge(monkeypatch, *, independent: bool, revision_telemetry=None):
    _set_independent(monkeypatch, independent)
    witness_chunk = _source("w1")
    prosecutor_chunk = _source("p1")
    judge_chunk = _source("j1")

    async def retrieve(query, top_k=None, document_ids=None, **kwargs):
        if not independent:
            return [judge_chunk]
        if "Evaluate evidentiary" in query or "Claim under adjudication" in query:
            return [judge_chunk]
        if "Investigate" in query or "Claim under investigation" in query:
            return [prosecutor_chunk]
        return [witness_chunk]

    with (
        patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService") as retrieval_cls,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            new_callable=AsyncMock,
        ) as witness,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.extract_claims",
            new_callable=AsyncMock,
        ) as claims,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
        ) as objections,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as revise,
        patch(
            "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
            new_callable=AsyncMock,
        ) as llm,
    ):
        retrieval = MagicMock()
        retrieval.retrieve = AsyncMock(side_effect=retrieve)
        retrieval_cls.return_value = retrieval
        witness.return_value = WitnessAnswer(
            answer_text="Approval is required.", citations=[Citation(document_name="policy.md")]
        )
        claims.return_value = list(CLAIMS)
        objections.return_value = []
        llm.return_value = JUDGE_LLM_OUTPUT

        async def revise_side_effect(*args, **kwargs):
            revise.last_telemetry = dict(revision_telemetry or {})
            return "Final ruling"

        revise.side_effect = revise_side_effect
        return await TribunalOrchestrator().run("Are APIs allowed?", document_ids=["doc-a"])


@pytest.mark.asyncio
@pytest.mark.parametrize("independent", [False, True], ids=["shared_retrieval", "independent_retrieval"])
async def test_metrics_derive_from_mechanically_gated_verdicts(monkeypatch, independent):
    result = await _run_with_real_judge(monkeypatch, independent=independent)

    by_claim = {v.claim_id: v.verdict for v in result.judge_verdicts}
    # Real gates downgraded these two; they must not be counted as contradicted/unsupported.
    assert by_claim == {
        "claim-supported": Verdict.SUPPORTED,
        "claim-contradicted-valid": Verdict.CONTRADICTED,
        "claim-contradicted-bad-cite": Verdict.NOT_ENOUGH_EVIDENCE,
        "claim-unsupported-no-adequacy": Verdict.NOT_ENOUGH_EVIDENCE,
    }
    assert result.verdict_distribution == {
        "Supported": 1,
        "Partially Supported": 0,
        "Unsupported": 0,
        "Contradicted": 1,
        "Not Enough Evidence": 2,
    }
    assert result.unverified_share == 0.5
    assert result.material_contradiction_count == 1
    assert [c.claim_id for c in result.material_contradictions] == [
        "claim-contradicted-valid"
    ]
    assert result.material_contradictions[0].supporting_sources == ["j1"]
    assert result.material_contradictions[0].claim_text == "APIs are banned outright."
    # Supported + Contradicted + NEE share 0.5 -> approved P4 (Partially Supported).
    assert result.overall_verdict == Verdict.PARTIALLY_SUPPORTED
    # Legacy numeric score uses the same gated verdicts: (1 + 0 + 0.4 + 0.4) / 4.
    assert result.reliability_score == 0.45
    assert result.reliability_scoring_version == RELIABILITY_SCORING_VERSION
    assert result.overall_verdict_policy_version == OVERALL_VERDICT_POLICY_VERSION
    assert (
        result.effective_configuration.overall_verdict_policy_version
        == OVERALL_VERDICT_POLICY_VERSION
    )
    assert result.effective_configuration.independent_retrieval is independent


@pytest.mark.asyncio
async def test_new_result_round_trips_through_sqlite_and_api(monkeypatch):
    result = await _run_with_real_judge(
        monkeypatch,
        independent=True,
        revision_telemetry={
            "used_fallback": False,
            "generation_passes": 1,
            "correction_attempts": 0,
            "authorized_chunk_ids": ["j1"],
        },
    )
    stored = await get_database().get_tribunal_result(result.tribunal_result_id)
    assert stored is not None
    for field in (
        "overall_verdict",
        "reliability_score",
        "verdict_distribution",
        "unverified_share",
        "material_contradiction_count",
        "material_contradictions",
        "final_ruling_validation_status",
        "overall_verdict_policy_version",
        "reliability_scoring_version",
    ):
        assert getattr(stored, field) == getattr(result, field), field
    assert stored.final_ruling_validation_status == FINAL_RULING_STATUS_VALIDATED

    body = _tribunal_ask_response(stored).model_dump(mode="json")
    assert body["verdict_distribution"]["Contradicted"] == 1
    assert body["unverified_share"] == 0.5
    assert body["material_contradiction_count"] == 1
    assert body["reliability_score"] == 0.45
    assert body["final_ruling_validation_status"] == FINAL_RULING_STATUS_VALIDATED


@pytest.mark.asyncio
@pytest.mark.parametrize("independent", [False, True], ids=["shared_retrieval", "independent_retrieval"])
async def test_empty_claims_store_computed_zeros_not_missing_metadata(monkeypatch, independent):
    _set_independent(monkeypatch, independent)
    with (
        patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService") as retrieval_cls,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            new_callable=AsyncMock,
        ) as witness,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.extract_claims",
            new_callable=AsyncMock,
        ) as claims,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
        ) as objections,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as revise,
    ):
        retrieval = MagicMock()
        retrieval.retrieve = AsyncMock(return_value=[_source("w1")])
        retrieval_cls.return_value = retrieval
        witness.return_value = WitnessAnswer(answer_text="Something.", citations=[])
        claims.return_value = []
        objections.return_value = []
        revise.return_value = "Final"
        result = await TribunalOrchestrator().run("Q?")

    assert result.overall_verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert result.reliability_score == "Not Applicable"
    assert result.verdict_distribution == {label: 0 for label in ALL_LABELS}
    assert result.unverified_share is None
    assert result.material_contradiction_count == 0
    assert result.material_contradictions == []
    assert result.overall_verdict_policy_version == OVERALL_VERDICT_POLICY_VERSION
    # No revision telemetry was recorded, so no validation status is inferred.
    assert result.final_ruling_validation_status is None
    stored = await get_database().get_tribunal_result(result.tribunal_result_id)
    assert stored.verdict_distribution == {label: 0 for label in ALL_LABELS}
    assert stored.material_contradiction_count == 0
    assert stored.unverified_share is None


# --- Final Ruling validation status (execution metadata only) ---------------


@pytest.mark.parametrize(
    "revision_map,flags,expected",
    [
        ({}, {}, None),
        ({"used_fallback": None}, {}, None),
        ({"used_fallback": False, "generation_passes": 0}, {}, None),
        (
            {"used_fallback": False, "generation_passes": 1, "correction_attempts": 0},
            {},
            FINAL_RULING_STATUS_VALIDATED,
        ),
        (
            {"used_fallback": False, "generation_passes": 2, "correction_attempts": 1},
            {},
            FINAL_RULING_STATUS_VALIDATED_AFTER_CORRECTION,
        ),
        ({"used_fallback": True}, {}, FINAL_RULING_STATUS_CONSERVATIVE_FALLBACK),
        (
            {"used_fallback": True},
            {"revision_failed_after_correction": True},
            FINAL_RULING_STATUS_REVISION_VALIDATION_FAILED,
        ),
        (
            {"used_fallback": True},
            {"citation_prevented_ruling": True},
            FINAL_RULING_STATUS_JUDGE_CITATION_FAILED,
        ),
        (
            {"used_fallback": True},
            {"extraction_failed": True},
            FINAL_RULING_STATUS_CLAIM_EXTRACTION_FAILED,
        ),
        (
            {"used_fallback": False, "generation_passes": 1},
            {"extraction_failed": True},
            FINAL_RULING_STATUS_CLAIM_EXTRACTION_FAILED,
        ),
    ],
)
def test_final_ruling_status_from_execution_metadata(revision_map, flags, expected):
    kwargs = {
        "extraction_failed": False,
        "citation_prevented_ruling": False,
        "revision_failed_after_correction": False,
        **flags,
    }
    assert _final_ruling_validation_status(revision_map, **kwargs) == expected


# --- Historical payload compatibility ---------------------------------------


async def _insert_raw_payload(fixture_name: str) -> str:
    raw_text = (FIXTURES / fixture_name).read_text(encoding="utf-8")
    raw = json.loads(raw_text)
    db = get_database()
    async with db.session() as conn:
        await conn.execute(
            """
            INSERT INTO tribunal_results (
                tribunal_result_id, question, final_answer, overall_verdict,
                reliability_score, payload, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                raw["tribunal_result_id"],
                raw["question"],
                raw["final_answer"],
                raw["overall_verdict"],
                str(raw["reliability_score"]),
                raw_text,
                raw["created_at"],
            ),
        )
    return raw["tribunal_result_id"]


@pytest.mark.asyncio
async def test_legacy_v1_sqlite_payload_reads_as_not_recorded():
    result_id = await _insert_raw_payload("legacy_tribunal_result_v1.json")
    stored = await get_database().get_tribunal_result(result_id)
    assert stored is not None
    assert stored.overall_verdict == Verdict.SUPPORTED
    assert stored.reliability_score == 1.0
    assert stored.overall_verdict_policy_version is None
    assert stored.verdict_distribution == {}
    assert stored.material_contradiction_count is None
    assert stored.unverified_share is None
    assert stored.final_ruling_validation_status is None
    body = _tribunal_ask_response(stored).model_dump(mode="json")
    assert body["material_contradiction_count"] is None
    assert body["unverified_share"] is None
    assert body["verdict_distribution"] == {}
    assert body["overall_verdict"] == "Supported"
    assert body["judge_verdict"][0]["claim_id"] == "claim-legacy-1"


@pytest.mark.asyncio
async def test_pre_phase_f_stamped_payload_is_not_recomputed_or_completed():
    """The premature policy stamp is preserved, not treated as proof of D3 aggregation."""
    result_id = await _insert_raw_payload("pre_phase_f_v2_stamped_result.json")
    stored = await get_database().get_tribunal_result(result_id)
    assert stored is not None
    # Historical numeric score and threshold-derived verdict are preserved. Under the
    # Phase F policy the same verdicts (Supported + Unsupported) would be Partially
    # Supported, so equality here proves nothing was recomputed on read.
    assert stored.reliability_score == 0.5
    assert stored.overall_verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert stored.overall_verdict_policy_version == OVERALL_VERDICT_POLICY_VERSION
    # Missing metadata is not invented.
    assert stored.verdict_distribution == {}
    assert stored.material_contradiction_count is None
    assert stored.unverified_share is None
    assert stored.final_ruling_validation_status is None
    assert isinstance(stored, TribunalResult)


def test_new_payload_dump_validates_back_with_all_fields():
    payload = json.loads((FIXTURES / "pre_phase_f_v2_stamped_result.json").read_text())
    payload.update(
        {
            "verdict_distribution": {label: 0 for label in ALL_LABELS},
            "material_contradiction_count": 0,
            "unverified_share": None,
        }
    )
    restored = TribunalResult.model_validate_json(
        TribunalResult.model_validate(payload).model_dump_json()
    )
    # A computed zero is distinguishable from a missing historical count.
    assert restored.material_contradiction_count == 0
    assert restored.verdict_distribution == {label: 0 for label in ALL_LABELS}
