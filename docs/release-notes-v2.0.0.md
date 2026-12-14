# Release Notes: The Hallucination Tribunal 2.0.0

Status: **prepared, not released.** Nothing here has been merged, tagged, published or deployed. The release sequence and its owner gates are in [deployment.md](deployment.md#release-sequence-for-v200). The tag `v2.0.0` is reserved.

## Summary

V1 answered a question and reviewed the whole answer in one pass. V2.0 adjudicates the answer claim by claim, lets the Prosecutor and Judge retrieve evidence of their own, validates every identifier the agents emit, bounds every correction, and reports the result as a verdict distribution rather than a single number.

## What is new

- **Independent retrieval by default.** The Prosecutor and Judge search the authorized corpus themselves and all retrieved evidence is merged into a provenance-tracked catalog. `TRIBUNAL_INDEPENDENT_RETRIEVAL=false` remains a supported configuration. The mode used is recorded per result.
- **Every-claim adjudication.** The Judge returns one verdict per docket claim, including claims beyond the per-claim retrieval budget (batched with an overflow policy).
- **Validation and gates.** Claim-ID membership, citation authorization and evidence adequacy are enforced mechanically. Failed or empty retrieval and missing valid citations become Not Enough Evidence.
- **Grounded revision with bounded correction.** The Final Ruling is rewritten from docket-linked evidence, validated, and falls back conservatively. Extraction and revision each have one correction pass.
- **Scoring transparency.** Verdict distribution, Insufficient Evidence Share, material contradiction alert, and a separately reported Final Ruling validation status. The overall verdict follows a fixed distribution policy (`v2_distribution_aggregate_v1`). The Claim Support Score keeps its legacy definition (`legacy_v1_mean`).
- **Release hardening.** Fail-closed local diagnostics, SQLite verdict serialization fix for new rows, CI gates for backend, frontend, build and end-to-end tests, and a pinned linter.
- **Version `2.0.0`.** One version across the API package, `/health`, `/health/ready`, FastAPI metadata, the lockfile entry and the web package.

## Compatibility and upgrade notes

- Stored results are not migrated or recomputed. New fields are additive and nullable. See [architecture.md](architecture.md#persistence-and-historical-compatibility).
- `material_contradiction_count` defaults to `null` (not recorded) for payloads that lack it. It previously defaulted to `0` but was never populated. Consumers that read it as an integer must handle `null`.
- The legacy request shape (`question`, `document_ids`, `top_k`) is unchanged.
- Changing the default to independent retrieval changes how new results are produced, not how stored ones are read. A deployment that sets `TRIBUNAL_INDEPENDENT_RETRIEVAL` explicitly (the Render blueprint and the example env files now do) does not depend on the code default.
- Operators with an existing development diagnostics directory must run `chmod 700` on it before diagnostics will write.
- Rollback to the V1 baseline is possible through a redeploy. V1 can read and serve V2 results but does not show the V2 claim-support fields. See [release-hardening.md](release-hardening.md) for the rehearsal and differences.

## Known limitations

- The Claim Support Score is a heuristic over adjudicated claims. It is not factual accuracy, answer completeness or question relevance.
- The claim docket is closed after Witness extraction. Omitted material facts cannot be adjudicated.
- Temporal faithfulness and semantic adjudication are model assessments and are uncalibrated.
- The application does not guarantee factual accuracy, does not eliminate hallucinations and does not establish that an answer is complete.
- Historical results do not contain a verdict distribution, Insufficient Evidence Share, contradiction metadata or Final Ruling validation status.
- Evaluation `aggregate_metrics.verdict_distribution` (pass and fail counts) is a different metric from the per-result `verdict_distribution`.
- No authentication or per-user isolation. Single-tenant demonstration use.
- The production API Dockerfile now installs runtime dependencies from `uv.lock` (hashed export, pinned uv, no dev packages) and a `.dockerignore` limits the build context. The default image was built and run for linux/amd64 locally (emulated on an arm64 host) and matched the lock; native amd64, the real Render build and the arm64 container were not exercised. The image is not byte-for-byte reproducible (floating base image tag, unpinned apt packages, unpinned build backend). The tiktoken `cl100k_base` encoding is cached in the image at build time, so a fresh container starts with no network (verified); model calls, embeddings and ingestion still need external services. The optional local-embeddings image (`INSTALL_LOCAL_EMBEDDINGS=1`) is 3.08 GB with CUDA-enabled PyTorch; its imports work but local model download and embedding inference are unverified. Production parity with CI is not established until the Render build path is confirmed ([deployment.md](deployment.md#production-dependency-reproducibility)).
- The failure-only Playwright report upload in CI has not been exercised, and Node.js 20 action deprecation warnings are unresolved.
- No paid live evaluation was run during release preparation. The live acceptance evidence is the December 12 and December 13 owner-executed runs described in [release-hardening.md](release-hardening.md#independent-retrieval-default-and-acceptance-evidence), including the distinction between owner-confirmed log evidence and the handoff record.

## Deferred (not part of V2.0)

Supplemental claim candidates and completeness and relevance assessments (V2.1 direction), UI loading and progress improvements, Playwright upgrade and runner standardization, Node action upgrades, repository-wide formatting, validation of the artifact upload path, and pinning the build backend and the base image digest, and exercising the optional local-embeddings image.

## Verification record

Local deterministic verification for RH3 and RH3.1 (no paid model calls, no network calls to model providers). Run on the working tree on top of `6476512` before the RH3 and RH3.1 commit, with uv 0.13.13. All figures in this table are local verification results. GitHub Actions results for the commit are not part of this record.

| Check | Result |
| --- | --- |
| `uv sync --extra dev --locked`, `uv lock --check` | Pass |
| `uv run ruff check .` | All checks passed |
| Backend `pytest` with coverage | 1386 passed (RH2 baseline 1309, RH3 1334, RH3.1 and closure add 52), total coverage 92.02% against the 80% gate |
| Backend `pytest` with `TRIBUNAL_INDEPENDENT_RETRIEVAL=true` in the environment | 1386 passed |
| Backend `pytest` with `TRIBUNAL_INDEPENDENT_RETRIEVAL=false` in the environment | 1386 passed |
| `yarn lint`, `yarn typecheck` | Clean |
| `yarn test:coverage` | 14 files, 120 tests passed; 92.88% statements, 80.18% branches, 78.66% functions; thresholds met |
| `yarn build` | Succeeded |
| `CI=true yarn test:e2e` | 8 passed |
| `git diff --check` | Clean |
| Rollback rehearsal (`scripts/rehearse_v1_rollback.py`) | V1 read and served all 5 V2 results (HTTP 200) |
| Lockfile (uv 0.13.13) | Same 142 packages, versions, hashes and dependency edges apart from the project entry; only the lock revision (3 to 5) and `cuda-toolkit` marker serialization changed; hashed exports before and after are identical. GitHub Actions acceptance pending |
| Hashed export for linux amd64 and arm64 | 100 packages each install with `--require-hashes --only-binary`, matching the marker-evaluated lock entries, no dev packages |
| Docker image (linux/amd64, emulated, default and local-embeddings build) | Built; default image started healthy, `/health` 2.0.0, `/health/ready` ready, 100 packages match the lock, IR default true, diagnostics denied, storage persists, assets present, no secrets or databases in the image. Local-embeddings startup and inference not exercised |
| Diagnostic test isolation | The shared test fixture pins `DIAGNOSTICS_DIRECTORY` to a temporary path; a full backend run does not change the real `data/diagnostics` directory modification time |
| Offline default container (linux/amd64, emulated) | Started with networking disabled, healthy, `/health` 2.0.0, `/health/ready` ready, tokenizer works as root and unprivileged, 100 of 100 packages match the lock. Not AI inference |

Changed business-logic coverage (separate from the repository-wide 92.02%, local verification): the production source changes are one constant (`constants/tribunal.py`, 100%), the version string (`__init__.py`, 100%) and the `HealthResponse` default (`models/schemas.py`, 100%). `models/domain.py` (100%), `core/config.py` (94%, unchanged lines uncovered) and `tribunal/orchestrator.py` (98%, the same 7 pre-existing uncovered lines) were exercised by the new tests but not modified. The new tests are `test_independent_retrieval_default_rh3.py`, `test_version_consistency.py`, `test_historical_compatibility_rh3.py` and `test_docker_build_inputs_rh31.py`, and three existing default-encoding tests were updated deliberately.

Behavior confirmed unchanged: the scoring and aggregation modules, citation authorization and claim-ID validation, correction limits, retrieval authorization, historical metadata handling and persistence code are not modified (`git diff` touches none of them), and the full suite passes in both retrieval configurations. A dedicated test shows the same verdict, score and policy versions in both modes for the same model outputs.

RH3.1 isolated the Phase E test `tests/test_diagnostics_security_e4.py`, which previously created and removed a temporary file in the real `data/diagnostics` directory on every run. It now uses an isolated temporary repository. The existing artifacts, their contents and the directory mode were not changed.

Not verified: native amd64 hardware, the arm64 container, the real Render build, compose builds, local-embeddings startup and inference, CI on the revision 5 lockfile, and every externally managed deployment setting.
