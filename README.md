# The Hallucination Tribunal

A retrieval-augmented generation (RAG) application that does not stop at "the answer has citations". It puts every answer on trial. A Witness drafts an answer from a controlled document corpus, the answer is broken into individual claims, a Prosecutor challenges each claim, a Judge rules on each one against evidence it retrieves independently, and a set of deterministic gates decides which rulings are allowed to stand. The result is a per-claim verdict record and a Final Ruling, not a single confidence number.

Version 2.0.3. Built to demonstrate retrieval, multi-agent orchestration, claim-level verification, and the engineering discipline needed to make a probabilistic system fail conservatively.

- [The problem](#the-problem)
- [Why citations are not enough](#why-citations-are-not-enough)
- [Tribunal architecture](#tribunal-architecture)
- [Independent retrieval and agent responsibilities](#independent-retrieval-and-agent-responsibilities)
- [Evidence provenance, authorization and validation](#evidence-provenance-authorization-and-validation)
- [Grounded revision and bounded correction](#grounded-revision-and-bounded-correction)
- [Verdict aggregation and the Claim Support Score](#verdict-aggregation-and-the-claim-support-score)
- [Conservative failure behavior](#conservative-failure-behavior)
- [Deterministic guarantees and model judgments](#deterministic-guarantees-and-model-judgments)
- [Historical compatibility](#historical-compatibility)
- [Security and privacy boundaries](#security-and-privacy-boundaries)
- [Known limitations](#known-limitations)
- [Technology stack and deployment](#technology-stack-and-deployment)
- [Local installation and configuration](#local-installation-and-configuration)
- [Testing, CI and engineering quality](#testing-ci-and-engineering-quality)
- [Release documentation](#release-documentation)

## The problem

Language models produce fluent answers whether or not the underlying documents support them. In a document-grounded setting the failure is subtle: the answer reads well, cites a real file, and still states something the file does not say, says the opposite, or presents a past fact as current. Reviewers cannot realistically re-read every source for every answer.

The Hallucination Tribunal treats review as a first-class part of the system. Instead of asking the model whether its own answer is correct, it separates the roles of author, challenger and adjudicator, gives the challenger and adjudicator their own evidence, and then constrains what any of them may publish with checks that do not depend on model judgment.

## Why citations are not enough

A citation-bearing answer proves that the model named a source. It does not prove that the source supports the sentence it is attached to. Three failure modes survive a "cited answer" check:

1. **Citation without support.** The cited chunk is on topic but does not contain the claim.
2. **Support selected by the author.** The Witness retrieved the evidence and chose what to cite, so evidence that contradicts the answer may never have been seen.
3. **Citation identifiers treated as proof.** A well-formed identifier says nothing about whether the chunk was retrieved, authorized, or relevant.

The tribunal addresses these separately. Claims are adjudicated one at a time. The Prosecutor and Judge search the corpus themselves. Citation identifiers are checked mechanically against the evidence actually retrieved and authorized, and they are never treated as proof of support. Support itself remains a model judgment, and the system says so.

## Tribunal architecture

```mermaid
flowchart TD
    Q[Question and optional document scope] --> R[Retrieval: hybrid vector plus BM25]
    R --> W[Witness drafts a cited answer]
    W --> CE[Claim extraction from the Witness text, with faithfulness assessment]
    CE --> D[Closed claim docket]
    D --> P[Prosecutor: objections per claim]
    D --> J[Judge: one verdict per claim]
    IR[(Independent retrieval: Prosecutor and Judge search the corpus themselves)] -.-> P
    IR -.-> J
    P --> J
    J --> G[Mechanical gates: claim ID membership, citation authorization, evidence adequacy]
    G --> REV[Grounded revision, one bounded correction pass]
    REV --> V{Revision validates?}
    V -- yes --> OUT[Final Ruling]
    V -- no --> FB[Conservative fallback ruling]
    FB --> OUT
    G --> S[Scoring: verdict distribution, Claim Support Score, overall verdict]
    S --> OUT
    OUT --> DB[(SQLite result payload)]
```

Each stage and its owner is described in [docs/architecture.md](docs/architecture.md).

## Independent retrieval and agent responsibilities

| Agent | Responsibility | Evidence it works from |
| --- | --- | --- |
| Witness | Drafts a cited answer to the question | Its own retrieval over the authorized documents |
| Claim extractor | Splits the Witness answer into atomic claims; a faithfulness assessor checks the list, with one bounded correction pass | The Witness text only. Retrieved document bodies are not given to the extractor |
| Prosecutor | Raises canonical objections per claim (unsupported, contradicted, missing evidence, overclaim, citation mismatch, other) | With independent retrieval, its own per-claim searches |
| Judge | Returns exactly one verdict per docket claim | With independent retrieval, its own searches, merged with what the other agents retrieved |

Independent retrieval is enabled by default in V2.0 (`TRIBUNAL_INDEPENDENT_RETRIEVAL=true`). It lets the Prosecutor and Judge find evidence the Witness never saw, including evidence that contradicts the draft. It adds embedding queries only and no extra model stage. Up to 8 claims receive per-claim retrieval, and at most 2 batched queries cover any overflow. Typical runs use about 8 logical LLM calls, with a documented maximum of 13.

`TRIBUNAL_INDEPENDENT_RETRIEVAL=false` is a supported configuration in which all agents reuse the Witness evidence. Every result records which mode produced it in `effective_configuration.independent_retrieval`.

## Evidence provenance, authorization and validation

- **Provenance.** All retrieved chunks are merged into an evidence catalog that records which agent retrieved each chunk, and every retrieval attempt is stored as a trace with its query, method, candidate and retained counts, latency and warnings.
- **Authorization.** Every retrieval is bounded by the request's `document_ids`: `None` means unrestricted, an empty list means nothing is authorized, and a nonempty list is an explicit scope. Chunks returned outside that scope are dropped and reported as a warning.
- **Claim identity.** Verdicts and objections must reference claim IDs that exist on the docket. Unknown IDs are rejected. They are never silently remapped.
- **Citation validation.** A citation must refer to authorized evidence that was actually retrieved. A Contradicted verdict survives only with at least one valid authorized citation.
- **Evidence adequacy gates.** A verdict is downgraded to Not Enough Evidence when retrieval failed or returned nothing, when the evidence adequacy of an overflow batch is not established, or when no valid citation remains.

## Grounded revision and bounded correction

After adjudication the Witness answer is rewritten into the Final Ruling using only evidence tied to claims already on the docket. The evidence given to the reviser has a character budget aligned with the ingestion chunk size, and truncated evidence cannot establish support. The revised answer is re-extracted with a dedicated answer-only prompt and checked against the docket, and it is allowed one correction pass. Claim extraction also has exactly one correction pass. There are no open-ended retry loops.

## Verdict aggregation and the Claim Support Score

Every claim receives one of five verdicts: Supported, Partially Supported, Unsupported, Contradicted, Not Enough Evidence.

- The **verdict distribution** (all five counts, including zeros) is stored with each new result.
- The **overall verdict** is derived from that distribution by a fixed rule table (`v2_distribution_aggregate_v1`, rules R0 to R8, exact integer arithmetic), and never from a number. For example, any Contradicted claim alongside supported claims yields Partially Supported, and an all-Supported docket is the only way to reach Supported.
- The **Claim Support Score** is the legacy mean of per-claim verdict weights (`legacy_v1_mean`). It is a heuristic over the claims that were adjudicated. It is not factual accuracy, answer completeness, question relevance, or a probability, and the UI says so beside the number.
- The **Insufficient Evidence Share** is the final count of Not Enough Evidence claims over all adjudicated claims.
- Every gated Contradicted verdict is surfaced as a **material contradiction** with an alert. No extra model call is spent judging "materiality".
- The **Final Ruling validation status** is derived from execution metadata only and is reported separately from the claim-support metrics.

## Conservative failure behavior

When the system cannot establish something, it says less, not more:

- Failed or empty retrieval for a claim becomes Not Enough Evidence for that claim.
- If claim extraction fails after its correction pass, the ruling states that no verified ruling can be issued.
- If Judge citations cannot be validated, or the revised answer cannot be validated after its correction pass, the Final Ruling is a conservative fallback and not the unverified draft.
- Each of these is reported as a distinct validation status, so a processing failure is never presented as a genuine "insufficient evidence" finding.
- Missing metadata on historical results is shown as "not recorded", never inferred.

## Deterministic guarantees and model judgments

| Deterministic (enforced by code and covered by tests) | Probabilistic (model judgment, uncalibrated) |
| --- | --- |
| Claim ID membership; no silent remapping | Whether a source actually supports a claim |
| Citation identifiers refer to authorized, retrieved evidence | Whether extracted claims faithfully represent the answer, including tense and temporal meaning |
| Retrieval is bounded to authorized documents | Whether the Prosecutor's objections are well founded |
| Verdict gates for failed, empty and inadequate evidence | Whether the revised answer preserves the meaning of the claims |
| Correction passes are capped (one for extraction, one for revision) | Which evidence the independent retrieval happens to surface |
| Overall verdict follows the rule table; score weights are fixed | |

This application does not guarantee factual accuracy, does not eliminate hallucinations, and does not establish that an answer is complete. It makes unsupported, contradicted and unverifiable claims visible and bounds what can be published. Verdict quality depends on the model, and semantic adjudication has not been calibrated against a ground-truth benchmark.

## Historical compatibility

Results saved by earlier versions keep their recorded meaning. New fields are additive and nullable, missing metadata is distinguishable from a computed zero, and nothing is recomputed or re-stamped on read. A result saved without an effective configuration, or with a configuration that predates the independent retrieval flag, is reported as shared retrieval. A recorded setting is never replaced by the current default. Results from the feature branch that carry a premature aggregation policy stamp are preserved, and the recorded distribution (not the version string) identifies the results that used the current policy.

Rollback was rehearsed: a V1 baseline build read and served five deterministic V2 results from an isolated database. It does not display the V2 claim-support fields. Details and differences are in [docs/release-hardening.md](docs/release-hardening.md).

## Security and privacy boundaries

- Documents, vectors, results and uploads live on the API host. API keys are only on the API service and never in the frontend.
- With the default OpenAI configuration, document chunks, questions, claim text and tribunal prompts are sent to OpenAI. Use the Ollama or local-embedding providers to keep content on your own infrastructure.
- V2.0 has no authentication or per-user isolation. Use it as a single-tenant demonstration, and do not load confidential or regulated data into a shared instance.
- Uploads are type validated (PDF, MD, TXT, DOCX, HTML) and size limited. Secrets are never logged.
- Raw development diagnostics are off by default, fail closed, and are limited to a local development machine with an owner-only directory and exclusive, owner-only files.

See [docs/privacy-and-security.md](docs/privacy-and-security.md).

## Known limitations

- **Closed claim docket.** Claims are extracted once from the Witness answer. If the Witness omits a material fact, even one the independent retrieval can see, the fact cannot enter adjudication as a new claim. A high Claim Support Score therefore describes the claims that were made, not the answer that should have been given.
- **Claim extraction can still fail closed on faithful answers.** Extraction is checked by a deterministic lexical expansion filter and a model faithfulness assessor. A claim that rewords the Witness answer (for example a gerund phrase turned into a past-tense sentence) can be rejected, and if the single correction pass does not recover the missing claims the run ends with the documented conservative fallback and no claim adjudication. V2.0.1 makes the correction pass actionable but does not loosen the filter. See [release notes 2.0.1](docs/release-notes-v2.0.1.md).
- **Final Revision can still fail closed.** The revised answer is re-extracted and each revised claim must map to exactly one docket claim with claim-linked evidence. A reviser that keeps a compound or unsupported relationship, or an assessor that returns zero, several or unknown docket ids for an atomic assertion, still ends in the conservative fallback after the single correction pass. V2.0.2 gives the correction pass structured feedback and aligned prompts but does not relax any validator. See [release notes 2.0.2](docs/release-notes-v2.0.2.md).
- **Final Revision extraction can still fail closed.** Revised claims must carry a contiguous originating span and pass the lexical expansion filter. V2.0.3 spends the single shared correction budget on an extractor-directed correction when those filters fail; it does not relax the filters. See [release notes 2.0.3](docs/release-notes-v2.0.3.md).
- **Answer completeness and question relevance are not assessed.**
- **Temporal faithfulness is model assessed.** Prompts instruct the system to preserve historical versus present-tense meaning, but there is no deterministic tense checker. A fact that was true once can be presented as current.
- **Semantic adjudication is probabilistic and uncalibrated.**
- Complex PDF layouts may lose structure, reranking is not included, and the evaluation metrics are heuristic.
- Historical results do not contain a verdict distribution, contradiction metadata or a Final Ruling validation status.
- The production API image installs runtime dependencies from `uv.lock` with hash verification. The default image was verified locally for linux/amd64 under emulation, but not on native amd64 hardware or the live Render build, and it is not claimed to be byte-for-byte reproducible. The tokenizer encoding is cached in the image at build time, so the container starts offline, but model calls and embeddings still need their external providers. The optional local-embeddings image is 3.08 GB with CUDA-enabled PyTorch, and local model download and inference have not been verified. See [docs/deployment.md](docs/deployment.md#production-dependency-reproducibility).
- The failure-only Playwright report upload in CI has not been exercised.

## Technology stack and deployment

| Layer | Technology |
| --- | --- |
| Frontend | Next.js 15, TypeScript, Tailwind CSS |
| Backend | Python 3.12, FastAPI, Pydantic, aiosqlite |
| Storage | SQLite (results, documents), ChromaDB (vectors) |
| Retrieval | Hybrid reciprocal rank fusion of vector search and BM25 |
| Models | OpenAI by default (`gpt-4o-mini`, `text-embedding-3-small`); optional Ollama or local sentence-transformers |
| Tooling | uv and Ruff (backend), yarn, Vitest and Playwright (frontend) |

```text
Browser ──► Vercel (Next.js) ──HTTPS──► Render (FastAPI in Docker, /app/data disk)
                                              └──HTTPS──► OpenAI (LLM and embeddings)
```

The UI is deployed on Vercel and the API on Render (`render.yaml`, `.env.render.example`). `NEXT_PUBLIC_BACKEND_URL` points the UI at the API. Full steps, the release sequence, smoke tests and rollback levers are in [docs/deployment.md](docs/deployment.md).

## Local installation and configuration

Prerequisites: Node.js 20+, Python 3.12+, [uv](https://docs.astral.sh/uv/), [yarn](https://yarnpkg.com/), and an [OpenAI API key](https://platform.openai.com/api-keys).

```bash
cp .env.example .env
# Edit .env and set OPENAI_API_KEY
```

```bash
# Backend
cd apps/api
uv sync --extra dev
uv run uvicorn hallucination_tribunal.main:app --reload --port 8000

# Frontend (second terminal)
cd apps/web
yarn install
yarn dev
```

Open http://localhost:3000. Common settings:

```bash
LLM_PROVIDER=openai
EMBEDDING_PROVIDER=openai
OPENAI_API_KEY=your-key-here
TRIBUNAL_INDEPENDENT_RETRIEVAL=true   # false selects shared Witness retrieval
```

If you indexed documents with a different embedding provider, re-embed after switching:

```bash
curl -X POST http://localhost:8000/documents/rebuild-index
```

To keep text and inference on your machine, set `LLM_PROVIDER=ollama` and `EMBEDDING_PROVIDER=ollama` (or `local`), install [Ollama](https://ollama.com/), and see [docs/deployment.md](docs/deployment.md). Docker: `docker compose up --build` (add `--profile ollama` for the Ollama profile). The full variable reference is [docs/configuration.md](docs/configuration.md).

**Try the demo.** The Corpus page imports a curated library of 17 AI governance documents, and `data/seed/` contains internal-policy style documents plus a fictional *Dragon Sanctuary Care Guide* that is included to surface unsupported claims. On the Tribunal page, ask a policy question such as *What are our rules for external LLM APIs?* and review the Witness answer, Prosecutor objections, Claim Docket and Final Ruling.

## Testing, CI and engineering quality

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on pushes to `main`, `master` and `feature/**` and on pull requests, with `contents: read` permissions only.

- **Backend:** locked install (`uv sync --extra dev --locked`), Ruff (version pinned in the lock), pytest with an 80% coverage gate.
- **Frontend:** lint, type check, unit coverage (90% lines and statements, 75% functions and branches), production build, and the Playwright end-to-end suite against the production build.
- Tests cover the exhaustive aggregation rule table (every count vector up to a total of 8 against independently specified labels), the mechanical gates on both retrieval paths, citation and claim-ID validation, historical payload compatibility, version consistency, and the independent retrieval configuration in both modes.
- No paid model call is made by the automated suites.

```bash
# Backend (from apps/api)
uv sync --extra dev --locked && uv run ruff check . && uv run pytest --cov=hallucination_tribunal --cov-report=term-missing

# Frontend (from apps/web)
yarn lint && yarn typecheck && yarn test:coverage && yarn build

# End to end
yarn playwright install chromium && CI=true yarn test:e2e
```

## Release documentation

- [V2.0.1 release notes](docs/release-notes-v2.0.1.md) (claim extraction correction patch)
- [V2.0.2 release notes](docs/release-notes-v2.0.2.md) (Final Revision correction feedback patch)
- [V2.0.3 release notes](docs/release-notes-v2.0.3.md) (Final Revision extraction correction patch)
- [V2.0.0 release notes](docs/release-notes-v2.0.0.md)
- [Architecture](docs/architecture.md), [configuration](docs/configuration.md), [deployment and release sequence](docs/deployment.md), [privacy and security](docs/privacy-and-security.md)
- [Release hardening record (RH1 to RH3)](docs/release-hardening.md), [Phase E closure](docs/phase-e-closure.md), [Phase F closure](docs/phase-f-closure.md)
- [V2 implementation plan](docs/V2_IMPLEMENTATION_PLAN.md)

## License

MIT. The original project specification is [the_hallucination_tribunal_requirements.md](the_hallucination_tribunal_requirements.md).
