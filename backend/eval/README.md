# 评测中台 & 可观测说明

## 可观测体现在哪

### 1. HTTP 接口（后端启动后）

| 接口 | 看什么 |
|------|--------|
| `GET /ops/summary` | 总览：知识版本、`publish_ready`、最近评测、`eval.trend`、`drift_alert`、近期版本 |
| `GET /ops/eval/trend` | Top1 / MRR / 延迟趋势、按 `knowledge_version` 对比、漂移告警 |
| `GET /ops/knowledge/versions` | 知识版本列表（是否有快照、是否 current） |
| `GET /ops/knowledge/versions/{id}` | 单版本详情 |
| `POST /ops/knowledge/rollback` | 回滚到上一/指定 published（需快照） |

本地示例：

```bash
curl http://127.0.0.1:8000/ops/summary
curl http://127.0.0.1:8000/ops/eval/trend
```

### 2. 本地文件（不启服务也能看）

| 路径 | 含义 |
|------|------|
| `eval/reports/rag_retrieval_last.json` | 最近一次 RAG 明细（哪个 case miss） |
| `eval/reports/eval_hub_last.json` | 最近一次 Eval Hub 总报告 |
| `eval/reports/history/*.json` | 按时间归档（带 version + git_sha） |
| `db/knowledge_version.json` | current：`published` / `gate_failed` 等 |
| `db/knowledge_versions/{id}.json` | 历史版本清单 |
| `db/chroma_snapshots/{id}/` | published 时的向量快照（回滚用） |

### 3. 命令行输出

```bash
python scripts/run_eval_hub.py --profile quality
python scripts/publish_knowledge_gate.py --skip-ingest --auto-rollback
```

终端会打印 Top1/MRR、`knowledge_version`、`archive` 路径、`published` / `gate_failed`。

---

## 常用评测命令

```bash
# 发版门禁（离线）
python scripts/run_eval_hub.py --profile gate

# 检索质量
python scripts/run_eval_hub.py --profile quality

# 发布：清库+入库+质量+可选失败回滚
python scripts/publish_knowledge_gate.py --clear --auto-rollback

# 已 ingest，只跑质量并发布/回滚
python scripts/publish_knowledge_gate.py --skip-ingest --auto-rollback
```

---

## 分层

| 层 ID | 类型 | 含义 |
|-------|------|------|
| `rag_structure` | gate | 用例结构 / 知识校验 |
| `trip_golden` | gate | 行程黄金集（离线） |
| `rag_retrieval` | quality | Top1 / MRR 等 |
| `trip_live` | effect | 端到端 live |

Profile：`gate` / `quality` / `effect` / `full`。
