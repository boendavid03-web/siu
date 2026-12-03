# SIU 2026-11-28 加固修复记录

范围：`ui-prototype` 当前源码；不含 `lineA-independent`、`lineB-fork`、`build`、`dist`。
本轮按 Codex 审计中的真实数据/信任边界问题修，不新增课程工作台等业务功能。
2026-11-28 03:14 左右已重启真实 8787；新进程加载的是本轮源码，页面已确认返回 `estimateHours` / `stateRevision` / `dedupeScanCache` 新代码标记。桌面启动器随后修了“自动启动时窗口被最小化/句柄选错”的问题，已重启为 PID 31032，主窗口状态 normal、可见。

## 已修

### 1. 凭据不再跟着任意 base_url 走
- `/config/test`：换 provider 或换 origin 且未提供新 Key 时返回 400，不再复用当前 Key。
- `/config` 保存：同样校验；只有显式 `clear_key` 才允许清空。
- `base_url` 只接受合法 http(s)，拒绝带用户名/密码的 URL。
- 同 origin 换路径仍允许复用 Key；这属于同一上游，不是跨域外发。

### 2. 本地文件工具不再“读本地 = 上传原件”
- `read_local_file` 调 `extract_attachment(..., allow_official=False)`，只走本地解析。
- 新增敏感文件拒绝名单：`settings.json`、`siu_state.json`、`siu_rain.json`、`siu_file_access.json`、整理配置/日志、`pushes_queue.json`、`siu_persona.json`、`mail_accounts.local.json`、`.env`、`credentials.json`、`backup_*`、`*.key`。
- `list_local_dir` 同样过滤这些名字。
- 未改动用户现有 `siu_file_access.json` 的授权根。

### 3. 整理预览与执行绑定
- `/fs/plan` 返回 `plan_id`、完整 `items`（最多 300）和 `total`；不再只回 120 条。
- `/fs/run` 必须带 `{plan_id}`；缺 plan_id 返回 428；计划过期/不存在返回 409。
- 执行前逐项校验 `src` 存在、`size`、`mtime`；任一变化整批拒绝，不做半套动作。
- 前端 `orgPreview()` 渲染全部条目；`orgRunNow()` 先预览；保存并运行也先打开预览。
- 同名同大小但内容不同的文件不再被当“已整理”跳过；先比 SHA-256，再决定保留或生成 `(2)`。

### 4. 查重预览与执行绑定
- `/fs/dedupe/scan` 现在返回 `plan_id`，完整扫描结果留在 `DEDUPE_PLAN`。
- `/fs/dedupe/apply` 必须带 `plan_id` 和 `confirm:true`；缺 plan 返回 428，过期/失效返回 409。
- 执行时逐项重算 hash；预览后文件内容变了就跳过，不删用户改过的文件。
- 前端查重结果不再只渲染前 50 组。

### 5. 雨课堂部分同步不再误删任务
- `rain_sync_now()`：`errors` 非空时保留旧 `items/courses`，只写 `partial=true` 和 `last_attempt`，不生成 removed。
- `/rain/status` 返回全部 items，不再截到 80 条。
- 前端 `syncRainTasks()` 遇到 `st.partial` 直接提示并保留上一版任务。

### 6. 任务估时不再把 30m 当 30 小时
- 前端新增 `estimateHours()`：`30m=0.5`、`1.5h=1.5`、`90分钟=1.5`、`1h30m=1.5`。
- `fmtHours()` 保留一位小数并去掉 `.0`；任务卡原始文本仍显示 `30m`，只改容量统计。

### 7. 显式 0 不再被读回默认值
- `organize.interval_min` 和 `dedupe.interval_hours`：缺失/空才用默认值；显式 0 保留 0。
- 自动整理/查重循环遇到 0 会跳过，0 真正表示“仅手动”。

### 8. 主状态 revision 与冲突保护
- `GET /state` 返回 `_rev`；`POST /state` 要求 `X-SIU-State-Revision` 或 body `_rev`。
- 已有状态但缺 revision 返回 428；版本不匹配返回 409；不覆盖。
- 写入成功 revision +1；前端保存携带 revision，409/428 时备份本地冲突数据并提示。
- 启动时先读服务端 revision：服务端有状态且本地 revision 一致才用本地；不一致载入服务端并备份本地旧版；服务端无状态才用本地。

### 9. 写请求与 CORS
- `_write_allowed()`：`Sec-Fetch-Site: cross-site` 直接 403；带 Origin 的请求必须是本机或同 Host。
- `Access-Control-Allow-Origin` 不再返回 `*`；只对同源/本机 origin 回显，并加 `Vary: Origin`。跨站页面即使能发 GET，也读不到响应。
- `Allow-Headers` 增加 `X-SIU-State-Revision`。

### 10. 路径、恢复与撤销
- `_safe_segment()` 清理课程名/分类名中的 `..`、路径分隔符和非法字符，避免跳出课程根。
- `trash_restore()` 校验回收站文件在 `trash_dir` 内、原路径在当前课程根内。
- `organize_undo()` 对 copy 副本做大小校验：用户改过大小就保留不删；部分失败项保留，不一次性清空全部撤销项；成功撤销的 copy 会从已见索引移除，允许来源再次进入待办。

