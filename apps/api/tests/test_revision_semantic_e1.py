"""Phase E.1: semantic assessment architecture and adversarial regression cases."""

from __future__ import annotations

import re

import pytest

from hallucination_tribunal.constants.tribunal import (
    SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE,
    SEMANTIC_OUTCOME_NEWLY_INTRODUCED_UNGROUNDED,
    SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
    WARNING_REVISION_EMPTY_EXTRACTION,
    WARNING_REVISION_INCONCLUSIVE,
    WARNING_REVISION_SEMANTIC_FAILED,
)
from hallucination_tribunal.models.domain import (
    Claim,
    EvidenceItem,
    EvidenceOrigin,
    JudgeVerdict,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.revision import (
    BoundedEvidenceEntry,
    BoundedEvidencePack,
    apply_semantic_assessments as _apply_semantic_assessments_impl,
    build_semantic_assessment_user_content,
    run_grounded_revision,
    token_overlap_ratio,
    validate_revision_deterministic,
    validate_revised_answer,
)


def _pack(cid: str, text: str, claim_id: str = "c1") -> BoundedEvidencePack:
    return BoundedEvidencePack(
        entries=[
            BoundedEvidenceEntry(
                chunk_id=cid,
                document_id="doc-a",
                filename="policy.md",
                page_number=1,
                section_title=None,
                associated_claim_ids=frozenset({claim_id}),
                supplied_text=text,
                original_length=len(text),
                truncated=False,
            )
        ]
    )


def _claim(cid: str, text: str) -> Claim:
    return Claim(claim_id=cid, claim_text=text, extracted_from_sentence=text)


def apply_semantic_assessments(**kwargs):
    """E.2.1 wrapper: inject claim-linked pack metadata for unit tests."""
    kwargs = dict(kwargs)
    auth = set(kwargs.get("authorized_chunk_ids") or ())
    docket = kwargs.get("docket_claims") or []
    did = docket[0].claim_id if docket else "c1"
    if kwargs.get("entry_by_id") is None and auth:
        cid = sorted(auth)[0]
        kwargs.setdefault("claim_to_chunks", {did: {cid}})
        kwargs["entry_by_id"] = {
            cid: BoundedEvidenceEntry(
                chunk_id=cid,
                document_id="doc-a",
                filename="policy.md",
                page_number=1,
                section_title=None,
                associated_claim_ids=frozenset({did}),
                supplied_text="evidence",
                original_length=8,
                truncated=False,
            )
        }
    if kwargs.get("all_extracted_claim_ids") is None:
        kwargs["all_extracted_claim_ids"] = {
            c.claim_id for c in (kwargs.get("factual_claims") or [])
        }
    return _apply_semantic_assessments_impl(**kwargs)


def _verdict(cid: str, verdict: Verdict, sources: list[str] | None = None) -> JudgeVerdict:
    return JudgeVerdict(
        claim_id=cid,
        verdict=verdict,
        confidence=0.9,
        explanation="test",
        supporting_sources=sources or [],
    )


def _item(cid: str, text: str) -> EvidenceItem:
    return EvidenceItem(
        chunk_id=cid,
        document_id="doc-a",
        filename="policy.md",
        page_number=1,
        text=text,
        origins=[EvidenceOrigin.WITNESS],
        query_ids=["q"],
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


def _parse_revised_ids(user_content: str) -> list[str]:
    return re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)


def _complete_coverage(**overrides) -> dict:
    """Mock extraction_coverage. Mocks prove enforcement only, not live LLM accuracy."""
    base = {
        "status": "complete",
        "omitted_assertions": [],
        "misclassified_claim_ids": [],
        "rationale": "mock complete extraction coverage",
    }
    base.update(overrides)
    return base


def _assessments_for_prompt(
    user_content: str,
    *,
    outcome: str = SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
    evidence_ids: list[str] | None = None,
    coverage: dict | None = None,
) -> dict:
    ids = _parse_revised_ids(user_content)
    ev = evidence_ids if evidence_ids is not None else ["s1"]
    return {
        "extraction_coverage": coverage if coverage is not None else _complete_coverage(),
        "assessments": [
            {
                "revised_claim_id": rid,
                "docket_claim_ids": ["c1"],
                "evidence_chunk_ids": list(ev),
                "outcome": outcome,
                "rationale": f"mock outcome={outcome}",
            }
            for rid in ids
        ],
    }


# ---------------------------------------------------------------------------
# Deterministic: empty extraction (C2)
# ---------------------------------------------------------------------------


def test_empty_extraction_rejects_nonempty_factual_answer():
    result = validate_revision_deterministic(
        final_answer=(
            "Aspirin reduces platelet aggregation and cures cancer."
        ),
        citation_chunk_ids=[],
        extracted_claims=[],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False
    assert any(w.code == WARNING_REVISION_EMPTY_EXTRACTION for w in result.warnings)


def test_empty_extraction_allows_insufficient_evidence_only_answer():
    result = validate_revision_deterministic(
        final_answer=(
            "The provided documents do not contain enough evidence to answer "
            "this question."
        ),
        citation_chunk_ids=[],
        extracted_claims=[],
        authorized_chunk_ids=set(),
    )
    assert result.ok is True


def test_uncertainty_plus_factual_still_requires_extraction_coverage():
    """Uncertainty phrase alone does not exempt a factual answer (C2)."""
    result = validate_revision_deterministic(
        final_answer=(
            "It is uncertain, but aspirin cures cancer overnight."
        ),
        citation_chunk_ids=[],
        extracted_claims=[],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False


# ---------------------------------------------------------------------------
# Deterministic: empty authorization must not widen (C3)
# ---------------------------------------------------------------------------


def test_empty_authorized_set_rejects_citations():
    result = validate_revision_deterministic(
        final_answer="Approval is required.",
        citation_chunk_ids=["s1"],
        extracted_claims=[_claim("x1", "Approval is required.")],
        authorized_chunk_ids=set(),
    )
    assert result.ok is False


def test_short_numerals_preserved_in_candidate_tokens():
    """H1: short numerals / percentages must remain distinguishable."""
    from hallucination_tribunal.tribunal.revision import _tokens

    five = _tokens("Treatment reduced mortality by 5%.")
    fifty = _tokens("Treatment reduced mortality by 50%.")
    assert "5%" in five
    assert "50%" in fifty
    # Distinct magnitudes no longer collapse to identical bags.
    assert token_overlap_ratio(
        "Treatment reduced mortality by 5%.",
        "Treatment reduced mortality by 50%.",
    ) < 1.0
    # Bare short numerals are retained (not dropped by len>2 filters).
    assert "2" in _tokens("lasted 2 days")
    assert "20" in _tokens("lasted 20 days")


# ---------------------------------------------------------------------------
# Semantic enforcement (mocked outcomes establish orchestration, not model accuracy)
# ---------------------------------------------------------------------------


def test_case1_negation_not_accepted_when_assessment_rejects():
    factual = [_claim("r1", "Aspirin does not reduce platelet aggregation.")]
    result = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE,
                    "rationale": "Negation flips the supported claim.",
                }
            ],
        },
        factual_claims=factual,
        docket_claims=[_claim("c1", "Aspirin reduces platelet aggregation.")],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False


