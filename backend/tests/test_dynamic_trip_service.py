from pathlib import Path
import sys


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.services.trip_service as trip_service  # noqa: E402
from app.agents.trip_planner_agent import (  # noqa: E402
    DynamicPlannerDayDraft,
    DynamicPlannerDraft,
)
from app.models.schemas import TripEditRequest, TripRequest  # noqa: E402
from app.services.place_candidate_service import (  # noqa: E402
    CityCandidatePool,
    PlaceCandidate,
    PlaceCandidateCategory,
)


def build_request() -> TripRequest:
    return TripRequest(
        destination="上海",
        start_date="2026-07-19",
        end_date="2026-07-21",
        travelers=2,
        budget=3600,
        preferences=["自然风景", "美食"],
        pace="轻松",
        dietary_preferences=["少辣"],
        hotel_level="舒适型",
    )


def build_candidate(
    category: PlaceCandidateCategory,
    index: int,
) -> PlaceCandidate:
    return PlaceCandidate(
        poi_id=f"{category.value}_{index}",
        name=f"上海{category.value}地点{index}",
        category=category,
        address=f"上海市测试路{index}号",
        city="上海市",
        district="黄浦区",
        type_name=f"测试{category.value}类型",
        latitude=31.20 + index / 1000,
        longitude=121.40 + index / 1000,
        image_url=f"https://example.test/{category.value}-{index}.jpg",
    )


def build_candidate_pool() -> CityCandidatePool:
    return CityCandidatePool(
        city="上海",
        adcode="310000",
        candidates={
            category: [build_candidate(category, index) for index in range(1, 5)]
            for category in PlaceCandidateCategory
        },
        minimum_counts={category: 1 for category in PlaceCandidateCategory},
    )


def test_dynamic_itinerary_places_sea_on_day_three(monkeypatch) -> None:
    """「第三天看海」应落在第 3 天，而非默认第 1 天。"""
    pool = CityCandidatePool(
        city="天津",
        adcode="120000",
        candidates={
            PlaceCandidateCategory.SPOT: [
                PlaceCandidate(
                    poi_id="beach_1",
                    name="东疆湾人造沙滩",
                    category=PlaceCandidateCategory.SPOT,
                    address="滨海新区",
                    city="天津市",
                    district="滨海新区",
                    type_name="风景名胜;海滩",
                    latitude=39.02,
                    longitude=117.75,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="urban_1",
                    name="五大道",
                    category=PlaceCandidateCategory.SPOT,
                    address="和平区",
                    city="天津市",
                    district="和平区",
                    type_name="风景名胜",
                    latitude=39.11,
                    longitude=117.20,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="urban_2",
                    name="古文化街",
                    category=PlaceCandidateCategory.SPOT,
                    address="南开区",
                    city="天津市",
                    district="南开区",
                    type_name="风景名胜",
                    latitude=39.14,
                    longitude=117.18,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="urban_3",
                    name="意式风情区",
                    category=PlaceCandidateCategory.SPOT,
                    address="河北区",
                    city="天津市",
                    district="河北区",
                    type_name="风景名胜",
                    latitude=39.15,
                    longitude=117.21,
                    image_url=None,
                ),
            ],
            PlaceCandidateCategory.MEAL: [
                build_candidate(PlaceCandidateCategory.MEAL, index)
                for index in range(1, 5)
            ],
            PlaceCandidateCategory.HOTEL: [
                build_candidate(PlaceCandidateCategory.HOTEL, index)
                for index in range(1, 3)
            ],
        },
        minimum_counts={category: 1 for category in PlaceCandidateCategory},
    )
    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (None, {"prompt_tokens": 0, "completion_tokens": 0}),
    )
    monkeypatch.setattr(
        trip_service,
        "ensure_landscape_spot_candidates",
        lambda *_args, **_kwargs: 0,
    )
    request = TripRequest(
        destination="天津",
        start_date="2026-12-17",
        end_date="2026-12-19",
        travelers=2,
        budget=3000,
        preferences=["自然风景"],
        pace="轻松",
        special_notes="第三天看海和日出",
    )
    itinerary = trip_service.generate_dynamic_trip_itinerary(request, pool)
    from app.services.trip_preference import is_sea_view_place

    assert not is_sea_view_place(itinerary.days[0].spots[0].name)
    assert is_sea_view_place(itinerary.days[2].spots[0].name)


