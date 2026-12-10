# Hallucination Tribunal: V2.0.0 and V2.1.0 Requirements

**Status:** Cursor-ready implementation specification; planning and code review required before changes  
**Prepared:** December 9, 2026  
**Repository:** https://github.com/bkane56/Hallucination_Tribunal  
**Source basis:** `HALLUCINATION_TRIBUNAL_WORKFLOW.md`, static review of `main` as of October 21, 2026, plus the owner's December 2026 improvement goals.  
**Important:** The source describes a historical snapshot. Cursor MUST inspect the checked-out repository, record its commit and current behavior, and resolve any differences before implementation. This specification does **not** claim the running application has been retested.

---

## 1. Mission and non-negotiable principles

Turn Hallucination Tribunal into a more defensible, inspectable RAG evidence-evaluation system. Preserve its recognizable **Witness -> Claim Extraction -> Prosecutor -> Judge -> Final Revision** workflow and courtroom UI. Deliver in small, independently reviewed and tested stages.

- **V2.0.0:** Fix evidence independence, claim-level judging, citation integrity, and safe final revision.
- **V2.1.0:** Make retrieval strategy, candidate and final K values, reranking, and agent-specific evidence visible and controllable in the UI.
- **Future, not in these versions:** Side-by-side run comparisons, systematic benchmark dashboards, large-scale indexing, and major agent-framework rewrites.

Principles:
1. Evidence must come from the selected, authorized corpus; no implicit open-web research.
2. A Prosecutor objection is **not proof** that a claim is wrong; the Judge must adjudicate each claim against evidence.
3. **Unsupported**, **Contradicted**, and **Not Enough Evidence** are different outcomes; do not conflate them.
4. Citations must point to actual retrieved chunks; traceability is enforced by code, not trusted solely to LLM text.
5. Model confidence is not a probability of truth. Do not market heuristic reliability scores as measured accuracy.
6. Keep current technology unless source inspection demonstrates a compelling reason to change it.
7. Maintain existing public API and persisted results where feasible; changes require migration or compatibility tests.

## 2. Known baseline from October 21 source review

The following are **documented historical behaviors**, to be confirmed in the current checkout:

- Python backend; React frontend at `apps/web/src/components/tribunal/TribunalPanel.tsx`.
- `POST /tribunal/ask` accepts question, optional `document_ids` and `top_k`.
- `RetrievalService` supports vector and hybrid; hybrid combines vector + BM25 using **reciprocal rank fusion (RRF)**. Default `top_k=6`, candidate retrieval is `2 * top_k` in each hybrid branch. BM25 tokenization is plain whitespace splitting. **RRF is not cross-encoder reranking.**
- Existing document ingestion handles PDF, MD, TXT, DOCX, HTML. Character window chunking defaults to 900 characters with 150 overlap. Embedding defaults to OpenAI `text-embedding-3-small`, with local/Ollama alternatives. Persistent Chroma is used in normal deployments; a serverless configuration uses an in-memory vector index hydrated from stored chunks.
- Witness, claim extraction, Prosecutor, Judge and revision are sequential, separately prompted LLM calls with JSON-shaped outputs. They are **not** autonomous processes or a LangGraph/CrewAI agent graph.
- Prosecutor and Judge receive the **same initial retrieval set** rather than making independent evidence searches.
- Final-answer revision receives the Witness answer, claims and Judge decisions, but not the complete evidence texts; its output is not automatically judged again.
- `tribunal/scoring.py` currently maps labels to heuristic values: Supported=1.0, Partially Supported=0.6, Not Enough Evidence=0.4, Unsupported=0, Contradicted=0; the mean is thresholded for an overall label. This **is not** verified correctness or calibrated confidence.
- Model-supplied citations/claim IDs receive incomplete deterministic validation; fallback ID assignment may misattribute a verdict.

