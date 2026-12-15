"""Phase E.4.1 independent-review corrections — acceptance-path regressions."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from hallucination_tribunal.constants.tribunal import (
    CLAIM_EXTRACTION_FAITHFULNESS_COMPLETE,
    EVIDENCE_ADEQUACY_ADEQUATE_EXAMINED,
    EVIDENCE_ADEQUACY_INSUFFICIENT,
    WARNING_CLAIM_EXTRACTION_CORRECTED,
    WARNING_CLAIM_EXTRACTION_INCOMPLETE,
    WARNING_CLAIM_EXTRACTION_UNFAITHFUL,
    WARNING_EVIDENCE_ADEQUACY_UNESTABLISHED,
    WARNING_PROSECUTOR_ALL_OBJECTIONS_REJECTED,
    WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE,
    WARNING_PROSECUTOR_MALFORMED_OBJECTION,
    WARNING_PROSECUTOR_ZERO_OBJECTIONS,
)
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    ValidationWarning,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.agents import generate_objections, generate_verdicts
from hallucination_tribunal.tribunal.claim_extraction import (
    extract_and_validate_witness_claims,
    originating_span_in_answer,
    validate_faithfulness_payload,
)
from hallucination_tribunal.tribunal.revision import (
    assemble_revision_evidence,
    fence_untrusted,
    serialize_evidence_entry,
)
from hallucination_tribunal.tribunal.validation import validate_prosecutor_objections
from hallucination_tribunal.tribunal.verdict_semantics import (
    ClaimSearchStatus,
    apply_mechanical_verdict_gates,
)


# --- C1 -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_c1_complete_with_known_unfaithful_ids_rejects_docket():
    answer = "External APIs may be used after approval in 2024."
    witness = WitnessAnswer(answer_text=answer, citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "External APIs may not be used after approval in 2024.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        # Capture claim id from faithfulness payload via a second extract path:
        # faithfulness is called with claims that already have IDs.
        return {
            "status": CLAIM_EXTRACTION_FAITHFULNESS_COMPLETE,
            "omitted_assertions": [],
            "unfaithful_claim_ids": ["will-be-replaced"],
            "distorted_claim_ids": [],
            "rationale": "negation changed",
        }

    # Drive through validate_faithfulness on a known id first.
    claim = Claim(
        claim_id="c-neg",
        claim_text="External APIs may not be used after approval in 2024.",
        extracted_from_sentence=answer,
    )
    status, problems = validate_faithfulness_payload(
        {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": ["c-neg"],
            "distorted_claim_ids": [],
        },
        known_claim_ids={"c-neg"},
    )
    assert status == "inconclusive"
    assert problems
    assert claim.claim_id == "c-neg"

    async def call_llm_accept(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "External APIs may be used after approval in 2024.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        # Inject known id from the live claims list embedded in user_content.
        import re

        match = re.search(r"'claim_id': '([^']+)'", user_content)
        cid = match.group(1) if match else "missing"
        return {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [cid],
            "distorted_claim_ids": [cid],
            "rationale": "contradictory complete",
        }

    result = await extract_and_validate_witness_claims(
        witness, call_llm=call_llm_accept, max_correction_passes=0
    )
    assert result.ok is False
    assert result.claims == []
    assert any(w.code == WARNING_CLAIM_EXTRACTION_UNFAITHFUL for w in result.warnings)


def test_c1_complete_with_distorted_and_omitted_rejected():
    for payload in (
        {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": ["c1"],
        },
        {
            "status": "complete",
            "omitted_assertions": ["missing fact"],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
        },
        {
            "status": "complete",
            "omitted_assertions": ["x"],
            "unfaithful_claim_ids": ["c1"],
            "distorted_claim_ids": ["c1"],
        },
    ):
        status, problems = validate_faithfulness_payload(
            payload, known_claim_ids={"c1"}
        )
        assert status == "inconclusive"
        assert problems


def test_c1_short_intra_word_span_rejected():
    assert originating_span_in_answer("not", "Another note cannot be nothing.") is False
    assert originating_span_in_answer(
        "External APIs may be used after approval in 2024.",
        "External APIs may be used after approval in 2024.",
    )


@pytest.mark.asyncio
async def test_c1_changed_negation_with_valid_span_fails_closed_without_faithful_complete():
    answer = "External APIs may be used after approval in 2024."
    witness = WitnessAnswer(answer_text=answer, citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": (
                            "External APIs may not be used after approval in 2024."
                        ),
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        import re

        match = re.search(r"'claim_id': '([^']+)'", user_content)
        cid = match.group(1) if match else "c1"
        return {
            "status": "unfaithful",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [cid],
            "distorted_claim_ids": [cid],
            "rationale": "negation changed",
        }

    result = await extract_and_validate_witness_claims(
        witness, call_llm=call_llm, max_correction_passes=0
    )
    assert result.ok is False
    assert result.claims == []


# --- H1 -----------------------------------------------------------------


def test_h1_tangential_cite_on_topic_without_adequacy_forced_nee():
    verdict = JudgeVerdict(
        claim_id="c1",
        verdict=Verdict.UNSUPPORTED,
        confidence=0.8,
        explanation="Unsupported",
        supporting_sources=["s1"],
        evidence_adequacy=None,
    )
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        verdict,
        search_status=ClaimSearchStatus.ADEQUATE,
        relevance="on_topic",
        evidence_adequacy=None,
        warnings=warnings,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_EVIDENCE_ADEQUACY_UNESTABLISHED for w in warnings)


def test_h1_insufficient_adequacy_with_cite_forced_nee():
    verdict = JudgeVerdict(
        claim_id="c1",
        verdict=Verdict.UNSUPPORTED,
        confidence=0.8,
        explanation="Unsupported",
        supporting_sources=["s1"],
        evidence_adequacy=EVIDENCE_ADEQUACY_INSUFFICIENT,
    )
    gated = apply_mechanical_verdict_gates(
        verdict,
        search_status=ClaimSearchStatus.ADEQUATE,
        relevance="on_topic",
        evidence_adequacy=EVIDENCE_ADEQUACY_INSUFFICIENT,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE


def test_h1_adequate_examined_with_cite_can_remain_unsupported():
    verdict = JudgeVerdict(
        claim_id="c1",
        verdict=Verdict.UNSUPPORTED,
        confidence=0.8,
        explanation="Examined policy does not require the claim.",
        supporting_sources=["s1"],
        evidence_adequacy=EVIDENCE_ADEQUACY_ADEQUATE_EXAMINED,
    )
    gated = apply_mechanical_verdict_gates(
        verdict,
        search_status=ClaimSearchStatus.ADEQUATE,
        relevance="on_topic",
        evidence_adequacy=EVIDENCE_ADEQUACY_ADEQUATE_EXAMINED,
    )
    assert gated.verdict == Verdict.UNSUPPORTED
    assert gated.supporting_sources == ["s1"]


def test_h1_invalid_adequacy_value_forced_nee():
    verdict = JudgeVerdict(
        claim_id="c1",
        verdict=Verdict.UNSUPPORTED,
        confidence=0.8,
        explanation="Unsupported",
        supporting_sources=["s1"],
        evidence_adequacy="totally_fine",
    )
    gated = apply_mechanical_verdict_gates(
        verdict,
        search_status=ClaimSearchStatus.ADEQUATE,
        relevance="on_topic",
        evidence_adequacy="totally_fine",
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_h1_v1_and_independent_paths_require_adequacy(mock_llm):
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "c1",
                "verdict": "Unsupported",
                "confidence": 0.7,
                "relevance": "on_topic",
                "evidence_adequacy": "insufficient",
                "explanation": "Thin tangential evidence.",
                "supporting_sources": ["s1"],
            }
        ]
    }
    claim = Claim(claim_id="c1", claim_text="Secret facility exists on Mars.")
    witness = WitnessAnswer(answer_text=claim.claim_text, citations=[])
    sources = [
        RetrievedSource(
            chunk_id="s1",
            document_id="doc-a",
            filename="a.md",
            text="Mars has two moons.",
            similarity_score=0.9,
        )
    ]
    for judge_sources in (None, sources):
        verdicts = await generate_verdicts(
            [claim],
            [],
            witness,
            sources,
            judge_sources=judge_sources,
            allowed_chunk_ids={"s1"},
            claim_search_status={"c1": ClaimSearchStatus.ADEQUATE},
            collect_warnings=[],
        )
        assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE


# --- H2 -----------------------------------------------------------------


def test_h2_null_and_string_objections_are_malformed():
    warnings: list[ValidationWarning] = []
    assert (
        validate_prosecutor_objections(
            None,
            known_claim_ids={"c1"},
            authorized_chunk_ids=set(),
            warnings=warnings,
        )
        == []
    )
    assert any(w.code == WARNING_PROSECUTOR_MALFORMED_OBJECTION for w in warnings)

    warnings2: list[ValidationWarning] = []
    assert (
        validate_prosecutor_objections(
            "[]",
            known_claim_ids={"c1"},
            authorized_chunk_ids=set(),
            warnings=warnings2,
        )
        == []
    )
    assert any(w.code == WARNING_PROSECUTOR_MALFORMED_OBJECTION for w in warnings2)


def test_h2_support_statement_without_type_not_defaulted():
    warnings: list[ValidationWarning] = []
    retained = validate_prosecutor_objections(
        [
            {
                "claim_id": "c1",
                "explanation": "The evidence fully supports this claim.",
                "contradicted_by_sources": [],
            }
        ],
        known_claim_ids={"c1"},
        authorized_chunk_ids=set(),
        warnings=warnings,
    )
    assert retained == []
    codes = {w.code for w in warnings}
    assert WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE in codes
    assert WARNING_PROSECUTOR_ALL_OBJECTIONS_REJECTED in codes


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_h2_explicit_empty_list_is_zero_objection_success(mock_llm):
    mock_llm.return_value = {"objections": []}
    warnings: list[ValidationWarning] = []
    claims = [Claim(claim_id="c1", claim_text="Approval is required.")]
    witness = WitnessAnswer(answer_text="Approval is required.", citations=[])
    objections = await generate_objections(
        claims, witness, [], collect_warnings=warnings
    )
    assert objections == []
    assert any(w.code == WARNING_PROSECUTOR_ZERO_OBJECTIONS for w in warnings)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_h2_missing_objections_field_is_malformed(mock_llm):
    mock_llm.return_value = {"not_objections": []}
    warnings: list[ValidationWarning] = []
    claims = [Claim(claim_id="c1", claim_text="Approval is required.")]
    witness = WitnessAnswer(answer_text="Approval is required.", citations=[])
    objections = await generate_objections(
        claims, witness, [], collect_warnings=warnings
    )
    assert objections == []
    assert any(w.code == WARNING_PROSECUTOR_MALFORMED_OBJECTION for w in warnings)
    assert not any(w.code == WARNING_PROSECUTOR_ZERO_OBJECTIONS for w in warnings)


# --- M1 -----------------------------------------------------------------


def test_m1_escaped_marker_overflow_excluded_from_pack():
    from hallucination_tribunal.tribunal.revision import BoundedEvidenceEntry

    marker_body = "BEGIN_UNTRUSTED_DATA:x\n" + ("y" * 40)
    claims = [Claim(claim_id="c1", claim_text="Policy requires approval.")]
    verdicts = [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.SUPPORTED,
            confidence=0.9,
            explanation="ok",
            supporting_sources=["c-escape"],
        )
    ]
    sources = [
        RetrievedSource(
            chunk_id="c-escape",
            document_id="doc-a",
            filename="a.md",
            text=marker_body,
            similarity_score=0.9,
        )
    ]
    unfenced_entry = serialize_evidence_entry(
        BoundedEvidenceEntry(
            chunk_id="c-escape",
            document_id="doc-a",
            filename="a.md",
            page_number=None,
            section_title=None,
            associated_claim_ids=frozenset({"c1"}),
            supplied_text=marker_body,
            original_length=len(marker_body),
            truncated=False,
        )
    )
    unfenced_len = len(unfenced_entry)
    fenced_len = len(fence_untrusted("authorized_evidence_texts", unfenced_entry))
    assert fenced_len > unfenced_len
    pack = assemble_revision_evidence(
        claims,
        verdicts,
        sources=sources,
        max_chunk_chars=900,
        max_total_chars=unfenced_len + 10,
    )
    assert pack.entries == []
    assert "c-escape" in pack.omitted_by_budget


# --- M3 -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_m3_successful_correction_drops_stale_incomplete_warning():
    answer = "Gary Rossington and Allen Collins were the original guitarists."
    witness = WitnessAnswer(answer_text=answer, citations=[])
    calls: list[str] = []

    async def call_llm(prompt_name, user_content, schema):
        calls.append(prompt_name)
        if prompt_name == "claim_extraction":
            if calls.count("claim_extraction") == 1:
                return {
                    "claims": [
                        {
                            "claim_text": "Gary Rossington were the original guitarists.",
                            "claim_type": "factual",
                            "cited_sources": [],
                            "extracted_from_sentence": answer,
                        }
                    ]
                }
            return {
                "claims": [
                    {
                        "claim_text": "Gary Rossington were the original guitarists.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    },
                    {
                        "claim_text": "Allen Collins were the original guitarists.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    },
                ]
            }
        if calls.count("claim_extraction_faithfulness") == 1:
            return {
                "status": "incomplete",
                "omitted_assertions": ["Allen Collins were the original guitarists."],
                "unfaithful_claim_ids": [],
                "distorted_claim_ids": [],
                "rationale": "Omitted Collins",
            }
        return {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "complete",
        }

    result = await extract_and_validate_witness_claims(witness, call_llm=call_llm)
    assert result.ok is True
    assert len(result.claims) == 2
    assert not any(w.code == WARNING_CLAIM_EXTRACTION_INCOMPLETE for w in result.warnings)
    assert any(w.code == WARNING_CLAIM_EXTRACTION_CORRECTED for w in result.warnings)


# --- M6 -----------------------------------------------------------------


def test_m6_path_traversal_correlation_id_sanitized(tmp_path, monkeypatch):
    from hallucination_tribunal.tribunal import diagnostics as diag

    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    from hallucination_tribunal.core.config import get_settings

    get_settings.cache_clear()
    path = diag.record_revision_extraction_diagnostic(
        correlation_id="../etc/passwd",
        prompt_name="revision_claim_extraction",
        provider="mock",
        model="mock",
        draft_text="draft",
        extraction_response={"claims": []},
    )
    assert path is not None
    assert path.parent == tmp_path.resolve()
    assert ".." not in path.name
    get_settings.cache_clear()
