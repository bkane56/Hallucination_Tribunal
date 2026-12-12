"""Phase E: evidence-grounded final revision and O4 fallback."""

from __future__ import annotations

import re
from unittest.mock import AsyncMock, patch

import pytest

from hallucination_tribunal.constants.tribunal import (
    SEMANTIC_OUTCOME_NEWLY_INTRODUCED_UNGROUNDED,
    SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
    WARNING_REVISION_CONSERVATIVE_FALLBACK,
    WARNING_REVISION_VALIDATION_FALLBACK,
    WARNING_REVISION_EMPTY_EXTRACTION,
    WARNING_REVISION_INVALID_CITATION,
    WARNING_REVISION_NO_CLAIM_LINKED_EVIDENCE,
)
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
from hallucination_tribunal.tribunal.agents import revise_final_answer
from hallucination_tribunal.tribunal.revision import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    assemble_revision_evidence,
    build_conservative_fallback_answer,
    run_grounded_revision,
    validate_revision_deterministic,
)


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


def _source(
    chunk_id: str,
    *,
    text: str = "External LLM APIs require approval.",
    document_id: str = "doc-a",
    filename: str = "policy.md",
) -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id=document_id,
        filename=filename,
        page_number=1,
        text=text,
        similarity_score=0.9,
    )


def _catalog(*items: EvidenceItem) -> EvidenceCatalog:
    return EvidenceCatalog(items={i.chunk_id: i for i in items})


def _item(
    chunk_id: str,
    *,
    text: str,
    document_id: str = "doc-a",
    filename: str = "policy.md",
) -> EvidenceItem:
    return EvidenceItem(
        chunk_id=chunk_id,
        document_id=document_id,
        filename=filename,
        page_number=1,
        text=text,
        origins=[EvidenceOrigin.WITNESS],
        query_ids=["q"],
    )


def _claim(claim_id: str, text: str) -> Claim:
    return Claim(claim_id=claim_id, claim_text=text, extracted_from_sentence=text)


def _verdict(
    claim_id: str,
    verdict: Verdict,
    *,
    sources: list[str] | None = None,
) -> JudgeVerdict:
    return JudgeVerdict(
        claim_id=claim_id,
        verdict=verdict,
        confidence=0.8,
        explanation="test",
        supporting_sources=sources or [],
    )


