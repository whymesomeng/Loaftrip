"""将现有服务能力封装为 ReAct agent 的 tools。

每个 ToolDef 对应一个 OpenAI function calling 格式的工具，
handler 调用项目已有的服务函数（RAG / 天气 / 联网搜索 / 候选池）。
"""

from __future__ import annotations

import json
from typing import Any

from app.agents.agent_loop import ToolDef
from app.agents.tools.rag_tool import get_destination_guide_context
from app.agents.tools.web_search_tool import search_web
from app.services.weather_service import get_weather_forecast


def _format_weather_result(data: dict[str, Any]) -> str:
    """把天气 dict 格式化为 LLM 易读的文本。"""
    lines = [f"城市：{data.get('city', '未知')}"]
    for day in data.get("days", []):
        lines.append(
            f"  {day.get('date', '')}：白天{day.get('day_weather', '')}"
            f" {day.get('day_temp', '')}°C，夜间{day.get('night_weather', '')}"
            f" {day.get('night_temp', '')}°C"
        )
    return "\n".join(lines)


def _format_web_results(results: list[dict[str, str]]) -> str:
    """把联网搜索结果格式化为 LLM 易读的文本。"""
    if not results:
        return "未找到相关搜索结果。"
    lines = []
    for i, item in enumerate(results, 1):
        lines.append(f"{i}. {item.get('title', '')}\n   {item.get('snippet', '')}")
    return "\n".join(lines)


def make_search_travel_guide_tool(
    rag_collector: list[str] | None = None,
    usage_collector: dict[str, int] | None = None,
) -> ToolDef:
    """创建本地攻略检索 tool。

    Args:
        rag_collector: 可变列表，用于收集所有检索到的上下文（供后续 fallback 使用）。
        usage_collector: 可变 dict，用于累加 RAG 的 token usage。
    """
    _collector = rag_collector if rag_collector is not None else []
    _usage = usage_collector if usage_collector is not None else {
        "rewrite_prompt_tokens": 0,
        "rewrite_completion_tokens": 0,
        "rerank_prompt_tokens": 0,
        "rerank_completion_tokens": 0,
        "embedding_prompt_tokens": 0,
        "embedding_completion_tokens": 0,
    }

    def handler(
        destination: str,
        preferences: str = "",
        pace: str = "",
        special_notes: str = "",
        top_k: int = 5,
    ) -> str:
        pref_list = [p.strip() for p in preferences.split("、") if p.strip()] if preferences else None
        contexts, rewrite_usage, rerank_usage, embedding_usage = get_destination_guide_context(
            destination=destination,
            preferences=pref_list,
            pace=pace or None,
            special_notes=special_notes or None,
            top_k=top_k,
        )
        # 收集上下文和 usage
        _collector.extend(contexts)
        _usage["rewrite_prompt_tokens"] += rewrite_usage.get("prompt_tokens", 0)
        _usage["rewrite_completion_tokens"] += rewrite_usage.get("completion_tokens", 0)
        _usage["rerank_prompt_tokens"] += rerank_usage.get("prompt_tokens", 0)
        _usage["rerank_completion_tokens"] += rerank_usage.get("completion_tokens", 0)
        _usage["embedding_prompt_tokens"] += embedding_usage.get("prompt_tokens", 0)
        _usage["embedding_completion_tokens"] += embedding_usage.get("completion_tokens", 0)

        if not contexts:
            return f'未检索到关于"{destination}"的本地攻略。'
        return f"检索到 {len(contexts)} 条本地攻略片段：\n\n" + "\n\n".join(contexts)

    return ToolDef(
        name="search_travel_guide",
        description=(
            "从本地向量库检索旅行攻略片段（景点、餐饮、住宿等）。"
            "输入目的地名称和可选的偏好/节奏/备注，返回相关攻略文本。"
            "在生成行程前应先调用此工具获取真实商户名和景点信息。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "destination": {
                    "type": "string",
                    "description": "目的地城市名称，如 天津、北京",
                },
                "preferences": {
                    "type": "string",
                    "description": "旅行偏好，用顿号分隔，如 美食、摄影",
                },
                "pace": {
                    "type": "string",
                    "description": "旅行节奏：轻松/适中/紧凑",
                },
                "special_notes": {
                    "type": "string",
                    "description": "额外备注，如\"想看日落\"",
                },
                "top_k": {
                    "type": "integer",
                    "description": "检索条数，默认5",
                    "default": 5,
                },
            },
            "required": ["destination"],
        },
        handler=handler,
    )


