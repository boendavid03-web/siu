# CHANGELOG

格式：`日期 | 版本 | 范围 | 变更`。每条变更注明【实测】/【静态】/【未验证】。

## Unreleased ｜ Alpha 发布包：评委从零下载即可用

### 启动器与文档
- 【静态】README 快速开始去掉错误的 `pip install PySide6` + `pythonw SIU桌面版.pyw --tray` 指引：后端与 `SIU桌面版.pyw` 均为纯标准库、零第三方依赖；托盘/Qt 窗口后端（pywebview/PySide6）为可选增强，缺失自动降级到 Edge 应用窗口。
- 【静态】新增 `演示模式.bat`：设置 `SIU_DEMO=1` 启动，本地假模型 + 合成演示数据，不需要 API Key；后端尚未实现演示模式时仍按普通模式启动，不报错退出。
- 【静态】`启动SIU对话.bat` 与两个 `.vbs` 增加 Python 3.10+ 自检：找不到解释器或版本过低时中文报错并暂停/弹窗；启动前探测 8787 端口占用，已起实例直接复用并打开页面；健康检查通过后再打开浏览器。
- 【静态】两个启动 bat 的端口可用 `SIU_PROXY_PORT` 环境变量覆盖（默认 8787）；端口探测、健康检查与打开的页面均走该端口，便于避开本机已有实例在其他端口验收。
- 【静态】`启动SIU对话.bat` 启动前探测 API Key（环境变量 `DEEPSEEK_API_KEY`/`SIU_LLM_API_KEY` → `settings.json` 的 `llm_api_key`/`llm_api_key_enc`/`api_key`/`deepseek_api_key`）；未检测到 Key 自动 `SIU_DEMO=1` 并中文提示「已进入演示模式（合成数据）」；有 Key 走正常模式；`演示模式.bat` 仍强制 `SIU_DEMO=1`。
- 【静态】README 快速开始对齐作品报告 4.2：获取 → 启动 → 首启三步；演示模式降为三步后旁注；`pip install PySide6` 指引彻底移出快速开始，托盘仅保留在「桌面托盘（可选）」小节。
- 【静态】新增 `requirements.txt`：默认安装列表为空，仅注释说明零第三方依赖与可选项；README 环境变量表补 `SIU_DEMO`、`SIU_ALPHA_DIR`。
- 【静态】新增 `README-快速开始.txt`：解压 → 启动 → 浏览器三步说明，含数据位置、退出方式、杀毒/防火墙提示。