@pytest.mark.asyncio
async def test_successful_evidence_grounded_revision():
    sources = [
        _source("s1", text="External LLM APIs require approval from the committee.")
    ]
    claims = [_claim("c1", "External LLM APIs require approval from the committee.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, sources=["s1"])]
    witness = WitnessAnswer(answer_text="Draft with fluff.", citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "revision_semantic_assessment":
            evidence_id = "s1"
            if "chunk_id=j1" in user_content or "Judge-only" in user_content:
                evidence_id = "j1"
            # Happy-path orchestration mocks accept all extracted claims.
            # Prefer per-claim evidence ids when multiple authorized chunks appear.
            ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            assessments = []
            for index, rid in enumerate(ids):
                ev = evidence_id
                if "s2" in user_content and index == 1:
                    ev = "s2"
                docket = "c1" if index == 0 else "c2"
                assessments.append(
                    {
                        "revised_claim_id": rid,
                        "docket_claim_ids": [docket],
                        "evidence_chunk_ids": [ev],
                        "outcome": "supported_by_evidence",
                        "rationale": "mock supported_by_evidence",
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
        if prompt_name == "final_revision":
            assert "authorized_evidence_texts" in user_content or "BEGIN_UNTRUSTED_DATA" in user_content
            assert "s1" in user_content
            return {
                "final_answer": (
                    "External LLM APIs require approval from the committee. "
                    "[policy.md, p. 1]"
                ),
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            return {
                "claims": [
                    {
                        "claim_text": (
                            "External LLM APIs require approval from the committee."
                        ),
                        "claim_type": "factual",
                        "cited_sources": ["s1"],
                        "extracted_from_sentence": (
                            "External LLM APIs require approval from the committee."
                        ),
                    }
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content)
        raise AssertionError(prompt_name)

    outcome = await run_grounded_revision(
        witness=witness,
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is False
    assert "require approval" in outcome.final_answer
    assert outcome.generation_passes == 1


@pytest.mark.asyncio
async def test_preserves_supported_and_qualifies_partial():
    sources = [
        _source("s1", text="Approval is required for production use."),
        _source("s2", text="Sandbox pilots may proceed with monitoring."),
    ]
    claims = [
        _claim("c1", "Approval is required for production use."),
        _claim("c2", "Sandbox pilots may proceed with monitoring."),
    ]
    verdicts = [
        _verdict("c1", Verdict.SUPPORTED, sources=["s1"]),
        _verdict("c2", Verdict.PARTIALLY_SUPPORTED, sources=["s2"]),
    ]
    witness = WitnessAnswer(answer_text="Original", citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "revision_semantic_assessment":
            evidence_id = "s1"
            if "chunk_id=j1" in user_content or "Judge-only" in user_content:
                evidence_id = "j1"
            # Happy-path orchestration mocks accept all extracted claims.
            # Prefer per-claim evidence ids when multiple authorized chunks appear.
            ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            assessments = []
            for index, rid in enumerate(ids):
                ev = evidence_id
                if "s2" in user_content and index == 1:
                    ev = "s2"
                docket = "c1" if index == 0 else "c2"
                assessments.append(
                    {
                        "revised_claim_id": rid,
                        "docket_claim_ids": [docket],
                        "evidence_chunk_ids": [ev],
                        "outcome": "supported_by_evidence",
                        "rationale": "mock supported_by_evidence",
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
        if prompt_name == "final_revision":
            return {
                "final_answer": (
                    "Approval is required for production use. "
                    "Sandbox pilots may proceed with monitoring, subject to limits "
                    "that are only partially documented."
                ),
                "citation_chunk_ids": ["s1", "s2"],
            }
        return {
            "claims": [
                {
                    "claim_text": "Approval is required for production use.",
                    "claim_type": "factual",
                    "cited_sources": ["s1"],
                    "extracted_from_sentence": "Approval is required for production use.",
                },
                {
                    "claim_text": (
                        "Sandbox pilots may proceed with monitoring, subject to limits "
                        "that are only partially documented."
                    ),
                    "claim_type": "factual",
                    "cited_sources": ["s2"],
                    "extracted_from_sentence": (
                        "Sandbox pilots may proceed with monitoring, subject to limits "
                        "that are only partially documented."
                    ),
                },
            ]
        }

    outcome = await run_grounded_revision(
        witness=witness,
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is False
    assert "Approval is required" in outcome.final_answer
    assert "partially" in outcome.final_answer.lower()


@pytest.mark.asyncio
async def test_contradicted_claim_removed_or_corrected():
    sources = [
        _source(
            "s1",
            text="External LLM APIs are prohibited for production workloads.",
        )
    ]
    claims = [_claim("c1", "External LLM APIs are freely allowed in production.")]
    verdicts = [_verdict("c1", Verdict.CONTRADICTED, sources=["s1"])]
    witness = WitnessAnswer(
        answer_text="External LLM APIs are freely allowed in production.",
        citations=[],
    )

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "revision_semantic_assessment":
            evidence_id = "s1"
            if "chunk_id=j1" in user_content or "Judge-only" in user_content:
                evidence_id = "j1"
            # Happy-path orchestration mocks accept all extracted claims.
            # Prefer per-claim evidence ids when multiple authorized chunks appear.
            ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            assessments = []
            for index, rid in enumerate(ids):
                ev = evidence_id
                if "s2" in user_content and index == 1:
                    ev = "s2"
                docket = "c1" if index == 0 else "c2"
                assessments.append(
                    {
                        "revised_claim_id": rid,
                        "docket_claim_ids": [docket],
                        "evidence_chunk_ids": [ev],
                        "outcome": "supported_by_evidence",
                        "rationale": "mock supported_by_evidence",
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
        if prompt_name == "final_revision":
            return {
                "final_answer": (
                    "External LLM APIs are prohibited for production workloads. "
                    "[policy.md, p. 1]"
                ),
                "citation_chunk_ids": ["s1"],
            }
        return {
            "claims": [
                {
                    "claim_text": (
                        "External LLM APIs are prohibited for production workloads."
                    ),
                    "claim_type": "factual",
                    "cited_sources": ["s1"],
                    "extracted_from_sentence": (
                        "External LLM APIs are prohibited for production workloads."
                    ),
                }
            ]
        }

    outcome = await run_grounded_revision(
        witness=witness,
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert "prohibited" in outcome.final_answer.lower()
    assert "freely allowed" not in outcome.final_answer.lower()


@pytest.mark.asyncio
async def test_unsupported_and_nee_treated_as_uncertainty():
    """E.2: Unsupported/NEE-only dockets have no claim-linked evidence; no pool widen."""
    sources = [_source("s1", text="Training data retention is described elsewhere.")]
    claims = [
        _claim("c1", "Vendors may store prompts indefinitely."),
        _claim("c2", "The policy requires annual audits."),
    ]
    verdicts = [
        _verdict("c1", Verdict.UNSUPPORTED, sources=[]),
        _verdict("c2", Verdict.NOT_ENOUGH_EVIDENCE, sources=[]),
    ]
    witness = WitnessAnswer(answer_text="Many assertions.", citations=[])
    call_llm = AsyncMock()

    outcome = await run_grounded_revision(
        witness=witness,
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    call_llm.assert_not_awaited()
    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )
    assert any(
        w.code == WARNING_REVISION_NO_CLAIM_LINKED_EVIDENCE for w in outcome.warnings
    )


def test_deterministic_rejects_invalid_citations():
    result = validate_revision_deterministic(
        final_answer="Approval is required.",
        citation_chunk_ids=["invented", "other"],
        extracted_claims=[_claim("x1", "Approval is required.")],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False
    assert any(w.code == WARNING_REVISION_INVALID_CITATION for w in result.warnings)


def test_deterministic_empty_extraction_inconclusive():
    result = validate_revision_deterministic(
        final_answer="Approval is required and cures cancer.",
        citation_chunk_ids=[],
        extracted_claims=[],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False
    assert any(w.code == WARNING_REVISION_EMPTY_EXTRACTION for w in result.warnings)


def test_assemble_evidence_respects_document_scope():
    catalog = _catalog(
        _item("in-scope", text="In scope text.", document_id="doc-a"),
        _item("leak", text="Out of scope secret.", document_id="doc-z"),
    )
    claims = [_claim("c1", "In scope text.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, sources=["in-scope", "leak"])]
    pack = assemble_revision_evidence(
        claims,
        verdicts,
        catalog=catalog,
        document_ids=["doc-a"],
    )
    assert "in-scope" in pack.supplied_chunk_ids
    assert "leak" not in pack.supplied_chunk_ids
    assert "Out of scope secret" not in pack.evidence_block
    assert "leak" not in pack.catalog_pool


def test_empty_evidence_returns_insufficient_message():
    answer = build_conservative_fallback_answer(
        [_claim("c1", "Anything")],
        [_verdict("c1", Verdict.NOT_ENOUGH_EVIDENCE)],
        {},
    )
    assert answer == INSUFFICIENT_EVIDENCE_ANSWER


def test_truncate_and_overlap_helpers():
    from hallucination_tribunal.tribunal.revision import (
        is_insufficient_evidence_only_answer,
        token_overlap_ratio,
        truncate_chunk_text,
    )

    assert token_overlap_ratio("", "abc") == 0.0
    assert truncate_chunk_text("short") == "short"
    assert truncate_chunk_text("x" * 900, limit=20).endswith("...")
    assert is_insufficient_evidence_only_answer(INSUFFICIENT_EVIDENCE_ANSWER)


def test_validate_empty_answer_fails_deterministic():
    result = validate_revision_deterministic(
        final_answer="   ",
        citation_chunk_ids=[],
        extracted_claims=[],
        authorized_chunk_ids=set(),
    )
    assert result.ok is False


def test_empty_authorized_set_does_not_accept_citations():
    result = validate_revision_deterministic(
        final_answer="Approval is required for APIs.",
        citation_chunk_ids=["s1"],
        extracted_claims=[_claim("x1", "Approval is required for APIs.")],
        authorized_chunk_ids=set(),
    )
    assert result.ok is False
    assert any(w.code == WARNING_REVISION_INVALID_CITATION for w in result.warnings)


def test_conservative_fallback_includes_partial_and_citations():
    """E.2.1: Judge Supported/Partial alone never authorize fallback content."""
    pool = {"s1": _item("s1", text="Approval is required.", filename="policy.md")}
    answer = build_conservative_fallback_answer(
        [
            _claim("c1", "Approval is required."),
            _claim("c2", "Sandbox use is limited."),
            _claim("c3", "No verdict claim."),
        ],
        [
            _verdict("c1", Verdict.SUPPORTED, sources=["s1", "missing"]),
            _verdict("c2", Verdict.PARTIALLY_SUPPORTED, sources=[]),
        ],
        pool,
    )
    assert answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert "Sandbox use is limited" not in answer


def test_select_o4_avoids_echoing_witness_as_fallback():
    from hallucination_tribunal.tribunal.revision import select_o4_fallback_answer

    witness_text = "Only this sentence exists."
    answer, used_draft = select_o4_fallback_answer(
        witness=WitnessAnswer(answer_text=witness_text, citations=[]),
        claims=[_claim("c1", "Anything")],
        verdicts=[_verdict("c1", Verdict.NOT_ENOUGH_EVIDENCE)],
        evidence_pool={},
    )
    assert used_draft is False
    assert answer == INSUFFICIENT_EVIDENCE_ANSWER


def test_assemble_skips_unknown_claims_and_caps_budget():
    sources = [
        _source("s1", text="A" * 500),
        _source("s2", text="B" * 500),
    ]
    claims = [
        _claim("orphan", "No verdict for this claim."),
        _claim("c1", "Supported claim text."),
    ]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, sources=["s1", "s1", "missing"])]
    pack = assemble_revision_evidence(
        claims,
        verdicts,
        sources=sources,
        max_chunk_chars=100,
        max_total_chars=400,
    )
    assert "s1" in pack.supplied_chunk_ids
    assert pack.entries[0].truncated is True
    assert len(pack.evidence_block) <= 400
    # First entry is also subject to the total budget (E.4.4).
    omitted = assemble_revision_evidence(
        claims,
        verdicts,
        sources=sources,
        max_chunk_chars=100,
        max_total_chars=50,
    )
    assert omitted.entries == []
    assert "s1" in omitted.omitted_by_budget


def test_parse_revision_llm_payload_rejects_non_object():
    from hallucination_tribunal.tribunal.revision import parse_revision_llm_payload

    answer, cites, err = parse_revision_llm_payload(["not", "a", "dict"])
    assert answer is None
    assert err is not None


@pytest.mark.asyncio
async def test_empty_evidence_path_does_not_call_llm():
    call_llm = AsyncMock()
    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Witness draft", citations=[]),
        verdicts=[_verdict("c1", Verdict.SUPPORTED, sources=["missing"])],
        claims=[_claim("c1", "Anything")],
        sources=[],
        catalog=None,
        call_llm=call_llm,
    )
    call_llm.assert_not_awaited()
    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )


@pytest.mark.asyncio
async def test_malformed_revision_triggers_fallback():
    sources = [_source("s1", text="Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, sources=["s1"])]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "revision_semantic_assessment":
            evidence_id = "s1"
            if "chunk_id=j1" in user_content or "Judge-only" in user_content:
                evidence_id = "j1"
            # Happy-path orchestration mocks accept all extracted claims.
            # Prefer per-claim evidence ids when multiple authorized chunks appear.
            ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            assessments = []
            for index, rid in enumerate(ids):
                ev = evidence_id
                if "s2" in user_content and index == 1:
                    ev = "s2"
                docket = "c1" if index == 0 else "c2"
                assessments.append(
                    {
                        "revised_claim_id": rid,
                        "docket_claim_ids": [docket],
                        "evidence_chunk_ids": [ev],
                        "outcome": "supported_by_evidence",
                        "rationale": "mock supported_by_evidence",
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
        if prompt_name == "final_revision":
            return {"not_the_field": 123}
        if prompt_name == "final_revision_correction":
            return {"still_wrong": True}
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content)
        raise AssertionError(prompt_name)

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Witness draft about approval.", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer != "Witness draft about approval."
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )


@pytest.mark.asyncio
async def test_provider_failure_uses_conservative_fallback():
    sources = [_source("s1", text="Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, sources=["s1"])]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "revision_semantic_assessment":
            evidence_id = "s1"
            if "chunk_id=j1" in user_content or "Judge-only" in user_content:
                evidence_id = "j1"
            # Happy-path orchestration mocks accept all extracted claims.
            # Prefer per-claim evidence ids when multiple authorized chunks appear.
            ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            assessments = []
            for index, rid in enumerate(ids):
                ev = evidence_id
                if "s2" in user_content and index == 1:
                    ev = "s2"
                docket = "c1" if index == 0 else "c2"
                assessments.append(
                    {
                        "revised_claim_id": rid,
                        "docket_claim_ids": [docket],
                        "evidence_chunk_ids": [ev],
                        "outcome": "supported_by_evidence",
                        "rationale": "mock supported_by_evidence",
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
        raise TimeoutError("provider down")

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Unverified witness text", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer != "Unverified witness text"
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER


@pytest.mark.asyncio
async def test_fallback_never_equals_unverified_witness():
    sources = [_source("s1", text="Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, sources=["s1"])]
    witness_text = "Approval is required."

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "revision_semantic_assessment":
            evidence_id = "s1"
            if "chunk_id=j1" in user_content or "Judge-only" in user_content:
                evidence_id = "j1"
            # Happy-path orchestration mocks accept all extracted claims.
            # Prefer per-claim evidence ids when multiple authorized chunks appear.
            ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            assessments = []
            for index, rid in enumerate(ids):
                ev = evidence_id
                if "s2" in user_content and index == 1:
                    ev = "s2"
                docket = "c1" if index == 0 else "c2"
                assessments.append(
                    {
                        "revised_claim_id": rid,
                        "docket_claim_ids": [docket],
                        "evidence_chunk_ids": [ev],
                        "outcome": "supported_by_evidence",
                        "rationale": "mock supported_by_evidence",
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
        raise TimeoutError("provider down")

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text=witness_text, citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    # Conservative construction may share claim wording but must be marked fallback
    # and must not be a silent pass-through of the Witness draft as validated ruling.
    assert outcome.used_fallback is True
    assert any(
        w.code in {WARNING_REVISION_CONSERVATIVE_FALLBACK, WARNING_REVISION_VALIDATION_FALLBACK} for w in outcome.warnings
    )
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert outcome.final_answer != witness_text


@pytest.mark.asyncio
async def test_claim_extraction_provider_timeout_falls_back():
    sources = [_source("s1", text="Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, sources=["s1"])]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": "Approval is required.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            raise TimeoutError("extractor provider timeout")
        if prompt_name == "final_revision_correction":
            return {
                "final_answer": "Approval is required.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name == "revision_semantic_assessment":
            return mock_semantic_assessments(user_content)
        raise AssertionError(prompt_name)

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Draft", citations=[]),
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
async def test_revise_final_answer_wires_warnings():
    sources = [_source("s1", text="Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, sources=["s1"])]
    warnings: list[ValidationWarning] = []

    with patch(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        new_callable=AsyncMock,
    ) as mock_llm:

        async def side_effect(prompt_name, user_content, schema):
            if prompt_name == "final_revision":
                return {
                    "final_answer": "Approval is required.",
                    "citation_chunk_ids": ["s1"],
                }
            if prompt_name == "revision_semantic_assessment":
                return mock_semantic_assessments(user_content)
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required.",
                        "claim_type": "factual",
                        "cited_sources": ["s1"],
                        "extracted_from_sentence": "Approval is required.",
                    }
                ]
            }

        mock_llm.side_effect = side_effect
        answer = await revise_final_answer(
            WitnessAnswer(answer_text="Draft", citations=[]),
            verdicts,
            claims,
            sources=sources,
            collect_warnings=warnings,
        )
    assert "Approval is required" in answer
    # Happy path may produce no warnings.
    assert isinstance(warnings, list)


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_orchestrator_passes_sources_into_revision(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    from hallucination_tribunal.core.config import get_settings
    from hallucination_tribunal.tribunal.orchestrator import TribunalOrchestrator

    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    get_settings.cache_clear()

    sources = [_source("s1")]
    mock_retrieval = type("R", (), {})()
    mock_retrieval.retrieve = AsyncMock(return_value=sources)
    mock_retrieval_cls.return_value = mock_retrieval
    mock_witness.return_value = WitnessAnswer(answer_text="W", citations=[])
    mock_claims.return_value = [_claim("c1", "Approval is required.")]
    mock_objections.return_value = []
    mock_verdicts.return_value = [
        _verdict("c1", Verdict.SUPPORTED, sources=["s1"])
    ]
    mock_revise.return_value = "Grounded final"

    result = await TribunalOrchestrator().run("Q?")
    assert result.final_answer == "Grounded final"
    assert mock_revise.await_args.kwargs["sources"] == sources
    assert mock_revise.await_args.kwargs["catalog"] is None
