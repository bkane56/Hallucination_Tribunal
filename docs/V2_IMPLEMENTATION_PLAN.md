# Hallucination Tribunal V2.0.0 / V2.1.0 Implementation Plan

**Status:** Planning complete for D1–D7 and O1–O7. Architecture and A–K sequence approved. Ready for implementation after owner authorization to begin Phase A (no further open product decisions).  
**Prepared from:** [`docs/HALLUCINATION_TRIBUNAL_V2_CURSOR_REQUIREMENTS.md`](HALLUCINATION_TRIBUNAL_V2_CURSOR_REQUIREMENTS.md)  
**Plan date:** December 10, 2026 (final planning revision same day)  

---

## 0. Current repository baseline (verified)

| Item | Value |
|---|---|
| Active development branch | `feature/hallucination-tribunal-v2` |
| Also present | `develop`, `main` (both still at baseline commit until V2 work lands) |
| Baseline commit | `36e3d15dcaa1bc941e20f42eb6002a4837a6c852` |
| V1 baseline tag | `v1-baseline-36e3d15` (**already created and verified; do not recreate**) |
| Latest baseline message | Fix Vercel build by restoring web-only services config. |
| Requirements spec | [`docs/HALLUCINATION_TRIBUNAL_V2_CURSOR_REQUIREMENTS.md`](HALLUCINATION_TRIBUNAL_V2_CURSOR_REQUIREMENTS.md) |
| Package managers | Backend: `uv` + `apps/api/pyproject.toml`. Frontend: Yarn + `apps/web/yarn.lock`. |
| Production LLM | OpenAI default (`LLM_PROVIDER=openai`, `EMBEDDING_PROVIDER=openai`). Render Blueprint OpenAI-first. |
| Coverage gate | `fail_under = 80` in `pyproject.toml`. V2 target for **changed business logic**: >=90%. |

### Architecture snapshot (still accurate)

```text
POST /tribunal/ask
  -> TribunalOrchestrator.run
       1. RetrievalService.retrieve(question)   [ONCE]
       2. generate_witness_answer(sources)
       3. extract_claims(witness, sources)
       4. generate_objections(claims, witness, sources)   [same sources]
       5. generate_verdicts(claims, objections, witness, sources)  [same sources]
       6. revise_final_answer(witness, verdicts, claims)  [NO evidence texts]
       7. compute_reliability_score / compute_overall_verdict
       8. save_tribunal_result (full JSON payload in SQLite)
```

Stages are sequential structured LLM calls with YAML prompts. There is **no** LangGraph/CrewAI agent framework. Keep it that way.

### Primary files (verified paths)

| Area | Path |
|---|---|
| Orchestrator | [`apps/api/src/hallucination_tribunal/tribunal/orchestrator.py`](../apps/api/src/hallucination_tribunal/tribunal/orchestrator.py) |
| Agents | [`apps/api/src/hallucination_tribunal/tribunal/agents.py`](../apps/api/src/hallucination_tribunal/tribunal/agents.py) |
| Scoring | [`apps/api/src/hallucination_tribunal/tribunal/scoring.py`](../apps/api/src/hallucination_tribunal/tribunal/scoring.py) |
| Retrieval | [`apps/api/src/hallucination_tribunal/retrieval/service.py`](../apps/api/src/hallucination_tribunal/retrieval/service.py) |
| Domain | [`apps/api/src/hallucination_tribunal/models/domain.py`](../apps/api/src/hallucination_tribunal/models/domain.py) |
| API schemas | [`apps/api/src/hallucination_tribunal/models/schemas.py`](../apps/api/src/hallucination_tribunal/models/schemas.py) |
| Prompts | [`apps/api/src/hallucination_tribunal/prompts/*.yaml`](../apps/api/src/hallucination_tribunal/prompts/) |
| Routes | [`apps/api/src/hallucination_tribunal/api/routes.py`](../apps/api/src/hallucination_tribunal/api/routes.py) |
| UI | [`apps/web/src/components/tribunal/TribunalPanel.tsx`](../apps/web/src/components/tribunal/TribunalPanel.tsx) |
| Claim UI | [`apps/web/src/components/tribunal/ClaimDocket.tsx`](../apps/web/src/components/tribunal/ClaimDocket.tsx) |

---

## 1. October 2026 baseline vs current checkout

Requirements section 2 describes historical October 21, 2026 behavior. **All listed baseline behaviors still hold** at commit `36e3d15`.

| Baseline claim | Current status | Notes |
|---|---|---|
| Hybrid = vector + BM25 + RRF; candidate `2 * top_k` per branch | Confirmed | [`retrieval/service.py`](../apps/api/src/hallucination_tribunal/retrieval/service.py) `_hybrid_retrieve` |
| BM25 = whitespace tokenization | Confirmed | `c.text.split()` / `question.split()` |
| Chunking 900 / 150 | Confirmed | `config.py` |
| Embedding default OpenAI `text-embedding-3-small` | Confirmed (and stronger than Oct story) | Also Render production default after Dec 2026 cleanup |
| Sequential YAML-prompted LLM stages (not agent graph) | Confirmed | |
| Prosecutor/Judge share Witness retrieval | **Confirmed gap for V2** | Single `retrieve()` then reuse `sources` |
| Final revision lacks full evidence texts | **Confirmed gap** | `revise_final_answer` inputs: witness + claims + verdicts only |
| Heuristic scores: Supported=1.0, Partial=0.6, NEE=0.4, Unsupported/Contradicted=0 | Confirmed | `VERDICT_SCORES` in `domain.py` |
| Incomplete citation / claim-ID validation with silent fallbacks | **Confirmed gap** | Prosecutor defaults missing `claim_id` to first claim; Judge remaps unknown IDs via `% len(claims)` |
| RRF is not cross-encoder reranking | Confirmed | No reranker code exists |
| Frontend `TribunalPanel` | Confirmed | Question + Run only; client supports `documentIds`/`topK` but UI does not expose them |

### Post-October changes that matter for planning (not in Oct doc)

1. Production stack migrated to **OpenAI-default** on Render (not Ollama-on-`consultationAI`).
2. Eval cases are **bundled and seeded** at API startup.
3. CORS no longer uses wildcard `*.vercel.app` regex.
4. Dead Vercel all-in-one API path removed; root `vercel.json` is **web-only** Services entry for Next.js.
5. API coverage gate remains **80%** project-wide; V2 will require **>=90%** on new/changed business logic modules.
6. `ClaimDocket` joins evidence by **filename** in `supporting_sources`, not `chunk_id` (citation integrity UI debt).

### Nothing found that contradicts V2 goals

Independent retrieval, citation validation, grounded revision, scoring honesty, Retrieval Lab UI, and inspectable traces are all **absent** and remain valid upgrade targets. Prefer extending `RetrievalService`, `TribunalOrchestrator`, domain models, and tribunal agents rather than introducing new frameworks.

---

