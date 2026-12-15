# Phase E.4 layered / live evaluation fixtures

Synthetic fixtures only. Do not place Wikipedia PDFs or developer uploads here without approval.

## Run (no paid LLM)

```bash
cd apps/api
uv run python -m hallucination_tribunal.live_eval.cli \
  --categories deterministic,prompt_contract,developer_acceptance
```

## Run (authorized paid live behavioral)

Requires both:

1. `TRIBUNAL_LIVE_EVAL=1`
2. `--authorize-paid-llm`

```bash
cd apps/api
TRIBUNAL_LIVE_EVAL=1 uv run python -m hallucination_tribunal.live_eval.cli \
  --categories live_behavioral \
  --authorize-paid-llm \
  --independent-retrieval false
```

Ordinary `uv run pytest` excludes `@pytest.mark.live_llm` via `addopts`.
