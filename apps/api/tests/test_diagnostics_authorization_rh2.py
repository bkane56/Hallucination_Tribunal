"""RH2-01: fail-closed diagnostic authorization matrix.

Settings are constructed from real environment variables and .env files
(``Settings(_env_file=...)``), not from mocks, so the explicit-APP_ENV rule
(``model_fields_set``) is exercised exactly as the application sees it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError
from structlog.testing import capture_logs

from hallucination_tribunal.constants.diagnostics import (
    DIAGNOSTIC_ALLOWED_APP_ENVS,
    DIAGNOSTIC_DEPLOYMENT_INDICATORS,
    DiagnosticDenialReason,
)
from hallucination_tribunal.core.config import Settings, get_settings
from hallucination_tribunal.tribunal import diagnostics as diag

DENIAL = DiagnosticDenialReason


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Remove every variable the policy reads so each case starts deterministic."""
    for name in (*DIAGNOSTIC_DEPLOYMENT_INDICATORS, "APP_ENV", "TRIBUNAL_DEV_DIAGNOSTICS"):
        monkeypatch.delenv(name, raising=False)
    diag._logged_causes.clear()
    get_settings.cache_clear()
    yield
    diag._logged_causes.clear()
    get_settings.cache_clear()


def _settings(env_file: Path | None = None) -> Settings:
    """Real Settings from the process environment (and an optional .env file only)."""
    return Settings(_env_file=env_file)


def _decide(monkeypatch, *, flag, app_env, indicators=None):
    if flag is not None:
        monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", flag)
    if app_env is not None:
        monkeypatch.setenv("APP_ENV", app_env)
    for name, value in (indicators or {}).items():
        monkeypatch.setenv(name, value)
    return diag.authorize_diagnostics(_settings())


# --- Flag ----------------------------------------------------------------------


@pytest.mark.parametrize("flag", [None, "false", "FALSE", "0", "no", "off"])
def test_flag_not_enabled_denies_even_in_local_development(monkeypatch, flag):
    decision = _decide(monkeypatch, flag=flag, app_env="development")
    assert decision.allowed is False
    assert decision.reason is DENIAL.FLAG_DISABLED


@pytest.mark.parametrize("flag", ["true", "TRUE", "1", "yes", "on"])
def test_truthy_flag_values_enable_in_local_development(monkeypatch, flag):
    decision = _decide(monkeypatch, flag=flag, app_env="development")
    assert decision.allowed is True
    assert decision.reason is None


def test_invalid_flag_value_fails_settings_construction(monkeypatch):
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "maybe")
    with pytest.raises(ValidationError):
        _settings()


# --- APP_ENV ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "app_env", ["development", "Development", " development ", "LOCAL", "local", "\tlocal\n"]
)
def test_allowlisted_environments_authorize(monkeypatch, app_env):
    decision = _decide(monkeypatch, flag="true", app_env=app_env)
    assert decision.allowed is True


@pytest.mark.parametrize(
    "app_env",
    [
        "production",
        "Production ",
        "prod",
        "staging",
        "stage",
        "preview",
        "test",
        "qa",
        "dev",
        "develpoment",
        "develop",
        "development-prod",
        "development local",
        "locally",
        "",
        "   ",
    ],
)
def test_unrecognized_misspelled_blank_or_non_local_environments_deny(monkeypatch, app_env):
    decision = _decide(monkeypatch, flag="true", app_env=app_env)
    assert decision.allowed is False
    assert decision.reason is DENIAL.APP_ENV_NOT_ALLOWED


def test_default_app_env_does_not_count_as_explicit(monkeypatch):
    decision = _decide(monkeypatch, flag="true", app_env=None)
    # The Settings default is "development", which would otherwise be allowlisted.
    assert _settings().app_env == "development"
    assert decision.allowed is False
    assert decision.reason is DENIAL.APP_ENV_NOT_EXPLICIT


def test_allowlist_contents_are_exactly_the_approved_local_values():
    assert DIAGNOSTIC_ALLOWED_APP_ENVS == frozenset({"development", "local"})


