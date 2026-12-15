"""RH3.1: the production image installs from uv.lock and the build context excludes local state.

These checks read repository files only. They do not need Docker and they do not
replace a real image build; see docs/deployment.md for the container verification record.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path, PurePosixPath

import pytest

API_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = API_ROOT.parent.parent
DOCKERFILE = API_ROOT / "Dockerfile"
DOCKERIGNORE = API_ROOT / ".dockerignore"


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a .dockerignore pattern (Go filepath.Match plus '**') to a regex."""
    pattern = pattern.lstrip("/")
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def _ignore_rules() -> list[re.Pattern[str]]:
    lines = [line.strip() for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()]
    patterns = [line for line in lines if line and not line.startswith("#")]
    assert not any(p.startswith("!") for p in patterns), "no re-inclusion rules expected"
    return [_pattern_to_regex(p) for p in patterns]


def _is_excluded(path: str) -> bool:
    """A path is excluded if it, or any parent directory, matches a pattern."""
    parts = PurePosixPath(path).parts
    prefixes = ["/".join(parts[: n + 1]) for n in range(len(parts))]
    return any(rule.match(prefix) for rule in _ignore_rules() for prefix in prefixes)


def _dockerfile() -> str:
    return DOCKERFILE.read_text(encoding="utf-8")


def test_dockerfile_installs_runtime_dependencies_from_the_lock_with_hashes():
    text = _dockerfile()
    assert "COPY pyproject.toml uv.lock README.md ./" in text
    assert "uv export --locked --no-dev --no-emit-project" in text
    assert "--require-hashes --no-deps -r /tmp/requirements.txt" in text
    assert "--no-hashes" not in text


def test_dockerfile_never_resolves_dependencies_from_pyproject_ranges():
    install_lines = [
        line for line in _dockerfile().splitlines() if "uv pip install" in line
    ]
    assert install_lines
    for line in install_lines:
        assert "--no-deps" in line, f"unlocked resolution: {line.strip()}"
    assert "download.pytorch.org" not in _dockerfile()
    assert 'pip install --system -e ".[local-embeddings]"' not in _dockerfile()


def test_dockerfile_pins_uv_to_the_version_that_wrote_the_lock():
    match = re.search(r"^ARG UV_VERSION=(\d+\.\d+\.\d+)$", _dockerfile(), re.MULTILINE)
    assert match, "uv must be pinned to an exact version"
    lock = tomllib.loads((API_ROOT / "uv.lock").read_text(encoding="utf-8"))
    assert lock["revision"] == 5, "re-verify the pinned uv version when the lock revision changes"
    assert 'pip install --no-cache-dir "uv==${UV_VERSION}"' in _dockerfile()


def test_local_embeddings_path_uses_the_locked_extra_and_rejects_other_values():
    text = _dockerfile()
    assert 'ARG INSTALL_LOCAL_EMBEDDINGS=0' in text
    assert '1) EXTRA="--extra local-embeddings"' in text
    assert "must be 0 or 1" in text


def test_tokenizer_cache_is_populated_at_build_time_from_the_locked_package():
    text = _dockerfile()
    assert "ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache" in text
    populate = "tiktoken.get_encoding('cl100k_base')"
    assert populate in text
    # The cache is populated after the locked dependencies (tiktoken) are installed and
    # before the application source is copied, and it adds no dependency install.
    install = text.index("--require-hashes --no-deps -r /tmp/requirements.txt")
    cache = text.index(populate)
    assert install < cache < text.index("COPY src ./src")
    assert 'chmod -R a+rX "$TIKTOKEN_CACHE_DIR"' in text
    assert "pip install tiktoken" not in text and "uv pip install tiktoken" not in text


def test_tokenizer_cache_is_outside_persistent_application_storage():
    match = re.search(r"^ENV TIKTOKEN_CACHE_DIR=(\S+)$", _dockerfile(), re.MULTILINE)
    assert match
    cache_dir = PurePosixPath(match.group(1))
    assert cache_dir.is_absolute()
    for protected in (PurePosixPath("/app"), PurePosixPath("/data")):
        assert protected != cache_dir and protected not in cache_dir.parents


