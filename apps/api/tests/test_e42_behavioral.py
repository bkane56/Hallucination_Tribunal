"""Phase E.4.2 abstention, identifier, provenance, and telemetry regressions."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hallucination_tribunal.models.domain import (
    Claim,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.abstention import (
    drop_abstention_claims,
    is_application_canonical_abstention,
    is_pure_abstention,
)
from hallucination_tribunal.constants.revision_feedback import RevisionFeedbackKind
from hallucination_tribunal.tribunal.agents import extract_claims
from hallucination_tribunal.tribunal.claim_extraction import (
    extract_and_validate_witness_claims,
    witness_has_material_factual_content,
)
from hallucination_tribunal.tribunal.orchestrator import TribunalOrchestrator
from hallucination_tribunal.tribunal.revision import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    assemble_revision_evidence,
    authorized_chunk_ids_for_prompt,
    build_correction_user_content,
    build_revision_user_content,
)
from hallucination_tribunal.models.domain import JudgeVerdict
from hallucination_tribunal.tribunal.revision_feedback import RevisionFeedbackRecord


def test_pure_abstention_forms_are_recognized_exactly():
    assert is_application_canonical_abstention(INSUFFICIENT_EVIDENCE_ANSWER)
    assert is_pure_abstention("The provided documents do not contain enough evidence.")
    assert is_pure_abstention(INSUFFICIENT_EVIDENCE_ANSWER)
    assert not is_pure_abstention(
        "Approval is required. The provided documents do not contain enough evidence."
    )
    assert not is_pure_abstention("David Gilmour was never a member of the band.")
    assert not is_pure_abstention(
        "The documents state that approval is required, but the approver is uncertain."
    )
    assert not is_pure_abstention(
        "The documents state that the provided documents do not contain enough evidence about later members."
    )


def test_mixed_answer_remains_material_factual_content():
    mixed = (
        "Approval is required for external APIs. "
        "The provided documents do not contain enough evidence to name the approver."
    )
    assert witness_has_material_factual_content(mixed) is True
    assert witness_has_material_factual_content(
        "The provided documents do not contain enough evidence."
    ) is False


def test_drop_abstention_claims_keeps_factual_assertions():
    claims = [
        Claim(
            claim_id="a1",
            claim_text="The provided documents do not contain enough evidence.",
            extracted_from_sentence="The provided documents do not contain enough evidence.",
        ),
        Claim(
            claim_id="a2",
            claim_text="Approval is required for external APIs.",
            extracted_from_sentence="Approval is required for external APIs.",
        ),
        Claim(
            claim_id="a3",
            claim_text="The operator was never authorized.",
            extracted_from_sentence="The operator was never authorized.",
        ),
    ]
    kept = drop_abstention_claims(claims)
    assert [c.claim_id for c in kept] == ["a2", "a3"]


@pytest.mark.asyncio
async def test_pure_abstention_skips_extraction_llm():
    called = {"count": 0}

    async def call_llm(prompt_name, user_content, schema):
        called["count"] += 1
        raise AssertionError("pure abstention must not call extraction")

    result = await extract_and_validate_witness_claims(
        WitnessAnswer(
            answer_text="The provided documents do not contain enough evidence.",
            citations=[],
        ),
        call_llm=call_llm,
    )
    assert result.claims == []
    assert result.logical_llm_calls == 0
    assert result.ok is True
    assert called["count"] == 0


@pytest.mark.asyncio
async def test_mixed_abstention_preserves_factual_claims():
    answer = (
        "Approval is required for external APIs. "
        "The provided documents do not contain enough evidence."
    )

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required for external APIs.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "Approval is required for external APIs.",
                    },
                    {
                        "claim_text": "The provided documents do not contain enough evidence.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": (
                            "The provided documents do not contain enough evidence."
                        ),
                    },
                    {
                        "claim_text": "The request was never approved.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "Approval is required for external APIs.",
                    },
                ]
            }
        return {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "ok",
        }

    # The negative claim span is not present; it is dropped by origin filtering.
    # The factual approval claim must remain for review.
    result = await extract_and_validate_witness_claims(
        WitnessAnswer(answer_text=answer, citations=[]),
        call_llm=call_llm,
    )
    texts = [c.claim_text for c in result.claims]
    assert "Approval is required for external APIs." in texts
    assert "The provided documents do not contain enough evidence." not in texts


def _source() -> RetrievedSource:
    return RetrievedSource(
        chunk_id="c1",
        document_id="d1",
        filename="policy.md",
        text="Approval is required.",
        similarity_score=0.9,
    )


async def _run_abstention(independent: bool, monkeypatch, answer: str, sources):
    monkeypatch.setenv(
        "TRIBUNAL_INDEPENDENT_RETRIEVAL", "true" if independent else "false"
    )
    from hallucination_tribunal.core.config import get_settings

    get_settings.cache_clear()

    with (
        patch(
            "hallucination_tribunal.tribunal.orchestrator.RetrievalService"
        ) as mock_retrieval_cls,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            new_callable=AsyncMock,
        ) as mock_witness,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.extract_claims",
            new_callable=AsyncMock,
        ) as mock_extract,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
        ) as mock_objections,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_verdicts",
            new_callable=AsyncMock,
        ) as mock_verdicts,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as mock_revise,
    ):
        mock_retrieval = MagicMock()
        mock_retrieval.retrieve = AsyncMock(return_value=sources)
        mock_retrieval_cls.return_value = mock_retrieval
        mock_witness.return_value = WitnessAnswer(answer_text=answer, citations=[])
        mock_extract.return_value = [
            Claim(
                claim_id="should-not-extract",
                claim_text=answer,
                extracted_from_sentence=answer,
            )
        ]
        mock_objections.return_value = []
        mock_verdicts.return_value = []
        mock_revise.return_value = INSUFFICIENT_EVIDENCE_ANSWER
        result = await TribunalOrchestrator().run("Was the premise established?")
        return result, mock_extract, mock_objections, mock_verdicts


@pytest.mark.asyncio
@pytest.mark.parametrize("independent", [False, True])
async def test_pure_witness_abstention_uses_zero_claim_path(independent, monkeypatch):
    result, mock_extract, mock_objections, mock_verdicts = await _run_abstention(
        independent,
        monkeypatch,
        "The provided documents do not contain enough evidence.",
        [_source()],
    )
    mock_extract.assert_not_called()
    assert result.claims == []
    assert result.prosecutor_objections == []
    assert result.judge_verdicts == []
    assert result.overall_verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert result.reliability_score == "Not Applicable"
    assert result.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    stages = {item.stage: item for item in result.stage_telemetry}
    assert stages["claim_extraction"].logical_llm_calls == 0
    assert stages["prosecutor"].logical_llm_calls == 0
    assert stages["judge"].logical_llm_calls == 0
    trace_stages = {trace.stage.value for trace in result.retrieval_traces}
    assert "witness" in trace_stages
    assert "prosecutor" in trace_stages
    assert "judge" in trace_stages


@pytest.mark.asyncio
async def test_empty_pool_canonical_abstention_records_zero_llm_calls(monkeypatch):
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    from hallucination_tribunal.core.config import get_settings

    get_settings.cache_clear()
    with patch(
        "hallucination_tribunal.tribunal.orchestrator.RetrievalService"
    ) as mock_retrieval_cls:
        mock_retrieval = MagicMock()
        mock_retrieval.retrieve = AsyncMock(return_value=[])
        mock_retrieval_cls.return_value = mock_retrieval
        result = await TribunalOrchestrator().run(
            "Who were the original members?", document_ids=[]
        )
    assert result.claims == []
    assert result.prosecutor_objections == []
    assert result.judge_verdicts == []
    assert result.reliability_score == "Not Applicable"
    assert result.overall_verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert "do not contain enough evidence" in result.final_answer.lower()
    assert all(item.logical_llm_calls == 0 for item in result.stage_telemetry)
    assert result.stage_telemetry[-1].stage == "revision"
    assert result.stage_telemetry[-1].latency_ms is not None


@pytest.mark.asyncio
async def test_mixed_answer_still_extracts_and_reviews_claims(monkeypatch):
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    from hallucination_tribunal.core.config import get_settings

    get_settings.cache_clear()
    mixed = (
        "Approval is required for external APIs. "
        "The provided documents do not contain enough evidence."
    )
    with (
        patch(
            "hallucination_tribunal.tribunal.orchestrator.RetrievalService"
        ) as mock_retrieval_cls,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            new_callable=AsyncMock,
        ) as mock_witness,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.extract_claims",
            new_callable=AsyncMock,
        ) as mock_extract,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
        ) as mock_objections,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_verdicts",
            new_callable=AsyncMock,
        ) as mock_verdicts,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as mock_revise,
    ):
        mock_retrieval = MagicMock()
        mock_retrieval.retrieve = AsyncMock(return_value=[_source()])
        mock_retrieval_cls.return_value = mock_retrieval
        mock_witness.return_value = WitnessAnswer(answer_text=mixed, citations=[])
        mock_extract.return_value = [
            Claim(
                claim_id="claim-mixed",
                claim_text="Approval is required for external APIs.",
                extracted_from_sentence="Approval is required for external APIs.",
            )
        ]
        mock_objections.return_value = []
        mock_verdicts.return_value = []
        mock_revise.return_value = "Approval is required for external APIs."
        result = await TribunalOrchestrator().run("Is approval required?")
    mock_extract.assert_awaited()
    mock_objections.assert_awaited()
    mock_verdicts.assert_awaited()
    assert result.claims[0].claim_text == "Approval is required for external APIs."


def test_revision_prompt_distinguishes_claim_and_chunk_identifiers():
    claims = [Claim(claim_id="claim-aaa", claim_text="Approval is required.")]
    verdicts = [
        JudgeVerdict(
            claim_id="claim-aaa",
            verdict=Verdict.SUPPORTED,
            confidence=0.9,
            explanation="ok",
            supporting_sources=["chunk-bbb"],
        )
    ]
    pack = assemble_revision_evidence(
        claims,
        verdicts,
        sources=[
            RetrievedSource(
                chunk_id="chunk-bbb",
                document_id="d1",
                filename="policy.md",
                text="Approval is required.",
                similarity_score=0.9,
            )
        ],
    )
    ids = authorized_chunk_ids_for_prompt(pack)
    assert ids == ["chunk-bbb"]
    assert set(ids) == pack.supplied_chunk_ids
    prompt = build_revision_user_content(
        witness=WitnessAnswer(answer_text="Approval is required.", citations=[]),
        claims=claims,
        verdicts=verdicts,
        evidence_block=pack.evidence_block,
        authorized_chunk_ids=ids,
    )
    correction = build_correction_user_content(
        prior_answer="Approval is required.",
        feedback=[RevisionFeedbackRecord(kind=RevisionFeedbackKind.CITATION_INVALID)],
        claims=claims,
        verdicts=verdicts,
        evidence_block=pack.evidence_block,
        authorized_chunk_ids=ids,
    )
    for text in (prompt, correction):
        assert "docket_claim_id" in text
        assert "citation_chunk_ids" in text
        assert "chunk-bbb" in text
        assert "claim-aaa" in text
        assert "never in citation_chunk_ids" in text


def test_revision_module_has_no_unused_uuid_import():
    import hallucination_tribunal.tribunal.revision as revision_mod

    assert not hasattr(revision_mod, "uuid4")


@pytest.mark.asyncio
async def test_extract_claims_records_zero_retries_when_skipped():
    claims = await extract_claims(
        WitnessAnswer(
            answer_text="The provided documents do not contain enough evidence.",
            citations=[],
        )
    )
    assert claims == []
    assert extract_claims.last_telemetry["logical_llm_calls"] == 0
    assert extract_claims.last_telemetry["provider_retries"] == 0
    assert extract_claims.last_telemetry["provider_sdk_retries"] is None
