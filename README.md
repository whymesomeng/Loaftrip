# Loaftrip

> AI 智能旅行规划：LLM + RAG + 高德 POI + 网页证据补全，生成可保存、可导出、可智能调整的行程

[![GitHub](https://img.shields.io/badge/GitHub-whymesomeng%2FLoaftrip-blue)](https://github.com/whymesomeng/Loaftrip)

Loaftrip 面向中文旅行场景：输入目的地、日期、预算、人数、节奏、交通偏好与**额外要求**后，系统生成结构化行程，并补充地图点位、天气、预算拆分与文档导出。

本仓库在开源项目 [智旅云图 / zhilv-yuntu](https://github.com/tutu-zzz/zhilv-yuntu) 基础上演进，重点强化：

- **偏好真正落地**：不只写进 Prompt，而是解析成约束并参与选点
- **网页搜索补证据**：高德负责真实地点，网页负责软属性（避网红、本地菜、亲子、清静、看海等）并打到候选上
- **动态城市 Agent**：Research → Plan → Verify，可观测、可纠偏
- **评测与运维**：Eval Hub + `/ops`，不依赖外部 tracing 平台

---

## 和上游的主要差异（当前工作区）

| 方向 | 说明 |
| --- | --- |
| 额外要求解析 | `PreferenceConstraints`：两景点密度、看海/日出排哪几天、本地菜、避网红等 |
| 看海 / 日出 | 可指定「第 N 天 / 后面几天 / 最后一天」；未提及时不强制也不封杀滨海点 |
| 网页证据 | 按激活主题检索 → 地名打标 → 进入候选排序与装配（避免「只把搜索原文塞给模型」） |
| 智能调整 | 支持「这一天不想看海」等换点指令；已绑定 POI 时软改说明，换点类指令可换实体 |
| 出行偏好 | 城际 / 市内交通写入行程与 tips；轻松节奏默认可稀疏，备注要求两景点时强制上下午 |
| Agent / 性能 | 动态路径并行天气与搜索；`PLANNER_*` 控制轮次与 resolve 上限 |

---

## 功能概览

| 能力 | 说明 |
| --- | --- |
| 双路径规划 | **沉淀城市**走本地 RAG + Planner；**其他可识别城市**走高德候选池 + 动态 Planner |
| Agent 编排 | 动态城市：Research → Plan → Verify（工具策略、SSE 事件流、可选纠偏） |
| 偏好与证据 | 备注 → 约束 → 候选打分；网页主题证据参与选点 |
| RAG | Hybrid 检索 + Query Rewrite + Rerank；目的地 metadata 隔离 |
| 地图与天气 | 高德 POI / 路线 / 天气；Redis 可选缓存 |
| 前端闭环 | 规划页（SSE 时间线）→ 结果页 → 智能调整 → 历史与导出 |
| 评测中台 | Eval Hub（gate / quality / effect）+ 知识版本门禁 + `/ops` |
| 容器化 | Docker Compose：前端 Nginx + 后端 FastAPI + Redis |

**沉淀攻略城市（RAG）**：北京、成都、大理、三亚、厦门、西安。  
**动态城市**：行政区可解析且 POI 候选充足时生成；普通省级目的地需改为具体城市。

> **数据边界**：本地 Markdown 攻略仅作参考；动态城市实体来自当次高德候选；网页证据用于软属性加权，不保证攻略时效。门票、房价、营业状态均为规划估算。

---

## 技术栈

- **后端**：FastAPI · Pydantic · SQLAlchemy · SQLite  
- **Agent / LLM**：自研 AgentLoop + 多阶段编排 · OpenAI-compatible Chat / Embedding / Rerank  
- **RAG**：ChromaDB · BM25 Hybrid · 知识版本与快照  
- **偏好与证据**：`trip_preference` 约束解析 · `web_preference_signals` 网页主题打标  
- **缓存**：Redis（可选）  
- **外部**：高德 Web 服务 · 联网搜索（如 Tavily）  
- **前端**：Vue 3 · Vite · 高德 JS API  
- **部署**：Docker Compose  

---

## 仓库结构（精简）

```text
Loaftrip/
├── backend/
│   ├── app/
│   │   ├── agents/          # AgentLoop、Research/Plan/Verify、工具
│   │   ├── api/             # trip / export / weather / ops
│   │   ├── eval_hub/        # 评测中台
│   │   ├── rag/             # 检索、入库、知识版本
│   │   └── services/        # 行程装配、候选池、偏好、网页证据、地图等
│   ├── data/                # 本地攻略 Markdown
│   ├── eval/                # 评测用例
│   ├── scripts/             # ingest / eval / publish 等
│   ├── Dockerfile
│   └── .env.example
├── frontend/                # Vue 应用 + Nginx 镜像
├── docker-compose.yaml
├── start.ps1
└── README.md
```

评测细节见 [`backend/eval/README.md`](./backend/eval/README.md)。

---

## 快速开始

命令均在仓库根目录执行。请先准备 `backend/.env`（**不要提交真实 Key**）。

```powershell
cd backend
Copy-Item .env.example .env
# 编辑 .env：LLM / Embedding / Rerank / 高德 / 搜索等
```

### 方式一：本地开发

**后端**（Python 3.11+）：

```powershell
cd backend
pip install -r requirements.txt
uvicorn app.api.main:app --host 0.0.0.0 --port 8000
```

首次或更换 Embedding 后入库：

```powershell
cd backend
python scripts/ingest_data.py
```

**前端**（另开终端，Node.js）：

```powershell
cd frontend
Copy-Item .env.example .env   # 本机将 VITE_API_BASE_URL 设为 http://127.0.0.1:8000
npm install
npm run dev
```

- 前端：http://127.0.0.1:5173  
- API 文档：http://127.0.0.1:8000/docs  
- 运维摘要：http://127.0.0.1:8000/ops/summary  

本地默认 `REDIS_ENABLED=false` 也可运行。

### 方式二：Docker Compose

需安装 [Docker Desktop](https://www.docker.com/products/docker-desktop/)。

```powershell
# 确保已有 backend/.env
.\start.ps1
# 或
docker compose up --build -d
```

- 前端：http://localhost  
- 后端：http://localhost:8000  
- API 文档：http://localhost:8000/docs  

停止：`docker compose down`

```powershell
docker compose exec backend python scripts/ingest_data.py
docker compose exec backend python scripts/run_eval_hub.py --profile quality
docker compose logs -f backend
```

---

## 环境变量（要点）

完整模板见 [`backend/.env.example`](./backend/.env.example)。至少配置：

| 变量 | 用途 |
| --- | --- |
| `LLM_*` | Chat 规划 / Query Rewrite |
| `EMBEDDING_*` / `RERANK_*` | 向量与重排 |
| `AMAP_API_KEY` | 地图 / 天气 / 动态候选 |
| `WEB_SEARCH_*` | Research 联网 + **偏好证据补全** |
| `REDIS_*` | 可选缓存 |
| `PLANNER_*` | 规划轮次、resolve 上限、意图扩召回等 |

前端 Docker 构建使用 `VITE_API_BASE_URL=/api`，由 Nginx 反代后端。

---

## 规划链路（当前）

```text
用户提交 TripRequest（含 special_notes）
  → 解析 PreferenceConstraints（密度 / 看海日出天数 / 本地菜 / 避网红…）
  → 城市覆盖分级（curated / dynamic / …）
  → curated：RAG + Planner → 装配
  → dynamic：
        候选池采集（意图扩召回 + 景观扩召回）
        网页主题证据打标（激活的 soft prefs）
        Research → Plan → Verify
        按约束装配（景观日强制/非景观日避滨海等）
  →（可选）地图 enrich
  → 返回 Itinerary + SSE Agent 事件
```

**额外要求示例**（写在备注里更稳）：

- `需要一天两个景点，上午到下午、下午到晚上`
- `只有第一天看海和日出` / `第三天看海` / `后面几天看日出`
- `要当地特色菜，避开网红店和网红景点`
- 智能调整：`这一天不想看海和日出`

---

## 评测与知识发布

```powershell
cd backend
python scripts/run_eval_hub.py --profile gate
python scripts/run_eval_hub.py --profile quality
python scripts/run_eval_hub.py --profile effect
python scripts/publish_knowledge_gate.py --skip-ingest --auto-rollback
```

观测：

```text
GET /ops/summary
GET /ops/eval/trend
GET /ops/knowledge/versions
```

本地报告目录：`backend/eval/reports/`。

若出现 LLM Query Rewrite `403`，检查 `LLM_API_KEY` / `LLM_MODEL` 权限；脚本会降级到规则改写，但质量会变差。

---

## 效果展示

截图可放在 `assets/showcase/`。目录为空时可先省略图片，补全规划页、结果页、智能调整与导出效果后再引用。

---

## 开发提示

- **不要**将 `backend/.env` 提交到 Git。  
- 更换 Embedding / 集合名后重新 `ingest_data.py`。  
- 动态城市耗时主要来自 LLM 轮次与地图/搜索 I/O；演示建议 3～4 天。  
- 上游（可选）：`https://github.com/tutu-zzz/zhilv-yuntu.git`  
- 本仓库 GitHub：`https://github.com/whymesomeng/Loaftrip`

---

## 致谢

- 原项目：[tutu-zzz/zhilv-yuntu（智旅云图）](https://github.com/tutu-zzz/zhilv-yuntu)  
- 高德开放平台、各 LLM / Embedding / 搜索服务提供方  

---

## License

若上游声明了开源协议，使用与再分发请遵循原协议及第三方服务条款。本仓库未单独附加新的 License 文件时，以你对外发布时的声明为准。
