from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hallucination_tribunal.models.domain import Chunk
from hallucination_tribunal.retrieval.service import RetrievalService


@pytest.mark.asyncio
@patch("hallucination_tribunal.retrieval.service.get_embedding_provider")
@patch("hallucination_tribunal.retrieval.service.get_vector_store")
@patch("hallucination_tribunal.retrieval.service.get_database")
async def test_vector_retrieve(mock_db, mock_vector, mock_embed):
    mock_embed.return_value.embed_query.return_value = [0.1, 0.2, 0.3]
    mock_vector.return_value.query.return_value = [
        ("chunk-1", 0.88, {"filename": "policy.md", "document_id": "d1"})
    ]

    db = MagicMock()
    db.get_chunks_by_ids = AsyncMock(
        return_value=[
            Chunk(
                chunk_id="chunk-1",
                document_id="d1",
                chunk_index=0,
                text="Approval required.",
            )
        ]
    )
    db.list_documents = AsyncMock(
        return_value=[MagicMock(document_id="d1", filename="policy.md")]
    )
    mock_db.return_value = db

    service = RetrievalService()
    service.settings.retrieval_mode = "vector"
    sources = await service.retrieve("approval required", top_k=3)

    assert len(sources) == 1
    assert sources[0].filename == "policy.md"
    db.get_chunks_by_ids.assert_awaited_once_with(["chunk-1"])


@pytest.mark.asyncio
@patch("hallucination_tribunal.retrieval.service.get_embedding_provider")
@patch("hallucination_tribunal.retrieval.service.get_vector_store")
@patch("hallucination_tribunal.retrieval.service.get_database")
async def test_retrieve_accepts_method_and_final_k_overrides(mock_db, mock_vector, mock_embed):
    mock_embed.return_value.embed_query.return_value = [0.1, 0.2, 0.3]
    mock_vector.return_value.query.return_value = [
        ("chunk-1", 0.88, {"filename": "policy.md", "document_id": "d1"})
    ]
    db = MagicMock()
    db.get_chunks_by_ids = AsyncMock(
        return_value=[
            Chunk(
                chunk_id="chunk-1",
                document_id="d1",
                chunk_index=0,
                text="Approval required.",
            )
        ]
    )
    db.list_documents = AsyncMock(
        return_value=[MagicMock(document_id="d1", filename="policy.md")]
    )
    mock_db.return_value = db

    service = RetrievalService()
    service.settings.retrieval_mode = "hybrid"
    sources = await service.retrieve(
        "approval required",
        document_ids=["d1"],
        method="vector",
        final_k=2,
        candidate_k_per_branch=4,
    )
    assert len(sources) == 1
    mock_vector.return_value.query.assert_called_once()
    assert mock_vector.return_value.query.call_args.kwargs["top_k"] == 2


@pytest.mark.asyncio
@patch("hallucination_tribunal.retrieval.service.get_embedding_provider")
@patch("hallucination_tribunal.retrieval.service.get_vector_store")
@patch("hallucination_tribunal.retrieval.service.get_database")
async def test_retrieve_without_overrides_does_not_clamp_top_k(
    mock_db, mock_vector, mock_embed
):
    """V1 path: plain top_k must not be forced through MAX_FINAL_K."""
    mock_embed.return_value.embed_query.return_value = [0.1, 0.2, 0.3]
    mock_vector.return_value.query.return_value = []
    db = MagicMock()
    db.get_chunks_by_ids = AsyncMock(return_value=[])
    db.list_documents = AsyncMock(return_value=[])
    mock_db.return_value = db

    service = RetrievalService()
    service.settings.retrieval_mode = "vector"
    await service.retrieve("approval required", top_k=50)
    assert mock_vector.return_value.query.call_args.kwargs["top_k"] == 50


@pytest.mark.asyncio
@patch("hallucination_tribunal.retrieval.service.get_embedding_provider")
@patch("hallucination_tribunal.retrieval.service.get_vector_store")
@patch("hallucination_tribunal.retrieval.service.get_database")
async def test_retrieve_final_k_override_is_clamped(mock_db, mock_vector, mock_embed):
    mock_embed.return_value.embed_query.return_value = [0.1, 0.2, 0.3]
    mock_vector.return_value.query.return_value = []
    db = MagicMock()
    db.get_chunks_by_ids = AsyncMock(return_value=[])
    db.list_documents = AsyncMock(return_value=[])
    mock_db.return_value = db

    service = RetrievalService()
    service.settings.retrieval_mode = "vector"
    await service.retrieve("approval required", method="vector", final_k=50)
    assert mock_vector.return_value.query.call_args.kwargs["top_k"] == 20
