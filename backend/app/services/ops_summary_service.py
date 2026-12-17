"""运维只读摘要：当前知识版本 + 最近评测 + 近期版本列表。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.eval_hub.paths import HUB_REPORT, RAG_RETRIEVAL_REPORT
from app.rag.knowledge_version import (
    get_current_knowledge_version,
    is_publish_ready,
    list_knowledge_versions,
    read_manifest,
)
from app.services.eval_trend_service import build_eval_trend


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _hub_brief(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    if not payload:
        return None
    layers = payload.get("layers") or {}
    layer_briefs: dict[str, Any] = {}
    if isinstance(layers, dict):
        for layer_id, layer in layers.items():
            if not isinstance(layer, dict):
                continue
            summary = layer.get("summary") or {}
            layer_briefs[layer_id] = {
                "passed": layer.get("passed"),
                "skipped": layer.get("skipped"),
                "top1_title_hit_rate": summary.get("top1_title_hit_rate"),
                "mrr": summary.get("mrr"),
                "pass_rate": summary.get("pass_rate"),
            }
    return {
        "generated_at": payload.get("generated_at"),
        "profile": payload.get("profile"),
        "passed": payload.get("passed"),
        "git_sha": payload.get("git_sha"),
        "archive_path": payload.get("archive_path"),
        "knowledge_version_id": ((payload.get("knowledge_version") or {}) or {}).get(
            "version_id"
        ),
        "layers": layer_briefs,
    }


def _rag_brief(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    if not payload:
        return None
    summary = payload.get("summary") or {}
    return {
        "generated_at": payload.get("generated_at"),
        "passed": payload.get("passed"),
        "git_sha": payload.get("git_sha"),
        "archive_path": payload.get("archive_path"),
        "knowledge_version_id": ((payload.get("knowledge_version") or {}) or {}).get(
            "version_id"
        ),
        "top1_title_hit_rate": summary.get("top1_title_hit_rate"),
        "mrr": summary.get("mrr"),
        "avg_latency_ms": summary.get("avg_latency_ms"),
        "cases": summary.get("cases"),
    }


def build_ops_summary(
    *,
    version_limit: int = 10,
    trend_limit: int = 20,
) -> dict[str, Any]:
    knowledge = get_current_knowledge_version()
    manifest = read_manifest()
    hub = _hub_brief(_load_json(HUB_REPORT))
    rag = _rag_brief(_load_json(RAG_RETRIEVAL_REPORT))
    versions = list_knowledge_versions(limit=version_limit)
    trend = build_eval_trend(limit=trend_limit)
    drift = trend.get("drift") or {}
    return {
        "knowledge": knowledge,
        "publish_ready": is_publish_ready(manifest),
        "rollback_available": any(
            item.get("has_chroma_snapshot")
            and item.get("status") == "published"
            and not item.get("is_current")
            for item in versions
        )
        or bool((knowledge or {}).get("previous_published_version_id")),
        "eval": {
            "hub_last": hub,
            "rag_retrieval_last": rag,
            "trend": {
                "latest_rag": trend.get("latest_rag"),
                "by_version": trend.get("by_version"),
                "drift": drift,
                "rag_point_count": trend.get("rag_point_count"),
            },
            "drift_alert": bool(drift.get("alert")),
        },
        "recent_versions": versions,
    }
