"""评测中台调度：按 profile / layers 统一跑、统一落报告。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.eval_hub.archive import archive_report
from app.eval_hub.catalog import LAYERS, resolve_layers
from app.eval_hub.paths import (
    HUB_REPORT,
    RAG_RETRIEVAL_REPORT,
    TRIP_GOLDEN_REPORT,
    TRIP_LIVE_REPORT,
    ensure_reports_dir,
)
from app.eval_hub.runners.rag_retrieval import run_rag_retrieval_layer
from app.eval_hub.runners.rag_structure import run_rag_structure_layer
from app.eval_hub.runners.trip_fixture import run_trip_golden_layer
from app.eval_hub.runners.trip_live import run_trip_live_layer
from app.eval_hub.types import HubReport, LayerReport


def _run_layer(layer_id: str, **kwargs: Any) -> LayerReport:
    if layer_id == "rag_structure":
        return run_rag_structure_layer()
    if layer_id == "trip_golden":
        return run_trip_golden_layer(fail_under=float(kwargs.get("fail_under", 1.0)))
    if layer_id == "rag_retrieval":
        return run_rag_retrieval_layer(
            min_top1_rate=kwargs.get("min_top1_rate"),
        )
    if layer_id == "trip_live":
        return run_trip_live_layer(
            fail_under=float(kwargs.get("fail_under", 1.0)),
            case_ids=kwargs.get("live_case_ids"),
        )
    return LayerReport(
        layer_id=layer_id,
        passed=False,
        error=f"no runner for layer={layer_id}",
    )


def run_eval_hub(
    *,
    profile: str = "gate",
    layers: list[str] | None = None,
    out: Path | None = None,
    fail_under: float = 1.0,
    min_top1_rate: float | None = None,
    live_case_ids: list[str] | None = None,
) -> HubReport:
    ensure_reports_dir()
    requested = resolve_layers(profile, layers)
    report_profile = profile if not layers else "custom"
    report = HubReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        profile=report_profile,
        layers_requested=requested,
        passed=True,
    )

    for layer_id in requested:
        layer_report = _run_layer(
            layer_id,
            fail_under=fail_under,
            min_top1_rate=min_top1_rate,
            live_case_ids=live_case_ids,
        )
        report.layers[layer_id] = layer_report
        if not layer_report.skipped and not layer_report.passed:
            report.passed = False

        # 分层 last + history 归档
        if layer_id == "trip_golden":
            archive_report(
                {
                    "generated_at": report.generated_at,
                    "summary": layer_report.summary,
                    "results": layer_report.results,
                    "passed": layer_report.passed,
                    "error": layer_report.error,
                },
                report_kind="trip_golden",
                profile=report_profile,
                last_path=TRIP_GOLDEN_REPORT,
            )
        elif layer_id == "trip_live":
            archive_report(
                {
                    "generated_at": report.generated_at,
                    "summary": layer_report.summary,
                    "results": layer_report.results,
                    "passed": layer_report.passed,
                    "error": layer_report.error,
                },
                report_kind="trip_live",
                profile=report_profile,
                last_path=TRIP_LIVE_REPORT,
            )
        elif layer_id == "rag_retrieval":
            archive_report(
                {
                    "generated_at": report.generated_at,
                    "summary": layer_report.summary,
                    "results": layer_report.results,
                    "passed": layer_report.passed,
                    "error": layer_report.error,
                },
                report_kind="rag_retrieval",
                profile=report_profile,
                last_path=RAG_RETRIEVAL_REPORT,
            )

    out_path = out or HUB_REPORT
    envelope = archive_report(
        report.to_dict(),
        report_kind="eval_hub",
        profile=report_profile,
        last_path=out_path,
    )
    report.knowledge_version = dict(envelope.get("knowledge_version") or {})
    report.git_sha = str(envelope.get("git_sha") or "")
    report.archive_path = str(envelope.get("archive_path") or "")
    return report


def print_hub_report(report: HubReport) -> None:
    print("=== Eval Hub ===")
    print(f"profile: {report.profile}")
    print(f"layers: {', '.join(report.layers_requested)}")
    version_id = (report.knowledge_version or {}).get("version_id")
    if version_id:
        print(f"knowledge_version: {version_id}")
    if report.git_sha:
        print(f"git_sha: {report.git_sha}")
    if report.archive_path:
        print(f"archive: {report.archive_path}")
    for layer_id, layer in report.layers.items():
        spec = LAYERS.get(layer_id)
        title = spec.title if spec else layer_id
        if layer.skipped:
            status = "SKIP"
        elif layer.passed:
            status = "PASS"
        else:
            status = "FAIL"
        extra = ""
        if layer.skip_reason:
            extra = f" ({layer.skip_reason})"
        elif layer.error:
            extra = f" ({layer.error})"
        elif layer.summary:
            if "pass_rate" in layer.summary:
                extra = f" pass_rate={layer.summary['pass_rate']*100:.1f}%"
            elif "top1_title_hit_rate" in layer.summary:
                extra = (
                    f" top1={layer.summary['top1_title_hit_rate']*100:.1f}%"
                    f" mrr={float(layer.summary.get('mrr') or 0):.3f}"
                )
        print(f"[{status}] {layer_id} — {title}{extra}")
    print(f"hub_passed: {report.passed}")
