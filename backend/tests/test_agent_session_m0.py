"""M0：agent session 与事件基线测试。"""

from pathlib import Path
import sys

from fastapi.testclient import TestClient


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.agent_loop import AgentLoop, ToolDef  # noqa: E402
from app.agents.events import AgentEventType  # noqa: E402
from app.api.main import app  # noqa: E402
from app.models.schemas import (  # noqa: E402
    BudgetBreakdown,
    Itinerary,
    TokenUsage,
)
from app.services.agent_session_service import (  # noqa: E402
    AgentSessionRecorder,
    get_agent_session,
)
import app.services.trip_service as trip_service  # noqa: E402

client = TestClient(app)


def test_agent_loop_emits_tool_and_submit_events(monkeypatch) -> None:
    """AgentLoop 应广播 turn / tool / submit 事件。"""
    events = []

    def fake_chat(self, messages, tools=None):
        return {
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "echo",
                                    "arguments": '{"text":"hi"}',
                                },
                            },
                            {
                                "id": "call_2",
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
    )
    tools = [
        ToolDef(
            name="echo",
            description="echo",
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string"}},
            },
            handler=lambda text: f"echo:{text}",
        ),
        ToolDef(
            name="submit_result",
            description="submit",
            parameters={"type": "object", "properties": {"ok": {"type": "boolean"}}},
            handler=lambda **kw: kw,
        ),
    ]
    result, usage = loop.run(
        system_prompt="sys",
        task_prompt="task",
        tools=tools,
        submit_tool_name="submit_result",
        max_iterations=3,
    )

    assert result == {"ok": True}
    assert usage["prompt_tokens"] == 10
    types = [event.type for event in events]
    assert AgentEventType.TURN_START in types
    assert AgentEventType.TOOL_EXECUTION_START in types
    assert AgentEventType.TOOL_EXECUTION_END in types
    assert AgentEventType.SUBMIT_ACCEPTED in types
    assert AgentEventType.TURN_END in types


def test_agent_session_recorder_persists_and_queryable() -> None:
    """session 落库后可通过 service / API 读取事件时间线。"""
    recorder = AgentSessionRecorder(
        kind="curated_planner",
        destination="大理",
        request_payload={"destination": "大理"},
    )
    from app.agents.events import AgentEvent

    recorder.emit(
        AgentEvent(
            type=AgentEventType.TOOL_EXECUTION_START,
            iteration=1,
            tool_name="search_travel_guide",
            args_summary="大理 美食",
        )
    )
    recorder.complete(
        trip_id="trip_dali_demo",
        token_usage={"prompt_tokens": 12, "completion_tokens": 4},
    )

    loaded = get_agent_session(recorder.session_id)
    assert loaded is not None
    assert loaded.status.value == "completed"
    assert loaded.trip_id == "trip_dali_demo"
    assert loaded.destination == "大理"
    assert loaded.iterations >= 1
    assert any(event.type == AgentEventType.SESSION_START for event in loaded.events)
    assert any(event.type == AgentEventType.SESSION_END for event in loaded.events)
    assert any(
        event.type == AgentEventType.TOOL_EXECUTION_START
        and event.tool_name == "search_travel_guide"
        for event in loaded.events
    )

    response = client.get(f"/trip/sessions/{recorder.session_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["session_id"] == recorder.session_id
    assert data["kind"] == "curated_planner"
    assert len(data["events"]) >= 3


def test_generate_trip_attaches_session_id(monkeypatch) -> None:
    """生成行程后 itinerary 应带 session_id，且 session 可查询。"""

    def fake_generate(request):
        return Itinerary(
            trip_id="trip_test_session",
            destination=request.destination,
            summary="测试行程",
            days=[],
            estimated_budget=0,
            budget_breakdown=BudgetBreakdown(),
            tips=[],
            source_notes=[],
            token_usage=TokenUsage(),
            session_id=None,
        )

    # 直接测 service 包装：用真实 recorder 路径，但 mock planner 主体
    def fake_with_session(request, recorder):
        itinerary = Itinerary(
            trip_id="trip_test_session",
            destination=request.destination,
            summary="测试行程",
            days=[],
            estimated_budget=0,
            budget_breakdown=BudgetBreakdown(),
            tips=[],
            source_notes=[],
            token_usage=TokenUsage(planner_prompt_tokens=1, planner_completion_tokens=1),
            session_id=recorder.session_id,
        )
        recorder.complete(
            trip_id=itinerary.trip_id,
            token_usage={"planner_prompt_tokens": 1, "planner_completion_tokens": 1},
        )
        return itinerary

    monkeypatch.setattr(
        trip_service,
        "_generate_trip_itinerary_with_session",
        fake_with_session,
    )

    from app.models.schemas import TripRequest

    itinerary = trip_service.generate_trip_itinerary(
        TripRequest(
            destination="大理",
            start_date="2026-04-10",
            end_date="2026-04-12",
            travelers=2,
            budget=3000,
        )
    )
    assert itinerary.session_id
    session = get_agent_session(itinerary.session_id)
    assert session is not None
    assert session.trip_id == "trip_test_session"
    assert session.status.value == "completed"


def test_get_unknown_session_returns_404() -> None:
    response = client.get("/trip/sessions/sess_does_not_exist")
    assert response.status_code == 404
