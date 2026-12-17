import hashlib
import json
import logging
import re

import httpx

from app.config import (
    REDIS_RAG_TTL_SECONDS,
    REDIS_RERANK_TTL_SECONDS,
    RERANK_API_KEY,
    RERANK_API_URL,
    RERANK_FUSION_ALPHA,
    RERANK_FUSION_ENABLED,
    RERANK_INSTRUCT,
    RERANK_MODEL,
    RERANK_QUERY_PREFIX,
    RERANK_USE_INSTRUCT,
)
from app.rag.vector_db import search_guide_chunks_with_usage
from app.services.cache_service import get_cached_json, set_cached_json


logger = logging.getLogger(__name__)


def _normalize_cache_text(value: str) -> str:
    """把检索 query 做简单标准化，避免大小写和空格造成重复 key。"""
    return " ".join(value.strip().lower().split())


def _extract_query_keywords(query: str) -> list[str]:
    """从 query 中切出用于轻量重排序的关键词。"""
    raw_parts = re.split(r"[\s,，。；;、]+", query)
    return [part.strip() for part in raw_parts if part.strip()]


def _contains_any(text: str, keywords: list[str]) -> bool:
    return any(keyword in text for keyword in keywords)


def _score_chunk_for_rerank(
    query: str,
    chunk: dict[str, str],
    destination: str | None = None,
) -> int:
    """根据 query 关键词对召回片段做轻量打分。"""
    title = chunk.get("title", "")
    text = chunk.get("text", "")
    source = chunk.get("source", "")
    combined_text = f"{title}\n{text}"
    reasons: list[str] = []

    score = 0
    for keyword in _extract_query_keywords(query):
        if keyword in title:
            score += 3
            reasons.append(f"title+3:{keyword}")
        if keyword in text:
            score += 1
            reasons.append(f"text+1:{keyword}")

    # 文档开头通常是低信息量噪声片段。
    if title == "文档开头":
        score -= 8
        reasons.append("noise-8:文档开头")

    query_blob = query or ""
    # 仅海滩/度假/骑行等玩法向查询抬升「经典行程参考」；
    # 不要用泛词「景点/自然」——rewrite 几乎总会带上，会误伤建筑/文化类 Top1。
    resort_play_query = _contains_any(
        query_blob,
        ["海滩", "沙滩", "海景", "度假", "放松", "骑行", "泡沙滩", "看海"],
    )
    spot_signal_query = _contains_any(
        query_blob,
        [
            "日落",
            "拍照",
            "摄影",
            "海滩",
            "沙滩",
            "海景",
            "度假",
            "古镇",
            "公园",
            "骑行",
            "建筑",
            "古迹",
            "自然风景",
            "海岛",
            "文艺",
            "打卡",
            "休闲",
            "文化",
            "慢生活",
            "鼓浪屿",
            "宽窄巷子",
        ],
    )
    food_signal_query = _contains_any(
        query_blob, ["美食", "小吃", "餐饮", "预算", "海鲜", "火锅", "人均"]
    )
    hotel_primary_query = _contains_any(
        query_blob, ["住宿", "酒店", "民宿"]
    ) and not resort_play_query and not spot_signal_query

    # 行程类片段更适合承接"景点 / 行程 / 推荐"类请求。
    if "行程" in title and "行程参考" not in title:
        score += 4
        reasons.append("domain+4:行程标题")

    # "经典行程参考"：默认降权；海滩/度假玩法查询需要它承接安排。
    if "行程参考" in title:
        if resort_play_query and not hotel_primary_query:
            score += 3
            reasons.append("domain+3:度假场景行程参考")
        else:
            score -= 4
            reasons.append("domain-4:行程参考降权")

    # "目的地简介"内容过于泛化，对具体查询（美食、亲子等）不是最优候选。
    if "目的地简介" in title:
        score -= 2
        reasons.append("domain-2:目的地简介降权")

    # 住宿档标题：玩法向查询里容易抢 Top1；海滩/度假场景再加重降权（酒店细节走地图 POI）。
    if _contains_any(title, ["经济型", "舒适型", "高端型", "元/晚"]) and not hotel_primary_query:
        penalty = 8 if resort_play_query else 5
        score -= penalty
        reasons.append(f"domain-{penalty}:住宿档弱相关")

    # 人均餐饮档：玩法/休闲信号强时降权，避免抢日落/海岛/慢游类 Top1。
    # 不用「文化/打卡/地标名」触发，以免纯美食探店 query 被误伤。
    play_over_food_query = _contains_any(
        query_blob,
        [
            "日落",
            "拍照",
            "摄影",
            "海滩",
            "沙滩",
            "海景",
            "度假",
            "放松",
            "古镇",
            "公园",
            "骑行",
            "建筑",
            "自然风景",
            "海岛",
            "文艺",
            "休闲",
            "慢生活",
        ],
    )
    food_tier_title = _contains_any(
        title, ["人均", "经济实惠", "中档特色", "高端体验"]
    ) and ("元/晚" not in title)
    if food_tier_title and play_over_food_query and food_signal_query:
        score -= 7
        reasons.append("domain-7:混合意图餐饮档降权")
    elif food_tier_title and play_over_food_query and not food_signal_query:
        score -= 5
        reasons.append("domain-5:玩法查询餐饮档降权")

    # 查询明确要古镇/公园/海滩时，标题命中则加分（缓解宽窄巷子等压过黄龙溪）。
    if "古镇" in query_blob and "古镇" in title:
        score += 6
        reasons.append("domain+6:古镇标题")
    if (
        "古镇" in query_blob
        and _contains_any(title, ["巷子", "街区"])
        and "古镇" not in title
    ):
        score -= 3
        reasons.append("domain-3:非古镇街区降权")
    if "公园" in query_blob and "公园" in title:
        score += 4
        reasons.append("domain+4:公园标题")
    if _contains_any(query_blob, ["古城", "文化", "白族"]) and "古城" in title:
        score += 4
        reasons.append("domain+4:古城标题")
    if "崇圣" in query_blob and "崇圣" in title:
        score += 5
        reasons.append("domain+5:崇圣标题")
    if _contains_any(query_blob, ["海滩", "沙滩", "海景"]) and _contains_any(
        title, ["海", "沙滩", "海滩", "湾", "岛"]
    ):
        score += 3
        reasons.append("domain+3:海景标题")

    # 餐饮/预算类片段在"日落/拍照/轻松"这类主目标下通常不是最优候选。
    if _contains_any(title, ["餐饮", "预算"]) and not _contains_any(
        combined_text,
        ["日落", "傍晚", "拍照", "摄影", "出片", "洱海", "双廊", "慢节奏"],
    ):
        score -= 3
        reasons.append("domain-3:餐饮预算弱相关")

    # 目的地不匹配降权：优先使用 Chunk 元数据，兼容旧 Chunk 时才退回文本判断。
    if destination:
        chunk_destination = chunk.get("destination", "")
        if chunk_destination and chunk_destination != destination:
            score -= 5
            reasons.append(f"dest-5:metadata={chunk_destination}")
        elif not chunk_destination:
            chunk_lower = f"{source} {title} {text}".lower()
            if destination.lower() not in chunk_lower:
                score -= 5
                reasons.append(f"dest-5:缺失元数据且非{destination}片段")

    chunk["rerank_reasons"] = reasons
    return score


