# Phase F Closure: Scoring Transparency and V2.0 Release Hardening

## Status

**Phase F is accepted.** The independent review (King Bob IV) approved Phase F with nonblocking comments. The owner accepted the Phase F implementation, the live application acceptance tests, the synthetic walkthrough, the D1 correction, and the O1 resolution.

**V2.0 release authorization remains pending** (RH3 prepared the release; see [release-hardening.md](release-hardening.md) and [release-notes-v2.0.0.md](release-notes-v2.0.0.md)). Phase F was committed and pushed to `feature/hallucination-tribunal-v2` at `8f134c42530ab395588c527ee056fe7413d131d8` (`feat(tribunal): complete Phase F scoring transparency and acceptance`). It has not been merged, tagged, or deployed. The nonblocking review findings and other release-hardening items below, and the open owner decisions, are tracked under "Remaining release blockers".

## What changed

- The overall verdict is derived from the distribution of final mechanically gated Judge verdicts (`overall_verdict_policy_version=v2_distribution_aggregate_v1`), not from the numeric score.
- The legacy numeric score is unchanged (`reliability_scoring_version=legacy_v1_mean`, weights, two-decimal rounding, `"Not Applicable"` for empty results). The API field name `reliability_score` is unchanged. The UI label is **Claim Support Score**.
- New results persist `verdict_distribution` (all five labels, including zeros), `unverified_share`, `material_contradiction_count`, `material_contradictions`, and `final_ruling_validation_status`.
- The UI shows the required disclosure, every verdict count, the Insufficient Evidence Share, a contradiction alert, emphasized Contradicted docket rows, and a Final Ruling validation line that is separate from claim-support metrics.

## Aggregation rules (first match wins)

Counts: S, P, U, C, N (Not Enough Evidence), total T. NEE share is `N / T`, compared with 0.5 using exact integer-count arithmetic.

- R0: T = 0 gives Not Enough Evidence.
- R1: all Contradicted gives Contradicted.
- R2: Contradicted with any Supported or Partially Supported gives Partially Supported, regardless of NEE share.
- R3: Contradicted mixed with Unsupported and/or NEE, no positive support: NEE when NEE share is at least 0.5, otherwise Contradicted.
- R4: all Unsupported gives Unsupported.
- R5: no Contradicted and NEE share at least 0.5 gives Not Enough Evidence (includes all NEE).
- R6: all Supported gives Supported.
- R7: no Contradicted, NEE share below 0.5, some positive support gives Partially Supported (includes all Partially Supported).
- R8: no Contradicted, NEE share below 0.5, no positive support (Unsupported with minority NEE) gives Unsupported.

All Contradicted implies Contradicted. The converse is not true: R3 can produce Contradicted for a mixed distribution.

## Definitions

- **Insufficient Evidence Share** (`unverified_share`): final gated NEE count divided by total adjudicated claims, rounded to four decimals. `null` for empty results. Unsupported claims are adjudicated findings and are not in the numerator.
- **Material contradiction**: every mechanically gated Contradicted verdict. A Contradicted verdict survives gating only with at least one valid authorized citation. No additional model call or materiality judgment is made.
- **Final Ruling validation status**: derived from execution metadata (revision telemetry and the existing failure flags) only. Values: `validated`, `validated_after_correction`, `conservative_fallback`, `revision_validation_failed`, `judge_citation_validation_failed`, `claim_extraction_failed`. When metadata does not establish a status the value is `null` and the UI shows "Validation status not recorded". Ruling text is never parsed, and absence of warnings is never read as success.

## Historical compatibility and nullable metadata

