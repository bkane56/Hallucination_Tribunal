import json
from pathlib import Path

import pytest

from hallucination_tribunal.models.domain import (
    EvidenceCatalog,
    EvidenceItem,
    EvidenceOrigin,
    RetrievedSource,
    ScoreType,
)
from hallucination_tribunal.models.schemas import TribunalAskResponse
from hallucination_tribunal.tribunal.evidence import (
    EvidenceCatalogBuilder,
    EvidenceCatalogConflictError,
    empty_catalog,
    merge_catalogs,
    source_to_evidence_item,
)

FIXTURES = Path(__file__).parent / "fixtures"
SYNTHETIC = FIXTURES / "synthetic_corpus"


def _source(chunk_id: str, text: str, score: float = 0.8) -> RetrievedSource:
    return RetrievedSource(
        chunk_id=chunk_id,
        document_id=f"doc-{chunk_id}",
        filename=f"{chunk_id}.md",
        text=text,
        similarity_score=score,
        page_number=1,
    )


def _item(
    *,
    chunk_id: str = "c1",
    document_id: str = "d1",
    filename: str = "f.md",
    text: str = "Approval required.",
    origins: list[EvidenceOrigin] | None = None,
) -> EvidenceItem:
    return EvidenceItem(
        chunk_id=chunk_id,
        document_id=document_id,
        filename=filename,
        text=text,
        origins=origins or [EvidenceOrigin.WITNESS],
    )


def test_empty_catalog_serializes():
    catalog = empty_catalog()
    assert catalog.items == {}
    assert EvidenceCatalog.model_validate(catalog.model_dump()).items == {}


def test_add_source_and_contains():
    builder = EvidenceCatalogBuilder()
    item = builder.add_source(
        _source("c1", "Approval required."),
        origin=EvidenceOrigin.WITNESS,
        query_id="q-witness",
        original_rank=0,
        final_rank=0,
    )
    assert item.chunk_id == "c1"
    assert builder.contains("c1")
    assert not builder.reject_unknown_chunk_id("c1")
    assert builder.reject_unknown_chunk_id("missing")


def test_dedupe_merges_origins_and_query_ids():
    builder = EvidenceCatalogBuilder()
    builder.add_source(
        _source("c1", "Approval required."),
        origin=EvidenceOrigin.WITNESS,
        query_id="q1",
        original_rank=2,
        final_rank=2,
    )
    builder.add_source(
        _source("c1", "Approval required."),
        origin=EvidenceOrigin.PROSECUTOR,
        query_id="q2",
        original_rank=0,
        final_rank=1,
        score_type=ScoreType.RRF_FUSION,
    )
    merged = builder.get("c1")
    assert merged is not None
    assert merged.origins == [EvidenceOrigin.WITNESS, EvidenceOrigin.PROSECUTOR]
    assert merged.query_ids == ["q1", "q2"]
    assert merged.original_rank == 0
    assert merged.final_rank == 1
    assert len(merged.scores) == 2
    assert builder.overlapping_chunk_ids(
        EvidenceOrigin.WITNESS, EvidenceOrigin.PROSECUTOR
    ) == {"c1"}


def test_identical_chunk_matching_identity_merges_origins():
    builder = EvidenceCatalogBuilder()
    builder.add_item(
        _item(origins=[EvidenceOrigin.WITNESS], text="Approval required.")
    )
    builder.add_item(
        _item(origins=[EvidenceOrigin.PROSECUTOR], text="Approval required.")
    )
    merged = builder.get("c1")
    assert merged is not None
    assert merged.document_id == "d1"
    assert merged.filename == "f.md"
    assert merged.text == "Approval required."
    assert merged.origins == [EvidenceOrigin.WITNESS, EvidenceOrigin.PROSECUTOR]


def test_rejects_conflicting_document_id():
    builder = EvidenceCatalogBuilder()
    builder.add_item(_item(document_id="doc-a"))
    with pytest.raises(EvidenceCatalogConflictError, match="document_id mismatch"):
        builder.add_item(
            _item(document_id="doc-b", origins=[EvidenceOrigin.PROSECUTOR])
        )


def test_rejects_conflicting_filename():
    builder = EvidenceCatalogBuilder()
    builder.add_item(_item(filename="a.md"))
    with pytest.raises(EvidenceCatalogConflictError, match="filename mismatch"):
        builder.add_item(
            _item(filename="b.md", origins=[EvidenceOrigin.PROSECUTOR])
        )


def test_fills_empty_document_id_from_incoming():
    builder = EvidenceCatalogBuilder()
    builder.add_item(_item(document_id="", text="body"))
    builder.add_item(
        _item(document_id="doc-filled", text="body", origins=[EvidenceOrigin.JUDGE])
    )
    merged = builder.get("c1")
    assert merged is not None
    assert merged.document_id == "doc-filled"
    assert EvidenceOrigin.WITNESS in merged.origins
    assert EvidenceOrigin.JUDGE in merged.origins


