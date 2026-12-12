"""Phase E.3 regressions for L1/L2/L3 and simplified fallback behavior.

These tests exercise existing callable interfaces. Mocked LLM outcomes establish
orchestration and deterministic enforcement only, not live-model accuracy.
"""

from __future__ import annotations

import pytest

from hallucination_tribunal.constants.tribunal import (
    SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
    WARNING_REVISION_CONSERVATIVE_FALLBACK,
    WARNING_REVISION_VALIDATION_FALLBACK,
    WARNING_REVISION_CORRECTION_APPLIED,
    WARNING_REVISION_NEW_CLAIM,
    WARNING_REVISION_SEMANTIC_FAILED,
)
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.revision import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    BoundedEvidenceEntry,
    BoundedEvidencePack,
    apply_semantic_assessments,
    run_grounded_revision,
    validate_revised_answer,
)


def _claim(cid: str, text: str) -> Claim:
    return Claim(claim_id=cid, claim_text=text, extracted_from_sentence=text)


def _verdict(cid: str, verdict: Verdict, sources: list[str] | None = None) -> JudgeVerdict:
    return JudgeVerdict(
        claim_id=cid,
        verdict=verdict,
        confidence=0.9,
        explanation="test",
        supporting_sources=sources or [],
    )


def _entry(cid: str, text: str, claims: frozenset[str]) -> BoundedEvidenceEntry:
    return BoundedEvidenceEntry(
        chunk_id=cid,
        document_id="doc-a",
        filename="policy.md",
        page_number=1,
        section_title=None,
        associated_claim_ids=claims,
        supplied_text=text,
        original_length=len(text),
        truncated=False,
    )


def _coverage() -> dict:
    return {
        "status": "complete",
        "omitted_assertions": [],
        "misclassified_claim_ids": [],
        "rationale": "mock complete",
    }


# ---------------------------------------------------------------------------
# L1: no placeholder evidence
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_l1_empty_evidence_block_with_authorized_ids_fails_closed():
    """Authorized IDs plus empty block must not fabricate usable evidence."""

    async def call_llm(prompt_name, user_content, schema):
        raise AssertionError("semantic assessment must not run on fabricated evidence")

    result, calls = await validate_revised_answer(
        final_answer="Approval is required.",
        citation_chunk_ids=["s1"],
        extracted_claims=[_claim("r1", "Approval is required.")],
        docket_claims=[_claim("c1", "Approval is required.")],
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        authorized_chunk_ids={"s1"},
        evidence_block="",
        call_llm=call_llm,
        operational_errors=(TimeoutError,),
    )
    assert result.ok is False
    assert calls == 0
    joined = " ".join(result.problems + [w.message for w in result.warnings])
    assert "(supplied)" not in joined


@pytest.mark.asyncio
async def test_l1_fabricated_placeholder_evidence_fails_closed():
    async def call_llm(prompt_name, user_content, schema):
        raise AssertionError("must not assess placeholder evidence")

    result, calls = await validate_revised_answer(
        final_answer="Approval is required.",
        citation_chunk_ids=["s1"],
        extracted_claims=[_claim("r1", "Approval is required.")],
        docket_claims=[_claim("c1", "Approval is required.")],
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        authorized_chunk_ids={"s1"},
        evidence_block="(supplied)",
        call_llm=call_llm,
        operational_errors=(TimeoutError,),
    )
    assert result.ok is False
    assert calls == 0


@pytest.mark.asyncio
async def test_l1_legacy_block_without_pack_fails_closed():
    """Legacy ID/block path cannot establish trustworthy truncation metadata."""

    async def call_llm(prompt_name, user_content, schema):
        raise AssertionError("legacy adapter must fail closed")

    result, calls = await validate_revised_answer(
        final_answer="Approval is required.",
        citation_chunk_ids=["s1"],
        extracted_claims=[_claim("r1", "Approval is required.")],
        docket_claims=[_claim("c1", "Approval is required.")],
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        authorized_chunk_ids={"s1"},
        evidence_block="[chunk_id=s1] Approval is required.\n",
        call_llm=call_llm,
        operational_errors=(TimeoutError,),
    )
    assert result.ok is False
    assert calls == 0
    assert any("BoundedEvidencePack" in p for p in result.problems)


