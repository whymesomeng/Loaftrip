# Loaftrip

> AI 智能旅行规划：LLM + RAG + 高德 POI + 网页证据补全，生成可保存、可导出、可智能调整的行程

[![GitHub](https://img.shields.io/badge/GitHub-whymesomeng%2FLoaftrip-blue)](https://github.com/whymesomeng/Loaftrip)
[![RAG Top1](https://img.shields.io/badge/RAG%20Top1-100%25-brightgreen)](#检索质量指标与优化轨迹)
[![MRR](https://img.shields.io/badge/MRR-1.000-brightgreen)](#检索质量指标与优化轨迹)
[![Eval Hub](https://img.shields.io/badge/Eval%20Hub-full%20PASS-success)](#评测中台eval-hub)

<p align="center">
  <img src="./assets/showcase/real-home.png" alt="规划页真机运行截图：天津之旅" width="920" />
</p>

<p align="center"><sub>图一 · <b>本地真实跑通</b>的规划页（非 Mock）：天津 4 天 · 5 人 · 轻松 · 美食向额外要求</sub></p>

Loaftrip 面向中文旅行场景：用户在前端填写目的地、日期、预算、人数、节奏、交通偏好与额外要求后，后端生成结构化行程，并补充地图点位、天气、预算拆分与可导出文档。

相比「只吐一段文案」的 Demo，本项目强调完整产品链路：

**规划表单（含目的地图卡） → 城市分级 → RAG / 动态候选 → 偏好约束 + 网页证据 → Agent 编排（含 Verify 回环） → 行程装配 → 地图/天气 → 结果页智能调整 → 历史与导出 → 评测中台 / 知识中台观测**

截图全部来自 **本机真实生成与保存**（天津 dynamic 行程 `trip_天津_2026-12-18` 等），不是设计稿。底座参考 [智旅云图](https://github.com/tutu-zzz/zhilv-yuntu)；下文只展开 **本仓库自身技术实现**。

> **数据边界**：6 城本地 Markdown 攻略仅供 RAG 参考；动态城市实体来自当次高德候选；网页证据用于软属性加权。门票、房价、营业状态均为规划估算，不保证实时可订。

---

## 目录

- [效果展示（真机运行结果）](#效果展示真机运行结果)
- [前端页面说明](#前端页面说明)
- [核心技术详解](#核心技术详解)
- [Agent Harness（会话运行时）](#agent-harness会话运行时)
- [意图识别](#意图识别)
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

## 效果展示（真机运行结果）

> **说明**：下列图片均为项目 **实际运行后截取**（规划 → 生成 → 结果 → 保存 → 历史），对应一次「天津 · 2026-12-18～21 · 5 人 · 轻松 · 美食主线」的 **dynamic** 规划。点位文案「来自当前城市的高德 POI 候选池」、预算约 ¥2592、行程 ID `trip_天津_2026-12-18` 均可在界面核对。  
> 规划过程中若出现「校验未通过，回环重规划：…」属于 **Verify 正常纠偏**（见下文），不是前端报错。

### 图一 · 规划页（运行时）

<p align="center">
  <img src="./assets/showcase/real-home.png" alt="规划页真机运行：天津" width="920" />
</p>

| 界面元素 | 运行时含义 |
| --- | --- |
| Hero「天津之旅 · 4天 · 5人 · 轻松」 | 由表单日期/人数/节奏实时计算 |
| 热门目的地图卡 | 六城快捷点选；本例手输「天津」→ 走 **dynamic** |
| 额外要求「要去最火的景点…美食」 | 进入偏好/网页证据与 Planner 约束，不是装饰文案 |
| 「开始规划」 | SSE 拉起 Agent；可看到 Research / Plan / Verify / 回环 |

### 结果页 · 概览 / 地图 / 天气 / 预算（生成后）

<p align="center">
  <img src="./assets/showcase/real-result.png" alt="结果页真机运行：天津行程" width="920" />
</p>

| 界面元素 | 运行时含义 |
| --- | --- |
| 行程 ID / summary | 后端装配落库前的结构化产物 |
| 预算分项与总费用 | 按景点/餐饮/住宿/交通估算汇总 |
| 高德地图与缩略图 | enrich 后的真实 POI 坐标与图片 |
| 天气预报 | 调用天气服务（可走 Redis 缓存） |

### 结果页 · 智能调整 + 按天花费（生成后）

<p align="center">
  <img src="./assets/showcase/real-edit.png" alt="智能调整与按天花费真机" width="920" />
</p>

| 界面元素 | 运行时含义 |
| --- | --- |
| 选「第1天」+ 自然语言 | 调用 `edit_trip`，只改指定天 |
| 快捷语「不想看海 / 节奏更轻松 / 当地特色菜」 | 前端预置，对应偏好约束语义 |
| 按天花费四列 | 当日门票/餐饮/交通/住宿拆分 |

### 结果页 · 地图点位明细（生成后）

<p align="center">
  <img src="./assets/showcase/real-pois.png" alt="点位明细真机：高德候选池" width="920" />
</p>

每个卡片注明 **「该地点来自当前城市的 高德 POI 候选池」**——这是 dynamic 路径「只认候选池 ID、禁止幻觉地名」的直接产品体现。

### 历史页（保存后）

<p align="center">
  <img src="./assets/showcase/real-history.png" alt="历史页真机：已保存行程" width="920" />
</p>

SQLite 持久化后的列表：天津（dynamic）、大理（curated）、长沙（dynamic）等可并存；支持查看详情 / 删除。

六城图卡静态素材（与前端同源）：`assets/showcase/ui-dest-*.jpg`、`frontend/public/images/destinations/`。

---

## 前端页面说明

导航：顶栏「智能旅行助手」+ 分段控件 **规划 / 结果 / 历史**（`App.vue`）。浅灰底 `#F2F2F7` + 白卡片 + 系统蓝 `#007AFF`。

### 1. 规划页（`Home.vue`）— 对应图一

| 区块 | 内容 |
| --- | --- |
| 氛围 Hero | 按目的地切换图；展示「{城市}之旅 / N 天 · M 人 · 节奏」 |
| 热门目的地 | 六城图卡点选写入目的地；也可手输（如「天津」走动态路径） |
| 目的地与日期 | 城市、起止日期、人数、旅行天数徽章 |
| 偏好设置 | 节奏/住宿/预算、城际与市内交通、旅行偏好与饮食 Chip |
| 额外要求 | 快捷语 + 自由备注（如美食主线、避网红、看海第几天） |
| Agent 过程 | SSE 时间线；可出现「校验未通过，回环重规划」；HITL / steer |
| 提交 | 「开始规划」；可取消 |

### 2. 结果页（`Result.vue`）

| 区块 | 内容 |
| --- | --- |
| Hero / 侧栏 | 目的地氛围；保存、历史、PDF/Markdown 导出 |
| 概览与 tips | summary；交通等提示（可按天气过滤） |
| 预算 | 分项合计 + **按天花费** |
| 地图与点位 | 高德路线/缩略图；点位来自候选池 POI |
| **智能调整** | 选第 N 天 + 自然语言 / 快捷语 → `edit_trip` |

### 3. 历史页（`History.vue`）

氛围 Hero + 行程卡片（`trip_{城市}_{日期}`）；打开详情或删除。

---

## 核心技术详解

本仓库的技术主线可以概括为：**结构化约束 + 可观测 Agent + POI 锚定 + 可评测 RAG/知识运营**。  
下列机制均可在真机流程中核对（天津 dynamic 截图、SSE 回环文案、点位「高德 POI 候选池」声明）。

### 1. 城市分级与双路径规划

入口：`city_resolver_service`（别名规范化、高德行政区、覆盖分级）。

| 路径 | 触发条件 | 主链路 | 关键模块 |
| --- | --- | --- | --- |
| **curated** | 北京/成都/大理/三亚/厦门/西安 等有本地攻略 | Query Rewrite → Hybrid 检索 → Rerank → Planner → 装配 | `rag/`、`trip_planner_agent`、`trip_service` |
| **dynamic** | 地图可解析且候选充足的未沉淀城市（如天津） | 候选池采集 → 网页主题证据 → Research→Plan→Verify → ID 回填装配 | `place_candidate_service`、`web_preference_signals`、`phases` |
| **拒绝** | 省级过大 / 解析失败 / 候选不足 | 返回明确错误，提示改具体城市 | `CityCoverageTier.INSUFFICIENT_DATA` 等 |

### 2. 高德候选池（dynamic 实体唯一来源）

`place_candidate_service.collect_city_candidate_pool`：

1. 按 **景点 / 餐饮 / 住宿** 类别拉取高德 POI  
2. 过滤跨城、无坐标、重复  
3. 按意图 / 景观 / 饮食等做扩召回  
4. 检查最低覆盖（`meets_minimum` / `shortages`）  
5. 可选挂上 `pool.web_signals`（网页主题分）

之后所有「正式点位」必须是池内 `poi_id`。结果页每个点位卡片写明来源，见真机「地图点位明细」截图。

### 3. Research → Plan → Verify 与回环重规划

编排：`MultiPhaseOrchestrator`（`agents/phases.py`）+ `AgentLoop` + `ToolPolicy`。

```text
Research  天气 / web_search（次数受限，可并行）
   ↓
Plan      只输出 spot_poi_id / meal_poi_id / hotel_poi_id + 理由/时间块
   ↓
Verify    check_itinerary_constraints（确定性）
   ├─ pass → submit → trip_service 装配回填
   └─ fail → VERIFY_RETRY → feedback 喂回 Plan（有限次）
```

**提交门禁**（`_build_dynamic_submit_gate`）常见要求：已做网页搜索、`fact_check` 通过、ID 均在候选池、天数合法、可选间距。

**Verify 硬约束**（`check_itinerary_constraints`）：

- `day_index` 连续且等于行程天数  
- **景点 / 餐饮 `poi_id` 全局不重复**  
- 可选：景点两两 Haversine 距离 ≤ 用户上限  

前端通过 SSE 订阅：`phase_start/end`、`tool_*`、**`verify_retry`**、`steer`、HITL 确认等。

#### 运行时 feedback 示例（天津，正常纠偏）

```text
校验未通过，回环重规划：请仅修正重复项，保留整体框架
（美食主线、轻松节奏、地铁+步行、第三天加量）：
1) 第4天返程日景点改用候选池未使用近站/轻松点，或伴手礼+返程，
   勿复用意式风情区 B0IA3PH2XL；
2) 第3天下午加量改用未使用景点（五大道其他候选/室内相声茶馆等），
   勿复用古文化街 B00160DB75；小吃二刷写入 daily_note，不作正式景点；
3) 餐饮去重：石头门坎 B0FFHSQBIK、津门张记 B0J1ZCQ5YL 各只保留一次，
   其余餐次换池内未使用餐饮；
4) 池不够时标「小吃街自由拼吃（不计正式餐饮POI）」并在 notes 说明。
```

| 机制 | 实现要点 |
| --- | --- |
| POI ID 级去重 | 用高德 ID 精确禁止复用，避免中文名模糊匹配 |
| 未使用候选替换 | 只从当前池里挑尚未占用的 ID |
| 软需求 | 二刷小吃等进 `daily_note`，不占 `spot_poi_id` |
| 池耗尽降级 | 「小吃街自由拼吃」占位，避免硬凑重复 |
| 保留框架 | 回环只修冲突，不推翻主线/节奏/交通偏好 |
| 二次闸 | `trip_service` 再拒池外 ID、非法天数等 |

> 该文案出现在 Agent 过程时间线 = **质量闸在工作**，不是系统崩溃；修好后仍会出完整行程（见结果页真机图）。

### 4. POI-ID 协议与反幻觉

动态 Planner **协议级**禁止输出自由地名：只交候选池内 ID。  
`trip_service` 按 ID 回填名称、地址、坐标、`image_url`、预算估算。  
评测层可用 `forbid_invented_poi` 断言（黄金集 / live）。

### 5. 偏好约束（`PreferenceConstraints`）

入口：`resolve_preference_constraints(special_notes, day_count=…)`（`trip_preference.py`）。

| 字段 | 语义 | 如何落地 |
| --- | --- | --- |
| `two_spots` | 一天两景点密度 | 装配补上下午景、控制节奏 |
| `sea_view` / `sunrise` | `ThemeSchedule`：哪几天强制/允许景观 | **按天** force；非景观日 forbid 堆叠；**未提则不封杀**滨海普通点 |
| `avoid_viral` | 避网红 | 打分降权 + 网页 avoid 主题 |
| `local_food` | 本地菜 | 打分抬升 + 网页 prefer 主题 |

另有交通偏好写入 tips、节奏控制每天景点数。约束会进入 `place_preference_score` 与 Planner 规则文本，而不是只贴在用户 Prompt 末尾。

### 6. 网页主题证据（`web_preference_signals`）

1. 根据约束激活主题：`avoid_viral` / `local_food` / `landscape` / `family` / `quiet` …  
2. 构造查询 → `web_search`（可 Redis 缓存）  
3. 从摘要抽地名/线索 → 给候选打分  
4. 写入 `pool.web_signals` → 选点与换点加权  

设计：高德负责「真实地点」，网页负责「软属性」；搜索失败降级，不阻断主流程。

### 7. curated RAG 全链路

```text
用户备注/偏好
  → Query Rewrite（LLM；失败则规则降级）
  → Embedding
  → Hybrid 召回：向量 ∩ BM25，RRF 融合；where destination=城市
  → 噪声预过滤（如「文档开头」）
  → Cross-encoder Rerank（可缓存）
  → top-k 片段 → curated Planner
  → trip_service 装配 + 可选地图/天气 enrich
```

配套：`retrieval_rules.json`（全局/分城 triggers→keywords）、目的地隔离、知识指纹与发布门禁（见「知识中台」）、Eval Hub 质量层。

### 8. 智能调整（结果页）

`edit_trip`：指定 `edit_scope=day_N` + 自然语言（或快捷语）。

- 可换景点（如「不想看海」）  
- 可改节奏/密度  
- 已绑定 POI 时优先软改说明，必要时换池内点  
- 可保留预算结构与旅行日期等约束  

前端：`Result.vue` 下拉选天 + textarea +「不想看海 / 节奏更轻松 / 当地特色菜」。

### 9. Token 分项

Rewrite / Embedding / Rerank / Planner **分项累计**，终端打印并写入行程 `token_usage`；会话结束事件可带总量。

### 10. 缓存、持久化、评测、运维（摘要）

| 能力 | 技术 |
| --- | --- |
| 缓存 | Redis：天气 / 地图 / RAG / Rerank / 网页搜索；关或挂掉则跳过 |
| 用户行程 | SQLite → 历史页 |
| Agent 会话 | SQLite `AgentSessionRecord` + 内存 recorder（见 Harness） |
| 评测 | Eval Hub：`gate` / `quality` / `effect` / `full` |
| 知识 | 指纹版本 → quality → `published`/`gate_failed` + Chroma 快照回滚 |
| 运维 | `/ops/summary`、`/ops/eval/trend`、知识版本与回滚 API |

会话级记忆 / 压缩 / 读写 / HITL / steer 见下一节 **Agent Harness**；用户偏好语义见 **意图识别**。

---

## Agent Harness（会话运行时）

「Harness」指包住 LLM 的运行时：**会话生命周期、事件记忆、上下文压缩、工具权限与人机确认、中途纠偏、取消、以及各类读写落盘**。本仓库对应 `AgentLoop` + `AgentSessionRecorder` + `ContextPolicy` + `ToolPolicy` +（动态）`MultiPhaseOrchestrator`。

### 总览

```text
HTTP/SSE 打开会话 (sess_*)
    → AgentSessionRecorder 注册（内存 + SQLite）
    → AgentLoop 多轮：读消息 →（可选压缩）→ 调模型 → 工具读写
         ├─ ToolPolicy：auto / confirm(HITL) / deny + 次数上限
         ├─ drain_steers：注入「中途纠偏」用户消息
         ├─ ContextPolicy：L1～L4 压缩（完整内容先落盘）
         └─ emit 事件 → SSE 前端 + SQLite events_json
    → Research/Plan/Verify 阶段切换（dynamic）
         └─ VERIFY_RETRY：校验失败回环，feedback 回写 Plan
    → complete / fail / cancel → 注销 live recorder
```

| 组件 | 路径 | 职责 |
| --- | --- | --- |
| `AgentLoop` | `agents/agent_loop.py` | 工具循环、steer、压缩触发、submit_gate |
| `ContextPolicy` | `agents/context_policy.py` | 四层上下文压缩 + 归档落盘 |
| `ToolPolicy` | `agents/tool_policy.py` | 工具白名单、次数、是否需确认 |
| `AgentSessionRecorder` | `services/agent_session_service.py` | 会话记忆、SSE、steer 队列、HITL、取消 |
| `MultiPhaseOrchestrator` | `agents/phases.py` | 阶段编排与 Verify 回环 |
| `AgentEvent` | `agents/events.py` | 统一事件类型（含 `context_compacted` / `verify_retry`） |

### 1. 「记忆」怎么做

本项目没有单独的向量「长期记忆库」绑在 Agent 上；记忆分三层：

| 层级 | 存什么 | 怎么读写 |
| --- | --- | --- |
| **会话工作记忆** | 当前 `messages[]`（system/user/assistant/tool） | Loop 每轮读写；压缩后仍保留头尾 + 归档指针 |
| **会话事件记忆** | 有序 `AgentEvent` 列表 | `recorder.emit` 追加；同时写 SQLite `events_json`；`GET /trip/sessions/{id}` 可读回放 |
| **归档外置记忆** | 被压缩掉的完整 observation / 中间历史 | `ContextPolicy.persist_blob` → `CONTEXT_ARCHIVE_DIR/{session_id}/`；消息里留 path，需要时可人工打开还原 |

另外还有 **业务侧持久化**（不属于对话记忆，但同属读写）：

- 用户行程 → SQLite（历史页）  
- 知识切片 → Chroma + `knowledge_version`（可回滚快照）  
- Redis → 天气/地图/RAG/Rerank/搜索缓存  

规划中途纠偏 **steer** 也是一种「外置短期记忆」：前端 `POST` 写入 `recorder` 的队列，Loop 在轮次间隙 `drain_steers()` 注入为 user 消息：

```text
【中途纠偏 / steer】请优先满足以下新要求，…
```

### 2. 上下文压缩怎么做（四层）

实现：`ContextPolicy.compact_messages`（对齐「大数据落盘 → 裁剪 → 缩短 → LLM 摘要」思路）。  
触发点：`AgentLoop` 在调用模型前压缩；若发生变化会发 `context_compacted` 事件（前端时间线可见「上下文已压缩」）。

| 层 | 触发 | 行为 | 落盘 |
| --- | --- | --- | --- |
| **L1** | 单条工具 observation 超 `CONTEXT_OBSERVATION_CHAR_LIMIT` | 全文写入 `observation_*.json`，返回截断文本 + path 标记 | 是 |
| **L2** | 消息条数 ≥ `CONTEXT_MESSAGE_COUNT_TRIGGER` | 完整历史归档；保留 head + 最近若干条，中间用「归档标记」替换；目标条数 `CONTEXT_MESSAGE_COUNT_TARGET` | 是（`message_history_*`） |
| **L3** | 总字符 > `CONTEXT_SOFT_CHAR_BUDGET` | 保护最近 N 条全文；更早长消息逐条缩短到约 80% 预算，正文换 `[L3 persisted path=…]` | 是（`message_shorten_*`） |
| **L4** | 前三层后仍超预算且开启 `CONTEXT_LLM_SUMMARY_ENABLED` | 中间段调 LLM 做中文摘要；失败则硬占位，不阻断主链路 | 是（`llm_summary_source_*`） |

要点：

- **先写后裁**：压缩前尽量把完整内容落到 session 目录，避免「压没了不可追」  
- L2 触发阈值与目标条数分离，避免每轮都归档  
- L2/L4 会 **对齐 tool 消息窗口**，避免裁成「孤立 tool 结果、没有对应 assistant.tool_calls」  
- 配置见 `.env.example`：`CONTEXT_*`  

### 3. 「回滚」有哪些（别混）

| 回滚类型 | 场景 | 做法 |
| --- | --- | --- |
| **Verify 回环重规划** | 行程草稿违反确定性约束（重复 POI 等） | 不丢会话；发 `VERIFY_RETRY`，把 feedback 注入下一轮 Plan，有限次重试（见核心技术 §3） |
| **Submit gate 拒绝** | 未 web_search / fact_check 未过 / ID 出池 | `submit_gate` 返回拒绝原因，Loop 继续跑，相当于「本轮提交回滚」 |
| **HITL 拒绝工具** | 用户点「拒绝」或超时/取消 | 该次工具不执行，记 `tool_denied`，会话可继续 |
| **会话取消** | 前端取消 | `request_session_cancel` → 置位 cancel flag、拒绝挂起 HITL；Loop `should_cancel` 退出 |
| **知识库回滚** | 发布质量门失败或人工回退 | `rollback_knowledge_version` / `POST /ops/knowledge/rollback`：恢复上一 `published` 的 **Chroma 快照**（与 Agent 会话无关） |

没有「把 LLM 权重回滚」；对话侧靠 **归档 path + 事件日志** 可追溯，行程侧靠 **SQLite 历史版本（保存点）**。

### 4. 读写操作怎么做

#### 读（Read）

| 读什么 | API / 模块 | 说明 |
| --- | --- | --- |
| 攻略片段 | `search_travel_guide` / `retriever` | curated；可走 Redis RAG/Rerank 缓存 |
| 天气 | `get_weather_forecast` | 可缓存 |
| 网页 | `web_search` | 可缓存；受 ToolPolicy 次数限制 |
| 候选落地 | `resolve_place_to_candidate` | 把网页地名解析进池内 POI |
| 会话回放 | `GET /trip/sessions/{session_id}` | 读 SQLite 中事件与状态 |
| 历史行程 | `listTrips` / `getTripDetail` | 用户保存的 itinerary |
| 压缩归档 | 本地 `CONTEXT_ARCHIVE_DIR` 文件 | 运维/调试按 path 打开 |

#### 写（Write）

| 写什么 | 怎么写 | 说明 |
| --- | --- | --- |
| 工具结果进上下文 | Loop 追加 `role=tool` | 超长先 L1 落盘再截断写入 |
| 会话事件 | `recorder.emit` → SQLite | 每次事件同步 `_persist` |
| 行程草稿提交 | `submit_itinerary` / `submit_dynamic_itinerary` | 过 gate 后由服务层装配 |
| 用户保存行程 | `saveTrip` → SQLite | 历史页 |
| Steer / HITL / Cancel | `POST` 会话控制接口 | 写队列或确认结果，不直接改行程文件 |
| 知识入库/发布 | `ingest` / `publish_knowledge_gate` | 写 Chroma + version manifest + 可选 snapshot |

工具执行还受 **ToolPolicy**：例如 `web_search` 默认 confirm 或限次、`fact_check`/`resolve` 有 max_calls，防止空转刷写。

### 5. HITL、Steer、SSE（人机协同）

| 能力 | 行为 |
| --- | --- |
| **HITL** | 需确认的工具先发 `tool_confirm_required`，阻塞等待；前端批准/拒绝；超时或取消视为拒绝 |
| **Steer** | 生成中途可推送纠偏文本；下一轮（或工具间隙）注入 messages |
| **SSE** | 规划流把 `AgentEvent` 推到前端时间线（含压缩、回环、工具起止） |
| **Live 评测** | `_AutoApproveRecorder` 自动批准 HITL，避免无头卡住 |

前端规划页：批准/拒绝按钮、纠偏输入框、取消按钮，对应上述控制面。

---

## 意图识别

模块：`services/travel_intent.py`。  
从用户 **偏好 Chip + 饮食 + 节奏 + 额外要求** 拼成 `intent_blob`，用意图表做触发词打分，得到主/次意图，并下发到 RAG、地图扩召回、网页搜索与评测断言。

### 意图表（`INTENT_PROFILES`）

| intent id | 典型触发 | 下游用途 |
| --- | --- | --- |
| `food` | 美食/小吃/火锅/夜市/吃货… | RAG/网页抬升餐饮词；地图扩搜美食街/特色餐厅 |
| `sightseeing` | 日落/拍照/看海/海滩/自然… | 抬升景点/打卡；地图扩搜滨海/公园等 |
| `family` | 亲子/带娃/研学… | 亲子景点/餐厅/酒店关键词 |
| `culture` | 文化/古迹/古镇/博物馆… | 人文景点扩召回 |
| `itinerary` | 行程/安排/几天… | 默认兜底 |

`detect_intent_ids`：**按触发命中次数排序**（不是死板按表顺序），默认最多 2 个意图；主意图的 `rag_boost` 优先占满名额，避免「风景+美食」被 food 抢走导致景点语义被截断。

输出：`TravelIntentResolution`（`intent_ids`、`primary_id`、`rag_boost`、`web_boost`、`map_keywords`、`match_any`）。

### 意图如何接到各链路

| 链路 | 用法 |
| --- | --- |
| **RAG Rewrite** | `rag_tool` 合并 `rag_boost`，检索更贴主题 |
| **候选池** | `collect_city_candidate_pool` → `resolve_travel_intent` → 按 `map_keywords` **扩召回** → `prioritize_pool_by_intent` 重排 |
| **网页搜索** | `web_search_tool` 按主意图加 `web_boost` 查询词 |
| **动态 Planner Prompt** | 明示「识别意图：…（主意图=…），规划与选点必须优先满足」 |
| **偏好/网页主题** | 与 `PreferenceConstraints`、`web_preference_signals` 互补：意图偏「主题类别」，偏好偏「日程/密度/避网红」等硬软约束 |
| **评测** | `require_intent_match` 用 `match_any` 检查行程文本是否命中意图词 |

说明：意图能提高复杂需求命中率，并提供可测断言；仍受地图候选覆盖与模型选点影响，**不是 100% SLA**。

与真机的关系：规划页勾选「自然风景/拍照/美食」并写美食向备注时，天津 dynamic 会解析出对应意图，驱动扩召回与搜索；若 Verify 发现重复 POI，则走 Harness 的回环，而不是改意图表。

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

### 本仓库检索链路怎么堆到当前分数

| 能力层 | 作用 | 对指标的贡献（经验） |
| --- | --- | --- |
| LLM / 规则 Query Rewrite | 把备注收成可检索关键词 | 抬升命中与 MRR |
| Hybrid（Dense ∩ BM25 RRF） | 语义 + 字面互补 | 减少漏召 |
| 噪声预过滤 | 去掉「文档开头」等 | Noise→0 |
| Cross-encoder Rerank | 语义重排专题片段 | Top1 / MRR 显著上升 |
| Redis Rerank/RAG 缓存 | 命中跳过 API | 延迟可降约 40%（命中时） |
| 目的地隔离 + 规则/用例对齐 | 防串城；规则词必须在攻略中 | Pollution→0；门禁可过 |
| Eval Hub 固化 | gate + quality + live | 可回归、可发版 |

历史对照实验（CHANGELOG，15-case 批次）曾录到：规则基线 Top1≈80% / MRR≈0.889 → +Rewrite → +Cross-encoder≈93.3% / 0.967 → 缓存命中延迟≈425ms。  
**当前仓库实测（18-case）**：Top1 **100%**、MRR **1.000**、延迟≈693ms（见上表）。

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
| **Agent Harness** | 会话记忆（事件+归档）、四层上下文压缩、HITL/steer/取消、工具读写门禁 |
| **意图识别** | `travel_intent`：food/sightseeing/family/culture… → RAG/地图/网页/Prompt/评测 |
| **回环重规划** | Verify 失败发 `VERIFY_RETRY`：按 POI ID 去重，从候选池换点；不够则「小吃街自由拼吃」+ notes |
| 智能调整 | 自然语言改某一天；「不想看海」换点；结果页快捷语 |
| 前端可视化 | 真机截图级：Hero、六城图卡、结果地图点位、历史列表 |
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
| Verify 回环重规划（POI 去重） | ✅ | `VERIFY_RETRY` + 候选池替换 / notes 降级 |
| Redis 五类缓存 | ✅ | 命中率看板 ⏳ |
| 知识版本门禁 | ✅ | ingest → published / 回滚 |
| Eval Hub + `/ops` | ✅ | gate/quality/effect |
| 历史 / 导出 / Docker | ✅ | — |
| README 真机截图 | ✅ | 规划/结果/调整/点位/历史 |
| 大规模多城基准 | ⏳ | 可扩展 |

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
