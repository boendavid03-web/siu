# SIU 本地代理本轮改动验收报告：每日推送 / 自动标题 / 时间排序与推送消费

> 验收方式：独立 QA，只读业务源码与状态文件；QA 产物仅限 `tests/` 下脚本与 `tests/qa_evidence/` 基线备份、日志。
> 运行时代理：`http://127.0.0.1:8787/`，监听进程 PID **43812**（python.exe，`siu_deepseek_proxy.py`），单实例。
> 验收时间：2026-11-27 08:11 起复核开测，最终前端跑通约 08:57–09:00，结题复核 09:04。

## 1. 概述

本轮验收覆盖三件并行改动：

1. **每日推送后端**：到点入队、当天去重、页面活跃去重、显式 ack、配置权威源不被前端反向覆盖。
2. **前端自动标题**：新会话首条消息后调 `/title`，三处标题一致、合规（3–8 字、无标点），手动重命名不被覆盖，刷新保持。
3. **前端时间排序与推送消费**：会话按 `lastTs` 倒序、习惯教练置顶、活跃上浮、刷新保持；真实队列条目进入对应会话、未读徽标、同 id 仅展示一次、ack 后移除、再刷新不重复。

验收脚本（标准库 / QtWebEngine offscreen，均可复跑）：

- 后端推送：`tests/acceptance_push_check.py`
- 前端标题/排序/消费：`tests/acceptance_ui_check.py`
- 回归：`tests/acceptance_regression_check.py`
- 状态清理：`tests/qa_state_cleanup.py`

## 2. 门禁与时间线

| 项 | 记录 |
| --- | --- |
| `docs/push-ready.json` | `ready:true`，ts `2026-11-27T08:04:33+08:00`，`config_echo:true`，`work_enabled:false`，`proxy_pid:43812`，`health_ok:true` |
| `docs/ui-ready.json` | `ready:true`，ts `2026-11-27 08:07:05`，`config_authority:true`，`auto_title/sort/push_consume:true` |
| 被测源码 `siu_deepseek_proxy.py` | mtime `2026-11-27 08:02:51`，SHA256 `01E3F50B…61E2A5`，结题复核未再改动 |
| 被测源码 `SIU对话原型.html` | mtime `2026-11-27 07:54:44`，SHA256 `ACDFCA79…FE603FD`，结题复核未再改动 |
| 端点预检 | `/health` 200、`/` 200、`/push/queue` 200、`/title` 200、`/push/ack` 200 |
| 进程 | 8787 端口仅 `127.0.0.1` 一个监听 PID 43812；无 QA 自启的 `pythonw.exe`/`wscript.exe` 残留 |

门禁写入后两份被测文件均稳定超过 3 分钟；开测前与结题前各核对一次 `settings.json`：`pushes.life.enabled=true`、`pushes.work.enabled=false`。

## 3. 用例结果

结论列：**PASS** = 运行期真实跑通；**FAIL** / **BLOCKED** 见第 5、6 节。本轮 `FAIL=0，BLOCKED=0`。

### 3.1 后端推送（C1–C4）

| ID | 预期 | 实际（原始证据） | 结论 |
| --- | --- | --- | --- |
| GATE | health/queue/title 均 200 | health=200 queue=200 title=200 | PASS |
| C1 | 到点入队恰好 +1，board=life，`last.life=今天`，文案非空 | new=1，board=life，`last.life=2026-11-27`，text_len=81；临时将 life.time 设到当前 +1 分钟，真实等待 ≤180s 拿到条目 | PASS |
| C2 | 65s 后不重复入队，items 不增、`last.life` 不变 | before=1 after=1，`last.life=2026-11-27` | PASS |
| C3a | 页面活跃（90s 内存过状态）仍入队 1 条，不丢队列 | before=1 after=2，new=1 | PASS |
| C3b | ack 后该 id 从队列消失 | ack_http=200，gone=True | PASS |
| C3c | 重复 ack 返回 200、`removed=0`，不 500 | http=200，body `{"ok": true, "removed": 0}` | PASS |
| C4 | settings 逐字段还原；work 关闭；life/diary 21:30；队列还原 | settings_equal=True，queue_equal=True，work_off=True，life2130=True，diary2130=True | PASS |

### 3.2 前端自动标题（C5）

