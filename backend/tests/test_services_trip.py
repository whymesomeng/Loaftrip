from pathlib import Path
import sys


# 允许测试文件直接导入 backend/app 下的模块。
CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models.schemas import TripEditRequest, TripRequest  # noqa: E402
from app.services.trip_service import edit_trip_itinerary, generate_trip_itinerary  # noqa: E402
import app.services.trip_service as trip_service  # noqa: E402


'''
给一个 TripRequest，service 会不会正确返回 Itinerary。

测试内容：
    能接收 TripRequest
    能返回结构正确的 Itinerary
    能根据日期和偏好生成合理的演示结果
'''
def build_trip_request() -> TripRequest:
    """构造一个合法的 TripRequest，供 service 测试复用。"""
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


def test_generate_trip_itinerary_returns_itinerary_object() -> None:
    """测试 service 能返回一个结构完整的 itinerary。"""
    request = build_trip_request()

    itinerary = generate_trip_itinerary(request)

    assert itinerary.destination == "大理"
    assert itinerary.trip_id.startswith("trip_")
    assert itinerary.summary != ""
    assert len(itinerary.days) == 3
    assert itinerary.budget_breakdown.total >= 0


def test_generate_trip_itinerary_builds_day_plans_by_date_range() -> None:
    """测试 service 会根据日期范围生成对应天数的 DayPlan。"""
    request = build_trip_request()

    itinerary = generate_trip_itinerary(request)

    assert len(itinerary.days) == 3
    assert itinerary.days[0].day_index == 1
    assert itinerary.days[1].day_index == 2
    assert itinerary.days[2].day_index == 3


def test_generate_trip_itinerary_does_not_invent_fallback_entities(monkeypatch) -> None:
    """模型不可用且候选不足时，只展示 RAG 中的真实名称，不生成模板实体。"""
    contexts = [
        "[来源: dali_guide.md | 标题: 2.1 大理古城-南门楼]\n"
        "* **位置**：古城区大理古城一塔路42号\n"
        "* **简介**：适合拍照留念。",
        "[来源: dali_guide.md | 标题: 经济实惠]\n"
        "* **【大理乐客特色小吃】招牌菜**：过桥米线。人均预算 **25元**。",
        "[来源: dali_guide.md | 标题: 经济型]\n"
        "* **【大理邻步客栈】**：交通便利。酒店预算：**180元/晚**。",
    ]

    monkeypatch.setattr(
        trip_service,
        "generate_planner_draft",
        lambda *args, **kwargs: (
            None,
            {"prompt_tokens": 0, "completion_tokens": 0},
            contexts,
        ),
    )
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", False)

    itinerary = generate_trip_itinerary(build_trip_request())
    serialized = itinerary.model_dump_json()

    assert itinerary.session_id
    assert itinerary.days[0].spots[0].name == "大理古城-南门楼"
    assert itinerary.days[0].meals[0].name == "大理乐客特色小吃"
    assert all(day.hotel is not None and day.hotel.name == "大理邻步客栈" for day in itinerary.days)
    assert itinerary.days[1].spots == []
    assert itinerary.days[1].meals == []
    assert any("未从当前攻略检索到景点信息" in note for note in itinerary.days[1].notes)
    assert any("未从当前攻略检索到餐饮信息" in note for note in itinerary.days[1].notes)
    assert "推荐景点" not in serialized
    assert "特色餐饮" not in serialized
    assert "舒适型住宿" not in serialized


def test_generate_trip_itinerary_keeps_request_preferences_in_summary() -> None:
    """测试用户偏好会被写入返回摘要中。"""
    request = build_trip_request()

    itinerary = generate_trip_itinerary(request)

    assert "自然风景" in itinerary.summary
    assert "拍照" in itinerary.summary
    assert "美食" in itinerary.summary

'''
测的是：
    service 能不能基于旧 Itinerary 做修改
    edit_scope="day_2" 是否真的改到第二天
    用户指令是否真的影响结果
'''
def test_edit_trip_itinerary_updates_target_day_theme(monkeypatch) -> None:
    """测试编辑逻辑可以修改指定天数的主题与备注。"""
    monkeypatch.setattr(trip_service, "generate_day_edit_draft", lambda request, target_day: (None, {"prompt_tokens": 0, "completion_tokens": 0}))
    original_itinerary = generate_trip_itinerary(build_trip_request())

    edit_request = TripEditRequest(
        trip_id=original_itinerary.trip_id,
        current_itinerary=original_itinerary,
        user_instruction="第二天改得更轻松一点",
        edit_scope="day_2",
        preserve_constraints=["保留预算结构"],
    )

    updated_itinerary = edit_trip_itinerary(edit_request)

    assert updated_itinerary.days[1].theme.endswith("（已调整为更轻松）")
    assert "已根据用户要求把节奏调整得更轻松。" in updated_itinerary.days[1].notes


