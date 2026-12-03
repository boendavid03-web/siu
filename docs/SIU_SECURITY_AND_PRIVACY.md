# SIU 2.0 · 安全与隐私设计

> **版本**：v2.0-draft　**日期**：2026-12-03
> **适用范围**：SIU 本地开发版的威胁模型、Phase 0 加固对照、鉴权矩阵、数据分类与回滚方式；配合接口契约 `docs/SIU_API_CONTRACT_2.md` §4 使用。
> **读者**：零基础但只认硬证据的本科学生。术语第一次出现给白话解释。
>
> **证据标注约定**
>
> | 标注 | 含义 |
> |---|---|
> | 【现状】 | 本轮源码复核到的客观结构 |
> | 【静态分析】 | 读源码 / 契约推导，未运行验证；静态结论不等于运行时一定如此 |
> | 【实测】 | 本轮实际读到的文件 / 日志事实（除注明外，运行期行为未亲自复跑） |
> | 【未验证】 | 无代码证据、运行时也未观察到，不猜 |
> | 【计划】 | 2.0 待落地的缓解措施 |
>
> 行号为本轮 Select-String 复核值；源码后续改动会漂移，复核前先 Grep。审计结论引用章节标注出处。

---

## 0. 这份文档要回答的问题

1. SIU 面临哪些安全威胁，各自场景与影响是什么？
2. 本轮 Phase 0 已落地的加固分别挡住哪类威胁？
3. 哪些端点公开、哪些必须登录？
4. 各类数据能不能进 Git、能不能发云端、是否只留本地？
5. 出问题后有哪些回滚 / 恢复手段，残余短板是什么？

> 白话：SIU 是跑在本机、存个人课业 / 记账 / 健康 / 申请信息的工具。安全设计要回答三件事——**别人（同机其他程序、同网设备、恶意网页）能不能读到我的数据、能不能替我动作；模型输出会不会污染我的状态；密钥和个人记忆会不会泄露出去。**

---

## 1. 威胁模型

### 1.1 威胁清单

