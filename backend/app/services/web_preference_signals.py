"""网页搜索 → 结构化证据 → 选点打分。

原则：高德 POI 提供「有哪些真实地点」；网页搜索补充 POI 没有的软属性
（是否网红、是否本地人推荐、是否适合看海/亲子等）。证据要落到候选标签上
参与排序/过滤，而不是只把原文塞进 LLM prompt。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from app.services.place_candidate_service import (
    CityCandidatePool,
    PlaceCandidate,
    PlaceCandidateCategory,
    extract_place_names_from_text,
)


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EvidenceTheme:
    """一类需要网页补充的偏好主题。"""

    theme_id: str
    label: str
    # prefer: 命中线索的地点加分；avoid: 命中线索的地点减分
    polarity: str
    weight: float
    query_templates: tuple[str, ...]
    cues: tuple[str, ...]
    categories: tuple[str, ...] = ("spot", "meal", "hotel")
    # 是否启用：由备注/约束决定
    activate: Callable[[Any, str], bool] = field(
        default=lambda _constraints, _notes: False
    )


def _notes_has_any(notes: str, tokens: Iterable[str]) -> bool:
    return any(token in notes for token in tokens)


def _activate_avoid_viral(constraints: Any, notes: str) -> bool:
    return bool(getattr(constraints, "avoid_viral", False)) or _notes_has_any(
        notes, ("网红", "避雷", "少打卡", "不要网红")
    )


def _activate_local_food(constraints: Any, notes: str) -> bool:
    return bool(getattr(constraints, "local_food", False)) or _notes_has_any(
        notes, ("特色菜", "当地菜", "本地美食", "老字号", "地道")
    )


def _activate_landscape(constraints: Any, notes: str) -> bool:
    return bool(getattr(constraints, "landscape_requested", False)) or _notes_has_any(
        notes, ("看海", "日出", "海边", "海滩", "海景")
    )


def _activate_family(constraints: Any, notes: str) -> bool:
    return _notes_has_any(notes, ("亲子", "带娃", "带孩子", "儿童", "家庭"))


def _activate_quiet(constraints: Any, notes: str) -> bool:
    return _notes_has_any(notes, ("安静", "人少", "清静", "小众", "避开人群"))


EVIDENCE_THEMES: tuple[EvidenceTheme, ...] = (
    EvidenceTheme(
        theme_id="avoid_viral",
        label="避网红",
        polarity="avoid",
        weight=8.0,
        query_templates=(
            "{city} 网红景点 打卡地 排队 爆款",
            "{city} 网红餐厅 必吃 打卡店",
            "{city} 小众景点 本地人推荐 非网红 避雷",
        ),
        cues=(
            "网红",
            "打卡",
            "出片",
            "必去",
            "排队",
            "爆款",
            "种草",
            "探店",
            "热门榜",
            "小红书",
        ),
        categories=("spot", "meal"),
        activate=_activate_avoid_viral,
    ),
    EvidenceTheme(
        theme_id="local_food",
        label="本地特色餐饮",
        polarity="prefer",
        weight=5.0,
        query_templates=(
            "{city} 本地特色菜 老字号 地道美食 推荐",
            "{city} 本地人爱吃 非网红 餐厅",
        ),
        cues=("本地人", "老字号", "地道", "特色菜", "本帮", "家常", "非网红"),
        categories=("meal",),
        activate=_activate_local_food,
    ),
    EvidenceTheme(
        theme_id="landscape",
        label="看海/日出观景",
        polarity="prefer",
        weight=6.0,
        query_templates=(
            "{city} 看海 海滩 日出 观景点 推荐",
            "{city} 滨海 适合看日出 海岸",
        ),
        cues=("看海", "海滩", "沙滩", "日出", "滨海", "海岸", "海景", "观日出"),
        categories=("spot",),
        activate=_activate_landscape,
    ),
    EvidenceTheme(
        theme_id="family",
        label="亲子友好",
        polarity="prefer",
        weight=4.0,
        query_templates=(
            "{city} 亲子 带孩子 适合儿童 景点",
            "{city} 亲子餐厅 家庭友好",
        ),
        cues=("亲子", "带孩子", "儿童", "家庭", "适合小朋友", "遛娃"),
        categories=("spot", "meal"),
        activate=_activate_family,
    ),
    EvidenceTheme(
        theme_id="quiet",
        label="人少清静",
        polarity="prefer",
        weight=4.0,
        query_templates=(
            "{city} 小众 人少 清静 景点 本地人",
            "{city} 避开人群 安静 好去处",
        ),
        cues=("小众", "人少", "清静", "安静", "避开人群", "本地人"),
        categories=("spot", "meal"),
        activate=_activate_quiet,
    ),
)


def _compact(name: str) -> str:
    return re.sub(r"\s+", "", name or "")


def active_evidence_themes(
    *,
    constraints: Any,
    special_notes: str | None,
    preferences: list[str] | None = None,
) -> list[EvidenceTheme]:
    notes = f"{special_notes or ''} {' '.join(preferences or [])}"
    return [
        theme
        for theme in EVIDENCE_THEMES
        if theme.activate(constraints, notes)
    ]


def cue_match_score(text: str, cues: tuple[str, ...]) -> float:
    blob = text or ""
    if not blob.strip() or not cues:
        return 0.0
    lowered = blob.lower()
    hits = sum(1 for cue in cues if cue.lower() in lowered)
    return min(1.0, hits / max(2.0, min(3.0, len(cues) / 3)))


def build_evidence_queries(
    destination: str,
    themes: list[EvidenceTheme],
) -> list[tuple[str, str]]:
    """返回 (theme_id, query) 列表。"""
    city = (destination or "").strip()
    if not city or not themes:
        return []
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for theme in themes:
        for template in theme.query_templates:
            query = template.format(city=city)
            if query in seen:
                continue
            seen.add(query)
            pairs.append((theme.theme_id, query))
    return pairs


def _extract_preference_place_names(blob: str) -> list[str]:
    names = extract_place_names_from_text(blob, limit=12)
    patterns = (
        r"([\u4e00-\u9fff]{2,12})(?:成为|变身|是)?(?:的)?(?:网红|打卡|爆款|推荐|适合)",
        r"(?:网红|打卡|推荐|必去|适合)(?:景点|餐厅|店|地|点|打卡)?[：:\s]*([\u4e00-\u9fff]{2,12})",
        r"(?:本地人|小众|地道|亲子).{0,8}(?:推荐|爱去|常去|友好)?[的：:\s]*([\u4e00-\u9fff]{2,12})",
        r"([\u4e00-\u9fff]{2,12})(?:老字号|小众景点|本地小吃|海滩|沙滩)",
    )
    skip_exact = {
        "网红",
        "打卡",
        "推荐",
        "攻略",
        "旅游",
        "必去",
        "榜单",
        "天津",
        "北京",
        "上海",
        "景点",
        "餐厅",
        "本地人",
        "小吃",
        "美食",
        "亲子",
    }
    for pattern in patterns:
        for match in re.finditer(pattern, blob):
            raw = (match.group(1) or "").strip()
            for suffix in ("老字号", "小吃", "美食", "餐厅", "景点", "打卡点"):
                if raw.endswith(suffix) and len(raw) > len(suffix) + 1:
                    raw = raw[: -len(suffix)]
            if len(raw) < 2 or raw in skip_exact:
                continue
            if any(
                noise in raw
                for noise in ("成为", "攻略", "周末", "排队", "出片", "推荐", "爱去")
            ):
                continue
            if raw not in names:
                names.append(raw)
    return names


def _merge_theme_signal(
    store: dict[str, dict[str, Any]],
    key: str,
    *,
    theme_id: str,
    score: float,
    evidence: str,
) -> None:
    if not key or score <= 0:
        return
    current = store.get(key) or {"themes": {}, "evidence": []}
    themes = dict(current.get("themes") or {})
    themes[theme_id] = max(float(themes.get(theme_id) or 0.0), score)
    # 兼容旧字段，便于渐进迁移
    if theme_id == "avoid_viral":
        current["viral"] = themes[theme_id]
    if theme_id in {"local_food", "quiet"}:
        current["local"] = max(float(current.get("local") or 0.0), themes[theme_id])
    current["themes"] = themes
    evidence_list = list(current.get("evidence") or [])
    if evidence and evidence not in evidence_list and len(evidence_list) < 4:
        evidence_list.append(evidence[:120])
    current["evidence"] = evidence_list
    store[key] = current


def collect_web_theme_signals(
    *,
    search_results_by_theme: dict[str, list[dict[str, str]]],
    themes: list[EvidenceTheme],
) -> dict[str, dict[str, Any]]:
    """按主题汇总：压缩地名 → {themes: {theme_id: score}, evidence: [...]}。"""
    theme_map = {theme.theme_id: theme for theme in themes}
    signals: dict[str, dict[str, Any]] = {}
    for theme_id, results in search_results_by_theme.items():
        theme = theme_map.get(theme_id)
        if theme is None:
            continue
        for item in results:
            title = str(item.get("title") or "")
            snippet = str(item.get("snippet") or "")
            blob = f"{title}\n{snippet}"
            score = cue_match_score(blob, theme.cues)
            if score <= 0:
                continue
            for name in _extract_preference_place_names(blob):
                _merge_theme_signal(
                    signals,
                    _compact(name),
                    theme_id=theme_id,
                    score=score,
                    evidence=title or snippet,
                )
    return signals


def match_candidate_web_signal(
    candidate: PlaceCandidate,
    signals: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    if not signals:
        return None
    name_key = _compact(candidate.name)
    if name_key in signals:
        return signals[name_key]
    best: dict[str, Any] | None = None
    best_len = 0
    for key, payload in signals.items():
        if len(key) < 2:
            continue
        if key in name_key or name_key in key:
            if len(key) > best_len:
                best = payload
                best_len = len(key)
    return best


def lookup_web_theme_scores(
    *,
    name: str,
    poi_id: str | None = None,
    web_signals: dict[str, dict[str, Any]] | None = None,
) -> dict[str, float]:
    if not web_signals:
        return {}
    payload: dict[str, Any] | None = None
    if poi_id and poi_id in web_signals:
        payload = web_signals[poi_id]
    elif _compact(name) in web_signals:
        payload = web_signals[_compact(name)]
    else:
        payload = match_candidate_web_signal(
            PlaceCandidate(
                poi_id=poi_id or _compact(name),
                name=name,
                category=PlaceCandidateCategory.SPOT,
                address=None,
                city=None,
                district=None,
                type_name=None,
                latitude=0.0,
                longitude=0.0,
                image_url=None,
            ),
            web_signals,
        )
    if not payload:
        return {}
    themes = payload.get("themes") or {}
    scores = {str(key): float(value or 0.0) for key, value in themes.items()}
    # 兼容旧 viral/local 字段
    if "avoid_viral" not in scores and payload.get("viral"):
        scores["avoid_viral"] = float(payload.get("viral") or 0.0)
    if "local_food" not in scores and payload.get("local"):
        scores["local_food"] = float(payload.get("local") or 0.0)
    return scores


def lookup_web_scores(
    *,
    name: str,
    poi_id: str | None = None,
    web_signals: dict[str, dict[str, Any]] | None = None,
) -> tuple[float, float]:
    """兼容旧接口：返回 (viral, local)。"""
    themes = lookup_web_theme_scores(
        name=name, poi_id=poi_id, web_signals=web_signals
    )
    return (
        float(themes.get("avoid_viral") or 0.0),
        float(
            max(
                themes.get("local_food") or 0.0,
                themes.get("quiet") or 0.0,
            )
        ),
    )


def score_with_web_themes(
    *,
    category: str,
    active_themes: list[EvidenceTheme],
    theme_scores: dict[str, float],
) -> float:
    """把主题证据换成可加到 place_preference_score 的增量分。"""
    if not active_themes or not theme_scores:
        return 0.0
    delta = 0.0
    for theme in active_themes:
        if category not in theme.categories:
            continue
        strength = min(1.0, float(theme_scores.get(theme.theme_id) or 0.0))
        if strength <= 0:
            continue
        if theme.polarity == "avoid":
            delta -= theme.weight * strength
        else:
            delta += theme.weight * strength
    return delta


def enrich_pool_with_web_preference_signals(
    pool: CityCandidatePool,
    *,
    destination: str,
    special_notes: str | None,
    preferences: list[str] | None = None,
    max_results_per_query: int = 6,
) -> int:
    """
    按用户约束激活证据主题 → 联网检索 → 地名打标 → 写入 pool.web_signals。
    返回信号 key 数量。
    """
    from app.agents.tools.web_search_tool import search_web
    from app.services.trip_preference import resolve_preference_constraints

    constraints = resolve_preference_constraints(special_notes, day_count=3)
    themes = active_evidence_themes(
        constraints=constraints,
        special_notes=special_notes,
        preferences=preferences,
    )
    if not themes:
        return 0

    query_pairs = build_evidence_queries(destination or pool.city, themes)
    if not query_pairs:
        return 0

    results_by_theme: dict[str, list[dict[str, str]]] = {theme.theme_id: [] for theme in themes}
    seen_urls: set[str] = set()
    for theme_id, query in query_pairs:
        try:
            results = search_web(query=query, max_results=max_results_per_query)
        except Exception as exc:  # noqa: BLE001
            logger.warning("evidence web search failed: query=%s error=%s", query, exc)
            continue
        bucket = results_by_theme.setdefault(theme_id, [])
        for item in results:
            url = str(item.get("url") or "")
            if url and url in seen_urls:
                continue
            if url:
                seen_urls.add(url)
            bucket.append(item)

    name_signals = collect_web_theme_signals(
        search_results_by_theme=results_by_theme,
        themes=themes,
    )
    if not name_signals:
        print(
            f"[web_evidence] no place signals city={pool.city} "
            f"themes={[theme.theme_id for theme in themes]} "
            f"queries={len(query_pairs)}"
        )
        return 0

    attached = 0
    for category in PlaceCandidateCategory:
        for candidate in pool.candidates_for(category):
            matched = match_candidate_web_signal(candidate, name_signals)
            if matched is None:
                continue
            pool.web_signals[candidate.poi_id] = matched
            pool.web_signals[_compact(candidate.name)] = matched
            attached += 1

    for key, payload in name_signals.items():
        pool.web_signals.setdefault(key, payload)

    # 记录本次激活主题，装配打分时可直接使用
    pool.web_signals["__active_themes__"] = {
        "themes": {theme.theme_id: 1.0 for theme in themes},
        "evidence": [theme.label for theme in themes],
    }

    print(
        f"[web_evidence] city={pool.city} "
        f"themes={[theme.theme_id for theme in themes]} "
        f"queries={len(query_pairs)} keys={len(pool.web_signals)} "
        f"attached_pois={attached}"
    )
    return len(pool.web_signals)


# --- 兼容旧测试/调用名 ---

def snippet_preference_scores(text: str) -> tuple[float, float]:
    viral = cue_match_score(text, EVIDENCE_THEMES[0].cues)
    local = cue_match_score(text, EVIDENCE_THEMES[1].cues)
    return viral, local


def build_preference_web_queries(
    destination: str,
    *,
    avoid_viral: bool,
    local_food: bool,
) -> list[str]:
    themes: list[EvidenceTheme] = []
    if avoid_viral:
        themes.append(EVIDENCE_THEMES[0])
    if local_food:
        themes.append(EVIDENCE_THEMES[1])
    return [query for _theme_id, query in build_evidence_queries(destination, themes)]


def collect_web_preference_signals(
    *,
    destination: str,
    search_results: list[dict[str, str]],
) -> dict[str, dict[str, Any]]:
    """旧接口：把混合结果同时按避网红+本地线索打标。"""
    _ = destination
    return collect_web_theme_signals(
        search_results_by_theme={
            "avoid_viral": search_results,
            "local_food": search_results,
        },
        themes=[EVIDENCE_THEMES[0], EVIDENCE_THEMES[1]],
    )