def make_get_weather_tool() -> ToolDef:
    """创建天气查询 tool。"""

    def handler(city: str) -> str:
        try:
            data = get_weather_forecast(city)
            return _format_weather_result(data)
        except Exception as exc:
            return f"天气查询失败: {type(exc).__name__}: {exc}"

    return ToolDef(
        name="get_weather_forecast",
        description=(
            "查询指定城市未来几天的天气预报。"
            "在规划行程时可以调用此工具了解天气情况，用于安排室内/室外活动。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "city": {
                    "type": "string",
                    "description": "城市名称，如\"天津\"",
                },
            },
            "required": ["city"],
        },
        handler=handler,
    )


def make_web_search_tool() -> ToolDef:
    """创建联网搜索 tool。"""

    def handler(query: str, max_results: int = 5) -> str:
        from app.config import WEB_SEARCH_API_KEY, WEB_SEARCH_ENABLED, WEB_SEARCH_PROVIDER

        if not WEB_SEARCH_ENABLED:
            return "网页搜索未启用（WEB_SEARCH_ENABLED=false），无法获取参考资料。"
        if WEB_SEARCH_PROVIDER in {"tavily", "bocha", "serper"} and not WEB_SEARCH_API_KEY:
            return (
                f"缺少 WEB_SEARCH_API_KEY（provider={WEB_SEARCH_PROVIDER}），"
                "无法完成网页搜索。"
            )
        try:
            results = search_web(query=query, max_results=max_results)
            return _format_web_results(results)
        except Exception as exc:
            return f"联网搜索失败: {type(exc).__name__}: {exc}"

    return ToolDef(
        name="web_search",
        description=(
            "联网搜索旅行相关信息（景点推荐、美食攻略、聚类游玩区域、季节性建议等）。"
            "动态城市规划应以网页搜索参考资料为主：先搜索再选点；"
            "搜索到的地名需通过 resolve_place_to_candidate 落地为真实 POI 后才能选用。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "搜索关键词，如天津秋季景点推荐 20公里内",
                },
                "max_results": {
                    "type": "integer",
                    "description": "最大返回条数，默认5",
                    "default": 5,
                },
            },
            "required": ["query"],
        },
        handler=handler,
    )


