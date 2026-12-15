# Privacy and Security

## Defaults

- Documents stored on the API host (`data/uploads` locally, `/app/data/uploads` on Render)
- Vectors stored in ChromaDB on the same host
- LLM and embeddings via **OpenAI** when `LLM_PROVIDER=openai` and `EMBEDDING_PROVIDER=openai`
- No API keys in frontend

## Production (Render + Vercel)

- Document chunks are sent to OpenAI when `EMBEDDING_PROVIDER=openai`
- Tribunal prompts are sent to OpenAI when `LLM_PROVIDER=openai`
- The Vercel UI never talks to OpenAI directly, only to the Render API over HTTPS
- Set `OPENAI_API_KEY` only on the Render API service

## Independent retrieval (V2.0 default)

With `TRIBUNAL_INDEPENDENT_RETRIEVAL=true` the Prosecutor and Judge run extra retrieval queries built from extracted claim text. These are embedding queries only and add no LLM stage. With `EMBEDDING_PROVIDER=openai`, claim text and the question are sent to OpenAI as embedding input, in addition to the question already sent by the Witness retrieval. Retrieved chunks are still limited to the request's authorized `document_ids`, and chunks outside that scope are dropped. `TRIBUNAL_INDEPENDENT_RETRIEVAL=false` restores shared Witness retrieval (one retrieval call).

## What the application does not guarantee

- It does not guarantee factual accuracy, remove hallucinations or establish that an answer is complete. Tribunal verdicts are model judgments constrained by deterministic validation, and the Claim Support Score is a heuristic.
- The API has no authentication or per-user data isolation in V2.0. Treat a deployment as a single-tenant demonstration and do not load confidential or regulated data into a shared instance.
- Stored results, uploaded files and vectors are retained on the API host until the operator removes them.

## Claim extraction correction feedback (V2.0.1)

The single claim extraction correction call receives feedback derived from the assessor (omitted assertions, flagged claim texts) and from the deterministic filters (the rejected words only). It is wrapped in the same untrusted-data fence as other model-derived content, is bounded (at most 8 items of 300 characters per section), and never includes the assessor rationale. Corrected claims are validated again by the span check, the expansion filter and the assessor, so the feedback cannot add an assertion the Witness did not make. The new `claim_extraction_attempt_summary` log event carries counts and the assessor status only, with no claim text, rejected words or rationale.

## Final Revision extraction correction feedback (V2.0.3)

When revised-claim originating-span or lexical-expansion filters fail, the single shared Final Revision correction budget may be spent on one extractor-directed correction against the same draft. Feedback reuses the Witness correction bounds (at most 8 items of 300 characters, fenced, framing tokens escaped) with wording that refers to the revised answer. Assessor rationale is never forwarded. The new `revision_extraction_attempt_summary` log event carries counts only.

## Final Revision correction feedback (V2.0.2)

The single Final Revision correction call receives typed validation feedback: a system-authored instruction per failure kind (outside the fence) and the bounded text of the revised assertions concerned, wrapped in the same untrusted-data fence as other model-derived content (at most 8 items of 300 characters per complete item, framing tokens escaped). The assessor rationale, identifiers and raw error messages are never forwarded. The feedback cannot change what is accepted: every redraft is re-extracted and re-assessed and must still map to exactly one valid docket claim with authorized, claim-linked evidence. The new `revision_validation_attempt_summary` log event carries counts only, with no claim text, rationale, evidence or identifiers.

## Self-hosted providers

Use `ollama` or `local` providers to keep document text and inference on your infrastructure:

- **ollama**: document chunks and tribunal prompts go to your Ollama host
- **local**: embeddings run via sentence-transformers on the API host (requires optional `local-embeddings` install)

See [docs/deployment.md](deployment.md) for Ollama setup.

## Upload Security

- File type validation (PDF, MD, TXT, DOCX, HTML only)
- Size limit via `MAX_UPLOAD_SIZE_MB`
- Secrets never logged

## Local Diagnostics

Opt-in raw diagnostics (`TRIBUNAL_DEV_DIAGNOSTICS`) write draft, claim, and revision text to local files. They are for a developer machine only.

- Fail closed: they require the flag, an explicit `APP_ENV` of `development` or `local`, and no deployment platform variable in the process environment. The platform check is defense in depth, not proof that the host is local.
- The configured directory path is resolved first, so a symbolic link in the configured path is followed at that step. The resolved directory must itself satisfy the owner-only requirements (a directory owned by the current user with no group or other permissions, `0700`), and it is validated again through the opened directory descriptor. A symbolic link to an insecure directory is therefore refused.
- Artifact creation does not follow symbolic links: files are created exclusively (`O_EXCL`, `O_NOFOLLOW`) with owner-only permissions (`0600`) relative to that descriptor, and names are validated. A symbolic link already present at an artifact name is never written through.
- Limitation: ancestor directories above the resolved directory are not protected. A swap of an ancestor path component before the directory descriptor is opened is not prevented, nor are privileged attackers or network filesystems with unusual semantics.
- An existing diagnostics directory with group or other access is refused. Run `chmod 700` on it. Permissions are never changed automatically, and existing artifacts are never deleted or modified; remove or tighten older artifacts manually.
- On platforms without the required POSIX file primitives (for example Windows) raw file diagnostics are disabled.
- Logs record the artifact file name only, never raw content or absolute paths.

Details and limitations: [release-hardening.md](release-hardening.md) (RH2).

## UI

Privacy banner displayed on every page.
