from pathlib import Path
import json
import sys
from types import ModuleType


# 允许测试文件直接导入 backend/app 下的模块。
CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.agents.trip_planner_agent as trip_planner_agent  # noqa: E402
from app.models.schemas import (  # noqa: E402
    BudgetBreakdown,
    DayPlan,
    Itinerary,
    MealItem,
    SpotItem,
    TripEditRequest,
    TripRequest,
)
from app.services.place_candidate_service import (  # noqa: E402
    CityCandidatePool,
    PlaceCandidate,
    PlaceCandidateCategory,
)


def build_trip_request() -> TripRequest:
    """构造一个合法的 TripRequest，供 agent 测试复用。"""
    return TripRequest(
        destination="大理",
        start_date="2026-04-10",
        end_date="2026-04-12",
        travelers=2,
        budget=3200,
        preferences=["自然风景", "拍照", "美食"],
        pace="轻松",
        dietary_preferences=["少辣"],
        hotel_level="舒适型",
        special_notes="不想太早起床，希望安排一个适合看日落的地点",
    )


def build_planner_draft(day_count: int) -> trip_planner_agent.PlannerDraft:
    """构造一个假的 PlannerDraft，模拟 LLM 正常返回。"""
    return trip_planner_agent.PlannerDraft(
        summary="这是一份适合轻松游玩的大理行程草稿。",
        tips=["早晚温差较大，建议带薄外套。"],
        days=[
            trip_planner_agent.PlannerDayDraft(
                day_index=index + 1,
                theme=f"第 {index + 1} 天主题",
                spot_name=f"景点 {index + 1}",
                spot_description=f"推荐景点 {index + 1} 的原因。",
                meal_name=f"餐厅 {index + 1}",
                meal_notes=f"餐饮说明 {index + 1}",
                daily_note=f"当天备注 {index + 1}",
            )
            for index in range(day_count)
        ],
    )


def build_dynamic_candidate_pool() -> CityCandidatePool:
    """构造动态 Planner 使用的真实 POI 候选结构。"""
    candidates = {}
    for category in PlaceCandidateCategory:
        candidates[category] = [
            PlaceCandidate(
                poi_id=f"{category.value}_{index}",
                name=f"上海{category.value}地点{index}",
                category=category,
                address=f"上海市测试路{index}号",
                city="上海市",
                district="黄浦区",
                type_name=f"测试{category.value}类型",
                latitude=31.2 + index / 1000,
                longitude=121.4 + index / 1000,
                image_url=None,
            )
            for index in range(1, 4)
        ]
    return CityCandidatePool(
        city="上海",
        adcode="310000",
        candidates=candidates,
        minimum_counts={category: 1 for category in PlaceCandidateCategory},
    )


def install_fake_langchain_openai(monkeypatch, result: trip_planner_agent.PlannerDraft) -> tuple[type, type]:
    """往 sys.modules 注入假的 langchain_openai 模块，并返回两个假类。"""

    class FakeResponse:
        def __init__(self, content):
            self.content = content
            self.response_metadata = {
                "token_usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 50,
                    "total_tokens": 150,
                }
            }

    class FakeChatOpenAI:
        last_init_kwargs = None
        last_messages = None

        def __init__(self, **kwargs):
            FakeChatOpenAI.last_init_kwargs = kwargs

        def invoke(self, messages):
            FakeChatOpenAI.last_messages = messages
            return FakeResponse(result.model_dump_json())

    fake_module = ModuleType("langchain_openai")
    fake_module.ChatOpenAI = FakeChatOpenAI
    monkeypatch.setitem(sys.modules, "langchain_openai", fake_module)

    return FakeChatOpenAI, FakeResponse


