# Phase E.4 Verification Notes

Live-integration hardening for LT-01 through LT-09. This document records verification layers and logical LLM budgets. It does not authorize paid live-model runs.

## Logical LLM call budget (post E.4)

| Stage | Typical success | Bounded correction |
|---|---|---|
| Witness claim extract + faithfulness | 2 | up to 4 |
| Prosecutor | 1 | provider JSON retry only |
| Judge | 1 | provider JSON retry only |
| Revision (Phase E unchanged) | 3 | up to 6 |

Stage latency and logical call counts are recorded via `tribunal_stage_diagnostic` when local diagnostics are authorized.

## Diagnostics activation

Enabled only when all of the following hold:

- `TRIBUNAL_DEV_DIAGNOSTICS=true`
- `APP_ENV` is not `production`, `prod`, or `staging`
- process is not running on Vercel/serverless

Flag alone must not activate diagnostics in production.

## Evidence adequacy (E.4.1)

Unsupported requires model-reported `evidence_adequacy=adequate_examined` plus authorized examined citations and `on_topic` relevance. Retrieval ADEQUATE status, citation membership, similarity, and on_topic alone are not sufficiency proofs. Adequacy judgments remain probabilistic and uncalibrated.

## Prosecutor failure paths

- Explicit `objections: []` → successful zero objections (`PROSECUTOR_ZERO_OBJECTIONS`).
- Missing/null/non-list / wholly rejected entries → malformed/rejected warnings; never presented as successful no-objection.
- Independent-retrieval provider parse failures return warnings + empty list.
- Shared-retrieval (IR off) provider parse failures still raise and the API returns HTTP 503 (intentional established contract).

## Mandatory gates before commit

- Full backend pytest green
- Independent code review (E.4.1 corrections)
- Developer-operated live application acceptance testing (blocked until re-review)
- No Phase F work in the E.4 change set