| # | 威胁 | 场景 | 可能影响 | 现状缓解（证据） | 残余风险 | 标注 |
|---|---|---|---|---|---|---|
| T1 | 本机多账号越权 | 同机其他账号 / 其他进程读取或改动他人状态、推送 | 私人任务、记忆、画像被串号访问；他人推送被误删 | 会话闸门 + 按 `user_id` 隔离；状态文件按账号分目录（本轮复核：GET / POST 统一闸门 `_PUBLIC_GET` / `_PUBLIC_POST`；`_user_state_path` 按账号分目录；审计报告 第 12.1 章） | 闸门覆盖是否对所有遗留端点生效、Tailscale 暴露场景下的边界，未做运行期验证 | 【静态分析】【未验证】 |
| T2 | 跨站请求（CSRF / CORS） | 本机浏览器打开恶意网页，向后端发写请求 / 读响应 | 状态被改、配置被调；响应内容被跨站读取 | `_write_allowed` 拦 `Sec-Fetch-Site: cross-site`；Origin 校验回环 / 同源；CORS 不回 `*`，按白名单回写并 `Vary: Origin`（审计报告 第 12.1、12.4 章；本轮复核 `def _write_allowed` 定位） | GET 不走写校验；`Origin: null` 边界仅在回环 Host 放行；细粒度残余需实测 | 【静态分析】 |
| T3 | 附件 / 网页内容注入 | 用户粘贴或读取的文档、联网回流网页里夹带"忽略指令 + 恶意标记" | 模型被诱导输出畸形标记，污染状态；被诱导执行越权读取 | 附件正文用 `<untrusted_document>` 包裹（本轮复核：`build_attachment_block` 与包裹标签 Grep 定位；系统提示附件说明 Grep `本轮附带用户上传的文档` 定位）；角色过滤：历史只接受 `user/assistant`，拒绝伪造 `system`（审计报告 第 12.5 章） | 工具结果 / 网页回流内容没有强指令隔离；架构性拦截有限，爆面依赖"模型无对外发消息 / 执行命令工具"这一现状 | 【静态分析】【未验证】 |
| T4 | 模型输出标记篡改 | 模型（被诱导后）吐出畸形 / 越权 `[[SIU_*]]` 标记 | 脏数据 / 越权字段进状态；确认卡被绕过 | `siu_markers.py` 白名单类型、字段类型 / 长度 / 枚举校验、越权键黑名单（`user_id/uid/owner/account/role/system/is_admin`）、单条体积与每类条数上限；非法标记进 `rejected`，不静默应用（`siu_markers.py:24-28`；校验端点 `:4296`） | 标记类型扩展时须同步登记；非对话路径的标记剥离仍有实测残留（审计报告 第 6.1.3 章） | 【现状】【静态分析】 |
| T5 | 密钥落盘泄露 | API Key、会话 token 等凭据被明文写盘 / 被读出 | 账号被盗用、模型额度被刷 | Key 经 Windows DPAPI 加密落 `settings.json`，接口不回显；DPAPI 不可用时**拒绝保存**，不降级明文（本轮复核：`protect_key` 加密封装；`/config` 保存分支 DPAPI 失败返回 500 并拒绝落盘） | 会话 token 明文存 `siu_auth.json`（审计报告 第 12.7 章）；非 Windows / DPAPI 异常路径需复测；免密账号仅凭名字登录 | 【现状】【未验证】 |
| T6 | 记忆 / 隐私出站泄露 | 对话把记忆、兴趣、课表、账本、自述等全量带上远端模型 | 个人学习记录、情绪、财务概况进入第三方上下文；留存受制于服务商 | 代理只绑 `127.0.0.1`；无自有服务器、无遥测常驻上报（审计报告 第 4.2、4.3 章） | **现状出站上下文偏宽且无字段级开关 / 脱敏**（审计报告 第 12.13 章问题 2）；2.0 敏感分级与出站勾选为计划项 | 【现状】【计划】 |
| T7 | 本地文件越权读取 | 模型 / 模块读到授权目录内敏感副本，或经链接 / 改名绕过名单 | 配置、状态、凭据副本被读出 | 文件工具仅 `list_local_dir` / `read_local_file` 两个只读；授权根收口；敏感文件名 / 前缀 / 后缀拦截；`resolve()` 归一化后做父子目录判断（本轮复核：`FILE_TOOLS` 两条目、`_SENSITIVE_FILE_NAMES`、`_check_path`、`execute_file_tool` 定位；审计报告 第 12.2 章） | 名单只认文件名，改名可绕；软链 / Junction 存在 TOCTOU 窗口；大小写与硬链接需实机验证 | 【静态分析】【未验证】 |
| T8 | 代取 URL 的 SSRF 式风险 | `/grab` 类代理代取网页并携带用户上下文 | 被用来访问内网 / 本地服务 | 入口由前端 / 后台发起，模型无工具直达（审计报告 第 3.4 章） | 备选高风险：代取 URL 范围未做白名单校验（审计报告 第 12.13 章备选） | 【未验证】 |

### 1.2 威胁与现有能力的边界

- **模型可触达的动作面很窄**：写文件、删文件、改设置、发消息、起进程都不由模型执行；`subprocess` 仅用于硬编码的系统通知弹窗与注册表自启读写，不接模型拼出的命令串（本轮复核：`subprocess.Popen` 通知弹窗、`subprocess.run` 注册表 query/add/delete 共四处固定命令；审计报告 第 12.6 章）。
- **当前没有代码执行入口**：后端检索无 `eval` / `exec` / `compile` / 动态 `__import__`（本轮 Grep 复核）；这同时意味着未来加插件 / 脚本入口时必须先补隔离。

---

## 2. Phase 0 加固对照

> 说明：仓库内未另存一份正式命名的"Phase 0 七项清单"；下表按 `tests/test_phase0_security.py` 的测试分组与当前源码归纳，把已落地加固逐条对应到 §1 威胁。**这些测试本轮未执行，通过 / 失败状态未验证**，不得视为"已通过"。正式 Phase 0 范围以主线程 `SIU_2_ROADMAP.md` 为准。

