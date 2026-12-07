# SIU Alpha · Agent Runtime 契约

版本：v0.1-draft ｜ 日期：2026-12-07 ｜ 状态：**纸上定义，未接线**

> 本文件固定 Agent Runtime 的工具注册/调用、权限分级、调度并发、审计回放，
> 以及与 Persona 层共用的错误码与降级口径。代码侧对应 `siu_agent/runtime.py`：
> 结构体字段名与本文一一对应；`ToolRegistry` 可登记/查询，`RuntimeEngine`
> 当前为空实现（调用抛 `NotImplementedError("Day2 实现")`）。
> 本文件不描述任何已上线行为；当前没有 HTTP 入口、没有真实工具被执行。

## 1. 输入输出结构

### 1.1 工具条目 `ToolSpec`（注册表）

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `name` | str | — | 工具名，全局唯一，建议 `domain.action` 形式（如 `memory.search`） |
| `description` | str | — | 工具用途一句话说明 |
| `category` | str | — | 分级：`read` 只读 / `write` 写操作 |
| `parameters_schema` | dict | `{}` | 参数 JSON Schema（dict），键名与 `ToolCall.arguments` 对应 |
| `timeout_seconds` | int | 10 | 单次工具调用超时（秒） |
| `requires_confirmation` | bool | False | 写操作必须为 `True`；执行前要拿到用户确认 ID |
| `idempotent` | bool | False | 是否幂等：同幂等键重复调用不产生第二次副作用 |

### 1.2 调用请求 `ToolCall`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `call_id` | str | 是 | 调用唯一 ID，审计主键 |
| `tool_name` | str | 是 | 目标工具名，必须命中注册表 |
| `arguments` | dict | 否 | 调用参数，结构受 `ToolSpec.parameters_schema` 约束，默认 `{}` |
| `idempotency_key` | str \| null | 否 | 幂等键；重复键的并发调用只有一个生效，其余 409 |
| `persona_id` | str | 否 | 发起调用的人格标识（上下文隔离用），默认 `""` |
| `user_id` | str | 否 | 发起用户，按 `user_id` 隔离，默认 `""` |
| `confirmation_id` | str \| null | 否 | 用户确认 ID；写操作缺省或无效时拒绝执行，不依赖 prompt 自觉 |

### 1.3 调用结果 `ToolResult`

| 字段 | 类型 | 说明 |
|---|---|---|
| `ok` | bool | 工具是否执行成功；失败必须如实回传，不允许模型编造成功 |
| `call_id` | str | 回显调用 ID |
| `tool_name` | str | 回显工具名 |
| `output` | any | 工具输出（截断后）；失败时为 `null` |
| `error_code` | int \| null | 失败对应错误码（见 §3）；成功为 `null` |
| `error_message` | str \| null | 失败原因摘要；成功为 `null` |
| `duration_ms` | int | 执行耗时（毫秒），默认 `0` |

### 1.4 调度预算 `RuntimeBudget`

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `max_parallel_personas` | int | 3 | 并行人格实例上限 |
| `max_tool_steps` | int | 3 | 单次调度内每个实例的工具步数上限，防止无限自主循环 |
| `tool_timeout_seconds` | int | 10 | 单个工具调用超时（秒），与 `ToolSpec.timeout_seconds` 取更严者 |
| `max_tool_output_bytes` | int | 4096 | 单个工具输出落上下文的字节上限，超出截断 |

## 2. 路由（仅文档定义，Day2 再接线）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/alpha/runtime/call` | 单次工具调用，请求体 `ToolCall`，响应 `ToolResult` |
| POST | `/alpha/runtime/run` | 多人格并行调度；请求为 `PersonaRequest` 列表，响应为各人格结果列表 |
| GET | `/alpha/runtime/tools` | 列出已注册工具（`ToolSpec` 清单，不执行） |
| GET | `/alpha/runtime/audit/{call_id}` | 按调用 ID 查审计记录（`RuntimeCallRecord`） |

鉴权与 Host 规则沿用 2.1 契约 §0：单用户模式免 token；多账号模式需
`X-SIU-Token` 请求头或 `siu_session` Cookie；Host 不命中回环白名单返回 403。
本批路由不在 `siu_deepseek_proxy.py` 上注册；当前没有任何 HTTP 入口指向本包。

## 3. 错误码表

错误码常量与 Persona 层共用（`siu_agent/persona.py` 的 `ERR_*` / `ERROR_MESSAGES`）。

