from __future__ import annotations

from datetime import date as DateType, timedelta

from app.agents.trip_planner_agent import (
    DynamicPlannerDayDraft,
    DynamicPlannerDraft,
    generate_day_edit_draft,
    generate_dynamic_planner_draft,
    generate_planner_draft,
)
from app.config import ENABLE_AMAP_ENRICHMENT
from app.agents.events import AgentEvent, AgentEventType
from app.models.schemas import (
    AgentSessionStatus,
    BudgetBreakdown,
    DayPlan,
    HotelItem,
    Itinerary,
    MealItem,
    SpotItem,
    TokenUsage,
    TransportItem,
    TripEditRequest,
    TripRequest,
)
from app.services.agent_session_service import AgentSessionRecorder
from app.services.map_service import enrich_itinerary_with_map_data
from app.services.fallback_candidates import extract_fallback_candidates
from app.services.place_candidate_service import (
    CityCandidatePool,
    PlaceCandidate,
    PlaceCandidateCategory,
    ensure_landscape_spot_candidates,
    extract_max_spot_distance_km,
    haversine_km,
    recover_spots_for_distance_constraint,
    select_spots_within_distance,
)
from app.services.trip_preference import (
    PreferenceConstraints,
    build_landscape_tips,
    build_transport_tips,
    day_plan_density,
    instruction_avoids_landscape,
    instruction_requests_spot_change,
    is_sea_view_place,
    is_sunrise_place,
    local_transport_mode_label,
    notes_request_sea_view,
    notes_request_sunrise,
    place_preference_score,
    requests_two_spots_per_day,
    resolve_preference_constraints,
    urban_fallback_spot_names,
)


class DynamicConstraintUnsatisfiedError(ValueError):
    """动态规划无法在满足用户硬约束的前提下生成可验证行程。"""


TECHNICAL_TIP_KEYWORDS = (
    "LLM",
    "RAG",
    "LangChain",
    "Chroma",
    "演示",
    "测试",
    "规则",
    "模型",
    "源码",
    "trip_service",
)


def _clean_user_tips(tips: list[str], destination: str | None = None) -> list[str]:
    """过滤内部实现说明，只保留用户真正能用到的旅行建议。"""
    cleaned_tips: list[str] = []
    for tip in tips:
        normalized_tip = tip.strip()
        if not normalized_tip:
            continue
        if any(keyword in normalized_tip for keyword in TECHNICAL_TIP_KEYWORDS):
            continue
        if normalized_tip not in cleaned_tips:
            cleaned_tips.append(normalized_tip)

    if cleaned_tips:
        return cleaned_tips

    place_text = destination or "目的地"
    return [
        f"建议根据{place_text}当天实时天气准备雨具或薄外套，早晚和临水区域体感可能偏凉。",
        "古镇、生态廊道和石板路更适合慢慢走，鞋子尽量选择舒适防滑的款式。",
        "热门景点建议错峰出发，给拍照、用餐和交通预留更从容的缓冲时间。",
    ]


def _finalize_user_tips(tips: list[str], request: TripRequest) -> list[str]:
    """合并出行偏好提示，不增加外部调用。"""
    merged = list(tips)
    for tip in build_transport_tips(request):
        if tip not in merged:
            merged.append(tip)
    return _clean_user_tips(merged, request.destination)


def _candidate_web_scores(
    candidate: PlaceCandidate,
    web_signals: dict[str, dict[str, object]] | None,
) -> tuple[float, float]:
    if not web_signals:
        return 0.0, 0.0
    from app.services.web_preference_signals import lookup_web_scores

    return lookup_web_scores(
        name=candidate.name,
        poi_id=candidate.poi_id,
        web_signals=web_signals,
    )


def _candidate_web_theme_scores(
    candidate: PlaceCandidate,
    web_signals: dict[str, dict[str, object]] | None,
) -> dict[str, float]:
    if not web_signals:
        return {}
    from app.services.web_preference_signals import lookup_web_theme_scores

    return lookup_web_theme_scores(
        name=candidate.name,
        poi_id=candidate.poi_id,
        web_signals=web_signals,
    )


def _rank_candidates_for_request(
    candidates: list[PlaceCandidate],
    *,
    request: TripRequest,
    category: str,
    slot: str | None = None,
    exclude_ids: set[str] | None = None,
    day_index: int | None = None,
    landscape_days: set[int] | None = None,
    constraints: PreferenceConstraints | None = None,
    web_signals: dict[str, dict[str, object]] | None = None,
) -> list[PlaceCandidate]:
    """按用户备注对候选粗排序，避免每次都固定取池子前几名。"""
    excluded = exclude_ids or set()
    scored: list[tuple[float, int, PlaceCandidate]] = []
    for index, candidate in enumerate(candidates):
        if candidate.poi_id in excluded:
            continue
        viral, local = _candidate_web_scores(candidate, web_signals)
        theme_scores = _candidate_web_theme_scores(candidate, web_signals)
        score = place_preference_score(
            name=candidate.name,
            type_name=candidate.type_name,
            category=category,
            special_notes=request.special_notes,
            slot=slot,
            day_index=day_index,
            landscape_days=landscape_days,
            constraints=constraints,
            web_viral_score=viral,
            web_local_score=local,
            web_theme_scores=theme_scores,
        )
        scored.append((score, index, candidate))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored]


def _pick_candidate(
    candidates: list[PlaceCandidate],
    *,
    request: TripRequest,
    category: str,
    slot: str | None = None,
    exclude_ids: set[str] | None = None,
    preferred_id: str | None = None,
    by_id: dict[str, PlaceCandidate] | None = None,
    day_index: int | None = None,
    landscape_days: set[int] | None = None,
    forbid_landscape: bool = False,
    constraints: PreferenceConstraints | None = None,
    web_signals: dict[str, dict[str, object]] | None = None,
) -> PlaceCandidate | None:
    pool = candidates
    if forbid_landscape and category == "spot":
        filtered = [
            item
            for item in candidates
            if not is_sea_view_place(item.name, item.type_name)
        ]
        if filtered:
            pool = filtered
    ranked = _rank_candidates_for_request(
        pool,
        request=request,
        category=category,
        slot=slot,
        exclude_ids=exclude_ids,
        day_index=day_index,
        landscape_days=landscape_days,
        constraints=constraints,
        web_signals=web_signals,
    )
    if preferred_id and by_id and preferred_id in by_id:
        preferred = by_id[preferred_id]
        preferred_ok = preferred.poi_id not in (exclude_ids or set())
        if preferred_ok and forbid_landscape and is_sea_view_place(
            preferred.name, preferred.type_name
        ):
            preferred_ok = False
        if preferred_ok and constraints is not None and constraints.avoid_viral:
            preferred_viral, _preferred_local = _candidate_web_scores(
                preferred, web_signals
            )
            if preferred_viral >= 0.5:
                preferred_ok = False
        if preferred_ok:
            viral, local = _candidate_web_scores(preferred, web_signals)
            preferred_themes = _candidate_web_theme_scores(preferred, web_signals)
            preferred_score = place_preference_score(
                name=preferred.name,
                type_name=preferred.type_name,
                category=category,
                special_notes=request.special_notes,
                slot=slot,
                day_index=day_index,
                landscape_days=landscape_days,
                constraints=constraints,
                web_viral_score=viral,
                web_local_score=local,
                web_theme_scores=preferred_themes,
            )
            best = ranked[0] if ranked else None
            if best is not None:
                best_viral, best_local = _candidate_web_scores(best, web_signals)
                best_themes = _candidate_web_theme_scores(best, web_signals)
                best_score = place_preference_score(
                    name=best.name,
                    type_name=best.type_name,
                    category=category,
                    special_notes=request.special_notes,
                    slot=slot,
                    day_index=day_index,
                    landscape_days=landscape_days,
                    constraints=constraints,
                    web_viral_score=best_viral,
                    web_local_score=best_local,
                    web_theme_scores=best_themes,
                )
            else:
                best_score = preferred_score
            # 草稿点位明显不符合看海/避网红等备注时，改用更高分候选。
            if best is not None and preferred_score + 1.5 < best_score:
                return best
            return preferred
    return ranked[0] if ranked else None