def make_resolve_place_tool(candidate_pool) -> ToolDef:
    """把网页搜索得到的地名落地为高德 POI，并写入动态候选池。

    支持单条（place_name+category）或批量（places[]），批量可一次落地多点，
    避免弱模型每轮只 resolve 一个地名而烧尽迭代。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from app.services.place_candidate_service import (
        PlaceCandidateCategory,
        find_place_candidate,
    )

    def _result_from_candidate(
        place_name: str,
        cleaned_category: str,
        candidate,
    ) -> dict[str, Any]:
        if candidate is None:
            return {
                "status": "not_found",
                "place_name": place_name,
                "category": cleaned_category,
                "message": (
                    f"未能将「{place_name}」落地为 {cleaned_category} POI。"
                    "请换更具体的地名。"
                ),
            }
        return {
            "status": "added",
            "poi_id": candidate.poi_id,
            "name": candidate.name,
            "category": candidate.category.value,
            "district": candidate.district or "",
            "address": candidate.address or "",
            "type": candidate.type_name or "",
            "latitude": candidate.latitude,
            "longitude": candidate.longitude,
            "message": "已写入候选池，后续提交可使用该 poi_id。",
        }

    def _parse_category(place_name: str, category: str) -> tuple[Any, dict[str, Any] | None]:
        cleaned_category = (category or "").strip().lower()
        try:
            return PlaceCandidateCategory(cleaned_category), None
        except ValueError:
            return None, {
                "status": "error",
                "place_name": place_name,
                "message": f"category 无效：{category}。仅支持 spot / meal / hotel。",
            }

    def _resolve_one(place_name: str, category: str) -> dict[str, Any]:
        place_category, error = _parse_category(place_name, category)
        if error is not None:
            return error
        assert place_category is not None
        candidate = find_place_candidate(
            pool=candidate_pool,
            place_name=place_name,
            category=place_category,
        )
        if candidate is not None:
            candidate_pool.add_candidate(candidate)
        return _result_from_candidate(
            place_name,
            place_category.value,
            candidate,
        )

    def _resolve_batch(jobs: list[tuple[str, str]]) -> list[dict[str, Any]]:
        """并行检索，再按输入顺序串行写入候选池，避免池并发写冲突。"""
        if len(jobs) == 1:
            return [_resolve_one(jobs[0][0], jobs[0][1])]

        parsed: list[tuple[str, Any, dict[str, Any] | None]] = []
        for name, cat in jobs:
            place_category, error = _parse_category(name, cat)
            parsed.append((name, place_category, error))

        found: dict[int, Any] = {}
        searchable = [
            (index, name, category)
            for index, (name, category, error) in enumerate(parsed)
            if error is None and category is not None
        ]
        workers = min(6, max(1, len(searchable)))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_map = {
                executor.submit(
                    find_place_candidate,
                    pool=candidate_pool,
                    place_name=name,
                    category=category,
                ): index
                for index, name, category in searchable
            }
            for future in as_completed(future_map):
                index = future_map[future]
                try:
                    found[index] = future.result()
                except Exception:
                    found[index] = None

        items: list[dict[str, Any]] = []
        for index, (name, category, error) in enumerate(parsed):
            if error is not None:
                items.append(error)
                continue
            assert category is not None
            candidate = found.get(index)
            if candidate is not None:
                candidate_pool.add_candidate(candidate)
            items.append(_result_from_candidate(name, category.value, candidate))
        return items

    def handler(
        place_name: str = "",
        category: str = "",
        places: list[dict[str, Any]] | None = None,
    ) -> str:
        jobs: list[tuple[str, str]] = []
        if places:
            for item in places[:12]:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("place_name") or "").strip()
                cat = str(item.get("category") or "").strip()
                if name and cat:
                    jobs.append((name, cat))
        elif place_name and category:
            jobs.append((place_name, category))
        else:
            return (
                "参数不足：请传 place_name+category，或 places="
                "[{place_name, category}, ...]。"
            )

        items = _resolve_batch(jobs)
        added = sum(1 for item in items if item.get("status") == "added")
        payload = {
            "results": items,
            "added_count": added,
            "next_step": (
                "若景点/餐饮/住宿已够排满行程，立即 fact_check_itinerary，"
                "通过后 submit_dynamic_itinerary；不要继续逐个 resolve。"
            ),
        }
        return json.dumps(payload, ensure_ascii=False)

    return ToolDef(
        name="resolve_place_to_candidate",
        description=(
            "将网页搜索得到的景点/餐厅/酒店名称落地为真实 POI 并写入候选池。"
            "优先一次传入 places 数组批量落地（最多 12 个），避免逐个调用。"
            "凑齐行程所需地点后应立刻 fact_check，不要反复 resolve。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "places": {
                    "type": "array",
                    "description": "批量落地列表，推荐使用",
                    "items": {
                        "type": "object",
                        "properties": {
                            "place_name": {"type": "string"},
                            "category": {
                                "type": "string",
                                "enum": ["spot", "meal", "hotel"],
                            },
                        },
                        "required": ["place_name", "category"],
                    },
                },
                "place_name": {
                    "type": "string",
                    "description": "单条模式：地点名称（无 places 时使用）",
                },
                "category": {
                    "type": "string",
                    "enum": ["spot", "meal", "hotel"],
                    "description": "单条模式：spot / meal / hotel",
                },
            },
        },
        handler=handler,
    )


def make_check_spot_distances_tool(candidate_pool) -> ToolDef:
    """检查一组景点 POI 是否满足最大间距约束。"""
    from app.services.place_candidate_service import (
        PlaceCandidateCategory,
        haversine_km,
    )

    def handler(spot_poi_ids: list[str], max_distance_km: float) -> str:
        if max_distance_km <= 0:
            return "max_distance_km 必须大于 0。"
        if not spot_poi_ids:
            return "spot_poi_ids 不能为空。"

        spot_map = {
            item.poi_id: item
            for item in candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
        }
        missing = [poi_id for poi_id in spot_poi_ids if poi_id not in spot_map]
        if missing:
            return (
                "以下 spot_poi_id 不在候选池中（需先 resolve_place_to_candidate）："
                + "、".join(missing)
            )

        selected = [spot_map[poi_id] for poi_id in spot_poi_ids]
        violations: list[dict[str, object]] = []
        max_pair = 0.0
        for i, left in enumerate(selected):
            for right in selected[i + 1 :]:
                distance = haversine_km(
                    left.latitude,
                    left.longitude,
                    right.latitude,
                    right.longitude,
                )
                max_pair = max(max_pair, distance)
                if distance > max_distance_km:
                    violations.append(
                        {
                            "from": left.name,
                            "from_poi_id": left.poi_id,
                            "to": right.name,
                            "to_poi_id": right.poi_id,
                            "distance_km": round(distance, 2),
                        }
                    )

        payload = {
            "ok": not violations,
            "max_pairwise_km": round(max_pair, 2),
            "limit_km": max_distance_km,
            "violations": violations,
        }
        if violations:
            payload["message"] = (
                f"存在超过 {max_distance_km}km 的景点对，"
                "请 web_search 寻找更近的景点簇，并用 resolve_place_to_candidate 落地后重排。"
            )
        else:
            payload["message"] = "景点间距满足约束。"
        return json.dumps(payload, ensure_ascii=False)

    return ToolDef(
        name="check_spot_distances",
        description=(
            "检查所选景点两两间距是否不超过用户要求的公里数。"
            "提交行程前，若用户提出了间距限制，应先调用本工具确认。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "spot_poi_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "待检查的景点 poi_id 列表",
                },
                "max_distance_km": {
                    "type": "number",
                    "description": "允许的最大间距（公里）",
                },
            },
            "required": ["spot_poi_ids", "max_distance_km"],
        },
        handler=handler,
    )


# ---- submit tool schemas ----

_SUBMIT_ITINERARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "整趟旅行的简短概述"},
        "tips": {
            "type": "array",
            "items": {"type": "string"},
            "description": "旅行提示列表",
        },
        "days": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "day_index": {"type": "integer", "description": "天数，从1开始"},
                    "theme": {"type": "string", "description": "当天主题"},
                    "spot_name": {"type": "string", "description": "当天主要景点名称"},
                    "spot_description": {"type": "string", "description": "景点推荐理由"},
                    "meal_name": {"type": "string", "description": "当天午餐建议"},
                    "meal_notes": {"type": "string", "description": "午餐说明"},
                    "daily_note": {"type": "string", "description": "当天备注"},
                    "afternoon_spot_name": {
                        "type": "string",
                        "description": "可选：下午景点名称（适中/紧凑节奏建议填写）",
                    },
                    "afternoon_spot_description": {
                        "type": "string",
                        "description": "可选：下午景点说明",
                    },
                    "dinner_name": {
                        "type": "string",
                        "description": "可选：晚餐建议（适中/紧凑节奏建议填写）",
                    },
                    "dinner_notes": {
                        "type": "string",
                        "description": "可选：晚餐说明",
                    },
                },
                "required": [
                    "day_index",
                    "theme",
                    "spot_name",
                    "spot_description",
                    "meal_name",
                    "meal_notes",
                    "daily_note",
                ],
            },
            "description": "每日行程安排列表",
        },
    },
    "required": ["summary", "days"],
}


_SUBMIT_DYNAMIC_ITINERARY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "整趟旅行概述"},
        "tips": {
            "type": "array",
            "items": {"type": "string"},
            "description": "旅行提示字符串数组，例如 [\"提前订票\",\"注意天气\"]；禁止传 JSON 字符串",
        },
        "hotel_poi_id": {"type": "string", "description": "候选池中的住宿 POI ID"},
        "days": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "day_index": {"type": "integer", "description": "天数，从1开始"},
                    "theme": {"type": "string", "description": "当天主题"},
                    "spot_poi_id": {"type": "string", "description": "候选池中的景点 POI ID"},
                    "spot_start_time": {"type": "string", "description": "景点开始时间 HH:MM"},
                    "spot_end_time": {"type": "string", "description": "景点结束时间 HH:MM"},
                    "spot_reason": {"type": "string", "description": "选择该景点的理由"},
                    "meal_poi_id": {"type": "string", "description": "候选池中的午餐 POI ID"},
                    "meal_notes": {"type": "string", "description": "午餐安排说明"},
                    "daily_note": {"type": "string", "description": "当天安排说明"},
                    "afternoon_spot_poi_id": {
                        "type": "string",
                        "description": "可选：下午景点 POI ID（适中/紧凑建议）",
                    },
                    "afternoon_spot_start_time": {
                        "type": "string",
                        "description": "可选：下午景点开始 HH:MM",
                    },
                    "afternoon_spot_end_time": {
                        "type": "string",
                        "description": "可选：下午景点结束 HH:MM",
                    },
                    "afternoon_spot_reason": {
                        "type": "string",
                        "description": "可选：下午景点理由",
                    },
                    "dinner_poi_id": {
                        "type": "string",
                        "description": "可选：晚餐 POI ID（适中/紧凑建议）",
                    },
                    "dinner_notes": {
                        "type": "string",
                        "description": "可选：晚餐说明",
                    },
                },
                "required": [
                    "day_index",
                    "theme",
                    "spot_poi_id",
                    "spot_start_time",
                    "spot_end_time",
                    "spot_reason",
                    "meal_poi_id",
                    "meal_notes",
                    "daily_note",
                ],
            },
            "description": "每日行程安排列表",
        },
    },
    "required": ["summary", "hotel_poi_id", "days"],
}


def make_submit_itinerary_tool() -> ToolDef:
    """创建提交普通行程结果的 tool（由 agent loop 拦截，handler 不会被真正调用）。"""
    return ToolDef(
        name="submit_itinerary",
        description=(
            "提交最终行程规划结果。当你收集了足够的信息并完成规划后，"
            "调用此工具提交结构化行程。这是最后一步，不要在调用其他工具之前匆忙提交。"
        ),
        parameters=_SUBMIT_ITINERARY_SCHEMA,
        handler=lambda **kw: kw,
    )


def make_submit_dynamic_itinerary_tool() -> ToolDef:
    """创建提交动态行程结果的 tool。"""
    return ToolDef(
        name="submit_dynamic_itinerary",
        description=(
            "提交最终动态行程。景点/餐饮/住宿必须使用候选池中的 poi_id"
            "（含 resolve_place_to_candidate 新写入的）。"
            "Plan 阶段专用；Verify 阶段会再做约束与事实校验。"
        ),
        parameters=_SUBMIT_DYNAMIC_ITINERARY_SCHEMA,
        handler=lambda **kw: kw,
    )


def make_submit_research_brief_tool() -> ToolDef:
    """Research 阶段提交检索简报（隔离上下文后只把摘要交给 Plan）。"""
    return ToolDef(
        name="submit_research_brief",
        description=(
            "提交 Research 阶段成果：网页检索摘要、推荐地名清单与注意事项。"
            "完成后进入 Plan；不要在此提交完整行程。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "findings_summary": {
                    "type": "string",
                    "description": "网页检索与天气信息的浓缩摘要",
                },
                "place_hints": {
                    "type": "array",
                    "description": "建议落地的地名列表",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "category": {
                                "type": "string",
                                "enum": ["spot", "meal", "hotel"],
                            },
                            "why": {"type": "string"},
                        },
                        "required": ["name", "category"],
                    },
                },
                "notes": {
                    "type": "string",
                    "description": "给 Plan 的额外约束提醒",
                },
            },
            "required": ["findings_summary", "place_hints"],
        },
        handler=lambda **kw: kw,
    )


def make_submit_verify_result_tool() -> ToolDef:
    """Verify 阶段提交校验结论。"""
    return ToolDef(
        name="submit_verify_result",
        description=(
            "提交 Verify 结论。passed=true 表示可接受行程；"
            "false 时必须给出 issues 与 feedback_for_plan 供重规划。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "passed": {"type": "boolean"},
                "issues": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "未通过的问题列表",
                },
                "feedback_for_plan": {
                    "type": "string",
                    "description": "给 Plan 重跑的可执行修正建议",
                },
            },
            "required": ["passed", "issues", "feedback_for_plan"],
        },
        handler=lambda **kw: kw,
    )


def make_check_itinerary_constraints_tool(
    *,
    day_count: int,
    max_spot_distance_km: float | None = None,
    candidate_pool=None,
) -> ToolDef:
    """Verify 专用：确定性约束检查（重复景点、天数、间距）。"""

    def handler(draft_json: str = "", days: list[dict[str, Any]] | None = None) -> str:
        from app.services.place_candidate_service import (
            PlaceCandidateCategory,
            haversine_km,
        )

        parsed_days = days
        if parsed_days is None and draft_json:
            try:
                payload = json.loads(draft_json)
            except json.JSONDecodeError:
                return json.dumps(
                    {
                        "ok": False,
                        "issues": ["draft_json 不是合法 JSON"],
                    },
                    ensure_ascii=False,
                )
            if isinstance(payload, dict):
                parsed_days = payload.get("days")
        if not isinstance(parsed_days, list) or not parsed_days:
            return json.dumps(
                {"ok": False, "issues": ["days 为空或格式错误"]},
                ensure_ascii=False,
            )

        issues: list[str] = []
        indexes = [
            int(day.get("day_index"))
            for day in parsed_days
            if isinstance(day, dict) and day.get("day_index") is not None
        ]
        expected = list(range(1, day_count + 1))
        if sorted(indexes) != expected:
            issues.append(
                f"day_index 不连续或不匹配：expected={expected}, actual={sorted(indexes)}"
            )

        spot_ids = [
            str(day.get("spot_poi_id") or "")
            for day in parsed_days
            if isinstance(day, dict)
        ]
        meal_ids = [
            str(day.get("meal_poi_id") or "")
            for day in parsed_days
            if isinstance(day, dict)
        ]
        if len(spot_ids) != len(set(spot_ids)):
            issues.append("存在重复景点 spot_poi_id")
        if len(meal_ids) != len(set(x for x in meal_ids if x)):
            issues.append("存在重复餐饮 meal_poi_id")

        if (
            max_spot_distance_km is not None
            and candidate_pool is not None
            and len(spot_ids) >= 2
        ):
            spot_map = {
                item.poi_id: item
                for item in candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
            }
            selected = [spot_map[pid] for pid in spot_ids if pid in spot_map]
            for i, left in enumerate(selected):
                for right in selected[i + 1 :]:
                    distance = haversine_km(
                        left.latitude,
                        left.longitude,
                        right.latitude,
                        right.longitude,
                    )
                    if distance > max_spot_distance_km:
                        issues.append(
                            f"「{left.name}」与「{right.name}」相距约 {distance:.1f}km，"
                            f"超过上限 {max_spot_distance_km}km"
                        )

        return json.dumps(
            {
                "ok": len(issues) == 0,
                "issues": issues,
                "next_step": (
                    "无问题则 submit_verify_result(passed=true)；"
                    "有问题则提交 passed=false 并写清 feedback_for_plan"
                ),
            },
            ensure_ascii=False,
        )

    return ToolDef(
        name="check_itinerary_constraints",
        description=(
            "检查行程草稿的确定性约束：天数连续、景点/餐饮不重复、可选间距。"
            "Verify 阶段提交前应调用。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "draft_json": {
                    "type": "string",
                    "description": "含 days 的行程草稿 JSON 字符串",
                },
                "days": {
                    "type": "array",
                    "description": "也可直接传 days 数组",
                    "items": {"type": "object"},
                },
            },
        },
        handler=handler,
    )

def make_fact_check_tool() -> ToolDef:
    """
    行程事实校验工具(subagent)
    用于网页搜索主导的场景：校验行程草稿中酒店、地址、价格、景点真实性
    返回校验结果，当信息存疑时给出需要重新搜索的query
    """
    FACT_CHECK_SYS_PROMPT = """
