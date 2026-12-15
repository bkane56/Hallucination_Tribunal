"""Typed validation feedback for the single Final Revision correction pass (V2.0.2).

Validators emit :class:`RevisionFeedbackRecord` values next to their existing
problem strings. The correction prompt is built from these records only, never by
parsing messages. Guidance is code-authored; the only model-derived text is the
bounded revised-assertion text, which callers must place inside an untrusted
data fence.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from hallucination_tribunal.constants.revision_feedback import (
    REVISION_FEEDBACK_GUIDANCE,
    RevisionFeedbackKind,
)
from hallucination_tribunal.constants.tribunal import (
    MAX_CORRECTION_FEEDBACK_ITEM_CHARS,
    MAX_CORRECTION_FEEDBACK_ITEMS,
)

_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class RevisionFeedbackRecord:
    """One structured validation outcome.

    ``claim_text`` is the revised assertion the outcome concerns (extracted from
    the reviser's own draft), or ``None`` for outcomes about the draft as a whole.
    """

    kind: RevisionFeedbackKind
    claim_text: str | None = None


@dataclass(frozen=True)
class RevisionFeedbackView:
    """Rendered feedback parts. ``items`` are untrusted and must be fenced."""

    guidance: tuple[str, ...]
    items: tuple[str, ...]
    omitted_count: int


def feedback_kind_counts(records: Iterable[RevisionFeedbackRecord]) -> dict[str, int]:
    """Counts per kind in declaration order (closed vocabulary, safe to log)."""
    counts = Counter(record.kind for record in records)
    return {kind.value: counts[kind] for kind in RevisionFeedbackKind if counts[kind]}


def _bounded_item(label: str, text: str) -> str:
    """Return one complete feedback line of at most the configured length."""
    prefix = f"- {label}: "
    room = MAX_CORRECTION_FEEDBACK_ITEM_CHARS - len(prefix)
    return prefix + text[: max(0, room)]


def build_revision_feedback_view(
    records: Iterable[RevisionFeedbackRecord],
) -> RevisionFeedbackView:
    """Deterministic, bounded view of the feedback records.

    - Guidance has one code-authored line per kind present, in enum order.
    - Each complete line, including its kind prefix, is at most
      ``MAX_CORRECTION_FEEDBACK_ITEM_CHARS``.
    - Lines are deduplicated on the rendered (truncated) representation in
      deterministic order, then capped at ``MAX_CORRECTION_FEEDBACK_ITEMS``;
      ``omitted_count`` counts distinct rendered lines beyond the cap. Records
      without text collapse to one counted line per kind.
    """
    ordered = list(records)
    kinds_present = {record.kind for record in ordered}
    guidance = tuple(
        REVISION_FEEDBACK_GUIDANCE[kind]
        for kind in RevisionFeedbackKind
        if kind in kinds_present
    )

    rendered: list[str] = []
    seen: set[str] = set()
    textless: Counter[RevisionFeedbackKind] = Counter()

    def _add(line: str) -> None:
        if line not in seen:
            seen.add(line)
            rendered.append(line)

    for kind in RevisionFeedbackKind:
        for record in ordered:
            if record.kind is not kind:
                continue
            text = _WHITESPACE_RE.sub(" ", record.claim_text or "").strip()
            if not text:
                textless[kind] += 1
                continue
            _add(_bounded_item(kind.value, text))
        if textless[kind]:
            _add(_bounded_item(kind.value, f"{textless[kind]} occurrence(s)"))

    omitted = max(0, len(rendered) - MAX_CORRECTION_FEEDBACK_ITEMS)
    return RevisionFeedbackView(
        guidance=guidance,
        items=tuple(rendered[:MAX_CORRECTION_FEEDBACK_ITEMS]),
        omitted_count=omitted,
    )
