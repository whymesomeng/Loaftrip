import json
import logging
from functools import lru_cache

from app.config import (
    BACKEND_DIR,
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MAX_RETRIES,
    LLM_MODEL,
    LLM_TIMEOUT_SECONDS,
)
from app.rag.retriever import retrieve_travel_guide


logger = logging.getLogger(__name__)
RETRIEVAL_RULES_PATH = BACKEND_DIR / "data" / "retrieval_rules.json"


# rag_tool.py 自己不直接检索，
# 它只负责把"旅行规划语义"转成"检索查询"。
def _append_unique(parts: list[str], value: str) -> None:
    normalized = value.strip()
    if not normalized:
        return
    if normalized not in parts:
        parts.append(normalized)


@lru_cache(maxsize=1)
def _load_retrieval_rules() -> dict:
    """读取版本化检索规则；配置损坏时保持空规则，避免阻断主链路。"""
    try:
        raw_data = json.loads(RETRIEVAL_RULES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Unable to load retrieval rules from %s: %s", RETRIEVAL_RULES_PATH, exc)
        return {"global_rules": [], "destinations": {}}

    if not isinstance(raw_data, dict):
        logger.warning("Retrieval rules must be a JSON object: %s", RETRIEVAL_RULES_PATH)
        return {"global_rules": [], "destinations": {}}

    return raw_data


def _valid_rules(value: object) -> list[dict[str, list[str]]]:
    """过滤格式错误的单条规则，保证规则配置不会破坏 query fallback。"""
    if not isinstance(value, list):
        return []

    valid_rules: list[dict[str, list[str]]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        triggers = item.get("triggers")
        keywords = item.get("keywords")
        if not isinstance(triggers, list) or not isinstance(keywords, list):
            continue
        if not all(isinstance(term, str) for term in [*triggers, *keywords]):
            continue
        if triggers and keywords:
            valid_rules.append({"triggers": triggers, "keywords": keywords})
    return valid_rules


def _destination_rules(destination: str | None) -> list[dict[str, list[str]]]:
    """返回通用规则及当前目的地规则，兼容“大理市”等输入。"""
    config = _load_retrieval_rules()
    rules = _valid_rules(config.get("global_rules"))
    if not destination:
        return rules

    destinations = config.get("destinations")
    if not isinstance(destinations, dict):
        return rules

    for configured_destination, destination_config in destinations.items():
        if not isinstance(configured_destination, str) or configured_destination not in destination:
            continue
        if not isinstance(destination_config, dict):
            continue
        rules.extend(_valid_rules(destination_config.get("rules")))
    return rules


def _extract_note_keywords(
    special_notes: str | None,
    destination: str | None = None,
    preferences: list[str] | None = None,
    pace: str | None = None,
) -> list[str]:
    """根据版本化规则，从偏好+备注中提炼适合检索的关键词。"""
    blob_parts = [*(preferences or [])]
    if pace:
        blob_parts.append(pace)
    if special_notes:
        blob_parts.append(special_notes)
    note = " ".join(part.strip() for part in blob_parts if part and part.strip())
    if not note:
        return []

    keywords: list[str] = []
    for rule in _destination_rules(destination):
        if any(trigger in note for trigger in rule["triggers"]):
            for value in rule["keywords"]:
                _append_unique(keywords, value)

    return keywords


def _extract_chat_usage(payload: dict) -> dict[str, int]:
    """从 chat/completions 响应里读取官方 usage。"""
    usage = payload.get("usage") or {}
    return {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
    }


def _message_text(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
            else:
                parts.append(str(item))
        return "".join(parts).strip()
    return str(content or "").strip()


def llm_rewrite_query(
    destination: str,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
) -> tuple[str | None, dict[str, int]]:
    """用 LLM 把用户旅行需求改写成适合向量检索的 query。返回 (query, token_usage)。

    不依赖 langchain_openai：直接打 OpenAI 兼容 chat/completions，
    避免环境缺包时 rewrite 静默降级成短规则 query。
    """
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}
    if not LLM_API_KEY or not LLM_BASE_URL:
        return None, empty_usage

    system_prompt = (
        "你是一个 RAG 检索 query 改写专家。"
        "你的任务是把用户的旅行需求改写成适合向量检索的关键词组合。"
        "输出要求："
        "1. 只输出检索关键词，用空格分隔"
        "2. 不要输出解释、标点或任何多余文字"
        "3. 关键词要具体，优先包含景点名称、活动类型、行程玩法、场景特征"
        "4. 包含目的地城市名"
        "5. 若用户提到住宿，用海景房/度假酒店等场景词即可，不要把检索重心写成酒店档位与报价"
        "6. 文化/古镇类需求优先输出古城、寺庙、古镇等具体地标名"
    )

    parts = [f"目的地：{destination}"]
    if preferences:
        parts.append(f"偏好：{'、'.join(preferences)}")
    if pace:
        parts.append(f"节奏：{pace}")
    if special_notes:
        parts.append(f"备注：{special_notes}")
    human_prompt = "\n".join(parts)

    endpoint = f"{LLM_BASE_URL.rstrip('/')}/chat/completions"
    payload = {
        "model": LLM_MODEL,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": human_prompt},
        ],
    }
    headers = {
        "Authorization": f"Bearer {LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    timeout = min(120, LLM_TIMEOUT_SECONDS or 60)
    attempts = max(1, int(LLM_MAX_RETRIES or 1) + 1)

    try:
        import httpx

        last_error: Exception | None = None
        for _ in range(attempts):
            try:
                with httpx.Client(timeout=timeout) as client:
                    response = client.post(endpoint, headers=headers, json=payload)
                    response.raise_for_status()
                    data = response.json()
                break
            except Exception as exc:  # noqa: BLE001 — 重试后统一降级
                last_error = exc
                data = None
        else:
            raise last_error or RuntimeError("llm rewrite failed")

        choices = data.get("choices") or []
        message = (choices[0].get("message") or {}) if choices else {}
        query = _message_text(message.get("content"))
        token_usage = _extract_chat_usage(data)
        if query:
            logger.info("llm_rewrite_query: input=%s -> output=%s", human_prompt, query)
            return query, token_usage
    except Exception as exc:
        print(
            "[rag_tool] llm_rewrite_query failed: "
            f"{type(exc).__name__}: {exc}; falling back to rule-based rewrite"
        )
        logger.warning("llm_rewrite_query failed, falling back to rule-based", exc_info=True)

    return None, empty_usage


def _rule_based_query(
    destination: str,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
) -> str:
    """规则级 Query Rewrite：目的地 + 用户词 + 备注规则词 + 共用意图补充词。"""
    from app.services.travel_intent import resolve_travel_intent

    parts: list[str] = [destination]

    if preferences:
        for preference in preferences:
            _append_unique(parts, preference)

    if pace:
        _append_unique(parts, pace)

    for keyword in _extract_note_keywords(
        special_notes,
        destination=destination,
        preferences=preferences,
        pace=pace,
    ):
        _append_unique(parts, keyword)

    intent = resolve_travel_intent(
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
    )
    for term in intent.rag_boost:
        _append_unique(parts, term)

    logger.info(
        "rule_based_query intents=%s query=%s",
        list(intent.intent_ids),
        " ".join(parts),
    )
    return " ".join(part for part in parts if part).strip()


def _merge_rule_anchors_into_query(llm_query: str, rule_query: str, *, max_extra: int = 8) -> str:
    """把规则锚点补进 LLM query，避免改写漏掉崇圣寺/黄龙溪等金标地标。"""
    parts = [part for part in llm_query.split() if part]
    existing = set(parts)
    extra_added = 0
    for term in rule_query.split():
        if not term or term in existing:
            continue
        parts.append(term)
        existing.add(term)
        extra_added += 1
        if extra_added >= max_extra:
            break
    return " ".join(parts)


def build_destination_query(
    destination: str,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
) -> tuple[str, dict[str, int]]:
    """把目的地、偏好、节奏和备注改写成更贴近检索场景的 query。返回 (query, token_usage)。"""
    rule_query = _rule_based_query(
        destination=destination,
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
    )
    llm_query, token_usage = llm_rewrite_query(
        destination=destination,
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
    )
    if llm_query:
        merged = _merge_rule_anchors_into_query(llm_query, rule_query)
        logger.info("build_destination_query: llm+rule merged query=%s", merged)
        return merged, token_usage

    logger.info("build_destination_query: LLM rewrite unavailable, using rule-based")
    return rule_query, {"prompt_tokens": 0, "completion_tokens": 0}


def _build_destination_query(
    destination: str,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
) -> tuple[str, dict[str, int]]:
    """兼容旧调用，内部转到公开的 query 构造函数。"""
    return build_destination_query(
        destination=destination,
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
    )


def get_destination_guide_context(
    destination: str,
    preferences: list[str] | None = None,
    pace: str | None = None,
    special_notes: str | None = None,
    top_k: int = 5,
) -> tuple[list[str], dict[str, int], dict[str, int], dict[str, int]]:
    """根据目的地和偏好返回本地攻略片段。返回 (contexts, rewrite_usage, rerank_usage, embedding_usage)。"""
    query, rewrite_usage = build_destination_query(
        destination=destination,
        preferences=preferences,
        pace=pace,
        special_notes=special_notes,
    )
    contexts, rerank_usage, embedding_usage = retrieve_travel_guide(
        query=query, top_k=top_k, destination=destination
    )

    # 补充检索住宿和餐饮 chunk，确保 LLM 能获取真实商户名
    existing_set = set(contexts)
    for supplement_query in [f"{destination} 住宿 酒店 民宿", f"{destination} 餐饮 美食 餐厅"]:
        extra_contexts, extra_rerank, extra_embed = retrieve_travel_guide(
            query=supplement_query, top_k=2, destination=destination
        )
        for ctx in extra_contexts:
            if ctx not in existing_set:
                contexts.append(ctx)
                existing_set.add(ctx)
        rerank_usage["prompt_tokens"] += extra_rerank.get("prompt_tokens", 0)
        rerank_usage["completion_tokens"] += extra_rerank.get("completion_tokens", 0)
        embedding_usage["prompt_tokens"] += extra_embed.get("prompt_tokens", 0)
        embedding_usage["completion_tokens"] += extra_embed.get("completion_tokens", 0)

    return contexts, rewrite_usage, rerank_usage, embedding_usage
