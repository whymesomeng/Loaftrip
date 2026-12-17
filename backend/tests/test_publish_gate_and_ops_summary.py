"""发布门禁状态机 + /ops/summary。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.main import app  # noqa: E402
from app.rag import knowledge_version as kv  # noqa: E402
from app.services import ops_summary_service as ops  # noqa: E402
from scripts import publish_knowledge_gate as gate  # noqa: E402


client = TestClient(app)


def test_ingest_then_quality_gate_marks_published(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(kv, "MANIFEST_PATH", tmp_path / "knowledge_version.json")
    monkeypatch.setattr(kv, "list_guide_files", lambda: [])
    monkeypatch.setattr(kv, "RETRIEVAL_RULES_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-test")

    ingested = kv.publish_knowledge_version(chunk_count=5)
    assert ingested["status"] == "ingested"

    published = kv.apply_quality_gate_result(
        passed=True,
        summary={"top1_title_hit_rate": 1.0, "mrr": 1.0, "cases": 18},
        archive_path=str(tmp_path / "archive.json"),
        min_top1_rate=0.9,
        create_snapshot=False,
    )
    assert published["status"] == "published"
    assert published["published_at"]
    assert published["quality_gate"]["passed"] is True
    assert kv.is_publish_ready(published) is True


def test_quality_gate_failure_marks_gate_failed(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(kv, "MANIFEST_PATH", tmp_path / "knowledge_version.json")
    monkeypatch.setattr(kv, "list_guide_files", lambda: [])
    monkeypatch.setattr(kv, "RETRIEVAL_RULES_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-test")

    kv.publish_knowledge_version(chunk_count=5)
    failed = kv.apply_quality_gate_result(
        passed=False,
        summary={"top1_title_hit_rate": 0.5, "mrr": 0.6, "cases": 18},
        min_top1_rate=0.9,
        create_snapshot=False,
    )
    assert failed["status"] == "gate_failed"
    assert kv.is_publish_ready(failed) is False


def test_run_publish_gate_skip_ingest_uses_quality_result(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(kv, "MANIFEST_PATH", tmp_path / "knowledge_version.json")
    monkeypatch.setattr(kv, "VERSIONS_DIR", tmp_path / "knowledge_versions")
    monkeypatch.setattr(kv, "SNAPSHOTS_DIR", tmp_path / "chroma_snapshots")
    monkeypatch.setattr(kv, "list_guide_files", lambda: [])
    monkeypatch.setattr(kv, "RETRIEVAL_RULES_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-test")
    kv.publish_knowledge_version(chunk_count=4)

    def _fake_snapshot(version_id: str) -> Path:
        target = tmp_path / "chroma_snapshots" / version_id
        target.mkdir(parents=True, exist_ok=True)
        (target / "marker").write_text("ok", encoding="utf-8")
        return target

    monkeypatch.setattr(kv, "snapshot_chroma", _fake_snapshot)

    fake_layer = SimpleNamespace(
        summary={"top1_title_hit_rate": 0.94, "mrr": 0.97, "cases": 18},
        passed=True,
        skipped=False,
    )
    fake_report = SimpleNamespace(
        passed=True,
        layers={"rag_retrieval": fake_layer},
        archive_path=str(tmp_path / "hub.json"),
        knowledge_version={"version_id": "x"},
        git_sha="abc",
    )
    monkeypatch.setattr(gate, "run_eval_hub", lambda **_: fake_report)
    monkeypatch.setattr(gate, "print_hub_report", lambda _report: None)

    result = gate.run_publish_gate(skip_ingest=True, min_top1_rate=0.9)
    assert result["passed"] is True
    assert result["knowledge_version"]["status"] == "published"
    assert result["rollback"] is None


def test_publish_gate_auto_rollback_on_failure(tmp_path, monkeypatch) -> None:
    chroma = tmp_path / "chroma_db"
    chroma.mkdir()
    (chroma / "marker.txt").write_text("v1", encoding="utf-8")
    monkeypatch.setattr(kv, "MANIFEST_PATH", tmp_path / "knowledge_version.json")
    monkeypatch.setattr(kv, "VERSIONS_DIR", tmp_path / "knowledge_versions")
    monkeypatch.setattr(kv, "SNAPSHOTS_DIR", tmp_path / "chroma_snapshots")
    monkeypatch.setattr(kv, "CHROMA_DB_DIR", chroma)
    monkeypatch.setattr(kv, "list_guide_files", lambda: [])
    monkeypatch.setattr(kv, "RETRIEVAL_RULES_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-v1")
    monkeypatch.setattr(kv, "CHROMA_COLLECTION_NAME", "col-test")

    v1 = kv.publish_knowledge_version(chunk_count=2)
    kv.apply_quality_gate_result(
        passed=True,
        summary={"top1_title_hit_rate": 1.0, "mrr": 1.0, "cases": 1},
        create_snapshot=True,
    )

    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-v2")
    (chroma / "marker.txt").write_text("v2-bad", encoding="utf-8")
    kv.publish_knowledge_version(chunk_count=3)

    fake_layer = SimpleNamespace(
        summary={"top1_title_hit_rate": 0.2, "mrr": 0.3, "cases": 18},
        passed=False,
        skipped=False,
    )
    fake_report = SimpleNamespace(
        passed=False,
        layers={"rag_retrieval": fake_layer},
        archive_path=str(tmp_path / "hub.json"),
        knowledge_version={"version_id": "x"},
        git_sha="abc",
    )
    monkeypatch.setattr(gate, "run_eval_hub", lambda **_: fake_report)
    monkeypatch.setattr(gate, "print_hub_report", lambda _report: None)

    result = gate.run_publish_gate(
        skip_ingest=True,
        min_top1_rate=0.9,
        auto_rollback=True,
    )
    assert result["passed"] is False
    assert result["rollback"]["ok"] is True
    assert result["rollback"]["restored_version_id"] == v1["version_id"]
    assert result["knowledge_version"]["version_id"] == v1["version_id"]
    assert result["knowledge_version"]["status"] == "published"
    assert (chroma / "marker.txt").read_text(encoding="utf-8") == "v1"


def test_ops_summary_endpoint_readonly(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(kv, "MANIFEST_PATH", tmp_path / "knowledge_version.json")
    monkeypatch.setattr(kv, "list_guide_files", lambda: [])
    monkeypatch.setattr(kv, "RETRIEVAL_RULES_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-test")
    kv.publish_knowledge_version(chunk_count=2)
    kv.apply_quality_gate_result(
        passed=True,
        summary={"top1_title_hit_rate": 1.0, "mrr": 1.0, "cases": 2},
        create_snapshot=False,
    )

    hub_path = tmp_path / "eval_hub_last.json"
    rag_path = tmp_path / "rag_retrieval_last.json"
    hub_path.write_text(
        json.dumps(
            {
                "generated_at": "t0",
                "profile": "quality",
                "passed": True,
                "layers": {
                    "rag_retrieval": {
                        "passed": True,
                        "summary": {"top1_title_hit_rate": 1.0, "mrr": 1.0},
                    }
                },
                "knowledge_version": {"version_id": "v1"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rag_path.write_text(
        json.dumps(
            {
                "generated_at": "t1",
                "passed": True,
                "summary": {"top1_title_hit_rate": 1.0, "mrr": 1.0, "cases": 2},
                "knowledge_version": {"version_id": "v1"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(ops, "HUB_REPORT", hub_path)
    monkeypatch.setattr(ops, "RAG_RETRIEVAL_REPORT", rag_path)

    response = client.get("/ops/summary")
    assert response.status_code == 200
    body = response.json()
    assert body["publish_ready"] is True
    assert body["knowledge"]["status"] == "published"
    assert body["eval"]["hub_last"]["passed"] is True
    assert body["eval"]["rag_retrieval_last"]["top1_title_hit_rate"] == 1.0
