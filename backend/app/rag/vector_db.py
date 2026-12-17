from __future__ import annotations

from hashlib import md5
from threading import Lock

import httpx

from app.config import (
    BACKEND_DIR,
    BM25_B,
    BM25_K1,
    CHROMA_COLLECTION_NAME,
    CHROMA_DB_DIR,
    EMBEDDING_API_KEY,
    EMBEDDING_BASE_URL,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_MODEL,
    EMBEDDING_PROVIDER,
    HYBRID_DENSE_WEIGHT,
    HYBRID_RRF_K,
    HYBRID_SEARCH_ENABLED,
    HYBRID_SPARSE_WEIGHT,
)
from app.rag.bm25 import BM25Index, reciprocal_rank_fusion
from app.rag.guide_catalog import destination_for_guide


DATA_DIR = BACKEND_DIR / "data"
_BM25_INDEX: BM25Index | None = None
_BM25_LOCK = Lock()


def _split_markdown_into_chunks(markdown_text: str, source_name: str) -> list[dict[str, str]]:
    """按二级、三级标题切分 Markdown，返回可检索片段。"""
    chunks: list[dict[str, str]] = []
    current_title = "文档开头"
    current_lines: list[str] = []

    for line in markdown_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## ") or stripped.startswith("### "):
            if current_lines:
                chunks.append(
                    {
                        "title": current_title,
                        "text": "\n".join(current_lines).strip(),
                        "source": source_name,
                    }
                )
                current_lines = []
            current_title = stripped.lstrip("#").strip()
        elif stripped:
            current_lines.append(stripped)

    if current_lines:
        chunks.append(
            {
                "title": current_title,
                "text": "\n".join(current_lines).strip(),
                "source": source_name,
            }
        )

    return chunks


def _build_chunk_id(source: str, title: str, text: str) -> str:
    """基于 source、title 和 text 生成稳定片段 ID。"""
    digest = md5(f"{source}|{title}|{text}".encode("utf-8")).hexdigest()
    return f"{source}_{digest}"


def _build_document_text(chunk: dict[str, str]) -> str:
    """把标题和正文拼成送入向量库的文档文本。"""
    return f"{chunk['title']}\n{chunk['text']}"


def load_guide_chunks() -> list[dict[str, str]]:
    """读取 backend/data 下的攻略文件，并切分成可检索片段。"""
    chunks: list[dict[str, str]] = []
    for guide_file in sorted(DATA_DIR.glob("*.md*")):
        destination = destination_for_guide(guide_file.name)
        if destination is None:
            raise ValueError(
                f"攻略文件缺少 destination 映射：{guide_file.name}。"
                "请先在 app/rag/guide_catalog.py 中登记该文件。"
            )
        text = guide_file.read_text(encoding="utf-8")
        raw_chunks = _split_markdown_into_chunks(text, guide_file.name)
        for chunk in raw_chunks:
            chunks.append(
                {
                    "id": _build_chunk_id(chunk["source"], chunk["title"], chunk["text"]),
                    "title": chunk["title"],
                    "text": chunk["text"],
                    "source": chunk["source"],
                    "destination": destination,
                }
            )
    return chunks


def _chunk_fusion_id(chunk: dict[str, str]) -> str:
    """Hybrid / BM25 融合用的稳定文档 ID。"""
    chunk_id = chunk.get("id")
    if chunk_id:
        return chunk_id
    return f"{chunk.get('source', '')}|{chunk.get('title', '')}|{chunk.get('destination', '')}"


def _get_bm25_index() -> BM25Index:
    """懒加载并缓存全量攻略的 BM25 索引。"""
    global _BM25_INDEX
    if _BM25_INDEX is not None:
        return _BM25_INDEX
    with _BM25_LOCK:
        if _BM25_INDEX is None:
            chunks = load_guide_chunks()
            _BM25_INDEX = BM25Index.build(
                chunks,
                text_fn=_build_document_text,
                id_fn=_chunk_fusion_id,
                k1=BM25_K1,
                b=BM25_B,
            )
            print(f"[bm25] index built: docs={_BM25_INDEX.n_docs}")
    return _BM25_INDEX