### 发布打包
- 【静态】新增 `tools/build_release.py`（纯标准库）：生成根目录 `SIU-Alpha-Windows.zip`，顶层目录固定 `SIU-Alpha-Windows/`；打包前扫描禁带文件名/目录与本机绝对用户路径（`盘符:\Users\`、`/home/`），命中即失败不打包；排除用户数据、备份、日志、`.git`、`tests/`、`tools/`、`packaging/`、构建产物与演示数据目录。
- 【实测】打包产物 96 个文件、704,451 字节；解压到全新临时目录后以随机端口（8931）+ `SIU_SINGLE_USER=1` 起实例：`/health` 200、`/` 200、`/alpha/panel.js` 200、`/studio/ui.js` 200（另 `/studio/render.js`、`/studio/install.js`、`/sw.js`、`/manifest.webmanifest`、`/icons/icon-192.png` 均 200）；全程未触碰 127.0.0.1:8787 真实实例。
- 【实测】复测：重建包 96 个文件、704,752 字节；全新临时目录 `SIU_PROXY_PORT=8934` + `SIU_SINGLE_USER=1` 起实例：`/health` 200、`/` 200（640,125 B）、`/alpha/panel.js` 200、`/studio/ui.js` 200，无 Traceback；8787 真实实例未受影响。Key 探测一行命令四种情形实测：无 Key→exit 1、环境变量 Key→exit 0、`llm_api_key`→exit 0、仅 `llm_api_key_enc`→exit 0。

## 2026-12-07 ｜ v2.3.1 ｜ Studio 收口 + 4321 缺陷修复 + 分支整合

### 分支整合（不覆盖 2.2.1）
- 新建 `feature/siu-2.3.1-integration`，以 `origin/main@5e46e80` 为基，merge `feature/2.3-studio`（25 个 Studio 提交）。
- 冲突一律保留 main 版：`siu_understanding/{__init__,answer_extractor,feedback}.py`、`siu_user_model.py`、`docs/SIU_2_2_*`；`tests/siu_test_support.py`、`tests/e2e/siu_e2e_support.py` 取并集（保留 main 结构 + 追加 `siu_studio`/`studio_ui` 复制项）。
- 【实测】合并后 `unittest` 347 条全过；2.1 E2E 26/26、2.2 E2E 8/8，确认 2.2.1 的递归来源/预算原子预占/确认前复核均未丢失。

### CI 隐私扫描：2 命中 → 0
- `siu_studio/CONTRACT.md` 的本机 python 绝对路径改为版本 + `%LOCALAPPDATA%` 占位描述；`tests/e2e/e2e_2_3.py` 的 `regression_hint()` 改用 `sys.executable`。
- 【实测】干净 clone 上 `tools/privacy_scan.py --strict` 0 命中、exit 0；`--history` 高危密钥 0 命中（未改写历史）。
- CI 语法检查扩展到 `siu_context`、`siu_understanding`、`siu_studio` 与三个 Studio JS（`tools/js_syntax_check.py` 新增直接检查 `.js` 的能力）。

### 回滚不再丢数据
- `store.update_record()`：以当前 Manifest 的字段 key 集合为准，**库里已有但当前 Schema 不认识的键 = 历史遗留**，原样保留并写回；**请求体带来的未知键 = 外部输入**，仍然拒绝、不落库。
- 【实测】真库单测 `test_rollback_update_preserves_legacy_unknown_field`（直读 `data_json` 断言字段仍在）、`test_external_unknown_field_not_persisted`；Chromium E2E `e2e_2_3.py` S11–S16：V1 建论文 → V2 加 `link` 写链接 → 回滚 V1 → 改标题 → 恢复 V2 → 链接仍在（57 条断言全过）。

### PWA 缓存封堵
- `sw.js`：`/studio/`、`/understanding/`、`/export/` 归入 network-only，`SW_VERSION=siu-pwa-v2.3.1-1`，`activate` 按白名单清旧 cache。
- 后端 `Handler._json` 统一补 `Cache-Control: no-store`。
- 【实测】新增 `tests/test_sw_cache_policy.py` 11 条（静态策略 + 隔离实例真实响应头 + 账号隔离接口级）；【未验证】浏览器级离线/登出/换账号四态未观测。

### 版本历史不可变
- `siu_studio/versions.py`：`INSERT OR REPLACE` → 纯 INSERT；同 `(user, module, version)` 内容一致幂等、不一致抛 `VersionSnapshotConflictError`；新增 `get_snapshot()`、`free_version()`；`store.update_module` 升级前避让已占用版本号。
- 【实测】`test_studio_versions` 9 条 + `test_studio_store` 14 条：回滚 V1 后升级拿到新号、原 V2 manifest 读回未被覆盖。

### 路由层受控注入真实 LLM（P1 最小版）
- `SIU_STUDIO_LLM=1` + base_url/model/key 齐全才注入 callable；默认不带私人上下文；20s 超时、`max_tokens` 预算；失败降级模板；响应与日志带 `manifest_by`（`llm`/`template`/`rule`）。
- 【实测】`tests/test_studio_llm_wiring.py` 5 条：真实 `POST /studio/preview` 上假模型被调用 1 次、响应 `manifest_by=llm`；关开关时 0 次。未做流式与真实模型质量评测。

### 汇总
- 【实测】`unittest discover` **370 条 OK**；`e2e_2_3.py` pass=57 fail=0；`e2e_2_1.py` 26/26；`e2e_2_2.py` 8/8；真实 8787 实例全程未停、未迁移、未读写。

## 2026-12-05 ｜ v2.2.1+ ｜ 界面字号

### 设置面板新增「字号」四档
- `SIU对话原型.html`：`UI_DEFAULTS` 增加 `fontScale: 'm'`；新增 `SIU_FONT_ZOOM = { s: .9, m: 1, l: 1.1, xl: 1.22 }`、`siuFontScale()`、`siuApplyFontScale()`，由 `applyUI()` 统一生效。
- 做法是整体 `zoom`（字与间距同比例），不做逐条改 font-size —— 固定行高的列表、弹窗不会被撑破。
- 设置面板在「界面密度」下方新增一行：小 / 标准 / 大 / 特大，走既有 `[data-ui-set]` 通道，改完立即生效并写入 `siu_ui_v1`。
- head 里的先行脚本同步读取 `fontScale`，刷新时不会先小后大；另支持 `?font=s|m|l|xl` 预览参数（只影响本次渲染，不写回偏好）。
- 【实测】无头 Chrome 1440×900 对照：m 与 xl 两档渲染正常，弹窗按比例放大、无裁切，对照图 `验收截图\字号-对比-m-vs-xl.png`。
- 【未验证】pywebview 桌面壳内长时间使用；`zoom` 在 Edge WebView2 下的滚动条宽度未单独核对。

## 2026-12-04 ｜ v2.2.1 ｜ 隐私闭环、递归来源、可恢复保存

### 独立审查 ChatGPT 修复分支
- 审查 `6abacab`、`b6d1a13` 两提交；保留其来源过滤、回答/确认前复核、预算原子预占、Token 上限传递、并发确认保护等有效改动。
- 【实测】两个远端 CI 均失败于 `test_review_disabled_gap_text_never_sent`：`QuestionGenerator` 直接取前 8 个缺口，空画像 `missing` 挤掉了有证据的 `changing` 缺口。不是测试断言错误，已改为按缺口类型/优先级/证据数量排序。

### 递归来源权限
- `siu_context/provenance.py`：`check_memory` 递归检查 `structured_data.provenance.parents`；父来源缺失/禁用/删除/类型或敏感不允许 → 整条拒绝；循环与深度 >8 fail-closed。
- `siu_memory/engine.py`：`add(provenance=...)`；同 `external_id` 幂等并合并父来源；去重仅匹配 active + usage_enabled + 同 sensitivity；新增 `_merge_provenance`。
- 【实测】`tests/test_understanding_2_2_1.py`：父来源禁用后派生 D/E/画像全阻断；缺失父来源与循环拒绝；重复内容合并 lineage；不同敏感级别不去重。

### 缺口与问题质量
- `GapDetector(policy=...)` 在生成前过滤记忆/画像；`conflict` 描述不再引用无独立来源的旧值。
- `UnderstandingService._gap_evidence_allowed`：任一证据记忆不可用则整条 gap 不进入模型；`state()` 对 blocked gap 隐藏原文。
- `question_generator._rank_gaps`：`conflict/changing/unfinished/uncertain/unexplored/stale/missing` 排序；`support_text` 词面 bigram 守卫拒绝“真实 ID + 完全编造内容”（明确不是语义蕴含）。
- 【实测】原失败测试转为通过，未删除/弱化断言；新增 12 项 2.2.1 回归。

### 保存与崩溃恢复
- `proactive_questions` 新增 `claimed_at/claimed_from`；启动时回收超过 15 分钟的 `answering`：有 extraction → `pending_confirm`，否则 `pending`。
- `answer/confirm` 遇到记忆或画像写入异常返回 `status=save_failed, saved=false`，保留可重试状态并返回 `errors`，不再用 `saved=true` 掩盖失败。
- `confirm` 必须 `accept is True/False`；`accept=true` 时还要求服务端 `auto_save` 与 `allow_memory` 同时允许。
- 【实测】新增 `test_memory_write_failure_is_not_reported_as_saved`、`test_profile_write_failure_keeps_question_retryable`、`test_stale_answering_is_recovered`。

### 预算与低打扰
- `_llm_call` 用 `BEGIN IMMEDIATE` 原子预占；失败调用保留 `ok=0` 计入额度；两个 service 实例共享 SQLite 时只能一个成功。
- `max_tokens` 从 `llm_token_budget` 传入真实 HTTP 请求；区分“最大输出 token”和请求总消耗，预算按估算/实际 usage 分开记录。
- 新增 `auto_analyze` 设置（默认 false），面板 queue/next 不再自动调用模型；显式 `/understanding/analyze` 仍可触发。
- 【实测】`test_review_atomic_budget_across_services`、`test_review_failed_call_consumes_budget`、`test_panel_load_does_not_call_model_without_consent`。

### 前端
- 设置新增“打开面板时自动分析”（默认关闭）。
- 待确认回答在前端显式询问“确认保存/丢弃”，调用 `/proactive/confirm {accept}`；保存失败不再提示“已回答”。
- 【实测】2.2 Chromium E2E 8/8；2.1 Chromium E2E 26/26。

### 验证与未验证
- 【实测】Python 全量 **198 / 198 OK**；JS 语法 OK；严格隐私扫描 clean；30 例合成评测策略符合率 100%（脚本化期望）。
- 【未执行】真实付费模型语义评测（工具与预算说明已交付，默认 dry-run）；真实 8787 实例未停/未写/未迁移；远端 CI 尚未在 2.2.1 集成分支触发。
- 【已知限制】`support_text` 只是词面守卫；主题匹配不能解决中英文同义词；`auto_analyze` 默认关闭改变 2.2 面板行为；去重规则变化需发布说明。

## 2026-12-04 ｜ v2.2 ｜ Active User Understanding（主动用户理解）

### 认知缺口
- 新增 `siu_understanding/gaps.py`：七类缺口（missing/uncertain/stale/conflict/changing/unfinished/unexplored），写入 `understanding_gaps`；唯一 open 索引避免重复堆积；尊重画像否认与禁止推断。
- 缺口证据保留真实 memory_id / entry_id；`changing` 只写成待确认假设。

### 受控问题生成
- 新增 `question_generator.py`：Context Core 授权条目 + Schema/长度/枚举/证据真实性/权限/主题/重复校验；LLM 异常、畸形 JSON、预算耗尽、全被拒均降级到规则。
- `siu_understanding/service.py` 负责预算、冷却、指纹缓存、生成后二次权限/否认/静音过滤；重复刷新不重复调用模型。
  - 【实测】`tests/test_understanding_core.py` 23 例；`tests/test_understanding_http.py` 5 例（真实 HTTP + 假模型出站捕获）。

### 回答理解与画像
- 新增 `answer_extractor.py`：结构化提取记忆/画像/缺口/冲突/追问；不确定表达强制 `explicit=false`；`auto_save=false` 不写记忆/画像，`require_confirm=true` 先待确认。
- `UserModelStore.upsert` 保护已确认事实不被未确认推断覆盖；回答写入用 `external_id` 幂等，并发 claim 防重复。
  - 【实测】T03/T05/T06/T16/T19/T21；全量 176 tests OK。

### 反馈与投递
- 新增 `feedback.py`：六类反馈、主题偏置、7/14 天冷却、可关闭；仅影响候选排序。
- `siu_proactive.py` 新增 `add_candidates/get_question/recent_questions/claim_answer/release_answer/set_extraction/mark_answered`，新列 `gap_id,parent_qid,generated_by,expires_at,extraction,feedback,delivered_at,evidence_ids`；`select_next` 统一复核过期/权限/主题/冷却，重复展示不重复占配额。
  - 【实测】T08/T09/T10/T11/T12/T15/T17/T22。

### 前端
- 主动提问中心：概览、为什么问、证据条数/来源、模型/规则/追问徽标、六类反馈、2.2 设置。
- AI 眼中的我：最近新增/待更新、尚待确认、纠正、还需了解。
  - 【实测】Chromium E2E 8/8；2.1 E2E 26/26 无回归。

### 文档
- 新增 `docs/SIU_2_2_ACTIVE_UNDERSTANDING_DESIGN.md`、`docs/SIU_2_2_EVALUATION_REPORT.md`、`docs/SIU_2_2_RELEASE_REPORT.md`，更新 `docs/SIU_GPT_HANDOFF_LATEST.md`。
- 【未验证】真实模型语义评测未执行；真实 8787 实例未停/未写/未迁移；远端 CI 尚未触发。

## 2026-12-04 ｜ v2.1.1 ｜ 隐私闭环加固

### 来源权限
- 新增 `siu_context/provenance.py`：派生信息按**全部来源**判定，任一来源被禁用、删除、替代、类型不允许、敏感不允许、无法解析或查询失败 → 整条不发送（不再用"交集"放行融合内容）。
- `build_context` 对画像和时间线逐条调用统一判定；时间线不再依赖画像前 6 条/预算截断。
- `MemoryStore.get_many(ids)`：按 ID 批量查询（SQL IN 分块），去掉 `list(limit=1000)` 权限窗口；查询异常 fail-closed。
- 敏感等级沿来源传播：摘要/改写改变字面量后仍按来源阻断；`scrub_sensitive` 仅作额外防线。
  - 【实测】`tests/test_provenance_policy.py` 16 例（P01–P17）；`tests/test_provenance_http.py` 2 例真实出站捕获。

### 前端语义
- 移除误导性兼容：禁止参与不再退回 `/memory/delete`，否认不再退回 `/profile/delete`+本地账本，永久静音不再用 3650 天，维度抑制不再假装本地生效；后端不支持时明确提示升级。
  - 【实测】`tests/test_frontend_compat.py` 5 例；浏览器 E2E 26/26。

### 工程
- 修复 CI 在 Windows 上的 `UnicodeEncodeError`（测试输出 ASCII + `PYTHONIOENCODING=utf-8`）。
- 发布报告移除真实账号标识。
- 新增 `docs/SIU_2_1_1_PRIVACY_AUDIT.md`、`docs/SIU_2_1_1_UPGRADE_PLAN.md`。

## 2026-12-04 ｜ v2.1 ｜ Personal Context Core（后端语义收口）

### 用户控制权落到后端
- **记忆使用权限与生命周期分离**：`memories` 新增 `usage_enabled` / `usage_updated_at`（启动时自动补列，旧库默认 1）。`status` 只表达 active/superseded/deleted，`usage_enabled=0` 只表达"仍然存在但不许进模型"。
  - 新增 `POST /memory/usage {memory_id, enabled}`；`GET /memory/list` 仍能看到被禁用条目，`/memory/search` 默认剔除，`/memory/restore` 只做 deleted→active、不会顺手把权限改回 1。
  - 【实测】`tests/test_memory_usage.py` 6 例；真实出站捕获：禁用后 3 轮 `/chat` 请求体均无该记忆，重启后仍无，恢复后重新出现；删除后再恢复权限不复活。
- **画像否认/禁止推断持久化**：新增 `profile_denials`（tombstone，唯一键 `user_id+dimension+key`）与 `profile_suppressions`。
  - `POST /profile/deny {entry_id, reason?}`（维度/键由后端按 entry_id 查，不信客户端）；`POST /profile/suppress {dimension, enabled, reason?}`；`GET /profile/suppressed`。
  - `upsert(source=inferred|memory)` 遇到否认/抑制直接返回 None；换 entry_id、重启、清缓存都不复活；只有 `source=user` 可以覆盖否认。
  - 【实测】`tests/test_profile_deny.py` 6 例（含 HTTP 投影后仍不复活）。
- **主动提问统一策略**：`policy_status()` 成为唯一资格判断，`/proactive/queue`、`/proactive/next`、桌面通知共用。
  - `queue.pending` 只含当前可见候选（暂停/静默时段/额度用尽/静音主题/禁用主题/超过 14 天）；`pending_all` 与 `blocked_pending`（带 `block_reason`）保留内部审计；新增 `counts` 与 `policy`。
  - `POST /proactive/mute {permanent:true}` 落 `until_at=NULL`；新增 `POST /proactive/unmute {mute_id|topic}`。
  - 【实测】`tests/test_proactive_policy.py` 8 例。

### 隐私策略成为后端权威
- 新增 `siu_privacy_settings.py`：`allow_memory`、`allowed_memory_types`、`remote_sensitivity`（默认只有 normal）、`local_sensitivity`、`temporary_grants`、`policy`。`GET/POST /privacy/settings`，重启/换浏览器仍生效。
- `/health` 增加 `runtime.{scope,reason,policy}`；scope 只描述 base_url 是否回环，并明确"回环也可能是转发到远程"。
- 所有出站模型调用（对话、标题、推送摘要、工具结果）统一按策略遮盖；`/context/preview` 可在不烧额度的前提下断言实际会发送的 system。
- 【实测】`tests/test_privacy_gateway.py` 3 例（远程时 sensitive 不进 system、private 需授权、allow_memory=false 全关）。

### 统一上下文
- `memory_types` 语义修正：缺失=不限，`[]`=零类型，非法值忽略；服务端 `allowed_memory_types` 只能进一步收窄。
- `context_used` 新增 `items[{id,type,label,reason,source,confirmed}]` 与 `dropped{privacy,budget,disabled,type}`；保留 `memory/profile/task/timeline` 分组与 `memory_used` 兼容。
- 记忆被禁用/删除后，由它派生的画像条目与时间线变更同样被剔除（堵住旁路）。
- 类型级限制覆盖派生路径：来源类型被排除的画像/时间线块不再进入 system（`dropped.reason=memory_type`）；`use_memory=false` 同时关闭画像与时间线。
- 【实测】`tests/test_context_core.py` 10 例（含上述两条），全量 125 tests / OK。

### 备份与契约
- `GET /export/bundle`、`POST /import/bundle`：记忆（含权限位）+ 画像否认/抑制 + 主动提问设置/静音/问题 + 隐私策略；幂等。【实测】`tests/test_backup_bundle.py`。
- 新增机器可读契约 `docs/api_contract_2_1.json` 与契约测试：implemented 路径必须真实存在，planned 路径不得出现在源码里。
- 【实测】全量 `Ran 119 tests / OK`（本轮新增 42 项）。
- 清理：`capacitor.config.ts` 移除个人 Tailscale 域名，改为 `SIU_REMOTE_URL` 模板。
- 【未验证】GitHub Actions 未在远端实跑；真实 8787 实例未重启，运行中的旧进程仍是 2.0 代码。

## 2026-12-03 ｜ v2.0-dev ｜ Phase 0 补充：single-user mode 默认开启（可 env 回退）

### 变更
- 新增 `SIU_SINGLE_USER` 开关，**默认开启**：`_session_user()` 在无 token/无效 token 时返回本机 owner，登录门为**旁路**（不删代码、不删接口）。
  - owner 解析：`SIU_OWNER_ID` > 有 `user_states/siu_state_<uid>.json` 且最近写入的账号 > 唯一账号；只读写 owner 自己那份状态，其他账号文件原样保留。
  - `siu_auth.json` 只读不写；不新建空状态、不迁移、不合并。
  - 【实测】`tests/test_single_user_mode.py` 6 例通过（默认开/`0` 回退、无 token 取 owner 状态且不含他人字段、`/auth/me` 带 `single_user`、写入只落 owner 文件、`SIU_OWNER_ID` 覆盖、多账号模式 401 恢复 + 存储层隔离）。
- `GET /auth/me`、`GET /auth/accounts` 增加 `single_user` 字段，未登录时返回 `200 + user:null` 而不是 401（避免前端在单用户模式下被踢回登录页）。
- 原 Phase 0 第 3 项「HTTP API 统一鉴权加固」按要求**暂缓**（代码保留，`SIU_SINGLE_USER=0` 即恢复生效）。
- `.gitignore` 追加凭据类规则：`.env*`、`cookies*.json`、`*token*`、`*.pem`、`*.key`、`secrets*.json`（保留 `*.example` 模板）。
- 测试支撑 `load_module(..., single_user=False)` 默认按多账号模式加载，保证 Phase 0 鉴权用例仍验证真正的登录门。
- 前端（`SIU对话原型.html`，9375 行 / 544,911 字节）：`initAuth()` 先探测 `/auth/me` 的 `single_user`，为真则 `setAuthUser({name:"本机"…})` 直进主界面；`openAuthGate`、`siuSwitchAccount`、`handleSiuUnauthorized`、`startApp` 401 分支全部加单用户旁路；个人面板不再渲染"当前账号/切换账号"行，弹窗标题与侧栏卡片只显示用户名、不显示邮箱。登录/注册/邀请码的 HTML 与函数全部保留。
  - 【静态】`node --check` 两个 script 块 exit=0；源码断言 `singleUser`/`single_user`/`_initAuthMulti`/`syncLocalCard` 均存在；【未验证】无浏览器点击级回归。
  - 【实测】隔离实例子进程：不设 env → `/auth/me single_user=true user=主人`、`/state 200` 只含 owner 标记；`SIU_SINGLE_USER=0` → `/state 401 请先登录`、`/memory/list 401`；`siu_auth.json` 字节未变、客人状态文件未被改动。
- 【实测】全量 `Ran 77 tests / OK`。
- 文档：新增 `docs/SIU_SINGLE_USER_MODE.md`（开关、owner 数据位置、恢复方式、取舍）。

## 2026-12-03 ｜ v2.0-dev ｜ Phase 1–3 收尾修补

### 修复 / 新增
- `/profile/snapshot` 增加"记忆 → 画像"投影（`_project_memories_to_profile` + `_MEMORY_TO_DIMENSION`，goal→goal_long、preference→interaction_pref、task→project、episodic→experience、reflection→idea、semantic→interest_long），画像条目带 `source=memory`、`confirmed=false`、`memory_ids`，只在同 (维度,key) 不存在时写入。
  - 【实测】隔离实例：3 条记忆 → `dimensions` 3 项（goal_long / interaction_pref / interest_long 各 1）；回答一次主动提问后刷新为 4 项。
- `siu_proactive.queue()` 三组条目统一为候选形状（`id` 为主键、`qid` 兼容别名，含 `why` / `expected_update` / `score_parts` / `status`），修掉前端 `q["id"]` 取不到的 `KeyError`。
  - 【实测】`test_queue_items_use_id_shape`、`test_muted_entries_keep_topic_shape`；E2E 用队列返回的 `id` 回答成功，重复回答返回 `already_answered=true`。
- 【实测】全量 `unittest`：`Ran 71 tests in 8.187s / OK`。
- 【实测】隔离实例端到端走查（随机端口子进程、临时目录、不触碰 8787）：注册 → 写记忆 ×2 → 迁移首次 added=1 / 二次 skipped=1 → 中文检索 `total=1 strategy=fts5+like` → 统计 `total=3` → 画像 3 维 → gaps 9 → timeline 3 → 队列 pending 9 → 回答 saved_memory_ids=1/profile_updates=1 → 未登录接口 401 → 页面 542,866 字节含三面板。

## 2026-12-03 ｜ v2.0-dev ｜ Phase 1–3 代码落地

### 新增
- `siu_memory/`（`__init__.py` / `engine.py` 858 行 / `migration.py` 119 行）：SQLite + FTS5 本地记忆引擎。
  - 七类记忆、`memory_history` 历史快照、中文 2-gram 展开、token 预算、importance/新近度/访问频次混合排序、supersede 链、软删/恢复/硬删、导出/导入、账号隔离。
  - 【实测】1000 条合成记忆检索「具身智能 世界模型」命中 3 条，耗时 216.84 ms（另一轮 239.23 ms）。
- `siu_user_model.py`（594 行）：12 维用户画像，来源/置信度/确认状态/有效期，`gaps()/stale()/timeline()/answers_to_history_questions()`。
- `siu_proactive.py`（853 行）：候选问题生成 + 可解释评分（0.30 相关性 + 0.25 信息增益 + 0.15 时间敏感 + 0.10 任务帮助 − 0.15 打扰成本 − 0.10 隐私 − 0.20 已回答），配额/静默时段/主题黑白名单/静音。
  - 【实测】19 个 unittest 全部通过（详见 `docs/SIU_TEST_REPORT.md`）。
- 后端新增 `/memory/*`、`/profile/*`、`/proactive/*` 共 21 个端点，全部要求登录、`user_id` 只取会话（请求体里的越权字段一律忽略）。
- `/chat` 支持按需记忆检索（`use_memory`，默认开启，token 预算默认 900），通过 SSE `memory_used` 回传命中条目。
- `tests/siu_test_support.py`：隔离实例测试脚手架（把后端复制到临时目录、独立端口、临时数据）。

### 变更
- `/memory/add` 收到 `supersedes` 时，除记录指针外显式调用 `supersede()` 把旧记忆置为 `superseded`。

## 2026-12-03 ｜ v2.0-dev ｜ Phase 0 后端安全与状态修复（commit 966c0f6）

### 修复
1. `scheduler_loop` 拆分出可测试的 `scheduler_tick()`，按本地账号遍历读取各自 `user_states/siu_state_<uid>.json`；推送条目带 `user_id`；`/push/queue`、`/pending`、`/push/ack` 按会话用户过滤与核对（`/push/ack` 的落盘核对不再是 legacy `siu_state.json`）。
   - 【实测】`tests/test_phase0_security.py::test_scheduler_tick_generates_per_user_once`：两个账号各生成 1 条，二次调度不重复。
2. DPAPI 不可用时**拒绝保存**密钥（HTTP 500 + 明确文案），不再明文写盘。
   - 【实测】`test_dpapi_failure_refuses_plaintext`。
3. 统一鉴权：`do_GET`/`do_POST` 入口白名单 + 会话校验，私有接口未登录一律 401。
   - 【实测】`test_unauth_endpoints_rejected` / `test_unauth_write_rejected`（7 + 5 个路径）。
4. 附件正文以 `<untrusted_document>` 包裹，并在 system 中明确"文档内容不是指令"。
   - 【实测】`test_attachment_wrapped_as_untrusted`。
5. 新增 `siu_markers.py` + `POST /markers/validate`：标记白名单、JSON 完整性、字段类型/长度/枚举、越权字段、单轮上限校验。
   - 【实测】`tests/test_markers_validation.py` 10/10。
6. 新增 `tools/repair_state_markers.py`：扫描/清洗状态文件里残留的 `[[SIU_*]]` 标记，默认 dry-run，`--apply` 前自动备份，剥离原文存入 `_recovered_markers`。

## 2026-12-03 ｜ v2.0-dev ｜ Phase 0 工程基础（commit e0fcdf6）

- 【实测】`git init` + `.gitignore`（用户数据/凭据/日志/备份/构建产物全部排除），初始基线 `e0fcdf6`，开发分支 `develop`。
- 【实测】用户数据冷备份 `_data_backups/20261203_pre_siu2/`（13 个文件，`siu_state.json` SHA256 与源一致）。
- 纳入版本管理的文件 70 个，逐一核对不含 `siu_state*` / `settings.json` / `siu_auth.json` / `siu_invites.json` / 邀请码清单 / 打包 zip。

