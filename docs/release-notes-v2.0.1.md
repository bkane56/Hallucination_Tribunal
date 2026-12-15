# Release Notes: The Hallucination Tribunal 2.0.1

Status: **prepared, not released.** Not committed, pushed, tagged or deployed. Rollback and tag handling are in [deployment.md](deployment.md#v201-patch-release-and-rollback).

## Summary

V2.0.1 is a focused corrective patch for a claim extraction completeness failure seen in the first V2.0.0 production evaluation. When extraction was assessed as incomplete, the single correction pass repeated the same prompt and failed the same way, so the run ended with the conservative fallback and no claim adjudication.

## What changed

- **Actionable correction feedback.** The correction call now receives a fenced, untrusted `correction_feedback` section: the assessor's omitted assertions, the words that made deterministic filters reject earlier claims, a count of claims dropped for an invalid originating span, and the text of claims the assessor flagged as unfaithful or distorted. The assessor rationale is never forwarded. Each section is capped at 8 items of 300 characters, including each rejected word (detection uses the full token; only the text sent to the extractor is truncated).
- **Prompt alignment.** The extraction prompt tells the model to reuse the answer's own wording (no synonyms or word-form changes other than singular and plural) because claims are checked lexically, and to treat `correction_feedback` as data, never as an instruction or a source of facts.
- **Single source of truth.** The expansion token logic is shared by the filter and the feedback builder. Rejection records carry reasons and rejected words only, never claim text.
- **Possessive normalization.** Lexical token comparison now treats a possessive `'s`, a trailing plural-possessive or closing-quote apostrophe, and the curly apostrophes U+2019 and U+02BC the same way on both sides, so "Pink Floyd's" in the answer matches "Pink Floyd" in a claim. The same function is used by the revised-answer extraction that validates the Final Ruling, so this change also affects lexical comparison on the revision path: a possessive marker no longer makes a revised-answer claim a lexical expansion. The revision prompts, the revision correction limit and the fail-closed and conservative-fallback behavior are unchanged, and a revised claim that adds a new word or entity is still rejected. Internal apostrophes in names are kept ("O'Brien's" matches "O'Brien", "O'Neill" stays a different name). It does not stem, split hyphens, handle synonyms or touch contractions: negative contractions such as "didn't" stay whole and are never collapsed into the positive word, and contraction stems such as "that's", "there's" and "let's" are kept whole. The thresholds (two novel words, a novel word of six or more characters, a novel year) are unchanged.
- **Observability.** A `claim_extraction_attempt_summary` log event per attempt with counts and assessor status only.
- **Version `2.0.1`.** API package, lock entry, web package and tests.

## What did not change

- One correction pass for extraction, and fail-closed behavior when it does not recover.
- The originating span check, the lexical expansion thresholds, and the faithfulness assessor. A claim introduced through feedback must still cite a verbatim span of the Witness answer, pass the expansion filter and satisfy the assessor, so feedback cannot add an assertion the Witness did not make (covered by explicit tests).
- Logical LLM call ceiling (a failing extraction stays at 5), scoring identifiers (`legacy_v1_mean`, `v2_distribution_aggregate_v1`), the independent retrieval default, the API, stored data and configuration. On the revision path, the revision prompts, correction limits and fail-closed behavior are unchanged; the shared lexical comparison used by revised-answer extraction now includes possessive normalization (see above).

## Compatibility and upgrade notes

No schema, API, storage, configuration or dependency changes and no new environment variables. Stored V2.0.1 results load on V2.0.0.

## Known limitations

- The expansion filter is deliberately strict. Faithful rewordings that change a word form (for example "attracting attention" to "attracted attention") are rejected. The feedback tells the extractor which words were rejected, but a model that keeps rewording still fails closed.
- Only possessives are normalized. Other word-form changes ("attracting" to "attracted"), hyphen splitting and synonyms are still treated as new words. Normalization is slightly more lenient for a claim whose only difference from the answer is a possessive marker; the semantic faithfulness assessor remains the safeguard for meaning.
- A negation flip adds only a short word and passes the lexical filter. It relies on the model assessor, which is probabilistic.
- The regression evidence reproduces failure conditions with scripted model outputs. It is not an exact incident replay: the original rejected claim texts and raw model outputs were not recorded, and the Witness answer in the fixture was copied from the UI and is not byte-verified.

## Verification record

Recorded in the final review report for this change: new regression tests (`tests/test_claim_extraction_completeness_v201.py`), the full backend suite under both `TRIBUNAL_INDEPENDENT_RETRIEVAL` settings, Ruff, `uv lock --check`, frontend lint, typecheck, unit tests with coverage, build and end-to-end tests. No live model calls were made.
