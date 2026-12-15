"""RH2-02: diagnostic filesystem security (POSIX primitives required)."""

from __future__ import annotations

import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from hallucination_tribunal.constants.diagnostics import (
    DIAGNOSTIC_ARTIFACT_NAME_PATTERN,
    DIAGNOSTIC_DEPLOYMENT_INDICATORS,
    DIAGNOSTIC_MAX_CREATE_ATTEMPTS,
)
from hallucination_tribunal.core.config import Settings, get_settings
from hallucination_tribunal.models.domain import Claim, ValidationWarning
from hallucination_tribunal.tribunal import diagnostics as diag
from hallucination_tribunal.tribunal.claim_extraction import (
    _record_rejected_claim_diagnostic,
)

pytestmark = pytest.mark.skipif(
    not diag.file_diagnostics_supported(),
    reason="Secure POSIX filesystem primitives are required for raw diagnostics",
)

EXPECTED_KEYS = {
    "extraction": {
        "correlation_id",
        "prompt_name",
        "provider",
        "model",
        "draft_text",
        "extraction_response",
        "validation_outcome",
        "warning_codes",
        "parse_error",
    },
    "rejected_claim": {
        "correlation_id",
        "stage",
        "claim_id",
        "claim_text",
        "extracted_from_sentence",
        "rejection_reason",
        "extraction_attempt",
        "semantic_status",
        "semantic_rationale",
    },
    "semantic": {
        "correlation_id",
        "stage",
        "revision_attempt",
        "revised_answer",
        "extracted_assertions",
        "revised_claim_ids",
        "candidate_docket_associations",
        "submitted_primary_associations",
        "submitted_evidence_identifiers",
        "semantic_outcomes",
        "mechanical_ok",
        "mechanical_problems",
        "mechanical_warning_codes",
    },
}
PREFIXES = {
    "extraction": "revision_extract_",
    "rejected_claim": "rejected_claim_",
    "semantic": "revision_semantic_",
}
SECRET = "RAW_SECRET_CONTENT_9F3A"


def _extraction(extraction_response=None):
    return diag.record_revision_extraction_diagnostic(
        correlation_id="rh2-fs",
        prompt_name="revision_claim_extraction",
        provider="test",
        model="test",
        draft_text=SECRET,
        extraction_response={"claims": []} if extraction_response is None else extraction_response,
    )


def _rejected():
    return diag.record_rejected_claim_diagnostic(
        stage="claim_extraction",
        claim_id="c1",
        claim_text=SECRET,
        extracted_from_sentence="sentence",
        rejection_reason="test",
        extraction_attempt="initial",
    )


