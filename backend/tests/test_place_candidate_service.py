from pathlib import Path
import sys

import pytest


CURRENT_FILE = Path(__file__).resolve()
BACKEND_DIR = CURRENT_FILE.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import app.services.map_service as map_service  # noqa: E402
import app.services.place_candidate_service as candidate_service  # noqa: E402
from app.services.place_candidate_service import PlaceCandidateCategory  # noqa: E402


def build_place(
    poi_id: str,
    name: str,
    cityname: str = "上海市",
    adcode: str = "310101",
    latitude: float | None = 31.23,
    longitude: float | None = 121.47,
) -> dict[str, object]:
    return {
        "poi_id": poi_id,
        "name": name,
        "address": "测试地址",
        "cityname": cityname,
        "adname": "黄浦区",
        "adcode": adcode,
        "type": "测试类型",
        "latitude": latitude,
        "longitude": longitude,
        "image_url": None,
    }


def test_collect_city_candidate_pool_queries_three_strict_categories(monkeypatch) -> None:
    """候选池应按行政区严格查询景点、餐饮和住宿三类 POI。"""
    captured_calls: list[dict[str, object]] = []
    monkeypatch.setattr(candidate_service, "PLANNER_INTENT_EXPAND_MAX_KEYWORDS", 0, raising=False)
    import app.config as app_config

    monkeypatch.setattr(app_config, "PLANNER_INTENT_EXPAND_MAX_KEYWORDS", 0)

    def fake_search_places(**kwargs):
        captured_calls.append(kwargs)
        return [build_place(f"id-{len(captured_calls)}", str(kwargs["keyword"]))]

    monkeypatch.setattr(candidate_service, "search_places", fake_search_places)

    pool = candidate_service.collect_city_candidate_pool(
        city="上海",
        adcode="310000",
        minimum_counts={
            PlaceCandidateCategory.SPOT: 1,
            PlaceCandidateCategory.MEAL: 1,
            PlaceCandidateCategory.HOTEL: 1,
        },
    )

    expected_calls = [
        {
            "keyword": "景点",
            "city": "310000",
            "page_size": 25,
            "types": "风景名胜",
            "city_limit": True,
        },
        {
            "keyword": "美食",
            "city": "310000",
            "page_size": 25,
            "types": "餐饮服务",
            "city_limit": True,
        },
        {
            "keyword": "酒店",
            "city": "310000",
            "page_size": 25,
            "types": "住宿服务",
            "city_limit": True,
        },
    ]
    assert sorted(captured_calls, key=lambda item: str(item["keyword"])) == sorted(
        expected_calls, key=lambda item: str(item["keyword"])
    )
    assert pool.meets_minimum is True


def test_candidate_pool_filters_cross_city_missing_coordinates_and_duplicates(monkeypatch) -> None:
    """跨城、无坐标和重复 POI 不能进入动态候选池。"""
    raw_places = [
        build_place("valid-1", "上海测试地点"),
        build_place(
            "cross-city",
            "杭州测试地点",
            cityname="杭州市",
            adcode="330106",
        ),
        build_place("missing-location", "无坐标地点", latitude=None),
        build_place("valid-1", "重复地点"),
    ]
    monkeypatch.setattr(
        candidate_service,
        "search_places",
        lambda **_kwargs: raw_places,
    )

    pool = candidate_service.collect_city_candidate_pool(
        city="上海",
        adcode="310000",
        minimum_counts={
            PlaceCandidateCategory.SPOT: 1,
            PlaceCandidateCategory.MEAL: 1,
            PlaceCandidateCategory.HOTEL: 1,
        },
    )

    for category in PlaceCandidateCategory:
        candidates = pool.candidates_for(category)
        assert [candidate.poi_id for candidate in candidates] == ["valid-1"]
    assert pool.meets_minimum is True


