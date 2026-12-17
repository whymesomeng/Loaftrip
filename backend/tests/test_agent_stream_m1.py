"""M1：SSE 事件流与取消。"""

from pathlib import Path
import json
import sys

from fastapi.testclient import TestClient


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.agent_loop import AgentLoop, ToolDef  # noqa: E402
from app.agents.events import AgentEventType  # noqa: E402
from app.api.main import app  # noqa: E402
import app.api.routes.trip as trip_route  # noqa: E402
from app.models.schemas import (  # noqa: E402
    BudgetBreakdown,
    Itinerary,
    TokenUsage,
    TripRequest,
)
from app.services.agent_session_service import (  # noqa: E402
    AgentSessionRecorder,
    get_agent_session,
    request_session_cancel,
)
from app.services.city_registry_service import (  # noqa: E402
    CityCoverageTier,
    CityKnowledgeStatus,
)
from app.services.city_resolver_service import CityResolutionResult  # noqa: E402
from app.services.trip_service import AgentRunCancelled  # noqa: E402
import app.services.trip_service as trip_service  # noqa: E402

client = TestClient(app)


def _curated_resolution(destination: str = "大理") -> CityResolutionResult:
    return CityResolutionResult(
        requested_city=destination,
        city=destination,
        tier=CityCoverageTier.CURATED,
        knowledge_status=CityKnowledgeStatus.READY,
        source_type="local_knowledge",
        adcode="532901",
        administrative_level="city",
        latitude=25.6,
        longitude=100.2,
        resolution_reason="curated",
    )


def test_agent_loop_stops_when_cancelled(monkeypatch) -> None:
    events = []
    cancelled = {"value": False}

    def fake_chat(self, messages, tools=None):
        # 第一轮开始后外部取消，第二轮前应退出
        cancelled["value"] = True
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
                                    "name": "echo",
                                    "arguments": '{"text":"x"}',
                                },
                            }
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
        should_cancel=lambda: cancelled["value"],
    )
    tools = [
        ToolDef(
            name="echo",
            description="echo",
            parameters={"type": "object", "properties": {"text": {"type": "string"}}},
            handler=lambda text: text,
        ),
        ToolDef(
            name="submit_result",
            description="submit",
            parameters={"type": "object", "properties": {}},
            handler=lambda **kw: kw,
        ),
    ]
    # 第一轮 turn_start 前 cancelled=False；fake_chat 内置为 True；
    # 工具执行前会再检查并取消。
    result, _usage = loop.run(
        system_prompt="s",
        task_prompt="t",
        tools=tools,
        submit_tool_name="submit_result",
        max_iterations=3,
    )
    assert result is None
    assert any(
        event.type == AgentEventType.ERROR and event.reason == "cancelled"
        for event in events
    )


def test_generate_stream_emits_meta_events_and_itinerary(monkeypatch) -> None:
    monkeypatch.setattr(
        trip_route,
        "resolve_city",
        lambda destination: _curated_resolution(destination),
    )

    def fake_generate(request, recorder=None):
        assert recorder is not None
        from app.agents.events import AgentEvent

        recorder.emit(
            AgentEvent(
                type=AgentEventType.TOOL_EXECUTION_START,
                iteration=1,
                tool_name="search_travel_guide",
                args_summary="大理",
            )
        )
        itinerary = Itinerary(
            trip_id="trip_stream_demo",
            destination=request.destination,
            summary="流式测试行程",
            days=[],
            estimated_budget=0,
            budget_breakdown=BudgetBreakdown(),
            tips=[],
            source_notes=["stream"],
            token_usage=TokenUsage(),
            session_id=recorder.session_id,
        )
        recorder.complete(trip_id=itinerary.trip_id, token_usage={"prompt_tokens": 1})
        return itinerary

    monkeypatch.setattr(trip_route, "generate_trip_itinerary", fake_generate)

    with client.stream(
        "POST",
        "/trip/generate/stream",
        json={
            "destination": "大理",
            "start_date": "2026-04-10",
            "end_date": "2026-04-12",
            "travelers": 2,
            "budget": 3000,
            "preferences": ["美食"],
            "dietary_preferences": [],
        },
    ) as response:
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        payloads = []
        for line in response.iter_lines():
            if not line:
                continue
            if line.startswith("data:"):
                payloads.append(json.loads(line[5:].strip()))

    channels = [item["channel"] for item in payloads]
    assert "meta" in channels
    assert "agent_event" in channels
    assert "itinerary" in channels
    assert "done" in channels
    itinerary_msg = next(item for item in payloads if item["channel"] == "itinerary")
    assert itinerary_msg["itinerary"]["trip_id"] == "trip_stream_demo"
    session_id = next(item for item in payloads if item["channel"] == "meta")["session_id"]
    saved = get_agent_session(session_id)
    assert saved is not None
    assert saved.status.value == "completed"


def test_cancel_endpoint_sets_flag() -> None:
    recorder = AgentSessionRecorder(
        kind="curated_planner",
        destination="大理",
        request_payload={"destination": "大理"},
    )
    assert recorder.should_cancel() is False
    response = client.post(f"/trip/sessions/{recorder.session_id}/cancel")
    assert response.status_code == 200
    assert response.json()["cancel_requested"] is True
    assert recorder.should_cancel() is True
    assert request_session_cancel(recorder.session_id) is True


def test_generate_trip_itinerary_raises_on_cancel(monkeypatch) -> None:
    recorder = AgentSessionRecorder(
        kind="curated_planner",
        destination="大理",
        request_payload={"destination": "大理"},
        auto_start=True,
    )

    def fake_draft(*args, **kwargs):
        request_session_cancel(recorder.session_id)
        return None, {"prompt_tokens": 0, "completion_tokens": 0}, []

    monkeypatch.setattr(trip_service, "generate_planner_draft", fake_draft)
    try:
        trip_service.generate_trip_itinerary(
            TripRequest(
                destination="大理",
                start_date="2026-04-10",
                end_date="2026-04-12",
                travelers=2,
                budget=3000,
            ),
            recorder=recorder,
        )
        assert False, "expected AgentRunCancelled"
    except AgentRunCancelled:
        assert recorder.status.value == "cancelled"
