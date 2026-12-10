"""Phase C: D2 mechanical verdict gates and independent generate_verdicts behavior."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from hallucination_tribunal.constants.tribunal import (
    WARNING_DUPLICATE_VERDICT,
    WARNING_EMPTY_RETRIEVAL,
    WARNING_EVIDENCE_RELEVANCE_UNCERTAIN,
    WARNING_JUDGE_LLM_FAILED,
    WARNING_JUDGE_MALFORMED_VERDICT,
    WARNING_MISSING_VERDICT,
    WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
    WARNING_RETRIEVAL_FAILED,
    WARNING_UNKNOWN_CHUNK_ID,
    WARNING_UNKNOWN_CLAIM_ID,
)
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    ProsecutorObjection,
    RetrievedSource,
    ValidationWarning,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.agents import generate_verdicts
from hallucination_tribunal.tribunal.verdict_semantics import (
    RELEVANCE_OFF_TOPIC,
    RELEVANCE_ON_TOPIC,
    ClaimSearchStatus,
    apply_mechanical_verdict_gates,
    nee_fallback_verdict,
)

FIXTURES = Path(__file__).parent / "fixtures" / "verdict_cases"


def _verdict(
    claim_id: str = "claim-1",
    *,
    label: Verdict = Verdict.SUPPORTED,
    sources: list[str] | None = None,
    explanation: str = "ok",
) -> JudgeVerdict:
    return JudgeVerdict(
        claim_id=claim_id,
        verdict=label,
        confidence=0.8,
        explanation=explanation,
        supporting_sources=sources if sources is not None else ["chunk-a"],
    )


def _source(chunk_id: str, text: str = "text") -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id="doc-a",
        filename="policy.md",
        text=text,
        similarity_score=0.9,
    )


def test_nee_fallback_verdict_is_safe():
    verdict = nee_fallback_verdict("c1", "Missing evidence.")
    assert verdict.claim_id == "c1"
    assert verdict.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert verdict.supporting_sources == []
    assert verdict.confidence == 0.0


def test_empty_search_forces_nee_without_duplicate_warning_by_default():
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        _verdict(label=Verdict.SUPPORTED, sources=["chunk-a"]),
        search_status=ClaimSearchStatus.EMPTY,
        allowed_chunk_ids={"chunk-a"},
        warnings=warnings,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert gated.supporting_sources == []
    assert warnings == []


def test_empty_search_can_emit_empty_retrieval_warning_when_requested():
    warnings: list[ValidationWarning] = []
    apply_mechanical_verdict_gates(
        _verdict(label=Verdict.SUPPORTED, sources=["chunk-a"]),
        search_status=ClaimSearchStatus.EMPTY,
        allowed_chunk_ids={"chunk-a"},
        warnings=warnings,
        emit_status_warning=True,
    )
    assert any(w.code == WARNING_EMPTY_RETRIEVAL for w in warnings)


def test_failed_search_forces_nee():
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        _verdict(label=Verdict.CONTRADICTED, sources=["chunk-a"]),
        search_status=ClaimSearchStatus.FAILED,
        allowed_chunk_ids={"chunk-a"},
        warnings=warnings,
        emit_status_warning=True,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_RETRIEVAL_FAILED for w in warnings)


def test_overflow_unverified_unsupported_becomes_nee():
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        _verdict(label=Verdict.UNSUPPORTED, sources=[]),
        search_status=ClaimSearchStatus.OVERFLOW_UNVERIFIED,
        allowed_chunk_ids={"chunk-a"},
        relevance=RELEVANCE_ON_TOPIC,
        warnings=warnings,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(
        w.code == WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED for w in warnings
    )


def test_overflow_unverified_supported_with_valid_cite_preserved():
    gated = apply_mechanical_verdict_gates(
        _verdict(label=Verdict.SUPPORTED, sources=["chunk-a"]),
        search_status=ClaimSearchStatus.OVERFLOW_UNVERIFIED,
        allowed_chunk_ids={"chunk-a"},
        relevance=RELEVANCE_ON_TOPIC,
    )
    assert gated.verdict == Verdict.SUPPORTED
    assert gated.supporting_sources == ["chunk-a"]


def test_off_topic_relevance_forces_nee():
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        _verdict(label=Verdict.UNSUPPORTED, sources=[]),
        search_status=ClaimSearchStatus.ADEQUATE,
        allowed_chunk_ids={"chunk-a"},
        relevance=RELEVANCE_OFF_TOPIC,
        warnings=warnings,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_EVIDENCE_RELEVANCE_UNCERTAIN for w in warnings)


def test_unsupported_without_on_topic_relevance_forces_nee():
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        _verdict(label=Verdict.UNSUPPORTED, sources=[]),
        search_status=ClaimSearchStatus.ADEQUATE,
        allowed_chunk_ids={"chunk-a"},
        relevance=None,
        warnings=warnings,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_EVIDENCE_RELEVANCE_UNCERTAIN for w in warnings)


def test_support_without_valid_citation_forces_nee():
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        _verdict(label=Verdict.SUPPORTED, sources=["invented"]),
        search_status=ClaimSearchStatus.ADEQUATE,
        allowed_chunk_ids={"real-chunk"},
        relevance=RELEVANCE_ON_TOPIC,
        warnings=warnings,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert gated.supporting_sources == []
    assert any(w.code == WARNING_UNKNOWN_CHUNK_ID for w in warnings)


def test_unsupported_allows_empty_citations_when_on_topic_and_adequate():
    gated = apply_mechanical_verdict_gates(
        _verdict(label=Verdict.UNSUPPORTED, sources=[]),
        search_status=ClaimSearchStatus.ADEQUATE,
        allowed_chunk_ids={"chunk-a"},
        relevance=RELEVANCE_ON_TOPIC,
    )
    assert gated.verdict == Verdict.UNSUPPORTED
    assert gated.supporting_sources == []


def test_valid_cites_preserved_and_invalid_dropped():
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        _verdict(
            label=Verdict.PARTIALLY_SUPPORTED,
            sources=["good", "bad"],
            explanation="Approval supported; production carve-out missing.",
        ),
        search_status=ClaimSearchStatus.ADEQUATE,
        allowed_chunk_ids={"good"},
        relevance=RELEVANCE_ON_TOPIC,
        warnings=warnings,
    )
    assert gated.verdict == Verdict.PARTIALLY_SUPPORTED
    assert gated.supporting_sources == ["good"]
    assert any(w.chunk_id == "bad" for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_independent_path_one_verdict_per_claim_no_silent_remap(mock_llm):
    claims = [
        Claim(claim_id="claim-a", claim_text="Claim A."),
        Claim(claim_id="claim-b", claim_text="Claim B."),
    ]
    witness = WitnessAnswer(answer_text="Answer", citations=[])
    sources = [_source("j1", "Evidence body.")]
    warnings: list[ValidationWarning] = []
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "unknown-id",
                "verdict": "Supported",
                "confidence": 0.99,
                "relevance": "on_topic",
                "explanation": "Should be dropped.",
                "supporting_sources": ["j1"],
            },
            {
                "claim_id": "claim-a",
                "verdict": "Supported",
                "confidence": 0.8,
                "relevance": "on_topic",
                "explanation": "ok",
                "supporting_sources": ["j1"],
            },
        ]
    }
    verdicts = await generate_verdicts(
        claims,
        [],
        witness,
        sources,
        judge_sources=sources,
        allowed_chunk_ids={"j1"},
        claim_search_status={
            "claim-a": ClaimSearchStatus.ADEQUATE,
            "claim-b": ClaimSearchStatus.ADEQUATE,
        },
        collect_warnings=warnings,
    )
    assert [v.claim_id for v in verdicts] == ["claim-a", "claim-b"]
    assert verdicts[0].verdict == Verdict.SUPPORTED
    assert verdicts[1].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_UNKNOWN_CLAIM_ID for w in warnings)
    assert any(w.code == WARNING_MISSING_VERDICT for w in warnings)
    assert verdicts[1].claim_id == "claim-b"


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_explicit_empty_allowed_chunk_ids_does_not_fallback(mock_llm):
    claims = [Claim(claim_id="claim-1", claim_text="Claim.")]
    witness = WitnessAnswer(answer_text="Answer", citations=[])
    sources = [_source("real-chunk", "Evidence body.")]
    warnings: list[ValidationWarning] = []
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "Supported",
                "confidence": 0.9,
                "relevance": "on_topic",
                "explanation": "Fabricated cite path.",
                "supporting_sources": ["real-chunk"],
            }
        ]
    }
    verdicts = await generate_verdicts(
        claims,
        [],
        witness,
        sources,
        judge_sources=sources,
        allowed_chunk_ids=set(),
        claim_search_status={"claim-1": ClaimSearchStatus.ADEQUATE},
        collect_warnings=warnings,
    )
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert verdicts[0].supporting_sources == []
    assert any(w.code == WARNING_UNKNOWN_CHUNK_ID for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_independent_path_llm_failure_returns_nee_for_all_claims(mock_llm):
    claims = [
        Claim(claim_id="c1", claim_text="One."),
        Claim(claim_id="c2", claim_text="Two."),
    ]
    witness = WitnessAnswer(answer_text="Answer", citations=[])
    warnings: list[ValidationWarning] = []
    mock_llm.side_effect = ValueError("malformed after retry")
    verdicts = await generate_verdicts(
        claims,
        [],
        witness,
        [],
        judge_sources=[],
        claim_search_status={
            "c1": ClaimSearchStatus.ADEQUATE,
            "c2": ClaimSearchStatus.ADEQUATE,
        },
        collect_warnings=warnings,
    )
    assert len(verdicts) == 2
    assert all(v.verdict == Verdict.NOT_ENOUGH_EVIDENCE for v in verdicts)
    assert any(w.code == WARNING_JUDGE_LLM_FAILED for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_judge_llm_timeout_and_connection_become_nee(mock_llm):
    claims = [Claim(claim_id="c1", claim_text="One.")]
    witness = WitnessAnswer(answer_text="Answer", citations=[])

    mock_llm.side_effect = TimeoutError("provider timed out")
    warnings: list[ValidationWarning] = []
    verdicts = await generate_verdicts(
        claims,
        [],
        witness,
        [],
        judge_sources=[],
        claim_search_status={"c1": ClaimSearchStatus.ADEQUATE},
        collect_warnings=warnings,
    )
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_JUDGE_LLM_FAILED for w in warnings)
    assert "TimeoutError" in warnings[0].message

    mock_llm.side_effect = ConnectionError("provider unreachable")
    warnings.clear()
    verdicts = await generate_verdicts(
        claims,
        [],
        witness,
        [],
        judge_sources=[],
        claim_search_status={"c1": ClaimSearchStatus.ADEQUATE},
        collect_warnings=warnings,
    )
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert "ConnectionError" in warnings[0].message


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_judge_llm_programming_error_propagates(mock_llm):
    claims = [Claim(claim_id="c1", claim_text="One.")]
    witness = WitnessAnswer(answer_text="Answer", citations=[])
    mock_llm.side_effect = AttributeError("bug in judge adapter")
    with pytest.raises(AttributeError, match="bug in judge adapter"):
        await generate_verdicts(
            claims,
            [],
            witness,
            [],
            judge_sources=[],
            claim_search_status={"c1": ClaimSearchStatus.ADEQUATE},
        )


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_independent_path_malformed_duplicate_and_invalid_fields(mock_llm):
    claims = [Claim(claim_id="claim-1", claim_text="Claim one.")]
    witness = WitnessAnswer(answer_text="Answer", citations=[])
    sources = [_source("j1")]
    warnings: list[ValidationWarning] = []
    mock_llm.return_value = {
        "verdicts": [
            "not-an-object",
            {
                "claim_id": "claim-1",
                "verdict": "Supported",
                "confidence": 0.91,
                "relevance": "on_topic",
                "explanation": "first",
                "supporting_sources": ["j1"],
            },
            {
                "claim_id": "claim-1",
                "verdict": "Contradicted",
                "confidence": 0.99,
                "relevance": "on_topic",
                "explanation": "duplicate should be ignored",
                "supporting_sources": ["j1"],
            },
        ]
    }
    verdicts = await generate_verdicts(
        claims,
        [],
        witness,
        sources,
        judge_sources=sources,
        allowed_chunk_ids={"j1"},
        claim_search_status={"claim-1": ClaimSearchStatus.ADEQUATE},
        collect_warnings=warnings,
    )
    assert len(verdicts) == 1
    assert verdicts[0].verdict == Verdict.SUPPORTED
    assert any(w.code == WARNING_JUDGE_MALFORMED_VERDICT for w in warnings)
    assert any(w.code == WARNING_DUPLICATE_VERDICT for w in warnings)

    warnings.clear()
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "NotARealVerdict",
                "confidence": {"nope": True},
                "relevance": "uncertain",
                "explanation": "uncertain",
                "supporting_sources": [],
            }
        ]
    }
    verdicts = await generate_verdicts(
        claims,
        [],
        witness,
        sources,
        judge_sources=sources,
        allowed_chunk_ids={"j1"},
        claim_search_status={"claim-1": ClaimSearchStatus.ADEQUATE},
        collect_warnings=warnings,
    )
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert verdicts[0].confidence == 0.5


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_v1_path_still_remaps_unknown_claim_ids(mock_llm):
    claims = [Claim(claim_id="claim-1", claim_text="Legacy claim.")]
    witness = WitnessAnswer(answer_text="Answer", citations=[])
    sources = [_source("s1")]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "bogus",
                "verdict": "Supported",
                "confidence": 0.5,
                "explanation": "legacy remap",
                "supporting_sources": [],
            }
        ]
    }
    verdicts = await generate_verdicts(claims, [], witness, sources)
    assert len(verdicts) == 1
    assert verdicts[0].claim_id == "claim-1"


@pytest.mark.parametrize(
    "fixture_name",
    [
        "supported",
        "contradicted",
        "partial",
        "absent",
        "relevant_unsupported",
        "off_topic",
        "ambiguous",
        "conflicting",
        "false-objection",
        "retrieval-failure",
    ],
)
@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_verdict_case_fixtures(mock_llm, fixture_name):
    case = json.loads((FIXTURES / f"{fixture_name}.json").read_text(encoding="utf-8"))
    claim = Claim(claim_id=case["claim_id"], claim_text=case["claim_text"])
    witness = WitnessAnswer(answer_text=case["claim_text"], citations=[])
    judge_sources = [
        RetrievedSource(
            chunk_id=item["chunk_id"],
            document_id="doc-a",
            filename="policy.md",
            text=item["text"],
            similarity_score=0.9,
        )
        for item in case.get("judge_evidence") or []
    ]
    objections: list[ProsecutorObjection] = []
    if case.get("prosecutor_objection"):
        obj = case["prosecutor_objection"]
        objections.append(
            ProsecutorObjection(
                claim_id=case["claim_id"],
                objection_type=obj["objection_type"],
                explanation=obj["explanation"],
                contradicted_by_sources=obj.get("contradicted_by_sources"),
            )
        )

    llm_payload = case["llm_verdict"]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": case["claim_id"],
                "verdict": llm_payload["verdict"],
                "confidence": llm_payload["confidence"],
                "relevance": llm_payload.get("relevance"),
                "explanation": llm_payload["explanation"],
                "supporting_sources": llm_payload.get("supporting_sources") or [],
                "recommended_revision": None,
            }
        ]
    }

    if case.get("retrieval_fails"):
        status = ClaimSearchStatus.FAILED
        allowed: set[str] = set()
    else:
        status = ClaimSearchStatus.ADEQUATE
        allowed = {src.chunk_id for src in judge_sources}

    warnings: list[ValidationWarning] = []
    verdicts = await generate_verdicts(
        [claim],
        objections,
        witness,
        judge_sources,
        judge_sources=judge_sources,
        allowed_chunk_ids=allowed,
        claim_search_status={case["claim_id"]: status},
        collect_warnings=warnings,
    )
    assert len(verdicts) == 1
    assert verdicts[0].verdict.value == case["expected_verdict"]
    if case["expected_verdict"] == "Partially Supported":
        assert "not supported" in verdicts[0].explanation.lower() or "missing" in verdicts[
            0
        ].explanation.lower()
    user_content = mock_llm.await_args.args[1]
    assert "allegations only" in user_content.lower() or "Allegations" in user_content