def test_candidate_pool_reports_category_shortages(monkeypatch) -> None:
    """任一类别不足时，候选池必须明确给出缺口。"""
    monkeypatch.setattr(
        candidate_service,
        "search_places",
        lambda **kwargs: (
            [build_place("spot-1", "上海景点")]
            if kwargs["types"] == "风景名胜"
            else []
        ),
    )

    pool = candidate_service.collect_city_candidate_pool(
        city="上海",
        minimum_counts={
            PlaceCandidateCategory.SPOT: 1,
            PlaceCandidateCategory.MEAL: 1,
            PlaceCandidateCategory.HOTEL: 1,
        },
    )

    assert pool.meets_minimum is False
    assert pool.shortages == {
        PlaceCandidateCategory.MEAL: 1,
        PlaceCandidateCategory.HOTEL: 1,
    }


def test_candidate_pool_accepts_district_pois_by_adcode(monkeypatch) -> None:
    """区县级旅游城市应按 adcode 接受 POI，而不是被上级 cityname 误过滤。"""
    raw_places = [
        build_place(
            "dunhuang-1",
            "敦煌测试地点",
            cityname="酒泉市",
            adcode="620982",
        ),
        build_place(
            "jiuquan-1",
            "酒泉其他区县地点",
            cityname="酒泉市",
            adcode="620902",
        ),
    ]
    monkeypatch.setattr(
        candidate_service,
        "search_places",
        lambda **_kwargs: raw_places,
    )

    pool = candidate_service.collect_city_candidate_pool(
        city="敦煌",
        adcode="620982",
        administrative_level="district",
        minimum_counts={category: 1 for category in PlaceCandidateCategory},
    )

    for category in PlaceCandidateCategory:
        assert [
            candidate.poi_id
            for candidate in pool.candidates_for(category)
        ] == ["dunhuang-1"]
    assert pool.meets_minimum is True


def test_resolve_rejects_residential_and_unrelated_names(monkeypatch) -> None:
    """resolve 应丢掉住宅类错配和名称无关结果。"""
    from app.services.place_candidate_service import CityCandidatePool, PlaceCandidate

    pool = CityCandidatePool(city="重庆", adcode="500000")
    calls: list[dict[str, object]] = []

    def fake_search_places(**kwargs):
        calls.append(kwargs)
        keyword = str(kwargs["keyword"])
        if "解放碑" in keyword:
            return [
                {
                    "poi_id": "bad-home",
                    "name": "解放碑181",
                    "address": "渝中区",
                    "cityname": "重庆市",
                    "adname": "渝中区",
                    "adcode": "500103",
                    "type": "商务住宅;住宅区;住宅小区|风景名胜;风景名胜相关;旅游景点",
                    "latitude": 29.55,
                    "longitude": 106.57,
                    "image_url": None,
                },
                {
                    "poi_id": "good-street",
                    "name": "解放碑步行街",
                    "address": "渝中区民权路",
                    "cityname": "重庆市",
                    "adname": "渝中区",
                    "adcode": "500103",
                    "type": "风景名胜;风景名胜相关;旅游景点",
                    "latitude": 29.556,
                    "longitude": 106.577,
                    "image_url": None,
                },
            ]
        return [
            {
                "poi_id": "wrong-ciqikou",
                "name": "磁器口古镇",
                "address": "沙坪坝区",
                "cityname": "重庆市",
                "adname": "沙坪坝区",
                "adcode": "500106",
                "type": "风景名胜;风景名胜;国家级景点",
                "latitude": 29.58,
                "longitude": 106.45,
                "image_url": None,
            },
            {
                "poi_id": "good-museum",
                "name": "重庆中国三峡博物馆",
                "address": "渝中区人民路236号",
                "cityname": "重庆市",
                "adname": "渝中区",
                "adcode": "500103",
                "type": "科教文化服务;博物馆;博物馆",
                "latitude": 29.56,
                "longitude": 106.55,
                "image_url": None,
            },
        ]

    monkeypatch.setattr(candidate_service, "search_places", fake_search_places)

    street = candidate_service.resolve_place_into_pool(
        pool=pool,
        place_name="解放碑步行街",
        category=PlaceCandidateCategory.SPOT,
    )
    museum = candidate_service.resolve_place_into_pool(
        pool=pool,
        place_name="三峡博物馆",
        category=PlaceCandidateCategory.SPOT,
    )

    assert street is not None
    assert street.poi_id == "good-street"
    assert museum is not None
    assert museum.poi_id == "good-museum"
    assert isinstance(street, PlaceCandidate)


