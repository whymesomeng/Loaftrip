from pathlib import Path
import sys

CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models.schemas import TripRequest  # noqa: E402
from app.services.trip_preference import (  # noqa: E402
    build_landscape_tips,
    build_transport_tips,
    day_plan_density,
    instruction_avoids_landscape,
    instruction_requests_spot_change,
    is_sea_view_place,
    landscape_allowed_day_indexes,
    landscape_resolve_place_names,
    local_transport_mode_label,
    normalize_intercity_mode,
    normalize_local_transport,
    place_preference_score,
    requests_two_spots_per_day,
)


def test_day_plan_density_keeps_relaxed_sparse() -> None:
    assert day_plan_density("轻松") == {"spots": 1, "meals": 1}
    assert day_plan_density("适中") == {"spots": 2, "meals": 2}
    assert day_plan_density("紧凑") == {"spots": 2, "meals": 2}


def test_day_plan_density_honors_two_spot_notes() -> None:
    assert day_plan_density(
        "轻松",
        special_notes="需要一天游玩两个景点，上午到下午，下午到晚上",
    ) == {"spots": 2, "meals": 2}
    assert requests_two_spots_per_day("这一天需要玩两个景点") is True


def test_local_transport_mode_label() -> None:
    assert local_transport_mode_label("公共交通优先") == "公共交通"
    assert local_transport_mode_label("打车") == "打车"
    assert normalize_local_transport("地铁优先") == "公共交通优先"
    assert normalize_intercity_mode("坐高铁过去") == "高铁"


def test_place_preference_score_prefers_sea_and_avoids_viral() -> None:
    notes = "最好可以看海和看日出，避雷网红餐馆和网红景点，要当地特色菜"
    assert place_preference_score(
        name="东疆湾海滩",
        type_name="风景名胜",
        category="spot",
        special_notes=notes,
        slot="morning",
    ) > place_preference_score(
        name="网红打卡街区",
        type_name="风景名胜",
        category="spot",
        special_notes=notes,
        slot="morning",
    )
    assert place_preference_score(
        name="天津老字号特色菜馆",
        category="meal",
        special_notes=notes,
    ) > place_preference_score(
        name="海底捞火锅",
        category="meal",
        special_notes=notes,
    )


def test_landscape_schedule_supports_later_days_and_no_request() -> None:
    assert landscape_allowed_day_indexes("只有第一天看日出和看海", 4) == {1}
    assert landscape_allowed_day_indexes("尽量看海/日出", 3) == {1}
    assert landscape_allowed_day_indexes("第2天看海", 3) == {2}
    assert landscape_allowed_day_indexes("第三天看日出", 4) == {3}
    assert landscape_allowed_day_indexes("后面几天看海", 4) == {2, 3, 4}
    assert landscape_allowed_day_indexes("不要第一天看海", 3) == {2, 3}
    assert landscape_allowed_day_indexes("最后一天看日出", 3) == {3}
    assert landscape_allowed_day_indexes("每天看海", 3) == {1, 2, 3}
    # 未要求看海：滨海点不抬分也不封杀
    assert landscape_allowed_day_indexes("只要当地特色菜", 3) is None
    assert place_preference_score(
        name="东疆湾海滩",
        category="spot",
        special_notes="只要当地特色菜",
        day_index=1,
    ) == place_preference_score(
        name="五大道",
        category="spot",
        special_notes="只要当地特色菜",
        day_index=1,
    )
    assert place_preference_score(
        name="东疆湾海滩",
        category="spot",
        special_notes="第三天看海",
        day_index=3,
    ) > place_preference_score(
        name="五大道",
        category="spot",
        special_notes="第三天看海",
        day_index=3,
    )


def test_instruction_avoids_landscape() -> None:
    assert instruction_avoids_landscape("这一天不想看海和日出") is True
    assert instruction_requests_spot_change("这一天不想看海和日出") is True
    assert instruction_avoids_landscape("最好可以看海和看日出") is False
    assert instruction_avoids_landscape("不想安排太满，但想看海") is False


def test_is_sea_view_place_rejects_aquarium() -> None:
    assert is_sea_view_place("东疆湾海滩", "风景名胜") is True
    assert is_sea_view_place("天津文化中心海底世界", "科教文化服务") is False


def test_build_landscape_tips_names_places() -> None:
    tips = build_landscape_tips(
        destination="天津",
        special_notes="最好可以看海和看日出",
        sea_places=["东疆湾人造沙滩"],
        sunrise_places=["东疆湾人造沙滩", "天津之眼"],
    )
    assert any("看海安排" in tip and "东疆湾人造沙滩" in tip for tip in tips)
    assert any("看日出安排" in tip and "天津之眼" in tip for tip in tips)
    assert landscape_resolve_place_names("天津", "看海看日出")[0] == "东疆湾人造沙滩"


def test_build_transport_tips_includes_intercity_and_local() -> None:
    request = TripRequest(
        destination="大理",
        start_date="2026-04-10",
        end_date="2026-04-12",
        travelers=2,
        budget=3200,
        intercity_mode="高铁",
        local_transport="公共交通优先",
    )
    tips = build_transport_tips(request)
    assert any("高铁" in tip for tip in tips)
    assert any("地铁" in tip or "公交" in tip for tip in tips)
