"""Service-boundary document_ids None / [] / nonempty regressions (E.4.6)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.db import Database
from hallucination_tribunal.core.providers.chroma_store import ChromaVectorStore
from hallucination_tribunal.core.providers.memory_vector_store import InMemoryVectorStore
from hallucination_tribunal.models.domain import (
    Chunk,
    Document,
    DocumentStatus,
    EvidenceCatalog,
    EvidenceItem,
    RetrievedSource,
    ValidationWarning,
)
from hallucination_tribunal.tribunal.orchestrator import _filter_to_authorized_scope
from hallucination_tribunal.tribunal.revision import resolve_evidence_pool
from hallucination_tribunal.tribunal.validation import validate_citation_ids


def _source(chunk_id: str, document_id: str) -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id=document_id,
        filename=f"{document_id}.md",
        text="body",
        similarity_score=0.9,
    )


def test_filter_scope_none_empty_nonempty():
    sources = [_source("a", "doc-a"), _source("b", "doc-b")]
    assert _filter_to_authorized_scope(sources, None)[0] == sources
    kept, leaked = _filter_to_authorized_scope(sources, [])
    assert kept == [] and len(leaked) == 2
    kept, leaked = _filter_to_authorized_scope(sources, ["doc-a"])
    assert [s.chunk_id for s in kept] == ["a"]
    assert [s.chunk_id for s in leaked] == ["b"]


def test_memory_vector_store_document_ids_semantics():
    store = InMemoryVectorStore()
    chunks = [
        Chunk(chunk_id="c1", document_id="doc-a", chunk_index=0, text="alpha"),
        Chunk(chunk_id="c2", document_id="doc-b", chunk_index=0, text="beta"),
    ]
    embeddings = [[1.0, 0.0], [0.0, 1.0]]
    metadatas = [
        {"document_id": "doc-a", "filename": "a.md"},
        {"document_id": "doc-b", "filename": "b.md"},
    ]
    store.upsert_chunks(chunks, embeddings, metadatas)
    query = [1.0, 0.0]
    unrestricted = store.query(query, top_k=5, document_ids=None)
    assert {r[0] for r in unrestricted} == {"c1", "c2"}
    empty = store.query(query, top_k=5, document_ids=[])
    assert empty == []
    scoped = store.query(query, top_k=5, document_ids=["doc-a"])
    assert [r[0] for r in scoped] == ["c1"]


def test_chroma_store_empty_document_ids_short_circuits_without_query():
    store = ChromaVectorStore.__new__(ChromaVectorStore)
    store.collection = MagicMock()
    assert store.query([0.1, 0.2], top_k=3, document_ids=[]) == []
    store.collection.query.assert_not_called()


@pytest.mark.asyncio
async def test_db_get_all_chunks_document_ids_semantics(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_DATABASE_PATH", str(tmp_path / "scope.db"))
    get_settings.cache_clear()
    db = Database()
    await db.initialize()
    for doc_id, name in (("doc-a", "a.md"), ("doc-b", "b.md")):
        await db.create_document(
            Document(
                document_id=doc_id,
                filename=name,
                file_type="md",
                original_path=str(tmp_path / name),
                status=DocumentStatus.INDEXED,
            )
        )
    async with db.session() as conn:
        await conn.execute(
            "INSERT INTO chunks (chunk_id, document_id, chunk_index, text) VALUES "
            "('c1', 'doc-a', 0, 'alpha'), ('c2', 'doc-b', 0, 'beta')"
        )
        await conn.commit()

    all_chunks = await db.get_all_chunks(None)
    assert {c.chunk_id for c in all_chunks} >= {"c1", "c2"}
    assert await db.get_all_chunks([]) == []
    scoped = await db.get_all_chunks(["doc-a"])
    assert {c.chunk_id for c in scoped} == {"c1"}
    get_settings.cache_clear()


def test_resolve_evidence_pool_and_citation_scope_semantics():
    catalog = EvidenceCatalog(
        items={
            "c1": EvidenceItem(
                chunk_id="c1",
                document_id="doc-a",
                filename="a.md",
                text="alpha",
            ),
            "c2": EvidenceItem(
                chunk_id="c2",
                document_id="doc-b",
                filename="b.md",
                text="beta",
            ),
        }
    )
    pool_all = resolve_evidence_pool(catalog=catalog, sources=None, document_ids=None)
    assert set(pool_all) == {"c1", "c2"}
    pool_none = resolve_evidence_pool(catalog=catalog, sources=None, document_ids=[])
    assert pool_none == {}
    pool_a = resolve_evidence_pool(catalog=catalog, sources=None, document_ids=["doc-a"])
    assert set(pool_a) == {"c1"}

    warnings: list[ValidationWarning] = []
    kept = validate_citation_ids(
        ["c1", "c2"],
        authorized_chunk_ids={"c1", "c2"},
        catalog=catalog,
        document_ids=[],
        warnings=warnings,
    )
    assert kept == []
