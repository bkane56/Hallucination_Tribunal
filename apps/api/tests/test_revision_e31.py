"""Phase E.3.1 regressions: provider operational exceptions and correction warnings.

Mocked LLM/provider outcomes establish orchestration and fail-safe behavior only,
not live-model accuracy.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from pydantic import ValidationError

from hallucination_tribunal.constants.tribunal import (
    SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
    WARNING_REVISION_CONSERVATIVE_FALLBACK,
    WARNING_REVISION_VALIDATION_FALLBACK,
    WARNING_REVISION_CORRECTION_APPLIED,
    WARNING_REVISION_EMPTY_EXTRACTION,
    WARNING_REVISION_INCOMPLETE_EXTRACTION,
    WARNING_REVISION_NEW_CLAIM,
)
from hallucination_tribunal.core.providers.llm import OllamaModelUnavailableError
from hallucination_tribunal.core.providers.ollama_llm import OllamaLLMProvider
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.revision import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    REVISION_OPERATIONAL_ERRORS,
    run_grounded_revision,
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


def _source(cid: str, text: str) -> RetrievedSource:
    return RetrievedSource(
        chunk_id=cid,
        document_id="doc-a",
        filename="policy.md",
        page_number=1,
        text=text,
        similarity_score=0.9,
    )


def _coverage() -> dict:
    return {
        "status": "complete",
        "omitted_assertions": [],
        "misclassified_claim_ids": [],
        "rationale": "mock complete",
    }


def _rejecting_semantic(user_content: str) -> dict:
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
    return {"extraction_coverage": _coverage(), "assessments": assessments}


def _ungrounded_extraction() -> dict:
    return {
        "claims": [
            {
                "claim_text": "Approval is required.",
                "claim_type": "factual",
                "extracted_from_sentence": "Approval is required.",
            },
            {
                "claim_text": "Invented moons orbit Mars.",
                "claim_type": "factual",
                "extracted_from_sentence": "Invented moons orbit Mars.",
            },
        ]
    }


# ---------------------------------------------------------------------------
# H1: provider operational failures follow safe fallback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [
        httpx.TimeoutException("ollama timed out"),
        httpx.ConnectError("connection refused"),
        httpx.HTTPStatusError(
            "server error",
            request=httpx.Request("POST", "http://localhost/api/chat"),
            response=httpx.Response(500),
        ),
        TimeoutError("builtin timeout"),
        json.JSONDecodeError("Expecting value", "not-json", 0),
    ],
)
async def test_h1_provider_operational_errors_follow_safe_fallback(exc):
    witness = "Unverified witness must not escape."

    async def call_llm(prompt_name, user_content, schema):
        raise exc

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text=witness, citations=[]),
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        claims=[_claim("c1", "Approval is required.")],
        sources=[_source("s1", "Approval is required.")],
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert outcome.final_answer != witness
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )
    assert outcome.generation_passes <= 2


@pytest.mark.asyncio
async def test_h1_ollama_model_unavailable_follows_safe_fallback():
    async def call_llm(prompt_name, user_content, schema):
        raise OllamaModelUnavailableError(
            "Ollama model 'missing' is not available (model not found)."
        )

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Unverified witness", citations=[]),
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        claims=[_claim("c1", "Approval is required.")],
        sources=[_source("s1", "Approval is required.")],
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert outcome.final_answer != "Unverified witness"


@pytest.mark.asyncio
async def test_h1_ollama_provider_404_raises_dedicated_exception():
    mock_response = MagicMock()
    mock_response.status_code = 404
    mock_response.text = "model 'absent' not found"
    mock_client = MagicMock()
    mock_client.is_closed = False
    mock_client.post = AsyncMock(return_value=mock_response)

    with patch(
        "hallucination_tribunal.core.providers.ollama_llm.httpx.AsyncClient",
        return_value=mock_client,
    ):
        provider = OllamaLLMProvider()
        with pytest.raises(OllamaModelUnavailableError) as caught:
            await provider.generate("system", "user")
    assert type(caught.value) is OllamaModelUnavailableError
    assert "not available" in str(caught.value).lower()


@pytest.mark.asyncio
async def test_h1_openai_api_timeout_follows_safe_fallback():
    openai = pytest.importorskip("openai")

    async def call_llm(prompt_name, user_content, schema):
        raise openai.APITimeoutError(request=httpx.Request("POST", "https://api.openai.com"))

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Unverified witness", citations=[]),
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        claims=[_claim("c1", "Approval is required.")],
        sources=[_source("s1", "Approval is required.")],
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER


@pytest.mark.asyncio
async def test_h1_malformed_provider_validation_error_follows_safe_fallback():
    async def call_llm(prompt_name, user_content, schema):
        raise ValidationError.from_exception_data("Payload", [])

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Unverified witness", citations=[]),
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        claims=[_claim("c1", "Approval is required.")],
        sources=[_source("s1", "Approval is required.")],
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [
        TypeError("app type bug"),
        KeyError("missing_key"),
        ValueError("app value bug"),
        RuntimeError("unexpected app runtime bug"),
    ],
)
async def test_h1_unexpected_programming_errors_still_propagate(exc):
    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            raise exc
        raise AssertionError(prompt_name)

    with pytest.raises(type(exc)):
        await run_grounded_revision(
            witness=WitnessAnswer(answer_text="Draft", citations=[]),
            verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
            claims=[_claim("c1", "Approval is required.")],
            sources=[_source("s1", "Approval is required.")],
            call_llm=call_llm,
        )


@pytest.mark.asyncio
async def test_h1_httpx_timeout_on_correction_path_falls_back_without_success_warning():
    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": "Approval is required. Invented moons.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            return _ungrounded_extraction()
        if prompt_name == "revision_semantic_assessment":
            return _rejecting_semantic(user_content)
        if prompt_name == "final_revision_correction":
            raise httpx.TimeoutException("correction timed out")
        raise AssertionError(prompt_name)

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Unverified witness", citations=[]),
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        claims=[_claim("c1", "Approval is required.")],
        sources=[_source("s1", "Approval is required.")],
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert outcome.final_answer != "Unverified witness"
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )
    assert not any(
        w.code == WARNING_REVISION_CORRECTION_APPLIED for w in outcome.warnings
    )
    assert outcome.generation_passes == 1  # correction LLM failed before completing


def test_h1_revision_operational_errors_include_httpx_and_ollama():
    assert httpx.TimeoutException in REVISION_OPERATIONAL_ERRORS
    assert httpx.ConnectError in REVISION_OPERATIONAL_ERRORS or httpx.TransportError in REVISION_OPERATIONAL_ERRORS
    assert httpx.HTTPStatusError in REVISION_OPERATIONAL_ERRORS
    assert OllamaModelUnavailableError in REVISION_OPERATIONAL_ERRORS
    assert TypeError not in REVISION_OPERATIONAL_ERRORS
    assert KeyError not in REVISION_OPERATIONAL_ERRORS
    assert ValueError not in REVISION_OPERATIONAL_ERRORS
    assert RuntimeError not in REVISION_OPERATIONAL_ERRORS


# ---------------------------------------------------------------------------
# L-E3-1: CORRECTION_APPLIED only after successful validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_l_e31_successful_initial_revision_has_no_correction_warning():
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
            return {
                "extraction_coverage": _coverage(),
                "assessments": [
                    {
                        "revised_claim_id": "ignored",
                        "docket_claim_ids": ["c1"],
                        "evidence_chunk_ids": ["s1"],
                        "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                        "rationale": "ok",
                    }
                ],
            }
        raise AssertionError(prompt_name)

    # Patch semantic to bind extracted claim ids dynamically.
    async def call_llm_bound(prompt_name, user_content, schema):
        if prompt_name == "revision_semantic_assessment":
            import re

            ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            rid = ids[0] if ids else "r1"
            return {
                "extraction_coverage": _coverage(),
                "assessments": [
                    {
                        "revised_claim_id": rid,
                        "docket_claim_ids": ["c1"],
                        "evidence_chunk_ids": ["s1"],
                        "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                        "rationale": "ok",
                    }
                ],
            }
        return await call_llm(prompt_name, user_content, schema)

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Draft", citations=[]),
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        claims=[_claim("c1", "Approval is required.")],
        sources=[_source("s1", "Approval is required.")],
        call_llm=call_llm_bound,
    )
    assert outcome.used_fallback is False
    assert not any(
        w.code == WARNING_REVISION_CORRECTION_APPLIED for w in outcome.warnings
    )


@pytest.mark.asyncio
async def test_l_e31_failed_correction_does_not_emit_correction_applied():
    async def call_llm(prompt_name, user_content, schema):
        if prompt_name in {"final_revision", "final_revision_correction"}:
            return {
                "final_answer": "Approval is required. Invented moons.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            return _ungrounded_extraction()
        if prompt_name == "revision_semantic_assessment":
            return _rejecting_semantic(user_content)
        raise AssertionError(prompt_name)

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Unverified witness", citations=[]),
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        claims=[_claim("c1", "Approval is required.")],
        sources=[_source("s1", "Approval is required.")],
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )
    assert not any(
        w.code == WARNING_REVISION_CORRECTION_APPLIED for w in outcome.warnings
    )
    # Unresolved initial defects remain visible (new-claim and/or incomplete extract).
    assert any(
        w.code
        in {
            WARNING_REVISION_NEW_CLAIM,
            WARNING_REVISION_INCOMPLETE_EXTRACTION,
            WARNING_REVISION_EMPTY_EXTRACTION,
        }
        for w in outcome.warnings
    )
