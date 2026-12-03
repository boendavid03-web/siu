# SIU 2.0 · 现状架构与目标架构

> **版本**：v2.0-draft　**日期**：2026-12-03
> **适用范围**：SIU 本地开发版（代码根 `ui-prototype/`），描述 2.0 记忆引擎 / 用户模型 / 主动引擎 / 前端面板落地前后的结构。
> **读者**：零基础但只认硬证据的本科学生。术语第一次出现时给白话解释，能用表格就用表格。
>
> **证据标注约定**
>
> | 标注 | 含义 |
> |---|---|
> | 【现状】 | 当前源码里客观存在的结构（本轮已用 Select-String 复核锚点） |
> | 【已实现】 | 有前端入口 + 后端逻辑 + 持久化，链路闭合 |
> | 【计划】 | 2.0 设计目标，本轮尚未落地；不代表已经能跑 |
> | 【静态分析】 | 读源码 / 契约推导，未运行验证；静态结论不等于运行时一定如此 |
> | 【未验证】 | 代码无直接证据、运行时也未观察到，不猜 |
>
> 引用审计报告时标注"（审计报告 第 N 章）"。代码行号为本轮复核值，源码后续改动会漂移，复核前先 Grep。

---

## 0. 一页速览

| 问题 | 结论 | 标注 |
|---|---|---|
| 现在后端是什么形态？ | 单文件 Python 标准库 `http.server` 本地代理，无 Web 框架、无数据库 | 【现状】【静态分析】（审计报告 第 1.3 章） |
| 现在前端是什么形态？ | 单文件原生 HTML + CSS + JS 单页应用，无 React/Vue 框架 | 【现状】【静态分析】（审计报告 第 1.3 章） |
| 有没有独立的 Agent 核心（规划器 / 执行器 / 调度器）？ | 没有。所有对话行为内联在 `/chat` 处理流程里，唯一多步结构是一个最多 4 轮的工具循环 | 【现状】【静态分析】（审计报告 第 3.2 章） |
| 状态怎么持久化？ | 本机 JSON 文件 + 浏览器 localStorage；后端不解析业务实体，只做整对象覆写 | 【现状】【静态分析】（审计报告 第 5.1.1 章） |
| 2.0 要拆成什么样？ | `core/ modules/ storage/ providers/ frontend/ tests/ docs/` 分层；先落记忆与画像存储层，再落认知层与面板，模块扩展最后做 | 【计划】（契约 §1–§5） |

> 白话：现在的 SIU 像"一间所有家具都堆在两个大房间里的平房"——后端一个文件、前端一个文件，业务规则靠代码里写死的分支判断。2.0 要做的是"先把储物间（存储层）和工作台（认知层）隔出来"，而不是一上来就重写全部界面。

---

## 1. 现状架构（2026-12-03 源码核对）

### 1.1 组件清单

| 组件 | 文件 | 规模（本轮核对） | 职责 | 标注 |
|---|---|---:|---|---|
| 后端代理 | `siu_deepseek_proxy.py` | 单文件后端（行数随改动漂移，以 Grep 为准；审计 0.4 章记 4,821 行） | 转发云端模型接口、拼系统提示词、解析少量标记、读写本机 JSON、跑四个后台线程 | 【现状】 |
| 前端单页 | `SIU对话原型.html` | 8,600 行（与审计 0.4 章一致） | 全部界面、对话收发、标记抽取、确认卡、状态镜像、localStorage 缓存 | 【现状】 |
| Windows 桌面壳 | `SIU桌面版.pyw` | 749 行（审计 0.4 章） | 托盘常驻、轮询推送队列、弹窗通知；GUI 降级链 pywebview → PySide6 QtWebEngine → Edge `--app` | 【现状】【静态分析】（审计报告 第 1.3 章） |
| 标记校验模块 | `siu_markers.py` | Phase 0 加固模块 | 对模型输出的 `[[SIU_*]]` 标记做白名单类型 / 字段类型 / 长度 / 越权键校验，非法标记进 `rejected`，不静默应用 | 【现状】【静态分析】 |
| 用户画像存储 | `siu_user_model.py` | 594 行（本轮核对） | `UserModelStore`：12 维度画像条目 + 历史快照，SQLite 落库；HTTP 端点与前端面板对接状态以主线程仓库为准 | 【现状】存储层骨架已落地；【计划】端点 / 面板对接（契约 §2、§4、§5） |
| 记忆引擎包 | `siu_memory/`（`engine.py` / `migration.py`） | 包目录已存在（本轮复核：`MemoryStore`、`migrate_state_memories` 定位） | 契约 §1 定义的 `MemoryStore`：七类记忆、FTS5 检索、冲突 / 替代 / 衰减、导出导入、旧数据迁移 | 【现状】骨架落地（未通读实现、未执行测试）；【计划】端点 / 面板对接与评测 |
| 主动引擎 | `siu_proactive.py` | 文件已存在（本轮复核：`ProactiveEngine` 类定位） | 契约 §3 定义的 `ProactiveEngine`：候选生成、评分、配额 / 静默过滤、回答回流 | 【现状】骨架落地（未通读实现、未执行测试）；【计划】端点 / 面板对接与评测 |