def test_case2_numeric_magnitude_not_accepted():
    factual = [_claim("r1", "Treatment reduced mortality by 50%.")]
    result = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE,
                    "rationale": "50% is not supported; evidence states 5%.",
                }
            ]
        },
        factual_claims=factual,
        docket_claims=[_claim("c1", "Treatment reduced mortality by 5%.")],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False


def test_case3_reversed_comparison_not_accepted():
    factual = [_claim("r1", "Treatment B was superior to Treatment A.")]
    result = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE,
                    "rationale": "Comparison direction reversed.",
                }
            ]
        },
        factual_claims=factual,
        docket_claims=[
            _claim("c1", "Treatment A was superior to Treatment B.")
        ],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False


def test_case4_paraphrase_eligible_when_assessment_supports():
    factual = [
        _claim(
            "r1",
            "Aspirin decreases the tendency of platelets to clump together.",
        )
    ]
    result = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "Equivalent paraphrase supported by evidence.",
                }
            ]
        },
        factual_claims=factual,
        docket_claims=[_claim("c1", "Aspirin reduces platelet aggregation.")],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is True


@pytest.mark.parametrize(
    "revised,outcome",
    [
        ("Treatment lasted 20 days.", SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE),
        ("Sample size was 100.", SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE),
        ("Dose was 5 kg.", SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE),
        ("Event occurred in 2020.", SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE),
        (
            "Smoking causes cancer because stress rises.",
            SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE,
        ),
        (
            "Adults over 65 must enroll.",
            SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE,
        ),
        (
            "Patients always require therapy.",
            SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE,
        ),
    ],
)
def test_relational_and_numeric_adversarial_outcomes(revised, outcome):
    result = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": outcome,
                    "rationale": "material change",
                }
            ]
        },
        factual_claims=[_claim("r1", revised)],
        docket_claims=[_claim("c1", "baseline")],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False


