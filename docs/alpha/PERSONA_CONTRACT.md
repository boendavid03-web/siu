# SIU Alpha · Persona（人格）层契约

版本：v0.1-draft ｜ 日期：2026-12-07 ｜ 状态：**纸上定义，未接线**

> 本文件固定 Persona 层的输入输出、路由、错误码、预算超时、权限与降级口径。
> 代码侧对应 `siu_agent/persona.py`：结构体字段名与本文一一对应；执行器
> `PersonaEngine` 当前为空实现（调用抛 `NotImplementedError("Day2 实现")`）。
> 本文件不描述任何已上线行为；除标注的既有 2.1/2.2 闸门外，不在代理上接线。

## 1. 输入输出结构

### 1.1 请求 `PersonaRequest`（`POST /alpha/persona/respond` body）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `persona_id` | str | 是 | 人格标识，对应 `personas.json` 中的 type id（如 `INTJ` / `INTP`） |
| `user_id` | str | 是 | 发起用户；多账号模式按 `user_id` 隔离，单用户模式为 `u_local` |
| `message` | str | 是 | 本轮用户消息正文 |
| `session_id` | str | 是 | 会话标识；同一会话的多轮上下文归属于该 session |
| `context_memory_ids` | list[str] | 否 | 请求注入的长期记忆 id 列表；必须全部通过既有隐私/来源闸门后才可用，默认 `[]` |
| `context_profile_dimensions` | list[str] | 否 | 请求注入的画像维度列表，取值见 `siu_user_model.DIMENSIONS`（12 维），默认 `[]` |
| `metadata` | dict | 否 | 调用方附加元数据，不透传给模型，默认 `{}` |

### 1.2 响应 `PersonaReply`

| 字段 | 类型 | 说明 |
|---|---|---|
| `ok` | bool | 业务是否成功；降级返回带 `degraded=True`，不允许编造成功 |
| `persona_id` | str | 回显请求中的 `persona_id` |
| `reply_text` | str | 人格回复正文；降级路径可为空串 |
| `used_memory_ids` | list[str] | 本轮实际进入上下文的记忆 id（脱敏回显，不含正文） |
| `used_profile_dimensions` | list[str] | 本轮实际使用的画像维度 |
| `degraded` | bool | 是否走了降级路径，默认 `False` |
| `degrade_reason` | str \| null | 降级原因：`model_unavailable` / `timeout` / `invalid_schema` / `budget_exhausted`；未降级为 `null` |
| `tokens_used` | int | 本轮 token 估算（启发式，不是计费口径），默认 `0` |
| `error` | str \| null | 错误信息摘要；成功为 `null` |

### 1.3 预算 `PersonaBudget`

| 字段 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `max_input_tokens` | int | 4000 | 单次输入 token 上限（system、记忆、画像、历史消息合计） |
| `max_output_tokens` | int | 1024 | 单次输出 token 上限 |
| `timeout_seconds` | int | 15 | 单次模型调用超时（秒） |
| `max_requests_per_minute` | int | 20 | 每分钟模型请求上限，超出返回 429 |

## 2. 路由（仅文档定义，Day2 再接线）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/alpha/persona/respond` | 执行一轮人格对话，请求体 `PersonaRequest`，响应 `PersonaReply` |
| GET | `/alpha/persona` | 列出可用人格（元数据，不调用模型） |
| GET | `/alpha/persona/{persona_id}` | 查单个人格详情；未注册返回 404 |

鉴权与 Host 规则沿用 2.1 契约 §0：

- 单用户模式（默认）无需 token，`user_id=u_local`。
- 多账号模式需 `X-SIU-Token` 请求头，或 `siu_session` Cookie；二者均缺/无效返回 401。
- 只监听回环地址；`Host` 不命中 `127.0.0.1 / localhost / [::1]`（或 `SIU_ALLOWED_HOSTS`）返回 403。
- 本批路由**不在** `siu_deepseek_proxy.py` 上注册；当前没有任何 HTTP 入口指向本包。

## 3. 错误码表

