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
- **Development diagnostics** (`TRIBUNAL_DEV_DIAGNOSTICS`) cannot activate in production/staging or on Vercel by setting the flag alone.

## Phase E closure

Phase E implementation is complete. The backend regression suite passed 482 tests, and independent review approved the validation and execution-isolation work. Three mechanically successful live acceptance executions recorded 24 logical LLM calls, zero corrections, zero application-level retries, and zero conservative fallbacks.

Remaining limitations include temporal faithfulness, answer completeness, and semantic adjudication. The claim docket stays closed after Witness extraction, so omitted material facts cannot enter adjudication as new claims. Proposed future work includes supplemental docket expansion and separate completeness and relevance assessments. Phase F scoring transparency remains next.

See [`docs/phase-e-closure.md`](phase-e-closure.md).