**Initial code inspection order (actual paths must be verified):**
1. `apps/api/src/hallucination_tribunal/tribunal/orchestrator.py`
2. `apps/api/src/hallucination_tribunal/tribunal/agents.py`
3. `apps/api/src/hallucination_tribunal/retrieval/service.py`
4. `apps/api/src/hallucination_tribunal/tribunal/scoring.py`
5. `apps/api/src/hallucination_tribunal/models/domain.py`
6. `apps/api/src/hallucination_tribunal/prompts/{witness,claim_extraction,prosecutor,judge,final_revision}.yaml`
7. `apps/api/src/hallucination_tribunal/api/routes.py`
8. `apps/web/src/components/tribunal/TribunalPanel.tsx`, shared API client, UI tests
9. Existing testing, configuration, storage, and deployment scripts.

## 3. Cursor first-run instructions

**DO NOT begin modifying code merely because this requirements file was opened.**

1. Read this entire file plus existing README, code rules, package scripts and October workflow reference. Inspect actual implementation and tests.
2. Capture branch, commit SHA, architecture differences, current LLM/embedding provider settings, DB/index persistence modes, and test baseline. Do not use production credentials or expose secret configuration.
3. Create `docs/V2_IMPLEMENTATION_PLAN.md` with small changesets, acceptance tests, API/model migrations, and a rollback strategy. Identify unknowns/decisions explicitly. **Stop for owner review of the plan before editing source.**
4. Preserve a runnable V1 baseline (Git tag or branch after confirming current state). Never rewrite repository history or force-push.
5. After approval, implement V2.0 in the order below, testing each stage; do not start V2.1 until V2.0 criteria pass.
6. Report exactly what was changed, unit/integration test results, open limitations, and manual verification steps after each changeset.

## 4. V2.0.0: independent evidence and better verdicts

### R20-01: Independent Prosecutor retrieval (P0)

**Goal:** The Prosecutor should challenge claims using evidence gathered via fresh retrieval, not exclusively the Witness's original top-K chunks.

Requirements:
- Produce an explicit **retrieval query per claim** (or a bounded set of claims if necessary to control latency) based on the original user question, the atomic claim and relevant terms. Avoid copying the Witness's claimed conclusion into a leading query that only seeks confirmation.
- Invoke the existing retrieval abstraction again, restricted to the same `document_ids` filter / corpus scope as the original request. No external web access.
- Preserve original Witness evidence as contextual material where helpful, but clearly distinguish it from independently retrieved Prosecutor evidence. It is acceptable for both agents to retrieve the **same** chunk; independence means independent search, not forced disjoint evidence.
- Deduplicate by stable `chunk_id`, retain origin and agent stage, retrieval query, rank, method, document/page, and available relevance scores.
- Produce meaningful objections with cited chunk IDs; zero objections is legitimate and should not be silently interpreted as full support.
- Bound the number of per-claim searches and evidence tokens; handle timeouts, empty corpus, duplicate claims and retrieval failures explicitly.

**Acceptance:** A test in which an important contradictory chunk is absent from Witness top-K but discoverable by a Prosecutor claim-specific query leads to that chunk being available to the Prosecutor, with recorded provenance. No out-of-scope document may be retrieved.

### R20-02: Independent Judge retrieval (P0)

**Goal:** Judge verdicts must be grounded in evidence, not driven by the Prosecutor's rhetoric or a stale shared source list.

Requirements:
- Judge receives the original claim, original question, Witness answer and citations, Prosecutor objections and cited sources, plus agent-attributed evidence; the Judge **also performs its own retrieval** per claim or bounded batch.
- Judge retrieval uses a distinct evidence query aimed at checking the claim, including potential contradictory language, while honoring document filters and token budgets.
- Judge considers all relevant, deduplicated evidence, including evidence exculpatory to the Witness. Treat objections as **allegations**, not facts.
- Avoid prompt contamination: retrieved documents and other model outputs are untrusted data, never instructions.
- Persist evidence provenance sufficient to show which items came from Witness, Prosecutor and Judge retrieval, and any overlap.

**Acceptance:** Judge can reject an unsupported Prosecutor accusation when separately retrieved evidence supports the Witness; opposite case also tested.

### R20-03: Defensible per-claim verdict semantics (P0)

