"""出行偏好与日程密度：纯本地规则，不增加 LLM / 地图调用。

核心思路：先把备注解析成 PreferenceConstraints，再据此打分/选天/校验。
换「第几天看海」等要求时改约束解析，而不是继续堆特例提示词。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


INTERCITY_OPTIONS = ("高铁", "飞机", "自驾", "未定")
LOCAL_TRANSPORT_OPTIONS = ("公共交通优先", "打车", "自驾", "步行+公交")


def normalize_intercity_mode(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        return "未定"
    for option in INTERCITY_OPTIONS:
        if option in text:
            return option
    return text[:20]


def normalize_local_transport(value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        return "公共交通优先"
    for option in LOCAL_TRANSPORT_OPTIONS:
        if option in text:
            return option
    if "公交" in text or "地铁" in text:
        return "公共交通优先"
    if "打车" in text or "出租" in text or "网约" in text:
        return "打车"
    if "自驾" in text or "开车" in text:
        return "自驾"
    if "步行" in text:
        return "步行+公交"
    return text[:20]


def local_transport_mode_label(local_transport: str | None) -> str:
    """写入 TransportItem.mode 的短标签。"""
    preference = normalize_local_transport(local_transport)
    mapping = {
        "公共交通优先": "公共交通",
        "打车": "打车",
        "自驾": "自驾",
        "步行+公交": "步行/公交",
    }
    return mapping.get(preference, preference)


def _preference_blob(*parts: str | None) -> str:
    return " ".join(str(part or "") for part in parts)


def requests_two_spots_per_day(*texts: str | None) -> bool:
    """用户备注/指令明确要求一天两个景点或上下午分段游玩。"""
    blob = _preference_blob(*texts)
    if not blob.strip():
        return False
    markers = (
        "两个景点",
        "2个景点",
        "两处景点",
        "两景",
        "上午到下午",
        "下午到晚上",
        "上午.*下午",
        "下午.*晚上",
        "一天两个",
        "每天两个",
    )
    if any(marker in blob for marker in markers if ".*" not in marker):
        return True
    if "上午" in blob and "下午" in blob and ("景点" in blob or "游玩" in blob):
        return True
    if "下午" in blob and "晚上" in blob and ("景点" in blob or "游玩" in blob):
        return True
    return False


def day_plan_density(
    pace: str | None,
    special_notes: str | None = None,
    user_instruction: str | None = None,
) -> dict[str, int]:
    """
    按节奏与备注决定每天目标密度。
    用户明确要求两景点时优先满足；否则轻松 1 景 1 餐，适中/紧凑 2 景 2 餐。
    """
    if requests_two_spots_per_day(special_notes, user_instruction, pace):
        return {"spots": 2, "meals": 2}
    text = (pace or "适中").strip()
    if "轻松" in text:
        return {"spots": 1, "meals": 1}
    if "紧凑" in text:
        return {"spots": 2, "meals": 2}
    return {"spots": 2, "meals": 2}


def density_prompt_rule(
    pace: str | None,
    special_notes: str | None = None,
) -> str:
    density = day_plan_density(pace, special_notes=special_notes)
    if density["spots"] <= 1:
        return (
            "日程密度：每天 1 个主要景点 + 1 次午餐即可；"
            "可选填写 dinner_name 作为晚餐建议。"
        )
    return (
        "日程密度：每天必须安排 2 个景点，并绑定时段："
        "上午主景点（约 09:00-12:30）+ "
        "下午至傍晚景点（约 14:30-18:30）；"
        "另安排午餐 + 晚餐。"
        "提交时填写 spot / afternoon_spot 与 meal / dinner 对应字段。"
    )


def preference_planning_rules(request: Any) -> str:
    """写入规划 prompt 的硬约束摘要（由 PreferenceConstraints 生成，避免手写散落规则）。"""
    notes = str(getattr(request, "special_notes", "") or "")
    start = getattr(request, "start_date", None)
    end = getattr(request, "end_date", None)
    day_count = 3
    try:
        if start is not None and end is not None:
            day_count = max((end - start).days + 1, 1)
    except Exception:
        day_count = 3
    constraints = resolve_preference_constraints(notes, day_count=day_count)
    rules = [
        density_prompt_rule(
            getattr(request, "pace", None),
            special_notes=notes,
        ),
        transport_preference_prompt(request),
        *constraints.to_planning_rules(),
    ]
    return "\n".join(rules)


SEA_VIEW_POSITIVE = (
    "海滩",
    "沙滩",
    "滨海",
    "东疆",
    "海岸",
    "海边",
    "看海",
    "海景",
    "人造沙滩",
    "浴场",
    "湾海滩",
    "海边公园",
)
SEA_VIEW_FALSE_POSITIVE = ("海底", "海关", "海鲜", "海河", "海世", "海洋馆", "水族")
SUNRISE_POSITIVE = (
    "海滩",
    "沙滩",
    "滨海",
    "东疆",
    "码头",
    "观景",
    "堤",
    "日出",
    "海岸",
    "之眼",
    "摩天轮",
)
LANDSCAPE_EXPAND_KEYWORDS = (
    "东疆湾",
    "东疆湾海滩",
    "滨海新区海滩",
    "海滩",
    "海边",
    "海景",
    "日出观景",
    "码头看日出",
)


def notes_request_sea_view(special_notes: str | None) -> bool:
    notes = special_notes or ""
    return any(token in notes for token in ("看海", "海景", "海边", "观海"))


def notes_request_sunrise(special_notes: str | None) -> bool:
    return "日出" in (special_notes or "")


_DAY_NUM_CN = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
_THEME_SEA = ("看海", "海景", "海边", "观海", "海滩")
_THEME_SUNRISE = ("日出", "看日出")
_LANDSCAPE_EVERY_DAY_MARKERS = (
    "每天看海",
    "每天日出",
    "天天看海",
    "每天都看海",
    "全程看海",
    "多日看海",
    "每天都要看海",
    "每天安排看海",
    "每天都看日出",
)
_EXPLICIT_DAY_THEME_RE = re.compile(
    r"(?:只有?|仅(?:在)?|就)?"
    r"第\s*([一二三四五六七八九十\d]+)\s*天"
    r".{0,20}(?P<theme>看海|海景|海边|观海|海滩|日出|看日出)"
)
_LATER_DAYS_THEME_RE = re.compile(
    r"(?:后面|后几|之后|后半段?).{0,6}天.{0,16}(?P<theme>看海|海景|海边|观海|海滩|日出|看日出)"
    r"|"
    r"(?P<theme2>看海|海景|海边|观海|海滩|日出|看日出).{0,16}(?:后面|后几|之后).{0,6}天"
)
_LAST_DAY_THEME_RE = re.compile(
    r"最后一天.{0,16}(?P<theme>看海|海景|海边|观海|海滩|日出|看日出)"
    r"|"
    r"(?P<theme2>看海|海景|海边|观海|海滩|日出|看日出).{0,12}最后一天"
)
_NOT_FIRST_THEME_RE = re.compile(
    r"(?:不要|别|不用|别在|别安排)第一天.{0,12}"
    r"(?P<theme>看海|海景|海边|观海|海滩|日出|看日出)"
)


def _parse_day_token(token: str) -> int | None:
    text = (token or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    if text in _DAY_NUM_CN:
        return _DAY_NUM_CN[text]
    return None


def _clamp_day(day: int, day_count: int) -> int:
    return min(max(day, 1), max(day_count, 1))


def _theme_kind(token: str) -> str:
    if any(part in token for part in _THEME_SUNRISE):
        if any(part in token for part in _THEME_SEA):
            return "both"
        return "sunrise"
    return "sea"


@dataclass(frozen=True)
class ThemeSchedule:
    """某一类主题（看海/日出）的日程约束。"""

    requested: bool = False
    allowed_days: frozenset[int] = frozenset()

    def allows(self, day_index: int) -> bool:
        if not self.requested:
            return True
        return day_index in self.allowed_days


@dataclass(frozen=True)
class PreferenceConstraints:
    """从用户备注解析出的可执行约束，供打分/装配/提示共用。"""

    day_count: int
    sea_view: ThemeSchedule = ThemeSchedule()
    sunrise: ThemeSchedule = ThemeSchedule()
    two_spots: bool = False
    avoid_viral: bool = False
    local_food: bool = False

    @property
    def landscape_requested(self) -> bool:
        return self.sea_view.requested or self.sunrise.requested

    def landscape_allowed_days(self) -> frozenset[int] | None:
        if not self.landscape_requested:
            return None
        days: set[int] = set()
        if self.sea_view.requested:
            days |= set(self.sea_view.allowed_days)
        if self.sunrise.requested:
            days |= set(self.sunrise.allowed_days)
        return frozenset(days)

    def force_landscape_on_day(self, day_index: int) -> bool:
        allowed = self.landscape_allowed_days()
        return bool(allowed) and day_index in allowed

    def forbid_landscape_on_day(self, day_index: int) -> bool:
        """未提看海/日出时不禁止滨海点；只有明确排了景观日时，才限制其他天。"""
        if not self.landscape_requested:
            return False
        allowed = self.landscape_allowed_days() or frozenset()
        return day_index not in allowed

    def to_planning_rules(self) -> list[str]:
        rules: list[str] = []
        if self.landscape_requested:
            allowed = sorted(self.landscape_allowed_days() or ())
            day_text = "、".join(f"第{day}天" for day in allowed) or "指定日"
            bits: list[str] = []
            if self.sea_view.requested:
                bits.append("看海")
            if self.sunrise.requested:
                bits.append("看日出")
            theme = "/".join(bits)
            rules.append(
                f"硬约束：{theme}只安排在{day_text}；"
                "这些天上午可优先滨海/开敞水岸。"
                "其余天数不要再堆海滩/东疆，改为市区文化、街区或公园；"
                "但未要求看海时，滨海点仍可作为普通景点出现。"
            )
        else:
            rules.append(
                "未要求看海/日出：滨海点可按普通景点自然推荐，不要为了「有海」硬塞，"
                "也不要刻意全盘排除海滩。"
            )
        if self.local_food:
            rules.append("餐饮偏好：优先当地特色菜与老字号，少用全国连锁火锅/快餐。")
        if self.avoid_viral:
            rules.append(
                "避雷：避免以网红打卡为主的景点/餐馆；少选纯逛街拍照点，多选实质游览价值点位。"
            )
        if self.two_spots:
            rules.append("硬约束：每天两个景点不可省略，且必须区分上午与下午时段。")
        rules.append(
            "选点依据：高德 POI 负责真实地点；网页检索负责补充软属性证据"
            "（如是否网红、本地人评价、亲子/清静/观海等），证据需落到具体候选上，"
            "禁止只把搜索原文复述进行程而不改变选点。"
        )
        return rules


def _add_theme_days(
    sea_days: set[int],
    sunrise_days: set[int],
    *,
    kind: str,
    days: set[int],
) -> None:
    if kind in {"sea", "both"}:
        sea_days |= days
    if kind in {"sunrise", "both"}:
        sunrise_days |= days


def resolve_preference_constraints(
    special_notes: str | None,
    *,
    day_count: int,
) -> PreferenceConstraints:
    """把自然语言备注解析成结构化约束。"""
    notes = special_notes or ""
    safe_days = max(int(day_count), 1)
    sea_requested = notes_request_sea_view(notes)
    sunrise_requested = notes_request_sunrise(notes)
    sea_days: set[int] = set()
    sunrise_days: set[int] = set()

    if sea_requested or sunrise_requested:
        if any(marker in notes for marker in _LANDSCAPE_EVERY_DAY_MARKERS):
            all_days = set(range(1, safe_days + 1))
            if sea_requested:
                sea_days = set(all_days)
            if sunrise_requested:
                sunrise_days = set(all_days)
        else:
            def _kind_from_match(match: re.Match[str], *group_names: str) -> str:
                theme = ""
                for name in group_names:
                    theme = theme or (match.groupdict().get(name) or "")
                # 「第三天看海和日出」要把同句里的日出一并算上
                window = notes[match.start() : min(len(notes), match.end() + 10)]
                return _theme_kind(f"{theme}{window}")

            for match in _EXPLICIT_DAY_THEME_RE.finditer(notes):
                day = _parse_day_token(match.group(1))
                if day is None:
                    continue
                # 跳过「不要第一天看海」这类否定句里的假阳性
                prefix = notes[max(0, match.start() - 4) : match.start()]
                if any(
                    neg in prefix
                    for neg in ("不要", "别", "不用", "别在", "别安")
                ):
                    continue
                _add_theme_days(
                    sea_days,
                    sunrise_days,
                    kind=_kind_from_match(match, "theme"),
                    days={_clamp_day(day, safe_days)},
                )
            for match in _LATER_DAYS_THEME_RE.finditer(notes):
                later = set(range(2, safe_days + 1)) or {safe_days}
                _add_theme_days(
                    sea_days,
                    sunrise_days,
                    kind=_kind_from_match(match, "theme", "theme2"),
                    days=later,
                )
            for match in _LAST_DAY_THEME_RE.finditer(notes):
                _add_theme_days(
                    sea_days,
                    sunrise_days,
                    kind=_kind_from_match(match, "theme", "theme2"),
                    days={safe_days},
                )
            for match in _NOT_FIRST_THEME_RE.finditer(notes):
                later = set(range(2, safe_days + 1)) or {safe_days}
                _add_theme_days(
                    sea_days,
                    sunrise_days,
                    kind=_kind_from_match(match, "theme"),
                    days=later,
                )

            # 同一次备注里两种主题都提了，但只写了一个日期：共享该日期
            if sea_requested and sunrise_requested:
                if sea_days and not sunrise_days:
                    sunrise_days = set(sea_days)
                elif sunrise_days and not sea_days:
                    sea_days = set(sunrise_days)

            # 笼统提看海/日出且未指定日期：默认只满足一天，避免全程滨海
            if sea_requested and not sea_days:
                sea_days = {1}
            if sunrise_requested and not sunrise_days:
                sunrise_days = {1}

    return PreferenceConstraints(
        day_count=safe_days,
        sea_view=ThemeSchedule(
            requested=sea_requested,
            allowed_days=frozenset(sea_days),
        ),
        sunrise=ThemeSchedule(
            requested=sunrise_requested,
            allowed_days=frozenset(sunrise_days),
        ),
        two_spots=requests_two_spots_per_day(notes),
        avoid_viral=any(token in notes for token in ("网红", "避雷", "少打卡", "不要网红")),
        local_food=any(
            token in notes for token in ("特色菜", "当地菜", "本帮", "本地美食", "当地特色")
        ),
    )


def landscape_allowed_day_indexes(
    special_notes: str | None,
    day_count: int,
) -> set[int] | None:
    """兼容旧调用：看海/日出允许落在哪些天；未要求时返回 None。"""
    constraints = resolve_preference_constraints(
        special_notes, day_count=day_count
    )
    allowed = constraints.landscape_allowed_days()
    return set(allowed) if allowed is not None else None


_AVOID_LANDSCAPE_RE = re.compile(
    r"(?:不想|不要|别|避免|取消|不去|不安排|无需|不用|别再)"
    r"(?:再)?(?:去)?"
    r"(?:看海|海景|海边|观海|海滩|日出|看日出)|"
    r"(?:看海|海景|海边|观海|海滩|日出|看日出)"
    r"(?:安排)?"
    r"(?:不想要|不要了|取消|去掉)"
)

_SPOT_CHANGE_MARKERS = (
    "换成",
    "改成",
    "换到",
    "换去",
    "改去",
    "不要去",
    "别去",
    "换一个",
    "换个",
    "替换",
    "换掉",
    "改为",
)


def instruction_avoids_landscape(text: str | None) -> bool:
    """编辑指令明确不想看海/日出时返回 True。"""
    blob = (text or "").strip()
    if not blob:
        return False
    return _AVOID_LANDSCAPE_RE.search(blob) is not None


def instruction_requests_spot_change(text: str | None) -> bool:
    """编辑指令要求更换景点（含避开看海/日出）。"""
    blob = (text or "").strip()
    if not blob:
        return False
    if instruction_avoids_landscape(blob):
        return True
    return any(marker in blob for marker in _SPOT_CHANGE_MARKERS)


def urban_fallback_spot_names(destination: str) -> tuple[str, ...]:
    """避开滨海时的市区兜底景点名（供编辑换点，再由地图 enrichment 落地）。"""
    dest = destination or ""
    if "天津" in dest:
        return (
            "五大道",
            "古文化街",
            "意式风情区",
            "民园广场",
            "天津博物馆",
            "瓷房子",
            "天津之眼",
        )
    if "上海" in dest:
        return ("外滩", "豫园", "南京路步行街", "田子坊", "武康路")
    return ("市中心步行街", "城市公园", "博物馆", "历史文化街区")


def is_sea_view_place(name: str, type_name: str | None = None) -> bool:
    text = f"{name} {type_name or ''}"
    if any(token in text for token in SEA_VIEW_FALSE_POSITIVE):
        # 「海底世界」等不算看海；明确海滩词除外
        if not any(token in text for token in ("海滩", "沙滩", "滨海", "东疆", "海岸")):
            return False
    return any(token in text for token in SEA_VIEW_POSITIVE)


def is_sunrise_place(name: str, type_name: str | None = None) -> bool:
    text = f"{name} {type_name or ''}"
    if is_sea_view_place(name, type_name):
        return True
    return any(token in text for token in SUNRISE_POSITIVE)


def landscape_expand_keywords(special_notes: str | None) -> tuple[str, ...]:
    """备注含看海/日出时，用于高德扩召回的关键词。"""
    notes = special_notes or ""
    keywords: list[str] = []
    if notes_request_sea_view(notes) or notes_request_sunrise(notes):
        keywords.extend(LANDSCAPE_EXPAND_KEYWORDS)
    if notes_request_sunrise(notes):
        keywords.extend(("日出", "观景台", "天津之眼"))
    # 去重保序
    seen: set[str] = set()
    ordered: list[str] = []
    for word in keywords:
        if word not in seen:
            seen.add(word)
            ordered.append(word)
    return tuple(ordered)


def landscape_resolve_place_names(
    destination: str,
    special_notes: str | None,
) -> tuple[str, ...]:
    """备注含看海/日出时，优先 resolve 的具名点位（按目的地补强）。"""
    if not (
        notes_request_sea_view(special_notes) or notes_request_sunrise(special_notes)
    ):
        return ()
    dest = destination or ""
    names: list[str] = []
    if "天津" in dest:
        if notes_request_sea_view(special_notes) or notes_request_sunrise(special_notes):
            names.extend(("东疆湾人造沙滩", "东疆湾海滩", "东疆湾沙滩"))
        if notes_request_sunrise(special_notes):
            names.extend(("天津之眼", "海河外滩公园"))
    elif "青岛" in dest or "大连" in dest or "厦门" in dest or "三亚" in dest:
        names.extend(("海滩", "海边公园", "滨海栈道"))
    else:
        names.extend(("海滩", "人造沙滩", "滨海公园"))
    if notes_request_sunrise(special_notes) and "天津" not in dest:
        names.extend(("观景台", "码头"))
    seen: set[str] = set()
    ordered: list[str] = []
    for name in names:
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return tuple(ordered)


def place_preference_score(
    *,
    name: str,
    type_name: str | None = None,
    category: str = "spot",
    special_notes: str | None = None,
    slot: str | None = None,
    day_index: int | None = None,
    landscape_days: set[int] | None = None,
    constraints: PreferenceConstraints | None = None,
    web_viral_score: float = 0.0,
    web_local_score: float = 0.0,
    web_theme_scores: dict[str, float] | None = None,
) -> float:
    """本地粗打分：按 PreferenceConstraints + 网页主题证据加权；未提的主题不抬分也不封杀。"""
    notes = special_notes or ""
    text = f"{name} {type_name or ''}"
    score = 0.0
    resolved = constraints or resolve_preference_constraints(
        notes, day_count=max(day_index or 1, 1)
    )
    # 兼容旧参数：显式传入的 landscape_days 覆盖解析结果
    if landscape_days is not None and resolved.landscape_requested:
        resolved = PreferenceConstraints(
            day_count=resolved.day_count,
            sea_view=ThemeSchedule(
                requested=resolved.sea_view.requested,
                allowed_days=frozenset(landscape_days),
            ),
            sunrise=ThemeSchedule(
                requested=resolved.sunrise.requested,
                allowed_days=frozenset(landscape_days),
            ),
            two_spots=resolved.two_spots,
            avoid_viral=resolved.avoid_viral,
            local_food=resolved.local_food,
        )

    day = day_index or 1
    if resolved.sea_view.requested:
        if is_sea_view_place(name, type_name):
            if resolved.forbid_landscape_on_day(day):
                score -= 10.0
            elif resolved.force_landscape_on_day(day) or day_index is None:
                score += 8.0
        elif any(token in text for token in SEA_VIEW_FALSE_POSITIVE):
            score -= 4.0  # 海底世界等不能冒充看海
        if category == "hotel" and any(
            token in text for token in ("海景", "海旁", "滨海", "东疆")
        ):
            score += 4.0 if resolved.force_landscape_on_day(day) else 1.0
    if resolved.sunrise.requested:
        if resolved.forbid_landscape_on_day(day) and is_sea_view_place(name, type_name):
            score -= 4.0
        elif slot == "afternoon":
            if is_sunrise_place(name, type_name):
                score -= 0.5
        elif is_sunrise_place(name, type_name):
            if resolved.force_landscape_on_day(day) or day_index is None:
                score += 5.0
            elif resolved.forbid_landscape_on_day(day):
                score -= 6.0
        elif resolved.force_landscape_on_day(day) and any(
            token in text for token in ("公园", "动物园", "广场")
        ):
            score -= 1.5
    if "日落" in notes or (slot == "afternoon" and "晚上" in notes):
        if any(token in text for token in ("夜景", "码头", "外滩", "观景", "海河")):
            score += 2.0
    if resolved.local_food and category == "meal":
        if any(token in text for token in ("特色", "老字号", "菜馆", "风味", "小吃")):
            score += 2.0
        if any(token in text for token in ("火锅", "海底捞", "肯德基", "麦当劳", "星巴克")):
            score -= 2.5
    elif any(token in notes for token in ("特色菜", "当地", "本地")) and category == "meal":
        if any(token in text for token in ("特色", "老字号", "菜馆", "风味", "小吃")):
            score += 2.0
        if any(token in text for token in ("火锅", "海底捞", "肯德基", "麦当劳", "星巴克")):
            score -= 2.5
    if resolved.avoid_viral or any(token in notes for token in ("网红", "避雷")):
        if any(token in text for token in ("网红", "打卡", "爆款")):
            score -= 5.0
        if category == "meal" and any(
            token in text for token in ("海底捞", "喜茶", "奈雪", "星巴克")
        ):
            score -= 3.0
    # 网页主题证据（避网红/本地菜/看海/亲子/清静…）统一加到分数上
    theme_scores = dict(web_theme_scores or {})
    if web_viral_score > 0 and "avoid_viral" not in theme_scores:
        theme_scores["avoid_viral"] = web_viral_score
    if web_local_score > 0 and "local_food" not in theme_scores:
        theme_scores["local_food"] = web_local_score
    if theme_scores:
        from app.services.web_preference_signals import (
            active_evidence_themes,
            score_with_web_themes,
        )

        active = active_evidence_themes(
            constraints=resolved,
            special_notes=notes,
        )
        score += score_with_web_themes(
            category=category,
            active_themes=active,
            theme_scores=theme_scores,
        )
    return score


def build_landscape_tips(
    *,
    destination: str,
    special_notes: str | None,
    sea_places: list[str],
    sunrise_places: list[str],
    landscape_days: set[int] | None = None,
) -> list[str]:
    """在报告 tips 中明确写出看海/日出落点，避免用户找不到对应安排。"""
    tips: list[str] = []
    day_hint = ""
    if landscape_days:
        day_hint = "、".join(f"第{day}天" for day in sorted(landscape_days))
        day_hint = f"（仅安排在{day_hint}，其余天市区游览）"
    if notes_request_sea_view(special_notes):
        if sea_places:
            joined = "、".join(sea_places[:3])
            tips.append(
                f"看海安排{day_hint}：请到「{joined}」观海"
                "（天津市区无海岸线，滨海点位通常在东疆/滨海一带，请预留车程）。"
            )
        else:
            tips.append(
                f"你提到想看海{day_hint}：当前候选中暂未稳定命中{destination}滨海点位；"
                "建议优先安排东疆湾海滩等滨海景区，并单独预留半天往返交通。"
            )
    if notes_request_sunrise(special_notes):
        if sunrise_places:
            joined = "、".join(sunrise_places[:3])
            tips.append(
                f"看日出安排{day_hint}：建议清晨前往「{joined}」，"
                "出发前请确认季节日出时间与开放情况。"
            )
        else:
            tips.append(
                f"你提到想看日出{day_hint}：可优先选择{destination}滨海开敞水岸或高处观景点，"
                "建议安排在上午第一站并提前到达。"
            )
    return tips


def transport_preference_prompt(request: Any) -> str:
    intercity = normalize_intercity_mode(getattr(request, "intercity_mode", None))
    local = normalize_local_transport(getattr(request, "local_transport", None))
    return (
        f"城际交通偏好：{intercity}；市内交通偏好：{local}。"
        f"安排市内交通时优先使用「{local_transport_mode_label(local)}」，"
        "不要无视偏好一律写打车。"
    )


def build_transport_tips(request: Any) -> list[str]:
    tips: list[str] = []
    intercity = normalize_intercity_mode(getattr(request, "intercity_mode", None))
    local = normalize_local_transport(getattr(request, "local_transport", None))
    destination = str(getattr(request, "destination", "") or "目的地")

    if intercity == "高铁":
        tips.append(f"建议提前购买往返{destination}的高铁票，并预留车站接驳时间。")
    elif intercity == "飞机":
        tips.append(f"建议提前确认往返{destination}的航班与机场到市区的接驳方式。")
    elif intercity == "自驾":
        tips.append(f"自驾前往{destination}时，请提前了解景区停车与限行政策。")

    if local == "公共交通优先":
        tips.append("市内优先地铁/公交；高峰或行李较多时可临时改打车。")
    elif local == "打车":
        tips.append("市内以打车/网约车为主，短距离景点之间可步行串联。")
    elif local == "自驾":
        tips.append("市内自驾请预留停车时间，热门景区建议错峰进出。")
    elif local == "步行+公交":
        tips.append("近距离优先步行，跨区再换乘公交/地铁，更利于控制交通预算。")
    return tips