## 2. Approved design decisions (owner review 2026-12-10)

Architecture and A–K phase sequence are **approved**. D1–D7 and O1–O7 are **resolved** as written below. Implementation must follow these policies. Section 10 records the O1–O7 resolutions and the remaining process gate (authorization to start Phase A).

### D1 — Per-claim independent retrieval (approved, refined)

**Approved:** Prosecutor and Judge perform independent retrieval. Prefer per-claim queries.

**Hard requirements:**
1. **Every extracted factual claim must receive evaluation.** The eight-claim limit may constrain *how* retrieval is executed (individual vs batched), but it must **never silently omit** a claim from Judge verdicts or docket coverage.
2. When claim count `N <= MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL` (default 8): run one retrieval per claim for Prosecutor and for Judge.
3. When `N > 8`: run per-claim retrieval for the first 8; cover remaining claims with up to `MAX_BATCH_RETRIEVAL_QUERIES` (default 2) batched queries that still include those claim IDs in trace provenance. Judge still emits **one verdict per claim_id**.
4. **Preserve provenance for every retrieval** (stage, claim_id(s), query text, method, candidate/final counts, chunk_ids, latency, warnings).
5. The **Judge must independently formulate and execute** retrieval queries. Judge queries must not be a copy of Prosecutor queries. Use a distinct query builder (`build_judge_query`) that checks the claim, including potential contradictory language, while remaining inside the authorized `document_ids` filter.

**Overflow batch failure / inadequate evidence policy (O6):**
- Overflow claims must still receive a Judge verdict; they must never be silently omitted.
- If a batch query fails, returns no chunks for a covered claim, or yields evidence the semantic assessment cannot confidently treat as adequate for that claim: classify that claim as **Not Enough Evidence**, attach a trace/`validation_warning` (e.g. `OVERFLOW_BATCH_INADEQUATE_EVIDENCE` or `RETRIEVAL_FAILED`), and **do not** treat the claim as Unsupported solely because it was batched.
- Never mark an overflow claim as “adequately searched” unless mechanical retrieval completed and retained evidence was available for evidence-based assessment of that claim.

**Unauthorized corpus access is forbidden** at every stage (Witness, Prosecutor, Judge).

### D2 — Sufficient-search policy and verdict semantics (approved, refined)

**Approved:** Explicit distinction among Unsupported, Contradicted, and Not Enough Evidence.

| Label | When to use (testable criteria) |
|---|---|
| **Supported** | Authorized retrieval returned evidence; one or more valid cited `chunk_id`s in the run catalog materially support the full claim. |
| **Partially Supported** | Retrieval completed in scope; evidence-based assessment finds material portions supported but not the full assertion; explanation states what is missing. |
| **Unsupported** | **Mechanically adequate retrieval** completed (see below) and evidence-based assessment finds retrieved evidence **does not** substantiate the claim, with **no** direct conflict identified. |
| **Contradicted** | Mechanically adequate retrieval completed and evidence-based assessment finds at least one valid cited passage that **directly conflicts** with the material assertion. |
| **Not Enough Evidence** | Retrieval empty; retrieval/provider failure after retries; empty authorized corpus; citation/evidence assessment uncertain; or semantic relevance/support/conflict cannot be established with confidence. Prefer NEE over manufacturing certainty. |

**Deterministic mechanical gates (code-enforced, not lexical overlap):**
- Retrieval attempt completed for the claim (per-claim or batch covering that claim_id) without terminal provider failure.
- Authorized scope honored (`document_ids` / corpus filter); no out-of-scope chunks.
- Cited `chunk_id`s (when present) exist in the run's authorized evidence catalog.
- If authorized corpus for the request scope has zero chunks, or retrieval returns `retained_count == 0`, or retrieval fails after retries -> **NEE** (never Unsupported/Contradicted).

**Evidence-based semantic assessment (Judge / structured evaluation; not filename or lexical-overlap gates):**
- On-topic relevance, support, partial support, and conflict are judged from retrieved chunk **content** relative to the claim.
- Do **not** use lexical or filename overlap as the authoritative semantic relevance gate.
- When semantic assessment is uncertain -> **NEE**.

**Missing evidence:** Mechanical retrieval succeeded with retained chunks, assessment finds them inadequate to support and not contradictory -> Unsupported.  
**Conflicting evidence:** Valid cited contradictory chunk_id in catalog + evidence-based conflict judgment -> Contradicted.  
**Retrieval failures:** timeouts, embed/retrieve errors after retry -> NEE + trace/`validation_warnings`; never Supported/Contradicted without evidence.  
**Insufficient corpus coverage:** empty collection or filter yields no chunks -> NEE with clear messaging.  
**Overflow batch without adequate per-claim evidence:** see D1 overflow failure policy below.

Objections remain **allegations**, not proof.

### D3 — Scoring transparency and overall verdict (approved, refined)

**Approved:**
- Preserve the legacy numerical `reliability_score` (mean of `VERDICT_SCORES`) for compatibility.
- Display **claim-level verdict distributions** (`verdict_distribution`).
- Never market the score as measured factual accuracy.
- Keep material contradictions prominent regardless of the aggregate label (banner + Claim Docket emphasis; no separate summary panel required in V2.0 — O5).

**Rejected prior draft:** Do **not** automatically classify the entire answer as Contradicted solely because one claim is Contradicted.

**Compatibility metadata must distinguish two concepts (correction 4):**

| Field | Meaning |
|---|---|
| `reliability_scoring_version` | Version of the numeric heuristic mean (`legacy_v1_mean`). Changes only if the numeric mapping/formula changes. |
| `overall_verdict_policy_version` | Version of the overall-label aggregation rules (`v2_distribution_aggregate_v1` when the table below ships). Independent of the numeric score version. |

**Approved overall-verdict aggregation policy (O1, provisional with mandatory unit tests):**

| Condition | `overall_verdict` |
|---|---|
| No claims | Not Enough Evidence |
| All claims Supported | Supported |
| All claims Contradicted | Contradicted |
| Mix of Supported/Partial with one or more Contradicted | **Partially Supported** (not full Contradicted) |
| Only Unsupported (mechanically adequate search, no Contradicted) | Unsupported |
| Any NEE and no Contradicted; otherwise mixed Partial/Supported/Unsupported without Contradicted | **Not Enough Evidence** if NEE share >= 0.5; else **Partially Supported** |
| Else | Documented residual fallback under `overall_verdict_policy_version` (must be unit-tested) |

Require explicit unit tests for all verdict combinations and boundary conditions (including NEE share exactly 0.5, single contradicted among supported, all NEE, empty claims).