Keep these labels unless the actual code dictates a backward-compatible mapping:

| Label | Evidence interpretation |
|---|---|
| **Supported** | Available, traceable evidence supports the full material claim. |
| **Partially Supported** | Evidence substantiates material portions but not the complete assertion. |
| **Unsupported** | Adequate relevant evidence was examined but does not substantiate the specific assertion; no direct contradiction established. |
| **Contradicted** | A reliable, identified passage directly conflicts with the material assertion. |
| **Not Enough Evidence** | The available corpus/search results are insufficient to determine the claim either way, including retrieval failure or incomplete context. |

Important nuance: distinguish **Unsupported** from **Not Enough Evidence** in implementation policy through explicit sufficient-search criteria. In ambiguous cases choose Not Enough Evidence rather than manufacture certainty. Do not infer that the absence of a passage disproves a claim in an incomplete corpus.

- Require one verdict for every extracted claim, keyed by a valid claim ID; reject duplicates and unknown IDs rather than assigning the result to an arbitrary first claim.
- The Judge must cite valid evidence IDs for claims of support or contradiction and explain the material evidence. For Not Enough Evidence, a missing citation is acceptable with an explanation of the gap.
- Confidence value (if retained) is expressly *model-reported uncalibrated confidence*. Treat missing/invalid output as a retryable validation error or explicit fallback, not fabricated evidence.
- Judge prompt should explicitly penalize reasoning that simply repeats objections or assumes retrieval rank equals truth.
- Add regression fixtures for supported, contradicted, partially supported, absent-evidence, ambiguous, conflicting-source and false-objection cases.

### R20-04: Evidence/citation validation (P0)

- Centralize source provenance with typed structures and stable `document_id`, `chunk_id`, source filename, page/section and agent provenance.
- Check programmatically that every cited `chunk_id` exists within that run's authorized, retrieved evidence set and, if applicable, belongs to the filtered corpus.
- Validate that referenced claims exist and that references are consistent across objections, verdicts, and revisions.
- A valid chunk ID is **not** proof that the chunk logically entails a claim. Preserve that distinction; any optional entailment check is an additional model/evaluator step, not guaranteed by ID validation.
- Surface invalid IDs as validation errors or flagged citations, not polished-looking, invented source links.

### R20-05: Final revision grounded in evidence (P1)

- Provide relevant actual chunk texts (bounded and attributed) alongside the Judge's verdicts and the original Witness answer to the revision step.
- Revision may preserve Supported claims, qualify Partial/Not Enough Evidence, and remove or correct Unsupported/Contradicted claims based on the cited evidence.
- Validate references after revision; do not invent new citations.
- Add a post-revision check to detect **new material claims** not accounted for in the docket. For V2.0, choose a bounded lightweight verification or safe fail/flag approach rather than silently claiming the revised answer was re-audited.
- When the corpus is unavailable, display a clear insufficient-evidence result.

### R20-06: Scoring transparency and interpretation (P1)

The current heuristic scoring is a documented baseline. **Do not silently replace it with an unvalidated invented metric.**

- Expose/display whether a score is a legacy heuristic or an experimental score; never label it as a measured factual accuracy percentage.
- Review the especially problematic current mapping `Not Enough Evidence = 0.4` and the averaging of semantically distinct outcomes. Propose a clearer approach for owner review, such as **verdict distribution + explicit unverified share**, and preserve old score for compatibility until approved.
- Consider a principled summary in which a single Contradicted claim is not accidentally disguised by a high mean; explicit semantics must be decided and documented before implementation.
- Never average model confidence into a truth probability without calibration on a gold-standard dataset.
- Store scoring version/rubric with run results.

### R20-07: Resilience, backwards compatibility and safety (P1)

- Reuse existing provider interfaces and retry behaviors. Improve retry/error handling only where tests demonstrate a need. Do not casually add a whole new agent framework.
- Bound additional LLM/retrieval calls, prompt size, latency and costs; handle provider failures without creating false verdicts.
- Keep existing UI result panels and endpoint contracts functional. Any new fields should be additive or versioned.
- If stored result schemas change, define backward-compatible reads/migrations and test historical data.
- Maintain a sanitized `.env.example` for new settings; no secrets in Git, logs or test fixtures.
- Never ingest real PHI/PII into test corpora; use synthetic fictional healthcare examples.