响应体沿用既有统一形状：`{"ok": false, "error": "..."}`。错误码常量见
`siu_agent/persona.py` 的 `ERR_*` 与 `ERROR_MESSAGES`。

| HTTP 码 | 常量 | 中文错误信息（规范文案） | 触发场景 |
|---|---|---|---|
| 400 | `ERR_BAD_REQUEST` | 请求参数不合法 | 必填字段缺失/为空、字段类型错误、列表元素非字符串、`metadata` 非对象 |
| 401 | `ERR_UNAUTHORIZED` | 未登录或身份凭证无效 | 多账号模式缺 `X-SIU-Token` / Cookie，或凭证无效 |
| 403 | `ERR_FORBIDDEN` | 无权访问该资源 | Host/Origin 不命中回环白名单；或越权读取他人会话 |
| 404 | `ERR_NOT_FOUND` | 资源不存在 | `persona_id` 未在注册表中 |
| 409 | `ERR_CONFLICT` | 资源状态冲突 | 同一会话并发写冲突；幂等键重复提交 |
| 429 | `ERR_RATE_LIMITED` | 请求过于频繁或模型预算已用尽 | 超过 `max_requests_per_minute`；当日/本轮模型预算耗尽 |
| 500 | `ERR_INTERNAL` | 服务内部错误 | 认知层调用未捕获异常；未列入上表的内部故障 |

> 2.1 既有 428（缺 `_rev`）、503（认知层模块缺失）不在本契约错误码集合内；
> Alpha 层内部故障统一映射 500。

## 4. 模型调用预算与超时

- 输入超预算时的裁剪顺序（服务端先做，再发模型）：记忆块 → 画像维度 → 历史消息；
  裁剪后仍超 `max_input_tokens`，本轮拒绝，响应 429，`degraded=True`。
- 输出超 `max_output_tokens`：截断收尾，`degraded=True`，`degrade_reason="budget_exhausted"`。
- 单次调用超过 `timeout_seconds`：按超时降级处理（见 §6），不等待挂起请求。
- 预算按实际模型调用计数；列表/预览类只读接口不消耗模型额度。
- 所有 token 数字为启发式估算，不用于计费对账。

## 5. 权限声明

### 5.1 可读范围

- 记忆：仅 `status=active` 且 `usage_enabled=1` 的条目；`sensitive` 级别不出远程模型
  （沿用 2.1 §7 出站闸门）。检索结果仍受 `memory_types`、来源 provenance 规则进一步收窄。
- 画像：可读 12 维画像条目（`siu_user_model.DIMENSIONS`）；`denied` / `suppressed`
  条目不得注入；推断未确认条目按既有规则标注，不得当事实使用。
- 会话：可读本 `session_id` 内的历史消息；不可读其他会话记录。

### 5.2 可写范围

- Persona 层**只读**：不写记忆、不写画像、不改隐私设置。
- 任何由对话产生的记忆/画像更新，只能走既有 `/proactive/answer` → `/proactive/confirm`
  链路（2.2 行为不变）；Persona 层不提供旁路写入接口。

### 5.3 跨人格隔离

- 各人格实例的会话上下文按 `session_id` 隔离；人格 A 不得读取人格 B 的会话记录。
- 共享长期记忆是唯一公共读源；同一条记忆在不同人格下的注入结果各自独立脱敏。
- 人格之间不共享工具执行结果与临时变量；汇总口径见 Runtime 契约 §调度与并发。

## 6. 失败降级

| 故障类型 | 判定 | 返回口径 |
|---|---|---|
| 模型不可用 | 连接失败 / 鉴权失败 / 上游返回错误 | `PersonaReply(ok=False, degraded=True, degrade_reason="model_unavailable")`；`reply_text` 给固定兜底文案，不编造模型观点；`error` 记摘要 |
| 模型超时 | 超过 `timeout_seconds` | `degrade_reason="timeout"`；同上兜底，不重试挂起请求 |
| 输出不合 schema | 模型返回无法解析为约定结构 | `degrade_reason="invalid_schema"`；`reply_text=""`；原始输出不回灌上下文，只记审计摘要 |
| 预算耗尽 | 超每分钟限额或输入预算裁剪后仍超限 | HTTP 429；`degraded=True`，`degrade_reason="budget_exhausted"` |
| 内部异常 | 认知层/依赖抛出未捕获异常 | HTTP 500；`ok=False`，`error` 记摘要；不向前端泄漏堆栈与本地路径 |

