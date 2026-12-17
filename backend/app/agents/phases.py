"""M3：轻量多角色阶段编排。

对齐 Deep Agents / Pi 的 subagent 思路，但不引入 LangGraph：
同一套 AgentLoop + ToolPolicy/HITL/steer，按 Research → Plan → Verify
切换 system prompt 与工具子集，Verify 失败有限次回环 Plan。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from app.agents.agent_loop import AgentLoop, ToolDef
from app.agents.events import AgentEvent, AgentEventType
from app.agents.tool_policy import ToolPolicy


class AgentPhase(str, Enum):
    RESEARCH = "research"
    PLAN = "plan"
    VERIFY = "verify"


EventCallback = Callable[[AgentEvent], None]
SteerDrain = Callable[[], list[str]]
ToolConfirmFn = Callable[..., bool]
CancelFn = Callable[[], bool]


@dataclass
class PhaseSpec:
    """单个阶段的运行配置。"""

    phase: AgentPhase
    system_prompt: str
    task_prompt: str
    tools: list[ToolDef]
    submit_tool_name: str
    max_iterations: int = 6
    submit_gate: Callable[[dict[str, Any]], str | None] | None = None
    bootstrap_tool_calls: list[tuple[str, dict[str, Any]]] | None = None
    tool_policy: ToolPolicy | None = None


@dataclass
class PhaseOutcome:
    phase: AgentPhase
    payload: dict[str, Any] | None
    token_usage: dict[str, int] = field(
        default_factory=lambda: {"prompt_tokens": 0, "completion_tokens": 0}
    )
    ok: bool = False
    reason: str | None = None


def _merge_usage(total: dict[str, int], part: dict[str, int]) -> None:
    total["prompt_tokens"] += int(part.get("prompt_tokens") or 0)
    total["completion_tokens"] += int(part.get("completion_tokens") or 0)


class MultiPhaseOrchestrator:
    """Research / Plan / Verify 轻编排器。"""

    def __init__(
        self,
        *,
        on_event: EventCallback | None = None,
        should_cancel: CancelFn | None = None,
        drain_steers: SteerDrain | None = None,
        request_tool_confirm: ToolConfirmFn | None = None,
        max_verify_retries: int = 2,
    ) -> None:
        self.on_event = on_event
        self.should_cancel = should_cancel
        self.drain_steers = drain_steers
        self.request_tool_confirm = request_tool_confirm
        self.max_verify_retries = max(0, max_verify_retries)

    def _emit(self, event: AgentEvent) -> None:
        if self.on_event is not None:
            self.on_event(event)

    def _cancelled(self) -> bool:
        return bool(self.should_cancel and self.should_cancel())

    def _run_phase(self, spec: PhaseSpec) -> PhaseOutcome:
        self._emit(
            AgentEvent(
                type=AgentEventType.PHASE_START,
                reason=f"进入 {spec.phase.value} 阶段",
                data={
                    "phase": spec.phase.value,
                    "tools": [tool.name for tool in spec.tools],
                    "submit_tool": spec.submit_tool_name,
                    "max_iterations": spec.max_iterations,
                },
            )
        )
        if self._cancelled():
            outcome = PhaseOutcome(
                phase=spec.phase,
                payload=None,
                ok=False,
                reason="cancelled",
            )
            self._emit(
                AgentEvent(
                    type=AgentEventType.PHASE_END,
                    reason="阶段取消",
                    ok=False,
                    data={"phase": spec.phase.value, "cancelled": True},
                )
            )
            return outcome

        loop = AgentLoop(
            on_event=self.on_event,
            should_cancel=self.should_cancel,
            drain_steers=self.drain_steers,
            request_tool_confirm=self.request_tool_confirm,
            tool_policy=spec.tool_policy,
        )
        started = time.perf_counter()
        payload, usage = loop.run(
            system_prompt=spec.system_prompt,
            task_prompt=spec.task_prompt,
            tools=spec.tools,
            submit_tool_name=spec.submit_tool_name,
            max_iterations=spec.max_iterations,
            submit_gate=spec.submit_gate,
            bootstrap_tool_calls=spec.bootstrap_tool_calls,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        ok = payload is not None
        outcome = PhaseOutcome(
            phase=spec.phase,
            payload=payload,
            token_usage=usage,
            ok=ok,
            reason=None if ok else "phase_submit_missing",
        )
        print(
            f"[phases] {spec.phase.value} "
            f"{'ok' if ok else 'fail'} elapsed={elapsed_ms}ms "
            f"tokens={usage.get('prompt_tokens', 0)}+{usage.get('completion_tokens', 0)}"
        )
        self._emit(
            AgentEvent(
                type=AgentEventType.PHASE_END,
                reason=("阶段完成" if ok else "阶段未提交有效结果"),
                ok=ok,
                data={
                    "phase": spec.phase.value,
                    "token_usage": usage,
                    "elapsed_ms": elapsed_ms,
                },
            )
        )
        return outcome

    def run_research_plan_verify(
        self,
        *,
        research: PhaseSpec,
        build_plan: Callable[[dict[str, Any] | None, str | None], PhaseSpec],
        build_verify: Callable[[dict[str, Any]], PhaseSpec],
        verify_passed: Callable[[dict[str, Any] | None], bool],
        extract_verify_feedback: Callable[[dict[str, Any] | None], str],
    ) -> tuple[dict[str, Any] | None, dict[str, int], dict[str, Any]]:
        """执行 Research → Plan ↔ Verify 闭环。

        Returns:
            (plan_payload, token_usage, meta)
        """
        total_usage = {"prompt_tokens": 0, "completion_tokens": 0}
        meta: dict[str, Any] = {
            "phases": [],
            "verify_retries": 0,
            "final_phase": None,
        }

        research_outcome = self._run_phase(research)
        _merge_usage(total_usage, research_outcome.token_usage)
        meta["phases"].append(
            {
                "phase": AgentPhase.RESEARCH.value,
                "ok": research_outcome.ok,
                "reason": research_outcome.reason,
            }
        )
        if self._cancelled():
            meta["final_phase"] = AgentPhase.RESEARCH.value
            return None, total_usage, meta

        research_payload = research_outcome.payload
        plan_feedback: str | None = None
        last_plan: dict[str, Any] | None = None

        for attempt in range(self.max_verify_retries + 1):
            plan_spec = build_plan(research_payload, plan_feedback)
            plan_outcome = self._run_phase(plan_spec)
            _merge_usage(total_usage, plan_outcome.token_usage)
            meta["phases"].append(
                {
                    "phase": AgentPhase.PLAN.value,
                    "ok": plan_outcome.ok,
                    "attempt": attempt + 1,
                    "reason": plan_outcome.reason,
                }
            )
            if self._cancelled() or not plan_outcome.ok or plan_outcome.payload is None:
                meta["final_phase"] = AgentPhase.PLAN.value
                return None, total_usage, meta

            last_plan = plan_outcome.payload
            verify_spec = build_verify(last_plan)
            verify_outcome = self._run_phase(verify_spec)
            _merge_usage(total_usage, verify_outcome.token_usage)
            passed = verify_passed(verify_outcome.payload)
            meta["phases"].append(
                {
                    "phase": AgentPhase.VERIFY.value,
                    "ok": passed,
                    "attempt": attempt + 1,
                    "reason": verify_outcome.reason,
                    "payload": verify_outcome.payload,
                }
            )
            if passed:
                meta["final_phase"] = AgentPhase.VERIFY.value
                meta["verify_passed"] = True
                return last_plan, total_usage, meta

            if attempt >= self.max_verify_retries:
                break

            plan_feedback = extract_verify_feedback(verify_outcome.payload)
            meta["verify_retries"] = attempt + 1
            self._emit(
                AgentEvent(
                    type=AgentEventType.VERIFY_RETRY,
                    reason=plan_feedback[:400] if plan_feedback else "校验未通过，回环重规划",
                    data={
                        "attempt": attempt + 1,
                        "max_retries": self.max_verify_retries,
                        "feedback": plan_feedback,
                    },
                )
            )

        # 回环耗尽：若结构稿仍在，交由上层决定是否软接受
        meta["final_phase"] = AgentPhase.VERIFY.value
        meta["verify_passed"] = False
        meta["exhausted_retries"] = True
        return last_plan, total_usage, meta
