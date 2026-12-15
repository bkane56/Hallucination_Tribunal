"""CLI for Phase E.4 layered / opt-in live evaluation.

Examples (deterministic + prompt only, no paid LLM):

  cd apps/api && uv run python -m hallucination_tribunal.live_eval.cli \\
    --categories deterministic,prompt_contract,developer_acceptance

Authorized paid live behavioral (requires explicit flags):

  TRIBUNAL_LIVE_EVAL=1 uv run python -m hallucination_tribunal.live_eval.cli \\
    --categories live_behavioral --authorize-paid-llm
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from hallucination_tribunal.live_eval.cases import ALL_CATEGORIES
from hallucination_tribunal.live_eval.runner import (
    AUTHORIZE_PAID_FLAG,
    LIVE_EVAL_ENV,
    LiveEvalRunner,
    write_summary,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Phase E.4 layered evaluation harness (opt-in live LLM)."
    )
    parser.add_argument(
        "--categories",
        default="deterministic,prompt_contract,developer_acceptance",
        help=(
            "Comma-separated categories: "
            + ",".join(ALL_CATEGORIES)
            + ". Default excludes live_behavioral."
        ),
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=None,
        help="Optional path to cases.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/evals/phase_e4_live/last_run.json"),
        help="Where to write the JSON summary",
    )
    parser.add_argument(
        "--independent-retrieval",
        choices=["default", "true", "false"],
        default="default",
        help="Override independent retrieval for this run",
    )
    parser.add_argument(
        "--authorize-paid-llm",
        dest="authorize_paid_llm",
        action="store_true",
        help=(
            "Explicitly authorize paid live-model calls for live_behavioral cases. "
            f"Also requires {LIVE_EVAL_ENV}=1. Flag name: {AUTHORIZE_PAID_FLAG}."
        ),
    )
    return parser


async def _amain(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    categories = {c.strip() for c in args.categories.split(",") if c.strip()}
    unknown = categories - set(ALL_CATEGORIES)
    if unknown:
        print(f"Unknown categories: {sorted(unknown)}", file=sys.stderr)
        return 2

    ir_override: bool | None
    if args.independent_retrieval == "default":
        ir_override = None
    else:
        ir_override = args.independent_retrieval == "true"

    runner = LiveEvalRunner(
        authorized_paid=bool(args.authorize_paid_llm),
        independent_retrieval=ir_override,
        fixture_path=args.fixture,
        categories=categories,
    )
    summary = await runner.run()
    out = write_summary(summary, args.output)
    print(json.dumps(summary.to_dict(), indent=2))
    print(f"Wrote summary to {out}", file=sys.stderr)
    if summary.failed and any(
        r.failure_category != "authorization_required" for r in summary.results if not r.passed
    ):
        return 1
    # Authorization skips are expected when live not authorized.
    return 0


def main(argv: list[str] | None = None) -> None:
    raise SystemExit(asyncio.run(_amain(argv)))


if __name__ == "__main__":
    main()
