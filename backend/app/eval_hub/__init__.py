"""评测中台：统一注册、调度、落报告。

分层（类似数据中台）：
- gate：契约门禁（rag_structure / trip_golden）
- quality：检索质量（rag_retrieval）
- effect：端到端效果（trip_live）
"""

from app.eval_hub.hub import print_hub_report, run_eval_hub
from app.eval_hub.catalog import LAYERS, PROFILES

__all__ = [
    "LAYERS",
    "PROFILES",
    "run_eval_hub",
    "print_hub_report",
]