### 11. 推送队列并发与 ack 顺序
- 新增 `PUSH_LOCK`；调度器、`/push/queue`、`/pending`、`/push/ack` 统一加锁。
- 调度器改为“模型生成在锁外、写队列前重读”，不再用旧队列覆盖前端刚 ack 的结果。
- `/pending` 改成只读兼容入口，不再读一次就清空队列。
- 先写队列再发 Windows 通知；写失败不发通知、也不返回已确认。
- 前端先保存状态并等服务端确认，再 ack 队列；避免“已确认但历史没落盘”。

### 12. 桌面启动器窗口恢复
- `open_pyside` 开窗后调用 `force_visible()`，清掉 Qt 继承的 `WindowMinimized`，再用 Win32 `ShowWindow(SW_RESTORE/SW_SHOW)` 和 `SetWindowPos(SWP_SHOWWINDOW)` 兜底；0ms / 1200ms 各补一次。
- `recall_existing_window()` 不再取第一个标题为 `SIU` 的句柄；改为按 `GetWindowPlacement().rcNormalPosition` 面积选最大主窗口，避免把托盘/提示小窗拉到前台。
- 实测：`pythonw.exe` 启动后 PID 31032 主窗口 `visible=true`、`iconic=false`、rect `394,112,1687,937`；再执行桌面快捷方式没有产生第二个 GUI 进程。

## 验证

在隔离副本 `%TEMP%\siu_hardening_test`、端口 8799 上验证，未动真实数据：
- `python -m py_compile` 通过；HTML 内联脚本与 `sw.js` 的 `vm.Script` 解析通过。
- 状态：无 revision 且有状态 → 428；旧 revision → 409；正确 revision → 200 且 revision 递增。
- 配置：跨 origin 无新 Key → 400；同 origin 换路径允许。
- 整理：141 条计划完整返回；无 plan_id → 428；源文件改动后 → 409；正常 plan 执行成功。
- 查重：scan 返回 plan_id；无 plan_id → 428；预览后改文件 → 跳过不删。
- 雨课堂：模拟 `_rain_collect` 返回 errors，旧 items 保留、`partial=true`。
- 敏感文件：`read_local_file(settings.json)` 被拒绝；`list_local_dir` 不显示。
- CORS：evil origin 无 ACAO；同源 origin 有 ACAO；evil origin 写 → 403；`file://` 的 `Origin:null` 仅在回环 Host 放行。
- 推送队列：`/pending` 连续读两次不清空；`/push/ack` 正常移除；队列写失败返回 500。

真实 8787 重启后的冒烟：
- `/health` 200，模型 `deepseek-flash`，Key 已配置。
- `/state` 200，`_rev=0`（旧状态文件没有 revision，前端会以服务端为准初始化，不会覆盖）。
- `/fs/status` 200，目标根 `C:\Users\DBY\Desktop\大三上` 可访问。
- `/push/queue` 200，队列 0 条。
- `/` 200，返回页面包含 `estimateHours`、`stateRevision`、`dedupeScanCache`，确认新前端已生效。
- `POST /state` 不带 revision → 428；带旧 revision 999 → 409；两次均未改动真实状态，复查仍是 `_rev=0`。
- 真实 8787 后端进程 PID 15152；监听 `127.0.0.1:8787`。

## 尚未修 / 残余

- `/fs/dedupe/apply` 已经绑定预览，但自动查重仍会现场重新扫描；这是自动任务语义，不是用户确认批次。
- `settings.json` 的并发字段补丁仍未统一加锁；本轮只处理了主状态、整理、雨课堂和推送队列。
- 整理动作仍是先复制/移动再写日志；跨盘崩溃后的“日志前置事务 + 临时文件提交”没有重写。
- 浏览器 localStorage 配额耗尽时仍只是忽略写失败；服务端保存成功时不影响数据，但本机提示还不够明确。
- 前端状态冲突是“拒绝写入 + 本地备份 + toast”，没有合并 UI 或自动重试。
- 现有 `siu_file_access.json` 仍是宽根 `C:\Users\DBY\Desktop\SIU-lines`；敏感文件只在文件工具层拒绝，其他入口未统一收口。
- 没有实现 Codex 的课程工作台/一键开工/今日简报；用户已明确拒绝与现有时间排序任务栏重叠的排序卡。
- 没有打包 APK、没有跑真实整理/推送/雨课堂同步；真实 8787 只做了只读冒烟与状态 revision 拒绝路径。
- 桌面启动器已确认主窗口 normal/visible，但当前自动化截图工具仍不捕获该窗口，未做视觉确认；未在真实前端完成一次带 revision 的保存/冲突提示 UI 验收。

## 改前备份

- `backup_siu_deepseek_proxy_before_hardening_20261128_031500.py`
- `backup_SIU对话原型_before_hardening_20261128_031500.html`
