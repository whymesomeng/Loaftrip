"""评测报告按知识版本归档。

每次评测仍写 `*_last.json` 方便看最新结果；
同时复制一份到 `reports/history/`，文件名带时间戳、profile、knowledge_version、git short sha。
这样换知识/换模型后可以对比历史曲线，而不是被 last 覆盖掉。
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.eval_hub.paths import HISTORY_DIR, ensure_reports_dir
from app.rag.knowledge_version import get_current_knowledge_version


_SAFE = re.compile(r"[^a-zA-Z0-9._-]+")


def _safe_token(value: str, *, fallback: str = "na", max_len: int = 32) -> str:
    cleaned = _SAFE.sub("-", (value or "").strip())
    cleaned = cleaned.strip("-._") or fallback
    return cleaned[:max_len]


def resolve_git_sha(*, cwd: Path | None = None) -> str:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(cwd) if cwd else None,
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "nogit"
    if completed.returncode != 0:
        return "nogit"
    sha = (completed.stdout or "").strip()
    return sha or "nogit"


def build_report_envelope(
    payload: dict[str, Any],
    *,
    report_kind: str,
    profile: str | None = None,
) -> dict[str, Any]:
    """给报告打上 knowledge_version / git_sha，便于归档与对照。"""
    knowledge = get_current_knowledge_version()
    git_sha = resolve_git_sha()
    envelope = dict(payload)
    envelope["report_kind"] = report_kind
    if profile:
        envelope["profile"] = profile
    envelope["knowledge_version"] = {
        "version_id": knowledge.get("version_id"),
        "content_hash": knowledge.get("content_hash"),
        "embedding_model": knowledge.get("embedding_model"),
        "chunk_count": knowledge.get("chunk_count"),
        "ingested_at": knowledge.get("ingested_at"),
        "status": knowledge.get("status"),
        "source": knowledge.get("source"),
    }
    envelope["git_sha"] = git_sha
    if "generated_at" not in envelope:
        envelope["generated_at"] = datetime.now(timezone.utc).isoformat()
    return envelope


def archive_report(
    payload: dict[str, Any],
    *,
    report_kind: str,
    profile: str | None = None,
    last_path: Path | None = None,
) -> dict[str, Any]:
    """写 last（可选）+ history 归档，返回带 archive_path 的 envelope。"""
    ensure_reports_dir()
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)

    envelope = build_report_envelope(
        payload,
        report_kind=report_kind,
        profile=profile,
    )
    version_id = str(
        (envelope.get("knowledge_version") or {}).get("version_id") or "unknown"
    )
    git_sha = str(envelope.get("git_sha") or "nogit")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = "_".join(
        [
            stamp,
            _safe_token(report_kind, fallback="report"),
            _safe_token(profile or "na", fallback="na", max_len=16),
            _safe_token(version_id, fallback="unknown", max_len=16),
            _safe_token(git_sha, fallback="nogit", max_len=12),
        ]
    )
    archive_path = HISTORY_DIR / f"{filename}.json"
    archive_path.write_text(
        json.dumps(envelope, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    envelope["archive_path"] = str(archive_path)

    if last_path is not None:
        last_path.parent.mkdir(parents=True, exist_ok=True)
        last_path.write_text(
            json.dumps(envelope, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return envelope