_NOISE_TITLES = {"文档开头"}


def _extract_rerank_token_usage(response_data: dict) -> tuple[dict[str, int], bool]:
    """只读取接口返回的官方 usage；没有 usage 时不做本地估算。"""
    usage = response_data.get("usage") or response_data.get("output", {}).get("usage") or {}
    prompt_tokens = (
        usage.get("prompt_tokens")
        or usage.get("input_tokens")
        or usage.get("input_token_count")
        or 0
    )
    completion_tokens = (
        usage.get("completion_tokens")
        or usage.get("output_tokens")
        or usage.get("output_token_count")
        or 0
    )
    total_tokens = usage.get("total_tokens") or usage.get("total_token_count") or 0

    if not prompt_tokens and not completion_tokens and total_tokens:
        prompt_tokens = total_tokens

    if prompt_tokens or completion_tokens:
        return {
            "prompt_tokens": int(prompt_tokens),
            "completion_tokens": int(completion_tokens),
        }, True

    return {
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }, False


def _should_send_instruct() -> bool:
    """按配置决定是否传 instruct（DashScope 等支持；OpenRouter 通常忽略/不支持）。"""
    mode = RERANK_USE_INSTRUCT
    if mode in {"never", "0", "false", "off"}:
        return False
    if mode in {"always", "1", "true", "on"}:
        return True
    # auto
    return "dashscope" in (RERANK_API_URL or "").lower()


