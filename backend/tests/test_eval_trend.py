"""评测 history 趋势聚合。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.main import app  # noqa: E402
from app.services import eval_trend_service as trend  # noqa: E402
from app.services import ops_summary_service as ops  # noqa: E402


client = TestClient(app)


def _write_rag_history(
    path: Path,
    *,
    generated_at: str,
    version_id: str,
    top1: float,
    mrr: float,
    latency: float,
) -> None:
    path.write_text(
        json.dumps(
            {
                "generated_at": generated_at,
                "report_kind": "rag_retrieval",
                "profile": "quality",
                "git_sha": "abc",
                "passed": True,
                "knowledge_version": {"version_id": version_id},
                "summary": {
                    "cases": 18,
                    "top1_title_hit_rate": top1,
                    "topk_title_hit_rate": 1.0,
                    "mrr": mrr,
                    "avg_latency_ms": latency,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_build_eval_trend_detects_top1_drift(tmp_path, monkeypatch) -> None:
    history = tmp_path / "history"
    history.mkdir()
    _write_rag_history(
        history / "a.json",
        generated_at="2026-01-01T00:00:00+00:00",
        version_id="ver111111111",
        top1=1.0,
        mrr=1.0,
        latency=1000,
    )
    _write_rag_history(
        history / "b.json",
        generated_at="2026-01-02T00:00:00+00:00",
        version_id="ver222222222",
        top1=0.9,
        mrr=0.95,
        latency=1200,
    )
    monkeypatch.setattr(trend, "HISTORY_DIR", history)
    monkeypatch.setattr(trend, "RAG_RETRIEVAL_REPORT", tmp_path / "missing_last.json")
    monkeypatch.setattr(trend, "ensure_reports_dir", lambda: history)

    payload = trend.build_eval_trend(limit=10, top1_drop_alert=0.05)
    assert payload["rag_point_count"] == 2
    assert len(payload["by_version"]) == 2
    assert payload["drift"]["available"] is True
    assert payload["drift"]["alert"] is True
    assert payload["drift"]["top1_delta"] == pytest.approx(-0.1)
    assert payload["latest_rag"]["top1_title_hit_rate"] == pytest.approx(0.9)


def test_ops_summary_includes_trend(tmp_path, monkeypatch) -> None:
    history = tmp_path / "history"
    history.mkdir()
    _write_rag_history(
        history / "a.json",
        generated_at="2026-02-01T00:00:00+00:00",
        version_id="veraaaaaaaaaa",
        top1=0.94,
        mrr=0.97,
        latency=800,
    )
    monkeypatch.setattr(trend, "HISTORY_DIR", history)
    monkeypatch.setattr(trend, "RAG_RETRIEVAL_REPORT", tmp_path / "missing.json")
    monkeypatch.setattr(trend, "ensure_reports_dir", lambda: history)
    monkeypatch.setattr(ops, "HUB_REPORT", tmp_path / "hub_missing.json")
    monkeypatch.setattr(ops, "RAG_RETRIEVAL_REPORT", tmp_path / "rag_missing.json")
    monkeypatch.setattr(ops, "list_knowledge_versions", lambda limit=10: [])
    monkeypatch.setattr(
        ops,
        "get_current_knowledge_version",
        lambda: {"version_id": "veraaaaaaaaaa", "status": "published"},
    )
    monkeypatch.setattr(ops, "read_manifest", lambda: {"status": "published"})
    monkeypatch.setattr(ops, "is_publish_ready", lambda _m=None: True)

    summary = ops.build_ops_summary()
    assert summary["eval"]["trend"]["latest_rag"]["mrr"] == 0.97
    assert summary["eval"]["drift_alert"] is False

    response = client.get("/ops/eval/trend?limit=10")
    assert response.status_code == 200
    body = response.json()
    assert body["rag_point_count"] >= 1
