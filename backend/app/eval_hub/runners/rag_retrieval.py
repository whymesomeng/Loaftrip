"""RAG 检索质量层。"""

from __future__ import annotations

import sys
from pathlib import Path

from app.config import BACKEND_DIR
from app.eval_hub.paths import RAG_EVAL_CASES
from app.eval_hub.types import LayerReport


def run_rag_retrieval_layer(
    *,
    cases_path: Path = RAG_EVAL_CASES,
    min_top1_rate: float | None = None,
) -> LayerReport:
    scripts_dir = BACKEND_DIR / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir.parent))
    try:
        from scripts.evaluate_rag_retrieval import run_rag_retrieval_eval
    except ImportError:
        # 兼容直接以 backend 为 cwd 时的导入
        sys.path.insert(0, str(BACKEND_DIR))
        from scripts.evaluate_rag_retrieval import run_rag_retrieval_eval

    try:
        payload = run_rag_retrieval_eval(cases_path)
        summary = payload["summary"]
        top1_rate = float(summary.get("top1_title_hit_rate") or 0.0)
        passed = True
        if min_top1_rate is not None:
            passed = top1_rate + 1e-9 >= min_top1_rate
        return LayerReport(
            layer_id="rag_retrieval",
            passed=passed,
            summary=summary,
            results=list(payload.get("results") or []),
        )
    except Exception as exc:
        return LayerReport(
            layer_id="rag_retrieval",
            passed=False,
            error=f"{type(exc).__name__}: {exc}",
        )
