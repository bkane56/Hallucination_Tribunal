"""Rehearse a rollback: can the V1 baseline read and serve V2.0 results?

Run from apps/api so the V2 environment is active:

    uv run python ../../scripts/rehearse_v1_rollback.py [--v1-ref v1-baseline-36e3d15]

What it does (no network, no model calls, no paid services):

1. Extracts the V1 baseline with ``git archive`` into a temporary directory.
   The repository working tree, index, and refs are not modified.
2. Builds deterministic V2 results and writes them with the V2 database layer
   into an isolated temporary SQLite file.
3. Starts a separate interpreter whose import path resolves to the V1 source,
   opens the same file with the V1 ``Database`` reader, and requests each result
   through the V1 FastAPI route ``GET /tribunal/results/{id}``.
4. Compares the V1 response with the V2 response for the same stored result and
   reports every difference.

No existing database, upload directory, Chroma index, or fixture is read or
written. Exit status is non-zero if V1 cannot read or serve any V2 result.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
API_ROOT = REPO_ROOT / "apps" / "api"
FIXTURE_DIR = API_ROOT / "tests" / "fixtures"
DEFAULT_V1_REF = "v1-baseline-36e3d15"
EXPECTED_V1_VERSION = "0.1.0"
SOURCE_CHUNK_ID = "chunk-rollback-1"

V1_READER = """
import asyncio, json, sqlite3, sys
import httpx
import hallucination_tribunal
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.db import get_database
from hallucination_tribunal.main import app

ids = json.loads(sys.argv[1])
report = {
    "package_file": hallucination_tribunal.__file__,
    "package_version": hallucination_tribunal.__version__,
    "results": {},
}

async def main():
    db = get_database()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://v1") as client:
        for result_id in ids:
            entry = {}
            try:
                stored = await db.get_tribunal_result(result_id)
                entry["db_read"] = "ok" if stored is not None else "missing"
            except Exception as exc:
                entry["db_read"] = f"error: {type(exc).__name__}: {exc}"
            response = await client.get(f"/tribunal/results/{result_id}")
            entry["http_status"] = response.status_code
            entry["body"] = response.json()
            report["results"][result_id] = entry
    health = await httpx.AsyncClient(transport=transport, base_url="http://v1").get("/health")
    report["health"] = health.json()

