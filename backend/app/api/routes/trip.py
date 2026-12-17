from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.models.schemas import (
    AgentSessionResponse,
    AgentSteerRequest,
    AgentToolConfirmRequest,
    Itinerary,
    TokenStatsResponse,
    TripDetailResponse,
    TripEditRequest,
    TripListResponse,
    TripRequest,
    TripSaveRequest,
)
from app.services.agent_session_service import (
    AgentSessionRecorder,
    get_agent_session,
    push_session_steer,
    request_session_cancel,
    resolve_session_tool_confirm,
)
from app.services.city_registry_service import CityCoverageTier
from app.services.city_resolver_service import (
    CityResolutionResult,
    CityResolutionUnavailableError,
    resolve_city,
)
from app.services.place_candidate_service import (
    CandidateCollectionUnavailableError,
    CityCandidatePool,
    PlaceCandidateCategory,
    collect_city_candidate_pool,
)
from app.services.storage_service import (
    delete_itinerary_by_trip_id,
    get_itinerary_by_trip_id,
    get_token_stats,
    list_saved_itineraries,
    save_itinerary,
)
from app.services.trip_service import (
    AgentRunCancelled,
    DynamicConstraintUnsatisfiedError,
    edit_trip_itinerary,
    generate_dynamic_trip_itinerary,
    generate_trip_itinerary,
)


router = APIRouter(prefix="/trip", tags=["trip"])


def _http_error_from_resolution(request: TripRequest) -> tuple[
    CityResolutionResult,
    CityCandidatePool | None,
]:
    """解析目的地并在动态路径收集候选；失败时抛 HTTPException。"""
    try:
        city_resolution = resolve_city(request.destination)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_destination",
                "message": str(exc),
            },
        ) from exc
    except CityResolutionUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "city_resolution_unavailable",
                "message": str(exc),
                "reason": exc.reason,
            },
        ) from exc

    if city_resolution.tier is CityCoverageTier.INSUFFICIENT_DATA:
        is_province_scope = (
            city_resolution.resolution_reason == "province_requires_city"
        )
        province_example = (
            "，例如输入“西宁”"
            if "青海" in city_resolution.city
            else ""
        )
        raise HTTPException(
            status_code=422,
            detail={
                "code": (
                    "unsupported_destination_scope"
                    if is_province_scope
                    else "insufficient_city_data"
                ),
                "message": (
                    (
                        f"“{city_resolution.city}”是省级目的地，当前版本支持单城市规划。"
                        f"请输入省内具体城市{province_example}后重试。"
                    )
                    if is_province_scope
                    else (
                        f"暂时无法确认“{city_resolution.city}”是可规划的旅游目的地，"
                        "请检查城市名称后重试。"
                    )
                ),
                "destination": city_resolution.city,
                "coverage_tier": city_resolution.tier.value,
                "administrative_level": city_resolution.administrative_level,
            },
        )

    if city_resolution.tier is CityCoverageTier.DYNAMIC:
        try:
            import time as _time

            _pool_started = _time.perf_counter()
            candidate_pool = collect_city_candidate_pool(
                city=city_resolution.city,
                adcode=city_resolution.adcode,
                administrative_level=city_resolution.administrative_level,
                preferences=request.preferences,
                pace=request.pace,
                special_notes=request.special_notes,
                dietary_preferences=request.dietary_preferences,
            )
            print(
                "[trip] candidate_pool "
                f"city={city_resolution.city} "
                f"elapsed={round((_time.perf_counter() - _pool_started) * 1000, 1)}ms"
            )
        except CandidateCollectionUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "candidate_collection_unavailable",
                    "message": str(exc),
                    "destination": city_resolution.city,
                    "reason": exc.reason,
                    "category": exc.category,
                },
            ) from exc

        candidate_counts = {
            category.value: len(candidate_pool.candidates_for(category))
            for category in PlaceCandidateCategory
        }
        minimum_counts = {
            category.value: minimum
            for category, minimum in candidate_pool.minimum_counts.items()
        }
        if not candidate_pool.meets_minimum:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "insufficient_candidate_data",
                    "message": (
                        f"“{city_resolution.city}”的可验证地点候选不足，"
                        "暂时无法生成可靠行程。"
                    ),
                    "destination": city_resolution.city,
                    "coverage_tier": city_resolution.tier.value,
                    "candidate_counts": candidate_counts,
                    "minimum_counts": minimum_counts,
                    "shortages": {
                        category.value: shortage
                        for category, shortage in candidate_pool.shortages.items()
                    },
                },
            )
        return city_resolution, candidate_pool

    return city_resolution, None


