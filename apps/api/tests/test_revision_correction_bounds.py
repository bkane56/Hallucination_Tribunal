"""Phase E: bounded correction passes and O4 fallback paths."""

from __future__ import annotations

import re

import pytest

from hallucination_tribunal.constants.tribunal import (
    MAX_REVISION_CORRECTION_PASSES,
    SEMANTIC_OUTCOME_NEWLY_INTRODUCED_UNGROUNDED,
    SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
    WARNING_REVISION_CONSERVATIVE_FALLBACK,
    WARNING_REVISION_VALIDATION_FALLBACK,
    WARNING_REVISION_CORRECTION_APPLIED,
    WARNING_REVISION_NEW_CLAIM,
)
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    ValidationWarning,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.revision import run_grounded_revision


def mock_semantic_assessments(
    user_content: str,
    *,
    evidence_id: str = "s1",
    reject_extra: bool = True,
) -> dict:
    ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
    assessments = []
    for index, rid in enumerate(ids):
        if index == 0 or not reject_extra:
            assessments.append(
                {
                    "revised_claim_id": rid,
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": [evidence_id],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "mock supported_by_evidence",
                }
            )
        else:
            assessments.append(
                {
                    "revised_claim_id": rid,
                    "docket_claim_ids": [],
                    "evidence_chunk_ids": [],
                    "outcome": SEMANTIC_OUTCOME_NEWLY_INTRODUCED_UNGROUNDED,
                    "rationale": "mock newly_introduced_ungrounded",
                }
            )
    return {
        "extraction_coverage": {
            "status": "complete",
            "omitted_assertions": [],
            "misclassified_claim_ids": [],
            "rationale": "mock complete",
        },
        "assessments": assessments,
    }


def _source(chunk_id: str, text: str) -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id="doc-a",
        filename="policy.md",
        page_number=1,
        text=text,
        similarity_score=0.9,
    )


def _claim(claim_id: str, text: str) -> Claim:
    return Claim(claim_id=claim_id, claim_text=text, extracted_from_sentence=text)


def _verdict(claim_id: str, verdict: Verdict, sources: list[str]) -> JudgeVerdict:
    return JudgeVerdict(
        claim_id=claim_id,
        verdict=verdict,
        confidence=0.8,
        explanation="test",
        supporting_sources=sources,
    )