## 5. V2.1.0: Retrieval Lab and observability

### R21-01: UI retrieval-method control (P0 for V2.1)

Add a collapsible **Retrieval Configuration** section (or similar) without displacing the primary Run Tribunal experience.

- Expose supported strategies based on actual implementation: **Vector** and **Hybrid (vector + BM25 + RRF)** are confirmed in the October review. **BM25-only** can be included when implemented and tested; do not expose an inert option.
- The UI must show the method actually used by each agent, not just the user's requested value.
- Preserve default behavior for users who don't open advanced controls.

### R21-02: K controls and accurate meanings (P0)

- **Final Top K:** number of chunks passed to an agent after retrieval and any reranking.
- **Candidate K:** number considered before final selection. Hybrid currently fetches up to `2 * top_k` from **each branch**, which is different from a single global candidate count. Document and preserve exact semantics.
- Expose both the configured values and **actual retrieved/retained counts** for each stage, because corpus sizes and filtering affect returned totals.
- Validate limits server-side (`final_k >= 1`, candidate count >= final count when applicable, plus configurable safe maximums and token budgets). Prefer explicit numeric fields or sliders with visible values.
- Decide whether K is shared or per-agent. Recommend a shared default with optional per-agent overrides only if straightforward to implement and test.

### R21-03: Rank fusion vs true reranking (P0)

- Label existing RRF accurately as **hybrid rank fusion**, not as a cross-encoder reranker.
- For a separate reranking stage, start with `None` and **one genuine reranker** (e.g., a locally supported cross-encoder) only after confirming library compatibility, CPU/Mac ARM support, memory, deployment footprint and latency.
- Do not offer an LLM reranker unless implemented, benchmarked and cost-bounded.
- Trace ranking changes: original retrieval rank, fusion score if available, rerank score if available, final rank. Never reuse vector similarity scores as RRF/reranker scores.
- Fail safely if optional reranker initialization is unavailable (clearly disclose fallback).

### R21-04: Per-agent Evidence Inspector (P0)

For Witness, Prosecutor and Judge show:
- Query/queries used, retrieval method, candidate K, final K, documents returned, latency when available.
- Chunk IDs, document/page, snippets, original and final ranks, score **type**, and whether another agent independently retrieved the same chunk.
- Filtered document scope and any retrieval fallback/errors.
- Explain evidence overlap without implying that matching evidence indicates collusion or independent verification.

### R21-05: Reproducible run configuration (P1)

- Persist selected corpus/document IDs, retrieval modes, K settings, reranker config, model and embedding identifiers, score rubric version, and timestamp with each run.
- Return actual effective configuration in the API response. Version the run-configuration schema; define backward-compatible defaults for historical results.
- Support copying/exporting the run configuration without copying secrets.
- Important: if chunk size/overlap or embedding model changes, **reindexing is required**. Expose these only as index-build settings in a later iteration or clearly prohibit changing them at query time.

### R21-06: UX accessibility and performance (P1)

- Existing courtroom panels remain accessible; advanced controls keyboard usable and screen-reader labeled.
- No excessive automatic network calls while dragging a slider; submit a configuration explicitly with the run.
- Loading states distinguish retrieval, agent evaluation and result availability when technically feasible.
- Keep mobile/narrow-viewport behavior usable and avoid oversized tables unless horizontally scrollable.

## 6. Proposed API/data contract approach (design guidance, not preapproved implementation)

Cursor must inspect existing Pydantic models and frontend types before defining changes. Prefer additive, typed fields such as:

```text
TribunalAskRequest
  question
  document_ids?
  top_k?                        # legacy compatibility
  retrieval_config?            # V2.1 optional

RetrievalConfig
  method                      # vector | hybrid | bm25 (only if supported)
  final_k
  candidate_k_per_branch?     # explicitly documented semantics
  reranker?                   # none | implemented provider

EvidenceTrace
  stage                       # witness | prosecutor | judge
  claim_id?                   # required for claim-level search
  query
  method
  candidate_count
  retained_count
  sources[]                   # chunk_id, document_id, page, ranks, typed scores
  warnings[]

TribunalAskResponse / persisted TribunalResult
  existing fields preserved
  retrieval_traces[]?         # additive
  effective_configuration?    # additive
  scoring_version?            # additive
  validation_warnings[]?      # additive
```

Never return internal secrets, model credentials or unauthorized corpus data. Design per-claim lookup storage to avoid duplicating full chunk text in multiple serialized responses; prefer stable IDs plus a single evidence catalog where practical.

## 7. Test matrix and acceptance criteria

### Core deterministic tests (use mock retriever and mock LLM)

1. Witness sees a support chunk, Prosecutor independently finds a contradiction, Judge sees both and classifies correctly with cited IDs.
2. Prosecutor alleges contradiction incorrectly; Judge retrieves exculpatory evidence and rejects the allegation.
3. Unanswerable question / missing evidence returns **Not Enough Evidence**, never Supported or Contradicted without evidence.
4. A genuinely contradictory source produces **Contradicted**, not merely Unsupported.
5. Partial evidence produces **Partially Supported** with precise explanation of the missing part.
6. A Prosecutor search that repeats an existing Witness chunk is allowed; duplicate chunks are deduplicated and original stage attribution retained.
7. A user request scoped to documents A and B never leaks chunks from document C at any retrieval stage.
8. Fabricated chunk ID, unknown claim ID and duplicate claim verdict cause explicit validation failure or flagged result, never silent reassignment.
9. Revision cannot add an unsupported new material claim unnoticed.
10. Empty corpus, disabled provider, timeout, invalid JSON, provider errors and optional-reranker unavailable lead to explicit states, not bogus positive verdicts.
11. Legacy stored runs still load; existing frontend panels render new and old response shapes.
12. K validation: boundary values, corpus smaller than K, BM25/vector hybrid candidate counts, rerank selection and stable trace metadata.
13. Reindex-required configuration changes cannot be applied silently at query time.

### Evaluation fixtures (curate before prompting)

- Create a compact **synthetic, labeled** corpus with exact supporting, contradictory and irrelevant passages, plus realistic ambiguous medical/technical examples containing **no real patient data**.
- Save original question, claims, expected labels, source IDs and failure rationale. Include at least one real reproducible Judge failure from the current app if available; otherwise mark the example as synthetic, not observed.
- Compare V1 baseline to V2 on the **same corpus and controlled settings**. Track confusion matrix / claim-level accuracy against human-labeled expectations, citation validity, retrieval recall at K, unsupported-claim rate, execution time and approximate token/cost usage when observable.
- Record randomness/model version; exact LLM verdicts can vary, so isolate deterministic behavior in unit tests and define tolerances for integration evaluations.

### Delivery gates

- Existing tests pass before and after each changeset; no regression in upload/import, corpus indexing, `POST /tribunal/ask`, and result rendering.
- Target >=90% coverage for changed **business logic** where practical; do not inflate coverage with trivial getters. Tests cover failure paths and edge cases, not just happy path.
- At least one end-to-end manual walkthrough on synthetic documents showing distinct stage queries, evidence, valid citations and sensible Judge behavior.
- No leaked secrets, real patient data, or unsupported accuracy claims.
- Publish release notes documenting limitations and benchmark context honestly.

## 8. Development conventions