def _run_trip_generation(
    request: TripRequest,
    city_resolution: CityResolutionResult,
    candidate_pool: CityCandidatePool | None,
    recorder: AgentSessionRecorder | None = None,
) -> Itinerary:
    """按覆盖分级执行生成；可注入外部 recorder（SSE）。"""
    normalized_request = request.model_copy(
        update={"destination": city_resolution.city},
    )
    if city_resolution.tier is CityCoverageTier.DYNAMIC:
        assert candidate_pool is not None
        try:
            if recorder is None:
                return generate_dynamic_trip_itinerary(
                    normalized_request,
                    candidate_pool,
                )
            return generate_dynamic_trip_itinerary(
                normalized_request,
                candidate_pool,
                recorder=recorder,
            )
        except DynamicConstraintUnsatisfiedError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "distance_constraint_unsatisfied",
                    "message": str(exc),
                    "destination": city_resolution.city,
                    "coverage_tier": city_resolution.tier.value,
                },
            ) from exc

    if recorder is None:
        return generate_trip_itinerary(normalized_request)
    return generate_trip_itinerary(normalized_request, recorder=recorder)


@router.get("", response_model=TripListResponse)
def list_trips() -> TripListResponse:
    """返回已保存行程的摘要列表。"""
    return list_saved_itineraries()


@router.post("/generate", response_model=Itinerary)
def generate_trip(request: TripRequest) -> Itinerary:
    """生成结构化 itinerary。"""
    city_resolution, candidate_pool = _http_error_from_resolution(request)
    return _run_trip_generation(request, city_resolution, candidate_pool)


@router.post("/generate/stream")
async def generate_trip_stream(request: TripRequest) -> StreamingResponse:
    """SSE 流式生成：实时推送 agent 事件，最后推送 itinerary。"""
    city_resolution, candidate_pool = _http_error_from_resolution(request)

    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def push(payload: dict[str, Any] | None) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, payload)

    def worker() -> None:
        kind = (
            "dynamic_planner"
            if city_resolution.tier is CityCoverageTier.DYNAMIC
            else "curated_planner"
        )
        recorder = AgentSessionRecorder(
            kind=kind,
            destination=city_resolution.city,
            request_payload=request.model_dump(mode="json"),
            auto_start=False,
        )
        push(
            {
                "channel": "meta",
                "session_id": recorder.session_id,
                "kind": kind,
                "destination": city_resolution.city,
            }
        )
        recorder.add_listener(
            lambda event: push(
                {
                    "channel": "agent_event",
                    "session_id": recorder.session_id,
                    "event": event.model_dump(mode="json"),
                }
            )
        )
        recorder.start()
        try:
            itinerary = _run_trip_generation(
                request,
                city_resolution,
                candidate_pool,
                recorder=recorder,
            )
            push(
                {
                    "channel": "itinerary",
                    "session_id": recorder.session_id,
                    "itinerary": itinerary.model_dump(mode="json"),
                }
            )
        except AgentRunCancelled:
            push(
                {
                    "channel": "error",
                    "session_id": recorder.session_id,
                    "code": "cancelled",
                    "message": "用户取消了本次生成",
                }
            )
        except HTTPException as exc:
            detail = exc.detail
            message = (
                detail.get("message")
                if isinstance(detail, dict)
                else str(detail)
            )
            code = (
                detail.get("code")
                if isinstance(detail, dict)
                else "http_error"
            )
            push(
                {
                    "channel": "error",
                    "session_id": recorder.session_id,
                    "code": code,
                    "message": message,
                    "detail": detail,
                }
            )
        except Exception as exc:
            push(
                {
                    "channel": "error",
                    "session_id": recorder.session_id,
                    "code": "generation_failed",
                    "message": f"{type(exc).__name__}: {exc}",
                }
            )
        finally:
            push({"channel": "done", "session_id": recorder.session_id})
            push(None)

    threading.Thread(target=worker, daemon=True).start()

    async def event_generator():
        while True:
            item = await queue.get()
            if item is None:
                break
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/stats", response_model=TokenStatsResponse)
def get_trip_token_stats() -> TokenStatsResponse:
    """返回所有已保存行程的 token 消耗统计。"""
    return get_token_stats()