def _semantic():
    return diag.record_revision_semantic_diagnostic(
        correlation_id="rh2-fs",
        revision_attempt="initial",
        revised_answer=SECRET,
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


@pytest.fixture
def diag_dir(tmp_path, monkeypatch) -> Path:
    for name in DIAGNOSTIC_DEPLOYMENT_INDICATORS:
        monkeypatch.delenv(name, raising=False)
    target = tmp_path / "diagnostics"
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(target))
    diag._logged_causes.clear()
    get_settings.cache_clear()
    yield target
    diag._logged_causes.clear()
    get_settings.cache_clear()


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _make_private(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


# --- Successful writes -------------------------------------------------------------------


@pytest.mark.parametrize("writer", sorted(WRITERS))
def test_authorized_write_creates_private_directory_and_owner_only_file(diag_dir, writer):
    path = WRITERS[writer]()
    assert path is not None and path.parent == diag_dir.resolve()
    assert path.name.startswith(PREFIXES[writer])
    assert _mode(diag_dir) == 0o700
    assert _mode(path) == 0o600
    body = json.loads(path.read_text(encoding="utf-8"))
    assert set(body) == EXPECTED_KEYS[writer]
    assert SECRET in path.read_text(encoding="utf-8")


def test_artifact_names_match_the_strict_pattern(diag_dir):
    import re

    names = [WRITERS[name]().name for name in sorted(WRITERS)]
    assert all(re.fullmatch(DIAGNOSTIC_ARTIFACT_NAME_PATTERN, name) for name in names)


def test_extraction_artifact_names_are_unique_within_one_millisecond(diag_dir, monkeypatch):
    monkeypatch.setattr(diag.time, "time", lambda: 1_700_000_000.123)
    paths = {_extraction() for _ in range(10)}
    assert len(paths) == 10


# --- Existing directories: validate, never modify --------------------------------------------


def test_existing_private_directory_is_used_without_modification(diag_dir):
    _make_private(diag_dir)
    before = diag_dir.stat()
    assert _extraction() is not None
    assert _mode(diag_dir) == 0o700
    assert diag_dir.stat().st_uid == before.st_uid


@pytest.mark.parametrize("mode", [0o755, 0o750, 0o770, 0o707, 0o777])
def test_existing_directory_accessible_to_others_is_refused_and_not_changed(diag_dir, mode):
    diag_dir.mkdir()
    diag_dir.chmod(mode)
    with pytest.raises(diag.DiagnosticStorageError) as error:
        _extraction()
    assert "chmod 700" in str(error.value)
    assert _mode(diag_dir) == mode, "permissions must never be changed implicitly"
    assert list(diag_dir.iterdir()) == []


@pytest.mark.parametrize("writer", sorted(WRITERS))
def test_every_writer_refuses_an_insecure_existing_directory(diag_dir, writer):
    diag_dir.mkdir()
    diag_dir.chmod(0o755)
    with pytest.raises(diag.DiagnosticStorageError):
        WRITERS[writer]()
    assert list(diag_dir.iterdir()) == []


def test_directory_swapped_for_an_insecure_one_after_the_path_check_is_refused(
    diag_dir, monkeypatch
):
    """The descriptor that is actually used is re-validated, and it is closed on refusal."""
    _make_private(diag_dir)
    real_check = diag._check_directory_privacy
    calls: list[int] = []

    def check_then_refuse(info, root):
        calls.append(1)
        if len(calls) == 2:
            raise diag.DiagnosticStorageError("swapped")
        real_check(info, root)

    closed: list[int] = []
    real_close = os.close
    monkeypatch.setattr(diag, "_check_directory_privacy", check_then_refuse)
    monkeypatch.setattr(diag.os, "close", lambda fd: (closed.append(fd), real_close(fd))[1])
    with pytest.raises(diag.DiagnosticStorageError, match="swapped"):
        _extraction()
    assert len(calls) == 2 and len(closed) == 1
    assert list(diag_dir.iterdir()) == []


def test_directory_owned_by_another_user_is_refused(diag_dir, monkeypatch):
    _make_private(diag_dir)
    other_uid = os.geteuid() + 1
    monkeypatch.setattr(diag.os, "geteuid", lambda: other_uid)
    with pytest.raises(diag.DiagnosticStorageError, match="not owned"):
        _extraction()
    assert list(diag_dir.iterdir()) == []


def test_existing_artifacts_are_preserved_when_writing(diag_dir):
    _make_private(diag_dir)
    existing = diag_dir / "revision_extract_old_1700000000000_deadbeef.json"
    existing.write_text('{"keep": true}', encoding="utf-8")
    existing.chmod(0o644)
    assert _extraction() is not None
    assert existing.read_text(encoding="utf-8") == '{"keep": true}'
    assert _mode(existing) == 0o644, "existing files are never modified or re-permissioned"


def test_path_that_is_a_file_is_rejected(diag_dir):
    diag_dir.write_text("not a directory", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        _extraction()


def test_symlinked_root_is_resolved_and_validated(tmp_path, monkeypatch, diag_dir):
    real = _make_private(tmp_path / "real")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(link))
    get_settings.cache_clear()
    path = _extraction()
    assert path is not None and path.parent == real.resolve()


def test_symlinked_root_to_an_insecure_directory_is_refused(tmp_path, monkeypatch, diag_dir):
    real = tmp_path / "real"
    real.mkdir()
    real.chmod(0o755)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(link))
    get_settings.cache_clear()
    with pytest.raises(diag.DiagnosticStorageError):
        _extraction()
    assert list(real.iterdir()) == []


# --- Containment: path-aware, not string-prefix -------------------------------------------


def test_is_within_is_path_aware_not_a_string_prefix():
    root = Path("/data/diag")
    assert diag._is_within(root, root / "a.json")
    assert diag._is_within(root, root / "sub" / "a.json")
    assert diag._is_within(root, root)
    assert not diag._is_within(root, Path("/data/diag-evil/a.json"))
    assert not diag._is_within(root, Path("/data/diagnostics/a.json"))
    assert not diag._is_within(root, Path("/data/a.json"))
    assert str(Path("/data/diag-evil/a.json")).startswith(str(root)), (
        "the former string-prefix check would have accepted the sibling path"
    )


