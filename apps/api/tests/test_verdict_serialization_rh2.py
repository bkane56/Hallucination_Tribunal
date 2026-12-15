"""RH2-03: the SQLite overall_verdict column stores the canonical label."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from structlog.testing import capture_logs

from hallucination_tribunal.api.routes import _tribunal_ask_response
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.db import get_database
from hallucination_tribunal.models.domain import (
    RetrievedSource,
    TribunalResult,
    Verdict,
    WitnessAnswer,
    verdict_label,
)
from hallucination_tribunal.tribunal.orchestrator import TribunalOrchestrator

FIXTURES = Path(__file__).parent / "fixtures"
LEGACY_FIXTURE = "legacy_tribunal_result_v1.json"


def _fixture_result(result_id: str, verdict) -> TribunalResult:
    payload = json.loads((FIXTURES / LEGACY_FIXTURE).read_text(encoding="utf-8"))
    payload["tribunal_result_id"] = result_id
    payload["overall_verdict"] = verdict.value if isinstance(verdict, Verdict) else verdict
    return TribunalResult.model_validate(payload)


async def _stored_column(result_id: str) -> str:
    async with get_database().session() as conn:
        cursor = await conn.execute(
            "SELECT overall_verdict FROM tribunal_results WHERE tribunal_result_id = ?",
            (result_id,),
        )
        row = await cursor.fetchone()
    return row["overall_verdict"]


@pytest.mark.parametrize("verdict", list(Verdict))
def test_verdict_label_returns_the_enum_value(verdict):
    assert verdict_label(verdict) == verdict.value
    assert "Verdict." not in verdict_label(verdict)


@pytest.mark.parametrize("value", ["Supported", "Not Enough Evidence", "", "custom"])
def test_verdict_label_passes_plain_strings_through(value):
    assert verdict_label(value) == value


def test_verdict_label_normalizes_str_subclass_values():
    class Label(str):
        pass

    assert verdict_label(Label("Supported")) == "Supported"
    assert type(verdict_label(Label("Supported"))) is str


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", list(Verdict))
async def test_new_rows_store_the_value_not_the_enum_repr(verdict):
    result = _fixture_result(f"rh2-{verdict.name.lower()}", verdict)
    await get_database().save_tribunal_result(result)
    assert await _stored_column(result.tribunal_result_id) == verdict.value


@pytest.mark.asyncio
async def test_new_row_round_trips_with_unchanged_payload_and_api_body():
    result = _fixture_result("rh2-round-trip", Verdict.PARTIALLY_SUPPORTED)
    await get_database().save_tribunal_result(result)
    stored = await get_database().get_tribunal_result("rh2-round-trip")
    assert stored is not None
    assert stored.overall_verdict == Verdict.PARTIALLY_SUPPORTED
    assert stored.model_dump_json() == result.model_dump_json()
    body = _tribunal_ask_response(stored).model_dump(mode="json")
    assert body["overall_verdict"] == "Partially Supported"


@pytest.mark.asyncio
async def test_historical_enum_repr_rows_are_untouched_and_still_load():
    """No migration: a row written before RH2 keeps its column text and loads via payload."""
    result = _fixture_result("rh2-historical", Verdict.SUPPORTED)
    async with get_database().session() as conn:
        await conn.execute(
            """
            INSERT INTO tribunal_results (
                tribunal_result_id, question, final_answer, overall_verdict,
                reliability_score, payload, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                result.tribunal_result_id,
                result.question,
                result.final_answer,
                "Verdict.SUPPORTED",
                str(result.reliability_score),
                result.model_dump_json(),
                result.created_at.isoformat(),
            ),
        )
    assert await _stored_column("rh2-historical") == "Verdict.SUPPORTED"
    stored = await get_database().get_tribunal_result("rh2-historical")
    assert stored is not None and stored.overall_verdict == Verdict.SUPPORTED
    assert _tribunal_ask_response(stored).model_dump(mode="json")["overall_verdict"] == "Supported"
    # A new row alongside it uses the canonical form; the historical one is not rewritten.
    await get_database().save_tribunal_result(_fixture_result("rh2-new", Verdict.SUPPORTED))
    assert await _stored_column("rh2-historical") == "Verdict.SUPPORTED"
    assert await _stored_column("rh2-new") == "Supported"


def test_enum_string_conversion_is_not_overridden():
    """The fix is at the write boundary: str(Verdict.X) keeps standard Enum behavior."""
    assert str(Verdict.SUPPORTED) == "Verdict.SUPPORTED"


@pytest.mark.asyncio
async def test_tribunal_complete_log_carries_the_canonical_label(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    get_settings.cache_clear()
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
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as revise,
    ):
        retrieval = MagicMock()
        retrieval.retrieve = AsyncMock(
            return_value=[
                RetrievedSource(
                    chunk_id="w1",
                    document_id="doc-a",
                    filename="policy.md",
                    text="External APIs require approval.",
                    similarity_score=0.9,
                )
            ]
        )
        retrieval_cls.return_value = retrieval
        witness.return_value = WitnessAnswer(answer_text="Something.", citations=[])
        claims.return_value = []
        objections.return_value = []
        revise.return_value = "Final"
        with capture_logs() as logs:
            result = await TribunalOrchestrator().run("Q?")

    complete = [entry for entry in logs if entry["event"] == "tribunal_complete"]
    assert len(complete) == 1
    assert complete[0]["overall_verdict"] == result.overall_verdict.value == "Not Enough Evidence"
    stored_column = await _stored_column(result.tribunal_result_id)
    assert stored_column == "Not Enough Evidence"
