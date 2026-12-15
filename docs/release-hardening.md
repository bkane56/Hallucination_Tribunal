# V2.0 Release Hardening Tracker

Branch: `feature/hallucination-tribunal-v2`. Phase F baseline: `8f134c42530ab395588c527ee056fe7413d131d8` (committed and pushed; see [phase-f-closure.md](phase-f-closure.md)).

V2.0 release authorization remains pending. This document tracks hardening work that does not change the approved scoring policy. RH3 (final integrated verification and release preparation) is recorded at the end of this document.

## RH1: Scoring tests, presentation and code quality

Status: accepted, committed and pushed at `e42e15e` (on top of `8f134c4`).

### Scope

F-NB01, F-NB02, and F-NB03 (independent review nonblocking findings), RH1-04 (TypeScript quality), RH1-05 (repository-wide Ruff), and RH1-06 (documentation). Out of scope and untouched: diagnostic security, SQLite persistence, CI configuration, the independent-retrieval default, aggregation policy, numeric scoring, prompts and retrieval, model calls, supplemental docket, completeness and relevance scoring, application version, Phase G and V2.1, and commit, push, merge, tag, and deployment.

### Baseline (before any change)

- Branch `feature/hallucination-tribunal-v2`, HEAD `8f134c42530ab395588c527ee056fe7413d131d8`, clean working tree.
- Backend: 1043 tests passed. Ruff: 5 F401 findings. (In the restricted sandbox the suite cannot download the tiktoken encoding; it was run with network access.)
- Frontend: 109 tests passed. `yarn tsc --noEmit`: 1 error (`src/lib/api/client.test.ts(114,40)` TS2352).

### Findings and corrections

| ID | Finding | Correction | Status |
| --- | --- | --- | --- |
| F-NB01 | Exhaustive count-vector tests checked invariants, not the exact label | `tests/test_scoring_v2_aggregation.py`: five flat label regions (Supported, Partially Supported, Unsupported, Contradicted, Not Enough Evidence) are specified with integer arithmetic and no first-match ordering. For all 1287 count vectors with total up to 8, exactly one region must hold and the production label must equal it. Explicit checks cover the empty distribution, "only all Supported produces Supported", all Contradicted, contradiction precedence, and the exact NEE threshold. 13 label-substitution mutants (for example all-Supported relabelled Partially Supported, NEE tie relabelled Partially Supported, residual Contradicted relabelled NEE) are each shown to be detected. The original invariant test and decision table are preserved. | Accepted, committed and pushed at `e42e15e` |
| F-NB02 | 4999 of 10000 does not distinguish exact arithmetic from four-decimal rounding | Added 5000 of 10001 (Partially Supported), 5000 of 10000 (NEE), and 5001 of 10001 (NEE), all Supported otherwise, plus the same three threshold positions in the R3 residual policy (Contradicted with Unsupported and NEE, no positive support). Each case asserts a rounded `unverified_share` of 0.5 and an overall verdict that follows the exact ratio, through both `compute_overall_verdict` and `summarize_claim_support`. | Accepted, committed and pushed at `e42e15e` |
| F-NB03 | Redundant conservative fallback wording in Final Ruling | `FinalRuling.tsx` uses the structured status when it is recorded. A recorded `conservative_fallback` shows one status line plus a note that does not repeat the label ("This Final Ruling is not the unverified Witness draft; see revision notices below."). The three specific failure statuses (revision validation, Judge citation validation, claim extraction) show their status plus a pointer to the specific revision notice, with no generic fallback banner. Validated and validated-after-correction add no note. With no recorded (or an unrecognized) status, the legacy fallback-warning banner is unchanged. Revision notices, the separation from claim-support metrics, and `role="status"` are preserved. Backend status derivation is unchanged. A recorded status takes precedence over a contradictory legacy warning. New copy lives in `lib/constants/claimSupport.ts`, and `isRecordedValidationStatus` in `lib/utils.ts` is the single source for "is this a status we recorded" (it also ignores inherited object keys such as `constructor`). | Accepted, committed and pushed at `e42e15e` |
| RH1-04 | `tsc --noEmit` failed at `client.test.ts(114)` | The mock `{ ok, statusText, json: async () => { throw } } as Response` did not overlap `Response`. It is replaced by a real `new Response("<html>not json</html>", { status: 500, statusText: "Server Error" })`, which exercises the same non-JSON failure path through the production `json().catch(...)` fallback. No suppression, no `any`, no setting changes, no production change. | Accepted, committed and pushed at `e42e15e` |
| RH1-05 | 5 unused-import findings | Removed `import shutil` from `documents/service.py` and `import pytest` from `test_chunking.py`, `test_models_coercion.py`, `test_scoring.py`, and `test_scoring_extra.py`. Each was confirmed unreferenced (no `shutil.` use in that module, no `pytest.` use in those tests, no patch target naming `documents.service.shutil`), and both are stdlib or test-runner imports with no import-time side effects. `evaluations/service.py` keeps its own `shutil` import. No bulk formatting. | Accepted, committed and pushed at `e42e15e` |
| RH1-06 | Documentation | This document, and `phase-f-closure.md` updated with the `8f134c4` commit reference and accurate dispositions. | Accepted, committed and pushed at `e42e15e` |

### Files changed in RH1

Backend: `apps/api/src/hallucination_tribunal/documents/service.py` (import only), `apps/api/tests/test_scoring_v2_aggregation.py`, `test_chunking.py`, `test_models_coercion.py`, `test_scoring.py`, `test_scoring_extra.py`.