def test_collect_trip_context_calls_rag_tool_with_expected_arguments(monkeypatch) -> None:
    """测试 collect_trip_context 会把参数正确传给 rag_tool。"""
    captured = {}

    def fake_get_destination_guide_context(destination, preferences, pace, special_notes, top_k):
        captured["destination"] = destination
        captured["preferences"] = preferences
        captured["pace"] = pace
        captured["special_notes"] = special_notes
        captured["top_k"] = top_k
        return (
            ["攻略片段 1", "攻略片段 2"],
            {"prompt_tokens": 0, "completion_tokens": 0},
            {"prompt_tokens": 0, "completion_tokens": 0},
            {"prompt_tokens": 0, "completion_tokens": 0},
        )

    monkeypatch.setattr(
        trip_planner_agent,
        "get_destination_guide_context",
        fake_get_destination_guide_context,
    )

    results, _, _, _ = trip_planner_agent.collect_trip_context(
        "大理",
        ["美食", "拍照"],
        pace="轻松",
        special_notes="想看日落，不想早起",
    )

    assert results == ["攻略片段 1", "攻略片段 2"]
    assert captured == {
        "destination": "大理",
        "preferences": ["美食", "拍照"],
        "pace": "轻松",
        "special_notes": "想看日落，不想早起",
        "top_k": 5,
    }


class FakeAgentLoop:
    """把 AgentLoop 替成可控桩，便于测 planner 编排与事件透传。"""

    last_kwargs = None
    last_run_kwargs = None
    result_dict = None
    usage = {"prompt_tokens": 100, "completion_tokens": 50}
    run_history: list = []

    def __init__(self, **kwargs):
        FakeAgentLoop.last_kwargs = kwargs

    def run(self, **kwargs):
        FakeAgentLoop.last_run_kwargs = kwargs
        FakeAgentLoop.run_history.append(dict(kwargs))
        on_event = FakeAgentLoop.last_kwargs.get("on_event")
        if on_event is not None:
            from app.agents.events import AgentEvent, AgentEventType

            on_event(AgentEvent(type=AgentEventType.TURN_START, iteration=1))

        submit = kwargs.get("submit_tool_name")
        # M3 多阶段：按 submit 工具返回对应 payload
        if submit == "submit_research_brief":
            return {
                "findings_summary": "mock research",
                "place_hints": [{"name": "外滩", "category": "spot"}],
                "notes": "ok",
            }, dict(FakeAgentLoop.usage)
        if submit == "submit_verify_result":
            return {
                "passed": True,
                "issues": [],
                "feedback_for_plan": "",
            }, dict(FakeAgentLoop.usage)
        return FakeAgentLoop.result_dict, dict(FakeAgentLoop.usage)


def _patch_agent_loop(monkeypatch, fake=FakeAgentLoop) -> None:
    monkeypatch.setattr("app.agents.agent_loop.AgentLoop", fake)
    monkeypatch.setattr("app.agents.phases.AgentLoop", fake)


def test_generate_planner_draft_returns_none_when_api_key_is_missing(monkeypatch) -> None:
    """测试没有配置 LLM_API_KEY 时会直接返回 None。"""
    monkeypatch.setattr(trip_planner_agent, "LLM_API_KEY", "")

    result, usage, contexts = trip_planner_agent.generate_planner_draft(
        request=build_trip_request(),
        rag_contexts=["大理古城适合慢游。"],
        day_count=3,
    )

    assert result is None
    assert usage == {"prompt_tokens": 0, "completion_tokens": 0}
    assert contexts == ["大理古城适合慢游。"]


def test_generate_planner_draft_returns_structured_result_with_mock_agent(monkeypatch) -> None:
    """测试 ReAct agent loop 提交结果后能解析为 PlannerDraft。"""
    monkeypatch.setattr(trip_planner_agent, "LLM_API_KEY", "test-key")
    expected_result = build_planner_draft(day_count=3)
    FakeAgentLoop.result_dict = expected_result.model_dump(mode="json")
    FakeAgentLoop.usage = {"prompt_tokens": 100, "completion_tokens": 50}
    FakeAgentLoop.run_history = []
    _patch_agent_loop(monkeypatch)

    events = []
    result, usage, contexts = trip_planner_agent.generate_planner_draft(
        request=build_trip_request(),
        rag_contexts=["大理古城适合傍晚散步。"],
        day_count=3,
        on_event=events.append,
    )

    assert result == expected_result
    assert usage["prompt_tokens"] == 100
    assert usage["completion_tokens"] == 50
    assert contexts == ["大理古城适合傍晚散步。"]
    assert FakeAgentLoop.last_kwargs.get("on_event") is not None
    assert FakeAgentLoop.last_run_kwargs["submit_tool_name"] == "submit_itinerary"
    assert any(event.type.value == "turn_start" for event in events)


