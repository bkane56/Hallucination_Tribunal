"""Evidence catalog and provenance helpers for tribunal runs."""

from __future__ import annotations

from hallucination_tribunal.models.domain import (
    EvidenceCatalog,
    EvidenceItem,
    EvidenceOrigin,
    RetrievedSource,
    ScoreType,
    TypedScore,
)


class EvidenceCatalogConflictError(ValueError):
    """Raised when merging evidence items that share a chunk_id but conflict."""


def source_to_evidence_item(
    source: RetrievedSource,
    *,
    origin: EvidenceOrigin,
    query_id: str | None = None,
    original_rank: int | None = None,
    final_rank: int | None = None,
    score_type: ScoreType = ScoreType.VECTOR_SIMILARITY,
) -> EvidenceItem:
    """Build an EvidenceItem from a RetrievedSource for a single origin stage."""
    scores: list[TypedScore] = []
    if source.similarity_score is not None:
        scores.append(
            TypedScore(score_type=score_type, value=float(source.similarity_score))
        )
    return EvidenceItem(
        chunk_id=source.chunk_id,
        document_id=source.document_id,
        filename=source.filename,
        page_number=source.page_number,
        section_title=source.section_title,
        text=source.text,
        origins=[origin],
        query_ids=[query_id] if query_id else [],
        original_rank=original_rank,
        final_rank=final_rank,
        scores=scores,
    )


def _resolve_identity_field(
    *,
    chunk_id: str,
    field_name: str,
    existing_value: str,
    incoming_value: str,
) -> str:
    """Keep matching identity; fill blanks; reject non-empty conflicts."""
    existing = existing_value.strip() if existing_value else ""
    incoming = incoming_value.strip() if incoming_value else ""
    if existing and incoming and existing != incoming:
        raise EvidenceCatalogConflictError(
            f"Evidence catalog conflict for chunk_id={chunk_id!r}: "
            f"{field_name} mismatch ({existing_value!r} vs {incoming_value!r})"
        )
    return existing_value if existing else incoming_value


def _resolve_text(*, chunk_id: str, existing_text: str, incoming_text: str) -> str:
    """Preserve empty-to-populated fill-in; reject conflicting non-empty bodies."""
    existing = existing_text.strip() if existing_text else ""
    incoming = incoming_text.strip() if incoming_text else ""
    if existing and incoming and existing_text != incoming_text:
        raise EvidenceCatalogConflictError(
            f"Evidence catalog conflict for chunk_id={chunk_id!r}: "
            f"text mismatch between duplicate entries"
        )
    return existing_text or incoming_text


class EvidenceCatalogBuilder:
    """Mutable builder that deduplicates evidence by chunk_id and merges provenance."""

    def __init__(self) -> None:
        self._items: dict[str, EvidenceItem] = {}

    def __len__(self) -> int:
        return len(self._items)

    def get(self, chunk_id: str) -> EvidenceItem | None:
        return self._items.get(chunk_id)

    def contains(self, chunk_id: str) -> bool:
        return chunk_id in self._items

    def add_item(self, item: EvidenceItem) -> EvidenceItem:
        existing = self._items.get(item.chunk_id)
        if existing is None:
            self._items[item.chunk_id] = item.model_copy(deep=True)
            return self._items[item.chunk_id]

        document_id = _resolve_identity_field(
            chunk_id=item.chunk_id,
            field_name="document_id",
            existing_value=existing.document_id,
            incoming_value=item.document_id,
        )
        filename = _resolve_identity_field(
            chunk_id=item.chunk_id,
            field_name="filename",
            existing_value=existing.filename,
            incoming_value=item.filename,
        )
        text = _resolve_text(
            chunk_id=item.chunk_id,
            existing_text=existing.text,
            incoming_text=item.text,
        )

        merged_origins = list(existing.origins)
        for origin in item.origins:
            if origin not in merged_origins:
                merged_origins.append(origin)

        merged_query_ids = list(existing.query_ids)
        for query_id in item.query_ids:
            if query_id and query_id not in merged_query_ids:
                merged_query_ids.append(query_id)

        merged_scores = list(existing.scores)
        existing_score_keys = {(s.score_type, s.value) for s in existing.scores}
        for score in item.scores:
            key = (score.score_type, score.value)
            if key not in existing_score_keys:
                merged_scores.append(score)
                existing_score_keys.add(key)

        original_rank = existing.original_rank
        if original_rank is None:
            original_rank = item.original_rank
        elif item.original_rank is not None:
            original_rank = min(original_rank, item.original_rank)

        final_rank = existing.final_rank
        if final_rank is None:
            final_rank = item.final_rank
        elif item.final_rank is not None:
            final_rank = min(final_rank, item.final_rank)

        page_number = existing.page_number if existing.page_number is not None else item.page_number
        section_title = existing.section_title or item.section_title

        merged = existing.model_copy(
            update={
                "document_id": document_id,
                "filename": filename,
                "origins": merged_origins,
                "query_ids": merged_query_ids,
                "scores": merged_scores,
                "original_rank": original_rank,
                "final_rank": final_rank,
                "text": text,
                "page_number": page_number,
                "section_title": section_title,
            }
        )
        self._items[item.chunk_id] = merged
        return merged

    def add_source(
        self,
        source: RetrievedSource,
        *,
        origin: EvidenceOrigin,
        query_id: str | None = None,
        original_rank: int | None = None,
        final_rank: int | None = None,
        score_type: ScoreType = ScoreType.VECTOR_SIMILARITY,
    ) -> EvidenceItem:
        return self.add_item(
            source_to_evidence_item(
                source,
                origin=origin,
                query_id=query_id,
                original_rank=original_rank,
                final_rank=final_rank,
                score_type=score_type,
            )
        )

    def add_sources(
        self,
        sources: list[RetrievedSource],
        *,
        origin: EvidenceOrigin,
        query_id: str | None = None,
        score_type: ScoreType = ScoreType.VECTOR_SIMILARITY,
    ) -> list[EvidenceItem]:
        items: list[EvidenceItem] = []
        for index, source in enumerate(sources):
            items.append(
                self.add_source(
                    source,
                    origin=origin,
                    query_id=query_id,
                    original_rank=index,
                    final_rank=index,
                    score_type=score_type,
                )
            )
        return items

    def chunk_ids(self) -> set[str]:
        return set(self._items.keys())

    def reject_unknown_chunk_id(self, chunk_id: str) -> bool:
        """Return True when chunk_id is absent from the authorized catalog."""
        return chunk_id not in self._items

    def origins_for(self, chunk_id: str) -> list[EvidenceOrigin]:
        item = self._items.get(chunk_id)
        return list(item.origins) if item else []

    def overlapping_chunk_ids(self, *origins: EvidenceOrigin) -> set[str]:
        """Chunk IDs that include all of the requested origins."""
        required = set(origins)
        return {
            chunk_id
            for chunk_id, item in self._items.items()
            if required.issubset(set(item.origins))
        }

    def build(self) -> EvidenceCatalog:
        return EvidenceCatalog(items=dict(self._items))


def merge_catalogs(*catalogs: EvidenceCatalog) -> EvidenceCatalog:
    """Merge multiple catalogs, deduplicating by chunk_id and unioning provenance."""
    builder = EvidenceCatalogBuilder()
    for catalog in catalogs:
        for item in catalog.items.values():
            builder.add_item(item)
    return builder.build()


def empty_catalog() -> EvidenceCatalog:
    return EvidenceCatalog()