Frontend: `apps/web/src/components/tribunal/FinalRuling.tsx`, `FinalRuling.test.tsx`, `apps/web/src/lib/constants/claimSupport.ts`, `apps/web/src/lib/utils.ts`, `apps/web/src/lib/api/client.test.ts`, `apps/web/e2e/phase-f-walkthrough.spec.ts` (single-occurrence assertion for the fallback wording).

Docs: `docs/release-hardening.md` (new), `docs/phase-f-closure.md`.

No production aggregation, scoring, persistence, backend status-derivation, CI, or version file changed.

### Verification results

Backend (`apps/api`):

- `uv run pytest --cov=hallucination_tribunal --cov-report=term-missing`: 1075 passed. The NumPy coverage workaround was not needed.
- Coverage: `tribunal/scoring.py` 100%, `models/domain.py` 100%, `models/schemas.py` 100%, `constants/tribunal.py` 100%, `tribunal/orchestrator.py` 98%, total 92%. No backend business logic changed in RH1; `documents/service.py` changed by one import line and stays at its pre-existing 79%.
- `uv run ruff check .`: all checks passed (repository-wide).

Frontend (`apps/web`):

- `yarn test`: 14 files, 120 tests passed. `yarn test:coverage`: 92.88% statements overall. `FinalRuling.tsx` 100%, `claimSupport.ts` 100%, `utils.ts` 98.34%, `client.ts` 93.9%.
- `yarn lint`: no warnings or errors. `yarn tsc --noEmit`: passes. `yarn build`: succeeded.
- Playwright (`yarn playwright test`): 8 passed. No expected-failure or skipped tests.

General: `git diff --check` clean. The Phase F walkthrough screenshots were not affected by RH1 and are unchanged.

### Verification limitations

- Playwright required an unsandboxed shell, and Chromium had to be reinstalled into the temporary sandbox cache (`yarn playwright install chromium`, outside the repository) because the cache path had changed. No repository dependency changed.
- The backend suite needs network access in this environment because the tiktoken encoding is downloaded on first use.
- `ruff format --check` was not part of this scope. `tests/test_chunking.py` is not formatter-clean; this predates RH1 and was not bulk-reformatted.
- No paid live evaluation was run. RH1 does not exercise live model output.

## RH2: Security and infrastructure

