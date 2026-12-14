"""RH3: stored results keep their recorded interpretation under V2.0 defaults.

The application version and the independent retrieval default both changed in
V2.0. Neither may alter how a result written earlier is read, persisted, or
served. Fixtures are read only; every row lives in the isolated test database.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hallucination_tribunal.api.routes import _tribunal_ask_response
from hallucination_tribunal.constants.tribunal import (
    OVERALL_VERDICT_POLICY_VERSION,
    RELIABILITY_SCORING_VERSION,
)
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.db import get_database
from hallucination_tribunal.models.domain import EffectiveRunConfiguration, TribunalResult

FIXTURES = Path(__file__).parent / "fixtures"
LEGACY = "legacy_tribunal_result_v1.json"
PREMATURE_STAMP = "pre_phase_f_v2_stamped_result.json"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _enable_independent_retrieval(monkeypatch, value: str) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", value)
    get_settings.cache_clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("current_default", ["true", "false"])
async def test_v1_result_does_not_acquire_current_configuration(monkeypatch, current_default):
    _enable_independent_retrieval(monkeypatch, current_default)
    result = TribunalResult.model_validate(_load(LEGACY))
    await get_database().save_tribunal_result(result)

    stored = await get_database().get_tribunal_result(result.tribunal_result_id)
    assert stored is not None
    assert stored.effective_configuration is None
    assert stored.retrieval_traces == []
    assert stored.evidence_catalog is None
    assert stored.reliability_scoring_version is None
    assert stored.overall_verdict_policy_version is None
    assert stored.model_dump_json() == result.model_dump_json()


@pytest.mark.asyncio
async def test_v1_result_is_served_unchanged_by_the_api(client):
    result = TribunalResult.model_validate(_load(LEGACY))
    await get_database().save_tribunal_result(result)

    response = await client.get(f"/tribunal/results/{result.tribunal_result_id}")
    assert response.status_code == 200
    body = response.json()
    assert body == _tribunal_ask_response(result).model_dump(mode="json")
    assert body["effective_configuration"] is None
    assert body["verdict_distribution"] == {}
    assert body["material_contradiction_count"] is None
    assert body["final_ruling_validation_status"] is None


def test_effective_configuration_without_the_flag_reads_as_shared_retrieval():
    """A stored configuration that predates the flag was a shared-retrieval run."""
    configuration = EffectiveRunConfiguration.model_validate({"method": "hybrid", "final_k": 6})
    assert configuration.independent_retrieval is False


@pytest.mark.asyncio
@pytest.mark.parametrize("current_default", ["true", "false"])
async def test_recorded_flag_wins_over_the_current_setting(monkeypatch, current_default):
    """A stored result reports the configuration it ran with, not today's."""
    _enable_independent_retrieval(monkeypatch, current_default)
    for recorded in (True, False):
        payload = _load(PREMATURE_STAMP)
        payload["tribunal_result_id"] = f"recorded-{recorded}-{current_default}"
        payload["effective_configuration"]["independent_retrieval"] = recorded
        await get_database().save_tribunal_result(TribunalResult.model_validate(payload))
        stored = await get_database().get_tribunal_result(payload["tribunal_result_id"])
        assert stored is not None
        assert stored.effective_configuration.independent_retrieval is recorded


@pytest.mark.asyncio
async def test_premature_policy_stamp_is_preserved_and_not_restamped(client):
    """Pre-Phase-F rows carry a policy stamp without a recorded distribution; keep both facts."""
    result = TribunalResult.model_validate(_load(PREMATURE_STAMP))
    await get_database().save_tribunal_result(result)

    body = (await client.get(f"/tribunal/results/{result.tribunal_result_id}")).json()
    assert body["reliability_scoring_version"] == RELIABILITY_SCORING_VERSION
    assert body["overall_verdict_policy_version"] == OVERALL_VERDICT_POLICY_VERSION
    assert body["verdict_distribution"] == {}
    assert body["material_contradiction_count"] is None
    assert body["final_ruling_validation_status"] is None
    assert body["overall_verdict"] == "Not Enough Evidence"


@pytest.mark.asyncio
async def test_missing_result_is_reported_not_found(client):
    response = await client.get("/tribunal/results/does-not-exist")
    assert response.status_code == 404
