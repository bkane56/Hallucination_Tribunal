# Privacy and Security

## Defaults

- Documents stored on the API host (`data/uploads` locally, `/app/data/uploads` on Render)
- Vectors stored in ChromaDB on the same host
- LLM and embeddings via **OpenAI** when `LLM_PROVIDER=openai` and `EMBEDDING_PROVIDER=openai`
- No API keys in frontend

## Production (Render + Vercel)

- Document chunks are sent to OpenAI when `EMBEDDING_PROVIDER=openai`
- Tribunal prompts are sent to OpenAI when `LLM_PROVIDER=openai`
- The Vercel UI never talks to OpenAI directly — only to the Render API over HTTPS
- Set `OPENAI_API_KEY` only on the Render API service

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
