"""M2：context 治理、工具权限、HITL、steer。"""

from pathlib import Path
import sys
import threading
import time

from fastapi.testclient import TestClient


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.agent_loop import AgentLoop, ToolDef  # noqa: E402
from app.agents.context_policy import ContextPolicy  # noqa: E402
from app.agents.events import AgentEventType  # noqa: E402
from app.agents.tool_policy import ToolPermission, ToolPolicy, ToolRule  # noqa: E402
from app.api.main import app  # noqa: E402
from app.services.agent_session_service import AgentSessionRecorder  # noqa: E402

client = TestClient(app)


def test_context_policy_truncates_and_compacts(tmp_path) -> None:
    policy = ContextPolicy(
        observation_char_limit=120,
        soft_total_char_budget=80,
        keep_recent_full_messages=1,
        shorten_above_chars=20,
        message_count_trigger=100,
        message_count_target=40,
        enable_llm_summary=False,
        archive_dir=tmp_path,
        session_id="m2_ctx",
    )
    long_text = "景点介绍" * 200
    truncated = policy.truncate_observation(long_text)
    assert "L1 persisted" in truncated
    assert len(truncated) <= max(64, policy.observation_char_limit)
    assert len(truncated) < len(long_text)

    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {"role": "tool", "content": "旧工具结果" * 40},
        {"role": "tool", "content": "新工具结果最近一条"},
    ]
    compacted, changed = policy.compact_messages(messages)
    assert changed is True
    assert compacted[2]["content"].startswith("[L3 persisted")
    assert compacted[3]["content"] == "新工具结果最近一条"


def test_tool_policy_confirm_and_max_calls() -> None:
    policy = ToolPolicy.for_trip_planner()
    first = policy.decide("web_search", bootstrap=False)
    assert first.permission == ToolPermission.AUTO

    # HITL 仍可通过自定义规则启用
    confirm_policy = ToolPolicy(
        rules={
            "web_search": ToolRule(
                permission=ToolPermission.CONFIRM,
                max_calls=4,
            )
        }
    )
    confirm = confirm_policy.decide("web_search", bootstrap=False)
    assert confirm.permission == ToolPermission.CONFIRM
    bootstrap = confirm_policy.decide("web_search", bootstrap=True)
    assert bootstrap.permission == ToolPermission.AUTO

    for _ in range(2):
        policy.record_call("web_search")
    denied = policy.decide("web_search", bootstrap=False)
    assert denied.permission == ToolPermission.DENY

    for _ in range(2):
        policy.record_call("resolve_place_to_candidate")
    resolve_denied = policy.decide("resolve_place_to_candidate")
    assert resolve_denied.permission == ToolPermission.DENY


def test_agent_loop_denies_when_tool_limit_reached(monkeypatch) -> None:
    events = []
    policy = ToolPolicy.for_trip_planner()
    for _ in range(2):
        policy.record_call("web_search")

    def fake_chat(self, messages, tools=None):
        return {
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "function": {
                                    "name": "web_search",
                                    "arguments": '{"query":"天津"}',
                                },
                            },
                            {
                                "id": "c2",
                                "type": "function",
                                "function": {
                                    "name": "submit_result",
                                    "arguments": '{"ok":true}',
                                },
                            },
                        ],
                    },
                }
            ],
        }

    monkeypatch.setattr(AgentLoop, "_chat", fake_chat)
    loop = AgentLoop(
        api_key="k",
        base_url="http://example.test",
        model="m",
        timeout=5,
        on_event=events.append,
        tool_policy=policy,
    )
    tools = [
        ToolDef(
            name="web_search",
            description="search",
            parameters={"type": "object", "properties": {"query": {"type": "string"}}},
            handler=lambda query: query,
        ),
        ToolDef(
            name="submit_result",
            description="submit",
            parameters={"type": "object", "properties": {"ok": {"type": "boolean"}}},
            handler=lambda **kw: kw,
        ),
    ]
    result, _usage = loop.run(
        system_prompt="s",
        task_prompt="t",
        tools=tools,
        submit_tool_name="submit_result",
        max_iterations=2,
    )
    assert result == {"ok": True}
    assert any(event.type == AgentEventType.TOOL_DENIED for event in events)


