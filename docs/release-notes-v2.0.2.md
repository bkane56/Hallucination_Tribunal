# Release Notes: The Hallucination Tribunal 2.0.2

Status: **prepared, not released.** Not committed, pushed, tagged or deployed. Rollback and tag handling are in [deployment.md](deployment.md#v202-patch-release-and-rollback).

## Summary

V2.0.2 is a focused corrective patch for a Final Revision failure seen in a V2.0.1 production evaluation (result `a89eab62-b628-4363-9441-53f40227f190`). After the bounded correction the revision still failed validation and the run ended with the conservative fallback. The observed messages were "supported_by_evidence requires exactly one valid primary docket_claim_id" for one revised claim, "contradicted_by_evidence" for another (an unsupported connection between Barrett's sonic effects and early bookings), and `REVISION_VALIDATION_FALLBACK`.

## What changed

- **Typed correction feedback.** Every validation site now emits a typed record (a closed set of failure kinds plus the bounded text of the revised assertion concerned) alongside the existing problem strings. The correction call is built from these records, not from parsed error messages. Previously it received only the raw problem strings, which cited internal identifiers the reviser never sees, carried no assertion text, and gave the same message for "no primary docket claim" and "more than one".
- **Separate code-authored guidance and untrusted data.** One plain-language instruction per failure kind present (for example "split into separate atomic sentences that each restate one docket claim") is written by the system and sits outside the fence. The revised assertions concerned are listed inside a fenced, untrusted `revision_validation_feedback` block, with embedded framing tokens escaped. At most 8 items are listed, each complete item at most 300 characters, and a note tells the reviser when the list was bounded.
- **No assessor rationale.** The rationale is not stored in a feedback record and is never sent to the reviser. The structured outcome and the revised claim text are enough to give actionable feedback.
- **Prompt alignment.** The reviser and correction prompts require atomic, independently adjudicable sentences that each restate one docket claim, and allow a relationship (causal, temporal, explanatory, comparative) only when it can be anchored to one docket claim and that claim's authorized, claim-linked evidence. They forbid creating a relationship by combining separate docket claims and restate Partially Supported claims only at their supported scope. The extraction prompt now requires combined statements to be decomposed and extracts a stated relationship as its own assertion, which removes the earlier tension between "decompose when necessary" and the assessor's exactly-one-primary rule. The assessor prompt explains that `candidate_docket_claim_ids` are an advisory hint, not a list to return, and that a combined or relational claim must not be marked supported.
- **Observability.** A `revision_validation_attempt_summary` log event per revision attempt with the attempt label, the factual claim count, the feedback count and a count per failure kind. It carries no claim text, rationale, evidence or identifiers.
- **Version `2.0.2`.** API package, lock entry, web package and tests.

## What did not change

- Validators. Evidence authorization, claim-linked evidence, truncation rules, identifier integrity, the requirement for exactly one valid primary docket claim and acceptance of `supported_by_evidence` only are unchanged. The reviser cannot declare a docket association and the code never selects a candidate. Feedback can tell the reviser what to fix; every redraft is still extracted and assessed again and must pass the same checks. A defective assessor is not compensated for: an atomic assertion that receives several docket ids still fails closed after the correction (covered by tests).
- One correction pass, the conservative fallback, existing warning codes, public response schemas, stored data and configuration.
- Logical LLM calls. No stage was added. The documented per-question maximum stays at 13 and a failing or corrected revision stays at 6 revision-stage calls.

## Compatibility and upgrade notes

No schema, API, storage, configuration or dependency changes and no new environment variables. Stored V2.0.2 results load on V2.0.1 and V2.0.0.

## Known limitations

- The change improves the odds that a single correction pass recovers a compound assertion. It does not make revision always succeed: a reviser that keeps an unsupported relationship, or an assessor that supplies zero, several or unknown docket ids for an atomic assertion, still ends in the conservative fallback by design.
- Which of the two failure modes (reviser-generated compound assertion or assessor-generated association error) produced each observed production message cannot be determined. The raw drafts, revised claims and assessor payloads were not recorded, and production diagnostics are disabled. The new counts-only summary lets the next incident be classified from logs.
- The regression evidence reproduces failure conditions with scripted model outputs. It is not an exact incident replay. The docket claim texts, drafts and assessor payloads of the incident are unavailable, and the observed facts in the fixture were reported from the UI and logs and are not byte-verified.

## Verification record

Recorded in the final review report for this change: new regression tests (`tests/test_revision_correction_feedback_v202.py`), the behavioral red/green test (`tests/test_revision_correction_prompt_behavior_v202.py`, run unchanged on the V2.0.1 baseline `bb61e21` where it fails by assertion, and on V2.0.2 where it passes), the full backend suite under all three `TRIBUNAL_INDEPENDENT_RETRIEVAL` settings, Ruff, `uv lock --check`, frontend lint, typecheck, unit tests with coverage, build and end-to-end tests. No live model calls were made.
