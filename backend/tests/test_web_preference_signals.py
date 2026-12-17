from pathlib import Path
import sys

CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.place_candidate_service import (  # noqa: E402
    CityCandidatePool,
    PlaceCandidate,
    PlaceCandidateCategory,
)
from app.services.trip_preference import place_preference_score  # noqa: E402
from app.services.trip_preference import resolve_preference_constraints  # noqa: E402
from app.services.web_preference_signals import (  # noqa: E402
    active_evidence_themes,
    build_preference_web_queries,
    collect_web_preference_signals,
    enrich_pool_with_web_preference_signals,
    lookup_web_scores,
    lookup_web_theme_scores,
    score_with_web_themes,
    snippet_preference_scores,
)


def test_snippet_scores_detect_viral_and_local() -> None:
    viral, local = snippet_preference_scores("天津网红打卡点排队两小时，出片必去")
    assert viral >= 0.6
    assert local == 0.0
    viral2, local2 = snippet_preference_scores("本地人推荐的小众老字号，非网红人少")
    assert local2 >= 0.5


def test_collect_signals_from_search_results() -> None:
    signals = collect_web_preference_signals(
        destination="天津",
        search_results=[
            {
                "title": "天津网红景点：五大道打卡攻略",
                "url": "https://example.test/1",
                "snippet": "五大道成为网红打卡地，周末排队出片",
            },
            {
                "title": "天津本地人爱去的古文化街老字号",
                "url": "https://example.test/2",
                "snippet": "本地人推荐古文化街小众小吃，地道不网红",
            },
        ],
    )
    assert signals
    viral, _ = lookup_web_scores(name="五大道", web_signals=signals)
    assert viral > 0
    _viral2, local = lookup_web_scores(name="古文化街", web_signals=signals)
    assert local > 0


def test_active_themes_cover_more_than_viral() -> None:
    constraints = resolve_preference_constraints(
        "亲子游，要当地特色菜，尽量人少清静",
        day_count=3,
    )
    themes = active_evidence_themes(
        constraints=constraints,
        special_notes="亲子游，要当地特色菜，尽量人少清静",
    )
    theme_ids = {theme.theme_id for theme in themes}
    assert "family" in theme_ids
    assert "local_food" in theme_ids
    assert "quiet" in theme_ids
    delta = score_with_web_themes(
        category="spot",
        active_themes=themes,
        theme_scores={"family": 0.8, "quiet": 0.6, "avoid_viral": 0.9},
    )
    # family/quiet 加分；avoid_viral 未激活故不扣
    assert delta > 0


def test_place_score_uses_web_viral_when_avoiding() -> None:
    notes = "避开网红店和网红景点，要当地特色菜"
    viral_score = place_preference_score(
        name="某海滩",
        category="spot",
        special_notes=notes,
        web_viral_score=0.9,
    )
    local_score = place_preference_score(
        name="某海滩",
        category="spot",
        special_notes=notes,
        web_viral_score=0.0,
        web_local_score=0.8,
    )
    assert local_score > viral_score


def test_enrich_pool_attaches_signals(monkeypatch) -> None:
    pool = CityCandidatePool(
        city="天津",
        adcode="120000",
        candidates={
            PlaceCandidateCategory.SPOT: [
                PlaceCandidate(
                    poi_id="spot_1",
                    name="五大道",
                    category=PlaceCandidateCategory.SPOT,
                    address="和平区",
                    city="天津市",
                    district="和平区",
                    type_name="风景名胜",
                    latitude=39.1,
                    longitude=117.2,
                    image_url=None,
                )
            ],
            PlaceCandidateCategory.MEAL: [],
            PlaceCandidateCategory.HOTEL: [],
        },
        minimum_counts={PlaceCandidateCategory.SPOT: 1},
    )

    def fake_search(*, query: str, max_results: int = 6):
        return [
            {
                "title": "天津网红打卡：五大道",
                "url": "https://example.test/wudaodao",
                "snippet": "五大道网红景点排队打卡",
            }
        ]

    monkeypatch.setattr(
        "app.services.web_preference_signals.search_web",
        fake_search,
        raising=False,
    )
    monkeypatch.setattr(
        "app.agents.tools.web_search_tool.search_web",
        fake_search,
    )

    added = enrich_pool_with_web_preference_signals(
        pool,
        destination="天津",
        special_notes="避开网红景点",
    )
    assert added > 0
    assert "spot_1" in pool.web_signals
    viral, _ = lookup_web_scores(
        name="五大道", poi_id="spot_1", web_signals=pool.web_signals
    )
    assert viral > 0
    themes = lookup_web_theme_scores(
        name="五大道", poi_id="spot_1", web_signals=pool.web_signals
    )
    assert themes.get("avoid_viral", 0) > 0
    assert build_preference_web_queries(
        "天津", avoid_viral=True, local_food=False
    )
