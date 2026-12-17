"""行程评测入口：默认离线黄金集；加 --live 跑端到端。

用法：
  python scripts/run_trip_eval.py
  python scripts/run_trip_eval.py --live
  python scripts/run_trip_eval.py --live --case live_dali_3d
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.eval_hub.paths import (  # noqa: E402
    FIXTURES_DIR,
    TRIP_GOLDEN_CASES,
    TRIP_GOLDEN_REPORT,
    TRIP_LIVE_CASES,
    TRIP_LIVE_REPORT,
)
from app.eval_hub.runners.trip_fixture import run_fixture_cases  # noqa: E402
from app.eval_hub.runners.trip_live import run_trip_live_layer  # noqa: E402
from app.eval.trip_assertions import summarize_results  # noqa: E402


# 兼容旧测试：re-export
__all__ = ["run_fixture_cases"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run trip eval (fixture or live).")
    parser.add_argument("--live", action="store_true", help="跑 trip_live 端到端")
    parser.add_argument("--cases", type=Path, default=None)
    parser.add_argument("--fixtures", type=Path, default=FIXTURES_DIR)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument(
        "--case",
        action="append",
        dest="case_ids",
        help="只跑指定 case id（live 可用）",
    )
    parser.add_argument(
        "--fail-under",
        type=float,
        default=1.0,
        help="最低通过率（0-1），默认 1.0",
    )
    args = parser.parse_args()

    if args.live:
        cases_path = args.cases or TRIP_LIVE_CASES
        out_path = args.out or TRIP_LIVE_REPORT
        layer = run_trip_live_layer(
            cases_path=cases_path,
            fail_under=args.fail_under,
            case_ids=args.case_ids,
        )
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "cases_path": str(cases_path),
            "mode": "live",
            "summary": layer.summary,
            "results": layer.results,
            "passed": layer.passed,
            "error": layer.error,
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        summary = layer.summary or {}
        print("=== Trip Live Eval ===")
        print(f"cases: {summary.get('total', 0)}")
        print(f"passed: {summary.get('passed', 0)}")
        print(f"failed: {summary.get('failed', 0)}")
        print(f"pass_rate: {float(summary.get('pass_rate') or 0)*100:.1f}%")
        if summary.get("failed_ids"):
            print(f"failed_ids: {', '.join(str(i) for i in summary['failed_ids'])}")
        if layer.error:
            print(f"error: {layer.error}")
        print(f"report: {out_path}")
        return 0 if layer.passed else 1

    cases_path = args.cases or TRIP_GOLDEN_CASES
    out_path = args.out or TRIP_GOLDEN_REPORT
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    if not isinstance(cases, list):
        raise SystemExit("trip golden cases must be a JSON list")
    if args.case_ids:
        cases = [case for case in cases if case.get("id") in args.case_ids]

    results = run_fixture_cases(cases, fixtures_dir=args.fixtures)
    summary = summarize_results(results)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cases_path": str(cases_path),
        "mode": "fixture",
        "summary": summary,
        "results": results,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("=== Trip Golden Eval ===")
    print(f"cases: {summary['total']}")
    print(f"passed: {summary['passed']}")
    print(f"failed: {summary['failed']}")
    print(f"pass_rate: {summary['pass_rate']*100:.1f}%")
    if summary["failed_ids"]:
        print(f"failed_ids: {', '.join(str(item) for item in summary['failed_ids'])}")
        for result in results:
            if result.get("passed"):
                continue
            bad = [
                f"{c['name']}: {c.get('detail')}"
                for c in result.get("checks", [])
                if not c.get("ok")
            ]
            print(f"- {result.get('id')}: {'; '.join(bad)}")
    print(f"report: {out_path}")

    if summary["pass_rate"] + 1e-9 < args.fail_under:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
