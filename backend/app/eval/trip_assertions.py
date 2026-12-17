"""M4：行程 / Agent 黄金集的机器可判断言。

不依赖真实 LLM：对 itinerary + events + token_usage 做结构性门禁。
对齐 Deep Agents / Pi「可观测事件 + 回归门禁」思路，但保持离线可跑。
"""

from __future__ import annotations

from typing import Any


def _as_text_blob(itinerary: dict[str, Any]) -> str:
    parts: list[str] = [str(itinerary.get("summary") or "")]
    for tip in itinerary.get("tips") or []:
        parts.append(str(tip))
    for day in itinerary.get("days") or []:
        if not isinstance(day, dict):
            continue
        for key in (
            "theme",
            "daily_note",
            "spot_name",
            "spot_description",
            "meal_name",
            "meal_notes",
            "spot_reason",
        ):
            parts.append(str(day.get(key) or ""))
        for spot in day.get("spots") or []:
            if isinstance(spot, dict):
                parts.append(str(spot.get("name") or ""))
                parts.append(str(spot.get("description") or ""))
        for meal in day.get("meals") or []:
            if isinstance(meal, dict):
                parts.append(str(meal.get("name") or ""))
    return "\n".join(parts)


def _event_types(events: list[dict[str, Any]]) -> list[str]:
    return [str(event.get("type") or "") for event in events]


def _tool_names(events: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for event in events:
        if event.get("type") in {
            "tool_execution_start",
            "tool_execution_end",
            "submit_accepted",
            "submit_rejected",
        }:
            name = event.get("tool_name")
            if name:
                names.append(str(name))
    return names


def evaluate_trip_case(
    case: dict[str, Any],
    *,
    itinerary: dict[str, Any] | None,
    events: list[dict[str, Any]] | None = None,
    token_usage: dict[str, int] | None = None,
    candidate_poi_ids: set[str] | None = None,
) -> dict[str, Any]:
    """对单条黄金用例输出检查明细与是否通过。"""
    expect = case.get("expect") or {}
    events = events or []
    token_usage = token_usage or {}
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    # 1) 必须产出行程
    add("has_itinerary", itinerary is not None, "缺少 itinerary" if itinerary is None else "")
    if itinerary is None:
        return {
            "id": case.get("id"),
            "passed": False,
            "checks": checks,
        }

    days = itinerary.get("days") or []
    day_count = int(expect.get("day_count") or 0)
    if day_count:
        add(
            "day_count",
            isinstance(days, list) and len(days) == day_count,
            f"expected={day_count}, actual={len(days) if isinstance(days, list) else 'n/a'}",
        )

    # 2) 关键词（任意命中）
    required_any = list(expect.get("required_name_keywords_any") or [])
    if required_any:
        blob = _as_text_blob(itinerary)
        hit = any(keyword in blob for keyword in required_any)
        add(
            "required_name_keywords_any",
            hit,
            f"need any of {required_any}",
        )

    # 3) 禁止串城污染词
    forbid_keywords = list(expect.get("forbid_keywords") or [])
    if forbid_keywords:
        blob = _as_text_blob(itinerary)
        offenders = [keyword for keyword in forbid_keywords if keyword in blob]
        add(
            "forbid_keywords",
            not offenders,
            f"offenders={offenders}" if offenders else "",
        )

    # 4) 动态 POI 必须落在候选池
    if expect.get("forbid_invented_poi"):
        if candidate_poi_ids is None:
            add(
                "forbid_invented_poi",
                False,
                "未提供 candidate_poi_ids，无法校验",
            )
        else:
            used: list[str] = []
            for day in days:
                if not isinstance(day, dict):
                    continue
                for key in ("spot_poi_id", "meal_poi_id"):
                    value = day.get(key)
                    if value:
                        used.append(str(value))
                for spot in day.get("spots") or []:
                    if isinstance(spot, dict) and spot.get("poi_id"):
                        used.append(str(spot["poi_id"]))
                for meal in day.get("meals") or []:
                    if isinstance(meal, dict) and meal.get("poi_id"):
                        used.append(str(meal["poi_id"]))
            hotel = itinerary.get("hotel_poi_id") or (
                (itinerary.get("hotel") or {}).get("poi_id")
                if isinstance(itinerary.get("hotel"), dict)
                else None
            )
            if hotel:
                used.append(str(hotel))
            missing = sorted({poi for poi in used if poi not in candidate_poi_ids})
            add(
                "forbid_invented_poi",
                not missing,
                f"invented={missing}" if missing else "",
            )

    # 5) 工具合规
    must_tools = list(expect.get("must_use_tools") or [])
    if must_tools:
        used_tools = set(_tool_names(events))
        missing_tools = [name for name in must_tools if name not in used_tools]
        add(
            "must_use_tools",
            not missing_tools,
            f"missing={missing_tools}; seen={sorted(used_tools)}",
        )

    # 6) 阶段顺序（M3）
    required_phases = list(expect.get("required_phases") or [])
    if required_phases:
        phases = [
            str((event.get("data") or {}).get("phase") or "")
            for event in events
            if event.get("type") == "phase_start"
        ]
        ok = True
        cursor = 0
        for phase in required_phases:
            try:
                idx = phases.index(phase, cursor)
            except ValueError:
                ok = False
                break
            cursor = idx + 1
        add(
            "required_phases",
            ok,
            f"expected_order={required_phases}, actual={phases}",
        )

    # 7) Token 上限
    max_prompt = expect.get("max_prompt_tokens")
    if max_prompt is not None:
        prompt_tokens = int(token_usage.get("prompt_tokens") or 0)
        add(
            "max_prompt_tokens",
            prompt_tokens <= int(max_prompt),
            f"prompt_tokens={prompt_tokens}, limit={max_prompt}",
        )

    # 8) 事件完整性
    if expect.get("require_tool_events", True):
        types = set(_event_types(events))
        has_tools = (
            "tool_execution_start" in types
            or "tool_execution_end" in types
            or "submit_accepted" in types
            or "phase_start" in types
        )
        add("require_tool_events", has_tools, f"types={sorted(types)}")

    if expect.get("require_session_end"):
        types = set(_event_types(events))
        add("require_session_end", "session_end" in types, "")

    # 9) tips 必须是 list
    tips = itinerary.get("tips")
    if "tips" in itinerary:
        add("tips_is_list", isinstance(tips, list), f"type={type(tips).__name__}")

    # 10) 意图匹配断言（可选）：用 request 偏好/备注解析意图，检查行程文本是否命中
    if expect.get("require_intent_match"):
        from app.services.travel_intent import (
            resolve_travel_intent,
            score_text_against_intent,
        )

        request = case.get("request") or {}
        intent = resolve_travel_intent(
            preferences=list(request.get("preferences") or []),
            pace=request.get("pace"),
            special_notes=request.get("special_notes"),
            dietary_preferences=list(request.get("dietary_preferences") or []),
        )
        score = score_text_against_intent(_as_text_blob(itinerary), intent)
        add(
            "intent_match",
            bool(score.get("ok")),
            str(score.get("detail") or ""),
        )

    passed = all(item["ok"] for item in checks)
    return {
        "id": case.get("id"),
        "type": case.get("type"),
        "passed": passed,
        "checks": checks,
    }


def summarize_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(results)
    passed = sum(1 for item in results if item.get("passed"))
    failed_ids = [item.get("id") for item in results if not item.get("passed")]
    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "pass_rate": (passed / total) if total else 0.0,
        "failed_ids": failed_ids,
    }
