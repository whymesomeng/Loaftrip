"""行程端到端 live：真实调用规划链路。"""

from __future__ import annotations

import json
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.eval.trip_assertions import evaluate_trip_case, summarize_results
from app.eval_hub.paths import TRIP_LIVE_CASES
from app.eval_hub.types import LayerReport
from app.models.schemas import TripRequest
from app.services.agent_session_service import AgentSessionRecorder
from app.services.city_registry_service import CityCoverageTier
from app.services.city_resolver_service import (
    CityResolutionUnavailableError,
    resolve_city,
)
from app.services.place_candidate_service import (
    CandidateCollectionUnavailableError,
    CityCandidatePool,
    PlaceCandidateCategory,
    collect_city_candidate_pool,
)
from app.services.trip_service import (
    DynamicConstraintUnsatisfiedError,
    generate_dynamic_trip_itinerary,
    generate_trip_itinerary,
)


class _AutoApproveRecorder(AgentSessionRecorder):
    """评测用：HITL 确认一律自动放行，避免卡住无头运行。"""

    def request_tool_confirm(
        self,
        *,
        tool_name: str,
        tool_call_id: str,
        args_summary: str,
        reason: str | None = None,
        iteration: int | None = None,
        timeout_seconds: float = 300.0,
    ) -> bool:
        from app.agents.events import AgentEvent, AgentEventType

        self.emit(
            AgentEvent(
                type=AgentEventType.TOOL_CONFIRM_REQUIRED,
                iteration=iteration,
                tool_name=tool_name,
                tool_call_id=tool_call_id,
                args_summary=args_summary,
                reason=reason,
                data={"timeout_seconds": timeout_seconds, "auto_approved": True},
            )
        )
        return True


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def build_trip_request(case: dict[str, Any]) -> TripRequest:
    """把 live case.request 转成 TripRequest（days → start/end_date）。"""
    raw = dict(case.get("request") or {})
    days = int(raw.pop("days", case.get("expect", {}).get("day_count") or 2))
    days = max(days, 1)
    start = date.today() + timedelta(days=14)
    end = start + timedelta(days=days - 1)
    return TripRequest(
        destination=str(raw.get("destination") or ""),
        start_date=start,
        end_date=end,
        travelers=int(raw.get("travelers") or 2),
        budget=float(raw.get("budget") or 3000),
        preferences=list(raw.get("preferences") or []),
        pace=raw.get("pace"),
        dietary_preferences=list(raw.get("dietary_preferences") or []),
        hotel_level=raw.get("hotel_level"),
        special_notes=raw.get("special_notes"),
    )


def _pool_poi_ids(pool: CityCandidatePool) -> set[str]:
    ids: set[str] = set()
    for category in PlaceCandidateCategory:
        for item in pool.candidates_for(category):
            if item.poi_id:
                ids.add(str(item.poi_id))
    return ids


def _events_as_dicts(recorder: AgentSessionRecorder) -> list[dict[str, Any]]:
    return [event.model_dump(mode="json") for event in recorder.events]


def _token_usage_for_assert(itinerary_payload: dict[str, Any]) -> dict[str, int]:
    usage = itinerary_payload.get("token_usage") or {}
    if not isinstance(usage, dict):
        return {"prompt_tokens": 0, "completion_tokens": 0}
    prompt = (
        int(usage.get("rewrite_prompt_tokens") or 0)
        + int(usage.get("embedding_prompt_tokens") or 0)
        + int(usage.get("planner_prompt_tokens") or 0)
        + int(usage.get("rerank_prompt_tokens") or 0)
    )
    completion = (
        int(usage.get("rewrite_completion_tokens") or 0)
        + int(usage.get("embedding_completion_tokens") or 0)
        + int(usage.get("planner_completion_tokens") or 0)
        + int(usage.get("rerank_completion_tokens") or 0)
    )
    return {"prompt_tokens": prompt, "completion_tokens": completion}


