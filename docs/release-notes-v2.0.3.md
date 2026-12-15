# Release Notes: The Hallucination Tribunal 2.0.3

Status: **approved for merge, not released.** Tagged release and deployment are still pending. Rollback baseline and tag handling are in [deployment.md](deployment.md#v203-patch-release-and-rollback).

## Summary

V2.0.3 is a focused corrective patch for a Final Revision extraction failure seen in a V2.0.2 production evaluation (result `a1198e48-35a3-495d-a6ed-cb8bc328d56f`). Witness adjudication succeeded (4 claims, score 80%), but revised-claim extraction failed on both attempts: three originating-span rejections, then two lexical-expansion rejections after a reviser rewrite. Semantic assessment never ran. Four revision-stage logical calls and the conservative fallback were applied correctly under V2.0.2.

## What changed

- **Shared Final Revision correction budget.** Exactly one correction is allowed per revision execution. If deterministic filters reject the revised-claim extraction, the budget is spent on one extractor-directed correction against the same draft. If that still fails, the run fails closed without a reviser rewrite. If extraction succeeds and later semantic, association or citation validation fails, the budget is spent on the existing reviser correction. Both correction types never run in the same execution. After an extractor correction that yields a kept batch, a later validation failure also fails closed (no second correction).
- **Revision extraction prompt alignment.** `revision_claim_extraction` now requires lexical fidelity and contiguous originating spans, allows a compound sentence to be reused as the span for each atomic claim, and treats `correction_feedback` as untrusted data. Examples no longer teach reconstructed spans or lexically novel claim text.
- **Witness temporal example (narrow).** The Witness extraction prompt no longer presents "Alice was a member of the group." as a faithful extraction of "The group included Alice and Bob.", because that wording fails the lexical expansion filter. The replacement example keeps the Witness answer's own words.
- **Counts-only revision extraction telemetry.** `revision_extraction_attempt_summary` records raw, accepted, origin-invalid and lexical-expansion counts, batch rejection and correction outcome for `initial` and `extractor_correction` attempts. No claim text, rationale, evidence or identifiers.
- **Version `2.0.3`.** API package, lock entry, web package and tests.

## What did not change

- Originating-span validation, lexical-expansion thresholds, semantic assessment, citation integrity, primary docket association, evidence authorization and fail-closed fallback.
- No automatic span-to-claim substitution.
- Public API and stored-result contracts. Reviser `correction_attempts` / `generation_passes` semantics are unchanged; extractor corrections are tracked separately.
- Documented per-question logical LLM ceiling remains 13.

## Compatibility and upgrade notes

No schema, API, storage, configuration or dependency changes and no new environment variables. Stored V2.0.3 results load on V2.0.2 and earlier.

## Known limitations

- An extractor that ignores correction feedback still fails closed after one attempt.
- The production revision drafts and raw extraction payloads were not recorded. Regression tests use synthetic drafts labeled as such and are not an exact replay.
- Production revision drafts and raw extraction payloads remain unavailable. The regression fixture now includes the Witness answer, docket, verdicts and authorized evidence from the supplied `/ask` JSON; scripted revision-stage outputs stay labeled synthetic.

## Verification record

Recorded in the final review report: new regression tests, behavioral red/green against `a6ef1f7`, full backend suite under all three `TRIBUNAL_INDEPENDENT_RETRIEVAL` settings, Ruff, `uv lock --check`, version consistency and affected frontend checks. No live model calls were made.