asyncio.run(main())
connection = sqlite3.connect(get_settings().sqlite_database_path)
report["stored_overall_verdict_column"] = dict(
    connection.execute("SELECT tribunal_result_id, overall_verdict FROM tribunal_results")
)
print(json.dumps(report, default=str))
"""


def _v2_results():
    """Deterministic V2 results: computed, historical, empty, and fully provenanced."""
    sys.path.insert(0, str(FIXTURE_DIR))
    from generate_phase_f_walkthrough_payloads import build_payloads

    from hallucination_tribunal.constants.tribunal import (
        FINAL_RULING_STATUS_VALIDATED,
        OVERALL_VERDICT_POLICY_VERSION,
        RELIABILITY_SCORING_VERSION,
    )
    from hallucination_tribunal.models.domain import (
        Claim,
        EffectiveRunConfiguration,
        EvidenceCatalog,
        EvidenceItem,
        EvidenceOrigin,
        JudgeVerdict,
        RetrievalTrace,
        RetrievedSource,
        TribunalResult,
        ValidationWarning,
        WitnessAnswer,
    )
    from hallucination_tribunal.tribunal.scoring import (
        compute_reliability_score,
        summarize_claim_support,
    )

    results = {name: result for name, result in build_payloads().items()}

    claims = [Claim(claim_id="claim-1", claim_text="Approval is required.")]
    verdicts = [
        JudgeVerdict.model_validate(
            {
                "claim_id": "claim-1",
                "verdict": "Supported",
                "confidence": 0.9,
                "explanation": "Supported by policy text.",
                "supporting_sources": [SOURCE_CHUNK_ID],
            }
        )
    ]
    support = summarize_claim_support(claims, verdicts)
    results["scenario-5-independent-retrieval-full-provenance"] = TribunalResult(
        tribunal_result_id="rollback-ir-1",
        question="Is approval required?",
        final_answer="Approval is required.",
        overall_verdict=support.overall_verdict,
        reliability_score=compute_reliability_score(verdicts),
        retrieved_sources=[
            RetrievedSource(
                chunk_id=SOURCE_CHUNK_ID,
                document_id="doc-rollback-1",
                filename="policy.md",
                text="Approval is required.",
                similarity_score=0.9,
            )
        ],
        witness_answer=WitnessAnswer(answer_text="Approval is required.", citations=[]),
        claims=claims,
        judge_verdicts=verdicts,
        created_at="2026-12-14T12:00:00",
        retrieval_traces=[
            RetrievalTrace(
                stage=EvidenceOrigin.PROSECUTOR,
                query="Approval is required.",
                method="hybrid",
                candidate_count=3,
                retained_count=1,
                source_ids=[SOURCE_CHUNK_ID],
                claim_id="claim-1",
                latency_ms=12.5,
            )
        ],
        evidence_catalog=EvidenceCatalog(
            items={
                SOURCE_CHUNK_ID: EvidenceItem(
                    chunk_id=SOURCE_CHUNK_ID,
                    document_id="doc-rollback-1",
                    filename="policy.md",
                    text="Approval is required.",
                    origins=[EvidenceOrigin.PROSECUTOR],
                )
            }
        ),
        validation_warnings=[
            ValidationWarning(code="EXAMPLE_WARNING", message="Deterministic fixture warning.")
        ],
        reliability_scoring_version=RELIABILITY_SCORING_VERSION,
        overall_verdict_policy_version=OVERALL_VERDICT_POLICY_VERSION,
        effective_configuration=EffectiveRunConfiguration(
            method="hybrid",
            final_k=6,
            reliability_scoring_version=RELIABILITY_SCORING_VERSION,
            overall_verdict_policy_version=OVERALL_VERDICT_POLICY_VERSION,
            independent_retrieval=True,
        ),
        verdict_distribution=support.verdict_distribution,
        unverified_share=support.unverified_share,
        material_contradiction_count=support.material_contradiction_count,
        final_ruling_validation_status=FINAL_RULING_STATUS_VALIDATED,
        revision_evidence_chunk_ids=[SOURCE_CHUNK_ID],
    )
    return results


async def _seed(db_path: Path):
    from hallucination_tribunal.api.routes import _tribunal_ask_response
    from hallucination_tribunal.core.db import get_database

    results = _v2_results()
    expected = {}
    for name, result in results.items():
        await get_database().save_tribunal_result(result)
        stored = await get_database().get_tribunal_result(result.tribunal_result_id)
        expected[result.tribunal_result_id] = {
            "scenario": name,
            "v2_body": _tribunal_ask_response(stored).model_dump(mode="json"),
        }
    return expected


def _isolated_env(work: Path, extra: dict[str, str]) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("TRIBUNAL_", "OPENAI_", "SQLITE_", "CHROMA_", "UPLOAD_"))
    }
    env.update(
        {
            "APP_ENV": "test",
            "OPENAI_API_KEY": "rehearsal-placeholder",
            "EMBEDDING_PROVIDER": "local",
            "SQLITE_DATABASE_PATH": str(work / "rehearsal.db"),
            "CHROMA_PERSIST_DIRECTORY": str(work / "chroma"),
            "UPLOAD_DIRECTORY": str(work / "uploads"),
        }
    )
    env.update(extra)
    return env


def _extract_v1(ref: str, destination: Path) -> Path:
    archive = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "archive", ref, "apps/api/src"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["tar", "-x", "-C", str(destination)], input=archive.stdout, check=True
    )
    return destination / "apps" / "api" / "src"


def _compare(v1_body: dict, v2_body: dict) -> dict:
    shared = sorted(set(v1_body) & set(v2_body))
    differing = [key for key in shared if v1_body[key] != v2_body[key]]
    nested = {}
    for key in differing:
        v1_items, v2_items = v1_body[key], v2_body[key]
        if isinstance(v1_items, list) and isinstance(v2_items, list):
            nested[key] = sorted(
                {
                    field
                    for old, new in zip(v1_items, v2_items)
                    if isinstance(old, dict) and isinstance(new, dict)
                    for field in set(old) ^ set(new) | {f for f in old if old[f] != new.get(f)}
                }
            )
    return {
        "v2_only_fields_not_served_by_v1": sorted(set(v2_body) - set(v1_body)),
        "v1_only_fields": sorted(set(v1_body) - set(v2_body)),
        "shared_fields_with_different_values": differing,
        "differing_nested_fields": nested,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--v1-ref", default=DEFAULT_V1_REF)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="rollback-rehearsal-") as tmp:
        work = Path(tmp)
        for name in ("chroma", "uploads"):
            (work / name).mkdir()
        v1_src = _extract_v1(args.v1_ref, work)

        os.environ.update(_isolated_env(work, {}))
        from hallucination_tribunal.core.config import get_settings

        get_settings.cache_clear()
        expected = asyncio.run(_seed(work / "rehearsal.db"))

        completed = subprocess.run(
            [sys.executable, "-c", V1_READER, json.dumps(sorted(expected))],
            env=_isolated_env(work, {"PYTHONPATH": str(v1_src)}),
            cwd=work,
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            print("V1 reader failed to run:\n" + completed.stderr, file=sys.stderr)
            return 2
        report = json.loads(completed.stdout.strip().splitlines()[-1])

    failures = []
    if report["package_version"] != EXPECTED_V1_VERSION:
        failures.append("the reader interpreter did not load the V1 package")
    print(f"V1 package version: {report['package_version']}  health: {report['health']}")
    print(f"Stored overall_verdict column (V2 writer): {report['stored_overall_verdict_column']}")
    for result_id, entry in report["results"].items():
        scenario = expected[result_id]["scenario"]
        print(f"\n[{scenario}] id={result_id}")
        print(f"  V1 database read: {entry['db_read']}   V1 API status: {entry['http_status']}")
        if entry["db_read"] != "ok" or entry["http_status"] != 200:
            failures.append(f"{scenario}: V1 could not read or serve the result")
            print(f"  V1 error body: {entry['body']}")
            continue
        diff = _compare(entry["body"], expected[result_id]["v2_body"])
        for key, values in diff.items():
            print(f"  {key}: {values}")
    print("\nRESULT: " + ("FAIL" if failures else "V1 read and served every V2 result"))
    for failure in failures:
        print(f"  - {failure}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
