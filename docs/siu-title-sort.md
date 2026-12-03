# SIU 前端：自动标题 / 时间排序 / 推送队列消费 + 配置回写保护

日期：2026-11-27
独占文件：`SIU对话原型.html`；测试脚本 `tests/ui_title_sort_check.py`；本说明与门禁 JSON。
未改动：`siu_deepseek_proxy.py`、`settings.json`、`pushes_queue.json`、`SIU桌面版.pyw`、`personas.json`、`siu_persona.json`、课程整理/看门狗脚本、打包产物。

## 1. 改动点（函数级）

### 1.1 自动标题（新对话首条用户消息后生成一次）

- `meta(tid)` 默认字段扩展：`{ projectId, archived, tags, lastTs, titleManual, autoTitled, titleTried }`。
- `applyThreadTitle(tid, title)`：同步 `titles[tid]`、对应 `.thread-title` 文本、`data-title`、当前会话面包屑 `#currentTitle`、`threads[]` 条目，并 `scheduleSave()`。
- `isValidAutoTitle(t)`：标题长度 3~8 字且不含标点（`TITLE_PUNCT` 正则）。
- `localAutoTitle(text)`：本地兜底词表（作业/课程→课程作业，任务/计划→任务安排，情绪词→心情倾诉，想法/哲学→想法探讨，科研/机器人→科研规划，习惯/跑步→习惯养成）。
- `maybeAutoTitle(tid, text)`：
  - `titleManual / autoTitled / titleTried` 任一为真即跳过；静态/`digest`/`relax` 会话跳过。
  - 先置 `titleTried=true`（只试一次，刷新后也不重试刷屏）；`POST /title`，合规则置 `autoTitled=true` 并应用标题；不合规 / 非 2xx / 异常均走本地规则兜底，`console.warn` 留痕，不阻断聊天。
- 重命名保存（`renameThreadDialog`）：写 `meta.titleManual=true`、`autoTitled=false`，同步面包屑与 `threads[]`；此后永不被自动标题覆盖。
- 触发点：发送包装器在 user 消息入栈后，若该会话 user 消息数 == 1 才调用 `maybeAutoTitle`；后续轮次不再调用。
- 持久化：`saveNow()` 落盘数据新增 `titles`；`applyPersist()` 恢复时 `Object.assign(titles, saved.titles)`，刷新后标题不丢。

### 1.2 时间排序与相对时间

- `threadTs(tid)`：优先 `threadMeta[tid].lastTs`，其次历史末条 `ts`，否则 0。
- `fmtRel(ts)`：`刚刚 / N分钟前 / 今天 HH:MM / 昨天 HH:MM / M月D日`，超过 7 天用 `M月D日`。
- `refreshThreadMetas()`：非置顶会话 meta 位置渲染相对时间；`habit` 保留自身提醒文案不动。
- `seedStaticThreadTs()`：`today=now`、`research=2 天前`、`course=6 天前`、`philosophy=9 天前`；已有持久化 `lastTs` 不覆盖。
- `sortThreads()`：排除 `habit`，按 `threadTs` 倒序后统一 append 到 `#threadList`；末尾 `refreshThreadMetas()`。归档项沿用现有逻辑，不参与置顶穿插。
- `touchThread(tid)`：发送成功、收到 assistant 回复（含停止生成保留片段）、收到推送消息时调用；失败回滚路径不 bump。
- 初始化链：`seedStaticThreadTs()` → `renderSidebarOrg()` → `sortThreads()`。

### 1.3 每日推送：消费后端队列 + ack（不再本地生成推送）

- 存储键：`PUSH_SEEN_KEY='siu_push_seen_v1'`（已消费 id 去重）、`PUSH_ACK_KEY='siu_push_ack_pending_v1'`（待 ack 重试队列）。
- `ensurePushThread(board)`：复用同板块已有推送会话，否则新建；标题 `Work 每日推送` / `Life 每日推送`，`titleManual=true`，不参与自动标题。
- `renderPushMessage(tid, item)`：以 assistant 消息插入、写历史（`source:'push'`）、非当前会话加未读徽标、`touchThread`。
- `ackPushIds(ids)`：`POST /push/ack`；成功后从待 ack 队列剔除；失败保留，下一轮重试。
- `consumePushQueue(manual)`：`GET /push/queue` → seen 去重 → 渲染 → 记 seen → ack；`pullPending` 为兼容别名。
- 定时器：加载 5 秒后首次拉取，之后每 30 秒拉一次；旧的本地到点生成并 `sendToThread` 分支已删除（仅面板「现在试一条」按钮保留手动试发）。
- 同一条 id 只展示一次：展示即记 seen；ack 失败留在重试队列，不会重复渲染。

