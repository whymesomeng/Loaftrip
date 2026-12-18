# Loaftrip

> AI 智能旅行规划：LLM + RAG + 高德 POI + 网页证据补全，生成可保存、可导出、可智能调整的行程

[![GitHub](https://img.shields.io/badge/GitHub-whymesomeng%2FLoaftrip-blue)](https://github.com/whymesomeng/Loaftrip)
[![RAG Top1](https://img.shields.io/badge/RAG%20Top1-100%25-brightgreen)](#检索质量指标与优化轨迹)
[![MRR](https://img.shields.io/badge/MRR-1.000-brightgreen)](#检索质量指标与优化轨迹)
[![Eval Hub](https://img.shields.io/badge/Eval%20Hub-full%20PASS-success)](#评测中台eval-hub)

<p align="center">
  <img src="./assets/showcase/hero-banner.jpg" alt="Loaftrip — AI 智能旅行规划" width="920" />
</p>

Loaftrip 面向中文旅行场景：输入目的地、日期、预算、人数、节奏、交通与额外要求后，生成结构化行程，并补充地图、天气、预算拆分与可导出文档。

本仓库在 [智旅云图 / zhilv-yuntu](https://github.com/tutu-zzz/zhilv-yuntu) 基础上演进，重点补齐：

1. **额外要求真正影响选点**（不是只写进 Prompt）
2. **网页搜索变成结构化证据**（不是只把原文塞给模型）
3. **动态城市 Research→Plan→Verify 可观测编排**
4. **评测中台 + 知识版本门禁 + `/ops` 可观测**

> **数据边界**：6 城本地 Markdown 攻略供 RAG 参考；动态城市实体来自当次高德候选；网页证据用于软属性加权。门票/房价/营业状态为规划估算，不保证实时可订。

---

## 目录

- [效果展示](#效果展示)
- [当前指标速览](#当前指标速览)
- [检索质量指标与优化轨迹](#检索质量指标与优化轨迹)
- [项目亮点](#项目亮点)
- [技术架构](#技术架构)
- [偏好约束与网页证据](#偏好约束与网页证据)
- [评测中台（Eval Hub）](#评测中台eval-hub)
- [知识中台](#知识中台)
- [运维可观测 `/ops`](#运维可观测-ops)
- [缓存加速](#缓存加速)
- [完成度](#完成度)
- [快速开始](#快速开始)
- [关键文件与仓库结构](#关键文件与仓库结构)

---

## 效果展示

| 规划页 | 结果页 |
| :---: | :---: |
| <img src="./assets/showcase/home.jpg" alt="规划页" width="420" /> | <img src="./assets/showcase/result.jpg" alt="结果页" width="420" /> |

| 智能调整 | 评测 / 运维 |
| :---: | :---: |
| <img src="./assets/showcase/edit.jpg" alt="智能调整" width="420" /> | <img src="./assets/showcase/ops.jpg" alt="评测中台" width="420" /> |

<p align="center">
  <img src="./assets/showcase/arch-flow.jpg" alt="系统主链路" width="860" />
  <br />
  <sub>主链路：表单 → 城市分级 → RAG / 动态候选 → 偏好 + 网页证据 → Agent → 装配 → 地图天气 → 评测观测</sub>
</p>

> 示意图为产品示意；本地跑通后可用真实截图替换 `assets/showcase/`。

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
| Eval Hub `full` | **PASS**（gate + quality + effect） |

归档示例：`backend/eval/reports/history/20261218T054217Z_rag_retrieval_quality_008d334df84d_1c31fec.json`

---

## 检索质量指标与优化轨迹

### 如何读这些数

| 指标 | 含义 |
| --- | --- |
| Top1 / TopK 标题命中 | 首条 / TopK 内是否命中金标标题（主质量指标） |
| Legacy Top1 关键词 | 兼容旧关键字判定，便于对照历史 |
| MRR | 命中结果平均倒数排名，越接近 1 排序越好 |
| Noise / Pollution | 噪声片段占比；错城串入次数（应为 0） |
| Latency | Embedding + 召回 + Rerank 平均耗时 |

### 优化轨迹（相对基线逐步叠加）

| 阶段 | Top1 | MRR | Latency | 改了什么 |
| --- | ---: | ---: | ---: | --- |
| 规则级基线 | 80.0%（12/15） | 0.889 | ~462 ms | 关键词 Rewrite + 启发式 Rerank |
| + LLM Query Rewrite | 86.7%（13/15） | 0.922 | ~348 ms | 用 LLM 提炼检索词；失败降级规则 |
| + Cross-encoder Rerank | 93.3%（14/15） | 0.967 | ~728 ms | DashScope 语义重排；噪声预过滤 |
| + Rerank Redis 缓存命中 | 93.3% | 0.967 | **~425 ms（约 −41.6%）** | 同 query+候选哈希复用分数 |
| + Hybrid（Dense∩BM25 RRF）+ 目的地隔离 | ≈94–100%* | ↑ | — | 混合召回；`destination` metadata 防串城 |
| + 用例/规则对齐 + 知识校验门禁 | **100%（18/18）** | **1.000** | **~693 ms** | 扩展 6 城 18 case；规则词与攻略对齐；Eval Hub 固化 |

\* 中间阶段 case 集从 15→18 不完全同分布；上表前四行来自 `CHANGELOG` 同批 15-case 对照，最后一行为当前仓库实测。

### 相对上一公开点（2026-12-11 → 2026-12-18）

| 指标 | 上次 | **现在** | 变化 |
| --- | ---: | ---: | --- |
| Top1 标题命中 | 94.4%（17/18） | **100%（18/18）** | +5.6 pp |
| MRR | 0.972 | **1.000** | +0.028 |
| TopK / Noise / Pollution | 100% / 0 / 0 | 100% / 0 / 0 | 持平 |
| 必需词覆盖 | 57/58 | 57/58 | 持平 |
| Avg Latency | ~732 ms | **693.3 ms** | 略降 |

本期主要改动：

- **检索链路**：Hybrid RRF + Cross-encoder +（可选）Rerank/RAG 缓存
- **知识一致性**：成都规则「锦里」→「锦城公园」（攻略正文可命中），结构门禁通过
- **评测资产**：补齐 `trip_golden_cases.json` / `trip_live_cases.json`，`full` 四层可跑通
- **产品侧**（不直接计入 Top1，但影响真实行程）：偏好约束日级落地、网页主题证据进打分

重跑：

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
| 双路径规划 | curated（本地 RAG）与 dynamic（高德候选）；动态 Planner **只输出 POI ID** |
| 偏好约束落地 | 两景点密度、看海/日出排哪几天、本地菜、避网红 → 打分与装配 |
| 网页主题证据 | `viral/local/landscape/family/quiet` 等分直接改排序 |
| 多阶段 Agent | Research → Plan → Verify；SSE 可观测 |
| 智能调整 | 自然语言改某一天；「不想看海」可换点 |
| RAG 工程化 | Hybrid + Rewrite + Cross-encoder + 目的地隔离 + Redis |
| 知识中台 | 指纹版本、快照、`published` / `gate_failed`、回滚 |
| 评测中台 | Eval Hub `gate` / `quality` / `effect`；报告带 version + git sha |
| 地图 / 天气 / 导出 | 高德 enrich；SQLite 历史；Markdown / 中文 PDF |
| 缓存加速 | 天气·地图·RAG·Rerank·网页搜索五类（可开关降级） |

---

## 技术架构

### 技术栈

| 层 | 技术 |
| --- | --- |
| 前端 | Vue 3 · Vite · 高德 JS API |
| 接口 | FastAPI · Pydantic |
| Agent | AgentLoop · Research/Plan/Verify · ToolPolicy |
| RAG | Chroma · BM25 Hybrid · Cross-encoder Rerank |
| 知识 / 评测 | `knowledge_version` · Eval Hub · `/ops` |
| 缓存 / 存储 | Redis（可选）· SQLite（用户行程） |

### 三类数据别混

| | SQLite | Redis | Chroma + 知识版本 |
| --- | --- | --- | --- |
| 内容 | 用户保存的行程 | 短时可复用中间结果 | 攻略切片与版本/快照 |
| 失败 | 影响历史 | 跳过缓存，主流程继续 | 影响 curated 检索与发布状态 |

### 系统数据流

```mermaid
flowchart LR
  A[规划表单] --> B[城市分级]
  B -->|curated| C[RAG + Planner]
  B -->|dynamic| D[候选池 + 网页证据]
  D --> E[Research→Plan→Verify]
  C --> F[偏好装配]
  E --> F
  F --> G[地图/天气]
  G --> H[结果/调整/导出]
  I[知识入库+门禁] --> C
  J[Eval Hub] --> K["/ops 观测"]
  I --> K
```

### curated 在线检索

```text
Rewrite（LLM / 规则降级）→ Embedding → Hybrid 召回（目的地隔离）
  → 噪声过滤 → Cross-encoder Rerank（可缓存）→ Planner
```

### dynamic 规划

```text
行政区解析 → POI 候选 → 意图/景观扩召回 → 网页主题打标
  → Research → Plan（仅 POI ID）→ Verify → 约束装配回填
```

---

## 偏好约束与网页证据

**PreferenceConstraints**（`trip_preference.py`）：从额外要求解析 `two_spots`、`sea_view` / `sunrise` 日程、`avoid_viral`、`local_food` 等，进入打分与 force/forbid 装配。未提看海/日出时，滨海点可作普通景点，不强制也不封杀。

**网页主题证据**（`web_preference_signals.py`）：`avoid_viral` / `local_food` / `landscape` / `family` / `quiet` → 检索摘要 → `pool.web_signals` → 选点加权。高德管真实地点，网页管软属性。

示例：`只有第一天看海和日出` · `要当地特色菜，避开网红店` · 调整：`这一天不想看海和日出`

---

## 评测中台（Eval Hub）

> 操作手册：[`backend/eval/README.md`](./backend/eval/README.md)

| Profile | 层 | 用途 |
| --- | --- | --- |
| `gate` | `rag_structure` + `trip_golden` | 发版契约（离线） |
| `quality` | `rag_retrieval` | Top1 / MRR / 污染 / 延迟 |
| `effect` | `trip_live` | 端到端 live |
| `full` | 全部 | 全栈验收 |

```powershell
cd backend
python scripts/run_eval_hub.py --profile gate
python scripts/run_eval_hub.py --profile quality --min-top1-rate 0.9
python scripts/run_eval_hub.py --profile full
```

| 产物 | 路径 |
| --- | --- |
| Hub 总报告 | `eval/reports/eval_hub_last.json` |
| RAG 明细 | `eval/reports/rag_retrieval_last.json` |
| 黄金集 / Live | `trip_last.json` / `trip_live_last.json` |
| 历史归档 | `eval/reports/history/*.json`（含 version + git sha） |

用例：`rag_eval_cases.json` · `trip_golden_cases.json` + `fixtures/` · `trip_live_cases.json`

---

## 知识中台

轻量知识运营：攻略入库 → 指纹版本 → 质量门禁 → 快照回滚 → `/ops` 观测。

```text
变更 → fingerprint → ingest(ingested) → quality
        ├─ pass → published + chroma snapshot
        └─ fail → gate_failed（可 auto-rollback）
```

| 脚本 | 作用 |
| --- | --- |
| `ingest_data.py` | 切片入库 |
| `publish_knowledge_gate.py` | ingest → quality → published / 回滚 |
| `rollback_knowledge_version.py` | 回滚到 published 快照 |

指纹含：攻略 SHA256 + 目的地 + Embedding 模型 + Collection + `retrieval_rules.json`。  
检索强制 `destination` 隔离；Eval 统计 `cross_destination_pollution`。

---

## 运维可观测 `/ops`

| 接口 | 作用 |
| --- | --- |
| `GET /ops/summary` | 知识版本、最近评测、趋势、漂移告警 |
| `GET /ops/eval/trend` | Top1 / MRR / 延迟按版本对比 |
| `GET /ops/knowledge/versions` | 版本列表（快照 / current） |
| `POST /ops/knowledge/rollback` | 回滚到 published（需快照） |

```powershell
curl http://127.0.0.1:8000/ops/summary
curl "http://127.0.0.1:8000/ops/eval/trend?limit=30"
```

说明：`/ops` **暂无** Redis 缓存命中率聚合。

---

## 缓存加速

| 项 | 状态 |
| --- | --- |
| 五类缓存（天气/地图/RAG/Rerank/搜索） | ✅ 已完成，可开关 |
| 不可用降级 | ✅ 主流程不中断 |
| hit/miss 日志 | ✅ |
| `/ops` 命中率看板 | ⏳ 未做 |
| 本地默认 | `REDIS_ENABLED=false`；Compose 开 Redis |

历史对照：Rerank **缓存命中**约 **−41.6%** 延迟（~728 ms → ~425 ms），质量不变。确认方法：开 Redis 后看 `rag/rerank cache hit` 日志。

---

## 完成度

| 模块 | 状态 |
| --- | --- |
| 六城 curated RAG / 动态 POI 规划 | ✅ |
| 偏好约束 + 网页主题证据 | ✅ |
| Research→Plan→Verify + 智能调整 | ✅ |
| Redis 五类缓存 | ✅（命中率看板 ⏳） |
| 知识版本门禁 / Eval Hub / `/ops` | ✅ |
| 历史导出 / Docker Compose | ✅ |
| 大规模多城基准 / 真实截图橱窗 | ⏳（示意已有，可替换真机图） |

---

## 快速开始

### 本地

```powershell
cd backend
Copy-Item .env.example .env   # 填 LLM / Embedding / Rerank / AMAP / WEB_SEARCH
pip install -r requirements.txt
uvicorn app.api.main:app --host 0.0.0.0 --port 8000
python scripts/ingest_data.py

cd ..\frontend
Copy-Item .env.example .env   # VITE_API_BASE_URL=http://127.0.0.1:8000
npm install
npm run dev
```

- 前端 http://127.0.0.1:5173 · API http://127.0.0.1:8000/docs · 运维 `/ops/summary`

### Docker（含 Redis）

```powershell
.\start.ps1
```

环境变量见 [`backend/.env.example`](./backend/.env.example)。

---

## 关键文件与仓库结构

| 路径 | 职责 |
| --- | --- |
| `services/trip_service.py` | 主装配 / 编辑 / tips |
| `services/trip_preference.py` | 偏好约束 |
| `services/web_preference_signals.py` | 网页主题证据 |
| `services/cache_service.py` | Redis 缓存 |
| `rag/retriever.py` | Hybrid / Rerank / 缓存 |
| `rag/knowledge_version.py` | 版本 / 快照 / 回滚 |
| `eval_hub/` + `scripts/run_eval_hub.py` | 评测中台 |
| `api/routes/ops.py` | 运维接口 |

```text
Loaftrip/
├── assets/showcase/          # README 配图
├── backend/app/{agents,api,eval_hub,rag,services}/
├── backend/data/             # 攻略 + retrieval_rules.json
├── backend/db/               # chroma、knowledge_version、snapshots
├── backend/eval/             # 用例、fixtures、reports
├── frontend/
├── docker-compose.yaml
└── README.md
```

---

## 开发提示

- 勿提交 `backend/.env`
- Rewrite `403` → 检查 Key/模型，自动降级规则改写
- 网页证据需 `WEB_SEARCH_ENABLED` + 搜索 Key
- 缓存命中看日志；评测细节见 [`backend/eval/README.md`](./backend/eval/README.md)
- 上游 https://github.com/tutu-zzz/zhilv-yuntu · 本仓 https://github.com/whymesomeng/Loaftrip
- 历史变更见 [`CHANGELOG.md`](./CHANGELOG.md)

## 致谢

[tutu-zzz/zhilv-yuntu](https://github.com/tutu-zzz/zhilv-yuntu) · 高德开放平台 · 各 LLM / Embedding / 搜索服务提供方

## License

遵循上游开源协议及第三方服务条款；本仓未单独附加 License 文件时，以你对外发布声明为准。
