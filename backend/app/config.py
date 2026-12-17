import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker


BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")


# 数据库配置
DB_DIR = BACKEND_DIR / "db"
DB_DIR.mkdir(parents=True, exist_ok=True)

SQLITE_DB_PATH = DB_DIR / "app.db"
DATABASE_URL = f"sqlite:///{SQLITE_DB_PATH.as_posix()}"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


# 大模型配置
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai_compatible")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "")
LLM_TIMEOUT_SECONDS = int(os.getenv("LLM_TIMEOUT_SECONDS", "120"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "1"))

# 规划耗时预算（目标动态城市约 2 分钟；可用环境变量微调）
PLANNER_RESEARCH_MAX_ITERATIONS = int(os.getenv("PLANNER_RESEARCH_MAX_ITERATIONS", "3"))
PLANNER_RESEARCH_WEB_SEARCH_MAX = int(os.getenv("PLANNER_RESEARCH_WEB_SEARCH_MAX", "2"))
PLANNER_PLAN_MAX_ITERATIONS = int(os.getenv("PLANNER_PLAN_MAX_ITERATIONS", "4"))
PLANNER_RESOLVE_MAX_CALLS = int(os.getenv("PLANNER_RESOLVE_MAX_CALLS", "2"))
PLANNER_VERIFY_MAX_ITERATIONS = int(os.getenv("PLANNER_VERIFY_MAX_ITERATIONS", "2"))
PLANNER_VERIFY_MAX_RETRIES = int(os.getenv("PLANNER_VERIFY_MAX_RETRIES", "1"))
PLANNER_CURATED_MAX_ITERATIONS = int(os.getenv("PLANNER_CURATED_MAX_ITERATIONS", "5"))
PLANNER_INTENT_EXPAND_MAX_KEYWORDS = int(
    os.getenv("PLANNER_INTENT_EXPAND_MAX_KEYWORDS", "2")
)
PLANNER_CANDIDATE_PROMPT_LIMIT = int(os.getenv("PLANNER_CANDIDATE_PROMPT_LIMIT", "4"))

# Agent 四层上下文压缩（Claude 风格）
CONTEXT_ARCHIVE_DIR = Path(
    os.getenv("CONTEXT_ARCHIVE_DIR", str(DB_DIR / "context_archive"))
)
if not CONTEXT_ARCHIVE_DIR.is_absolute():
    CONTEXT_ARCHIVE_DIR = BACKEND_DIR / CONTEXT_ARCHIVE_DIR
CONTEXT_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
CONTEXT_OBSERVATION_CHAR_LIMIT = int(os.getenv("CONTEXT_OBSERVATION_CHAR_LIMIT", "4000"))
# L2：触发条数与裁剪目标分离，避免每次调用都归档
CONTEXT_MESSAGE_COUNT_TRIGGER = int(os.getenv("CONTEXT_MESSAGE_COUNT_TRIGGER", "50"))
CONTEXT_MESSAGE_COUNT_TARGET = int(os.getenv("CONTEXT_MESSAGE_COUNT_TARGET", "30"))
CONTEXT_KEEP_HEAD_MESSAGES = int(os.getenv("CONTEXT_KEEP_HEAD_MESSAGES", "3"))
# L3：字符预算与缩短策略
CONTEXT_SOFT_CHAR_BUDGET = int(os.getenv("CONTEXT_SOFT_CHAR_BUDGET", "48000"))
CONTEXT_LAYER3_TARGET_RATIO = float(os.getenv("CONTEXT_LAYER3_TARGET_RATIO", "0.8"))
CONTEXT_KEEP_RECENT_FULL = int(os.getenv("CONTEXT_KEEP_RECENT_FULL", "3"))
CONTEXT_SHORTEN_ABOVE_CHARS = int(os.getenv("CONTEXT_SHORTEN_ABOVE_CHARS", "120"))
# L4：仍超预算时用 LLM 摘要
CONTEXT_LLM_SUMMARY_ENABLED = (
    os.getenv("CONTEXT_LLM_SUMMARY_ENABLED", "true").lower() == "true"
)


# RAG / 向量库配置
_chroma_db_dir_raw = Path(os.getenv("CHROMA_DB_DIR", "db/chroma_db"))
CHROMA_DB_DIR = (
    _chroma_db_dir_raw
    if _chroma_db_dir_raw.is_absolute()
    else BACKEND_DIR / _chroma_db_dir_raw
)
CHROMA_DB_DIR.mkdir(parents=True, exist_ok=True)