def _build_rerank_query(query: str) -> str:
    """无 instruct 时用 query 前缀补旅行场景偏置；有前缀则始终可叠加。"""
    prefix = (RERANK_QUERY_PREFIX or "").strip()
    if not prefix:
        return query
    return f"{prefix} | {query}"


def _normalize_score_list(scores: list[float]) -> list[float]:
    if not scores:
        return []
    lo = min(scores)
    hi = max(scores)
    if hi - lo < 1e-9:
        return [0.5 for _ in scores]
    return [(value - lo) / (hi - lo) for value in scores]


def _fusion_alpha(api_scores: list[float]) -> float:
    """API 分数过平（弱模型常见）时降低 α，让规则先验更有话语权。"""
    alpha = max(0.0, min(1.0, RERANK_FUSION_ALPHA))
    if len(api_scores) < 2:
        return alpha
    spread = max(api_scores) - min(api_scores)
    if spread < 0.05:
        return min(alpha, 0.45)
    return alpha


def _rerank_with_api(
    query: str,
    chunks: list[dict[str, str]],
    top_k: int,
) -> tuple[list[tuple[float, int]] | None, dict[str, int]]:
    """调用 rerank 模型做语义重排序（兼容火山方舟 / DashScope 等 OpenAI 兼容接口）。返回 (scored, token_usage)。"""
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}
    if not RERANK_API_KEY or not chunks:
        print("[rerank] skip: missing RERANK_API_KEY or empty chunks")
        return None, empty_usage
    if not RERANK_API_URL:
        print("[rerank] skip: RERANK_API_URL is not configured")
        return None, empty_usage

    # 过滤已知噪声片段，避免浪费 rerank 名额
    filtered = [
        (i, chunk) for i, chunk in enumerate(chunks)
        if chunk.get("title", "") not in _NOISE_TITLES
    ]
    if not filtered:
        print("[rerank] skip: all chunks are noise")
        return None, empty_usage

    original_indices = [i for i, _ in filtered]
    clean_chunks = [chunk for _, chunk in filtered]

    documents = [
        f"{chunk.get('title', '')}\n{chunk.get('text', '')}"
        for chunk in clean_chunks
    ]
    rerank_query = _build_rerank_query(query)
    # 向 API 多要一些结果，便于与规则分在全候选上融合
    top_n = min(max(top_k * 2, len(documents)), len(documents))
    payload: dict = {
        "model": RERANK_MODEL,
        "documents": documents,
        "query": rerank_query,
        "top_n": top_n,
    }
    if _should_send_instruct() and RERANK_INSTRUCT.strip():
        payload["instruct"] = RERANK_INSTRUCT.strip()

    try:
        print(
            f"[rerank] calling {RERANK_MODEL}: query={rerank_query}, "
            f"candidate_count={len(clean_chunks)}, top_n={top_n}, "
            f"instruct={bool(payload.get('instruct'))}"
        )
        with httpx.Client(timeout=30) as client:
            response = client.post(
                RERANK_API_URL,
                json=payload,
                headers={
                    "Authorization": f"Bearer {RERANK_API_KEY}",
                    "Content-Type": "application/json",
                },
            )
            print(f"[rerank] status_code={response.status_code}")
            if response.status_code != 200:
                print(f"[rerank] response preview={response.text[:500]}")
                logger.warning(
                    "rerank HTTP %d: %s",
                    response.status_code,
                    response.text[:500],
                )
                return None, empty_usage
            data = response.json()

        # 只提取接口返回的官方 token usage；没有 usage 时保持 0，不做估算。
        token_usage, has_official_usage = _extract_rerank_token_usage(data)
        usage_source = "api" if has_official_usage else "none"
        print(
            "[rerank] token: "
            f"prompt={token_usage['prompt_tokens']}, "
            f"completion={token_usage['completion_tokens']}, "
            f"source={usage_source}"
        )
        if not has_official_usage:
            print(
                "[rerank] response has no official usage field; "
                "precise token count is unavailable from this response."
            )
        if token_usage["prompt_tokens"] or token_usage["completion_tokens"]:
            logger.info(
                "rerank token: prompt=%d, completion=%d",
                token_usage["prompt_tokens"],
                token_usage["completion_tokens"],
            )

        # 兼容两种响应格式
        results = data.get("output", {}).get("results", []) or data.get("results", [])
        if not results:
            print(
                "[rerank] empty results, "
                f"response preview={json.dumps(data, ensure_ascii=False)[:500]}"
            )
            logger.warning("rerank empty results, response: %s", json.dumps(data, ensure_ascii=False)[:500])
            return None, token_usage

        scored = [
            (float(item.get("relevance_score", 0)), original_indices[int(item.get("index", 0))])
            for item in results
            if int(item.get("index", 0)) < len(original_indices)
        ]
        scored.sort(key=lambda x: x[0], reverse=True)
        print(f"[rerank] success: results={len(scored)}")
        logger.info("rerank: query=%s, results=%d", query, len(scored))
        return scored, token_usage

    except Exception as exc:
        print(f"[rerank] failed: {type(exc).__name__}: {exc}")
        logger.warning("rerank failed: %s, falling back to rule-based", exc)
        return None, empty_usage


