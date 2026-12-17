"""评测中台图层目录（类似数据中台的分层注册）。

gate     = 发版契约门禁（离线优先）
quality  = 检索/排序质量指标（通常需向量库与模型）
effect   = 端到端真实效果（需 LLM / 地图等）
"""

from __future__ import annotations

from app.eval_hub.types import LayerSpec


LAYERS: dict[str, LayerSpec] = {
    "rag_structure": LayerSpec(
        id="rag_structure",
        title="RAG 结构门禁",
        kind="gate",
        online=False,
        description="pytest：评测用例结构 + 知识库校验",
        default_in_profiles=("gate", "full"),
    ),
    "trip_golden": LayerSpec(
        id="trip_golden",
        title="行程黄金集（离线 fixture）",
        kind="gate",
        online=False,
        description="预制 itinerary/events 的结构性断言，不调用 LLM",
        default_in_profiles=("gate", "full"),
    ),
    "rag_retrieval": LayerSpec(
        id="rag_retrieval",
        title="RAG 检索质量",
        kind="quality",
        online=True,
        description="Top1/TopK/MRR/污染等检索指标，依赖 embedding/rerank",
        default_in_profiles=("quality", "full"),
    ),
    "trip_live": LayerSpec(
        id="trip_live",
        title="行程端到端（live）",
        kind="effect",
        online=True,
        description="真实调用规划链路，用断言验收产物与工具事件",
        default_in_profiles=("effect", "full"),
    ),
}


PROFILES: dict[str, tuple[str, ...]] = {
    "gate": ("rag_structure", "trip_golden"),
    "quality": ("rag_retrieval",),
    "effect": ("trip_live",),
    "full": ("rag_structure", "trip_golden", "rag_retrieval", "trip_live"),
}


def resolve_layers(profile: str | None, layers: list[str] | None) -> list[str]:
    """解析要跑的层；显式 --layers 优先于 --profile。"""
    if layers:
        unknown = [item for item in layers if item not in LAYERS]
        if unknown:
            raise ValueError(f"未知评测层: {unknown}; 可选={sorted(LAYERS)}")
        return list(dict.fromkeys(layers))

    name = (profile or "gate").strip().lower()
    if name not in PROFILES:
        raise ValueError(f"未知 profile: {name}; 可选={sorted(PROFILES)}")
    return list(PROFILES[name])
