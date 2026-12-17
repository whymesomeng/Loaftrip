"""工具权限策略（M2）。

Harness 决定工具能否执行：auto / confirm / deny，以及次数上限。
对齐 Pi beforeToolCall 与 Deep Agents HITL middleware，但不引入框架。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ToolPermission(str, Enum):
    AUTO = "auto"
    CONFIRM = "confirm"
    DENY = "deny"


@dataclass
class ToolRule:
    permission: ToolPermission = ToolPermission.AUTO
    max_calls: int | None = None
    reason: str | None = None


@dataclass
class ToolPolicyDecision:
    permission: ToolPermission
    reason: str | None = None
    call_count: int = 0


@dataclass
class ToolPolicy:
    """按工具名配置权限与调用上限。"""

    default_rule: ToolRule = field(
        default_factory=lambda: ToolRule(permission=ToolPermission.AUTO)
    )
    rules: dict[str, ToolRule] = field(default_factory=dict)
    _call_counts: dict[str, int] = field(default_factory=dict)

    @classmethod
    def for_trip_planner(cls) -> "ToolPolicy":
        """旅行规划默认策略。

        web_search 默认 AUTO：bootstrap 已搜过一次，再卡 HITL 容易把免费模型
        逼进 resolve 空转。需要人工确认时把 permission 改回 CONFIRM 即可。
        """
        return cls(
            rules={
                "web_search": ToolRule(
                    permission=ToolPermission.AUTO,
                    max_calls=2,
                    reason="网页搜索次数已达上限；请基于已有结果 resolve 后 fact_check/submit",
                ),
                "search_travel_guide": ToolRule(permission=ToolPermission.AUTO),
                "get_weather_forecast": ToolRule(permission=ToolPermission.AUTO),
                "fact_check_itinerary": ToolRule(
                    permission=ToolPermission.AUTO,
                    max_calls=1,
                    reason="fact_check 次数已达上限；请立即 submit_dynamic_itinerary",
                ),
                "resolve_place_to_candidate": ToolRule(
                    permission=ToolPermission.AUTO,
                    max_calls=2,
                    reason=(
                        "resolve 次数已达上限；禁止再调用。"
                        "请立即 fact_check_itinerary，通过后 submit_dynamic_itinerary"
                    ),
                ),
                "check_spot_distances": ToolRule(permission=ToolPermission.AUTO),
                "submit_itinerary": ToolRule(permission=ToolPermission.AUTO),
                "submit_dynamic_itinerary": ToolRule(permission=ToolPermission.AUTO),
            }
        )

    def _rule_for(self, tool_name: str) -> ToolRule:
        return self.rules.get(tool_name, self.default_rule)

    def peek(self, tool_name: str) -> ToolPolicyDecision:
        rule = self._rule_for(tool_name)
        count = self._call_counts.get(tool_name, 0)
        if rule.max_calls is not None and count >= rule.max_calls:
            return ToolPolicyDecision(
                permission=ToolPermission.DENY,
                reason=(
                    rule.reason
                    or f"工具 `{tool_name}` 已达到上限 {rule.max_calls} 次"
                ),
                call_count=count,
            )
        return ToolPolicyDecision(
            permission=rule.permission,
            reason=rule.reason,
            call_count=count,
        )

    def record_call(self, tool_name: str) -> int:
        self._call_counts[tool_name] = self._call_counts.get(tool_name, 0) + 1
        return self._call_counts[tool_name]

    def decide(
        self,
        tool_name: str,
        *,
        bootstrap: bool = False,
    ) -> ToolPolicyDecision:
        """bootstrap 工具跳过 confirm，但仍受 max_calls 约束。"""
        decision = self.peek(tool_name)
        if bootstrap and decision.permission == ToolPermission.CONFIRM:
            return ToolPolicyDecision(
                permission=ToolPermission.AUTO,
                reason="bootstrap 阶段自动放行",
                call_count=decision.call_count,
            )
        return decision