def test_edit_trip_itinerary_can_remove_spots_for_free_time(monkeypatch) -> None:
    """明确取消景点时应留空，不创建可被地图误识别的占位地点。"""
    monkeypatch.setattr(trip_service, "generate_day_edit_draft", lambda request, target_day: (None, {"prompt_tokens": 0, "completion_tokens": 0}))
    original_itinerary = generate_trip_itinerary(build_trip_request())

    edit_request = TripEditRequest(
        trip_id=original_itinerary.trip_id,
        current_itinerary=original_itinerary,
        user_instruction="第二天不要安排景点了",
        edit_scope="day_2",
        preserve_constraints=[],
    )

    updated_itinerary = edit_trip_itinerary(edit_request)

    assert updated_itinerary.days[1].spots == []
    assert updated_itinerary.days[1].transport == []
    assert "已根据你的要求取消固定景点，保留自由活动时间。" in updated_itinerary.days[1].notes


def test_edit_trip_itinerary_can_apply_llm_day_edit(monkeypatch) -> None:
    """测试当 LLM 编辑草稿可用时，会优先重写目标日安排。"""

    class FakeDayEditDraft:
        theme = "更轻松的洱海慢游"
        spot_name = "双廊古镇"
        spot_description = "更适合慢节奏看海和看日落。"
        meal_name = "海景下午茶"
        meal_notes = "少辣，轻松休息。"
        daily_note = "下午再出发，去双廊慢慢看日落。"

    monkeypatch.setattr(
        trip_service,
        "generate_day_edit_draft",
        lambda request, target_day: (FakeDayEditDraft(), {"prompt_tokens": 80, "completion_tokens": 30}),
    )
    from app.agents.trip_planner_agent import PlannerDayDraft, PlannerDraft

    base_draft = PlannerDraft(
        summary="大理三日游",
        tips=[],
        days=[
            PlannerDayDraft(
                day_index=index,
                theme=f"主题{index}",
                spot_name=f"景点{index}",
                spot_description="说明",
                meal_name=f"餐厅{index}",
                meal_notes="餐饮",
                daily_note="备注",
            )
            for index in range(1, 4)
        ],
    )
    monkeypatch.setattr(
        trip_service,
        "generate_planner_draft",
        lambda *args, **kwargs: (
            base_draft,
            {"prompt_tokens": 0, "completion_tokens": 0},
            ["大理攻略片段"],
        ),
    )
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", False)
    original_itinerary = generate_trip_itinerary(build_trip_request())

    edit_request = TripEditRequest(
        trip_id=original_itinerary.trip_id,
        current_itinerary=original_itinerary,
        user_instruction="第二天改得更轻松一点，不要安排太满",
        edit_scope="day_2",
        preserve_constraints=["保留预算结构"],
    )

    updated_itinerary = edit_trip_itinerary(edit_request)

    assert updated_itinerary.days[1].theme == "更轻松的洱海慢游"
    assert updated_itinerary.days[1].spots[0].name == "双廊古镇"
    assert updated_itinerary.days[1].meals[0].name == "海景下午茶"
    assert updated_itinerary.days[1].notes[-1] == "下午再出发，去双廊慢慢看日落。"