### 1.2 现状运行环境与绑定

| 项 | 值 / 事实 | 证据 | 标注 |
|---|---|---|---|
| 监听地址 | `127.0.0.1`，端口默认 `8787`（可用环境变量 `SIU_PROXY_PORT` 覆盖） | `siu_deepseek_proxy.py:39-40`：`HOST = "127.0.0.1"` | 【现状】【静态分析】 |
| 后端依赖 | 顶层 import 全部为 Python 标准库（`json/os/re/secrets/shutil/ssl/sys/threading/time/uuid/urllib/datetime/http.server/Path` 等）；第三方库均为函数内惰性导入 | `siu_deepseek_proxy.py:17-37`；审计报告 第 1.3 章 | 【现状】【静态分析】 |
| 数据库 | 无。全文件无 `sqlite3 / faiss / chroma / numpy / sentence` 业务命中 | 审计报告 第 5.1.1、5.2.2 章；本轮 Grep 复核 | 【现状】【静态分析】 |
| 模型出口 | OpenAI 兼容 `chat.completions` 接口；默认 provider 为 deepseek | 审计报告 第 3.1 章；本轮 Grep 复核 `chat/completions` 调用点存在 | 【现状】【静态分析】 |

### 1.3 现状架构图

```mermaid
flowchart TD
    U["用户"] --> SHELL["Windows 桌面壳<br/>SIU桌面版.pyw（749 行）<br/>托盘 + 15s 轮询推送"]
    U --> BROWSER["浏览器 / PWA<br/>SIU对话原型.html（8600 行）<br/>原生 JS 单页"]
    SHELL -.->|"轮询 /push/queue"| PROXY
    BROWSER -->|"POST /chat（SSE 流式）<br/>POST /state（全量覆写）"| PROXY
    BROWSER --> LS[("浏览器 localStorage<br/>siu_live_state_v1 / siu_ui_v1")]
    PROXY["本地代理<br/>127.0.0.1:8787<br/>siu_deepseek_proxy.py（单文件后端，行数以 Grep 复核为准）"]
    PROXY -->|"system prompt + 前 40 条记忆<br/>最近 40 条历史"| LLM["云端 LLM API"]
    LLM -->|"正文文本 + [[SIU_*]] 标记"| PROXY
    PROXY -->|"两个只读文件工具<br/>list_local_dir / read_local_file"| FS["授权目录文件区"]
    PROXY --> STATE[("JSON 状态文件<br/>user_states/siu_state_<uid>.json<br/>legacy siu_state.json")]
    SCHED["scheduler_loop 30s"] --> STATE
    SCHED -->|"push_brief 单次调 LLM 写简报"| LLM
    SCHED --> PQ[("pushes_queue.json")]
    ORG["organizer_loop 20s / dedupe_loop 60s"] --> FS
    RAIN["rain_loop 60s"] --> YKT["雨课堂 API"]
    WD["watchdog 计划任务 / 脚本"] -.->|"巡检 / 拉起"| PROXY
```

**读图要点（现状约束）：**

1. **业务状态回写几乎全部经过前端**：模型吐标记 → 前端正则抽取 → 确认卡放行 → 前端数组变更 → `POST /state` 整对象覆写；后端不解析、不校验记忆实体（审计报告 第 5.1.1 章）。
2. **LLM 只有两只只读"手"**：`list_local_dir`、`read_local_file`；写文件、删文件、改设置、发消息都不由模型执行（`siu_deepseek_proxy.py:741/747/802`；审计报告 第 3.4 章）。
3. **后台四个线程全是规则节拍触发**：scheduler / organizer / dedupe / rain；只有 scheduler 的简报文案会调一次 LLM，其余三个全程不调模型（审计报告 第 3.8 章）。
4. **记忆是扁平文本数组**：条目只有 `id/text/section/ts` 四字段，每轮取前 40 条拼进 system prompt，无检索、无排序、无衰减（本轮复核：后端 `memories[:40]` 注入点 Grep 定位；前端 `addMemory` 落库结构 `SIU对话原型.html` Grep `memories.push` 定位；审计报告 第 5.1.2 章）。

