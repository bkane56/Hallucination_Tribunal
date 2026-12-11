"""Phase B: independent Prosecutor retrieval behind the feature flag."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hallucination_tribunal.constants.tribunal import (
    MAX_BATCH_RETRIEVAL_QUERIES,
    MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL,
    WARNING_EVIDENCE_CATALOG_CONFLICT,
    WARNING_DUPLICATE_OBJECTION,
    WARNING_EMPTY_RETRIEVAL,
    WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE,
    WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
    WARNING_PROSECUTOR_MALFORMED_OBJECTION,
    WARNING_RETRIEVAL_FAILED,
    WARNING_UNKNOWN_CHUNK_ID,
    WARNING_UNKNOWN_CLAIM_ID,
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
from hallucination_tribunal.tribunal.agents import generate_objections
from hallucination_tribunal.tribunal.orchestrator import (
    TribunalOrchestrator,
    _split_overflow_batches,
)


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


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_prosecutor_finds_contradiction_absent_from_witness_topk(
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
        "witness-only",
        text="External LLM APIs may be used after approval.",
    )
    contradiction = _source(
        "contradict-chunk",
        text="External LLM APIs are prohibited for all production workloads.",
    )

    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Investigate" in query or "Claim under investigation" in query:
            return [contradiction]
        return [witness_chunk]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval

    mock_witness.return_value = WitnessAnswer(
        answer_text="External APIs may be used after approval.",
        citations=[Citation(document_name="policy.md", chunk_id="witness-only")],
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
            explanation="Policy prohibits production use.",
            contradicted_by_sources=["contradict-chunk"],
        )
    ]
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="claim-1",
            verdict=Verdict.CONTRADICTED,
            confidence=0.8,
            explanation="Conflict found.",
        )
    ]
    mock_revise.return_value = "Revised answer."

    result = await TribunalOrchestrator().run(
        "Are external APIs allowed?",
        document_ids=["doc-a"],
        top_k=1,
    )

    assert result.retrieved_sources == [witness_chunk]
    assert result.evidence_catalog is not None
    assert "contradict-chunk" in result.evidence_catalog.items
    assert EvidenceOrigin.PROSECUTOR in result.evidence_catalog.items[
        "contradict-chunk"
    ].origins
    assert any(
        t.stage == EvidenceOrigin.PROSECUTOR and "contradict-chunk" in t.source_ids
        for t in result.retrieval_traces
    )
    # Witness top-K did not include the contradiction; prosecutor path did.
    assert "contradict-chunk" not in {s.chunk_id for s in result.retrieved_sources}

    objection_kwargs = mock_objections.await_args.kwargs
    assert "contradict-chunk" in {
        s.chunk_id for s in objection_kwargs["prosecutor_sources"]
    }


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_prosecutor_retrieval_honors_document_ids_scope(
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
    leaked = _source("leaked", document_id="doc-c", text="Out of scope.")

    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        assert document_ids == ["doc-a"]
        if "Investigate" in query:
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
            confidence=0.4,
            explanation="NEE",
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run(
        "Question?", document_ids=["doc-a"], top_k=3
    )

    assert "leaked" not in result.evidence_catalog.items
    assert "in-scope" in result.evidence_catalog.items
    assert any(
        w.code == "DOCUMENT_SCOPE_VIOLATION" for w in result.validation_warnings
    )
    prosecutor_traces = [
        t for t in result.retrieval_traces if t.stage == EvidenceOrigin.PROSECUTOR
    ]
    assert prosecutor_traces
    assert prosecutor_traces[0].candidate_count == 2
    assert prosecutor_traces[0].retained_count == 1
    assert prosecutor_traces[0].source_ids == ["in-scope"]
    # Prosecutor context must not receive the leaked witness/prosecutor chunk.
    objection_args = mock_objections.await_args
    assert all(
        src.chunk_id != "leaked"
        for src in objection_args.args[2]
    )
    assert all(
        src.chunk_id != "leaked"
        for src in objection_args.kwargs["prosecutor_sources"]
    )


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_duplicate_chunk_preserves_multi_origin_provenance(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    shared = _source("shared-chunk", text="Shared evidence body.")

    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[shared])
    mock_retrieval_cls.return_value = mock_retrieval

    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = [Claim(claim_id="claim-1", claim_text="Shared claim.")]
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
    item = result.evidence_catalog.items["shared-chunk"]
    assert set(item.origins) == {
        EvidenceOrigin.WITNESS,
        EvidenceOrigin.PROSECUTOR,
        EvidenceOrigin.JUDGE,
    }


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_overflow_claims_covered_by_batch_traces(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)

    claims = [
        Claim(claim_id=f"claim-{i}", claim_text=f"Claim text number {i}.")
        for i in range(MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL + 3)
    ]
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(
        return_value=[_source("chunk-x", text="Evidence body.")]
    )
    mock_retrieval_cls.return_value = mock_retrieval

    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = claims
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id=c.claim_id,
            verdict=Verdict.NOT_ENOUGH_EVIDENCE,
            confidence=0.4,
            explanation="deferred",
        )
        for c in claims
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Question?", top_k=2)

    prosecutor_traces = [
        t for t in result.retrieval_traces if t.stage == EvidenceOrigin.PROSECUTOR
    ]
    # 8 per-claim + up to 2 overflow batches
    assert len(prosecutor_traces) == MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL + min(
        MAX_BATCH_RETRIEVAL_QUERIES, 3
    )

    covered = set()
    for trace in prosecutor_traces:
        covered.update(trace.claim_ids)
    assert covered == {c.claim_id for c in claims}

    judge_traces = [
        t for t in result.retrieval_traces if t.stage == EvidenceOrigin.JUDGE
    ]
    # retrieve: 1 witness + prosecutor traces + judge traces
    assert mock_retrieval.retrieve.await_count == 1 + len(prosecutor_traces) + len(
        judge_traces
    )


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_overflow_empty_retained_marks_inadequate_evidence(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    claims = [
        Claim(claim_id=f"claim-{i}", claim_text=f"Claim {i} about policy.")
        for i in range(MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL + 2)
    ]

    mock_retrieval = MagicMock()
    prosecutor_calls = {"n": 0}

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Investigate" not in query:
            return [_source("witness", text="Witness evidence.")]
        prosecutor_calls["n"] += 1
        # First eight per-claim retrievals succeed; overflow batches retain nothing.
        if prosecutor_calls["n"] <= MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL:
            return [_source(f"pc-{prosecutor_calls['n']}", text="Per-claim evidence.")]
        return []

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval

    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = claims
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id=c.claim_id,
            verdict=Verdict.NOT_ENOUGH_EVIDENCE,
            confidence=0.3,
            explanation="NEE",
        )
        for c in claims
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Question?")
    overflow_ids = {c.claim_id for c in claims[MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL:]}
    warned = {
        w.claim_id
        for w in result.validation_warnings
        if w.code == WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE
    }
    assert overflow_ids <= warned


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_prosecutor_retrieval_failure_attaches_warning(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)

    mock_retrieval = MagicMock()
    call_count = {"n": 0}

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return [_source("w1", text="Witness.")]
        raise TimeoutError("retrieval timed out")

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

    result = await TribunalOrchestrator().run("Question?")
    assert any(w.code == WARNING_RETRIEVAL_FAILED for w in result.validation_warnings)
    assert result.prosecutor_objections == []


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_generate_objections_independent_drops_unknown_ids(mock_llm):
    claims = [Claim(claim_id="claim-1", claim_text="Claim text.")]
    witness = WitnessAnswer(answer_text="Witness", citations=[])
    sources = [_source("c1", text="Evidence.")]
    mock_llm.return_value = {
        "objections": [
            {
                "claim_id": "unknown-claim",
                "objection_type": "unsupported",
                "explanation": "bad",
                "contradicted_by_sources": ["missing-chunk"],
            },
            {
                "claim_id": "claim-1",
                "objection_type": "contradicted",
                "explanation": "ok",
                "contradicted_by_sources": ["c1", "missing-chunk"],
            },
        ]
    }
    warnings = []
    objections = await generate_objections(
        claims,
        witness,
        sources,
        prosecutor_sources=[_source("c1", text="Evidence.")],
        allowed_chunk_ids={"c1"},
        collect_warnings=warnings,
    )
    assert len(objections) == 1
    assert objections[0].contradicted_by_sources == ["c1"]
    codes = {w.code for w in warnings}
    assert WARNING_UNKNOWN_CLAIM_ID in codes
    assert WARNING_UNKNOWN_CHUNK_ID in codes


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_generate_objections_independent_llm_failure_returns_empty(mock_llm):
    mock_llm.side_effect = ValueError("bad json")
    warnings = []
    objections = await generate_objections(
        [Claim(claim_id="claim-1", claim_text="Claim")],
        WitnessAnswer(answer_text="W", citations=[]),
        [_source("c1")],
        prosecutor_sources=[],
        collect_warnings=warnings,
    )
    assert objections == []
    assert any(w.code == "PROSECUTOR_LLM_FAILED" for w in warnings)


def test_split_overflow_batches_respects_cap():
    claims = [Claim(claim_id=f"c{i}", claim_text=f"t{i}") for i in range(5)]
    batches = _split_overflow_batches(claims, max_batches=2)
    assert len(batches) == 2
    assert sum(len(b) for b in batches) == 5


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_independent_path_with_no_claims_skips_prosecutor_retrieval(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[_source("w1")])
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = []
    mock_objections.return_value = []
    mock_verdicts.return_value = []
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Question?")
    assert mock_retrieval.retrieve.await_count == 1
    assert result.evidence_catalog is not None
    assert any(t.stage == EvidenceOrigin.WITNESS for t in result.retrieval_traces)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_per_claim_empty_retrieval_warns(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Investigate" in query:
            return []
        return [_source("w1")]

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

    result = await TribunalOrchestrator().run("Question?")
    assert any(w.code == WARNING_EMPTY_RETRIEVAL for w in result.validation_warnings)
    assert not any(
        w.code == WARNING_RETRIEVAL_FAILED for w in result.validation_warnings
    )


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_generate_objections_independent_malformed_entries(mock_llm):
    mock_llm.return_value = {
        "objections": [
            "not-an-object",
            {
                "claim_id": "claim-1",
                "objection_type": "unsupported",
                "explanation": "x",
                "contradicted_by_sources": "bad",
            },
            {
                "claim_id": "claim-1",
                "objection_type": "unsupported",
                "explanation": "y",
                "contradicted_by_sources": ["c1", 123],
            },
        ]
    }
    warnings = []
    objections = await generate_objections(
        [Claim(claim_id="claim-1", claim_text="Claim")],
        WitnessAnswer(answer_text="W", citations=[]),
        [_source("c1")],
        prosecutor_sources=[_source("c1")],
        allowed_chunk_ids={"c1"},
        collect_warnings=warnings,
    )
    # Phase D: keep first objection per claim_id; duplicate is flagged, not remapped.
    assert len(objections) == 1
    assert objections[0].contradicted_by_sources == []
    assert any(w.code == WARNING_PROSECUTOR_MALFORMED_OBJECTION for w in warnings)
    assert any(w.code == WARNING_DUPLICATE_OBJECTION for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_catalog_conflict_isolates_item_and_keeps_valid_evidence(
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
        "shared-id",
        document_id="doc-a",
        filename="a.md",
        text="Witness body.",
    )
    conflicting = _source(
        "shared-id",
        document_id="doc-b",
        filename="b.md",
        text="Different body.",
    )
    valid_other = _source(
        "ok-chunk",
        document_id="doc-a",
        filename="a.md",
        text="Other evidence.",
    )

    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Investigate" in query:
            return [conflicting, valid_other]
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
            confidence=0.3,
            explanation="NEE",
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Question?", document_ids=["doc-a", "doc-b"])

    assert "shared-id" in result.evidence_catalog.items
    assert result.evidence_catalog.items["shared-id"].document_id == "doc-a"
    assert result.evidence_catalog.items["shared-id"].text == "Witness body."
    assert "ok-chunk" in result.evidence_catalog.items
    assert any(
        w.code == WARNING_EVIDENCE_CATALOG_CONFLICT for w in result.validation_warnings
    )
    prosecutor_sources = mock_objections.await_args.kwargs["prosecutor_sources"]
    assert {s.chunk_id for s in prosecutor_sources} == {"ok-chunk"}
    prosecutor_trace = next(
        t for t in result.retrieval_traces if t.stage == EvidenceOrigin.PROSECUTOR
    )
    assert "ok-chunk" in prosecutor_trace.source_ids
    assert "shared-id" not in prosecutor_trace.source_ids
    assert prosecutor_trace.candidate_count == 2
    assert prosecutor_trace.retained_count == 1


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_overflow_batch_with_evidence_marks_semantic_adequacy_unverified(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    claims = [
        Claim(claim_id=f"claim-{i}", claim_text=f"Claim text number {i}.")
        for i in range(MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL + 2)
    ]
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(
        return_value=[_source("chunk-x", text="Some batch evidence.")]
    )
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Answer", citations=[])
    mock_claims.return_value = claims
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id=c.claim_id,
            verdict=Verdict.NOT_ENOUGH_EVIDENCE,
            confidence=0.4,
            explanation="deferred",
        )
        for c in claims
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Question?", top_k=2)
    overflow_ids = {c.claim_id for c in claims[MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL:]}
    unverified = {
        w.claim_id
        for w in result.validation_warnings
        if w.code == WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED
    }
    assert overflow_ids <= unverified
    # Final NEE classification remains Phase C; Phase B only records the warning.
    assert not any(
        w.code == WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE
        for w in result.validation_warnings
    )


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_operational_timeout_warns_but_programming_error_propagates(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    mock_retrieval = MagicMock()
    call_count = {"n": 0}

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return [_source("w1")]
        raise TimeoutError("embed timed out")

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

    result = await TribunalOrchestrator().run("Question?")
    assert any(w.code == WARNING_RETRIEVAL_FAILED for w in result.validation_warnings)

    # Programming errors must not be disguised as retrieval failures.
    mock_retrieval.retrieve = AsyncMock(
        side_effect=[
            [_source("w1")],
            AttributeError("bug in retrieval adapter"),
        ]
    )
    mock_retrieval_cls.return_value = mock_retrieval
    with pytest.raises(AttributeError, match="bug in retrieval adapter"):
        await TribunalOrchestrator().run("Question?")


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_independent_path_integration_runs_generate_objections(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_verdicts,
    mock_revise,
    mock_llm,
    monkeypatch,
):
    """Exercise independent retrieval + real generate_objections with mocked LLM."""
    _enable_independent_retrieval(monkeypatch)
    witness_chunk = _source("w1", text="Approval may be required.")
    contradict = _source("c-contradict", text="External APIs are prohibited.")

    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        if "Investigate" in query:
            return [contradict]
        return [witness_chunk]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="Approval may be required.", citations=[])
    mock_claims.return_value = [
        Claim(claim_id="claim-1", claim_text="Approval may be required.")
    ]
    mock_llm.return_value = {
        "objections": [
            {
                "claim_id": "claim-1",
                "objection_type": "contradicted",
                "explanation": "Prohibition found.",
                "missing_evidence": None,
                "contradicted_by_sources": ["c-contradict"],
            }
        ]
    }
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="claim-1",
            verdict=Verdict.CONTRADICTED,
            confidence=0.8,
            explanation="Conflict.",
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Are APIs allowed?")
    assert len(result.prosecutor_objections) == 1
    assert result.prosecutor_objections[0].contradicted_by_sources == ["c-contradict"]
    assert "c-contradict" in result.evidence_catalog.items
    assert mock_llm.await_count >= 1
    user_content = mock_llm.await_args.args[1]
    assert "Prosecutor-retrieved evidence" in user_content
    assert "c-contradict" in user_content


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_hybrid_witness_catalog_uses_rrf_score_type(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    monkeypatch.setenv("RETRIEVAL_MODE", "hybrid")
    get_settings.cache_clear()

    shared = _source("shared", text="Body")
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[shared])
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="A", citations=[])
    mock_claims.return_value = [Claim(claim_id="claim-1", claim_text="Claim")]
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
    scores = result.evidence_catalog.items["shared"].scores
    assert scores
    assert scores[0].score_type.value == "rrf_fusion"
    get_settings.cache_clear()


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_independent_path_filters_witness_chunks_before_witness_llm(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    """Out-of-scope Witness retrieve hits must never reach Witness LLM or claims."""
    _enable_independent_retrieval(monkeypatch)

    in_scope = _source("in-scope", document_id="doc-a", text="Authorized policy text.")
    leaked = _source(
        "leaked-witness",
        document_id="doc-c",
        text="SECRET out-of-scope corpus text.",
    )

    mock_retrieval = MagicMock()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        assert document_ids == ["doc-a"]
        if "Investigate" in query:
            return [in_scope]
        return [in_scope, leaked]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(
        answer_text="Authorized answer only.",
        citations=[],
    )
    mock_claims.return_value = [
        Claim(claim_id="claim-1", claim_text="Authorized claim.")
    ]
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="claim-1",
            verdict=Verdict.NOT_ENOUGH_EVIDENCE,
            confidence=0.4,
            explanation="NEE",
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run(
        "Question?", document_ids=["doc-a"], top_k=3
    )

    witness_sources = mock_witness.await_args.args[1]
    claim_sources = mock_claims.await_args.args[1]
    assert [s.chunk_id for s in witness_sources] == ["in-scope"]
    assert [s.chunk_id for s in claim_sources] == ["in-scope"]
    assert all(s.chunk_id != "leaked-witness" for s in witness_sources)
    assert all(s.chunk_id != "leaked-witness" for s in claim_sources)

    assert [s.chunk_id for s in result.retrieved_sources] == ["in-scope"]
    assert "leaked-witness" not in result.evidence_catalog.items
    assert any(
        w.code == "DOCUMENT_SCOPE_VIOLATION" and w.chunk_id == "leaked-witness"
        for w in result.validation_warnings
    )

    objection_witness_sources = mock_objections.await_args.args[2]
    assert all(s.chunk_id != "leaked-witness" for s in objection_witness_sources)
    judge_sources = mock_verdicts.await_args.args[3]
    assert all(s.chunk_id != "leaked-witness" for s in judge_sources)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_independent_path_empty_authorized_witness_set_is_safe(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    _enable_independent_retrieval(monkeypatch)
    leaked_only = _source("leaked-only", document_id="doc-c", text="Out of scope.")

    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[leaked_only])
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(
        answer_text="The provided documents do not contain enough evidence.",
        citations=[],
        uncertainty_notes="No evidence was retrieved from the document corpus.",
    )
    mock_claims.return_value = []
    mock_objections.return_value = []
    mock_verdicts.return_value = []
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run(
        "Question?", document_ids=["doc-a"], top_k=3
    )

    assert mock_witness.await_args.args[1] == []
    assert result.retrieved_sources == []
    assert result.evidence_catalog is not None
    assert result.evidence_catalog.items == {}
    assert any(w.code == "DOCUMENT_SCOPE_VIOLATION" for w in result.validation_warnings)
