"""多版本清单 + chroma 快照回滚。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.main import app  # noqa: E402
from app.rag import knowledge_version as kv  # noqa: E402


client = TestClient(app)


def _prepare_paths(tmp_path, monkeypatch) -> tuple[Path, Path]:
    versions = tmp_path / "knowledge_versions"
    snapshots = tmp_path / "chroma_snapshots"
    chroma = tmp_path / "chroma_db"
    chroma.mkdir()
    (chroma / "marker.txt").write_text("live", encoding="utf-8")
    monkeypatch.setattr(kv, "MANIFEST_PATH", tmp_path / "knowledge_version.json")
    monkeypatch.setattr(kv, "VERSIONS_DIR", versions)
    monkeypatch.setattr(kv, "SNAPSHOTS_DIR", snapshots)
    monkeypatch.setattr(kv, "CHROMA_DB_DIR", chroma)
    monkeypatch.setattr(kv, "list_guide_files", lambda: [])
    monkeypatch.setattr(kv, "RETRIEVAL_RULES_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-test")
    monkeypatch.setattr(kv, "CHROMA_COLLECTION_NAME", "col-test")
    return chroma, snapshots


def test_versions_dir_filled_on_ingest_and_listable(tmp_path, monkeypatch) -> None:
    _prepare_paths(tmp_path, monkeypatch)
    first = kv.publish_knowledge_version(chunk_count=3)
    assert (kv.VERSIONS_DIR / f"{first['version_id']}.json").is_file()
    rows = kv.list_knowledge_versions()
    assert rows
    assert rows[0]["version_id"] == first["version_id"]
    assert rows[0]["is_current"] is True


def test_publish_creates_snapshot_and_rollback_restores(tmp_path, monkeypatch) -> None:
    chroma, snapshots = _prepare_paths(tmp_path, monkeypatch)

    v1 = kv.publish_knowledge_version(chunk_count=2)
    (chroma / "marker.txt").write_text("v1-data", encoding="utf-8")
    kv.apply_quality_gate_result(
        passed=True,
        summary={"top1_title_hit_rate": 1.0, "mrr": 1.0, "cases": 1},
        create_snapshot=True,
    )
    assert kv.has_chroma_snapshot(v1["version_id"])
    assert (snapshots / v1["version_id"] / "marker.txt").read_text(encoding="utf-8") == "v1-data"

    # 模拟下一版入库（改 fingerprint：改 EMBEDDING_MODEL）
    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-test-v2")
    (chroma / "marker.txt").write_text("v2-bad", encoding="utf-8")
    v2 = kv.publish_knowledge_version(chunk_count=4)
    assert v2["previous_published_version_id"] == v1["version_id"]
    kv.apply_quality_gate_result(
        passed=False,
        summary={"top1_title_hit_rate": 0.2, "mrr": 0.3, "cases": 1},
        create_snapshot=False,
    )
    assert kv.read_manifest()["status"] == "gate_failed"

    restored = kv.rollback_to_version()
    assert restored["version_id"] == v1["version_id"]
    assert restored["status"] == "published"
    assert (chroma / "marker.txt").read_text(encoding="utf-8") == "v1-data"
    assert kv.read_manifest()["version_id"] == v1["version_id"]


def test_ops_versions_and_rollback_api(tmp_path, monkeypatch) -> None:
    chroma, _snapshots = _prepare_paths(tmp_path, monkeypatch)
    v1 = kv.publish_knowledge_version(chunk_count=2)
    (chroma / "marker.txt").write_text("good", encoding="utf-8")
    kv.apply_quality_gate_result(
        passed=True,
        summary={"top1_title_hit_rate": 1.0, "mrr": 1.0, "cases": 1},
        create_snapshot=True,
    )

    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-test-v2")
    (chroma / "marker.txt").write_text("bad", encoding="utf-8")
    kv.publish_knowledge_version(chunk_count=3)
    kv.apply_quality_gate_result(
        passed=False,
        summary={"top1_title_hit_rate": 0.1, "mrr": 0.2, "cases": 1},
        create_snapshot=False,
    )

    listed = client.get("/ops/knowledge/versions?limit=10")
    assert listed.status_code == 200
    body = listed.json()
    assert body["count"] >= 2

    detail = client.get(f"/ops/knowledge/versions/{v1['version_id']}")
    assert detail.status_code == 200
    assert detail.json()["version_id"] == v1["version_id"]

    rolled = client.post("/ops/knowledge/rollback", json={})
    assert rolled.status_code == 200
    assert rolled.json()["restored_version_id"] == v1["version_id"]
    assert (chroma / "marker.txt").read_text(encoding="utf-8") == "good"

    summary = client.get("/ops/summary")
    assert summary.status_code == 200
    assert "recent_versions" in summary.json()