def test_dynamic_itinerary_limits_sea_to_allowed_days(monkeypatch) -> None:
    """只有第一天看海时，其余天不得继续排滨海点。"""
    pool = CityCandidatePool(
        city="天津",
        adcode="120000",
        candidates={
            PlaceCandidateCategory.SPOT: [
                PlaceCandidate(
                    poi_id="beach_1",
                    name="东疆湾人造沙滩",
                    category=PlaceCandidateCategory.SPOT,
                    address="滨海新区",
                    city="天津市",
                    district="滨海新区",
                    type_name="风景名胜;海滩",
                    latitude=39.02,
                    longitude=117.75,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="beach_2",
                    name="东疆理想之海岸滩景区",
                    category=PlaceCandidateCategory.SPOT,
                    address="滨海新区",
                    city="天津市",
                    district="滨海新区",
                    type_name="风景名胜;海滩",
                    latitude=39.03,
                    longitude=117.76,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="beach_3",
                    name="海河海滩",
                    category=PlaceCandidateCategory.SPOT,
                    address="滨海新区",
                    city="天津市",
                    district="滨海新区",
                    type_name="风景名胜;海滩",
                    latitude=39.04,
                    longitude=117.77,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="urban_1",
                    name="五大道",
                    category=PlaceCandidateCategory.SPOT,
                    address="和平区",
                    city="天津市",
                    district="和平区",
                    type_name="风景名胜",
                    latitude=39.11,
                    longitude=117.20,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="urban_2",
                    name="古文化街",
                    category=PlaceCandidateCategory.SPOT,
                    address="南开区",
                    city="天津市",
                    district="南开区",
                    type_name="风景名胜",
                    latitude=39.14,
                    longitude=117.18,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="urban_3",
                    name="意式风情区",
                    category=PlaceCandidateCategory.SPOT,
                    address="河北区",
                    city="天津市",
                    district="河北区",
                    type_name="风景名胜",
                    latitude=39.15,
                    longitude=117.21,
                    image_url=None,
                ),
            ],
            PlaceCandidateCategory.MEAL: [
                build_candidate(PlaceCandidateCategory.MEAL, index)
                for index in range(1, 5)
            ],
            PlaceCandidateCategory.HOTEL: [
                build_candidate(PlaceCandidateCategory.HOTEL, index)
                for index in range(1, 3)
            ],
        },
        minimum_counts={category: 1 for category in PlaceCandidateCategory},
    )
    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (None, {"prompt_tokens": 0, "completion_tokens": 0}),
    )
    monkeypatch.setattr(
        trip_service,
        "ensure_landscape_spot_candidates",
        lambda *_args, **_kwargs: 0,
    )

    request = TripRequest(
        destination="天津",
        start_date="2026-12-17",
        end_date="2026-12-19",
        travelers=2,
        budget=3000,
        preferences=["自然风景"],
        pace="轻松",
        special_notes="只有第一天看日出和看海，其余天市区",
    )
    itinerary = trip_service.generate_dynamic_trip_itinerary(request, pool)
    from app.services.trip_preference import is_sea_view_place

    assert is_sea_view_place(itinerary.days[0].spots[0].name)
    for day in itinerary.days[1:]:
        assert day.spots
        assert all(not is_sea_view_place(spot.name) for spot in day.spots)


