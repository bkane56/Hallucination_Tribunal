# Phase E.4.1 Correction and Verification Report

**Decision gate:** Independent review REQUEST CHANGES addressed. Developer live application acceptance remains prohibited until re-review.

**Baseline:** `feature/hallucination-tribunal-v2` @ `17a163f` (unchanged; no commit).

**Verification (this pass):**
- Backend pytest: **406 passed**
- Frontend vitest: **67 passed**
- Diagnostics coverage: **96%**
- claim_extraction: **96%** (prior targeted run)
- verdict_semantics / validation: ≥90% in targeted coverage run
- Ruff (touched paths): clean
- ESLint (changed FE files): clean
- Production FE build: success
- `git diff --check`: clean
- Deterministic harness: passed=7, failed=0, pending=1, provider=`not_executed`
- Paid live LLM: **not executed**

---

## Finding-by-finding matrix

### C1 — Contradictory faithfulness assessment

| Item | Detail |
|---|---|
| **Root cause** | `validate_faithfulness_payload` allowed `status=complete` with nonempty `unfaithful_claim_ids` / `distorted_claim_ids` when IDs were known. Short intra-word spans could validate. |
| **Correction** | Reject `complete` if any of `omitted_assertions`, `unfaithful_claim_ids`, `distorted_claim_ids` is nonempty → inconclusive; fail closed. Bounded originating-span check (min length + word boundaries; trailing punctuation stripped). Expansion remains preliminary only. |
| **Files** | `tribunal/claim_extraction.py` (`validate_faithfulness_payload`, `originating_span_in_answer`, acceptance path) |
| **Regressions** | `test_e41_corrections.py`: `test_c1_complete_with_known_unfaithful_ids_rejects_docket`, `test_c1_complete_with_distorted_and_omitted_rejected`, `test_c1_short_intra_word_span_rejected`, `test_c1_changed_negation_with_valid_span_fails_closed_without_faithful_complete` |
| **Before/after** | Before: contradictory `complete` → `ok=True`. After: `ok=False`, empty claims. |
| **Limitations** | Lexical filters still cannot prove semantic faithfulness; the faithfulness LLM remains required and uncalibrated. |

### H1 — Evidence adequacy for Unsupported

| Item | Detail |
|---|---|
| **Root cause** | Mechanical gate treated authorized citation + on_topic + ADEQUATE as sufficient for Unsupported. |
| **Correction** | Extended Judge schema with `evidence_adequacy` (`adequate_examined` \| `insufficient` \| `uncertain` \| `retrieval_failed_or_absent`). Unsupported requires on_topic + ≥1 authorized cite + `adequate_examined`. Missing/invalid/insufficient/uncertain → NEE. No extra LLM stage. Identical IR on/off. |
| **Files** | `prompts/judge.yaml`, `models/domain.py` (`JudgeVerdict.evidence_adequacy`), `verdict_semantics.py`, `agents.py` |
| **Regressions** | `test_h1_*` in `test_e41_corrections.py`; replaced cite-alone ADEQUATE test in `test_legacy_judge_adequate_e4.py` |
| **Before/after** | Before: tangential cite kept Unsupported. After: NEE without `adequate_examined`. |
| **Limitations** | Model-reported adequacy is probabilistic and uncalibrated; citation membership remains necessary but not sufficient. |

### H2 — Prosecutor contract and FE presentation

| Item | Detail |
|---|---|
| **Root cause** | `None`/falsy objections → `[]` without warning; missing `objection_type` defaulted to `unsupported`; FE treated empty list as success unless specific codes present. |
| **Correction** | Require explicit list; reject null/missing/non-list/string; never default type; emit `PROSECUTOR_ALL_OBJECTIONS_REJECTED` when all entries rejected; FE failure codes expanded. |
| **Files** | `validation.py`, `agents.py`, `TribunalPanel.tsx(+test)`, constants |
| **IR path note** | Flag-off provider parse failures still raise (route → HTTP 503). Flag-on returns `[]` + `PROSECUTOR_LLM_FAILED`. Payload validation is shared. Documented intentional asymmetry. |
| **Regressions** | `test_h2_*` in `test_e41_corrections.py`; FE wholly-rejected + scope request tests |
| **Before/after** | Before: support statement without type became `unsupported` objection. After: rejected + wholly-rejected warning. |
| **Limitations** | Programming errors still propagate (not swallowed). |

### M1 — Exact serialized evidence budget

| Item | Detail |
|---|---|
| **Root cause** | Budget counted unfenced serialization; fence/escape expansion could exceed the cap. |
| **Correction** | Assemble measures `len(fence_untrusted('authorized_evidence_texts', joined_block))` including first entry. |
| **Files** | `revision.py` `assemble_revision_evidence` |
| **Regressions** | `test_m1_escaped_marker_overflow_excluded_from_pack` |
| **Before/after** | Before: entry accepted under unfenced budget, fenced over. After: omitted. |
| **Limitations** | Character budget ≠ full model token/context budget. |

