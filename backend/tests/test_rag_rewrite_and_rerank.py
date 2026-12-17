"""意图化 rewrite、融合 rerank、评测金标兼容。"""

from __future__ import annotations

import sys
from pathlib import Path


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agents.tools import rag_tool  # noqa: E402
from app.rag import retriever  # noqa: E402
from scripts.evaluate_rag_retrieval import (  # noqa: E402
    _chunk_matches_gold,
    _has_strict_gold,
)


def test_rule_rewrite_food_intent_does_not_dump_all_generic_terms() -> None:
    query = rag_tool._rule_based_query(
        destination="大理",
        preferences=["美食", "小吃"],
        pace="适中",
        special_notes="想吃火锅了解人均预算",
    )
    assert "大理" in query
    assert "餐饮" in query or "人均" in query
    # 旧版会无条件灌入整套泛词；新版美食意图不应再强行带上「行程/住宿」
    assert "住宿" not in query
    assert "攻略" not in query


def test_rule_rewrite_sightseeing_uses_spot_boost() -> None:
    query = rag_tool._rule_based_query(
        destination="大理",
        preferences=["自然风景", "拍照"],
        pace="轻松",
        special_notes="想看日落",
    )
    assert "景点" in query or "打卡" in query
    assert "人均" not in query


def test_rule_rewrite_chengdu_park_prefers_ancient_town_anchor() -> None:
    rag_tool._load_retrieval_rules.cache_clear()
    query = rag_tool._rule_based_query(
        destination="成都",
        preferences=["自然风景", "古镇", "休闲"],
        pace="适中",
        special_notes="想去城市公园和古镇走走",
    )
    assert "黄龙溪古镇" in query
    assert "锦城公园" in query


def test_fusion_prefers_rule_when_api_scores_are_flat(monkeypatch) -> None:
    monkeypatch.setattr(retriever, "RERANK_FUSION_ENABLED", True)
    monkeypatch.setattr(retriever, "RERANK_FUSION_ALPHA", 0.7)

    chunks = [
        {
            "source": "dali_guide.md",
            "title": "目的地简介",
            "text": "大理很好玩。",
            "destination": "大理",
        },
        {
            "source": "dali_guide.md",
            "title": "2.5 大理180度海景网红打卡地",
            "text": "适合看日落和拍照，洱海边。",
            "destination": "大理",
        },
        {
            "source": "dali_guide.md",
            "title": "文档开头",
            "text": "目录",
            "destination": "大理",
        },
    ]
    # API 分数几乎持平 → alpha 会被压低，规则先验应更有话语权
    api_results = [(0.51, 0), (0.50, 1), (0.49, 2)]
    fused = retriever._fuse_api_and_rule(
        query="大理 拍照 日落 景点 打卡",
        matched_chunks=chunks,
        api_results=api_results,
        top_k=2,
        destination="大理",
    )
    assert fused[0]["title"] != "文档开头"
    assert "180度" in fused[0]["title"] or "行程" in fused[0]["title"] or "打卡" in fused[0][
        "title"
    ]


def test_rule_rerank_demotes_hotel_tier_on_beach_query() -> None:
    hotel = {
        "source": "sanya_guide.md",
        "title": "高端型（500 元/晚以上）",
        "text": "三亚湾度假酒店推荐",
        "destination": "三亚",
    }
    itinerary = {
        "source": "sanya_guide.md",
        "title": "5. 经典三日行程参考",
        "text": "沙滩放松与海边散步",
        "destination": "三亚",
    }
    query = "三亚 海滩 度假 放松 轻松 景点 打卡 行程"
    hotel_score = retriever._score_chunk_for_rerank(query, dict(hotel), destination="三亚")
    trip_score = retriever._score_chunk_for_rerank(
        query, dict(itinerary), destination="三亚"
    )
    assert trip_score > hotel_score