# --- Deployment indicators -----------------------------------------------------------


@pytest.mark.parametrize("indicator", DIAGNOSTIC_DEPLOYMENT_INDICATORS)
@pytest.mark.parametrize("value", ["1", "true", "0", "false", ""])
def test_every_indicator_denies_regardless_of_value_including_empty(
    monkeypatch, indicator, value
):
    decision = _decide(
        monkeypatch, flag="true", app_env="development", indicators={indicator: value}
    )
    assert decision.allowed is False
    assert decision.reason is DENIAL.DEPLOYMENT_INDICATOR
    assert decision.indicators == (indicator,)


def test_indicator_list_covers_documented_platforms():
    expected = {
        "VERCEL",
        "VERCEL_ENV",
        "VERCEL_REGION",
        "VERCEL_URL",
        "RENDER",
        "RENDER_SERVICE_ID",
        "RENDER_EXTERNAL_URL",
        "AWS_LAMBDA_FUNCTION_NAME",
        "AWS_EXECUTION_ENV",
        "K_SERVICE",
        "FUNCTIONS_WORKER_RUNTIME",
        "WEBSITE_SITE_NAME",
        "FLY_APP_NAME",
        "DYNO",
        "KUBERNETES_SERVICE_HOST",
    }
    assert set(DIAGNOSTIC_DEPLOYMENT_INDICATORS) == expected
    assert len(set(DIAGNOSTIC_DEPLOYMENT_INDICATORS)) == len(DIAGNOSTIC_DEPLOYMENT_INDICATORS)


def test_ci_variables_are_not_deployment_indicators(monkeypatch):
    decision = _decide(
        monkeypatch,
        flag="true",
        app_env="development",
        indicators={"CI": "true", "GITHUB_ACTIONS": "true"},
    )
    assert decision.allowed is True


# --- Contradictory configuration -----------------------------------------------------


@pytest.mark.parametrize(
    "app_env,indicators,expected_reason",
    [
        ("development", {"VERCEL": "1"}, DENIAL.DEPLOYMENT_INDICATOR),
        ("local", {"RENDER": "true"}, DENIAL.DEPLOYMENT_INDICATOR),
        ("development", {"VERCEL": "1", "RENDER": "true"}, DENIAL.DEPLOYMENT_INDICATOR),
        ("production", {"VERCEL": "1"}, DENIAL.DEPLOYMENT_INDICATOR),
        ("production", {}, DENIAL.APP_ENV_NOT_ALLOWED),
        ("staging", {"DYNO": "web.1"}, DENIAL.DEPLOYMENT_INDICATOR),
    ],
)
def test_contradictory_configuration_denies(monkeypatch, app_env, indicators, expected_reason):
    decision = _decide(monkeypatch, flag="true", app_env=app_env, indicators=indicators)
    assert decision.allowed is False
    assert decision.reason is expected_reason
    assert decision.indicators == tuple(
        name for name in DIAGNOSTIC_DEPLOYMENT_INDICATORS if name in indicators
    )


def test_multiple_indicators_are_all_reported_in_policy_order(monkeypatch):
    decision = _decide(
        monkeypatch,
        flag="true",
        app_env="development",
        indicators={"DYNO": "x", "VERCEL": "1"},
    )
    assert decision.indicators == ("VERCEL", "DYNO")


def test_policy_reads_the_supplied_environment_mapping_not_only_process_env():
    settings = _settings()
    assert settings.tribunal_dev_diagnostics is False
    permissive = Settings(
        _env_file=None, tribunal_dev_diagnostics=True, app_env="development"
    )
    assert diag.authorize_diagnostics(permissive, environ={}).allowed is True
    assert (
        diag.authorize_diagnostics(permissive, environ={"RENDER": ""}).reason
        is DENIAL.DEPLOYMENT_INDICATOR
    )


def test_settings_without_field_tracking_fail_closed():
    class Bare:
        tribunal_dev_diagnostics = True
        app_env = "development"

    decision = diag.authorize_diagnostics(Bare(), environ={})  # type: ignore[arg-type]
    assert decision.allowed is False
    assert decision.reason is DENIAL.APP_ENV_NOT_EXPLICIT