**Phase F owner-approved resolutions of table gaps (implemented as `v2_distribution_aggregate_v1`):**
- All Partially Supported produces Partially Supported.
- No positively supported claim, no Contradicted, NEE share below 0.5 (Unsupported mixed with minority NEE) produces Unsupported.
- Contradicted mixed with Unsupported and/or NEE, without Supported or Partially Supported claims: NEE when NEE share is at least 0.5, otherwise Contradicted.
- Contradicted mixed with Supported or Partially Supported produces Partially Supported regardless of NEE share.
- `unverified_share` (UI label "Insufficient Evidence Share") is the final gated NEE count divided by total adjudicated claims, rounded to four decimals; `null` for empty results. Threshold decisions use integer counts.
- Every mechanically gated Contradicted verdict is reported as a material contradiction; no further materiality judgment is made.

**Prominent material-contradiction reporting (required, separate from overall label):**
- Additive fields: `material_contradiction_count`, `material_contradictions: [{claim_id, claim_text, explanation, supporting_sources}]`.
- UI: high-visibility banner when count > 0, even if overall is Partially Supported.
- Claim Docket continues to show per-claim Contradicted.

Legacy `reliability_score` continues as the mean heuristic and must show an honest label in UI.

### D4 — Post-revision validation and correction (approved, strengthened)

**Approved direction:** Do **not** merely warn about unsupported factual claims introduced during final revision.

**Bounded validation and correction process:**
1. Grounded revision pass produces `final_answer` using attributed chunk texts.
2. Extract factual claims from the revised answer (reuse claim extraction or a bounded extractor).
3. Classify each revised claim as grounded (mapped to Supported/Partial docket + valid catalog citations) or ungrounded.
4. If ungrounded claims exist: run **at most `MAX_REVISION_CORRECTION_PASSES` (default 1)** correction revision that must remove or qualify those claims using available evidence.
5. Re-validate once. If ungrounded claims remain or validation cannot succeed (malformed output, extractor failure, empty evidence): apply **conservative fallback (O4)**:
   - Prefer the last **validated grounded draft** (revision output that passed validation), if any.
   - If none exists: construct a conservative response containing **only validated supported information**, with explicit uncertainty for anything not validated.
   - **Never** return the unverified original Witness answer as though it were a validated Final Ruling.
   - Attach `validation_warnings` describing the fallback path.
6. **No unlimited revision loops.** Constants enforce the cap.

### D5 — Shared retrieval configuration (approved)

**Approved:** V2.1 uses shared retrieval configuration across agents (method, final_k, candidate_k_per_branch, reranker).

**Required:** Even with shared config values, **agent-specific evidence provenance is mandatory** (separate traces and catalog origin sets for Witness, Prosecutor, Judge). Overlap is allowed and must be inspectable.

### D6 — Optional local cross-encoder reranker (approved)

**Approved:**
- Optional genuine cross-encoder reranker for local / self-hosted Docker when dependencies are installed.
- Render production image remains **free of heavyweight reranking dependencies** (no torch/sentence-transformers by default).
- Explicitly distinguish **RRF hybrid rank fusion** from **genuine reranking** in code labels, API score types, UI copy, and docs.
- Fail safe: if reranker unavailable, fall back to fusion/vector order and disclose in `effective_configuration` + warnings.
- Do not expose an enabled reranker UI option when the runtime cannot provide one.

### D7 — Additive API compatibility (approved)

**Approved:** Additive fields only; preserve existing fields and aliases (`top_k`, `judge_verdict`, Witness `retrieved_sources`).

**Required:** Backward-compatibility tests for:
- Persisted tribunal SQLite payloads missing V2 fields
- API consumers sending legacy `{question, document_ids?, top_k?}` only
- Frontend rendering old and new response shapes

### Performance / cost budgets (constants)

Place in a new constants module (Phase A), not scattered literals:

| Constant | Proposed default | Purpose |
|---|---|---|
| `MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL` | 8 | Cap individual per-claim retrieval ops (not claim evaluation) |
| `MAX_BATCH_RETRIEVAL_QUERIES` | 2 | Overflow batch queries covering remaining claims |
| `DEFAULT_FINAL_K` | 6 | Final chunks per agent search |
| `DEFAULT_CANDIDATE_K_PER_BRANCH` | 12 | Hybrid branch candidate count (`2 * final_k` today) |
| `MAX_FINAL_K` | 20 | Server-side ceiling (matches current API `le=20`) |
| `MAX_EVIDENCE_CHARS_PER_AGENT` | 12000 | Prompt token budget for evidence blocks |
| `MAX_CHUNK_CHARS_IN_REVISION` | 800 | Historical plan constant for revision truncation. **Superseded (Phase E.4):** runtime uses settings-driven `revision_max_chunk_chars` (defaulting from `chunk_size`). The constant was removed from `constants/tribunal.py`; do not reintroduce a competing hardcoded default. |
| `MAX_REVISION_CORRECTION_PASSES` | 1 | Bounded post-revision correction loops |
| `RELIABILITY_SCORING_VERSION` | `legacy_v1_mean` | Numeric mean heuristic version (independent of overall policy) |
| `OVERALL_VERDICT_POLICY_VERSION` | `v2_distribution_aggregate_v1` | Overall-label aggregation policy version |
| `NEE_SHARE_OVERALL_THRESHOLD` | 0.5 | NEE share boundary for overall NEE vs Partially Supported |

Constants above are **configurable defaults subject to measurement** (O6). Overflow claims must never be silently omitted or classified as adequately searched without relevant evidence.

---

## 3. Target architecture (V2.0 + V2.1)

```mermaid
flowchart TB
  ask[POST /tribunal/ask]
  orch[TribunalOrchestrator]
  ret[RetrievalService]
  catalog[EvidenceCatalog]
  wit[Witness]
  claims[ClaimExtraction]
  pros[Prosecutor]
  judge[Judge]
  rev[FinalRevision]
  val[CitationAndClaimValidator]
  score[ScoringService]
  db[(SQLite payload)]

  ask --> orch
  orch --> ret
  ret -->|witness query| wit
  wit --> claims
  claims -->|prosecutorQueries| ret
  ret -->|prosecutor sources| pros
  claims -->|judgeQueriesDistinct| ret
  ret -->|judge sources| judge
  wit --> catalog
  pros --> catalog
  judge --> catalog
  catalog --> val
  pros --> val
  judge --> val
  catalog --> rev
  judge --> rev
  rev -->|boundedCorrection| rev
  rev --> val
  val --> score
  score --> db
```

Judge retrieval queries are formulated independently of Prosecutor queries. Shared V2.1 config does not imply shared evidence sets.

### New / extended domain concepts (additive)

- `EvidenceOrigin`: `witness` | `prosecutor` | `judge`
- `EvidenceItem`: chunk identity + text + ranks + typed scores + origin stages + retrieval query id
- `EvidenceCatalog`: deduped by `chunk_id`, maps id -> item; stage membership sets
- `RetrievalTrace`: stage, claim_id or claim_ids (for batch), query, method, candidate_count, retained_count, source_ids, warnings, latency_ms?
- `RetrievalConfig`: method, final_k, candidate_k_per_branch, reranker
- `EffectiveRunConfiguration`: resolved config + model/embedding ids + `reliability_scoring_version` + `overall_verdict_policy_version` + document_ids + timestamp
- `ValidationWarning`: code, message, claim_id?, chunk_id?
- `material_contradictions` / `material_contradiction_count` (D3 prominence, separate from overall label)