def run_live_case(case: dict[str, Any]) -> dict[str, Any]:
    """执行单条 live 用例并返回断言结果。"""
    case_id = case.get("id")
    started = time.perf_counter()
    try:
        request = build_trip_request(case)
        city_resolution = resolve_city(request.destination)
        normalized = request.model_copy(update={"destination": city_resolution.city})

        candidate_pool: CityCandidatePool | None = None
        candidate_poi_ids: set[str] | None = None

        if city_resolution.tier is CityCoverageTier.INSUFFICIENT_DATA:
            raise ValueError(
                f"目的地不可规划: {city_resolution.city} "
                f"(tier={city_resolution.tier.value})"
            )

        if city_resolution.tier is CityCoverageTier.DYNAMIC:
            candidate_pool = collect_city_candidate_pool(
                city=city_resolution.city,
                adcode=city_resolution.adcode,
                administrative_level=city_resolution.administrative_level,
                preferences=list(request.preferences or []),
                pace=request.pace,
                special_notes=request.special_notes,
                dietary_preferences=list(request.dietary_preferences or []),
            )
            if not candidate_pool.meets_minimum:
                raise ValueError(
                    f"候选不足: {city_resolution.city}; shortages={candidate_pool.shortages}"
                )
            candidate_poi_ids = _pool_poi_ids(candidate_pool)

        kind = (
            "dynamic_planner"
            if city_resolution.tier is CityCoverageTier.DYNAMIC
            else "curated_planner"
        )
        recorder = _AutoApproveRecorder(
            kind=kind,
            destination=city_resolution.city,
            request_payload=normalized.model_dump(mode="json"),
        )

        if city_resolution.tier is CityCoverageTier.DYNAMIC:
            assert candidate_pool is not None
            itinerary = generate_dynamic_trip_itinerary(
                normalized,
                candidate_pool,
                recorder=recorder,
            )
        else:
            itinerary = generate_trip_itinerary(normalized, recorder=recorder)

        payload = itinerary.model_dump(mode="json")
        result = evaluate_trip_case(
            case,
            itinerary=payload,
            events=_events_as_dicts(recorder),
            token_usage=_token_usage_for_assert(payload),
            candidate_poi_ids=candidate_poi_ids,
        )
        result["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
        result["destination_resolved"] = city_resolution.city
        result["coverage_tier"] = city_resolution.tier.value
        result["mode"] = "live"
        return result
    except (
        CityResolutionUnavailableError,
        CandidateCollectionUnavailableError,
        DynamicConstraintUnsatisfiedError,
        ValueError,
        Exception,
    ) as exc:
        return {
            "id": case_id,
            "type": case.get("type"),
            "mode": "live",
            "passed": False,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "checks": [
                {
                    "name": "live_execution",
                    "ok": False,
                    "detail": f"{type(exc).__name__}: {exc}",
                }
            ],
            "error": f"{type(exc).__name__}: {exc}",
        }


def run_trip_live_layer(
    *,
    cases_path: Path = TRIP_LIVE_CASES,
    fail_under: float = 1.0,
    case_ids: list[str] | None = None,
) -> LayerReport:
    try:
        cases = _load_json(cases_path)
        if not isinstance(cases, list):
            raise ValueError("trip live cases must be a JSON list")
        selected = [
            case
            for case in cases
            if case.get("mode", "live") == "live"
            and (not case_ids or case.get("id") in case_ids)
        ]
        if not selected:
            return LayerReport(
                layer_id="trip_live",
                passed=True,
                skipped=True,
                skip_reason="没有可执行的 live 用例",
                summary={"total": 0, "passed": 0, "failed": 0, "pass_rate": 1.0},
            )

        results = [run_live_case(case) for case in selected]
        summary = summarize_results(results)
        summary["avg_latency_ms"] = (
            round(
                sum(float(item.get("latency_ms") or 0) for item in results)
                / len(results),
                1,
            )
            if results
            else 0.0
        )
        passed = summary["pass_rate"] + 1e-9 >= fail_under
        return LayerReport(
            layer_id="trip_live",
            passed=passed,
            summary=summary,
            results=results,
        )
    except Exception as exc:
        return LayerReport(
            layer_id="trip_live",
            passed=False,
            error=f"{type(exc).__name__}: {exc}",
        )
