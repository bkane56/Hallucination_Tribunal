# Evaluation Plan

## Test Cases

10 cases in `data/evals/test_cases.json` covering:

- Grounded policy questions (eval-01 through eval-09)
- Out-of-corpus refusal behavior (eval-10: dragon feeding)

## Metrics

- Retrieval hit rate
- Citation accuracy
- Unsupported / contradicted claim counts
- Pass rate against expected behavior

## Layered verification (Phase E.4)

1. **Deterministic unit/regression tests** (default CI): claim extraction filters, objection-type validation, Judge cite/claim gates on IR-off and IR-on, exact evidence budgets, `document_ids` `None`/`[]`/nonempty semantics, revision warning hygiene, diagnostics activation guards. Run with `cd apps/api && uv run pytest`.
2. **Prompt-contract tests**: fixture-driven assertions that Witness extraction prompts omit retrieved evidence, revision extraction uses `revision_claim_extraction`, and revision prompts fence the original question when provided. Also runnable via the layered harness.
3. **Opt-in live-model harness** (executable): `uv run python -m hallucination_tribunal.live_eval.cli`. Synthetic fixtures live under `data/evals/phase_e4_live/` and the bundled package fixtures. Paid `live_behavioral` cases require `TRIBUNAL_LIVE_EVAL=1` and `--authorize-paid-llm`. Results write JSON with stage latency and logical LLM call counts. Default pytest excludes `@pytest.mark.live_llm`.
4. **Developer-operated live application acceptance**: mandatory before commit authorization for Phase E.4; harness records the checklist under category `developer_acceptance`.

## Phase E acceptance record

Phase E implementation is complete. Independent review approved the Phase E work. The backend regression suite passed 482 tests. Three mechanically successful live acceptance executions recorded 24 logical LLM calls, zero corrections, zero application-level retries, and zero conservative fallbacks.

Remaining limitations include temporal faithfulness, answer completeness, and semantic adjudication, including the closed-docket limitation that keeps omitted facts out of adjudication. Proposed future work includes supplemental docket expansion and separate completeness and relevance assessments. Phase F scoring transparency is described below.

## Claim Support Score and overall verdict (Phase F)

The numeric `reliability_score` is displayed as the **Claim Support Score**. It is a legacy heuristic (`legacy_v1_mean`) over adjudicated claims and does not measure factual accuracy, answer completeness, or question relevance. The overall verdict is derived from the verdict distribution (`v2_distribution_aggregate_v1`), not from that score. Evaluation case pass logic uses per-claim Unsupported and Contradicted counts and is not affected by the overall verdict policy.

Evaluation `aggregate_metrics.verdict_distribution` (pass and fail counts) is unrelated to the per-result `verdict_distribution` of claim verdict counts.

## Running

```bash
curl -X POST http://localhost:8000/evaluations/run
```

Or use the Evaluation Dashboard UI.

## Baseline Targets

- Retrieval hit rate ≥ 80%
- Zero contradicted claims on grounded questions
- Correct refusal on out-of-corpus questions