# --- .env files -------------------------------------------------------------------


def _write_env(tmp_path: Path, body: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(body, encoding="utf-8")
    return path


def test_dotenv_file_values_authorize_when_explicit(tmp_path):
    env_file = _write_env(tmp_path, "APP_ENV=development\nTRIBUNAL_DEV_DIAGNOSTICS=true\n")
    settings = _settings(env_file)
    assert "app_env" in settings.model_fields_set
    assert diag.authorize_diagnostics(settings).allowed is True


def test_dotenv_without_app_env_is_not_explicit(tmp_path):
    env_file = _write_env(tmp_path, "TRIBUNAL_DEV_DIAGNOSTICS=true\n")
    decision = diag.authorize_diagnostics(_settings(env_file))
    assert decision.allowed is False
    assert decision.reason is DENIAL.APP_ENV_NOT_EXPLICIT


@pytest.mark.parametrize("app_env", ["production", "staging", "preview", ""])
def test_dotenv_non_local_values_deny(tmp_path, app_env):
    env_file = _write_env(
        tmp_path, f"APP_ENV={app_env}\nTRIBUNAL_DEV_DIAGNOSTICS=true\n"
    )
    decision = diag.authorize_diagnostics(_settings(env_file))
    assert decision.allowed is False
    assert decision.reason is DENIAL.APP_ENV_NOT_ALLOWED


def test_process_environment_overrides_dotenv_in_both_directions(tmp_path, monkeypatch):
    env_file = _write_env(tmp_path, "APP_ENV=development\nTRIBUNAL_DEV_DIAGNOSTICS=true\n")
    monkeypatch.setenv("APP_ENV", "production")
    assert diag.authorize_diagnostics(_settings(env_file)).reason is DENIAL.APP_ENV_NOT_ALLOWED

    env_file = _write_env(tmp_path, "APP_ENV=production\nTRIBUNAL_DEV_DIAGNOSTICS=true\n")
    monkeypatch.setenv("APP_ENV", "development")
    assert diag.authorize_diagnostics(_settings(env_file)).allowed is True


def test_deployment_indicators_are_read_from_the_process_environment_only(
    tmp_path, monkeypatch
):
    """Documented limitation: a platform variable written to .env is not seen.

    Indicators are defense in depth; the explicit APP_ENV allowlist still applies.
    """
    env_file = _write_env(
        tmp_path, "APP_ENV=development\nTRIBUNAL_DEV_DIAGNOSTICS=true\nVERCEL=1\n"
    )
    assert diag.authorize_diagnostics(_settings(env_file)).allowed is True
    monkeypatch.setenv("VERCEL", "1")
    assert diag.authorize_diagnostics(_settings(env_file)).allowed is False


# --- diagnostics_enabled() through the real get_settings() ---------------------------


def _point_get_settings_at(monkeypatch, env_file: Path | None):
    monkeypatch.setitem(Settings.model_config, "env_file", str(env_file) if env_file else None)
    get_settings.cache_clear()


def test_diagnostics_enabled_uses_real_settings_from_dotenv(tmp_path, monkeypatch):
    env_file = _write_env(tmp_path, "APP_ENV=local\nTRIBUNAL_DEV_DIAGNOSTICS=true\n")
    _point_get_settings_at(monkeypatch, env_file)
    assert diag.diagnostics_enabled() is True


def test_diagnostics_enabled_denies_implicit_app_env_from_real_settings(tmp_path, monkeypatch):
    env_file = _write_env(tmp_path, "TRIBUNAL_DEV_DIAGNOSTICS=true\n")
    _point_get_settings_at(monkeypatch, env_file)
    assert diag.diagnostics_enabled() is False


def test_diagnostics_enabled_denies_on_indicator_with_real_settings(tmp_path, monkeypatch):
    env_file = _write_env(tmp_path, "APP_ENV=development\nTRIBUNAL_DEV_DIAGNOSTICS=true\n")
    _point_get_settings_at(monkeypatch, env_file)
    monkeypatch.setenv("K_SERVICE", "")
    assert diag.diagnostics_enabled() is False


# --- Denial logging ----------------------------------------------------------------


def test_denial_is_logged_once_per_cause_without_environment_values(monkeypatch):
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    with capture_logs() as logs:
        assert diag.diagnostics_enabled() is False
        assert diag.diagnostics_enabled() is False
    blocked = [entry for entry in logs if entry["event"] == "tribunal_diagnostics_blocked"]
    assert len(blocked) == 1
    assert blocked[0]["reason"] == "app_env_not_allowed"
    assert blocked[0]["indicators"] == []


def test_indicator_denial_logs_names_not_values(monkeypatch):
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("VERCEL", "secret-looking-value")
    get_settings.cache_clear()
    with capture_logs() as logs:
        assert diag.diagnostics_enabled() is False
    blocked = [entry for entry in logs if entry["event"] == "tribunal_diagnostics_blocked"]
    assert blocked[0]["reason"] == "deployment_indicator"
    assert blocked[0]["indicators"] == ["VERCEL"]
    assert "secret-looking-value" not in repr(logs)


def test_flag_disabled_default_does_not_log_denials(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    with capture_logs() as logs:
        assert diag.diagnostics_enabled() is False
    assert [e for e in logs if e["event"] == "tribunal_diagnostics_blocked"] == []


# --- Every file writer honors the same authorization ----------------------------------


def _extraction():
    return diag.record_revision_extraction_diagnostic(
        correlation_id="rh2-auth",
        prompt_name="revision_claim_extraction",
        provider="test",
        model="test",
        draft_text="SECRET DRAFT",
        extraction_response={"claims": []},
    )


def _rejected():
    return diag.record_rejected_claim_diagnostic(
        stage="claim_extraction",
        claim_id="c1",
        claim_text="SECRET CLAIM",
        extracted_from_sentence="SECRET SENTENCE",
        rejection_reason="test",
        extraction_attempt="initial",
    )


def _semantic():
    return diag.record_revision_semantic_diagnostic(
        correlation_id="rh2-auth",
        revision_attempt="initial",
        revised_answer="SECRET ANSWER",
        extracted_assertions=[],
        revised_claim_ids=[],
        candidate_docket_associations=[],
        submitted_primary_associations=[],
        submitted_evidence_identifiers=[],
        semantic_outcomes=[],
        mechanical_ok=True,
        mechanical_problems=[],
        mechanical_warning_codes=[],
    )


WRITERS = {"extraction": _extraction, "rejected_claim": _rejected, "semantic": _semantic}


@pytest.mark.parametrize("writer", sorted(WRITERS))
@pytest.mark.parametrize(
    "env",
    [
        pytest.param({"APP_ENV": "development"}, id="flag-off"),
        pytest.param({"APP_ENV": "production", "TRIBUNAL_DEV_DIAGNOSTICS": "true"}, id="production"),
        pytest.param({"APP_ENV": "preview", "TRIBUNAL_DEV_DIAGNOSTICS": "true"}, id="unknown-env"),
        pytest.param(
            {"APP_ENV": "development", "TRIBUNAL_DEV_DIAGNOSTICS": "true", "RENDER": ""},
            id="indicator-empty",
        ),
        pytest.param(
            {"APP_ENV": "development", "TRIBUNAL_DEV_DIAGNOSTICS": "true", "VERCEL": "1"},
            id="indicator-vercel",
        ),
        pytest.param({"TRIBUNAL_DEV_DIAGNOSTICS": "true"}, id="app-env-not-explicit"),
    ],
)
def test_unauthorized_writers_return_none_and_touch_no_filesystem(
    monkeypatch, tmp_path, writer, env
):
    target = tmp_path / "diagnostics"
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(target))
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    # Keep the developer's real .env out of the "not explicit" case.
    _point_get_settings_at(monkeypatch, None)
    assert WRITERS[writer]() is None
    assert not target.exists()