def _spot_item_from_candidate(
    spot: PlaceCandidate,
    *,
    destination: str,
    start_time: str,
    end_time: str,
    description: str,
    estimated_cost: float,
) -> SpotItem:
    return SpotItem(
        name=spot.name,
        start_time=start_time,
        end_time=end_time,
        description=description,
        estimated_cost=estimated_cost,
        location=spot.district or spot.city or destination,
        image_url=spot.image_url,
        address=spot.address,
        latitude=spot.latitude,
        longitude=spot.longitude,
        poi_id=spot.poi_id,
    )


def _meal_item_from_candidate(
    meal: PlaceCandidate,
    *,
    meal_type: str,
    estimated_cost: float,
    notes: str,
) -> MealItem:
    return MealItem(
        name=meal.name,
        meal_type=meal_type,
        estimated_cost=estimated_cost,
        notes=notes,
        address=meal.address,
        latitude=meal.latitude,
        longitude=meal.longitude,
        poi_id=meal.poi_id,
        image_url=meal.image_url,
    )


def _build_day_transport(
    *,
    mode: str,
    hotel_name: str,
    spot_names: list[str],
    daily_cost: float,
) -> list[TransportItem]:
    """按景点顺序生成市内交通段；费用集中在首段，避免改预算算法。"""
    if not spot_names:
        return []
    legs: list[TransportItem] = [
        TransportItem(
            mode=mode,
            from_place=hotel_name,
            to_place=spot_names[0],
            estimated_cost=daily_cost,
            duration="请以实时地图路线为准",
        )
    ]
    for index in range(len(spot_names) - 1):
        legs.append(
            TransportItem(
                mode=mode,
                from_place=spot_names[index],
                to_place=spot_names[index + 1],
                estimated_cost=0.0,
                duration="请以实时地图路线为准",
            )
        )
    return legs


def _requests_no_fixed_spot(instruction: str) -> bool:
    """识别明确取消景点的指令，避免把“不要安排太满”误判为空行程。"""
    normalized = "".join(instruction.split())
    return any(
        phrase in normalized
        for phrase in (
            "不要安排景点",
            "不安排景点",
            "取消景点",
            "不去景点",
            "改成自由活动",
        )
    )


def _stable_bucket(text: str, modulo: int) -> int:
    """基于文本生成一个稳定桶值，用来做确定性的价格浮动。"""
    return sum(ord(char) for char in text) % modulo if modulo > 0 else 0


def _prorate_amounts(total: float, weights: list[float]) -> list[float]:
    """按权重拆分金额，同时保证拆分后的总和与原总额一致。"""
    if not weights:
        return []

    safe_weights = [max(weight, 0.01) for weight in weights]
    total_cents = max(int(round(total * 100)), 0)
    weight_sum = sum(safe_weights)
    raw_cents = [(total_cents * weight) / weight_sum for weight in safe_weights]
    base_cents = [int(value) for value in raw_cents]
    remainder = total_cents - sum(base_cents)

    ranked_indexes = sorted(
        range(len(raw_cents)),
        key=lambda index: (raw_cents[index] - base_cents[index], -index),
        reverse=True,
    )
    for index in ranked_indexes[:remainder]:
        base_cents[index] += 1

    return [round(value / 100, 2) for value in base_cents]


def _estimate_ticket_cost(spot_name: str, description: str | None = None) -> float:
    """根据景点关键词估算门票，更接近真实行程而不是固定数值。"""
    text = f"{spot_name} {description or ''}"
    bucket = _stable_bucket(text, 4)

    if any(keyword in text for keyword in ("古城", "古镇", "公园", "廊道", "村", "湿地", "街区")):
        return [0.0, 20.0, 30.0, 40.0][bucket]
    if any(keyword in text for keyword in ("寺", "三塔", "博物馆", "遗址", "山庄")):
        return round(60.0 + (bucket * 18.0), 2)
    if any(keyword in text for keyword in ("索道", "缆车", "游船", "演出", "雪山")):
        return round(120.0 + (bucket * 28.0), 2)
    return round(35.0 + (bucket * 12.0), 2)


def _build_hotel_weights(day_count: int, start_date: DateType) -> list[float]:
    """让住宿费用按周末、尾日等因素轻微浮动。"""
    weights: list[float] = []
    for index in range(day_count):
        current_date = start_date + timedelta(days=index)
        weight = 1.0
        if current_date.weekday() in (4, 5):
            weight += 0.18
        if index == day_count - 1:
            weight += 0.08
        if index % 2 == 1:
            weight += 0.05
        weights.append(weight)
    return weights


