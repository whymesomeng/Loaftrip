"""共用旅行意图：解析、搜索 query、匹配断言。"""

from __future__ import annotations

import sys
from pathlib import Path


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.tools.web_search_tool import build_web_search_query  # noqa: E402
from app.eval.trip_assertions import evaluate_trip_case  # noqa: E402
from app.services.travel_intent import (  # noqa: E402
    resolve_travel_intent,
    score_candidates_against_intent,
    score_text_against_intent,
)


def test_resolve_food_and_sightseeing_intents() -> None:
    food = resolve_travel_intent(
        preferences=["美食", "小吃"],
        special_notes="想吃火锅",
    )
    assert food.primary_id == "food"
    assert "meal" in food.map_keywords
    assert food.map_keywords["meal"]

    sight = resolve_travel_intent(
        preferences=["自然风景", "拍照"],
        special_notes="想看日落",
    )
    assert sight.primary_id == "sightseeing"
    assert sight.web_boost


def test_mixed_prefs_prefer_stronger_sightseeing_primary() -> None:
    intent = resolve_travel_intent(
        preferences=["自然风景", "拍照", "美食"],
        special_notes="不想太早起床，希望安排一个适合看日落的地点。",
    )
    assert intent.primary_id == "sightseeing"
    # 主意图 boost 应占满名额，不能被 food 的「餐饮/人均」挤掉
    assert "人均" not in intent.rag_boost
    assert any(term in intent.rag_boost for term in ("景点", "打卡", "行程"))


def test_web_search_query_uses_intent_focus() -> None:
    food_q = build_web_search_query(
        destination="成都",
        preferences=["美食"],
        special_notes="火锅",
    )
    assert "美食" in food_q
    assert "成都" in food_q

    culture_q = build_web_search_query(
        destination="西安",
        preferences=["历史", "文化"],
        special_notes="想看古迹",
    )
    assert "人文" in culture_q or "古迹" in culture_q or "历史" in culture_q


def test_intent_text_match_assertion() -> None:
    intent = resolve_travel_intent(preferences=["美食"], special_notes="小吃")
    ok = score_text_against_intent("今晚安排火锅和特色小吃", intent)
    bad = score_text_against_intent("只去爬山看寺庙", intent)
    assert ok["ok"] is True
    assert bad["ok"] is False


def test_candidate_prioritization_puts_food_first() -> None:
    intent = resolve_travel_intent(preferences=["美食"])

    class Fake:
        def __init__(self, name: str, type_name: str = "") -> None:
            self.name = name
            self.type_name = type_name

    ranked = score_candidates_against_intent(
        [Fake("城墙遗址"), Fake("春熙路小吃"), Fake("博物馆")],
        intent,
    )
    assert ranked[0][1].name == "春熙路小吃"


def test_trip_assertion_require_intent_match() -> None:
    case = {
        "id": "intent_case",
        "type": "dynamic",
        "request": {
            "destination": "成都",
            "preferences": ["美食"],
            "special_notes": "想吃火锅",
        },
        "expect": {
            "day_count": 1,
            "require_tool_events": False,
            "require_intent_match": True,
        },
    }
    good = evaluate_trip_case(
        case,
        itinerary={
            "summary": "成都美食一日",
            "tips": ["火锅"],
            "days": [
                {
                    "day_index": 1,
                    "theme": "吃喝",
                    "spot_name": "宽窄巷子",
                    "meal_name": "火锅",
                    "meal_notes": "特色小吃",
                }
            ],
        },
        events=[],
    )
    assert good["passed"] is True
    assert any(c["name"] == "intent_match" and c["ok"] for c in good["checks"])

    bad = evaluate_trip_case(
        case,
        itinerary={
            "summary": "纯徒步",
            "tips": [],
            "days": [
                {
                    "day_index": 1,
                    "theme": "登山",
                    "spot_name": "山峰",
                    "meal_name": "干粮",
                }
            ],
        },
        events=[],
    )
    assert bad["passed"] is False
