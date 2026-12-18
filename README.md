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

本仓库在 [智旅云图 / zhilv-yuntu](https://github.com/tutu-zzz/zhilv-yuntu) 基础上演进。下文用对照表写清：**以前（上游/早期） vs 现在（本仓库）** 差在哪里。截图全部来自 **本机真实生成与保存**（天津 dynamic 行程 `trip_天津_2026-12-18` 等），不是设计稿。

> **数据边界**：6 城本地 Markdown 攻略仅供 RAG 参考；动态城市实体来自当次高德候选；网页证据用于软属性加权。门票、房价、营业状态均为规划估算，不保证实时可订。

---

## 目录

- [效果展示（真机运行结果）](#效果展示真机运行结果)
- [与上游 / 早期版本的技术差异](#与上游--早期版本的技术差异)
- [前端页面说明](#前端页面说明)
- [核心技术详解](#核心技术详解)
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

## 与上游 / 早期版本的技术差异

对照对象：[tutu-zzz/zhilv-yuntu（智旅云图）](https://github.com/tutu-zzz/zhilv-yuntu) 及本仓库早期「Prompt + RAG 出行程」形态。下表写的是 **能力差异**，不是否定上游——上游已有 RAG、地图、导出等扎实底座。

### 总览对照

| 维度 | 以前（上游 / 早期） | **现在（Loaftrip 本仓库）** |
| --- | --- | --- |
| 未沉淀城市 | 能力弱或难稳定生成 | **dynamic**：高德候选池 + Research→Plan→Verify |
| Planner 输出 | 易直接写中文地名（易幻觉） | **只交 POI ID**，服务层回填实体 |
| 额外要求 | 多进 Prompt，难保证落地 | **`PreferenceConstraints`** 解析 → 打分 / force·forbid 装配 |
| 网页搜索 | 原文塞给模型为主 | **主题证据**（避网红/本地菜/景观…）写入 `web_signals` 改排序 |
| 行程校验 | 弱或靠模型自觉 | **Verify 确定性检查** + **回环重规划**（POI 去重/换池） |
| 过程可见 | 黑盒为主 | **SSE**：phase / tool / `verify_retry` / steer / HITL |
| 智能调整 | 有基础编辑 | **日级自然语言 + 快捷语**；避海等可换点 |
| RAG 质量 | 规则/LLM Rewrite + Rerank 演进中 | Hybrid RRF + 目的地隔离；评测 **Top1 100% / MRR 1.000**（18 case） |
| 知识运营 | 入库为主 | **指纹版本 + 发布门禁 + 快照回滚** |
| 评测 | 检索脚本为主 | **Eval Hub** 分层 gate/quality/effect + `/ops` 趋势 |
| 前端观感 | 偏表单 | **氛围 Hero、六城图卡、结果点位图、历史 Hero**（见真机截图） |

### 差异一：额外要求从「写进 Prompt」→「改选点」

| | 以前 | 现在 |
| --- | --- | --- |
| 「一天两个景点」 | 模型可能忽略 | `two_spots` 约束密度，装配补上下午景 |
| 「只有第 N 天看海/日出」 | 易变成天天滨海 | `ThemeSchedule` **按天 force/forbid**；未提则不封杀滨海 |
| 「本地菜 / 避网红」 | 文案层提示 | 本地打分 + **网页主题证据** 加权/降权 |

模块：`trip_preference.py`、`web_preference_signals.py`、`trip_service.py`。

### 差异二：网页搜索从「参考原文」→「结构化证据」

| | 以前 | 现在 |
| --- | --- | --- |
| 用法 | 摘要进 LLM 上下文 | 按主题检索 → 地名打标 → `pool.web_signals` |
| 主题例 | — | `avoid_viral` / `local_food` / `landscape` / `family` / `quiet` |
| 失败 | 可能阻断或空提示 | 降级不阻断主流程；结果可缓存 |

### 差异三：动态城市从「难规划」→「候选池 + 回环」

| | 以前 | 现在 |
| --- | --- | --- |
| 实体来源 | 易编造 | **仅候选池 POI**（真机点位页可见声明） |
| 质量闸 | 弱 | Verify：天数、**景点/餐饮 ID 不重复**、可选间距 |
| 失败处理 | 直接烂尾或硬过 | **`VERIFY_RETRY`**：只改冲突、保留美食主线/节奏/交通框架 |
| 池不够 | 重复或空 | 「小吃街自由拼吃」+ `notes` / `daily_note` 软降级 |

真机过程文案（正常纠偏，非崩溃）：

```text
校验未通过，回环重规划：请仅修正重复项，保留整体框架（美食主线、轻松节奏、地铁+步行、第三天加量）…
不要复用 B0IA3PH2XL / B00160DB75 / B0FFHSQBIK …；不够则「小吃街自由拼吃」…
```

对应截图链路：规划页点「开始规划」→ SSE 可见回环 → 结果页出天津 4 日行程 → 可保存进历史。

### 差异四：RAG / 知识 / 评测工程化加深

| | 以前 | 现在 |
| --- | --- | --- |
| 召回 | 向量 + 规则 Rerank 起步 | **Hybrid（Dense∩BM25 RRF）** + Cross-encoder + 可选 Redis |
| 串城 | 曾是痛点 | `destination` metadata + pollution=0 门禁 |
| 发布 | 清库入库 | `ingested` → quality → **`published` / `gate_failed`** + 快照回滚 |
| 评测 | 单脚本 | Eval Hub **full**（结构门禁 + 黄金集 + 检索 + live） |

### 差异五：产品前端与可观测

| | 以前 | 现在 |
| --- | --- | --- |
| 规划页 | 表单为主 | Hero + 热门目的地图卡 + 快捷语（**图一真机**） |
| 结果页 | 文本行程 | 地图、天气、按天预算、点位图、智能调整（**真机**） |
| 历史 | 列表 | 氛围图 + 多城混合 curated/dynamic（**真机**） |
| 运维 | 日志 | `/ops/summary`、趋势、知识版本列表 |

更细的机制说明见下一节「核心技术详解」。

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

本节展开「现在怎么做」；与上游差异总表见 [与上游 / 早期版本的技术差异](#与上游--早期版本的技术差异)。  
下文机制均可在真机流程中观察到（天津 dynamic 截图、SSE 回环文案、点位「高德 POI 候选池」声明）。

### 1. 双路径城市规划

| 路径 | 触发 | 技术要点 |
| --- | --- | --- |
| **curated** | 六城沉淀攻略 | RAG（Hybrid + Rewrite + Rerank）→ Planner → 装配 |
| **dynamic** | 其他城市（如天津） | 高德候选池 → 网页证据 → **Research→Plan→Verify** → POI ID 回填 |

`city_resolver_service` 做行政区解析与覆盖分级；省级过大等会拒绝并提示改具体城市。

### 2. 动态路径：Research → Plan → Verify（含回环重规划）

实现：`MultiPhaseOrchestrator`（`agents/phases.py`）+ `trip_planner_agent`。

```text
Research（天气 / web_search，可并行）
    → Plan（只输出候选池内 spot_poi_id / meal_poi_id / hotel_poi_id）
    → Verify（check_itinerary_constraints 等确定性检查）
         ├─ 通过 → 提交装配
         └─ 失败 → 发出 VERIFY_RETRY（「校验未通过，回环重规划」）
                    把 feedback 喂回 Plan，有限次重试
```

**Verify 硬约束**（`check_itinerary_constraints` / submit gate）：

- `day_index` 连续且匹配行程天数
- **景点 / 餐饮 POI ID 不跨天重复**
- 可选：景点两两距离不超过用户间距上限
- 动态提交前：通常要求已 `web_search`、`fact_check` 通过；ID 必须落在候选池（禁止幻觉地名）

前端 SSE 会收到 `verify_retry` 事件，时间线可见「校验未通过，回环重规划：…」。

#### 真实 feedback 示例（天津动态规划）

当 Verify 发现重复景点/餐饮时，回环给 Plan 的纠偏指令形如（保留整体框架，只改冲突项）：

```text
校验未通过，回环重规划：请仅修正重复项，保留整体框架
（美食主线、轻松节奏、地铁+步行、第三天加量）：
1) 第4天返程日景点改为候选池中未使用的近站/轻松景点，
   或改为纯伴手礼采购+返程（不设重复景点），
   不要复用意式风情区 B0IA3PH2XL；
2) 第3天下午加量点改用候选池中未使用的景点
   （如五大道片区其他候选或室内相声茶馆类），
   不要复用古文化街 B00160DB75；
   小吃二刷需求可在 daily_note 中提示但不作为正式景点；
3) 餐饮去重：石头门坎 B0FFHSQBIK 仅保留一次（建议第1天晚餐），
   第3/4天午餐改用其他未使用餐饮候选；
   津门张记 B0J1ZCQ5YL 仅保留第1天午餐，第3天晚餐换未使用候选；
4) 若候选池餐饮不够填满去重后的餐位，
   可将部分餐次标为「小吃街自由拼吃（不计正式餐饮POI）」并在 notes 说明，避免重复。
```

技术含义：

| 手段 | 作用 |
| --- | --- |
| **POI ID 级去重** | 用高德 ID（如 `B0IA3PH2XL`）精确禁止复用，而不是比中文名模糊匹配 |
| **未使用候选替换** | 只从当前城市候选池里挑尚未占用的点 |
| **软需求进 daily_note** | 「想再刷一次小吃街」写备注，不占正式 `spot_poi_id` |
| **池耗尽降级** | 「小吃街自由拼吃」占位，避免硬凑重复 ID |
| **保留框架** | 重规划不推翻美食主线 / 节奏 / 交通偏好，只修冲突 |

装配层 `trip_service` 再次校验：池外 ID、重复 `day_index`、间距等，拒绝非法草稿。

### 3. POI-ID 锚定（反幻觉）

动态 Planner **协议级**只交 ID；名称、地址、坐标、图片由服务层按候选池回填。结果页点位文案明确「来自当前城市的高德 POI 候选池」。评测黄金集 / live 可断言 `forbid_invented_poi`。

### 4. 偏好约束落地（不只写进 Prompt）

`trip_preference.py` → `PreferenceConstraints`：两景点密度、看海/日出日程、本地菜、避网红等进入 **打分与 force/forbid 装配**。未提看海时不封杀滨海点。

### 5. 网页主题证据进排序

`web_preference_signals.py`：按主题检索 → 地名打标 → `pool.web_signals` → 改选点权重（避网红、本地菜、景观、亲子、清静等）。搜索可 Redis 缓存。

### 6. curated RAG 工程化

Rewrite（LLM/规则）→ Embedding → Hybrid（向量+BM25 RRF）→ 噪声过滤 → Cross-encoder Rerank（可缓存）→ 目的地隔离 → Planner。质量门禁与知识版本见后文。

### 7. 智能调整

结果页自然语言 / 快捷语 → `edit_trip`：可换点（如避海）、改密度；已绑定 POI 时软改说明；预算结构与日期可保留。

### 8. 可观测与评测

- 规划中：SSE（phase / tool / **verify_retry** / steer / HITL）
- 知识：指纹版本、发布门禁、快照回滚
- Eval Hub：`gate` / `quality` / `effect`；`/ops` 趋势与漂移

### 9. 缓存与持久化

Redis：天气 / 地图 / RAG / Rerank / 网页搜索（可关、可降级）。  
SQLite：用户主动保存的行程（历史页）。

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
