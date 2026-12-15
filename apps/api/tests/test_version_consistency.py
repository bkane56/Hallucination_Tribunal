"""RH3: one application version across every surface, separate from policy versions."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from hallucination_tribunal import __version__
from hallucination_tribunal.constants.tribunal import (
    OVERALL_VERDICT_POLICY_VERSION,
    RELIABILITY_SCORING_VERSION,
)
from hallucination_tribunal.main import app
from hallucination_tribunal.models.schemas import HealthResponse

API_ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = API_ROOT.parent / "web"
RELEASE_VERSION = "2.0.3"
LOCKED_PROJECT_NAME = "hallucination-tribunal-api"


def test_package_version_is_the_v2_release_version():
    assert __version__ == RELEASE_VERSION


def test_pyproject_version_matches_package_version():
    pyproject = tomllib.loads((API_ROOT / "pyproject.toml").read_text())
    assert pyproject["project"]["version"] == __version__


def test_uv_lock_project_entry_matches_package_version():
    lock = tomllib.loads((API_ROOT / "uv.lock").read_text())
    entries = [p for p in lock["package"] if p["name"] == LOCKED_PROJECT_NAME]
    assert len(entries) == 1
    assert entries[0]["version"] == __version__


def test_frontend_package_version_matches_api_version():
    package = json.loads((WEB_ROOT / "package.json").read_text())
    assert package["version"] == __version__


def test_fastapi_metadata_version_matches_package_version():
    assert app.version == __version__


def test_health_response_default_is_single_sourced():
    assert HealthResponse().version == __version__


@pytest.mark.asyncio
async def test_health_endpoints_report_the_same_version(client, monkeypatch):
    async def ollama_ok():
        return True

    monkeypatch.setattr("hallucination_tribunal.api.routes._ollama_reachable", ollama_ok)
    health = (await client.get("/health")).json()
    ready = (await client.get("/health/ready")).json()
    assert health["version"] == ready["version"] == __version__
    assert (await client.get("/openapi.json")).json()["info"]["version"] == __version__


def test_policy_identifiers_are_independent_of_the_application_version():
    assert RELIABILITY_SCORING_VERSION == "legacy_v1_mean"
    assert OVERALL_VERDICT_POLICY_VERSION == "v2_distribution_aggregate_v1"
    assert __version__ not in {RELIABILITY_SCORING_VERSION, OVERALL_VERDICT_POLICY_VERSION}