def test_agent_loop_waits_for_hitl_confirm(monkeypatch) -> None:
    recorder = AgentSessionRecorder(
        kind="curated_planner",
        destination="大理",
        request_payload={"destination": "大理"},
    )

    def fake_chat(self, messages, tools=None):
        return {
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_web",
                                "type": "function",
                                "function": {
                                    "name": "web_search",
                                    "arguments": '{"query":"大理美食"}',
                                },
                            },
                            {
                                "id": "call_submit",
                                "type": "function",
                                "function": {
                                    "name": "submit_result",
                                    "arguments": '{"ok":true}',
                                },
                            },
                        ],
                    },
                }
            ],
        }

    monkeypatch.setattr(AgentLoop, "_chat", fake_chat)

    def approve_later():
        # 等 HITL 事件出现后批准
        for _ in range(100):
            if any(
                event.type == AgentEventType.TOOL_CONFIRM_REQUIRED
                for event in recorder.events
            ):
                client.post(
                    f"/trip/sessions/{recorder.session_id}/confirm_tool",
                    json={"tool_call_id": "call_web", "approved": True},
                )
                return
            time.sleep(0.05)

    def short_confirm(**kwargs):
        kwargs = dict(kwargs)
        kwargs["timeout_seconds"] = 5.0
        return recorder.request_tool_confirm(**kwargs)

    thread = threading.Thread(target=approve_later, daemon=True)
    thread.start()

    hitl_policy = ToolPolicy(
        rules={
            "web_search": ToolRule(permission=ToolPermission.CONFIRM, max_calls=4),
        }
    )
    loop = AgentLoop(
        api_key="k",
        base_url="http://example.test",
        model="m",
        timeout=5,
        on_event=recorder.emit,
        should_cancel=recorder.should_cancel,
        request_tool_confirm=short_confirm,
        tool_policy=hitl_policy,
    )
    tools = [
        ToolDef(
            name="web_search",
            description="search",
            parameters={"type": "object", "properties": {"query": {"type": "string"}}},
            handler=lambda query: f"result:{query}",
        ),
        ToolDef(
            name="submit_result",
            description="submit",
            parameters={"type": "object", "properties": {"ok": {"type": "boolean"}}},
            handler=lambda **kw: kw,
        ),
    ]
    result, _usage = loop.run(
        system_prompt="s",
        task_prompt="t",
        tools=tools,
        submit_tool_name="submit_result",
        max_iterations=2,
    )
    thread.join(timeout=3)
    assert result == {"ok": True}
    assert any(event.type == AgentEventType.TOOL_CONFIRM_REQUIRED for event in recorder.events)
    assert any(
        event.type == AgentEventType.TOOL_EXECUTION_END and event.tool_name == "web_search"
        for event in recorder.events
    )
    recorder.complete(trip_id="trip_hitl")


def test_steer_api_injects_into_running_session(monkeypatch) -> None:
    events = []
    recorder = AgentSessionRecorder(
        kind="curated_planner",
        destination="大理",
        request_payload={"destination": "大理"},
    )
    steers_seen = {"count": 0}

    def fake_chat(self, messages, tools=None):
        # 第二轮前应已注入 steer
        user_texts = [
            message.get("content", "")
            for message in messages
            if message.get("role") == "user"
        ]
        if any("中途纠偏" in text for text in user_texts):
            steers_seen["count"] += 1
        return {
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_submit",
                                "type": "function",
                                "function": {
                                    "name": "submit_result",
                                    "arguments": '{"ok":true}',
                                },
                            }
                        ],
                    },
                }
            ],
        }

    monkeypatch.setattr(AgentLoop, "_chat", fake_chat)

    # 运行前先注入 steer，确保第一轮 LLM 前被 drain
    response = client.post(
        f"/trip/sessions/{recorder.session_id}/steer",
        json={"message": "预算改为 2000"},
    )
    assert response.status_code == 200

    loop = AgentLoop(
        api_key="k",
        base_url="http://example.test",
        model="m",
        timeout=5,
        on_event=events.append,
        should_cancel=recorder.should_cancel,
        drain_steers=recorder.drain_steers,
        tool_policy=ToolPolicy.for_trip_planner(),
    )
    tools = [
        ToolDef(
            name="submit_result",
            description="submit",
            parameters={"type": "object", "properties": {"ok": {"type": "boolean"}}},
            handler=lambda **kw: kw,
        ),
    ]
    result, _usage = loop.run(
        system_prompt="s",
        task_prompt="t",
        tools=tools,
        submit_tool_name="submit_result",
        max_iterations=2,
    )
    assert result == {"ok": True}
    assert any(event.type == AgentEventType.STEER_RECEIVED for event in recorder.events)
    assert steers_seen["count"] >= 1
    recorder.complete(trip_id="trip_steer")