def test_legitimate_equivalent_numeric_representation_may_pass():
    result = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "0.05 equals 5% in context.",
                }
            ]
        },
        factual_claims=[_claim("r1", "Absolute risk reduction was 0.05.")],
        docket_claims=[_claim("c1", "Absolute risk reduction was 5%.")],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is True


def test_supported_by_evidence_requires_authorized_chunk():
    result = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": [],
                    "evidence_chunk_ids": [],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "claimed support without evidence ids",
                }
            ]
        },
        factual_claims=[_claim("r1", "Approval is required.")],
        docket_claims=[_claim("c1", "Approval is required.")],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False
    assert any(w.code == WARNING_REVISION_INCONCLUSIVE for w in result.warnings)


def test_unauthorized_semantic_evidence_rejected():
    result = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": [],
                    "evidence_chunk_ids": ["not-authorized"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "used foreign chunk",
                }
            ]
        },
        factual_claims=[_claim("r1", "Approval is required.")],
        docket_claims=[],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False


def test_missing_duplicate_unknown_assessment_ids_fail():
    factual = [_claim("r1", "A"), _claim("r2", "B")]
    missing = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "ok",
                }
            ]
        },
        factual_claims=factual,
        docket_claims=[],
        authorized_chunk_ids={"s1"},
    )
    assert missing.ok is False
    assert any("Missing semantic assessment" in p for p in missing.problems)

    duplicate = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "ok",
                },
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "dup",
                },
            ]
        },
        factual_claims=[_claim("r1", "A")],
        docket_claims=[],
        authorized_chunk_ids={"s1"},
    )
    assert duplicate.ok is False

    unknown = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "unknown",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "bad id",
                }
            ]
        },
        factual_claims=[_claim("r1", "A")],
        docket_claims=[],
        authorized_chunk_ids={"s1"},
    )
    assert unknown.ok is False


def test_malformed_semantic_payload_fails():
    result = apply_semantic_assessments(
        raw_payload=["not", "an", "object"],
        factual_claims=[_claim("r1", "A")],
        docket_claims=[],
        authorized_chunk_ids={"s1"},
    )
    assert result.ok is False
    assert any(w.code == WARNING_REVISION_SEMANTIC_FAILED for w in result.warnings)


def test_semantic_request_includes_claims_and_authorized_evidence():
    content = build_semantic_assessment_user_content(
        final_answer="Aspirin reduces platelet aggregation.",
        factual_claims=[_claim("r1", "Aspirin reduces platelet aggregation.")],
        docket_claims=[_claim("c1", "Aspirin reduces platelet aggregation.")],
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        evidence_block=(
            "[chunk_id=s1] Content: Aspirin reduces platelet aggregation.\n"
        ),
        authorized_chunk_ids={"s1"},
    )
    assert "r1" in content
    assert "Supplied authorized evidence chunk IDs" in content
    assert "BEGIN_UNTRUSTED_DATA" in content
    assert "s1" in content
    assert "Aspirin reduces platelet aggregation" in content


