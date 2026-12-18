# Loaftrip

> AI 智能旅行规划：LLM + RAG + 高德 POI + 网页证据补全，生成可保存、可导出、可智能调整的行程

[![GitHub](https://img.shields.io/badge/GitHub-whymesomeng%2FLoaftrip-blue)](https://github.com/whymesomeng/Loaftrip)
[![RAG Top1](https://img.shields.io/badge/RAG%20Top1-100%25-brightgreen)](#检索质量指标与优化轨迹)
[![MRR](https://img.shields.io/badge/MRR-1.000-brightgreen)](#检索质量指标与优化轨迹)
[![Eval Hub](https://img.shields.io/badge/Eval%20Hub-full%20PASS-success)](#评测中台eval-hub)

<p align="center">
  <img src="./assets/showcase/ui-dest-dali.jpg" alt="Loaftrip 目的地氛围（与前端规划页同源）" width="920" />
</p>

<p align="center"><sub>上图与前端「热门目的地 / 氛围 Hero」共用同一套城市配图（<code>frontend/public/images/destinations/</code>）</sub></p>

Loaftrip 面向中文旅行场景：用户在前端填写目的地、日期、预算、人数、节奏、交通偏好与额外要求后，后端生成结构化行程，并补充地图点位、天气、预算拆分与可导出文档。

相比「只吐一段文案」的 Demo，本项目强调完整产品链路：

**规划表单（含目的地图卡） → 城市分级 → RAG / 动态候选 → 偏好约束 + 网页证据 → Agent 编排 → 行程装配 → 地图/天气 → 结果页智能调整 → 历史与导出 → 评测中台 / 知识中台观测**

本仓库在 [智旅云图 / zhilv-yuntu](https://github.com/tutu-zzz/zhilv-yuntu) 基础上演进，重点补齐：

1. **额外要求真正影响选点**（不是只写进 Prompt）
2. **网页搜索变成结构化证据**（不是只把原文塞给模型）
3. **动态城市 Research→Plan→Verify 可观测编排**
4. **评测中台 + 知识版本门禁 + `/ops` 可观测**
5. **前端规划/结果/历史页可视化**：城市氛围图、热门目的地图卡、结果 Hero、智能调整快捷语

> **数据边界**：6 城本地 Markdown 攻略仅供 RAG 参考；动态城市实体来自当次高德候选；网页证据用于软属性加权。门票、房价、营业状态均为规划估算，不保证实时可订。

---

## 目录

- [效果展示（对齐真实前端）](#效果展示对齐真实前端)
- [前端页面说明](#前端页面说明)
- [当前指标速览](#当前指标速览)
- [检索质量指标与优化轨迹](#检索质量指标与优化轨迹)
- [项目亮点](#项目亮点)
- [技术架构](#技术架构)
- [核心业务链路](#核心业务链路)
- [偏好约束与网页证据](#偏好约束与网页证据)
- [评测中台（Eval Hub）](#评测中台eval-hub)
- [知识中台](#知识中台)
- [运维可观测 `/ops`](#运维可观测-ops)
- [缓存加速](#缓存加速)
- [完成度](#完成度)
- [快速开始](#快速开始)
- [关键文件与仓库结构](#关键文件与仓库结构)
- [开发提示](#开发提示)

---

## 效果展示（对齐真实前端）

README 配图与线上前端使用**同一套目的地素材**，保证「文档里看到的城市图」和「规划页热门目的地 / 结果页 Hero」一致。

### 六城目的地图卡（规划页「热门目的地」同源）

| 大理 | 北京 | 成都 |
| :---: | :---: | :---: |
| <img src="./assets/showcase/ui-dest-dali.jpg" width="260" alt="大理" /> | <img src="./assets/showcase/ui-dest-beijing.jpg" width="260" alt="北京" /> | <img src="./assets/showcase/ui-dest-chengdu.jpg" width="260" alt="成都" /> |
| 洱海 · 古城 | 故宫 · 长城 | 宽窄 · 慢生活 |

| 厦门 | 三亚 | 西安 |
| :---: | :---: | :---: |
| <img src="./assets/showcase/ui-dest-xiamen.jpg" width="260" alt="厦门" /> | <img src="./assets/showcase/ui-dest-sanya.jpg" width="260" alt="三亚" /> | <img src="./assets/showcase/ui-dest-xian.jpg" width="260" alt="西安" /> |
| 鼓浪屿 · 海风 | 海滩 · 度假 | 城墙 · 古迹 |

### 页面结构对照

| 前端页签 | 对应能力 | 视觉要点（当前实现） |
| --- | --- | --- |
| **规划** `Home.vue` | 填表 + SSE Agent 过程 + 开始规划 | 顶部城市氛围 Hero；六城图卡点选；偏好 Chip；额外要求快捷语；底部「开始规划」 |
| **结果** `Result.vue` | 行程 / 地图 / 天气 / 预算 / **智能调整** / 导出 | 目的地 Hero；侧栏保存导出；景点图与地图；智能调整快捷语（不想看海 / 节奏更轻松 / 当地特色菜） |
| **历史** `History.vue` | SQLite 已保存行程列表 | 顶部氛围 Hero；卡片打开/删除 |

本地预览示例结果页（无需真实生成）：

```text
http://127.0.0.1:5173/#demo-result
```

截真机图替换示意时，建议覆盖：

1. 规划页全貌（Hero + 热门目的地 + 表单 + 开始规划）
2. 结果页（Hero + 概览 + 地图）
3. 结果页「智能调整行程」卡片
4. 历史页列表

可选示意（架构 / 运维）：`assets/showcase/arch-flow.jpg`、`ops.jpg`。

---

## 前端页面说明

导航：顶栏「智能旅行助手」+ 分段控件 **规划 / 结果 / 历史**（`App.vue`）。整体为浅灰底 `#F2F2F7` + 白卡片 + 系统蓝 `#007AFF` 的 iOS 风格。

### 1. 规划页（`frontend/src/views/Home.vue`）

| 区块 | 内容 |
| --- | --- |
| 氛围 Hero | 根据目的地切换图片；展示「{城市}之旅 / N 天 · M 人 · 节奏」 |
| 热门目的地 | 大理/北京/成都/厦门/三亚/西安 图卡，点击写入目的地 |
| 目的地与日期 | 城市、起止日期、人数、旅行天数徽章 |
| 偏好设置 | 节奏/住宿/预算、城际与市内交通、旅行偏好与饮食 Chip（带图标） |
| 额外要求 | 快捷语：一天两个景点 / 第三天看海 / 当地特色菜 / 避开网红店 + 备注框 |
| Agent 过程 | 生成中 SSE 时间线、HITL 确认、中途 steer |
| 提交 | 「开始规划」；可取消 |

配图目录：`frontend/public/images/destinations/{dali,beijing,chengdu,xiamen,sanya,xian,default}.jpg`

### 2. 结果页（`frontend/src/views/Result.vue`）

| 区块 | 内容 |
| --- | --- |
| 目的地 Hero | 与规划页同源城市图 + 日期跨度 |
| 侧栏 | 返回规划 / 保存 / 历史；导出 PDF、Markdown |
| 行程概览 | summary、tips（可按天气过滤防晒类提示） |
| 预算明细 | 门票/酒店/餐饮/交通 + 按天花费 |
| 景点地图 | `AmapTripMap` |
| 天气 | 调用天气接口 |
| **智能调整** | 选择第 N 天 + 自然语言；快捷：「不想看海」「节奏更轻松」「当地特色菜」 |
| 点位明细 | 景点图（高德 `image_url`，失败占位） |
| 每日行程 | details 折叠：景点/餐饮/住宿/交通/备注 |

### 3. 历史页（`frontend/src/views/History.vue`）

氛围 Hero + 已保存行程卡片（打开详情 / 删除）。数据来自 SQLite（`storage_service`）。

---

## 当前指标速览

来源：`evaluate_rag_retrieval` / Eval Hub `quality`（**2026-12-18**，`knowledge_version=008d334df84d`，`git_sha=1c31fec`）。

| 指标 | 当前值 |
| --- | ---: |
| Cases / 目的地 | **18** / 三亚·北京·厦门·大理·成都·西安 |
| Top1 标题命中 | **18/18（100.0%）** |
| TopK 标题命中 | **18/18（100.0%）** |
| Legacy Top1 关键词命中 | **94.4%** |
| 必需词覆盖 | **57/58** |
| MRR | **1.000** |
| Noise Rate | **0.0%** |
| 跨目的地污染 | **0** |
| Avg Latency | **693.3 ms** |
| Embedding / Rerank prompt tokens | 1850 / 35035 |
| Eval Hub `full` | **PASS**（`rag_structure` + `trip_golden` + `rag_retrieval` + `trip_live`） |

归档：`backend/eval/reports/history/20261218T054217Z_rag_retrieval_quality_008d334df84d_1c31fec.json`

---

## 检索质量指标与优化轨迹

### 如何读这些数

| 指标 | 含义 |
| --- | --- |
| Top1 / TopK 标题命中 | 首条 / TopK 内是否命中金标标题（**主质量指标**） |
| Legacy Top1 关键词 | 兼容旧关键字判定，便于对照历史报告 |
| MRR | 命中结果平均倒数排名，越接近 1 排序越好 |
| Noise Rate | TopK 中噪声片段占比（如「文档开头」） |
| Cross-destination Pollution | 错城片段次数（目的地隔离是否生效） |
| Latency | Embedding + Hybrid 召回 + Rerank 平均耗时 |
| 必需词覆盖 | case 正向断言是否在攻略正文中出现 |

### 优化轨迹（相对基线逐步叠加）

| 阶段 | Top1 | MRR | Latency | 改了什么 |
| --- | ---: | ---: | ---: | --- |
| 规则级基线 | 80.0%（12/15） | 0.889 | ~462 ms | 关键词 Rewrite + 启发式 Rerank |
| + LLM Query Rewrite | 86.7%（13/15） | 0.922 | ~348 ms | LLM 提炼检索词；403/失败降级规则 |
| + Cross-encoder Rerank | 93.3%（14/15） | 0.967 | ~728 ms | DashScope 语义重排；噪声预过滤 |
| + Rerank Redis 缓存命中 | 93.3% | 0.967 | **~425 ms（约 −41.6%）** | 同 query + 候选哈希复用分数 |
| + Hybrid（Dense ∩ BM25 RRF）+ 目的地隔离 | ≈94–100%\* | ↑ | — | 混合召回；`destination` metadata 防串城 |
| + 用例/规则对齐 + 知识校验门禁 | **100%（18/18）** | **1.000** | **~693 ms** | 6 城 18 case；规则词与攻略对齐；Eval Hub `full` |

\* 中间阶段 case 集从 15→18，不完全同分布。前四行来自 `CHANGELOG` 同批 15-case 对照；最后一行为当前仓库实测。

### 相对上一公开点（2026-12-11 → 2026-12-18）

| 指标 | 上次 | **现在** | 变化 |
| --- | ---: | ---: | --- |
| Top1 标题命中 | 94.4%（17/18） | **100%（18/18）** | +5.6 pp |
| MRR | 0.972 | **1.000** | +0.028 |
| TopK / Noise / Pollution | 100% / 0 / 0 | 100% / 0 / 0 | 持平 |
| 必需词覆盖 | 57/58 | 57/58 | 持平 |
| Avg Latency | ~732 ms | **693.3 ms** | 略降 |

本期主要改动：

- **检索链路**：Hybrid RRF + Cross-encoder +（可选）RAG/Rerank 缓存
- **知识一致性**：成都规则「锦里」→「锦城公园」，`rag_structure` 门禁通过
- **评测资产**：补齐 `trip_golden_cases.json` / `trip_live_cases.json`，`full` 四层可跑通
- **产品侧**（不计入 Top1，但影响真实行程）：偏好约束日级落地、网页主题证据进打分、前端可视化

```powershell
cd backend
python scripts/evaluate_rag_retrieval.py
python scripts/run_eval_hub.py --profile quality
python scripts/run_eval_hub.py --profile full
```

---

## 项目亮点

| 亮点 | 说明 |
| --- | --- |
| 双路径规划 | curated（本地 RAG）与 dynamic（高德候选池）；动态 Planner **只输出 POI ID**，服务层校验回填 |
| 偏好约束落地 | `PreferenceConstraints`：两景点密度、看海/日出排哪几天、本地菜、避网红 → 打分与装配 |
| 网页主题证据 | `viral/local/landscape/family/quiet` 等分直接改排序与换点 |
| 多阶段 Agent | Research → Plan → Verify；工具次数可控；前端 SSE 展示 |
| 智能调整 | 自然语言改某一天；「不想看海」换点；结果页快捷语 |
| 前端可视化 | 城市氛围 Hero、六城图卡、结果 Hero、历史氛围图 |
| RAG 工程化 | Hybrid + Rewrite + Cross-encoder + 目的地隔离 + Redis |
| 知识中台 | 指纹版本、Chroma 快照、`published` / `gate_failed`、回滚 |
| 评测中台 | Eval Hub `gate` / `quality` / `effect`；报告带 `knowledge_version` + git sha |
| 地图 / 天气 / 导出 | 高德 enrich；SQLite 历史；Markdown / 中文 PDF |
| 缓存加速 | 天气·地图·RAG·Rerank·网页搜索五类（可开关、可降级） |

---

## 技术架构

### 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | Vue 3 · Vite · 高德 JS API · Ant Design Vue（部分交互） |
| 接口 | FastAPI · Pydantic · SSE（Agent 事件流） |
| Agent / LLM | 自研 AgentLoop · OpenAI-compatible Chat / Embedding / Rerank |
| RAG | ChromaDB · BM25 Hybrid（RRF）· Cross-encoder Rerank |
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
| 谁用 | `storage_service.py` | `cache_service.py` + weather/map/retriever/web_search | `vector_db` / `knowledge_version` / publish gate |
| 失败策略 | 影响历史读写 | 跳过缓存，主流程继续 | 影响 curated 检索与发布状态 |

### 核心分层

| 层级 | 关键路径 | 职责 |
| --- | --- | --- |
| 前端 | `frontend/src/views/*`、`App.vue` | 规划 / 结果（智能调整）/ 历史；地图；SSE |
| 接口层 | `backend/app/api/routes/` | trip / export / weather / **ops** |
| 服务层 | `backend/app/services/` | 城市分级、候选池、偏好、网页证据、装配、地图、天气、缓存、存储、导出、ops 摘要 |
| Agent 层 | `backend/app/agents/` | curated Planner；dynamic Research/Plan/Verify；工具策略与事件 |
| RAG / 知识层 | `backend/app/rag/` | 入库、检索、Rerank、知识版本与快照 |
| 评测层 | `backend/app/eval_hub/`、`backend/eval/` | 分层评测、门禁、报告、用例 |
| 数据层 | `backend/data/`、`backend/db/` | 攻略 Markdown、检索规则、Chroma、版本与快照 |

### 系统数据流

```mermaid
flowchart TD
  Client[浏览器 规划/结果/历史] --> Home[Home.vue 表单+图卡]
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
  Map --> Cache[(Redis 可选)]
  Map --> Result[Result.vue 结果+智能调整]
  Result -->|edit| Edit[edit_trip_itinerary]
  Result --> Store[(SQLite)]
  Result --> Export[Markdown / PDF]
  Guides[data/*.md + rules] --> Ingest[publish_knowledge_gate]
  Ingest --> Chroma[(Chroma + knowledge_version)]
  Chroma --> Curated
  EvalHub[Eval Hub] --> Reports[eval/reports]
  Reports --> Ops["/ops"]
  Chroma --> Ops
```

### curated 在线检索

```text
用户输入 → Query Rewrite（LLM；失败则规则降级）
        → Embedding
        → Hybrid 召回（向量 + BM25 RRF，按 destination 隔离）
        → 噪声预过滤
        → Cross-encoder Rerank（可走 Redis）
        → top-k 片段 → curated Planner
```

### dynamic 规划

```text
行政区解析 → 采集景点/餐饮/住宿 POI
          → 意图/景观扩召回
          → 网页主题证据打标
          → Research（天气+搜索）
          → Plan（仅候选池内 POI ID）
          → Verify（可重试）
          → PreferenceConstraints 装配并回填实体
```

Agent 要点：`AgentLoop` + `MultiPhaseOrchestrator`；`ToolPolicy` 限制工具次数；SSE 推送 `PHASE_*` / 工具事件；动态草稿禁止幻觉地名。

可调环境变量：`PLANNER_RESEARCH_MAX_ITERATIONS`、`PLANNER_PLAN_MAX_ITERATIONS`、`PLANNER_VERIFY_MAX_RETRIES` 等（见 `.env.example`）。

---

## 核心业务链路

```text
1. 前端收集目的地（可点选图卡）/ 日期 / 预算 / 节奏 / 交通 / 额外要求（可点快捷语）
2. 后端 resolve_preference_constraints
3. city_resolver → curated / dynamic / 不支持
4A curated：Rewrite → 检索 → Rerank → Planner → 装配
4B dynamic：候选池 → 网页证据 → Research/Plan/Verify → 约束装配
5. 可选地图 enrich、预算、tips、token_usage；SSE 回传过程
6. 结果页展示；可智能调整某一天
7. 保存 SQLite 或导出 Markdown/PDF
```

**额外要求示例**

- `需要一天两个景点，上午到下午、下午到晚上`
- `只有第一天看海和日出` / `第三天看海` / `后面几天看日出`
- `要当地特色菜，避开网红店和网红景点`
- 智能调整：`这一天不想看海和日出`

未提看海/日出时：滨海点可作普通景点，不强制也不封杀。

---

## 偏好约束与网页证据

### PreferenceConstraints（`trip_preference.py`）

| 字段 | 含义 |
| --- | --- |
| `two_spots` | 一天两景点密度 |
| `sea_view` / `sunrise` | `ThemeSchedule`：哪些天强制/允许景观 |
| `avoid_viral` | 避开网红店/景点 |
| `local_food` | 倾向本地菜 |

进入：`place_preference_score`、日程 force/forbid、Planner 规划规则文本。

### 网页主题证据（`web_preference_signals.py`）

| 主题 | 作用 |
| --- | --- |
| `avoid_viral` | 降权网红打卡 |
| `local_food` | 抬升本地菜相关 |
| `landscape` | 看海/日出等相关 |
| `family` / `quiet` | 亲子、清静等软属性 |

流程：激活主题 → 联网搜索（可缓存）→ 摘要抽地名 → `pool.web_signals` → 选点加权。  
高德 = 真实地点；网页 = 软属性（不是把搜索原文整段塞进 Prompt）。

---

## 评测中台（Eval Hub）

> 设计意图：把「能不能发版」「检索好不好」「端到端是否靠谱」拆成可组合的层。  
> 操作手册：[`backend/eval/README.md`](./backend/eval/README.md)

### 分层与 Profile

代码：`backend/app/eval_hub/catalog.py`。

| Profile | 包含层 | 用途 |
| --- | --- | --- |
| `gate` | `rag_structure` + `trip_golden` | **发版契约**（离线优先） |
| `quality` | `rag_retrieval` | 检索质量（需 Chroma + 模型） |
| `effect` | `trip_live` | 端到端 live（需 LLM / 地图） |
| `full` | 全部 | 全栈验收 |

| 层 ID | 类型 | 测什么 |
| --- | --- | --- |
| `rag_structure` | gate | pytest：用例结构 + 知识库校验（规则词必须命中攻略） |
| `trip_golden` | gate | 离线 fixture 断言，**不调用 LLM** |
| `rag_retrieval` | quality | Top1/TopK、MRR、噪声、污染、延迟、必需词 |
| `trip_live` | effect | 真实 `generate_trip_itinerary` + 断言 |

```powershell
cd backend
python scripts/run_eval_hub.py --profile gate
python scripts/run_eval_hub.py --profile quality --min-top1-rate 0.9
python scripts/run_eval_hub.py --layers trip_live --live-case live_dali_3d
python scripts/run_eval_hub.py --profile full
```

### 用例与报告

| 输入 | 路径 |
| --- | --- |
| RAG 用例 | `backend/eval/rag_eval_cases.json` |
| 行程黄金集 | `backend/eval/trip_golden_cases.json` + `fixtures/` |
| Live 用例 | `backend/eval/trip_live_cases.json` |

| 输出 | 路径 |
| --- | --- |
| Hub 总报告 | `eval/reports/eval_hub_last.json` |
| RAG 明细 | `eval/reports/rag_retrieval_last.json` |
| 黄金集 / Live | `trip_last.json` / `trip_live_last.json` |
| 历史归档 | `eval/reports/history/*.json`（含 `knowledge_version` + git sha） |

报告信封字段：`report_kind`、`knowledge_version`、`git_sha`、`archive_path`。

---

## 知识中台

仓库内没有单独挂名「数据中台」的包；知识运营落在 RAG 入库、版本指纹、发布门禁、Chroma 快照与 `/ops`。

### 沉淀城市

北京 / 成都 / 大理 / 三亚 / 厦门 / 西安（`guide_catalog.py`）。  
内容：`backend/data/*.md`；规则：`retrieval_rules.json`；向量：`backend/db/chroma_db`。

### 生命周期

```text
攻略/规则变更 → content fingerprint → ingest(ingested)
  → Eval Hub quality
       ├─ pass → published + snapshot_chroma
       └─ fail → gate_failed（可 --auto-rollback）
```

| 状态 | 含义 |
| --- | --- |
| `computed` / `ingested` | 已算指纹 / 已写入向量库 |
| `published` | 质量门通过 |
| `gate_failed` / `rolled_back` | 未过门 / 已回滚 |

指纹：攻略 SHA256 + 目的地 + Embedding 模型 + Collection + `retrieval_rules.json` → `version_id = hash[:12]`。

| 脚本 | 作用 |
| --- | --- |
| `ingest_data.py` | 切片入库 |
| `publish_knowledge_gate.py` | ingest → quality → published / 回滚 |
| `rollback_knowledge_version.py` | 回滚到 published 快照 |
| `validate_knowledge_base.py` | 结构校验 |

**目的地隔离**：入库 metadata → 检索 `where` → Rerank 惩罚错城 → 缓存 key 含目的地 → Eval 统计 pollution。

---

## 运维可观测 `/ops`

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/ops/summary` | 知识版本、`publish_ready`、最近评测、趋势、`drift_alert` |
| GET | `/ops/eval/trend` | Top1/MRR/延迟趋势；按版本对比；漂移阈值默认 0.05 |
| GET | `/ops/knowledge/versions` | 版本列表（快照 / current） |
| GET | `/ops/knowledge/versions/{id}` | 单版本详情 |
| POST | `/ops/knowledge/rollback` | 回滚到 published（**需快照**） |

```powershell
curl http://127.0.0.1:8000/ops/summary
curl "http://127.0.0.1:8000/ops/eval/trend?limit=30"
```

说明：`/ops` **暂无** Redis 缓存命中率聚合。

---

## 缓存加速

### 结论

| 项 | 状态 |
| --- | --- |
| Redis 五类缓存 | ✅ 已完成（天气/地图/RAG/Rerank/网页搜索） |
| 优雅降级 | ✅ Redis 关或挂掉不影响主流程 |
| hit/miss 日志 | ✅ |
| `/ops` 命中率看板 | ⏳ 未做 |
| 本地默认 | `REDIS_ENABLED=false`；Docker Compose 开 Redis |

统一入口：`cache_service.py`（前缀默认 `trip_planner:`）。

### 历史加速对照

| 指标 | 无 Rerank | + Cross-encoder | + Rerank 缓存命中 |
| --- | ---: | ---: | ---: |
| Top1 | 80.0% | 93.3% | 93.3% |
| MRR | 0.889 | 0.967 | 0.967 |
| Latency | ~462 ms | ~728 ms | **~425 ms（约 −41.6%）** |

确认命中：`REDIS_ENABLED=true` + Redis 就绪 → 日志出现 `rag cache hit` / `rerank cache hit`。

---

## 完成度

| 模块 | 状态 | 说明 |
| --- | --- | --- |
| 六城 curated RAG | ✅ | 本地攻略 + 检索规则 |
| 动态城市 POI 规划 | ✅ | 候选充足可生成 |
| Research→Plan→Verify | ✅ | SSE 可观测 |
| 偏好约束 + 网页证据 | ✅ | 进打分与装配 |
| 智能调整 | ✅ | 含避海换点与快捷语 |
| 前端可视化（Hero/图卡） | ✅ | 规划/结果/历史 |
| Redis 五类缓存 | ✅ | 命中率看板 ⏳ |
| 知识版本门禁 | ✅ | ingest → published / 回滚 |
| Eval Hub + `/ops` | ✅ | gate/quality/effect |
| 历史 / 导出 / Docker | ✅ | — |
| 大规模多城基准 | ⏳ | 可扩展 |
| README 真机全页截图 | ⏳ | 可用 `#demo-result` 自截替换 |

---

## 快速开始

### 本地开发

```powershell
cd backend
Copy-Item .env.example .env
# 填写 LLM / Embedding / Rerank / AMAP / WEB_SEARCH
# 启用缓存：REDIS_ENABLED=true 并启动 Redis
pip install -r requirements.txt
uvicorn app.api.main:app --host 0.0.0.0 --port 8000
python scripts/ingest_data.py
# 可选发布门禁：
# python scripts/publish_knowledge_gate.py --skip-ingest --min-top1-rate 0.9
```

```powershell
cd frontend
Copy-Item .env.example .env   # VITE_API_BASE_URL=http://127.0.0.1:8000
npm install
npm run dev
```

| 入口 | URL |
| --- | --- |
| 前端规划页 | http://127.0.0.1:5173 |
| 示例结果页 | http://127.0.0.1:5173/#demo-result |
| API 文档 | http://127.0.0.1:8000/docs |
| 运维摘要 | http://127.0.0.1:8000/ops/summary |

### Docker Compose（自带 Redis）

```powershell
.\start.ps1
# 或 docker compose up --build -d
```

环境变量完整模板：[`backend/.env.example`](./backend/.env.example)。

---

## 关键文件与仓库结构

### 后端

| 文件 | 职责 |
| --- | --- |
| `services/trip_service.py` | curated/dynamic 主装配；选点；智能编辑；tips |
| `services/trip_preference.py` | 偏好约束、景观日、密度、打分 |
| `services/web_preference_signals.py` | 网页主题 → 选点加权 |
| `services/place_candidate_service.py` | 高德候选池、扩召回 |
| `services/city_resolver_service.py` | 目的地分级 |
| `services/cache_service.py` | Redis JSON 缓存 |
| `services/map_service.py` / `weather_service.py` | 地图 / 天气（带缓存） |
| `services/storage_service.py` / `export_service.py` | 历史 / Markdown·PDF |
| `services/ops_summary_service.py` / `eval_trend_service.py` | `/ops` |
| `agents/trip_planner_agent.py` | Planner / 动态草稿 / 单日编辑 |
| `agents/`（loop / phases / tool_policy / events） | 多阶段与 SSE |
| `rag/retriever.py` | Hybrid / Rerank / 缓存 |
| `rag/knowledge_version.py` | 版本 / 快照 / 回滚 |
| `eval_hub/` + `scripts/run_eval_hub.py` | 评测中台 |
| `scripts/publish_knowledge_gate.py` | 知识发布门禁 |
| `api/routes/ops.py` | 运维 HTTP |

### 前端

| 文件 | 职责 |
| --- | --- |
| `App.vue` | 规划/结果/历史切换；`#demo-result` 示例行程 |
| `views/Home.vue` | 规划表单、Hero、图卡、SSE |
| `views/Result.vue` | 结果、地图、智能调整、导出 |
| `views/History.vue` | 历史列表 |
| `components/AmapTripMap.vue` | 地图 |
| `public/images/destinations/` | 六城 + 默认氛围图 |

### 仓库树

```text
Loaftrip/
├── assets/showcase/                 # README 配图（含与前端同源的 ui-dest-*）
├── backend/
│   ├── app/{agents,api,eval_hub,rag,services}/
│   ├── data/                        # 攻略 Markdown、retrieval_rules.json
│   ├── db/                          # chroma、knowledge_version*、snapshots
│   ├── eval/                        # 用例、fixtures、reports、README
│   └── scripts/                     # ingest、publish gate、eval hub…
├── frontend/
│   ├── public/images/destinations/  # 规划/结果页真实配图
│   └── src/{views,components,services}/
├── docker-compose.yaml
├── start.ps1
├── CHANGELOG.md
└── README.md
```

---

## 开发提示

- **不要**提交 `backend/.env`
- LLM Rewrite `403`：检查 Key/模型权限；会降级规则改写
- 网页证据依赖 `WEB_SEARCH_ENABLED` 与有效搜索 Key
- 缓存命中：开 Redis + `REDIS_ENABLED=true`，看 `cache hit` 日志
- 评测与发布：[`backend/eval/README.md`](./backend/eval/README.md)
- 前端示例结果：`/#demo-result`（便于截图对齐 README）
- 上游：https://github.com/tutu-zzz/zhilv-yuntu  
- 本仓库：https://github.com/whymesomeng/Loaftrip  
- 更多历史：[`CHANGELOG.md`](./CHANGELOG.md)

---

## 致谢

- 原项目：[tutu-zzz/zhilv-yuntu（智旅云图）](https://github.com/tutu-zzz/zhilv-yuntu)
- 高德开放平台、各 LLM / Embedding / 搜索服务提供方

## License

若上游声明了开源协议，使用与再分发请遵循原协议及第三方服务条款。本仓库未单独附加新的 License 文件时，以你对外发布时的声明为准。