Keep a single shared evidence catalog in the response to avoid duplicating full chunk texts across traces (requirements section 6).

### Release separability

- **V2.0.0** (phases A–F) must be releasable and usable without any V2.1 UI/API config surface. Independent retrieval, validation, revision correction, and scoring transparency ship behind documented defaults.
- **V2.1.0** (phases G–K) adds Retrieval Lab controls, Evidence Inspector, optional local reranker, and config export. It depends on V2.0 evidence/traces existing, but V2.0 must not require V2.1 to function.
- Do not start V2.1 implementation until V2.0 acceptance gates pass and owner signs V2.0 done.

---

## 4. V2.0.0 implementation phases

V1 baseline tag `v1-baseline-36e3d15` **already exists and is verified**. Do **not** recreate it. Implement V2 work on `feature/hallucination-tribunal-v2`.

**Independent retrieval default enablement gate (O3 / correction 5):**
- Keep `TRIBUNAL_INDEPENDENT_RETRIEVAL` **disabled by default** through Phases B, C, and D.
- Enable by default only after Phases **B + C + D** have passed: independent retrieval, every-claim verdict coverage, claim-ID validation, and citation validation are integrated and verified.
- Phase C alone is not sufficient to flip the production default.

**Cross-cutting phase requirements (all of A–F):**
- Preserve existing application behavior unless a change is explicitly required by an approved decision.
- Keep all retrieval inside the authorized document collection (`document_ids` filter / corpus scope).
- Define and run unit, integration, and regression tests for the phase; execute them and report coverage of changed business logic (target >=90% on touched business modules).
- Include negative paths: empty collections, missing evidence, conflicting sources, invalid citations, malformed agent outputs, retrieval failures, overflow-batch inadequate evidence.

---

### Phase A — Fixtures, provenance types, baseline tests (R20-07 prep; enables R20-01..06)

**Requirements:** R20-07 foundation; test matrix items 1-12 scaffolding; D7 prep.

**Modify:**
- [`apps/api/src/hallucination_tribunal/models/domain.py`](../apps/api/src/hallucination_tribunal/models/domain.py)
- [`apps/api/src/hallucination_tribunal/models/schemas.py`](../apps/api/src/hallucination_tribunal/models/schemas.py)
- [`apps/web/src/lib/types/index.ts`](../apps/web/src/lib/types/index.ts) (additive optional fields)

**Add:**
- `apps/api/src/hallucination_tribunal/constants/tribunal.py` (budgets, `RELIABILITY_SCORING_VERSION`, `OVERALL_VERDICT_POLICY_VERSION`, verdict policy constants)
- `apps/api/src/hallucination_tribunal/tribunal/evidence.py` (`EvidenceCatalog`, merge/dedupe helpers)
- `apps/api/tests/fixtures/synthetic_corpus/` (markdown passages: support, contradict, irrelevant, ambiguous; **no real PHI**)
- `apps/api/tests/test_evidence_catalog.py`
- `apps/api/tests/test_tribunal_v1_baseline_behavior.py` (locks current shared-retrieval behavior for regression until Phase B flips it)

**Architecture:** Introduce types and helpers without changing orchestrator behavior yet. Feature flag `TRIBUNAL_INDEPENDENT_RETRIEVAL=false` remains the default through Phases B–D.

**API / data model:** Additive optional fields on response schemas with defaults so old clients ignore them. No request breaking changes.

**Steps:**
1. Do **not** recreate the V1 baseline tag (`v1-baseline-36e3d15` already exists).
2. Add constants module including D1–D4 budgets and separate `RELIABILITY_SCORING_VERSION` / `OVERALL_VERDICT_POLICY_VERSION`.
3. Add evidence provenance models + catalog helpers (dedupe by `chunk_id`, record origins, batch claim_ids on traces).
4. Extend schemas with optional `retrieval_traces`, `evidence_catalog`, `reliability_scoring_version`, `overall_verdict_policy_version`, `validation_warnings`, `effective_configuration`, `material_contradictions`, `verdict_distribution`.
5. Write synthetic corpus fixtures and unit tests for catalog merge/dedupe/overlap.
6. Snapshot current orchestrator behavior tests (single retrieve call).
7. Add backward-compat payload load tests for missing additive fields (D7).

**Tests:**
- Unit: catalog dedupe, overlap attribution, empty merge, unknown chunk rejection helper.
- Regression: existing `test_orchestrator`, `test_tribunal_agents`, API tests still pass unchanged.
- Negative: empty catalog serialization; malformed optional fields ignored with defaults.
- Execute suite and record coverage baseline for modules to be changed later.

**Acceptance:**
- Types exist and serialize; V1 pipeline behavior unchanged; fixtures load in tests; no new required API fields; legacy payload fixtures load.

**Risks / rollback:**
- Low risk. Rollback = delete new files / revert additive schema fields. Payload readers must tolerate missing keys (Pydantic defaults).

---

### Phase B — Independent Prosecutor retrieval (R20-01)

**Requirements:** R20-01; D1; test matrix 1, 3, 6, 7, 10 (prosecutor paths).

**Modify:**
- `tribunal/orchestrator.py`
- `tribunal/agents.py` (`generate_objections` signature and evidence assembly)
- `prompts/prosecutor.yaml`
- `retrieval/service.py` (accept explicit `method` / `final_k` / `candidate_k_per_branch` overrides without requiring V2.1 UI yet)
- `core/config.py` (feature flag + budgets)
- `.env.example` (document flag; no secrets)

**Add:**
- `tribunal/query_builder.py` (`build_prosecutor_query`; avoid leading with Witness conclusion)
- `tests/test_prosecutor_independent_retrieval.py`
- `tests/test_query_builder.py`

**Architecture / data flow:**

```text
for each claim (or batch covering remaining claims):
  build_prosecutor_query(question, claim|claims)
  RetrievalService.retrieve(..., document_ids=authorized_scope)
  merge into EvidenceCatalog (origin=prosecutor) with full provenance
format_context(prosecutor ∪ optional witness context, clearly labeled)
LLM objections (hypotheses only)
Every claim remains eligible for later Judge evaluation
```

**API:** Response gains prosecutor `retrieval_traces` entries. `retrieved_sources` remains Witness set for backward UI compatibility; catalog holds full attributed set.

