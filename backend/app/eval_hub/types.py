"""评测中台公共类型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LayerSpec:
    """一层评测的注册信息。"""

    id: str
    title: str
    kind: str  # gate | quality | effect
    online: bool
    description: str
    default_in_profiles: tuple[str, ...] = ()


@dataclass
class LayerReport:
    """单层执行结果。"""

    layer_id: str
    passed: bool
    summary: dict[str, Any] = field(default_factory=dict)
    results: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    skipped: bool = False
    skip_reason: str | None = None


@dataclass
class HubReport:
    """统一评测报告。"""

    generated_at: str
    profile: str
    layers_requested: list[str]
    passed: bool
    layers: dict[str, LayerReport] = field(default_factory=dict)
    knowledge_version: dict[str, Any] = field(default_factory=dict)
    git_sha: str = ""
    archive_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "generated_at": self.generated_at,
            "profile": self.profile,
            "layers_requested": self.layers_requested,
            "passed": self.passed,
            "layers": {
                layer_id: {
                    "layer_id": report.layer_id,
                    "passed": report.passed,
                    "skipped": report.skipped,
                    "skip_reason": report.skip_reason,
                    "error": report.error,
                    "summary": report.summary,
                    "results": report.results,
                }
                for layer_id, report in self.layers.items()
            },
        }
        if self.knowledge_version:
            payload["knowledge_version"] = self.knowledge_version
        if self.git_sha:
            payload["git_sha"] = self.git_sha
        if self.archive_path:
            payload["archive_path"] = self.archive_path
        return payload
