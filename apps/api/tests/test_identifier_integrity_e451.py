"""Phase E.4.5.1 identifier integrity and failure-state regressions."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import structlog

from hallucination_tribunal.constants.tribunal import (
    CLAIM_EXTRACTION_FAILURE_ANSWER,
    JUDGE_CITATION_FAILURE_ANSWER,
    JUDGE_CITATION_FAILURE_NOTICE,
    REVISION_VALIDATION_FAILURE_ANSWER,
    REVISION_VALIDATION_FAILURE_NOTICE,
    SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
    WARNING_CLAIM_EXTRACTION_UNFAITHFUL,
)
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.models.domain import (
    Claim,
    EvidenceItem,
    EvidenceOrigin,
    JudgeVerdict,
    RetrievedSource,
    ValidationWarning,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal import diagnostics as diag
from hallucination_tribunal.tribunal.agents import (
    CitationValidationState,
    JudgeExecutionResult,
    _submitted_citations_were_rejected,
    generate_verdicts,
)
from hallucination_tribunal.tribunal.claim_extraction import (
    apply_deterministic_claim_filters,
    claim_introduces_expansion,
    extract_and_validate_witness_claims,
    originating_span_in_answer,
)
from hallucination_tribunal.tribunal.orchestrator import TribunalOrchestrator
from hallucination_tribunal.tribunal.prompts import (
    format_context,
    format_judge_context,
    format_prosecutor_context,
    load_prompt,
)
from hallucination_tribunal.tribunal.orchestrator import _rewrite_failure_notices
from hallucination_tribunal.tribunal.revision import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    BoundedEvidenceEntry,
    _record_revision_semantic_diagnostic,
    apply_semantic_assessments,
    run_grounded_revision,
)
from hallucination_tribunal.tribunal.validation import validate_citation_ids
from hallucination_tribunal.tribunal.validation_logging import begin_execution_logging
from hallucination_tribunal.tribunal.verdict_semantics import ClaimSearchStatus

CORR = "cccccccc-cccc-cccc-cccc-cccccccccccc"


def _source(chunk_id: str = "chunk-auth-1", page: int | None = 5) -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id="doc-a",
        filename="policy.md",
        page_number=page,
        section_title="Rules",
        text="Approval is required for external APIs.",
        similarity_score=0.9,
    )


def test_evidence_serialization_uses_canonical_chunk_ids_only():
    sources = [_source("chunk-auth-1", 5), _source("chunk-auth-2", 12)]
    shared = format_context(sources)
    prosecutor = format_prosecutor_context(
        witness_sources=sources[:1],
        prosecutor_sources=sources[1:],
    )
    judge = format_judge_context(
        witness_sources=sources[:1],
        prosecutor_sources=sources[1:],
        judge_sources=sources,
    )
    for text in (shared, prosecutor, judge):
        assert "[Evidence " not in text
        assert "Chunk ID: chunk-auth-1" in text
        assert "policy.md" in text
        assert "page 5" in text
        assert "Approval is required for external APIs." in text
    assert "Chunk ID: chunk-auth-2" in shared
    assert "Witness-retrieved evidence" in prosecutor
    assert "Judge-retrieved evidence" in judge


def test_numeric_citations_remain_rejected_and_authorized_ids_accepted():
    authorized = {"chunk-auth-1", "5-authorized"}
    warnings: list[ValidationWarning] = []
    assert validate_citation_ids(
        ["5", "12"],
        authorized_chunk_ids=authorized,
        warnings=warnings,
    ) == []
    assert warnings
    accepted = validate_citation_ids(
        ["chunk-auth-1"],
        authorized_chunk_ids=authorized,
    )
    assert accepted == ["chunk-auth-1"]
    genuine = validate_citation_ids(
        ["5-authorized"],
        authorized_chunk_ids=authorized,
    )
    assert genuine == ["5-authorized"]


def _claim(cid: str, text: str) -> Claim:
    return Claim(claim_id=cid, claim_text=text, extracted_from_sentence=text)


def _entry() -> BoundedEvidenceEntry:
    return BoundedEvidenceEntry(
        chunk_id="s1",
        document_id="doc-a",
        filename="policy.md",
        page_number=1,
        section_title=None,
        associated_claim_ids=frozenset({"c1", "c2"}),
        supplied_text="Approval is required.",
        original_length=22,
        truncated=False,
    )


def _assessment(docket_ids, revised_id: str = "r1") -> dict:
    return {
        "extraction_coverage": {
            "status": "complete",
            "omitted_assertions": [],
            "misclassified_claim_ids": [],
            "rationale": "mock",
        },
        "assessments": [
            {
                "revised_claim_id": revised_id,
                "docket_claim_ids": docket_ids,
                "evidence_chunk_ids": ["s1"],
                "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                "rationale": "mock supported",
            }
        ],
    }


def _apply(docket_ids, factual=None, docket=None):
    return apply_semantic_assessments(
        raw_payload=_assessment(docket_ids),
        factual_claims=factual or [_claim("r1", "Approval is required.")],
        docket_claims=docket
        or [
            _claim("c1", "Approval is required."),
            _claim("c2", "Review is required."),
        ],
        authorized_chunk_ids={"s1"},
        claim_to_chunks={"c1": {"s1"}, "c2": {"s1"}},
        entry_by_id={"s1": _entry()},
        all_extracted_claim_ids={"r1"},
    )


def test_revision_association_contract_fail_closed_cases():
    empty = _apply([])
    assert empty.ok is False
    assert empty.validated_supported_assertions == []
    assert any("exactly one valid primary" in problem for problem in empty.problems)

    multiple = _apply(["c1", "c2"])
    assert multiple.ok is False
    assert multiple.validated_supported_assertions == []

    unknown = _apply(["missing-docket"])
    assert unknown.ok is False
    assert any("unknown docket_claim_id" in problem for problem in unknown.problems)

    combined = apply_semantic_assessments(
        raw_payload=_assessment(["c1", "c2"]),
        factual_claims=[
            _claim("r1", "Approval is required and review is required.")
        ],
        docket_claims=[
            _claim("c1", "Approval is required."),
            _claim("c2", "Review is required."),
        ],
        authorized_chunk_ids={"s1"},
        claim_to_chunks={"c1": {"s1"}, "c2": {"s1"}},
        entry_by_id={"s1": _entry()},
    )
    assert combined.ok is False
    assert combined.validated_supported_assertions == []

    duplicate = _apply(["c1", "c1"])
    assert duplicate.ok is False
    assert any("Duplicate docket_claim_id" in problem for problem in duplicate.problems)
    assert duplicate.validated_supported_assertions == []

    valid = _apply(["c1"])
    assert valid.ok is True
    assert valid.validated_supported_assertions[0].docket_claim_id == "c1"

    mixed = apply_semantic_assessments(
        raw_payload={
            "extraction_coverage": {
                "status": "complete",
                "omitted_assertions": [],
                "misclassified_claim_ids": [],
                "rationale": "mock",
            },
            "assessments": [
                {
                    "revised_claim_id": "r1",
                    "docket_claim_ids": ["c1"],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "ok",
                },
                {
                    "revised_claim_id": "r2",
                    "docket_claim_ids": [],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
                    "rationale": "empty",
                },
            ],
        },
        factual_claims=[
            _claim("r1", "Approval is required."),
            _claim("r2", "Review is required."),
        ],
        docket_claims=[
            _claim("c1", "Approval is required."),
            _claim("c2", "Review is required."),
        ],
        authorized_chunk_ids={"s1"},
        claim_to_chunks={"c1": {"s1"}, "c2": {"s1"}},
        entry_by_id={"s1": _entry()},
        all_extracted_claim_ids={"r1", "r2"},
    )
    assert mixed.ok is False
    assert mixed.validated_supported_assertions == []


def test_revision_extraction_prompt_requires_atomic_decomposition():
    prompt = load_prompt("revision_claim_extraction")["system"]
    assert "independently adjudicable" in prompt
    assert "atomic assertions" in prompt
    assert "Preserve every material assertion" in prompt
    extraction = load_prompt("claim_extraction")["system"]
    faithfulness = load_prompt("claim_extraction_faithfulness")["system"]
    revision_assessment = load_prompt("revision_semantic_assessment")["system"]
    assert "The group included Alice." in extraction
    assert "Alice is a member of the group." in extraction
    assert "The group included Alice." in faithfulness
    assert "present-tense" in faithfulness
    assert "The group included Alice." in prompt
    assert "Lexical fidelity" in prompt
    assert "Alice is a member of the group." in revision_assessment


@pytest.mark.asyncio
async def test_historical_to_present_tense_reaches_semantic_assessor():
    answer = "The group included Alice and Bob."
    reconstruction = "Alice is included in the group."
    assert originating_span_in_answer(answer, answer) is True
    assert claim_introduces_expansion(reconstruction, answer) is False
    kept = apply_deterministic_claim_filters(
        [
            Claim(
                claim_id="hist",
                claim_text=reconstruction,
                extracted_from_sentence=answer,
            )
        ],
        answer,
    )
    assert [claim.claim_text for claim in kept] == [reconstruction]

    seen = {"called": False}

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": reconstruction,
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        seen["called"] = True
        assert reconstruction in user_content
        match = re.search(r"'claim_id': '([^']+)'", user_content)
        claim_id = match.group(1) if match else "missing"
        return {
            "status": "unfaithful",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [claim_id],
            "distorted_claim_ids": [claim_id],
            "rationale": "historical assertion changed to present tense",
        }

    warnings: list[ValidationWarning] = []
    result = await extract_and_validate_witness_claims(
        WitnessAnswer(answer_text=answer, citations=[]),
        call_llm=call_llm,
        collect_warnings=warnings,
        max_correction_passes=0,
    )
    assert seen["called"] is True
    assert result.ok is False
    assert result.claims == []
    assert any(w.code == WARNING_CLAIM_EXTRACTION_UNFAITHFUL for w in warnings)


def _revision_sources():
    return [
        RetrievedSource(
            chunk_id="s1",
            document_id="doc-a",
            filename="policy.md",
            page_number=1,
            text="Approval is required for external APIs.",
            similarity_score=0.9,
        )
    ]


async def _failing_revision_llm(prompt_name, user_content, schema):
    if prompt_name in {"final_revision", "final_revision_correction"}:
        return {
            "final_answer": (
                "Approval is required for external APIs. "
                "Unicorns manage the encryption keys."
            ),
            "citation_chunk_ids": ["s1"],
        }
    if prompt_name == "revision_semantic_assessment":
        ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
        return {
            "extraction_coverage": {
                "status": "complete",
                "omitted_assertions": [],
                "misclassified_claim_ids": [],
                "rationale": "SECRET_REVISION_RATIONALE",
            },
            "assessments": [
                {
                    "revised_claim_id": rid,
                    "docket_claim_ids": ["c1"] if index == 0 else [],
                    "evidence_chunk_ids": ["s1"],
                    "outcome": (
                        "supported_by_evidence" if index == 0 else "newly_introduced_ungrounded"
                    ),
                    "rationale": "SECRET_REVISION_RATIONALE",
                }
                for index, rid in enumerate(ids)
            ],
        }
    claims = [
        {
            "claim_text": "Approval is required for external APIs.",
            "claim_type": "factual",
            "cited_sources": ["s1"],
            "extracted_from_sentence": "Approval is required for external APIs.",
        },
        {
            "claim_text": "Unicorns manage the encryption keys.",
            "claim_type": "factual",
            "cited_sources": [],
            "extracted_from_sentence": "Unicorns manage the encryption keys.",
        },
    ]
    return {"claims": claims}


def _revision_inputs():
    claims = [
        Claim(
            claim_id="c1",
            claim_text="Approval is required for external APIs.",
            extracted_from_sentence="Approval is required for external APIs.",
        )
    ]
    verdicts = [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.SUPPORTED,
            confidence=0.9,
            explanation="supported",
            supporting_sources=["s1"],
            evidence_adequacy="adequate_examined",
        )
    ]
    return claims, verdicts


def _semantic_records(directory: Path) -> list[dict]:
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(directory.glob("revision_semantic_*.json"))
    ]


@pytest.mark.asyncio
async def test_revision_semantic_diagnostics_share_execution_correlation(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    get_settings.cache_clear()
    begin_execution_logging(CORR)
    claims, verdicts = _revision_inputs()
    with structlog.testing.capture_logs() as captured:
        outcome = await run_grounded_revision(
            witness=WitnessAnswer(answer_text="Draft answer.", citations=[]),
            verdicts=verdicts,
            claims=claims,
            sources=_revision_sources(),
            call_llm=_failing_revision_llm,
            correlation_id=CORR,
        )
    assert outcome.used_fallback is True
    records = _semantic_records(tmp_path)
    assert records
    assert {record["correlation_id"] for record in records} == {CORR}
    attempts = {record["revision_attempt"] for record in records}
    assert "initial" in attempts
    assert "correction" in attempts
    sample = records[0]
    assert sample["revised_claim_ids"]
    assert sample["extracted_assertions"]
    assert sample["candidate_docket_associations"]
    assert sample["submitted_primary_associations"]
    assert sample["submitted_evidence_identifiers"]
    assert sample["semantic_outcomes"]
    assert "mechanical_problems" in sample
    logged = json.dumps(captured)
    assert "SECRET_REVISION_RATIONALE" not in logged
    assert "Unicorns manage the encryption keys." not in logged
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_revision_diagnostics_absent_when_disabled(monkeypatch, tmp_path):
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "false")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    get_settings.cache_clear()
    begin_execution_logging(CORR)
    claims, verdicts = _revision_inputs()
    await run_grounded_revision(
        witness=WitnessAnswer(answer_text="Draft answer.", citations=[]),
        verdicts=verdicts,
        claims=claims,
        sources=_revision_sources(),
        call_llm=_failing_revision_llm,
        correlation_id=CORR,
    )
    assert list(tmp_path.glob("revision_semantic_*.json")) == []
    get_settings.cache_clear()


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_revision_diagnostics_blocked_in_restricted_environments(
    monkeypatch, tmp_path, environment
):
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", environment)
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    get_settings.cache_clear()
    assert diag.diagnostics_enabled() is False
    assert (
        diag.record_revision_semantic_diagnostic(
            correlation_id=CORR,
            revision_attempt="initial",
            revised_answer="SECRET_ANSWER",
            extracted_assertions=[],
            revised_claim_ids=[],
            candidate_docket_associations=[],
            submitted_primary_associations=[],
            submitted_evidence_identifiers=[],
            semantic_outcomes=[],
            mechanical_ok=False,
            mechanical_problems=[],
            mechanical_warning_codes=[],
        )
        is None
    )
    assert list(tmp_path.glob("revision_semantic_*.json")) == []
    get_settings.cache_clear()


def test_revision_diagnostics_blocked_on_serverless(monkeypatch, tmp_path):
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    get_settings.cache_clear()
    assert diag.diagnostics_enabled() is False
    assert (
        diag.record_revision_semantic_diagnostic(
            correlation_id=CORR,
            revision_attempt="initial",
            revised_answer="SECRET_ANSWER",
            extracted_assertions=[],
            revised_claim_ids=[],
            candidate_docket_associations=[],
            submitted_primary_associations=[],
            submitted_evidence_identifiers=[],
            semantic_outcomes=[],
            mechanical_ok=False,
            mechanical_problems=[],
            mechanical_warning_codes=[],
        )
        is None
    )
    assert list(tmp_path.glob("revision_semantic_*.json")) == []
    get_settings.cache_clear()


def test_revision_diagnostics_distinguish_association_failures(monkeypatch, tmp_path):
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    get_settings.cache_clear()
    begin_execution_logging(CORR)
    cases = {
        "empty": _apply([]),
        "multiple": _apply(["c1", "c2"]),
        "duplicate": _apply(["c1", "c1"]),
        "unknown": _apply(["missing-docket"]),
    }
    submitted = {
        "empty": [],
        "multiple": ["c1", "c2"],
        "duplicate": ["c1", "c1"],
        "unknown": ["missing-docket"],
    }
    for name, result in cases.items():
        payload = _assessment(submitted[name])
        _record_revision_semantic_diagnostic(
            revised_answer="Approval is required.",
            factual_claims=[_claim("r1", "Approval is required.")],
            extracted_claims=[_claim("r1", "Approval is required.")],
            docket_claims=[
                _claim("c1", "Approval is required."),
                _claim("c2", "Review is required."),
            ],
            raw_payload=payload,
            result=result,
        )
    records = _semantic_records(tmp_path)
    assert len(records) == 4
    by_submitted = {
        tuple(record["submitted_primary_associations"][0]["docket_claim_ids"]): record
        for record in records
    }
    assert by_submitted[()]["submitted_primary_associations"][0]["docket_claim_ids"] == []
    assert any(
        "exactly one valid primary" in problem
        for problem in by_submitted[()]["mechanical_problems"]
    )
    assert by_submitted[("c1", "c2")]["submitted_primary_associations"][0][
        "docket_claim_ids"
    ] == ["c1", "c2"]
    assert any(
        "Duplicate docket_claim_id" in problem
        for problem in by_submitted[("c1", "c1")]["mechanical_problems"]
    )
    assert any(
        "unknown docket_claim_id" in problem
        for problem in by_submitted[("missing-docket",)]["mechanical_problems"]
    )
    assert all(record["correlation_id"] == CORR for record in records)
    assert all(record["revised_claim_ids"] == ["r1"] for record in records)
    get_settings.cache_clear()


def test_submitted_citation_rejection_branches():
    assert _submitted_citations_were_rejected(None, []) is False
    assert _submitted_citations_were_rejected("chunk-auth-1", []) is True
    assert _submitted_citations_were_rejected([""], []) is True
    assert _submitted_citations_were_rejected([5], []) is True
    assert _submitted_citations_were_rejected(["chunk-auth-1"], ["chunk-auth-1"]) is False
    assert _submitted_citations_were_rejected(["5"], []) is True


def test_failure_notice_is_added_when_fallback_warning_is_absent():
    warnings: list[ValidationWarning] = [
        ValidationWarning(code="UNKNOWN_CHUNK_ID", message="dropped citation")
    ]
    _rewrite_failure_notices(warnings, JUDGE_CITATION_FAILURE_NOTICE)
    assert warnings[0].message == "dropped citation"
    assert warnings[1].message == JUDGE_CITATION_FAILURE_NOTICE


@pytest.mark.asyncio
async def test_revision_diagnostic_write_failure_is_isolated(monkeypatch, tmp_path):
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("blocked", encoding="utf-8")
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(blocked))
    get_settings.cache_clear()
    begin_execution_logging(CORR)
    claims, verdicts = _revision_inputs()
    outcome = await run_grounded_revision(
        witness=WitnessAnswer(
            answer_text="Unverified witness draft.", citations=[]
        ),
        verdicts=verdicts,
        claims=claims,
        sources=_revision_sources(),
        call_llm=_failing_revision_llm,
        correlation_id=CORR,
    )
    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    get_settings.cache_clear()


async def _run_orchestrated(
    monkeypatch,
    *,
    witness_text: str,
    claims,
    verdicts,
    revised: str,
    telemetry: dict,
    citation_state: CitationValidationState | None = None,
    extraction_ok: bool = True,
):
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    get_settings.cache_clear()
    from hallucination_tribunal.tribunal import orchestrator as orch

    async def extract(*_args, **_kwargs):
        orch.extract_claims.last_telemetry = {
            "logical_llm_calls": 1,
            "provider_retries": 0,
            "provider_attempts": 1,
            "correction_attempts": 0,
            "ok": extraction_ok,
        }
        return claims

    async def verdicts_fn(*_args, **_kwargs):
        return JudgeExecutionResult(
            verdicts,
            citation_state
            or CitationValidationState(
                rejected_required_citations=False,
                retained_claim_linked_citations=True,
            ),
        )

    async def revise(*_args, **kwargs):
        orch.revise_final_answer.last_telemetry = telemetry
        collect = kwargs.get("collect_warnings")
        if collect is not None and telemetry.get("used_fallback"):
            collect.append(
                ValidationWarning(
                    code="REVISION_CONSERVATIVE_FALLBACK",
                    message="Applied conservative fallback",
                )
            )
        return revised

    with (
        patch(
            "hallucination_tribunal.tribunal.orchestrator.RetrievalService"
        ) as mock_retrieval_cls,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            new_callable=AsyncMock,
        ) as mock_witness,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.extract_claims",
            side_effect=extract,
        ),
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
        ) as mock_objections,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_verdicts",
            side_effect=verdicts_fn,
        ),
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            side_effect=revise,
        ),
    ):
        mock_retrieval = MagicMock()
        mock_retrieval.retrieve = AsyncMock(return_value=[_source()])
        mock_retrieval_cls.return_value = mock_retrieval
        mock_witness.return_value = WitnessAnswer(
            answer_text=witness_text, citations=[]
        )
        mock_objections.return_value = []
        return await TribunalOrchestrator().run("Is approval required?")


def _supported_claim():
    return [
        Claim(
            claim_id="c1",
            claim_text="Approval is required for external APIs.",
            extracted_from_sentence="Approval is required for external APIs.",
        )
    ]


def _supported_verdict(sources: list[str] | None = None):
    return [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.SUPPORTED,
            confidence=0.9,
            explanation="supported",
            supporting_sources=sources or ["chunk-auth-1"],
        )
    ]


@pytest.mark.asyncio
async def test_failure_state_presentation_paths(monkeypatch):
    abstention = await _run_orchestrated(
        monkeypatch,
        witness_text="The provided documents do not contain enough evidence.",
        claims=[],
        verdicts=[],
        revised=INSUFFICIENT_EVIDENCE_ANSWER,
        telemetry={"used_fallback": True, "correction_attempts": 0},
    )
    assert abstention.final_answer == INSUFFICIENT_EVIDENCE_ANSWER

    extraction = await _run_orchestrated(
        monkeypatch,
        witness_text="Approval is required for external APIs.",
        claims=[],
        verdicts=[],
        revised=INSUFFICIENT_EVIDENCE_ANSWER,
        telemetry={"used_fallback": True, "correction_attempts": 0},
        extraction_ok=False,
    )
    assert extraction.final_answer == CLAIM_EXTRACTION_FAILURE_ANSWER
    assert "Approval is required" not in extraction.final_answer

    citation = await _run_orchestrated(
        monkeypatch,
        witness_text="Unverified witness testimony about approval.",
        claims=_supported_claim(),
        verdicts=_supported_verdict([]),
        revised=INSUFFICIENT_EVIDENCE_ANSWER,
        telemetry={
            "used_fallback": True,
            "correction_attempts": 0,
            "authorized_chunk_ids": [],
        },
        citation_state=CitationValidationState(
            rejected_required_citations=True,
            retained_claim_linked_citations=False,
        ),
    )
    assert citation.final_answer == JUDGE_CITATION_FAILURE_ANSWER
    assert "Unverified witness" not in citation.final_answer
    assert any(
        warning.message == JUDGE_CITATION_FAILURE_NOTICE
        for warning in citation.validation_warnings
    )

    revision = await _run_orchestrated(
        monkeypatch,
        witness_text="Unverified witness testimony about approval.",
        claims=_supported_claim(),
        verdicts=_supported_verdict(),
        revised=INSUFFICIENT_EVIDENCE_ANSWER,
        telemetry={
            "used_fallback": True,
            "correction_attempts": 1,
            "authorized_chunk_ids": ["chunk-auth-1"],
        },
        citation_state=CitationValidationState(
            rejected_required_citations=False,
            retained_claim_linked_citations=True,
        ),
    )
    assert revision.final_answer == REVISION_VALIDATION_FAILURE_ANSWER
    assert "Unverified witness" not in revision.final_answer
    assert any(
        warning.message == REVISION_VALIDATION_FAILURE_NOTICE
        for warning in revision.validation_warnings
    )

    isolated = await _run_orchestrated(
        monkeypatch,
        witness_text="Unverified witness testimony about approval.",
        claims=_supported_claim(),
        verdicts=_supported_verdict(),
        revised="Approval is required for external APIs.",
        telemetry={
            "used_fallback": False,
            "correction_attempts": 0,
            "authorized_chunk_ids": ["chunk-auth-1"],
        },
        citation_state=CitationValidationState(
            rejected_required_citations=True,
            retained_claim_linked_citations=True,
        ),
    )
    assert isolated.final_answer == "Approval is required for external APIs."
    assert isolated.final_answer != JUDGE_CITATION_FAILURE_ANSWER


@pytest.mark.asyncio
async def test_numeric_judge_citations_are_dropped_without_remap():
    claim = _supported_claim()[0]
    witness = WitnessAnswer(
        answer_text="Approval is required for external APIs.", citations=[]
    )

    async def fake_llm(*_args, **_kwargs):
        return {
            "verdicts": [
                {
                    "claim_id": "c1",
                    "verdict": "Supported",
                    "confidence": 0.9,
                    "relevance": "on_topic",
                    "evidence_adequacy": "adequate_examined",
                    "explanation": "cited by position",
                    "supporting_sources": ["5", "12"],
                }
            ]
        }

    with patch(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        side_effect=fake_llm,
    ):
        result = await generate_verdicts(
            [claim],
            [],
            witness,
            [_source("chunk-auth-1")],
            allowed_chunk_ids={"chunk-auth-1"},
            claim_search_status={"c1": ClaimSearchStatus.ADEQUATE},
            collect_warnings=[],
        )
    assert result[0].supporting_sources == []
    assert result[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert result.citation_state.rejected_required_citations is True
    assert result.citation_state.retained_claim_linked_citations is False
    assert not hasattr(generate_verdicts, "last_citation_state")


def test_catalog_item_shape_remains_available():
    item = EvidenceItem(
        chunk_id="chunk-auth-1",
        document_id="doc-a",
        filename="policy.md",
        text="Approval is required.",
        origins=[EvidenceOrigin.WITNESS],
    )
    assert item.chunk_id == "chunk-auth-1"
