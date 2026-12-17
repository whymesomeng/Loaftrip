"""评测数据与报告路径。"""

from __future__ import annotations

from pathlib import Path

from app.config import BACKEND_DIR

EVAL_DIR = BACKEND_DIR / "eval"
FIXTURES_DIR = EVAL_DIR / "fixtures"
REPORTS_DIR = EVAL_DIR / "reports"
HISTORY_DIR = REPORTS_DIR / "history"

TRIP_GOLDEN_CASES = EVAL_DIR / "trip_golden_cases.json"
TRIP_LIVE_CASES = EVAL_DIR / "trip_live_cases.json"
RAG_EVAL_CASES = EVAL_DIR / "rag_eval_cases.json"

HUB_REPORT = REPORTS_DIR / "eval_hub_last.json"
TRIP_GOLDEN_REPORT = REPORTS_DIR / "trip_last.json"
TRIP_LIVE_REPORT = REPORTS_DIR / "trip_live_last.json"
RAG_RETRIEVAL_REPORT = REPORTS_DIR / "rag_retrieval_last.json"
AGENT_EVAL_REPORT = REPORTS_DIR / "agent_eval_last.json"


def ensure_reports_dir() -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    return REPORTS_DIR