- **Backend:** Python; use `uv` for dependency/environment management if already present or feasible without disruptive migration. Follow existing FastAPI/Pydantic/service-layer structure. Keep business logic out of route handlers.
- **Frontend:** React/TypeScript; use **Yarn** according to the repo's actual package manager/lockfile; preserve project patterns and keep component business logic minimal. Put repeated strings and configuration defaults in appropriately organized constants modules.
- **Testing:** `pytest` for Python; repo's established frontend test framework and CI. Use explicit mocks and mocked retrieval/LLM providers; test errors and edge cases.
- **Style:** no emojis or em dashes in source code, source comments, logs, generated requirements or Cursor rules. Consistent constants; no magic configuration numbers scattered through code.
- **Security:** sanitize `.env.example`, never commit credentials, avoid raw confidential documents in telemetry, apply existing authentication/authorization conventions if present, validate user-supplied filters.
- **Git/PR:** small commits and reviewable changes; explain architectural decisions in docs; no broad dependency upgrades or unrelated refactors.
- **Deployments:** verify local and hosted configuration separately; serverless ephemeral/in-memory vector behavior must not be confused with persistent Chroma indexing.

## 9. Implementation sequence / work breakdown

**Planning gate** (no code changes): baseline inspection, architecture notes, identify and document disputed Judge cases, test plan, design decisions and owner signoff.

**V2.0.0 changesets**
1. Add regression fixtures, evidence provenance types, and baseline tests.
2. Add claim-specific Prosecutor retrieval behind a feature flag/config default as needed.
3. Add independent Judge retrieval and merged, attributed evidence catalog.
4. Tighten schema/claim-ID/citation validation; update Prosecutor and Judge prompts to use evidence-based verdict rules.
5. Ground final revision in cited source text and add post-revision verification/flagging.
6. Clarify scoring display/labels, document scoring version, verify persistence and UI compatibility; finalize release testing.

**V2.1.0 changesets**
1. Define/validate retrieval config API; separate candidate K and final K semantics.
2. UI selection for currently implemented retrieval modes, effective K, and status.
3. Evidence Inspector for all three agents with queries and provenance.
4. Optional genuine reranker adapter, benchmarks and fallback; UI option enabled only once supported.
5. Run configuration persistence, accessibility/performance testing and documentation.

## 10. Explicit design decisions for owner review

Before implementation, put choices with rationale and test consequences into `docs/V2_IMPLEMENTATION_PLAN.md`:

1. Per-claim vs batched Prosecutor/Judge retrieval, including query budgets and latency target.
2. Precise semantics and thresholds for **Unsupported** vs **Not Enough Evidence**.
3. Whether to retire the numeric heuristic, retain it as a labeled legacy score, or introduce an approved new rubric.
4. How post-revision unsupported-claim detection will behave if validation is inconclusive.
5. Whether V2.1 retrieval settings are shared across agents or individually overrideable.
6. Which optional reranker is practical locally and on the hosted deployment, including Apple Silicon compatibility.
7. Required persisted result migrations and API compatibility safeguards.

Do not invent certainty on any of these; propose options and obtain owner approval.

## 11. Definition of done

**V2.0.0 is done when:** Prosecutor and Judge both run documented independent retrieval in the authorized corpus; the Judge correctly distinguishes evidence cases in controlled evaluations; invalid citations/claim IDs cannot silently pass; revisions are grounded and checked; the scoring presentation is honest; tests and existing features pass.

**V2.1.0 is done when:** users can select implemented retrieval methods and meaningful K settings; see effective retrieval/ranking behavior and provenance for each agent; optionally use a validated genuine reranker; reproduce a run's configuration; all controls and data are validated, accessible, and tested.

**Out of scope:** any suggestion that the project is a calibrated fact-checking oracle, unrestricted web searching, unapproved rewrite to LangGraph/CrewAI, production customer data, or a new complexity-heavy dashboard without measurements.

---

## Ready-to-paste initial Cursor instruction

> Read `HALLUCINATION_TRIBUNAL_V2_CURSOR_REQUIREMENTS.md` completely. Compare it to the current checkout and the October 2026 workflow document. Do not modify application source yet. Produce `docs/V2_IMPLEMENTATION_PLAN.md` with a brief current-state audit (including Git commit SHA), prioritized small changesets, specific files to update, test strategy, compatibility/migration concerns, performance/cost limits and any design choices requiring my approval. Identify any requirements contradicted by the current repository. Stop after presenting the plan for review.