**Steps:**
1. Extend `RetrievalService.retrieve` with optional override params; default behavior identical to today.
2. Implement prosecutor query builder with unit tests (no confirmation-bias leading phrasing).
3. Orchestrator: after claims, run per-claim retrieval up to 8; batch remaining claims (still evaluated later); record traces for every retrieval including batch claim_ids.
4. Update prosecutor prompt: objections are hypotheses; cite only provided chunk IDs; zero objections allowed.
5. Enable behind `TRIBUNAL_INDEPENDENT_RETRIEVAL` in tests; keep **production default false** until Phases B+C+D all pass (O3).
6. Bound latency: empty corpus -> NEE path / warnings; on retrieval failure attach warning and continue without inventing objections; never leak out-of-scope documents.
7. Overflow batch path: record provenance for every covered claim_id; on batch failure or no retained evidence for a claim, mark that claim for NEE treatment (not silent omit / not false “adequate search”).

**Tests:**
- Contradiction chunk absent from Witness top-K but returned by claim-specific prosecutor query appears in prosecutor evidence with provenance.
- Document filter A/B never returns C.
- Duplicate chunk from Witness retained once with both origins.
- Empty collection / timeout / malformed LLM objections -> warnings, no crash, no fabricated support.
- N>8 claims: remaining claims appear in batch traces; none omitted from eventual verdict coverage (asserted with Phase C).
- Overflow batch failure / empty retained set for a covered claim -> NEE path + warning; claim still evaluated.
- Regression: flag off preserves single shared retrieval behavior.

**Acceptance:**
- R20-01 acceptance test passes with mocks.
- No claim is dropped from the evaluation pipeline solely due to the per-claim retrieval cap.
- Existing upload/index/`POST /tribunal/ask` still work with flag off.
- Tests executed; coverage reported for `query_builder` and changed orchestrator/agent paths.

**Risks / rollback:**
- Cost/latency increase. Mitigate with caps and flag.
- Rollback: flag off or revert orchestrator prosecutor block; Witness-only path restored.

---

### Phase C — Independent Judge retrieval + verdict semantics (R20-02, R20-03)

**Requirements:** R20-02; R20-03; D1; D2; tests 1, 2, 4, 5, 6, 7.

**Modify:**
- `tribunal/orchestrator.py`, `agents.py` (`generate_verdicts`)
- `prompts/judge.yaml`
- `query_builder.py` (`build_judge_query` — distinct from prosecutor; may use claim + objection themes but must not copy prosecutor query text)
- Defer overall aggregation policy implementation to Phase F (D3); implement D2 mechanical gates + evidence-based semantic assessment wiring here

**Add:**
- `tests/test_judge_independent_retrieval.py`
- `tests/test_verdict_semantics.py`
- `tests/fixtures/verdict_cases/*.json` (supported, contradicted, partial, absent, ambiguous, conflicting, false-objection, retrieval-failure)

**Architecture:**

```text
for each claim (per-claim or batch coverage; never omit claim_id):
  judge_query = build_judge_query(question, claim, objections_for_claim)  # independent
  retrieve within authorized scope -> catalog origin=judge
Judge prompt receives:
  claim, witness, objections-as-allegations, attributed evidence
Enforce one verdict per extracted claim_id
Apply D2 sufficient-search post-checks
```

**API:** Judge traces additive; catalog includes three-way overlap metadata.

**Steps:**
1. Independent Judge retrieval for every claim (per-claim and/or batch coverage per D1).
2. Assert Judge query != Prosecutor query for same claim in unit tests (string inequality / builder separation).
3. Prompt: objections are allegations; cite valid evidence IDs for Supported/Contradicted; missing citations allowed only for NEE; forbid equating rank with truth.
4. After LLM parse: one verdict per claim; missing verdict -> NEE + warning (never invent Supported).
5. Deterministic mechanical D2 adjusters: empty/failure/no retained chunks/invalid citations for support-or-conflict claims -> NEE. Semantic support/conflict/on-topic relevance left to evidence-based Judge assessment; uncertain assessment -> NEE. Do not use lexical/filename overlap as authority.
6. Keep production default for independent retrieval **false** until Phase D also passes (O3). CI may enable the flag under test settings.

**Tests:**
- False prosecutor accusation + exculpatory judge retrieval -> Supported or Partial, not Contradicted.
- Direct conflict with cited chunk -> Contradicted.
- Mechanically adequate retrieval + evidence-based assessment of no support and no conflict -> Unsupported.
- Empty collection / retrieval failure / uncertain semantic assessment -> NEE.
- Partial fixture -> Partially Supported with missing-part explanation.
- N>8: every claim_id has a verdict; overflow inadequate evidence -> NEE for that claim, not omitted.
- Malformed judge JSON: retry then safe NEE fallbacks, no silent claim remap.
- Conflicting sources fixture: Contradicted with valid ID.
- Authorized-scope leak test for judge retrieval.
- Judge query builder produces queries distinct from prosecutor queries for the same claim.

**Acceptance:**
- R20-02/R20-03 criteria; Unsupported, Contradicted, and NEE distinguished by fixtures; Judge queries independently formulated; every claim evaluated.
- Tests executed; coverage reported for judge retrieval and verdict semantics modules.
- Production default for independent retrieval still false pending Phase D.

**Risks / rollback:**
- Additional embedding/retrieve calls. Document expected cost. Rollback via flag.

---

### Phase D — Citation / claim-ID validation (R20-04)

**Requirements:** R20-04; tests 8, 11.

**Modify:**
- `tribunal/agents.py` (remove silent claim_id reassignment)
- New `tribunal/validation.py`
- `prompts/witness.yaml`, `prosecutor.yaml`, `judge.yaml` (cite only listed chunk IDs)
- `ClaimDocket.tsx` (prefer `chunk_id` match; filename fallback only for legacy runs)
- `apps/web/src/lib/utils.ts` if shared matching helpers belong there

**Add:**
- `tests/test_citation_validation.py`

**Architecture:** Central validator runs after each agent stage and before persist:

1. Every cited `chunk_id` must exist in the run's authorized catalog (and document_ids filter if set).
2. Objection/verdict `claim_id` must exist in extracted claims; duplicates rejected/flagged.
3. Invalid IDs -> `validation_warnings` and stripped/flagged citations; **never** silent remap to claim[0] or `% len(claims)`.

**API:** `validation_warnings: list[{code, message, claim_id?, chunk_id?}]`

**Steps:**
1. Implement validator with explicit error codes (`UNKNOWN_CLAIM_ID`, `UNKNOWN_CHUNK_ID`, `DUPLICATE_VERDICT`, `DOCUMENT_SCOPE_VIOLATION`).
2. Replace fallback assignment in prosecutor/judge parsers.
3. Optionally retry once with repair instructions listing allowed IDs (existing `_call_llm_with_retry` pattern).
4. Update Claim Docket to resolve evidence by chunk_id from catalog/sources.

**Tests:**
- Fabricated chunk ID flagged / stripped with warning.
- Unknown claim ID flagged, not reassigned to claim[0] or modulo index.
- Duplicate verdict for same claim flagged.
- Malformed agent outputs with null/string lists still coerce safely then validate.
- Legacy payload without catalog still renders (D7).
- Document-scope violation for a cited chunk outside `document_ids` flagged.

