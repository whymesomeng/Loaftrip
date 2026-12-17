"""行程黄金集：离线 fixture 断言。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.eval.trip_assertions import evaluate_trip_case, summarize_results
from app.eval_hub.paths import FIXTURES_DIR, TRIP_GOLDEN_CASES
from app.eval_hub.types import LayerReport


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def run_fixture_cases(
    cases: list[dict[str, Any]],
    *,
    fixtures_dir: Path = FIXTURES_DIR,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for case in cases:
        mode = case.get("mode", "fixture")
        if mode != "fixture":
            results.append(
                {
                    "id": case.get("id"),
                    "passed": False,
                    "checks": [
                        {
                            "name": "mode_supported",
                            "ok": False,
                            "detail": f"unsupported mode={mode} in fixture runner",
                        }
                    ],
                }
            )
            continue

        fixture_name = case.get("fixture")
        if not fixture_name:
            results.append(
                {
                    "id": case.get("id"),
                    "passed": False,
                    "checks": [
                        {
                            "name": "fixture",
                            "ok": False,
                            "detail": "case.fixture missing",
                        }
                    ],
                }
            )
            continue

        path = fixtures_dir / str(fixture_name)
        if not path.exists():
            results.append(
                {
                    "id": case.get("id"),
                    "passed": False,
                    "checks": [
                        {
                            "name": "fixture",
                            "ok": False,
                            "detail": f"missing fixture: {path}",
                        }
                    ],
                }
            )
            continue

        fixture = _load_json(path)
        if not isinstance(fixture, dict):
            results.append(
                {
                    "id": case.get("id"),
                    "passed": False,
                    "checks": [
                        {
                            "name": "fixture",
                            "ok": False,
                            "detail": f"fixture must be object: {path}",
                        }
                    ],
                }
            )
            continue

        candidate_ids = fixture.get("candidate_poi_ids")
        result = evaluate_trip_case(
            case,
            itinerary=fixture.get("itinerary"),
            events=list(fixture.get("events") or []),
            token_usage=dict(fixture.get("token_usage") or {}),
            candidate_poi_ids=(
                {str(item) for item in candidate_ids}
                if isinstance(candidate_ids, list)
                else None
            ),
        )
        results.append(result)
    return results


def run_trip_golden_layer(
    *,
    cases_path: Path = TRIP_GOLDEN_CASES,
    fixtures_dir: Path = FIXTURES_DIR,
    fail_under: float = 1.0,
) -> LayerReport:
    try:
        cases = _load_json(cases_path)
        if not isinstance(cases, list):
            raise ValueError("trip golden cases must be a JSON list")
        results = run_fixture_cases(cases, fixtures_dir=fixtures_dir)
        summary = summarize_results(results)
        passed = summary["pass_rate"] + 1e-9 >= fail_under
        return LayerReport(
            layer_id="trip_golden",
            passed=passed,
            summary=summary,
            results=results,
        )
    except Exception as exc:
        return LayerReport(
            layer_id="trip_golden",
            passed=False,
            error=f"{type(exc).__name__}: {exc}",
        )
