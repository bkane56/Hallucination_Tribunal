"""Wave 0: development diagnostics cannot activate in production by flag alone."""

from __future__ import annotations

import pytest

from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.tribunal import diagnostics as diag


@pytest.fixture(autouse=True)
def _clear_settings():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_diagnostics_disabled_by_default(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("TRIBUNAL_DEV_DIAGNOSTICS", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    get_settings.cache_clear()
    assert diag.diagnostics_enabled() is False


def test_diagnostics_enabled_only_in_local_development(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    get_settings.cache_clear()
    assert diag.diagnostics_enabled() is True
    path = diag.record_revision_extraction_diagnostic(
        correlation_id="corr-1",
        prompt_name="revision_claim_extraction",
        provider="test",
        model="test-model",
        draft_text="Draft answer",
        extraction_response={"claims": []},
        validation_outcome="REVISION_EMPTY_EXTRACTION",
        warning_codes=["REVISION_EMPTY_EXTRACTION"],
    )
    assert path is not None
    assert path.exists()
    body = path.read_text(encoding="utf-8")
    assert "Draft answer" in body
    assert "REVISION_EMPTY_EXTRACTION" in body


def test_diagnostics_flag_alone_cannot_enable_in_production(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.delenv("VERCEL", raising=False)
    get_settings.cache_clear()
    assert diag.diagnostics_enabled() is False


def test_diagnostics_flag_alone_cannot_enable_on_vercel(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("VERCEL", "1")
    get_settings.cache_clear()
    assert diag.diagnostics_enabled() is False


def test_record_stage_event_when_enabled(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    monkeypatch.delenv("VERCEL", raising=False)
    get_settings.cache_clear()
    assert diag.diagnostics_enabled() is True
    diag.record_stage_event(
        correlation_id="11111111-1111-1111-1111-111111111111",
        stage="claim_extraction",
        latency_ms=12.5,
        logical_llm_calls=2,
        provider_retries=0,
        correction_attempts=1,
    )


def test_sanitize_correlation_id_rejects_traversal():
    safe = diag.sanitize_correlation_id("../etc/passwd")
    assert ".." not in safe
    assert "/" not in safe
    uuidish = diag.sanitize_correlation_id("22222222-2222-2222-2222-222222222222")
    assert uuidish == "22222222-2222-2222-2222-222222222222"


@pytest.mark.asyncio
async def test_diagnostic_write_failure_does_not_abort_revision_extract(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    monkeypatch.delenv("VERCEL", raising=False)
    get_settings.cache_clear()

    def boom(*args, **kwargs):
        raise PermissionError("read-only filesystem")

    monkeypatch.setattr(diag, "record_revision_extraction_diagnostic", boom)

    async def call_llm(prompt_name, user_content, schema):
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

    from hallucination_tribunal.models.domain import ValidationWarning
    from hallucination_tribunal.tribunal.revision import (
        extract_claims_from_revised_answer,
    )

    warnings: list[ValidationWarning] = []
    claims = (await extract_claims_from_revised_answer(
        "Approval is required.",
        call_llm=call_llm,
        correlation_id="33333333-3333-3333-3333-333333333333",
        collect_warnings=warnings,
    )).claims
    assert len(claims) == 1
    assert any(w.code == "DIAGNOSTICS_WRITE_FAILED" for w in warnings)