- Stored payloads are read through Pydantic defaults. Nothing is recomputed or overwritten, and no policy version is assigned on read.
- Missing metadata is distinguishable from computed zero: `material_contradiction_count` and `unverified_share` are `null` when not recorded; `verdict_distribution` is `{}` when not recorded, and a computed distribution always has five keys.
- **Unavoidable compatibility change:** `material_contradiction_count` previously defaulted to `0` and now defaults to `null` for payloads that lack it. The field was introduced in Phase A and was never populated, so it never carried a computed value. Consumers that read it as an integer must handle `null`. `unverified_share` and `final_ruling_validation_status` are new additive fields. The legacy request shape (`question`, `document_ids`, `top_k`) is unchanged.
- **Premature policy stamp (P10):** before Phase F the orchestrator wrote `overall_verdict_policy_version=v2_distribution_aggregate_v1` on every result although the overall verdict came from score thresholds. Such rows exist only if results were saved from the feature branch. They are left unchanged. Their stamp is not proof of Phase F aggregation. The recorded `verdict_distribution` is the discriminator: an empty distribution means the aggregation policy was not recorded, and the UI does not display the policy caption in that case. Phase F makes the stamp truthful for new results.
- The SQLite `overall_verdict` column and the stored payload are untouched for historical rows. No migration is required.

## Independent retrieval

Owner-confirmed from structured execution logs: all three December 12 Phase E.4.5.1 live acceptance executions ran with `independent_retrieval=True`. No paid evaluation was repeated. At Phase F closure the repository default was `TRIBUNAL_INDEPENDENT_RETRIEVAL=false`. Disposition update (RH3): the owner enabled independent retrieval by default for V2.0. The claim that the four Phase F live acceptance runs used independent retrieval comes from the December 14 development handoff and is not independently verified from execution logs; a read-only query of the local result database found all five Phase F-era results recording `independent_retrieval=true`. The evidence and its limits are in [release-hardening.md](release-hardening.md) (RH3).

## Verification results

Baseline before implementation: backend 482 passed, frontend 67 passed.

Backend (`apps/api`):

- `uv run pytest --cov=hallucination_tribunal --cov-report=term-missing`: 1043 passed. The previously documented NumPy reload issue did not occur in this run, so the import-NumPy-first workaround was not needed and was not used.
- Changed business-logic coverage: `tribunal/scoring.py` 100%, `models/domain.py` 100%, `models/schemas.py` 100%, `constants/tribunal.py` 100%, `tribunal/orchestrator.py` 98% (the 7 uncovered lines are pre-existing branches unrelated to Phase F, such as embedding-provider selection and the correction-applied outcome label), `api/routes.py` 77% (the new pass-through lines are covered; the uncovered lines are unrelated endpoints). Overall 92%.
- Tests include an exhaustive count-combination invariant suite (all vectors with total up to 6), the explicit decision table, NEE share boundaries at even and odd totals, legacy score golden values, real mechanical-gating integration on both the shared-retrieval and independent-retrieval orchestrator paths (invalid-citation Contradicted and unadequate Unsupported are gated to NEE and are not counted as contradictions or Unsupported), empty results, SQLite round trips of new payloads, raw historical SQLite rows (V1 and pre-Phase-F stamped), and API serialization.
- Ruff passes on all changed Python files. Repository-wide ruff reports 5 pre-existing unused-import findings in files this phase did not touch (`documents/service.py`, `test_chunking.py`, `test_models_coercion.py`, `test_scoring.py`, `test_scoring_extra.py`).
- `git diff --check`: clean.

Frontend (`apps/web`):

- `yarn test`: 108 passed. `yarn test:coverage`: statements 92.72%; new and changed files `ClaimSupportSummary.tsx`, `ContradictionBanner.tsx`, `FinalRuling.tsx`, `claimSupport.ts` at 100%, `utils.ts` 98.24%.
- `yarn lint`: no warnings or errors. `yarn build`: succeeded.
- `yarn tsc --noEmit` reports one pre-existing error in `src/lib/api/client.test.ts` (a `Response` cast), which this phase did not modify.
- Playwright (`yarn test:e2e`): 3 passed. Chromium was installed with `yarn playwright install chromium` into the sandbox cache outside the repository, and the run required an unsandboxed shell because the Next.js dev server cannot enumerate network interfaces inside the sandbox.