def _build_rerank_cache_key(query: str, chunks: list[dict[str, str]]) -> str:
    """根据 query 和 chunk 内容生成 rerank 缓存 key（含 fusion/prefix 版本，避免旧缓存污染）。"""
    normalized_query = _normalize_cache_text(query)
    content_fingerprint = "|".join(
        f"{c.get('source', '')}:{c.get('title', '')}" for c in chunks
    )
    chunks_hash = hashlib.md5(content_fingerprint.encode()).hexdigest()[:12]
    prefix_flag = "1" if (RERANK_QUERY_PREFIX or "").strip() else "0"
    fusion_flag = (
        f"f{RERANK_FUSION_ALPHA:.2f}" if RERANK_FUSION_ENABLED else "f0"
    )
    return f"rerank:v2:{fusion_flag}:p{prefix_flag}:{normalized_query}:{chunks_hash}"


def _rule_rerank_chunks(
    query: str,
    matched_chunks: list[dict[str, str]],
    top_k: int,
    destination: str | None = None,
) -> list[dict[str, str]]:
    scored_chunks: list[tuple[int, int, dict[str, str]]] = []
    for index, chunk in enumerate(matched_chunks):
        enriched_chunk = dict(chunk)
        score = _score_chunk_for_rerank(query, enriched_chunk, destination=destination)
        enriched_chunk["rerank_score"] = score
        scored_chunks.append((score, -index, enriched_chunk))
    scored_chunks.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [chunk for _, _, chunk in scored_chunks[:top_k]]


def _fuse_api_and_rule(
    query: str,
    matched_chunks: list[dict[str, str]],
    api_results: list[tuple[float, int]],
    top_k: int,
    destination: str | None = None,
) -> list[dict[str, str]]:
    """API 语义分 + 规则先验融合；噪声标题禁止占 Top1。"""
    api_score_map = {idx: score for score, idx in api_results}
    rule_scores: list[float] = []
    api_scores: list[float] = []
    enriched_list: list[dict[str, str]] = []

    for index, chunk in enumerate(matched_chunks):
        enriched = dict(chunk)
        rule_score = float(
            _score_chunk_for_rerank(query, enriched, destination=destination)
        )
        api_score = float(api_score_map.get(index, 0.0))
        rule_scores.append(rule_score)
        api_scores.append(api_score)
        enriched["_rule_score"] = rule_score
        enriched["_api_score"] = api_score
        enriched_list.append(enriched)

    alpha = _fusion_alpha(api_scores) if RERANK_FUSION_ENABLED else 1.0
    norm_api = _normalize_score_list(api_scores)
    norm_rule = _normalize_score_list(rule_scores)

    ranked: list[tuple[float, int, dict[str, str]]] = []
    for index, enriched in enumerate(enriched_list):
        if RERANK_FUSION_ENABLED:
            final_score = alpha * norm_api[index] + (1.0 - alpha) * norm_rule[index]
            reasons = [
                f"fusion:{final_score:.4f}",
                f"api:{enriched['_api_score']:.4f}",
                f"rule:{enriched['_rule_score']:.1f}",
                f"alpha:{alpha:.2f}",
            ]
        else:
            final_score = float(enriched["_api_score"])
            reasons = [f"cross-encoder:{final_score:.4f}"]
        # 噪声标题强惩罚，避免挤进 Top1
        if enriched.get("title", "") in _NOISE_TITLES:
            final_score -= 1.0
            reasons.append("hard-noise-penalty")
        enriched["rerank_score"] = round(final_score, 4)
        enriched["rerank_reasons"] = reasons + list(enriched.get("rerank_reasons") or [])
        enriched.pop("_rule_score", None)
        enriched.pop("_api_score", None)
        ranked.append((final_score, -index, enriched))

    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    result = [chunk for _, _, chunk in ranked[:top_k]]
    print(
        f"[rerank] fused ranking: alpha={alpha:.2f}, "
        f"fusion_enabled={RERANK_FUSION_ENABLED}, top1={result[0].get('title') if result else None}"
    )
    return result