@pytest.mark.asyncio
async def test_l1_valid_bounded_pack_still_works():
    pack = BoundedEvidencePack(
        entries=[_entry("s1", "Approval is required.", frozenset({"c1"}))]
    )

    async def call_llm(prompt_name, user_content, schema):
        assert "(supplied)" not in user_content
        return {
            "extraction_coverage": _coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "ok",
                }
            ],
        }

    result, calls = await validate_revised_answer(
        final_answer="Approval is required.",
        citation_chunk_ids=["s1"],
        extracted_claims=[_claim("r1", "Approval is required.")],
        docket_claims=[_claim("c1", "Approval is required.")],
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        evidence_pack=pack,
        call_llm=call_llm,
        operational_errors=(TimeoutError,),
    )
    assert result.ok is True
    assert calls == 1


# ---------------------------------------------------------------------------
# L2: strict docket-ID validation
# ---------------------------------------------------------------------------


def test_l2_malformed_docket_entries_reject_entire_assessment():
    factual = [_claim("r1", "Approval is required.")]
    docket = [_claim("c1", "Approval is required.")]
    entry = {"s1": _entry("s1", "Approval is required.", frozenset({"c1"}))}
    for docket_ids in (
        ["c1", 1],
        ["c1", None],
        ["", " ", "c1"],
    ):
        result = apply_semantic_assessments(
            raw_payload={
                "extraction_coverage": _coverage(),
                "assessments": [
                    {
                        "revised_claim_id": "r1",
                        "docket_claim_ids": docket_ids,
                        "evidence_chunk_ids": ["s1"],
                        "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                        "rationale": "should fail",
                    }
                ],
            },
            factual_claims=factual,
            docket_claims=docket,
            authorized_chunk_ids={"s1"},
            claim_to_chunks={"c1": {"s1"}},
            entry_by_id=entry,
            all_extracted_claim_ids={"r1"},
        )
        assert result.ok is False, docket_ids


def test_l2_single_valid_docket_still_passes():
    result = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "ok",
                }
            ],
        },
        factual_claims=[_claim("r1", "Approval is required.")],
        docket_claims=[_claim("c1", "Approval is required.")],
        authorized_chunk_ids={"s1"},
        claim_to_chunks={"c1": {"s1"}},
        entry_by_id={"s1": _entry("s1", "Approval is required.", frozenset({"c1"}))},
        all_extracted_claim_ids={"r1"},
    )
    assert result.ok is True


# ---------------------------------------------------------------------------
# L3: programming errors surface; provider timeouts stay safe
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_l3_unexpected_typeerror_in_validation_surfaces():
    """Default revision operational set must not swallow application TypeError."""
    sources = [
        RetrievedSource(
            chunk_id="s1",
            document_id="doc-a",
            filename="policy.md",
            page_number=1,
            text="Approval is required.",
            similarity_score=0.9,
        )
    ]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": "Approval is required.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required.",
                        "claim_type": "factual",
                        "extracted_from_sentence": "Approval is required.",
                    }
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            raise TypeError("bug in application validation path")
        raise AssertionError(prompt_name)

    with pytest.raises(TypeError, match="bug in application validation path"):
        await run_grounded_revision(
            witness=WitnessAnswer(answer_text="Draft", citations=[]),
            verdicts=verdicts,
            claims=claims,
            sources=sources,
            call_llm=call_llm,
        )


