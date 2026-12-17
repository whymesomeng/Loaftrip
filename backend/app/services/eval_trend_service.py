"""评测 history 趋势聚合：Top1 / MRR / 延迟按时间与知识版本汇总。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.eval_hub.paths import HISTORY_DIR, RAG_RETRIEVAL_REPORT, ensure_reports_dir


def _load_json(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract_rag_metrics(payload: dict[str, Any]) -> dict[str, Any] | None:
    """从 rag_retrieval 报告或 hub 内嵌 layer 提取检索指标。"""
    report_kind = str(payload.get("report_kind") or "")
    summary: dict[str, Any] | None = None

    if report_kind == "rag_retrieval" or (
        not report_kind and isinstance(payload.get("summary"), dict) and "top1_title_hit_rate" in (payload.get("summary") or {})
    ):
        summary = dict(payload.get("summary") or {})
    elif report_kind == "eval_hub" or isinstance(payload.get("layers"), dict):
        layer = (payload.get("layers") or {}).get("rag_retrieval")
        if isinstance(layer, dict):
            summary = dict(layer.get("summary") or {})

    if not summary or "top1_title_hit_rate" not in summary:
        return None

    return {
        "top1_title_hit_rate": _as_float(summary.get("top1_title_hit_rate")),
        "mrr": _as_float(summary.get("mrr")),
        "avg_latency_ms": _as_float(summary.get("avg_latency_ms")),
        "cases": summary.get("cases"),
        "topk_title_hit_rate": _as_float(summary.get("topk_title_hit_rate")),
    }


def _extract_gate_metrics(payload: dict[str, Any]) -> dict[str, Any] | None:
    report_kind = str(payload.get("report_kind") or "")
    if report_kind in {"trip_golden", "trip_live"}:
        summary = dict(payload.get("summary") or {})
        if not summary:
            return None
        return {
            "pass_rate": _as_float(summary.get("pass_rate")),
            "passed": payload.get("passed"),
            "total": summary.get("total") or summary.get("cases"),
        }
    if report_kind == "eval_hub" or isinstance(payload.get("layers"), dict):
        layers = payload.get("layers") or {}
        briefs: dict[str, Any] = {}
        for layer_id, layer in layers.items():
            if not isinstance(layer, dict):
                continue
            summary = layer.get("summary") or {}
            briefs[layer_id] = {
                "passed": layer.get("passed"),
                "pass_rate": _as_float(summary.get("pass_rate")),
                "top1_title_hit_rate": _as_float(summary.get("top1_title_hit_rate")),
                "mrr": _as_float(summary.get("mrr")),
            }
        if not briefs:
            return None
        return {"layers": briefs, "passed": payload.get("passed")}
    return None


def _point_from_payload(path: Path, payload: dict[str, Any]) -> dict[str, Any] | None:
    knowledge = payload.get("knowledge_version") or {}
    version_id = ""
    if isinstance(knowledge, dict):
        version_id = str(knowledge.get("version_id") or "")
    report_kind = str(payload.get("report_kind") or path.name.split("_")[1] if "_" in path.name else "unknown")
    # 文件名: {stamp}_{kind}_{profile}_{version}_{git}.json —— kind 可能含下划线，优先用 payload
    if not payload.get("report_kind"):
        # 兼容旧归档
        if "layers" in payload:
            report_kind = "eval_hub"
        elif "top1_title_hit_rate" in (payload.get("summary") or {}):
            report_kind = "rag_retrieval"

    point: dict[str, Any] = {
        "generated_at": payload.get("generated_at") or "",
        "report_kind": report_kind,
        "profile": payload.get("profile"),
        "git_sha": payload.get("git_sha"),
        "knowledge_version_id": version_id or None,
        "passed": payload.get("passed"),
        "path": str(path),
    }
    rag = _extract_rag_metrics(payload)
    gate = _extract_gate_metrics(payload)
    if rag:
        point["rag"] = rag
    if gate:
        point["gate"] = gate
    if not rag and not gate and payload.get("passed") is None:
        return None
    return point


def iter_history_points(
    *,
    history_dir: Path | None = None,
    include_last_rag: bool = True,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """读取 history（及可选 last rag 报告）并按时间排序。"""
    ensure_reports_dir()
    root = history_dir or HISTORY_DIR
    points: list[dict[str, Any]] = []
    if root.is_dir():
        for path in sorted(root.glob("*.json")):
            payload = _load_json(path)
            if not payload:
                continue
            point = _point_from_payload(path, payload)
            if point:
                points.append(point)

    if include_last_rag and RAG_RETRIEVAL_REPORT.is_file():
        payload = _load_json(RAG_RETRIEVAL_REPORT)
        if payload:
            # 补上 report_kind 便于抽取
            if "report_kind" not in payload:
                payload = dict(payload)
                payload["report_kind"] = "rag_retrieval"
            point = _point_from_payload(RAG_RETRIEVAL_REPORT, payload)
            if point:
                # 避免与 history 完全重复（同 generated_at + version）
                key = (
                    point.get("generated_at"),
                    point.get("knowledge_version_id"),
                    point.get("report_kind"),
                )
                existing = {
                    (
                        item.get("generated_at"),
                        item.get("knowledge_version_id"),
                        item.get("report_kind"),
                    )
                    for item in points
                }
                if key not in existing:
                    points.append(point)

    points.sort(key=lambda item: str(item.get("generated_at") or ""))
    if limit > 0:
        points = points[-limit:]
    return points


def _aggregate_by_version(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """每个知识版本取最新一条带 rag 指标的点。"""
    latest: dict[str, dict[str, Any]] = {}
    for point in points:
        rag = point.get("rag")
        version_id = point.get("knowledge_version_id") or "unknown"
        if not rag:
            continue
        prev = latest.get(str(version_id))
        if prev is None or str(point.get("generated_at") or "") >= str(
            prev.get("generated_at") or ""
        ):
            latest[str(version_id)] = {
                "knowledge_version_id": version_id,
                "generated_at": point.get("generated_at"),
                "git_sha": point.get("git_sha"),
                "top1_title_hit_rate": rag.get("top1_title_hit_rate"),
                "mrr": rag.get("mrr"),
                "avg_latency_ms": rag.get("avg_latency_ms"),
                "cases": rag.get("cases"),
                "passed": point.get("passed"),
            }
    rows = list(latest.values())
    rows.sort(key=lambda item: str(item.get("generated_at") or ""))
    return rows


def _compute_drift(
    by_version: list[dict[str, Any]],
    *,
    top1_drop_alert: float = 0.05,
    mrr_drop_alert: float = 0.05,
) -> dict[str, Any]:
    if len(by_version) < 2:
        return {
            "available": False,
            "alert": False,
            "reason": "need_at_least_two_versioned_rag_points",
        }
    baseline = by_version[-2]
    latest = by_version[-1]
    top1_delta = None
    mrr_delta = None
    if baseline.get("top1_title_hit_rate") is not None and latest.get(
        "top1_title_hit_rate"
    ) is not None:
        top1_delta = float(latest["top1_title_hit_rate"]) - float(
            baseline["top1_title_hit_rate"]
        )
    if baseline.get("mrr") is not None and latest.get("mrr") is not None:
        mrr_delta = float(latest["mrr"]) - float(baseline["mrr"])

    alert = False
    reasons: list[str] = []
    if top1_delta is not None and top1_delta <= -abs(top1_drop_alert):
        alert = True
        reasons.append(f"top1_drop={top1_delta:.3f}")
    if mrr_delta is not None and mrr_delta <= -abs(mrr_drop_alert):
        alert = True
        reasons.append(f"mrr_drop={mrr_delta:.3f}")

    return {
        "available": True,
        "alert": alert,
        "reasons": reasons,
        "top1_drop_alert": top1_drop_alert,
        "mrr_drop_alert": mrr_drop_alert,
        "baseline": baseline,
        "latest": latest,
        "top1_delta": top1_delta,
        "mrr_delta": mrr_delta,
    }


def build_eval_trend(
    *,
    limit: int = 30,
    history_dir: Path | None = None,
    top1_drop_alert: float = 0.05,
    mrr_drop_alert: float = 0.05,
) -> dict[str, Any]:
    points = iter_history_points(history_dir=history_dir, limit=max(limit, 10))
    rag_points = [point for point in points if point.get("rag")]
    # summary 里 points 截断到 limit
    trimmed = points[-limit:] if limit > 0 else points
    by_version = _aggregate_by_version(rag_points)
    drift = _compute_drift(
        by_version,
        top1_drop_alert=top1_drop_alert,
        mrr_drop_alert=mrr_drop_alert,
    )
    latest_rag = rag_points[-1] if rag_points else None
    return {
        "count": len(trimmed),
        "rag_point_count": len(rag_points),
        "latest_rag": (
            {
                "generated_at": latest_rag.get("generated_at"),
                "knowledge_version_id": latest_rag.get("knowledge_version_id"),
                "git_sha": latest_rag.get("git_sha"),
                **(latest_rag.get("rag") or {}),
            }
            if latest_rag
            else None
        ),
        "points": trimmed,
        "by_version": by_version,
        "drift": drift,
    }
