"""Retrieval service with vector and hybrid search."""

import asyncio
from typing import Literal

from rank_bm25 import BM25Okapi

from hallucination_tribunal.constants.tribunal import MAX_FINAL_K
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.db import get_database
from hallucination_tribunal.core.logging import get_logger
from hallucination_tribunal.core.providers.chroma_store import get_vector_store
from hallucination_tribunal.core.providers.local_embedding import get_embedding_provider
from hallucination_tribunal.models.domain import Chunk, RetrievedSource

logger = get_logger(__name__)

RetrievalMethod = Literal["vector", "hybrid"]


def reciprocal_rank_fusion(
    ranked_lists: list[list[str]],
    k: int = 60,
) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, item_id in enumerate(ranked):
            scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


class RetrievalService:
    def __init__(self):
        self.db = get_database()
        self.settings = get_settings()
        self.vector_store = get_vector_store()
        self.embedder = get_embedding_provider()

    async def retrieve(
        self,
        question: str,
        top_k: int | None = None,
        document_ids: list[str] | None = None,
        *,
        method: RetrievalMethod | None = None,
        final_k: int | None = None,
        candidate_k_per_branch: int | None = None,
    ) -> list[RetrievedSource]:
        """Retrieve sources. Optional overrides leave default behavior unchanged when omitted.

        When ``final_k`` / ``method`` / ``candidate_k_per_branch`` are omitted, V1
        ``top_k`` semantics are preserved (no ``MAX_FINAL_K`` clamp). The clamp
        applies only when an explicit ``final_k`` override is supplied.
        """
        overrides_requested = (
            final_k is not None
            or method is not None
            or candidate_k_per_branch is not None
        )
        if final_k is not None:
            resolved_final_k = max(1, min(int(final_k), MAX_FINAL_K))
        elif top_k is not None:
            resolved_final_k = int(top_k)
            if overrides_requested:
                resolved_final_k = max(1, min(resolved_final_k, MAX_FINAL_K))
        else:
            resolved_final_k = self.settings.top_k_default

        mode: RetrievalMethod = method or self.settings.retrieval_mode
        # Preserve V1 hybrid sizing (final_k * 2) unless an explicit override is provided.
        resolved_candidate_k = (
            int(candidate_k_per_branch)
            if candidate_k_per_branch is not None
            else resolved_final_k * 2
        )
        resolved_candidate_k = max(resolved_final_k, resolved_candidate_k)

        await self._ensure_vector_index()
        if mode == "hybrid":
            return await self._hybrid_retrieve(
                question,
                resolved_final_k,
                document_ids,
                candidate_k_per_branch=resolved_candidate_k,
            )
        return await self._vector_retrieve(
            question, resolved_final_k, document_ids
        )

    async def _ensure_vector_index(self) -> None:
        """Rebuild in-memory vectors on serverless when SQLite has chunks but Chroma is empty."""
        if not self.settings.is_serverless:
            return
        if self.vector_store.count() > 0:
            return

        chunks = await self.db.get_all_chunks()
        if not chunks:
            return

        docs = {d.document_id: d for d in await self.db.list_documents()}
        texts = [c.text for c in chunks]
        embeddings = await asyncio.to_thread(self.embedder.embed_texts, texts)
        metadatas = [
            {
                "document_id": chunk.document_id,
                "filename": docs.get(chunk.document_id, None).filename
                if docs.get(chunk.document_id)
                else "unknown",
                "chunk_index": chunk.chunk_index,
                "source_page": chunk.source_page or -1,
                "source_section": chunk.source_section or "",
            }
            for chunk in chunks
        ]
        self.vector_store.upsert_chunks(chunks, embeddings, metadatas)
        logger.info("vector_index_hydrated", chunk_count=len(chunks))

    async def _vector_retrieve(
        self,
        question: str,
        top_k: int,
        document_ids: list[str] | None,
    ) -> list[RetrievedSource]:
        query_embedding = await asyncio.to_thread(self.embedder.embed_query, question)
        results = self.vector_store.query(
            query_embedding, top_k=top_k, document_ids=document_ids
        )
        return await self._build_sources(results)

    async def _hybrid_retrieve(
        self,
        question: str,
        top_k: int,
        document_ids: list[str] | None,
        *,
        candidate_k_per_branch: int | None = None,
    ) -> list[RetrievedSource]:
        candidate_k = candidate_k_per_branch if candidate_k_per_branch is not None else top_k * 2
        vector_results = await self._vector_retrieve(
            question, candidate_k, document_ids
        )
        vector_ranked = [s.chunk_id for s in vector_results]

        chunks = await self.db.get_all_chunks(document_ids)
        if not chunks:
            return vector_results[:top_k]

        bm25_ranked = self._bm25_search(question, chunks, candidate_k)
        fused = reciprocal_rank_fusion([vector_ranked, bm25_ranked])
        fused_ids = [item_id for item_id, _ in fused[:top_k]]

        chunk_map = {c.chunk_id: c for c in chunks}
        doc_map = {
            d.document_id: d
            for d in await self.db.list_documents()
        }
        vector_score_map = {s.chunk_id: s.similarity_score for s in vector_results}

        sources: list[RetrievedSource] = []
        for chunk_id in fused_ids:
            chunk = chunk_map.get(chunk_id)
            if not chunk:
                continue
            doc = doc_map.get(chunk.document_id)
            sources.append(
                RetrievedSource(
                    chunk_id=chunk.chunk_id,
                    document_id=chunk.document_id,
                    filename=doc.filename if doc else "unknown",
                    page_number=chunk.source_page,
                    section_title=chunk.source_section,
                    text=chunk.text,
                    similarity_score=vector_score_map.get(chunk_id, 0.5),
                )
            )
        return sources

    def _bm25_search(
        self, question: str, chunks: list[Chunk], top_k: int
    ) -> list[str]:
        if not chunks:
            return []
        corpus = [c.text.split() for c in chunks]
        bm25 = BM25Okapi(corpus)
        scores = bm25.get_scores(question.split())
        ranked_indices = sorted(
            range(len(scores)), key=lambda i: scores[i], reverse=True
        )[:top_k]
        return [chunks[i].chunk_id for i in ranked_indices]

    async def _build_sources(
        self, results: list[tuple[str, float, dict]]
    ) -> list[RetrievedSource]:
        if not results:
            return []

        chunk_ids = [chunk_id for chunk_id, _, _ in results]
        chunks = await self.db.get_chunks_by_ids(chunk_ids)
        chunk_map = {chunk.chunk_id: chunk for chunk in chunks}
        docs = {d.document_id: d for d in await self.db.list_documents()}

        sources: list[RetrievedSource] = []
        for chunk_id, score, metadata in results:
            chunk = chunk_map.get(chunk_id)
            if not chunk:
                continue
            doc = docs.get(chunk.document_id)
            sources.append(
                RetrievedSource(
                    chunk_id=chunk_id,
                    document_id=chunk.document_id,
                    filename=doc.filename if doc else metadata.get("filename", "unknown"),
                    page_number=chunk.source_page,
                    section_title=chunk.source_section,
                    text=chunk.text,
                    similarity_score=score,
                )
            )
        return sources
