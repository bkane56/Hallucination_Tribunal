# Architecture

See the system diagram in the Architecture page of the web app.

## Components

- **apps/web** — Next.js frontend with courtroom-themed UI
- **apps/api** — FastAPI backend with tribunal orchestration
- **data/uploads** — Original uploaded files
- **data/chroma** — ChromaDB persistence
- **data/evals** — Evaluation test cases
- **data/seed** — Demo policy documents

## Production deployment

```text
Browser
   └── Vercel (Next.js) ──HTTPS──► Render (FastAPI, /app/data disk)
                                        └── HTTPS ──► OpenAI (LLM + embeddings)
```

- UI calls the Render API via `NEXT_PUBLIC_BACKEND_URL` (cross-origin; CORS on API).
- API uses OpenAI for chat and embeddings by default (`LLM_PROVIDER=openai`, `EMBEDDING_PROVIDER=openai`).
- SQLite, ChromaDB, and uploads persist on Render disk at `/app/data`.
- Optional self-hosted path: set providers to `ollama` and point `OLLAMA_BASE_URL` at a private Ollama service.

## Data Flow

1. Documents are extracted, chunked, embedded, and stored in ChromaDB + SQLite
2. Questions trigger hybrid retrieval (optional `document_ids`: `None` unrestricted, `[]` empty authorization, nonempty explicit scope)
3. Tribunal pipeline runs five LLM stages with structured outputs
4. Results persist to SQLite for replay and evaluation

## Phase E.4 integrity notes

- **Witness claim extraction** uses Witness answer text only, with deterministic span/expansion filters and a bounded faithfulness assessor. Retrieved document bodies are not supplied to the extractor.
- **Prosecutor** uses canonical objection types and treats an empty objections list as successful completion when no material deficiencies exist.
- **Judge** enforces claim-ID membership (no silent remap), citation authorization, and mechanical verdict gates on both independent-retrieval and shared-retrieval paths.
- **Revision evidence budgets** use settings aligned with ingestion `chunk_size`, counting the exact serialized evidence representation. Truncated evidence cannot establish `supported_by_evidence`.
- **Revised claim extraction** uses a dedicated answer-only prompt (`revision_claim_extraction`), not the Witness extractor with evidence bodies.
- **Development diagnostics** (`TRIBUNAL_DEV_DIAGNOSTICS`) are fail closed: the flag, an explicit `APP_ENV` in the allowlist (`development`, `local`), and the absence of every deployment indicator variable are all required. Artifacts are written exclusively, owner-only, into an owner-only directory, and raw file diagnostics are disabled on platforms without the required POSIX primitives. See [release-hardening.md](release-hardening.md) (RH2).

## Phase E closure

Phase E implementation is complete. The backend regression suite passed 482 tests, and independent review approved the validation and execution-isolation work. Three mechanically successful live acceptance executions recorded 24 logical LLM calls, zero corrections, zero application-level retries, and zero conservative fallbacks.

Remaining limitations include temporal faithfulness, answer completeness, and semantic adjudication. The claim docket stays closed after Witness extraction, so omitted material facts cannot enter adjudication as new claims. Proposed future work includes supplemental docket expansion and separate completeness and relevance assessments. Phase F scoring transparency is described below.

See [`docs/phase-e-closure.md`](phase-e-closure.md).

## Phase F claim-support scoring

All claim-support metrics derive from one collection: the final, mechanically gated Judge verdicts.

- **Claim Support Score** is the API field `reliability_score`, the legacy mean of per-verdict weights (`reliability_scoring_version=legacy_v1_mean`). It is a heuristic over adjudicated claims. It does not measure factual accuracy, answer completeness, or question relevance, and it is not a probability.
- **Overall verdict** comes from the verdict distribution, never from the numeric score (`overall_verdict_policy_version=v2_distribution_aggregate_v1`). The rules are implemented in `tribunal/scoring.py` (`aggregate_overall_verdict`) and documented in [V2_IMPLEMENTATION_PLAN.md](V2_IMPLEMENTATION_PLAN.md) section D3.
- **`verdict_distribution`** always contains all five labels for newly computed results. An empty dictionary means the distribution was not recorded (historical result).
- **`unverified_share`** (UI label "Insufficient Evidence Share") is the final gated Not Enough Evidence count over all adjudicated claims, four decimals, `null` when there are no claims or the value was not recorded.
- **`material_contradictions` / `material_contradiction_count`** list every gated Contradicted verdict. No additional model call or materiality judgment is made. `null` count means not recorded; `0` means computed zero.
- **`final_ruling_validation_status`** is derived from execution metadata only and is separate from claim-support metrics. `null` means not recorded, and the UI shows "Validation status not recorded" rather than inferring success from missing warnings.

Historical results are never recomputed. Results saved on the feature branch before Phase F carry `overall_verdict_policy_version=v2_distribution_aggregate_v1` although their overall verdict came from score thresholds. The recorded distribution, not the version string, identifies Phase F results. See [phase-f-closure.md](phase-f-closure.md).
