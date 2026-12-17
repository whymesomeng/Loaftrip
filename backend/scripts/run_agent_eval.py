"""M4 统一评测入口（兼容旧命令）——底层走评测中台 gate profile。

用法：
  python scripts/run_agent_eval.py
  python scripts/run_agent_eval.py --skip-rag-structure
  python scripts/run_agent_eval.py --include-live
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.eval_hub.hub import print_hub_report, run_eval_hub  # noqa: E402
from app.eval_hub.paths import AGENT_EVAL_REPORT, HUB_REPORT  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified agent eval harness (M4 / eval hub).")
    parser.add_argument("--skip-rag-structure", action="store_true")
    parser.add_argument("--skip-trip-golden", action="store_true")
    parser.add_argument(
        "--include-live",
        action="store_true",
        help="额外跑 trip_live（会调用 LLM）",
    )
    parser.add_argument(
        "--include-rag-retrieval",
        action="store_true",
        help="额外跑 rag_retrieval（会调用 embedding/rerank）",
    )
    parser.add_argument("--out", type=Path, default=AGENT_EVAL_REPORT)
    args = parser.parse_args()

    layers: list[str] = []
    if not args.skip_rag_structure:
        layers.append("rag_structure")
    if not args.skip_trip_golden:
        layers.append("trip_golden")
    if args.include_rag_retrieval:
        layers.append("rag_retrieval")
    if args.include_live:
        layers.append("trip_live")
    if not layers:
        raise SystemExit("没有可执行的评测层")

    report = run_eval_hub(profile="custom", layers=layers, out=HUB_REPORT)
    # 兼容旧报告字段形态
    legacy = {
        "generated_at": report.generated_at,
        "passed": report.passed,
        "sections": {
            layer_id: {
                "passed": layer.passed,
                "skipped": layer.skipped,
                "error": layer.error,
                "summary": layer.summary,
                "report": {
                    "summary": layer.summary,
                    "results": layer.results,
                }
                if layer.results
                else None,
            }
            for layer_id, layer in report.layers.items()
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(legacy, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print_hub_report(report)
    print(f"report: {args.out}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