### 1.4 配置回写保护（服务端 settings 为 enabled/time/tid 权威源）

- 缺陷根因：启动约 2 秒后 `syncPushConfig()` 把 localStorage 残留的 `pushes` 整段 POST 回 `/config`，覆盖服务端真实 `enabled/time/tid`。
- 修复：
  - 新增 `pullServerPushConfig()`：加载后 `GET /config`，若响应带回 `pushes` / `diary_remind`，以服务端 `enabled/time/tid` 覆盖本地缓存（本地 `tags/last` 等保留），再 `saveUI()` + 重渲染；拉不到则保留本地缓存，不反向写回。合并顺序为 `{}` ← 本地缓存 ← 服务端字段，服务端 `enabled/time/tid` 最后写入，不会把服务端 true 覆盖成本地 false。
  - `syncPushConfig()` 仅保留给推送面板开关/保存、日记提醒开关/时间等**显式 UI 操作**调用；启动、刷新、定时任务均不再调用。
  - 启动定时器由 `setTimeout(syncPushConfig, 2000)` 改为 `setTimeout(pullServerPushConfig, 800)`。

### 1.5 旧文案清理

- 全量 grep 「后续版本 / 后续上线 / 到点推送」：线上 HTML 已无这三组词（U7 三项断言通过）。
- 推送面板/证据行/注释口径改为：推送已可用、到点由本机服务生成入队、页面关着也会生成、下次打开在对话里看到；toast 不再出现「后续提供 / 后续版本」字样。
- 保留未动：附件/设置原型占位 toast（1468–1469），不属于推送范畴。

## 2. 复跑命令

```powershell
# 前置：代理在 127.0.0.1:8787 运行；不启停代理；不写 settings.json / pushes_queue.json
C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe tests\ui_title_sort_check.py
```

- offscreen 运行（`QT_QPA_PLATFORM=offscreen` + Chromium `--no-sandbox --disable-gpu ...`），不弹可见窗口。
- 退出码：0 全 PASS；1 存在 FAIL；2 环境前置缺失（PySide6/QtWebEngine 不可用）。
- 结果摘要落盘：`tests/ui_title_sort_result.json`。
- 脚本内 `/chat` 被 hook 短路返回空流，避免真实调模型；`/title`、`/push/queue`、`/push/ack` 走真实代理。

## 3. 验收证据（最近一次运行 2026-11-27 07:57，24 / 24 PASS）

### 3.1 初始排序

| 用例 | 结果 | 证据 |
|---|---|---|
| U1a habit 置顶第一 | PASS | order=`['habit','new-22','today','research','course','philosophy']` |
| U1b 非置顶按 lastTs 倒序 | PASS | rest=`['new-22','today','research','course','philosophy']`，ts=`[1795737190409,1795734736686,1795563733652,1795218133652,1794958933652]` 非递增 |
| U1c 静态会话已补真实 lastTs | PASS | today/research/course/philosophy 四个值均 >0 且互不相同 |

### 3.2 新建会话顺序

| 用例 | 结果 | 证据 |
|---|---|---|
| U2a C > B > A | PASS | new-order=`['new-25','new-24','new-23','new-22']` |
| U2b B 发消息后排在 A 之前 | PASS | A=new-23，顺序 new-25 → new-24 → new-23 |

### 3.3 自动标题

| 用例 | 结果 | 证据 |
|---|---|---|
| U3a 首条消息标题合规 | PASS | active=new-23，标题=`通信原理`（3~8 字、无标点） |
| U3b 三处同步 | PASS | titleText / dataTitle / breadcrumb 均为 `通信原理` |
| U3c `/title` 仅 1 次 | PASS | fetchLog `{title:1, ack:0, queue:1, chat:1, config:0}` |
| U3d 后续轮次不重复调用 | PASS | title_calls=1 |

### 3.4 手动重命名保护

| 用例 | 结果 | 证据 |
|---|---|---|
| U4a 重命名写入 | PASS | titleText / dataTitle / breadcrumb = `我的实验记录` |
| U4b 改名后不被自动覆盖 | PASS | 两条后续消息后仍为 `我的实验记录` |
| U4c `titleManual` 持久化 | PASS | meta.titleManual=true |

