# Deployment Guide

Production uses a **split deploy**: FastAPI on **Render**, Next.js UI on **Vercel**, with **OpenAI** for LLM and embeddings by default.

| Service | Host | URL |
|---|---|---|
| Web UI | Vercel | `https://your-app.vercel.app` |
| API | Render (Docker) | `https://your-api.onrender.com` |
| LLM + embeddings | OpenAI API | Configured via `OPENAI_API_KEY` on Render |

```text
Browser → your-app.vercel.app (Next.js)
              │
              └── HTTPS → your-api.onrender.com (FastAPI)
                            │
                            └── HTTPS → api.openai.com (LLM + embeddings)
```

---

## Prerequisites

- GitHub repo connected to Render and Vercel
- [OpenAI API key](https://platform.openai.com/api-keys) for production LLM and embeddings
- [Vercel CLI](https://vercel.com/docs/cli) for UI deploys (optional)

---

## Step 1: Deploy API on Render

### Option A: Blueprint (`render.yaml`)

1. In Render → **New** → **Blueprint** → connect `Hallucination_Tribunal`.
2. Set `OPENAI_API_KEY`, `FRONTEND_URL`, and `CORS_ALLOWED_ORIGINS` when prompted.
3. Confirm disk mount at `/app/data` (1 GB).
4. `render.yaml` sets `TRIBUNAL_INDEPENDENT_RETRIEVAL=true`. Set it to `false` only to run the supported shared-retrieval mode (see Rollback levers).

### Option B: Manual Web Service

| Setting | Value |
|---|---|
| **Root Directory** | `apps/api` |
| **Dockerfile Path** | `Dockerfile` |
| **Health check** | `/health` |
| **Disk mount** | `/app/data` (1 GB+) |

Copy environment variables from [`.env.render.example`](../.env.render.example).

### Smoke test

```bash
curl https://your-api.onrender.com/health
curl https://your-api.onrender.com/health/ready
```

`/health/ready` reports provider configuration and directory readiness. When using Ollama, it also reports `ollama_reachable`. Both endpoints report the application version (`2.0.3`).

---

## Step 2: Deploy UI on Vercel

1. Import the repo at [vercel.com/new](https://vercel.com/new).
2. **Root Directory** = repository root.
3. Add environment variable:

| Variable | Value |
|---|---|
| `NEXT_PUBLIC_BACKEND_URL` | `https://your-api.onrender.com` (no trailing slash) |

Copy from [`.env.vercel.example`](../.env.vercel.example).

**Do not set** `OLLAMA_*` or `OPENAI_*` on Vercel. Those belong on the Render API only.

```bash
vercel login
vercel link
./scripts/deploy.sh vercel
```

---

## Step 3: End-to-end test

1. Open your Vercel URL
2. **Corpus** → import sample documents
3. **Tribunal** → ask a question
4. Confirm Witness → Prosecutor → Judge completes

---

## Local development

```bash
cp .env.example .env
# Set OPENAI_API_KEY in .env
# Backend
cd apps/api && uv sync --extra dev && uv run uvicorn hallucination_tribunal.main:app --reload --port 8000
# Frontend
cd apps/web && yarn install && yarn dev
```

### Local Docker (API + web)

```bash
docker compose up --build
```

### Local Docker with Ollama (optional)

```bash
# Set LLM_PROVIDER=ollama and EMBEDDING_PROVIDER=ollama in .env
docker compose --profile ollama up --build
```

The API service uses `OLLAMA_BASE_URL=http://ollama:11434` inside Docker Compose so it can reach the Ollama container.

For a self-hosted API + Ollama stack without the web container:

```bash
./scripts/deploy.sh api
```

See [`docker-compose.prod.yml`](../docker-compose.prod.yml).

---

## Self-hosted / private LLM (Ollama)

To keep document text and inference off hosted APIs, set on the Render API (or local `.env`):

```bash
LLM_PROVIDER=ollama
EMBEDDING_PROVIDER=ollama
OLLAMA_BASE_URL=http://consultationAI:11434   # Render private service hostname
OLLAMA_MODEL=llama3.2:1b
OLLAMA_EMBEDDING_MODEL=nomic-embed-text
```

On Render, run a private Ollama service in the **same region** as the API and point `OLLAMA_BASE_URL` at its internal hostname. See [docs/privacy-and-security.md](privacy-and-security.md) for data-flow implications.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Render build: `COPY src` not found | Set **Root Directory** to `apps/api` or use `dockerContext` in `render.yaml` |
| `OPENAI_API_KEY is required` on startup | Set `OPENAI_API_KEY` on Render when `LLM_PROVIDER` or `EMBEDDING_PROVIDER` is `openai` |
| `ollama_reachable: false` on `/health/ready` | Only applies when a provider is `ollama`; check hostname and network |
| CORS errors in browser | Set `FRONTEND_URL` and `CORS_ALLOWED_ORIGINS` on Render API |
| UI calls `localhost:8000` in prod | Set `NEXT_PUBLIC_BACKEND_URL` on Vercel, redeploy |
| Build fails: framework set to "services", no services declared | Ensure root `vercel.json` declares the `web` service (see below), or switch Vercel **Root Directory** to `apps/web` and **Framework** to Next.js |
| Evaluations fail: no test cases | Bundled cases seed on startup; confirm `/app/data/evals` on Render disk |
| Free tier cold start ~50s | First request after idle wakes the Render instance |
| Uploads vanish on Render | Attach disk at `/app/data` and set data path env vars |

---

## Legacy: Vercel all-in-one (serverless API)

The repo previously deployed web + API together via Vercel Services (`/server/*`). That path is deprecated. See [docs/legacy-vercel-deploy.md](legacy-vercel-deploy.md).

For local experimentation, run the API separately and set `NEXT_PUBLIC_BACKEND_URL`.

---

## Production dependency reproducibility

Status (RH3.1): **correction implemented; linux/amd64 container verification passed on the default image (emulated amd64 on an arm64 host), including offline startup, with the gaps listed below.** The change was independently reviewed and accepted by the owner as part of RH3.1. GitHub Actions acceptance of lockfile revision 5 is reported separately after the push.

### Finding

- `render.yaml` declares `runtime: docker`, `dockerfilePath: ./apps/api/Dockerfile` and `dockerContext: ./apps/api`. The manual-service option above (Root Directory `apps/api`, Dockerfile Path `Dockerfile`) resolves to the same file. `docker-compose.yml` and `docker-compose.prod.yml` also build the API from context `./apps/api`. The Dockerfile is the repository-defined production build path for the API.
- Before RH3.1 it copied `pyproject.toml`, `README.md` and `src` but not `uv.lock`, and ran `uv pip install --system -e .` with an unpinned uv. Production dependencies were resolved from the ranges in `pyproject.toml` at build time. CI installs from `uv.lock`, so the tested and deployed sets could differ. Measured drift on the day of RH3: resolving the ranges gave 100 packages against 102 locked, and 85 differed in version or presence, including 12 major-version differences (for example `openai` 2.41.0 locked versus 3.69.0, `pypdf` 6.13.1 versus 7.4.0, and `fastapi` 0.136.3 versus 0.168.1).
- Requires external owner confirmation (not verifiable from the repository): that the live Render service actually builds `apps/api/Dockerfile` from this repository (blueprint or manual service), its branch, its build arguments, and that its architecture is linux/amd64.

### Change (selected approach: hashed export, not `uv sync`)

`apps/api/Dockerfile` now: pins uv to `0.13.13` (the version that wrote `uv.lock` revision 5), copies `pyproject.toml`, `uv.lock` and `README.md`, runs `uv export --locked --no-dev --no-emit-project` and installs that export with `uv pip install --system --require-hashes --no-deps`, then copies `src` and installs the project with `--no-deps -e .`.

Why export rather than `uv sync --locked`: `uv sync` creates a project virtual environment at `/app/.venv`, which would change `PATH`, the `CMD`, and the system-wide install layout that `PYTHONPATH=/app/src`, the health check and the start command rely on. The export keeps the existing system install, the runtime layout and the start command, and `--require-hashes` verifies every wheel against the lock. `--locked` fails the build if `uv.lock` is stale. The `dev` extra (pytest, ruff) is not selected, so development packages are excluded.

Optional local embeddings: `INSTALL_LOCAL_EMBEDDINGS=1` now installs the locked `local-embeddings` extra through the same hashed export. The previous unlocked branch (CPU `torch` from the PyTorch index, then an unresolved `-e ".[local-embeddings]"`) is removed because it could introduce unlocked or conflicting packages. Consequence: on Linux the lock selects the default PyPI `torch` build, which pulls the CUDA libraries (about 32 more locked packages than the default image, several gigabytes). Any value other than `0` or `1` fails the build. No compose file or the Render blueprint passes this argument.

Unchanged: base image `python:3.12-slim`, `PYTHONPATH=/app/src`, `APP_ENV=production`, port 8000, the `/health` health check, the uvicorn command, and all storage paths (supplied by environment and the `/app/data` disk).

### Build context

`apps/api/.dockerignore` is new. It sits at the root of the context used by Render, `docker-compose.yml` and `docker-compose.prod.yml` (`./apps/api`), so it applies to all of them. It excludes real environment files, key and credential file patterns, version control metadata, local databases and SQLite side files, data, diagnostics, uploads and Chroma directories, virtual environments, Python caches, tests, coverage and generated reports, and build output. Data directory patterns are rooted at the context so the application modules named `diagnostics` under `src` are not excluded. It keeps `pyproject.toml`, `uv.lock`, `README.md` and `src` (including prompts and bundled case JSON). The context contains no `.env` file today, and the repository-root `data/` directory is outside the context and never sent. The web service context (`./apps/web`) is a separate build and was not changed.

### Lockfile verification

Recorded with uv 0.13.13 (Homebrew build, the version also pinned in the Dockerfile). Compared with the lock at `6476512`: the same 142 package names, the same versions except the project entry (`0.1.0` to `2.0.0`), and identical sources, source distributions, wheel lists, hashes (1912 wheel hashes both sides) and dependency edges. Serialization-only changes: the lock `revision` 3 to 5, and the `marker` field removed from ten `cuda-toolkit` optional dependency entries (the same ten dependencies remain). The hashed exports used by the Dockerfile (default and `local-embeddings`) are byte-identical between the old and new lock apart from the project line, which `--no-emit-project` omits. GitHub Actions acceptance of the revision 5 lock is **pending** until an authorized push (release sequence step 4).

### Verification status

Run on 2026-12-14 with Docker 29.4.3 (Docker Desktop, BuildKit v0.29.0) on an Apple Silicon host (`aarch64`), using the real context `apps/api` and the repository Dockerfile. The amd64 image was built with `docker buildx build --platform linux/amd64 --load` and ran under emulation, not on native amd64 hardware. Synthetic configuration only (`OPENAI_API_KEY=synthetic-not-a-real-key`), temporary host directories for storage, no model calls. The Docker socket is not reachable from the sandboxed agent shell (permission denied) and was reachable only with sandbox restrictions lifted; Docker Desktop itself was not restarted or reconfigured.

| Check | Result |
| --- | --- |
| Image build, linux/amd64, default (`INSTALL_LOCAL_EMBEDDINGS=0`) | Passed. Build context transferred was 1.14 MB. The log shows `Resolved 142 packages` (reading the lock) and `Resolved 100 packages` / `Installed 100 packages` from the hashed export, then the project installed as `hallucination-tribunal-api==2.0.0` with no dependency resolution. Image size 279 MB, platform `linux/amd64`, Python 3.12.16 |
| Packages in image versus the lock | Passed. A check run inside the container evaluated the `uv export` markers for that environment: 100 expected packages, 0 missing, 0 extra (apart from pip, setuptools, uv and the project), 0 version mismatches |
| Development packages excluded | Passed. No `pytest`, `ruff`, `coverage` or other `dev` extra package is installed |
| Container startup and health check | Passed. Application startup completes and the Docker health check reports `healthy` |
| `/health` | Passed. `{"status":"ok","version":"2.0.0"}` |
| `/health/ready` | Passed. HTTP 200, `status: ready`, `environment: production`, directories ready |
| Independent retrieval default | Passed. `Settings.tribunal_independent_retrieval` is true in the image with no override |
| Production diagnostics | Passed. With `TRIBUNAL_DEV_DIAGNOSTICS=true` and `APP_ENV=production`, `authorize_diagnostics` denies with `app_env_not_allowed` |
| Storage | Passed. With a host directory mounted at `/app/data` and no path overrides, the database, Chroma, evals, seed and uploads directories are created in the mount. With `STORAGE_ROOT=/data` and explicit paths they are created in that mount. Files and the database survive a container restart. The only other writes to the container filesystem are bytecode caches |
| Runtime assets | Passed. All 11 non-Python assets under `src` are present: nine prompt YAML files, `bundled_test_cases.json` and `live_eval/fixtures/cases.json`. The bundled cases seed `evals/test_cases.json` |
| Image contents | Passed for the scan performed. `/app` contains only `README.md`, `pyproject.toml`, `uv.lock` and `src`. A filesystem search found no `.env*`, `*.db`, `*.sqlite*`, `*.pem`, `*.key` or `credentials*` files outside installed library and system paths, and no `/app/data`, `/app/diagnostics` or `/app/tests` in the image. Image layer history was not scanned for secrets |
| Local embeddings, linux/amd64 (`INSTALL_LOCAL_EMBEDDINGS=1`) | Build passed: 132 packages installed from the hashed lock export, 0 missing or mismatched against the lock, `torch 2.12.0+cu130` and `sentence-transformers 5.5.1` import. Image size 3.08 GB (the default image is 280 MB). The lock resolves the default PyPI `torch`, so 15 `nvidia-*` CUDA libraries, `cuda-toolkit`, `cuda-bindings`, `cuda-pathfinder` and `triton` are installed even though the image has no GPU use. **Not verified:** application startup with `EMBEDDING_PROVIDER=local`, the local model download (`all-MiniLM-L6-v2`, which needs network at first use and is not cached in the image) and any embedding inference. The image was built once and removed; it was not rebuilt after the tokenizer cache change (the added layer is independent of the dependency layer) |
| Offline startup with the tokenizer cache (RH3.1 closure) | Passed. See the tokenizer section below |
| linux/arm64 wheels | Passed outside Docker (hashed export installs into a temporary target for `aarch64-manylinux_2_28`). No arm64 container was built |
| `.dockerignore` | Context size of 1.14 MB and the image listing above confirm tests, data and local state were excluded in a real BuildKit build. The emulation tests (`tests/test_docker_build_inputs_rh31.py`) cover the same rules |
| Dockerfile contract | Passed (same test file) |

Not exercised: a native amd64 host, the arm64 container, the actual Render build (the builder, its build arguments and its branch), the compose files as a whole (`docker compose build` and `up`), and image layer history for secrets.

### Tokenizer cache (offline startup)

`documents/chunker.py` loads the `cl100k_base` encoding when the module is imported, and tiktoken downloads that file on first use. Before the RH3.1 closure a container with no network exited during import, and every fresh container downloaded the file again. The Dockerfile now sets `TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache` and runs `python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"` after the locked dependencies are installed and before `src` is copied, then makes the directory readable (`chmod -R a+rX`). The locked `tiktoken` package performs the download and verifies it against the SHA-256 hash it ships for the encoding (`223921b7...b2a7`). The cache is image-resident and separate from the persistent application data directory. Chunking behavior, the dependency set and the encoding source are unchanged, and nothing is vendored into Git.

Verification of the rebuilt default linux/amd64 image (emulated, same environment as above):

- Build: the dependency layer was reused from cache (inputs unchanged) and the new layer downloaded and stored one 1.6 MB file. Image size 280 MB (was 279 MB).
- Cache contents: one file, owned by root, mode `rw-r--r--`, in a `rwxr-xr-x` directory; its SHA-256 inside the image equals the hash shipped by tiktoken.
- Offline start: a fresh container started with `--network none` (DNS resolution of the encoding host failed inside it), the synthetic key `synthetic-not-a-real-key` and a temporary directory at `/app/data`. Application startup completed, the health check turned `healthy`, `/health` returned `2.0.0` and `/health/ready` returned `ready`, both queried from inside the container. `tiktoken.get_encoding("cl100k_base")` and `encode` worked offline as root and as an unprivileged user (UID 65534). The tokenizer cache did not appear in the data mount.
- Dependencies unchanged: 100 expected packages from the lock, 0 missing, 0 extra, 0 mismatched, no development packages.

What this does and does not show: offline startup and the tokenizer prove that the service initializes and can chunk without outbound network. They are not AI inference. Questions, evaluations and ingestion still need OpenAI (or the configured provider) and, for retrieval, embeddings; with the network disabled those requests would fail. `/health/ready` reports `ollama_reachable: true` when neither provider is Ollama, so it does not probe the OpenAI API. The image build now needs outbound access to the encoding host and fails visibly if it is unreachable. The downloaded file is hash verified but its availability at build time is an external dependency.

Verification resources created: image `hallucination-tribunal-api:rh31-verify-amd64` (rebuilt for the closure and kept for inspection; the pre-existing `hallucination-tribunal-api:latest` was not touched) and temporary directories under `/tmp`. The local-embeddings image and the containers were removed. No other Docker resource was changed.

To repeat the verification:

1. `docker buildx build --platform linux/amd64 --load -t tribunal-api:rh31 apps/api` (and `--platform linux/arm64`, or `--build-arg INSTALL_LOCAL_EMBEDDINGS=1`, if needed). An ARM64 build alone does not establish amd64 compatibility.
2. `docker run` with `OPENAI_API_KEY` set to a synthetic placeholder and a temporary directory mounted at `/app/data`. Confirm `/health` and `/health/ready` return `2.0.0` and `ready`, the health check turns healthy, and files appear only under the mount. The container starts without network (tiktoken cache in the image); AI calls still need their providers.
3. Run `python` in the image to compare installed distributions with `uv export --locked --no-dev --no-emit-project --no-hashes`, evaluating markers in the image. Confirm no development packages.
4. Confirm independent retrieval is true and diagnostics are denied under `APP_ENV=production`.
5. Search the image filesystem for `.env`, key files, `*.db`, diagnostics and `tests`.

### Remaining build-time reproducibility limitations

Locking the runtime dependencies does not make the image byte-for-byte reproducible, and this document does not claim that.

- The base image is referenced by tag (`python:3.12-slim`), not by digest. The Python patch version and Debian packages move.
- `build-essential` and `curl` come from apt without version pins.
- `pip` itself is whatever the base image ships, and uv is pinned by version but not by hash.
- The project install builds an editable wheel with the `hatchling` build backend, which `pyproject.toml` requires unpinned (`requires = ["hatchling"]`). It is resolved from PyPI at build time (1.33.0 on the day of RH3.1) in an isolated environment and is not part of the runtime image set. It can change the build of the project shim, not the locked runtime packages. Pinning it, or passing a build constraint, is a possible follow-up.
- Layer timestamps, file ordering and bytecode caches differ between builds. A PyPI yank or outage can still break a rebuild.

Until the container verification above passes and the owner confirms the live build path, do not claim verified production parity with CI.

---

## Release sequence for V2.0.0

Nothing below authorizes a merge, tag, release or deployment by itself. Each step with an owner gate needs explicit authorization.

1. RH3 implementation and local verification.
2. Independent review.
3. Authorized commit and feature-branch push.
4. Successful feature-branch CI.
5. External deployment settings and rollback checkpoint verification (below).
6. Pull request from `feature/hallucination-tribunal-v2` to `main` (merge commit, preserving phase history) and successful PR CI.
7. Explicit owner authorization to merge and deploy.
8. Main-branch CI and production deployment verification.
9. Production smoke tests (below).
10. One separately authorized confirmatory live evaluation with an approved cost ceiling.
11. Final owner acceptance.
12. Annotated `v2.0.0` tag and GitHub release publication.

Do not tag or publish before step 9 passes and step 11 is recorded. The tag `v2.0.0` is reserved.

### Externally managed settings (verify at step 5; not verifiable from the repository)

| Setting | Why it matters |
| --- | --- |
| Render service branch and auto-deploy | Determines whether the merge to `main` deploys, and which branch builds |
| Whether the service was created from `render.yaml` or manually; Dockerfile path and root directory | Establishes the production build path (see above) |
| Render environment values and secrets, including `TRIBUNAL_INDEPENDENT_RETRIEVAL` | A dashboard value overrides the default and the blueprint |
| Render disk and disk snapshots at `/app/data` | Rollback checkpoint for SQLite, Chroma and uploads |
| Vercel production branch, environment variables and `NEXT_PUBLIC_BACKEND_URL` | The URL is baked in at build time; `vercel.json` enables git deployments for `main` and `develop` only |
| GitHub branch protection on `main` | Required checks and merge method |
| Previous Render deploy and previous Vercel deployment identifiers | Rollback targets |

Repository-verifiable: `render.yaml`, `vercel.json`, `.env.example`, `.env.render.example`, the Dockerfile and `.github/workflows/ci.yml`.

### Rollback checkpoint and levers

- Before step 7, record the identifiers of the last known good Render deploy and Vercel deployment, take or confirm a Render disk snapshot, and keep the V1 baseline tag `v1-baseline-36e3d15`.
- Lever 1 (configuration only): set `TRIBUNAL_INDEPENDENT_RETRIEVAL=false` on Render and restart. This keeps V2.0 code and stored data and returns to the shared-retrieval path.
- Lever 2 (redeploy previous build): redeploy the previous Render deploy and Vercel deployment. V1 reads V2 results from the payload column (see the rollback rehearsal in [release-hardening.md](release-hardening.md)) but does not display the V2 claim-support fields.
- Lever 3 (data): restore the disk snapshot only for corruption. Stored V2 rows are additive and are not migrated.

### Production smoke tests (step 9) and tolerances

Measurable expectations, defined before the live evaluation. Budget and limits below are the approved smoke-test parameters. The latency baseline is the five December 13 local Phase F results (stage telemetry: 18.7 s and 21.2 s for one-claim runs, 35.6 s for a four-claim run, 8 to 9 logical LLM calls). Token usage and dollar cost are not recorded by the application, so no measured cost baseline exists.

| Check | Expectation |
| --- | --- |
| `GET /health` | 200, `status` is `ok`, `version` is `2.0.3` |
| `GET /health/ready` | 200, `status` is `ready`, `version` is `2.0.3`, `directories_ready` true, providers as configured |
| Cold start | The first request after idle may take about 60 s on the free tier. **Record cold-start latency separately** and do not count it against the warm target |
| UI | Loads from the production Vercel URL and the browser calls the Render API (no `localhost` calls) |
| Existing stored result | `GET /tribunal/results/{id}` for a pre-release result returns 200 with unchanged content |
| Corpus | Sample import succeeds; document count matches the expected corpus |
| One tribunal question (confirmatory, step 10 only) | Completes without error; `effective_configuration.independent_retrieval` is `true`; every `retrieval_traces` stage present; `final_ruling_validation_status` is `validated`, `validated_after_correction` or `conservative_fallback` |
| Warm latency | At most 90 s end to end on a warm instance |
| Logical LLM calls | At most 13 per question (documented maximum; observed 8 to 9). Count logical calls from `stage_telemetry.logical_llm_calls` only |
| Provider retries and embedding requests | Report separately from logical calls. Provider retries (`provider_retries`, `provider_attempts`) and embedding requests (retrieval queries, which independent retrieval increases) are not logical LLM calls and do not count toward the 13. Unexpected retries are reported and investigated |
| Bounded correction | One successful bounded correction (`validated_after_correction`, at most one pass per stage) is **not** by itself a smoke-test failure. More than the documented pass limit is |
| Cost budget | USD 0.50 for the single confirmatory evaluation. This is a budget the operator checks against the provider usage dashboard after the run. **It is not an enforced ceiling:** the application has no spend cap and the OpenAI key limits are external. To bound exposure, run one question only, and set a hard project spend limit in the OpenAI dashboard before the run if an enforced ceiling is required |

Stop and roll back if `/health` or `/health/ready` fail after the cold-start allowance, if the version is not `2.0.3`, if a stored result fails to load, or if the confirmatory question exceeds 13 logical calls or the warm latency target without an explanation. Do not repeat a live evaluation without separate authorization.

---

## Release checklist

- [ ] Render API **Root Directory** = `apps/api`, disk at `/app/data`
- [ ] Render env: `OPENAI_API_KEY`, `LLM_PROVIDER=openai`, `EMBEDDING_PROVIDER=openai`, `TRIBUNAL_INDEPENDENT_RETRIEVAL=true`, CORS origins
- [ ] `GET /health` and `/health/ready` return 200 with version `2.0.3`
- [ ] Vercel `NEXT_PUBLIC_BACKEND_URL` = Render public URL
- [ ] Corpus import + tribunal question works end-to-end
- [ ] Rollback checkpoint recorded (previous deploy identifiers, disk snapshot)
- [ ] Production dependency reproducibility: Dockerfile change reviewed, the live Render build path confirmed (container verification on emulated linux/amd64 passed locally)

---

## V2.0.1 patch release and rollback

V2.0.1 changes claim extraction correction behavior only (see [release-notes-v2.0.1.md](release-notes-v2.0.1.md)). There are no schema, API, storage, configuration or dependency changes, and no new environment variables.

- **Rollback anchor:** V2.0.0 is the merge commit `0de7764` on `main` (tree identical to `76ff1f2` on `feature/hallucination-tribunal-v2`). To roll back, redeploy that commit on Render. Stored results created by V2.0.1 load unchanged on V2.0.0 because the stored shape is identical.
- **Tags:** the annotated tag `v2.0.0` points to `0de7764` and, at the time of writing, exists only in the local clone. It must not be moved. Pushing it and creating any `v2.0.1` tag or release are separate owner-authorized steps.
- **Post-deploy check:** `GET /health` and `/health/ready` report `2.0.1`. One authorized confirmatory question is optional. It follows the same limits as the V2.0.0 smoke test (at most 13 logical LLM calls, which a failing extraction keeps at 5).
- **Where the change shows up:** structured logs gain a counts-only `claim_extraction_attempt_summary` event per extraction attempt. Rejected claim text, rejected words, and rationale are never logged.

---

## V2.0.2 patch release and rollback

V2.0.2 changes Final Revision correction behavior only (see [release-notes-v2.0.2.md](release-notes-v2.0.2.md)). There are no schema, API, storage, configuration or dependency changes, and no new environment variables.

- **Rollback anchor:** V2.0.1 is the merge commit `bb61e21` on `main` (tree identical to `bacfe36`). To roll back, redeploy that commit on Render. V2.0.0 remains available at `0de7764`. Stored results created by V2.0.2 load unchanged on earlier versions because the stored shape is identical.
- **Tags:** the annotated tag `v2.0.0` points to `0de7764` and must not be moved. No `v2.0.1` tag exists. Creating a `v2.0.2` tag or release is a separate owner-authorized step.
- **Post-deploy check:** `GET /health` and `/health/ready` report `2.0.2`. One authorized confirmatory question is optional and follows the same limits as the V2.0.0 smoke test (at most 13 logical LLM calls; a revision that fails after its correction accounts for 6 of them).
- **Where the change shows up:** structured logs gain a counts-only `revision_validation_attempt_summary` event per revision attempt. Revised claim text, rationale, evidence and identifiers are never logged.

---

## V2.0.3 patch release and rollback

V2.0.3 changes Final Revision extraction correction behavior only (see [release-notes-v2.0.3.md](release-notes-v2.0.3.md)). There are no schema, API, storage, configuration or dependency changes, and no new environment variables.

- **Rollback anchor:** V2.0.2 is the merge commit `a6ef1f7` on `main`. To roll back, redeploy that commit on Render. Earlier anchors remain V2.0.1 (`bb61e21`, tag `v2.0.1`) and V2.0.0 (`0de7764`, tag `v2.0.0`).
- **Tags:** creating a `v2.0.3` tag or release is a separate owner-authorized step. Existing tags must not be moved.
- **Post-deploy check:** `GET /health` and `/health/ready` report `2.0.3`. One authorized confirmatory question is optional and follows the same limits as the V2.0.0 smoke test (at most 13 logical LLM calls).
- **Where the change shows up:** structured logs gain a counts-only `revision_extraction_attempt_summary` event per extractor attempt. Extractor corrections are tracked separately from reviser `generation_passes`.
