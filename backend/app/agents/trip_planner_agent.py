from __future__ import annotations

import json
import re

from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.agents.tools.rag_tool import get_destination_guide_context
from app.config import (
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MAX_RETRIES,
    LLM_MODEL,
    LLM_TIMEOUT_SECONDS,
    PLANNER_CANDIDATE_PROMPT_LIMIT,
    PLANNER_CURATED_MAX_ITERATIONS,
    PLANNER_PLAN_MAX_ITERATIONS,
    PLANNER_RESEARCH_MAX_ITERATIONS,
    PLANNER_RESEARCH_WEB_SEARCH_MAX,
    PLANNER_RESOLVE_MAX_CALLS,
    PLANNER_VERIFY_MAX_ITERATIONS,
    PLANNER_VERIFY_MAX_RETRIES,
)
from app.models.schemas import DayPlan, TripEditRequest, TripRequest
from app.services.place_candidate_service import (
    CityCandidatePool,
    PlaceCandidate,
    PlaceCandidateCategory,
)
from app.services.trip_preference import preference_planning_rules


def _density_and_transport_rules(request: TripRequest) -> str:
    return preference_planning_rules(request)

from app.agents.tools.planner_tools import (
    make_get_weather_tool,
    make_search_travel_guide_tool,
    make_submit_itinerary_tool,
    make_web_search_tool,
    make_fact_check_tool,  #新增
)


class PlannerDayDraft(BaseModel):
    """LLM 返回的单日行程草稿（兼容旧字段；适中/紧凑可带下午景点与晚餐）。"""

    day_index: int = Field(..., ge=1)
    theme: str = Field(..., description="当天的简短主题")
    spot_name: str = Field(..., description="当天主要景点名称")
    spot_description: str = Field(..., description="推荐该景点的简短理由")
    meal_name: str = Field(..., description="当天的餐饮或餐厅建议")
    meal_notes: str = Field(..., description="简短的用餐说明")
    daily_note: str = Field(..., description="当天的一条简短规划备注")
    afternoon_spot_name: str | None = Field(
        default=None, description="可选：下午景点名称"
    )
    afternoon_spot_description: str | None = Field(
        default=None, description="可选：下午景点说明"
    )
    dinner_name: str | None = Field(default=None, description="可选：晚餐建议")
    dinner_notes: str | None = Field(default=None, description="可选：晚餐说明")


def _coerce_str_list(value: Any) -> list[str]:
    """兼容模型把 tips 提交成 JSON 字符串 / 单字符串的情况。"""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        # 按换行或中文分号拆
        parts = re.split(r"[\n；;]+", text)
        return [part.strip().strip('"').strip("'") for part in parts if part.strip()]
    return [str(value).strip()] if str(value).strip() else []


class PlannerDraft(BaseModel):
    """提供给 trip_service.py 使用的结构化行程草稿。"""

    summary: str = Field(..., description="整趟旅行的简短概述")
    tips: list[str] = Field(default_factory=list, description="旅行提示")
    days: list[PlannerDayDraft] = Field(default_factory=list)

    @field_validator("tips", mode="before")
    @classmethod
    def _normalize_tips(cls, value: Any) -> list[str]:
        return _coerce_str_list(value)


class DynamicPlannerDayDraft(BaseModel):
    """动态城市 Planner 只通过 POI ID 选择当天实体。"""

    day_index: int = Field(..., ge=1)
    theme: str = Field(..., description="当天主题")
    spot_poi_id: str = Field(..., description="候选池中的景点 POI ID")
    spot_start_time: str = Field(default="10:00", pattern=r"^\d{2}:\d{2}$")
    spot_end_time: str = Field(default="12:00", pattern=r"^\d{2}:\d{2}$")
    spot_reason: str = Field(..., description="选择该景点的简短理由")
    meal_poi_id: str = Field(..., description="候选池中的餐饮 POI ID")
    meal_notes: str = Field(..., description="用餐安排说明")
    daily_note: str = Field(..., description="当天安排说明")
    afternoon_spot_poi_id: str | None = Field(
        default=None, description="可选：下午景点 POI ID"
    )
    afternoon_spot_start_time: str | None = Field(
        default=None, description="可选：下午景点开始 HH:MM"
    )
    afternoon_spot_end_time: str | None = Field(
        default=None, description="可选：下午景点结束 HH:MM"
    )
    afternoon_spot_reason: str | None = Field(
        default=None, description="可选：下午景点理由"
    )
    dinner_poi_id: str | None = Field(default=None, description="可选：晚餐 POI ID")
    dinner_notes: str | None = Field(default=None, description="可选：晚餐说明")


class DynamicPlannerDraft(BaseModel):
    """未沉淀城市的受约束行程草稿。"""

    summary: str = Field(..., description="整趟旅行概述")
    tips: list[str] = Field(default_factory=list)
    hotel_poi_id: str = Field(..., description="候选池中的住宿 POI ID")
    days: list[DynamicPlannerDayDraft] = Field(default_factory=list)

    @field_validator("tips", mode="before")
    @classmethod
    def _normalize_tips(cls, value: Any) -> list[str]:
        return _coerce_str_list(value)


class DayEditDraft(BaseModel):
    """LLM 返回的单日编辑草稿。"""

    theme: str = Field(..., description="编辑后的当天主题")
    spot_name: str = Field(..., description="编辑后的上午/主要景点名称")
    spot_description: str = Field(..., description="编辑后的景点说明")
    meal_name: str = Field(..., description="编辑后的餐饮名称")
    meal_notes: str = Field(..., description="编辑后的餐饮说明")
    daily_note: str = Field(..., description="编辑后的当天备注")
    afternoon_spot_name: str | None = Field(
        default=None, description="可选：下午至傍晚景点"
    )
    afternoon_spot_description: str | None = Field(
        default=None, description="可选：下午景点说明"
    )
    dinner_name: str | None = Field(default=None, description="可选：晚餐名称")
    dinner_notes: str | None = Field(default=None, description="可选：晚餐说明")