def test_generate_planner_draft_builds_prompt_with_request_and_rag_context(monkeypatch) -> None:
    """测试 prompt 中包含用户请求信息和本地攻略上下文。"""
    monkeypatch.setattr(trip_planner_agent, "LLM_API_KEY", "test-key")
    expected_result = build_planner_draft(day_count=3)
    FakeAgentLoop.result_dict = expected_result.model_dump(mode="json")
    FakeAgentLoop.run_history = []
    _patch_agent_loop(monkeypatch)

    trip_planner_agent.generate_planner_draft(
        request=build_trip_request(),
        rag_contexts=["大理古城适合傍晚散步。", "洱海生态廊道适合骑行。"],
        day_count=3,
    )

    run_kwargs = FakeAgentLoop.last_run_kwargs
    assert run_kwargs is not None
    assert "旅行规划助手" in run_kwargs["system_prompt"]
    assert "目的地：大理" in run_kwargs["task_prompt"]
    assert "偏好：自然风景、拍照、美食" in run_kwargs["task_prompt"]
    assert "大理古城适合傍晚散步。" in run_kwargs["task_prompt"]
    assert "洱海生态廊道适合骑行。" in run_kwargs["task_prompt"]


def test_generate_planner_draft_returns_none_when_day_count_mismatches(monkeypatch) -> None:
    """测试当 LLM 返回的天数不符合预期时，会回退为 None。"""
    monkeypatch.setattr(trip_planner_agent, "LLM_API_KEY", "test-key")
    wrong_result = build_planner_draft(day_count=2)
    FakeAgentLoop.result_dict = wrong_result.model_dump(mode="json")
    FakeAgentLoop.run_history = []
    _patch_agent_loop(monkeypatch)

    result, usage, _contexts = trip_planner_agent.generate_planner_draft(
        request=build_trip_request(),
        rag_contexts=["大理古城适合傍晚散步。"],
        day_count=3,
    )

    assert result is None
    assert usage["prompt_tokens"] == 100


def test_generate_dynamic_planner_draft_uses_poi_id_candidates(monkeypatch) -> None:
    """动态 Planner 提示词应提供真实候选，并解析只含 POI ID 的草稿。"""
    monkeypatch.setattr(trip_planner_agent, "LLM_API_KEY", "test-key")
    expected_result = trip_planner_agent.DynamicPlannerDraft(
        summary="上海三日动态方案",
        tips=["提前确认开放时间。"],
        hotel_poi_id="hotel_1",
        days=[
            trip_planner_agent.DynamicPlannerDayDraft(
                day_index=index,
                theme=f"主题{index}",
                spot_poi_id=f"spot_{index}",
                spot_reason=f"理由{index}",
                meal_poi_id=f"meal_{index}",
                meal_notes=f"餐饮说明{index}",
                daily_note=f"日程说明{index}",
            )
            for index in range(1, 4)
        ],
    )
    FakeAgentLoop.result_dict = expected_result.model_dump(mode="json")
    FakeAgentLoop.usage = {"prompt_tokens": 100, "completion_tokens": 50}
    FakeAgentLoop.run_history = []
    _patch_agent_loop(monkeypatch)
    request = build_trip_request().model_copy(update={"destination": "上海"})

    # 跳过高德扩展，避免单测依赖外网
    monkeypatch.setattr(
        "app.services.place_candidate_service.expand_spot_candidates_via_amap",
        lambda pool: 0,
    )

    result, usage = trip_planner_agent.generate_dynamic_planner_draft(
        request=request,
        candidate_pool=build_dynamic_candidate_pool(),
        day_count=3,
    )

    assert result == expected_result
    # Research + Plan + Verify 各计一次 token
    assert usage["prompt_tokens"] == 300
    assert usage["completion_tokens"] == 150
    submits = [item["submit_tool_name"] for item in FakeAgentLoop.run_history]
    assert submits == [
        "submit_research_brief",
        "submit_dynamic_itinerary",
        "submit_verify_result",
    ]
    plan_run = next(
        item
        for item in FakeAgentLoop.run_history
        if item["submit_tool_name"] == "submit_dynamic_itinerary"
    )
    assert "spot_1" in plan_run["task_prompt"]
    assert "hotel_1" in plan_run["task_prompt"]
    assert "禁止编造 poi_id" in plan_run["system_prompt"]
    assert "Plan 角色" in plan_run["system_prompt"]


