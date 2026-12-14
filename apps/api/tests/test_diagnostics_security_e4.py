"""Diagnostic artifact security and gitignore guarantees."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from hallucination_tribunal.constants.diagnostics import (
    DIAGNOSTIC_PREFIX_REJECTED_CLAIM,
    DIAGNOSTIC_PREFIX_REVISION_EXTRACT,
    DIAGNOSTIC_PREFIX_REVISION_SEMANTIC,
)
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.models.schemas import TribunalAskResponse
from hallucination_tribunal.tribunal import diagnostics as diag


ROOT = Path(__file__).resolve().parents[3]
DIAGNOSTIC_ARTIFACT_PREFIXES = (
    DIAGNOSTIC_PREFIX_REVISION_EXTRACT,
    DIAGNOSTIC_PREFIX_REVISION_SEMANTIC,
    DIAGNOSTIC_PREFIX_REJECTED_CLAIM,
)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=False
    )


def test_gitignore_tracks_the_placeholder_without_touching_the_real_directory():
    """Read-only check of the real repository: rules present, placeholder tracked."""
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "data/diagnostics/*" in gitignore
    assert "!data/diagnostics/.gitkeep" in gitignore
    tracked = _git(ROOT, "ls-files", "--error-unmatch", "data/diagnostics/.gitkeep")
    assert tracked.returncode == 0, "the diagnostics placeholder must stay tracked"


@pytest.mark.parametrize("prefix", DIAGNOSTIC_ARTIFACT_PREFIXES)
def test_gitignore_ignores_diagnostic_artifacts_keeps_placeholder(tmp_path, prefix):
    """Artifacts are created in an isolated repository that reuses the real ignore rules."""
    sandbox = tmp_path / "repo"
    directory = sandbox / "data" / "diagnostics"
    directory.mkdir(parents=True)
    shutil.copyfile(ROOT / ".gitignore", sandbox / ".gitignore")
    assert _git(sandbox, "init", "-q").returncode == 0

    keep = directory / ".gitkeep"
    keep.touch()
    artifact = directory / f"{prefix}_test_1700000000000_deadbeef.json"
    artifact.write_text('{"draft_text":"secret"}', encoding="utf-8")

    ignored = _git(sandbox, "check-ignore", "-v", str(artifact.relative_to(sandbox)))
    assert ignored.returncode == 0
    assert "data/diagnostics/*" in ignored.stdout

    placeholder = _git(sandbox, "check-ignore", "-v", str(keep.relative_to(sandbox)))
    # Negation rule is recorded; the placeholder remains intentionally trackable.
    assert placeholder.returncode != 0 or "!data/diagnostics/.gitkeep" in placeholder.stdout

    assert _git(sandbox, "add", "-A").returncode == 0
    staged = _git(sandbox, "diff", "--cached", "--name-only").stdout.split()
    assert sorted(staged) == [".gitignore", "data/diagnostics/.gitkeep"], (
        "only the placeholder may be stageable, never an artifact"
    )


def test_tribunal_ask_response_schema_has_no_diagnostic_fields():
    fields = set(TribunalAskResponse.model_fields.keys())
    assert "diagnostics" not in fields
    assert "diagnostic_path" not in fields
    assert "draft_text" not in fields


def test_diagnostics_remain_opt_in_and_blocked_in_production(monkeypatch, tmp_path):
    target = tmp_path / "diagnostics"
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(target))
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
    assert not target.exists(), "a blocked write must not even create the directory"


def test_shared_fixture_pins_diagnostics_directory_to_isolated_storage(tmp_path):
    """Ordinary tests never resolve the real diagnostics directory."""
    resolved = get_settings().resolve_path(get_settings().diagnostics_directory)
    assert resolved == tmp_path / "diagnostics"
    assert not resolved.exists()
    real = (ROOT / "data" / "diagnostics").resolve()
    assert real != resolved.resolve() and real not in resolved.resolve().parents


def test_process_environment_overrides_a_developer_dotenv_for_diagnostics(tmp_path):
    """A dotenv that targets the real directory and enables diagnostics cannot redirect
    the pinned directory, because process environment variables take precedence."""
    from hallucination_tribunal.core.config import Settings

    real = ROOT / "data" / "diagnostics"
    dotenv = tmp_path / "developer.env"
    dotenv.write_text(
        f"DIAGNOSTICS_DIRECTORY={real}\nTRIBUNAL_DEV_DIAGNOSTICS=true\nAPP_ENV=development\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=str(dotenv))
    assert settings.diagnostics_directory == str(tmp_path / "diagnostics")