def _normalize_day_edit_payload(payload: dict) -> dict:
    """兼容模型返回的两种单日编辑格式。"""
    if "spot_name" in payload and "meal_name" in payload and "daily_note" in payload:
        return payload

    normalized = dict(payload)

    spots = payload.get("spots")
    if isinstance(spots, list) and spots:
        first_spot = spots[0] or {}
        normalized.setdefault("spot_name", first_spot.get("name", ""))
        normalized.setdefault("spot_description", first_spot.get("description", ""))
        if len(spots) > 1 and isinstance(spots[1], dict):
            normalized.setdefault("afternoon_spot_name", spots[1].get("name", ""))
            normalized.setdefault(
                "afternoon_spot_description",
                spots[1].get("description", ""),
            )

    meals = payload.get("meals")
    if isinstance(meals, list) and meals:
        first_meal = meals[0] or {}
        normalized.setdefault("meal_name", first_meal.get("name", ""))
        normalized.setdefault("meal_notes", first_meal.get("notes", ""))
        if len(meals) > 1 and isinstance(meals[1], dict):
            normalized.setdefault("dinner_name", meals[1].get("name", ""))
            normalized.setdefault("dinner_notes", meals[1].get("notes", ""))

    notes = payload.get("notes")
    if isinstance(notes, list) and notes:
        normalized.setdefault("daily_note", notes[-1] or "")

    return normalized


def _extract_entity_names(contexts: list[str], pattern: str) -> list[str]:
    """从 RAG 上下文中提取匹配 pattern 的实体名称列表。"""
    names: list[str] = []
    seen: set[str] = set()
    for ctx in contexts:
        for match in re.finditer(pattern, ctx):
            name = match.group(1).strip()
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    return names


def _extract_json_object(raw_text: str) -> str | None:
    """从模型原始文本中尽量提取 JSON 对象字符串。"""
    text = raw_text.strip()

    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()

    start_index = text.find("{")
    end_index = text.rfind("}")
    if start_index == -1 or end_index == -1 or end_index <= start_index:
        return None

    return text[start_index : end_index + 1]


def collect_trip_context(
    destination: str,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
    top_k: int = 5,
) -> tuple[list[str], dict[str, int], dict[str, int], dict[str, int]]:
    """收集本地攻略片段。返回 (contexts, rewrite_usage, rerank_usage, embedding_usage)。"""
    return get_destination_guide_context(
        destination=destination,
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
        top_k=top_k,
    )


def _build_chat_llm():
    """创建通用 ChatOpenAI 实例。"""
    if not LLM_API_KEY:
        return None

    try:
        from langchain_openai import ChatOpenAI
    except ImportError:
        return None

    return ChatOpenAI(
        model=LLM_MODEL,
        temperature=0.3,
        api_key=LLM_API_KEY,
        base_url=LLM_BASE_URL or None,
        timeout=LLM_TIMEOUT_SECONDS,
        max_retries=LLM_MAX_RETRIES,
    )


def _extract_token_usage(response) -> dict[str, int]:
    """从 LangChain AIMessage 中提取 token 使用量。"""
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    metadata = getattr(response, "response_metadata", None) or {}
    token_usage = metadata.get("token_usage", {})
    if token_usage:
        usage["prompt_tokens"] = token_usage.get("prompt_tokens", 0)
        usage["completion_tokens"] = token_usage.get("completion_tokens", 0)
    return usage


