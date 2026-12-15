"""Deterministic tests for the Phase E.4 live-eval harness (mocked providers)."""

from __future__ import annotations

import json
import re

import pytest

from hallucination_tribunal.live_eval.cases import (
    CATEGORY_DETERMINISTIC,
    CATEGORY_LIVE_BEHAVIORAL,
    CATEGORY_PROMPT_CONTRACT,
    load_cases,
)
from hallucination_tribunal.live_eval.cli import _amain
from hallucination_tribunal.live_eval.runner import (
    STATUS_NOT_EXECUTED,
    STATUS_PASSED,
    STATUS_PENDING,
    LiveEvalRunner,
    write_summary,
)


def test_fixture_catalog_includes_all_categories_and_matrix():
    cases = load_cases()
    categories = {c.category for c in cases}
    assert CATEGORY_DETERMINISTIC in categories
    assert CATEGORY_PROMPT_CONTRACT in categories
    assert CATEGORY_LIVE_BEHAVIORAL in categories
    assert "developer_acceptance" in categories
    live_ids = {c.case_id for c in cases if c.category == CATEGORY_LIVE_BEHAVIORAL}
    assert len(live_ids) >= 12
    approved = {
        "e4-live-supported-single",
        "e4-live-supported-compound",
        "e4-live-supported-irrelevant-surround",
        "e4-live-unsupported-assertion",
        "e4-live-direct-contradiction",
        "e4-live-mixed-assertions",
        "e4-live-changed-negation",
        "e4-live-unfaithful-extraction",
        "e4-live-on-topic-insufficient",
        "e4-live-unrelated-second-doc",
        "e4-live-restricted-scope",
        "e4-live-multi-doc-synthesis",
        "e4-det-budget-900",
        "e4-live-revised-paraphrase",
        "e4-live-unsupported-revised",
        "e4-det-prompt-injection-fence",
    }
    by_id = {c.case_id: c for c in cases}
    assert approved <= set(by_id)
    for case_id in approved:
        assert by_id[case_id].expected.get("stage")


