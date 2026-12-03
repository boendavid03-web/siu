# SIU 2.1 发布报告（Personal Context Core）

日期：2026-12-04 ｜ 仓库：https://github.com/boendavid03-web/siu

## 1. 交付版本

| 分支 | Commit | 状态 |
|---|---|---|
| `feature/siu-2.1-backend` | `d83941e` | 已推送（后端 A–E + 契约 + 测试） |
| `feature/siu-2.1-frontend` | `7677ddc` | 已推送（前端接入 + 三大面板 + E2E） |
| `feature/siu-2.1-quality` | `569e898` | 已推送（假模型、隐私扫描、JS 检查、CI） |
| **`feature/siu-2.1-integration`** | **`43ae005`** 或其后继 docs 提交（以 main 顶端为准） | **已推送** |
| `develop` / `main` | 与集成分支同一提交（fast-forward，无 force push） | 已推送 |

`feature/siu-2.1-context-core` @ `bd9da6d` 是上一轮的上下文核心，已包含在 backend 分支出身里。

## 2. 用户控制权 → 后端状态映射

| 界面动作 | 旧行为（2.1 初版） | 现在 |
|---|---|---|
| 禁止某条记忆参与 | 软删除，生命周期被破坏 | `POST /memory/usage {enabled:false}`；记忆仍 active、仍可查看/编辑/搜索 |
| 恢复参与 | `/memory/restore`，会复活删除项 | 同一个 `/memory/usage {enabled:true}`；不改 ID/创建时间/删除状态 |
| 否认画像 | 前端 localStorage 账本 | `POST /profile/deny`，SQLite tombstone |
| 禁止某维度推断 | 前端 `blockedDims` | `POST /profile/suppress`，后端持久化 |
| 永久静音 | 3650 天近似 | `until_at=NULL` |
| 解除静音 | 无 | `POST /proactive/unmute` |
| 隐私设置 | localStorage | `GET/POST /privacy/settings` |
| 暂停个人上下文 | 只关记忆检索 | `allow_memory=false` → 记忆、画像、时间线、摘要、标题全关 |

## 3. 新增/修改的 HTTP API

新增：`POST /memory/usage`、`POST /profile/deny`、`POST /profile/suppress`、
`GET /profile/suppressed`、`POST /proactive/unmute`、`GET|POST /privacy/settings`、
`GET /export/bundle`、`POST /import/bundle`、`POST /context/preview`（上一轮）。

变更：`POST /proactive/mute`（`permanent`）、`GET /proactive/queue`（`pending_all`/`blocked_pending`/`counts`/`policy`）、
`GET /memory/list`（`usage_enabled`/`participates`）、`POST /memory/restore`（只做生命周期）、
`GET /health`（`runtime`）、`POST /chat`（`memory_types` 三态、`context_used.items`）。

契约：`docs/api_contract_2_1.json`（机器可读）+ `docs/SIU_API_CONTRACT_2_1.md`（人读）；
`tests/test_api_contract.py` 保证 implemented 路径真实存在、planned 路径不存在。

## 4. Schema 与迁移

| 表 | 变化 | 迁移方式 |
|---|---|---|
| `memories` | + `usage_enabled`、`usage_updated_at` | 启动时 `PRAGMA table_info` → `ALTER TABLE ADD COLUMN`，旧库默认 1，不改数据 |
| `profile_denials` | 新表 + 唯一索引 `(user_id,dimension,key) WHERE status='active'` | 建表 |
| `profile_suppressions` | 新表，PK `(user_id,dimension)` | 建表 |
| `privacy_settings` | 新表，PK `user_id`，JSON 正文 | 建表 |

不自动迁移：旧"软删除即禁止参与"的记录无法区分"真删除"，不做自动恢复；需要时人工按来源证据迁移。

## 5. 旧兼容清理

- `/chat` 的 `payload["memories"]` 已忽略，SQLite 为唯一记忆来源（前端已停发）。
- `/memory/delete|restore` 退出"禁止参与"用途，前端改调 `/memory/usage`。
- 前端本地否认账本降级为离线兜底，在线以 `/profile/snapshot.denied` 为准。
- `context_used` 保留 `memory_used` 与分组数组；前端优先 `items`，不重复计数。
- `capacitor.config.ts` 移除个人 Tailscale 域名，改为 `SIU_REMOTE_URL`。

