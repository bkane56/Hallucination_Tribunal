"""Phase E.4.3 structured validation logging regressions."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import structlog

from hallucination_tribunal.constants.tribunal import (
    WARNING_CLAIM_EXTRACTION_INCOMPLETE,
    WARNING_DOCUMENT_SCOPE_VIOLATION,
)
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    ValidationWarning,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.claim_extraction import (
    extract_and_validate_witness_claims,
)
from hallucination_tribunal.tribunal.orchestrator import TribunalOrchestrator
from hallucination_tribunal.tribunal.revision import INSUFFICIENT_EVIDENCE_ANSWER
from hallucination_tribunal.tribunal.validation_logging import (
    WarningCollector,
    begin_execution_logging,
    controlled_warning_description,
    log_validation_warning,
    sanitize_identifier,
    set_log_stage,
)


def _source(document_id: str = "d1") -> RetrievedSource:
    return RetrievedSource(
        chunk_id="c1",
        document_id=document_id,
        filename="policy.md",
        text="SECRET_DOCUMENT_BODY Approval is required.",
        similarity_score=0.9,
    )


def _events(captured: list[dict], name: str) -> list[dict]:
    return [event for event in captured if event.get("event") == name]


async def _run_pipeline(
    monkeypatch,
    *,
    sources,
    witness_text: str,
    document_ids=None,
    extract_side_effect=None,
    claims=None,
    objections=None,
    verdicts=None,
    revise=INSUFFICIENT_EVIDENCE_ANSWER,
):
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    from hallucination_tribunal.core.config import get_settings

    get_settings.cache_clear()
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
            new_callable=AsyncMock,
        ) as mock_extract,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
        ) as mock_objections,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_verdicts",
            new_callable=AsyncMock,
        ) as mock_verdicts,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as mock_revise,
    ):
        mock_retrieval = MagicMock()
        mock_retrieval.retrieve = AsyncMock(return_value=sources)
        mock_retrieval_cls.return_value = mock_retrieval
        mock_witness.return_value = WitnessAnswer(
            answer_text=witness_text, citations=[]
        )
        if extract_side_effect is not None:
            mock_extract.side_effect = extract_side_effect
        else:
            mock_extract.return_value = claims or []
        mock_objections.return_value = objections or []
        mock_verdicts.return_value = verdicts or []
        mock_revise.return_value = revise
        with structlog.testing.capture_logs() as captured:
            result = await TribunalOrchestrator().run(
                "SECRET_USER_QUESTION",
                document_ids=document_ids,
            )
        return result, captured, mock_extract


def test_logging_helpers_cover_fallback_and_failure_isolation(monkeypatch):
    from hallucination_tribunal.constants.tribunal import (
        WARNING_PROSECUTOR_ZERO_OBJECTIONS,
        WARNING_REVISION_CONSERVATIVE_FALLBACK,
    )
    from hallucination_tribunal.tribunal import validation_logging as vlog

    begin_execution_logging("corr-helpers")
    assert vlog.current_correlation_id() == "corr-helpers"
    vlog.bind_tribunal_result_id("result-1")
    with structlog.testing.capture_logs() as captured:
        log_validation_warning(
            ValidationWarning(
                code=WARNING_REVISION_CONSERVATIVE_FALLBACK,
                message=(
                    "No claim-linked authorized evidence available for grounded revision"
                ),
            )
        )
        log_validation_warning(
            ValidationWarning(
                code=WARNING_REVISION_CONSERVATIVE_FALLBACK,
                message="Post-revision validation failed",
            )
        )
        log_validation_warning(
            ValidationWarning(
                code=WARNING_PROSECUTOR_ZERO_OBJECTIONS,
                message="zero",
            )
        )
        with vlog.correction_timer() as elapsed:
            pass
        assert elapsed[0] >= 0
    warnings = _events(captured, "validation_warning")
    assert any(
        event["validation_outcome"] == "expected_abstention"
        and event["log_level"] == "info"
        for event in warnings
    )
    assert any(
        event["validation_outcome"] == "fallback" and event["log_level"] == "warning"
        for event in warnings
    )
    assert any(
        event["warning_code"] == WARNING_PROSECUTOR_ZERO_OBJECTIONS
        and event["log_level"] == "info"
        for event in warnings
    )

    def boom():
        raise RuntimeError("log sink failed")

    with structlog.testing.capture_logs() as failed:
        vlog._safe_call(boom)
    assert _events(failed, "tribunal_logging_failed")

    monkeypatch.setattr(
        vlog.logger,
        "error",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("nested")),
    )
    vlog._safe_call(boom)


def test_sanitize_identifier_and_controlled_description():
    assert sanitize_identifier("claim-1") == "claim-1"
    assert sanitize_identifier("not a safe id with spaces") == "redacted"
    assert sanitize_identifier(None) is None
    description = controlled_warning_description(
        WARNING_DOCUMENT_SCOPE_VIOLATION, "SECRET_DOCUMENT_BODY"
    )
    assert "SECRET_DOCUMENT_BODY" not in description
    assert controlled_warning_description("UNKNOWN_CODE") == (
        "A validation warning was recorded."
    )


def test_warning_logged_once_with_structured_fields():
    begin_execution_logging("corr-123")
    set_log_stage("judge")
    warning = ValidationWarning(
        code=WARNING_DOCUMENT_SCOPE_VIOLATION,
        message="Dropped SECRET_DOCUMENT_BODY",
        claim_id="claim-1",
        chunk_id="chunk-1",
    )
    collector = WarningCollector()
    with structlog.testing.capture_logs() as captured:
        collector.append(warning)
        collector.extend([warning])
        log_validation_warning(warning)
    events = _events(captured, "validation_warning")
    assert len(events) == 1
    event = events[0]
    assert event["correlation_id"] == "corr-123"
    assert event["stage"] == "judge"
    assert event["warning_code"] == WARNING_DOCUMENT_SCOPE_VIOLATION
    assert event["claim_id"] == "claim-1"
    assert event["chunk_id"] == "chunk-1"
    assert event["validation_outcome"] == "rejected"
    assert "SECRET_DOCUMENT_BODY" not in str(event)
    assert event["log_level"] == "warning"


@pytest.mark.asyncio
async def test_scope_warning_fields_and_correlation_consistency(monkeypatch):
    result, captured, _ = await _run_pipeline(
        monkeypatch,
        sources=[_source("out-of-scope")],
        witness_text="Approval is required for external APIs.",
        document_ids=["d1"],
        claims=[
            Claim(
                claim_id="claim-scope",
                claim_text="Approval is required for external APIs.",
                extracted_from_sentence="Approval is required for external APIs.",
            )
        ],
        verdicts=[
            JudgeVerdict(
                claim_id="claim-scope",
                verdict=Verdict.SUPPORTED,
                confidence=0.9,
                explanation="ok",
            )
        ],
        revise="Approval is required for external APIs.",
    )
    warnings = _events(captured, "validation_warning")
    assert warnings
    assert warnings[0]["warning_code"] == WARNING_DOCUMENT_SCOPE_VIOLATION
    assert warnings[0]["chunk_id"] == "c1"
    assert warnings[0]["stage"] == "retrieval"
    correlation_ids = {
        event["correlation_id"]
        for event in captured
        if "correlation_id" in event and event["correlation_id"]
    }
    assert len(correlation_ids) == 1
    complete = _events(captured, "tribunal_complete")[0]
    assert complete["correlation_id"] == next(iter(correlation_ids))
    assert complete["tribunal_result_id"] == result.tribunal_result_id
    assert complete["validation_warning_count"] == len(result.validation_warnings)
    assert complete["logical_llm_calls"] == sum(
        item.logical_llm_calls or 0 for item in result.stage_telemetry
    )
    assert complete["provider_attempts"] == sum(
        item.provider_attempts or 0 for item in result.stage_telemetry
    )
    assert complete["provider_retries"] == sum(
        item.provider_retries or 0 for item in result.stage_telemetry
    )
    assert complete["correction_attempts"] == sum(
        item.correction_attempts or 0 for item in result.stage_telemetry
    )
    assert complete["independent_retrieval"] is False
    rendered = str(captured)
    assert "SECRET_USER_QUESTION" not in rendered
    assert "SECRET_DOCUMENT_BODY" not in rendered
    assert "Approval is required for external APIs." not in rendered


@pytest.mark.asyncio
async def test_genuine_abstention_is_logged_and_skips_stages(monkeypatch):
    result, captured, mock_extract = await _run_pipeline(
        monkeypatch,
        sources=[_source()],
        witness_text="The provided documents do not contain enough evidence.",
    )
    mock_extract.assert_not_called()
    abstentions = _events(captured, "expected_abstention")
    assert abstentions
    assert abstentions[0]["extraction_outcome"] == "genuine_abstention"
    assert abstentions[0]["log_level"] == "info"
    extracted = _events(captured, "claims_extracted")[0]
    assert extracted["stage_status"] == "skipped"
    assert extracted["logical_llm_calls"] == 0
    assert extracted["extraction_outcome"] == "genuine_abstention"
    prosecutor = _events(captured, "prosecutor_complete")[0]
    judge = _events(captured, "judge_complete")[0]
    assert prosecutor["stage_status"] == "skipped"
    assert judge["stage_status"] == "skipped"
    assert prosecutor["logical_llm_calls"] == 0
    assert judge["logical_llm_calls"] == 0
    complete = _events(captured, "tribunal_complete")[0]
    assert complete["extraction_outcome"] == "genuine_abstention"
    assert result.claims == []
    assert result.reliability_score == "Not Applicable"
    assert _events(captured, "revision_complete")
    assert _events(captured, "claim_extraction_failed") == []


@pytest.mark.asyncio
async def test_extraction_failure_is_distinguishable_from_abstention(monkeypatch):
    async def failed_extract(witness, sources, collect_warnings=None):
        from hallucination_tribunal.tribunal import orchestrator as orch

        orch.extract_claims.last_telemetry = {
            "logical_llm_calls": 2,
            "provider_retries": 0,
            "provider_attempts": 2,
            "correction_attempts": 1,
            "ok": False,
        }
        return []

    result, captured, _ = await _run_pipeline(
        monkeypatch,
        sources=[_source()],
        witness_text="Approval is required for external APIs.",
        extract_side_effect=failed_extract,
    )
    failures = _events(captured, "claim_extraction_failed")
    assert failures
    assert failures[0]["extraction_outcome"] == "extraction_failure"
    assert failures[0]["log_level"] == "warning"
    extracted = _events(captured, "claims_extracted")[0]
    assert extracted["extraction_outcome"] == "extraction_failure"
    complete = _events(captured, "tribunal_complete")[0]
    assert complete["extraction_outcome"] == "extraction_failure"
    assert _events(captured, "expected_abstention") == []
    assert result.claims == []


@pytest.mark.asyncio
async def test_successful_and_failed_extraction_corrections_are_logged():
    answer = "Gary Rossington and Allen Collins were the original guitarists."
    witness = WitnessAnswer(answer_text=answer, citations=[])
    calls = {"extract": 0, "faith": 0}

    async def success_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            calls["extract"] += 1
            if calls["extract"] == 1:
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
        calls["faith"] += 1
        if calls["faith"] == 1:
            return {
                "status": "incomplete",
                "omitted_assertions": ["Allen Collins was an original guitarist."],
                "unfaithful_claim_ids": [],
                "distorted_claim_ids": [],
                "rationale": "SECRET_MODEL_RATIONALE",
            }
        return {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "complete",
        }

    begin_execution_logging("corr-success")
    set_log_stage("claim_extraction")
    with structlog.testing.capture_logs() as captured:
        result = await extract_and_validate_witness_claims(
            witness, call_llm=success_llm
        )
    assert result.ok is True
    started = _events(captured, "correction_started")
    succeeded = _events(captured, "correction_succeeded")
    assert started and started[0]["correction_attempt"] == 1
    assert started[0]["correction_reason"] == "incomplete_extraction"
    assert started[0]["stage"] == "claim_extraction"
    assert succeeded and succeeded[0]["correction_outcome"] == "succeeded"
    assert succeeded[0]["unresolved_issue_count"] == 0
    assert "SECRET_MODEL_RATIONALE" not in str(captured)
    assert "Allen Collins" not in str(captured)

    async def fail_llm(prompt_name, user_content, schema):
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
                    }
                ]
            }
        return {
            "status": "unfaithful",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "SECRET_MODEL_RATIONALE",
        }

    begin_execution_logging("corr-fail")
    set_log_stage("claim_extraction")
    with structlog.testing.capture_logs() as failed_logs:
        failed = await extract_and_validate_witness_claims(
            WitnessAnswer(
                answer_text="Approval is required for external APIs.",
                citations=[],
            ),
            call_llm=fail_llm,
        )
    assert failed.ok is False
    failed_outcomes = _events(failed_logs, "correction_failed")
    assert failed_outcomes
    assert failed_outcomes[0]["correction_outcome"] == "failed"
    assert failed_outcomes[0]["unresolved_issue_count"] >= 1
    assert _events(failed_logs, "correction_succeeded") == []
    incomplete = [
        event
        for event in _events(failed_logs, "validation_warning")
        if event["warning_code"]
        in {WARNING_CLAIM_EXTRACTION_INCOMPLETE, "CLAIM_EXTRACTION_UNFAITHFUL"}
    ]
    assert incomplete
    assert incomplete[0]["correlation_id"] == "corr-fail"


@pytest.mark.asyncio
async def test_logging_does_not_alter_empty_pool_outcome(monkeypatch):
    result, captured, _ = await _run_pipeline(
        monkeypatch,
        sources=[],
        witness_text="unused",
        document_ids=[],
    )
    # Witness is mocked, so empty-pool path still depends on retrieval sources.
    assert result.claims == []
    assert _events(captured, "expected_abstention")
    assert _events(captured, "witness_complete")[0]["stage_status"] == "skipped"
    assert _events(captured, "witness_complete")[0]["logical_llm_calls"] == 0


@pytest.mark.asyncio
async def test_revision_correction_outcomes_are_logged():
    from hallucination_tribunal.tribunal.revision import run_grounded_revision

    claims = [
        Claim(
            claim_id="c1",
            claim_text="Approval is required.",
            extracted_from_sentence="Approval is required.",
        )
    ]
    verdicts = [
        JudgeVerdict(
            claim_id="c1",
            verdict=Verdict.SUPPORTED,
            confidence=0.9,
            explanation="ok",
            supporting_sources=["s1"],
            evidence_adequacy="adequate_examined",
        )
    ]
    sources = [
        RetrievedSource(
            chunk_id="s1",
            document_id="doc-a",
            filename="policy.md",
            text="Approval is required.",
            similarity_score=0.9,
        )
    ]

    async def failing_llm(prompt_name, user_content, schema):
        if prompt_name == "final_revision":
            return {
                "final_answer": "Approval is required.",
                "citation_chunk_ids": ["not-authorized"],
            }
        if prompt_name == "final_revision_correction":
            return {
                "final_answer": "Approval is required.",
                "citation_chunk_ids": ["still-not-authorized"],
            }
        if prompt_name == "revision_claim_extraction":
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
        if prompt_name == "revision_semantic_assessment":
            return {
                "extraction_coverage": {
                    "status": "complete",
                    "omitted_assertions": [],
                    "misclassified_claim_ids": [],
                    "rationale": "complete",
                },
                "assessments": [],
            }
        raise AssertionError(prompt_name)

    begin_execution_logging("corr-revision")
    set_log_stage("revision")
    with structlog.testing.capture_logs() as captured:
        outcome = await run_grounded_revision(
            witness=WitnessAnswer(answer_text="Approval is required.", citations=[]),
            verdicts=verdicts,
            claims=claims,
            sources=sources,
            question="SECRET_USER_QUESTION",
            call_llm=failing_llm,
        )
    assert outcome.used_fallback is True
    started = _events(captured, "correction_started")
    failed = _events(captured, "correction_failed")
    if started:
        assert started[0]["stage"] == "revision"
        assert started[0]["correction_attempt"] == 1
        assert failed
        assert failed[0]["correction_outcome"] == "failed"
    assert "SECRET_USER_QUESTION" not in str(captured)
    assert "Approval is required." not in str(captured)


@pytest.mark.asyncio
async def test_empty_extraction_correction_failure_is_logged():
    witness = WitnessAnswer(
        answer_text="Gary Rossington and Allen Collins were original guitarists.",
        citations=[],
    )

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {"claims": []}
        raise AssertionError(prompt_name)

    begin_execution_logging("corr-empty")
    set_log_stage("claim_extraction")
    with structlog.testing.capture_logs() as captured:
        result = await extract_and_validate_witness_claims(witness, call_llm=call_llm)
    assert result.ok is False
    assert _events(captured, "correction_started")
    failed = _events(captured, "correction_failed")
    assert failed
    assert failed[0]["correction_reason"] == "empty_extraction"
    assert failed[0]["correction_outcome"] == "failed"
