"""为动态城市规划采集并校验景点、餐饮和住宿 POI 候选。"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Mapping

import httpx

from app.services.city_registry_service import normalize_city_name
from app.services.map_service import AmapServiceError, search_places


logger = logging.getLogger(__name__)


class CandidateCollectionUnavailableError(RuntimeError):
    """地图服务不可用，无法完成动态候选采集。"""

    def __init__(
        self,
        message: str,
        reason: str | None = None,
        category: str | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.category = category


class PlaceCandidateCategory(StrEnum):
    """动态规划当前支持的候选类别。"""

    SPOT = "spot"
    MEAL = "meal"
    HOTEL = "hotel"


@dataclass(frozen=True)
class PlaceCandidate:
    """可进入动态 Planner 候选池的地图实体。"""

    poi_id: str
    name: str
    category: PlaceCandidateCategory
    address: str | None
    city: str | None
    district: str | None
    type_name: str | None
    latitude: float
    longitude: float
    image_url: str | None
    source_type: str = "amap_poi"


@dataclass
class CityCandidatePool:
    """指定城市的三类候选以及覆盖校验结果。"""

    city: str
    adcode: str | None
    administrative_level: str | None = None
    candidates: dict[PlaceCandidateCategory, list[PlaceCandidate]] = field(
        default_factory=dict
    )
    minimum_counts: dict[PlaceCandidateCategory, int] = field(default_factory=dict)
    intent_ids: list[str] = field(default_factory=list)
    intent_primary: str | None = None
    # 网页偏好信号：key 为 poi_id 或压缩地名 → {viral, local, evidence}
    web_signals: dict[str, dict[str, object]] = field(default_factory=dict)

    def candidates_for(
        self,
        category: PlaceCandidateCategory,
    ) -> list[PlaceCandidate]:
        return self.candidates.get(category, [])

    def add_candidate(self, candidate: PlaceCandidate) -> bool:
        """把网页搜索落地后的真实 POI 动态加入候选池；已存在则返回 False。"""
        bucket = self.candidates.setdefault(candidate.category, [])
        if any(item.poi_id == candidate.poi_id for item in bucket):
            return False
        bucket.append(candidate)
        return True

    def has_poi(self, poi_id: str, category: PlaceCandidateCategory | None = None) -> bool:
        categories = (
            [category]
            if category is not None
            else list(PlaceCandidateCategory)
        )
        return any(
            any(item.poi_id == poi_id for item in self.candidates_for(cat))
            for cat in categories
        )

    @property
    def shortages(self) -> dict[PlaceCandidateCategory, int]:
        return {
            category: minimum - len(self.candidates_for(category))
            for category, minimum in self.minimum_counts.items()
            if len(self.candidates_for(category)) < minimum
        }

    @property
    def meets_minimum(self) -> bool:
        return not self.shortages


DEFAULT_MINIMUM_COUNTS: dict[PlaceCandidateCategory, int] = {
    PlaceCandidateCategory.SPOT: 8,
    PlaceCandidateCategory.MEAL: 12,
    PlaceCandidateCategory.HOTEL: 8,
}

_CATEGORY_SEARCHES: dict[PlaceCandidateCategory, tuple[str, str]] = {
    PlaceCandidateCategory.SPOT: ("景点", "风景名胜"),
    PlaceCandidateCategory.MEAL: ("美食", "餐饮服务"),
    PlaceCandidateCategory.HOTEL: ("酒店", "住宿服务"),
}

_CATEGORY_LABELS: dict[PlaceCandidateCategory, str] = {
    PlaceCandidateCategory.SPOT: "景点",
    PlaceCandidateCategory.MEAL: "餐饮",
    PlaceCandidateCategory.HOTEL: "住宿",
}

_CATEGORY_TYPE_HINTS: dict[PlaceCandidateCategory, str] = {
    PlaceCandidateCategory.SPOT: "风景名胜",
    PlaceCandidateCategory.MEAL: "餐饮服务",
    PlaceCandidateCategory.HOTEL: "住宿服务",
}

# resolve 时拒绝明显跑偏的主类型（高德 type 常带多段，取首段判断）。
_SPOT_TYPE_REJECT_TOKENS = (
    "商务住宅",
    "住宅区",
    "住宅小区",
    "楼宇",
    "公司企业",
    "产业园区",
    "道路名",
    "门牌信息",
    "临街院门",
    "公交车站相关",
    "停车场",
)
_SPOT_TYPE_PREFER_TOKENS = (
    "风景名胜",
    "科教文化服务",
    "博物馆",
    "展览馆",
    "纪念馆",
    "公园广场",
    "公园",
    "旅游景点",
    "观光车",
    "教堂",
    "寺庙道观",
)
_MEAL_TYPE_REJECT_TOKENS = (
    "商务住宅",
    "住宅区",
    "住宿服务",
    "公司企业",
    "停车场",
)
_MEAL_TYPE_PREFER_TOKENS = (
    "餐饮服务",
    "中餐厅",
    "外国餐厅",
    "快餐厅",
    "小吃快餐",
    "咖啡厅",
    "茶艺馆",
    "冷饮店",
    "糕饼店",
    "甜品店",
    "特色商业街",
)
_HOTEL_TYPE_REJECT_TOKENS = (
    "商务住宅",
    "住宅区",
    "餐饮服务",
    "公司企业",
    "停车场",
)
_HOTEL_TYPE_PREFER_TOKENS = (
    "住宿服务",
    "宾馆酒店",
    "旅馆招待所",
    "酒店",
)

_NAME_NOISE_TOKENS = (
    "民俗风貌区",
    "观景平台",
    "风景区",
    "旅游区",
    "景区",
    "步行街",
    "中国",
)

_DISTANCE_CONSTRAINT_RE = re.compile(
    r"(?:间隔|距离|相距|半径|范围内?|不超过|不大于|限制(?:为|在)?)"
    r"[^\d]{0,12}(\d+(?:\.\d+)?)\s*(?:公里|千米|km)\b"
    r"|(\d+(?:\.\d+)?)\s*(?:公里|千米|km)\s*(?:以内|之内|内|以下|以下内)?"
    r"|[≤<=]\s*(\d+(?:\.\d+)?)\s*(?:公里|千米|km)\b",
    re.IGNORECASE,
)


_EXTRA_SPOT_KEYWORDS = (
    "公园",
    "博物馆",
    "广场",
    "步行街",
    "古镇",
    "景区",
    "动物园",
    "植物园",
)

_PLACE_SUFFIXES = (
    "步行街",
    "植物园",
    "动物园",
    "博物馆",
    "美术馆",
    "纪念馆",
    "风景区",
    "古镇",
    "古城",
    "广场",
    "公园",
    "景区",
    "故居",
    "湿地",
    "海滩",
    "海湾",
    "岛屿",
)


def extract_place_names_from_text(text: str, *, limit: int = 20) -> list[str]:
    """从网页标题/摘要中粗提取可能的景点名，供 resolve 落地。"""
    if not text or not text.strip():
        return []
    names: list[str] = []
    seen: set[str] = set()
    for suffix in _PLACE_SUFFIXES:
        start = 0
        while True:
            idx = text.find(suffix, start)
            if idx < 0:
                break
            prefix = text[max(0, idx - 8) : idx]
            head_match = re.search(r"[\u4e00-\u9fff]+$", prefix)
            if not head_match:
                start = idx + len(suffix)
                continue
            cjk = head_match.group(0)
            max_head = 2 if suffix in {
                "公园",
                "广场",
                "景区",
                "古镇",
                "古城",
                "博物馆",
                "美术馆",
                "纪念馆",
            } else 3
            head = cjk[-max_head:] if len(cjk) >= 2 else cjk
            name = f"{head}{suffix}"
            start = idx + len(suffix)
            if len(name) < 3 or name in seen:
                continue
            if name in {"公园", "景区", "博物馆", "广场", "古镇", "古城"}:
                continue
            seen.add(name)
            names.append(name)
            if len(names) >= limit:
                return names
    return names


def recover_spots_for_distance_constraint(
    pool: CityCandidatePool,
    *,
    day_count: int,
    max_distance_km: float,
    destination: str,
    preferences: list[str] | None = None,
    special_notes: str | None = None,
) -> list[PlaceCandidate] | None:
    """
    当种子候选无法满足景点间距硬约束时：
    1) 高德关键词扩景点
    2) 网页搜索抽取地名并 resolve 进候选池
    3) 再贪心挑选满足间距的景点簇

    仍失败则返回 None（调用方不得违约束硬凑种子池）。
    """
    from app.agents.tools.web_search_tool import build_web_search_query, search_web

    expand_spot_candidates_via_amap(pool)
    clustered = select_spots_within_distance(
        pool.candidates_for(PlaceCandidateCategory.SPOT),
        day_count,
        max_distance_km,
    )
    if clustered is not None:
        return clustered

    queries = [
        build_web_search_query(
            destination=destination,
            preferences=preferences,
            special_notes=special_notes,
        ),
        f"{destination} 同区域景点推荐 一日游 步行可达",
        f"{destination} 景点 间距{max_distance_km:g}公里内 联游",
    ]
    if preferences:
        queries.append(f"{destination} {' '.join(preferences[:2])} 周边景点")

    resolved = 0
    for query in queries:
        results = search_web(query=query, max_results=8)
        blob = "\n".join(
            f"{item.get('title', '')}\n{item.get('snippet', '')}" for item in results
        )
        for place_name in extract_place_names_from_text(blob, limit=15):
            candidate = resolve_place_into_pool(
                pool=pool,
                place_name=place_name,
                category=PlaceCandidateCategory.SPOT,
            )
            if candidate is not None:
                resolved += 1

        clustered = select_spots_within_distance(
            pool.candidates_for(PlaceCandidateCategory.SPOT),
            day_count,
            max_distance_km,
        )
        if clustered is not None:
            logger.info(
                "distance recovery succeeded: city=%s resolved=%s query=%s",
                pool.city,
                resolved,
                query,
            )
            return clustered

    logger.warning(
        "distance recovery failed: city=%s day_count=%s limit_km=%s resolved=%s",
        pool.city,
        day_count,
        max_distance_km,
        resolved,
    )
    return None


def haversine_km(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
) -> float:
    """球面距离（公里）。"""
    radius_km = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * radius_km * math.asin(math.sqrt(a))


def extract_max_spot_distance_km(special_notes: str | None) -> float | None:
    """从用户备注解析景点间距上限，如「两个景点间隔限制为20公里之内」。"""
    if not special_notes or not special_notes.strip():
        return None
    match = _DISTANCE_CONSTRAINT_RE.search(special_notes)
    if not match:
        return None
    raw = match.group(1) or match.group(2) or match.group(3)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def max_pairwise_distance_km(candidates: list[PlaceCandidate]) -> float | None:
    """计算一组候选两两之间的最大距离。"""
    if len(candidates) < 2:
        return 0.0 if candidates else None
    max_distance = 0.0
    for i, left in enumerate(candidates):
        for right in candidates[i + 1 :]:
            max_distance = max(
                max_distance,
                haversine_km(
                    left.latitude,
                    left.longitude,
                    right.latitude,
                    right.longitude,
                ),
            )
    return max_distance


def select_spots_within_distance(
    spots: list[PlaceCandidate],
    day_count: int,
    max_distance_km: float,
) -> list[PlaceCandidate] | None:
    """贪心挑选 day_count 个两两距离不超过上限的景点；失败返回 None。"""
    if day_count <= 0 or not spots:
        return None
    if day_count == 1:
        return [spots[0]]

    for anchor in spots:
        selected = [anchor]
        for candidate in spots:
            if candidate.poi_id in {item.poi_id for item in selected}:
                continue
            if all(
                haversine_km(
                    candidate.latitude,
                    candidate.longitude,
                    item.latitude,
                    item.longitude,
                )
                <= max_distance_km
                for item in selected
            ):
                selected.append(candidate)
                if len(selected) >= day_count:
                    return selected[:day_count]
    return None


def expand_spot_candidates_via_amap(
    pool: CityCandidatePool,
    *,
    page_size: int = 15,
    keywords: tuple[str, ...] | None = None,
    types: str | None = "__default__",
    city_limit: bool = True,
) -> int:
    """用更多景点关键词扩充候选，提升间距约束下找到同区域簇的概率。"""
    type_filter: str | None
    if types == "__default__":
        type_filter = _CATEGORY_TYPE_HINTS[PlaceCandidateCategory.SPOT]
    else:
        type_filter = types

    added = 0
    for keyword in keywords or _EXTRA_SPOT_KEYWORDS:
        try:
            places = search_places(
                keyword=keyword,
                city=pool.adcode or pool.city,
                page_size=page_size,
                types=type_filter,
                city_limit=city_limit,
            )
        except (AmapServiceError, httpx.HTTPError, RuntimeError, ValueError) as exc:
            logger.warning(
                "expand spot candidates failed: city=%s keyword=%s error=%s",
                pool.city,
                keyword,
                exc,
            )
            continue

        for candidate in _filter_candidates(
            places,
            city=pool.city,
            category=PlaceCandidateCategory.SPOT,
            adcode=pool.adcode,
            administrative_level=pool.administrative_level,
        ):
            if pool.add_candidate(candidate):
                added += 1
    return added


def ensure_landscape_spot_candidates(
    pool: CityCandidatePool,
    *,
    destination: str,
    special_notes: str | None,
    page_size: int = 15,
) -> int:
    """看海/日出硬需求：无类型限制扩召回，并 resolve 常见滨海点名。"""
    from app.services.trip_preference import (
        is_sea_view_place,
        is_sunrise_place,
        landscape_expand_keywords,
        landscape_resolve_place_names,
        notes_request_sea_view,
        notes_request_sunrise,
    )

    if not (
        notes_request_sea_view(special_notes) or notes_request_sunrise(special_notes)
    ):
        return 0

    keywords = landscape_expand_keywords(special_notes)
    added = 0
    if keywords:
        # 海滩类 POI 不一定落在「风景名胜」类型码下，先不带 types 再扩一次
        added += expand_spot_candidates_via_amap(
            pool,
            keywords=keywords,
            page_size=page_size,
            types=None,
            city_limit=True,
        )

    for place_name in landscape_resolve_place_names(destination, special_notes):
        before = len(pool.candidates_for(PlaceCandidateCategory.SPOT))
        resolved = resolve_place_into_pool(
            pool=pool,
            place_name=place_name,
            category=PlaceCandidateCategory.SPOT,
            page_size=max(8, page_size // 2),
        )
        if resolved is not None and len(
            pool.candidates_for(PlaceCandidateCategory.SPOT)
        ) > before:
            added += 1
        elif resolved is not None:
            # 已存在于池中也算命中
            added += 0

    spots = pool.candidates_for(PlaceCandidateCategory.SPOT)
    hit = any(
        is_sea_view_place(item.name, item.type_name)
        or is_sunrise_place(item.name, item.type_name)
        for item in spots
    )
    print(
        f"[candidates] landscape ensure city={pool.city} "
        f"keywords={list(keywords)} added={added} hit={hit}"
    )
    return added


def _compact_place_name(value: str) -> str:
    return re.sub(r"\s+", "", value or "")


def _core_place_name(value: str) -> str:
    text = _compact_place_name(value)
    for token in _NAME_NOISE_TOKENS:
        text = text.replace(token, "")
    return text or _compact_place_name(value)


def _primary_type_segment(type_name: str | None) -> str:
    text = (type_name or "").strip()
    if not text:
        return ""
    return text.split("|", 1)[0]


def _type_contains_any(type_name: str | None, tokens: tuple[str, ...]) -> bool:
    text = type_name or ""
    return any(token in text for token in tokens)


def _category_type_rejected(
    category: PlaceCandidateCategory,
    type_name: str | None,
) -> bool:
    primary = _primary_type_segment(type_name)
    if category == PlaceCandidateCategory.SPOT:
        return _type_contains_any(primary, _SPOT_TYPE_REJECT_TOKENS)
    if category == PlaceCandidateCategory.MEAL:
        return _type_contains_any(primary, _MEAL_TYPE_REJECT_TOKENS)
    if category == PlaceCandidateCategory.HOTEL:
        return _type_contains_any(primary, _HOTEL_TYPE_REJECT_TOKENS)
    return False


def _category_type_preferred(
    category: PlaceCandidateCategory,
    type_name: str | None,
) -> bool:
    if category == PlaceCandidateCategory.SPOT:
        return _type_contains_any(type_name, _SPOT_TYPE_PREFER_TOKENS)
    if category == PlaceCandidateCategory.MEAL:
        return _type_contains_any(type_name, _MEAL_TYPE_PREFER_TOKENS)
    if category == PlaceCandidateCategory.HOTEL:
        return _type_contains_any(type_name, _HOTEL_TYPE_PREFER_TOKENS)
    return False


def _name_relevance_score(query: str, candidate_name: str) -> int:
    """名称相关分，0-100；过低视为跑偏，应丢弃。"""
    query_text = _compact_place_name(query)
    name_text = _compact_place_name(candidate_name)
    if not query_text or not name_text:
        return 0
    if query_text == name_text:
        return 100
    if query_text in name_text or name_text in query_text:
        return 92

    query_core = _core_place_name(query_text)
    name_core = _core_place_name(name_text)
    if query_core and name_core and (
        query_core in name_core or name_core in query_core
    ):
        return 88

    query_chars = [ch for ch in query_core if "\u4e00" <= ch <= "\u9fff"]
    if len(query_chars) < 2:
        return 0
    shared = sum(1 for ch in dict.fromkeys(query_chars) if ch in name_core)
    unique_count = len(dict.fromkeys(query_chars))
    ratio = shared / unique_count
    if shared >= 2 and ratio >= 0.7:
        return int(55 + 35 * ratio)
    if shared >= 2 and ratio >= 0.5:
        return int(40 + 20 * ratio)
    return 0


def _rank_resolve_candidates(
    candidates: list[PlaceCandidate],
    *,
    query: str,
    category: PlaceCandidateCategory,
) -> list[PlaceCandidate]:
    ranked: list[tuple[tuple[int, int, int, int], PlaceCandidate]] = []
    for candidate in candidates:
        if _category_type_rejected(category, candidate.type_name):
            continue
        name_score = _name_relevance_score(query, candidate.name)
        if name_score < 40:
            continue
        preferred = 0 if _category_type_preferred(category, candidate.type_name) else 1
        length_gap = abs(len(_compact_place_name(candidate.name)) - len(_compact_place_name(query)))
        # 分数越高越好 → 排序键取负
        ranked.append(
            (
                (-name_score, preferred, length_gap, len(candidate.name)),
                candidate,
            )
        )
    ranked.sort(key=lambda item: item[0])
    return [item[1] for item in ranked]


def find_place_candidate(
    *,
    pool: CityCandidatePool,
    place_name: str,
    category: PlaceCandidateCategory,
    page_size: int = 8,
) -> PlaceCandidate | None:
    """按地名检索并挑选最相关 POI，不写入候选池（便于并行）。"""
    cleaned_name = place_name.strip()
    if not cleaned_name:
        return None

    type_hint = _CATEGORY_TYPE_HINTS.get(category)

    def _search_and_rank(types: str | None) -> list[PlaceCandidate]:
        try:
            places = search_places(
                keyword=cleaned_name,
                city=pool.adcode or pool.city,
                page_size=page_size,
                types=types,
                city_limit=True,
            )
        except (AmapServiceError, httpx.HTTPError, RuntimeError, ValueError) as exc:
            logger.warning(
                "resolve place failed: city=%s name=%s category=%s types=%s error=%s",
                pool.city,
                cleaned_name,
                category.value,
                types,
                exc,
            )
            return []
        candidates = _filter_candidates(
            places,
            city=pool.city,
            category=category,
            adcode=pool.adcode,
            administrative_level=pool.administrative_level,
        )
        return _rank_resolve_candidates(
            candidates,
            query=cleaned_name,
            category=category,
        )

    # 先带类型搜；无合适结果时再无类型兜底一次。
    ranked = _search_and_rank(type_hint)
    if ranked:
        return ranked[0]
    fallback_ranked = _search_and_rank(None)
    return fallback_ranked[0] if fallback_ranked else None


def resolve_place_into_pool(
    *,
    pool: CityCandidatePool,
    place_name: str,
    category: PlaceCandidateCategory,
    page_size: int = 8,
) -> PlaceCandidate | None:
    """按地名检索高德 POI，校验行政区与名称相关度后写入候选池。"""
    selected = find_place_candidate(
        pool=pool,
        place_name=place_name,
        category=category,
        page_size=page_size,
    )
    if selected is None:
        return None
    pool.add_candidate(selected)
    return selected


def _place_text(value: object) -> str:
    if value is None or isinstance(value, (list, dict)):
        return ""
    return str(value).strip()


def _valid_adcode(value: object) -> str | None:
    adcode = _place_text(value)
    return adcode if len(adcode) == 6 and adcode.isdigit() else None


def _belongs_to_administrative_area(
    place_adcode: str,
    target_adcode: str,
    administrative_level: str | None,
) -> bool:
    """按行政区层级比较 POI adcode，支持地级市和区县级目的地。"""
    level = administrative_level
    if level is None:
        if target_adcode.endswith("0000"):
            level = "province"
        elif target_adcode.endswith("00"):
            level = "city"
        else:
            level = "district"

    if level == "province":
        return place_adcode[:2] == target_adcode[:2]
    if level == "city":
        return place_adcode[:4] == target_adcode[:4]
    if level == "district":
        return place_adcode == target_adcode
    return False


def _belongs_to_city_name(place: Mapping[str, object], city: str) -> bool:
    """在 adcode 缺失时，用城市名做保守的范围校验。"""
    place_city = _place_text(place.get("cityname"))
    if not place_city:
        return True

    normalized_city = normalize_city_name(city)
    normalized_place_city = normalize_city_name(place_city)
    return (
        normalized_city == normalized_place_city
        or normalized_city in normalized_place_city
        or normalized_place_city in normalized_city
    )


def _belongs_to_target_area(
    place: Mapping[str, object],
    city: str,
    adcode: str | None,
    administrative_level: str | None,
) -> bool:
    target_adcode = _valid_adcode(adcode)
    place_adcode = _valid_adcode(place.get("adcode"))
    if target_adcode is not None and place_adcode is not None:
        return _belongs_to_administrative_area(
            place_adcode,
            target_adcode,
            administrative_level,
        )
    return _belongs_to_city_name(place, city)


def _to_candidate(
    place: Mapping[str, object],
    city: str,
    category: PlaceCandidateCategory,
    adcode: str | None = None,
    administrative_level: str | None = None,
) -> PlaceCandidate | None:
    poi_id = _place_text(place.get("poi_id"))
    name = _place_text(place.get("name"))
    latitude = place.get("latitude")
    longitude = place.get("longitude")

    if not poi_id or not name or not _belongs_to_target_area(
        place,
        city=city,
        adcode=adcode,
        administrative_level=administrative_level,
    ):
        return None
    if not isinstance(latitude, (int, float)) or not isinstance(longitude, (int, float)):
        return None

    return PlaceCandidate(
        poi_id=poi_id,
        name=name,
        category=category,
        address=_place_text(place.get("address")) or None,
        city=_place_text(place.get("cityname")) or None,
        district=_place_text(place.get("adname")) or None,
        type_name=_place_text(place.get("type")) or None,
        latitude=float(latitude),
        longitude=float(longitude),
        image_url=_place_text(place.get("image_url")) or None,
    )


def _filter_candidates(
    places: list[dict[str, object]],
    city: str,
    category: PlaceCandidateCategory,
    adcode: str | None = None,
    administrative_level: str | None = None,
) -> list[PlaceCandidate]:
    candidates: list[PlaceCandidate] = []
    seen_keys: set[str] = set()

    for place in places:
        candidate = _to_candidate(
            place,
            city=city,
            category=category,
            adcode=adcode,
            administrative_level=administrative_level,
        )
        if candidate is None:
            continue

        dedupe_key = candidate.poi_id or (
            f"{candidate.name}:{candidate.longitude:.6f}:{candidate.latitude:.6f}"
        )
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)
        candidates.append(candidate)

    return candidates


def _expand_category_by_keywords(
    pool: CityCandidatePool,
    *,
    category: PlaceCandidateCategory,
    keywords: tuple[str, ...] | list[str],
    page_size: int = 12,
) -> int:
    """按意图关键词扩召回某一类候选（关键词并行检索）。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    cleaned_keywords = [str(keyword).strip() for keyword in keywords if str(keyword).strip()]
    if not cleaned_keywords:
        return 0

    type_hint = _CATEGORY_TYPE_HINTS.get(category) or _CATEGORY_SEARCHES[category][1]

    def _search_one(keyword: str) -> list[PlaceCandidate]:
        try:
            places = search_places(
                keyword=keyword,
                city=pool.adcode or pool.city,
                page_size=page_size,
                types=type_hint,
                city_limit=True,
            )
        except (AmapServiceError, httpx.HTTPError, RuntimeError, ValueError) as exc:
            logger.warning(
                "intent expand failed: city=%s category=%s keyword=%s error=%s",
                pool.city,
                category.value,
                keyword,
                exc,
            )
            return []
        return _filter_candidates(
            places,
            city=pool.city,
            category=category,
            adcode=pool.adcode,
            administrative_level=pool.administrative_level,
        )

    added = 0
    workers = min(4, len(cleaned_keywords))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(_search_one, keyword) for keyword in cleaned_keywords]
        for future in as_completed(futures):
            for candidate in future.result():
                if pool.add_candidate(candidate):
                    added += 1
    return added