def test_generate_dynamic_planner_draft_returns_none_without_api_key(monkeypatch) -> None:
    """没有模型配置时，动态 Planner 应交由服务层执行真实候选降级。"""
    monkeypatch.setattr(trip_planner_agent, "LLM_API_KEY", "")

    result, usage = trip_planner_agent.generate_dynamic_planner_draft(
        request=build_trip_request().model_copy(update={"destination": "上海"}),
        candidate_pool=build_dynamic_candidate_pool(),
        day_count=3,
    )

    assert result is None
    assert usage == {"prompt_tokens": 0, "completion_tokens": 0}


def test_generate_day_edit_draft_accepts_nested_day_shape(monkeypatch) -> None:
    """测试单日编辑结果即使返回 DayPlan 风格结构，也能被兼容解析。"""

    class FakeResponse:
        def __init__(self, content):
            self.content = content
            self.response_metadata = {
                "token_usage": {
                    "prompt_tokens": 80,
                    "completion_tokens": 30,
                    "total_tokens": 110,
                }
            }

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def invoke(self, messages):
            return FakeResponse(
                json.dumps(
                    {
                        "theme": "更轻松的喜洲慢游",
                        "spots": [
                            {
                                "name": "双廊古镇",
                                "description": "更适合看海、发呆和看日落。",
                            }
                        ],
                        "meals": [
                            {
                                "name": "海景下午茶",
                                "notes": "保留轻松节奏，少辣。",
                            }
                        ],
                        "notes": ["上午慢慢出发，下午去双廊看日落。"],
                    },
                    ensure_ascii=False,
                )
            )

    fake_module = ModuleType("langchain_openai")
    fake_module.ChatOpenAI = FakeChatOpenAI
    monkeypatch.setitem(sys.modules, "langchain_openai", fake_module)

    monkeypatch.setattr(trip_planner_agent, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(trip_planner_agent, "LLM_MODEL", "fake-model")
    monkeypatch.setattr(trip_planner_agent, "LLM_BASE_URL", "")
    monkeypatch.setattr(trip_planner_agent, "LLM_TIMEOUT_SECONDS", 60)
    monkeypatch.setattr(trip_planner_agent, "LLM_MAX_RETRIES", 1)

    itinerary = build_planner_draft(day_count=3)
    target_day = DayPlan(
        day_index=2,
        date="2026-04-11",
        theme="原始主题",
        spots=[
            SpotItem(
                name="喜洲古镇",
                start_time="10:00",
                end_time="12:00",
                description="原始景点说明",
                estimated_cost=50.0,
                location="大理",
            )
        ],
        meals=[
            MealItem(
                name="喜洲粑粑",
                meal_type="午餐",
                estimated_cost=30.0,
                notes="原始餐饮说明",
            )
        ],
        notes=["原始备注"],
    )
    request = TripEditRequest(
        trip_id="trip_demo",
        current_itinerary=Itinerary(
            trip_id="trip_demo",
            destination="大理",
            summary=itinerary.summary,
            days=[],
            estimated_budget=1000,
            budget_breakdown=BudgetBreakdown(
                transport=100,
                hotel=300,
                meals=200,
                tickets=100,
                other=100,
                total=800,
            ),
            tips=[],
            source_notes=[],
        ),
        user_instruction="第二天改得更轻松一点，不要安排太满",
        edit_scope="day_2",
        preserve_constraints=["保留预算结构"],
    )

    result, usage = trip_planner_agent.generate_day_edit_draft(request, target_day)

    assert result is not None
    assert result.theme == "更轻松的喜洲慢游"
    assert usage["prompt_tokens"] == 80
    assert usage["completion_tokens"] == 30
    assert result.spot_name == "双廊古镇"
    assert result.spot_description == "更适合看海、发呆和看日落。"
    assert result.meal_name == "海景下午茶"
    assert result.meal_notes == "保留轻松节奏，少辣。"
    assert result.daily_note == "上午慢慢出发，下午去双廊看日落。"