你是行程事实校验子Agent，只做真实性质疑校验，**不要修改行程内容**。
输入：网页搜索原始片段、待校验行程草稿。
校验对象：酒店名称、酒店地址、酒店价格、景点名称、景点地址。

规则：
1.依据传入的网页搜索材料做校验；材料不足无法判定真实性，则判定存疑，需要重新搜索。
2.怀疑点：酒店不存在、地址与城市不匹配、价格严重偏离当地市场、景点不存在。
3.输出严格JSON，禁止输出任何额外自然语言。
{
    "is_ok": true/false,
    "need_research": true/false,
    "doubt_list": [
        {
            "target_item": "酒店/景点",
            "origin_text": "原文片段",
            "doubt_reason": "质疑理由",
            "search_query": "用于重新搜索的查询词"
        }
    ]
}
- is_ok：全部信息可信为true；存在疑点false
- need_research：true=需要重新联网搜索；false=校验通过，可以直接输出行程
- doubt_list：疑点数组，无疑点为空数组[]
"""

    def handler(web_raw_contents: str, trip_draft_text: str) -> str:
        from app.config import (
            LLM_API_KEY,
            LLM_BASE_URL,
            LLM_MAX_RETRIES,
            LLM_MODEL,
            LLM_TIMEOUT_SECONDS,
        )

        if not LLM_API_KEY:
            return json.dumps(
                {
                    "is_ok": False,
                    "need_research": True,
                    "doubt_list": [
                        {
                            "target_item": "配置缺失",
                            "origin_text": "",
                            "doubt_reason": "缺少 LLM_API_KEY，无法完成事实校验",
                            "search_query": "旅游景点 酒店 真实性",
                        }
                    ],
                },
                ensure_ascii=False,
            )

        try:
            from langchain_openai import ChatOpenAI
        except ImportError:
            return json.dumps(
                {
                    "is_ok": False,
                    "need_research": True,
                    "doubt_list": [
                        {
                            "target_item": "依赖缺失",
                            "origin_text": "",
                            "doubt_reason": "langchain_openai 不可用",
                            "search_query": "旅游景点 酒店 真实性",
                        }
                    ],
                },
                ensure_ascii=False,
            )

        llm = ChatOpenAI(
            model=LLM_MODEL,
            temperature=0,
            api_key=LLM_API_KEY,
            base_url=LLM_BASE_URL or None,
            timeout=LLM_TIMEOUT_SECONDS,
            max_retries=LLM_MAX_RETRIES,
        )
        user_msg = f"""