**Acceptance:**
- Invalid IDs cannot appear as polished valid links without warnings.
- Silent claim-ID remapping removed.
- Tests executed; coverage reported for `validation.py` and changed parsers.
- After B+C+D acceptance: authorize flipping `TRIBUNAL_INDEPENDENT_RETRIEVAL` default to true (O3 gate). Do not flip earlier.

**Risks / rollback:**
- Stricter validation may increase NEE / warnings on flaky LLM output. Keep one repair retry. Rollback softens to warnings-only without stripping.

---

### Phase E — Grounded final revision with bounded correction (R20-05, D4)

**Closure:** Phase E implementation is complete. See [`docs/phase-e-closure.md`](phase-e-closure.md). Backend regression: 482 passed. Independent review approved. Phase F scoring transparency remains next.

**Requirements:** R20-05; D4; tests 9, 10.

**Modify:**
- `agents.py` `revise_final_answer`
- `prompts/final_revision.yaml` (+ optional correction prompt section or sibling prompt)
- orchestrator to pass catalog subset for Supported/Partial/Contradicted claims
- UI: show revision warnings and fallback notices under Final Ruling

**Add:**
- `tribunal/revision.py` (assemble bounded evidence; validate; correct; conservative fallback)
- `tests/test_final_revision_grounding.py`
- `tests/test_revision_correction_bounds.py`

**Architecture:**

```text
revision_pass_0:
  inputs: witness, claims, verdicts, bounded attributed chunk texts
  output: final_answer (+ optional citations)
validate_revised_claims:
  extract claims; mark grounded vs ungrounded
if ungrounded and passes_used < MAX_REVISION_CORRECTION_PASSES:
  correction_pass: remove or qualify ungrounded claims using evidence
  re-validate once
if still ungrounded or validation failed:
  conservative_fallback (O4):
    prefer last validated grounded draft
    else response with only validated supported information + explicit uncertainty
    never present unverified Witness answer as validated Final Ruling
  attach validation_warnings
never loop beyond MAX_REVISION_CORRECTION_PASSES
```

**API:** warning/fallback codes e.g. `REVISION_NEW_CLAIM`, `REVISION_INVALID_CITATION`, `REVISION_CORRECTION_APPLIED`, `REVISION_CONSERVATIVE_FALLBACK`. Empty corpus path remains clear insufficient-evidence without inventing sources.

**Steps:**
1. Pass bounded evidence texts into revision; forbid inventing citations.
2. Validate citation IDs against catalog.
3. Implement claim-diff + one correction pass (D4).
4. Implement O4 conservative fallback when correction cannot succeed.
5. UI surfaces warnings/fallback under Final Ruling; never label unverified Witness text as Final Ruling.

**Tests:**
- Grounded revision removes/qualifies Unsupported/Contradicted claims in happy path.
- New ungrounded factual claim after revision is removed or qualified by correction pass.
- After max passes, remaining ungrounded content triggers conservative fallback (not silent accept).
- Fallback never equals raw unverified Witness answer presented as validated Final Ruling.
- Correction cannot run unbounded (assert call count <= cap + initial revision).
- Invalid citations flagged; empty evidence revision path is NEE-safe.
- Malformed revision JSON -> retry then fallback.

**Acceptance:**
- Revision is evidence-grounded; ungrounded new claims are corrected or fall back conservatively; no unlimited loops; O4 fallback rules enforced.
- Tests executed; coverage reported for `revision.py`.

**Risks / rollback:**
- Extra LLM calls (diff + at most one correction). Cap is mandatory. Rollback: restore old single-pass `revise_final_answer`.

---

### Phase F — Scoring transparency (R20-06) + V2.0 release hardening (R20-07, D3, D7)

**Requirements:** R20-06, R20-07; D3; D7; delivery gates.

**Modify:**
- `tribunal/scoring.py`
- `domain.py` / schemas (distribution + material contradiction fields)
- `TribunalPanel.tsx` / reliability display utilities + contradiction callout
- `docs/evaluation-plan.md`, README Known Limitations
- `.env.example` for new non-secret settings

**Architecture:**
- Persist **both** `reliability_scoring_version=legacy_v1_mean` and `overall_verdict_policy_version=v2_distribution_aggregate_v1`.
- Compute `verdict_distribution` and `unverified_share`.
- Implement **approved D3 overall aggregation** (do **not** force overall Contradicted from a single contradicted claim; apply 0.5 NEE threshold).
- Populate `material_contradiction_count` / `material_contradictions` for banner + Claim Docket emphasis (no separate summary panel).
- Keep numeric `reliability_score` as legacy mean; UI labels it as heuristic, not measured accuracy.

**Tests:**
- Unit tests for **all** overall-verdict combinations and boundaries (O1), including NEE share exactly 0.5, single Contradicted among Supported -> Partially Supported + contradiction count 1, all Contradicted, all Supported, empty claims, NEE-majority, Unsupported-only.
- Empty verdicts -> NEE + Not Applicable score.
- UI tests: reliability disclaimer + contradiction banner + Claim Docket emphasis (no separate summary panel required).
- Backward-compat: load old SQLite payload; legacy API request shape; frontend renders without new fields.
- Regression: upload, corpus overview, evaluations still pass.
- Confirm independent-retrieval default enablement only if B+C+D gate already satisfied.

**Acceptance:**
- Honest scoring presentation; separate reliability vs overall-policy versions; material contradictions prominent without collapsing overall label incorrectly.
- Full V2.0 suite executed; changed business-logic coverage >=90%; V2.0 releasable without V2.1.

**Risks / rollback:**
- Overall verdict behavior change can alter eval pass rates. Snapshot baselines before/after; policy version switch for aggregation if needed.

**V2.0 exit checklist (status after Phase F implementation; see [phase-f-closure.md](phase-f-closure.md)):**
- [x] Independent Prosecutor + Judge retrieval default enabled only after B+C+D verification. **Done in RH3 by owner decision.** The default is `true`; `false` remains supported. The three December 12 Phase E.4.5.1 live acceptance executions ran with `independent_retrieval=True` (owner-confirmed from structured execution logs).
- [x] Every claim evaluated; Judge queries independent of Prosecutor; overflow NEE policy covered. Implemented in Phases B-D and covered by the regression suite; accepted by the owner in RH3 on the basis of the accepted implementation and verification records.
- [x] Citation/claim validation active; no silent ID remaps. Implemented in Phases D-E and covered by the regression suite; accepted by the owner in RH3.
- [x] Grounded revision + bounded correction + O4 conservative fallback. Implemented in Phase E; accepted by the owner in RH3.
- [x] `reliability_scoring_version` + `overall_verdict_policy_version`, distribution, contradiction banner, disclaimer (Phase F)
- [x] Backward-compat tests green for payloads and API consumers (Phase F)
- [x] All phase tests executed; coverage of changed business logic reported (>=90%) (Phase F; results in phase-f-closure.md)
- [x] Synthetic walkthrough recorded in `phase-f-closure.md`. **Performed and approved December 13, 2026; defect D1 corrected, O1 documented as absent execution metadata.**
- [x] Release notes with limitations; **V2.0 separately releasable**. Written in RH3: [release-notes-v2.0.0.md](release-notes-v2.0.0.md).
- [ ] Do **not** start V2.1 until owner signs V2.0 done

