"""评测中台统一入口。

用法：
  python scripts/run_eval_hub.py
  python scripts/run_eval_hub.py --profile gate
  python scripts/run_eval_hub.py --profile effect
  python scripts/run_eval_hub.py --layers trip_live --live-case live_dali_3d
  python scripts/run_eval_hub.py --profile full
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.eval_hub.catalog import LAYERS, PROFILES  # noqa: E402
from app.eval_hub.hub import print_hub_report, run_eval_hub  # noqa: E402
from app.eval_hub.paths import HUB_REPORT  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Unified eval hub (评测中台).")
    parser.add_argument(
        "--profile",
        default="gate",
        choices=sorted(PROFILES.keys()),
        help="预置组合：gate / quality / effect / full",
    )
    parser.add_argument(
        "--layers",
        nargs="+",
        choices=sorted(LAYERS.keys()),
        help="显式指定层（覆盖 profile）",
    )
    parser.add_argument("--out", type=Path, default=HUB_REPORT)
    parser.add_argument(
        "--fail-under",
        type=float,
        default=1.0,
        help="trip_golden / trip_live 最低通过率",
    )
    parser.add_argument(
        "--min-top1-rate",
        type=float,
        default=None,
        help="rag_retrieval 最低 Top1 命中率（0-1）；不设则只跑分不卡阈值",
    )
    parser.add_argument(
        "--live-case",
        action="append",
        dest="live_cases",
        help="只跑指定 trip_live case id，可重复",
    )
    args = parser.parse_args()

    report = run_eval_hub(
        profile=args.profile,
        layers=args.layers,
        out=args.out,
        fail_under=args.fail_under,
        min_top1_rate=args.min_top1_rate,
        live_case_ids=args.live_cases,
    )
    print_hub_report(report)
    print(f"report: {args.out}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