def _build_meal_weights(day_count: int, preferences: list[str]) -> list[float]:
    """让美食偏好的用户在部分天数获得更高餐饮预算。"""
    foodie_bonus = 0.12 if "美食" in preferences else 0.0
    return [
        1.0 + foodie_bonus + (0.08 if index == day_count // 2 else 0.0) + ((index % 3) * 0.04)
        for index in range(day_count)
    ]


def _build_transport_weights(day_count: int, pace: str | None) -> list[float]:
    """让交通预算随行程节奏和首尾日轻微浮动。"""
    pace_bonus = 0.12 if pace == "紧凑" else -0.04 if pace == "轻松" else 0.04
    return [
        1.0 + pace_bonus + (0.16 if index in (0, day_count - 1) else 0.0) + (index * 0.03)
        for index in range(day_count)
    ]


def _apply_route_based_transport_costs(itinerary: Itinerary) -> None:
    """在已有路线距离时，用路线信息修正交通花费和耗时。"""
    for day in itinerary.days:
        for transport in day.transport:
            if transport.estimated_minutes is not None:
                transport.duration = f"{transport.estimated_minutes} 分钟"

            if transport.distance_km is None:
                continue

            mode = transport.mode or ""
            if "公交" in mode:
                cost = max(2.0, 2.0 + (transport.distance_km * 0.25))
            elif "步行" in mode:
                cost = 0.0
            elif "包车" in mode:
                cost = 30.0 + (transport.distance_km * 3.8)
            else:
                cost = 10.0 + (transport.distance_km * 2.2)

            transport.estimated_cost = round(cost, 2)


def _refresh_budget_breakdown(itinerary: Itinerary, request_budget: float | None = None) -> Itinerary:
    """从具体条目回算预算汇总，避免预算明细显得过于模板化。"""
    _apply_route_based_transport_costs(itinerary)

    transport_total = round(
        sum(item.estimated_cost for day in itinerary.days for item in day.transport),
        2,
    )
    hotel_total = round(
        sum(day.hotel.estimated_cost for day in itinerary.days if day.hotel is not None),
        2,
    )
    meal_total = round(
        sum(item.estimated_cost for day in itinerary.days for item in day.meals),
        2,
    )
    ticket_total = round(
        sum(item.estimated_cost for day in itinerary.days for item in day.spots),
        2,
    )

    subtotal = transport_total + hotel_total + meal_total + ticket_total
    if request_budget is not None:
        other_total = round(max(0.0, min(request_budget * 0.12, request_budget - subtotal)), 2)
    else:
        other_total = round(max(subtotal * 0.06, 0.0), 2)

    total = round(subtotal + other_total, 2)
    itinerary.budget_breakdown = BudgetBreakdown(
        transport=transport_total,
        hotel=hotel_total,
        meals=meal_total,
        tickets=ticket_total,
        other=other_total,
        total=total,
    )
    itinerary.estimated_budget = total
    return itinerary


def _maybe_enrich_itinerary_with_map_data(
    itinerary: Itinerary,
    city: str | None = None,
    request_budget: float | None = None,
) -> Itinerary:
    """按开关补充地图信息，并在最后统一刷新预算。"""
    if ENABLE_AMAP_ENRICHMENT:
        try:
            itinerary = enrich_itinerary_with_map_data(itinerary, city=city)
        except Exception:
            pass

    return _refresh_budget_breakdown(itinerary, request_budget=request_budget)


def _validated_dynamic_draft(
    draft: DynamicPlannerDraft | None,
    candidate_pool: CityCandidatePool,
    day_count: int,
    max_spot_distance_km: float | None = None,
) -> DynamicPlannerDraft | None:
    """拒绝包含候选池外 ID、重复 day_index 或违反间距约束的动态 Planner 结果。"""
    if draft is None:
        return None

    candidate_ids = {
        category: {
            candidate.poi_id
            for candidate in candidate_pool.candidates_for(category)
        }
        for category in PlaceCandidateCategory
    }
    if draft.hotel_poi_id not in candidate_ids[PlaceCandidateCategory.HOTEL]:
        return None
    if sorted(day.day_index for day in draft.days) != list(range(1, day_count + 1)):
        return None

    for day in draft.days:
        if day.spot_poi_id not in candidate_ids[PlaceCandidateCategory.SPOT]:
            return None
        if day.meal_poi_id not in candidate_ids[PlaceCandidateCategory.MEAL]:
            return None
        # 可选字段无效时清空，不整份回退，避免影响演示成功率。
        if (
            day.afternoon_spot_poi_id
            and day.afternoon_spot_poi_id not in candidate_ids[PlaceCandidateCategory.SPOT]
        ):
            day.afternoon_spot_poi_id = None
        if (
            day.dinner_poi_id
            and day.dinner_poi_id not in candidate_ids[PlaceCandidateCategory.MEAL]
        ):
            day.dinner_poi_id = None

    if max_spot_distance_km is not None:
        spot_map = {
            candidate.poi_id: candidate
            for candidate in candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
        }
        selected_spots = [spot_map[day.spot_poi_id] for day in draft.days]
        for i, left in enumerate(selected_spots):
            for right in selected_spots[i + 1 :]:
                if (
                    haversine_km(
                        left.latitude,
                        left.longitude,
                        right.latitude,
                        right.longitude,
                    )
                    > max_spot_distance_km
                ):
                    return None

    return draft


def _candidate_map(
    candidate_pool: CityCandidatePool,
    category: PlaceCandidateCategory,
) -> dict[str, PlaceCandidate]:
    return {
        candidate.poi_id: candidate
        for candidate in candidate_pool.candidates_for(category)
    }


class AgentRunCancelled(Exception):
    """流式生成过程中用户取消。"""


def generate_dynamic_trip_itinerary(
    request: TripRequest,
    candidate_pool: CityCandidatePool,
    recorder: AgentSessionRecorder | None = None,
) -> Itinerary:
    """使用地图候选生成动态城市行程，所有展示实体都由 POI ID 回填。"""
    owns_recorder = recorder is None
    if recorder is None:
        recorder = AgentSessionRecorder(
            kind="dynamic_planner",
            destination=request.destination,
            request_payload=request.model_dump(mode="json"),
        )
    try:
        return _generate_dynamic_trip_itinerary_with_session(
            request,
            candidate_pool,
            recorder,
        )
    except AgentRunCancelled:
        if recorder.status == AgentSessionStatus.RUNNING:
            recorder.cancel()
        raise
    except Exception as exc:
        if owns_recorder or recorder.status == AgentSessionStatus.RUNNING:
            recorder.fail(f"{type(exc).__name__}: {exc}")
        raise


def _generate_dynamic_trip_itinerary_with_session(
    request: TripRequest,
    candidate_pool: CityCandidatePool,
    recorder: AgentSessionRecorder,
) -> Itinerary:
    """动态行程生成主体；session 生命周期由外层管理。"""
    day_count = max((request.end_date - request.start_date).days + 1, 1)
    max_spot_distance_km = extract_max_spot_distance_km(request.special_notes)
    raw_draft, planner_usage = generate_dynamic_planner_draft(
        request=request,
        candidate_pool=candidate_pool,
        day_count=day_count,
        on_event=recorder.emit,
        should_cancel=recorder.should_cancel,
        drain_steers=recorder.drain_steers,
        request_tool_confirm=recorder.request_tool_confirm,
    )
    if recorder.should_cancel():
        raise AgentRunCancelled("用户取消了本次生成")
    draft = _validated_dynamic_draft(
        raw_draft,
        candidate_pool,
        day_count,
        max_spot_distance_km=max_spot_distance_km,
    )

    spots = candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
    meals = candidate_pool.candidates_for(PlaceCandidateCategory.MEAL)
    hotels = candidate_pool.candidates_for(PlaceCandidateCategory.HOTEL)
    if not spots or not meals or not hotels:
        raise ValueError("动态城市候选池缺少景点、餐饮或住宿，无法生成行程。")

    fallback_spots = spots
    distance_constraint_satisfied = True
    used_distance_recovery = False
    if draft is None and max_spot_distance_km is not None:
        clustered = select_spots_within_distance(
            spots, day_count, max_spot_distance_km
        )
        if clustered is not None:
            fallback_spots = clustered
        else:
            recovered = recover_spots_for_distance_constraint(
                candidate_pool,
                day_count=day_count,
                max_distance_km=max_spot_distance_km,
                destination=request.destination,
                preferences=request.preferences,
                special_notes=request.special_notes,
            )
            if recovered is not None:
                fallback_spots = recovered
                used_distance_recovery = True
                # resolve 可能写入了新 POI，刷新索引
                spots = candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
            else:
                raise DynamicConstraintUnsatisfiedError(
                    f"无法在「{request.destination}」选出 {day_count} 个两两间距"
                    f"不超过 {max_spot_distance_km:g} 公里的可验证景点。"
                    "请放宽间距约束，或更换目的地后重试。"
                )

    # 结构化偏好：未提看海/日出不强制也不封杀；指定第 N / 后面几天则按天履约
    pref = resolve_preference_constraints(
        request.special_notes, day_count=day_count
    )
    need_sea = pref.sea_view.requested
    need_sunrise = pref.sunrise.requested
    landscape_days = (
        set(pref.landscape_allowed_days() or ())
        if pref.landscape_requested
        else None
    )
    landscape_added = 0
    if pref.landscape_requested:
        landscape_added = ensure_landscape_spot_candidates(
            candidate_pool,
            destination=request.destination,
            special_notes=request.special_notes,
            page_size=15,
        )
        print(
            f"[dynamic_trip] landscape ensure added={landscape_added} "
            f"days={sorted(landscape_days) if landscape_days else []}"
        )
        spots = candidate_pool.candidates_for(PlaceCandidateCategory.SPOT)
        hotels = candidate_pool.candidates_for(PlaceCandidateCategory.HOTEL)
        # 看海点通常远离市区，间距簇会把它们剔掉；有景观硬需求时改用全量景点池
        fallback_spots = spots

    spot_by_id = _candidate_map(candidate_pool, PlaceCandidateCategory.SPOT)
    meal_by_id = _candidate_map(candidate_pool, PlaceCandidateCategory.MEAL)
    hotel_by_id = _candidate_map(candidate_pool, PlaceCandidateCategory.HOTEL)
    density = day_plan_density(request.pace, special_notes=request.special_notes)
    transport_mode = local_transport_mode_label(request.local_transport)
    sea_candidates = [
        item for item in spots if is_sea_view_place(item.name, item.type_name)
    ]
    sunrise_candidates = [
        item for item in spots if is_sunrise_place(item.name, item.type_name)
    ]
    landscape_pool: list[PlaceCandidate] = []
    seen_landscape_ids: set[str] = set()
    for item in (*sea_candidates, *sunrise_candidates):
        if item.poi_id in seen_landscape_ids:
            continue
        seen_landscape_ids.add(item.poi_id)
        landscape_pool.append(item)
    urban_spot_pool = [
        item for item in spots if not is_sea_view_place(item.name, item.type_name)
    ] or spots
    # 若收集阶段未写入网页证据，装配前按激活主题再补一次
    from app.services.web_preference_signals import active_evidence_themes

    needs_web_evidence = bool(
        active_evidence_themes(
            constraints=pref,
            special_notes=request.special_notes,
            preferences=request.preferences,
        )
    )
    if needs_web_evidence and not candidate_pool.web_signals:
        try:
            from app.services.web_preference_signals import (
                enrich_pool_with_web_preference_signals,
            )

            enrich_pool_with_web_preference_signals(
                candidate_pool,
                destination=request.destination,
                special_notes=request.special_notes,
                preferences=request.preferences,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[dynamic_trip] web evidence enrich skipped: {exc}")
    web_signals = candidate_pool.web_signals

    selected_hotel = (
        hotel_by_id[draft.hotel_poi_id]
        if draft is not None
        else _pick_candidate(
            hotels,
            request=request,
            category="hotel",
            landscape_days=landscape_days,
            constraints=pref,
            web_signals=web_signals,
        )
        or hotels[0]
    )

    used_spot_ids: set[str] = set()
    used_meal_ids: set[str] = set()
    selected_days: list[
        tuple[
            PlaceCandidate,
            PlaceCandidate | None,
            PlaceCandidate,
            PlaceCandidate | None,
            DynamicPlannerDayDraft | None,
        ]
    ] = []
    ticket_costs: list[float] = []
    for index in range(day_count):
        day_number = index + 1
        planner_day = (
            next((day for day in draft.days if day.day_index == day_number), None)
            if draft is not None
            else None
        )
        allow_landscape = pref.force_landscape_on_day(day_number)
        forbid_landscape = pref.forbid_landscape_on_day(day_number)
        preferred_morning_id = (
            planner_day.spot_poi_id if planner_day is not None else None
        )
        # 仅在约束允许的景观日上午锁定看海/日出点
        if allow_landscape and landscape_pool:
            forced = _pick_candidate(
                landscape_pool,
                request=request,
                category="spot",
                slot="morning",
                exclude_ids=used_spot_ids,
                day_index=day_number,
                landscape_days=landscape_days,
                constraints=pref,
                web_signals=web_signals,
            )
            if forced is not None:
                selected_spot = forced
                preferred_morning_id = None
            else:
                selected_spot = None
        else:
            selected_spot = None

        day_spot_pool = urban_spot_pool if forbid_landscape else fallback_spots
        if selected_spot is None:
            selected_spot = _pick_candidate(
                day_spot_pool,
                request=request,
                category="spot",
                slot="morning",
                exclude_ids=used_spot_ids,
                preferred_id=preferred_morning_id,
                by_id=spot_by_id,
                day_index=day_number,
                landscape_days=landscape_days,
                forbid_landscape=forbid_landscape,
                constraints=pref,
                web_signals=web_signals,
            )
        if selected_spot is None:
            # 候选不足时允许跨天复用，仍避免与当日已选重复。
            selected_spot = _pick_candidate(
                day_spot_pool,
                request=request,
                category="spot",
                slot="morning",
                exclude_ids=set(),
                preferred_id=preferred_morning_id,
                by_id=spot_by_id,
                day_index=day_number,
                landscape_days=landscape_days,
                forbid_landscape=forbid_landscape,
                constraints=pref,
                web_signals=web_signals,
            ) or day_spot_pool[index % len(day_spot_pool)]
        used_spot_ids.add(selected_spot.poi_id)
        day_used_spot_ids = {selected_spot.poi_id}

        afternoon_spot: PlaceCandidate | None = None
        if planner_day is not None and planner_day.afternoon_spot_poi_id:
            afternoon_spot = spot_by_id.get(planner_day.afternoon_spot_poi_id)
            if (
                afternoon_spot is not None
                and afternoon_spot.poi_id in day_used_spot_ids
            ):
                afternoon_spot = None
            if (
                afternoon_spot is not None
                and forbid_landscape
                and is_sea_view_place(afternoon_spot.name, afternoon_spot.type_name)
            ):
                afternoon_spot = None
        if afternoon_spot is None and density["spots"] >= 2:
            afternoon_spot = _pick_candidate(
                day_spot_pool,
                request=request,
                category="spot",
                slot="afternoon",
                exclude_ids=used_spot_ids,
                day_index=day_number,
                landscape_days=landscape_days,
                forbid_landscape=forbid_landscape,
                constraints=pref,
                web_signals=web_signals,
            ) or _pick_candidate(
                day_spot_pool,
                request=request,
                category="spot",
                slot="afternoon",
                exclude_ids=day_used_spot_ids,
                day_index=day_number,
                landscape_days=landscape_days,
                forbid_landscape=forbid_landscape,
                constraints=pref,
                web_signals=web_signals,
            )
        if afternoon_spot is not None:
            used_spot_ids.add(afternoon_spot.poi_id)
            day_used_spot_ids.add(afternoon_spot.poi_id)

        selected_meal = _pick_candidate(
            meals,
            request=request,
            category="meal",
            exclude_ids=used_meal_ids,
            preferred_id=(
                planner_day.meal_poi_id if planner_day is not None else None
            ),
            by_id=meal_by_id,
            day_index=day_number,
            constraints=pref,
            web_signals=web_signals,
        )
        if selected_meal is None:
            selected_meal = _pick_candidate(
                meals,
                request=request,
                category="meal",
                exclude_ids=set(),
                preferred_id=(
                    planner_day.meal_poi_id if planner_day is not None else None
                ),
                by_id=meal_by_id,
                day_index=day_number,
                constraints=pref,
                web_signals=web_signals,
            ) or meals[index % len(meals)]
        used_meal_ids.add(selected_meal.poi_id)
        day_used_meal_ids = {selected_meal.poi_id}

        dinner_meal: PlaceCandidate | None = None
        if planner_day is not None and planner_day.dinner_poi_id:
            dinner_meal = meal_by_id.get(planner_day.dinner_poi_id)
            if dinner_meal is not None and dinner_meal.poi_id in day_used_meal_ids:
                dinner_meal = None
            # 避网红时拒绝网页标记为高网红的晚餐草稿
            if dinner_meal is not None and pref.avoid_viral:
                viral, _local = _candidate_web_scores(dinner_meal, web_signals)
                if viral >= 0.5:
                    dinner_meal = None
        if dinner_meal is None and density["meals"] >= 2:
            dinner_meal = _pick_candidate(
                meals,
                request=request,
                category="meal",
                exclude_ids=used_meal_ids,
                day_index=day_number,
                constraints=pref,
                web_signals=web_signals,
            ) or _pick_candidate(
                meals,
                request=request,
                category="meal",
                exclude_ids=day_used_meal_ids,
                day_index=day_number,
                constraints=pref,
                web_signals=web_signals,
            )
        if dinner_meal is not None:
            used_meal_ids.add(dinner_meal.poi_id)

        selected_days.append(
            (selected_spot, afternoon_spot, selected_meal, dinner_meal, planner_day)
        )
        day_ticket = _estimate_ticket_cost(selected_spot.name, selected_spot.type_name)
        if afternoon_spot is not None:
            day_ticket += _estimate_ticket_cost(
                afternoon_spot.name, afternoon_spot.type_name
            )
        ticket_costs.append(round(day_ticket, 2))

    ticket_total = round(sum(ticket_costs), 2)
    target_total = request.budget * (
        0.78 if request.pace == "轻松" else 0.92 if request.pace == "紧凑" else 0.85
    )
    other_budget = round(request.budget * (0.05 + min(day_count, 4) * 0.01), 2)
    allocatable_budget = max(
        target_total - ticket_total - other_budget,
        request.budget * 0.45,
    )

    hotel_level = request.hotel_level or "舒适型"
    if "豪华" in hotel_level:
        hotel_ratio = 0.62
    elif "高档" in hotel_level or "高端" in hotel_level:
        hotel_ratio = 0.56
    elif "经济" in hotel_level:
        hotel_ratio = 0.40
    else:
        hotel_ratio = 0.50
    meal_ratio = 0.28 if "美食" in request.preferences else 0.22
    transport_ratio = max(0.12, 1 - hotel_ratio - meal_ratio)
    ratio_sum = hotel_ratio + meal_ratio + transport_ratio

    daily_hotel_costs = _prorate_amounts(
        allocatable_budget * hotel_ratio / ratio_sum,
        _build_hotel_weights(day_count, request.start_date),
    )
    daily_meal_costs = _prorate_amounts(
        allocatable_budget * meal_ratio / ratio_sum,
        _build_meal_weights(day_count, request.preferences),
    )
    daily_transport_costs = _prorate_amounts(
        allocatable_budget * transport_ratio / ratio_sum,
        _build_transport_weights(day_count, request.pace),
    )

    days: list[DayPlan] = []
    scheduled_sea_places: list[str] = []
    scheduled_sunrise_places: list[str] = []
    for index, (spot, afternoon_spot, meal, dinner_meal, planner_day) in enumerate(
        selected_days
    ):
        day_number = index + 1
        is_landscape_day = pref.force_landscape_on_day(day_number)
        spot_is_sea = is_sea_view_place(spot.name, spot.type_name)
        spot_is_sunrise = is_sunrise_place(spot.name, spot.type_name)
        spot_reason = (
            planner_day.spot_reason
            if planner_day is not None
            else "该地点来自当前城市的高德 POI 候选池。"
        )
        if need_sea and spot_is_sea and is_landscape_day:
            spot_reason = f"【看海】本站可观海：{spot.name}。{spot_reason}"
            if spot.name not in scheduled_sea_places:
                scheduled_sea_places.append(spot.name)
        if need_sunrise and spot_is_sunrise and is_landscape_day:
            spot_reason = f"【看日出】建议清晨抵达「{spot.name}」观日出。{spot_reason}"
            if spot.name not in scheduled_sunrise_places:
                scheduled_sunrise_places.append(spot.name)
        meal_notes = (
            planner_day.meal_notes
            if planner_day is not None
            else "餐厅来自当前城市的高德 POI 候选池，请以实际营业信息为准。"
        )
        daily_note = (
            planner_day.daily_note
            if planner_day is not None
            else "按真实地点候选安排，出发前请再次确认开放时间和交通情况。"
        )
        if is_landscape_day and (need_sea or need_sunrise):
            landscape_bits: list[str] = []
            if need_sea and spot_is_sea:
                landscape_bits.append(f"看海点：{spot.name}")
            if need_sunrise and spot_is_sunrise:
                landscape_bits.append(f"看日出点：{spot.name}")
            if landscape_bits:
                daily_note = f"{'；'.join(landscape_bits)}。{daily_note}"
            else:
                daily_note = (
                    "你提到的看海/看日出若未排入当日景点，请见行程末尾提示中的具体落点建议。"
                    f"{daily_note}"
                )
        theme = (
            planner_day.theme
            if planner_day is not None
            else f"{request.destination}第 {day_number} 天探索"
        )
        if is_landscape_day and spot_is_sea:
            theme = f"{request.destination}滨海看海日"
        elif is_landscape_day and need_sunrise and spot_is_sunrise:
            theme = f"{request.destination}清晨看日出"
        current_date = request.start_date + timedelta(days=index)

        morning_start = (
            planner_day.spot_start_time if planner_day is not None else "10:00"
        )
        morning_end = (
            planner_day.spot_end_time if planner_day is not None else "12:00"
        )
        if need_sunrise and spot_is_sunrise and is_landscape_day:
            morning_start = "06:00"
            morning_end = "08:30"

        day_spots = [
            _spot_item_from_candidate(
                spot,
                destination=request.destination,
                start_time=morning_start,
                end_time=morning_end,
                description=spot_reason,
                estimated_cost=_estimate_ticket_cost(spot.name, spot.type_name),
            )
        ]
        if afternoon_spot is not None:
            afternoon_reason = (
                planner_day.afternoon_spot_reason
                if planner_day is not None and planner_day.afternoon_spot_reason
                else "下午继续探索同城景点，节奏按偏好安排。"
            )
            if need_sea and is_sea_view_place(
                afternoon_spot.name, afternoon_spot.type_name
            ):
                afternoon_reason = (
                    f"【看海】本站可观海：{afternoon_spot.name}。{afternoon_reason}"
                )
                if afternoon_spot.name not in scheduled_sea_places:
                    scheduled_sea_places.append(afternoon_spot.name)
            if need_sunrise and is_sunrise_place(
                afternoon_spot.name, afternoon_spot.type_name
            ):
                if afternoon_spot.name not in scheduled_sunrise_places:
                    scheduled_sunrise_places.append(afternoon_spot.name)
            day_spots.append(
                _spot_item_from_candidate(
                    afternoon_spot,
                    destination=request.destination,
                    start_time=(
                        planner_day.afternoon_spot_start_time
                        if planner_day is not None
                        and planner_day.afternoon_spot_start_time
                        else "14:30"
                    ),
                    end_time=(
                        planner_day.afternoon_spot_end_time
                        if planner_day is not None
                        and planner_day.afternoon_spot_end_time
                        else "17:00"
                    ),
                    description=afternoon_reason,
                    estimated_cost=_estimate_ticket_cost(
                        afternoon_spot.name, afternoon_spot.type_name
                    ),
                )
            )

        lunch_cost = daily_meal_costs[index]
        dinner_cost = 0.0
        if dinner_meal is not None:
            lunch_cost = round(daily_meal_costs[index] * 0.55, 2)
            dinner_cost = round(daily_meal_costs[index] - lunch_cost, 2)
        day_meals = [
            _meal_item_from_candidate(
                meal,
                meal_type="午餐",
                estimated_cost=lunch_cost,
                notes=meal_notes,
            )
        ]
        if dinner_meal is not None:
            dinner_notes = (
                planner_day.dinner_notes
                if planner_day is not None and planner_day.dinner_notes
                else "晚餐建议，请以实际营业信息为准。"
            )
            day_meals.append(
                _meal_item_from_candidate(
                    dinner_meal,
                    meal_type="晚餐",
                    estimated_cost=dinner_cost,
                    notes=dinner_notes,
                )
            )

        days.append(
            DayPlan(
                day_index=index + 1,
                date=current_date,
                theme=theme,
                spots=day_spots,
                meals=day_meals,
                hotel=HotelItem(
                    name=selected_hotel.name,
                    level=hotel_level,
                    estimated_cost=daily_hotel_costs[index],
                    location=(
                        selected_hotel.district
                        or selected_hotel.city
                        or request.destination
                    ),
                    address=selected_hotel.address,
                    latitude=selected_hotel.latitude,
                    longitude=selected_hotel.longitude,
                    poi_id=selected_hotel.poi_id,
                    image_url=selected_hotel.image_url,
                ),
                transport=_build_day_transport(
                    mode=transport_mode,
                    hotel_name=selected_hotel.name,
                    spot_names=[item.name for item in day_spots],
                    daily_cost=daily_transport_costs[index],
                ),
                notes=[
                    f"当前旅行节奏：{request.pace or '适中'}",
                    f"市内交通偏好：{transport_mode}",
                    daily_note,
                    "门票、餐饮、住宿和交通金额均为预算估算，不代表实时可订价格。",
                ],
            )
        )

    preference_text = "、".join(request.preferences) if request.preferences else "常规旅行体验"
    summary = (
        draft.summary
        if draft is not None
        else f"这是一份为{request.destination}生成的 {day_count} 日动态行程，偏好重点为：{preference_text}。"
    )
    tip_seed = list(draft.tips) if draft is not None else []
    for tip in build_landscape_tips(
        destination=request.destination,
        special_notes=request.special_notes,
        sea_places=scheduled_sea_places,
        sunrise_places=scheduled_sunrise_places,
        landscape_days=landscape_days,
    ):
        if tip not in tip_seed:
            tip_seed.insert(0, tip)
    tips = _finalize_user_tips(tip_seed, request)
    source_notes = [
        "本行程的景点、餐饮和住宿实体均由高德 POI 回填（含网页搜索后动态落地的地点）。",
        "动态城市规划以网页/攻略参考资料为主选点，种子候选池仅作落地与兜底，用户硬约束优先。",
        "预算为规划估算，地点开放、营业和可订状态请以出发前实时信息为准。",
    ]
    if raw_draft is not None and draft is None:
        source_notes.append("动态 Planner 返回了无效或越界数据，已自动改用真实候选规则方案。")
    elif draft is None:
        source_notes.append("动态 Planner 当前不可用，已使用真实 POI 候选生成规则方案。")
    if max_spot_distance_km is not None:
        if draft is not None or distance_constraint_satisfied:
            note = (
                f"已按用户要求保证景点两两间距不超过 {max_spot_distance_km:g} 公里。"
            )
            if used_distance_recovery:
                note += "（种子候选不足时已通过网页搜索扩展同区域景点。）"
            source_notes.append(note)

    if recorder.should_cancel():
        raise AgentRunCancelled("用户取消了本次生成")
    recorder.emit(
        AgentEvent(
            type=AgentEventType.ENRICH_PROGRESS,
            data={"stage": "budget"},
            reason="正在整理预算与行程结构",
        )
    )
    token_usage = TokenUsage(
        planner_prompt_tokens=planner_usage.get("prompt_tokens", 0),
        planner_completion_tokens=planner_usage.get("completion_tokens", 0),
    )
    itinerary = Itinerary(
        trip_id=f"trip_{request.destination}_{request.start_date.isoformat()}",
        destination=request.destination,
        summary=summary,
        days=days,
        estimated_budget=0.0,
        budget_breakdown=BudgetBreakdown(),
        tips=tips,
        source_notes=source_notes,
        token_usage=token_usage,
        session_id=recorder.session_id,
    )
    result = _refresh_budget_breakdown(itinerary, request_budget=request.budget)
    recorder.complete(
        trip_id=result.trip_id,
        token_usage=token_usage.model_dump(mode="json"),
    )
    return result


def generate_trip_itinerary(
    request: TripRequest,
    recorder: AgentSessionRecorder | None = None,
) -> Itinerary:
    """生成完整 itinerary，并使用更真实的预算估算方式。"""
    owns_recorder = recorder is None
    if recorder is None:
        recorder = AgentSessionRecorder(
            kind="curated_planner",
            destination=request.destination,
            request_payload=request.model_dump(mode="json"),
        )
    try:
        return _generate_trip_itinerary_with_session(request, recorder)
    except AgentRunCancelled:
        if recorder.status == AgentSessionStatus.RUNNING:
            recorder.cancel()
        raise
    except Exception as exc:
        if owns_recorder or recorder.status == AgentSessionStatus.RUNNING:
            recorder.fail(f"{type(exc).__name__}: {exc}")
        raise


def _generate_trip_itinerary_with_session(
    request: TripRequest,
    recorder: AgentSessionRecorder,
) -> Itinerary:
    """沉淀城市行程生成主体；session 生命周期由外层管理。"""
    day_count = (request.end_date - request.start_date).days + 1
    day_count = max(day_count, 1)

    llm_draft, planner_usage, rag_contexts = generate_planner_draft(
        request,
        day_count,
        on_event=recorder.emit,
        should_cancel=recorder.should_cancel,
        drain_steers=recorder.drain_steers,
        request_tool_confirm=recorder.request_tool_confirm,
    )
    if recorder.should_cancel():
        raise AgentRunCancelled("用户取消了本次生成")

    token_usage = TokenUsage(
        rewrite_prompt_tokens=planner_usage.get("rewrite_prompt_tokens", 0),
        rewrite_completion_tokens=planner_usage.get("rewrite_completion_tokens", 0),
        embedding_prompt_tokens=planner_usage.get("embedding_prompt_tokens", 0),
        embedding_completion_tokens=planner_usage.get("embedding_completion_tokens", 0),
        planner_prompt_tokens=planner_usage.get("prompt_tokens", 0),
        planner_completion_tokens=planner_usage.get("completion_tokens", 0),
        rerank_prompt_tokens=planner_usage.get("rerank_prompt_tokens", 0),
        rerank_completion_tokens=planner_usage.get("rerank_completion_tokens", 0),
    )
    print(
        "[token_usage] Query Rewrite: "
        f"prompt={token_usage.rewrite_prompt_tokens}, "
        f"completion={token_usage.rewrite_completion_tokens}"
    )
    print(
        "[token_usage] Rerank: "
        f"prompt={token_usage.rerank_prompt_tokens}, "
        f"completion={token_usage.rerank_completion_tokens}"
    )
    print(
        "[token_usage] Query Embedding: "
        f"prompt={token_usage.embedding_prompt_tokens}, "
        f"completion={token_usage.embedding_completion_tokens}"
    )
    print(
        "[token_usage] Planner: "
        f"prompt={token_usage.planner_prompt_tokens}, "
        f"completion={token_usage.planner_completion_tokens}"
    )
    print(
        "[token_usage] Total: "
        f"prompt={token_usage.total_prompt_tokens}, "
        f"completion={token_usage.total_completion_tokens}, "
        f"all={token_usage.total_tokens}"
    )
    fallback_candidates = extract_fallback_candidates(rag_contexts)
    fallback_spot_names = fallback_candidates["spots"]
    fallback_meal_names = fallback_candidates["meals"]
    fallback_hotel_names = fallback_candidates["hotels"]
    fallback_hotel_name = fallback_hotel_names[0] if fallback_hotel_names else None

    density = day_plan_density(request.pace, special_notes=request.special_notes)
    transport_mode = local_transport_mode_label(request.local_transport)
    raw_days: list[dict[str, object]] = []
    ticket_costs: list[float] = []
    for index in range(day_count):
        day_number = index + 1
        current_date = request.start_date + timedelta(days=index)
        llm_day = None
        if llm_draft is not None:
            llm_day = next((item for item in llm_draft.days if item.day_index == day_number), None)

        spot_name = (
            llm_day.spot_name
            if llm_day is not None
            else fallback_spot_names[index] if index < len(fallback_spot_names) else None
        )
        theme = llm_day.theme if llm_day is not None else f"{request.destination} 第 {day_number} 天轻松游"
        spot_description = (
            llm_day.spot_description
            if llm_day is not None
            else "根据本地攻略检索到的景点信息安排。" if spot_name else None
        )
        meal_name = (
            llm_day.meal_name
            if llm_day is not None
            else fallback_meal_names[index] if index < len(fallback_meal_names) else None
        )
        meal_note = (
            llm_day.meal_notes
            if llm_day is not None
            else "来自本地攻略的餐饮条目。" if meal_name else None
        )
        # 仅采用模型给出的下午/晚餐，避免为补密度触发额外地图检索。
        afternoon_spot_name = (
            llm_day.afternoon_spot_name
            if llm_day is not None and density["spots"] >= 2
            else None
        )
        afternoon_spot_description = (
            llm_day.afternoon_spot_description
            if llm_day is not None and afternoon_spot_name
            else None
        )
        dinner_name = (
            llm_day.dinner_name
            if llm_day is not None and density["meals"] >= 2
            else None
        )
        dinner_notes = (
            llm_day.dinner_notes
            if llm_day is not None and dinner_name
            else None
        )
        daily_note = (
            llm_day.daily_note
            if llm_day is not None
            else "今天以轻松游览为主，建议根据体力和天气灵活调整停留时间。"
        )
        unavailable_notes: list[str] = []
        if llm_day is None and not spot_name:
            unavailable_notes.append("未从当前攻略检索到景点信息，今天未安排景点。")
        if llm_day is None and not meal_name:
            unavailable_notes.append("未从当前攻略检索到餐饮信息，今天未安排餐饮。")
        if fallback_hotel_name is None:
            unavailable_notes.append("未从当前攻略检索到住宿信息，未安排住宿。")

        ticket_cost = _estimate_ticket_cost(spot_name, spot_description) if spot_name else 0.0
        if afternoon_spot_name:
            ticket_cost = round(
                ticket_cost
                + _estimate_ticket_cost(afternoon_spot_name, afternoon_spot_description),
                2,
            )

        raw_days.append(
            {
                "day_index": day_number,
                "date": current_date,
                "theme": theme,
                "spot_name": spot_name,
                "spot_description": spot_description,
                "afternoon_spot_name": afternoon_spot_name,
                "afternoon_spot_description": afternoon_spot_description,
                "meal_name": meal_name,
                "meal_note": meal_note,
                "dinner_name": dinner_name,
                "dinner_notes": dinner_notes,
                "daily_note": daily_note,
                "unavailable_notes": unavailable_notes,
                "ticket_cost": ticket_cost,
            }
        )
        ticket_costs.append(ticket_cost)

    ticket_total = round(sum(ticket_costs), 2)
    target_total = request.budget * (
        0.78 if request.pace == "轻松" else 0.92 if request.pace == "紧凑" else 0.85
    )
    other_budget = round(request.budget * (0.05 + min(day_count, 4) * 0.01), 2)
    allocatable_budget = max(target_total - ticket_total - other_budget, request.budget * 0.45)

    hotel_level = request.hotel_level or "舒适型"
    if "豪华" in hotel_level:
        hotel_ratio = 0.62
    elif "高档" in hotel_level or "高端" in hotel_level:
        hotel_ratio = 0.56
    elif "经济" in hotel_level:
        hotel_ratio = 0.40
    else:
        hotel_ratio = 0.50

    meal_ratio = 0.28 if "美食" in request.preferences else 0.22
    transport_ratio = max(0.12, 1 - hotel_ratio - meal_ratio)
    ratio_sum = hotel_ratio + meal_ratio + transport_ratio

    hotel_total = allocatable_budget * hotel_ratio / ratio_sum
    meal_total = allocatable_budget * meal_ratio / ratio_sum
    transport_total = allocatable_budget * transport_ratio / ratio_sum

    daily_hotel_costs = _prorate_amounts(
        hotel_total,
        _build_hotel_weights(day_count, request.start_date),
    )
    daily_meal_costs = _prorate_amounts(
        meal_total,
        _build_meal_weights(day_count, request.preferences),
    )
    daily_transport_costs = _prorate_amounts(
        transport_total,
        _build_transport_weights(day_count, request.pace),
    )

    days: list[DayPlan] = []
    for index, raw_day in enumerate(raw_days):
        spot_name = raw_day["spot_name"]
        meal_name = raw_day["meal_name"]
        afternoon_spot_name = raw_day.get("afternoon_spot_name")
        dinner_name = raw_day.get("dinner_name")
        daily_notes = [
            f"当前旅行节奏：{request.pace or '适中'}",
            f"市内交通偏好：{transport_mode}",
            str(raw_day["daily_note"]),
            *[str(note) for note in raw_day["unavailable_notes"]],
        ]
        day_spots: list[SpotItem] = []
        if spot_name:
            morning_ticket = _estimate_ticket_cost(
                str(spot_name),
                str(raw_day["spot_description"]) if raw_day["spot_description"] else None,
            )
            day_spots.append(
                SpotItem(
                    name=str(spot_name),
                    start_time="10:00",
                    end_time="12:00",
                    description=str(raw_day["spot_description"]),
                    estimated_cost=morning_ticket,
                    location=request.destination,
                )
            )
        if afternoon_spot_name:
            day_spots.append(
                SpotItem(
                    name=str(afternoon_spot_name),
                    start_time="14:30",
                    end_time="17:00",
                    description=str(
                        raw_day.get("afternoon_spot_description")
                        or "下午继续探索，注意预留交通时间。"
                    ),
                    estimated_cost=_estimate_ticket_cost(
                        str(afternoon_spot_name),
                        str(raw_day.get("afternoon_spot_description") or ""),
                    ),
                    location=request.destination,
                )
            )

        day_meals: list[MealItem] = []
        lunch_cost = daily_meal_costs[index]
        dinner_cost = 0.0
        if meal_name and dinner_name:
            lunch_cost = round(daily_meal_costs[index] * 0.55, 2)
            dinner_cost = round(daily_meal_costs[index] - lunch_cost, 2)
        if meal_name:
            day_meals.append(
                MealItem(
                    name=str(meal_name),
                    meal_type="午餐",
                    estimated_cost=lunch_cost,
                    notes=str(raw_day["meal_note"]),
                )
            )
        if dinner_name:
            day_meals.append(
                MealItem(
                    name=str(dinner_name),
                    meal_type="晚餐",
                    estimated_cost=dinner_cost,
                    notes=str(raw_day.get("dinner_notes") or "晚餐建议，请按口味灵活调整。"),
                )
            )

        hotel_name = fallback_hotel_name or f"{request.destination} 出发点"
        day_plan = DayPlan(
            day_index=int(raw_day["day_index"]),
            date=raw_day["date"],
            theme=str(raw_day["theme"]),
            spots=day_spots,
            meals=day_meals,
            hotel=(
                HotelItem(
                    name=fallback_hotel_name,
                    level=hotel_level,
                    estimated_cost=daily_hotel_costs[index],
                    location=request.destination,
                )
                if fallback_hotel_name
                else None
            ),
            transport=_build_day_transport(
                mode=transport_mode,
                hotel_name=hotel_name,
                spot_names=[item.name for item in day_spots],
                daily_cost=daily_transport_costs[index],
            ),
            notes=daily_notes,
        )
        days.append(day_plan)

    preference_text = "、".join(request.preferences) if request.preferences else "常规旅行体验"
    source_notes = [
        "Itinerary is assembled by trip_service.py and can optionally use LangChain structured output.",
    ]
    source_notes.extend(rag_contexts[:2])

    tips = (
        llm_draft.tips
        if llm_draft is not None and llm_draft.tips
        else [
            f"建议根据{request.destination}当天实时天气准备雨具或薄外套。",
            "古镇、生态廊道和石板路更适合慢慢走，鞋子尽量选择舒适防滑的款式。",
        ]
    )
    if any("骑行" in context for context in rag_contexts):
        tips.append("如计划骑行，请以当地实时路况和可通行区域为准。")
    tips = _finalize_user_tips(tips, request)

    summary = (
        llm_draft.summary
        if llm_draft is not None
        else (
            f"这是一份为 {request.destination} 生成的 {day_count} 日行程，偏好重点为：{preference_text}。"
            "未检索到的信息不会以虚构地点补充。"
        )
    )

    itinerary = Itinerary(
        trip_id=f"trip_{request.destination}_{request.start_date.isoformat()}",
        destination=request.destination,
        summary=summary,
        days=days,
        estimated_budget=0.0,
        budget_breakdown=BudgetBreakdown(),
        tips=tips,
        source_notes=source_notes,
        token_usage=token_usage,
        session_id=recorder.session_id,
    )
    if recorder.should_cancel():
        raise AgentRunCancelled("用户取消了本次生成")
    recorder.emit(
        AgentEvent(
            type=AgentEventType.ENRICH_PROGRESS,
            data={"stage": "map"},
            reason="正在补充地图点位与路线信息",
        )
    )
    result = _maybe_enrich_itinerary_with_map_data(
        itinerary,
        city=request.destination,
        request_budget=request.budget,
    )
    if recorder.should_cancel():
        raise AgentRunCancelled("用户取消了本次生成")
    recorder.complete(
        trip_id=result.trip_id,
        token_usage=token_usage.model_dump(mode="json"),
    )
    return result


def _is_landscape_spot_item(spot: SpotItem) -> bool:
    # 编辑「不想看海/日出」时主要替换滨海点；市区观景点（如摩天轮）可保留
    return is_sea_view_place(spot.name)


def _clear_spot_geo(spot: SpotItem) -> None:
    spot.address = None
    spot.latitude = None
    spot.longitude = None
    spot.poi_id = None
    spot.image_url = None


def _replace_landscape_spots_on_day(
    target_day: DayPlan,
    *,
    destination: str,
    itinerary: Itinerary,
) -> bool:
    """把目标日仍含看海/日出语义的景点换成市区点，返回是否发生替换。"""
    used_names = {
        spot.name
        for day in itinerary.days
        for spot in day.spots
        if day.day_index != target_day.day_index
    }
    used_names.update(spot.name for spot in target_day.spots)

    # 优先复用其他天里非滨海点；再退到城市兜底名
    urban_pool: list[str] = []
    for day in itinerary.days:
        if day.day_index == target_day.day_index:
            continue
        for spot in day.spots:
            if not _is_landscape_spot_item(spot) and spot.name not in urban_pool:
                urban_pool.append(spot.name)
    for name in urban_fallback_spot_names(destination):
        if name not in urban_pool:
            urban_pool.append(name)

    def _next_urban(exclude: set[str]) -> str:
        for name in urban_pool:
            if name not in exclude and not is_sea_view_place(name):
                return name
        return urban_fallback_spot_names(destination)[0]

    replaced = False
    new_spots: list[SpotItem] = []
    reserved: set[str] = set()
    for index, spot in enumerate(target_day.spots):
        if not _is_landscape_spot_item(spot):
            new_spots.append(spot)
            reserved.add(spot.name)
            continue
        replacement = _next_urban(reserved | used_names)
        reserved.add(replacement)
        spot.name = replacement
        spot.description = (
            f"已按你的要求避开看海/日出，改安排市区景点「{replacement}」。"
        )
        spot.start_time = spot.start_time or ("10:00" if index == 0 else "14:30")
        spot.end_time = spot.end_time or ("12:30" if index == 0 else "17:30")
        _clear_spot_geo(spot)
        new_spots.append(spot)
        replaced = True

    if not replaced:
        return False

    target_day.spots = new_spots
    if "滨海" in (target_day.theme or "") or "看海" in (target_day.theme or ""):
        target_day.theme = f"{destination}市区漫步"
    target_day.notes.append("已按你的要求将当日看海/日出安排替换为市区景点。")
    hotel_name = target_day.hotel.name if target_day.hotel else "住处"
    target_day.transport = _build_day_transport(
        mode=(
            target_day.transport[0].mode if target_day.transport else "公共交通"
        ),
        hotel_name=hotel_name,
        spot_names=[spot.name for spot in target_day.spots],
        daily_cost=(
            target_day.transport[0].estimated_cost if target_day.transport else 0.0
        ),
    )
    return True


def edit_trip_itinerary(request: TripEditRequest) -> Itinerary:
    """优先使用 LLM 编辑单日行程，失败时回退到规则编辑。"""
    updated_itinerary = request.current_itinerary.model_copy(deep=True)

    target_day = updated_itinerary.days[0] if updated_itinerary.days else None
    if request.edit_scope and request.edit_scope.startswith("day_"):
        try:
            target_day_index = int(request.edit_scope.split("_")[1])
            matched_day = next(
                (day for day in updated_itinerary.days if day.day_index == target_day_index),
                None,
            )
            if matched_day is not None:
                target_day = matched_day
        except (IndexError, ValueError):
            pass

    llm_edit_applied = False
    edit_token_usage = {"prompt_tokens": 0, "completion_tokens": 0}
    if target_day is not None:
        wants_two_spots = requests_two_spots_per_day(request.user_instruction)
        avoid_landscape = instruction_avoids_landscape(request.user_instruction)
        allow_spot_rename = wants_two_spots or instruction_requests_spot_change(
            request.user_instruction
        )
        day_edit_draft, edit_token_usage = generate_day_edit_draft(request, target_day)
        if day_edit_draft is not None:
            target_day.theme = day_edit_draft.theme

            morning_spot = (
                target_day.spots[0]
                if target_day.spots
                else SpotItem(
                    name=day_edit_draft.spot_name,
                    start_time="10:00",
                    end_time="12:30",
                )
            )
            # 已绑定 POI 且非换点/加景指令：只改说明，避免地图脱锚
            lock_grounded_names = bool(morning_spot.poi_id) and not allow_spot_rename
            if lock_grounded_names:
                morning_spot.description = day_edit_draft.spot_description
            else:
                name_changed = (
                    morning_spot.name.strip() != day_edit_draft.spot_name.strip()
                )
                morning_spot.name = day_edit_draft.spot_name
                morning_spot.description = day_edit_draft.spot_description
                if name_changed or not morning_spot.poi_id:
                    morning_spot.address = None
                    morning_spot.latitude = None
                    morning_spot.longitude = None
                    morning_spot.poi_id = None
                    morning_spot.image_url = None
            morning_spot.start_time = morning_spot.start_time or "10:00"
            morning_spot.end_time = morning_spot.end_time or "12:30"
            morning_spot.estimated_cost = _estimate_ticket_cost(
                morning_spot.name,
                day_edit_draft.spot_description,
            )

            new_spots = [morning_spot]
            afternoon_name = str(
                getattr(day_edit_draft, "afternoon_spot_name", None) or ""
            ).strip()
            if wants_two_spots and not afternoon_name:
                afternoon_name = (
                    f"{updated_itinerary.destination}市区漫步点"
                    if avoid_landscape
                    else f"{updated_itinerary.destination}滨海或日落观景点"
                )
            # 换点指令下保留原有下午景，但允许用草稿名覆盖
            if not afternoon_name and allow_spot_rename and len(target_day.spots) > 1:
                afternoon_name = ""
            if afternoon_name:
                existing_afternoon = (
                    target_day.spots[1] if len(target_day.spots) > 1 else None
                )
                afternoon_spot = existing_afternoon or SpotItem(
                    name=afternoon_name,
                    start_time="14:30",
                    end_time="18:00",
                )
                afternoon_changed = afternoon_spot.name.strip() != afternoon_name
                afternoon_spot.name = afternoon_name
                afternoon_spot.description = (
                    getattr(day_edit_draft, "afternoon_spot_description", None)
                    or "下午至傍晚安排，注意预留交通与用餐时间。"
                )
                afternoon_spot.start_time = afternoon_spot.start_time or "14:30"
                afternoon_spot.end_time = afternoon_spot.end_time or "18:00"
                afternoon_spot.estimated_cost = _estimate_ticket_cost(
                    afternoon_spot.name,
                    afternoon_spot.description,
                )
                if afternoon_changed or existing_afternoon is None:
                    afternoon_spot.address = None
                    afternoon_spot.latitude = None
                    afternoon_spot.longitude = None
                    afternoon_spot.poi_id = None
                    afternoon_spot.image_url = None
                new_spots.append(afternoon_spot)
            elif len(target_day.spots) > 1 and not allow_spot_rename:
                new_spots.append(target_day.spots[1])
            elif len(target_day.spots) > 1 and allow_spot_rename:
                # 草稿未给下午点时保留原下午点，后续避海规则可再替换
                new_spots.append(target_day.spots[1])
            target_day.spots = new_spots

            lunch = (
                target_day.meals[0]
                if target_day.meals
                else MealItem(name=day_edit_draft.meal_name, meal_type="午餐")
            )
            if lock_grounded_names and lunch.poi_id:
                lunch.notes = day_edit_draft.meal_notes
            else:
                lunch_changed = lunch.name.strip() != day_edit_draft.meal_name.strip()
                lunch.name = day_edit_draft.meal_name
                lunch.notes = day_edit_draft.meal_notes
                if lunch_changed or not lunch.poi_id:
                    lunch.address = None
                    lunch.latitude = None
                    lunch.longitude = None
                    lunch.poi_id = None
                    lunch.image_url = None
            lunch.meal_type = lunch.meal_type or "午餐"
            new_meals = [lunch]
            dinner_name = str(
                getattr(day_edit_draft, "dinner_name", None) or ""
            ).strip()
            if dinner_name or (wants_two_spots and len(target_day.meals) > 1):
                dinner_name = dinner_name or (
                    target_day.meals[1].name if len(target_day.meals) > 1 else ""
                )
            if dinner_name:
                dinner = (
                    target_day.meals[1]
                    if len(target_day.meals) > 1
                    else MealItem(name=dinner_name, meal_type="晚餐")
                )
                dinner_changed = dinner.name.strip() != dinner_name
                dinner.name = dinner_name
                dinner.meal_type = "晚餐"
                dinner.notes = (
                    getattr(day_edit_draft, "dinner_notes", None) or dinner.notes
                )
                if dinner_changed or len(target_day.meals) < 2:
                    dinner.address = None
                    dinner.latitude = None
                    dinner.longitude = None
                    dinner.poi_id = None
                    dinner.image_url = None
                new_meals.append(dinner)
            target_day.meals = new_meals

            hotel_name = target_day.hotel.name if target_day.hotel else "住处"
            target_day.transport = _build_day_transport(
                mode=(
                    target_day.transport[0].mode
                    if target_day.transport
                    else "公共交通"
                ),
                hotel_name=hotel_name,
                spot_names=[spot.name for spot in target_day.spots],
                daily_cost=(
                    target_day.transport[0].estimated_cost
                    if target_day.transport
                    else 0.0
                ),
            )

            if target_day.notes:
                target_day.notes[-1] = day_edit_draft.daily_note
            else:
                target_day.notes.append(day_edit_draft.daily_note)
            if wants_two_spots and len(target_day.spots) >= 2:
                target_day.notes.append(
                    "已按你的要求安排上午与下午两个景点，并区分时段。"
                )

            llm_edit_applied = True
        else:
            if "轻松" in request.user_instruction:
                target_day.theme = f"{target_day.theme}（已调整为更轻松）"
                target_day.notes.append("已根据用户要求把节奏调整得更轻松。")
            if wants_two_spots and len(target_day.spots) < 2:
                target_day.notes.append(
                    "智能调整未能生成第二景点草稿，请补充更具体的下午景点名称后重试。"
                )

        if avoid_landscape:
            _replace_landscape_spots_on_day(
                target_day,
                destination=updated_itinerary.destination,
                itinerary=updated_itinerary,
            )

        if _requests_no_fixed_spot(request.user_instruction):
            removed_spot_names = {spot.name for spot in target_day.spots}
            target_day.spots = []
            target_day.transport = [
                transport
                for transport in target_day.transport
                if transport.from_place not in removed_spot_names
                and transport.to_place not in removed_spot_names
            ]
            target_day.notes.append(
                "已根据你的要求取消固定景点，保留自由活动时间。"
            )

    updated_itinerary.source_notes.append(
        f"已根据用户编辑指令更新行程：{request.user_instruction}"
    )
    updated_itinerary.tips = _clean_user_tips(
        updated_itinerary.tips,
        updated_itinerary.destination,
    )
    updated_itinerary.tips.append("已根据你的修改要求更新目标日期，出发前建议再确认当天交通、天气和景点开放情况。")

    updated_itinerary.token_usage = TokenUsage(
        rewrite_prompt_tokens=0,
        rewrite_completion_tokens=0,
        planner_prompt_tokens=edit_token_usage.get("prompt_tokens", 0),
        planner_completion_tokens=edit_token_usage.get("completion_tokens", 0),
    )

    reference_budget = (
        updated_itinerary.estimated_budget
        or updated_itinerary.budget_breakdown.total
        or None
    )
    return _maybe_enrich_itinerary_with_map_data(
        updated_itinerary,
        city=updated_itinerary.destination,
        request_budget=reference_budget,
    )