def test_dynamic_itinerary_forces_sea_sunrise_and_names_in_tips(monkeypatch) -> None:
    """备注要求看海/日出时，首日应落到滨海点，并在 tips 写明具体地点。"""
    pool = CityCandidatePool(
        city="天津",
        adcode="120000",
        candidates={
            PlaceCandidateCategory.SPOT: [
                PlaceCandidate(
                    poi_id="park_1",
                    name="人民公园",
                    category=PlaceCandidateCategory.SPOT,
                    address="天津市河西区",
                    city="天津市",
                    district="河西区",
                    type_name="公园广场",
                    latitude=39.10,
                    longitude=117.20,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="aquarium_1",
                    name="天津文化中心海底世界",
                    category=PlaceCandidateCategory.SPOT,
                    address="天津市河西区",
                    city="天津市",
                    district="河西区",
                    type_name="科教文化服务",
                    latitude=39.08,
                    longitude=117.21,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="beach_1",
                    name="东疆湾人造沙滩",
                    category=PlaceCandidateCategory.SPOT,
                    address="天津市滨海新区",
                    city="天津市",
                    district="滨海新区",
                    type_name="风景名胜;海滩",
                    latitude=39.02,
                    longitude=117.75,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="spot_extra",
                    name="五大道公园",
                    category=PlaceCandidateCategory.SPOT,
                    address="天津市和平区",
                    city="天津市",
                    district="和平区",
                    type_name="公园广场",
                    latitude=39.11,
                    longitude=117.19,
                    image_url=None,
                ),
            ],
            PlaceCandidateCategory.MEAL: [
                build_candidate(PlaceCandidateCategory.MEAL, index)
                for index in range(1, 4)
            ],
            PlaceCandidateCategory.HOTEL: [
                build_candidate(PlaceCandidateCategory.HOTEL, index)
                for index in range(1, 3)
            ],
        },
        minimum_counts={category: 1 for category in PlaceCandidateCategory},
    )
    urban_draft = DynamicPlannerDraft(
        summary="天津市区方案",
        tips=["注意开放时间"],
        hotel_poi_id="hotel_1",
        days=[
            DynamicPlannerDayDraft(
                day_index=1,
                theme="市区一日",
                spot_poi_id="park_1",
                spot_reason="公园散步",
                meal_poi_id="meal_1",
                meal_notes="午餐",
                daily_note="轻松",
            ),
            DynamicPlannerDayDraft(
                day_index=2,
                theme="水族馆",
                spot_poi_id="aquarium_1",
                spot_reason="看海底",
                meal_poi_id="meal_2",
                meal_notes="午餐",
                daily_note="轻松",
            ),
            DynamicPlannerDayDraft(
                day_index=3,
                theme="五大道",
                spot_poi_id="spot_extra",
                spot_reason="历史街区",
                meal_poi_id="meal_3",
                meal_notes="午餐",
                daily_note="轻松",
            ),
        ],
    )
    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (
            urban_draft,
            {"prompt_tokens": 1, "completion_tokens": 1},
        ),
    )
    monkeypatch.setattr(
        trip_service,
        "ensure_landscape_spot_candidates",
        lambda *_args, **_kwargs: 0,
    )

    request = TripRequest(
        destination="天津",
        start_date="2026-12-17",
        end_date="2026-12-19",
        travelers=2,
        budget=3000,
        preferences=["自然风景"],
        pace="轻松",
        special_notes="需要一天游玩两个景点，最好可以看海和看日出，避雷网红",
    )
    itinerary = trip_service.generate_dynamic_trip_itinerary(request, pool)

    assert itinerary.days[0].spots[0].poi_id == "beach_1"
    assert itinerary.days[0].spots[0].name == "东疆湾人造沙滩"
    assert "看海" in (itinerary.days[0].spots[0].description or "")
    assert any("看海安排" in tip and "东疆湾" in tip for tip in itinerary.tips)
    assert any("看日出安排" in tip for tip in itinerary.tips)


def test_dynamic_itinerary_fallback_only_uses_candidate_entities(monkeypatch) -> None:
    """模型不可用时也只能从真实候选中选择，不得生成模板地点。"""
    candidate_pool = build_candidate_pool()
    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (None, {"prompt_tokens": 0, "completion_tokens": 0}),
    )

    itinerary = trip_service.generate_dynamic_trip_itinerary(
        build_request(),
        candidate_pool,
    )

    spot_ids = {
        candidate.poi_id
        for candidate in candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
    }
    meal_ids = {
        candidate.poi_id
        for candidate in candidate_pool.candidates_for(PlaceCandidateCategory.MEAL)
    }
    hotel_ids = {
        candidate.poi_id
        for candidate in candidate_pool.candidates_for(PlaceCandidateCategory.HOTEL)
    }
    assert len(itinerary.days) == 3
    assert all(day.spots[0].poi_id in spot_ids for day in itinerary.days)
    assert all(day.meals[0].poi_id in meal_ids for day in itinerary.days)
    assert all(day.hotel is not None and day.hotel.poi_id in hotel_ids for day in itinerary.days)
    assert all(day.spots[0].address for day in itinerary.days)
    assert all(day.meals[0].latitude is not None for day in itinerary.days)
    assert "推荐景点" not in itinerary.model_dump_json()
    assert any("Planner 当前不可用" in note for note in itinerary.source_notes)


