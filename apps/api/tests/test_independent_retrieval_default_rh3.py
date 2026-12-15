"""RH3: independent retrieval is the V2.0 default and both configurations execute.

Each case drives the real orchestrator (retrieval service and model calls are
mocked) and checks the retrieval behavior, the effective configuration recorded
on the result, and the persisted payload.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.db import get_database
from hallucination_tribunal.models.domain import (
    Citation,
    Claim,
    JudgeVerdict,
    ProsecutorObjection,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.orchestrator import TribunalOrchestrator

FLAG = "TRIBUNAL_INDEPENDENT_RETRIEVAL"


def _configure(monkeypatch, value: str | None) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)
    get_settings.cache_clear()


async def _run_tribunal():
    source = RetrievedSource(
        chunk_id="c1",
        document_id="d1",
        filename="policy.md",
        text="Approval is required before using external APIs.",
        similarity_score=0.9,
    )
    with (
        patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService") as retrieval_cls,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            new_callable=AsyncMock,
        ) as witness,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.extract_claims",
            new_callable=AsyncMock,
        ) as claims,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
        ) as objections,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_verdicts",
            new_callable=AsyncMock,
        ) as verdicts,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as revise,
    ):
        retrieval = MagicMock()
        retrieval.retrieve = AsyncMock(return_value=[source])
        retrieval_cls.return_value = retrieval
        witness.return_value = WitnessAnswer(
            answer_text="Approval is required.",
            citations=[Citation(document_name="policy.md")],
        )
        claims.return_value = [Claim(claim_id="claim-1", claim_text="Approval is required.")]
        objections.return_value = [
            ProsecutorObjection(
                claim_id="claim-1", objection_type="none", explanation="Supported."
            )
        ]
        verdicts.return_value = [
            JudgeVerdict(
                claim_id="claim-1",
                verdict=Verdict.SUPPORTED,
                confidence=0.95,
                explanation="Supported.",
                supporting_sources=["c1"],
            )
        ]
        revise.return_value = "Approval is required."
        result = await TribunalOrchestrator().run("Is approval required?", top_k=4)
    return result, retrieval.retrieve.await_count


@pytest.mark.asyncio
async def test_unset_flag_runs_independent_retrieval_and_records_it(monkeypatch):
    _configure(monkeypatch, None)
    assert get_settings().tribunal_independent_retrieval is True
    result, retrieve_calls = await _run_tribunal()

    assert retrieve_calls > 1, "Prosecutor and Judge must retrieve independently of the Witness"
    assert result.effective_configuration.independent_retrieval is True
    stages = [trace.stage.value for trace in result.retrieval_traces]
    assert {"witness", "prosecutor", "judge"} <= set(stages)
    assert not any("shared_witness_retrieval" in trace.warnings for trace in result.retrieval_traces)
    assert result.evidence_catalog is not None

    stored = await get_database().get_tribunal_result(result.tribunal_result_id)
    assert stored is not None
    assert stored.effective_configuration.independent_retrieval is True


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["true", "TRUE", "1"])
async def test_explicit_true_matches_the_default_path(monkeypatch, value):
    _configure(monkeypatch, value)
    result, retrieve_calls = await _run_tribunal()
    assert retrieve_calls > 1
    assert result.effective_configuration.independent_retrieval is True


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["false", "FALSE", "0"])
async def test_explicit_false_keeps_the_shared_retrieval_path(monkeypatch, value):
    _configure(monkeypatch, value)
    result, retrieve_calls = await _run_tribunal()

    assert retrieve_calls == 1, "shared path retrieves once and reuses Witness evidence"
    assert result.effective_configuration.independent_retrieval is False
    assert result.evidence_catalog is None
    prosecutor = [t for t in result.retrieval_traces if t.stage.value == "prosecutor"]
    assert prosecutor and prosecutor[0].warnings == ["shared_witness_retrieval"]

    stored = await get_database().get_tribunal_result(result.tribunal_result_id)
    assert stored is not None
    assert stored.effective_configuration.independent_retrieval is False


@pytest.mark.asyncio
async def test_both_configurations_leave_scoring_inputs_unchanged(monkeypatch):
    """The flag changes evidence gathering only; the verdict policy and score match."""
    outcomes = {}
    for value in ("true", "false"):
        _configure(monkeypatch, value)
        result, _ = await _run_tribunal()
        outcomes[value] = (
            result.overall_verdict,
            result.reliability_score,
            result.reliability_scoring_version,
            result.overall_verdict_policy_version,
            result.verdict_distribution,
        )
    assert outcomes["true"] == outcomes["false"]