@pytest.mark.parametrize(
    "name",
    [
        "../revision_extract_x_1_abcdef12.json",
        "/etc/revision_extract_x_1_abcdef12.json",
        "sub/revision_extract_x_1_abcdef12.json",
        "revision_extract_x_1_abcdef12.json.bak",
        "revision_extract_../x_1_abcdef12.json",
        "revision_extract__1_abcdef12.json",
        "revision_extract_x_1_ABCDEF12.json",
        "other_x_1_abcdef12.json",
        "..",
        "",
        "revision_extract_x\\y_1_abcdef12.json",
    ],
)
def test_names_that_are_not_a_single_well_formed_file_name_are_rejected(tmp_path, name):
    with pytest.raises(ValueError):
        diag._require_contained(tmp_path.resolve(), name)


def test_valid_name_is_accepted(tmp_path):
    diag._require_contained(tmp_path.resolve(), "revision_extract_abc-1_1700000000000_abcdef12.json")


def test_correlation_ids_cannot_traverse(diag_dir, monkeypatch):
    path = diag.record_revision_extraction_diagnostic(
        correlation_id="../../../../etc/passwd",
        prompt_name="p",
        provider="t",
        model="m",
        draft_text="x",
        extraction_response={},
    )
    assert path is not None and path.parent == diag_dir.resolve()
    assert ".." not in path.name and "/" not in path.name


def test_sibling_prefix_directory_is_never_written(tmp_path, diag_dir):
    sibling = tmp_path / "diagnostics-evil"
    sibling.mkdir()
    assert _extraction().parent == diag_dir.resolve()
    assert list(sibling.iterdir()) == []


# --- Symlinks and pre-existing targets ---------------------------------------------------------


class _FixedUuid:
    def __init__(self, value: str):
        self.hex = value + "0" * (32 - len(value))


def _fix_name(monkeypatch, *suffixes: str):
    """Make artifact names predictable: fixed millisecond clock, scripted UUID suffixes."""
    monkeypatch.setattr(diag.time, "time", lambda: 1_700_000_000.0)
    queue = list(suffixes)
    monkeypatch.setattr(
        diag, "uuid4", lambda: _FixedUuid(queue.pop(0) if queue else "ffffffff")
    )
    return "revision_extract_rh2-fs_1700000000000_{}.json"


def test_symlink_at_target_name_pointing_outside_is_not_followed(tmp_path, diag_dir, monkeypatch):
    _make_private(diag_dir)
    template = _fix_name(monkeypatch, "aaaaaaaa")
    victim = tmp_path / "victim.txt"
    victim.write_text("VICTIM", encoding="utf-8")
    (diag_dir / template.format("aaaaaaaa")).symlink_to(victim)
    with pytest.raises(ValueError, match="escaped"):
        _extraction()
    assert victim.read_text(encoding="utf-8") == "VICTIM"


def test_dangling_symlink_at_target_name_is_not_created_through(tmp_path, diag_dir, monkeypatch):
    _make_private(diag_dir)
    template = _fix_name(monkeypatch, "aaaaaaaa")
    outside = tmp_path / "does-not-exist-yet.txt"
    (diag_dir / template.format("aaaaaaaa")).symlink_to(outside)
    with pytest.raises(ValueError, match="escaped"):
        _extraction()
    assert not outside.exists()


def test_symlink_inside_root_to_another_artifact_is_not_overwritten(diag_dir, monkeypatch):
    _make_private(diag_dir)
    template = _fix_name(monkeypatch, "aaaaaaaa", "bbbbbbbb")
    real = diag_dir / "revision_extract_orig_1_cccccccc.json"
    real.write_text("ORIGINAL", encoding="utf-8")
    (diag_dir / template.format("aaaaaaaa")).symlink_to(real)
    path = _extraction()
    assert real.read_text(encoding="utf-8") == "ORIGINAL"
    assert path is not None and path.name == template.format("bbbbbbbb")


