"""ReAct Agent Loop 核心引擎。

M0：事件广播
M1：取消
M2：context 治理 + tool 权限/HITL + steer
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from app.agents.context_policy import ContextPolicy
from app.agents.events import AgentEvent, AgentEventType, summarize_payload
from app.agents.tool_policy import ToolPermission, ToolPolicy
from app.config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_TIMEOUT_SECONDS

EventCallback = Callable[[AgentEvent], None]
SteerDrain = Callable[[], list[str]]
ToolConfirmFn = Callable[..., bool]


@dataclass
class ToolDef:
    """Agent 工具定义。"""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any] = field(repr=False)

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _make_submit_tool(name: str, description: str, schema: dict[str, Any]) -> ToolDef:
    return ToolDef(
        name=name,
        description=description,
        parameters=schema,
        handler=lambda **kw: kw,
    )


class AgentCancelled(Exception):
    """用户或上层请求取消当前 agent run。"""


class AgentLoop:
    """ReAct agent loop，基于 OpenAI tool calling。"""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: int | None = None,
        temperature: float = 0.3,
        on_event: EventCallback | None = None,
        should_cancel: Callable[[], bool] | None = None,
        context_policy: ContextPolicy | None = None,
        tool_policy: ToolPolicy | None = None,
        drain_steers: SteerDrain | None = None,
        request_tool_confirm: ToolConfirmFn | None = None,
        session_id: str | None = None,
    ):
        self.api_key = api_key or LLM_API_KEY
        self.base_url = (base_url or LLM_BASE_URL or "").rstrip("/")
        self.model = model or LLM_MODEL
        self.timeout = timeout or LLM_TIMEOUT_SECONDS
        self.temperature = temperature
        self.on_event = on_event
        self.should_cancel = should_cancel
        self.context_policy = context_policy or ContextPolicy()
        if session_id and not self.context_policy.session_id:
            self.context_policy.session_id = session_id
        self.tool_policy = tool_policy or ToolPolicy.for_trip_planner()
        self.drain_steers = drain_steers
        self.request_tool_confirm = request_tool_confirm

    def _emit(self, event: AgentEvent) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(event)
        except Exception as exc:
            print(f"[agent_loop] on_event 失败: {type(exc).__name__}: {exc}")

    def _cancelled(self, *, iteration: int | None = None) -> bool:
        if self.should_cancel is None or not self.should_cancel():
            return False
        print("[agent_loop] 收到取消请求，停止后续轮次。")
        self._emit(
            AgentEvent(
                type=AgentEventType.ERROR,
                iteration=iteration,
                reason="cancelled",
                data={"cancelled": True},
            )
        )
        return True

    def _apply_steers(
        self,
        messages: list[dict[str, Any]],
        *,
        iteration: int | None = None,
    ) -> None:
        if self.drain_steers is None:
            return
        steers = self.drain_steers()
        for text in steers:
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "【中途纠偏 / steer】请优先满足以下新要求，"
                        f"并在后续工具调用与最终提交中体现：{text}"
                    ),
                }
            )
            print(f"[agent_loop] 注入 steer: {text[:120]}")

    def _prepare_messages_for_llm(
        self,
        messages: list[dict[str, Any]],
        *,
        iteration: int | None = None,
    ) -> list[dict[str, Any]]:
        chars_before = self.context_policy.estimate_chars(messages)
        prepared, changed = self.context_policy.compact_messages(messages)
        if changed:
            layers = getattr(self.context_policy, "last_compact_layers", {}) or {}
            applied = [
                name
                for name, info in layers.items()
                if isinstance(info, dict) and info.get("applied")
            ]
            self._emit(
                AgentEvent(
                    type=AgentEventType.CONTEXT_COMPACTED,
                    iteration=iteration,
                    reason=(
                        "四层上下文压缩已执行："
                        + (",".join(applied) if applied else "unknown")
                    ),
                    data={
                        "chars_before": chars_before,
                        "chars_after": self.context_policy.estimate_chars(prepared),
                        "message_count_before": len(messages),
                        "message_count_after": len(prepared),
                        "layers": layers,
                    },
                )
            )
            # 同步回主 messages，避免下一轮又基于未压缩历史膨胀
            messages[:] = prepared
        return messages

    def _chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(
                f"{self.base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            return response.json()

    def _execute_tool(
        self,
        *,
        tool_map: dict[str, ToolDef],
        tool_name: str,
        tool_args: dict[str, Any],
        tool_call_id: str,
        iteration: int | None,
        bootstrap: bool = False,
    ) -> tuple[str, bool]:
        decision = self.tool_policy.decide(tool_name, bootstrap=bootstrap)
        args_summary = summarize_payload(tool_args)

        if decision.permission == ToolPermission.DENY:
            reason = decision.reason or f"工具 `{tool_name}` 被策略拒绝"
            self._emit(
                AgentEvent(
                    type=AgentEventType.TOOL_DENIED,
                    iteration=iteration,
                    tool_name=tool_name,
                    tool_call_id=tool_call_id,
                    args_summary=args_summary,
                    reason=reason,
                    data={"call_count": decision.call_count},
                )
            )
            return (
                f"工具执行被拒绝：{reason}\n"
                "下一步只能：fact_check_itinerary（如需）→ 提交工具。"
                "禁止再次调用被拒绝的工具。"
            ), False

        if decision.permission == ToolPermission.CONFIRM:
            approved = True
            if self.request_tool_confirm is not None:
                approved = self.request_tool_confirm(
                    tool_name=tool_name,
                    tool_call_id=tool_call_id,
                    args_summary=args_summary,
                    reason=decision.reason,
                    iteration=iteration,
                )
            if not approved:
                reason = decision.reason or "用户拒绝执行该工具"
                self._emit(
                    AgentEvent(
                        type=AgentEventType.TOOL_DENIED,
                        iteration=iteration,
                        tool_name=tool_name,
                        tool_call_id=tool_call_id,
                        args_summary=args_summary,
                        reason=reason,
                        data={"user_rejected": True},
                    )
                )
                return f"工具执行被用户拒绝：{reason}", False

        started = time.perf_counter()
        self._emit(
            AgentEvent(
                type=AgentEventType.TOOL_EXECUTION_START,
                iteration=iteration,
                tool_name=tool_name,
                tool_call_id=tool_call_id,
                args_summary=args_summary,
                data={"bootstrap": bootstrap} if bootstrap else {},
            )
        )
        tool = tool_map.get(tool_name)
        if tool is None:
            observation = f"错误：未知工具 '{tool_name}'"
            ok = False
        else:
            try:
                observation = str(tool.handler(**tool_args))
                ok = True
            except Exception as exc:
                observation = (
                    f"工具执行出错 ({tool_name}): {type(exc).__name__}: {exc}"
                )
                ok = False

        observation = self.context_policy.truncate_observation(observation)
        self.tool_policy.record_call(tool_name)
        latency_ms = (time.perf_counter() - started) * 1000
        self._emit(
            AgentEvent(
                type=AgentEventType.TOOL_EXECUTION_END,
                iteration=iteration,
                tool_name=tool_name,
                tool_call_id=tool_call_id,
                result_summary=summarize_payload(observation),
                ok=ok,
                latency_ms=round(latency_ms, 1),
                data={"bootstrap": bootstrap} if bootstrap else {},
            )
        )
        return observation, ok

    def run(
        self,
        system_prompt: str,
        task_prompt: str,
        tools: list[ToolDef],
        submit_tool_name: str = "submit_result",
        max_iterations: int = 8,
        submit_gate: Callable[[dict[str, Any]], str | None] | None = None,
        bootstrap_tool_calls: list[tuple[str, dict[str, Any]]] | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, int]]:
        total_usage = {"prompt_tokens": 0, "completion_tokens": 0}

        if not self.api_key or not self.base_url:
            print("[agent_loop] 缺少 API_KEY 或 BASE_URL，无法运行 agent loop。")
            self._emit(
                AgentEvent(
                    type=AgentEventType.ERROR,
                    reason="缺少 API_KEY 或 BASE_URL",
                )
            )
            return None, total_usage

        submit_tool = next((t for t in tools if t.name == submit_tool_name), None)
        all_tools = list(tools)
        if submit_tool is None:
            print(f"[agent_loop] 未找到 submit tool '{submit_tool_name}'，无法运行。")
            self._emit(
                AgentEvent(
                    type=AgentEventType.ERROR,
                    reason=f"未找到 submit tool '{submit_tool_name}'",
                )
            )
            return None, total_usage

        tool_map = {t.name: t for t in all_tools}
        disabled_tools: set[str] = set()

        def _active_tool_schemas(*, iteration: int) -> list[dict[str, Any]]:
            """按策略与阶段裁剪可见工具，逼近收尾。"""
            finish_phase = iteration >= max(1, max_iterations - 2)
            schemas: list[dict[str, Any]] = []
            for tool in all_tools:
                name = tool.name
                if name in disabled_tools:
                    continue
                if name != submit_tool_name:
                    decision = self.tool_policy.peek(name)
                    if decision.permission == ToolPermission.DENY:
                        disabled_tools.add(name)
                        continue
                if finish_phase and name in {
                    "web_search",
                    "resolve_place_to_candidate",
                    "search_travel_guide",
                }:
                    continue
                schemas.append(tool.to_openai_schema())
            # 至少保留 submit，避免裁空
            if not schemas:
                schemas = [submit_tool.to_openai_schema()]
            return schemas

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": task_prompt},
        ]

        if bootstrap_tool_calls:
            if self._cancelled(iteration=0):
                return None, total_usage
            from concurrent.futures import ThreadPoolExecutor, as_completed

            synthetic_calls: list[dict[str, Any]] = []
            bootstrap_results: list[tuple[str, str] | None] = [
                None for _ in bootstrap_tool_calls
            ]
            for index, (tool_name, tool_args) in enumerate(bootstrap_tool_calls):
                call_id = f"bootstrap_{index}"
                synthetic_calls.append(
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": tool_name,
                            "arguments": json.dumps(tool_args, ensure_ascii=False),
                        },
                    }
                )

            def _run_bootstrap(index: int, tool_name: str, tool_args: dict[str, Any]):
                call_id = f"bootstrap_{index}"
                observation, _ok = self._execute_tool(
                    tool_map=tool_map,
                    tool_name=tool_name,
                    tool_args=tool_args,
                    tool_call_id=call_id,
                    iteration=0,
                    bootstrap=True,
                )
                print(f"[agent_loop] bootstrap 执行工具: {tool_name}")
                return index, call_id, observation

            workers = min(4, max(1, len(bootstrap_tool_calls)))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [
                    executor.submit(_run_bootstrap, index, tool_name, tool_args)
                    for index, (tool_name, tool_args) in enumerate(bootstrap_tool_calls)
                ]
                for future in as_completed(futures):
                    if self._cancelled(iteration=0):
                        return None, total_usage
                    index, call_id, observation = future.result()
                    bootstrap_results[index] = (call_id, observation)

            messages.append(
                {
                    "role": "assistant",
                    "content": "先收集公开网页素材，再据此规划并做事实校验。",
                    "tool_calls": synthetic_calls,
                }
            )
            for item in bootstrap_results:
                if item is None:
                    continue
                call_id, observation = item
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": observation,
                    }
                )

        print(
            f"[agent_loop] 开始运行，model={self.model}，tools={[t.name for t in all_tools]}"
        )

        consecutive_same_tool = 0
        last_non_submit_tool: str | None = None
        finish_nudge_sent = False

        for iteration in range(1, max_iterations + 1):
            if self._cancelled(iteration=iteration):
                return None, total_usage

            self._apply_steers(messages, iteration=iteration)
            # 同一非 submit 工具连续空转：禁用该工具并强制进入校验/提交
            if consecutive_same_tool >= 2 and last_non_submit_tool:
                if last_non_submit_tool != submit_tool_name:
                    disabled_tools.add(last_non_submit_tool)
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"系统提示：已禁用 `{last_non_submit_tool}`（连续空转）。"
                            "现在必须调用 fact_check_itinerary（若有），"
                            f"通过后立刻调用 {submit_tool_name} 提交；"
                            "可用种子候选池 + 已 resolve 的 poi_id 凑齐行程。"
                        ),
                    }
                )
                consecutive_same_tool = 0
                last_non_submit_tool = None
            if not finish_nudge_sent and iteration >= max(1, max_iterations - 2):
                finish_nudge_sent = True
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "系统提示：迭代将尽。禁止再搜索或 resolve。"
                            "请基于已有候选立即 fact_check（如需要）并 "
                            f"{submit_tool_name}；不要返回纯文本。"
                        ),
                    }
                )
            llm_messages = self._prepare_messages_for_llm(
                messages,
                iteration=iteration,
            )
            active_schemas = _active_tool_schemas(iteration=iteration)

            self._emit(
                AgentEvent(
                    type=AgentEventType.TURN_START,
                    iteration=iteration,
                    data={
                        "model": self.model,
                        "tools": [s["function"]["name"] for s in active_schemas],
                    },
                )
            )
            try:
                data = self._chat(llm_messages, tools=active_schemas)
            except Exception as exc:
                print(
                    f"[agent_loop] 第 {iteration} 轮 LLM 调用失败: "
                    f"{type(exc).__name__}: {exc}"
                )
                self._emit(
                    AgentEvent(
                        type=AgentEventType.ERROR,
                        iteration=iteration,
                        reason=f"{type(exc).__name__}: {exc}",
                    )
                )
                return None, total_usage

            usage = data.get("usage", {})
            total_usage["prompt_tokens"] += usage.get("prompt_tokens", 0)
            total_usage["completion_tokens"] += usage.get("completion_tokens", 0)

            choice = data["choices"][0]
            msg = choice["message"]
            finish_reason = choice.get("finish_reason", "")
            messages.append(msg)

            tool_calls = msg.get("tool_calls") or []
            content = msg.get("content") or ""

            if not tool_calls:
                print(
                    f"[agent_loop] 第 {iteration} 轮：无工具调用，"
                    f"finish_reason={finish_reason}"
                )
                if content:
                    print(
                        "[agent_loop] 模型直接返回文本（未通过 submit tool 提交）。"
                    )
                self._emit(
                    AgentEvent(
                        type=AgentEventType.TURN_END,
                        iteration=iteration,
                        reason="no_tool_calls",
                        data={"finish_reason": finish_reason},
                    )
                )
                return None, total_usage

            print(
                f"[agent_loop] 第 {iteration} 轮：调用工具 "
                f"{[tc['function']['name'] for tc in tool_calls]}"
            )

            submit_rejected = False
            tool_names: list[str] = []
            for tc in tool_calls:
                if self._cancelled(iteration=iteration):
                    return None, total_usage
                # 工具执行间隙也吸收 steer，提升纠偏响应速度
                self._apply_steers(messages, iteration=iteration)

                fn = tc["function"]
                tool_name = fn["name"]
                tool_names.append(tool_name)
                try:
                    tool_args = (
                        json.loads(fn["arguments"]) if fn.get("arguments") else {}
                    )
                except json.JSONDecodeError:
                    tool_args = {}

                if tool_name == submit_tool_name:
                    reject_reason = submit_gate(tool_args) if submit_gate else None
                    if reject_reason:
                        print(
                            f"[agent_loop] submit 被门禁拒绝: {reject_reason[:200]}"
                        )
                        self._emit(
                            AgentEvent(
                                type=AgentEventType.SUBMIT_REJECTED,
                                iteration=iteration,
                                tool_name=tool_name,
                                tool_call_id=tc["id"],
                                reason=summarize_payload(reject_reason, limit=400),
                            )
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "content": (
                                    f"提交被拒绝：{reject_reason}\n"
                                    "请按要求继续调用工具修正后，再重新提交。"
                                ),
                            }
                        )
                        submit_rejected = True
                        continue

                    print(
                        f"[agent_loop] 收到 submit_result，agent loop 完成"
                        f"（{iteration} 轮）。"
                    )
                    print(
                        f"[agent_loop] token: prompt={total_usage['prompt_tokens']}, "
                        f"completion={total_usage['completion_tokens']}"
                    )
                    self._emit(
                        AgentEvent(
                            type=AgentEventType.SUBMIT_ACCEPTED,
                            iteration=iteration,
                            tool_name=tool_name,
                            tool_call_id=tc["id"],
                            args_summary=summarize_payload(tool_args),
                            data={"token_usage": total_usage},
                        )
                    )
                    self._emit(
                        AgentEvent(
                            type=AgentEventType.TURN_END,
                            iteration=iteration,
                            data={"tools": tool_names, "submitted": True},
                        )
                    )
                    return tool_args, total_usage

                observation, _ok = self._execute_tool(
                    tool_map=tool_map,
                    tool_name=tool_name,
                    tool_args=tool_args,
                    tool_call_id=tc["id"],
                    iteration=iteration,
                    bootstrap=False,
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": observation,
                    }
                )

            self._emit(
                AgentEvent(
                    type=AgentEventType.TURN_END,
                    iteration=iteration,
                    data={
                        "tools": tool_names,
                        "submit_rejected": submit_rejected,
                    },
                )
            )
            unique = {name for name in tool_names if name != submit_tool_name}
            if len(unique) == 1:
                only = next(iter(unique))
                if only == last_non_submit_tool:
                    consecutive_same_tool += 1
                else:
                    last_non_submit_tool = only
                    consecutive_same_tool = 1
            else:
                last_non_submit_tool = None
                consecutive_same_tool = 0
            if submit_rejected:
                continue

        print(f"[agent_loop] 达到最大迭代次数 {max_iterations}，未收到 submit_result。")
        self._emit(
            AgentEvent(
                type=AgentEventType.ERROR,
                iteration=max_iterations,
                reason=f"达到最大迭代次数 {max_iterations}",
            )
        )
        return None, total_usage