def test_dynamic_itinerary_rejects_planner_ids_outside_candidate_pool(monkeypatch) -> None:
    """模型只要返回一个越界 ID，整份草稿就必须回退到候选规则方案。"""
    invalid_draft = DynamicPlannerDraft(
        summary="包含越界数据的模型草稿",
        hotel_poi_id="hotel_1",
        days=[
            DynamicPlannerDayDraft(
                day_index=index,
                theme=f"第{index}天",
                spot_poi_id="outside_spot" if index == 2 else f"spot_{index}",
                spot_reason="模型推荐理由",
                meal_poi_id=f"meal_{index}",
                meal_notes="模型餐饮说明",
                daily_note="模型日程说明",
            )
            for index in range(1, 4)
        ],
    )
    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (
            invalid_draft,
            {"prompt_tokens": 30, "completion_tokens": 20},
        ),
    )

    itinerary = trip_service.generate_dynamic_trip_itinerary(
        build_request(),
        build_candidate_pool(),
    )

    assert all(day.spots[0].poi_id != "outside_spot" for day in itinerary.days)
    assert itinerary.summary != invalid_draft.summary
    assert any("越界" in note or "无效" in note for note in itinerary.source_notes)
    assert itinerary.token_usage is not None
    assert itinerary.token_usage.planner_prompt_tokens == 30


def test_dynamic_itinerary_respects_pace_density_and_transport(monkeypatch) -> None:
    """适中节奏从候选池补下午景点/晚餐，并写入市内交通偏好。"""
    valid_draft = DynamicPlannerDraft(
        summary="上海适中三日方案",
        tips=["注意开放时间"],
        hotel_poi_id="hotel_1",
        days=[
            DynamicPlannerDayDraft(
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
    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (
            valid_draft,
            {"prompt_tokens": 10, "completion_tokens": 8},
        ),
    )

    request = build_request()
    request.pace = "适中"
    request.local_transport = "打车"
    request.intercity_mode = "飞机"
    itinerary = trip_service.generate_dynamic_trip_itinerary(
        request,
        build_candidate_pool(),
    )

    assert all(len(day.spots) == 2 for day in itinerary.days)
    assert all(len(day.meals) == 2 for day in itinerary.days)
    assert all(day.transport[0].mode == "打车" for day in itinerary.days)
    assert any("航班" in tip or "飞机" in tip for tip in itinerary.tips)


def test_dynamic_itinerary_uses_valid_planner_selections(monkeypatch) -> None:
    """合法草稿应按 ID 回填候选实体，而不是信任模型输出地点名称。"""
    valid_draft = DynamicPlannerDraft(
        summary="适合轻松游览的上海三日方案。",
        tips=["提前确认景点开放时间。"],
        hotel_poi_id="hotel_3",
        days=[
            DynamicPlannerDayDraft(
                day_index=index,
                theme=f"主题{index}",
                spot_poi_id=f"spot_{4 - index}",
                spot_reason=f"理由{index}",
                meal_poi_id=f"meal_{4 - index}",
                meal_notes=f"餐饮说明{index}",
                daily_note=f"日程说明{index}",
            )
            for index in range(1, 4)
        ],
    )
    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (
            valid_draft,
            {"prompt_tokens": 40, "completion_tokens": 25},
        ),
    )

    itinerary = trip_service.generate_dynamic_trip_itinerary(
        build_request(),
        build_candidate_pool(),
    )

    assert [day.spots[0].poi_id for day in itinerary.days] == [
        "spot_3",
        "spot_2",
        "spot_1",
    ]
    assert [day.meals[0].poi_id for day in itinerary.days] == [
        "meal_3",
        "meal_2",
        "meal_1",
    ]
    assert all(day.hotel is not None and day.hotel.poi_id == "hotel_3" for day in itinerary.days)
    assert itinerary.summary == valid_draft.summary
    assert not any("已自动改用" in note for note in itinerary.source_notes)


def test_dynamic_itinerary_raises_when_distance_constraint_unrecoverable(monkeypatch) -> None:
    """种子池与网页恢复都无法满足间距时，不得再违约束硬凑候选。"""
    far_pool = CityCandidatePool(
        city="上海",
        adcode="310000",
        candidates={
            PlaceCandidateCategory.SPOT: [
                PlaceCandidate(
                    poi_id="far_1",
                    name="远点1",
                    category=PlaceCandidateCategory.SPOT,
                    address="a",
                    city="上海市",
                    district="黄浦区",
                    type_name="景点",
                    latitude=31.0,
                    longitude=121.0,
                    image_url=None,
                ),
                PlaceCandidate(
                    poi_id="far_2",
                    name="远点2",
                    category=PlaceCandidateCategory.SPOT,
                    address="b",
                    city="上海市",
                    district="浦东新区",
                    type_name="景点",
                    latitude=32.0,
                    longitude=122.0,
                    image_url=None,
                ),
            ],
            PlaceCandidateCategory.MEAL: [
                build_candidate(PlaceCandidateCategory.MEAL, 1)
            ],
            PlaceCandidateCategory.HOTEL: [
                build_candidate(PlaceCandidateCategory.HOTEL, 1)
            ],
        },
        minimum_counts={category: 1 for category in PlaceCandidateCategory},
    )
    request = build_request().model_copy(
        update={"special_notes": "要求两个景点间隔限制为20公里之内"}
    )
    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (None, {"prompt_tokens": 0, "completion_tokens": 0}),
    )
    monkeypatch.setattr(
        trip_service,
        "recover_spots_for_distance_constraint",
        lambda *_args, **_kwargs: None,
    )

    try:
        trip_service.generate_dynamic_trip_itinerary(request, far_pool)
        assert False, "expected DynamicConstraintUnsatisfiedError"
    except trip_service.DynamicConstraintUnsatisfiedError as exc:
        assert "20" in str(exc)