## 6. 缺陷修复

1. **类型限制可被派生路径绕过**（前端实测发现）：`memory_types=["goal"]` 时 `preference` 记忆仍通过画像投影进入 system。修复：`build_context(memory_type_by_id=...)` 对画像/时间线条目按源记忆类型过滤，`dropped.reason=memory_type`。
2. **`use_memory=false` 只关记忆检索**：画像与时间线仍注入。修复：同参数下整块关闭，`dropped.reason=use_memory_off`。
3. **`/proactive/queue.pending` 显示已静音问题**：与 `/proactive/next` 统一到 `policy_status`。
4. **永久静音用 3650 天模拟**：改为 `until_at=NULL`，并新增解除接口。
5. **文档 16 处与源码不一致**：新增 JSON 契约 + 契约测试；`/memory/create`、`/privacy/policy`、`/proactive/queue.pending`、`/profile/restore` 标为不存在。

## 7. 测试结果

| 类型 | 命令 | 结果 |
|---|---|---|
| 单元 + HTTP 集成 | `python -m unittest discover -s tests -p "test_*.py"` | **125 tests OK** |
| 契约 | 含在上面的 `test_api_contract.py` | OK |
| 浏览器 E2E | `python tests/e2e/e2e_2_1.py` | **25 项全部 PASS**（真实 Chromium + 真实本地代理 + 假模型） |
| 出站捕获 | mock 记录 `/chat` 请求体 | 12/12（正常/禁用/重启/恢复/删除不复活/`[]`/`use_memory=false`/`allow_memory=false`） |
| JS 语法 | `python tools/js_syntax_check.py` | ok |
| 隐私扫描 | `python tools/privacy_scan.py --strict` | clean（104 文件） |

E2E 关键断言（摘要）：

- T01b 禁用后连续 3 轮出站请求正文均不含该记忆；T01c 管理面板仍可见且 `status=active`。
- T03 重启后端后仍禁止；T02 恢复后重新出现。
- T05 否认画像后重新投影 3 次不复活；T04 清 localStorage 后隐私配置仍生效。
- T07 暂停后 `eligible_pending=0`、DOM 待回答 0；T08 静音主题 queue/next 一致。
- T10 `memory_types=['goal']` 出站只含 goal；`[]` 全关；请求体无 `memories` 字段。
- T13 `context_used.items` 与 chip 条数一致，无重复计数。
- T15 已删除记忆恢复权限后仍 `deleted`。

**未验证**：真实 DeepSeek 端点的质量与远程出站（远程策略只用 `/context/preview` 断言）；GitHub Actions 远端实跑；Windows 安装包 WebView2 内点击回归；真实 8787 实例未重启。

## 8. 仍存在的限制

1. Prompt Injection 不能靠文档标签根除；工具结果与附件仍需继续收紧。
2. 附件"读取"与"发往远程模型"没有独立授权 UI。
3. `schedule` / `interests` 仍由前端请求体提供，后端不做来源证明。
4. 单条记忆的临时授权只有数据结构，无 UI。
5. `sensitivity` 只有 `normal|sensitive`，"private"目前只映射为远端策略收紧。
6. 会话 token 仍明文落盘（2.0 遗留）。

## 9. 回滚

- 代码：`git revert -m 1 <merge_commit>` 或 `git checkout f2b54d4`。
- 数据：升级只加列/加表，2.0 代码会忽略新列新表，可安全回退；回退前建议 `GET /export/bundle` 备份。
- 真实实例：本轮未停止、未重启、未写入 8787；要生效需用户自行重启（启动时自动补列）。

## 10. 真实运行实例影响

- `127.0.0.1:8787`（PID 7824）与桌面 GUI（PID 55592）全程未停止、未写入、未重启，仍运行 2.0 代码。
- 真实用户数据 `user_states/siu_state_u_85882a906e1adba4.json`、`user_memory/u_85882a906e1adba4/memory.db` 未被读写。
- 所有测试使用临时目录、随机端口、合成数据；假模型从进程启动即固定，无法回退真实模型。