def reset_bm25_index() -> None:
    """测试或重新入库后清空 BM25 缓存。"""
    global _BM25_INDEX
    with _BM25_LOCK:
        _BM25_INDEX = None


def _search_guide_chunks_by_bm25(
    query: str, top_k: int = 3, destination: str | None = None
) -> list[dict[str, str]]:
    """稀疏通道：内存 BM25 检索本地攻略片段。"""
    scored = _get_bm25_index().search(
        query, top_k=top_k, destination=destination
    )
    return [chunk for _, chunk in scored]


def _search_guide_chunks_by_keywords(
    query: str, top_k: int = 3, destination: str | None = None
) -> list[dict[str, str]]:
    """兼容旧调用名：现已升级为 BM25。"""
    return _search_guide_chunks_by_bm25(
        query=query, top_k=top_k, destination=destination
    )


def _fuse_dense_sparse_results(
    dense_chunks: list[dict[str, str]],
    sparse_chunks: list[dict[str, str]],
    top_k: int,
) -> list[dict[str, str]]:
    """用加权 RRF 融合稠密与稀疏召回结果。"""
    by_id: dict[str, dict[str, str]] = {}
    for chunk in [*dense_chunks, *sparse_chunks]:
        by_id[_chunk_fusion_id(chunk)] = chunk

    dense_ids = [_chunk_fusion_id(chunk) for chunk in dense_chunks]
    sparse_ids = [_chunk_fusion_id(chunk) for chunk in sparse_chunks]
    fused = reciprocal_rank_fusion(
        [dense_ids, sparse_ids],
        weights=[HYBRID_DENSE_WEIGHT, HYBRID_SPARSE_WEIGHT],
        k=HYBRID_RRF_K,
    )
    results: list[dict[str, str]] = []
    for doc_id, score in fused[:top_k]:
        chunk = dict(by_id[doc_id])
        chunk["hybrid_score"] = round(score, 6)
        chunk["recall_channel"] = "hybrid"
        results.append(chunk)
    return results