def test_name_relevance_score_filters_drift() -> None:
    assert candidate_service._name_relevance_score("三峡博物馆", "重庆中国三峡博物馆") >= 80
    assert candidate_service._name_relevance_score("三峡博物馆", "磁器口古镇") < 40
    assert candidate_service._name_relevance_score("解放碑步行街", "解放碑181") >= 40


def test_map_search_places_sends_types_and_city_limit(monkeypatch) -> None:
    """地图适配层必须把分类和城市强限制传给高德 v3 接口。"""
    captured: dict[str, object] = {}
    monkeypatch.setattr(map_service, "get_cached_json", lambda _key: None)
    monkeypatch.setattr(map_service, "set_cached_json", lambda *_args, **_kwargs: None)

    def fake_request(path: str, params: dict[str, object]) -> dict[str, object]:
        captured["path"] = path
        captured["params"] = params
        return {"pois": []}

    monkeypatch.setattr(map_service, "_request_amap", fake_request)

    assert map_service.search_places(
        keyword="景点",
        city="310000",
        page_size=25,
        types="风景名胜",
        city_limit=True,
    ) == []
    assert captured["path"] == "/place/text"
    assert captured["params"] == {
        "keywords": "景点",
        "city": "310000",
        "offset": 25,
        "page": 1,
        "extensions": "all",
        "types": "风景名胜",
        "citylimit": "true",
    }


def test_candidate_pool_wraps_map_failure(monkeypatch) -> None:
    """地图故障应转换为候选采集故障，供 API 返回独立 503。"""
    monkeypatch.setattr(
        candidate_service,
        "search_places",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("高德服务不可用")),
    )

    with pytest.raises(
        candidate_service.CandidateCollectionUnavailableError,
        match="暂时无法获取“上海”的景点候选",
    ) as exc_info:
        candidate_service.collect_city_candidate_pool(city="上海")

    assert exc_info.value.reason == "map_service_unavailable"
    assert exc_info.value.category == "spot"


def test_candidate_pool_preserves_safe_amap_reason(monkeypatch) -> None:
    """候选采集错误应保留脱敏 infocode 和失败类别。"""
    monkeypatch.setattr(
        candidate_service,
        "search_places",
        lambda **_kwargs: (_ for _ in ()).throw(
            map_service.AmapServiceError(
                "高德地图接口调用失败：访问已超出日访问量",
                reason="10003",
            )
        ),
    )

    with pytest.raises(
        candidate_service.CandidateCollectionUnavailableError,
    ) as exc_info:
        candidate_service.collect_city_candidate_pool(city="杭州")

    assert exc_info.value.reason == "10003"
    assert exc_info.value.category == "spot"


def test_request_amap_raises_sanitized_business_error(monkeypatch) -> None:
    """高德业务错误应保留 infocode，但错误文本不得包含 API Key。"""

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, str]:
            return {
                "status": "0",
                "info": "访问已超出日访问量",
                "infocode": "10003",
            }

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def get(self, *_args, **_kwargs) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(map_service, "AMAP_API_KEY", "sensitive-test-key")
    monkeypatch.setattr(map_service, "_build_client", lambda: FakeClient())

    with pytest.raises(map_service.AmapServiceError) as exc_info:
        map_service._request_amap("/config/district", {"keywords": "杭州"})

    assert exc_info.value.reason == "10003"
    assert "sensitive-test-key" not in str(exc_info.value)


def test_request_amap_rejects_non_object_response(monkeypatch) -> None:
    """合法 JSON 的根节点若不是对象，也应归一为可诊断的地图错误。"""

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> list[object]:
            return []

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def get(self, *_args, **_kwargs) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(map_service, "AMAP_API_KEY", "sensitive-test-key")
    monkeypatch.setattr(map_service, "_build_client", lambda: FakeClient())

    with pytest.raises(map_service.AmapServiceError) as exc_info:
        map_service._request_amap("/config/district", {"keywords": "杭州"})

    assert exc_info.value.reason == "invalid_response"
    assert "sensitive-test-key" not in str(exc_info.value)
