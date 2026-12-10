"""Prompt template loading."""

from pathlib import Path

import yaml


def load_prompt(name: str) -> dict:
    prompts_dir = Path(__file__).resolve().parent.parent / "prompts"
    path = prompts_dir / f"{name}.yaml"
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def format_context(sources: list) -> str:
    if not sources:
        return "No retrieved evidence available."
    parts = []
    for i, src in enumerate(sources, 1):
        page = f", page {src.page_number}" if src.page_number else ""
        section = f", section: {src.section_title}" if getattr(src, "section_title", None) else ""
        parts.append(
            f"[Evidence {i}] Document: {src.filename}{page}{section}\n"
            f"Chunk ID: {src.chunk_id}\n"
            f"Content: {src.text}\n"
        )
    return "\n".join(parts)


def format_prosecutor_context(
    *,
    witness_sources: list,
    prosecutor_sources: list,
) -> str:
    """Label Witness vs Prosecutor evidence so the LLM does not conflate origins."""
    return (
        "Witness-retrieved evidence (contextual; not independently verified by Prosecutor):\n"
        f"{format_context(witness_sources)}\n\n"
        "Prosecutor-retrieved evidence (independently retrieved for claim investigation):\n"
        f"{format_context(prosecutor_sources)}"
    )


def format_judge_context(
    *,
    witness_sources: list,
    prosecutor_sources: list,
    judge_sources: list,
) -> str:
    """Label multi-agent evidence for Judge adjudication."""
    return (
        "Witness-retrieved evidence (contextual):\n"
        f"{format_context(witness_sources)}\n\n"
        "Prosecutor-retrieved evidence (allegations may cite these; not proof):\n"
        f"{format_context(prosecutor_sources)}\n\n"
        "Judge-retrieved evidence (independent adjudication search):\n"
        f"{format_context(judge_sources)}"
    )