---

## 5. V2.1.0 implementation phases

---

### Phase G — Retrieval config API + candidate/final K semantics (R21-01 server, R21-02)

**Requirements:** R21-01 (API), R21-02, R21-05 start.

**Modify:**
- `models/schemas.py` (`RetrievalConfig`, extend `TribunalAskRequest`)
- `retrieval/service.py` (parameterize candidate multiplier; optional `bm25` mode only if implemented)
- `config.py` safe maximums
- `orchestrator.py` accept config; return `effective_configuration`
- routes remain thin: validate via Pydantic, call orchestrator
- `.env.example`, `docs/configuration.md`

**Add:**
- `tests/test_retrieval_config_validation.py`
- `tests/test_retrieval_candidate_k.py`

**Semantics to implement and document (preserve hybrid truth):**

| Field | Meaning |
|---|---|
| `final_k` | Chunks retained after fusion/rerank for an agent call |
| `candidate_k_per_branch` | Hybrid: max results fetched from **each** of vector and BM25 before RRF (today effectively `2 * top_k`) |
| `method` | `vector` \| `hybrid` (add `bm25` only after dedicated implementation + tests) |
| `reranker` | `none` for now |

Compatibility: `top_k` maps to `final_k` when `retrieval_config` omitted. Env `RETRIEVAL_MODE` remains default method.

**Validation:** `final_k >= 1`, `candidate_k_per_branch >= final_k`, both <= max; reject query-time chunk_size/embedding changes (R21-05 / test 13).

**Acceptance:** Server enforces K semantics; effective config echoed in response; hybrid candidate counts match documentation.

**Risks:** Changing hybrid candidate formula alters recall. Default `candidate_k_per_branch = 2 * final_k` preserves V1 behavior.

---

### Phase H — Retrieval Configuration UI (R21-01, R21-02, R21-06)

**Requirements:** R21-01 UI, R21-02, R21-06.

**Modify:**
- `TribunalPanel.tsx`
- New `components/tribunal/RetrievalConfigPanel.tsx`
- `lib/api/client.ts`, `lib/types`
- constants for UI defaults/limits in `apps/web/src/lib/constants/retrieval.ts`
- tests for panel keyboard labels and submit-on-run (no fetch-on-drag)

**UX:**
- Collapsible "Retrieval Configuration" below Run controls; defaults match server.
- Show method actually used after run (from `effective_configuration`), not only requested.
- Numeric inputs/sliders with visible values; apply only on Run.
- Keep primary courtroom flow intact; mobile scrollable.

**Also:** Wire optional `document_ids` corpus filter if Corpus page selection can be passed without large redesign; if not, document as follow-up and keep API support.

**Acceptance:** Users can change method/K; advanced controls accessible; no excess network chatter.

**Rollback:** Hide panel behind feature flag `NEXT_PUBLIC_ENABLE_RETRIEVAL_LAB`.

---

### Phase I — Per-agent Evidence Inspector (R21-04)

**Requirements:** R21-04, R21-06.

**Modify/Add:**
- `components/tribunal/EvidenceInspector.tsx`
- Use `retrieval_traces` + `evidence_catalog` from API
- Update architecture page copy if it still says "No reranking" after Phase J

**Show per Witness / Prosecutor / Judge:**
- Queries, method, candidate/final K, returned counts, latency if present
- Chunk rows: id, document/page, snippet, original rank, final rank, score type + value
- Overlap badges (also retrieved by other stages) without implying collusion

**Tests:** RTL tests with fixture traces; empty traces legacy-safe.

**Acceptance:** Inspectability without displacing Claim Docket / Final Ruling.

---

### Phase J — Genuine optional reranker (R21-03)

**Requirements:** R21-03.

**Modify:**
- `retrieval/service.py` post-fusion rerank hook
- New `core/providers/reranker.py` protocol + `NullReranker` + optional `CrossEncoderReranker`
- `pyproject.toml` optional extra (reuse or extend `local-embeddings`); Dockerfile remains slim by default
- UI: enable reranker option **only** when `/health/ready` (or config endpoint) reports reranker available

**Behavior:**
- Score type labels must distinguish `vector_similarity`, `rrf_fusion`, and `cross_encoder_rerank`. Never call RRF "reranking."
- Trace original rank, fusion score (store real RRF score; stop stuffing vector similarity into hybrid-only hits as if it were fusion), rerank score, final rank.
- If reranker init fails: log warning, fall back to fusion/vector order, set `effective_configuration.reranker="none"` + warning.
- Render Dockerfile continues with `INSTALL_LOCAL_EMBEDDINGS=0` by default (no heavyweight rerank deps).

**Benchmarks:** Measure latency and ranking changes on synthetic corpus before enabling in UI.

**Acceptance:** RRF labeled as hybrid rank fusion only; optional cross-encoder works locally; Render default remains fusion-only without torch; UI cannot enable unavailable reranker.

**O7:** Select and pin the concrete local cross-encoder model only during this phase after measuring compatibility (including Apple Silicon), memory, and latency. Until then the adapter remains optional and disabled by default.

**Risks:** Apple Silicon / memory. Keep disabled on Render free tier. Rollback = NullReranker only.

**V2.1 exit note:** Phases G–K remain a separately releasable minor version after V2.0.

---

### Phase K — Reproducible run configuration + docs (R21-05, R21-06)

**Requirements:** R21-05 remainder; delivery docs.

**Modify:**
- Persist `effective_configuration` inside tribunal payload (already additive from Phase A/G)
- UI "Copy run configuration" (JSON without secrets)
- `docs/rag-design.md`, `docs/configuration.md`, release notes
- Evaluation plan updates for V2 metrics (citation validity rate, claim-level confusion vs labels)

**Acceptance:** Historical runs load; exportable config reproduces method/K/reranker/`reliability_scoring_version`/`overall_verdict_policy_version`/document scope; index-build settings not changeable at query time.

---

## 6. Cross-cutting test strategy

### Execution and coverage (required)

After each phase PR:
1. Run the relevant automated suites (`uv run pytest` in `apps/api`, `yarn test` / lint in `apps/web` as applicable).
2. Report coverage specifically for **changed business-logic modules** (target >=90%). Do not pad with trivial getters.
3. Confirm existing regression suites for upload/import, corpus indexing, `POST /tribunal/ask`, and result rendering still pass.
4. Do not claim a phase complete based on static review alone.

### Unit (mock LLM + mock retriever)