@pytest.mark.asyncio
async def test_runner_deterministic_and_prompt_without_paid_auth(tmp_path):
    runner = LiveEvalRunner(
        authorized_paid=False,
        categories={CATEGORY_DETERMINISTIC, CATEGORY_PROMPT_CONTRACT, "developer_acceptance"},
    )
    summary = await runner.run()
    assert summary.authorized_paid is False
    assert summary.provider == "not_executed"
    assert summary.configured_provider in {"openai", "ollama"}
    assert all(
        r.status in {STATUS_PASSED, STATUS_PENDING} for r in summary.results
    )
    assert summary.pending >= 1
    assert summary.passed == sum(1 for r in summary.results if r.status == STATUS_PASSED)
    path = write_summary(summary, tmp_path / "summary.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["passed"] == summary.passed
    assert payload["pending"] == summary.pending


@pytest.mark.asyncio
async def test_live_behavioral_requires_authorization():
    runner = LiveEvalRunner(
        authorized_paid=False,
        categories={CATEGORY_LIVE_BEHAVIORAL},
    )
    summary = await runner.run()
    assert summary.failed == 0
    assert summary.pending >= 1
    assert all(r.status == STATUS_NOT_EXECUTED for r in summary.results)
    assert all(r.failure_category == "authorization_required" for r in summary.results)


@pytest.mark.asyncio
async def test_live_behavioral_with_mock_llm(monkeypatch):
    """Mocked provider exercises harness wiring; not a substitute for paid live runs."""
    monkeypatch.setenv("TRIBUNAL_LIVE_EVAL", "1")

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            # Extract claims from the fenced Witness body (exact draft text).
            lines = user_content.splitlines()
            body_lines: list[str] = []
            started = False
            for line in lines:
                if "BEGIN_UNTRUSTED_DATA" in line and "witness_answer" in line:
                    started = True
                    continue
                if started and line.startswith("content_byte_length="):
                    continue
                if started and "END_UNTRUSTED_DATA" in line:
                    break
                if started:
                    body_lines.append(line)
            witness = "\n".join(body_lines).strip()
            if not witness:
                return {"claims": []}
            sentences = [
                s.strip() for s in witness.replace("?", ".").split(".") if s.strip()
            ]
            claims = []
            for sentence in sentences[:4]:
                claims.append(
                    {
                        "claim_text": sentence,
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": (
                            sentence if sentence in witness else witness
                        ),
                    }
                )
            return {"claims": claims}
        if prompt_name == "claim_extraction_faithfulness":
            return {
                "status": "complete",
                "omitted_assertions": [],
                "unfaithful_claim_ids": [],
                "distorted_claim_ids": [],
                "rationale": "ok",
            }
        if prompt_name == "prosecutor":
            return {"objections": []}
        if prompt_name == "judge":
            claim_ids = re.findall(r'"claim_id":\s*"([^"]+)"', user_content)
            # Claim payloads appear before objection payloads; keep unique order.
            seen: list[str] = []
            for cid in claim_ids:
                if cid not in seen:
                    seen.append(cid)
            lowered = user_content.lower()
            if "prohibited without exception" in lowered and "may be used" in lowered:
                verdict = "Contradicted"
                adequacy = "adequate_examined"
            elif "security training" in lowered and "badge issuance" in lowered:
                verdict = "Not Enough Evidence"
                adequacy = "insufficient"
            else:
                verdict = "Supported"
                adequacy = "adequate_examined"
            return {
                "verdicts": [
                    {
                        "claim_id": cid,
                        "verdict": verdict,
                        "confidence": 0.9,
                        "explanation": "Assessed against the provided evidence.",
                        "relevance": "on_topic",
                        "evidence_adequacy": adequacy,
                        "supporting_sources": ["ev-1"],
                        "recommended_revision": None,
                    }
                    for cid in seen
                ]
            }
        if prompt_name in {"final_revision", "final_revision_correction"}:
            witness_lines = user_content.split("witness_answer", 1)
            body = user_content
            if len(witness_lines) == 2:
                body = witness_lines[1]
            if "Weekend deployments require two approvals" in user_content:
                answer = "Weekend deployments require two approvals."
            elif "External APIs require approval before use" in user_content:
                answer = "External APIs require approval before use."
            else:
                answer = "External APIs require approval before use."
            _ = body
            return {
                "final_answer": answer,
                "citation_chunk_ids": ["ev-1"],
            }
        if prompt_name == "revision_claim_extraction":
            if "Weekend deployments require two approvals" in user_content:
                sentence = "Weekend deployments require two approvals."
            else:
                sentence = "External APIs require approval before use."
            return {
                "claims": [
                    {
                        "claim_text": sentence,
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": sentence,
                    }
                ]
            }
        if prompt_name == "revision_semantic_assessment":
            revised_ids = re.findall(r'"revised_claim_id":\s*"([^"]+)"', user_content)
            docket_ids = re.findall(r'"docket_claim_id":\s*"([^"]+)"', user_content)
            primary = docket_ids[0] if docket_ids else ""
            return {
                "extraction_coverage": {
                    "status": "complete",
                    "omitted_assertions": [],
                    "misclassified_claim_ids": [],
                    "rationale": "complete",
                },
                "assessments": [
                    {
                        "revised_claim_id": rid,
                        "docket_claim_ids": [primary] if primary else [],
                        "evidence_chunk_ids": ["ev-1"],
                        "outcome": "supported_by_evidence",
                        "rationale": "supported",
                    }
                    for rid in revised_ids
                ],
            }
        raise AssertionError(prompt_name)

    runner = LiveEvalRunner(
        call_llm=call_llm,
        authorized_paid=True,
        categories={"live_behavioral"},
    )
    summary = await runner.run()
    assert summary.provider == "mock"
    failed = [r for r in summary.results if r.status != STATUS_PASSED]
    assert failed == [], [(r.case_id, r.failure_category, r.observed) for r in failed]
    assert all(r.stages for r in summary.results)
    for result in summary.results:
        expected_stage = str(result.expected.get("stage") or "")
        assert expected_stage in {stage.stage for stage in result.stages}


@pytest.mark.asyncio
async def test_cli_deterministic_exit_zero(tmp_path, monkeypatch):
    out = tmp_path / "out.json"
    code = await _amain(
        [
            "--categories",
            "deterministic,prompt_contract,developer_acceptance",
            "--output",
            str(out),
        ]
    )
    assert out.exists()
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["pending"] >= 1
    assert payload["failed"] == 0
    assert code == 0
