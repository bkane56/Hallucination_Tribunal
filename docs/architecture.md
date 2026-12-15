# Architecture (V2.0)

This document describes the system as released in V2.0. Phase history is kept in the phase closure documents and in [V2_IMPLEMENTATION_PLAN.md](V2_IMPLEMENTATION_PLAN.md). Which parts are deterministic and which are model judgments is called out explicitly, because the distinction is the point of the design.

## Components

- **apps/web**: Next.js 15 frontend (courtroom-themed UI, Claim Docket, Final Ruling, evaluation dashboard).
- **apps/api**: FastAPI backend with tribunal orchestration, retrieval, validation, scoring and persistence.
- **data/uploads**: original uploaded files.
- **data/chroma**: ChromaDB persistence (vector index).
- **data/tribunal.db**: SQLite store for documents, chunks, tribunal results and evaluation runs.
- **data/evals**, **data/seed**: evaluation cases and demo policy documents.

## Pipeline

```mermaid
flowchart TD
    Q[Question and optional document scope] --> R[Retrieval: hybrid vector plus BM25]
    R --> W[Witness drafts a cited answer]
    W --> CE[Claim extraction from Witness text only, with faithfulness assessment]
    CE --> D[Closed claim docket]
    D --> P[Prosecutor: per-claim objections]
    D --> J[Judge: one verdict per claim]
    IR[(Independent retrieval: Prosecutor and Judge search the corpus themselves)] -.-> P
    IR -.-> J
    P --> J
    J --> G[Mechanical gates: claim-ID membership, citation authorization, evidence adequacy]
    G --> REV[Grounded revision of the answer, one bounded correction pass]
    REV --> V[Revision validation or conservative fallback]
    G --> S[Scoring: verdict distribution, Claim Support Score, overall verdict]
    V --> OUT[Final Ruling]
    S --> OUT
    OUT --> DB[(SQLite result payload)]
```

## Stages and responsibilities

| Stage | Kind | Responsibility |
| --- | --- | --- |
| Retrieval | Deterministic given an index | Hybrid vector and BM25 fusion over authorized documents (`document_ids`: `None` unrestricted, `[]` empty authorization, nonempty explicit scope). Out-of-scope chunks are dropped with a warning |
| Witness | Model | Drafts an answer from retrieved chunks with citations |
| Claim extraction | Model plus deterministic filters | Extracts atomic claims from the Witness text only, with span and expansion filters and a bounded faithfulness assessor (one correction pass). Lexical token comparison normalizes possessive apostrophes only. The correction call receives bounded, fenced feedback (assessor omissions, rejected words, flagged claim texts) and never the assessor rationale; every corrected claim must still pass the same span, expansion and assessor checks. Retrieved document bodies are not given to the extractor |
| Prosecutor | Model plus deterministic validation | Objects per claim using canonical objection types. An empty objection list is a valid completion |
| Judge | Model plus mechanical gates | One verdict per docket claim from the five verdict labels. Claim IDs must belong to the docket (no silent remap). Citations must belong to authorized evidence |
| Gates | Deterministic | Downgrade a verdict to Not Enough Evidence when retrieval failed or was empty, when evidence adequacy is not established, or when no valid authorized citation survives. A Contradicted verdict survives only with a valid authorized citation |
| Revision | Model plus deterministic checks | Rewrites the answer using only evidence tied to existing docket claims, with a bounded evidence budget and one correction pass. Truncated evidence cannot establish support. Revised-claim extraction may spend the shared correction budget on one extractor-directed correction when originating-span or lexical-expansion filters fail. Separately, the reviser correction call receives typed validation records (failure kind plus the bounded revised assertion text) as code-authored guidance and a fenced untrusted list, at most 8 items of 300 characters, and never the assessor rationale; the validators are unchanged |
| Revision validation | Model assessment plus deterministic checks | Failure produces a conservative Final Ruling that is not the unverified draft |
| Scoring | Deterministic | Verdict distribution, legacy Claim Support Score, distribution-based overall verdict |

## Independent retrieval

Independent retrieval is the V2.0 default (`TRIBUNAL_INDEPENDENT_RETRIEVAL=true`). The Prosecutor and the Judge run their own retrieval against the authorized corpus instead of reusing the Witness chunks, so an agent can find contradicting or missing evidence the Witness never saw. Results from all agents are merged into a deduplicated evidence catalog (`EvidenceCatalogBuilder`) that records the origin of every chunk (`witness`, `prosecutor`, `judge`) and a `RetrievalTrace` per retrieval attempt (query, method, candidate and retained counts, latency, warnings).