## Synthetic acceptance walkthrough (December 13, 2026)

Method: the real `/tribunal` page (Next.js dev server, Chromium via Playwright) rendered mocked `POST /tribunal/ask` responses. Payloads are deterministic and were generated by the production backend code paths (`summarize_claim_support`, `compute_reliability_score`, and the route serializer) with no model calls, by `apps/api/tests/fixtures/generate_phase_f_walkthrough_payloads.py`. Scenario 3 serializes the existing `pre_phase_f_v2_stamped_result.json` fixture unchanged. Output fixtures: `apps/web/e2e/fixtures/phase-f/`. Spec: `apps/web/e2e/phase-f-walkthrough.spec.ts` (`yarn playwright test e2e/phase-f-walkthrough.spec.ts`). No production application code, dependency, CI, or Git state was changed. The four owner-executed live acceptance tests are recorded by the owner and are not repeated here.

| Scenario | Observed in rendered components | Result |
| --- | --- | --- |
| 1. Nine Supported, one Contradicted | Tribunal Verdict "Partially Supported"; Claim Support Score "90%" with the required disclosure; counts S 9, P 0, U 0, C 1, NEE 0; "Insufficient Evidence Share: 0%"; policy caption "v2_distribution_aggregate_v1"; alert (`role="alert"`, 2px border) "Contradiction alert: 1 claim is contradicted by the evidence" listing the claim, the Judge reasoning, and evidence file `ai_usage_policy.md`; Final Ruling validation "Validated" | Pass |
| 1a. Docket emphasis | One row with `data-contradicted`, text prefix "CONTRADICTED:" (not color alone), 4px left border, semibold claim cell, bold badge; the nine Supported rows carry no marker | Pass (D1 corrected, see below) |
| 2. One Supported, one NEE | Tribunal Verdict "Not Enough Evidence"; score "70%"; counts S 1, NEE 1, others 0; "Insufficient Evidence Share: 50%"; no contradiction alert; no emphasized row | Pass |
| 3. Historical pre-Phase-F payload with premature stamp | Stored verdict "Not Enough Evidence" and score "50%" preserved (Phase F aggregation of the same Supported and Unsupported verdicts would be Partially Supported, so nothing was recomputed); "Verdict distribution not recorded for this historical result."; no count grid; "Insufficient Evidence Share: Not recorded"; "Final Ruling validation: Validation status not recorded."; caption "Distribution-based overall verdict aggregation was not recorded for this result."; the string `v2_distribution_aggregate_v1` appears nowhere on the page | Pass |
| 4. Newly computed empty distribution | All five counts "0"; score "Not Applicable"; "Insufficient Evidence Share: Not applicable (no adjudicated claims)"; no "not recorded" text; no alert; overall verdict "Not Enough Evidence" (rule R0) | Pass |

Screenshots (full page, 1280 px wide), in `docs/phase-f-walkthrough/`:

- `scenario-1-nine-supported-one-contradicted.png`
- `scenario-2-one-supported-one-nee.png`
- `scenario-3-historical-premature-stamp.png`
- `scenario-4-empty-distribution.png`

Scenario 4b (same empty result with an API-supplied `conservative_fallback` status) is asserted without a screenshot.

### Findings from the walkthrough

