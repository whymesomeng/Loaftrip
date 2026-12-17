from pathlib import Path
import sys

import pytest


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.agent_loop import AgentLoop, ToolDef  # noqa: E402
from app.agents.tools import planner_tools  # noqa: E402
from app.agents.trip_planner_agent import (  # noqa: E402
    _build_dynamic_submit_gate,
)
from app.services.place_candidate_service import (  # noqa: E402
    CityCandidatePool,
    PlaceCandidate,
    PlaceCandidateCategory,
    extract_max_spot_distance_km,
    select_spots_within_distance,
)


def build_spot(poi_id: str, name: str, lat: float, lon: float) -> PlaceCandidate:
    return PlaceCandidate(
        poi_id=poi_id,
        name=name,
        category=PlaceCandidateCategory.SPOT,
        address="测试地址",
        city="天津市",
        district="和平区",
        type_name="风景名胜",
        latitude=lat,
        longitude=lon,
        image_url=None,
    )


def build_pool(spots: list[PlaceCandidate]) -> CityCandidatePool:
    meals = [
        PlaceCandidate(
            poi_id="meal_1",
            name="测试餐厅",
            category=PlaceCandidateCategory.MEAL,
            address="餐地址",
            city="天津市",
            district="和平区",
            type_name="餐饮服务",
            latitude=39.12,
            longitude=117.20,
            image_url=None,
        )
    ]
    hotels = [
        PlaceCandidate(
            poi_id="hotel_1",
            name="测试酒店",
            category=PlaceCandidateCategory.HOTEL,
            address="酒店地址",
            city="天津市",
            district="和平区",
            type_name="住宿服务",
            latitude=39.12,
            longitude=117.20,
            image_url=None,
        )
    ]
    return CityCandidatePool(
        city="天津",
        adcode="120000",
        candidates={
            PlaceCandidateCategory.SPOT: spots,
            PlaceCandidateCategory.MEAL: meals,
            PlaceCandidateCategory.HOTEL: hotels,
        },
        minimum_counts={category: 1 for category in PlaceCandidateCategory},
    )


def test_extract_max_spot_distance_km_from_notes() -> None:
    assert extract_max_spot_distance_km("要求两个景点间隔限制为20公里之内") == 20.0
    assert extract_max_spot_distance_km("景点距离 15km 以内") == 15.0
    assert extract_max_spot_distance_km("没有距离要求") is None


def test_select_spots_within_distance_rejects_far_apart_seed() -> None:
    spots = [
        build_spot("a", "近点A", 39.12, 117.20),
        build_spot("b", "近点B", 39.13, 117.21),
        build_spot("c", "远点C", 40.00, 118.00),
    ]
    selected = select_spots_within_distance(spots, day_count=2, max_distance_km=20)
    assert selected is not None
    assert {item.poi_id for item in selected} == {"a", "b"}

    far_only = [
        build_spot("x", "远1", 39.0, 117.0),
        build_spot("y", "远2", 40.5, 118.5),
    ]
    assert select_spots_within_distance(far_only, 2, 20) is None


def test_dynamic_submit_gate_requires_web_search_and_fact_check() -> None:
    pool = build_pool([build_spot("s1", "景点1", 39.12, 117.20)])
    state = {"did_web_search": False, "fact_check_passed": False, "web_raw_parts": []}
    gate = _build_dynamic_submit_gate(
        candidate_pool=pool,
        state=state,
        max_spot_distance_km=20,
    )
    payload = {
        "summary": "测试",
        "hotel_poi_id": "hotel_1",
        "days": [
            {
                "day_index": 1,
                "theme": "t",
                "spot_poi_id": "s1",
                "meal_poi_id": "meal_1",
            }
        ],
    }
    assert "网页搜索" in (gate(payload) or "")

    state["did_web_search"] = True
    state["web_raw_parts"] = ["网页素材"]
    assert "fact_check" in (gate(payload) or "")

    state["fact_check_passed"] = True
    assert gate(payload) is None


def test_dynamic_submit_gate_requires_resolve_when_seed_infeasible() -> None:
    pool = build_pool([build_spot("s1", "景点1", 39.12, 117.20)])
    state = {
        "did_web_search": True,
        "fact_check_passed": True,
        "web_raw_parts": ["素材"],
        "resolve_successes": 0,
    }
    gate = _build_dynamic_submit_gate(
        candidate_pool=pool,
        state=state,
        max_spot_distance_km=20,
        require_resolve=True,
    )
    payload = {
        "summary": "测试",
        "hotel_poi_id": "hotel_1",
        "days": [{"day_index": 1, "spot_poi_id": "s1", "meal_poi_id": "meal_1"}],
    }
    reason = gate(payload) or ""
    assert "resolve_place_to_candidate" in reason

    state["resolve_successes"] = 1
    assert gate(payload) is None


