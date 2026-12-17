"""Agent harness 事件模型（M0）。

对齐 Pi / Deep Agents 的「loop 向外发事件」思路：
模型只负责提出 tool_calls；harness 负责执行并广播可观测事件。
M1 的 SSE、M2 的 HITL/steer 都复用同一套事件类型。
"""

from __future__ import annotations

from enum import Enum
from time import time
from typing import Any

from pydantic import BaseModel, Field


class AgentEventType(str, Enum):
    """Agent run 生命周期事件。命名刻意贴近 Pi agent-core。"""

    SESSION_START = "session_start"
    TURN_START = "turn_start"
    TURN_END = "turn_end"
    TOOL_EXECUTION_START = "tool_execution_start"
    TOOL_EXECUTION_END = "tool_execution_end"
    SUBMIT_REJECTED = "submit_rejected"
    SUBMIT_ACCEPTED = "submit_accepted"
    ENRICH_PROGRESS = "enrich_progress"
    TOOL_CONFIRM_REQUIRED = "tool_confirm_required"
    TOOL_DENIED = "tool_denied"
    STEER_RECEIVED = "steer_received"
    CONTEXT_COMPACTED = "context_compacted"
    PHASE_START = "phase_start"
    PHASE_END = "phase_end"
    VERIFY_RETRY = "verify_retry"
    SESSION_END = "session_end"
    ERROR = "error"


class AgentEvent(BaseModel):
    """单条可序列化、可落库、可推送给前端的事件。"""

    type: AgentEventType
    timestamp: float = Field(default_factory=lambda: time())
    iteration: int | None = None
    tool_name: str | None = None
    tool_call_id: str | None = None
    args_summary: str | None = None
    result_summary: str | None = None
    ok: bool | None = None
    latency_ms: float | None = None
    reason: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


def summarize_payload(value: Any, *, limit: int = 240) -> str:
    """把工具参数/结果压成短摘要，避免把整段 observation 灌进事件流。"""
    text = value if isinstance(value, str) else str(value)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"