### 1.4 一次 `/chat` 请求的现状时序

```mermaid
sequenceDiagram
    participant FE as 前端（浏览器/壳）
    participant PX as 本地代理 proxy
    participant LLM as 云端模型
    participant FS as 授权目录文件
    participant ST as JSON 状态文件

    FE->>PX: POST /chat {messages, memories[], youMd, ...}
    PX->>PX: 统一会话闸门校验（未登录 401）
    PX->>PX: 组装 system prompt<br/>history[-40:]、memories[:40]、interests 等
    PX->>LLM: 单次流式请求（带 tools 表）
    alt 模型回 tool_calls
        loop 最多 4 轮（for _round in range(4)）
            PX->>FS: 执行只读文件工具（越权/敏感名单拦截）
            FS-->>PX: 纯文本结果（截断 24000 字符）
            PX->>LLM: 工具结果以 role=tool 回填，继续推理
        end
    end
    LLM-->>PX: 正文文本（夹带 [[SIU_*]] 标记）
    PX-->>FE: SSE 逐条回流 + done.status（ok/truncated/error）
    FE->>FE: extract* 正则抽取标记 → 确认卡（记住/忽略）
    Note over FE: 只有 done.status === "ok" 才允许业务落库
    FE->>ST: POST /state 全量覆写（revision 乐观对账 + 原子写）
```

**时序上的现状断点（静态分析）：**

| 环节 | 现状 | 证据 / 出处 |
|---|---|---|
| 上下文挑选 | 不做按需检索：历史取最近 40 条，记忆取数组前 40 条，超出本轮模型看不到 | 本轮复核：`history[-40:]` 与 `memories[:40]` 注入点（Grep 定位）；审计报告 第 5.2.1 章 |
| 工具循环边界 | 循环结束、响应关闭，本轮上下文即销毁；没有跨请求存活的执行任务对象 | 审计报告 第 3.2、3.5 章 |
| 错误重试 | 模型调用单次 `urlopen`，循环外无 retry、无退避；失败转文本或 SSE `error` 帧 | 审计报告 第 3.6 章 |
| 标记落库门禁 | 前端只有 `done.status === "ok"` 才写业务状态；error / truncated / 断流保留文本但不落库 | 审计报告 第 3.6 章 |

### 1.5 现状里已经具备、2.0 可以复用的东西

| 可复用资产 | 说明 | 标注 |
|---|---|---|
| 本地回环绑定 + 会话闸门 | 代理只绑 `127.0.0.1`；GET / POST 均有统一未登录 401 闸门（公开路径白名单除外） | 【现状】【静态分析】（本轮复核：GET 闸门 `if path not in _PUBLIC_GET`、POST 闸门 `if path not in _PUBLIC_POST`，Grep `_PUBLIC_GET` / `_PUBLIC_POST` 定位） |
| 标记协议主干 | `[[SIU_*]]` 标记 → 前端抽取 → 确认卡 → 落库的链路已跑通；2.0 的记忆 / 画像条目可沿用"提议—放行"门禁思路 | 【现状】（审计报告 第 3.2 章） |
| 文件整理两阶段确认 | plan 预览 → `plan_id` 绑定 → apply 执行 → 指纹复核 → 可撤销；是 2.0 模块安装确认流的参照样板 | 【现状】【静态分析】（审计报告 第 12.3、9.12 章） |
| 原子写与 revision 对账 | JSON 先写 `.tmp` 再 `replace()`；`/state` 覆盖前 revision 校验，缺版本 428、不符 409 | 【现状】【静态分析】（审计报告 第 12.4、12.8 章） |
| 画像存储骨架 | `siu_user_model.py` 已建 12 维度表 + 历史快照表 + 隔离约束，可直接作为认知层地基 | 【现状】【静态分析】（`siu_user_model.py:137-183`） |

---

## 2. 2.0 目标架构（计划态）

> 本节除标注【现状】外，均为【计划】：目录划分与接口以 `docs/SIU_API_CONTRACT_2.md` 为准；目标分层图参考审计报告 第 16.G-2 章建议态。

### 2.1 目标目录划分

