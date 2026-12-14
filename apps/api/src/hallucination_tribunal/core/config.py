"""Application configuration from environment variables."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from hallucination_tribunal.constants.tribunal import (
    DEFAULT_TRIBUNAL_INDEPENDENT_RETRIEVAL,
)


def _api_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _monorepo_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "data").is_dir() and (parent / "apps" / "api").is_dir():
            return parent
    return None


def _env_files() -> tuple[str, ...]:
    """Load .env from monorepo root first, then api package root."""
    api_root = _api_root()
    mono = _monorepo_root()
    if mono is not None:
        return (str(mono / ".env"), str(api_root / ".env"), ".env")
    return (str(api_root / ".env"), ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    frontend_url: str = "http://localhost:3000"
    cors_allowed_origins: str = ""
    api_root_path: str = ""
    storage_root: str = ""

    llm_provider: Literal["ollama", "openai"] = "openai"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"
    ollama_embedding_model: str = "nomic-embed-text"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    embedding_provider: Literal["local", "ollama", "openai"] = "openai"
    local_embedding_model: str = "all-MiniLM-L6-v2"
    openai_embedding_model: str = "text-embedding-3-small"

    vector_db_provider: Literal["chromadb"] = "chromadb"
    chroma_persist_directory: str = "./data/chroma"
    sqlite_database_path: str = "./data/tribunal.db"

    max_upload_size_mb: int = 25
    chunk_size: int = 900
    chunk_overlap: int = 150
    embedding_batch_size: int = 16
    ollama_embedding_timeout: float = 90.0
    ollama_llm_timeout: float = 180.0
    ollama_keep_alive: str = "10m"
    top_k_default: int = 6
    retrieval_mode: Literal["vector", "hybrid"] = "hybrid"

    log_level: str = "info"
    upload_directory: str = Field(default="./data/uploads")
    seed_directory: str = Field(default="./data/seed")
    evals_directory: str = Field(default="./data/evals")
    diagnostics_directory: str = Field(default="./data/diagnostics")

    # V2: independent Prosecutor/Judge retrieval. Default false until Phases B+C+D pass.
    tribunal_independent_retrieval: bool = DEFAULT_TRIBUNAL_INDEPENDENT_RETRIEVAL

    # Local development diagnostics only. The flag alone cannot enable them: the
    # fail-closed policy in tribunal.diagnostics.authorize_diagnostics also requires an
    # explicitly provided APP_ENV of development or local and no deployment indicator
    # variable in the process environment.
    tribunal_dev_diagnostics: bool = False

    # E.4.4: revision evidence budgets (aligned with ingestion chunk_size).
    # None means use chunk_size / MAX_EVIDENCE_CHARS_PER_AGENT defaults at runtime.
    revision_max_chunk_chars: int | None = None
    revision_max_total_chars: int | None = None

    @model_validator(mode="after")
    def apply_platform_defaults(self) -> "Settings":
        if os.getenv("VERCEL") and not self.storage_root.strip():
            self.storage_root = "/tmp/hallucination-tribunal"
        if os.getenv("VERCEL") and not self.api_root_path.strip():
            self.api_root_path = os.getenv("API_ROOT_PATH", "/server")
        return self

    @model_validator(mode="after")
    def require_openai_api_key(self) -> "Settings":
        uses_openai = self.llm_provider == "openai" or self.embedding_provider == "openai"
        if uses_openai and not self.openai_api_key.strip():
            raise ValueError(
                "OPENAI_API_KEY is required when LLM_PROVIDER or EMBEDDING_PROVIDER is openai"
            )
        return self

    @model_validator(mode="after")
    def validate_revision_evidence_budgets(self) -> "Settings":
        """Fail closed on incompatible or unbounded revision evidence settings."""
        from hallucination_tribunal.constants.tribunal import (
            MAX_EVIDENCE_CHARS_PER_AGENT,
        )

        per_chunk = (
            self.revision_max_chunk_chars
            if self.revision_max_chunk_chars is not None
            else self.chunk_size
        )
        total = (
            self.revision_max_total_chars
            if self.revision_max_total_chars is not None
            else MAX_EVIDENCE_CHARS_PER_AGENT
        )
        if per_chunk <= 0:
            raise ValueError(
                f"revision_max_chunk_chars must be positive; got {per_chunk}"
            )
        if total <= 0:
            raise ValueError(
                f"revision_max_total_chars must be positive; got {total}"
            )
        if per_chunk < self.chunk_size:
            raise ValueError(
                "revision_max_chunk_chars "
                f"({per_chunk}) must be >= chunk_size ({self.chunk_size}) "
                "so standard ingestion chunks remain eligible for full revision "
                "evidence supply without forced truncation"
            )
        if per_chunk > total:
            raise ValueError(
                "revision_max_chunk_chars "
                f"({per_chunk}) cannot exceed revision_max_total_chars ({total})"
            )
        return self

    @property
    def is_serverless(self) -> bool:
        return bool(
            os.getenv("VERCEL")
            or os.getenv("VERCEL_ENV")
            or os.getenv("VERCEL_REGION")
        )

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def cors_origins(self) -> list[str]:
        origins = {self.frontend_url.strip(), "http://localhost:3000"}
        if self.cors_allowed_origins.strip():
            origins.update(
                origin.strip()
                for origin in self.cors_allowed_origins.split(",")
                if origin.strip()
            )
        return sorted(origins)

    @property
    def project_root(self) -> Path:
        mono = _monorepo_root()
        if mono is not None:
            return mono
        return _api_root()

    def resolve_path(self, path: str) -> Path:
        p = Path(path)
        if p.is_absolute():
            return p
        if self.storage_root.strip():
            root = Path(self.storage_root)
            if path.startswith("./data/"):
                remainder = path.removeprefix("./data/").lstrip("/")
                return root / remainder if remainder else root
            if path == "./data":
                return root
        return self.project_root / path

    def ensure_data_directories(self) -> list[Path]:
        paths = [
            self.resolve_path(self.upload_directory),
            self.resolve_path(self.seed_directory),
            self.resolve_path(self.evals_directory),
        ]
        if not self.is_serverless:
            paths.insert(0, self.resolve_path(self.chroma_persist_directory))
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)
        return paths


@lru_cache
def get_settings() -> Settings:
    return Settings()