def test_preexisting_target_file_is_never_overwritten_and_a_fresh_name_is_used(
    diag_dir, monkeypatch
):
    _make_private(diag_dir)
    template = _fix_name(monkeypatch, "aaaaaaaa", "bbbbbbbb")
    existing = diag_dir / template.format("aaaaaaaa")
    existing.write_text("PRESERVE", encoding="utf-8")
    path = _extraction()
    assert existing.read_text(encoding="utf-8") == "PRESERVE"
    assert path is not None and path.name == template.format("bbbbbbbb")


def test_exhausting_unique_name_attempts_fails_without_overwriting(diag_dir, monkeypatch):
    _make_private(diag_dir)
    template = _fix_name(monkeypatch, *(["aaaaaaaa"] * DIAGNOSTIC_MAX_CREATE_ATTEMPTS))
    existing = diag_dir / template.format("aaaaaaaa")
    existing.write_text("PRESERVE", encoding="utf-8")
    with pytest.raises(diag.DiagnosticStorageError, match="unique"):
        _extraction()
    assert existing.read_text(encoding="utf-8") == "PRESERVE"
    assert len(list(diag_dir.iterdir())) == 1


# --- Concurrency --------------------------------------------------------------------------------


def test_concurrent_writes_with_identical_correlation_and_clock_never_collide(
    diag_dir, monkeypatch
):
    monkeypatch.setattr(diag.time, "time", lambda: 1_700_000_000.0)
    workers = 24

    def write(_index: int) -> Path:
        return _extraction()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        paths = list(pool.map(write, range(workers)))
    assert len(set(paths)) == workers
    on_disk = sorted(diag_dir.iterdir())
    assert len(on_disk) == workers
    assert all(_mode(item) == 0o600 for item in on_disk)
    assert all(json.loads(item.read_text(encoding="utf-8"))["draft_text"] == SECRET for item in on_disk)
    assert _mode(diag_dir) == 0o700


def test_concurrent_first_writes_race_to_create_the_directory_safely(diag_dir):
    assert not diag_dir.exists()
    workers = 16

    def write(index: int) -> Path:
        return WRITERS[sorted(WRITERS)[index % 3]]()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        paths = list(pool.map(write, range(workers)))
    assert len({p.name for p in paths}) == workers
    assert _mode(diag_dir) == 0o700


# --- Write failures leave nothing behind ---------------------------------------------------------


def test_serialization_failure_creates_no_directory_or_file(diag_dir):
    circular: dict = {}
    circular["self"] = circular
    with pytest.raises(ValueError):
        _extraction(extraction_response=circular)
    assert not diag_dir.exists()


def test_failed_write_removes_the_partial_artifact(diag_dir, monkeypatch):
    class Boom:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def write(self, _body):
            raise OSError("disk full")

    real_fdopen = os.fdopen

    def fake_fdopen(fd, *args, **kwargs):
        real_fdopen(fd, *args, **kwargs).close()
        return Boom()

    monkeypatch.setattr(diag.os, "fdopen", fake_fdopen)
    with pytest.raises(OSError, match="disk full"):
        _extraction()
    assert list(diag_dir.iterdir()) == []


def test_fdopen_failure_closes_descriptor_and_removes_artifact(diag_dir, monkeypatch):
    def failing_fdopen(*_a, **_k):
        raise OSError("fdopen failed")

    monkeypatch.setattr(diag.os, "fdopen", failing_fdopen)
    with pytest.raises(OSError, match="fdopen failed"):
        _extraction()
    assert list(diag_dir.iterdir()) == []


def test_discard_ignores_missing_files(tmp_path):
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        diag._discard(fd, "does-not-exist.json")
    finally:
        os.close(fd)


# --- Platform support ----------------------------------------------------------------------------


@pytest.mark.parametrize("writer", sorted(WRITERS))
def test_platform_without_secure_primitives_disables_raw_file_diagnostics(
    diag_dir, monkeypatch, writer
):
    monkeypatch.setattr(diag, "file_diagnostics_supported", lambda: False)
    with capture_logs() as logs:
        assert WRITERS[writer]() is None
        assert WRITERS[writer]() is None
    assert not diag_dir.exists()
    unsupported = [e for e in logs if e["event"] == "tribunal_file_diagnostics_unsupported_platform"]
    assert len(unsupported) == 1, "limitation is logged once, not silently ignored"