@pytest.mark.asyncio
async def test_l3_unexpected_keyerror_in_validation_surfaces():
    sources = [
        RetrievedSource(
            chunk_id="s1",
            document_id="doc-a",
            filename="policy.md",
            page_number=1,
            text="Approval is required.",
            similarity_score=0.9,
        )
    ]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": "Approval is required.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required.",
                        "claim_type": "factual",
                        "extracted_from_sentence": "Approval is required.",
                    }
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            raise KeyError("missing_internal_key")
        raise AssertionError(prompt_name)

    with pytest.raises(KeyError, match="missing_internal_key"):
        await run_grounded_revision(
            witness=WitnessAnswer(answer_text="Draft", citations=[]),
            verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
            claims=[_claim("c1", "Approval is required.")],
            sources=sources,
            call_llm=call_llm,
        )


@pytest.mark.asyncio
async def test_l3_provider_timeout_follows_safe_fallback():
    sources = [
        RetrievedSource(
            chunk_id="s1",
            document_id="doc-a",
            filename="policy.md",
            page_number=1,
            text="Approval is required.",
            similarity_score=0.9,
        )
    ]

    async def call_llm(prompt_name, user_content, schema):
        raise TimeoutError("provider down")

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Unverified witness", citations=[]),
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        claims=[_claim("c1", "Approval is required.")],
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert outcome.final_answer != "Unverified witness"
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )


# ---------------------------------------------------------------------------
# Superseded warning accuracy after successful correction
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_successful_correction_does_not_leave_outstanding_defect_warnings():
    sources = [
        RetrievedSource(
            chunk_id="s1",
            document_id="doc-a",
            filename="policy.md",
            page_number=1,
            text="Approval is required for external APIs.",
            similarity_score=0.9,
        )
    ]
    claims = [_claim("c1", "Approval is required for external APIs.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]
    prompts: list[str] = []

    async def call_llm(prompt_name, user_content, schema):
        prompts.append(prompt_name)
        if prompt_name == "final_revision":
            return {
                "final_answer": (
                    "Approval is required for external APIs. "
                    "Mars has a secret data center."
                ),
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction") and sum(1 for p in prompts if p in ("claim_extraction", "revision_claim_extraction")) == 1:
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required for external APIs.",
                        "claim_type": "factual",
                        "extracted_from_sentence": "Approval is required.",
                    },
                    {
                        "claim_text": "Mars has a secret data center.",
                        "claim_type": "factual",
                        "extracted_from_sentence": "Mars has a secret data center.",
                    },
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            import re

            ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            assessments = []
            for index, rid in enumerate(ids):
                if index == 0:
                    assessments.append(
                        {
                            "revised_claim_id": rid,
                            "docket_claim_ids": ["c1"],
                            "evidence_chunk_ids": ["s1"],
                            "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                            "rationale": "ok",
                        }
                    )
                else:
                    assessments.append(
                        {
                            "revised_claim_id": rid,
                            "docket_claim_ids": ["c1"],
                            "evidence_chunk_ids": [],
                            "outcome": "newly_introduced_ungrounded",
                            "rationale": "ungrounded",
                        }
                    )
            return {
                "extraction_coverage": _coverage(),
                "assessments": assessments,
            }
        if prompt_name == "final_revision_correction":
            return {
                "final_answer": "Approval is required for external APIs.",
                "citation_chunk_ids": ["s1"],
            }
        return {
            "claims": [
                {
                    "claim_text": "Approval is required for external APIs.",
                    "claim_type": "factual",
                    "extracted_from_sentence": "Approval is required.",
                }
            ]
        }

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Draft", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
        operational_errors=(TimeoutError,),
    )
    assert outcome.used_fallback is False
    assert "Mars" not in outcome.final_answer
    assert any(w.code == WARNING_REVISION_CORRECTION_APPLIED for w in outcome.warnings)
    assert not any(w.code == WARNING_REVISION_NEW_CLAIM for w in outcome.warnings)
    assert not any(
        w.code == WARNING_REVISION_SEMANTIC_FAILED for w in outcome.warnings
    )
    # Correction notice should acknowledge the prior failure was resolved.
    correction = next(
        w for w in outcome.warnings if w.code == WARNING_REVISION_CORRECTION_APPLIED
    )
    assert "corrected" in correction.message.lower() or "resolved" in correction.message.lower()