@pytest.mark.asyncio
async def test_correction_successfully_removes_ungrounded_content():
    sources = [_source("s1", "Approval is required for external APIs.")]
    claims = [_claim("c1", "Approval is required for external APIs.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]
    prompts: list[str] = []

    async def call_llm(prompt_name, user_content, schema):
        prompts.append(prompt_name)
        if prompt_name == "final_revision":
            return {
                "final_answer": (
                    "Approval is required for external APIs. "
                    "Also, Mars has a secret data center."
                ),
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction") and sum(1 for p in prompts if p in ("claim_extraction", "revision_claim_extraction")) == 1:
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required for external APIs.",
                        "claim_type": "factual",
                        "cited_sources": ["s1"],
                        "extracted_from_sentence": (
                            "Approval is required for external APIs."
                        ),
                    },
                    {
                        "claim_text": "Mars has a secret data center.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": (
                            "Also, Mars has a secret data center."
                        ),
                    },
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content, reject_extra=True)
        if prompt_name == "final_revision_correction":
            assert "Mars" in user_content or "ungrounded" in user_content.lower()
            return {
                "final_answer": "Approval is required for external APIs.",
                "citation_chunk_ids": ["s1"],
            }
        # Second claim extraction after correction.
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

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Draft", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is False
    assert "Mars" not in outcome.final_answer
    assert outcome.generation_passes == 2
    assert prompts.count("final_revision") == 1
    assert prompts.count("final_revision_correction") == 1
    assert any(w.code == WARNING_REVISION_CORRECTION_APPLIED for w in outcome.warnings)
    # E.3: successful correction supersedes outstanding NEW_CLAIM defect warnings.
    assert not any(w.code == WARNING_REVISION_NEW_CLAIM for w in outcome.warnings)
    correction = next(
        w for w in outcome.warnings if w.code == WARNING_REVISION_CORRECTION_APPLIED
    )
    assert "resolved" in correction.message.lower() or "successfully" in correction.message.lower()


@pytest.mark.asyncio
async def test_correction_failure_triggers_conservative_fallback():
    sources = [_source("s1", "Approval is required for external APIs.")]
    claims = [_claim("c1", "Approval is required for external APIs.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name in {"final_revision", "final_revision_correction"}:
            return {
                "final_answer": (
                    "Approval is required for external APIs. "
                    "Unicorns manage the encryption keys."
                ),
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content, reject_extra=True)
        return {
            "claims": [
                {
                    "claim_text": "Approval is required for external APIs.",
                    "claim_type": "factual",
                    "cited_sources": ["s1"],
                    "extracted_from_sentence": (
                        "Approval is required for external APIs."
                    ),
                },
                {
                    "claim_text": "Unicorns manage the encryption keys.",
                    "claim_type": "factual",
                    "cited_sources": [],
                    "extracted_from_sentence": (
                        "Unicorns manage the encryption keys."
                    ),
                },
            ]
        }

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(
            answer_text="Unverified witness with unicorns.", citations=[]
        ),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer != "Unverified witness with unicorns."
    assert "unicorns" not in outcome.final_answer.lower()
    assert outcome.final_answer == (
        "The provided documents do not contain enough evidence to answer this question."
    )
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )
    # E.3.1: unsuccessful correction must not claim CORRECTION_APPLIED.
    assert not any(
        w.code == WARNING_REVISION_CORRECTION_APPLIED for w in outcome.warnings
    )
    assert any(w.code == WARNING_REVISION_NEW_CLAIM for w in outcome.warnings)


def test_select_o4_fallback_never_reconstructs_validated_draft():
    """E.3: successful drafts return immediately; select_o4 is insufficient-only."""
    from hallucination_tribunal.models.domain import EvidenceItem, EvidenceOrigin
    from hallucination_tribunal.tribunal.revision import (
        INSUFFICIENT_EVIDENCE_ANSWER,
        select_o4_fallback_answer,
    )

    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]
    pool = {
        "s1": EvidenceItem(
            chunk_id="s1",
            document_id="doc-a",
            filename="policy.md",
            text="Approval is required.",
            origins=[EvidenceOrigin.WITNESS],
            query_ids=["q"],
        )
    }
    draft = "Approval is required. [policy.md, p. 1]"
    answer, used_draft = select_o4_fallback_answer(
        witness=WitnessAnswer(answer_text="Raw witness draft", citations=[]),
        claims=claims,
        verdicts=verdicts,
        evidence_pool=pool,
    )
    assert used_draft is False
    assert answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert answer != draft


@pytest.mark.asyncio
async def test_correction_budget_zero_uses_conservative_fallback():
    sources = [_source("s1", "Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": "Approval is required. Extra invented fact about zebras.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content, reject_extra=True)
        return {
            "claims": [
                {
                    "claim_text": "Approval is required.",
                    "claim_type": "factual",
                    "cited_sources": ["s1"],
                    "extracted_from_sentence": "Approval is required.",
                },
                {
                    "claim_text": "Extra invented fact about zebras.",
                    "claim_type": "factual",
                    "cited_sources": [],
                    "extracted_from_sentence": "Extra invented fact about zebras.",
                },
            ]
        }

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Witness", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
        max_correction_passes=0,
    )
    assert outcome.used_fallback is True
    assert outcome.used_validated_draft is False
    assert "zebras" not in outcome.final_answer.lower()
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )


@pytest.mark.asyncio
async def test_enforces_correction_pass_limit():
    assert MAX_REVISION_CORRECTION_PASSES == 1
    sources = [_source("s1", "Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]
    revision_calls = {"final_revision": 0, "final_revision_correction": 0}

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name in revision_calls:
            revision_calls[prompt_name] += 1
            return {
                "final_answer": "Approval is required. Invented satellites overhead.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content, reject_extra=True)
        return {
            "claims": [
                {
                    "claim_text": "Approval is required.",
                    "claim_type": "factual",
                    "cited_sources": ["s1"],
                    "extracted_from_sentence": "Approval is required.",
                },
                {
                    "claim_text": "Invented satellites overhead.",
                    "claim_type": "factual",
                    "cited_sources": [],
                    "extracted_from_sentence": "Invented satellites overhead.",
                },
            ]
        }

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Witness", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
        max_correction_passes=MAX_REVISION_CORRECTION_PASSES,
    )
    assert revision_calls["final_revision"] == 1
    assert revision_calls["final_revision_correction"] == 1
    assert outcome.generation_passes == 2
    assert outcome.generation_passes <= 1 + MAX_REVISION_CORRECTION_PASSES
    assert outcome.used_fallback is True


@pytest.mark.asyncio
async def test_collect_warnings_receives_fallback_codes():
    sources = [_source("s1", "Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]
    collected: list[ValidationWarning] = []

    async def call_llm(prompt_name, user_content, schema):
        raise ConnectionError("down")

    await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Witness", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
        collect_warnings=collected,
    )
    assert any(w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in collected)


@pytest.mark.asyncio
async def test_correction_success_collects_warnings_on_happy_path():
    sources = [_source("s1", "Approval is required for external APIs.")]
    claims = [_claim("c1", "Approval is required for external APIs.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]
    collected: list[ValidationWarning] = []

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": (
                    "Approval is required for external APIs. Extra planet claim."
                ),
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction") and "Extra planet" in user_content:
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required for external APIs.",
                        "claim_type": "factual",
                        "cited_sources": ["s1"],
                        "extracted_from_sentence": (
                            "Approval is required for external APIs."
                        ),
                    },
                    {
                        "claim_text": "Extra planet claim.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "Extra planet claim.",
                    },
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content, reject_extra=True)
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
                    "cited_sources": ["s1"],
                    "extracted_from_sentence": (
                        "Approval is required for external APIs."
                    ),
                }
            ]
        }

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Draft", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
        collect_warnings=collected,
    )
    assert outcome.used_fallback is False
    assert any(w.code == WARNING_REVISION_CORRECTION_APPLIED for w in collected)