def rerank_guide_chunks(
    query: str,
    matched_chunks: list[dict[str, str]],
    top_k: int,
    destination: str | None = None,
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """对召回候选做重排序：API + 规则融合；API 不可用时纯规则。"""
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}

    cache_key = _build_rerank_cache_key(query, matched_chunks)
    cached = get_cached_json(cache_key)
    if cached is not None:
        logger.info("rerank cache hit: query=%s", query)
        reranked: list[dict[str, str]] = []
        for item in cached:
            idx = item["i"]
            if 0 <= idx < len(matched_chunks):
                enriched = dict(matched_chunks[idx])
                enriched["rerank_score"] = item["s"]
                enriched["rerank_reasons"] = list(item.get("r") or ["cache"])
                reranked.append(enriched)
        return reranked[:top_k], empty_usage
    logger.info("rerank cache miss: query=%s", query)

    rerank_api_results, rerank_token_usage = _rerank_with_api(
        query, matched_chunks, top_k
    )
    if rerank_api_results:
        print("[rerank] using API rerank results")
        fused = _fuse_api_and_rule(
            query=query,
            matched_chunks=matched_chunks,
            api_results=rerank_api_results,
            top_k=top_k,
            destination=destination,
        )
        # 缓存融合后的顺序
        index_by_identity = {
            f"{c.get('source', '')}|{c.get('title', '')}": i
            for i, c in enumerate(matched_chunks)
        }
        cache_value = []
        for chunk in fused:
            identity = f"{chunk.get('source', '')}|{chunk.get('title', '')}"
            idx = index_by_identity.get(identity)
            if idx is None:
                continue
            cache_value.append(
                {
                    "i": idx,
                    "s": chunk.get("rerank_score", 0),
                    "r": chunk.get("rerank_reasons") or [],
                }
            )
        set_cached_json(cache_key, cache_value, expire_seconds=REDIS_RERANK_TTL_SECONDS)
        return fused, rerank_token_usage

    print("[rerank] API rerank unavailable, using rule-based rerank")
    logger.info("rerank_guide_chunks: using rule-based rerank")
    return _rule_rerank_chunks(
        query, matched_chunks, top_k, destination=destination
    ), empty_usage


def retrieve_travel_guide_chunks(
    query: str, top_k: int = 3, destination: str | None = None
) -> tuple[list[dict[str, str]], dict[str, int], dict[str, int]]:
    """返回带轻量 rerank 的原始攻略片段。返回 (chunks, rerank_usage, embedding_usage)。"""
    candidate_k = max(top_k * 2, 6)
    search_kwargs = {"query": query, "top_k": candidate_k}
    if destination:
        search_kwargs["destination"] = destination
    matched_chunks, embedding_usage = search_guide_chunks_with_usage(**search_kwargs)
    reranked_chunks, rerank_usage = rerank_guide_chunks(
        query=query, matched_chunks=matched_chunks, top_k=top_k, destination=destination
    )
    return reranked_chunks, rerank_usage, embedding_usage


def retrieve_travel_guide(
    query: str, top_k: int = 3, destination: str | None = None
) -> tuple[list[str], dict[str, int], dict[str, int]]:
    """返回最相关的攻略片段。返回 (texts, rerank_usage, embedding_usage)。"""
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}
    cache_destination = destination or "all"
    cache_key = f"rag:guide:{cache_destination}:{_normalize_cache_text(query)}:{top_k}"
    cached_value = get_cached_json(cache_key)
    if cached_value is not None:
        logger.info("rag cache hit: query=%s top_k=%s", query, top_k)
        return [str(item) for item in cached_value], empty_usage, empty_usage
    logger.info("rag cache miss: query=%s top_k=%s", query, top_k)

    matched_chunks, rerank_usage, embedding_usage = retrieve_travel_guide_chunks(
        query=query, top_k=top_k, destination=destination
    )

    results: list[str] = []
    for chunk in matched_chunks:
        results.append(
            f"[来源: {chunk['source']} | 标题: {chunk['title']}]\n{chunk['text']}"
        )

    set_cached_json(cache_key, results, expire_seconds=REDIS_RAG_TTL_SECONDS)
    return results, rerank_usage, embedding_usage