### 3.5 刷新保持

| 用例 | 结果 | 证据 |
|---|---|---|
| U5a 刷新后重命名标题保持 | PASS | 找到标题=`我的实验记录` 的会话 new-23 |
| U5b 刷新后仍倒序 | PASS | order=`['new-23','new-25','new-24','today','research','course','philosophy']` |
| U5c 刷新后不重复触发 `/title` | PASS | 新页面 title_calls=0 |

### 3.6 推送队列消费（mock 证据；真实队列当前为空）

| 用例 | 结果 | 证据 |
|---|---|---|
| U6a mock 条目渲染进推送会话 | PASS | found=true，tid=new-26，title=`Work 每日推送`，count=1，once=true |
| U6b ack 请求体带 id | PASS | ackBody=`{"ids":["mock-qa-1"]}` |
| U6c 二次拉取不重复展示 | PASS | 两次 count 均为 1，`QA 模拟推送` 只出现一次 |
| 真实队列 | INFO | `GET /push/queue` items=0（只读记录，未写 pushes_queue.json） |

### 3.7 配置回写保护与服务端权威

| 用例 | 结果 | 证据 |
|---|---|---|
| U9a `GET /config` 回显 life=true / work=false | PASS | 服务端 pushes：`life.enabled=True`，`work.enabled=False`；`diary_remind.enabled=True` |
| U9b 页面 Life 开关反映服务端 true，Work 仍 false | PASS | `lifeOn=true, workOn=false`；Life 卡片 `21:30 · 未选择对话`，Work 卡片 `未开启` |
| U8a 停留 30s 本页面未 POST `/config` | PASS | config_posts=0 |
| U8b work 推送开关保持关闭 | PASS | work0=False，work1=False |
| U8c life 开关未被本页面反向改写 | PASS | life0=True，life1=True（本页面窗口内无变化） |
| U9c 30s 后 settings 仍 life=true / work=false | PASS | life1=True，work1=False（只读文件，未写 settings.json） |

### 3.8 旧文案

| 用例 | 结果 | 证据 |
|---|---|---|
| U7-后续版本 | PASS | 线上 HTML 不含「后续版本」 |
| U7-后续上线 | PASS | 线上 HTML 不含「后续上线」 |
| U7-到点推送 | PASS | 线上 HTML 不含「到点推送」 |

## 4. 降级说明（依赖后端的点）

- `POST /title`：404 / 非 2xx / 返回标题不合规时，走本地词表兜底；兜底也失败则保留「新对话」；全程不阻断聊天，`console.warn` 留痕，同会话只试一次（`titleTried`）。
- `GET /push/queue` 不可达：静默降级，手动点「查看待投递」提示本地服务未运行；不影响聊天。
- `POST /push/ack` 失败：条目留在待 ack 重试队列，下一轮再试；seen 已记录，不会重复渲染。
- `GET /config` 已回显 `pushes` / `diary_remind`（实测：`life.enabled=true`、`work.enabled=false`、`diary_remind.enabled=true`）；`pullServerPushConfig` 加载后以服务端 `enabled/time/tid` 为准合并本地缓存。若接口不可达或字段缺失，保留本地缓存且不反向写回。

## 5. 未通过项 / 已知遗留

- 本轮回归：无 FAIL（27/27 PASS）。
- 已知遗留（非本轮必修）：从历史恢复的会话不回填内存 `threads[]`，下次 `/state` 落盘时 threads 列表会收缩；不影响标题、排序与推送消费。
- 运行中的旧桌面壳进程（PID 39080，旧 JS 缓存）未被启停；QA 统一重启它加载新 HTML 后，新配置权威逻辑即生效。
- 真实队列端到端（后端自然产生一条 → 前端展示 → ack 移除）本轮队列 items 为空，U6 以内存 mock 条目验证渲染/去重/ack 请求体。

## 6. 所有权与未触碰清单

- 未改：`siu_deepseek_proxy.py`、`settings.json`、`pushes_queue.json`、`SIU桌面版.pyw`、`personas.json`、`siu_persona.json`、课程整理与看门狗脚本、任何打包产物。
- 未打包；未启停代理；未弹终端黑窗；自动化全程 offscreen。
- `pushes.work.enabled` 保持 false；人格 ENFJ 与课程整理逻辑未动。
