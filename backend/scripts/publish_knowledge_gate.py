"""知识发布门禁：ingest → quality → published / gate_failed。

用法：
  python scripts/publish_knowledge_gate.py
  python scripts/publish_knowledge_gate.py --clear
  python scripts/publish_knowledge_gate.py --clear --min-top1-rate 0.9
  python scripts/publish_knowledge_gate.py --skip-ingest   # 仅对当前库跑门禁
  python scripts/publish_knowledge_gate.py --auto-rollback # 门禁失败则回滚上一 published
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.eval_hub.hub import print_hub_report, run_eval_hub  # noqa: E402
from app.rag.knowledge_version import (  # noqa: E402
    apply_quality_gate_result,
    get_current_knowledge_version,
    has_chroma_snapshot,
    read_manifest,
    rollback_to_version,
)
from app.rag.vector_db import ingest_guide_chunks_to_chroma, load_guide_chunks  # noqa: E402


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _run_clear_chroma() -> None:
    script = BACKEND_DIR / "scripts" / "clear_chroma.py"
    completed = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(BACKEND_DIR),
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"clear_chroma failed with exit={completed.returncode}")


def _rag_summary_from_hub(report: Any) -> dict[str, Any]:
    layer = (report.layers or {}).get("rag_retrieval")
    if layer is None:
        return {}
    return dict(layer.summary or {})


def _maybe_auto_rollback(
    *,
    gate_passed: bool,
    auto_rollback: bool,
    failed_manifest: dict[str, Any],
) -> dict[str, Any] | None:
    """门禁失败且开启开关时，回滚到上一 published（需有 chroma 快照）。"""
    if gate_passed or not auto_rollback:
        return None

    print("=== 5) auto-rollback ===")
    previous_id = str(failed_manifest.get("previous_published_version_id") or "").strip()
    if previous_id and not has_chroma_snapshot(previous_id):
        message = (
            f"上一版本 {previous_id} 无 chroma 快照，跳过自动回滚。"
            "请先保证至少有一次 published 成功并生成快照。"
        )
        print(f"[auto-rollback] SKIP: {message}")
        return {"ok": False, "skipped": True, "reason": message, "target_version_id": previous_id}

    try:
        restored = rollback_to_version(previous_id or None, restore_snapshot=True)
    except Exception as exc:  # noqa: BLE001 — 门禁主流程已失败，回滚失败只记录
        message = f"{type(exc).__name__}: {exc}"
        print(f"[auto-rollback] FAILED: {message}")
        return {
            "ok": False,
            "skipped": False,
            "error": message,
            "target_version_id": previous_id or None,
        }

    print(f"[auto-rollback] OK -> {restored.get('version_id')}")
    return {
        "ok": True,
        "skipped": False,
        "restored_version_id": restored.get("version_id"),
        "status": restored.get("status"),
        "snapshot_path": restored.get("snapshot_path"),
    }


def run_publish_gate(
    *,
    clear: bool = False,
    skip_ingest: bool = False,
    min_top1_rate: float | None = None,
    auto_rollback: bool = False,
) -> dict[str, Any]:
    if clear and skip_ingest:
        raise ValueError("--clear 与 --skip-ingest 不能同时使用")

    if clear:
        print("=== 1) clear chroma ===")
        _run_clear_chroma()
    else:
        print("=== 1) clear chroma === skipped")

    if skip_ingest:
        print("=== 2) ingest === skipped")
        manifest = read_manifest()
        if not manifest:
            raise RuntimeError("skip-ingest 需要已有 knowledge_version 清单，请先 ingest")
        chunk_count = int(manifest.get("chunk_count") or 0)
        version_id = str(manifest.get("version_id") or "")
    else:
        print("=== 2) ingest ===")
        chunks = load_guide_chunks()
        print(f"chunk_count: {len(chunks)}")
        chunk_count = ingest_guide_chunks_to_chroma()
        manifest = read_manifest() or {}
        version_id = str(manifest.get("version_id") or "")
        print(f"written_count: {chunk_count}")
        print(f"knowledge_version: {version_id}")
        print(f"status: {manifest.get('status')}")

    print("=== 3) quality gate ===")
    report = run_eval_hub(
        profile="quality",
        min_top1_rate=min_top1_rate,
    )
    print_hub_report(report)
    summary = _rag_summary_from_hub(report)
    layer = (report.layers or {}).get("rag_retrieval")
    gate_passed = bool(report.passed) and bool(layer and layer.passed and not layer.skipped)

    print("=== 4) write publish status ===")
    updated = apply_quality_gate_result(
        passed=gate_passed,
        summary=summary,
        archive_path=report.archive_path or None,
        profile="quality",
        min_top1_rate=min_top1_rate,
    )
    print(f"knowledge_version: {updated.get('version_id')}")
    print(f"status: {updated.get('status')}")
    if updated.get("published_at"):
        print(f"published_at: {updated.get('published_at')}")

    rollback = _maybe_auto_rollback(
        gate_passed=gate_passed,
        auto_rollback=auto_rollback,
        failed_manifest=updated,
    )

    return {
        "passed": gate_passed,
        "knowledge_version": get_current_knowledge_version(),
        "hub_passed": report.passed,
        "archive_path": report.archive_path,
        "summary": summary,
        "chunk_count": chunk_count,
        "auto_rollback": bool(auto_rollback),
        "rollback": rollback,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Knowledge publish gate: ingest → quality → published/gate_failed"
    )
    parser.add_argument(
        "--clear",
        action="store_true",
        help="ingest 前先清空 Chroma collection",
    )
    parser.add_argument(
        "--skip-ingest",
        action="store_true",
        help="跳过写入，仅对当前向量库跑 quality 门禁",
    )
    parser.add_argument(
        "--min-top1-rate",
        type=float,
        default=0.9,
        help="quality 层 Top1 最低通过线，默认 0.9；设为负数可关闭阈值",
    )
    parser.add_argument(
        "--auto-rollback",
        action="store_true",
        default=_env_flag("PUBLISH_AUTO_ROLLBACK", False),
        help="门禁失败时自动回滚上一 published（需有快照）；也可用环境变量 PUBLISH_AUTO_ROLLBACK=true",
    )
    parser.add_argument(
        "--no-auto-rollback",
        action="store_true",
        help="显式关闭自动回滚（覆盖环境变量）",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    min_top1 = None if args.min_top1_rate < 0 else float(args.min_top1_rate)
    auto_rollback = bool(args.auto_rollback) and not bool(args.no_auto_rollback)
    try:
        result = run_publish_gate(
            clear=bool(args.clear),
            skip_ingest=bool(args.skip_ingest),
            min_top1_rate=min_top1,
            auto_rollback=auto_rollback,
        )
    except Exception as exc:
        print(f"[publish_gate] FAILED: {type(exc).__name__}: {exc}")
        return 2

    if result["passed"]:
        print("=== PUBLISH GATE PASS ===")
        return 0

    rollback = result.get("rollback") or {}
    if rollback.get("ok"):
        print("=== PUBLISH GATE FAIL (rolled back) ===")
        return 1
    print("=== PUBLISH GATE FAIL ===")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
