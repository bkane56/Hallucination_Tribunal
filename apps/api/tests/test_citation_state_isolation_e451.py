"""Citation validation state must remain local to each Judge execution."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hallucination_tribunal.constants.tribunal import (
    JUDGE_CITATION_FAILURE_ANSWER,
    REVISION_VALIDATION_FAILURE_ANSWER,
)
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.agents import (
    CitationValidationState,
    generate_verdicts,
)
from hallucination_tribunal.tribunal.orchestrator import (
    TribunalOrchestrator,
    _execution_citation_state,
)
from hallucination_tribunal.tribunal.revision import INSUFFICIENT_EVIDENCE_ANSWER

CITATION_QUESTION = "Did citation validation fail?"
SUCCESS_QUESTION = "Is approval required?"
REVISION_QUESTION = "Did revision validation fail?"
PROVIDER_QUESTION = "Did the Judge provider fail?"


def _source() -> RetrievedSource:
    return RetrievedSource(
        chunk_id="chunk-auth-1",
        document_id="doc-a",
        filename="policy.md",
        page_number=1,
        text="Approval is required for external APIs.",
        similarity_score=0.9,
    )


def _claim() -> Claim:
    return Claim(
        claim_id="c1",
        claim_text="Approval is required for external APIs.",
        extracted_from_sentence="Approval is required for external APIs.",
    )


def _witness_for(question: str) -> WitnessAnswer:
    answers = {
        CITATION_QUESTION: "Citation case witness testimony.",
        SUCCESS_QUESTION: "Successful adjudication witness testimony.",
        REVISION_QUESTION: "Revision failure witness testimony.",
        PROVIDER_QUESTION: "Provider failure witness testimony.",
    }
    return WitnessAnswer(answer_text=answers[question], citations=[])


def _judge_payload(witness_text: str) -> dict:
    if "Citation case" in witness_text:
        sources = ["5", "12"]
    elif "Revision failure" in witness_text:
        sources = ["chunk-auth-1"]
    else:
        sources = ["chunk-auth-1"]
    return {
        "verdicts": [
            {
                "claim_id": "c1",
                "verdict": "Supported",
                "confidence": 0.9,
                "relevance": "on_topic",
                "evidence_adequacy": "adequate_examined",
                "explanation": "adjudicated",
                "supporting_sources": sources,
            }
        ]
    }


async def _judge_llm(prompt_name, user_content, schema):
    if "Provider failure" in user_content:
        raise TimeoutError("judge provider unavailable")
    return _judge_payload(user_content)


def _revision_plan(question: str) -> tuple[str, dict]:
    if question == SUCCESS_QUESTION:
        return (
            "Approval is required for external APIs.",
            {
                "used_fallback": False,
                "correction_attempts": 0,
                "authorized_chunk_ids": ["chunk-auth-1"],
            },
        )
    if question == REVISION_QUESTION:
        return (
            INSUFFICIENT_EVIDENCE_ANSWER,
            {
                "used_fallback": True,
                "correction_attempts": 1,
                "authorized_chunk_ids": ["chunk-auth-1"],
            },
        )
    if question == PROVIDER_QUESTION:
        return (
            INSUFFICIENT_EVIDENCE_ANSWER,
            {
                "used_fallback": True,
                "correction_attempts": 1,
                "authorized_chunk_ids": ["chunk-auth-1"],
            },
        )
    return (
        INSUFFICIENT_EVIDENCE_ANSWER,
        {
            "used_fallback": True,
            "correction_attempts": 0,
            "authorized_chunk_ids": [],
        },
    )


class _ExecutionHarness:
    def __init__(self) -> None:
        self.revision_entered: dict[str, asyncio.Event] = {}
        self.revision_release: dict[str, asyncio.Event] = {}
        self.hold_revision_for: set[str] = set()

    def event_for(self, mapping: dict[str, asyncio.Event], question: str) -> asyncio.Event:
        if question not in mapping:
            mapping[question] = asyncio.Event()
        return mapping[question]


def _patched_pipeline(harness: _ExecutionHarness):
    from hallucination_tribunal.tribunal import orchestrator as orch

    async def extract(witness, *_args, **_kwargs):
        orch.extract_claims.last_telemetry = {
            "logical_llm_calls": 1,
            "provider_retries": 0,
            "provider_attempts": 1,
            "correction_attempts": 0,
            "ok": True,
        }
        if not witness.answer_text:
            return []
        return [_claim()]

    async def revise(*_args, **kwargs):
        current_question = kwargs.get("question")
        if current_question in harness.hold_revision_for:
            harness.event_for(harness.revision_entered, current_question).set()
            await harness.event_for(harness.revision_release, current_question).wait()
        answer, telemetry = _revision_plan(current_question)
        orch.revise_final_answer.last_telemetry = telemetry
        return answer

    async def witness_for_question(question, *_args, **_kwargs):
        return _witness_for(question)

    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=[_source()])
    return (
        patch(
            "hallucination_tribunal.tribunal.orchestrator.RetrievalService",
            return_value=mock_retrieval,
        ),
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            side_effect=witness_for_question,
        ),
        patch(
            "hallucination_tribunal.tribunal.orchestrator.extract_claims",
            side_effect=extract,
        ),
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
            return_value=[],
        ),
        patch(
            "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
            side_effect=_judge_llm,
        ),
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            side_effect=revise,
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("held_question", "held_answer", "other_question", "other_answer"),
    [
        (
            CITATION_QUESTION,
            JUDGE_CITATION_FAILURE_ANSWER,
            SUCCESS_QUESTION,
            "Approval is required for external APIs.",
        ),
        (
            REVISION_QUESTION,
            REVISION_VALIDATION_FAILURE_ANSWER,
            CITATION_QUESTION,
            JUDGE_CITATION_FAILURE_ANSWER,
        ),
    ],
)
async def test_overlapping_executions_keep_own_citation_state(
    monkeypatch,
    held_question,
    held_answer,
    other_question,
    other_answer,
):
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    get_settings.cache_clear()
    harness = _ExecutionHarness()
    harness.hold_revision_for.add(held_question)
    patches = _patched_pipeline(harness)
    for item in patches:
        item.start()
    try:
        held_task = asyncio.create_task(TribunalOrchestrator().run(held_question))
        await harness.event_for(harness.revision_entered, held_question).wait()
        other_result = await TribunalOrchestrator().run(other_question)
        harness.event_for(harness.revision_release, held_question).set()
        held_result = await held_task
    finally:
        for item in reversed(patches):
            item.stop()

    assert held_result.final_answer == held_answer
    assert other_result.final_answer == other_answer
    assert held_result.final_answer != other_result.final_answer
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_provider_failure_does_not_inherit_citation_state(monkeypatch):
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    get_settings.cache_clear()
    harness = _ExecutionHarness()
    patches = _patched_pipeline(harness)
    for item in patches:
        item.start()
    try:
        citation = await TribunalOrchestrator().run(CITATION_QUESTION)
        later = await TribunalOrchestrator().run(PROVIDER_QUESTION)
    finally:
        for item in reversed(patches):
            item.stop()
    assert citation.final_answer == JUDGE_CITATION_FAILURE_ANSWER
    assert later.final_answer == REVISION_VALIDATION_FAILURE_ANSWER
    assert later.final_answer != JUDGE_CITATION_FAILURE_ANSWER
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_early_return_does_not_inherit_citation_state():
    claim = _claim()
    witness = WitnessAnswer(answer_text="Citation case witness testimony.", citations=[])
    with patch(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        side_effect=_judge_llm,
    ):
        failed = await generate_verdicts(
            [claim],
            [],
            witness,
            [_source()],
            allowed_chunk_ids={"chunk-auth-1"},
        )
        empty = await generate_verdicts([], [], witness, [_source()])
    assert failed.citation_state.rejected_required_citations is True
    assert empty == []
    assert empty.citation_state == CitationValidationState()
    assert not hasattr(generate_verdicts, "last_citation_state")


@pytest.mark.asyncio
async def test_judge_result_contract_covers_citation_outcomes():
    claim = _claim()
    witness = WitnessAnswer(
        answer_text="Successful adjudication witness testimony.", citations=[]
    )

    async def mixed_llm(*_args, **_kwargs):
        return {
            "verdicts": [
                {
                    "claim_id": "c1",
                    "verdict": "Supported",
                    "confidence": 0.9,
                    "relevance": "on_topic",
                    "evidence_adequacy": "adequate_examined",
                    "explanation": "mixed",
                    "supporting_sources": ["chunk-auth-1", "5"],
                }
            ]
        }

    with patch(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        side_effect=_judge_llm,
    ):
        success = await generate_verdicts(
            [claim], [], witness, [_source()], allowed_chunk_ids={"chunk-auth-1"}
        )
        invalid = await generate_verdicts(
            [claim],
            [],
            WitnessAnswer(answer_text="Citation case witness testimony.", citations=[]),
            [_source()],
            allowed_chunk_ids={"chunk-auth-1"},
        )
    with patch(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        side_effect=mixed_llm,
    ):
        mixed = await generate_verdicts(
            [claim], [], witness, [_source()], allowed_chunk_ids={"chunk-auth-1"}
        )
    with patch(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        side_effect=TimeoutError("judge provider unavailable"),
    ):
        failed = await generate_verdicts(
            [claim], [], witness, [_source()], allowed_chunk_ids={"chunk-auth-1"}
        )

    assert success.citation_state.retained_claim_linked_citations is True
    assert success.citation_state.rejected_required_citations is False
    assert invalid.citation_state.rejected_required_citations is True
    assert mixed[0].supporting_sources == ["chunk-auth-1"]
    assert mixed.citation_state.retained_claim_linked_citations is True
    assert failed.citation_state == CitationValidationState()
    assert failed[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert isinstance(success[0], JudgeVerdict)
    assert _execution_citation_state([]).rejected_required_citations is False
    malformed = success
    malformed.citation_state = {"rejected_required_citations": True}  # type: ignore[assignment]
    assert _execution_citation_state(malformed) == CitationValidationState()
