"""Diagnostic artifact security and gitignore guarantees."""

from __future__ import annotations

from pathlib import Path

from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.models.schemas import TribunalAskResponse
from hallucination_tribunal.tribunal import diagnostics as diag


ROOT = Path(__file__).resolve().parents[3]


def test_gitignore_ignores_diagnostic_artifacts_keeps_placeholder():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "data/diagnostics/*" in gitignore
    assert "!data/diagnostics/.gitkeep" in gitignore
    keep = ROOT / "data" / "diagnostics" / ".gitkeep"
    assert keep.exists()
    # Simulate an artifact and ensure gitignore pattern matches.
    artifact = ROOT / "data" / "diagnostics" / "revision_extract_test.json"
    artifact.write_text('{"draft_text":"secret"}', encoding="utf-8")
    try:
        import subprocess

        tracked = subprocess.run(
            ["git", "check-ignore", "-v", str(artifact)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert tracked.returncode == 0
        assert "data/diagnostics/*" in tracked.stdout
        keep_status = subprocess.run(
            ["git", "check-ignore", "-v", str(keep)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        # Negation rule is recorded; placeholder remains intentionally trackable.
        assert (
            keep_status.returncode != 0
            or "!data/diagnostics/.gitkeep" in keep_status.stdout
        )
    finally:
        if artifact.exists():
            artifact.unlink()


def test_tribunal_ask_response_schema_has_no_diagnostic_fields():
    fields = set(TribunalAskResponse.model_fields.keys())
    assert "diagnostics" not in fields
    assert "diagnostic_path" not in fields
    assert "draft_text" not in fields


def test_diagnostics_remain_opt_in_and_blocked_in_production(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.delenv("VERCEL", raising=False)
    get_settings.cache_clear()
    assert diag.diagnostics_enabled() is False
    path = diag.record_revision_extraction_diagnostic(
        correlation_id="x",
        prompt_name="revision_claim_extraction",
        provider="test",
        model="test",
        draft_text="SECRET DRAFT",
        extraction_response={"claims": []},
    )
    assert path is None