def generate_planner_draft(
    request: TripRequest,
    day_count: int,
    rag_contexts: list[str] | None = None,
    on_event=None,
    should_cancel=None,
    drain_steers=None,
    request_tool_confirm=None,
) -> tuple[PlannerDraft | None, dict[str, int], list[str]]:
    """
    使用 ReAct agent loop 生成结构化行程草稿。

    LLM 自主决定调用 search_travel_guide / get_weather_forecast / web_search 等工具，
    最后通过 submit_itinerary 提交结构化结果。

    Args:
        request: 行程请求。
        day_count: 天数。
        rag_contexts: 预收集的 RAG 上下文（可选，作为初始信息传给 agent）。
        on_event: 可选 harness 事件回调（M0 session / M1 SSE）。
        should_cancel: 可选取消检查回调（M1）。
        drain_steers: 可选 steer 队列抽取（M2）。
        request_tool_confirm: 可选 HITL 确认回调（M2）。

    Returns:
        (draft, token_usage, collected_rag_contexts)
        - draft: PlannerDraft 或 None（失败时）
        - token_usage: agent loop 所有 LLM 调用的 token 用量
        - collected_rag_contexts: agent 通过工具检索到的所有 RAG 上下文
    """
    from app.agents.agent_loop import AgentLoop
    from app.agents.tools.planner_tools import (
        make_get_weather_tool,
        make_search_travel_guide_tool,
        make_submit_itinerary_tool,
        make_web_search_tool,
        make_fact_check_tool,
    )

    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}

    if not LLM_API_KEY:
        return None, empty_usage, rag_contexts or []

    # 收集 agent 工具调用产生的 RAG 上下文和 usage
    collected_contexts: list[str] = list(rag_contexts or [])
    rag_usage: dict[str, int] = {
        "rewrite_prompt_tokens": 0,
        "rewrite_completion_tokens": 0,
        "rerank_prompt_tokens": 0,
        "rerank_completion_tokens": 0,
        "embedding_prompt_tokens": 0,
        "embedding_completion_tokens": 0,
    }

    tools = [
        make_search_travel_guide_tool(collected_contexts, rag_usage),
        make_get_weather_tool(),
        make_web_search_tool(),
        make_fact_check_tool(),
        make_submit_itinerary_tool(),
    ]

    system_prompt = (
    "你是一名旅行规划助手，通过工具调用收集信息并规划行程。"
    "你的工作流程是 ReAct 范式：先思考需要什么信息，调用工具获取，"
    "观察结果后再决策，最后提交完整行程。\n\n"
    "关键规则：\n"
    "1. 先调用 search_travel_guide 检索本地攻略，获取真实景点、餐饮和住宿名称。\n"
    "2. 可选调用 get_weather_forecast 了解天气，辅助安排室内/室外活动。\n"
    "3. 如果search_travel_guide返回【未检索到本地攻略】：调用web_search获取网页素材，生成行程草稿之后，**必须调用 fact_check_itinerary 做事实真实性校验**。\n"
    "4. fact_check_itinerary返回need_research=true，则依据doubt_list中的search_query再次调用web_search重新搜索，再次生成草稿，再次校验。\n"
    "5. fact_check_itinerary返回need_research=false，校验通过，才允许调用submit_itinerary提交结果。\n"
    "6. 本地RAG有攻略的场景，不需要调用fact_check_itinerary。\n"
    "7. 餐饮和住宿必须使用工具返回的真实商户名称，禁止使用泛称。\n"
    "8. 如果用户备注有明确诉求（看日落、不想早起等），必须落实到具体某天的安排。\n"
    "9. 信息收集充分后，调用 submit_itinerary 提交最终行程。\n"
    "10. day_index 从 1 到指定天数；按用户节奏安排景点/餐饮密度，并尊重市内交通偏好。"
)


    initial_context = ""
    if rag_contexts:
        initial_context = (
            "\n\n已预收集的本地攻略片段：\n"
            + "\n\n".join(rag_contexts)
        )

    task_prompt = f"""
请为以下旅行需求规划行程：

目的地：{request.destination}
出发日期：{request.start_date.isoformat()}
结束日期：{request.end_date.isoformat()}
天数：{day_count}
人数：{request.travelers}
预算：{request.budget}
偏好：{'、'.join(request.preferences) if request.preferences else '无特别偏好'}
节奏：{request.pace or '适中'}
饮食偏好：{'、'.join(request.dietary_preferences) if request.dietary_preferences else '无'}
酒店档次：{request.hotel_level or '舒适型'}
城际交通：{request.intercity_mode or '未定'}
市内交通：{request.local_transport or '公共交通优先'}
额外备注：{request.special_notes or '无'}
{initial_context}

请先调用 search_travel_guide 检索本地攻略（如果上方已有预收集的攻略，可以跳过或仅补充检索），
然后根据收集到的信息规划 {day_count} 天的行程，最后调用 submit_itinerary 提交结果。
{_density_and_transport_rules(request)}
"""

    print("[trip_planner_agent] 启动 ReAct agent loop（普通 planner）...")
    print(f"[trip_planner_agent] model = {LLM_MODEL}")
    print(f"[trip_planner_agent] timeout = {LLM_TIMEOUT_SECONDS}s")

    agent = AgentLoop(
        on_event=on_event,
        should_cancel=should_cancel,
        drain_steers=drain_steers,
        request_tool_confirm=request_tool_confirm,
    )
    result_dict, token_usage = agent.run(
        system_prompt=system_prompt,
        task_prompt=task_prompt,
        tools=tools,
        submit_tool_name="submit_itinerary",
        max_iterations=PLANNER_CURATED_MAX_ITERATIONS,
    )

    if result_dict is None:
        print("[trip_planner_agent] agent loop 未返回有效结果。")
        return None, token_usage, collected_contexts

    try:
        result = PlannerDraft.model_validate(result_dict)
    except Exception as exc:
        print(f"[trip_planner_agent] submit_itinerary 结果校验失败: {type(exc).__name__}: {exc}")
        print(f"[trip_planner_agent] 原始结果预览: {str(result_dict)[:300]}")
        return None, token_usage, collected_contexts

    if len(result.days) != day_count:
        print(
            "[trip_planner_agent] 结构化结果天数不匹配，"
            f"expected={day_count}, actual={len(result.days)}"
        )
        return None, token_usage, collected_contexts

    # 合并 RAG usage 到 token_usage
    token_usage["rewrite_prompt_tokens"] = rag_usage["rewrite_prompt_tokens"]
    token_usage["rewrite_completion_tokens"] = rag_usage["rewrite_completion_tokens"]
    token_usage["rerank_prompt_tokens"] = rag_usage["rerank_prompt_tokens"]
    token_usage["rerank_completion_tokens"] = rag_usage["rerank_completion_tokens"]
    token_usage["embedding_prompt_tokens"] = rag_usage["embedding_prompt_tokens"]
    token_usage["embedding_completion_tokens"] = rag_usage["embedding_completion_tokens"]

    print(
        f"[trip_planner_agent] agent loop 完成。"
        f"LLM token: prompt={token_usage['prompt_tokens']}, "
        f"completion={token_usage['completion_tokens']}, "
        f"RAG contexts={len(collected_contexts)}"
    )

    return result, token_usage, collected_contexts


def _dynamic_candidate_payload(
    candidates: list[PlaceCandidate],
    *,
    limit: int | None = None,
) -> list[dict[str, object]]:
    """把 Planner 做选择所需的稳定字段（含坐标）放入提示词。"""
    selected = candidates if limit is None else candidates[:limit]
    return [
        {
            "poi_id": candidate.poi_id,
            "name": candidate.name,
            "district": candidate.district or "",
            "address": candidate.address or "",
            "type": candidate.type_name or "",
            "latitude": round(candidate.latitude, 6),
            "longitude": round(candidate.longitude, 6),
        }
        for candidate in selected
    ]


def _web_search_result_has_hits(result_text: str) -> bool:
    """判断 web_search 观察是否含有可用网页素材（空结果不算成功）。"""
    text = (result_text or "").strip()
    if not text:
        return False
    failure_markers = (
        "未找到相关搜索结果",
        "联网搜索失败",
        "WEB_SEARCH_ENABLED",
        "网页搜索未启用",
        "缺少 WEB_SEARCH",
    )
    return not any(marker in text for marker in failure_markers)


