"""知识版本：内容指纹、多版本清单、current 指针、向量快照回滚。

状态：
- computed：仅按磁盘计算，未入库
- ingested：已写入向量库，待 quality 门禁
- published：门禁通过，可作为线上版本（并保留 chroma 快照）
- gate_failed：门禁失败
- rolled_back：曾被回滚替换掉的当前版本标记（历史记录）
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import (
    BACKEND_DIR,
    CHROMA_COLLECTION_NAME,
    CHROMA_DB_DIR,
    EMBEDDING_MODEL,
)
from app.rag.guide_catalog import destination_for_guide


DATA_DIR = BACKEND_DIR / "data"
MANIFEST_PATH = BACKEND_DIR / "db" / "knowledge_version.json"
VERSIONS_DIR = BACKEND_DIR / "db" / "knowledge_versions"
SNAPSHOTS_DIR = BACKEND_DIR / "db" / "chroma_snapshots"
RETRIEVAL_RULES_PATH = BACKEND_DIR / "data" / "retrieval_rules.json"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def list_guide_files() -> list[Path]:
    return sorted(
        path
        for path in DATA_DIR.glob("*.md*")
        if path.is_file() and destination_for_guide(path.name) is not None
    )


def compute_content_fingerprint(
    *,
    embedding_model: str | None = None,
    guide_files: list[Path] | None = None,
) -> dict[str, Any]:
    """对攻略正文 + embedding 模型 + 检索规则做稳定指纹。"""
    model = embedding_model or EMBEDDING_MODEL
    files = guide_files if guide_files is not None else list_guide_files()
    file_rows: list[dict[str, str]] = []
    hasher = hashlib.sha256()
    hasher.update(f"embedding_model={model}\n".encode("utf-8"))
    hasher.update(f"collection={CHROMA_COLLECTION_NAME}\n".encode("utf-8"))

    for path in files:
        file_hash = _sha256_file(path)
        destination = destination_for_guide(path.name) or ""
        file_rows.append(
            {
                "name": path.name,
                "destination": destination,
                "sha256": file_hash,
            }
        )
        hasher.update(f"{path.name}|{destination}|{file_hash}\n".encode("utf-8"))

    rules_hash = ""
    if RETRIEVAL_RULES_PATH.is_file():
        rules_hash = _sha256_file(RETRIEVAL_RULES_PATH)
        hasher.update(f"retrieval_rules|{rules_hash}\n".encode("utf-8"))

    content_hash = hasher.hexdigest()
    version_id = content_hash[:12]
    return {
        "version_id": version_id,
        "content_hash": content_hash,
        "embedding_model": model,
        "collection_name": CHROMA_COLLECTION_NAME,
        "guide_files": file_rows,
        "guide_file_count": len(file_rows),
        "retrieval_rules_sha256": rules_hash,
    }


def version_record_path(version_id: str) -> Path:
    return VERSIONS_DIR / f"{version_id}.json"


def snapshot_dir_for(version_id: str) -> Path:
    return SNAPSHOTS_DIR / version_id


def has_chroma_snapshot(version_id: str) -> bool:
    target = snapshot_dir_for(version_id)
    return target.is_dir() and any(target.iterdir())


def build_manifest(
    *,
    chunk_count: int,
    embedding_model: str | None = None,
    ingested_at: str | None = None,
    status: str = "ingested",
) -> dict[str, Any]:
    """默认 status=ingested：已入库但尚未过 quality 门禁。"""
    fingerprint = compute_content_fingerprint(embedding_model=embedding_model)
    return {
        **fingerprint,
        "chunk_count": int(chunk_count),
        "ingested_at": ingested_at or datetime.now(timezone.utc).isoformat(),
        "status": status,
        "manifest_path": str(MANIFEST_PATH),
        "version_record_path": str(version_record_path(str(fingerprint["version_id"]))),
        "quality_gate": None,
        "has_chroma_snapshot": False,
        "snapshot_path": "",
    }


def save_version_record(manifest: dict[str, Any]) -> Path:
    version_id = str(manifest.get("version_id") or "").strip()
    if not version_id:
        raise ValueError("manifest 缺少 version_id")
    VERSIONS_DIR.mkdir(parents=True, exist_ok=True)
    target = version_record_path(version_id)
    payload = dict(manifest)
    payload["version_record_path"] = str(target)
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def write_manifest(manifest: dict[str, Any], path: Path | None = None) -> Path:
    """写 current 指针（完整清单）并同步落到 versions/{id}.json。"""
    target = path or MANIFEST_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    version_id = str(manifest.get("version_id") or "")
    if version_id:
        manifest = dict(manifest)
        manifest["version_record_path"] = str(version_record_path(version_id))
        save_version_record(manifest)
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def read_manifest(path: Path | None = None) -> dict[str, Any] | None:
    target = path or MANIFEST_PATH
    if not target.is_file():
        return None
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def read_version_record(version_id: str) -> dict[str, Any] | None:
    target = version_record_path(version_id)
    if not target.is_file():
        return None
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def list_knowledge_versions(*, limit: int = 50) -> list[dict[str, Any]]:
    """按更新时间倒序列出版本摘要。"""
    VERSIONS_DIR.mkdir(parents=True, exist_ok=True)
    current = read_manifest() or {}
    current_id = str(current.get("version_id") or "")
    rows: list[dict[str, Any]] = []
    for path in VERSIONS_DIR.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict) or not payload.get("version_id"):
            continue
        version_id = str(payload["version_id"])
        rows.append(
            {
                "version_id": version_id,
                "status": payload.get("status"),
                "embedding_model": payload.get("embedding_model"),
                "chunk_count": payload.get("chunk_count"),
                "ingested_at": payload.get("ingested_at"),
                "published_at": payload.get("published_at"),
                "updated_at": payload.get("updated_at"),
                "has_chroma_snapshot": bool(
                    payload.get("has_chroma_snapshot")
                )
                or has_chroma_snapshot(version_id),
                "is_current": version_id == current_id,
                "previous_published_version_id": payload.get(
                    "previous_published_version_id"
                ),
                "quality_gate": payload.get("quality_gate"),
            }
        )
    rows.sort(
        key=lambda item: str(
            item.get("updated_at")
            or item.get("published_at")
            or item.get("ingested_at")
            or ""
        ),
        reverse=True,
    )
    return rows[: max(1, int(limit))]


def get_current_knowledge_version() -> dict[str, Any]:
    """优先读 current 清单；没有则按磁盘内容计算。"""
    manifest = read_manifest()
    if manifest and manifest.get("version_id"):
        version_id = str(manifest["version_id"])
        return {
            "version_id": version_id,
            "content_hash": str(manifest.get("content_hash") or ""),
            "embedding_model": str(manifest.get("embedding_model") or EMBEDDING_MODEL),
            "chunk_count": int(manifest.get("chunk_count") or 0),
            "ingested_at": str(manifest.get("ingested_at") or ""),
            "status": str(manifest.get("status") or "ingested"),
            "quality_gate": manifest.get("quality_gate"),
            "published_at": str(manifest.get("published_at") or ""),
            "previous_published_version_id": manifest.get(
                "previous_published_version_id"
            ),
            "has_chroma_snapshot": bool(manifest.get("has_chroma_snapshot"))
            or has_chroma_snapshot(version_id),
            "source": "manifest",
        }
    fingerprint = compute_content_fingerprint()
    return {
        "version_id": str(fingerprint["version_id"]),
        "content_hash": str(fingerprint["content_hash"]),
        "embedding_model": str(fingerprint["embedding_model"]),
        "chunk_count": 0,
        "ingested_at": "",
        "status": "computed",
        "quality_gate": None,
        "published_at": "",
        "previous_published_version_id": None,
        "has_chroma_snapshot": False,
        "source": "computed",
    }


def publish_knowledge_version(*, chunk_count: int) -> dict[str, Any]:
    """ingest 成功后：写入候选清单（ingested），并登记到 versions/。"""
    previous = read_manifest() or {}
    # 确保上一版 published 已落历史（兼容旧单文件时代）
    if previous.get("version_id"):
        save_version_record(previous)

    manifest = build_manifest(chunk_count=chunk_count, status="ingested")
    if previous.get("status") == "published" and previous.get("version_id"):
        manifest["previous_published_version_id"] = previous.get("version_id")
        manifest["previous_published_at"] = previous.get("published_at") or previous.get(
            "ingested_at"
        )
    elif previous.get("previous_published_version_id"):
        manifest["previous_published_version_id"] = previous.get(
            "previous_published_version_id"
        )
        manifest["previous_published_at"] = previous.get("previous_published_at")
    write_manifest(manifest)
    return manifest


def snapshot_chroma(version_id: str) -> Path:
    """把当前 Chroma 目录快照到 snapshots/{version_id}。"""
    if not version_id:
        raise ValueError("version_id 不能为空")
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    target = snapshot_dir_for(version_id)
    if target.exists():
        shutil.rmtree(target)
    if not CHROMA_DB_DIR.exists():
        raise RuntimeError(f"Chroma 目录不存在: {CHROMA_DB_DIR}")
    shutil.copytree(CHROMA_DB_DIR, target)
    return target


def restore_chroma_snapshot(version_id: str) -> Path:
    """用 snapshots/{version_id} 覆盖当前 Chroma 目录。"""
    source = snapshot_dir_for(version_id)
    if not has_chroma_snapshot(version_id):
        raise RuntimeError(f"缺少可回滚快照: {source}")
    parent = CHROMA_DB_DIR.parent
    parent.mkdir(parents=True, exist_ok=True)
    tmp_target = parent / f".chroma_restore_{version_id}"
    if tmp_target.exists():
        shutil.rmtree(tmp_target)
    shutil.copytree(source, tmp_target)
    backup = parent / f".chroma_backup_before_rollback"
    if backup.exists():
        shutil.rmtree(backup)
    if CHROMA_DB_DIR.exists():
        CHROMA_DB_DIR.rename(backup)
    tmp_target.rename(CHROMA_DB_DIR)
    # 清理临时备份（保留会占盘；成功后删除）
    if backup.exists():
        shutil.rmtree(backup, ignore_errors=True)
    return CHROMA_DB_DIR


def apply_quality_gate_result(
    *,
    passed: bool,
    summary: dict[str, Any] | None = None,
    archive_path: str | None = None,
    profile: str = "quality",
    min_top1_rate: float | None = None,
    create_snapshot: bool = True,
) -> dict[str, Any]:
    """quality 结果：通过 → published（并快照），失败 → gate_failed。"""
    manifest = read_manifest()
    if not manifest:
        raise RuntimeError("缺少 knowledge_version 清单，请先完成 ingest")

    now = datetime.now(timezone.utc).isoformat()
    gate = {
        "passed": bool(passed),
        "profile": profile,
        "checked_at": now,
        "min_top1_rate": min_top1_rate,
        "archive_path": archive_path,
        "summary": {
            "top1_title_hit_rate": (summary or {}).get("top1_title_hit_rate"),
            "mrr": (summary or {}).get("mrr"),
            "cases": (summary or {}).get("cases"),
            "avg_latency_ms": (summary or {}).get("avg_latency_ms"),
        },
    }
    manifest["quality_gate"] = gate
    version_id = str(manifest.get("version_id") or "")
    if passed:
        manifest["status"] = "published"
        manifest["published_at"] = now
        if create_snapshot and version_id:
            snap = snapshot_chroma(version_id)
            manifest["has_chroma_snapshot"] = True
            manifest["snapshot_path"] = str(snap)
    else:
        manifest["status"] = "gate_failed"
        manifest["published_at"] = ""
    write_manifest(manifest)
    return manifest


def resolve_rollback_target(version_id: str | None = None) -> dict[str, Any]:
    """解析回滚目标：显式 id，或 current.previous_published，或最近带快照的 published。"""
    if version_id:
        record = read_version_record(version_id)
        if not record:
            raise RuntimeError(f"版本不存在: {version_id}")
        return record

    current = read_manifest() or {}
    previous_id = str(current.get("previous_published_version_id") or "").strip()
    if previous_id:
        record = read_version_record(previous_id)
        if record:
            return record

    for item in list_knowledge_versions(limit=100):
        if item.get("status") == "published" and item.get("has_chroma_snapshot"):
            if item.get("is_current"):
                continue
            record = read_version_record(str(item["version_id"]))
            if record:
                return record
    raise RuntimeError("没有可回滚的 published 版本（需要带 chroma 快照）")


def rollback_to_version(
    version_id: str | None = None,
    *,
    restore_snapshot: bool = True,
) -> dict[str, Any]:
    """回滚 current 到指定/上一 published 版本，并恢复向量快照。"""
    target = resolve_rollback_target(version_id)
    target_id = str(target.get("version_id") or "")
    if not target_id:
        raise RuntimeError("回滚目标缺少 version_id")
    if restore_snapshot and not has_chroma_snapshot(target_id):
        raise RuntimeError(
            f"版本 {target_id} 没有 chroma 快照，无法安全回滚向量库。"
            "仅当该版本曾成功 published 并完成快照后才可回滚。"
        )

    current = read_manifest()
    if current and current.get("version_id") and current.get("version_id") != target_id:
        replaced = dict(current)
        replaced["status"] = "rolled_back"
        replaced["rolled_back_at"] = datetime.now(timezone.utc).isoformat()
        replaced["rolled_back_to"] = target_id
        save_version_record(replaced)

    if restore_snapshot:
        restore_chroma_snapshot(target_id)
        from app.rag.vector_db import reset_bm25_index

        reset_bm25_index()

    restored = dict(target)
    restored["status"] = "published"
    restored["has_chroma_snapshot"] = has_chroma_snapshot(target_id)
    restored["snapshot_path"] = str(snapshot_dir_for(target_id))
    restored["restored_at"] = datetime.now(timezone.utc).isoformat()
    # 回滚后的 previous 指向被替换前的 published（若有）
    if current and current.get("status") == "published" and current.get("version_id"):
        restored["previous_published_version_id"] = current.get("version_id")
    write_manifest(restored)
    return restored


def is_publish_ready(manifest: dict[str, Any] | None = None) -> bool:
    payload = manifest if manifest is not None else read_manifest()
    return bool(payload) and str(payload.get("status") or "") == "published"