| HTTP 码 | 常量 | 中文错误信息（规范文案） | 触发场景 |
|---|---|---|---|
| 400 | `ERR_BAD_REQUEST` | 请求参数不合法 | `call_id` / `tool_name` 为空、`arguments` 非对象、幂等键/确认 ID 类型错误 |
| 401 | `ERR_UNAUTHORIZED` | 未登录或身份凭证无效 | 多账号模式缺 `X-SIU-Token` / Cookie，或凭证无效 |
| 403 | `ERR_FORBIDDEN` | 无权访问该资源 | 越权调用他人会话下的工具；或工具作用域越出授权根目录 |
| 404 | `ERR_NOT_FOUND` | 资源不存在 | `tool_name` 未在注册表中 |
| 409 | `ERR_CONFLICT` | 资源状态冲突 | 同幂等键并发调用重复提交；写操作确认状态与当前记录不一致 |
| 429 | `ERR_RATE_LIMITED` | 请求过于频繁或模型预算已用尽 | 并发/步数超预算；限流策略触发 |
| 500 | `ERR_INTERNAL` | 服务内部错误 | 工具执行未捕获异常；未列入上表的内部故障 |

## 4. 工具注册与调用协议

### 4.1 注册

- 注册表为声明式清单：`ToolRegistry.register(spec)` 只登记元数据，不绑定执行函数。
- 工具名全局唯一；重名注册拒绝（`ValueError`，路由层映射 409）。
- `category` 只能是 `read` / `write`；非法分级拒绝注册。
- 参数 schema 为 dict 形式的 JSON Schema；`arguments` 必须能通过该 schema 校验，
  校验不通过返回 400。

### 4.2 调用

- 单次调用超时 = `min(ToolSpec.timeout_seconds, RuntimeBudget.tool_timeout_seconds)`；
  超时按失败回传 `ToolResult(ok=False, error_code=500, error_message="timeout")`，不挂起等待。
- 输出超过 `max_tool_output_bytes` 截断；截断后仍在 `output` 中标注截断标记。
- 幂等：同一 `idempotency_key` 的并发调用只有一个生效；其余返回 409，不产生第二次副作用。
- 工具失败必须如实回传 `ToolResult`；执行器不得把失败包装成成功，也不得自动重试超过 1 次。

## 5. 危险操作确认

### 5.1 分级

| 分级 | 类别 | 确认要求 |
|---|---|---|
| 只读 | `category=read` | 不需要用户确认；注册表 `requires_confirmation=False` |
| 写操作 | `category=write` | 必须带有效 `confirmation_id`；缺省/无效时执行器直接拒绝，不依赖模型 prompt 自觉 |

### 5.2 确认流程（契约口径，Day2 落地）

1. Runtime 先产出预览：将要执行的工具、参数摘要、影响范围。
2. 用户确认后生成 `confirmation_id`，状态机：`pending → confirmed → done`。
3. 执行只引用 `done` 记录；模型不得把"预览"当作"已执行"。
4. 高危操作每次都要确认；同类非高危操作 24h 内可"记住选择"（后续迭代口径，本批不实现）。
5. 确认 ID 与 `call_id`、`persona_id`、`user_id` 绑定；跨会话复用视为无效。

## 6. 调度与并发

- 并行上限 `max_parallel_personas=3`；超出的实例排队，不抢占在跑实例的上下文。
- 每个人格实例持有独立上下文：会话历史、中间变量、工具结果互不可见。
- 共享长期记忆是唯一公共读源；记忆注入仍受 Persona 契约 §5.1 的隐私闸门约束。
- 单实例工具步数上限 `max_tool_steps=3`；达到上限即停，不进入无限自主循环。
- 汇总：`/alpha/runtime/run` 返回各人格结果列表，顺序与请求一一对应；
  跨人格的结论合并在 Persona 层之上做，Runtime 不替人格融合观点。

## 7. 审计与回放

### 7.1 审计记录 `RuntimeCallRecord`

每次工具调用落一条 JSONL 记录，字段如下：

| 字段 | 类型 | 说明 |
|---|---|---|
| `call_id` | str | 调用 ID，审计主键 |
| `persona_id` | str | 发起人格 |
| `user_id` | str | 发起用户 |
| `tool_name` | str | 工具名 |
| `arguments_summary` | str | 参数摘要（脱敏后，仅键名与类型，不含敏感正文） |
| `status` | str | `pending | confirmed | done | rejected | failed` |
| `started_at` | str \| null | ISO8601 开始时间 |
| `duration_ms` | int | 执行耗时（毫秒） |
| `confirmation_id` | str \| null | 用户确认 ID（写操作必填；只读为 `null`） |
| `result_code` | int \| null | 结果错误码；成功为 `null` |