def _wrap_tool_with_state(tool, state: dict, kind: str):
    """包装工具 handler，记录 web_search / fact_check / resolve 状态供提交门禁使用。"""
    original_handler = tool.handler

    def handler(**kwargs):
        if kind == "fact_check":
            # 模型常漏传网页素材：自动注入本轮已收集的 web_search 原文
            raw = str(kwargs.get("web_raw_contents") or "").strip()
            joined = "\n\n".join(
                part for part in (state.get("web_raw_parts") or []) if str(part).strip()
            )
            if (not raw or len(raw) < 40) and joined:
                kwargs["web_raw_contents"] = joined
            elif joined and joined not in raw:
                kwargs["web_raw_contents"] = f"{raw}\n\n{joined}" if raw else joined

        result = original_handler(**kwargs)
        if kind == "web_search":
            text = str(result)
            state["web_search_attempts"] = int(state.get("web_search_attempts") or 0) + 1
            state["web_raw_parts"].append(text)
            state["fact_check_passed"] = False
            if _web_search_result_has_hits(text):
                state["did_web_search"] = True
                state["web_search_hits"] = int(state.get("web_search_hits") or 0) + 1
            else:
                # 空搜不算成功，避免「假搜索」绕过门禁
                state.setdefault("did_web_search", False)
        elif kind == "fact_check":
            state["fact_check_attempts"] = int(state.get("fact_check_attempts") or 0) + 1
            try:
                payload = json.loads(str(result))
            except json.JSONDecodeError:
                state["fact_check_passed"] = False
                state["last_fact_check"] = {"parse_error": True, "raw": str(result)[:300]}
                print("[trip_planner_agent] fact_check 返回非 JSON，视为未通过")
            else:
                passed = (
                    bool(payload.get("is_ok"))
                    and not bool(payload.get("need_research", True))
                )
                state["fact_check_passed"] = passed
                state["last_fact_check"] = payload
                print(
                    "[trip_planner_agent] fact_check "
                    f"is_ok={payload.get('is_ok')} "
                    f"need_research={payload.get('need_research')} "
                    f"passed={passed}"
                )
                # 搜索次数已耗尽时，若仅有轻微疑点且草稿存在，允许软通过，避免死循环
                if not passed:
                    web_attempts = int(state.get("web_search_attempts") or 0)
                    web_limit_hit = web_attempts >= 3
                    doubts = payload.get("doubt_list") or []
                    draft = str(kwargs.get("trip_draft_text") or "").strip()
                    if (
                        web_limit_hit
                        and draft
                        and len(draft) >= 40
                        and isinstance(doubts, list)
                        and len(doubts) <= 2
                    ):
                        state["fact_check_passed"] = True
                        state["fact_check_soft_pass"] = True
                        print(
                            "[trip_planner_agent] fact_check 软通过"
                            "（web_search 已达上限，疑点较少）"
                        )
                        payload = {
                            **payload,
                            "is_ok": True,
                            "need_research": False,
                            "soft_pass": True,
                            "message": (
                                "校验已软通过，禁止再调用 fact_check_itinerary；"
                                "请立刻 submit_dynamic_itinerary。"
                                "tips 必须是字符串数组，不要提交 JSON 字符串。"
                            ),
                        }
                        result = json.dumps(payload, ensure_ascii=False)
        elif kind == "resolve":
            text = str(result)
            state["resolve_attempts"] = int(state.get("resolve_attempts") or 0) + 1
            if '"status": "added"' in text or '"status":"added"' in text:
                state["resolve_successes"] = int(state.get("resolve_successes") or 0) + 1
        return result

    tool.handler = handler
    return tool