def test_edit_trip_adds_afternoon_spot_when_requested(monkeypatch) -> None:
    """智能调整要求两个景点时，应写入下午景点而不是只改备注。"""
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", False)

    class FakeDayEditDraft:
        theme = "双景点日"
        spot_name = "天津之眼"
        spot_description = "上午摩天轮"
        meal_name = "狗不理"
        meal_notes = "包子"
        daily_note = "上午下午分段"
        afternoon_spot_name = "意式风情区"
        afternoon_spot_description = "下午街区"
        dinner_name = None
        dinner_notes = None

    monkeypatch.setattr(
        trip_service,
        "generate_day_edit_draft",
        lambda request, target_day: (
            FakeDayEditDraft(),
            {"prompt_tokens": 1, "completion_tokens": 1},
        ),
    )
    monkeypatch.setattr(
        trip_service,
        "generate_planner_draft",
        lambda *args, **kwargs: (
            __import__(
                "app.agents.trip_planner_agent", fromlist=["PlannerDraft", "PlannerDayDraft"]
            ).PlannerDraft(
                summary="x",
                tips=[],
                days=[
                    __import__(
                        "app.agents.trip_planner_agent",
                        fromlist=["PlannerDayDraft"],
                    ).PlannerDayDraft(
                        day_index=i,
                        theme=f"t{i}",
                        spot_name=f"s{i}",
                        spot_description="d",
                        meal_name=f"m{i}",
                        meal_notes="n",
                        daily_note="note",
                    )
                    for i in range(1, 4)
                ],
            ),
            {"prompt_tokens": 0, "completion_tokens": 0},
            ["攻略"],
        ),
    )

    original = generate_trip_itinerary(build_trip_request())
    # 模拟动态城市已落地 POI：以前会因此拒绝改景点名/加第二景
    original.days[2].spots[0].poi_id = "poi_spot"
    original.days[2].meals[0].poi_id = "poi_meal"
    if original.days[2].hotel is not None:
        original.days[2].hotel.poi_id = "poi_hotel"

    updated = edit_trip_itinerary(
        TripEditRequest(
            trip_id=original.trip_id,
            current_itinerary=original,
            user_instruction="这一天需要玩两个景点",
            edit_scope="day_3",
            preserve_constraints=[],
        )
    )
    day3 = next(day for day in updated.days if day.day_index == 3)
    assert len(day3.spots) == 2
    assert day3.spots[0].name == "天津之眼"
    assert day3.spots[1].name == "意式风情区"


def test_generate_trip_itinerary_respects_transport_and_density(monkeypatch) -> None:
    """适中节奏可装配下午景点/晚餐，并尊重市内交通偏好。"""
    from app.agents.trip_planner_agent import PlannerDayDraft, PlannerDraft

    draft = PlannerDraft(
        summary="大理适中两日游",
        tips=["带防晒"],
        days=[
            PlannerDayDraft(
                day_index=1,
                theme="古城半日",
                spot_name="大理古城",
                spot_description="上午漫步",
                meal_name="大理乐客",
                meal_notes="米线",
                daily_note="节奏适中",
                afternoon_spot_name="崇圣寺三塔",
                afternoon_spot_description="下午看塔",
                dinner_name="外婆桥",
                dinner_notes="少辣",
            ),
            PlannerDayDraft(
                day_index=2,
                theme="洱海",
                spot_name="洱海生态廊道",
                spot_description="骑行",
                meal_name="海景餐厅",
                meal_notes="看海",
                daily_note="傍晚返程",
            ),
            PlannerDayDraft(
                day_index=3,
                theme="喜洲",
                spot_name="喜洲古镇",
                spot_description="白族",
                meal_name="喜洲粑粑",
                meal_notes="小吃",
                daily_note="轻松收尾",
            ),
        ],
    )
    monkeypatch.setattr(
        trip_service,
        "generate_planner_draft",
        lambda *args, **kwargs: (
            draft,
            {"prompt_tokens": 10, "completion_tokens": 5},
            ["大理古城攻略片段"],
        ),
    )
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", False)

    request = build_trip_request()
    request.pace = "适中"
    request.local_transport = "公共交通优先"
    request.intercity_mode = "高铁"
    itinerary = generate_trip_itinerary(request)

    day1 = itinerary.days[0]
    assert len(day1.spots) == 2
    assert day1.spots[1].name == "崇圣寺三塔"
    assert [meal.meal_type for meal in day1.meals] == ["午餐", "晚餐"]
    assert day1.transport[0].mode == "公共交通"
    assert any("高铁" in tip for tip in itinerary.tips)


def test_generate_trip_itinerary_keeps_relaxed_demo_sparse(monkeypatch) -> None:
    """轻松节奏且无两景点备注时保持单景单餐，避免演示变重。"""
    from app.agents.trip_planner_agent import PlannerDayDraft, PlannerDraft

    draft = PlannerDraft(
        summary="大理轻松三日游",
        tips=[],
        days=[
            PlannerDayDraft(
                day_index=index,
                theme=f"主题{index}",
                spot_name=f"景点{index}",
                spot_description="说明",
                meal_name=f"餐厅{index}",
                meal_notes="餐饮",
                daily_note="备注",
                afternoon_spot_name=f"下午景点{index}",
                dinner_name=f"晚餐{index}",
            )
            for index in range(1, 4)
        ],
    )
    monkeypatch.setattr(
        trip_service,
        "generate_planner_draft",
        lambda *args, **kwargs: (
            draft,
            {"prompt_tokens": 1, "completion_tokens": 1},
            ["攻略"],
        ),
    )
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", False)

    request = build_trip_request()
    request.special_notes = "不想太早起床"
    itinerary = generate_trip_itinerary(request)
    assert all(len(day.spots) == 1 for day in itinerary.days)
    assert all(len(day.meals) == 1 for day in itinerary.days)