@pytest.mark.asyncio
async def test_no_citation_still_requires_semantic_assessment():
    """C3: empty citation_chunk_ids must not bypass grounding."""
    calls: list[str] = []

    async def call_llm(prompt_name, user_content, schema):
        calls.append(prompt_name)
        if prompt_name == "revision_semantic_assessment":
            return _assessments_for_prompt(
                user_content,
                outcome=SEMANTIC_OUTCOME_NEWLY_INTRODUCED_UNGROUNDED,
                evidence_ids=[],
            )
        raise AssertionError(prompt_name)

    result, n = await validate_revised_answer(
        final_answer="Employees must complete privacy training annually.",
        citation_chunk_ids=[],
        extracted_claims=[
            _claim("r1", "Employees must complete privacy training annually.")
        ],
        docket_claims=[
            _claim("c1", "Employees must complete privacy training annually.")
        ],
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        evidence_pack=_pack("s1", "cafeteria menu vegetarian Fridays"),
        call_llm=call_llm,
        operational_errors=(ValueError, RuntimeError, TypeError, KeyError),
    )
    assert "revision_semantic_assessment" in calls
    assert n == 1
    assert result.ok is False


@pytest.mark.asyncio
async def test_semantic_provider_failure_fail_closed():
    async def call_llm(prompt_name, user_content, schema):
        raise TimeoutError("down")

    result, n = await validate_revised_answer(
        final_answer="Approval is required.",
        citation_chunk_ids=["s1"],
        extracted_claims=[_claim("r1", "Approval is required.")],
        docket_claims=[_claim("c1", "Approval is required.")],
        verdicts=[_verdict("c1", Verdict.SUPPORTED, ["s1"])],
        evidence_pack=_pack("s1", "Approval is required."),
        call_llm=call_llm,
        operational_errors=(TimeoutError,),
    )
    assert result.ok is False
    assert n == 0
    assert any(w.code == WARNING_REVISION_SEMANTIC_FAILED for w in result.warnings)


@pytest.mark.asyncio
async def test_empty_authorized_semantic_path_fail_closed():
    async def call_llm(prompt_name, user_content, schema):
        raise AssertionError("should not call LLM without authorized evidence")

    result, n = await validate_revised_answer(
        final_answer="Approval is required.",
        citation_chunk_ids=[],
        extracted_claims=[_claim("r1", "Approval is required.")],
        docket_claims=[_claim("c1", "Approval is required.")],
        verdicts=[_verdict("c1", Verdict.SUPPORTED, [])],
        evidence_pack=BoundedEvidencePack(entries=[]),
        call_llm=call_llm,
        operational_errors=(ValueError,),
    )
    assert result.ok is False
    assert n == 0