def test_edit_avoids_sea_replaces_beach_spots(monkeypatch) -> None:
    """「不想看海」应真正换掉滨海景点，而不是只改说明。"""
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", False)

    class FakeDayEditDraft:
        theme = "还是滨海"
        spot_name = "东疆湾海滩"
        spot_description = "继续看海"
        meal_name = "海鲜餐厅"
        meal_notes = "午餐"
        daily_note = "滨海日"
        afternoon_spot_name = "东疆湾人造沙滩"
        afternoon_spot_description = "下午沙滩"
        dinner_name = None
        dinner_notes = None

    from datetime import date

    from app.models.schemas import (
        BudgetBreakdown,
        DayPlan,
        HotelItem,
        Itinerary,
        SpotItem,
    )
    from app.services.trip_preference import is_sea_view_place

    itinerary = Itinerary(
        trip_id="trip_tianjin_edit",
        destination="天津",
        summary="天津行程",
        budget_breakdown=BudgetBreakdown(),
        days=[
            DayPlan(
                day_index=1,
                date=date(2026, 12, 17),
                theme="看海日",
                spots=[
                    SpotItem(
                        name="东疆理想之海岸滩景区",
                        start_time="06:00",
                        end_time="08:30",
                        description="看日出",
                        poi_id="beach_d1",
                    )
                ],
                meals=[],
                hotel=HotelItem(
                    name="酒店", level="舒适型", estimated_cost=300, location="天津"
                ),
                transport=[],
                notes=["d1"],
            ),
            DayPlan(
                day_index=2,
                date=date(2026, 12, 18),
                theme="继续看海",
                spots=[
                    SpotItem(
                        name="天津东疆湾沙滩风景区-沙滩",
                        start_time="10:00",
                        end_time="12:00",
                        description="看海",
                        poi_id="beach_d2a",
                    ),
                    SpotItem(
                        name="东疆理想之海岸滩景区-沙滩游泳休闲区",
                        start_time="14:30",
                        end_time="17:00",
                        description="看海",
                        poi_id="beach_d2b",
                    ),
                ],
                meals=[],
                hotel=HotelItem(
                    name="酒店", level="舒适型", estimated_cost=300, location="天津"
                ),
                transport=[],
                notes=["d2"],
            ),
        ],
        estimated_budget=2000,
        tips=["看海安排：请到「东疆湾」观海"],
        source_notes=[],
    )
    monkeypatch.setattr(
        trip_service,
        "generate_day_edit_draft",
        lambda _request, _target_day: (
            FakeDayEditDraft(),
            {"prompt_tokens": 1, "completion_tokens": 1},
        ),
    )

    updated = trip_service.edit_trip_itinerary(
        TripEditRequest(
            trip_id=itinerary.trip_id,
            current_itinerary=itinerary,
            user_instruction="这一天不想看海和日出",
            edit_scope="day_2",
        )
    )
    day2 = next(day for day in updated.days if day.day_index == 2)
    assert day2.spots
    assert all(not is_sea_view_place(spot.name) for spot in day2.spots)
    assert all(spot.poi_id is None for spot in day2.spots)
    assert any(
        "避开看海" in (spot.description or "") or "市区" in (spot.description or "")
        for spot in day2.spots
    )