@router.get("/sessions/{session_id}", response_model=AgentSessionResponse)
def get_trip_session(session_id: str) -> AgentSessionResponse:
    """查询一次 agent run 的会话与事件时间线（M0）。"""
    session = get_agent_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Agent session not found.")
    return session


@router.post("/sessions/{session_id}/cancel")
def cancel_trip_session(session_id: str) -> dict[str, Any]:
    """请求取消正在运行的 agent session（M1）。"""
    session = get_agent_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Agent session not found.")
    cancelled = request_session_cancel(session_id)
    return {
        "session_id": session_id,
        "cancel_requested": cancelled,
        "status": session.status.value,
        "message": (
            "已请求取消，agent 将在当前步骤结束后停止。"
            if cancelled
            else "会话已结束或不在可取消状态。"
        ),
    }


@router.post("/sessions/{session_id}/steer")
def steer_trip_session(
    session_id: str,
    request: AgentSteerRequest,
) -> dict[str, Any]:
    """向运行中的 session 注入中途纠偏指令（M2）。"""
    session = get_agent_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Agent session not found.")
    ok = push_session_steer(session_id, request.message)
    if not ok:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "session_not_running",
                "message": "会话不在运行中，无法注入 steer。",
                "status": session.status.value,
            },
        )
    return {
        "session_id": session_id,
        "accepted": True,
        "message": "纠偏指令已入队，将在下一轮或下一次工具间隙生效。",
    }


@router.post("/sessions/{session_id}/confirm_tool")
def confirm_trip_tool(
    session_id: str,
    request: AgentToolConfirmRequest,
) -> dict[str, Any]:
    """确认或拒绝待执行工具（M2 HITL）。"""
    session = get_agent_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Agent session not found.")
    ok = resolve_session_tool_confirm(
        session_id,
        request.tool_call_id,
        approved=request.approved,
    )
    if not ok:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "confirm_not_pending",
                "message": "没有找到对应的待确认工具，可能已超时或已处理。",
                "tool_call_id": request.tool_call_id,
            },
        )
    return {
        "session_id": session_id,
        "tool_call_id": request.tool_call_id,
        "approved": request.approved,
        "message": "已批准执行该工具。" if request.approved else "已拒绝执行该工具。",
    }


@router.post("/edit", response_model=Itinerary)
def edit_trip(request: TripEditRequest) -> Itinerary:
    """根据用户编辑指令返回更新后的 itinerary。"""
    return edit_trip_itinerary(request)


@router.post("/save")
def save_trip(request: TripSaveRequest) -> dict[str, str]:
    """保存 itinerary，并返回 trip_id。"""
    saved_trip_id = save_itinerary(request.itinerary)
    return {
        "message": "Trip itinerary saved successfully.",
        "trip_id": saved_trip_id,
    }


@router.get("/{trip_id}", response_model=TripDetailResponse)
def get_trip_detail(trip_id: str) -> TripDetailResponse:
    """根据 trip_id 查询已保存 itinerary。"""
    trip_detail = get_itinerary_by_trip_id(trip_id)
    if trip_detail is None:
        raise HTTPException(status_code=404, detail="Trip not found.")
    return trip_detail


@router.delete("/{trip_id}")
def delete_trip(trip_id: str) -> dict[str, str]:
    """根据 trip_id 删除已保存 itinerary。"""
    deleted = delete_itinerary_by_trip_id(trip_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Trip not found.")
    return {
        "message": "Trip itinerary deleted successfully.",
        "trip_id": trip_id,
    }