| # | 加固项 | 对应威胁 | 代码 / 测试证据 | 状态标注 |
|---|---|---|---|---|
| P0-1 | 统一会话闸门：除公开路径外，GET / POST 未登录一律 401 | T1 本机多账号越权；T2 跨站读取 | 闸门：GET `if path not in _PUBLIC_GET`、POST `if path not in _PUBLIC_POST`（本轮 Grep 定位）；测试 `test_unauth_endpoints_rejected` / `test_unauth_write_rejected`（`tests/test_phase0_security.py:44-54`） | 【现状】静态核对；【未验证】测试通过状态 |
| P0-2 | 状态按账号隔离：A 登录读不到 B 的 `tasks` 等私有状态，物理文件分目录 | T1 | 测试 `test_state_roundtrip_and_isolation`（`:65-81`）；隔离路径 `_user_state_path`（本轮 Grep 定位） | 【现状】；【未验证】运行期隔离 |
| P0-3 | 推送队列按用户隔离：看不到他人推送；ack 只能删自己的；跨账号删除被拒 | T1 | 测试 `test_push_queue_and_ack_isolated`（`:84-117`） | 【现状】；【未验证】 |
| P0-4 | 调度器按账号逐人生成简报，同一天不重复入队；队列条目带 `user_id` | T1 | 测试 `test_scheduler_tick_generates_per_user_once`（`:120-132`）；调度循环 `scheduler_loop`（本轮 Grep 定位） | 【现状】；【未验证】 |
| P0-5 | DPAPI 不可用时拒绝保存密钥，`settings.json` 不出现明文 key | T5 | 代码：`/config` 保存分支 DPAPI 失败返回 500、拒绝落盘（本轮 Grep `DPAPI 不可用` 定位）；测试 `test_dpapi_failure_refuses_plaintext`（`:135-146`） | 【现状】；【未验证】故障注入复测 |
| P0-6 | 附件正文包裹为不可信文档，与系统指令隔离 | T3 附件 / 网页注入 | 代码 `build_attachment_block` `:1621`、包裹标签 `:1643`；测试 `test_attachment_wrapped_as_untrusted`（`:149-155`） | 【现状】；【未验证】 |
| P0-7 | 模型标记严格校验：未知类型 / 越权键 / 类型长度非法 / JSON 畸形一律进 `rejected`，干净正文不含标记 | T4 标记篡改；连带收窄 T3 | `siu_markers.py:24-28`；端点 `/markers/validate` `:4296`；测试 `test_markers_endpoint`（`:158-169`）；`tests/test_markers_validation.py` 10 组用例 | 【现状】；【未验证】 |

### 2.1 审计时点记录、本轮已变的两处

审计报告 第 12.13 章曾记录两项旧问题；本轮源码核对显示对应路径已改，标注如下：

| 审计旧记录 | 本轮核对 | 标注 |
|---|---|---|
| DPAPI 失败路径会退回明文写盘（审计 12.13 问题 3，旧行号 4114-4117） | 当前 `/config` 保存分支注释与代码均为"绝不降级明文，宁可拒绝保存"，返回 500 并提示可用环境变量提供密钥（本轮 Grep `DPAPI 不可用` 定位） | 【现状】静态核对；降级路径未做故障注入实测，结论【未验证】 |
| 调度器读写 legacy `siu_state.json`，多账号可能读错状态（审计 0.5 问题 10、6.1.2） | 当前 `scheduler_loop` 遍历本地账号逐个读 `user_states/siu_state_<uid>.json`，无账号时才退回 legacy 路径（本轮 Grep `scheduler_loop` 定位） | 【现状】静态核对；真实多账号简报准确度未复测 |

---

## 3. 鉴权矩阵

### 3.1 公开端点（无需会话）

| 方法 | 路径 | 说明 | 证据 |
|---|---|---|---|
| GET | `/` | 前端页面 | 公开白名单 `_PUBLIC_GET`（本轮 Grep 定位） |
| GET | `/health` | 健康检查，回模型 / 提供商 / `key_configured` 布尔，不回显 key | 同上；审计 第 12.7 章 |
| GET | `/auth/me`、`/auth/accounts` | 会话 / 账号信息 | 同上 |
| GET | `/manifest.webmanifest`、`/sw.js` | PWA 清单与服务 worker | 同上 |
| GET | `/icons/`、`/avatars/` 前缀 | 只读图标 / 头像资产 | 前缀白名单 `_PUBLIC_GET_PREFIXES` |
| POST | `/auth/validate-invite`、`/auth/register`、`/auth/login`、`/auth/logout` | 注册 / 登录 / 登出 | 公开白名单 `_PUBLIC_POST` |
| POST | `/shutdown` | 退出进程；额外要求本机来源校验 `_request_is_local` | `_PUBLIC_POST` + `def _request_is_local`（本轮 Grep 定位） |

### 3.2 需登录端点（契约 §4）

