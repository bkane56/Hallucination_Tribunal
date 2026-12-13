from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.mark.asyncio
@patch("hallucination_tribunal.api.routes.TribunalOrchestrator")
async def test_ask_tribunal(mock_orchestrator_cls, client):
    from datetime import datetime

    from hallucination_tribunal.models.domain import Verdict, WitnessAnswer

    mock_result = MagicMock()
    mock_result.tribunal_result_id = "t1"
    mock_result.question = "test?"
    mock_result.final_answer = "Answer"
    mock_result.overall_verdict = Verdict.SUPPORTED
    mock_result.reliability_score = 1.0
    mock_result.retrieved_sources = []
    mock_result.witness_answer = WitnessAnswer(answer_text="Answer", citations=[])
    mock_result.claims = []
    mock_result.prosecutor_objections = []
    mock_result.judge_verdicts = []
    mock_result.created_at = datetime.utcnow()
    # V2 additive fields (Phase A); keep defaults so MagicMock does not invent invalid values
    mock_result.retrieval_traces = []
    mock_result.evidence_catalog = None
    mock_result.reliability_scoring_version = None
    mock_result.overall_verdict_policy_version = None
    mock_result.validation_warnings = []
    mock_result.effective_configuration = None
    mock_result.material_contradictions = []
    mock_result.material_contradiction_count = None
    mock_result.verdict_distribution = {}
    mock_result.unverified_share = None
    mock_result.final_ruling_validation_status = None

    mock_orchestrator = AsyncMock()
    mock_orchestrator.run.return_value = mock_result
    mock_orchestrator_cls.return_value = mock_orchestrator

    response = await client.post(
        "/tribunal/ask",
        json={"question": "test?", "top_k": 3},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["final_answer"] == "Answer"
    # Historical-shaped metadata serializes as not recorded, not as zero values.
    assert body["material_contradiction_count"] is None
    assert body["unverified_share"] is None
    assert body["verdict_distribution"] == {}
    assert body["final_ruling_validation_status"] is None


@pytest.mark.asyncio
@patch("hallucination_tribunal.api.routes.EvaluationService")
async def test_run_evaluations(mock_service_cls, client):
    from datetime import datetime

    mock_service = MagicMock()
    mock_service.run_evaluations = AsyncMock(
        return_value={
            "run_id": "r1",
            "started_at": datetime.utcnow(),
            "completed_at": datetime.utcnow(),
            "aggregate_metrics": {"pass_rate": 1.0},
            "case_results": [],
        }
    )
    mock_service_cls.return_value = mock_service

    response = await client.post("/evaluations/run")
    assert response.status_code == 200
    assert response.json()["run_id"] == "r1"
