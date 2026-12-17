# Loaftrip

> AI 智能旅行规划：LLM + RAG 攻略检索 + 高德地图，生成可保存、可导出的行程

[![GitHub](https://img.shields.io/badge/GitHub-whymesomeng%2FLoaftrip-blue)](https://github.com/whymesomeng/Loaftrip)

Loaftrip 面向中文旅行场景：输入目的地、日期、预算、人数、节奏与出行方式后，系统生成结构化行程，并补充地图点位、天气、预算拆分与文档导出。相对「只吐一段文案」的 Demo，更强调 **可交互、可保存、可评测** 的完整链路。

本仓库在开源项目 [智旅云图 / zhilv-yuntu](https://github.com/tutu-zzz/zhilv-yuntu) 基础上继续演进（Agent 编排、检索与评测中台、出行偏好与规划加速等）。

---

## 功能概览

| 能力 | 说明 |
| --- | --- |
| 双路径规划 | **沉淀城市**走本地 RAG + Planner；**其他可识别城市**走高德 POI 候选池 + 动态 Planner |
| Agent 编排 | 动态城市：Research → Plan → Verify（工具策略、事件流、可选纠偏） |
| 出行偏好 | 城际/市内交通偏好；按节奏控制每天景点与餐饮密度（轻松偏稀疏，适中/紧凑更密） |
| RAG | Hybrid 检索 + Query Rewrite + Rerank；目的地 metadata 隔离 |
| 地图与天气 | 高德 POI / 路线 / 天气；Redis 可选缓存 |
| 前端闭环 | 规划页（SSE 过程时间线）→ 结果页（多景点/餐饮/交通）→ 历史与导出 |
| 评测中台 | Eval Hub（gate / quality / effect）+ 知识版本发布门禁 + `/ops` 观测 |
| 容器化 | Docker Compose：前端 Nginx + 后端 FastAPI + Redis |

**沉淀攻略城市（RAG）**：北京、成都、大理、三亚、厦门、西安。  
**动态城市**：行政区可解析且 POI 候选充足时生成；省级目的地需改为具体城市。

> **数据边界**：本地 Markdown 攻略仅作参考；动态城市实体来自当次高德候选。门票、房价、营业状态等均为规划估算，不保证实时可订。

---

## 技术栈

- **后端**：FastAPI · Pydantic · SQLAlchemy · SQLite  
- **Agent / LLM**：自研 AgentLoop + 多阶段编排 · OpenAI-compatible Chat / Embedding / Rerank  
- **RAG**：ChromaDB · BM25 Hybrid · 知识版本与快照  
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
│   │   ├── api/             # 路由（trip / export / weather / ops）
│   │   ├── eval_hub/        # 评测中台
│   │   ├── rag/             # 检索、入库、知识版本
│   │   └── services/        # 行程装配、候选池、偏好、地图等
│   ├── data/                # 本地攻略 Markdown
│   ├── eval/                # 评测用例与说明
│   ├── scripts/             # ingest / eval / publish 等
│   ├── Dockerfile
│   └── .env.example
├── frontend/                # Vue 应用 + Nginx 镜像
├── docker-compose.yaml
├── start.ps1
└── README.md
```

更细的评测说明见 [`backend/eval/README.md`](./backend/eval/README.md)。

---

## 快速开始

命令均在仓库根目录执行。请先准备 `backend/.env`（**不要提交真实 Key**）。

```powershell
cd backend
Copy-Item .env.example .env
# 编辑 .env：LLM / Embedding / Rerank / 高德 / 搜索等
```

### 方式一：本地开发

**后端**（需 Python 3.11+）：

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

**前端**（另开终端，需 Node.js）：

```powershell
cd frontend
Copy-Item .env.example .env   # 若存在；本机将 VITE_API_BASE_URL 设为 http://127.0.0.1:8000
npm install
npm run dev
```

- 前端：http://127.0.0.1:5173  
- API 文档：http://127.0.0.1:8000/docs  
- 运维摘要：http://127.0.0.1:8000/ops/summary  

本地默认 `REDIS_ENABLED=false` 也可运行；有 Redis 时可改为 `true`。

### 方式二：Docker Compose

需安装并启动 [Docker Desktop](https://www.docker.com/products/docker-desktop/)。

```powershell
# 确保已有 backend/.env
.\start.ps1
# 或
docker compose up --build -d
```

- 前端：http://localhost  
- 后端：http://localhost:8000  
- API 文档：http://localhost:8000/docs  

Compose 会将后端的 `REDIS_ENABLED` 设为 `true` 并连接 `redis` 服务。

停止：

```powershell
docker compose down
```

容器内常用命令：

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
| `LLM_*` | Chat 规划模型 |
| `EMBEDDING_*` / `RERANK_*` | 向量与重排 |
| `AMAP_API_KEY` | 地图 / 天气 / 动态候选 |
| `WEB_SEARCH_*` | 动态城市 Research 联网检索 |
| `REDIS_*` | 可选缓存 |
| `PLANNER_*` | 规划耗时预算（轮次、resolve 上限等） |

前端 Docker 构建使用 `VITE_API_BASE_URL=/api`，由 Nginx 反代到后端。

---

## 规划链路（当前）

```text
用户提交 TripRequest
  → 城市覆盖分级（curated / dynamic / …）
  → curated：RAG + Planner Agent → 装配行程
  → dynamic：候选池采集 → Research→Plan→Verify → POI 回填装配
  →（可选）地图 enrich
  → 返回 Itinerary + SSE Agent 事件
```

动态路径下，Research 启动时会并行拉取天气与网页搜索；Plan 优先使用候选池 POI，批量 resolve 并行落地。可通过 `PLANNER_*` 控制轮次以缩短耗时。

---

## 评测与知识发布

```powershell
cd backend

# 发版门禁 / 检索质量 / 端到端效果
python scripts/run_eval_hub.py --profile gate
python scripts/run_eval_hub.py --profile quality
python scripts/run_eval_hub.py --profile effect

# 发布门禁（可配合 --skip-ingest / --auto-rollback）
python scripts/publish_knowledge_gate.py --skip-ingest --auto-rollback
```

观测接口：

```text
GET /ops/summary
GET /ops/eval/trend
GET /ops/knowledge/versions
```

本地报告目录：`backend/eval/reports/`（运行时生成，不必强依赖入库）。

---

## 效果展示

截图资源位于 `assets/showcase/`。若目录中尚无图片，可自行补充规划页、结果页、历史页与导出效果后在此引用。

---

## 开发提示

- **不要**将 `backend/.env` 提交到 Git。  
- 更换 Embedding / 集合名后必须重新 `ingest_data.py`（建议先按脚本说明 clear）。  
- 动态城市耗时主要来自 LLM 轮次与地图/搜索 I/O；演示建议 3～4 天、轻松节奏。  
- 原项目 upstream（可选）：`https://github.com/tutu-zzz/zhilv-yuntu.git`

---

## 致谢

- 原项目：[tutu-zzz/zhilv-yuntu（智旅云图）](https://github.com/tutu-zzz/zhilv-yuntu)  
- 高德开放平台、各 LLM / Embedding / 搜索服务提供方  

---

## License

若上游仓库声明了开源协议，使用与再分发时请遵循原协议及第三方服务条款。本仓库未单独附加新的 License 文件时，以你对外发布时的声明为准。
