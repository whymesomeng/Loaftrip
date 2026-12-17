# Loaftrip

> AI 智能旅行规划：LLM + RAG + 高德 POI + 网页证据补全，生成可保存、可导出、可智能调整的行程

[![GitHub](https://img.shields.io/badge/GitHub-whymesomeng%2FLoaftrip-blue)](https://github.com/whymesomeng/Loaftrip)

Loaftrip 面向中文旅行场景：用户输入目的地、日期、预算、人数、节奏、交通偏好与额外要求后，系统生成结构化行程，并补充地图点位、天气、预算拆分与可导出文档。

相比「只吐一段文案」的 Demo，本项目强调完整产品链路：

**规划表单 → 城市分级 → RAG / 动态候选 → 偏好约束 + 网页证据 → Agent 编排 → 行程装配 → 地图/天气 → 智能调整 → 历史与导出 → 评测中台 / 知识中台观测**

本仓库在 [智旅云图 / zhilv-yuntu](https://github.com/tutu-zzz/zhilv-yuntu) 基础上演进，重点补齐：

1. **额外要求真正影响选点**（不是只写进 Prompt）
2. **网页搜索变成结构化证据**（不是只把原文塞给模型）
3. **动态城市 Research→Plan→Verify 可观测编排**
4. **评测中台 + 知识版本门禁 + `/ops` 可观测**（发版有契约，检索有指标，漂移可告警）

> **数据边界**：6 城本地 Markdown 攻略仅供 RAG 参考；动态城市实体来自当次高德候选；网页证据用于软属性加权。门票、房价、营业状态均为规划估算，不保证实时可订。

---

## 项目亮点

| 亮点 | 说明 |
| --- | --- |
| 双路径规划 | curated（本地 RAG）与 dynamic（高德候选池）；动态 Planner **只输出 POI ID**，服务层校验回填，禁止乱编地名 |
| 偏好约束落地 | `PreferenceConstraints` 解析两景点密度、看海/日出排哪几天、本地菜、避网红等，进入打分与装配 |
| 网页主题证据 | 按激活主题检索并给候选打 `viral/local/landscape/family/quiet` 等分，直接改排序与换点 |
| 多阶段 Agent | Research → Plan → Verify；工具次数可控；前端 SSE 展示过程 |
| 智能调整 | 自然语言改某一天；支持「不想看海」换点；已绑定 POI 时软改说明 |
| 出行偏好 | 城际/市内交通写入行程与 tips；节奏控制每天景点/餐饮密度 |
| RAG 工程化 | Hybrid + Query Rewrite + Cross-encoder Rerank + **目的地隔离** + Redis 缓存 |
| **知识中台** | 攻略入库指纹版本、Chroma 快照、`published` / `gate_failed` 门禁、一键回滚 |
| **评测中台** | Eval Hub 分层 `gate` / `quality` / `effect`；报告归档带 `knowledge_version` + git sha |
| 运维可观测 | `/ops/summary`、趋势漂移、知识版本列表与回滚 |
| 地图与天气 | 高德 POI/路线/图片；结果页地图；天气提示 |
| Token / 预算 | Rewrite、Embedding、Rerank、Planner 分项 token；预算按天拆分 |
| 历史与导出 | SQLite 持久化；Markdown / 中文 PDF |
| 缓存加速 | 天气/地图/RAG/Rerank/网页搜索五类 Redis 缓存（可开关、可降级） |

---

## 缓存加速：完成了吗？命中情况如何？

### 结论

| 项 | 状态 |
| --- | --- |
| Redis 缓存能力 | ✅ **已完成**（代码就绪，可开关） |
| 覆盖范围 | ✅ 天气 / 高德地图 / RAG 检索结果 / Rerank 结果 / 网页搜索结果 |
| 优雅降级 | ✅ `REDIS_ENABLED=false` 或 Redis 挂掉时跳过缓存，主流程不中断 |
| 命中日志 | ✅ 有 `rag cache hit/miss`、`rerank cache hit/miss` 等日志 |
| 线上实时命中率面板 | ⏳ **未做**：`/ops` 暂无聚合 cache hit rate；需看日志或压测统计 |
| 本地默认 | 默认 `REDIS_ENABLED=false`；**Docker Compose 会打开 Redis** |

### 缓存分工

| 类型 | 实现 | 场景 | Key 形态（示意） | TTL 配置 |
| --- | --- | --- | --- | --- |
| 天气 | `weather_service.py` | 同城天气预报复用 | `weather:forecast:…` | `REDIS_WEATHER_TTL_SECONDS` |
| 地图 | `map_service.py` | 地理编码 / POI / 路线 | `map:geocode` / `map:place` / `map:route` | `REDIS_MAP_TTL_SECONDS` |
| RAG | `retriever.py` | 同 query+目的地+top_k | `rag:guide:{dest}:{query}:{top_k}` | `REDIS_RAG_TTL_SECONDS` |
| Rerank | `retriever.py` | 同 query + 候选集哈希 | `rerank:{query_hash}:{chunks_hash}` | `REDIS_RERANK_TTL_SECONDS` |
| 网页搜索 | `web_search_tool.py` | 同 query 搜索结果 | `web_search:{provider}:{query}:{limit}` | `REDIS_WEB_SEARCH_TTL_SECONDS` |

统一入口：`cache_service.py`（`get_cached_json` / `set_cached_json`，前缀默认 `trip_planner:`）。

### 已验证的加速效果（历史实验）

| 指标 | 无 Rerank | + Cross-encoder | + Rerank 缓存命中 |
| --- | ---: | ---: | ---: |
| Top1 Hit Rate | 80.0% | 93.3% | 93.3% |
| MRR | 0.889 | 0.967 | 0.967 |
| Avg Latency（首次） | ~462 ms | ~728 ms | ~655 ms |
| Avg Latency（**缓存命中**） | — | — | **~425 ms（约 -41.6%）** |

来源：`CHANGELOG` 对照实验。本机需 `REDIS_ENABLED=true` 并连上 Redis，日志出现 `cache hit` 才算命中。

### 如何确认自己环境命中了

1. `.env` 设 `REDIS_ENABLED=true`，启动 Redis（或 `docker compose up`）
2. 连续两次相同目的地/相近备注生成，或跑 `evaluate_rag_retrieval.py`
3. 后端日志应出现 `rag cache hit` / `rerank cache hit`（首次多为 miss）

---

## 评测中台（Eval Hub）

> 设计意图：把「能不能发版」「检索好不好」「端到端是否靠谱」拆成可组合的层，而不是混在一个脚本里。  
> 操作手册也可对照：[`backend/eval/README.md`](./backend/eval/README.md)

### 它解决什么问题

| 问题 | Eval Hub 做法 |
| --- | --- |
| 改了用例/知识结构会不会 silently 坏掉？ | `gate`：离线结构门禁，不依赖 LLM |
| 入库后检索质量够不够？ | `quality`：Top1 / MRR / 污染 / 延迟 |
| 真实规划链路还能不能跑通？ | `effect`：live 生成 + 断言 |
| 评测结果和哪次知识版本对应？ | 报告信封带 `knowledge_version`、`git_sha`，并归档到 `history/` |

### 分层与 Profile

代码注册在 `backend/app/eval_hub/catalog.py`（注释里也把它类比为「数据中台的分层注册」）。

| Profile | 包含层 | 用途 |
| --- | --- | --- |
| `gate` | `rag_structure` + `trip_golden` | **发版契约**：离线优先，CI/本地门禁 |
| `quality` | `rag_retrieval` | **检索质量**：需 Chroma + Embedding/Rerank |
| `effect` | `trip_live` | **端到端效果**：需 LLM / 地图等 |
| `full` | 以上全部 | 全栈验收 |
| 自定义 | `--layers …` | 覆盖 profile，按层点名跑 |

| 层 ID | 类型 | Runner | 测什么 |
| --- | --- | --- | --- |
| `rag_structure` | gate | `runners/rag_structure.py` | pytest：评测用例结构 + 知识库校验 |
| `trip_golden` | gate | `runners/trip_fixture.py` | 预制 itinerary/events 的结构性断言，**不调用 LLM** |
| `rag_retrieval` | quality | `runners/rag_retrieval.py` → `evaluate_rag_retrieval` | Top1/TopK 标题命中、MRR、噪声率、跨目的地污染、延迟、必需词覆盖 |
| `trip_live` | effect | `runners/trip_live.py` | 真实调用 `generate_trip_itinerary` / 动态规划，断言产物与工具事件 |

调度入口：`backend/app/eval_hub/hub.py` 的 `run_eval_hub()`；CLI：`backend/scripts/run_eval_hub.py`。

### 常用命令

```powershell
cd backend

# 发版门禁（离线）
python scripts/run_eval_hub.py --profile gate

# 检索质量（可设 Top1 下限，失败 exit 1）
python scripts/run_eval_hub.py --profile quality
python scripts/run_eval_hub.py --profile quality --min-top1-rate 0.9

# 端到端 live（可指定单个 case）
python scripts/run_eval_hub.py --profile effect
python scripts/run_eval_hub.py --layers trip_live --live-case live_dali_3d

# 全栈
python scripts/run_eval_hub.py --profile full

# 直接跑 RAG 评测脚本（不经 Hub 聚合也可）
python scripts/evaluate_rag_retrieval.py
```

常用参数：`--profile`、`--layers`、`--out`、`--fail-under`（行程层通过率）、`--min-top1-rate`（检索层）、`--live-case`。  
Hub 报告 `passed` → 进程 exit `0`，否则 `1`。

### 用例与报告落盘

| 输入 | 路径 |
| --- | --- |
| RAG 检索用例 | `backend/eval/rag_eval_cases.json` |
| 行程黄金集 | `backend/eval/trip_golden_cases.json` + `backend/eval/fixtures/` |
| Live 用例 | `backend/eval/trip_live_cases.json` |

| 输出 | 路径 | 含义 |
| --- | --- | --- |
| Hub 总报告 | `eval/reports/eval_hub_last.json` | 各层聚合、是否通过 |
| RAG 明细 | `eval/reports/rag_retrieval_last.json` | 哪个 case miss、Top1/MRR… |
| 黄金集 | `eval/reports/trip_last.json` | 离线行程断言 |
| Live | `eval/reports/trip_live_last.json` | 端到端断言 |
| 历史归档 | `eval/reports/history/*.json` | 时间戳 + kind + profile + `knowledge_version` + git sha |

报告信封字段（`archive.py`）：`report_kind`、`knowledge_version`、`git_sha`、`archive_path` 等，便于把「这一次分数」钉死到「那一版知识」。

### 本地最近一次 quality 指标

来源：`backend/eval/reports/rag_retrieval_last.json`（约 **2026-12-11**，18 条 case / 6 城）。

| 指标 | 数值 | 说明 |
| --- | ---: | --- |
| Top1 标题命中率 | **94.4%**（17/18） | 首条召回是否命中金标/关键词 |
| TopK 标题命中率 | **100%**（18/18） | TopK 内是否命中 |
| MRR | **0.972** | 平均倒数排名 |
| Noise Rate | **0** | 噪声片段占比 |
| 跨目的地污染 | **0** | 串城次数（目的地隔离是否生效） |
| 必需词覆盖 | **57/58** | 正向断言 |
| 平均延迟 | **~732 ms** | 含 embedding/rerank；是否命中缓存取决于当时 Redis |

### 上游优化轨迹（公开对照）

| 阶段 | Top1 | MRR | 备注 |
| --- | ---: | ---: | --- |
| 规则 Rewrite | 80.0% | 0.889 | 早期基线 |
| LLM Rewrite | 86.7% | 0.922 | — |
| + Cross-encoder Rerank | 93.3% | 0.967 | 质量升、延迟升 |
| + Rerank 缓存命中 | 93.3% | 0.967 | 延迟回落到 ~425 ms |

---

## 知识中台（知识版本 / 数据侧）

> 仓库里没有单独挂名「数据中台」的产品包；**知识运营能力**落在 RAG 入库、版本指纹、发布门禁、Chroma 快照与 `/ops` 上。  
> 可把它理解成旅行规划场景下的轻量 **知识中台**：内容进库 → 版本可追溯 → 质量门禁 → 可回滚 → 可观测。

### 沉淀城市与内容源

| 项 | 说明 |
| --- | --- |
| 覆盖城市 | 北京 / 成都 / 大理 / 三亚 / 厦门 / 西安（`guide_catalog.py`） |
| 原始内容 | `backend/data/` 下各城 Markdown 攻略 |
| 检索规则 | `backend/data/retrieval_rules.json`（`global_rules` + 分城 `triggers`→`keywords`） |
| 向量库 | Chroma：`backend/db/chroma_db` |
| 切片元数据 | 入库时写入 `destination`，在线检索 `where={"destination": …}` **隔离串城** |

### 知识版本生命周期

```text
攻略 / 规则变更
    → 计算内容指纹 content_hash
    → ingest 写入 Chroma
    → 状态 ingested
    → Eval Hub quality（rag_retrieval）
         ├─ 通过 → published + snapshot_chroma
         └─ 失败 → gate_failed
    → 可选 auto-rollback 恢复上一 published 快照
```

| 状态 | 含义 |
| --- | --- |
| `computed` | 已算出版本指纹 |
| `ingested` | 已写入向量库，尚未过质量门 |
| `published` | 质量门通过，可对外视为当前知识 |
| `gate_failed` | 质量门未过 |
| `rolled_back` | 已从快照回滚 |

指纹组成（`compute_content_fingerprint`）：攻略文件 SHA256 + 目的地集合 + Embedding 模型名 + Collection 名 + `retrieval_rules.json` → `version_id = content_hash[:12]`。

### 落盘与脚本

| 产物 | 路径 |
| --- | --- |
| 当前指针 | `backend/db/knowledge_version.json` |
| 历史清单 | `backend/db/knowledge_versions/{id}.json` |
| 向量快照 | `backend/db/chroma_snapshots/{id}/`（published 时拍，回滚用） |

| 脚本 | 作用 |
| --- | --- |
| `scripts/ingest_data.py` | 攻略切片入库 |
| `scripts/publish_knowledge_gate.py` | **发布门禁**：ingest → quality → `published` / `gate_failed`（可 `--auto-rollback`） |
| `scripts/clear_chroma.py` | 清库 |
| `scripts/rollback_knowledge_version.py` | 回滚到指定/上一 published |
| `scripts/validate_knowledge_base.py` | 知识结构校验 |

```powershell
cd backend

# 清库 + 入库 + 质量门 + 失败自动回滚
python scripts/publish_knowledge_gate.py --clear --min-top1-rate 0.9 --auto-rollback

# 已 ingest，只跑质量并发布/回滚
python scripts/publish_knowledge_gate.py --skip-ingest --auto-rollback
```

默认 Top1 阈值约 `0.9`；传负数可关闭阈值。环境变量也可配 `PUBLISH_AUTO_ROLLBACK` 等（见 `.env.example`）。

### 目的地隔离（知识质量硬约束）

1. 入库元数据带 `destination`
2. 向量查询带 `where={"destination": destination}`
3. Rerank / 回退打分惩罚错城片段
4. RAG 缓存 key 含目的地
5. Eval 统计 `cross_destination_pollution`（目标为 0）

### 在线 RAG 链路（沉淀城市）

```text
用户输入
  → Query Rewrite（LLM；403/失败则规则降级）
  → Embedding
  → Chroma 向量召回（+ BM25 Hybrid）
  → 噪声预过滤
  → Cross-encoder Rerank（可走 Redis）
  → top-k 片段交给 curated Planner
```

---

## 运维可观测（`/ops`）

后端启动后即可用。路由：`backend/app/api/routes/ops.py`。

| 方法 | 路径 | 看什么 |
| --- | --- | --- |
| GET | `/ops/summary` | 总览：当前知识版本、`publish_ready`、最近 Hub/RAG 报告、`eval.trend`、`drift_alert`、近期版本 |
| GET | `/ops/eval/trend` | Top1 / MRR / 延迟趋势；按 `knowledge_version` 对比；漂移告警（默认 Top1/MRR 下跌阈值 0.05） |
| GET | `/ops/knowledge/versions` | 版本列表（是否有快照、是否 current） |
| GET | `/ops/knowledge/versions/{id}` | 单版本详情 |
| POST | `/ops/knowledge/rollback` | 回滚到上一/指定 `published`（**需要快照**） |

```powershell
curl http://127.0.0.1:8000/ops/summary
curl "http://127.0.0.1:8000/ops/eval/trend?limit=30"
curl http://127.0.0.1:8000/ops/knowledge/versions
```

说明：`/ops` **目前不聚合 Redis 缓存命中率**；缓存命中仍看后端日志。

不启服务时，也可直接读 `eval/reports/*` 与 `db/knowledge_version*.json`。

---

## 当前完成度

| 模块 | 状态 | 说明 |
| --- | --- | --- |
| 沉淀城市 RAG 规划 | ✅ | 六城本地攻略 + 检索规则 |
| 动态城市 POI 规划 | ✅ | 候选充足可生成；省级需改具体城市 |
| Research→Plan→Verify | ✅ | SSE 可观测；`PLANNER_*` 可调轮次 |
| 偏好约束解析与装配 | ✅ | 密度 / 景观日 / 本地菜 / 避网红等 |
| 网页主题证据选点 | ✅ | 依赖搜索 Key；失败降级不阻断 |
| 智能调整 | ✅ | 含避海换点、两景点补下午景 |
| Redis 缓存层 | ✅ | 五类缓存；默认本地关、Compose 开 |
| 缓存命中率看板 | ⏳ | 仅有 hit/miss 日志，无聚合 API |
| 知识中台（版本/快照/门禁） | ✅ | ingest → quality → published / 回滚 |
| 评测中台 Eval Hub | ✅ | gate / quality / effect / full |
| `/ops` 可观测 | ✅ | summary / trend / versions / rollback |
| 地图 enrich / 天气 | ✅ | 受 Key 与开关影响 |
| 历史 / 导出 | ✅ | SQLite + Markdown/PDF |
| Docker Compose | ✅ | 前端 + 后端 + Redis |
| 大规模多城基准 | ⏳ | 有手工验证与定向单测，正式 30 城基准可扩展 |
| 效果截图橱窗 | ⏳ | `assets/showcase/` 待补 |

---

## 技术架构

### 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | Vue 3 · Vite · 高德 JS API |
| 接口 | FastAPI · Pydantic |
| Agent / LLM | 自研 AgentLoop · OpenAI-compatible Chat / Embedding / Rerank |
| RAG | ChromaDB · BM25 Hybrid · Cross-encoder Rerank |
| 知识运营 | `knowledge_version` · Chroma snapshot · publish gate |
| 评测 | Eval Hub 分层 Runner · 报告归档 · 趋势漂移 |
| 偏好 / 证据 | `trip_preference` · `web_preference_signals` |
| 持久化 | SQLite（用户行程） |
| 缓存 | Redis（可选） |
| 外部 | 高德 Web 服务 · Tavily 等联网搜索 |
| 部署 | Docker Compose · Nginx |

### 三类「数据」别混

| | SQLite | Redis | Chroma + 知识版本 |
| --- | --- | --- | --- |
| 存什么 | 用户保存的完整行程 | 短时可复用的中间结果 | 攻略切片与版本清单/快照 |
| 谁用 | `storage_service` | `cache_service` + weather/map/retriever/web_search | `vector_db` / `knowledge_version` / publish gate |
| 失败策略 | 影响历史读写 | 跳过缓存，主流程继续 | 影响 curated 检索与发布状态 |

### 核心分层

| 层级 | 关键路径 | 职责 |
| --- | --- | --- |
| 前端 | `frontend/src/views/*` | 规划 / 结果（SSE）/ 历史；地图与导出 |
| 接口层 | `backend/app/api/routes/` | trip / export / weather / **ops** |
| 服务层 | `backend/app/services/` | 城市分级、候选池、偏好、网页证据、装配、地图、天气、缓存、存储、导出、ops 摘要与趋势 |
| Agent 层 | `backend/app/agents/` | curated Planner；dynamic Research/Plan/Verify；工具策略与事件 |
| RAG / 知识层 | `backend/app/rag/` | 入库、检索、Rerank、**知识版本与快照** |
| 评测层 | `backend/app/eval_hub/`、`backend/eval/` | 分层评测、门禁、报告、用例 |
| 数据层 | `backend/data/`、`backend/db/` | 攻略 Markdown、检索规则、Chroma、版本与快照 |

### 系统数据流

```mermaid
flowchart TD
  Client[浏览器] --> Home[规划页 Home.vue]
  Home -->|TripRequest + SSE| TripAPI[trip.py]
  TripAPI --> Resolver[city_resolver_service]
  Resolver -->|curated| Curated[RAG + Planner]
  Resolver -->|dynamic| Pool[place_candidate_service]
  Pool --> Evidence[web_preference_signals]
  Evidence --> Agent[Research → Plan → Verify]
  Curated --> Assemble[trip_service 装配]
  Agent --> Assemble
  Assemble --> Pref[trip_preference 约束打分]
  Pref --> Map[map / weather enrich]
  Map --> Cache[(Redis 可选缓存)]
  Map --> Result[结果页 Result.vue]
  Result -->|智能调整| Edit[edit_trip_itinerary]
  Result --> Store[(SQLite 历史)]
  Result --> Export[Markdown / PDF]

  Guides[data/*.md + retrieval_rules] --> Ingest[ingest / publish_knowledge_gate]
  Ingest --> Chroma[(Chroma + knowledge_version)]
  Chroma --> Curated
  EvalHub[Eval Hub gate/quality/effect] --> Reports[eval/reports + history]
  Reports --> Ops["/ops summary & trend"]
  Chroma --> Ops
```

### 动态城市（未沉淀）

```text
行政区解析 → 采集景点/餐饮/住宿 POI
          → 意图/景观扩召回
          → 网页主题证据打标（避网红/本地菜/看海/亲子/清静…）
          → Research（天气+搜索，可并行）
          → Plan（只产出候选池内 POI ID）
          → Verify（可重试）
          → 服务层按 PreferenceConstraints 装配并回填实体
```

Agent 要点：

- `AgentLoop` + `MultiPhaseOrchestrator`：Research → Plan ↔ Verify
- `ToolPolicy`：工具白名单与次数上限（如 `web_search`、`resolve`、`fact_check`）
- 前端通过 SSE 订阅 `PHASE_*` / 工具事件
- 动态草稿 **只交 POI ID**，由 `trip_service` 校验回填，避免幻觉地名

可调：`PLANNER_RESEARCH_MAX_ITERATIONS`、`PLANNER_PLAN_MAX_ITERATIONS`、`PLANNER_VERIFY_MAX_RETRIES` 等（见 `.env.example`）。

---

## 偏好约束与网页证据（额外要求如何落地）

### PreferenceConstraints（`trip_preference.py`）

从「额外要求」解析出结构化约束，例如：

| 字段 | 含义 |
| --- | --- |
| `two_spots` | 一天两景点密度（上下午/下午晚上等） |
| `sea_view` / `sunrise` | `ThemeSchedule`：强制/允许哪些天安排景观 |
| `avoid_viral` | 避开网红店/景点 |
| `local_food` | 倾向本地菜 |

进入：`place_preference_score` 打分、日程装配 force/forbid、以及 Planner 的规划规则文本。  
**未提看海/日出时**：滨海点可作普通景点出现，不强制也不封杀。

### 网页主题证据（`web_preference_signals.py`）

| 主题 | 极性（示意） | 作用 |
| --- | --- | --- |
| `avoid_viral` | avoid | 降权网红打卡 |
| `local_food` | prefer | 抬升本地菜相关候选 |
| `landscape` | prefer | 看海/日出等相关 |
| `family` / `quiet` | prefer | 亲子、清静等软属性 |

流程：按激活主题构造查询 → 联网搜索（可缓存）→ 从摘要抽地名信号 → 写入 `pool.web_signals` → 选点加权。  
高德负责「真实地点」；网页负责「软属性」——不是把搜索原文整段塞进 Prompt 就算完事。

---

## 核心业务链路（逐步）

```text
1. 前端收集目的地 / 日期 / 预算 / 节奏 / 交通 / 额外要求
2. 后端 resolve_preference_constraints
3. city_resolver 判定 curated / dynamic / 不支持
4A curated：Rewrite → 检索（可缓存）→ Rerank（可缓存）→ Planner → 装配
4B dynamic：候选池 → 网页证据 → Research/Plan/Verify → 约束装配
5. 可选地图 enrich、预算、tips、token_usage
6. 结果页展示；可智能调整某一天
7. 保存 SQLite 或导出 Markdown/PDF
```

**额外要求示例**

- `需要一天两个景点，上午到下午、下午到晚上`
- `只有第一天看海和日出` / `第三天看海` / `后面几天看日出`
- `要当地特色菜，避开网红店和网红景点`
- 智能调整：`这一天不想看海和日出`

---

## 关键文件职责

### 后端

| 文件 | 职责 |
| --- | --- |
| `services/trip_service.py` | curated/dynamic 主装配；选点打分；智能编辑；tips |
| `services/trip_preference.py` | 偏好约束、景观日、密度、本地打分 |
| `services/web_preference_signals.py` | 网页主题检索 → 地名打标 → 选点加权 |
| `services/place_candidate_service.py` | 高德候选池、意图/景观扩召回、resolve |
| `services/city_resolver_service.py` | 目的地规范化与覆盖分级 |
| `services/cache_service.py` | Redis 懒加载、JSON 缓存、不可用降级 |
| `services/map_service.py` / `weather_service.py` | 高德 / 天气（带缓存） |
| `services/storage_service.py` / `export_service.py` | SQLite 历史；Markdown/PDF |
| `services/ops_summary_service.py` / `eval_trend_service.py` | `/ops` 摘要与趋势 |
| `agents/trip_planner_agent.py` | RAG Planner、动态草稿、单日编辑草稿 |
| `agents/`（AgentLoop / phases / tool_policy / events） | 多阶段编排、工具门禁、SSE 事件 |
| `agents/tools/rag_tool.py` | Query Rewrite（LLM / 规则） |
| `agents/tools/web_search_tool.py` | 联网搜索（带缓存） |
| `rag/retriever.py` | 召回、噪声过滤、Rerank、RAG/Rerank 缓存 |
| `rag/vector_db.py` | 切片入库、向量检索 |
| `rag/knowledge_version.py` | 版本指纹、published/gate_failed、快照与回滚 |
| `eval_hub/` | 分层目录、Hub 调度、各层 Runner、报告归档 |
| `scripts/run_eval_hub.py` | 评测中台 CLI |
| `scripts/publish_knowledge_gate.py` | 知识发布门禁 |
| `scripts/evaluate_rag_retrieval.py` | Top1/MRR/污染/延迟 |
| `api/routes/ops.py` | 运维 HTTP 接口 |

### 前端

| 文件 | 职责 |
| --- | --- |
| `views/Home.vue` | 规划表单、额外要求、SSE 过程 |
| `views/Result.vue` | 行程、智能调整、导出 |
| `views/History.vue` | 历史列表 |
| `components/AmapTripMap.vue` | 地图点位与路线 |
| `services/api.ts` | 后端 API 封装 |

---

## 仓库结构

```text
Loaftrip/
├── backend/
│   ├── app/
│   │   ├── agents/       # AgentLoop、多阶段、Planner、工具
│   │   ├── api/          # trip / export / weather / ops
│   │   ├── eval_hub/     # 评测中台（分层注册 + Runner）
│   │   ├── rag/          # 检索、入库、知识版本
│   │   └── services/     # 装配、候选、偏好、证据、缓存、ops…
│   ├── data/             # 攻略 Markdown、retrieval_rules.json
│   ├── db/               # chroma_db、knowledge_version*、snapshots
│   ├── eval/             # 用例、fixtures、reports/、操作说明 README
│   ├── scripts/          # ingest、publish gate、eval hub、rollback…
│   └── .env.example
├── frontend/
├── assets/showcase/
├── docker-compose.yaml
├── start.ps1
├── CHANGELOG.md
└── README.md
```

---

## 快速开始

### 本地开发

```powershell
cd backend
Copy-Item .env.example .env
# 填写 LLM / Embedding / Rerank / AMAP / WEB_SEARCH
# 若要启用缓存：REDIS_ENABLED=true，并确保本机 Redis 可连
pip install -r requirements.txt
uvicorn app.api.main:app --host 0.0.0.0 --port 8000
python scripts/ingest_data.py
# 可选：跑质量门并标记 published
# python scripts/publish_knowledge_gate.py --skip-ingest --min-top1-rate 0.9
```

```powershell
cd frontend
Copy-Item .env.example .env   # VITE_API_BASE_URL=http://127.0.0.1:8000
npm install
npm run dev
```

- 前端：http://127.0.0.1:5173  
- API 文档：http://127.0.0.1:8000/docs  
- 运维：http://127.0.0.1:8000/ops/summary  

### Docker Compose（自带 Redis）

```powershell
.\start.ps1
# 或 docker compose up --build -d
```

- 前端：http://localhost  
- 后端：http://localhost:8000  

环境变量完整模板：[`backend/.env.example`](./backend/.env.example)。

---

## 效果展示

截图放在 `assets/showcase/`。建议补充：规划页、结果页、智能调整、地图与导出。目录为空时可先省略图片引用。

---

## 开发提示

- **不要**提交 `backend/.env`。  
- LLM Rewrite 若 `403`：检查 Key/模型权限；会降级规则改写。  
- 网页证据依赖 `WEB_SEARCH_ENABLED` 与有效搜索 Key。  
- 要看缓存命中：开 Redis + `REDIS_ENABLED=true`，看后端 `cache hit` 日志。  
- 评测与知识发布细节：[`backend/eval/README.md`](./backend/eval/README.md)。  
- 上游：https://github.com/tutu-zzz/zhilv-yuntu  
- 本仓库：https://github.com/whymesomeng/Loaftrip  

更多历史见 [`CHANGELOG.md`](./CHANGELOG.md)。

---

## 致谢

- 原项目：[tutu-zzz/zhilv-yuntu（智旅云图）](https://github.com/tutu-zzz/zhilv-yuntu)  
- 高德开放平台、各 LLM / Embedding / 搜索服务提供方  

---

## License

若上游声明了开源协议，使用与再分发请遵循原协议及第三方服务条款。本仓库未单独附加新的 License 文件时，以你对外发布时的声明为准。
