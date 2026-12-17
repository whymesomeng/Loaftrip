"""知识版本清单 + 评测报告按版本归档。"""

from __future__ import annotations

import json
import sys
from pathlib import Path


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.eval_hub import archive as archive_mod  # noqa: E402
from app.eval_hub.hub import run_eval_hub  # noqa: E402
from app.rag import knowledge_version as kv  # noqa: E402


def test_content_fingerprint_stable_for_same_inputs(tmp_path, monkeypatch) -> None:
    guide = tmp_path / "demo_guide.md"
    guide.write_text("# demo\n\n## Spot\nhello\n", encoding="utf-8")
    rules = tmp_path / "retrieval_rules.json"
    rules.write_text('{"version":"t","global_rules":[],"destinations":{}}', encoding="utf-8")

    monkeypatch.setattr(kv, "DATA_DIR", tmp_path)
    monkeypatch.setattr(kv, "RETRIEVAL_RULES_PATH", rules)
    monkeypatch.setattr(
        kv,
        "destination_for_guide",
        lambda name: "演示" if name.endswith(".md") else None,
    )
    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-test")
    monkeypatch.setattr(kv, "CHROMA_COLLECTION_NAME", "col-test")

    first = kv.compute_content_fingerprint()
    second = kv.compute_content_fingerprint()
    assert first["version_id"] == second["version_id"]
    assert first["content_hash"] == second["content_hash"]
    assert first["guide_file_count"] == 1


def test_publish_and_read_manifest(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(kv, "MANIFEST_PATH", tmp_path / "knowledge_version.json")
    monkeypatch.setattr(kv, "EMBEDDING_MODEL", "embed-test")
    monkeypatch.setattr(kv, "list_guide_files", lambda: [])
    monkeypatch.setattr(kv, "RETRIEVAL_RULES_PATH", tmp_path / "missing_rules.json")

    ingested = kv.publish_knowledge_version(chunk_count=3)
    loaded = kv.read_manifest()
    assert loaded is not None
    assert loaded["version_id"] == ingested["version_id"]
    assert loaded["chunk_count"] == 3
    assert loaded["status"] == "ingested"
    current = kv.get_current_knowledge_version()
    assert current["source"] == "manifest"
    assert current["version_id"] == ingested["version_id"]
    assert current["status"] == "ingested"


def test_archive_report_writes_last_and_history(tmp_path, monkeypatch) -> None:
    history = tmp_path / "history"
    last = tmp_path / "rag_retrieval_last.json"
    monkeypatch.setattr(archive_mod, "HISTORY_DIR", history)
    monkeypatch.setattr(
        archive_mod,
        "ensure_reports_dir",
        lambda: tmp_path,
    )
    monkeypatch.setattr(
        archive_mod,
        "get_current_knowledge_version",
        lambda: {
            "version_id": "abc123def456",
            "content_hash": "hash",
            "embedding_model": "embed-test",
            "chunk_count": 9,
            "ingested_at": "2026-01-01T00:00:00+00:00",
            "status": "published",
            "source": "manifest",
        },
    )
    monkeypatch.setattr(archive_mod, "resolve_git_sha", lambda **_: "deadbee")

    envelope = archive_mod.archive_report(
        {"summary": {"top1_title_hit_rate": 1.0}, "passed": True},
        report_kind="rag_retrieval",
        profile="quality",
        last_path=last,
    )
    assert last.is_file()
    assert Path(envelope["archive_path"]).is_file()
    assert "abc123def456" in Path(envelope["archive_path"]).name
    assert "deadbee" in Path(envelope["archive_path"]).name
    saved = json.loads(last.read_text(encoding="utf-8"))
    assert saved["knowledge_version"]["version_id"] == "abc123def456"
    assert saved["git_sha"] == "deadbee"


def test_eval_hub_gate_archives_with_knowledge_version(tmp_path, monkeypatch) -> None:
    history = tmp_path / "history"
    monkeypatch.setattr(archive_mod, "HISTORY_DIR", history)
    monkeypatch.setattr(archive_mod, "ensure_reports_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "app.eval_hub.hub.ensure_reports_dir",
        lambda: tmp_path,
    )
    monkeypatch.setattr(
        "app.eval_hub.hub.TRIP_GOLDEN_REPORT",
        tmp_path / "trip_last.json",
    )
    monkeypatch.setattr(
        "app.eval_hub.hub.HUB_REPORT",
        tmp_path / "eval_hub_last.json",
    )
    monkeypatch.setattr(
        archive_mod,
        "get_current_knowledge_version",
        lambda: {
            "version_id": "kvtest000001",
            "content_hash": "hash",
            "embedding_model": "embed-test",
            "chunk_count": 1,
            "ingested_at": "",
            "status": "computed",
            "source": "computed",
        },
    )
    monkeypatch.setattr(archive_mod, "resolve_git_sha", lambda **_: "c0ffee")

    report = run_eval_hub(
        profile="custom",
        layers=["trip_golden"],
        out=tmp_path / "eval_hub_last.json",
    )
    assert report.passed is True
    assert report.knowledge_version.get("version_id") == "kvtest000001"
    assert report.git_sha == "c0ffee"
    assert Path(report.archive_path).is_file()
    hub_last = json.loads((tmp_path / "eval_hub_last.json").read_text(encoding="utf-8"))
    assert hub_last["knowledge_version"]["version_id"] == "kvtest000001"
