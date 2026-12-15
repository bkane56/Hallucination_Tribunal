"""Locks the shared-retrieval tribunal path (TRIBUNAL_INDEPENDENT_RETRIEVAL=false).

Independent retrieval is the V2.0 default. The shared path stays a supported
configuration, so its behavior is pinned here with the flag set explicitly.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hallucination_tribunal.core.config import Settings, get_settings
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


def test_independent_retrieval_flag_defaults_true(monkeypatch):
    monkeypatch.delenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", raising=False)
    settings = Settings(_env_file=None, openai_api_key="test-key")
    assert settings.tribunal_independent_retrieval is True


def test_independent_retrieval_flag_false_is_supported(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    get_settings.cache_clear()
    assert get_settings().tribunal_independent_retrieval is False
    get_settings.cache_clear()


def test_independent_retrieval_flag_reads_env(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "true")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.tribunal_independent_retrieval is True
    get_settings.cache_clear()


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.orchestrator.revise_final_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_verdicts", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_objections", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.extract_claims", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.generate_witness_answer", new_callable=AsyncMock)
@patch("hallucination_tribunal.tribunal.orchestrator.RetrievalService")
async def test_v1_orchestrator_retrieves_once_and_shares_sources(
    mock_retrieval_cls,
    mock_witness,
    mock_claims,
    mock_objections,
    mock_verdicts,
    mock_revise,
    monkeypatch,
):
    """Phase A baseline: exactly one retrieve() call; agents receive the same sources."""
    get_settings.cache_clear()
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    get_settings.cache_clear()
    sources = [
        RetrievedSource(
            chunk_id="c1",
            document_id="d1",
            filename="policy.md",
            text="Approval required.",
            similarity_score=0.9,
        )
    ]
    mock_retrieval = MagicMock()
    mock_retrieval.retrieve = AsyncMock(return_value=sources)
    mock_retrieval_cls.return_value = mock_retrieval

    mock_witness.return_value = WitnessAnswer(
        answer_text="Approval is required.",
        citations=[Citation(document_name="policy.md")],
    )
    mock_claims.return_value = [
        Claim(claim_id="claim-1", claim_text="Approval is required.")
    ]
    mock_objections.return_value = [
        ProsecutorObjection(
            claim_id="claim-1",
            objection_type="none",
            explanation="Supported.",
        )
    ]
    mock_verdicts.return_value = [
        JudgeVerdict(
            claim_id="claim-1",
            verdict=Verdict.SUPPORTED,
            confidence=0.95,
            explanation="Supported by policy.",
        )
    ]
    mock_revise.return_value = "Final answer with approval requirement."

    orchestrator = TribunalOrchestrator()
    result = await orchestrator.run("Are external APIs allowed?", top_k=4)

    assert mock_retrieval.retrieve.await_count == 1
    mock_retrieval.retrieve.assert_awaited_once_with(
        "Are external APIs allowed?", top_k=4, document_ids=None
    )

    mock_witness.assert_awaited_once()
    assert mock_witness.await_args.args[1] == sources
    assert mock_claims.await_args.args[1] == sources
    assert mock_objections.await_args.args[2] == sources
    assert mock_verdicts.await_args.args[3] == sources

    # Phase E: revision receives Witness sources for grounding even on V1 path.
    assert mock_revise.await_args.args == (
        mock_witness.return_value,
        mock_verdicts.return_value,
        mock_claims.return_value,
    )
    revise_kwargs = mock_revise.await_args.kwargs or {}
    assert revise_kwargs.get("sources") == sources
    assert revise_kwargs.get("catalog") is None
    assert revise_kwargs.get("collect_warnings") is not None

    assert result.retrieved_sources == sources
    assert [trace.stage.value for trace in result.retrieval_traces] == [
        "witness",
        "prosecutor",
        "judge",
    ]
    assert result.retrieval_traces[1].warnings == ["shared_witness_retrieval"]
    assert result.evidence_catalog is None
    assert result.validation_warnings == []
    assert get_settings().tribunal_independent_retrieval is False