- **D1 (corrected, accessibility, minor):** the "Contradicted:" prefix `<span>` and the claim text in Contradicted docket rows were adjacent text nodes with no whitespace (spacing was a CSS margin only), so the cell text content read "Contradicted:External LLM APIs are banned outright." and assistive technology or copy-paste could run the two together. Owner-authorized correction in `ClaimDocket.tsx`: an explicit whitespace text node now follows the prefix, and the redundant `mr-1` margin was removed so the visual gap is unchanged. Preserved and re-verified: `data-contradicted`, the "Contradicted:" text prefix, the 4px left border, semibold claim cell, bold badge, row tint, and the `role="alert"` banner. Regression coverage: a Vitest assertion that the cell text content is exactly "Contradicted: Approval is required." and a Playwright assertion in scenario 1 that the cell text content is "Contradicted: External LLM APIs are banned outright." The temporary expected-failure guard was removed; no `test.fail` or skipped test remains in the web suite.
- **O1 (resolved, no production change):** the synthetic empty-result fixture shows "Validation status not recorded" because its payload carries no execution metadata, not because of a production defect. Final Ruling validation status is derived by `_final_ruling_validation_status` from revision telemetry (`used_fallback`, `generation_passes`, `correction_attempts`) and the existing failure flags only. Claim count and verdict distribution are not inputs. The actual live false-premise and explicitly empty document-scope executions ran the real revision stage, recorded a fallback, and correctly displayed "Conservative fallback applied". The synthetic fixture was generated without running a revision stage, so there was nothing to derive. An empty distribution therefore never implies successful validation, fallback, or failure. A mocked backend run with no revision telemetry returns `null` (covered by `test_empty_claims_store_computed_zeros_not_missing_metadata`), and scenario 4b in the walkthrough spec shows the same empty result displaying "Conservative fallback applied" when the API supplies that status, proving the display depends on the status field and not on the distribution.
- A mistaken assumption in an early draft of the spec (that Contradicted rows sort first) was a test error, not an application defect: the docket sorts by verdict label or confidence, as before Phase F.

Verification after the D1 correction: `yarn lint` clean, `yarn test` 109 passed (14 files), `yarn test:coverage` 92.73% statements overall (`ClaimDocket.tsx` 92.5%), `yarn build` succeeded, full Playwright suite 8 passed (5 walkthrough tests including scenario 4b, plus the 3 existing flow tests), no expected-failure tests, `git diff --check` clean. The scenario 1 screenshot was regenerated by this run. The visual layout is unchanged.

## Independent review and owner acceptance

Reviewer: King Bob IV. Outcome: Phase F approved with nonblocking comments. Owner acceptance recorded for: the Phase F implementation, the four live application acceptance tests, the synthetic acceptance walkthrough, the D1 correction, and the O1 resolution.

### Independent review nonblocking findings

All three findings are nonblocking and are scheduled for V2.0 release hardening. No change was made for them in Phase F. This closure is documentation only.

**F-NB01: Exhaustive aggregation test strength.** The exhaustive count-combination tests (`tests/test_scoring_v2_aggregation.py`) check invariants rather than independently specified expected labels for every count vector. For example, an all-Supported distribution misclassified as Partially Supported could satisfy the existing exhaustive invariants, although the explicit decision-table tests cover that case. Disposition: nonblocking. Strengthen the exhaustive aggregation assertions during V2.0 release hardening.

Disposition update (RH1, see [release-hardening.md](release-hardening.md)): resolved in RH1, accepted, committed and pushed at `e42e15e`. Independently specified label regions are checked for every count vector with total up to 8, and label-substitution mutants are shown to be detected. No production aggregation code changed.

**F-NB02: Exact threshold regression.** The existing boundary test of 4999 Not Enough Evidence verdicts out of 10000 does not distinguish exact arithmetic from four-decimal rounding. Add 5000 NEE verdicts out of 10001 as a regression case: the actual share is below 0.5 but rounds to 0.5000 at four decimal places. The implementation correctly uses `Fraction` and integer counts, so this is a test improvement only. Disposition: nonblocking. Add the test during V2.0 release hardening.

Disposition update (RH1): resolved in RH1, accepted, committed and pushed at `e42e15e`. The three specified distributions and the equivalent R3 residual distributions are covered, each with a rounded share of 0.5000. No production code changed.

**F-NB03: Redundant fallback presentation.** The older Final Ruling banner still keys off `REVISION_CONSERVATIVE_FALLBACK`. A specific citation or revision validation failure can therefore display both its specific validation status and the generic conservative fallback banner. The live acceptance tests also demonstrated redundant conservative fallback wording. Disposition: nonblocking presentation cleanup during V2.0 release hardening. Specific failure explanations must be preserved.

