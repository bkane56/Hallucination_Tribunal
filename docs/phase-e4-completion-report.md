# Phase E.4 Completion Report

Status: ready for independent review. No commit, push, merge, deploy, scoring change, IR-default change, or Phase F work was performed. No paid live-model evaluation was executed.

Baseline commit for comparison: `17a163f` (`chore: restrict Vercel automatic deployments to main and develop`). All E.4 work remains uncommitted in the working tree.

---

## 1. Executable live-model evaluation harness

Implemented under `apps/api/src/hallucination_tribunal/live_eval/`.

| Requirement | Implementation |
|---|---|
| Executable CLI / gated harness | `python -m hallucination_tribunal.live_eval.cli` |
| Synthetic fixtures | Package `live_eval/fixtures/cases.json` + `data/evals/phase_e4_live/` |
| Categories | `deterministic`, `prompt_contract`, `live_behavioral`, `developer_acceptance` |
| Provider / model config | Settings-driven; recorded in run summary JSON |
| Independent retrieval config | `--independent-retrieval default|true|false` |
| Expected vs observed | Per-case `expected` / `observed` / `failure_category` |
| Stage latency + logical LLM calls | `StageTelemetry` on live behavioral runs |
| Repeatable instructions | CLI docstring + `docs/evaluation-plan.md` |
| Isolation from CI | `pyproject.toml` `addopts = "-m 'not live_llm'"`; paid path requires `TRIBUNAL_LIVE_EVAL=1` and `--authorize-paid-llm` |
| Mocked harness tests | `tests/test_live_eval_harness.py` |

Dry-run executed (no paid LLM): categories `deterministic,prompt_contract,developer_acceptance` wrote `/tmp/e4_live_eval_dry.json` with all cases passing.

---

## 2. Coverage

`hallucination_tribunal.tribunal.claim_extraction`: **95%** (150 stmts, 7 miss). Target ≥90% met.

Behavioral coverage in `tests/test_claim_extraction_e4.py` includes invented assertions, invalid originating spans, changed negation / modality / exclusivity / temporal scope, omitted material assertions, malformed and inconsistent faithfulness assessments, successful and failed bounded correction, provider failure, and empty extraction.

Document-scope None / `[]` / nonempty regression coverage: `tests/test_document_scope_e4.py` plus LT regressions in `tests/test_phase_e4_regressions.py`, covering DB / Chroma / memory vector store / orchestrator filter boundaries.

Pre-existing module gaps outside new E.4 logic were not used as a substitute for E.4 coverage.

---

## 3. Legacy Judge ADEQUATE evidence adequacy

`tests/test_legacy_judge_adequate_e4.py` demonstrates:

- Shared retrieval `ClaimSearchStatus.ADEQUATE` + model `on_topic` + empty `supporting_sources` → remapped to **Not Enough Evidence** (not Unsupported).
- Same path with an examined cite may remain Unsupported.
- Citation and claim-ID validation gates remain intact.

Semantic gap closed without architectural deviation: Unsupported now requires examined cites; `on_topic` alone is not evidentiary adequacy. `judge.yaml` documents the examined-cite rule. Verdict fixtures `absent` and `relevant_unsupported` expected outcomes updated to NEE when cites are empty.

---

## 4. Evidence budget single source of truth

- `MAX_CHUNK_CHARS_IN_REVISION` removed from runtime constants.
- `truncate_chunk_text` / assemble path resolve via `resolve_revision_evidence_budgets()` → settings (`revision_max_chunk_chars` defaulting from chunk size, currently **900** / total **12000**).
- Temporary constant-preservation regression replaced by `test_permanent_budget_contract_uses_chunk_size_not_hardcoded_1200`.
- Oversized-chunk truncation, exact serialized budget accounting, and prohibition on truncated evidence establishing semantic support preserved in existing revision tests.

---

## 5. Diagnostic artifact security

| Check | Result |
|---|---|
| `.gitignore` ignores `data/diagnostics/*` | Yes |
| Placeholder `!data/diagnostics/.gitkeep` | Yes |
| `git check-ignore -v` on artifact | ignored by `data/diagnostics/*` |
| API response exposure | `TribunalResult` fields exclude diagnostics (`test_diagnostics_security_e4.py`) |
| Production activation | Blocked even with flag (`APP_ENV=production` / Vercel) |
| Opt-in | Requires `tribunal_dev_diagnostics` + local non-prod |

`data/diagnostics/` may appear untracked until `.gitkeep` is intentionally added; diagnostic payloads cannot be committed under current ignore rules.

---

## 6. Implementation plan reconciliation

| Planned file | Disposition |
|---|---|
| `judge.yaml` | **Modified.** Examined-cite / Unsupported adequacy language. |
| `query_builder.py` | **Unchanged.** Already claim-first (`build_prosecutor_query` / `build_judge_query`). |
| `TribunalPanel.tsx` | **Modified.** Distinguishes Prosecutor failure vs legitimate zero objections. |
| `FinalRuling.tsx` | **Modified.** Surfaces `VALIDATION_FALLBACK` / revision notices without stale duplicates. |
| `retrieval/service.py` | **Unchanged.** Scope enforcement lives in DB / Chroma / memory stores + orchestrator filter; service already forwards `document_ids`. |
| Frontend request construction (`client.ts`) | **Modified.** Omits vs sends `document_ids: []` correctly. |