下列全部要求有效会话（Cookie `siu_session` 或 `X-SIU-Token`），失败 401 `{"ok":false,"error":"请先登录"}`；`user_id` 一律从会话取，**请求体里的 `user_id` 一律忽略**。

| 分组 | 端点 |
|---|---|
| 记忆 | `/memory/list`、`/memory/search`、`/memory/add`、`/memory/update`、`/memory/delete`、`/memory/restore`、`/memory/history`、`/memory/stats`、`/memory/export`、`/memory/import`、`/memory/migrate` |
| 画像 | `/profile/snapshot`、`/profile/history`、`/profile/confirm`、`/profile/correct`、`/profile/delete`、`/profile/timeline`、`/profile/gaps` |
| 主动引擎 | `/proactive/queue`、`/proactive/next`、`/proactive/answer`、`/proactive/skip`、`/proactive/mute`、`/proactive/settings`（GET / POST） |
| 对话与既有业务 | `/chat`、`/state`、`/push/queue`、`/push/ack`、`/config`、`/fs/*`、`/rain/*`、`/schedule/*` 等遗留端点 |

### 3.3 鉴权原则

1. **默认拒绝**：未在公开表内的路径，无有效会话即拒绝。
2. **服务端取身份**：不信任客户端传入的账号标识；跨账号操作返回不存在 / 不命中。
3. **写请求来源校验**：写端点先过 `_write_allowed` 跨站检查，再过会话闸门。
4. **会话有效期**：现状 token 30 天有效（审计报告 第 12.7 章）；轮换 / 过期策略为 2.0 待办【计划】。

### 3.4 单用户模式对以上原则的影响（2026-12-03 起默认开启）

| 项 | 单用户模式（默认） | 多账号模式（`SIU_SINGLE_USER=0`） |
|---|---|---|
| 无 token 访问需登录端点 | **放行**，身份固定为本机 owner | 401 `请先登录` |
| 登录 / 注册 / 邀请码 / 登出 / 改密 / 切换账号 | 接口保留，前端不展示、不调用 | 原流程不变 |
| 身份来源 | `_owner_user()`：`SIU_OWNER_ID` > 有状态文件且最近写入的账号 > 唯一账号 | 会话 token |
| `siu_auth.json` | 只读（不写、不清空、不新建会话） | 正常读写 |
| 存储层隔离 | **仍然成立**：所有查询按 `user_id` 过滤，owner 看不到其他账号的 `user_states` / `user_memory` | 同左 |

**新增威胁（用户知情选择的取舍）**：本机任意进程或浏览器脚本可直接读写 SIU 数据，因为 `127.0.0.1` 上的接口不再区分调用者。前提是**只在本机自用、不把端口暴露到局域网/公网**；如需恢复访问控制，设 `SIU_SINGLE_USER=0`。详见 `docs/SIU_SINGLE_USER_MODE.md`。

因此原 P0-1「统一会话闸门」在默认配置下**不生效**（代码保留），属于按要求暂缓项，不再是"现状已加固"。


---

## 4. 数据分类表

> 分类口径：结合本机文件角色与 2.0 设计要求。表内"不可进 Git"指不得提交到版本库；"仅本地"指不出本机；"可发云端"指在用户选择下随对话发往模型提供商。

| 数据类别 | 典型内容 / 文件 | 可进 Git | 可发云端 | 仅本地 | 说明 |
|---|---|:--:|:--:|:--:|---|
| 源码与文档 | `siu_deepseek_proxy.py`、`SIU对话原型.html`、`siu_user_model.py`、`docs/`、测试脚本、`personas.json`、图标资产 | ✅ | — | — | 不含个人数据的代码 / 文档可入库；提交前复核无夹带 |
| 配置示例 | `mail_accounts.example.json` 类样例 | ✅ | — | — | 真实凭据文件不得入库 |
| 主状态记忆 | `user_states/siu_state_<uid>.json`、记忆库、画像库 | ❌ | ⚠️ 选择性 | ✅ | 含任务 / 记忆 / 画像 / 兴趣；2.0 出站前应可勾选排除敏感级条目（现状无此开关，审计 12.13 问题 2） |
| 账号与会话 | `siu_auth.json`（session token）、`siu_invites.json` | ❌ | ❌ | ✅ | 拿到文件可伪造会话；本地文件权限保护 |
| 模型凭据 | `settings.json` 内 `llm_api_key_enc` / `llm_key_enc` | ❌ | ❌ | ✅ | 密文落盘；不明文提交、不进导出包 |
| 教学 / 教务会话 | `siu_rain.json`（含姓名 / 学号 / 课程明文，审计 12.7） | ❌ | ❌ | ✅ | 高敏感本地数据 |
| 推送 / 整理记录 | `pushes_queue.json`、`siu_organize*.json`、回收站 manifest | ❌ | ❌ | ✅ | 含个人事务上下文 |
| 运行日志 | `watchdog.log`、`proxy_stdout/stderr.log`、`diag_*.log` | ❌ | ❌ | ✅ | 日志不记请求体；仍按本地敏感处理 |
| 附件与授权文件区 | 用户粘贴文档、授权目录内课程 / 个人文件 | ❌ | ⚠️ 按附件规则 | ✅ | 进模型前包为不可信文档；文件工具只读收口 |
| 导出 / 备份包 | 记忆 / 画像导出 JSON、整包备份 | ❌ | ❌ | ✅ | 属敏感个人数据，传输与存放需加密通道 |
| 浏览器缓存 | localStorage `siu_live_state_v1` / `siu_ui_v1` | ❌ | ❌ | ✅ | 本机浏览器域内 |