Focus modules: `query_builder`, `evidence`, `validation`, `revision`, `scoring`, retrieval K/RRF/rerank, agents parsers.

### Integration

- Orchestrator with faked retrieval returning stage-specific chunks.
- API `POST /tribunal/ask` additive fields present; legacy request `{question}` still works.
- DB round-trip old and new payloads (D7).

### Frontend

- Vitest for Retrieval Config, Evidence Inspector, warnings, disclaimer, material contradiction callout.
- Playwright smoke: run tribunal with mocked API including traces.

### Evaluation fixtures

- Expand synthetic labeled corpus under `apps/api/tests/fixtures/` and optionally `data/evals/` with fictional policy/medical text only (no real PHI/PII).
- Compare V1 baseline tag vs V2.0 on same corpus for claim-level agreement, citation validity, latency.

### Negative paths (required every relevant phase)

| Scenario | Expected direction |
|---|---|
| Empty collection | NEE / clear messaging; no Supported/Contradicted without evidence |
| Missing evidence after adequate mechanical retrieval | Unsupported when assessment finds no support/conflict; NEE when uncertain |
| Conflicting sources | Contradicted with valid cited chunk_id |
| Overflow batch failure / no retained evidence for a claim | NEE + warning; claim still judged; not silently omitted |
| Invalid citations / unknown claim IDs | warnings; no silent remap |
| Malformed agent JSON | retry then safe fallback |
| Retrieval / provider failures | warnings + NEE path; no fabricated verdicts |
| Out-of-scope document_ids | no leaked chunks at any stage |
| K boundaries / candidate < final | validation errors |
| Reranker unavailable (V2.1) | fusion fallback + disclosure |
| Legacy payload missing V2 fields | loads and renders |
| Revision correction exhausted | O4 grounded-draft or supported-only conservative response; never unverified Witness as Final Ruling |

---

## 7. Compatibility, migrations, rollback

| Concern | Approach |
|---|---|
| API clients | Additive response fields; `top_k` retained |
| UI | Tolerate missing V2 fields; progressive enhancement |
| SQLite `tribunal_results.payload` | JSON blob; Pydantic defaults for missing keys; no destructive migration |
| Feature flags | `TRIBUNAL_INDEPENDENT_RETRIEVAL` (default true for V2.0 after B+C+D passed; `false` supported), optional UI lab flag |
| Git | Work on `feature/hallucination-tribunal-v2`; use existing tag `v1-baseline-36e3d15` (do not recreate); small reviewable PRs per phase |
| Deploy | Do not change Render/Vercel secrets; new env vars optional with safe defaults |
| Rollback | Per-phase flag off or revert PR; V1 tag remains runnable |

---

## 8. Explicit non-goals

- LangGraph / CrewAI / new agent frameworks
- Open-web research
- Calibrated "accuracy %" marketing
- Side-by-side run comparison dashboards (future)
- Query-time chunk size / embedding model changes
- Unapproved torch on Render production image
- Committing, pushing, or deploying as part of planning

---

## 9. Suggested PR / review sequence

1. Planning complete (this revision) -- **STOP until owner authorizes Phase A implementation**
2. Phase A PR on `feature/hallucination-tribunal-v2` (types + fixtures); use existing `v1-baseline-36e3d15` (do not recreate)
3. Phase B PR (Prosecutor retrieval); flag default remains false
4. Phase C PR (Judge retrieval + verdict semantics); flag default remains false
5. Phase D PR (validation); after B+C+D green, enable independent retrieval by default
6. Phase E PR (grounded revision + bounded correction + O4 fallback)
7. Phase F PR (scoring transparency + overall aggregation policy + V2.0 release)
8. Owner signs V2.0.0 releasable
9. V2.1 Phases G -> K as separate PRs (separately releasable as V2.1.0); O7 model selection during Phase J

---

## 10. Resolved open decisions (O1–O7) and signoff

| ID | Resolution |
|---|---|
| **O1** | Approve D3 overall aggregation provisionally, including NEE share threshold 0.5. Require unit tests for all verdict combinations and boundaries. Keep material contradictions prominent regardless of aggregate label. |
| **O2** | Do **not** use lexical/filename overlap as authoritative semantic relevance. Deterministic checks cover retrieval completion, authorized scope, and citation validity. Evidence-based semantic assessment covers on-topic relevance and support/conflict. Prefer NEE when uncertain. |
| **O3** | Keep independent retrieval disabled by default until Phases **B, C, and D** pass. Enable by default only after retrieval, verdict coverage, claim-ID validation, and citation validation are integrated and verified. |
| **O4** | Prefer validated grounded draft fallback. If none, construct conservative response with only validated supported information and explicit uncertainty. Never return unverified Witness answer as validated Final Ruling. |
| **O5** | Contradiction banner + Claim Docket emphasis approved for V2.0. No separate summary panel. |
| **O6** | Approve constants: 8 per-claim retrievals, 2 overflow batches, 1 correction pass, proposed K limits — configurable defaults subject to measurement. Overflow claims cannot be silently omitted or marked adequately searched without relevant evidence; inadequate overflow evidence -> NEE + warning. |
| **O7** | Defer local cross-encoder model selection to Phase J after compatibility, resources, and latency evaluation. |

### Owner signoff checklist

- [x] D1 every claim evaluated; cap batches retrieval only; Judge queries independent; overflow NEE policy defined
- [x] D2 mechanical gates + evidence-based semantics; distinct Unsupported / Contradicted / NEE
- [x] D3 legacy numeric score + distributions; provisional overall aggregation with tests; contradiction banner
- [x] D4 bounded correction + O4 conservative fallback; no unlimited loops
- [x] D5 shared V2.1 config; agent-specific provenance retained
- [x] D6 local optional cross-encoder; Render free of heavy deps; RRF != reranking
- [x] D7 additive API + backward-compat tests
- [x] O1–O7 resolved as above
- [x] A–K sequence retained; independent-retrieval default gated on Phase D completion
- [x] Active branch `feature/hallucination-tribunal-v2`; tag `v1-baseline-36e3d15` already exists (do not recreate)
- [x] Requirements path corrected to `docs/HALLUCINATION_TRIBUNAL_V2_CURSOR_REQUIREMENTS.md`
- [x] Reliability scoring version distinct from overall-verdict policy version
- [x] V2.0 / V2.1 separately releasable

Still needed to start coding (process only):

- [ ] Owner authorization to begin Phase A implementation on `feature/hallucination-tribunal-v2`

---

## 11. Planning gate status

This document is the planning deliverable required by section 3 of the V2 requirements, updated after final owner resolutions on 2026-12-10.

**No application source, prompts, tests, dependencies, or deployment configs were modified for this planning update** (documentation file only). No Git tags, commits, pushes, or deploys were performed.

Product decisions D1–D7 and O1–O7 are resolved. Implementation should not begin until the owner explicitly authorizes Phase A.