def test_extract_place_names_from_web_text() -> None:
    from app.services.place_candidate_service import extract_place_names_from_text

    names = extract_place_names_from_text(
        "周末可去水上公园散步，顺路看看天津博物馆。"
    )
    assert "水上公园" in names
    assert "天津博物馆" in names


def test_dynamic_submit_gate_rejects_distance_violation() -> None:
    pool = build_pool(
        [
            build_spot("near", "近", 39.12, 117.20),
            build_spot("far", "远", 40.20, 118.50),
        ]
    )
    state = {"did_web_search": True, "fact_check_passed": True, "web_raw_parts": ["x"]}
    gate = _build_dynamic_submit_gate(
        candidate_pool=pool,
        state=state,
        max_spot_distance_km=20,
    )
    payload = {
        "summary": "测试",
        "hotel_poi_id": "hotel_1",
        "days": [
            {"day_index": 1, "spot_poi_id": "near", "meal_poi_id": "meal_1"},
            {"day_index": 2, "spot_poi_id": "far", "meal_poi_id": "meal_1"},
        ],
    }
    reason = gate(payload) or ""
    assert "不超过 20 公里" in reason
    assert "resolve_place_to_candidate" in reason


def test_resolve_place_tool_adds_candidate(monkeypatch) -> None:
    pool = build_pool([build_spot("s1", "景点1", 39.12, 117.20)])

    def fake_find(*, pool, place_name, category, page_size=8):
        return PlaceCandidate(
            poi_id="resolved_1",
            name=place_name,
            category=category,
            address="落地地址",
            city="天津市",
            district="和平区",
            type_name="风景名胜",
            latitude=39.125,
            longitude=117.205,
            image_url=None,
        )

    import app.services.place_candidate_service as pcs

    monkeypatch.setattr(pcs, "find_place_candidate", fake_find)

    tool = planner_tools.make_resolve_place_tool(pool)
    result = tool.handler(place_name="五大道", category="spot")
    assert "resolved_1" in result
    assert pool.has_poi("resolved_1", PlaceCandidateCategory.SPOT)


def test_resolve_place_tool_batch_preserves_order(monkeypatch) -> None:
    pool = build_pool([build_spot("s1", "景点1", 39.12, 117.20)])
    seen: list[str] = []

    def fake_find(*, pool, place_name, category, page_size=8):
        seen.append(place_name)
        return PlaceCandidate(
            poi_id=f"id-{place_name}",
            name=place_name,
            category=category,
            address="地址",
            city="天津市",
            district="和平区",
            type_name="风景名胜",
            latitude=39.12,
            longitude=117.20,
            image_url=None,
        )

    import app.services.place_candidate_service as pcs
    import json

    monkeypatch.setattr(pcs, "find_place_candidate", fake_find)
    tool = planner_tools.make_resolve_place_tool(pool)
    payload = json.loads(
        tool.handler(
            places=[
                {"place_name": "五大道", "category": "spot"},
                {"place_name": "意式风情区", "category": "spot"},
                {"place_name": "古文化街", "category": "spot"},
            ]
        )
    )
    assert [item["name"] for item in payload["results"]] == [
        "五大道",
        "意式风情区",
        "古文化街",
    ]
    assert payload["added_count"] == 3
    assert len(seen) == 3


def test_agent_loop_rejects_submit_via_gate(monkeypatch) -> None:
    calls = {"n": 0}

    def fake_chat(self, messages, tools=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "1",
                                    "type": "function",
                                    "function": {
                                        "name": "submit_dynamic_itinerary",
                                        "arguments": '{"summary":"x","hotel_poi_id":"h","days":[]}',
                                    },
                                }
                            ],
                        },
                    }
                ],
            }
        return {
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "2",
                                "type": "function",
                                "function": {
                                    "name": "submit_dynamic_itinerary",
                                    "arguments": '{"summary":"ok","hotel_poi_id":"h","days":[{"day_index":1}]}',
                                },
                            }
                        ],
                    },
                }
            ],
        }

    monkeypatch.setattr(AgentLoop, "_chat", fake_chat)
    gate_state = {"allow": False}

    def gate(args):
        if not gate_state["allow"]:
            gate_state["allow"] = True
            return "先做网页搜索"
        return None

    loop = AgentLoop(api_key="k", base_url="http://example.test", model="m", timeout=5)
    result, usage = loop.run(
        system_prompt="s",
        task_prompt="t",
        tools=[
            ToolDef(
                name="submit_dynamic_itinerary",
                description="submit",
                parameters={"type": "object", "properties": {}},
                handler=lambda **kw: kw,
            )
        ],
        submit_tool_name="submit_dynamic_itinerary",
        max_iterations=3,
        submit_gate=gate,
    )

    assert result is not None
    assert result["summary"] == "ok"
    assert usage["prompt_tokens"] == 2