def test_rule_rerank_boosts_ancient_town_over_generic_alley() -> None:
    alley = {
        "source": "chengdu_guide.md",
        "title": "2.1 宽窄巷子景区",
        "text": "市区休闲街区",
        "destination": "成都",
    }
    town = {
        "source": "chengdu_guide.md",
        "title": "2.3 黄龙溪古镇",
        "text": "古镇自然风光",
        "destination": "成都",
    }
    query = "成都 自然风景 古镇 休闲 黄龙溪古镇 宽窄巷子 景点 打卡 公园"
    alley_score = retriever._score_chunk_for_rerank(query, dict(alley), destination="成都")
    town_score = retriever._score_chunk_for_rerank(query, dict(town), destination="成都")
    assert town_score >= alley_score


def test_rule_rerank_demotes_food_tier_on_sunset_query() -> None:
    food = {
        "source": "dali_guide.md",
        "title": "高端体验（人均 200 元以上）",
        "text": "高端餐饮",
        "destination": "大理",
    }
    spot = {
        "source": "dali_guide.md",
        "title": "2.5 大理180度海景网红打卡地",
        "text": "适合看日落拍照",
        "destination": "大理",
    }
    query = "大理 自然风景 拍照 美食 轻松 日落 洱海 打卡 景点"
    food_score = retriever._score_chunk_for_rerank(query, dict(food), destination="大理")
    spot_score = retriever._score_chunk_for_rerank(query, dict(spot), destination="大理")
    assert spot_score > food_score


def test_rule_rerank_demotes_food_tier_on_couple_island_query() -> None:
    food = {
        "source": "xiamen_guide.md",
        "title": "中档特色（人均 50-150 元）",
        "text": "闽南小吃",
        "destination": "厦门",
    }
    spot = {
        "source": "xiamen_guide.md",
        "title": "2.2 日光岩",
        "text": "鼓浪屿景点",
        "destination": "厦门",
    }
    query = "厦门 海岛 文艺 美食 轻松 鼓浪屿 日光岩 餐饮 人均"
    food_score = retriever._score_chunk_for_rerank(query, dict(food), destination="厦门")
    spot_score = retriever._score_chunk_for_rerank(query, dict(spot), destination="厦门")
    assert spot_score > food_score


def test_rule_rerank_does_not_boost_trip_ref_on_architecture_query() -> None:
    trip = {
        "source": "xiamen_guide.md",
        "title": "5. 经典三日行程参考",
        "text": "厦门三日游",
        "destination": "厦门",
    }
    temple = {
        "source": "xiamen_guide.md",
        "title": "2.3 南普陀寺",
        "text": "历史建筑与寺庙",
        "destination": "厦门",
    }
    query = "厦门 文化 建筑 历史 适中 景点"
    trip_score = retriever._score_chunk_for_rerank(query, dict(trip), destination="厦门")
    temple_score = retriever._score_chunk_for_rerank(
        query, dict(temple), destination="厦门"
    )
    assert temple_score > trip_score


def test_build_rerank_query_applies_prefix(monkeypatch) -> None:
    monkeypatch.setattr(
        retriever,
        "RERANK_QUERY_PREFIX",
        "旅行攻略检索 优先具体景点",
    )
    assert retriever._build_rerank_query("大理 美食").startswith("旅行攻略检索")


def test_gold_prefers_expected_titles_over_keyword_or() -> None:
    case = {
        "expected_titles": ["经济实惠（人均 30 元以下）"],
        "expected_title_keywords": ["行程", "古城"],
    }
    assert _has_strict_gold(case)
    assert _chunk_matches_gold(
        {"source": "dali_guide.md", "title": "经济实惠（人均 30 元以下）"},
        case,
    )
    # 严格金标存在时，仅 keyword 命中不算
    assert not _chunk_matches_gold(
        {"source": "dali_guide.md", "title": "经典三日行程参考"},
        case,
    )


def test_gold_falls_back_to_legacy_keywords() -> None:
    case = {"expected_title_keywords": ["洱海", "行程"]}
    assert not _has_strict_gold(case)
    assert _chunk_matches_gold(
        {"source": "dali_guide.md", "title": "洱海边骑行"},
        case,
    )