Status: implemented on top of `e42e15e`, independently reviewed (approved with non-blocking findings, reconciled below), and **accepted by the project owner**. GitHub Actions verification is complete for the quality gates (see "GitHub Actions status": the first run failed on a runner incompatibility, and [run 49357906498](https://github.com/bkane56/Hallucination_Tribunal/actions/runs/49357906498) on commit `6476512` succeeded after the web runner was pinned). The failure-only Playwright report upload remains unvalidated. Not merged, tagged, released or deployed.

### Scope

RH2-01 (diagnostic environment authorization), RH2-02 (diagnostic filesystem security), RH2-03 (SQLite verdict serialization), RH2-04 (CI quality gates), RH2-05 (formatting policy), and documentation. Untouched: numeric scoring and aggregation policy, retrieval and the independent-retrieval default, agent prompts, citation authorization and semantic validation, revision correction ceilings, supplemental docket, completeness and relevance scoring, application version metadata, Phase G and V2.1, and paid live evaluations.

### Findings and corrections

| ID | Correction | Status |
| --- | --- | --- |
| RH2-01 | Raw diagnostics are authorized by a fail-closed policy (`authorize_diagnostics` in `tribunal/diagnostics.py`): the flag `TRIBUNAL_DEV_DIAGNOSTICS` must be true, `APP_ENV` must be explicitly provided (an unset value, which silently defaulted to `development`, is denied), it must normalize (strip, lowercase) into the allowlist `{development, local}`, and no deployment indicator variable may be present in the process environment (present but empty counts as present). Constants are in `constants/diagnostics.py`. Denials other than a disabled flag are logged once per cause per process with indicator names only. | Implemented and accepted by the owner |
| RH2-02 | One centralized writer for all three diagnostic artifacts. A missing directory is created with mode `0700`. An existing directory is validated, never modified: it must be a directory owned by the current user with no group or other permission bits, or the write is refused with remediation text. The directory is opened with `O_NOFOLLOW` and re-validated on the descriptor. Files are created with `O_CREAT\|O_EXCL\|O_NOFOLLOW` and mode `0600`, relative to the directory descriptor, with a random suffix and a bounded retry on collision. Names must match a strict pattern and are checked with path-aware containment (not a string prefix). A partial file is removed on a write failure. The log records the artifact file name, not the absolute path. Platforms lacking the required primitives disable raw file diagnostics (see below). Existing artifacts are never deleted or modified. | Implemented and accepted by the owner |
| RH2-03 | `verdict_label()` in `models/domain.py` returns the enum value. `save_tribunal_result` and the `tribunal_complete` log field use it, so new rows store `Supported` instead of `Verdict.SUPPORTED`. Historical rows are not migrated and the stored JSON payload (the only read source) is unchanged. `Verdict.__str__` is not overridden. | Implemented and accepted by the owner |
| RH2-04 | `ci.yml` rewritten (details below). | Implemented and accepted by the owner; **GitHub Actions verification pending** |
| RH2-05 | Repository-wide formatting is deferred until after V2.0 (see below). | Recorded |

### Diagnostic authorization policy

Evaluation order: flag, deployment indicators, explicit `APP_ENV`, allowlist. Denial reasons: `flag_disabled`, `deployment_indicator`, `app_env_not_explicit`, `app_env_not_allowed`.

| Flag | `APP_ENV` | Indicator present | Result |
| --- | --- | --- | --- |
| off or unset | any | any | denied (`flag_disabled`, not logged) |
| on | unset (default) | no | denied (`app_env_not_explicit`) |
| on | `development`, `local` (any case, surrounding whitespace ignored) | no | allowed |
| on | `production`, `prod`, `staging`, `preview`, `test`, `qa`, `dev`, misspellings, blank | no | denied (`app_env_not_allowed`) |
| on | any | yes, including an empty value | denied (`deployment_indicator`) |

Deployment indicators checked: `VERCEL`, `VERCEL_ENV`, `VERCEL_REGION`, `VERCEL_URL`, `RENDER`, `RENDER_SERVICE_ID`, `RENDER_EXTERNAL_URL`, `AWS_LAMBDA_FUNCTION_NAME`, `AWS_EXECUTION_ENV`, `K_SERVICE`, `FUNCTIONS_WORKER_RUNTIME`, `WEBSITE_SITE_NAME`, `FLY_APP_NAME`, `DYNO`, `KUBERNETES_SERVICE_HOST`. `CI` and `GITHUB_ACTIONS` are deliberately not indicators, and containers are not detected.

Limitations. The indicators are defense in depth, not proof that execution is local: they cover common platforms only, and a platform variable written to a `.env` file (as opposed to the process environment) is not seen. The explicit allowlist is the primary control. An operator who sets `APP_ENV=development` explicitly, enables the flag, and runs on a platform that sets none of the listed variables will have diagnostics enabled; that is a configuration decision, not something code can fully prevent.

### Diagnostic filesystem design and threat model

In scope: a single-developer local machine, operator-controlled configuration, untrusted content influencing artifact names, accidental activation in a deployed environment, and other local users reading raw content. Not covered: swaps of ancestor directories before the directory descriptor is opened, privileged attackers, network filesystems with unusual semantics, and non-POSIX platforms. `resolve()` and containment checks alone do not prevent races, which is why creation is exclusive and descriptor-relative.

**Required remediation for an existing diagnostics directory.** An existing directory with group or other access (for example the common `0755`) is refused, no artifact is written, and the error names the fix. Run `chmod 700 <diagnostics directory>` (the default is `data/diagnostics` relative to the repository root, not the API working directory; when `STORAGE_ROOT` is set it is `diagnostics` under that root). Permissions are never changed automatically, and existing artifacts are never deleted or rewritten. Artifacts already written with looser file modes remain readable by whoever could read them; tighten or remove them manually if they contain sensitive content. In this repository's working copy the existing `data/diagnostics` directory and its nine artifacts were left untouched.

**Platform behavior.** Raw file diagnostics require `O_NOFOLLOW`, `O_DIRECTORY`, `O_CREAT`, `O_EXCL`, `os.geteuid`, and descriptor-relative `open` and `unlink`. Where any is missing (for example Windows), the three file writers return without writing and log `tribunal_file_diagnostics_unsupported_platform` once. Metadata-only stage events are unaffected. Failures at the callers (revision extraction, revision semantic, rejected claim) remain isolated: extraction records the `DIAGNOSTICS_WRITE_FAILED` warning, the others log a failure event, and the Tribunal run continues.

### CI quality gates (RH2-04)

Triggers: push to `main`, `master` and `feature/**`, and pull requests. Least-privilege `permissions: contents: read`, concurrency cancellation per ref, and job timeouts.

- API job: `uv sync --extra dev --locked`, `uv run ruff check .`, then pytest with coverage (live-model tests excluded by the default marker, `fail_under = 80`), with the tiktoken encoding cached via `TIKTOKEN_CACHE_DIR`. Ruff is pinned to `0.11.13` in the `dev` extra and recorded in `uv.lock` so CI and local runs use the same version.
- Web job: `yarn install --frozen-lockfile`, `yarn lint`, `yarn typecheck` (`tsc --noEmit`), `yarn test:coverage`, `yarn build`, Playwright Chromium install, `yarn test:e2e`, and an upload of the Playwright report and traces on failure.
- Frontend coverage thresholds: lines and statements 90, functions and branches 75 (raised from 65). Current: statements 92.88, branches 80.18, functions 78.66.
- Playwright serves the production build (`yarn start`) in CI and `yarn dev` locally. All specs mock their API calls and need no backend (verified with nothing listening on port 8000).
- The Phase F walkthrough no longer writes into `docs/` on every run. Screenshots are attached to the Playwright report; set `PHASE_F_SCREENSHOT_DIR` to a directory to deliberately refresh image files. The committed images were not regenerated.
- Ignored: `apps/web/test-results` and `apps/web/playwright-report`.

### Formatting policy (RH2-05)

`ruff format --check` flags 61 of 107 files. Repository-wide formatting is deferred until after V2.0 so that the V2.0 diff stays reviewable, and it is not a CI gate. New and changed RH2 files were written to the existing style. Lint (`ruff check`) is a CI gate.

### Verification results (local, before the first GitHub Actions run)

Backend (`apps/api`):

- `uv run pytest --cov=hallucination_tribunal --cov-report=term-missing`: 1309 passed (baseline 1075, plus 234 new RH2 tests), total coverage 91.86% against the 80% gate.
- Changed-code coverage: `tribunal/diagnostics.py` 100%, `constants/diagnostics.py` 100%, `models/domain.py` 100%. `core/db.py` is 76% overall; the lines changed in RH2 are covered and the uncovered lines predate RH2 (schema and document code).
- New tests: authorization matrix with real `Settings` construction from environment variables and `.env` files, secure filesystem behavior and race tests, and verdict serialization with historical compatibility.
- `uv run ruff check .`: all checks passed. `uv sync --extra dev --locked` and `uv lock --check` succeed.

Frontend (`apps/web`):

- `yarn lint`: clean. `yarn typecheck`: passes. `yarn test:coverage`: 14 files, 120 tests passed, thresholds met. `yarn build`: succeeded.
- `CI=true yarn test:e2e` (production build served with `yarn start`, no backend running): 8 passed.

### GitHub Actions status

Before the first run, the workflow was parsed as YAML and each command was run locally; `actionlint` was not available.

**First run (RH2 commit `64db5a8`, [run 49355871062](https://github.com/bkane56/Hallucination_Tribunal/actions/runs/49355871062)): failed.**

- API job: passed (locked sync, Ruff, pytest with coverage, tiktoken cache).
- Web job: install, lint, type check, unit coverage and build passed. **Install Playwright browser failed**, so the end-to-end tests were skipped.
- Cause: the `ubuntu-latest` image had migrated to Ubuntu 26.04 ([GitHub changelog](https://blog.github.com/changelog/2026-09-17-ubuntu-26-generally-available-and-latest-migration/)). The locked Playwright 1.60.0 reported "Playwright does not support chromium on ubuntu26.04-x64". This is a runner and tool incompatibility, not an application defect.
- The `if: failure()` upload step ran and reported success, but no artifact existed to upload (the run has zero artifacts), so the upload path has **not** been validated.
- No deployment was triggered. A warning reported that Node.js 20 actions (`checkout@v4`, `setup-node@v4`, `upload-artifact@v4`) are being forced onto Node 24.

**Correction (RH2-CI-01).** Only the web job is pinned to `runs-on: ubuntu-24.04`, with an explanatory comment in `ci.yml`. The API job remains on `ubuntu-latest`. Playwright, `package.json`, `yarn.lock`, coverage thresholds, quality gates and permissions are unchanged.

**Result of the corrected workflow: [run 49357906498](https://github.com/bkane56/Hallucination_Tribunal/actions/runs/49357906498), commit `6476512`, succeeded.** The API job ran on `ubuntu-latest` (currently Ubuntu 26.04) and the web job on `ubuntu-24.04`. Locked sync, Ruff, backend tests with coverage, web lint, type check, unit coverage, production build, Playwright installation and the end-to-end suite all passed. This run is the CI evidence for RH2.

**Limitation that remains explicit: the failure-only artifact upload has not been validated.** A green run skips the `if: failure()` upload step, so no Playwright report artifact has ever been produced by this workflow. The Node.js 20 action deprecation warning for `checkout@v4`, `setup-node@v4` and `upload-artifact@v4` is unresolved.

**Deferred (not decided here):** evaluating a Playwright upgrade that supports Ubuntu 26.04, standardizing both jobs on one runner image, and the Node-related action deprecation warnings.

A green run alone will not exercise the failure-only Playwright report upload (`if: failure()`); it is validated only when an artifact is actually uploaded, for example by a real failure that produces a report, or by a deliberate failure in a separate, authorized run.

**Workflow permissions (review finding, not adopted).** The independent review recommended adding `actions: write` for artifact upload and cache operations. It is not implemented; `permissions: contents: read` is retained. Evidence from the pinned major versions and upstream sources:

- `actions/upload-artifact@v4` (4.6.2, bundles `@actions/artifact` ^2.3.2) authenticates its artifact service requests with `ACTIONS_RUNTIME_TOKEN` (`packages/artifact/src/internal/shared/config.ts` reads it, and `artifact-twirp-client.ts` sends it as a bearer credential). Its `action.yml` has no token input, and the `GITHUB_TOKEN` references in its bundle are in the REST helpers for deleting artifacts or downloading from other runs, which this workflow does not use.
- `actions/cache@v4` (4.3.0, `@actions/cache` ^4.1.0) authenticates with `ACTIONS_RUNTIME_TOKEN` (`cacheHttpClient.ts`) and its `action.yml` has no token input. The `astral-sh/setup-uv@v5` cache uses the same cache toolkit; its `github-token` input is only for rate limits when fetching uv.
- The upstream `upload-artifact` test workflow declares `actions: write`, but its only use is a cleanup job that calls the REST `deleteArtifact` API through `GITHUB_TOKEN`. That is deleting artifacts, not uploading them.
- Conclusion: no demonstrated requirement for `actions: write`. This is source analysis, not an observed run. If a real run shows an authorization failure on upload or cache, the permission must be re-evaluated with that evidence and explicit owner authorization.

### Remaining release-hardening items

- Done: a successful GitHub Actions run after the web runner pin (run 49357906498). Still open: the failure-only artifact upload path has not executed, so it is unvalidated.
- Deferred: Playwright upgrade evaluation, runner standardization, and the Node-related action deprecation warnings.
- Operators with an existing diagnostics directory must `chmod 700` it before diagnostics will write again.
- Repository-wide formatting after V2.0.
- Done in RH3: owner decided to enable independent retrieval by default (see RH3).
- Release notes with limitations (draft in `phase-f-closure.md`).
- Owner acceptance of earlier-phase exit-checklist items.
- Done in RH3: application version metadata is `2.0.0`.
- V2.0 release authorization, merge, tag, and deployment remain pending. No V2.1 work may start until the owner signs V2.0 done.

## RH3: Final integrated verification and V2.0 release preparation

Status: implemented on top of `6476512`. Accepted by the owner after independent review (see "Independent review and owner acceptance" below) and committed with RH3.1 as one release-preparation commit. **Not merged, tagged, released or deployed.**

### Owner decisions recorded

- Independent retrieval is enabled by default for V2.0. `TRIBUNAL_INDEPENDENT_RETRIEVAL=false` remains supported and is exercised by tests.
- Application version is `2.0.0`. Scoring, aggregation and historical identifiers (`legacy_v1_mean`, `v2_distribution_aggregate_v1`, stored historical metadata, evaluation fixture versions) are unchanged and are asserted separately by tests.
- The three previously unsigned exit-checklist items (every claim evaluated, citation validation, grounded revision with bounded correction) are accepted on the basis of the accepted implementation and verification records.
- The release is prepared as a direct pull request from `feature/hallucination-tribunal-v2` to `main` using a merge commit, which preserves phase history. The tag `v2.0.0` is reserved.
- None of these decisions authorizes a merge, tag, release or deployment.

### Independent retrieval default and acceptance evidence

Change: `DEFAULT_TRIBUNAL_INDEPENDENT_RETRIEVAL` is `True`; `.env.example`, `.env.render.example` and `render.yaml` set `TRIBUNAL_INDEPENDENT_RETRIEVAL` explicitly. The shared-retrieval path is unchanged. Tests that pin the shared path now set `TRIBUNAL_INDEPENDENT_RETRIEVAL=false` explicitly; their assertions are unchanged. The historical baseline assertions were not weakened.

Reconciliation of the claim that the four Phase F live acceptance runs used independent retrieval. The structured execution logs of the live runs are not in the repository, and the December 14 development handoff document is not in the repository either. Two kinds of evidence therefore exist and are kept apart here:

| Evidence | Source | Status |
| --- | --- | --- |
| The three December 12 Phase E.4.5.1 live runs used `independent_retrieval=True` | Owner confirmation from structured execution logs, recorded in `phase-e-closure.md` and `phase-f-closure.md` | Owner-confirmed. The logs themselves were not re-inspected in RH3 |
| The four Phase F live acceptance runs used independent retrieval | December 14 development handoff record | Handoff record, not independently verified from execution logs |
| Persisted results on the owner machine record the setting | A read-only query of the local, git-ignored `data/tribunal.db` (opened `immutable=1`, no write, no schema change; two empty SQLite side files created by an earlier read-only open were removed) | Independent corroboration, local only (below) |

Read-only query result (51 stored results): the five results dated December 13 that carry Phase F fields (a recorded verdict distribution and a Final Ruling validation status of `validated` or `conservative_fallback`) all record `effective_configuration.independent_retrieval=true`. Nineteen of the twenty December 12 results record `true` and one (the question text "hidden question", a test artifact) records `false`. Results from December 11 record `false` or no configuration. This is consistent with the handoff statement and shows that the Phase F era runs used independent retrieval.

Limits of this corroboration: the database is local, git-ignored and not available to reviewers, and it records the setting the application stored, not the execution logs. It contains five Phase F-era results while the handoff and `phase-f-closure.md` refer to four live acceptance tests, so which four correspond to the accepted tests cannot be determined without the original logs. The handoff claim remains a handoff record until the logs are produced. The "four owner-executed live acceptance tests" wording in `phase-f-closure.md` is unchanged.

Verification of the effective configuration: `tests/test_independent_retrieval_default_rh3.py` drives the real orchestrator (mocked model and retrieval calls) with the variable unset, set to `true`/`TRUE`/`1`, and set to `false`/`FALSE`/`0`. Unset and true retrieve independently (more than one retrieval call, evidence catalog present, no shared-retrieval warning) and record `independent_retrieval=true` on the result and on the persisted payload. False retrieves once, shares Witness evidence, has no evidence catalog and records `false`. A further test shows the verdict, score and policy versions are identical across the two configurations for the same model outputs.

### Version metadata

`uv version 2.0.0` updated `pyproject.toml` and `uv.lock`. `__version__`, `HealthResponse.version` (now defaulting to `__version__` instead of a duplicate literal), `/health`, `/health/ready`, the FastAPI application and OpenAPI document, and `apps/web/package.json` all report `2.0.0`. `tests/test_version_consistency.py` asserts that they agree, that the uv lock project entry matches, and that the scoring and aggregation identifiers are unchanged. The uv-generated lockfile diff was verified: the set of 142 locked packages, versions, sources, hashes and dependency edges is identical apart from the project entry (`0.1.0` to `2.0.0`). uv 0.13.13 also rewrote the lock `revision` from 3 to 5 and the platform markers on the `cuda-toolkit` optional dependency entries. These two are serialization-format changes made by the supported uv mechanism, not dependency changes; the lock was not edited by hand. `uv lock --check` and `uv sync --extra dev --locked` pass. CI uses the unpinned latest uv through `astral-sh/setup-uv@v5`, so the revision 5 lock is validated by the feature-branch CI run (release sequence step 4).

### Historical and rollback compatibility

New tests (`tests/test_historical_compatibility_rh3.py`) show that a V1 result and a pre-Phase-F stamped result keep their recorded interpretation under the new default and version: no effective configuration is attached on read, a missing independent retrieval flag reads as shared retrieval, a recorded flag wins over the current setting, the premature policy stamp is preserved and not restamped, and an unknown result identifier is a 404.

Rollback rehearsal (`scripts/rehearse_v1_rollback.py`, run from `apps/api` with `uv run python ../../scripts/rehearse_v1_rollback.py`): the script extracts the `v1-baseline-36e3d15` source with `git archive` into a temporary directory, writes five deterministic V2 results (four Phase F walkthrough scenarios including a historical premature-stamp result, plus one independent retrieval result with traces, evidence catalog and validation warnings) into an isolated temporary SQLite file with the V2 database layer, then starts a separate interpreter that imports the V1 package (version `0.1.0`), reads the same file with the V1 `Database` and requests each result through the V1 FastAPI route `GET /tribunal/results/{id}`. No local database, upload directory, Chroma index or fixture is read or written. Result: V1 read and served all five V2 results with HTTP 200.

Differences in V1 interpretation of V2 results:

- V1 ignores and does not serve every V2 additive field: `retrieval_traces`, `evidence_catalog`, `effective_configuration`, `reliability_scoring_version`, `overall_verdict_policy_version`, `verdict_distribution`, `unverified_share`, `material_contradictions`, `material_contradiction_count`, `final_ruling_validation_status`, `revision_evidence_chunk_ids`, `stage_telemetry`, `validation_warnings`. Rolled-back users lose the claim-support transparency fields and the contradiction alert. Nothing is deleted from storage.
- V1 does not serve the optional `evidence_adequacy` field on Judge verdicts.
- V1 displays the stored `overall_verdict` and `reliability_score` unchanged. V2 stored the distribution-derived overall verdict, so a rolled-back deployment shows the V2 overall verdict for V2 results (for example Partially Supported for nine Supported claims and one Contradicted claim) and cannot recompute or explain it.
- V1 reads only the payload column. The SQLite `overall_verdict` column holds the canonical label for new V2 rows and `Verdict.X` text for older rows; V1 does not read it. Rows written by V1 after a rollback use the older `Verdict.X` column text, which V2 also reads from the payload.
- Not exercised: the V1 web client, V1 evaluation endpoints against V2 data, and V1 behavior on Chroma indexes (the rehearsal does not touch Chroma). This rehearsal does not establish complete rollback compatibility. It establishes that V1 can read and serve V2 stored results through its database reader and result route.

### Production dependency reproducibility

Finding in RH3, correction implemented in RH3.1 (below). See [deployment.md](deployment.md#production-dependency-reproducibility).

### Deferred (explicitly not done in RH3)

Node.js 20 action deprecation warnings, a Playwright upgrade and runner standardization, repository-wide formatting (`ruff format`), supplemental claim candidates, UI loading and progress improvements, and validation of the failure-only artifact upload.

### Verification results

See the verification record in [release-notes-v2.0.0.md](release-notes-v2.0.0.md#verification-record).

## RH3.1: Production dependency reproducibility and final test isolation

Status: implemented on top of `6476512` together with RH3, container-verified locally on amd64 under emulation, accepted by the owner after independent review. **Not merged, tagged, released or deployed.**

### Production Dockerfile (authorized correction)

`apps/api/Dockerfile` installs runtime dependencies from `uv.lock` through a hashed `uv export` (project and `dev` extra excluded) with `--require-hashes --no-deps`, pins uv to `0.13.13`, and installs the project with `--no-deps`. The optional `INSTALL_LOCAL_EMBEDDINGS=1` path uses the locked `local-embeddings` extra through the same export, and the previous unlocked CPU `torch` branch is removed. A new `apps/api/.dockerignore` keeps environment files, credentials, git metadata, databases, diagnostics, data, virtual environments, caches, tests and reports out of the build context used by Render and both compose files. The selected approach, the reason `uv sync` was not used, the full verification table, and the remaining build-time limitations are in [deployment.md](deployment.md#production-dependency-reproducibility).

**Container verification (linux/amd64, default image) passed**, run on an Apple Silicon host with Docker 29.4.3 and emulated amd64, so native amd64 hardware was not exercised. The build used the real `apps/api` context (1.14 MB) with the repository Dockerfile and installed 100 packages from the hashed lock export, which match the marker-evaluated lock entries with nothing missing, extra or mismatched and no development packages. The container started and became healthy, `/health` reported `2.0.0`, `/health/ready` returned `ready`, independent retrieval defaulted to true, production diagnostics were denied, storage landed in the mounted `/app/data` and survived a restart, all 11 runtime assets were present, and no environment files, databases, diagnostics, tests or credential files were found in the image. The local-embeddings image also built on amd64 (132 locked packages, `torch` and `sentence-transformers` import, 3.08 GB), but startup with local embeddings and model inference were not exercised. Not exercised: native amd64, an arm64 container, the real Render build, compose builds, and image layer history. Details are in [deployment.md](deployment.md#verification-status).

**Closure correction:** the Dockerfile now prepopulates the tiktoken `cl100k_base` cache at build time in `/opt/tiktoken-cache` (`TIKTOKEN_CACHE_DIR`), using the locked tiktoken package and its built-in SHA-256 check. The rebuilt default amd64 image started with networking disabled, became healthy, served `/health` (2.0.0) and `/health/ready`, and tokenized as root and as an unprivileged user. Runtime dependencies are unchanged (100 of 100 match the lock). Offline startup is not AI inference: model calls, embeddings for retrieval and ingestion still need external services. See [deployment.md](deployment.md#tokenizer-cache-offline-startup).

### Lockfile (uv 0.13.13)

Package names, versions (except the project entry), sources, wheels, hashes and dependency edges are unchanged. The only differences are the lock `revision` (3 to 5) and the removal of the `marker` field on ten `cuda-toolkit` optional dependency entries, which are serialization changes. The hashed exports for the default and local-embeddings configurations are identical before and after. GitHub Actions acceptance of the new lock is pending an authorized push.

### Diagnostic test isolation

`tests/test_diagnostics_security_e4.py` previously created and deleted a file in the real `data/diagnostics` directory, so every backend run changed that directory's modification time. It now checks the repository ignore rules in an isolated temporary git repository that reuses the real `.gitignore`, for each of the three artifact name prefixes, and asserts that only the placeholder is stageable. The real directory is no longer touched: the real-repository check is read-only (`git ls-files`, which also asserts the placeholder is tracked). The production-blocked test now points `DIAGNOSTICS_DIRECTORY` at a temporary path and asserts the directory is not created. Every prior assertion is preserved and the isolated test is stronger (three prefixes, staging check, tracked placeholder). The directory modification time was unchanged across a run of this file. Existing artifacts, directory permissions, databases and Chroma indexes were not accessed.

Additional findings reported alongside this file (the first was corrected in the closure, the others need no change):

- Backend tests did not pin `DIAGNOSTICS_DIRECTORY` globally (reported in RH3.1, **corrected in the closure**, see below).
- `tests/test_config.py::test_monorepo_root_when_data_present` only reads the real `data` directory (no writes).
- RH3 itself opened the local result database read-only. That first open created empty `-wal` and `-shm` side files, which were removed (they were created by that read-only open and held no data, and the database file was unchanged). Future historical verification must use isolated fixtures or safely obtained snapshots, and must not delete SQLite side files belonging to an existing database.

### Smoke-test parameters recorded

Cost budget USD 0.50 (a budget checked after the run, not an enforced ceiling), at most 13 logical LLM calls, warm latency target 90 s, cold start recorded separately, provider retries and embedding requests reported separately from logical calls, and a successful bounded correction is not by itself a failure. See [deployment.md](deployment.md#production-smoke-tests-step-9-and-tolerances). No live evaluation was run.

### RH3.1 closure

- **Tokenizer cache:** implemented and verified as described above.
- **Centralized diagnostic isolation:** the shared autouse fixture in `tests/conftest.py` now sets `DIAGNOSTICS_DIRECTORY` to a temporary directory (not created) for every test. Process environment overrides a developer `.env`, so ordinary tests cannot write diagnostic artifacts into the real `data/diagnostics` directory even if a dotenv enables diagnostics and points there. This had been reported as a finding and had not been implemented until the closure authorization. The one test that asserts the declared default (`test_default_settings_use_the_repository_diagnostics_directory` in `test_diagnostics_filesystem_rh2.py`) removes the variable for its own scope and only reads the setting. Two new tests in `test_diagnostics_security_e4.py` assert that the fixture resolves to the temporary path and that a dotenv naming the real directory cannot override the process environment. All existing security assertions are unchanged.
- **Optional local embeddings disposition:** not redesigned for V2.0. The verified amd64 image is 3.08 GB with CUDA-enabled PyTorch dependencies, and `torch` and `sentence-transformers` import. Local model download and embedding inference remain unverified. The Render path uses OpenAI embeddings and does not set `INSTALL_LOCAL_EMBEDDINGS`.
- **Results:** backend 1386 passed under the default and both retrieval settings, coverage 92.02%, Ruff clean, `uv lock --check` clean, `git diff --check` clean, real `data/diagnostics` modification time unchanged. Frontend checks were not repeated (no frontend change).

## Independent review and owner acceptance (RH3 and RH3.1)

- **Reviewer:** King Bob IV. **Outcome:** APPROVE, with no release-blocking findings.
- **Owner acceptance:** the project owner accepted RH3 and RH3.1 on the basis of that review and authorized a single commit, `feat: prepare Hallucination Tribunal v2.0 release`, and a push to `origin/feature/hallucination-tribunal-v2`. The only work after the review was documentation reconciliation (the repository-wide coverage figure in the release notes was corrected to the final local figure of 92.02%). No executable behavior changed.
- **Sandbox limitations of the review:** the reviewer ran in a restricted sandbox in which three tests could not run. Those three tests are **not** recorded as independently passing. They were run only in the local verification described in this document (backend 1386 passed under the default and both independent retrieval settings, run with network access), which is the author's own result and not an independent confirmation. The independent review also did not exercise Docker, so the container verification above is likewise the author's local result.
- **Still required (unchanged by this acceptance):**
  - GitHub Actions results for the pushed commit, including acceptance of lockfile revision 5 and the first run of the failure-only Playwright artifact upload. They are reported separately after the push and are not part of the committed documentation.
  - Owner confirmation of the externally managed Render, Vercel and GitHub settings and of the live Render build path (linux/amd64, `apps/api/Dockerfile`).
  - The 12-step V2.0.0 release sequence in [deployment.md](deployment.md#release-sequence-for-v200), including merge, tag and deployment, each of which needs separate owner authorization.
  - The hosted production smoke test with its approved parameters (USD 0.50 non-enforced budget, at most 13 logical LLM calls, 90 s warm latency target, cold start recorded separately). No live evaluation has been run.

## V2.0.1: claim extraction correction patch

Status: implemented on branch `fix/v2.0.1-claim-extraction`, created from `origin/main` at `0de7764` (V2.0.0). Not committed, pushed, tagged or deployed pending owner review.

- **Trigger:** the first production evaluation (result `cb6e4eeb-e8ce-4659-a4ba-a607e5993670`) failed closed after the extraction correction pass: 5 logical calls, 0 retries, no claims adjudicated. Recorded warnings were `CLAIM_EXTRACTION_EXPANSION` twice and `CLAIM_EXTRACTION_INCOMPLETE` in both the initial and the correction attempt.
- **Root cause:** the correction call sent a byte-identical prompt. The assessor's omitted assertions were reduced to a count and the filter's rejection reasons never reached the extractor, so the same faithful-but-reworded claims were dropped again. The prompt also did not tell the extractor that claims are lexically checked against the answer.
- **Fix:** feedback-aware single correction pass, prompt alignment, a single source of truth for expansion tokens, and a counts-only attempt summary log. Validators, thresholds, the correction limit, fail-closed behavior, scoring identifiers and the independent retrieval default are unchanged.
- **Evidence:** the recorded Witness answer and warning sequence are committed as a sanitized fixture with its provenance (copied from the UI, not byte-verified; warnings from Render logs; raw model outputs unavailable). Every model response in the regression tests is scripted. The tests reproduce the failure conditions; they are not an exact incident replay, because the original rejected claim texts are unavailable.
- **Red/green check:** `tests/test_correction_prompt_behavior_v201.py` uses only interfaces present in V2.0.0. Run unchanged in an isolated V2.0.0 worktree (`0de7764`) it fails by assertion (the correction prompt equals the first prompt); on V2.0.1 it passes.
- **Possessive normalization (owner-approved):** possessive `'s`, trailing apostrophes and curly apostrophes are normalized in lexical token comparison, shared by Witness and revised-answer extraction. The recorded answer shows the effect: "Pink Floyd's" made "Floyd" a novel token in every claim naming the band without the possessive. No stemming, hyphen splitting, synonym handling or contraction changes, and no threshold changes. Hyphen handling is deferred.
- **Version:** 2.0.1 (api package, lock project entry, web package, tests).

## V2.0.2: Final Revision correction feedback patch

Status: implemented on branch `fix/v2.0.2-final-revision`, created from `origin/main` at `bb61e21` (V2.0.1). Not committed, pushed, tagged or deployed pending owner review.

- **Trigger:** a V2.0.1 production evaluation (result `a89eab62-b628-4363-9441-53f40227f190`, correlation `d6aeeb0d-5143-4f17-a9a2-875c72614074`) failed Final Revision after the single correction. Observed messages: no single valid primary docket claim for one revised claim, `contradicted_by_evidence` for an unsupported connection between sonic effects and early bookings, and `REVISION_VALIDATION_FALLBACK`.
- **Root cause (confirmed in code):** the correction call received only raw problem strings. They cited revised-claim identifiers the reviser never sees, carried no assertion text, used the same message for zero and for several docket ids, and embedded assessor rationale unfenced. The prompts also did not forbid combining separate docket claims into a relationship, and the extraction instruction to decompose "when necessary" sat in tension with the assessor's exactly-one-primary rule. The which-attempt and which-failure-mode split for the incident cannot be recovered because the raw payloads were not recorded.
- **Fix:** typed feedback records emitted at each validation site, a bounded, fenced correction feedback block with code-authored guidance, atomic-assertion and anchored-relationship prompt rules, and a counts-only `revision_validation_attempt_summary` log event. Validators, warning codes, schemas, the correction limit, call ceilings and the conservative fallback are unchanged. The reviser cannot declare associations and the code never selects a candidate.
- **Evidence:** the observed facts are a sanitized fixture with provenance. All model responses in tests are scripted and synthetic, and the tests reproduce failure conditions rather than replaying the incident. Separate cases cover a reviser-generated compound assertion that is split after feedback, an atomic assertion given several docket ids by a defective assessor (still rejected), no, unknown and duplicate primary ids, and an unsupported causal relationship that stays rejected.
- **Red/green check:** `tests/test_revision_correction_prompt_behavior_v202.py` uses only interfaces present in V2.0.1. Run unchanged in an isolated V2.0.1 worktree (`bb61e21`) it fails by assertion (the correction prompt does not show the failing assertion); on V2.0.2 it passes.
- **Version:** 2.0.2 (api package, lock project entry, web package, tests).

## V2.0.3: Final Revision extraction correction patch

Status: implemented on branch `fix/v2.0.3-revision-extraction`, created from `origin/main` at `a6ef1f7` (V2.0.2). Not committed, pushed, tagged or deployed pending owner review.

- **Trigger:** V2.0.2 production result `a1198e48-35a3-495d-a6ed-cb8bc328d56f` failed Final Revision extraction (originating-span then lexical-expansion) and never reached semantic assessment.
- **Root cause (confirmed):** correction went to the reviser with generic extraction_incomplete guidance; the revision extraction prompt lacked lexical fidelity; there was no extractor-directed correction.
- **Fix:** shared correction budget (extractor XOR reviser), prompt alignment, counts-only revision extraction telemetry. Validators unchanged. No span-to-claim substitution.
- **Red/green:** `tests/test_revision_extraction_prompt_behavior_v203.py` fails on `a6ef1f7` and passes on V2.0.3.
- **Version:** 2.0.3 (api package, lock project entry, web package, tests).