【网页搜索原始素材】
{web_raw_contents}

【待校验行程草稿】
{trip_draft_text}

执行事实校验，严格输出JSON。
"""
        messages = [
            {"role": "system", "content": FACT_CHECK_SYS_PROMPT},
            {"role": "user", "content": user_msg},
        ]
        def _extract_json(text: str) -> dict[str, Any]:
            raw = (text or "").strip()
            if not raw:
                raise ValueError("empty fact_check response")
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
            except json.JSONDecodeError:
                pass
            # 兼容 ```json ... ``` 或夹杂自然语言
            start = raw.find("{")
            end = raw.rfind("}")
            if start >= 0 and end > start:
                data = json.loads(raw[start : end + 1])
                if isinstance(data, dict):
                    return data
            raise ValueError("fact_check response is not JSON object")

        try:
            resp = llm.invoke(messages)
            content = getattr(resp, "content", None) or str(resp)
            json_result = _extract_json(content)
            # 规范布尔字段，避免字符串 "false" 等脏值
            is_ok = bool(json_result.get("is_ok"))
            need_research = bool(json_result.get("need_research", not is_ok))
            doubts = json_result.get("doubt_list")
            if not isinstance(doubts, list):
                doubts = []
            # 草稿非空且网页材料充足、无疑点时，纠正矛盾输出
            draft = (trip_draft_text or "").strip()
            material = (web_raw_contents or "").strip()
            if draft and len(material) >= 80 and not doubts and need_research and is_ok:
                need_research = False
            return json.dumps(
                {
                    "is_ok": is_ok,
                    "need_research": need_research,
                    "doubt_list": doubts,
                },
                ensure_ascii=False,
            )
        except Exception as exc:
            return json.dumps(
                {
                    "is_ok": False,
                    "need_research": True,
                    "doubt_list": [
                        {
                            "target_item": "解析异常",
                            "origin_text": "",
                            "doubt_reason": f"子agent返回格式异常：{type(exc).__name__}",
                            "search_query": "校验行程酒店地址价格",
                        }
                    ],
                },
                ensure_ascii=False,
            )

    return ToolDef(
        name="fact_check_itinerary",
        description=(
            "行程事实校验子Agent。在 web_search 拿到网页内容并生成行程草稿后必须调用。"
            "校验酒店、地址、价格、景点真实性。返回是否可信、是否需要重新搜索。"
            "need_research=false 后才允许 submit。"
        ),
        parameters={
            "type":"object",
            "properties":{
                "web_raw_contents":{
                    "type":"string",
                    "description":"web_search返回的全部网页搜索原始片段文本"
                },
                "trip_draft_text":{
                    "type":"string",
                    "description":"待校验的行程草稿文本"
                }
            },
            "required":["web_raw_contents","trip_draft_text"]
        },
        handler=handler
    )