def _ark_multimodal_embed_one(text: str) -> tuple[list[float] | None, dict[str, int]]:
    """调用火山方舟 /embeddings/multimodal 接口向量化单条文本（该接口批量输入只返回一条合并向量，必须逐条请求）。"""
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}
    base_url = (EMBEDDING_BASE_URL or "").rstrip("/")
    if not EMBEDDING_API_KEY or not base_url:
        return None, empty_usage

    endpoint = f"{base_url}/embeddings/multimodal"
    payload = {
        "model": EMBEDDING_MODEL,
        "input": [{"type": "text", "text": text}],
    }
    headers = {
        "Authorization": f"Bearer {EMBEDDING_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        with httpx.Client(timeout=60) as client:
            response = client.post(endpoint, json=payload, headers=headers)
    except Exception as exc:
        print(f"[embedding] ark multimodal failed: {type(exc).__name__}: {exc}")
        return None, empty_usage

    if response.status_code != 200:
        print(
            "[embedding] ark multimodal failed: "
            f"status_code={response.status_code}, response={response.text[:300]}"
        )
        return None, empty_usage

    data = response.json()
    inner = data.get("data")
    embedding = None
    if isinstance(inner, dict) and "embedding" in inner:
        embedding = inner["embedding"]
    elif isinstance(inner, list) and inner:
        embedding = inner[0].get("embedding")
    if not embedding:
        print(f"[embedding] ark multimodal response missing vector: {response.text[:300]}")
        return None, empty_usage

    return embedding, _extract_embedding_token_usage(data)


class ArkMultimodalEmbeddings:
    """火山方舟多模态 embedding 适配器，接口与 LangChain Embeddings 对齐。"""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for index, text in enumerate(texts):
            vector, _ = _ark_multimodal_embed_one(text)
            if vector is None:
                raise RuntimeError(f"ark multimodal embedding failed at index {index}")
            vectors.append(vector)
            if (index + 1) % 10 == 0:
                print(f"[embedding] ark multimodal progress: {index + 1}/{len(texts)}")
        return vectors

    def embed_query(self, text: str) -> list[float]:
        vector, _ = _ark_multimodal_embed_one(text)
        if vector is None:
            raise RuntimeError("ark multimodal embedding failed")
        return vector


class OpenAICompatibleEmbeddings:
    """标准 OpenAI 兼容 /embeddings（OpenRouter / 方舟兼容模式等），不依赖 langchain。"""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        batch_size = max(1, int(EMBEDDING_BATCH_SIZE or 1))
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            batch_vectors, _usage = _openai_compatible_embed_batch(batch)
            if batch_vectors is None or len(batch_vectors) != len(batch):
                raise RuntimeError(
                    "openai-compatible embedding failed at "
                    f"batch starting index {start} (size={len(batch)}). "
                    "若看到 429 free-models-per-day：今日免费额度已用完，"
                    "请等待日切重置，或给 OpenRouter 充值解锁更高免费限额后再 ingest。"
                )
            vectors.extend(batch_vectors)
            done = min(start + len(batch), len(texts))
            print(f"[embedding] openai-compatible progress: {done}/{len(texts)}")
        return vectors

    def embed_query(self, text: str) -> list[float]:
        vector, _usage = _openai_compatible_embed_one(text)
        if vector is None:
            raise RuntimeError(
                "openai-compatible embedding failed "
                "(常见原因：OpenRouter 429 free-models-per-day 额度用尽)"
            )
        return vector


def _openai_compatible_embed_batch(
    texts: list[str],
) -> tuple[list[list[float]] | None, dict[str, int]]:
    """一次请求向量化多条文本（减少 OpenRouter 请求次数）。"""
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}
    if not texts:
        return [], empty_usage
    base_url = (EMBEDDING_BASE_URL or "").rstrip("/")
    if not EMBEDDING_API_KEY or not base_url:
        return None, empty_usage

    endpoint = f"{base_url}/embeddings"
    payload = {
        "model": EMBEDDING_MODEL,
        "input": texts if len(texts) > 1 else texts[0],
    }
    headers = {
        "Authorization": f"Bearer {EMBEDDING_API_KEY}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=120) as client:
            response = client.post(endpoint, json=payload, headers=headers)
    except Exception as exc:
        print(f"[embedding] embeddings API failed: {type(exc).__name__}: {exc}")
        return None, empty_usage

    if response.status_code != 200:
        print(
            "[embedding] embeddings API failed: "
            f"status_code={response.status_code}, response={response.text[:500]}"
        )
        return None, empty_usage

    data = response.json()
    items = data.get("data") or []
    if not items:
        print(f"[embedding] embeddings response missing data: {response.text[:500]}")
        return None, empty_usage

    # OpenAI 兼容：按 index 排序，保证与 input 对齐
    ordered = sorted(items, key=lambda item: int(item.get("index", 0)))
    vectors: list[list[float]] = []
    for item in ordered:
        embedding = item.get("embedding")
        if not embedding:
            print("[embedding] embeddings response missing vector in batch item")
            return None, empty_usage
        vectors.append(embedding)
    return vectors, _extract_embedding_token_usage(data)


def _openai_compatible_embed_one(text: str) -> tuple[list[float] | None, dict[str, int]]:
    """调用标准 /embeddings 接口向量化单条文本。"""
    vectors, usage = _openai_compatible_embed_batch([text])
    if not vectors:
        return None, usage
    return vectors[0], usage


def _build_embeddings():
    """创建 embedding 模型实例。"""
    if not EMBEDDING_API_KEY:
        return None

    if EMBEDDING_PROVIDER == "ark_multimodal":
        return ArkMultimodalEmbeddings()

    # 默认走 httpx 直连，避免强依赖 langchain_openai（OpenRouter 场景）
    if EMBEDDING_PROVIDER in {"openai_compatible", "openai", ""}:
        return OpenAICompatibleEmbeddings()

    try:
        from langchain_openai import OpenAIEmbeddings
    except ImportError:
        print(
            "[embedding] langchain_openai 未安装，回退 OpenAICompatibleEmbeddings"
        )
        return OpenAICompatibleEmbeddings()

    try:
        return OpenAIEmbeddings(
            model=EMBEDDING_MODEL,
            api_key=EMBEDDING_API_KEY,
            base_url=EMBEDDING_BASE_URL or None,
            chunk_size=EMBEDDING_BATCH_SIZE,
            check_embedding_ctx_length=False,
        )
    except TypeError:
        return OpenAIEmbeddings(
            model=EMBEDDING_MODEL,
            openai_api_key=EMBEDDING_API_KEY,
            openai_api_base=EMBEDDING_BASE_URL or None,
            chunk_size=EMBEDDING_BATCH_SIZE,
            check_embedding_ctx_length=False,
        )


def _extract_embedding_token_usage(response_data: dict) -> dict[str, int]:
    """读取 embeddings 接口返回的官方 usage；没有 usage 时保持 0。"""
    usage = response_data.get("usage") or {}
    prompt_tokens = (
        usage.get("prompt_tokens")
        or usage.get("input_tokens")
        or usage.get("input_token_count")
        or usage.get("total_tokens")
        or usage.get("total_token_count")
        or 0
    )
    return {
        "prompt_tokens": int(prompt_tokens),
        "completion_tokens": 0,
    }


def _embed_query_with_usage(query: str) -> tuple[list[float] | None, dict[str, int]]:
    """在线 query embedding：优先直接调接口拿官方 usage，失败时回退 LangChain 但 usage 为 0。"""
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}
    if not EMBEDDING_API_KEY:
        return None, empty_usage

    if EMBEDDING_PROVIDER == "ark_multimodal":
        vector, usage = _ark_multimodal_embed_one(query)
        if vector is not None:
            print(
                "[embedding] query embedding token: "
                f"prompt={usage['prompt_tokens']}, completion=0, source=api"
            )
        return vector, usage

    vector, usage = _openai_compatible_embed_one(query)
    if vector is not None:
        print(
            "[embedding] query embedding token: "
            f"prompt={usage['prompt_tokens']}, completion=0, source=api"
        )
        return vector, usage

    # 已失败（常见：OpenRouter 429）。不要再用同一实现重试并抛异常，
    # 返回 None 让上层降级 BM25 / 规则 rerank。
    print(
        "[embedding] query embedding unavailable; "
        "will fall back to sparse/BM25 retrieval if enabled"
    )
    return None, empty_usage


