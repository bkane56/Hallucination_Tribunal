"""Phase C: independent Judge retrieval behind the feature flag."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hallucination_tribunal.constants.tribunal import (
    MAX_BATCH_RETRIEVAL_QUERIES,
    MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL,
    WARNING_DOCUMENT_SCOPE_VIOLATION,
    WARNING_EMPTY_RETRIEVAL,
    WARNING_EVIDENCE_CATALOG_CONFLICT,
    WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE,
    WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
    WARNING_RETRIEVAL_FAILED,
)
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.models.domain import (
    Citation,
    Claim,
    EvidenceOrigin,
    JudgeVerdict,
    ProsecutorObjection,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.orchestrator import TribunalOrchestrator
from hallucination_tribunal.tribunal.query_builder import (
    build_judge_query,
    build_prosecutor_query,
)
from hallucination_tribunal.tribunal.verdict_semantics import ClaimSearchStatus


def _source(
    chunk_id: str,
    *,
    document_id: str = "doc-a",
    filename: str = "policy.md",
    text: str = "text",
    score: float = 0.9,
) -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id=document_id,
        filename=filename,
        text=text,
        similarity_score=score,
    )


def _enable_independent_retrieval(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "true")
    get_settings.cache_clear()


def _disable_independent_retrieval(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    get_settings.cache_clear()


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_judge_finds_evidence_absent_from_witness_and_prosecutor(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    witness_chunk = _source("witness-only", text="APIs may be used after approval.")
    prosecutor_chunk = _source(
        "prosecutor-only",
        text="Some teams have used external APIs without approval.",
    )
    judge_chunk = _source(
        "judge-only",
        text="External APIs require prior written security approval.",
    )

    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Evaluate evidentiary" in query or "Claim under adjudication" in query:
            return [judge_chunk]
        if "Investigate" in query or "Claim under investigation" in query:
            return [prosecutor_chunk]
        return [witness_chunk]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(
        answer_text="APIs may be used after approval.",
        citations=[Citation(document_name="policy.md", chunk_id="witness-only")],
    )
    mock_claims.return_value = [
        Claim(claim_id="claim-1", claim_text="APIs may be used after approval.")
    ]
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="claim-1",
            verdict=Verdict.SUPPORTED,
            confidence=0.8,
            explanation="Judge evidence supports approval requirement.",
            supporting_sources=["judge-only"],
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run(
        "Are external APIs allowed?",
        document_ids=["doc-a"],
        top_k=1,
    )

    assert result.retrieved_sources == [witness_chunk]
    assert "judge-only" not in {s.chunk_id for s in result.retrieved_sources}
    assert "judge-only" in result.evidence_catalog.items
    assert EvidenceOrigin.JUDGE in result.evidence_catalog.items["judge-only"].origins
    assert "prosecutor-only" in result.evidence_catalog.items
    assert "witness-only" in result.evidence_catalog.items

    judge_traces = [t for t in result.retrieval_traces if t.stage == EvidenceOrigin.JUDGE]
    assert judge_traces
    assert "judge-only" in judge_traces[0].source_ids
    assert judge_traces[0].query != build_prosecutor_query(
        "Are external APIs allowed?",
        mock_claims.return_value,
    )

    verdict_kwargs = mock_verdicts.await_args.kwargs
    assert "judge-only" in {s.chunk_id for s in verdict_kwargs["judge_sources"]}
    assert "judge-only" not in {
        s.chunk_id for s in verdict_kwargs.get("witness_sources") or []
    }
    assert "judge-only" not in {
        s.chunk_id for s in verdict_kwargs.get("prosecutor_sources") or []
    }


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_false_prosecutor_accusation_rejected_when_judge_finds_support(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    witness_chunk = _source("w1", text="External APIs may be used after approval.")
    prosecutor_false = _source(
        "prosecutor-false",
        text="A draft note speculated that APIs might be banned.",
    )
    exculpatory = _source(
        "exculpatory-chunk",
        text="External APIs may be used after written security approval.",
    )

    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Evaluate evidentiary" in query:
            return [exculpatory]
        if "Investigate" in query:
            return [prosecutor_false]
        return [witness_chunk]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(
        answer_text="External APIs may be used after approval.",
        citations=[],
    )
    mock_claims.return_value = [
        Claim(
            claim_id="claim-1",
            claim_text="External APIs may be used after approval.",
        )
    ]
    mock_objections.return_value = [
        ProsecutorObjection(
            claim_id="claim-1",
            objection_type="contradicted",
            explanation="Policy allegedly bans all external APIs.",
            contradicted_by_sources=["prosecutor-false"],
        )
    ]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "Supported",
                "confidence": 0.86,
                "relevance": "on_topic",
                "explanation": "Independent evidence supports the claim; objection unproven.",
                "supporting_sources": ["exculpatory-chunk"],
                "recommended_revision": None,
            }
        ]
    }
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Are APIs allowed?", document_ids=["doc-a"])
    assert len(result.judge_verdicts) == 1
    assert result.judge_verdicts[0].verdict == Verdict.SUPPORTED
    assert result.judge_verdicts[0].verdict != Verdict.CONTRADICTED
    user_content = mock_llm.await_args.args[1]
    assert "allegations only" in user_content.lower()


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_genuine_contradiction_produces_contradicted(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    conflict = _source(
        "conflict-chunk",
        text="External APIs are prohibited for all production workloads.",
    )
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[conflict])
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(
        answer_text="External APIs may be used freely.",
        citations=[],
    )
    mock_claims.return_value = [
        Claim(
            claim_id="claim-1",
            claim_text="External APIs may be used freely in production.",
        )
    ]
    mock_objections.return_value = []
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "Contradicted",
                "confidence": 0.93,
                "relevance": "on_topic",
                "explanation": "Cited passage prohibits production use.",
                "supporting_sources": ["conflict-chunk"],
            }
        ]
    }
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Q?", document_ids=["doc-a"])
    assert result.judge_verdicts[0].verdict == Verdict.CONTRADICTED
    assert result.judge_verdicts[0].supporting_sources == ["conflict-chunk"]


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_adequate_retrieval_without_support_is_unsupported(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    on_topic = _source(
        "weekend-policy",
        text=(
            "Weekend production deployments may proceed after a single "
            "change-manager approval. A second approval is not required."
        ),
    )
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[on_topic])
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = [
        Claim(
            claim_id="claim-1",
            claim_text="Weekend deployments require two approvals.",
        )
    ]
    mock_objections.return_value = []
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "Unsupported",
                "confidence": 0.7,
                "relevance": "on_topic",
                "evidence_adequacy": "adequate_examined",
                "explanation": "On-topic evidence does not substantiate two approvals.",
                "supporting_sources": ["weekend-policy"],
            }
        ]
    }
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Q?")
    assert result.judge_verdicts[0].verdict == Verdict.UNSUPPORTED


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_off_topic_judge_retrieval_produces_nee(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    off_topic = _source(
        "password-chunk",
        text="Password rotation occurs every ninety days.",
    )
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[off_topic])
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = [
        Claim(
            claim_id="claim-1",
            claim_text="Contractors must complete annual security training.",
        )
    ]
    mock_objections.return_value = []
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "Unsupported",
                "confidence": 0.6,
                "relevance": "off_topic",
                "explanation": "Password policy is irrelevant to training.",
                "supporting_sources": [],
            }
        ]
    }
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Q?")
    assert result.judge_verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_empty_or_failed_judge_retrieval_forces_nee(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    witness_chunk = _source("w1", text="Some witness text.")
    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Evaluate evidentiary" in query:
            return []
        if "Investigate" in query:
            return []
        return [witness_chunk]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = [Claim(claim_id="claim-1", claim_text="A claim.")]
    mock_objections.return_value = []
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "Supported",
                "confidence": 0.99,
                "relevance": "on_topic",
                "explanation": "Should be gated to NEE.",
                "supporting_sources": ["invented"],
            }
        ]
    }
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Q?", document_ids=["doc-a"])
    assert result.judge_verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    judge_empty = [
        w
        for w in result.validation_warnings
        if w.code == WARNING_EMPTY_RETRIEVAL
        and w.claim_id == "claim-1"
        and "Judge retrieval" in w.message
    ]
    assert len(judge_empty) == 1
    # Mechanical gate must not append a second empty-retrieval warning.
    assert not any(
        w.code == WARNING_EMPTY_RETRIEVAL
        and w.claim_id == "claim-1"
        and "Mechanical retrieval gate" in w.message
        for w in result.validation_warnings
    )

    # Provider failure path.
    async def fail_judge(query, top_k=None, document_ids=None, **kwargs):
        if "Evaluate evidentiary" in query:
            raise TimeoutError("judge retrieve timed out")
        if "Investigate" in query:
            return []
        return [witness_chunk]

    mock_retrieval.retrieve = AsyncMock(side_effect=fail_judge)
    mock_retrieval_cls.return_value = mock_retrieval
    result_fail = await TribunalOrchestrator().run("Q?", document_ids=["doc-a"])
    assert result_fail.judge_verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(
        w.code == WARNING_RETRIEVAL_FAILED for w in result_fail.validation_warnings
    )


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_partially_supported_explains_unsupported_portion(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    partial = _source(
        "partial-chunk",
        text="External APIs require prior approval from security.",
    )
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[partial])
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = [
        Claim(
            claim_id="claim-1",
            claim_text=(
                "External APIs require approval and may be used in production "
                "without review."
            ),
        )
    ]
    mock_objections.return_value = []
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "Partially Supported",
                "confidence": 0.7,
                "relevance": "on_topic",
                "explanation": (
                    "Approval requirement is supported; production use without "
                    "review is not supported by the cited evidence."
                ),
                "supporting_sources": ["partial-chunk"],
            }
        ]
    }
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Q?")
    verdict = result.judge_verdicts[0]
    assert verdict.verdict == Verdict.PARTIALLY_SUPPORTED
    assert "not supported" in verdict.explanation.lower()


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_more_than_eight_claims_each_receive_one_verdict(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    claims = [
        Claim(claim_id=f"claim-{i}", claim_text=f"Claim text number {i}.")
        for i in range(MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL + 3)
    ]
    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Claims under adjudication" in query:
            # Overflow batch: inadequate retained evidence.
            return []
        return [_source(f"chunk-for-{hash(query) % 10_000}", text="Evidence body.")]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = claims
    mock_objections.return_value = []
    # LLM returns verdicts only for first 8; missing overflow must become NEE.
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": c.claim_id,
                "verdict": "Unsupported",
                "confidence": 0.6,
                "relevance": "on_topic",
                "explanation": "No support.",
                "supporting_sources": [],
            }
            for c in claims[:MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL]
        ]
    }
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Question?", top_k=2)
    assert len(result.judge_verdicts) == len(claims)
    assert {v.claim_id for v in result.judge_verdicts} == {c.claim_id for c in claims}
    overflow_ids = {c.claim_id for c in claims[MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL:]}
    for verdict in result.judge_verdicts:
        if verdict.claim_id in overflow_ids:
            assert verdict.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(
        w.code == WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE
        for w in result.validation_warnings
    )

    judge_traces = [t for t in result.retrieval_traces if t.stage == EvidenceOrigin.JUDGE]
    assert len(judge_traces) == MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL + min(
        MAX_BATCH_RETRIEVAL_QUERIES, 3
    )
    covered = set()
    for trace in judge_traces:
        covered.update(trace.claim_ids)
    assert covered == {c.claim_id for c in claims}


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_judge_scope_violation_never_reaches_context(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    in_scope = _source("in-scope", document_id="doc-a", text="In scope.")
    leaked = _source("leaked-judge", document_id="doc-z", text="Out of scope.")

    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        assert document_ids == ["doc-a"]
        if "Evaluate evidentiary" in query:
            return [in_scope, leaked]
        return [in_scope]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = [Claim(claim_id="claim-1", claim_text="A claim.")]
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="claim-1",
            verdict=Verdict.NOT_ENOUGH_EVIDENCE,
            confidence=0.3,
            explanation="NEE",
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run(
        "Question?", document_ids=["doc-a"], top_k=3
    )
    assert "leaked-judge" not in result.evidence_catalog.items
    assert any(
        w.code == WARNING_DOCUMENT_SCOPE_VIOLATION for w in result.validation_warnings
    )
    verdict_kwargs = mock_verdicts.await_args.kwargs
    assert all(src.chunk_id != "leaked-judge" for src in verdict_kwargs["judge_sources"])
    assert "leaked-judge" not in verdict_kwargs["allowed_chunk_ids"]
    judge_traces = [t for t in result.retrieval_traces if t.stage == EvidenceOrigin.JUDGE]
    assert judge_traces[0].candidate_count == 2
    assert judge_traces[0].retained_count == 1
    assert judge_traces[0].source_ids == ["in-scope"]


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_flag_off_skips_judge_independent_retrieval(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _disable_independent_retrieval(monkeypatch)
    shared = _source("shared", text="Shared body.")
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[shared])
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = [Claim(claim_id="claim-1", claim_text="A claim.")]
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="claim-1",
            verdict=Verdict.SUPPORTED,
            confidence=0.7,
            explanation="ok",
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Question?")
    assert mock_retrieval.retrieve.await_count == 1
    assert result.evidence_catalog is None
    assert [trace.stage.value for trace in result.retrieval_traces] == [
        "witness",
        "prosecutor",
        "judge",
    ]
    assert result.retrieval_traces[0].source_ids == ["shared"]
    # V1 generate_verdicts: no judge_sources kwarg.
    assert mock_verdicts.await_args.kwargs == {} or "judge_sources" not in (
        mock_verdicts.await_args.kwargs or {}
    )
    assert mock_verdicts.await_args.args[3] == [shared]


def test_judge_query_includes_objection_themes_without_copying_prosecutor():
    claim = Claim(claim_id="c1", claim_text="APIs require approval.")
    objections = [
        ProsecutorObjection(
            claim_id="c1",
            objection_type="contradicted",
            explanation="Draft note claimed a total ban.",
        )
    ]
    judge = build_judge_query("Are APIs allowed?", [claim], objections)
    prosecutor = build_prosecutor_query("Are APIs allowed?", [claim])
    assert judge != prosecutor
    assert "Draft note claimed a total ban." in judge
    assert "Allegations to verify or refute" in judge
    assert ClaimSearchStatus.ADEQUATE.value == "adequate"
    assert ClaimSearchStatus.OVERFLOW_UNVERIFIED.value == "overflow_unverified"


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_nonempty_overflow_batch_unsupported_becomes_nee(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    """O6: shared overflow retain must not authorize Unsupported for covered claims."""
    _enable_independent_retrieval(monkeypatch)
    claims = [
        Claim(claim_id=f"claim-{i}", claim_text=f"Claim text number {i}.")
        for i in range(MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL + 2)
    ]
    overflow_chunk = _source(
        "overflow-shared",
        text="Generic retention policy text unrelated to most overflow claims.",
    )
    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Claims under adjudication" in query:
            return [overflow_chunk]
        return [_source(f"chunk-{hash(query) % 10_000}", text="Per-claim body.")]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = claims
    mock_objections.return_value = []
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": c.claim_id,
                "verdict": "Unsupported",
                "confidence": 0.55,
                "relevance": "on_topic",
                "explanation": "No support found.",
                "supporting_sources": [],
            }
            for c in claims
        ]
    }
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Question?", top_k=2)
    overflow_ids = {c.claim_id for c in claims[MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL:]}
    for verdict in result.judge_verdicts:
        if verdict.claim_id in overflow_ids:
            assert verdict.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(
        w.code == WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED
        and w.claim_id in overflow_ids
        for w in result.validation_warnings
    )


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_false_prosecutor_allegation_rejected_when_judge_finds_support(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    """Focused reliability: false contradiction allegation + exculpatory Judge evidence."""
    _enable_independent_retrieval(monkeypatch)
    witness_chunk = _source("w1", text="External APIs may be used after approval.")
    prosecutor_false = _source(
        "prosecutor-false",
        text="A draft note speculated that APIs might be banned.",
    )
    exculpatory = _source(
        "exculpatory-chunk",
        text="External APIs may be used after written security approval.",
    )
    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Evaluate evidentiary" in query:
            return [exculpatory]
        if "Investigate" in query:
            return [prosecutor_false]
        return [witness_chunk]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(
        answer_text="External APIs may be used after approval.",
        citations=[],
    )
    mock_claims.return_value = [
        Claim(
            claim_id="claim-1",
            claim_text="External APIs may be used after approval.",
        )
    ]
    mock_objections.return_value = [
        ProsecutorObjection(
            claim_id="claim-1",
            objection_type="contradicted",
            explanation="Policy allegedly bans all external APIs.",
            contradicted_by_sources=["prosecutor-false"],
        )
    ]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "Supported",
                "confidence": 0.84,
                "relevance": "on_topic",
                "explanation": "Judge evidence supports the claim; allegation unproven.",
                "supporting_sources": ["exculpatory-chunk"],
            }
        ]
    }
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Are APIs allowed?")
    assert result.judge_verdicts[0].verdict == Verdict.SUPPORTED
    assert result.judge_verdicts[0].verdict != Verdict.CONTRADICTED
    assert "exculpatory-chunk" in result.judge_verdicts[0].supporting_sources


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_judge_catalog_conflict_is_isolated(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    witness_chunk = _source(
        "same-id",
        document_id="doc-a",
        text="First body from witness.",
    )
    conflicting = _source(
        "same-id",
        document_id="doc-a",
        text="Conflicting body from judge retrieval.",
    )
    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Evaluate evidentiary" in query:
            return [conflicting]
        return [witness_chunk]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = [Claim(claim_id="claim-1", claim_text="A claim.")]
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="claim-1",
            verdict=Verdict.NOT_ENOUGH_EVIDENCE,
            confidence=0.2,
            explanation="NEE",
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Q?", document_ids=["doc-a"])
    assert any(
        w.code == WARNING_EVIDENCE_CATALOG_CONFLICT for w in result.validation_warnings
    )
    assert result.evidence_catalog.items["same-id"].text == "First body from witness."
    judge_traces = [t for t in result.retrieval_traces if t.stage == EvidenceOrigin.JUDGE]
    assert WARNING_EVIDENCE_CATALOG_CONFLICT in judge_traces[0].warnings
    # Conflicting judge chunk must not enter Judge LLM context.
    assert mock_verdicts.await_args.kwargs["judge_sources"] == []
