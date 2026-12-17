# Loaftrip

> AI 智能旅行规划：LLM + RAG + 高德 POI + 网页证据补全，生成可保存、可导出、可智能调整的行程

[![GitHub](https://img.shields.io/badge/GitHub-whymesomeng%2FLoaftrip-blue)](https://github.com/whymesomeng/Loaftrip)

Loaftrip 面向中文旅行场景：用户输入目的地、日期、预算、人数、节奏、交通偏好与额外要求后，系统生成结构化行程，并补充地图点位、天气、预算拆分与可导出文档。

相比「只吐一段文案」的 Demo，本项目强调完整产品链路：**规划 → 检索/候选 → Agent 编排 → 偏好落地 → 地图补全 → 智能调整 → 历史与导出 → 评测观测**。

本仓库在 [智旅云图 / zhilv-yuntu](https://github.com/tutu-zzz/zhilv-yuntu) 基础上演进，重点补齐「额外要求真正影响选点」与「网页搜索变成结构化证据」两条能力。

> **数据边界**：6 城本地 Markdown 攻略仅供 RAG 参考；动态城市实体来自当次高德候选；网页证据用于软属性加权。门票、房价、营业状态均为规划估算，不保证实时可订。

---

## 项目亮点

- **双路径规划**：沉淀城市走本地 RAG；其他可识别城市走高德景点/餐饮/住宿候选池 + 动态 Planner（POI ID 受约束，禁止模型乱编地名）
- **偏好约束落地**：`PreferenceConstraints` 解析备注（两景点密度、看海/日出排哪几天、本地菜、避网红等），参与打分与装配，而不是只写进 Prompt
- **网页证据补全**：高德负责「有哪些真实地点」；网页按主题检索并给候选打标（避网红 / 本地菜 / 看海 / 亲子 / 清静），再进入排序与换点
- **Research → Plan → Verify**：动态城市多阶段 Agent，工具策略可控，前端 SSE 展示过程事件
- **智能调整**：自然语言改某一天；支持「不想看海」等换点；已绑定 POI 时软改说明，换点指令可换实体
- **出行偏好**：城际/市内交通写入行程与 tips；节奏控制每天景点与餐饮密度
- **RAG 工程化**：Hybrid 检索 + Query Rewrite + Cross-encoder Rerank + 目的地隔离 + Redis 缓存
- **地图与天气**：高德 POI / 路线 / 图片；结果页地图可视化；天气提示
- **预算与 Token**：预算按天拆分；Query Rewrite / Embedding / Rerank / Planner token 可统计
- **历史与导出**：保存 / 打开 / 删除；Markdown 与中文 PDF
- **评测中台**：Eval Hub（gate / quality / effect）+ 知识版本门禁 + `/ops` 观测

---

## 评测指标（本地最近一次 quality 报告）

来源：`backend/eval/reports/rag_retrieval_last.json`（生成时间约 **2026-12-11**，18 条 case / 6 城）。换 Embedding、改写规则或知识版本后请重跑更新。

| 指标 | 数值 | 说明 |
| --- | ---: | --- |
| Top1 标题命中率 | **94.4%**（17/18） | 首条召回标题是否命中金标/关键词 |
| TopK 标题命中率 | **100%**（18/18） | TopK 内是否命中 |
| MRR | **0.972** | 平均倒数排名 |
| Noise Rate | **0** | 噪声片段占比 |
| 跨目的地污染 | **0** | 检索结果串城次数 |
| 必需词覆盖 | **57/58** | 评估正向断言覆盖 |
| 平均延迟 | **~732 ms** | 单 case 检索链路均时（含 embedding/rerank） |

上游历史对照（原项目公开数据，环境不同，仅作参考）：

| 阶段 | Top1 | MRR | 备注 |
| --- | ---: | ---: | --- |
| 规则 Rewrite | 80.0% | 0.889 | 上游早期 |
| LLM Rewrite | 86.7% | 0.922 | 上游 |
| + Cross-encoder Rerank | 93.3% | 0.967 | 上游；缓存命中延迟可再降 |

重跑：

```powershell
cd backend
python scripts/evaluate_rag_retrieval.py
python scripts/run_eval_hub.py --profile quality
```

观测：`GET /ops/summary`、`GET /ops/eval/trend`、`GET /ops/knowledge/versions`

---

## 当前完成度

| 模块 | 状态 | 说明 |
| --- | --- | --- |
| 沉淀城市 RAG 规划 | ✅ 可用 | 北京 / 成都 / 大理 / 三亚 / 厦门 / 西安 |
| 动态城市 POI 规划 | ✅ 可用 | 行政区可解析且候选充足；省级需改具体城市 |
| Research→Plan→Verify | ✅ 可用 | SSE 事件流；轮次可由 `PLANNER_*` 调节 |
| 偏好约束解析与装配 | ✅ 可用 | 密度 / 景观日 / 本地菜 / 避网红等 |
| 网页主题证据选点 | ✅ 可用 | 依赖 `WEB_SEARCH_*`；失败时降级不阻断 |
| 智能调整 | ✅ 可用 | 含避海换点、两景点补下午景 |
| 地图 enrich / 天气 | ✅ 可用 | 受 `ENABLE_AMAP_ENRICHMENT` 与 Key 影响 |
| 历史 / 导出 | ✅ 可用 | SQLite + Markdown/PDF |
| Eval Hub / `/ops` | ✅ 可用 | gate / quality / effect |
| Docker Compose | ✅ 可用 | 前端 + 后端 + Redis |
| 大规模多城基准评测 | ⏳ 部分 | 有手工验证与定向单测；正式 30 城基准仍可扩展 |
| 效果截图橱窗 | ⏳ 待补 | `assets/showcase/` 可自行补充 |

---

## 技术架构

### 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | Vue 3 · Vite · 高德 JS API |
| 接口 | FastAPI · Pydantic |
| Agent / LLM | 自研 AgentLoop · OpenAI-compatible Chat / Embedding / Rerank |
| RAG | ChromaDB · BM25 Hybrid · Cross-encoder Rerank |
| 偏好 / 证据 | `trip_preference` · `web_preference_signals` |
| 存储 | SQLite（行程）· Redis（可选缓存） |
| 外部 | 高德 Web 服务 · Tavily 等联网搜索 |
| 部署 | Docker Compose · Nginx |

### 核心分层

| 层级 | 关键路径 | 职责 |
| --- | --- | --- |
| 前端 | `frontend/src/views/*` | 规划 / 结果（SSE）/ 历史；地图与导出 |
| 接口层 | `backend/app/api/routes/` | trip / export / weather / ops |
| 服务层 | `backend/app/services/` | 城市分级、候选池、偏好、网页证据、行程装配、地图、天气、存储、导出 |
| Agent 层 | `backend/app/agents/` | curated Planner；dynamic Research/Plan/Verify；工具与策略 |
| RAG 层 | `backend/app/rag/` | 入库、检索、Rerank、知识版本 |
| 评测层 | `backend/app/eval_hub/`、`backend/eval/` | 分层评测、门禁、报告 |
| 数据层 | `backend/data/` | 本地攻略 Markdown、检索规则 |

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
  Map --> Result[结果页 Result.vue]
  Result -->|智能调整| Edit[edit_trip_itinerary]
  Result --> Store[SQLite 历史]
  Result --> Export[Markdown / PDF]
```

---

## 核心业务链路

```text
1. 用户填写目的地 / 日期 / 预算 / 节奏 / 交通 / 额外要求
2. 后端解析 PreferenceConstraints（密度、景观日、本地菜、避网红…）
3. 城市覆盖分级
   - curated：Query Rewrite → Hybrid 检索 → Rerank → Planner → 装配
   - dynamic：采集 POI 候选 → 网页主题证据打标
              → Research（天气+搜索并行）→ Plan（POI ID）→ Verify
              → 按约束装配（景观日强制滨海 / 非景观日避滨海等）
4. 可选地图 enrich、预算与 tips 生成
5. 前端展示行程 / 地图 / 天气；可智能调整某一天
6. 保存历史或导出文档
```

**额外要求示例**

- `需要一天两个景点，上午到下午、下午到晚上`
- `只有第一天看海和日出` / `第三天看海` / `后面几天看日出`
- `要当地特色菜，避开网红店和网红景点`
- 智能调整：`这一天不想看海和日出`

---

## 关键文件职责

**后端**

| 文件 | 职责 |
| --- | --- |
| `services/trip_service.py` | curated / dynamic 主装配；选点打分；智能编辑；tips |
| `services/trip_preference.py` | 偏好约束解析、景观日、密度、本地打分 |
| `services/web_preference_signals.py` | 网页主题检索 → 地名打标 → 供选点加权 |
| `services/place_candidate_service.py` | 高德候选池、意图/景观扩召回、resolve |
| `services/city_resolver_service.py` | 目的地规范化与 curated/dynamic/不支持分级 |
| `agents/trip_planner_agent.py` | RAG Planner、动态草稿、单日编辑草稿 |
| `agents/`（AgentLoop / tools） | Research/Plan/Verify 工具调用与门禁 |
| `agents/tools/rag_tool.py` | Query Rewrite（LLM / 规则降级） |
| `rag/retriever.py` | 召回、噪声过滤、Rerank、缓存 |
| `rag/vector_db.py` | 切片入库、向量检索、embedding usage |
| `services/map_service.py` | 高德 POI / 路线 / 图片 enrich |
| `services/storage_service.py` | SQLite 行程持久化 |
| `services/export_service.py` | Markdown / PDF |
| `eval_hub/` + `scripts/run_eval_hub.py` | 分层评测与门禁 |
| `scripts/evaluate_rag_retrieval.py` | Top1 / MRR / 污染 / 延迟等 |

**前端**

| 文件 | 职责 |
| --- | --- |
| `views/Home.vue` | 规划表单、额外要求、SSE 过程 |
| `views/Result.vue` | 行程展示、智能调整、导出入口 |
| `views/History.vue` | 历史列表 |
| `components/AmapTripMap.vue` | 地图点位与路线 |
| `services/api.ts` | 后端 API 封装 |

---

## 仓库结构（精简）

```text
Loaftrip/
├── backend/
│   ├── app/agents|api|eval_hub|rag|services/
│   ├── data/                 # 攻略与 retrieval_rules.json
│   ├── eval/                 # 用例与 reports/
│   ├── scripts/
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

```powershell
cd backend
Copy-Item .env.example .env
# 填写 LLM / Embedding / Rerank / AMAP / WEB_SEARCH
pip install -r requirements.txt
uvicorn app.api.main:app --host 0.0.0.0 --port 8000
python scripts/ingest_data.py   # 首次或换 Embedding 后
```

```powershell
cd frontend
Copy-Item .env.example .env     # VITE_API_BASE_URL=http://127.0.0.1:8000
npm install
npm run dev
```

- 前端：http://127.0.0.1:5173  
- API 文档：http://127.0.0.1:8000/docs  
- 运维：http://127.0.0.1:8000/ops/summary  

Docker：

```powershell
.\start.ps1
# 或 docker compose up --build -d
```

环境变量要点见 [`backend/.env.example`](./backend/.env.example)。`PLANNER_*` 可调规划轮次与耗时。

---

## 效果展示

截图放在 `assets/showcase/`。目录为空时可先略过；建议补充：规划页、结果页、智能调整、地图与导出。

---

## 开发提示

- 不要提交 `backend/.env`。  
- LLM Rewrite 若 `403`，检查 Key/模型权限；会降级规则改写。  
- 网页证据依赖 `WEB_SEARCH_ENABLED` 与有效搜索 Key。  
- 上游：https://github.com/tutu-zzz/zhilv-yuntu  
- 本仓库：https://github.com/whymesomeng/Loaftrip  

更多历史变更见 [`CHANGELOG.md`](./CHANGELOG.md)。

---

## 致谢

- 原项目：[tutu-zzz/zhilv-yuntu（智旅云图）](https://github.com/tutu-zzz/zhilv-yuntu)  
- 高德开放平台、各 LLM / Embedding / 搜索服务提供方  

---

## License

若上游声明了开源协议，使用与再分发请遵循原协议及第三方服务条款。本仓库未单独附加新的 License 文件时，以你对外发布时的声明为准。
