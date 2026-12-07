# 评委演示模式（SIU_DEMO=1）

演示模式是给现场评委的「无 Key、不碰真实数据」离线演示入口。启动后所有状态、记忆、
Studio、Alpha 待办都落在进程专属临时目录，模型走进程内本地假服务，全程不联网、不花钱。

## 怎么开

在启动前设置环境变量 `SIU_DEMO=1`（取值 `1 / true / on / yes`，不区分大小写）：

```powershell
# PowerShell 临时起一个演示实例（随机端口，不影响 8787 长跑实例）
$env:SIU_DEMO = "1"
$env:SIU_PROXY_PORT = "8799"
python siu_deepseek_proxy.py
```

浏览器打开 `http://127.0.0.1:8799/` 即可。`SIU_DEMO` 未设（或为 `0/false/off/no`）时
行为与正常模式完全一致：仍要求填写 API Key、不出现演示角标、`/demo/*` 管理接口不可用。

## 演示时能看到什么

- **聊天**：`/chat` 真实链路走进程内 OpenAI 兼容假服务（仅监听 `127.0.0.1`、随机端口），
  断网也能回话；口吻按消息里出现的人格名切换。
- **常驻角标**：侧栏顶部「演示模式 · 合成数据」徽标，不可关闭，明确区别于真实数据。
- **种子数据**（首次进入自动导入，也可重复调用 `POST /demo/seed`，幂等）：
  - 2 门课：高频电子线路、数字信号处理（含上课时间、地点、周次、教师）；
  - 3 条任务：截止日期、优先级、状态齐全；
  - 1 个 Studio 模块「科研论文管理」：字段为标题 / 期刊会议 / 状态 / 投稿日期 / 笔记 / 链接，
    预置 2 条论文记录；
  - 3 条长期记忆：目标 / 语义 / 偏好各一条，带来源 `demo`；
  - 1 份每周复盘。
- **多人格（Alpha 面板）**：多人格回答、Runtime 读待办、确认写入待办，全部本地完成。
- **功能工坊（Studio）**：模块列表、记录、revise 加字段、版本回滚都可操作。

## 数据在哪里

演示模式下所有可写路径重定向到临时根目录
`%TEMP%\siu_demo_<随机串>\`，例如：

```
siu_demo_2s6ixuwd/
├── user_states/siu_state_u_local.json   # 任务 / 课表 / 复盘
├── user_memory/u_local/memory.db        # 长期记忆 SQLite
├── studio_data/studio.db                # Studio 模块与记录 SQLite
├── alpha_demo/todos.json                # Alpha Runtime 待办
├── siu_file_access.json                 # 文件授权目录
└── demo_seeded.json                     # 种子已导入标记
```

进程退出后临时目录不主动清理（便于现场排查）；下一次启动会再分配新的随机目录。
**仓库目录里的 `siu_state.json` / `siu_auth.json` / `user_states/` /
`user_memory/` / `studio_data/` / `pushes_queue.json` 在演示模式下不读不写**，
密钥来源也不会回退到本机既有配置。

> **唯一例外**：演示模式对真实数据零读零写，但用户在设置页主动提交的「接入真实模型」
> 配置（提供商 / Base URL / 模型名 / API Key）会经 `POST /demo/save-key` 写进真实
> `settings.json`——**仅模型配置项，不含任何聊天、记忆、任务、课表、复盘等业务数据**。
> 除此之外演示进程不会回写仓库目录里的任何文件。

## 怎么退出 / 接入真实模型

设置页里点「退出演示模式」，前端调用 `POST /demo/exit`，返回
`{"ok": true, "next": "restart_normal"}`，并提示：演示数据只是本机临时目录里的合成数据，
真实数据未被触碰；关闭窗口后双击 `启动SIU对话.bat` 即回到正常模式。

如果评委想现场填自己的模型 Key，设置页还有「接入真实模型（可选）」入口：填提供商 /
Base URL / 模型名 / API Key 后点「保存并进入完整模式」，前端调用 `POST /demo/save-key`，
返回 `{"ok": true, "next": "restart_full"}`。该入口**只保存模型配置到 `settings.json`，
不写入任何真实业务数据**；保存后关掉本窗口、双击 `启动SIU对话.bat` 即进入完整模式。

退出不会删除任何真实文件，也不修改注册表 / 自启动项；回到正常模式只需不带 `SIU_DEMO`
重新启动代理。

## 后台接口契约

| 接口 | 方法 | 演示模式 | 正常模式 |
| --- | --- | --- | --- |
| `/demo/status` | GET | `{ok, demo, badge, data_root, seeded}` | `demo:false` |
| `/demo/seed` | POST | 幂等导入种子，`{ok, counts:{courses:2, tasks:3, modules:1, memories:3, reviews:1}}` | `400 {ok:false, code:"not_in_demo"}` |
| `/demo/exit` | POST | `{ok:true, next:"restart_normal"}` | `400 {ok:false, code:"not_in_demo"}` |
| `/demo/save-key` | POST | 把模型配置写进真实 `settings.json`，`{ok:true, next:"restart_full"}` | `400 {ok:false, code:"not_in_demo"}` |

`/demo/save-key` 请求体：`{"api_key": "...", "provider": "deepseek"（可选）, "base_url": "...", "model": "..."}`。
只写 `llm_provider / llm_base_url / llm_model / llm_api_key_enc` 等模型配置项；密钥沿用 /config 的
DPAPI 加密口径，不落明文。保存后不热重载，重启进程才进入完整模式。

三个接口都走代理现有鉴权闸门；演示模式强制单用户，无登录 / 注册 / 邀请码流程。

## 哪些是合成数据、哪些功能还是假的

**合成数据**：种子任务、课程、复盘、记忆、论文记录、Alpha 待办，全部是演示占位内容，
与任何真实用户无关；刷新或重进演示实例会重新导入同一批种子。

**仍然是本地替身、没有接真实模型 / 外部服务**：

- 聊天 / 标题生成 / 简报等所有 LLM 调用都返回进程内假模型的模板化文案，
  不做真正的推理，内容不能作为能力演示；
- Studio 自然语言建模块 / revise 走规则模板兜底，假模型产出无效 JSON 时回退模板；
- 雨课堂、教务系统登录、文件整理、离线推送等外部集成在演示模式下不联外网，
  对应入口即使可见也读不到真实账号数据；
- 记忆的重要度 / 隐私剔除等仍走本机规则，假模型不参与记忆判断。

## 已知边界

- 演示临时目录不随进程退出自动删除；如需清理，手动删除 `%TEMP%\siu_demo_*`。
- 同一份代码里，正常模式与演示模式不能在同一进程内切换；切换必须重启进程。
- 演示模式不写入 `settings.json` 密钥配置；设置页里的 AI 连接项在演示模式下无实际作用。