def _build_dynamic_submit_gate(
    *,
    candidate_pool: CityCandidatePool,
    state: dict,
    max_spot_distance_km: float | None,
    require_resolve: bool = False,
    require_fact_check: bool = True,
):
    """动态 Planner 提交门禁：强制网页搜索、可选事实校验，并校验用户间距约束。"""
    from app.services.place_candidate_service import haversine_km

    def gate(submit_args: dict) -> str | None:
        if not state.get("did_web_search"):
            attempts = int(state.get("web_search_attempts") or 0)
            if attempts > 0:
                return (
                    "已调用 web_search，但没有拿到可用网页结果。"
                    "请换更具体的 query 重试 web_search（可带上用户间距/主题约束），"
                    "拿到真实攻略片段后再 resolve / fact_check / 提交。"
                    "禁止仅凭初始候选池硬凑行程。"
                )
            return (
                "动态城市规划必须以网页搜索参考资料为主。"
                "请先调用 web_search 获取攻略/景点信息，"
                "必要时用 resolve_place_to_candidate 落地 POI，"
                "再调用 fact_check_itinerary，最后提交。"
            )
        if require_fact_check and not (state.get("web_raw_parts") or []):
            return (
                "缺少网页搜索原始素材，无法做事实校验。"
                "请重新 web_search 后再调用 fact_check_itinerary。"
            )
        if require_fact_check and not state.get("fact_check_passed"):
            last = state.get("last_fact_check") or {}
            detail = ""
            if isinstance(last, dict) and last:
                detail = (
                    f" 最近一次校验：is_ok={last.get('is_ok')} "
                    f"need_research={last.get('need_research')} "
                    f"doubts={len(last.get('doubt_list') or [])}。"
                )
            attempts = int(state.get("fact_check_attempts") or 0)
            if attempts <= 0:
                return (
                    "已使用网页信息，但尚未调用 fact_check_itinerary。"
                    "请先调用 fact_check_itinerary（务必传入 trip_draft_text；"
                    "网页素材可自动注入），"
                    "仅当返回 need_research=false 且 is_ok=true 后才能提交。"
                )
            return (
                "fact_check_itinerary 尚未通过。"
                f"{detail}"
                "若 need_research=true：根据 doubt_list.search_query 再 web_search "
                "（若搜索已达上限则直接修正草稿后重做 fact_check）；"
                "通过后再 submit_dynamic_itinerary。"
            )
        if require_resolve and int(state.get("resolve_successes") or 0) < 1:
            return (
                "当前种子候选无法满足用户硬约束（如景点间距）。"
                "请根据网页搜索结果调用 resolve_place_to_candidate "
                "至少成功落地 1 个（建议多个）同区域景点后再提交，"
                "禁止直接使用分散的种子 POI。"
            )

        days = submit_args.get("days") or []
        if not isinstance(days, list) or not days:
            return "days 不能为空。"

        spot_ids = [
            str(day.get("spot_poi_id") or "")
            for day in days
            if isinstance(day, dict)
        ]
        meal_ids = [
            str(day.get("meal_poi_id") or "")
            for day in days
            if isinstance(day, dict)
        ]
        hotel_id = str(submit_args.get("hotel_poi_id") or "")

        missing: list[str] = []
        for poi_id in spot_ids:
            if poi_id and not candidate_pool.has_poi(poi_id, PlaceCandidateCategory.SPOT):
                missing.append(f"spot:{poi_id}")
        for poi_id in meal_ids:
            if poi_id and not candidate_pool.has_poi(poi_id, PlaceCandidateCategory.MEAL):
                missing.append(f"meal:{poi_id}")
        if hotel_id and not candidate_pool.has_poi(hotel_id, PlaceCandidateCategory.HOTEL):
            missing.append(f"hotel:{hotel_id}")
        if missing:
            return (
                "以下 poi_id 不在候选池中，请先 resolve_place_to_candidate 落地："
                + "、".join(missing)
            )

        if max_spot_distance_km is not None and len(spot_ids) >= 2:
            spot_map = {
                item.poi_id: item
                for item in candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
            }
            selected = [spot_map[poi_id] for poi_id in spot_ids if poi_id in spot_map]
            for i, left in enumerate(selected):
                for right in selected[i + 1 :]:
                    distance = haversine_km(
                        left.latitude,
                        left.longitude,
                        right.latitude,
                        right.longitude,
                    )
                    if distance > max_spot_distance_km:
                        return (
                            f"用户要求景点间隔不超过 {max_spot_distance_km} 公里，"
                            f"但「{left.name}」与「{right.name}」相距约 {distance:.1f} 公里。"
                            "请优先 web_search 寻找同区域/可当日往返的景点簇，"
                            "用 resolve_place_to_candidate 写入候选池后重排，"
                            "可用 check_spot_distances 自检，再重新提交。"
                            "不得为迁就初始候选池而违反用户硬约束。"
                        )
        return None

    return gate