### 4.1 出站原则（2.0 目标）

- 默认最小化：只把当轮对话必需的上下文发给模型；记忆 / 画像按预算召回，不全量打包。
- 分级可见：`private` / `sensitive` 条目默认不进自动上下文；出站前提供"本次发了什么"的可见审计（计划项，审计 12.13 问题 2 缓解方向）。
- 不留后门：SIU 不自建服务器、不上报遥测；任何外部请求须可解释（审计报告 第 4.5 章）。

---

## 5. 回滚与恢复方式

### 5.1 现有回滚 / 撤销手段

| 场景 | 手段 | 证据 / 约束 |
|---|---|---|
| 状态并发覆盖 | revision 乐观对账：缺版本 428、版本不符 409，不覆盖；写入成功 revision +1 | 审计报告 第 12.4、12.8 章；前端冲突时本地备份旧版并提示 |
| 文件写半截 | 原子写：先写 `*.tmp-<hex>` 再 `os.replace()`；失败删临时文件 | `_write_json`（审计 12.8 章） |
| 记忆误删 | 软删除可 `restore`；hard delete 后 `memory_history` 仍留快照 | 契约 §1.2、§1.4 |
| 画像误改 / 误删 | `profile_history` 追加旧值快照；纠正留旧值；软删可追溯 | `siu_user_model.py:202-217`、`:327-363` |
| 标记脏数据 | 非法标记进 `rejected`，不落状态；干净正文剥离标记 | `siu_markers.py`；端点 `:4296` |
| 数据迁移失败 | `dry_run` 预演；事务内执行，失败回滚不留半截 | 契约 §1.3、§1.4 |
| 文件整理 / 查重 | plan→apply 绑定 `plan_id`；执行前复核大小 / mtime / 指纹；可 `/fs/undo` 撤销；重复项进回收站 manifest | 审计报告 第 12.3、12.4 章 |
| 模块版本 | 安装 / 升级前快照，可回滚描述符版本；数据迁移与代码回滚分离 | 【计划】见 `docs/SIU_CUSTOM_MODULE_DESIGN.md` §7 |

### 5.2 残余短板（诚实清单）

| 短板 | 现状 | 标注 |
|---|---|---|
| JSON 损坏无快照 | `_read_json` 解析失败 / IO 错误时静默回退默认空值；旧内容不会自动还原，无损坏快照可回滚（审计 12.8） | 【现状】【静态分析】 |
| 无周期自动备份 | 运行期不周期复制状态 / 配置 / 凭据；现存 `backup_*` 为开发期手工快照（审计 12.9） | 【现状】 |
| 会话 token 明文落盘 | 30 天有效；拿到本机文件即可复用 | 【现状】【未验证】轮换策略 |
| 出站脱敏层缺失 | 无 PII 识别 / 字段级排除；记忆等随请求上远端模型 | 【现状】【计划】缓解 |
| 链接 / 名单绕过 | 敏感名单按文件名；软链 / Junction TOCTOU、改名绕过需实机验证 | 【未验证】 |
| 审计覆盖面窄 | 仅文件整理有结构化 JSONL 日志；对话收发、状态覆盖、登录改密、Key 保存等无独立审计条目（审计 12.10） | 【现状】【计划】补全 |