No files were modified solely to match the original inventory.

Verified behaviors: Judge prompt contract, claim-first retrieval queries, Prosecutor failure presentation, warning presentation, end-to-end document selection semantics (None / [] / nonempty).

---

## 7. Retrospective LT baseline reproduction

**Classification: retrospective comparison, not pre-implementation fail-first evidence.**

Non-destructive isolated worktree at `HEAD` (`17a163f`). Probe file existed only in `/tmp` worktree (removed after run). Results:

| Probe | Pre-E.4 (`17a163f`) | Current working tree |
|---|---|---|
| `document_ids=[]` | Kept all sources (falsy → unscoped) | Kept 0, leaked out-of-scope |
| Unsupported + on_topic + empty cites | Remained Unsupported | Forced Not Enough Evidence |
| Invented claim not in Witness | Accepted by `extract_claims` | Dropped by origin/expansion + faithfulness |
| Revision truncate default | `MAX_CHUNK_CHARS_IN_REVISION=800` | Settings-driven 900; constant removed |

These probes were written and executed after E.4 implementation for baseline documentation only.

---

## 8. Final verification results

| Check | Result |
|---|---|
| Full backend pytest | **386 passed** |
| `claim_extraction` coverage | **95%** |
| Frontend vitest | **63 passed** (12 files) |
| Ruff (E.4-touched paths) | **All checks passed** |
| Frontend ESLint (changed files) | **Exit 0** (`FinalRuling*`, `TribunalPanel*`, `client*`) |
| Production frontend build | **Success** (Next.js 15.5.19) |
| `git diff --check` | **Clean** |

Note: repo-wide `yarn eslint .` reports many pre-existing issues outside the E.4 change set; relevant changed-file ESLint is clean. Repo-wide Ruff still reports unused `pytest` imports in unrelated scoring tests; those were not introduced by E.4.

---

## Updated implementation inventory

### Modified (tracked)

- `.env.example`, `.gitignore`
- `apps/api/pyproject.toml`
- `apps/api/src/hallucination_tribunal/constants/tribunal.py`
- `apps/api/src/hallucination_tribunal/core/config.py`
- `apps/api/src/hallucination_tribunal/core/db.py`
- `apps/api/src/hallucination_tribunal/core/providers/chroma_store.py`
- `apps/api/src/hallucination_tribunal/core/providers/memory_vector_store.py`
- Prompts: `claim_extraction.yaml`, `final_revision.yaml`, `judge.yaml`, `prosecutor.yaml`
- Tribunal: `agents.py`, `orchestrator.py`, `revision.py`, `validation.py`, `verdict_semantics.py`
- Tests: citation / revision / judge / agents / verdict fixtures and tests
- Frontend: `FinalRuling.tsx(+test)`, `TribunalPanel.tsx(+test)`, `client.ts(+test)`
- Docs: `architecture.md`, `configuration.md`, `evaluation-plan.md`

### Untracked (new source / assets)

- `apps/api/src/hallucination_tribunal/live_eval/` (package + fixtures + CLI)
- `apps/api/src/hallucination_tribunal/prompts/claim_extraction_faithfulness.yaml`
- `apps/api/src/hallucination_tribunal/prompts/revision_claim_extraction.yaml`
- `apps/api/src/hallucination_tribunal/tribunal/claim_extraction.py`
- `apps/api/src/hallucination_tribunal/tribunal/diagnostics.py`
- `apps/api/tests/test_claim_extraction_e4.py`
- `apps/api/tests/test_diagnostics_security_e4.py`
- `apps/api/tests/test_document_scope_e4.py`
- `apps/api/tests/test_legacy_judge_adequate_e4.py`
- `apps/api/tests/test_live_eval_harness.py`
- `apps/api/tests/test_phase_e4_diagnostics.py`
- `apps/api/tests/test_phase_e4_regressions.py`
- `data/diagnostics/` (placeholder only; contents ignored)
- `data/evals/phase_e4_live/`
- `docs/phase-e4-verification.md`
- `docs/phase-e4-completion-report.md` (this file)

---

## Remaining limitations / deviations requiring approval

1. **Paid live behavioral evaluation** not run (explicitly unauthorized). Category 3 remains gated pending developer authorization.
2. **Developer live UI acceptance** (Category 4) remains operator-pending; harness records checklist only.
3. **Historical V2 plan docs** still mention `MAX_CHUNK_CHARS_IN_REVISION` in `docs/V2_IMPLEMENTATION_PLAN.md` (historical plan text; runtime no longer uses it). Updating that archival plan was deferred.
4. **Repo-wide ESLint / unrelated Ruff debt** outside E.4 files remains; not part of this change set.
5. No commit/push/deploy authorized after this report.

---

## Root cause fixed (completion-pass deltas)

- Competing 1200 / constant revision budget defaults replaced by settings-driven resolution.
- Live harness elevated from documentation-only to executable, CI-isolated, mock-tested CLI.
- ADEQUATE + on_topic without examined cites no longer yields Unsupported.
- Claim extraction behavioral coverage raised to 95%.
- Diagnostics ignore / non-exposure / production block verified by tests.
- Plan-file gaps reconciled by behavior (modify / already satisfied / implemented elsewhere), not inventory padding.