@pytest.mark.parametrize("missing", ["O_NOFOLLOW", "O_DIRECTORY"])
def test_support_check_requires_each_primitive(monkeypatch, missing):
    assert diag.file_diagnostics_supported() is True
    monkeypatch.delattr(diag.os, missing)
    assert diag.file_diagnostics_supported() is False


def test_support_check_requires_descriptor_relative_operations(monkeypatch):
    monkeypatch.setattr(diag.os, "supports_dir_fd", set())
    assert diag.file_diagnostics_supported() is False


def test_support_check_requires_effective_user_id(monkeypatch):
    monkeypatch.delattr(diag.os, "geteuid")
    assert diag.file_diagnostics_supported() is False


def test_stage_events_remain_available_without_file_primitives(diag_dir, monkeypatch):
    monkeypatch.setattr(diag, "file_diagnostics_supported", lambda: False)
    with capture_logs() as logs:
        diag.record_stage_event(correlation_id="rh2-fs", stage="revision", latency_ms=1.0)
    assert [e for e in logs if e["event"] == "tribunal_stage_diagnostic"]


# --- Privacy: no raw content in logs ----------------------------------------------------------------


@pytest.mark.parametrize("writer", sorted(WRITERS))
def test_raw_content_and_absolute_paths_never_enter_console_logs(diag_dir, writer):
    with capture_logs() as logs:
        path = WRITERS[writer]()
    assert path is not None
    rendered = repr(logs)
    assert SECRET not in rendered
    assert str(diag_dir.resolve()) not in rendered
    assert str(diag_dir) not in rendered


# --- Failure isolation at each caller ---------------------------------------------------------------


@pytest.fixture
def insecure_dir(diag_dir) -> Path:
    diag_dir.mkdir()
    diag_dir.chmod(0o755)
    return diag_dir


@pytest.mark.asyncio
async def test_extraction_caller_isolates_a_storage_failure(insecure_dir):
    from hallucination_tribunal.tribunal.revision import extract_claims_from_revised_answer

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

    warnings: list[ValidationWarning] = []
    claims = (await extract_claims_from_revised_answer(
        "Approval is required.",
        call_llm=call_llm,
        correlation_id="33333333-3333-3333-3333-333333333333",
        collect_warnings=warnings,
    )).claims
    assert len(claims) == 1
    assert any(w.code == "DIAGNOSTICS_WRITE_FAILED" for w in warnings)
    assert list(insecure_dir.iterdir()) == []


def test_rejected_claim_caller_isolates_a_storage_failure(insecure_dir):
    claim = Claim(claim_id="c1", claim_text="Rejected claim", extracted_from_sentence="s")
    with capture_logs() as logs:
        assert (
            _record_rejected_claim_diagnostic(
                claim, rejection_reason="expansion", extraction_attempt="initial"
            )
            is None
        )
    failures = [e for e in logs if e["event"] == "tribunal_rejected_claim_diagnostic_write_failed"]
    assert failures and failures[0]["error_type"] == "DiagnosticStorageError"
    assert "Rejected claim" not in repr(logs)
    assert list(insecure_dir.iterdir()) == []


def test_semantic_caller_isolates_a_storage_failure(insecure_dir):
    from hallucination_tribunal.tribunal.revision import (
        RevisionValidationResult,
        _record_revision_semantic_diagnostic,
    )

    with capture_logs() as logs:
        _record_revision_semantic_diagnostic(
            revised_answer=SECRET,
            factual_claims=[],
            extracted_claims=[],
            docket_claims=[],
            raw_payload={"assessments": []},
            result=RevisionValidationResult(ok=True, factual_claims=[]),
        )
    failures = [
        e for e in logs if e["event"] == "tribunal_revision_semantic_diagnostic_write_failed"
    ]
    assert failures and failures[0]["error_type"] == "DiagnosticStorageError"
    assert SECRET not in repr(logs)
    assert list(insecure_dir.iterdir()) == []


def test_default_settings_use_the_repository_diagnostics_directory(monkeypatch):
    # The shared fixture pins DIAGNOSTICS_DIRECTORY to a temporary path; remove it so the
    # declared default is observed. This test only reads the setting and writes nothing.
    monkeypatch.delenv("DIAGNOSTICS_DIRECTORY", raising=False)
    settings = Settings(_env_file=None)
    assert settings.diagnostics_directory == "./data/diagnostics"
