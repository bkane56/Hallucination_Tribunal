# V2.0 Release Hardening Tracker

Branch: `feature/hallucination-tribunal-v2`. Phase F baseline: `8f134c42530ab395588c527ee056fe7413d131d8` (committed and pushed; see [phase-f-closure.md](phase-f-closure.md)).

V2.0 release authorization remains pending. This document tracks hardening work that does not change the approved scoring policy.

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

Status: implemented on top of `e42e15e`, independently reviewed (approved with non-blocking findings, reconciled below), and **accepted by the project owner**. **GitHub Actions verification is pending**: the CI workflow had not been executed on GitHub Actions when this was written, and everything below was verified locally only. Not merged, tagged, released or deployed.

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

### Verification results (local only)

Backend (`apps/api`):

- `uv run pytest --cov=hallucination_tribunal --cov-report=term-missing`: 1309 passed (baseline 1075, plus 234 new RH2 tests), total coverage 91.86% against the 80% gate.
- Changed-code coverage: `tribunal/diagnostics.py` 100%, `constants/diagnostics.py` 100%, `models/domain.py` 100%. `core/db.py` is 76% overall; the lines changed in RH2 are covered and the uncovered lines predate RH2 (schema and document code).
- New tests: authorization matrix with real `Settings` construction from environment variables and `.env` files, secure filesystem behavior and race tests, and verdict serialization with historical compatibility.
- `uv run ruff check .`: all checks passed. `uv sync --extra dev --locked` and `uv lock --check` succeed.

Frontend (`apps/web`):

- `yarn lint`: clean. `yarn typecheck`: passes. `yarn test:coverage`: 14 files, 120 tests passed, thresholds met. `yarn build`: succeeded.
- `CI=true yarn test:e2e` (production build served with `yarn start`, no backend running): 8 passed.

### GitHub Actions status

**Subsequent CI verification pending.** Before the first run, the workflow was parsed as YAML and each command was run locally; `actionlint` was not available.

**First run (RH2 commit `64db5a8`, [run 49355871062](https://github.com/bkane56/Hallucination_Tribunal/actions/runs/49355871062)): failed.**

- API job: passed (locked sync, Ruff, pytest with coverage, tiktoken cache).
- Web job: install, lint, type check, unit coverage and build passed. **Install Playwright browser failed**, so the end-to-end tests were skipped.
- Cause: the `ubuntu-latest` image had migrated to Ubuntu 26.04 ([GitHub changelog](https://blog.github.com/changelog/2026-09-17-ubuntu-26-generally-available-and-latest-migration/)). The locked Playwright 1.60.0 reported "Playwright does not support chromium on ubuntu26.04-x64". This is a runner and tool incompatibility, not an application defect.
- The `if: failure()` upload step ran and reported success, but no artifact existed to upload (the run has zero artifacts), so the upload path has **not** been validated.
- No deployment was triggered. A warning reported that Node.js 20 actions (`checkout@v4`, `setup-node@v4`, `upload-artifact@v4`) are being forced onto Node 24.

**Correction (RH2-CI-01).** Only the web job is pinned to `runs-on: ubuntu-24.04`, with an explanatory comment in `ci.yml`. The API job remains on `ubuntu-latest`. Playwright, `package.json`, `yarn.lock`, coverage thresholds, quality gates and permissions are unchanged. The result of a run with the pin is pending and is recorded only after it executes.

**Deferred (not decided here):** evaluating a Playwright upgrade that supports Ubuntu 26.04, standardizing both jobs on one runner image, and the Node-related action deprecation warnings.

A green run alone will not exercise the failure-only Playwright report upload (`if: failure()`); it is validated only when an artifact is actually uploaded, for example by a real failure that produces a report, or by a deliberate failure in a separate, authorized run.

**Workflow permissions (review finding, not adopted).** The independent review recommended adding `actions: write` for artifact upload and cache operations. It is not implemented; `permissions: contents: read` is retained. Evidence from the pinned major versions and upstream sources:

- `actions/upload-artifact@v4` (4.6.2, bundles `@actions/artifact` ^2.3.2) authenticates its artifact service requests with `ACTIONS_RUNTIME_TOKEN` (`packages/artifact/src/internal/shared/config.ts` reads it, and `artifact-twirp-client.ts` sends it as a bearer credential). Its `action.yml` has no token input, and the `GITHUB_TOKEN` references in its bundle are in the REST helpers for deleting artifacts or downloading from other runs, which this workflow does not use.
- `actions/cache@v4` (4.3.0, `@actions/cache` ^4.1.0) authenticates with `ACTIONS_RUNTIME_TOKEN` (`cacheHttpClient.ts`) and its `action.yml` has no token input. The `astral-sh/setup-uv@v5` cache uses the same cache toolkit; its `github-token` input is only for rate limits when fetching uv.
- The upstream `upload-artifact` test workflow declares `actions: write`, but its only use is a cleanup job that calls the REST `deleteArtifact` API through `GITHUB_TOKEN`. That is deleting artifacts, not uploading them.
- Conclusion: no demonstrated requirement for `actions: write`. This is source analysis, not an observed run. If a real run shows an authorization failure on upload or cache, the permission must be re-evaluated with that evidence and explicit owner authorization.

### Remaining release-hardening items

- Confirm a successful GitHub Actions run after the web runner pin (pending; the first run failed at Playwright installation). A green run does not establish that the failure-only artifact upload path has executed.
- Deferred: Playwright upgrade evaluation, runner standardization, and the Node-related action deprecation warnings.
- Operators with an existing diagnostics directory must `chmod 700` it before diagnostics will write again.
- Repository-wide formatting after V2.0.
- Owner decision on the independent-retrieval default (currently `false`).
- Release notes with limitations (draft in `phase-f-closure.md`).
- Owner acceptance of earlier-phase exit-checklist items.
- Application version metadata remains `0.1.0`.
- V2.0 release authorization, merge, tag, and deployment remain pending. No V2.1 work may start until the owner signs V2.0 done.
