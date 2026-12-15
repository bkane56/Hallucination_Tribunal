"""Legacy ClaimSearchStatus.ADEQUATE does not invent evidentiary adequacy."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from hallucination_tribunal.constants.tribunal import WARNING_MISSING_CITATION
from hallucination_tribunal.models.domain import (
    Claim,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.agents import generate_verdicts
from hallucination_tribunal.tribunal.verdict_semantics import (
    ClaimSearchStatus,
    apply_mechanical_verdict_gates,
)
from hallucination_tribunal.models.domain import JudgeVerdict, ValidationWarning


def test_on_topic_unsupported_without_examined_cites_forced_nee():
    """Shared retrieval ADEQUATE + model on_topic ≠ adequate examined evidence."""
    verdict = JudgeVerdict(
        claim_id="c1",
        verdict=Verdict.UNSUPPORTED,
        confidence=0.8,
        explanation="Claim is unsupported by the thin shared evidence.",
        supporting_sources=[],
    )
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        verdict,
        search_status=ClaimSearchStatus.ADEQUATE,
        relevance="on_topic",
        warnings=warnings,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_MISSING_CITATION for w in warnings)


def test_on_topic_unsupported_with_cite_but_no_adequacy_forced_nee():
    """Citation membership alone is not evidence adequacy (E.4.1 H1)."""
    from hallucination_tribunal.constants.tribunal import (
        WARNING_EVIDENCE_ADEQUACY_UNESTABLISHED,
    )

    verdict = JudgeVerdict(
        claim_id="c1",
        verdict=Verdict.UNSUPPORTED,
        confidence=0.8,
        explanation="Examined chunk does not substantiate the claim.",
        supporting_sources=["s1"],
    )
    warnings: list[ValidationWarning] = []
    gated = apply_mechanical_verdict_gates(
        verdict,
        search_status=ClaimSearchStatus.ADEQUATE,
        relevance="on_topic",
        warnings=warnings,
    )
    assert gated.verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_EVIDENCE_ADEQUACY_UNESTABLISHED for w in warnings)


def test_on_topic_unsupported_with_adequate_examined_can_remain_unsupported():
    from hallucination_tribunal.constants.tribunal import (
        EVIDENCE_ADEQUACY_ADEQUATE_EXAMINED,
    )

    verdict = JudgeVerdict(
        claim_id="c1",
        verdict=Verdict.UNSUPPORTED,
        confidence=0.8,
        explanation="Examined chunk does not substantiate the claim.",
        supporting_sources=["s1"],
        evidence_adequacy=EVIDENCE_ADEQUACY_ADEQUATE_EXAMINED,
    )
    gated = apply_mechanical_verdict_gates(
        verdict,
        search_status=ClaimSearchStatus.ADEQUATE,
        relevance="on_topic",
        evidence_adequacy=EVIDENCE_ADEQUACY_ADEQUATE_EXAMINED,
    )
    assert gated.verdict == Verdict.UNSUPPORTED
    assert gated.supporting_sources == ["s1"]


@pytest.mark.asyncio
@patch("hallucination_tribunal.tribunal.agents._call_llm_with_retry", new_callable=AsyncMock)
async def test_v1_path_on_topic_unsupported_without_cites_becomes_nee(mock_llm):
    mock_llm.return_value = {
        "verdicts": [
            {
                "claim_id": "c1",
                "verdict": "Unsupported",
                "confidence": 0.7,
                "explanation": "Insufficient shared evidence for the claim.",
                "supporting_sources": [],
                "relevance": "on_topic",
            }
        ]
    }
    warnings: list[ValidationWarning] = []
    verdicts = await generate_verdicts(
        [Claim(claim_id="c1", claim_text="Secret facility exists on Mars.")],
        [],
        WitnessAnswer(answer_text="Secret facility exists on Mars.", citations=[]),
        [
            RetrievedSource(
                chunk_id="s1",
                document_id="doc-a",
                filename="policy.md",
                text="External APIs require approval.",
                similarity_score=0.4,
            )
        ],
        collect_warnings=warnings,
    )
    assert verdicts[0].verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert any(w.code == WARNING_MISSING_CITATION for w in warnings)
