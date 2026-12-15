from unittest.mock import AsyncMock, patch

import pytest

from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    ProsecutorObjection,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.agents import (
    extract_claims,
    generate_objections,
    generate_verdicts,
    generate_witness_answer,
    revise_final_answer,
)


@pytest.fixture
def sources():
    return [
        RetrievedSource(
            chunk_id="c1",
            document_id="d1",
            filename="ai_usage_policy.md",
            page_number=1,
            section_title="External LLM APIs",
            text="External LLM APIs require approval from the AI Governance Committee.",
            similarity_score=0.92,
        )
    ]


@pytest.mark.asyncio
async def test_witness_no_sources():
    result = await generate_witness_answer("test?", [])
    assert "not contain enough evidence" in result.answer_text.lower()


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_witness_with_sources(mock_llm, sources):
    mock_llm.return_value = {
        "answer_text": "External LLM APIs require approval.",
        "citations": [
            {
                "document_name": "ai_usage_policy.md",
                "page_number": 1,
                "section_title": "External LLM APIs",
                "chunk_id": "c1",
            }
        ],
        "uncertainty_notes": None,
    }
    result = await generate_witness_answer("Are external LLM APIs allowed?", sources)
    assert "approval" in result.answer_text
    assert len(result.citations) == 1


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_extract_claims(mock_llm, sources):
    async def side_effect(prompt_name, user_content, schema):
        assert "Retrieved Evidence" not in user_content
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "External LLM APIs require approval.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": (
                            "External LLM APIs require approval."
                        ),
                    }
                ]
            }
        if prompt_name == "claim_extraction_faithfulness":
            return {
                "status": "complete",
                "omitted_assertions": [],
                "unfaithful_claim_ids": [],
                "distorted_claim_ids": [],
                "rationale": "Faithful",
            }
        raise AssertionError(f"unexpected prompt {prompt_name}")

    mock_llm.side_effect = side_effect
    witness = WitnessAnswer(
        answer_text="External LLM APIs require approval.", citations=[]
    )
    claims = await extract_claims(witness, sources)
    assert len(claims) == 1


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_generate_objections(mock_llm, sources):
    claims = [
        Claim(claim_id="claim-1", claim_text="All LLM APIs are always allowed.", extracted_from_sentence="")
    ]
    witness = WitnessAnswer(answer_text="All LLM APIs are always allowed.", citations=[])
    mock_llm.return_value = {
        "objections": [
            {
                "claim_id": "claim-1",
                "objection_type": "unsupported",
                "explanation": "Policy requires approval.",
                "missing_evidence": "Approval record",
                "contradicted_by_sources": ["c1"],
            }
        ]
    }
    objections = await generate_objections(claims, witness, sources)
    assert len(objections) == 1
    assert objections[0].contradicted_by_sources == ["c1"]


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_generate_objections_null_contradicted_sources(mock_llm, sources):
    claims = [
        Claim(claim_id="claim-1", claim_text="All LLM APIs are always allowed.", extracted_from_sentence="")
    ]
    witness = WitnessAnswer(answer_text="All LLM APIs are always allowed.", citations=[])
    mock_llm.return_value = {
        "objections": [
            {
                "claim_id": "claim-1",
                "objection_type": "unsupported",
                "explanation": "Policy requires approval.",
                "missing_evidence": "Approval record",
                "contradicted_by_sources": None,
            }
        ]
    }
    objections = await generate_objections(claims, witness, sources)
    assert len(objections) == 1
    assert objections[0].contradicted_by_sources == []


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_generate_verdicts(mock_llm, sources):
    claims = [Claim(claim_id="claim-1", claim_text="Approval required.", extracted_from_sentence="")]
    witness = WitnessAnswer(answer_text="Approval required.", citations=[])
    objections = [
        ProsecutorObjection(
            claim_id="claim-1",
            objection_type="unsupported",
            explanation="Supported by evidence.",
        )
    ]
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "claim-1",
                "verdict": "Supported",
                "confidence": 0.95,
                "explanation": "Directly supported.",
                "supporting_sources": ["c1"],
                "recommended_revision": None,
                "relevance": "on_topic",
            }
        ]
    }
    verdicts = await generate_verdicts(claims, objections, witness, sources)
    assert verdicts[0].verdict == Verdict.SUPPORTED
    assert verdicts[0].supporting_sources == ["c1"]


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_revise_final_answer(mock_llm):
    witness = WitnessAnswer(answer_text="Original answer.", citations=[])
    sources = [
        RetrievedSource(
            chunk_id="s1",
            document_id="d1",
            filename="policy.md",
            text="Approval is required for external APIs.",
            similarity_score=0.9,
        )
    ]
    verdicts = [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.SUPPORTED,
            confidence=0.9,
            explanation="ok",
            supporting_sources=["s1"],
        )
    ]
    claims = [
        Claim(
            claim_id="c1",
            claim_text="Approval is required for external APIs.",
            extracted_from_sentence="",
        )
    ]

    async def llm_side_effect(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": (
                    "Approval is required for external APIs. [policy.md]"
                ),
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required for external APIs.",
                        "claim_type": "factual",
                        "cited_sources": ["s1"],
                        "extracted_from_sentence": (
                            "Approval is required for external APIs."
                        ),
                    }
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            import re

            ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            return {
                "extraction_coverage": {
                    "status": "complete",
                    "omitted_assertions": [],
                    "misclassified_claim_ids": [],
                    "rationale": "mock complete",
                },
                "assessments": [
                    {
                        "revised_claim_id": rid,
                        "docket_claim_ids": ["c1"],
                        "evidence_chunk_ids": ["s1"],
                        "outcome": "supported_by_evidence",
                        "rationale": "mock supported",
                    }
                    for rid in ids
                ],
            }
        raise AssertionError(f"Unexpected prompt {prompt_name}")

    mock_llm.side_effect = llm_side_effect
    result = await revise_final_answer(
        witness, verdicts, claims, sources=sources
    )
    assert "Approval is required" in result