def generate_dynamic_planner_draft(
    request: TripRequest,
    candidate_pool: CityCandidatePool,
    day_count: int,
    on_event=None,
    should_cancel=None,
    drain_steers=None,
    request_tool_confirm=None,
) -> tuple[DynamicPlannerDraft | None, dict[str, int]]:
    """M3：Research → Plan → Verify 多角色编排动态城市行程。

    仍用同一 AgentLoop harness；按阶段切换工具子集与提示词。
    沉淀城路径不走这里，避免无故变慢。
    """
    from app.agents.phases import AgentPhase, MultiPhaseOrchestrator, PhaseSpec
    from app.agents.tool_policy import ToolPermission, ToolPolicy, ToolRule
    from app.agents.tools.planner_tools import (
        make_check_itinerary_constraints_tool,
        make_check_spot_distances_tool,
        make_fact_check_tool,
        make_get_weather_tool,
        make_resolve_place_tool,
        make_submit_dynamic_itinerary_tool,
        make_submit_research_brief_tool,
        make_submit_verify_result_tool,
        make_web_search_tool,
    )
    from app.agents.tools.web_search_tool import build_web_search_query
    from app.services.place_candidate_service import (
        expand_spot_candidates_via_amap,
        extract_max_spot_distance_km,
        prioritize_pool_by_intent,
        select_spots_within_distance,
    )
    from app.services.travel_intent import resolve_travel_intent

    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}

    if not LLM_API_KEY:
        return None, empty_usage

    intent = resolve_travel_intent(
        preferences=request.preferences,
        pace=request.pace,
        special_notes=request.special_notes,
        dietary_preferences=request.dietary_preferences,
    )
    if not candidate_pool.intent_ids:
        candidate_pool.intent_ids = list(intent.intent_ids)
        candidate_pool.intent_primary = intent.primary_id
        prioritize_pool_by_intent(candidate_pool)

    max_spot_distance_km = extract_max_spot_distance_km(request.special_notes)
    seed_spots = candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
    distance_feasible_in_seed = True
    if max_spot_distance_km is not None:
        clustered = select_spots_within_distance(
            seed_spots, day_count, max_spot_distance_km
        )
        distance_feasible_in_seed = clustered is not None
        if not distance_feasible_in_seed:
            # 种子池不满足硬约束时，优先用意图景点词扩召回
            intent_spot_keywords = tuple(intent.map_keywords.get("spot") or ())
            added = expand_spot_candidates_via_amap(
                candidate_pool,
                keywords=intent_spot_keywords or None,
            )
            prioritize_pool_by_intent(candidate_pool)
            seed_spots = candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
            clustered = select_spots_within_distance(
                seed_spots, day_count, max_spot_distance_km
            )
            distance_feasible_in_seed = clustered is not None
            print(
                f"[trip_planner_agent] seed distance infeasible; "
                f"amap expand added={added}, now_feasible={distance_feasible_in_seed}"
            )

    candidate_payload = {
        category.value: _dynamic_candidate_payload(
            # 只给少量种子样例，避免模型「照单全收」忽略网页参考资料
            candidate_pool.candidates_for(category),
            limit=PLANNER_CANDIDATE_PROMPT_LIMIT,
        )
        for category in PlaceCandidateCategory
    }
    candidate_totals = {
        category.value: len(candidate_pool.candidates_for(category))
        for category in PlaceCandidateCategory
    }

    loop_state: dict = {
        "did_web_search": False,
        "web_search_attempts": 0,
        "web_search_hits": 0,
        "fact_check_passed": False,
        "fact_check_attempts": 0,
        "fact_check_soft_pass": False,
        "last_fact_check": None,
        "web_raw_parts": [],
        "resolve_attempts": 0,
        "resolve_successes": 0,
    }
    web_tool = _wrap_tool_with_state(make_web_search_tool(), loop_state, "web_search")
    fact_tool = _wrap_tool_with_state(make_fact_check_tool(), loop_state, "fact_check")
    resolve_tool = _wrap_tool_with_state(
        make_resolve_place_tool(candidate_pool), loop_state, "resolve"
    )

    require_resolve = bool(
        max_spot_distance_km is not None and not distance_feasible_in_seed
    )
    distance_rule = ""
    if max_spot_distance_km is not None:
        distance_rule = (
            f"用户硬约束：景点两两间距不得超过 {max_spot_distance_km} 公里；"
            "不满足时必须扩展同区域景点，禁止硬凑分散种子 POI。"
        )

    seed_distance_note = ""
    if max_spot_distance_km is not None and not distance_feasible_in_seed:
        seed_distance_note = (
            f"\n注意：种子景点无法选出 {day_count} 个两两间距"
            f"≤{max_spot_distance_km}km 的组合，Research/Plan 必须扩展更近景点簇。\n"
        )

    trip_brief = f"""
目的地：{request.destination}
出发日期：{request.start_date.isoformat()}
结束日期：{request.end_date.isoformat()}
天数：{day_count}
人数：{request.travelers}
预算：{request.budget}
偏好：{'、'.join(request.preferences) if request.preferences else '常规旅行体验'}
节奏：{request.pace or '适中'}
饮食偏好：{'、'.join(request.dietary_preferences) if request.dietary_preferences else '无'}
酒店档次：{request.hotel_level or '舒适型'}
城际交通：{request.intercity_mode or '未定'}
市内交通：{request.local_transport or '公共交通优先'}
额外要求：{request.special_notes or '无'}
识别意图：{'、'.join(intent.intent_ids)}（主意图={intent.primary_id}，规划与选点必须优先满足）
{_density_and_transport_rules(request)}
{seed_distance_note}
"""

    bootstrap_query = build_web_search_query(
        destination=request.destination,
        preferences=request.preferences,
        pace=request.pace,
        special_notes=request.special_notes,
        dietary_preferences=request.dietary_preferences,
    )
    if max_spot_distance_km is not None:
        bootstrap_query = (
            f"{bootstrap_query} 同区域景点 间距{max_spot_distance_km:g}公里内"
        )

    print("[trip_planner_agent] 启动 M3 多角色编排（Research→Plan→Verify）...")
    print(f"[trip_planner_agent] model = {LLM_MODEL}")
    print(f"[trip_planner_agent] timeout = {LLM_TIMEOUT_SECONDS}s")
    print(f"[trip_planner_agent] bootstrap web_search query = {bootstrap_query}")

    research_policy = ToolPolicy(
        rules={
            "web_search": ToolRule(
                permission=ToolPermission.AUTO,
                max_calls=PLANNER_RESEARCH_WEB_SEARCH_MAX,
                reason="Research 阶段搜索次数已达上限，请提交 research brief",
            ),
            "get_weather_forecast": ToolRule(permission=ToolPermission.AUTO),
            "submit_research_brief": ToolRule(permission=ToolPermission.AUTO),
        }
    )
    research_spec = PhaseSpec(
        phase=AgentPhase.RESEARCH,
        system_prompt=(
            "你是 Research 角色。只负责检索与整理公开信息，不输出最终行程。\n"
            "工具：web_search / get_weather_forecast / submit_research_brief。\n"
            "启动前已自动执行 web_search 与天气；默认直接提交 brief，"
            "仅当信息明显不足时再补搜 1 次。\n"
            f"{distance_rule}"
        ),
        task_prompt=(
            f"为以下需求整理 research brief（尽快提交）：\n{trip_brief}\n"
            "place_hints 尽量覆盖景点/餐饮/酒店，注明 category。"
        ),
        tools=[
            make_get_weather_tool(),
            web_tool,
            make_submit_research_brief_tool(),
        ],
        submit_tool_name="submit_research_brief",
        max_iterations=PLANNER_RESEARCH_MAX_ITERATIONS,
        tool_policy=research_policy,
        bootstrap_tool_calls=[
            ("web_search", {"query": bootstrap_query, "max_results": 5}),
            ("get_weather_forecast", {"city": request.destination}),
        ],
    )

    plan_policy = ToolPolicy(
        rules={
            "resolve_place_to_candidate": ToolRule(
                permission=ToolPermission.AUTO,
                max_calls=PLANNER_RESOLVE_MAX_CALLS,
                reason="Plan 阶段 resolve 次数已达上限，请提交行程",
            ),
            "check_spot_distances": ToolRule(permission=ToolPermission.AUTO),
            "submit_dynamic_itinerary": ToolRule(permission=ToolPermission.AUTO),
        }
    )

    def build_plan(
        research_payload: dict[str, Any] | None,
        feedback: str | None,
    ) -> PhaseSpec:
        research_text = json.dumps(research_payload or {}, ensure_ascii=False)
        feedback_block = (
            f"\nVerify 回环反馈（必须优先修复）：\n{feedback}\n" if feedback else ""
        )
        return PhaseSpec(
            phase=AgentPhase.PLAN,
            system_prompt=(
                "你是 Plan 角色。根据 Research 简报与候选池产出结构化行程。\n"
                "工具：resolve_place_to_candidate / check_spot_distances / "
                "submit_dynamic_itinerary。\n"
                "优先直接使用候选池已有 poi_id；仅当缺关键地点时批量 resolve 一次。"
                "禁止编造 poi_id；tips 必须是字符串数组。\n"
                "day_index 从 1 到指定天数连续；整趟一个住宿；"
                "按节奏安排每天景点/餐饮密度，并尊重市内交通偏好。\n"
                f"{distance_rule}"
            ),
            task_prompt=(
                f"请规划 {day_count} 天行程（尽快提交）：\n{trip_brief}\n"
                f"Research 简报：\n{research_text}\n"
                f"{feedback_block}"
                f"种子候选池样例（totals={json.dumps(candidate_totals, ensure_ascii=False)}）：\n"
                f"{json.dumps(candidate_payload, ensure_ascii=False, separators=(',', ':'))}\n"
                "完成后调用 submit_dynamic_itinerary。"
            ),
            tools=[
                resolve_tool,
                make_check_spot_distances_tool(candidate_pool),
                make_submit_dynamic_itinerary_tool(),
            ],
            submit_tool_name="submit_dynamic_itinerary",
            max_iterations=PLANNER_PLAN_MAX_ITERATIONS,
            tool_policy=plan_policy,
            submit_gate=_build_dynamic_submit_gate(
                candidate_pool=candidate_pool,
                state=loop_state,
                max_spot_distance_km=max_spot_distance_km,
                require_resolve=require_resolve,
                require_fact_check=False,
            ),
        )

    verify_policy = ToolPolicy(
        rules={
            "fact_check_itinerary": ToolRule(
                permission=ToolPermission.AUTO,
                max_calls=1,
            ),
            "check_itinerary_constraints": ToolRule(permission=ToolPermission.AUTO),
            "check_spot_distances": ToolRule(permission=ToolPermission.AUTO),
            "submit_verify_result": ToolRule(permission=ToolPermission.AUTO),
        }
    )

    def build_verify(plan_payload: dict[str, Any]) -> PhaseSpec:
        draft_text = json.dumps(plan_payload, ensure_ascii=False)
        return PhaseSpec(
            phase=AgentPhase.VERIFY,
            system_prompt=(
                "你是 Verify 角色。只校验 Plan 草稿，不重新规划。\n"
                "先 check_itinerary_constraints；若约束通过且景点/餐饮来自候选池，"
                "可直接 submit_verify_result(passed=true)，无需 fact_check。\n"
                "仅当出现可疑编造地名时再 fact_check_itinerary 一次。\n"
                "约束失败：passed=false 并写清反馈。"
            ),
            task_prompt=(
                f"快速校验以下 {day_count} 天行程草稿：\n{draft_text}\n"
                "优先走约束检查后直接提交校验结果。"
            ),
            tools=[
                make_check_itinerary_constraints_tool(
                    day_count=day_count,
                    max_spot_distance_km=max_spot_distance_km,
                    candidate_pool=candidate_pool,
                ),
                make_check_spot_distances_tool(candidate_pool),
                fact_tool,
                make_submit_verify_result_tool(),
            ],
            submit_tool_name="submit_verify_result",
            max_iterations=PLANNER_VERIFY_MAX_ITERATIONS,
            tool_policy=verify_policy,
        )

    def verify_passed(payload: dict[str, Any] | None) -> bool:
        if not isinstance(payload, dict):
            return False
        if bool(payload.get("passed")):
            return True
        if loop_state.get("fact_check_passed") and not payload.get("issues"):
            return True
        return False

    def extract_verify_feedback(payload: dict[str, Any] | None) -> str:
        if not isinstance(payload, dict):
            return "校验未通过，请修正景点/餐饮选择后重提。"
        feedback = str(payload.get("feedback_for_plan") or "").strip()
        issues = payload.get("issues") or []
        if feedback:
            return feedback
        if isinstance(issues, list) and issues:
            return "；".join(str(item) for item in issues)
        return "校验未通过，请修正后重新 submit_dynamic_itinerary。"

    orchestrator = MultiPhaseOrchestrator(
        on_event=on_event,
        should_cancel=should_cancel,
        drain_steers=drain_steers,
        request_tool_confirm=request_tool_confirm,
        max_verify_retries=PLANNER_VERIFY_MAX_RETRIES,
    )
    result_dict, token_usage, phase_meta = orchestrator.run_research_plan_verify(
        research=research_spec,
        build_plan=build_plan,
        build_verify=build_verify,
        verify_passed=verify_passed,
        extract_verify_feedback=extract_verify_feedback,
    )

    print(
        f"[trip_planner_agent] M3 meta={json.dumps(phase_meta, ensure_ascii=False)[:400]}"
    )

    if result_dict is None:
        print("[trip_planner_agent] 动态多角色编排未返回有效 Plan 结果。")
        return None, token_usage

    if not phase_meta.get("verify_passed"):
        soft_gate = _build_dynamic_submit_gate(
            candidate_pool=candidate_pool,
            state={**loop_state, "fact_check_passed": True},
            max_spot_distance_km=max_spot_distance_km,
            require_resolve=require_resolve,
            require_fact_check=False,
        )
        reject = soft_gate(result_dict)
        if reject:
            print(f"[trip_planner_agent] Verify 未通过且软接受失败: {reject}")
            return None, token_usage
        print("[trip_planner_agent] Verify 回环耗尽，结构校验通过，软接受 Plan 稿")

    try:
        result = DynamicPlannerDraft.model_validate(result_dict)
    except Exception as exc:
        print(
            "[trip_planner_agent] submit_dynamic_itinerary 结果校验失败: "
            f"{type(exc).__name__}: {exc}"
        )
        print(f"[trip_planner_agent] 原始结果预览: {str(result_dict)[:300]}")
        return None, token_usage

    expected_indexes = list(range(1, day_count + 1))
    actual_indexes = sorted(day.day_index for day in result.days)
    if len(result.days) != day_count or actual_indexes != expected_indexes:
        print(
            "[trip_planner_agent] 动态城市 Planner 天数或 day_index 不匹配: "
            f"expected={expected_indexes}, actual={actual_indexes}"
        )
        return None, token_usage

    print(
        f"[trip_planner_agent] M3 动态编排完成。"
        f"LLM token: prompt={token_usage['prompt_tokens']}, "
        f"completion={token_usage['completion_tokens']}, "
        f"web_search_hits={loop_state['web_search_hits']}, "
        f"resolve_successes={loop_state['resolve_successes']}, "
        f"fact_check_passed={loop_state['fact_check_passed']}, "
        f"verify_passed={phase_meta.get('verify_passed')}"
    )
    return result, token_usage