def _get_chroma_collection():
    """获取 Chroma collection。"""
    try:
        import chromadb
    except ImportError:
        return None

    client = chromadb.PersistentClient(path=str(CHROMA_DB_DIR))
    return client.get_or_create_collection(
        name=CHROMA_COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def ingest_guide_chunks_to_chroma() -> int:
    """
    把本地攻略片段写入 Chroma。

    流程是：
    1. 创建 embedding 模型
    2. 获取 Chroma collection
    3. 读取并切分本地攻略
    4. 生成向量
    5. 把向量、文本和 metadata 一起写入 Chroma
    6. 发布 knowledge_version 清单（内容指纹 + embedding 模型）
    """
    from app.rag.knowledge_version import (
        compute_content_fingerprint,
        publish_knowledge_version,
    )

    embeddings = _build_embeddings()
    collection = _get_chroma_collection()
    chunks = load_guide_chunks()

    if embeddings is None:
        raise RuntimeError("当前环境缺少 embedding 能力，无法写入 Chroma。")
    if collection is None:
        raise RuntimeError("当前环境缺少 chromadb，无法写入 Chroma。")

    version_id = str(compute_content_fingerprint().get("version_id") or "")
    documents = [_build_document_text(chunk) for chunk in chunks]
    vectors = embeddings.embed_documents(documents)
    ids = [chunk["id"] for chunk in chunks]
    metadatas = [
        {
            "title": chunk["title"],
            "source": chunk["source"],
            "destination": chunk["destination"],
            "knowledge_version": version_id,
        }
        for chunk in chunks
    ]

    collection.upsert(
        ids=ids,
        documents=documents,
        metadatas=metadatas,
        embeddings=vectors,
    )
    publish_knowledge_version(chunk_count=len(chunks))
    return len(chunks)


def _search_guide_chunks_by_chroma(
    query: str, top_k: int = 3, destination: str | None = None
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """优先使用 Chroma 做向量检索，并返回在线 query embedding token。"""
    collection = _get_chroma_collection()
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}

    if collection is None:
        return [], empty_usage
    if collection.count() == 0:
        return [], empty_usage

    query_embedding, embedding_usage = _embed_query_with_usage(query)
    if query_embedding is None:
        return [], empty_usage
    query_args = {
        "query_embeddings": [query_embedding],
        "n_results": top_k,
        "include": ["documents", "metadatas"],
    }
    if destination:
        query_args["where"] = {"destination": destination}
    result = collection.query(**query_args)

    ids = result.get("ids", [[]])[0]
    documents = result.get("documents", [[]])[0]
    metadatas = result.get("metadatas", [[]])[0]

    matched_chunks: list[dict[str, str]] = []
    for chunk_id, document, metadata in zip(ids, documents, metadatas):
        title = metadata.get("title", "未命名片段") if metadata else "未命名片段"
        source = metadata.get("source", "未知来源") if metadata else "未知来源"
        chunk_destination = metadata.get("destination", "") if metadata else ""
        text = document.split("\n", 1)[1] if "\n" in document else document
        matched_chunks.append(
            {
                "id": chunk_id or _build_chunk_id(source, title, text),
                "title": title,
                "text": text,
                "source": source,
                "destination": chunk_destination,
                "recall_channel": "dense",
            }
        )

    return matched_chunks, embedding_usage


def search_guide_chunks_with_usage(
    query: str, top_k: int = 3, destination: str | None = None
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """
    从本地攻略片段里找最相关的 top_k 条结果。

    默认 Hybrid Search：Chroma 稠密向量 + 内存 BM25 稀疏，经 RRF 融合。
    稠密不可用时降级为纯 BM25；关闭 HYBRID_SEARCH_ENABLED 时仅稠密，再降级 BM25。
    """
    empty_usage = {"prompt_tokens": 0, "completion_tokens": 0}
    # 混合时两侧各多取一些候选，再融合截断到 top_k
    channel_k = max(top_k * 2, top_k) if HYBRID_SEARCH_ENABLED else top_k

    dense_results, embedding_usage = _search_guide_chunks_by_chroma(
        query=query, top_k=channel_k, destination=destination
    )

    if not HYBRID_SEARCH_ENABLED:
        if dense_results:
            return dense_results[:top_k], embedding_usage
        print("[retrieve] dense unavailable, fallback to BM25 sparse")
        return _search_guide_chunks_by_bm25(
            query=query, top_k=top_k, destination=destination
        ), empty_usage

    sparse_results = _search_guide_chunks_by_bm25(
        query=query, top_k=channel_k, destination=destination
    )

    if dense_results and sparse_results:
        fused = _fuse_dense_sparse_results(dense_results, sparse_results, top_k)
        print(
            "[retrieve] hybrid RRF: "
            f"dense={len(dense_results)}, sparse={len(sparse_results)}, fused={len(fused)}"
        )
        return fused, embedding_usage

    if dense_results:
        print("[retrieve] sparse empty, using dense only")
        return dense_results[:top_k], embedding_usage

    print("[retrieve] dense unavailable, fallback to BM25 sparse")
    results: list[dict[str, str]] = []
    for chunk in sparse_results[:top_k]:
        enriched = dict(chunk)
        enriched["recall_channel"] = "sparse"
        results.append(enriched)
    return results, empty_usage


def search_guide_chunks(
    query: str, top_k: int = 3, destination: str | None = None
) -> list[dict[str, str]]:
    """兼容旧调用：只返回检索片段，不返回 token usage。"""
    chunks, _ = search_guide_chunks_with_usage(
        query=query, top_k=top_k, destination=destination
    )
    return chunks