降级路径一律不得：编造工具执行结果、把敏感正文回显给前端、自动重试超过 1 次。

## 7. Day2 实现状态（2026-12-07，Persona 线）

> 本节只登记落地进度，不改动上文契约条款。对应代码：`siu_agent/persona.py`，
> 前端草稿：`alpha_ui/persona.js`，smoke：`tests/test_persona_engine.py`。

### 7.1 已落地（最小可演示闭环）

- **结构体与校验**：`PersonaRequest` / `PersonaReply` / `PersonaBudget` /
  `ValidationResult` 字段名与 §1 一致；`validate_persona_request()` 对合法/非法
  输入分别返回 Ok 与 `400`；错误码常量与 §3 一致。
- **人格注册表**：`PersonaEngine.list_personas()` 从 `personas.json` 读取 16 个
  类型，返回 `id` / `name` / 一句话风格描述（汇总 `axes` 与 `style`），不调用模型。
- **多人格同题 + 综合**：`respond_multi(question, persona_ids, llm, budget, ...)`
  对每个被选人格单独构造 prompt（`style` / `style_priority` / `forbidden` /
  `scene_overrides`，可叠加 `scene`），逐个调用注入的 `llm` callable；成功回答
  ≥2 段后再做一次综合调用，输出综合结论。
- **自定义人格**：调用方可传自定义人格 dict（至少 `name` + `style`，可带
  `id` / `axes` / `style_priority` / `forbidden` / `scene_overrides`），与注册表
  人格走同一条构造与降级路径。
- **预算与降级**：沿用 `PersonaBudget`（输入/输出 token、超时秒数、每分钟限额
  字段保留）；任一角色调用失败只降级该槽位（`model_unavailable` / `timeout` /
  `invalid_schema` / `budget_exhausted`），不影响其它角色与综合段；角色数
  超过 4、问题为空、`llm` 未注入时返回对应错误码（`400` / `429` / `500`），
  不抛未捕获异常。
- **测试证据**：`tests/test_persona_engine.py` 7 条 smoke 通过；断言假模型调用
  次数 = 角色数 + 1（综合）、两段回答文本不同、综合段同时引用两方要点、失败角色
  槽位降级而其它角色与综合段照常。

### 7.2 仍是纸上定义 / 尚未接线

- **HTTP 路由未接**：§2 的 `POST /alpha/persona/respond`、`GET /alpha/persona`、
  `GET /alpha/persona/{id}` 均未注册；当前没有任何 HTTP 入口指向本包，也未在
  `siu_deepseek_proxy.py` 上挂路由（该文件属集成线独占）。
- **记忆 / 画像注入未接**：`respond_multi` 当前不读取长期记忆与画像维度，
  `used_memory_ids` / `used_profile_dimensions` 恒为空；§5.1 的可读范围闸门
  （active 记忆、sensitive 不出域、denied/suppressed 画像）尚未在本层落地。
- **超时与限流为字段占位**：超时仅按异常类型映射（`TimeoutError` → `timeout`），
  未做线程级 wall-clock 计时；`max_requests_per_minute` 滑动窗口未实现；§4 的
  输入裁剪顺序（记忆 → 画像 → 历史消息）未实现。
- **会话隔离未在本层落地**：§5.3 跨人格 / 跨会话隔离、共享记忆各自脱敏，依赖
  后续路由与 Runtime 线；本层不读写记忆、画像与隐私设置（§5.2 只读口径保持）。
- **前端未挂载**：`alpha_ui/persona.js` 只做渲染与事件绑定，不含 fetch；尚未挂到
  现有页面或 `SIU对话原型.html`，真实数据由集成线接线时注入。
- **单轮入口未接路由**：`respond()` 已复用同一调用路径，但未挂到任何 HTTP 路由；
  schema 校验目前仅覆盖非空与基础类型，模型返回结构校验待补。
