"""Phase D: centralized citation and claim-ID validation."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from hallucination_tribunal.constants.tribunal import (
    WARNING_DUPLICATE_CITATION,
    WARNING_DUPLICATE_OBJECTION,
    WARNING_DOCUMENT_SCOPE_VIOLATION,
    WARNING_MALFORMED_CHUNK_ID,
    WARNING_MALFORMED_CLAIM_ID,
    WARNING_MISSING_CITATION,
    WARNING_MISSING_VERDICT,
    WARNING_UNAUTHORIZED_CHUNK_ID,
    WARNING_UNKNOWN_CHUNK_ID,
    WARNING_UNKNOWN_CLAIM_ID,
)
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.models.domain import (
    Claim,
    EvidenceCatalog,
    EvidenceItem,
    EvidenceOrigin,
    JudgeVerdict,
    RetrievedSource,
    ValidationWarning,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.agents import (
    generate_objections,
    generate_verdicts,
    generate_witness_answer,
)
from hallucination_tribunal.tribunal.orchestrator import TribunalOrchestrator
from hallucination_tribunal.tribunal.validation import (
    validate_citation_ids,
    validate_claim_id,
    validate_prosecutor_objections,
)
from hallucination_tribunal.tribunal.verdict_semantics import (
    RELEVANCE_ON_TOPIC,
    ClaimSearchStatus,
)


def _source(
    chunk_id: str,
    *,
    document_id: str = "doc-a",
    filename: str = "policy.md",
    text: str = "text",
) -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id=document_id,
        filename=filename,
        text=text,
        similarity_score=0.9,
    )


def _catalog(*chunk_ids: str, document_id: str = "doc-a") -> EvidenceCatalog:
    items = {
        cid: EvidenceItem(
            chunk_id=cid,
            document_id=document_id,
            filename="policy.md",
            text=f"body-{cid}",
            origins=[EvidenceOrigin.WITNESS],
            query_ids=["q"],
        )
        for cid in chunk_ids
    }
    return EvidenceCatalog(items=items)


def _enable_independent(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "true")
    get_settings.cache_clear()


def test_valid_citation_in_authorized_and_catalog_kept():
    warnings: list[ValidationWarning] = []
    valid = validate_citation_ids(
        ["a", "b"],
        authorized_chunk_ids={"a", "b"},
        catalog_chunk_ids={"a", "b", "c"},
        warnings=warnings,
    )
    assert valid == ["a", "b"]
    assert warnings == []


def test_catalog_only_citation_rejected_as_unauthorized():
    warnings: list[ValidationWarning] = []
    valid = validate_citation_ids(
        ["judge-only"],
        authorized_chunk_ids={"prosecutor-a"},
        catalog_chunk_ids={"prosecutor-a", "judge-only"},
        claim_id="c1",
        warnings=warnings,
    )
    assert valid == []
    assert any(w.code == WARNING_UNAUTHORIZED_CHUNK_ID for w in warnings)
    assert warnings[0].chunk_id == "judge-only"


def test_invented_and_malformed_chunk_ids_rejected():
    warnings: list[ValidationWarning] = []
    valid = validate_citation_ids(
        ["invented", "", None, 12, "ok"],
        authorized_chunk_ids={"ok"},
        catalog_chunk_ids={"ok"},
        warnings=warnings,
    )
    assert valid == ["ok"]
    codes = {w.code for w in warnings}
    assert WARNING_UNKNOWN_CHUNK_ID in codes
    assert WARNING_MALFORMED_CHUNK_ID in codes


def test_duplicate_citations_keep_first():
    warnings: list[ValidationWarning] = []
    valid = validate_citation_ids(
        ["a", "a", "b"],
        authorized_chunk_ids={"a", "b"},
        catalog_chunk_ids={"a", "b"},
        warnings=warnings,
    )
    assert valid == ["a", "b"]
    assert any(w.code == WARNING_DUPLICATE_CITATION for w in warnings)


def test_missing_citations_are_empty_list_not_unknown():
    warnings: list[ValidationWarning] = []
    valid = validate_citation_ids(
        None,
        authorized_chunk_ids={"a"},
        catalog_chunk_ids={"a"},
        warnings=warnings,
    )
    assert valid == []
    assert warnings == []


def test_document_scope_violation_on_catalog_cite():
    catalog = _catalog("scoped", document_id="doc-z")
    warnings: list[ValidationWarning] = []
    valid = validate_citation_ids(
        ["scoped"],
        authorized_chunk_ids={"scoped"},
        catalog=catalog,
        document_ids=["doc-a"],
        warnings=warnings,
    )
    assert valid == []
    assert any(w.code == WARNING_DOCUMENT_SCOPE_VIOLATION for w in warnings)


def test_rejected_conflict_chunk_not_in_catalog_is_unknown():
    warnings: list[ValidationWarning] = []
    valid = validate_citation_ids(
        ["conflict-rejected"],
        authorized_chunk_ids={"conflict-rejected"},
        catalog_chunk_ids={"kept"},
        warnings=warnings,
    )
    assert valid == []
    assert any(w.code == WARNING_UNKNOWN_CHUNK_ID for w in warnings)


def test_empty_authorized_set_rejects_all_cites():
    warnings: list[ValidationWarning] = []
    valid = validate_citation_ids(
        ["a"],
        authorized_chunk_ids=set(),
        catalog_chunk_ids={"a"},
        warnings=warnings,
    )
    assert valid == []
    assert any(w.code == WARNING_UNAUTHORIZED_CHUNK_ID for w in warnings)


def test_claim_id_unknown_and_malformed():
    warnings: list[ValidationWarning] = []
    assert validate_claim_id("x", known_claim_ids={"a"}, warnings=warnings) is None
    assert any(w.code == WARNING_UNKNOWN_CLAIM_ID for w in warnings)
    warnings.clear()
    assert validate_claim_id("", known_claim_ids={"a"}, warnings=warnings) is None
    assert any(w.code == WARNING_MALFORMED_CLAIM_ID for w in warnings)
    warnings.clear()
    assert validate_claim_id(123, known_claim_ids={"a"}, warnings=warnings) is None
    assert any(w.code == WARNING_MALFORMED_CLAIM_ID for w in warnings)
    assert validate_claim_id("a", known_claim_ids={"a"}) == "a"


def test_prosecutor_objections_non_list_payload():
    warnings: list[ValidationWarning] = []
    objections = validate_prosecutor_objections(
        {"not": "a list"},
        known_claim_ids={"c1"},
        authorized_chunk_ids={"a"},
        warnings=warnings,
    )
    assert objections == []
    assert warnings


def test_mixed_valid_and_invalid_objections():
    warnings: list[ValidationWarning] = []
    objections = validate_prosecutor_objections(
        [
            "not-object",
            {
                "claim_id": "unknown",
                "objection_type": "contradicted",
                "explanation": "bad claim",
                "contradicted_by_sources": ["a"],
            },
            {
                "claim_id": "c1",
                "objection_type": "contradicted",
                "explanation": "valid",
                "contradicted_by_sources": ["a", "invented", "a"],
            },
            {
                "claim_id": "c1",
                "objection_type": "unsupported",
                "explanation": "duplicate",
                "contradicted_by_sources": [],
            },
            {
                "claim_id": "c2",
                "objection_type": "unsupported",
                "explanation": "ok empty cites",
                "contradicted_by_sources": None,
            },
        ],
        known_claim_ids={"c1", "c2"},
        authorized_chunk_ids={"a"},
        catalog_chunk_ids={"a"},
        warnings=warnings,
    )
    assert len(objections) == 2
    assert objections[0].claim_id == "c1"
    assert objections[0].contradicted_by_sources == ["a"]
    assert objections[1].claim_id == "c2"
    codes = {w.code for w in warnings}
    assert WARNING_UNKNOWN_CLAIM_ID in codes
    assert WARNING_UNKNOWN_CHUNK_ID in codes
    assert WARNING_DUPLICATE_CITATION in codes
    assert WARNING_DUPLICATE_OBJECTION in codes


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_generate_verdicts_out_of_order_and_missing_nee(mock_llm):
    claims = [
        Claim(claim_id="c1", claim_text="One."),
        Claim(claim_id="c2", claim_text="Two."),
        Claim(claim_id="c3", claim_text="Three."),
    ]
    sources = [_source("j1")]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "c3",
                "verdict": "Supported",
                "confidence": 0.8,
                "relevance": "on_topic",
                "explanation": "third first",
                "supporting_sources": ["j1"],
            },
            {
                "claim_id": "c1",
                "verdict": "Unsupported",
                "confidence": 0.6,
                "relevance": "on_topic",
                "evidence_adequacy": "adequate_examined",
                "explanation": "first",
                "supporting_sources": ["j1"],
            },
        ]
    }
    warnings: list[ValidationWarning] = []
    verdicts = await generate_verdicts(
        claims,
        [],
        WitnessAnswer(answer_text="A", citations=[]),
        sources,
        judge_sources=sources,
        allowed_chunk_ids={"j1"},
        catalog_chunk_ids={"j1"},
        claim_search_status={
            "c1": ClaimSearchStatus.ADEQUATE,
            "c2": ClaimSearchStatus.ADEQUATE,
            "c3": ClaimSearchStatus.ADEQUATE,
        },
        collect_warnings=warnings,
    )
    assert [v.claim_id for v in verdicts] == ["c1", "c2", "c3"]
    assert verdicts[0].verdict == Verdict.UNSUPPORTED
    assert verdicts[1].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert verdicts[2].verdict == Verdict.SUPPORTED
    assert any(w.code == WARNING_MISSING_VERDICT for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_support_without_cites_becomes_nee_missing_citation(mock_llm):
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    sources = [_source("j1")]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "c1",
                "verdict": "Supported",
                "confidence": 0.9,
                "relevance": "on_topic",
                "explanation": "no cite",
                "supporting_sources": [],
            }
        ]
    }
    warnings: list[ValidationWarning] = []
    verdicts = await generate_verdicts(
        claims,
        [],
        WitnessAnswer(answer_text="A", citations=[]),
        sources,
        judge_sources=sources,
        allowed_chunk_ids={"j1"},
        catalog_chunk_ids={"j1"},
        claim_search_status={"c1": ClaimSearchStatus.ADEQUATE},
        collect_warnings=warnings,
    )
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_MISSING_CITATION for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_unauthorized_catalog_cite_stripped_then_nee(mock_llm):
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    sources = [_source("authorized")]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "c1",
                "verdict": "Contradicted",
                "confidence": 0.9,
                "relevance": "on_topic",
                "explanation": "borrowed cite",
                "supporting_sources": ["other-agent-only"],
            }
        ]
    }
    warnings: list[ValidationWarning] = []
    verdicts = await generate_verdicts(
        claims,
        [],
        WitnessAnswer(answer_text="A", citations=[]),
        sources,
        judge_sources=sources,
        allowed_chunk_ids={"authorized"},
        catalog_chunk_ids={"authorized", "other-agent-only"},
        claim_search_status={"c1": ClaimSearchStatus.ADEQUATE},
        collect_warnings=warnings,
    )
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_UNAUTHORIZED_CHUNK_ID for w in warnings)
    assert any(w.code == WARNING_MISSING_CITATION for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_overflow_and_relevance_gates_still_apply_after_validation(mock_llm):
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    sources = [_source("j1")]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "c1",
                "verdict": "Unsupported",
                "confidence": 0.5,
                "relevance": "on_topic",
                "explanation": "overflow path",
                "supporting_sources": [],
            }
        ]
    }
    verdicts = await generate_verdicts(
        claims,
        [],
        WitnessAnswer(answer_text="A", citations=[]),
        sources,
        judge_sources=sources,
        allowed_chunk_ids={"j1"},
        catalog_chunk_ids={"j1"},
        claim_search_status={"c1": ClaimSearchStatus.OVERFLOW_UNVERIFIED},
        collect_warnings=[],
    )
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert RELEVANCE_ON_TOPIC == "on_topic"


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_flag_off_v1_skips_central_independent_validation_path(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    get_settings.cache_clear()

    shared = _source("shared")
    mock_retrieval = type("R", (), {})()
    mock_retrieval.retrieve = AsyncMock(return_value=[shared])
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="A", citations=[])
    mock_claims.return_value = [Claim(claim_id="c1", claim_text="Claim.")]
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.SUPPORTED,
            confidence=0.7,
            explanation="ok",
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Q?")
    assert result.evidence_catalog is None
    assert result.validation_warnings == []
    assert "judge_sources" not in (mock_verdicts.await_args.kwargs or {})


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_witness_citations_validated_against_authorized_sources(mock_llm):
    sources = [_source("w1")]
    catalog = _catalog("w1", "other")
    mock_llm.return_value = {
        "answer_text": "Answer",
        "citations": [
            "skip-me",
            {
                "document_name": "policy.md",
                "page_number": 1,
                "section_title": None,
                "chunk_id": "w1",
            },
            {
                "document_name": "policy.md",
                "page_number": 2,
                "section_title": None,
                "chunk_id": "other",
            },
            {
                "document_name": "policy.md",
                "page_number": None,
                "section_title": None,
                "chunk_id": None,
            },
        ],
        "uncertainty_notes": None,
    }
    warnings: list[ValidationWarning] = []
    witness = await generate_witness_answer(
        "Q?",
        sources,
        catalog=catalog,
        document_ids=["doc-a"],
        collect_warnings=warnings,
    )
    assert len(witness.citations) == 3
    assert witness.citations[0].chunk_id == "w1"
    assert witness.citations[1].chunk_id is None
    assert witness.citations[2].chunk_id is None
    assert any(w.code == WARNING_UNAUTHORIZED_CHUNK_ID for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_v1_generate_verdicts_rejects_unknown_claim_without_remap(mock_llm):
    """E.4.3: V1 path no longer silently remaps unknown claim IDs."""
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    sources = [_source("s1")]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "bogus",
                "verdict": "Supported",
                "confidence": 0.4,
                "explanation": "legacy",
                "supporting_sources": ["s1"],
                "relevance": "on_topic",
            }
        ]
    }
    warnings = []
    verdicts = await generate_verdicts(
        claims,
        [],
        WitnessAnswer(answer_text="A", citations=[]),
        sources,
        collect_warnings=warnings,
    )
    assert len(verdicts) == 1
    assert verdicts[0].claim_id == "c1"
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_MISSING_VERDICT for w in warnings)
    assert any(w.code == WARNING_UNKNOWN_CLAIM_ID for w in warnings)


@pytest.mark.asyncio
async def test_empty_claims_short_circuit():
    assert await generate_objections([], WitnessAnswer(answer_text="A", citations=[]), []) == []
    assert (
        await generate_verdicts(
            [],
            [],
            WitnessAnswer(answer_text="A", citations=[]),
            [],
        )
        == []
    )


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_generate_objections_uses_central_validator(mock_llm):
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    witness = WitnessAnswer(answer_text="A", citations=[])
    sources = [_source("w1")]
    prosecutor = [_source("p1")]
    mock_llm.return_value = {
        "objections": [
            {
                "claim_id": "c1",
                "objection_type": "contradicted",
                "explanation": "x",
                "contradicted_by_sources": ["p1", "w1", "judge-only"],
            }
        ]
    }
    warnings: list[ValidationWarning] = []
    objections = await generate_objections(
        claims,
        witness,
        sources,
        prosecutor_sources=prosecutor,
        allowed_chunk_ids={"w1", "p1"},
        catalog_chunk_ids={"w1", "p1", "judge-only"},
        collect_warnings=warnings,
    )
    assert len(objections) == 1
    assert set(objections[0].contradicted_by_sources) == {"w1", "p1"}
    assert any(w.code == WARNING_UNAUTHORIZED_CHUNK_ID for w in warnings)


def test_require_catalog_membership_falls_back_to_authorized_when_catalog_omitted():
    """Independent path must not treat catalog_chunk_ids=None as a free pass."""
    warnings: list[ValidationWarning] = []
    valid = validate_citation_ids(
        ["authorized-only"],
        authorized_chunk_ids={"authorized-only"},
        catalog_chunk_ids=None,
        warnings=warnings,
        require_catalog_membership=True,
    )
    assert valid == ["authorized-only"]
    assert warnings == []

    # Without the guard, V1 callers still allow authorized cites when catalog is omitted.
    valid_v1 = validate_citation_ids(
        ["authorized-only"],
        authorized_chunk_ids={"authorized-only"},
        catalog_chunk_ids=None,
        require_catalog_membership=False,
    )
    assert valid_v1 == ["authorized-only"]


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_invalid_witness_citation_appears_in_tribunal_result_warnings(
    mock_retrieval_cls,
    mock_llm,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    """Independent path: fabricated Witness chunk_id becomes a run-level warning."""
    _enable_independent(monkeypatch)

    witness_src = _source("w1")
    mock_retrieval = type("R", (), {})()

    async def retrieve_side_effect(query, top_k=None, document_ids=None, **kwargs):
        return [witness_src]

    mock_retrieval.retrieve = AsyncMock(side_effect=retrieve_side_effect)
    mock_retrieval_cls.return_value = mock_retrieval

    mock_llm.return_value = {
        "answer_text": "Witness answer citing invented evidence.",
        "citations": [
            {
                "document_name": "policy.md",
                "page_number": 1,
                "section_title": None,
                "chunk_id": "fabricated-chunk",
            },
            {
                "document_name": "policy.md",
                "page_number": 1,
                "section_title": None,
                "chunk_id": "w1",
            },
        ],
        "uncertainty_notes": None,
    }
    mock_claims.return_value = [Claim(claim_id="c1", claim_text="Claim.")]
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.NOT_ENOUGH_EVIDENCE,
            confidence=0.4,
            explanation="limited",
        )
    ]
    mock_revise.return_value = "Final"

    result = await TribunalOrchestrator().run("Q?", document_ids=["doc-a"])

    assert any(
        w.code == WARNING_UNKNOWN_CHUNK_ID and w.chunk_id == "fabricated-chunk"
        for w in result.validation_warnings
    )
    assert result.witness_answer.citations[0].chunk_id is None
    assert result.witness_answer.citations[1].chunk_id == "w1"