- Budgets (`constants/tribunal.py`): up to 8 claims receive per-claim retrieval, at most 2 batched queries cover the overflow, one correction pass for extraction and one for revision.
- It adds embedding queries only. It adds no LLM stage. Typical runs use about 8 logical LLM calls and the documented maximum is 13.
- Retrieval authorization is unchanged: every retrieval is bounded by the request's `document_ids`.
- A retrieval failure becomes a warning and a failed claim search status, which the gates convert to Not Enough Evidence for the affected claims.
- `TRIBUNAL_INDEPENDENT_RETRIEVAL=false` is a supported configuration. All agents then reuse the Witness evidence (one retrieval call, no evidence catalog). The setting used by a run is recorded in `effective_configuration.independent_retrieval`.

## Claim support scoring

All claim-support metrics derive from one collection: the final, mechanically gated Judge verdicts.

- **Claim Support Score** is the API field `reliability_score`, the legacy mean of per-verdict weights (`reliability_scoring_version=legacy_v1_mean`). It is a heuristic over adjudicated claims. It does not measure factual accuracy, answer completeness or question relevance, and it is not a probability.
- **Overall verdict** comes from the verdict distribution, never from the numeric score (`overall_verdict_policy_version=v2_distribution_aggregate_v1`). Rules R0 to R8 are in `tribunal/scoring.py` (`aggregate_overall_verdict`) and in [phase-f-closure.md](phase-f-closure.md).
- **`verdict_distribution`** always contains all five labels for newly computed results. An empty dictionary means the distribution was not recorded (historical result).
- **`unverified_share`** (UI label "Insufficient Evidence Share") is the final gated Not Enough Evidence count over all adjudicated claims, four decimals, `null` when there are no claims or the value was not recorded.
- **`material_contradictions` and `material_contradiction_count`** list every gated Contradicted verdict. No extra model call or materiality judgment is made. `null` count means not recorded; `0` means computed zero.
- **`final_ruling_validation_status`** is derived from execution metadata only and is separate from claim-support metrics. `null` means not recorded; the UI then shows "Validation status not recorded".

## Persistence and historical compatibility

- Each result is stored as a JSON payload in SQLite. The payload is the only read source. The `overall_verdict` column holds the canonical label for new rows (RH2) and the text `Verdict.X` for older rows; neither is migrated.
- V2 fields are additive and nullable. Missing metadata is distinguishable from computed zero. Nothing is recomputed on read, and no policy version is assigned on read.
- A stored `effective_configuration` that lacks the independent retrieval flag reads as shared retrieval. A recorded flag is never replaced by the current setting.
- Results saved from the feature branch before Phase F carry a policy version stamp although their overall verdict came from score thresholds. The recorded distribution, not the version string, identifies Phase F results.
- A V1 deployment can read and serve V2 results through its database reader and result route, without the V2 additive fields. See the rollback rehearsal in [release-hardening.md](release-hardening.md).

## Versioning

The application version (`2.0.3`) is defined once in `hallucination_tribunal.__version__` and must match `pyproject.toml`, the `uv.lock` project entry and `apps/web/package.json` (enforced by `tests/test_version_consistency.py`). It is independent of the scoring identifier (`legacy_v1_mean`), the aggregation identifier (`v2_distribution_aggregate_v1`) and evaluation fixture versions, which describe stored data semantics and do not change with a release.

## Production deployment

```text
Browser
   └── Vercel (Next.js) ──HTTPS──► Render (FastAPI in Docker, /app/data disk)
                                        └── HTTPS ──► OpenAI (LLM + embeddings)
```

- The UI calls the Render API through `NEXT_PUBLIC_BACKEND_URL` (cross-origin, CORS on the API).
- The API uses OpenAI for chat and embeddings by default. An Ollama or local-embeddings path is available for self-hosted use.
- SQLite, ChromaDB and uploads persist on the Render disk at `/app/data`.
- The API image is built from `apps/api/Dockerfile`, which installs runtime dependencies from `uv.lock` with hash verification (pinned uv, no dev packages) from the `apps/api` build context filtered by `.dockerignore`. The default image was verified locally on linux/amd64 under emulation, and the image is not claimed to be byte-for-byte reproducible; see [deployment.md](deployment.md#production-dependency-reproducibility).

## Integrity notes

- Witness claim extraction uses the Witness answer text only.
- The Judge enforces claim-ID membership and citation authorization on both retrieval paths.
- Revision evidence budgets align with the ingestion `chunk_size`, and truncated evidence cannot establish `supported_by_evidence`.
- Revised-claim extraction uses a dedicated answer-only prompt.
- Development diagnostics (`TRIBUNAL_DEV_DIAGNOSTICS`) fail closed and are limited to local development. See [privacy-and-security.md](privacy-and-security.md).

## Limitations

- The claim docket is closed after Witness extraction. A material fact the Witness omitted cannot be added as a new claim, so omissions are not adjudicated.
- Answer completeness and question relevance are not assessed.
- Temporal faithfulness and semantic adjudication are model assessments, not deterministic checks, and are uncalibrated.
- Phase history: [phase-e-closure.md](phase-e-closure.md), [phase-f-closure.md](phase-f-closure.md), [release-hardening.md](release-hardening.md).
