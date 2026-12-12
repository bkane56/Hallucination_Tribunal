"""Load Phase E.4 live-evaluation fixture catalog."""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

from hallucination_tribunal.core.config import get_settings

CATEGORY_DETERMINISTIC = "deterministic"
CATEGORY_PROMPT_CONTRACT = "prompt_contract"
CATEGORY_LIVE_BEHAVIORAL = "live_behavioral"
CATEGORY_DEVELOPER_ACCEPTANCE = "developer_acceptance"

ALL_CATEGORIES = (
    CATEGORY_DETERMINISTIC,
    CATEGORY_PROMPT_CONTRACT,
    CATEGORY_LIVE_BEHAVIORAL,
    CATEGORY_DEVELOPER_ACCEPTANCE,
)


@dataclass(frozen=True)
class LiveEvalCase:
    case_id: str
    category: str
    title: str
    question: str | None
    witness_answer: str | None
    evidence_chunks: list[dict[str, Any]]
    independent_retrieval: bool
    expected: dict[str, Any]
    notes: str = ""


def _read_fixture_json(path: Path | None = None) -> dict[str, Any]:
    if path is not None:
        return json.loads(path.read_text(encoding="utf-8"))
    settings = get_settings()
    disk = settings.resolve_path(settings.evals_directory) / "phase_e4_live" / "cases.json"
    if disk.exists():
        return json.loads(disk.read_text(encoding="utf-8"))
    bundled = files("hallucination_tribunal.live_eval").joinpath("fixtures/cases.json")
    return json.loads(bundled.read_text(encoding="utf-8"))


def load_cases(
    path: Path | None = None,
    *,
    categories: set[str] | None = None,
) -> list[LiveEvalCase]:
    raw = _read_fixture_json(path)
    cases: list[LiveEvalCase] = []
    for item in raw.get("cases") or []:
        category = str(item.get("category") or "")
        if categories is not None and category not in categories:
            continue
        cases.append(
            LiveEvalCase(
                case_id=str(item["case_id"]),
                category=category,
                title=str(item.get("title") or item["case_id"]),
                question=item.get("question"),
                witness_answer=item.get("witness_answer"),
                evidence_chunks=list(item.get("evidence_chunks") or []),
                independent_retrieval=bool(item.get("independent_retrieval", False)),
                expected=dict(item.get("expected") or {}),
                notes=str(item.get("notes") or ""),
            )
        )
    return cases