def test_chunker_encoding_matches_the_one_the_image_prefetches():
    chunker = (
        API_ROOT / "src" / "hallucination_tribunal" / "documents" / "chunker.py"
    ).read_text(encoding="utf-8")
    assert 'tiktoken.get_encoding("cl100k_base")' in chunker


def test_dockerfile_preserves_runtime_contract():
    text = _dockerfile()
    assert text.startswith("FROM python:3.12-slim")
    assert "ENV PYTHONPATH=/app/src" in text
    assert "ENV APP_ENV=production" in text
    assert "EXPOSE 8000" in text
    assert "curl -f http://localhost:8000/health" in text
    assert (
        'CMD ["uvicorn", "hallucination_tribunal.main:app", "--host", "0.0.0.0", '
        '"--port", "8000"]' in text
    )
    assert "TRIBUNAL_DEV_DIAGNOSTICS" not in text


def test_copied_paths_exist_and_are_not_excluded_from_the_context():
    sources = []
    for line in _dockerfile().splitlines():
        if line.startswith("COPY "):
            *srcs, _dest = line.split()[1:]
            sources.extend(srcs)
    assert {"pyproject.toml", "uv.lock", "README.md", "src"} <= set(sources)
    for source in sources:
        assert (API_ROOT / source).exists(), source
        assert not _is_excluded(source), f"{source} is excluded by .dockerignore"


@pytest.mark.parametrize(
    "path",
    [
        "src/hallucination_tribunal/main.py",
        "src/hallucination_tribunal/tribunal/diagnostics.py",
        "src/hallucination_tribunal/constants/diagnostics.py",
        "src/hallucination_tribunal/prompts/judge.yaml",
        "src/hallucination_tribunal/evaluations/bundled_test_cases.json",
        "src/hallucination_tribunal/live_eval/fixtures/cases.json",
        "pyproject.toml",
        "uv.lock",
        "README.md",
    ],
)
def test_required_runtime_assets_remain_in_the_context(path):
    assert (API_ROOT / path).exists()
    assert not _is_excluded(path)


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        ".env.production",
        "src/.env",
        "server.pem",
        "src/keys/private.key",
        "credentials.json",
        ".netrc",
        "data/tribunal.db",
        "data/diagnostics/revision_extract_x_1_deadbeef.json",
        "data/chroma/chroma.sqlite3",
        "diagnostics/revision_extract_x_1_deadbeef.json",
        "uploads/policy.pdf",
        "tribunal.db",
        "tribunal.db-wal",
        "tribunal.db-shm",
        ".venv/lib/python3.12/site-packages/x.py",
        ".venv-intel-backup/bin/python",
        "src/hallucination_tribunal/__pycache__/main.cpython-312.pyc",
        ".pytest_cache/v/cache/lastfailed",
        ".ruff_cache/CACHEDIR.TAG",
        ".coverage",
        ".coverage.host.123",
        "htmlcov/index.html",
        "coverage.xml",
        "tests/test_api.py",
        ".git/config",
        ".DS_Store",
    ],
)
def test_sensitive_or_unneeded_local_content_is_excluded(path):
    assert _is_excluded(path), f"{path} would be sent to the Docker daemon"


def test_dockerignore_applies_to_every_repository_defined_build_context():
    """The ignore file sits at the root of ./apps/api, the context for all API builds."""
    render = (REPO_ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "dockerContext: ./apps/api" in render
    assert "dockerfilePath: ./apps/api/Dockerfile" in render
    for name in ("docker-compose.yml", "docker-compose.prod.yml"):
        compose = (REPO_ROOT / name).read_text(encoding="utf-8")
        api_block = compose[compose.index("  api:") :]
        assert "context: ./apps/api" in api_block.split("\n\n")[0], name
    assert DOCKERIGNORE.parent == DOCKERFILE.parent