| 目录 | 职责 | 对应契约 / 现状 | 状态 |
|---|---|---|---|
| `core/` | 应用编排：请求入口、会话上下文组装、引擎调度、事件分发；不含业务数据结构 | 现状内联在 `do_POST` 长链里（审计报告 第 3.2 章） | 【计划】 |
| `storage/` | 持久化层：SQLite 连接、表结构、迁移、索引；记忆库与画像库的读写收口在此 | 契约 §1.1、§2；`siu_user_model.py` 已有雏形 | 【计划】记忆库；【现状】画像库骨架 |
| `modules/` | 功能模块（功能工坊）：声明式 manifest、schema、layout、workflows、权限声明；第一版不执行任意代码 | 契约未覆盖；见 `docs/SIU_CUSTOM_MODULE_DESIGN.md` | 【计划】 |
| `providers/` | 模型提供商适配：DeepSeek / OpenAI 兼容 / 本地模型；密钥读取与出站组装 | 现状散落在 `load_config` / `_stream_round` 中 | 【计划】 |
| `frontend/` | 前端静态资源：对话页 + `#memory` / `#profile` / `#proactive` 三面板；真实 fetch 契约 §4 端点，禁止占位假数据 | 契约 §5 | 【计划】 |
| `tests/` | 隔离单元 / 引擎测试：`test_memory_*.py`、`test_profile_*.py`、`test_proactive_*.py`；临时目录跑，不碰真实用户数据 | 契约 §1.4；现状 `tests/` 为端到端验收探针（审计报告 第 12.12 章） | 【计划】新引擎测试；【现状】验收脚本 |
| `docs/` | 本目录：接口契约、设计文档、验收记录 | 现状已有 20 份 Beta 文档 | 【现状】 |

### 2.2 目标架构图

```mermaid
flowchart TD
    subgraph L1["接入层"]
        DESK["桌面壳"]
        WEB["Web / PWA"]
    end
    subgraph L2["界面层 frontend/"]
        CHAT["对话页"]
        PMEM["#memory 个人记忆面板"]
        PPROF["#profile AI 眼中的我"]
        PPRO["#proactive 主动提问中心"]
    end
    subgraph L3["编排层 core/（计划）"]
        GATE["会话闸门 / 鉴权"]
        ASM["上下文组装器<br/>检索 + token 预算"]
        BUS["事件分发（计划）"]
    end
    subgraph L4["认知层"]
        MEM["MemoryStore<br/>七类记忆 + FTS5 混合检索"]
        UM["UserModelStore<br/>12 维度画像 + 历史"]
        PE["ProactiveEngine<br/>候选生成 + 评分 + 回流"]
    end
    subgraph L5["存储层 storage/"]
        DB[("SQLite 主库<br/>memories / profile / history / fts")]
        FS2["用户授权文件区"]
    end
    subgraph L6["模型层 providers/"]
        ADP["Provider 适配<br/>云端 / 本地模型"]
    end
    L1 --> L2 --> L3
    L3 --> L4
    L4 --> L5
    L3 --> L6
    ADP --> CLOUD["云端模型"]
    ADP --> LOCAL["本地模型（计划）"]
    PE --> MEM
    PE --> UM
    ASM --> MEM
    ASM --> UM
```

### 2.3 现状 → 目标映射表

| 现状结构 | 2.0 归属 | 迁移方式 | 标注 |
|---|---|---|---|
| 单文件代理 `siu_deepseek_proxy.py` 4,885 行 | `core/`（编排）+ `providers/`（模型适配）+ `storage/`（持久化） | 渐进抽取：先把记忆 / 画像读写从 `/state` 整对象覆写中拆出，再抽模型调用；不做一次性重写 | 【计划】 |
| 扁平 `memories[]`（id/text/section/ts） | `storage/` 记忆库 `memories` 表 | 经 `migrate_state_memories` 幂等迁移：`external_id = 旧 id`，重复跑 `skipped`；旧 JSON 保留为回滚依据 | 【计划】（契约 §1.3） |
| `youMd` 自述长文 + 零散记忆 | `UM` 画像 12 维度 + `MEM` 记忆条目 | 自述内容不强制拆解；画像条目由对话 / 记忆回流写入，来源标注 `user/inferred/memory` | 【计划】（契约 §2） |
| 定时 scheduler 线程 | `PE` 主动引擎 + 后台节拍 | 规则节拍保留；"问什么、何时问"改由引擎按缺口 / 过期 / 高频主题生成候选，评分后排队 | 【计划】（契约 §3） |
| 前端硬编码视图与事件委托 | `frontend/` 三面板 + 真实 fetch | 先接契约 §4 既有端点；空态 / 错误条按契约 §5 呈现，不伪造内容 | 【计划】 |
| 标记校验 `siu_markers.py` | `core/` 入站校验 | 保留白名单 / 类型 / 越权键校验；新标记类型须先在模块 spec 登记 | 【现状】复用 |

---

## 3. 渐进迁移路径