def test_generate_trip_itinerary_two_spots_from_notes_even_if_relaxed(monkeypatch) -> None:
    """备注要求两景点时，轻松节奏也要装配上下午景点。"""
    from app.agents.trip_planner_agent import PlannerDayDraft, PlannerDraft

    draft = PlannerDraft(
        summary="天津两日",
        tips=[],
        days=[
            PlannerDayDraft(
                day_index=1,
                theme="海河日",
                spot_name="天津之眼",
                spot_description="上午",
                meal_name="狗不理",
                meal_notes="包子",
                daily_note="两景点",
                afternoon_spot_name="意式风情区",
                afternoon_spot_description="下午",
                dinner_name="耳朵眼炸糕",
                dinner_notes="小吃",
            ),
            PlannerDayDraft(
                day_index=2,
                theme="滨海",
                spot_name="东疆湾海滩",
                spot_description="看海",
                meal_name="海鲜楼",
                meal_notes="海鲜",
                daily_note="日出",
            ),
            PlannerDayDraft(
                day_index=3,
                theme="收尾",
                spot_name="五大道",
                spot_description="建筑",
                meal_name="煎饼果子",
                meal_notes="早餐风味",
                daily_note="轻松",
            ),
        ],
    )
    monkeypatch.setattr(
        trip_service,
        "generate_planner_draft",
        lambda *args, **kwargs: (
            draft,
            {"prompt_tokens": 1, "completion_tokens": 1},
            ["攻略"],
        ),
    )
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", False)

    request = build_trip_request()
    request.destination = "天津"
    request.pace = "轻松"
    request.special_notes = (
        "需要一天游玩两个景点，分别是上午到下午，下午到晚上，最好看海看日出，避雷网红"
    )
    itinerary = generate_trip_itinerary(request)
    assert len(itinerary.days[0].spots) == 2
    assert itinerary.days[0].spots[1].name == "意式风情区"


def test_generate_trip_itinerary_includes_local_guide_context(monkeypatch) -> None:
    """测试生成结果已经开始包含本地攻略检索信息。"""
    from app.agents.trip_planner_agent import PlannerDayDraft, PlannerDraft

    draft = PlannerDraft(
        summary="大理轻松三日游，覆盖古城与洱海。",
        tips=["防晒"],
        days=[
            PlannerDayDraft(
                day_index=1,
                theme="古城",
                spot_name="大理古城",
                spot_description="慢游",
                meal_name="大理乐客",
                meal_notes="米线",
                daily_note="轻松",
            ),
            PlannerDayDraft(
                day_index=2,
                theme="洱海",
                spot_name="洱海生态廊道",
                spot_description="骑行",
                meal_name="海景餐厅",
                meal_notes="看海",
                daily_note="傍晚",
            ),
            PlannerDayDraft(
                day_index=3,
                theme="喜洲",
                spot_name="喜洲古镇",
                spot_description="白族",
                meal_name="喜洲粑粑",
                meal_notes="小吃",
                daily_note="返程",
            ),
        ],
    )
    monkeypatch.setattr(
        trip_service,
        "generate_planner_draft",
        lambda *args, **kwargs: (
            draft,
            {"prompt_tokens": 10, "completion_tokens": 5},
            ["大理古城攻略片段", "洱海生态廊道攻略片段"],
        ),
    )
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", False)

    itinerary = generate_trip_itinerary(build_trip_request())

    joined_notes = "\n".join(itinerary.source_notes)
    joined_spots = "\n".join(day.spots[0].name for day in itinerary.days if day.spots)

    assert itinerary.session_id
    assert len(itinerary.source_notes) >= 2
    assert "大理" in joined_notes
    assert (
        "大理古城" in joined_spots
        or "喜洲古镇" in joined_spots
        or "崇圣寺三塔" in joined_spots
        or "洱海生态廊道" in joined_spots
    )
