"""Phase E.4.4.1 diagnostic correlation and rejected-claim capture."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
import structlog

from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.models.domain import WitnessAnswer
from hallucination_tribunal.tribunal.claim_extraction import (
    extract_and_validate_witness_claims,
)
from hallucination_tribunal.tribunal.validation_logging import begin_execution_logging

SECRET_CLAIM = "Steve Gaines replaced Ed King in 1976."
SECRET_SPAN = "Steve Gaines replaced Ed King in 1976"
SECRET_RATIONALE = "SECRET_MODEL_RATIONALE_DIAGNOSTIC"
ANSWER = (
    "The guitarists for Lynyrd Skynyrd include:\n"
    "1. Gary Rossington\n"
    "2. Allen Collins\n"
    "3. Ed King (who was replaced by Steve Gaines in 1976)\n"
    "4. Steve Gaines"
)
CORR_A = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
CORR_B = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


def _enable_diagnostics(monkeypatch, directory: Path) -> None:
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(directory))
    monkeypatch.delenv("VERCEL", raising=False)
    get_settings.cache_clear()


def _disable_diagnostics(monkeypatch, directory: Path) -> None:
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "false")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(directory))
    get_settings.cache_clear()


def _records(directory: Path) -> list[dict]:
    records = []
    for path in sorted(directory.glob("rejected_claim_*.json")):
        records.append(json.loads(path.read_text(encoding="utf-8")))
    return records


async def _rejecting_llm(prompt_name, user_content, schema):
    if prompt_name == "claim_extraction":
        return {
            "claims": [
                {
                    "claim_text": SECRET_CLAIM,
                    "claim_type": "factual",
                    "cited_sources": [],
                    "extracted_from_sentence": SECRET_SPAN,
                }
            ]
        }
    return {
        "status": "unfaithful",
        "omitted_assertions": [],
        "unfaithful_claim_ids": [],
        "distorted_claim_ids": [],
        "rationale": SECRET_RATIONALE,
    }


@pytest.mark.asyncio
async def test_rejected_claim_diagnostics_use_execution_correlation(
    monkeypatch, tmp_path
):
    _enable_diagnostics(monkeypatch, tmp_path)
    begin_execution_logging(CORR_A)
    with structlog.testing.capture_logs() as captured:
        result = await extract_and_validate_witness_claims(
            WitnessAnswer(answer_text=ANSWER, citations=[]),
            call_llm=_rejecting_llm,
        )
    assert result.ok is False
    assert result.claims == []
    records = _records(tmp_path)
    assert records
    assert all(record["correlation_id"] == CORR_A for record in records)
    initial = [
        record
        for record in records
        if record["rejection_reason"] == "originating_span_invalid"
        and record["extraction_attempt"] == "initial"
    ]
    correction = [
        record
        for record in records
        if record["rejection_reason"] == "originating_span_invalid"
        and record["extraction_attempt"] == "correction"
    ]
    assert initial
    assert correction
    sample = initial[0]
    assert sample["stage"] == "claim_extraction"
    assert sample["claim_id"]
    assert sample["claim_text"] == SECRET_CLAIM
    assert sample["extracted_from_sentence"] == SECRET_SPAN
    logged = json.dumps(captured)
    assert SECRET_CLAIM not in logged
    assert SECRET_SPAN not in logged
    assert SECRET_RATIONALE not in logged
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_semantic_rejection_diagnostics_retain_status_and_rationale(
    monkeypatch, tmp_path
):
    _enable_diagnostics(monkeypatch, tmp_path)
    begin_execution_logging(CORR_A)
    answer = "Ed King was replaced by Steve Gaines in 1976."

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Steve Gaines was replaced by Ed King in 1976.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        return {
            "status": "unfaithful",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": SECRET_RATIONALE,
        }

    result = await extract_and_validate_witness_claims(
        WitnessAnswer(answer_text=answer, citations=[]),
        call_llm=call_llm,
        max_correction_passes=0,
    )
    assert result.ok is False
    records = [
        record
        for record in _records(tmp_path)
        if record["rejection_reason"] == "semantic_faithfulness_rejected"
    ]
    assert records
    assert records[0]["correlation_id"] == CORR_A
    assert records[0]["semantic_status"] == "unfaithful"
    assert records[0]["semantic_rationale"] == SECRET_RATIONALE
    assert records[0]["claim_text"] == "Steve Gaines was replaced by Ed King in 1976."
    assert records[0]["extraction_attempt"] == "initial"
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_expansion_rejection_is_captured_when_diagnostics_enabled(
    monkeypatch, tmp_path
):
    _enable_diagnostics(monkeypatch, tmp_path)
    begin_execution_logging(CORR_A)
    answer = "Ed King was replaced by Steve Gaines in 1976."

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": (
                            "Steve Gaines replaced Ed King as the drummer in 1976."
                        ),
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        raise AssertionError("expansion rejection must not reach assessment")

    result = await extract_and_validate_witness_claims(
        WitnessAnswer(answer_text=answer, citations=[]),
        call_llm=call_llm,
    )
    assert result.claims == []
    records = [
        record
        for record in _records(tmp_path)
        if record["rejection_reason"] == "lexical_expansion"
    ]
    assert records
    assert records[0]["correlation_id"] == CORR_A
    assert "drummer" in records[0]["claim_text"]
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_disabled_diagnostics_write_no_claim_content(monkeypatch, tmp_path):
    _disable_diagnostics(monkeypatch, tmp_path)
    begin_execution_logging(CORR_A)
    with structlog.testing.capture_logs() as captured:
        result = await extract_and_validate_witness_claims(
            WitnessAnswer(answer_text=ANSWER, citations=[]),
            call_llm=_rejecting_llm,
        )
    assert result.ok is False
    assert list(tmp_path.glob("rejected_claim_*.json")) == []
    logged = json.dumps(captured)
    assert SECRET_CLAIM not in logged
    assert SECRET_SPAN not in logged
    assert SECRET_RATIONALE not in logged
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_diagnostic_write_failure_does_not_change_extraction_outcome(
    monkeypatch, tmp_path
):
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("blocked", encoding="utf-8")
    _enable_diagnostics(monkeypatch, blocked)
    begin_execution_logging(CORR_A)
    result = await extract_and_validate_witness_claims(
        WitnessAnswer(answer_text=ANSWER, citations=[]),
        call_llm=_rejecting_llm,
    )
    assert result.ok is False
    assert result.claims == []
    assert result.correction_attempts == 1
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_concurrent_executions_keep_separate_correlation_ids(
    monkeypatch, tmp_path
):
    _enable_diagnostics(monkeypatch, tmp_path)

    async def run(correlation_id: str) -> None:
        begin_execution_logging(correlation_id)
        await extract_and_validate_witness_claims(
            WitnessAnswer(answer_text=ANSWER, citations=[]),
            call_llm=_rejecting_llm,
        )

    await asyncio.gather(run(CORR_A), run(CORR_B))
    records = _records(tmp_path)
    ids = {record["correlation_id"] for record in records}
    assert ids == {CORR_A, CORR_B}
    for record in records:
        assert record["correlation_id"] in {CORR_A, CORR_B}
        assert record["claim_text"] == SECRET_CLAIM
    assert any(record["correlation_id"] == CORR_A for record in records)
    assert any(record["correlation_id"] == CORR_B for record in records)
    get_settings.cache_clear()