### 7.2 留存与回放口径

- 审计只记摘要与状态，不记文件正文、不记敏感内容（路径在审计中脱敏为 `~/…/文件名`）。
- 回放可按 `call_id` 重建调用序列与状态流转；**回放不自动重放写操作**，
  重新执行写操作必须再次走 §5 的确认流程。
- 审计记录可被独立脚本解析；隐私扫描器不得在审计文件中检出敏感正文。

## 8. 失败降级（Runtime 侧）

| 故障类型 | 返回口径 |
|---|---|
| 工具未注册 | 404，`ToolResult(ok=False, error_code=404)` |
| 参数不合 schema | 400，`ToolResult(ok=False, error_code=400, error_message=字段定位)` |
| 写操作缺确认 ID | 403，`ToolResult(ok=False, error_code=403, error_message="confirmation_required")` |
| 工具执行超时 | `ToolResult(ok=False, error_code=500, error_message="timeout")` |
| 工具内部异常 | `ToolResult(ok=False, error_code=500, error_message=摘要)`；不向前端泄漏堆栈与本地路径 |
| 调度超并发/步数预算 | 429；在调度层拒绝排队中的实例，在跑实例不受影响 |

## 9. Day2 实现状态（2026-12-07）

> 本节记录 Day2 最小可演示闭环的落地范围。代码对应 `siu_agent/runtime.py`、
> `alpha_ui/runtime.js`，smoke 在 `tests/test_runtime_engine.py`。

### 9.1 已落地（本批降级 MVP）

- **工具（1 只读 + 1 写）**
  - 只读：`read_todos`（读注入目录下的 `todos.json`）。
  - 写：`write_todo`（写一条 `pending` 待办；必须带 `confirmation_id` 或参数内
    `confirm_token`，缺凭证直接 403 `confirmation_required`，**绝不落盘**）。
- **规划**：`RuntimeEngine.plan(task, available_tools)` 返回步骤清单；未注入时走
  关键词规则降级，可注入 `plan_llm` callable 替换；模块内不直连真实模型。
- **统一调度入口**：`dispatch(call)` 依次做形状校验（400）、查册（404）、
  幂等键缓存回放（同键重复调用返回上次结果，不二次执行）、确认闸门、
  超时执行（`min(spec, budget)`）、输出截断，并写审计记录。
- **审计记录**：每次调用落一条 `RuntimeCallRecord`，字段含 `tool_name` /
  `arguments_summary`（同义 `arguments_digest`）/ `duration_ms`（同义
  `elapsed_ms`）/ `status` / `confirmed` / `result_code` / `confirmation_id`。
- **最小 UI**：`window.SIURuntime.renderInto(container, data)` 渲染计划步骤、
  每步结果、待确认写入按钮；只做渲染与本地事件，**不发起 fetch / XHR**。
- **smoke**：`tests/test_runtime_engine.py` 共 8 条，含一条端到端
  （一句话任务 → 规划 → 顺序只读 → 方案文本 → 确认 → 写待办）。

### 9.2 仍是纸上条款（本批未实现）

- **HTTP 路由**：§2 的 `/alpha/runtime/call`、`/alpha/runtime/run`、
  `/alpha/runtime/tools`、`/alpha/runtime/audit/{call_id}` **未接 HTTP 路由，
  等集成线接线**；当前没有任何网络入口指向本包，也未在 `siu_deepseek_proxy.py`
  注册。
- 其余只读工具（课表 / 记忆 / 目标 / 文件 / Studio 记录）本批未进入演示闭环；
  数据源预留 `RuntimeBindings` 注入位，后续按 §4.1 注册。
- 多人格并行调度、排队与并发/步数预算的执行口径（§6）；`run_many` 目前为顺序执行。
- 确认状态机 `pending → confirmed → done` 的持久化、确认 ID 与
  `call_id/persona_id/user_id` 绑定校验（§5.2）。
- 高危操作 24h 记住选择、写操作撤销栈/回滚、审计 JSONL 落盘与独立回放脚本（§7.2）。
- 429 限流策略；真实模型规划接入；参数 schema 强校验（当前仅形状校验）。

### 9.3 未接线清单

- 未改 `siu_deepseek_proxy.py`、`SIU对话原型.html`、`siu_memory/`、
  `siu_user_model.py`、`siu_studio/`。
- 未连真实记忆库 / 画像库 / Studio 库；测试只读临时目录自造 fixture，
  不读取 `user_states/` 真实数据。
