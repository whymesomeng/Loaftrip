"""M4：行程黄金集结构门禁（离线，不调用 LLM）。"""

from pathlib import Path
import json
import sys

import pytest


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.eval.trip_assertions import evaluate_trip_case, summarize_results  # noqa: E402
from scripts.run_trip_eval import run_fixture_cases  # noqa: E402


CASES_PATH = BACKEND_DIR / "eval" / "trip_golden_cases.json"
FIXTURES_DIR = BACKEND_DIR / "eval" / "fixtures"


def _load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))


def test_trip_golden_cases_are_well_formed() -> None:
    cases = _load_cases()
    assert len(cases) >= 5
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))
    for case in cases:
        assert case.get("type") in {"curated", "dynamic"}
        assert case.get("mode") == "fixture"
        assert case.get("fixture")
        assert (FIXTURES_DIR / case["fixture"]).exists()
        assert isinstance(case.get("expect"), dict)
        assert case["expect"].get("day_count")


def test_trip_golden_offline_suite_passes() -> None:
    cases = _load_cases()
    results = run_fixture_cases(cases, fixtures_dir=FIXTURES_DIR)
    summary = summarize_results(results)
    assert summary["failed"] == 0, summary["failed_ids"]
    assert summary["pass_rate"] == 1.0


def test_invented_poi_is_rejected() -> None:
    case = {
        "id": "invented_poi",
        "type": "dynamic",
        "expect": {
            "day_count": 1,
            "forbid_invented_poi": True,
            "require_tool_events": False,
        },
    }
    itinerary = {
        "summary": "x",
        "tips": ["y"],
        "hotel_poi_id": "hotel_real",
        "days": [
            {
                "day_index": 1,
                "theme": "t",
                "spot_poi_id": "fake_spot",
                "spot_reason": "r",
                "meal_poi_id": "meal_real",
                "meal_notes": "n",
                "daily_note": "d",
            }
        ],
    }
    result = evaluate_trip_case(
        case,
        itinerary=itinerary,
        events=[],
        candidate_poi_ids={"hotel_real", "meal_real"},
    )
    assert result["passed"] is False
    poi_check = next(item for item in result["checks"] if item["name"] == "forbid_invented_poi")
    assert poi_check["ok"] is False


def test_phase_order_assertion() -> None:
    case = {
        "id": "phase_order",
        "expect": {
            "day_count": 1,
            "required_phases": ["research", "plan", "verify"],
            "require_tool_events": False,
        },
    }
    itinerary = {
        "summary": "s",
        "tips": [],
        "days": [{"day_index": 1, "theme": "t"}],
    }
    bad_events = [
        {"type": "phase_start", "data": {"phase": "plan"}},
        {"type": "phase_start", "data": {"phase": "research"}},
    ]
    bad = evaluate_trip_case(case, itinerary=itinerary, events=bad_events)
    assert bad["passed"] is False

    good_events = [
        {"type": "phase_start", "data": {"phase": "research"}},
        {"type": "phase_start", "data": {"phase": "plan"}},
        {"type": "phase_start", "data": {"phase": "verify"}},
    ]
    good = evaluate_trip_case(case, itinerary=itinerary, events=good_events)
    assert good["passed"] is True


@pytest.mark.parametrize("case_id", [case["id"] for case in _load_cases()])
def test_each_golden_fixture_exists_and_matches_day_count(case_id: str) -> None:
    case = next(item for item in _load_cases() if item["id"] == case_id)
    fixture = json.loads((FIXTURES_DIR / case["fixture"]).read_text(encoding="utf-8"))
    days = (fixture.get("itinerary") or {}).get("days") or []
    assert len(days) == int(case["expect"]["day_count"])