Disposition update (RH1): resolved in RH1, accepted, committed and pushed at `e42e15e`. `FinalRuling.tsx` now uses the structured `final_ruling_validation_status` when recorded and no longer repeats the fallback wording; the legacy warning-driven banner is kept only when no structured status is recorded. Backend status derivation is unchanged.

### Other known release-hardening items

These are implementation-session observations. They are not independent review findings and are tracked separately from F-NB01 to F-NB03. None is blocking.

- Frontend coverage, production build, and Playwright were not CI gates when Phase F closed. RH2 (RH2-04) added them to the workflow, which later succeeded on GitHub Actions ([run 49357906498](https://github.com/bkane56/Hallucination_Tribunal/actions/runs/49357906498)). The failure-only artifact upload remains unvalidated. See [release-hardening.md](release-hardening.md).
- `yarn tsc --noEmit` reported one pre-existing error in `src/lib/api/client.test.ts`, and repo-wide ruff reported five pre-existing unused-import findings in files outside Phase F. Both were corrected in RH1 (RH1-04, RH1-05), accepted, committed and pushed at `e42e15e`.
- The SQLite `overall_verdict` column was written with `str(result.overall_verdict)` (the text `Verdict.SUPPORTED`). RH2-03 writes the canonical label for new rows; historical rows are not migrated.
- App version metadata was `0.1.0` at Phase F closure and is `2.0.0` as of RH3.

## Verification limitations

- No paid live-model evaluation was run. Semantic adjudication quality, and the effect of the new overall policy on real model output, are not measured here.
- The synthetic walkthrough used mocked API responses with backend-generated payloads. It does not exercise live model output; the four owner-executed live acceptance tests cover that.
- At Phase F closure CI ran the backend suite with the 80% repository gate and the frontend lint and unit tests only. RH2 expands the gates; see [release-hardening.md](release-hardening.md).
- Final Ruling status cannot distinguish every historical case. Results without revision telemetry are shown as "Validation status not recorded".

## Known limitations for release notes (draft)

- The Claim Support Score is a heuristic over adjudicated claims. It is not factual accuracy, answer completeness, or question relevance.
- The claim docket is closed after Witness extraction. Omitted material facts cannot be adjudicated.
- Temporal faithfulness and semantic adjudication are model-assessed and uncalibrated.
- Historical results do not contain verdict distribution, Insufficient Evidence Share, contradiction metadata, or Final Ruling validation status.
- Evaluation `aggregate_metrics.verdict_distribution` (pass and fail counts) is a different metric from the per-result `verdict_distribution`.

## Remaining release blockers

Updated by RH3. V2.0 release authorization is pending. The owner decisions below are recorded; none authorizes a merge, tag, release or deployment.

- Independent-retrieval default: decided. Enabled by default for V2.0; `false` stays supported. Implemented in RH3.
- Release hardening: RH1 and RH2 are accepted and RH2 is CI verified. RH3 and RH3.1 were independently reviewed (APPROVE, no release-blocking findings) and accepted by the owner, and are committed to the feature branch. CI results, the release sequence, merge, tag, deployment and the hosted smoke test remain outstanding. See [release-hardening.md](release-hardening.md).
- Release notes with limitations: [release-notes-v2.0.0.md](release-notes-v2.0.0.md).
- Earlier-phase exit-checklist items (every claim evaluated, citation validation, grounded revision with bounded correction): accepted by the owner on the basis of the accepted implementation and verification records.
- Version metadata: `2.0.0` (RH3). Tagging, merge and deployment follow the release sequence in [deployment.md](deployment.md) and need explicit authorization.
- Production dependency reproducibility: the Dockerfile now installs from `uv.lock` (RH3.1). The default image passed local linux/amd64 container verification (emulated); the live Render build path needs owner confirmation. The tiktoken encoding is now cached in the image and offline startup was verified. See [deployment.md](deployment.md#production-dependency-reproducibility).
- No V2.1 work may start until the owner signs V2.0 done.
