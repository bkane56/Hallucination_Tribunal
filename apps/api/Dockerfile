FROM python:3.12-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl \
    && rm -rf /var/lib/apt/lists/*

# uv is pinned to the version that generated uv.lock (lockfile revision 5).
ARG UV_VERSION=0.13.13
RUN pip install --no-cache-dir "uv==${UV_VERSION}"

# Runtime dependencies come from uv.lock only: export the locked set (hashes included,
# project and dev extra excluded) and install exactly that, with no further resolution.
COPY pyproject.toml uv.lock README.md ./

# Production (Render) defaults to OpenAI embeddings, so torch and sentence-transformers
# are skipped. Set INSTALL_LOCAL_EMBEDDINGS=1 for local Docker stacks that use
# EMBEDDING_PROVIDER=local. That path installs the locked local-embeddings extra, which
# resolves the default PyPI torch build (large on Linux, includes CUDA libraries).
ARG INSTALL_LOCAL_EMBEDDINGS=0
RUN case "$INSTALL_LOCAL_EMBEDDINGS" in \
      0) EXTRA="" ;; \
      1) EXTRA="--extra local-embeddings" ;; \
      *) echo "INSTALL_LOCAL_EMBEDDINGS must be 0 or 1" >&2; exit 1 ;; \
    esac \
    && uv export --locked --no-dev --no-emit-project $EXTRA -o /tmp/requirements.txt \
    && uv pip install --system --no-cache --require-hashes --no-deps -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# The chunker loads the cl100k_base encoding when the application module is imported.
# Populate tiktoken's cache at build time, using the locked tiktoken package, so a fresh
# container starts without outbound network access. tiktoken verifies the downloaded file
# against the SHA-256 hash it ships for this encoding. The cache is image-resident and
# separate from the persistent application data directory.
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache
RUN mkdir -p "$TIKTOKEN_CACHE_DIR" \
    && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" \
    && chmod -R a+rX "$TIKTOKEN_CACHE_DIR"

# The application itself: its dependencies were installed above and are not re-resolved.
COPY src ./src
RUN uv pip install --system --no-cache --no-deps -e .

ENV PYTHONPATH=/app/src
ENV APP_ENV=production

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["uvicorn", "hallucination_tribunal.main:app", "--host", "0.0.0.0", "--port", "8000"]
