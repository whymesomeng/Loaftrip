"""旅行意图解析：供 RAG rewrite、动态 POI 扩召回、网页搜索、匹配断言共用。

说明：意图匹配能显著提高「复杂需求」命中率，并给出可测断言；
仍不能 100% SLA 保证（受地图候选覆盖与模型选点影响）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


def _append_unique(parts: list[str], value: str) -> None:
    normalized = value.strip()
    if normalized and normalized not in parts:
        parts.append(normalized)


# 意图表：触发 → RAG 补充词 / 地图扩搜词 / 搜索加权 / 行程匹配词
INTENT_PROFILES: list[dict[str, Any]] = [
    {
        "id": "food",
        "triggers": [
            "美食",
            "小吃",
            "火锅",
            "餐饮",
            "预算",
            "海鲜",
            "夜市",
            "吃货",
            "特色菜",
            "米其林",
            "餐厅",
        ],
        "rag_boost": ["餐饮", "人均", "特色"],
        "web_boost": ["美食", "特色小吃", "必吃"],
        "map_keywords": {
            "meal": ["美食", "小吃", "特色餐厅", "火锅", "夜市"],
            "spot": ["美食街"],
            "hotel": [],
        },
        "match_any": ["美食", "小吃", "火锅", "海鲜", "餐厅", "餐饮", "夜市", "必吃"],
    },
    {
        "id": "sightseeing",
        "triggers": [
            "日落",
            "日出",
            "拍照",
            "摄影",
            "出片",
            "自然",
            "海景",
            "海滩",
            "骑行",
            "风景",
            "度假",
            "放松",
            "公园",
            "看海",
        ],
        # RAG 侧重玩法/景点，避免 rewrite 把「酒店档」语义抬太高抢 Top1
        "rag_boost": ["景点", "打卡", "行程"],
        "web_boost": ["景点", "打卡", "风景", "日落", "日出", "海滩", "看海"],
        "map_keywords": {
            "spot": [
                "景点",
                "公园",
                "海景",
                "海滩",
                "日出",
                "日落",
                "滨海",
                "码头",
                "风景名胜",
                "步道",
            ],
            "meal": ["特色菜", "老字号", "当地美食"],
            "hotel": ["度假酒店", "海景酒店", "滨海酒店"],
        },
        "match_any": [
            "景点",
            "公园",
            "海",
            "日落",
            "日出",
            "拍照",
            "风景",
            "沙滩",
            "海滩",
            "骑行",
            "看海",
        ],
    },
    {
        "id": "family",
        "triggers": ["亲子", "带娃", "带孩子", "儿童", "研学", "家庭游", "家人"],
        "rag_boost": ["亲子", "景点"],
        "web_boost": ["亲子", "家庭游", "适合带孩子"],
        "map_keywords": {
            "spot": ["亲子", "动物园", "游乐园", "博物馆", "科技馆"],
            "meal": ["亲子餐厅"],
            "hotel": ["亲子酒店"],
        },
        "match_any": ["亲子", "儿童", "家庭", "动物园", "游乐园", "博物馆", "孩子"],
    },
    {
        "id": "culture",
        "triggers": [
            "文化",
            "历史",
            "古迹",
            "建筑",
            "遗址",
            "人文",
            "古镇",
            "博物馆",
            "寺庙",
        ],
        "rag_boost": ["景点", "文化"],
        "web_boost": ["人文", "历史", "古迹", "博物馆"],
        "map_keywords": {
            "spot": ["博物馆", "古迹", "寺庙", "古镇", "文化馆", "故居"],
            "meal": [],
            "hotel": [],
        },
        "match_any": [
            "文化",
            "历史",
            "古迹",
            "博物馆",
            "寺庙",
            "古镇",
            "遗址",
            "建筑",
            "人文",
        ],
    },
    {
        "id": "itinerary",
        "triggers": ["行程", "安排", "几天", "路线"],
        "rag_boost": ["行程", "景点"],
        "web_boost": ["旅游攻略", "行程"],
        "map_keywords": {
            "spot": ["景点"],
            "meal": ["美食"],
            "hotel": ["酒店"],
        },
        "match_any": ["行程", "景点", "安排"],
    },
]


@dataclass(frozen=True)
class TravelIntentResolution:
    """一次用户请求解析出的意图结果。"""

    intent_ids: tuple[str, ...]
    rag_boost: tuple[str, ...] = ()
    web_boost: tuple[str, ...] = ()
    map_keywords: dict[str, tuple[str, ...]] = field(default_factory=dict)
    match_any: tuple[str, ...] = ()
    primary_id: str = "itinerary"

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_ids": list(self.intent_ids),
            "primary_id": self.primary_id,
            "rag_boost": list(self.rag_boost),
            "web_boost": list(self.web_boost),
            "map_keywords": {k: list(v) for k, v in self.map_keywords.items()},
            "match_any": list(self.match_any),
        }


def intent_blob(
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
    dietary_preferences: list[str] | None = None,
) -> str:
    parts: list[str] = []
    if preferences:
        parts.extend(preferences)
    if dietary_preferences:
        parts.extend(dietary_preferences)
    if pace:
        parts.append(pace)
    if special_notes:
        parts.append(special_notes)
    return " ".join(parts)


def detect_intent_ids(blob: str, *, max_intents: int = 2) -> list[str]:
    """按触发词命中强度排序意图，默认主意图 + 次意图。

    不用表顺序当主意图：否则「自然风景+拍照+美食」会被排在前面的 food 抢走 primary，
    导致 rag_boost 塞满「餐饮/人均」而景点语义被截断。
    """
    scored: list[tuple[int, int, str]] = []
    for index, profile in enumerate(INTENT_PROFILES):
        intent_id = str(profile["id"])
        triggers = [str(item) for item in list(profile.get("triggers") or []) if item]
        if not triggers:
            continue
        hit_count = sum(1 for trigger in triggers if trigger in blob)
        if hit_count <= 0:
            continue
        # 命中多者优先；并列时保留表顺序作为稳定 tie-break
        scored.append((hit_count, -index, intent_id))

    scored.sort(reverse=True)
    matched = [intent_id for _, _, intent_id in scored[:max_intents]]
    if not matched:
        matched.append("itinerary")
    return matched


def _profile_by_id(intent_id: str) -> dict[str, Any] | None:
    for profile in INTENT_PROFILES:
        if profile["id"] == intent_id:
            return profile
    return None


def resolve_travel_intent(
    *,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
    dietary_preferences: list[str] | None = None,
) -> TravelIntentResolution:
    """统一解析用户旅行意图，供各链路复用。"""
    blob = intent_blob(
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
        dietary_preferences=dietary_preferences,
    )
    intent_ids = detect_intent_ids(blob)
    rag_boost: list[str] = []
    web_boost: list[str] = []
    match_any: list[str] = []
    map_keywords: dict[str, list[str]] = {"spot": [], "meal": [], "hotel": []}

    # 主意图先填满 boost，再轮到次意图，避免次意图词占满 3 个名额
    for intent_id in intent_ids:
        profile = _profile_by_id(intent_id)
        if not profile:
            continue
        for term in list(profile.get("rag_boost") or []):
            _append_unique(rag_boost, term)
        for term in list(profile.get("web_boost") or []):
            _append_unique(web_boost, term)
        for term in list(profile.get("match_any") or []):
            _append_unique(match_any, term)
        raw_map = profile.get("map_keywords") or {}
        if isinstance(raw_map, dict):
            for category in ("spot", "meal", "hotel"):
                for term in list(raw_map.get(category) or []):
                    _append_unique(map_keywords[category], term)

    # 备注里的具体词也并入地图扩搜（如「火锅」「日落」）
    for category, terms in list(map_keywords.items()):
        for term in list(terms):
            if term and term in blob:
                _append_unique(map_keywords[category], term)

    primary_id = intent_ids[0]
    primary_boost = list((_profile_by_id(primary_id) or {}).get("rag_boost") or [])
    ordered_boost: list[str] = []
    for term in primary_boost:
        _append_unique(ordered_boost, term)
    for term in rag_boost:
        _append_unique(ordered_boost, term)

    return TravelIntentResolution(
        intent_ids=tuple(intent_ids),
        rag_boost=tuple(ordered_boost[:3]),
        web_boost=tuple(web_boost[:4]),
        map_keywords={key: tuple(values[:5]) for key, values in map_keywords.items()},
        match_any=tuple(match_any[:12]),
        primary_id=primary_id,
    )


def score_text_against_intent(text: str, resolution: TravelIntentResolution) -> dict[str, Any]:
    """对文本做意图软匹配打分，返回可序列化明细。"""
    blob = text or ""
    hits = [term for term in resolution.match_any if term in blob]
    primary_profile = _profile_by_id(resolution.primary_id) or {}
    primary_terms = list(primary_profile.get("match_any") or resolution.match_any)
    primary_hits = [term for term in primary_terms if term in blob]
    # 主意图至少命中 1 个匹配词视为通过；无匹配词表时默认通过
    required = primary_terms[:6] if primary_terms else []
    ok = (not required) or bool(primary_hits)
    coverage = (len(primary_hits) / len(required)) if required else 1.0
    return {
        "ok": ok,
        "primary_id": resolution.primary_id,
        "intent_ids": list(resolution.intent_ids),
        "primary_hits": primary_hits,
        "all_hits": hits,
        "required_sample": required,
        "coverage": round(coverage, 3),
        "detail": (
            f"primary={resolution.primary_id}; hits={primary_hits}; "
            f"coverage={coverage:.2f}"
        ),
    }


def score_candidates_against_intent(
    candidates: list[Any],
    resolution: TravelIntentResolution,
    *,
    name_attr: str = "name",
    type_attr: str = "type_name",
) -> list[tuple[int, Any]]:
    """按意图匹配词给候选打分，分高者应排在前面给模型看。"""
    terms = list(resolution.match_any)
    scored: list[tuple[int, Any]] = []
    for index, item in enumerate(candidates):
        name = str(getattr(item, name_attr, "") or "")
        type_name = str(getattr(item, type_attr, "") or "")
        blob = f"{name} {type_name}"
        score = sum(3 for term in terms if term and term in blob)
        scored.append((score, -index, item))
    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    return [(score, item) for score, _, item in scored]
