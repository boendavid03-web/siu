# 单用户模式（SIU_SINGLE_USER）

版本：v2.0-dev ｜ 日期：2026-12-03 ｜ 状态：默认开启

## 1. 这是什么

用户要求「先把账号密码这道门关掉，以后默认上传 GitHub」。实现方式是**旁路（bypass）而不是删除**：

- 后端 `_session_user()` 在单用户模式下，遇到「没有 token / token 无效 / 会话过期」时，直接返回**本机 owner 账号**，因此所有既有接口（`/state`、`/chat`、`/memory/*`、`/profile/*`、`/proactive/*`、`/push/*` …）都等同于"已登录"。
- 登录、注册、邀请码、登出、修改密码、切换账号的**代码与接口全部保留**，只是前端在单用户模式下不展示、不调用它们。
- `siu_auth.json` 只读不写：单用户模式不会清空、不会改写、不会新建账号或会话。

一句话：**门是旁路，不是拆掉。** 把 env 一关，原来的多账号登录流程立刻回来。

## 2. 开关

| env | 行为 |
|---|---|
| 不设置 / `1` / `true` / `on` | **默认**：单用户模式，启动即视为 owner 已登录 |
| `0` / `false` / `off` / `no` | 恢复原来的登录 + 注册 + 邀请码 + 多账号切换 |

```powershell
# 临时回到多账号模式（当前终端会话）
$env:SIU_SINGLE_USER = "0"
& C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe siu_deepseek_proxy.py
```

> 桌面版（`SIU桌面版.pyw`）同样读这个环境变量；用系统环境变量设置即可长期生效。

## 3. owner 是谁、数据落在哪

owner 解析顺序（后端 `_owner_user()`）：

1. 环境变量 `SIU_OWNER_ID`（可填账号 `id` 或显示名）；
2. `siu_auth.json` 里**有对应状态文件**（`user_states/siu_state_<uid>.json`）且该文件**最近被写入**的账号；
3. 只有唯一账号时直接用该账号。

解析到的 owner 只使用它自己那一份状态文件：

- 主状态：`user_states/siu_state_<owner_uid>.json`
- 记忆/画像/主动：`user_memory/<owner_uid>/memory.db` 等
- **不新建空状态、不做迁移、不合并**其他账号的数据

其他账号的 `user_states/*.json`、`user_memory/*` 原样留在磁盘上，单用户模式不会读取、也不会改写它们（`tests/test_single_user_mode.py::test_no_token_gets_owner_state_only` / `test_writes_go_to_owner_file_only` 用两份合成账号验证）。

## 4. 前端表现

`GET /auth/me` 新增 `single_user` 字段：

```json
{"ok": true, "single_user": true, "user": {"id": "...", "name": "..."}, "account_count": 1}
```

- `single_user=true`：跳过登录/注册/邀请码页，直接进主界面；隐藏登出、切换账号、修改密码、邀请码入口；401 不再弹登录 gate。
- `single_user=false`：与改造前完全一致（未登录 `/auth/me` 返回 `user: null`）。

## 5. 安全边界与已知取舍

保留的底线：

1. `.gitignore` 继续挡住 `siu_state*.json`、`user_states/`、`siu_auth.json`、`siu_invites.json`、`settings.json`、`*.log`、`backup_*`、`user_memory/`，并新增 `.env*`、`cookies*.json`、`*token*`、`*.pem`、`*.key`；仓库里只保留 `*.example` 模板。
2. 源码、示例配置、文档、日志、Git 历史里不出现任何账号、密码、哈希、邀请码。

明确的取舍（用户知情后选择的）：

- **本机任何进程/本机浏览器都可以直接读写 SIU 的数据**：没有登录门后，`127.0.0.1:8787` 上的接口不再区分调用者。仅在本机自用、不对外暴露端口时成立。
- 之前的"HTTP API 统一鉴权加固"按要求**暂缓**（原 Phase 0 第 3 项），代码仍在，把 `SIU_SINGLE_USER=0` 即恢复生效。
- 托盘窄口放行（`X-SIU-Tray` + 回环 + 心跳 <120s）在单用户模式下意义变小，但未删除。

## 6. 验收证据（实测）

- `tests/test_single_user_mode.py`（6 例，全部通过）：
  1. env 未设置时默认单用户；`0`/`false` 回退多账号；
  2. 无 token `GET /state` → 200，返回 owner 的状态，且**不含**其他账号的标记字段；
  3. `GET /auth/me` → `single_user=true`、`user.name` 为 owner 显示名；
  4. `POST /state`（无 token）只写入 owner 的状态文件，其他账号文件字节与 mtime 不变；
  5. `SIU_OWNER_ID` 可切换 owner；
  6. `SIU_SINGLE_USER=0` → `GET /state` 401、`/auth/me` 返回 `user: null`，登录接口仍可用；存储层仍按 `user_id` 隔离（owner 记忆库看不到别人的，`other.stats().total == 0`）。
- `siu_auth.json` 在整轮请求前后的 SHA256 一致（用例内断言）。
- 全量：`Ran 77 tests / OK`（多账号模式用例在 `SIU_SINGLE_USER=0` 下运行，仍是真正的登录门测试）。
