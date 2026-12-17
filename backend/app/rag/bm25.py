"""内存 BM25 稀疏检索，用于 Hybrid Search 的稀疏通道与向量库降级。"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field


_LATIN_RE = re.compile(r"[a-zA-Z0-9]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_SPLIT_RE = re.compile(r"[\s,，。；;、！!？?：:（）()【】\[\]《》<>\"'`~@#$%^&*_+=|\\/]+")


def tokenize(text: str) -> list[str]:
    """中英混合分词：英文按词，中文按字 + 双字 gram，保留显式切出的短语。"""
    tokens: list[str] = []
    for part in _SPLIT_RE.split(text.lower()):
        part = part.strip()
        if not part:
            continue
        # 用户显式用空格/标点切开的短语，整段保留（利于景点名精确命中）
        if len(part) >= 2 and not _LATIN_RE.fullmatch(part):
            tokens.append(part)

        for match in _LATIN_RE.finditer(part):
            tokens.append(match.group(0))

        for match in _CJK_RE.finditer(part):
            chars = match.group(0)
            tokens.extend(chars)
            if len(chars) >= 2:
                tokens.extend(chars[i : i + 2] for i in range(len(chars) - 1))
    return tokens


@dataclass
class BM25Index:
    """Okapi BM25 倒排索引。"""

    k1: float = 1.5
    b: float = 0.75
    doc_ids: list[str] = field(default_factory=list)
    docs: list[dict[str, str]] = field(default_factory=list)
    doc_lens: list[int] = field(default_factory=list)
    doc_tfs: list[Counter] = field(default_factory=list)
    df: Counter = field(default_factory=Counter)
    avgdl: float = 0.0
    n_docs: int = 0

    @classmethod
    def build(
        cls,
        chunks: list[dict[str, str]],
        *,
        text_fn,
        id_fn,
        k1: float = 1.5,
        b: float = 0.75,
    ) -> "BM25Index":
        index = cls(k1=k1, b=b)
        for chunk in chunks:
            doc_id = id_fn(chunk)
            tokens = tokenize(text_fn(chunk))
            tf = Counter(tokens)
            index.doc_ids.append(doc_id)
            index.docs.append(chunk)
            index.doc_lens.append(len(tokens))
            index.doc_tfs.append(tf)
            for term in tf:
                index.df[term] += 1
        index.n_docs = len(index.docs)
        index.avgdl = (
            sum(index.doc_lens) / index.n_docs if index.n_docs else 0.0
        )
        return index

    def _idf(self, term: str) -> float:
        df = self.df.get(term, 0)
        # 平滑 IDF，避免未见词为负
        return math.log(1.0 + (self.n_docs - df + 0.5) / (df + 0.5))

    def score(self, query: str, doc_index: int) -> float:
        query_terms = tokenize(query)
        if not query_terms or self.avgdl <= 0:
            return 0.0

        tf = self.doc_tfs[doc_index]
        doc_len = self.doc_lens[doc_index]
        length_norm = 1.0 - self.b + self.b * (doc_len / self.avgdl)
        score = 0.0
        for term in set(query_terms):
            freq = tf.get(term, 0)
            if freq <= 0:
                continue
            idf = self._idf(term)
            score += idf * (freq * (self.k1 + 1.0)) / (freq + self.k1 * length_norm)
        return score

    def search(
        self,
        query: str,
        top_k: int = 3,
        *,
        destination: str | None = None,
        min_score: float = 0.0,
    ) -> list[tuple[float, dict[str, str]]]:
        scored: list[tuple[float, dict[str, str]]] = []
        for i, chunk in enumerate(self.docs):
            if destination and chunk.get("destination") != destination:
                continue
            score = self.score(query, i)
            if score > min_score:
                scored.append((score, chunk))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored[:top_k]


def reciprocal_rank_fusion(
    ranked_id_lists: list[list[str]],
    *,
    weights: list[float] | None = None,
    k: int = 60,
) -> list[tuple[str, float]]:
    """加权 Reciprocal Rank Fusion，返回 (doc_id, score) 降序。"""
    if not ranked_id_lists:
        return []
    if weights is None:
        weights = [1.0] * len(ranked_id_lists)
    if len(weights) != len(ranked_id_lists):
        raise ValueError("weights 数量必须与 ranked_id_lists 一致")

    scores: dict[str, float] = {}
    for weight, ranked_ids in zip(weights, ranked_id_lists):
        for rank, doc_id in enumerate(ranked_ids):
            scores[doc_id] = scores.get(doc_id, 0.0) + weight / (k + rank + 1)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)