def test_dynamic_itinerary_edit_preserves_grounded_entity_names(monkeypatch) -> None:
    """后续智能调整不得把已绑定 POI 的地点名称改成模型自由文本。"""

    class FakeDayEditDraft:
        theme = "调整后的轻松行程"
        spot_name = "模型编造景点"
        spot_description = "保留真实地点，只调整游览说明。"
        meal_name = "模型编造餐厅"
        meal_notes = "保留真实餐厅，只调整用餐说明。"
        daily_note = "下午出发，放慢节奏。"

    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (None, {"prompt_tokens": 0, "completion_tokens": 0}),
    )
    itinerary = trip_service.generate_dynamic_trip_itinerary(
        build_request(),
        build_candidate_pool(),
    )
    original_spot = itinerary.days[0].spots[0]
    original_meal = itinerary.days[0].meals[0]
    monkeypatch.setattr(
        trip_service,
        "generate_day_edit_draft",
        lambda _request, _target_day: (
            FakeDayEditDraft(),
            {"prompt_tokens": 20, "completion_tokens": 10},
        ),
    )
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", False)

    updated = trip_service.edit_trip_itinerary(
        TripEditRequest(
            trip_id=itinerary.trip_id,
            current_itinerary=itinerary,
            user_instruction="第一天更轻松",
            edit_scope="day_1",
        )
    )

    assert updated.days[0].spots[0].name == original_spot.name
    assert updated.days[0].spots[0].poi_id == original_spot.poi_id
    assert updated.days[0].meals[0].name == original_meal.name
    assert updated.days[0].meals[0].poi_id == original_meal.poi_id
    assert updated.days[0].spots[0].description == FakeDayEditDraft.spot_description
    assert updated.days[0].meals[0].notes == FakeDayEditDraft.meal_notes


def test_dynamic_edit_removes_spot_without_map_rebinding(monkeypatch) -> None:
    """动态行程取消景点后不得再把自由活动绑定到其他地图 POI。"""
    monkeypatch.setattr(
        trip_service,
        "generate_dynamic_planner_draft",
        lambda **_kwargs: (None, {"prompt_tokens": 0, "completion_tokens": 0}),
    )
    itinerary = trip_service.generate_dynamic_trip_itinerary(
        build_request(),
        build_candidate_pool(),
    )
    monkeypatch.setattr(
        trip_service,
        "generate_day_edit_draft",
        lambda _request, _target_day: (
            None,
            {"prompt_tokens": 0, "completion_tokens": 0},
        ),
    )
    monkeypatch.setattr(trip_service, "ENABLE_AMAP_ENRICHMENT", True)

    def assert_no_spot_to_enrich(updated_itinerary, city=None):
        assert city == "上海"
        assert updated_itinerary.days[0].spots == []
        assert updated_itinerary.days[0].transport == []
        return updated_itinerary

    monkeypatch.setattr(
        trip_service,
        "enrich_itinerary_with_map_data",
        assert_no_spot_to_enrich,
    )

    updated = trip_service.edit_trip_itinerary(
        TripEditRequest(
            trip_id=itinerary.trip_id,
            current_itinerary=itinerary,
            user_instruction="第一天不要安排景点，改成自由活动",
            edit_scope="day_1",
        )
    )

    assert updated.days[0].spots == []
    assert updated.days[0].transport == []
    assert any("取消固定景点" in note for note in updated.days[0].notes)