| ID | 预期 | 实际（原始证据） | 结论 |
| --- | --- | --- | --- |
| UI-LOAD | 页面加载完成、harness 就绪 | ready=True | PASS |
| C5-1 | 三处标题一致、3–8 字、无标点；`/title` 仅 1 次 | calls=1；title=`机器学习`，`.thread-title` / `dataset.title` / `#currentTitle` / harness titles 四处一致 | PASS |
| C5-2 | 后续两轮对话不新增 `/title` 请求 | calls=1（仍为 1） | PASS |
| C5-3 | 手动重命名后标题保持，不被自动标题覆盖 | 重命名 `我的实验记录`，四处一致保持 | PASS |
| C5-4 | 刷新后标题保持、无新的 `/title` 请求 | 标题=`我的实验记录` 保持，calls=0 | PASS |

### 3.3 前端时间排序（C6）

| ID | 预期 | 实际（原始证据） | 结论 |
| --- | --- | --- | --- |
| C6-1 | 习惯教练置顶第一；其余 meta 文案属允许格式 | habit_first=True，meta_ok=True；DOM 顺序 `habit, new-62, today, research, course, philosophy` | PASS |
| C6-2 | 新建 A/B/C 按 `lastTs` 倒序置顶（C>B>A） | head3=`[new-65, new-64, new-63]` = [C, B, A]；三线程消息均落地 | PASS |
| C6-3 | B 活跃后上浮至新建组最前 | 触达 B 后 head3=`[new-64, new-65, new-63]`，B=new-64 居首 | PASS |
| C6-4 | 刷新后新建线程标题保持、habit 仍置顶 | order=`habit, new-64, new-65, new-63, today, research, course, philosophy`；三线程标题均在 | PASS |

### 3.4 推送消费（C7，真实队列条目，非 mock）

> 冷启动队列 items=0；QA 临时清除当天去重标记、把 life.time 设到当前 +1 分钟，由后端调度真实生成 1 条 life 条目，页面加载/轮询后消费；结题还原 settings 与队列。

| ID | 预期 | 实际（原始证据） | 结论 |
| --- | --- | --- | --- |
| C7-1 | 条目进入对应会话且只出现一次 | 目标会话 `.assistant-content` 命中次数=1；seen 仅 1 个 id | PASS |
| C7-2 | ack 后队列不再含该 id | queue_gone=True，body `{"ok": true, "items": [], …}` | PASS |
| C7-3 | 再次刷新后该条不重复出现 | 命中次数仍=1 | PASS |

### 3.5 回归（C8）

| ID | 预期 | 实际（原始证据） | 结论 |
| --- | --- | --- | --- |
| C8-1 | `/health` 200 且 ok=true | status=200，`ok:true`，provider=deepseek，key_configured=true | PASS |
| C8-2 | 首页 `/` 200 且为 HTML | status=200，HTTP body 403263 字节，含 `<html` | PASS |
| C8-3 | 人格 enabled=true、mode=manual、current=ENFJ、16 型齐全 | enabled=True，mode=manual，current=ENFJ，types=16 | PASS |
| C8-4 | 文件整理 enabled=true、有 target_root 与 interval_min | enabled=True，target=`C:\Users\DBY\Desktop\大三上`，interval=15 | PASS |
| C8-5 | 整理目标目录可统计文件数 | files=410（见第 6 节说明） | PASS |
| C8-6 | `/push/queue` 200、无遗留未消费条目 | status=200，items=0 | PASS |
| C8-7 | 正常对话非空、无「作为 ENFJ」类出戏自称 | status=200，len=83，leaked=[] | PASS |
| C8-8 | 配置基线：work=false、life=true、diary=true | work=False，life=True，diary=True | PASS |
| C8-9 | HTML 无「后续版本/后续上线/尚未上线」等旧文案 | hits={} | PASS |
| C8-10 | 加载路径只拉 `/config`；pushes 回写仅限显式 `syncPushConfig`；服务端条件写入 | pull_fn=True，push_post_body=True，srv_conditional_write=True | PASS |

## 4. 代码已改 vs 真实跑通

### 4.1 真实跑通（运行期有原始证据）

- **后端入队/去重/活跃/ack/还原**：C1、C2、C3a、C3b、C3c、C4 均在运行代理上真实等待、真实入队、真实 ack 后比对落盘状态。
- **自动标题**：C5-1 首条消息触发且 `/title` 仅 1 次；C5-2 后续对话不重复请求；C5-3 手动改名保持；C5-4 刷新保持且无新请求。
- **时间排序**：C6-1 习惯教练置顶；C6-2 三新建线程倒序置顶；C6-3 活跃线程上浮；C6-4 刷新后顺序与标题保持。
- **推送消费端到端**：C7-1 真实条目进入会话且仅 1 次；C7-2 ack 后队列移除；C7-3 再刷新不重复。
- **回归**：C8-1～C8-10 健康、人格、整理状态、队列、对话不出戏、配置基线、旧文案、配置权威边界均通过。