@pytest.mark.asyncio
async def test_correction_llm_failure_falls_back():
    sources = [_source("s1", "Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": "Approval is required. Invented moons.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required.",
                        "claim_type": "factual",
                        "cited_sources": ["s1"],
                        "extracted_from_sentence": "Approval is required.",
                    },
                    {
                        "claim_text": "Invented moons.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "Invented moons.",
                    },
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content, reject_extra=True)
        if prompt_name == "final_revision_correction":
            raise TimeoutError("correction provider failed")
        raise AssertionError(prompt_name)

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Witness", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )


@pytest.mark.asyncio
async def test_independent_path_uses_catalog_evidence():
    from hallucination_tribunal.models.domain import EvidenceCatalog, EvidenceItem, EvidenceOrigin

    catalog = EvidenceCatalog(
        items={
            "j1": EvidenceItem(
                chunk_id="j1",
                document_id="doc-a",
                filename="judge.md",
                page_number=2,
                text="Judge-only evidence says approval is mandatory.",
                origins=[EvidenceOrigin.JUDGE],
                query_ids=["q"],
            )
        }
    )
    claims = [_claim("c1", "Approval is mandatory.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["j1"])]
    seen_evidence: list[str] = []

    async def call_llm(prompt_name, user_content, schema):
        seen_evidence.append(user_content)
        if prompt_name == "final_revision":
            return {
                "final_answer": "Approval is mandatory. [judge.md, p. 2]",
                "citation_chunk_ids": ["j1"],
            }
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content, evidence_id="j1")
        return {
            "claims": [
                {
                    "claim_text": "Approval is mandatory.",
                    "claim_type": "factual",
                    "cited_sources": ["j1"],
                    "extracted_from_sentence": "Approval is mandatory.",
                }
            ]
        }

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Draft", citations=[]),
        verdicts=verdicts,
        claims=claims,
        catalog=catalog,
        sources=[],
        call_llm=call_llm,
    )
    assert outcome.used_fallback is False
    assert "Judge-only evidence" in seen_evidence[0]
    assert "Approval is mandatory" in outcome.final_answer