def prioritize_pool_by_intent(pool: CityCandidatePool) -> None:
    """按意图匹配词重排候选，让更相关的 POI 排在前面给模型。"""
    from app.services.travel_intent import (
        INTENT_PROFILES,
        TravelIntentResolution,
        score_candidates_against_intent,
    )

    if not pool.intent_ids:
        return

    match_any: list[str] = []
    for intent_id in pool.intent_ids:
        for profile in INTENT_PROFILES:
            if profile["id"] != intent_id:
                continue
            for term in list(profile.get("match_any") or []):
                if term not in match_any:
                    match_any.append(term)

    resolution = TravelIntentResolution(
        intent_ids=tuple(pool.intent_ids),
        primary_id=pool.intent_primary or pool.intent_ids[0],
        match_any=tuple(match_any),
    )
    from app.services.web_preference_signals import lookup_web_scores

    for category in PlaceCandidateCategory:
        bucket = list(pool.candidates_for(category))
        if not bucket:
            continue
        ranked = score_candidates_against_intent(bucket, resolution)
        # 网页网红信号参与池内排序：高 viral 往后排，便于 Planner 先看到非网红
        if pool.web_signals:
            ranked = sorted(
                ranked,
                key=lambda item: (
                    -lookup_web_scores(
                        name=item[1].name,
                        poi_id=item[1].poi_id,
                        web_signals=pool.web_signals,
                    )[1],  # local 高优先
                    lookup_web_scores(
                        name=item[1].name,
                        poi_id=item[1].poi_id,
                        web_signals=pool.web_signals,
                    )[0],  # viral 低优先
                    -item[0],
                ),
            )
        pool.candidates[category] = [item for _, item in ranked]