CHROMA_COLLECTION_NAME = os.getenv("CHROMA_COLLECTION_NAME", "travel_guides")
# Embedding 提供方：openai_compatible（标准 /embeddings 接口）或 ark_multimodal（火山方舟 /embeddings/multimodal 接口）
EMBEDDING_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "openai_compatible")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
EMBEDDING_BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "10"))
# Embedding 可使用与 LLM 不同的供应商：留空时回退到 LLM 的 API Key / Base URL
EMBEDDING_API_KEY = os.getenv("EMBEDDING_API_KEY", "") or LLM_API_KEY
EMBEDDING_BASE_URL = os.getenv("EMBEDDING_BASE_URL", "") or LLM_BASE_URL
# Hybrid Search：稠密向量（Chroma）+ BM25 稀疏，RRF 融合；向量不可用时降级为纯 BM25
HYBRID_SEARCH_ENABLED = os.getenv("HYBRID_SEARCH_ENABLED", "true").lower() == "true"
HYBRID_DENSE_WEIGHT = float(os.getenv("HYBRID_DENSE_WEIGHT", "1.0"))
HYBRID_SPARSE_WEIGHT = float(os.getenv("HYBRID_SPARSE_WEIGHT", "1.0"))
HYBRID_RRF_K = int(os.getenv("HYBRID_RRF_K", "60"))
BM25_K1 = float(os.getenv("BM25_K1", "1.5"))
BM25_B = float(os.getenv("BM25_B", "0.75"))
RERANK_MODEL = os.getenv("RERANK_MODEL", "doubao-rerank-250615")
# Rerank 接口地址：留空时默认基于 LLM_BASE_URL 拼接 /rerank
# DashScope 用户需手动设为 https://dashscope.aliyuncs.com/compatible-api/v1/reranks
_default_rerank_url = f"{LLM_BASE_URL.rstrip('/')}/rerank" if LLM_BASE_URL else ""
RERANK_API_URL = os.getenv("RERANK_API_URL", _default_rerank_url)
# Rerank 可使用独立的 API Key：留空时回退到 LLM_API_KEY
RERANK_API_KEY = os.getenv("RERANK_API_KEY", "") or LLM_API_KEY
# API 分与规则先验融合：final = α·norm(api) + (1-α)·norm(rule)
RERANK_FUSION_ENABLED = os.getenv("RERANK_FUSION_ENABLED", "true").lower() == "true"
RERANK_FUSION_ALPHA = float(os.getenv("RERANK_FUSION_ALPHA", "0.7"))
# 无 instruct 的厂商（如 OpenRouter）用 query 前缀补旅行场景偏置；空字符串表示关闭
RERANK_QUERY_PREFIX = os.getenv(
    "RERANK_QUERY_PREFIX",
    "旅行攻略检索 优先具体景点与实用信息 避免简介与目录",
)
# instruct：auto=仅 DashScope URL 自动开启；always/never 强制；也可直接设 RERANK_INSTRUCT 文本
RERANK_USE_INSTRUCT = os.getenv("RERANK_USE_INSTRUCT", "auto").strip().lower()
RERANK_INSTRUCT = os.getenv(
    "RERANK_INSTRUCT",
    (
        "你是一个旅行攻略检索专家。"
        "给定一个旅行规划查询，从候选文档中检索出最具体、最详细、最能直接回答用户问题的片段。"
        "优先选择包含具体景点名称、活动推荐、实用信息的片段，"
        "避免选择泛化的目的地简介、文档开头等信息量低的片段。"
    ),
)


# Redis / 缓存配置
REDIS_ENABLED = os.getenv("REDIS_ENABLED", "false").lower() == "true"
REDIS_URL = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
REDIS_KEY_PREFIX = os.getenv("REDIS_KEY_PREFIX", "trip_planner")
REDIS_DEFAULT_TTL_SECONDS = int(os.getenv("REDIS_DEFAULT_TTL_SECONDS", "1800"))
REDIS_WEATHER_TTL_SECONDS = int(os.getenv("REDIS_WEATHER_TTL_SECONDS", "1800"))
REDIS_MAP_TTL_SECONDS = int(os.getenv("REDIS_MAP_TTL_SECONDS", "86400"))
REDIS_RAG_TTL_SECONDS = int(os.getenv("REDIS_RAG_TTL_SECONDS", "21600"))
REDIS_RERANK_TTL_SECONDS = int(os.getenv("REDIS_RERANK_TTL_SECONDS", "21600"))


# 高德地图配置
AMAP_API_KEY = os.getenv("AMAP_API_KEY", "")
AMAP_BASE_URL = os.getenv("AMAP_BASE_URL", "https://restapi.amap.com/v3")
AMAP_DEFAULT_CITY = os.getenv("AMAP_DEFAULT_CITY", "")
AMAP_TIMEOUT_SECONDS = int(os.getenv("AMAP_TIMEOUT_SECONDS", "20"))
ENABLE_AMAP_ENRICHMENT = os.getenv("ENABLE_AMAP_ENRICHMENT", "false").lower() == "true"


# Web Search / 联网检索配置
# provider: tavily | bocha | serper | duckduckgo
WEB_SEARCH_ENABLED = os.getenv("WEB_SEARCH_ENABLED", "true").lower() == "true"
WEB_SEARCH_PROVIDER = os.getenv("WEB_SEARCH_PROVIDER", "duckduckgo").strip().lower()
WEB_SEARCH_API_KEY = os.getenv("WEB_SEARCH_API_KEY", "")
WEB_SEARCH_BASE_URL = os.getenv("WEB_SEARCH_BASE_URL", "")
WEB_SEARCH_MAX_RESULTS = int(os.getenv("WEB_SEARCH_MAX_RESULTS", "5"))
WEB_SEARCH_TIMEOUT_SECONDS = int(os.getenv("WEB_SEARCH_TIMEOUT_SECONDS", "15"))
REDIS_WEB_SEARCH_TTL_SECONDS = int(os.getenv("REDIS_WEB_SEARCH_TTL_SECONDS", "3600"))
