"""回滚知识版本到上一 published（或指定 version_id），并恢复 chroma 快照。

用法：
  python scripts/rollback_knowledge_version.py
  python scripts/rollback_knowledge_version.py --version-id abc123def456
  python scripts/rollback_knowledge_version.py --list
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

from app.rag.knowledge_version import (  # noqa: E402
    get_current_knowledge_version,
    list_knowledge_versions,
    rollback_to_version,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Rollback knowledge version + chroma snapshot")
    parser.add_argument("--version-id", type=str, default=None, help="目标版本 id")
    parser.add_argument(
        "--no-snapshot",
        action="store_true",
        help="只切清单、不恢复向量快照（危险，默认不建议）",
    )
    parser.add_argument("--list", action="store_true", help="仅列出版本")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.list:
        rows = list_knowledge_versions(limit=30)
        print(json.dumps({"count": len(rows), "versions": rows}, ensure_ascii=False, indent=2))
        return 0

    current = get_current_knowledge_version()
    print(f"current: {current.get('version_id')} status={current.get('status')}")
    try:
        restored = rollback_to_version(
            args.version_id,
            restore_snapshot=not bool(args.no_snapshot),
        )
    except Exception as exc:
        print(f"[rollback] FAILED: {type(exc).__name__}: {exc}")
        return 1

    print("=== ROLLBACK OK ===")
    print(f"restored: {restored.get('version_id')}")
    print(f"status: {restored.get('status')}")
    print(f"snapshot: {restored.get('snapshot_path')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