def collect_city_candidate_pool(
    city: str,
    adcode: str | None = None,
    administrative_level: str | None = None,
    page_size: int = 25,
    minimum_counts: Mapping[PlaceCandidateCategory, int] | None = None,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
    dietary_preferences: list[str] | None = None,
) -> CityCandidatePool:
    """采集城市三类候选；若有用户意图则扩召回并重排。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from app.config import PLANNER_INTENT_EXPAND_MAX_KEYWORDS
    from app.services.travel_intent import resolve_travel_intent

    normalized_city = normalize_city_name(city)
    resolved_minimums = dict(minimum_counts or DEFAULT_MINIMUM_COUNTS)
    candidates: dict[PlaceCandidateCategory, list[PlaceCandidate]] = {}
    intent = resolve_travel_intent(
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
        dietary_preferences=dietary_preferences,
    )

    def _fetch_category(
        category: PlaceCandidateCategory,
        keyword: str,
        type_name: str,
    ) -> tuple[PlaceCandidateCategory, list[PlaceCandidate]]:
        try:
            places = search_places(
                keyword=keyword,
                city=adcode or normalized_city,
                page_size=page_size,
                types=type_name,
                city_limit=True,
            )
        except AmapServiceError as exc:
            logger.warning(
                "candidate collection failed: city=%s category=%s reason=%s message=%s",
                normalized_city,
                category.value,
                exc.reason or "amap_error",
                str(exc),
            )
            raise CandidateCollectionUnavailableError(
                f"暂时无法获取“{normalized_city}”的{_CATEGORY_LABELS[category]}候选，请稍后重试。",
                reason=exc.reason or "amap_error",
                category=category.value,
            ) from exc
        except (httpx.HTTPError, RuntimeError) as exc:
            logger.warning(
                "candidate collection failed: city=%s category=%s reason=map_service_unavailable",
                normalized_city,
                category.value,
            )
            raise CandidateCollectionUnavailableError(
                f"暂时无法获取“{normalized_city}”的{_CATEGORY_LABELS[category]}候选，请稍后重试。",
                reason="map_service_unavailable",
                category=category.value,
            ) from exc
        return category, _filter_candidates(
            places,
            city=normalized_city,
            category=category,
            adcode=adcode,
            administrative_level=administrative_level,
        )

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [
            executor.submit(_fetch_category, category, keyword, type_name)
            for category, (keyword, type_name) in _CATEGORY_SEARCHES.items()
        ]
        for future in as_completed(futures):
            category, category_candidates = future.result()
            candidates[category] = category_candidates

    pool = CityCandidatePool(
        city=normalized_city,
        adcode=adcode,
        administrative_level=administrative_level,
        candidates=candidates,
        minimum_counts=resolved_minimums,
        intent_ids=list(intent.intent_ids),
        intent_primary=intent.primary_id,
    )

    # 意图扩召回：在通用池之上按 food/sightseeing/… 补搜（限制关键词数控时延）
    from app.services.trip_preference import landscape_expand_keywords

    expanded = 0
    keyword_cap = max(0, PLANNER_INTENT_EXPAND_MAX_KEYWORDS)
    category_map = {
        "spot": PlaceCandidateCategory.SPOT,
        "meal": PlaceCandidateCategory.MEAL,
        "hotel": PlaceCandidateCategory.HOTEL,
    }
    for key, category in category_map.items():
        keywords = tuple((intent.map_keywords.get(key) or ())[:keyword_cap])
        if not keywords:
            continue
        expanded += _expand_category_by_keywords(
            pool,
            category=category,
            keywords=keywords,
            page_size=min(12, page_size),
        )

    # 看海/日出硬偏好：额外扩召回滨海点，避免只剩市区公园/水族馆
    landscape_added = ensure_landscape_spot_candidates(
        pool,
        destination=normalized_city or city,
        special_notes=special_notes,
        page_size=min(15, page_size),
    )
    expanded += landscape_added
    if landscape_added or landscape_expand_keywords(special_notes):
        expanded += _expand_category_by_keywords(
            pool,
            category=PlaceCandidateCategory.HOTEL,
            keywords=("海景酒店", "滨海酒店", "东疆"),
            page_size=min(10, page_size),
        )

    if expanded:
        logger.info(
            "intent expand: city=%s intents=%s added=%s",
            normalized_city,
            list(intent.intent_ids),
            expanded,
        )
        print(
            f"[candidates] intent={list(intent.intent_ids)} "
            f"expanded_pois={expanded}"
        )

    # 避网红/本地特色：用网页搜索给 POI 打标签，再参与排序（不仅是喂给模型）
    try:
        from app.services.web_preference_signals import (
            enrich_pool_with_web_preference_signals,
        )

        enrich_pool_with_web_preference_signals(
            pool,
            destination=normalized_city or city,
            special_notes=special_notes,
            preferences=preferences,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("web preference enrich skipped: %s", exc)

    prioritize_pool_by_intent(pool)
    return pool

