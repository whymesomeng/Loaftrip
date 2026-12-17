"""联网搜索工具：为行程规划补充公开网络信息。"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import (
    REDIS_WEB_SEARCH_TTL_SECONDS,
    WEB_SEARCH_API_KEY,
    WEB_SEARCH_BASE_URL,
    WEB_SEARCH_ENABLED,
    WEB_SEARCH_MAX_RESULTS,
    WEB_SEARCH_PROVIDER,
    WEB_SEARCH_TIMEOUT_SECONDS,
)
from app.services.cache_service import get_cached_json, set_cached_json


logger = logging.getLogger(__name__)


def build_web_search_query(
    destination: str,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
    dietary_preferences: list[str] | None = None,
) -> str:
    """构造面向旅游攻略场景的联网检索 query（接入共用意图加权）。"""
    from app.services.travel_intent import resolve_travel_intent

    intent = resolve_travel_intent(
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
        dietary_preferences=dietary_preferences,
    )
    notes = (special_notes or "").strip()
    avoid_viral = any(
        token in notes for token in ("网红", "避雷", "少打卡", "不要网红")
    )
    parts = [destination.strip(), "旅游攻略"]
    # 按意图决定默认检索焦点，避免所有动态城都只搜「景点推荐」
    if intent.primary_id == "food":
        parts.append("美食推荐")
    elif intent.primary_id == "family":
        parts.append("亲子游玩")
    elif intent.primary_id == "culture":
        parts.append("人文古迹")
    else:
        parts.append("景点推荐")
    for term in intent.web_boost:
        # 用户要避网红时，不要再用「打卡」把检索推向网红清单
        if avoid_viral and term in {"打卡", "出片", "必去"}:
            continue
        parts.append(term)
    if avoid_viral:
        parts.extend(["小众", "本地人推荐", "非网红", "避雷网红店"])
    if preferences:
        parts.extend(item.strip() for item in preferences if item and item.strip())
    if pace:
        parts.append(pace.strip())
    if notes:
        parts.append(notes[:80])
    # 去重保序
    deduped: list[str] = []
    for part in parts:
        if part and part not in deduped:
            deduped.append(part)
    return " ".join(deduped)


def _normalize_results(raw_items: list[dict[str, Any]], limit: int) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for item in raw_items:
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or item.get("link") or "").strip()
        snippet = str(
            item.get("snippet")
            or item.get("content")
            or item.get("description")
            or item.get("summary")
            or ""
        ).strip()
        if not title and not snippet:
            continue
        if url and url in seen_urls:
            continue
        if url:
            seen_urls.add(url)
        results.append(
            {
                "title": title or "未命名结果",
                "url": url,
                "snippet": snippet,
            }
        )
        if len(results) >= limit:
            break
    return results


def _search_tavily(query: str, max_results: int) -> list[dict[str, str]]:
    if not WEB_SEARCH_API_KEY:
        logger.warning("web_search tavily skipped: missing WEB_SEARCH_API_KEY")
        return []
    endpoint = (WEB_SEARCH_BASE_URL or "https://api.tavily.com").rstrip("/") + "/search"
    payload = {
        "api_key": WEB_SEARCH_API_KEY,
        "query": query,
        "max_results": max_results,
        "search_depth": "basic",
        "include_answer": False,
    }
    with httpx.Client(timeout=WEB_SEARCH_TIMEOUT_SECONDS) as client:
        response = client.post(endpoint, json=payload)
    if response.status_code != 200:
        logger.warning(
            "web_search tavily failed: status=%s body=%s",
            response.status_code,
            response.text[:300],
        )
        return []
    data = response.json()
    return _normalize_results(list(data.get("results") or []), max_results)


def _search_bocha(query: str, max_results: int) -> list[dict[str, str]]:
    if not WEB_SEARCH_API_KEY:
        logger.warning("web_search bocha skipped: missing WEB_SEARCH_API_KEY")
        return []
    endpoint = (WEB_SEARCH_BASE_URL or "https://api.bochaai.com").rstrip("/") + "/v1/web-search"
    headers = {
        "Authorization": f"Bearer {WEB_SEARCH_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "query": query,
        "count": max_results,
        "summary": True,
        "freshness": "oneYear",
    }
    with httpx.Client(timeout=WEB_SEARCH_TIMEOUT_SECONDS) as client:
        response = client.post(endpoint, json=payload, headers=headers)
    if response.status_code != 200:
        logger.warning(
            "web_search bocha failed: status=%s body=%s",
            response.status_code,
            response.text[:300],
        )
        return []
    data = response.json()
    web_pages = (
        (data.get("data") or {}).get("webPages")
        or data.get("webPages")
        or {}
    )
    items = web_pages.get("value") if isinstance(web_pages, dict) else web_pages
    normalized_items: list[dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        normalized_items.append(
            {
                "title": item.get("name") or item.get("title"),
                "url": item.get("url") or item.get("displayUrl"),
                "snippet": item.get("summary") or item.get("snippet") or item.get("description"),
            }
        )
    return _normalize_results(normalized_items, max_results)


def _search_serper(query: str, max_results: int) -> list[dict[str, str]]:
    if not WEB_SEARCH_API_KEY:
        logger.warning("web_search serper skipped: missing WEB_SEARCH_API_KEY")
        return []
    endpoint = (WEB_SEARCH_BASE_URL or "https://google.serper.dev").rstrip("/") + "/search"
    headers = {
        "X-API-KEY": WEB_SEARCH_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {"q": query, "num": max_results, "gl": "cn", "hl": "zh-cn"}
    with httpx.Client(timeout=WEB_SEARCH_TIMEOUT_SECONDS) as client:
        response = client.post(endpoint, json=payload, headers=headers)
    if response.status_code != 200:
        logger.warning(
            "web_search serper failed: status=%s body=%s",
            response.status_code,
            response.text[:300],
        )
        return []
    data = response.json()
    return _normalize_results(list(data.get("organic") or []), max_results)


def _search_duckduckgo(query: str, max_results: int) -> list[dict[str, str]]:
    try:
        from ddgs import DDGS
    except ImportError:
        try:
            from duckduckgo_search import DDGS  # type: ignore
        except ImportError:
            logger.warning(
                "web_search duckduckgo unavailable: install ddgs or set WEB_SEARCH_PROVIDER "
                "to tavily/bocha/serper with WEB_SEARCH_API_KEY"
            )
            return []

    try:
        with DDGS() as ddgs:
            raw_items = list(
                ddgs.text(query, region="cn-zh", max_results=max_results)
            )
    except Exception as exc:
        logger.warning("web_search duckduckgo failed: %s", exc)
        return []

    normalized_items: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        normalized_items.append(
            {
                "title": item.get("title"),
                "url": item.get("href") or item.get("link"),
                "snippet": item.get("body") or item.get("snippet"),
            }
        )
    return _normalize_results(normalized_items, max_results)


def search_web(
    query: str,
    max_results: int | None = None,
) -> list[dict[str, str]]:
    """执行联网搜索，返回 [{title, url, snippet}]。失败时返回空列表。"""
    if not WEB_SEARCH_ENABLED:
        return []
    cleaned_query = " ".join(query.strip().split())
    if not cleaned_query:
        return []

    limit = max_results or WEB_SEARCH_MAX_RESULTS
    cache_key = f"web_search:{WEB_SEARCH_PROVIDER}:{cleaned_query}:{limit}"
    cached = get_cached_json(cache_key)
    if isinstance(cached, list):
        logger.info("web_search cache hit: query=%s", cleaned_query)
        return [
            {
                "title": str(item.get("title") or ""),
                "url": str(item.get("url") or ""),
                "snippet": str(item.get("snippet") or ""),
            }
            for item in cached
            if isinstance(item, dict)
        ][:limit]

    provider = WEB_SEARCH_PROVIDER or "duckduckgo"
    try:
        if provider == "tavily":
            results = _search_tavily(cleaned_query, limit)
        elif provider == "bocha":
            results = _search_bocha(cleaned_query, limit)
        elif provider == "serper":
            results = _search_serper(cleaned_query, limit)
        else:
            results = _search_duckduckgo(cleaned_query, limit)
    except Exception as exc:
        logger.warning("web_search failed: provider=%s error=%s", provider, exc)
        return []

    print(f"[web_search] provider={provider} query={cleaned_query} results={len(results)}")
    if results:
        set_cached_json(cache_key, results, expire_seconds=REDIS_WEB_SEARCH_TTL_SECONDS)
    return results


def format_web_results_as_contexts(results: list[dict[str, str]]) -> list[str]:
    """把搜索结果格式化成可直接注入 prompt 的上下文片段。"""
    contexts: list[str] = []
    for item in results:
        title = item.get("title") or "未命名结果"
        url = item.get("url") or ""
        snippet = item.get("snippet") or ""
        header = f"[网络来源: {title}"
        if url:
            header += f" | {url}"
        header += "]"
        body = snippet or "（无摘要）"
        contexts.append(f"{header}\n{body}")
    return contexts


def get_travel_web_context(
    destination: str,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
    max_results: int | None = None,
) -> list[str]:
    """按旅行规划语义检索网络信息，返回可注入 prompt 的上下文列表。"""
    query = build_web_search_query(
        destination=destination,
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
    )
    results = search_web(query=query, max_results=max_results)
    return format_web_results_as_contexts(results)