### M2 — Revised claim originating-span integrity

| Item | Detail |
|---|---|
| **Root cause** | Revised extraction stored spans without Witness-style filters. |
| **Correction** | Reuse `apply_deterministic_claim_filters`; partial drops → incomplete (empty) extraction so drafts cannot pass on a silent subset. |
| **Files** | `revision.py` `extract_claims_from_revised_answer` |
| **Regressions** | Covered via revision e2/e31 paths + incomplete/new-claim warnings |
| **Limitations** | Deterministic checks remain preliminary; semantic assessment remains authoritative. |

### M3 — Witness extraction warning lifecycle

| Item | Detail |
|---|---|
| **Root cause** | Successful correction kept superseded `CLAIM_EXTRACTION_INCOMPLETE` warnings. |
| **Correction** | Drop superseded extraction-local codes after successful correction; emit `CLAIM_EXTRACTION_CORRECTED`. |
| **Files** | `claim_extraction.py`, constants |
| **Regressions** | `test_m3_successful_correction_drops_stale_incomplete_warning`; updated `test_successful_bounded_correction_after_incomplete` |
| **Before/after** | Before: incomplete warning remained on success. After: superseded + correction notice. |

### M4 — Evaluation harness reporting and coverage

| Item | Detail |
|---|---|
| **Root cause** | Pending acceptance counted as passed; dry-run labeled real provider; thin live matrix; `last_run.json` not ignored. |
| **Correction** | Statuses: passed/failed/pending/skipped/not_executed; pending excluded from pass count; execution provider `not_executed`/`mock` vs configured provider; expanded executable matrix (≥12 live_behavioral + deterministic adequacy/fence/scope/budget); gitignore generated JSON results. |
| **Files** | `live_eval/runner.py`, `fixtures/cases.json`, `.gitignore`, harness tests |
| **Limitations** | Mocked harness tests are wiring checks, not paid live behavior. Live cases remain gated. |

### M5 — Document selection persistence and UI

| Item | Detail |
|---|---|
| **Root cause** | Backend scope correct; UI always unrestricted; `effective_configuration` not populated. |
| **Correction** | Persist `document_ids` on `EffectiveRunConfiguration` (None/`[]`/nonempty); minimal Tribunal selector (all / selected / none) using `listDocuments`; request construction tests. |
| **Files** | `orchestrator.py`, `TribunalPanel.tsx(+test)`, types already had `effective_configuration` |
| **Limitations** | Historical results without the field remain readable without inferred history. |

### M6 — Diagnostic failure isolation

| Item | Detail |
|---|---|
| **Root cause** | Diagnostic write errors could abort revision; unsanitized correlation IDs. |
| **Correction** | Catch write failures; sanitized UUID/safe IDs; path confined to diagnostics dir; continue tribunal. |
| **Files** | `diagnostics.py`, `revision.py` diagnostic call sites |
| **Regressions** | `test_m6_*`, `test_diagnostic_write_failure_does_not_abort_revision_extract`, sanitize tests |
| **Coverage** | diagnostics.py **96%** |

### L1 — LLM telemetry

| Item | Detail |
|---|---|
| **Correction** | Claim extraction stage records actual `logical_llm_calls`, `provider_retries`, `correction_attempts` via `extract_claims.last_telemetry`. |
| **Limitations** | Provider retries inside `_call_llm_with_retry` are not fully threaded for every stage; unavailable values remain explicit `None` rather than invented. |

### L2 — Historical plan annotation

| Item | Detail |
|---|---|
| **Correction** | `docs/V2_IMPLEMENTATION_PLAN.md` annotates `MAX_CHUNK_CHARS_IN_REVISION` as superseded by settings-driven budget; history preserved. |

### L3 — Diagnostic coverage

| Item | Detail |
|---|---|
| **Correction** | Stage-event + sanitize + write-failure tests; **96%** diagnostics coverage. |

---

## Logical LLM / provider ceilings (unchanged policy)

| Path | Logical calls (typical / max with corrections) | Provider attempts (1 JSON retry per logical) |
|---|---|---|
| IR on or off | Witness 1 + extract 2–4 + Prosecutor 1 + Judge 1 + revision 3–6 | up to ~2× logical |
| Normal success | ~8 | ~16 |
| Both corrections | ~13 | ~26 |

Independent retrieval adds embedding queries, not tribunal LLM stages. Correction ceilings remain `MAX_CLAIM_EXTRACTION_CORRECTION_PASSES=1`, `MAX_REVISION_CORRECTION_PASSES=1`.

---

## Remaining limitations / approval gates

1. Paid live behavioral evaluation not run.
2. Developer UI acceptance (Category 4) still pending / not_executed.
3. Model-reported `evidence_adequacy` and faithfulness remain uncalibrated probabilistic judgments.
4. No commit/push/deploy/Phase F/scoring/IR-default changes performed.
