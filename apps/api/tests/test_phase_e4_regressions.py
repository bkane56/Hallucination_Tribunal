"""Phase E.4 deterministic regressions for LT-01–LT-09 hardening."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from hallucination_tribunal.constants.tribunal import (
    CANONICAL_OBJECTION_TYPES,
    WARNING_CLAIM_EXTRACTION_EXPANSION,
    WARNING_CLAIM_EXTRACTION_ORIGIN_INVALID,
    WARNING_MISSING_CITATION,
    WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE,
    WARNING_PROSECUTOR_ZERO_OBJECTIONS,
    WARNING_REVISION_VALIDATION_FALLBACK,
)
from hallucination_tribunal.core.config import Settings, get_settings
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.agents import (
    extract_claims,
    generate_objections,
    generate_verdicts,
)
from hallucination_tribunal.tribunal.claim_extraction import (
    apply_deterministic_claim_filters,
    claim_introduces_expansion,
    originating_span_in_answer,
)
from hallucination_tribunal.tribunal.orchestrator import _filter_to_authorized_scope
from hallucination_tribunal.tribunal.revision import (
    assemble_revision_evidence,
    build_revision_user_content,
    extract_claims_from_revised_answer,
    finalize_revision_warnings,
    resolve_revision_evidence_budgets,
    serialize_evidence_entry,
)
from hallucination_tribunal.models.domain import ValidationWarning


def _source(chunk_id: str, *, document_id: str = "doc-a", text: str = "body") -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id=document_id,
        filename=f"{document_id}.md",
        text=text,
        similarity_score=0.9,
    )


def test_lt04_origin_and_expansion_filters():
    answer = "The original guitarists were Brian May and Roger Taylor."
    ok = Claim(
        claim_id="c1",
        claim_text="The original guitarists were Brian May and Roger Taylor.",
        extracted_from_sentence=answer,
    )
    invented = Claim(
        claim_id="c2",
        claim_text="Freddie Mercury wrote Bohemian Rhapsody in 1975.",
        extracted_from_sentence="Freddie Mercury wrote Bohemian Rhapsody in 1975.",
    )
    expanded = Claim(
        claim_id="c3",
        claim_text="The original guitarists were Brian May and Roger Taylor on electric Stratocasters.",
        extracted_from_sentence=answer,
    )
    assert originating_span_in_answer(ok.extracted_from_sentence, answer)
    assert not originating_span_in_answer(invented.extracted_from_sentence, answer)
    assert claim_introduces_expansion(expanded.claim_text, answer)

    warnings: list[ValidationWarning] = []
    kept = apply_deterministic_claim_filters(
        [ok, invented, expanded], answer, warnings=warnings
    )
    assert [c.claim_id for c in kept] == ["c1"]
    codes = {w.code for w in warnings}
    assert WARNING_CLAIM_EXTRACTION_ORIGIN_INVALID in codes
    assert WARNING_CLAIM_EXTRACTION_EXPANSION in codes


@pytest.mark.asyncio
async def test_lt04_extract_claims_is_witness_only():
    witness = WitnessAnswer(
        answer_text="Approval is required for external APIs.",
        citations=[],
    )
    sources = [
        _source(
            "evil",
            text="Secret evidence fact: the moon is made of cheese in 1969.",
        )
    ]

    async def call_llm(prompt_name, user_content, schema):
        assert "Retrieved Evidence" not in user_content
        assert "moon is made of cheese" not in user_content
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required for external APIs.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": (
                            "Approval is required for external APIs."
                        ),
                    },
                    {
                        "claim_text": "The moon is made of cheese in 1969.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": (
                            "The moon is made of cheese in 1969."
                        ),
                    },
                ]
            }
        if prompt_name == "claim_extraction_faithfulness":
            return {
                "status": "complete",
                "omitted_assertions": [],
                "unfaithful_claim_ids": [],
                "distorted_claim_ids": [],
                "rationale": "ok",
            }
        raise AssertionError(prompt_name)

    claims = await extract_claims(witness, sources, call_llm=call_llm)
    assert len(claims) == 1
    assert "moon" not in claims[0].claim_text.lower()


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_lt05_invalid_objection_types_rejected(mock_llm):
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    mock_llm.return_value = {
        "objections": [
            {
                "claim_id": "c1",
                "objection_type": "[]",
                "explanation": "bad",
                "contradicted_by_sources": [],
            },
            {
                "claim_id": "c1",
                "objection_type": "unsupported",
                "explanation": "ok",
                "contradicted_by_sources": [],
            },
        ]
    }
    warnings: list[ValidationWarning] = []
    objections = await generate_objections(
        claims,
        WitnessAnswer(answer_text="A", citations=[]),
        [_source("s1")],
        collect_warnings=warnings,
    )
    assert len(objections) == 1
    assert objections[0].objection_type in CANONICAL_OBJECTION_TYPES
    assert any(w.code == WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_lt02_zero_objections_is_success(mock_llm):
    mock_llm.return_value = {"objections": []}
    warnings: list[ValidationWarning] = []
    objections = await generate_objections(
        [Claim(claim_id="c1", claim_text="Claim.")],
        WitnessAnswer(answer_text="A", citations=[]),
        [_source("s1")],
        collect_warnings=warnings,
    )
    assert objections == []
    assert any(w.code == WARNING_PROSECUTOR_ZERO_OBJECTIONS for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_lt06_v1_supported_without_cites_forced_nee(mock_llm):
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "c1",
                "verdict": "Supported",
                "confidence": 0.9,
                "explanation": "no cites",
                "supporting_sources": [],
                "relevance": "on_topic",
            }
        ]
    }
    warnings: list[ValidationWarning] = []
    verdicts = await generate_verdicts(
        claims,
        [],
        WitnessAnswer(answer_text="A", citations=[]),
        [_source("s1")],
        collect_warnings=warnings,
    )
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_MISSING_CITATION for w in warnings)


def test_lt01_standard_chunk_fits_without_truncation(monkeypatch):
    monkeypatch.setenv("CHUNK_SIZE", "900")
    monkeypatch.delenv("REVISION_MAX_CHUNK_CHARS", raising=False)
    get_settings.cache_clear()
    per_chunk, _total = resolve_revision_evidence_budgets()
    assert per_chunk >= 900
    text = "X" * 900
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    verdicts = [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.SUPPORTED,
            confidence=0.9,
            explanation="ok",
            supporting_sources=["s1"],
        )
    ]
    pack = assemble_revision_evidence(
        claims,
        verdicts,
        sources=[_source("s1", text=text)],
    )
    assert len(pack.entries) == 1
    assert pack.entries[0].truncated is False
    assert len(pack.entries[0].supplied_text) == 900


def test_lt01_first_entry_respects_total_budget():
    huge = "Y" * 5000
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    verdicts = [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.SUPPORTED,
            confidence=0.9,
            explanation="ok",
            supporting_sources=["s1"],
        )
    ]
    pack = assemble_revision_evidence(
        claims,
        verdicts,
        sources=[_source("s1", text=huge)],
        max_chunk_chars=5000,
        max_total_chars=100,
    )
    assert pack.entries == []
    assert pack.omitted_by_budget == ["s1"]


def test_exact_serialized_budget_matches_evidence_block():
    claims = [Claim(claim_id="c1", claim_text="Claim.")]
    verdicts = [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.SUPPORTED,
            confidence=0.9,
            explanation="ok",
            supporting_sources=["s1", "s2"],
        )
    ]
    pack = assemble_revision_evidence(
        claims,
        verdicts,
        sources=[
            _source("s1", text="Alpha evidence."),
            _source("s2", text="Beta evidence."),
        ],
        max_chunk_chars=1200,
        max_total_chars=10_000,
    )
    joined = "\n".join(serialize_evidence_entry(e) for e in pack.entries)
    assert pack.evidence_block == joined


def test_document_scope_none_vs_empty_list():
    sources = [_source("s1", document_id="doc-a"), _source("s2", document_id="doc-b")]
    all_in, leaked = _filter_to_authorized_scope(sources, None)
    assert all_in == sources and leaked == []

    none_in, all_leaked = _filter_to_authorized_scope(sources, [])
    assert none_in == [] and len(all_leaked) == 2

    scoped, out = _filter_to_authorized_scope(sources, ["doc-a"])
    assert [s.chunk_id for s in scoped] == ["s1"]
    assert [s.chunk_id for s in out] == ["s2"]


@pytest.mark.asyncio
async def test_lt07_revision_extraction_answer_only():
    async def call_llm(prompt_name, user_content, schema):
        assert prompt_name == "revision_claim_extraction"
        assert "retrieved_evidence" not in user_content.lower()
        assert "cheese" not in user_content
        return {
            "claims": [
                {
                    "claim_text": "Approval is required.",
                    "claim_type": "factual",
                    "cited_sources": [],
                    "extracted_from_sentence": "Approval is required.",
                }
            ]
        }

    claims = (await extract_claims_from_revised_answer(
        "Approval is required.",
        call_llm=call_llm,
    )).claims
    assert len(claims) == 1


def test_lt07_revision_prompt_includes_question():
    content = build_revision_user_content(
        witness=WitnessAnswer(answer_text="W", citations=[]),
        claims=[Claim(claim_id="c1", claim_text="C")],
        verdicts=[
            JudgeVerdict(
                claim_id="c1",
                verdict=Verdict.SUPPORTED,
                confidence=0.9,
                explanation="e",
                supporting_sources=["s1"],
            )
        ],
        evidence_block="evidence",
        question="Who were the original guitarists?",
    )
    assert "original_user_question" in content
    assert "Who were the original guitarists?" in content


def test_lt09_validation_fallback_warning_semantics():
    warnings = [
        ValidationWarning(
            code="REVISION_EMPTY_EXTRACTION",
            message="empty",
        ),
        ValidationWarning(
            code="REVISION_CONSERVATIVE_FALLBACK",
            message="Post-revision validation failed after bounded correction",
        ),
        ValidationWarning(
            code="REVISION_CONSERVATIVE_FALLBACK",
            message="Post-revision validation failed after bounded correction",
        ),
    ]
    out = finalize_revision_warnings(
        warnings, used_fallback=True, correction_succeeded=False
    )
    codes = [w.code for w in out]
    assert codes.count(WARNING_REVISION_VALIDATION_FALLBACK) == 1
    assert codes.count("REVISION_CONSERVATIVE_FALLBACK") == 0


def test_revision_budget_config_rejects_below_chunk_size():
    with pytest.raises(ValidationError):
        Settings(
            llm_provider="ollama",
            embedding_provider="local",
            openai_api_key="",
            chunk_size=900,
            revision_max_chunk_chars=800,
        )


def test_permanent_budget_contract_uses_chunk_size_not_hardcoded_1200(monkeypatch):
    from pathlib import Path

    from hallucination_tribunal.tribunal.revision import truncate_chunk_text

    monkeypatch.setenv("CHUNK_SIZE", "900")
    monkeypatch.delenv("REVISION_MAX_CHUNK_CHARS", raising=False)
    get_settings.cache_clear()
    per_chunk, total = resolve_revision_evidence_budgets()
    assert per_chunk == 900
    assert total > per_chunk
    # Helper default must resolve from settings, not a competing hardcoded constant.
    text = "Y" * 950
    truncated = truncate_chunk_text(text)
    assert truncated.endswith("...")
    assert len(truncated) <= 900
    constants = Path(
        "src/hallucination_tribunal/constants/tribunal.py"
    ).read_text(encoding="utf-8")
    assert "MAX_CHUNK_CHARS_IN_REVISION" not in constants
    get_settings.cache_clear()