---

## 6. 测试与验证约束

- 隔离测试只用 `tempfile.mkdtemp()` 或 `_ppt_demo/` 副本；禁止读写真实用户态文件（`siu_state.json`、`user_states/`、`siu_auth.json`、`siu_invites.json`、`settings.json`、`pushes_queue.json`）。
- 真实实例 8787 禁止停止 / 重启 / 替换 / 写入数据；安全测试不得对其发写请求。
- 新安全能力落地后须补隔离单元 / 端到端测试并真跑；结果贴进验收记录，未跑不得写"已通过"。
- 本文不包含任何真实账号名、邀请码、对话内容、API Key；示例均为字段说明用途。

---

## 7. 证据缺口与未验证项

| 事项 | 状态 | 标注 |
|---|---|---|
| Phase 0 测试是否通过 | 测试文件已编写；本轮未执行，无通过 / 失败结论 | 【未验证】 |
| Tailscale / 同网暴露下的实际边界 | 代码按回环设计；暴露到 tailnet 后未鉴权面是否已全部收口，未实测 | 【未验证】 |
| 附件 / 网页注入的真实爆面 | 隔离包裹已存在；对抗性文档能否绕过模型侧约束，未做红队测试 | 【未验证】 |
| 跨账号并发写 | 隔离规则有测试骨架；多进程 / 多端并发运行期行为未压测 | 【未验证】 |
| 2.0 出站勾选 / 脱敏 | 设计挂载点已定（敏感级别字段）；界面与规则未实现 | 【计划】 |

---

## 8. 2.1 更新：策略从"前端语义"变成后端强制

| 项 | 实现 | 证据 |
|---|---|---|
| 记忆删除 vs 禁止使用 | `status=deleted` 与 `usage_enabled=0` 两个独立列；`/memory/usage` 只改后者 | 【实测】`test_memory_usage.py` 6 例 + mock 出站捕获 |
| "禁止参与"不被派生路径绕过 | 记忆检索默认剔除；`_project_memories_to_profile` 跳过禁用记忆；builder 再按 `participating_memory_ids` 剔除派生画像与时间线 | 【实测】`test_context_core.py::test_profile_derived_from_disabled_memory_not_injected` |
| 画像否认持久化 | `profile_denials` tombstone（`user_id+dimension+key` 唯一）；投影与 `upsert(inferred|memory)` 均尊重 | 【实测】`test_profile_deny.py`（含重启、换 store 实例） |
| 隐私策略权威 | `privacy_settings` 表；`/privacy/settings` 读写；默认远程只放行 `normal` | 【实测】`test_privacy_settings.py`、`test_privacy_gateway.py` |
| 出站统一闸门 | 对话 / 标题 / 推送摘要 / 工具结果都按策略 `scrub_sensitive`；system 段同样遮盖 | 【实测】出站请求体断言（远程场景用 `/context/preview` 零额度验证） |
| 模型运行位置 | `/health.runtime.scope` 只声明 base_url 是否回环，并写明"回环可能是本机转发到远程"；无法判断用 unknown | 【实测】`/health` |
| 备份完整性 | `/export/bundle`、`/import/bundle` 含权限位、否认、抑制、静音、隐私策略；幂等 | 【实测】`test_backup_bundle.py` |
| 旧数据迁移 | **不做自动迁移**：2.0 时期"禁止参与"曾用软删除实现，无法区分用户真实删除；只允许有明确来源证据时手工迁移 | 【现状】有意不实现 |
| 仍未解决 | Prompt Injection 无法靠标签根除；附件"读取"与"发往远程模型"仍是两个权限，需继续收紧；token 明文落盘未改 | 【未验证】 |


## 9. 2.1.1 来源权限加固

- 派生信息（画像/时间线）按**全部来源**判定，任一来源被禁用、删除、替代、类型不允许、敏感不允许、无法解析或查询失败 → 整条不发送。
- 不再以 `store.list(limit=1000)` 作为权限全集；改为按 ID 批量查询，无固定窗口。
- 时间线逐条独立判定，不受画像前 6 条或预算截断影响。
- 敏感等级沿来源传播：即使摘要/改写后字面量不同，也按来源阻断；`scrub_sensitive` 只作额外防线。
- 前端旧兼容路径（软删除冒充禁止参与、本地账本冒充否认、3650 天冒充永久）已移除，后端不支持时明确提示升级。
