"""运维接口：摘要、知识版本列表、回滚。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.rag.knowledge_version import (
    list_knowledge_versions,
    read_version_record,
    rollback_to_version,
)
from app.services.eval_trend_service import build_eval_trend
from app.services.ops_summary_service import build_ops_summary


router = APIRouter(prefix="/ops", tags=["ops"])


class RollbackRequest(BaseModel):
    version_id: str | None = Field(
        default=None,
        description="目标版本；为空则回滚到上一 published（需有 chroma 快照）",
    )
    restore_snapshot: bool = Field(
        default=True,
        description="是否恢复向量快照（默认 true）",
    )


@router.get("/summary")
def get_ops_summary() -> dict[str, Any]:
    """只读运维摘要：知识版本、是否可发布、最近评测/趋势、近期版本。"""
    return build_ops_summary()


@router.get("/eval/trend")
def get_eval_trend(
    limit: int = 30,
    top1_drop_alert: float = 0.05,
    mrr_drop_alert: float = 0.05,
) -> dict[str, Any]:
    """评测 history 趋势：按时间点 / 知识版本汇总 Top1、MRR、延迟与漂移告警。"""
    safe_limit = max(1, min(int(limit or 30), 200))
    return build_eval_trend(
        limit=safe_limit,
        top1_drop_alert=float(top1_drop_alert),
        mrr_drop_alert=float(mrr_drop_alert),
    )


@router.get("/knowledge/versions")
def get_knowledge_versions(limit: int = 20) -> dict[str, Any]:
    """知识版本列表（新→旧）。"""
    safe_limit = max(1, min(int(limit or 20), 100))
    versions = list_knowledge_versions(limit=safe_limit)
    return {"count": len(versions), "versions": versions}


@router.get("/knowledge/versions/{version_id}")
def get_knowledge_version_detail(version_id: str) -> dict[str, Any]:
    record = read_version_record(version_id)
    if not record:
        raise HTTPException(status_code=404, detail=f"version not found: {version_id}")
    return record


@router.post("/knowledge/rollback")
def post_knowledge_rollback(body: RollbackRequest) -> dict[str, Any]:
    """回滚到指定/上一 published 版本，并恢复 chroma 快照。"""
    try:
        restored = rollback_to_version(
            body.version_id,
            restore_snapshot=bool(body.restore_snapshot),
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"快照恢复失败（若服务占用了 chroma 文件请先停服务）: {exc}",
        ) from exc
    return {
        "ok": True,
        "restored_version_id": restored.get("version_id"),
        "status": restored.get("status"),
        "has_chroma_snapshot": restored.get("has_chroma_snapshot"),
        "manifest": restored,
    }
