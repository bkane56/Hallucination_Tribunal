# V2.0 Release Hardening Tracker

Branch: `feature/hallucination-tribunal-v2`. Phase F baseline: `8f134c42530ab395588c527ee056fe7413d131d8` (committed and pushed; see [phase-f-closure.md](phase-f-closure.md)).

V2.0 release authorization remains pending. This document tracks hardening work that does not change the approved scoring policy.

## RH1: Scoring tests, presentation and code quality

Status: implemented in the working tree on top of `8f134c4`. **Not committed.** Awaiting owner review.

### Scope

F-NB01, F-NB02, and F-NB03 (independent review nonblocking findings), RH1-04 (TypeScript quality), RH1-05 (repository-wide Ruff), and RH1-06 (documentation). Out of scope and untouched: diagnostic security, SQLite persistence, CI configuration, the independent-retrieval default, aggregation policy, numeric scoring, prompts and retrieval, model calls, supplemental docket, completeness and relevance scoring, application version, Phase G and V2.1, and commit, push, merge, tag, and deployment.

### Baseline (before any change)

- Branch `feature/hallucination-tribunal-v2`, HEAD `8f134c42530ab395588c527ee056fe7413d131d8`, clean working tree.
- Backend: 1043 tests passed. Ruff: 5 F401 findings. (In the restricted sandbox the suite cannot download the tiktoken encoding; it was run with network access.)
- Frontend: 109 tests passed. `yarn tsc --noEmit`: 1 error (`src/lib/api/client.test.ts(114,40)` TS2352).

### Findings and corrections

| ID | Finding | Correction | Status |
| --- | --- | --- | --- |
| F-NB01 | Exhaustive count-vector tests checked invariants, not the exact label | `tests/test_scoring_v2_aggregation.py`: five flat label regions (Supported, Partially Supported, Unsupported, Contradicted, Not Enough Evidence) are specified with integer arithmetic and no first-match ordering. For all 1287 count vectors with total up to 8, exactly one region must hold and the production label must equal it. Explicit checks cover the empty distribution, "only all Supported produces Supported", all Contradicted, contradiction precedence, and the exact NEE threshold. 13 label-substitution mutants (for example all-Supported relabelled Partially Supported, NEE tie relabelled Partially Supported, residual Contradicted relabelled NEE) are each shown to be detected. The original invariant test and decision table are preserved. | Implemented, uncommitted |
| F-NB02 | 4999 of 10000 does not distinguish exact arithmetic from four-decimal rounding | Added 5000 of 10001 (Partially Supported), 5000 of 10000 (NEE), and 5001 of 10001 (NEE), all Supported otherwise, plus the same three threshold positions in the R3 residual policy (Contradicted with Unsupported and NEE, no positive support). Each case asserts a rounded `unverified_share` of 0.5 and an overall verdict that follows the exact ratio, through both `compute_overall_verdict` and `summarize_claim_support`. | Implemented, uncommitted |
| F-NB03 | Redundant conservative fallback wording in Final Ruling | `FinalRuling.tsx` uses the structured status when it is recorded. A recorded `conservative_fallback` shows one status line plus a note that does not repeat the label ("This Final Ruling is not the unverified Witness draft; see revision notices below."). The three specific failure statuses (revision validation, Judge citation validation, claim extraction) show their status plus a pointer to the specific revision notice, with no generic fallback banner. Validated and validated-after-correction add no note. With no recorded (or an unrecognized) status, the legacy fallback-warning banner is unchanged. Revision notices, the separation from claim-support metrics, and `role="status"` are preserved. Backend status derivation is unchanged. A recorded status takes precedence over a contradictory legacy warning. New copy lives in `lib/constants/claimSupport.ts`, and `isRecordedValidationStatus` in `lib/utils.ts` is the single source for "is this a status we recorded" (it also ignores inherited object keys such as `constructor`). | Implemented, uncommitted |
| RH1-04 | `tsc --noEmit` failed at `client.test.ts(114)` | The mock `{ ok, statusText, json: async () => { throw } } as Response` did not overlap `Response`. It is replaced by a real `new Response("<html>not json</html>", { status: 500, statusText: "Server Error" })`, which exercises the same non-JSON failure path through the production `json().catch(...)` fallback. No suppression, no `any`, no setting changes, no production change. | Implemented, uncommitted |
| RH1-05 | 5 unused-import findings | Removed `import shutil` from `documents/service.py` and `import pytest` from `test_chunking.py`, `test_models_coercion.py`, `test_scoring.py`, and `test_scoring_extra.py`. Each was confirmed unreferenced (no `shutil.` use in that module, no `pytest.` use in those tests, no patch target naming `documents.service.shutil`), and both are stdlib or test-runner imports with no import-time side effects. `evaluations/service.py` keeps its own `shutil` import. No bulk formatting. | Implemented, uncommitted |
| RH1-06 | Documentation | This document, and `phase-f-closure.md` updated with the `8f134c4` commit reference and accurate dispositions. | Implemented, uncommitted |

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

### Remaining release-hardening items

None of these were changed in RH1.

- Review and commit the RH1 working tree.
- CI does not gate frontend coverage, production build, or Playwright (CI configuration changes require separate approval).
- The SQLite `overall_verdict` column is written with `str(result.overall_verdict)` (pre-existing; persistence changes were out of scope).
- Owner decision on the independent-retrieval default (currently `false`).
- Release notes with limitations (draft in `phase-f-closure.md`).
- Owner acceptance of earlier-phase exit-checklist items.
- Application version metadata remains `0.1.0`.
- V2.0 release authorization, merge, tag, and deployment remain pending. No V2.1 work may start until the owner signs V2.0 done.
