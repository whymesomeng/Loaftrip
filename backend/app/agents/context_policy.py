"""四层上下文压缩（对齐 Claude / Pi 思路）。

L1 大数据默认落盘：超长 observation 先完整写盘，再返回截断文本 + 可恢复路径。
L2 消息数归档裁剪：达到触发上限才写完整历史并裁到目标条数（触发与目标分离）。
L3 字符预算缩短：超阈值时保留最近 N 条，逐条缩短更早长结果至约 80% 预算；替换前落盘。
L4 API 摘要：前三层后仍超预算，则调用 LLM 生成摘要替换中间段（替换前落盘）。
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app.config import (
    BACKEND_DIR,
    CONTEXT_ARCHIVE_DIR,
    CONTEXT_KEEP_HEAD_MESSAGES,
    CONTEXT_KEEP_RECENT_FULL,
    CONTEXT_LAYER3_TARGET_RATIO,
    CONTEXT_LLM_SUMMARY_ENABLED,
    CONTEXT_MESSAGE_COUNT_TARGET,
    CONTEXT_MESSAGE_COUNT_TRIGGER,
    CONTEXT_OBSERVATION_CHAR_LIMIT,
    CONTEXT_SHORTEN_ABOVE_CHARS,
    CONTEXT_SOFT_CHAR_BUDGET,
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MODEL,
    LLM_TIMEOUT_SECONDS,
)


SummarizeFn = Callable[[str], str]


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")


def _safe_copy_message(message: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(message, ensure_ascii=False, default=str))


@dataclass
class ContextPolicy:
    """消息上下文四层治理。"""

    # L1
    observation_char_limit: int = CONTEXT_OBSERVATION_CHAR_LIMIT
    # L2：触发阈值与目标分离
    message_count_trigger: int = CONTEXT_MESSAGE_COUNT_TRIGGER
    message_count_target: int = CONTEXT_MESSAGE_COUNT_TARGET
    keep_head_messages: int = CONTEXT_KEEP_HEAD_MESSAGES
    # L3
    soft_total_char_budget: int = CONTEXT_SOFT_CHAR_BUDGET
    layer3_target_ratio: float = CONTEXT_LAYER3_TARGET_RATIO
    keep_recent_full_messages: int = CONTEXT_KEEP_RECENT_FULL
    shorten_above_chars: int = CONTEXT_SHORTEN_ABOVE_CHARS
    # L4
    enable_llm_summary: bool = CONTEXT_LLM_SUMMARY_ENABLED
    summarize_fn: SummarizeFn | None = None

    archive_dir: Path = field(default_factory=lambda: Path(CONTEXT_ARCHIVE_DIR))
    session_id: str | None = None

    # 兼容旧字段
    keep_recent_tool_messages: int = 6

    def __post_init__(self) -> None:
        self.archive_dir = Path(self.archive_dir)
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        if self.message_count_target < self.keep_head_messages + 2:
            self.message_count_target = self.keep_head_messages + 2
        if self.message_count_trigger <= self.message_count_target:
            # 保证触发后有缓冲空间，避免每轮都归档
            self.message_count_trigger = self.message_count_target + 20

    def _session_dir(self) -> Path:
        sid = (self.session_id or "default").strip() or "default"
        path = self.archive_dir / sid
        path.mkdir(parents=True, exist_ok=True)
        return path

    def persist_blob(
        self,
        payload: Any,
        *,
        kind: str,
        meta: dict[str, Any] | None = None,
    ) -> str:
        """L1/L3/L4：完整内容落盘，返回可恢复相对/绝对路径字符串。"""
        stamp = _utc_stamp()
        file_id = uuid.uuid4().hex[:12]
        path = self._session_dir() / f"{kind}_{stamp}_{file_id}.json"
        record = {
            "kind": kind,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "session_id": self.session_id,
            "meta": meta or {},
            "payload": payload,
        }
        path.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        try:
            return str(path.relative_to(BACKEND_DIR))
        except ValueError:
            return str(path)

    def truncate_observation(self, observation: Any) -> str:
        """L1：超长工具结果默认落盘后再截断。"""
        text = observation if isinstance(observation, str) else str(observation)
        limit = max(64, self.observation_char_limit)
        if len(text) <= limit:
            return text

        archive_path = self.persist_blob(
            text,
            kind="observation",
            meta={"original_chars": len(text)},
        )
        # 路径可能很长：先占位，再按 limit 硬截断，保证不超过 observation_char_limit
        marker = f"\n…[L1 persisted chars={len(text)} path={archive_path}]…\n"
        if len(marker) >= limit:
            # 极端情况：只保留短标记 + 路径尾部
            short = f"[L1 persisted chars={len(text)} path=…{Path(archive_path).name}]"
            return short[:limit]

        remain = max(8, limit - len(marker))
        head = remain // 2
        tail = remain - head
        out = text[:head] + marker + text[-tail:]
        return out[:limit]

    def estimate_chars(self, messages: list[dict[str, Any]]) -> int:
        total = 0
        for message in messages:
            content = message.get("content")
            if isinstance(content, str):
                total += len(content)
            elif content is not None:
                total += len(str(content))
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                total += len(str(function.get("arguments") or ""))
        return total

    def _align_recent_start(self, messages: list[dict[str, Any]], start: int) -> int:
        """避免 recent 窗口从孤立 tool 消息开始。"""
        if start <= 0 or start >= len(messages):
            return max(0, start)
        if messages[start].get("role") == "tool":
            # 向前找到带 tool_calls 的 assistant
            idx = start - 1
            while idx >= 0:
                msg = messages[idx]
                if msg.get("role") == "assistant" and msg.get("tool_calls"):
                    return idx
                if msg.get("role") != "tool":
                    break
                idx -= 1
        return start

    def _layer2_archive_trim(
        self,
        messages: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
        """消息数达到触发上限：完整历史落盘，裁到目标条数。"""
        info: dict[str, Any] = {"applied": False}
        if len(messages) < self.message_count_trigger:
            return messages, False, info

        archive_path = self.persist_blob(
            [_safe_copy_message(item) for item in messages],
            kind="message_history",
            meta={
                "count_before": len(messages),
                "trigger": self.message_count_trigger,
                "target": self.message_count_target,
            },
        )

        head_n = min(self.keep_head_messages, len(messages))
        # 1 条归档标记 + head + recent = target
        recent_n = max(1, self.message_count_target - head_n - 1)
        recent_start = max(head_n, len(messages) - recent_n)
        recent_start = self._align_recent_start(messages, recent_start)

        removed = max(0, recent_start - head_n)
        marker = {
            "role": "user",
            "content": (
                f"[归档标记/L2] 已删除中间 {removed} 条消息；"
                f"完整历史已写入：{archive_path}。"
                f"（触发阈值={self.message_count_trigger}，"
                f"裁剪目标={self.message_count_target}）"
            ),
        }
        compacted = (
            [_safe_copy_message(m) for m in messages[:head_n]]
            + [marker]
            + [_safe_copy_message(m) for m in messages[recent_start:]]
        )
        info.update(
            {
                "applied": True,
                "removed": removed,
                "archive_path": archive_path,
                "count_before": len(messages),
                "count_after": len(compacted),
            }
        )
        return compacted, True, info

    def _is_already_placeholder(self, content: str) -> bool:
        return content.startswith("[L3 persisted") or content.startswith(
            "[L4 summary"
        ) or content.startswith("[归档标记")

    def _shorten_message_content(
        self,
        message: dict[str, Any],
        *,
        index: int,
    ) -> bool:
        """将单条消息长内容落盘后替换为占位；返回是否发生修改。"""
        content = message.get("content")
        if not isinstance(content, str):
            return False
        if len(content) <= self.shorten_above_chars:
            return False
        if self._is_already_placeholder(content):
            return False

        archive_path = self.persist_blob(
            _safe_copy_message(message),
            kind="message_shorten",
            meta={"index": index, "original_chars": len(content)},
        )
        preview = " ".join(content.split())
        if len(preview) > 80:
            preview = preview[:79] + "…"
        role = message.get("role") or "unknown"
        message["content"] = (
            f"[L3 persisted path={archive_path}] "
            f"role={role} 原长={len(content)} 预览：{preview}"
        )
        # 保留 tool_calls 结构，仅压缩旁白/结果
        return True

    def _layer3_shorten(
        self,
        messages: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
        """字符超预算：保留最近 N 条，从更早长消息逐条缩短到约 80% 预算。"""
        info: dict[str, Any] = {"applied": False, "shortened": 0}
        budget = self.soft_total_char_budget
        if self.estimate_chars(messages) <= budget:
            return messages, False, info

        # 目标不得超过预算本身；小预算单测场景也不能被硬地板抬到 1024
        target = min(budget, max(64, int(budget * self.layer3_target_ratio)))
        compacted = [_safe_copy_message(m) for m in messages]
        protect_from = max(0, len(compacted) - self.keep_recent_full_messages)
        changed = False

        # 从较早到较新逐条缩短（跳过受保护的最近 N 条）
        for index in range(0, protect_from):
            if self.estimate_chars(compacted) <= target:
                break
            if self._shorten_message_content(compacted[index], index=index):
                changed = True
                info["shortened"] += 1

        info["applied"] = changed
        info["chars_after"] = self.estimate_chars(compacted)
        info["target"] = target
        return compacted, changed, info

    def _default_llm_summarize(self, text: str) -> str:
        """L4 默认摘要：调用当前配置的 chat 模型。"""
        if not LLM_API_KEY or not LLM_BASE_URL:
            raise RuntimeError("缺少 LLM 配置，无法执行 L4 摘要")
        import httpx

        endpoint = f"{LLM_BASE_URL.rstrip('/')}/chat/completions"
        payload = {
            "model": LLM_MODEL,
            "temperature": 0.2,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是上下文压缩助手。将给定的对话/工具历史压缩成简洁中文摘要，"
                        "保留关键约束、目的地、已确认事实、未决问题与关键工具结论。"
                        "只输出摘要正文。"
                    ),
                },
                {"role": "user", "content": text[:24000]},
            ],
        }
        headers = {
            "Authorization": f"Bearer {LLM_API_KEY}",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=min(120, LLM_TIMEOUT_SECONDS or 60)) as client:
            response = client.post(endpoint, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        choices = data.get("choices") or []
        content = (
            ((choices[0].get("message") or {}).get("content") or "").strip()
            if choices
            else ""
        )
        if not content:
            raise RuntimeError("L4 摘要返回为空")
        return content

    def _layer4_llm_summary(
        self,
        messages: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
        """前三层后仍超预算：中间段 API 摘要。"""
        info: dict[str, Any] = {"applied": False}
        if not self.enable_llm_summary:
            return messages, False, info
        if self.estimate_chars(messages) <= self.soft_total_char_budget:
            return messages, False, info
        if len(messages) <= self.keep_head_messages + self.keep_recent_full_messages + 1:
            return messages, False, info

        head_n = min(self.keep_head_messages, len(messages))
        recent_n = min(self.keep_recent_full_messages, len(messages) - head_n)
        recent_start = len(messages) - recent_n
        middle = messages[head_n:recent_start]
        if not middle:
            return messages, False, info

        archive_path = self.persist_blob(
            [_safe_copy_message(item) for item in middle],
            kind="llm_summary_source",
            meta={"middle_count": len(middle)},
        )
        dump_text = json.dumps(middle, ensure_ascii=False, default=str)
        summarize = self.summarize_fn or self._default_llm_summarize
        try:
            summary = summarize(dump_text)
        except Exception as exc:
            info["error"] = f"{type(exc).__name__}: {exc}"
            # 失败则退化为硬截断占位，避免阻塞主链路
            summary = (
                f"（L4 摘要失败：{type(exc).__name__}）"
                f"已删除中间 {len(middle)} 条，完整内容见 {archive_path}"
            )

        marker = {
            "role": "user",
            "content": (
                f"[L4 summary path={archive_path}] "
                f"已将中间 {len(middle)} 条消息压缩为摘要：\n{summary}"
            ),
        }
        compacted = (
            [_safe_copy_message(m) for m in messages[:head_n]]
            + [marker]
            + [_safe_copy_message(m) for m in messages[recent_start:]]
        )
        info.update(
            {
                "applied": True,
                "archive_path": archive_path,
                "middle_count": len(middle),
                "chars_after": self.estimate_chars(compacted),
            }
        )
        return compacted, True, info

    def compact_messages(
        self,
        messages: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], bool]:
        """按 L2→L3→L4 顺序治理；返回 (新消息列表, 是否发生变化)。"""
        working = [_safe_copy_message(m) for m in messages]
        changed = False
        layers: dict[str, Any] = {}

        working, c2, info2 = self._layer2_archive_trim(working)
        layers["L2"] = info2
        changed = changed or c2

        working, c3, info3 = self._layer3_shorten(working)
        layers["L3"] = info3
        changed = changed or c3

        working, c4, info4 = self._layer4_llm_summary(working)
        layers["L4"] = info4
        changed = changed or c4

        # 把分层详情挂到最后一次变更标记上，供事件侧读取
        self.last_compact_layers = layers  # type: ignore[attr-defined]
        return working, changed