> 原则（参照审计报告 第 15.9 章排期思路与契约所有权）：先打地基（存储与检索），再通链路（端点 + 面板），最后扩边界（模块与沙箱）。每个阶段都可独立验收，不在同一轮里改跨层代码。

### 阶段 P0 · 存储地基（先做）

| 事项 | 产出 | 验收口径 | 标注 |
|---|---|---|---|
| 落地 `siu_memory` 包：`MemoryStore` 表结构、索引、FTS5、CRUD、检索、导出导入 | 契约 §1.1–§1.2 API 签名固定 | `tests/test_memory_engine.py`、`tests/test_memory_migration.py` 真跑；token 预算截断、账号隔离、软删 / 恢复、替代链、衰减只降权逐项通过 | 【计划】（契约 §1.4；测试结果本轮未出，不写"已通过"） |
| 打通画像库 HTTP 端点 | 契约 §4 `/profile/*` 端点 | 登录态取 user_id，请求体 user_id 一律忽略；`/profile/snapshot` 按维度分组返回 | 【计划】 |
| 旧状态迁移工具 | `migrate_state_memories` + CLI，`dry_run` 可先统计 | 幂等：二次运行 `added=0 skipped=N`；事务回滚不留半截数据 | 【计划】（契约 §1.3） |

### 阶段 P1 · 认知链路（接记忆与画像进对话）

| 事项 | 产出 | 验收口径 | 标注 |
|---|---|---|---|
| `/chat` 接入记忆检索 | 请求 `use_memory` / `memory_budget`；服务端检索后注入 system，SSE 回 `memory_used` | 召回结果带来源与时间；`tokens_used <= budget`；默认有会话时 `use_memory=true` | 【计划】（契约 §4） |
| 落地主动引擎 `siu_proactive.py` | `ProactiveEngine` 候选生成 / 评分 / 配额 / 静默 / 回答回流 | 评分各分量在 `score_parts` 透明返回；回答抽取后写记忆并同步画像；规则优先，LLM 只后置润色措辞 | 【计划】（契约 §3；见 `docs/SIU_PROACTIVE_ENGINE_DESIGN.md`） |
| 前端三面板 | `#memory` / `#profile` / `#proactive` | 真实 fetch；类型徽标 / 重要度 / 来源 / 时间；确认 / 纠正 / 删除 / 恢复；接口失败显示错误条 | 【计划】（契约 §5） |

### 阶段 P2 · 扩展边界（最后做）

| 事项 | 产出 | 验收口径 | 标注 |
|---|---|---|---|
| 模块注册表与声明式 manifest | `modules/` 规范：schema / layout / workflows / permissions | 第一版禁止任意代码执行；安装走预览 → 确认 → 启用两阶段；版本快照可回滚 | 【计划】（见 `docs/SIU_CUSTOM_MODULE_DESIGN.md`） |
| 权限门与审计收口 | 读写分级、敏感数据拦截、操作日志 | 对照审计报告 第 12.13 章残余风险逐项收窄 | 【计划】 |

### 迁移期间的兼容约束

1. **不碰真实实例 8787**：隔离测试只用 `tempfile.mkdtemp()` 或 `_ppt_demo/` 副本；不读写 `siu_state.json`、`user_states/`、`siu_auth.json`、`siu_invites.json`、`settings.json`、`pushes_queue.json`（契约 §0）。
2. **双写过渡**：记忆库上线初期，前端旧 `memories[]` 与新库并存；检索以新库为准，迁移完成并核对条数后再停旧镜像写入（具体双写窗口由主线程排期定，本轮不承诺）。
3. **文件所有权不越界**：记忆包、画像 / 引擎脚本、本文档分别归属不同开发单元；改别人拥有的文件前先对契约（契约 0 文件所有权表）。

---

## 4. 证据缺口与未验证项

| 事项 | 现状 | 标注 |
|---|---|---|
| 目标分层图的运行期表现 | 图为计划态，未在本机起服务验证；并发、时序、性能均无压测数据 | 【未验证】 |
| 源码行数漂移 | 后端本轮核对 4,885 行，审计 0.4 章记 4,821 行；两处行号引用以本轮 Grep 复核值为准 | 【静态分析】 |
| 现有 Phase 0 测试是否通过 | `tests/test_phase0_security.py`、`tests/test_markers_validation.py` 已编写；本轮未执行，通过 / 失败状态未验证 | 【未验证】 |
| 本地模型（Ollama）通路 | 审计报告 第 16.F 章记为部分实现；2.0 目标图中的本地模型出口尚未落地 | 【未验证】【计划】 |
| 多账号并发写真实表现 | 状态隔离有测试骨架；多进程 / 多端并发写冲突的运行期行为未做压测 | 【未验证】 |