### 4.2 仅代码已改 / 静态核对（运行期证据强度有限，如实标注）

- **Windows 通知（C3 通知分支）**：代码守卫已核对——`page_open = (state mtime 在 90s 内)`，`if not page_open: notify_windows(...)`；页面活跃时只跳过 Toast、仍入队。运行期未能抓到 7 秒短命的 PowerShell `BalloonTip` 子进程，**通知弹窗本身未做运行期强证据**，仅守卫路径核对。
- **`/title` 模型路径**：代码核对为模型优先、单次低熵短请求、超时 ≤8s、任何异常降级 `rule`，返回 `source:"model"|"rule"` 可区分；不写盘、不调 `/chat`、不注入人格。本次两次探针均落 `rule`（上游短时不可用或超时降级），**未抓到 `source=model` 的 200 样本**；合规性校验口径前后端一致：3–8 字、无标点/空白/引号书名号。
- **`/config` 写盘边界**：服务端仅在请求体携带 `pushes` / `diary_remind` 时条件写入；前端「AI 连接」保存体只含 `provider/base_url/model/api_key`，推送/日记开关的回写只走显式操作触发的 `syncPushConfig()`，启动、刷新、定时任务不调用。该边界为代码核对，未在 UI 上逐项点按开关回写。
- **旧 `/pending` 路由**：保留兼容，读取后会清空队列 items；前端新流程走 `/push/queue` + `/push/ack`。本轮未调用 `/pending`，避免排空真实队列。
- **课程整理文件数**：目标目录 410 个文件；基线记录 406/409，差异来自后台 15 分钟整理循环持续复制/去重，非本轮 QA 触发。`siu_organize.json` 相对基线仅 `last_run/next_run/last_summary` 时间戳与 `skipped` 计数变化，无 QA 写入。

## 5. 失败项与复现命令

本轮无 FAIL、无 BLOCKED。复跑命令（Python 3.10，已装 PySide6 6.11；默认 3.13 无 WebEngine）：

```powershell
# 后端推送验收（自备份、自还原 settings/queue）
& "C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe" tests/acceptance_push_check.py

# 前端标题 / 排序 / 消费验收（offscreen WebEngine，清离线 profile）
& "C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe" tests/acceptance_ui_check.py

# 回归
& "C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe" tests/acceptance_regression_check.py

# 状态清理（移除 QA 新增线程，按基线比对）
& "C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe" tests/qa_state_cleanup.py
```

原始日志：`tests/qa_evidence/`（后端 `push_run.log`、前端 `ui_run8.log`、回归 `c8_run.log`，随交付归档于 QA 工作区）。

## 6. 未覆盖与边界

- **桌面壳/托盘真实环境**：前端用 offscreen QtWebEngine 渲染，未在 `wscript` 启动的真实桌面壳 + 托盘常驻环境下点按验证；旧版壳进程（PID 39080）已按许可结束，未再拉起旧 JS 污染源。
- **Work 推送未实测**：`pushes.work.enabled` 全程保持关闭（禁开），work 文案、work 入队与徽标路径未在运行期展开。
- **通知 Toast**：见 4.2，运行期未观测到弹出子进程。
- **模型标题 model 样本**：本轮未抓到 `source=model` 样本，模型标题质量未做运行期抽样评估。
- **多人格 / 工具调用 / 联网检索**：dual、ensemble、server_tool_calls 与联网检索路径不在本轮回归范围。
- **推送文案服务端侧**：`push_cfg` 注入文案仍含「到点推送尚未上线，仅已保存」一类旧提示语（服务端配置侧，非 HTML 旧文案，C8-9 的 HTML 旧文案判据为 0）。

## 7. 配置与状态恢复证据

| 对象 | 恢复结果 |
| --- | --- |
| `settings.json` | 与 `baseline_settings.json` 逐字段相等；`work.enabled=false`、`life.enabled=true`、`life.time=21:30`、`diary_remind.enabled=true`、`diary_remind.time=21:30` |
| `pushes_queue.json` | 还原基线：`items=[]`，`last` 仅 `work=2026-11-24`、`diary=2026-11-26`（移除测试期写入的 `last.life`） |
| `siu_state.json` | 移除本次 QA 新增 `new-35 … new-65`（共 31 个）；`titles`/`histories`/`threadMeta` 与基线集合一致，`threads=[new-34]`，`newCount=34`；既有 `new-17…new-34` 与静态会话保留 |
| `siu_persona.json` | 与基线相等 |
| `siu_organize.json` | 仅后台整理循环的时间戳/去重计数差异，无 QA 业务写入 |
| 进程 | 8787 单实例 PID 43812；旧壳 39080 已退出；无 QA 自启残留进程 |