def generate_day_edit_draft(
    request: TripEditRequest,
    target_day: DayPlan,
) -> tuple[DayEditDraft | None, dict[str, int]]:
    """
    使用 LLM 生成单日编辑草稿。返回 (draft, token_usage)。

    这个函数只负责产出目标那一天的编辑结果，
    最终如何合并回完整 itinerary 由 service 层处理。
    """
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}
    llm = _build_chat_llm()
    if llm is None:
        return None, empty_usage

    current_day_payload = {
        "day_index": target_day.day_index,
        "date": target_day.date.isoformat() if target_day.date else None,
        "theme": target_day.theme,
        "spots": [spot.model_dump(mode="json") for spot in target_day.spots],
        "meals": [meal.model_dump(mode="json") for meal in target_day.meals],
        "notes": list(target_day.notes),
    }

    current_itinerary_payload = request.current_itinerary.model_dump(mode="json")

    system_prompt = (
        "你是一名旅行行程编辑助手。"
        "请根据用户编辑指令，只重写目标那一天的核心安排。"
        "你必须只输出一个 JSON 对象，不要输出 Markdown，不要输出解释文字，不要输出代码块。"
        "若用户要求一天两个景点，必须同时给出 spot_name 与 afternoon_spot_name，"
        "并在说明里区分上午与下午时段。"
        "若用户说不想看海/日出/海边，必须把景点换成市区文化/街区/公园类地点，"
        "禁止继续输出海滩、滨海、东疆、浴场等看海点名。"
    )

    human_prompt = f"""
当前完整 itinerary：
{json.dumps(current_itinerary_payload, ensure_ascii=False, indent=2)}

需要重点编辑的目标 day：
{json.dumps(current_day_payload, ensure_ascii=False, indent=2)}

用户编辑指令：{request.user_instruction}
编辑范围：{request.edit_scope or '未指定'}
需要尽量保留的约束：{', '.join(request.preserve_constraints) if request.preserve_constraints else '无'}

要求：
1. 只输出目标那一天编辑后的结果。
2. 如果用户要求“更轻松”“不要安排太满”，请减少固定景点压力，让备注更自然。
3. 如果用户要求两个景点/上午下午分段，必须填写 afternoon_spot_name，并写清时段适配理由。
4. 如果用户不想看海/日出，spot_name（及 afternoon_spot_name）必须换成非滨海景点，禁止沿用海滩/东疆/海景点。
5. 尽量延续原 itinerary 的城市与预算结构，但景点/餐饮名称要真正响应用户指令，禁止原样敷衍。
6. 只返回 JSON 对象。

JSON 结构示例：
{{
  "theme": "编辑后的当天主题",
  "spot_name": "上午景点",
  "spot_description": "上午时段说明",
  "afternoon_spot_name": "下午至傍晚景点（如只需一景可省略或填 null）",
  "afternoon_spot_description": "下午时段说明",
  "meal_name": "午餐名称",
  "meal_notes": "午餐说明",
  "dinner_name": "晚餐名称（可选）",
  "dinner_notes": "晚餐说明（可选）",
  "daily_note": "编辑后的当天备注"
}}
"""

    print("[trip_planner_agent] 准备调用大模型进行单日编辑...")
    print(f"[trip_planner_agent] model = {LLM_MODEL}")
    print(f"[trip_planner_agent] base_url = {LLM_BASE_URL or '<DEFAULT>'}")

    try:
        response = llm.invoke(
            [
                ("system", system_prompt),
                ("human", human_prompt),
            ]
        )
    except Exception as exc:
        print(f"[trip_planner_agent] 单日编辑调用失败: {type(exc).__name__}: {exc}")
        return None, empty_usage

    token_usage = _extract_token_usage(response)
    print(f"[trip_planner_agent] 单日编辑调用完成。token: prompt={token_usage['prompt_tokens']}, completion={token_usage['completion_tokens']}")

    raw_text = getattr(response, "content", "")
    if isinstance(raw_text, list):
        raw_text = "".join(
            item.get("text", "") if isinstance(item, dict) else str(item)
            for item in raw_text
        )

    json_text = _extract_json_object(str(raw_text))
    if json_text is None:
        print("[trip_planner_agent] 未能从单日编辑结果中提取 JSON。")
        print(f"[trip_planner_agent] 原始返回预览: {str(raw_text)[:300]}")
        return None, token_usage

    try:
        payload = json.loads(json_text)
        if not isinstance(payload, dict):
            raise ValueError("单日编辑结果不是 JSON 对象。")
        normalized_payload = _normalize_day_edit_payload(payload)
        return DayEditDraft.model_validate(normalized_payload), token_usage
    except Exception as exc:
        print(f"[trip_planner_agent] 单日编辑 JSON 解析失败: {type(exc).__name__}: {exc}")
        print(f"[trip_planner_agent] 原始返回预览: {str(raw_text)[:300]}")
        return None, token_usage