def test_fills_empty_filename_from_incoming():
    builder = EvidenceCatalogBuilder()
    builder.add_item(_item(filename="", text="body"))
    builder.add_item(
        _item(filename="policy.md", text="body", origins=[EvidenceOrigin.PROSECUTOR])
    )
    assert builder.get("c1").filename == "policy.md"


def test_matching_text_merges_cleanly():
    builder = EvidenceCatalogBuilder()
    builder.add_item(_item(text="same body"))
    builder.add_item(
        _item(text="same body", origins=[EvidenceOrigin.PROSECUTOR])
    )
    assert builder.get("c1").text == "same body"
    assert builder.get("c1").origins == [
        EvidenceOrigin.WITNESS,
        EvidenceOrigin.PROSECUTOR,
    ]


def test_rejects_conflicting_nonempty_text():
    builder = EvidenceCatalogBuilder()
    builder.add_item(_item(text="first body"))
    with pytest.raises(EvidenceCatalogConflictError, match="text mismatch"):
        builder.add_item(
            _item(text="second body", origins=[EvidenceOrigin.PROSECUTOR])
        )


def test_add_item_preserves_existing_text_when_duplicate_empty():
    builder = EvidenceCatalogBuilder()
    builder.add_item(_item(text="kept"))
    builder.add_item(
        _item(text="", origins=[EvidenceOrigin.PROSECUTOR])
    )
    assert builder.get("c1").text == "kept"


def test_add_item_fills_empty_existing_text_from_incoming():
    builder = EvidenceCatalogBuilder()
    builder.add_item(_item(text=""))
    builder.add_item(
        _item(text="populated", origins=[EvidenceOrigin.PROSECUTOR])
    )
    assert builder.get("c1").text == "populated"


def test_merge_catalogs_unions_provenance():
    left = EvidenceCatalogBuilder()
    left.add_source(_source("a", "one"), origin=EvidenceOrigin.WITNESS, query_id="w")
    right = EvidenceCatalogBuilder()
    right.add_source(_source("a", "one"), origin=EvidenceOrigin.JUDGE, query_id="j")
    right.add_source(_source("b", "two"), origin=EvidenceOrigin.JUDGE, query_id="j")

    merged = merge_catalogs(left.build(), right.build())
    assert set(merged.items) == {"a", "b"}
    assert EvidenceOrigin.WITNESS in merged.items["a"].origins
    assert EvidenceOrigin.JUDGE in merged.items["a"].origins


def test_merge_catalogs_propagates_identity_conflict():
    left = EvidenceCatalog(
        items={"c1": _item(document_id="doc-a", text="body")}
    )
    right = EvidenceCatalog(
        items={
            "c1": _item(
                document_id="doc-b",
                text="body",
                origins=[EvidenceOrigin.PROSECUTOR],
            )
        }
    )
    with pytest.raises(EvidenceCatalogConflictError, match="document_id mismatch"):
        merge_catalogs(left, right)


def test_source_to_evidence_item_copies_fields():
    source = _source("c9", "text body", score=0.55)
    item = source_to_evidence_item(
        source,
        origin=EvidenceOrigin.JUDGE,
        query_id="qj",
        original_rank=3,
        final_rank=3,
    )
    assert item.document_id == "doc-c9"
    assert item.filename == "c9.md"
    assert item.scores[0].score_type == ScoreType.VECTOR_SIMILARITY
    assert item.scores[0].value == pytest.approx(0.55)


def test_synthetic_corpus_fixtures_load():
    manifest = json.loads((SYNTHETIC / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["passages"]) == 4
    for passage in manifest["passages"]:
        path = SYNTHETIC / passage["path"]
        assert path.exists()
        text = path.read_text(encoding="utf-8")
        assert len(text.strip()) > 0


def test_tribunal_ask_response_defaults_for_missing_v2_fields():
    payload = {
        "tribunal_result_id": "r1",
        "question": "q",
        "final_answer": "a",
        "overall_verdict": "Supported",
        "reliability_score": 1.0,
        "retrieved_sources": [],
        "witness_answer": {"answer_text": "a", "citations": []},
        "claims": [],
        "prosecutor_objections": [],
        "judge_verdict": [],
        "created_at": "2026-10-21T12:00:00",
    }
    response = TribunalAskResponse.model_validate(payload)
    assert response.retrieval_traces == []
    assert response.evidence_catalog is None
    assert response.validation_warnings == []
    # Missing metadata is not recorded (None / {}), distinct from a computed zero.
    assert response.material_contradiction_count is None
    assert response.verdict_distribution == {}
    assert response.unverified_share is None
    assert response.final_ruling_validation_status is None


def test_add_sources_assigns_ranks_and_origins_for():
    builder = EvidenceCatalogBuilder()
    items = builder.add_sources(
        [_source("c1", "a"), _source("c2", "b")],
        origin=EvidenceOrigin.WITNESS,
        query_id="qw",
    )
    assert len(items) == 2
    assert items[0].original_rank == 0
    assert items[1].final_rank == 1
    assert builder.chunk_ids() == {"c1", "c2"}
    assert builder.origins_for("c1") == [EvidenceOrigin.WITNESS]
    assert builder.origins_for("missing") == []
    assert len(builder) == 2