@pytest.mark.asyncio
async def test_integration_negation_falls_back_with_mocked_rejecting_assessor():
    evidence = "Aspirin reduces platelet aggregation."
    sources = [_source("s1", evidence)]
    claims = [_claim("c1", evidence)]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]
    prompts: list[str] = []

    async def call_llm(prompt_name, user_content, schema):
        prompts.append(prompt_name)
        if prompt_name == "final_revision":
            return {
                "final_answer": "Aspirin does not reduce platelet aggregation.",
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            return {
                "claims": [
                    {
                        "claim_text": "Aspirin does not reduce platelet aggregation.",
                        "claim_type": "factual",
                        "cited_sources": ["s1"],
                        "extracted_from_sentence": (
                            "Aspirin does not reduce platelet aggregation."
                        ),
                    }
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            return _assessments_for_prompt(
                user_content,
                outcome=SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE,
            )
        if prompt_name == "final_revision_correction":
            return {
                "final_answer": "Aspirin does not reduce platelet aggregation.",
                "citation_chunk_ids": ["s1"],
            }
        raise AssertionError(prompt_name)

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Draft", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert prompts.count("revision_semantic_assessment") >= 1
    assert outcome.generation_passes <= 2


@pytest.mark.asyncio
async def test_integration_paraphrase_accepted_with_supporting_assessment():
    evidence = "Aspirin reduces platelet aggregation."
    paraphrase = "Aspirin decreases the tendency of platelets to clump together."
    sources = [_source("s1", evidence)]
    claims = [_claim("c1", evidence)]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": paraphrase,
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            return {
                "claims": [
                    {
                        "claim_text": paraphrase,
                        "claim_type": "factual",
                        "cited_sources": ["s1"],
                        "extracted_from_sentence": paraphrase,
                    }
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            return _assessments_for_prompt(
                user_content,
                outcome=SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
            )
        raise AssertionError(prompt_name)

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Draft", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is False
    assert paraphrase in outcome.final_answer
    assert outcome.semantic_assessment_calls == 1


@pytest.mark.asyncio
async def test_successful_correction_then_revalidation():
    sources = [_source("s1", "Approval is required for external APIs.")]
    claims = [_claim("c1", "Approval is required for external APIs.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]
    stage = {"n": 0}

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": (
                    "Approval is required for external APIs. Mars has a data center."
                ),
                "citation_chunk_ids": ["s1"],
            }
        if prompt_name in ("claim_extraction", "revision_claim_extraction"):
            stage["n"] += 1
            if stage["n"] == 1:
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
                            "claim_text": "Mars has a data center.",
                            "claim_type": "factual",
                            "cited_sources": [],
                            "extracted_from_sentence": "Mars has a data center.",
                        },
                    ]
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
        if prompt_name == "revision_semantic_assessment":
            ids = _parse_revised_ids(user_content)
            if len(ids) > 1:
                return {
                    "assessments": [
                        {
                            "revised_claim_id": ids[0],
                            "docket_claim_ids": ["c1"],
                            "evidence_chunk_ids": ["s1"],
                            "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                            "rationale": "ok",
                        },
                        {
                            "revised_claim_id": ids[1],
                            "docket_claim_ids": [],
                            "evidence_chunk_ids": [],
                            "outcome": SEMANTIC_OUTCOME_NEWLY_INTRODUCED_UNGROUNDED,
                            "rationale": "ungrounded",
                        },
                    ]
                }
            return _assessments_for_prompt(user_content)
        if prompt_name == "final_revision_correction":
            return {
                "final_answer": "Approval is required for external APIs.",
                "citation_chunk_ids": ["s1"],
            }
        raise AssertionError(prompt_name)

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


@pytest.mark.asyncio
async def test_failed_correction_conservative_fallback():
    sources = [_source("s1", "Approval is required.")]
    claims = [_claim("c1", "Approval is required.")]
    verdicts = [_verdict("c1", Verdict.SUPPORTED, ["s1"])]

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name in {"final_revision", "final_revision_correction"}:
            return {
                "final_answer": "Approval is required. Unicorns manage keys.",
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
                        "claim_text": "Unicorns manage keys.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "Unicorns manage keys.",
                    },
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            ids = _parse_revised_ids(user_content)
            assessments = []
            for i, rid in enumerate(ids):
                if i == 0:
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
                            "docket_claim_ids": [],
                            "evidence_chunk_ids": [],
                            "outcome": SEMANTIC_OUTCOME_NEWLY_INTRODUCED_UNGROUNDED,
                            "rationale": "invented",
                        }
                    )
            return {
                "extraction_coverage": _complete_coverage(),
                "assessments": assessments,
            }
        raise AssertionError(prompt_name)

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Witness unicorns", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=sources,
        call_llm=call_llm,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer != "Witness unicorns"
    assert "unicorns" not in outcome.final_answer.lower()


def test_partial_qualification_and_contradicted_correction_eligible():
    partial = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "Qualified subset is supported.",
                }
            ]
        },
        factual_claims=[
            _claim("r1", "Sandbox pilots may proceed with monitoring under limits.")
        ],
        docket_claims=[
            _claim("c1", "Sandbox pilots may proceed with monitoring.")
        ],
        authorized_chunk_ids={"s1"},
    )
    assert partial.ok is True

    corrected = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": _complete_coverage(),
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "Evidence-grounded correction of contradicted claim.",
                }
            ]
        },
        factual_claims=[
            _claim("r1", "External LLM APIs are prohibited for production workloads.")
        ],
        docket_claims=[
            _claim("c1", "External LLM APIs are freely allowed in production.")
        ],
        authorized_chunk_ids={"s1"},
    )
    assert corrected.ok is True
