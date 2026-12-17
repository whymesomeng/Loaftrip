"""RAG 结构门禁：跑相关 pytest。"""

from __future__ import annotations

import subprocess
import sys

from app.config import BACKEND_DIR
from app.eval_hub.types import LayerReport


def run_rag_structure_layer() -> LayerReport:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/test_rag_eval_cases.py",
            "tests/test_knowledge_validation.py",
            "-q",
        ],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = (completed.stdout or "") + (completed.stderr or "")
    return LayerReport(
        layer_id="rag_structure",
        passed=completed.returncode == 0,
        summary={
            "exit_code": completed.returncode,
            "output_tail": output[-2000:],
        },
        error=None if completed.returncode == 0 else "pytest failed",
    )
