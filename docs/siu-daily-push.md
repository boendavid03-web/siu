# SIU 每日推送 / 会话标题 后端验收报告

- 日期：2026-11-27
- 代理：`http://127.0.0.1:8787`，单实例，标准库单文件
- 改动文件：`siu_deepseek_proxy.py`、`tests/push_title_check.py`、本报告、`docs/push-ready.json`
- 备份（改动前）：
  - `backup_siu_deepseek_proxy_before_push_20261127.py`
  - `backup_siu_deepseek_proxy_before_config_echo_20261127.py`
  - `backup_siu_deepseek_proxy_before_copyfix_20261127.py`
  - `backup_settings_before_push_20261127.json`
  - `backup_pushes_queue_before_push_20261127.json`

## 1. 改动点（只做增量，未触碰禁用区域）

### 1.1 新增三个前端消费接口

| 方法 | 路径 | 入参 | 返回 |
| --- | --- | --- | --- |
| POST | `/title` | `{"text": "<首条用户消息原文，截断到 2000 字>"}` | 200 `{"ok":true,"title":"3~8字标题","source":"model"\|"rule"}` |
| GET | `/push/queue` | 无 | 200 `{"ok":true,"items":[{"id","board","tid","time","text","ts"}],"last":{...}}` |
| POST | `/push/ack` | `{"ids":["p...","p..."]}` | 200 `{"ok":true,"removed":N}`；ids 非法/非数组/非法 JSON 返回 400，不 500 |

### 1.2 标题生成规则（`/title`）

- 优先单次调用模型：`temperature=0.2`、`max_tokens=16`、超时 ≤8 秒；prompt 要求「只输出标题本身，3 到 8 个汉字，不要标点、不要引号、不要冒号、不要解释」。
- 标题校验：长度严格 3~8 字符；拒绝引号 `""''""''`、书名号 `《》`、句号/逗号/冒号/分号/叹号/问号/顿号/括号/空白/换行等；去掉 `标题：` 前缀与包裹引号。
- 模型未配置 key / 调用失败 / 超时 / 返回不合规 → 200 `source:"rule"`，规则兜底：关键词主题映射（课程、作业任务、选校规划、情绪等），否则取首个连续有效片段，彻底无内容用 `新对话`。
- 不写盘缓存、不调 `/chat`、不注入人格、不读人格配置。

### 1.3 调度语义改造（修复「页面开着推送丢失」）

- **到点一律入队 1 条**：不再因为页面开着就跳过入队；`last[board]==今天` 只挡当天重复；页面开着时**只跳过 Windows 气泡通知**，队列照常追加。
- 三重保证：队列落盘 + 前端展示后 `/push/ack` 移除 + `last` 当天标记。
- `work` / `life` / `diary` 各自独立判定，互不吞掉；同一 board 同一天最多 1 条。
- `items` 仍只保留最后 30 条；写盘走现有 `_write_json` 原子写（`.tmp` 替换）。
- 页面活跃判定沿用 `siu_state.json` mtime < 90 秒，该判定现在**只影响是否弹 Windows 通知**。
- 模型简报失败或无 key 时，入队一条静态兜底文案，不再整条丢弃。

### 1.4 `GET /config` 回显 `pushes` / `diary_remind`

- 原 `GET /config` 只回显 provider/model/base_url/vision/key_configured/providers，前端 `pullServerPushConfig()` 拿不到服务端推送配置，合并覆盖 localStorage 的逻辑成为 no-op。
- 现响应**只读镜像**附上 settings.json 中的 `pushes` 与 `diary_remind`，字段名与 settings.json 完全一致；不写盘、不改文件、不改 `POST /config` 的写入语义。
- 前端加载后可据此用服务端 `enabled/time/tid` 覆盖本地 localStorage，避免旧壳旧 JS 残留的 `life=false` 长期遮蔽服务端值。

### 1.5 明确未改动

人格 V2（`persona_section` / `build_style_section` / `persona/*`）、课程整理（`/fs/*`、dedupe、trash、actions）、`/autostart`、`/shutdown`、单实例互斥体、静态原型页逻辑均未改动；未打包；`pushes.work.enabled` 始终为 `false`。

### 1.6 推送口径文案修正（纯文案，不动逻辑）

收口两处与现状不符的旧文案，口径改为「推送已可用」，与实现一致：

- 工具说明（SIU_PUSH 协议，约 662 行）：不再说「到点真实推送尚在后续版本 / 设置会先保存 / 不要声称已经在推送」。新口径：到点会生成一条推送；页面关着也会生成并入队，下次打开页面时出现在对应对话；页面开着只跳过系统通知、仍入队；不承诺「实时弹窗必达」。
- 系统提示（约 3596 行）：不再说「到点推送尚未上线，仅已保存」，改为与上条一致的入队/补发口径。
- 纯文本替换，diff 仅两行；日历/系统提醒相关的诚实边界文案（646、3675 行）未改动。

## 2. 复跑命令

```powershell
$py = "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe"
# 在线 + 离线回归（14 项 PASS/FAIL）
& $py "C:\Users\DBY\Desktop\SIU-lines\ui-prototype\tests\push_title_check.py"
# 还原 settings.json / pushes_queue.json 到改动前备份
& $py "C:\Users\DBY\Desktop\SIU-lines\ui-prototype\tests\push_title_check.py" --restore
```

手动到点推送复现（脚本不临时改 settings 时间；需人工临时调整后还原）：

1. 确认 `siu_state.json` mtime 已超过 90 秒（页面全关）。
2. 临时把 `pushes.life.time` 改成「当前 +1~2 分钟」，`diary_remind.time` 保持晚于当前时间。
3. 隐藏重启代理：`wscript.exe "siu_start_proxy_hidden.vbs"`（样式 0，不起第二个实例）。
4. 等待 ≤3 分钟轮询 `GET /push/queue`，核对 items 仅多 1 条、`board=life`、`last.life=今天`、正文非空。
5. 还原 `settings.json` 与 `pushes_queue.json` 备份。

## 3. 验收证据（原始输出片段）

### 3.1 端到端到点推送（页面全关）

基线：`pushes_queue.json` 初始 `{"last":{"work":"2026-11-24","diary":"2026-11-26"},"items":[]}`；state age 688 秒（页面关闭）。
临时 `pushes.life.time=07:30`，`diary_remind.time=21:30`（晚于当前，不干扰），`work.enabled=false`。

```
07:30:06 items=1 last.life=2026-11-27 state_age=764s
{
  "id": "p17957358040931",
  "board": "life",
  "tid": "today",
  "time": "07:30",
  "text": "这周积了几份十一月二十五日就到期的报告，压着比做完更耗神；今天课又排得满，先别想着一次清完。挑其中一份最眼熟的，把能写的部分先落下来，写完就合上电脑。晚上若有十分钟，出门走一走或慢跑一会儿，回来三句话记下今天，剩下的明天再说。",
  "ts": 1795735804093
}
```

- items 前 0 → 后 1；`board=life`；`last.life=2026-11-27`；正文非空；state age 764s（页面关闭）。
- watchdog 同期：`[2026-11-27 07:30:09] OK proxy healthy`，无 notify 异常记录。

### 3.2 不重复（再等一个调度周期 ≥60 秒）

```
07:31:51 items=1 last.life=2026-11-27
id=p17957358040931 board=life ts=1795735804093
```

- items 不再增加，id 不变，`last.life` 不变；watchdog 持续 healthy。

### 3.3 页面开着场景（仍入队、不弹通知、ack 移除）

模拟页面活跃：刷新 `siu_state.json` mtime；清掉 `last.life`；`life.time=07:33`。基线 notify 进程（命令行含 `BalloonTip`/`NotifyIcon`）为 0。

```
07:32:41 items=0 last.life= state_age=13s  notify_procs=0
07:32:52 items=0 last.life= state_age=25s  notify_procs=0
07:33:03 items=0 last.life= state_age=35s  notify_procs=0
07:33:14 items=1 last.life=2026-11-27 state_age=46s notify_procs=0
{
  "id": "p17957359889961",
  "board": "life",
  "tid": "today",
  "time": "07:33",
  "text": "今天周五，课从早排到晚，先别急着算自己欠了多少——逾期的实验报告、明天的智能光电作业都还在，但不必在这一刻全解决。晚饭后留十分钟走走或跑跑，减量也算数。睡前用三句话收个尾：今天做成的一件、此刻的一点感受、明天想碰的一件事，比再刷一遍清单更管用。",
  "ts": 1795735988996
}
---- notify procs at end ----
count=0
```

- 页面开着（state age 46s）仍入队 1 条；全程及收尾 notify 进程数为 0，未弹 Windows 通知。
- ack 移除：

```
POST /push/ack {"ids":["p17957359889961"]} -> 200 {"ok": true, "removed": 1}
GET  /push/queue -> {"ok":true,"items":[],"last":{"work":"2026-11-24","diary":"2026-11-26","life":"2026-11-27"}}
```

### 3.4 `/push/ack` 异常输入（不 500）

```
{"ids":[]}            -> 200 {"ok": true, "removed": 0}
{"ids":["p_nonexistent"]} -> 200 {"ok": true, "removed": 0}
{"ids":"p123"}        -> 400 {"ok": false, "removed": 0, "error": "ids 应为字符串数组"}
{"ids":{}}            -> 400 {"ok": false, "removed": 0, "error": "ids 应为字符串数组"}
not-json              -> 400 {"ok": false, "error": "body 应为 JSON 对象"}
```

### 3.5 `/title` 五条样例（干净代理，真实模型可达）

| 类别 | 返回标题 | source | 字数 | 合规 | 耗时 |
| --- | --- | --- | --- | --- | --- |
| 课程作业 | `通信原理` | rule | 4 | 是 | 1005 ms |
| 情绪 | `论文焦虑失眠` | model | 6 | 是 | 918 ms |
| 规划 | `选校规划` | rule | 4 | 是 | 868 ms |
| 短句 | `睡不着` | rule | 3 | 是 | 833 ms |
| 超长句（body 12012 字节，2000 字截断） | `信号系统` | rule | 4 | 是 | 871 ms |

### 3.6 规则兜底（坏 key + 不可达端点）

临时以环境变量注入 `SIU_LLM_API_KEY=sk-invalid-test-123456`、`SIU_LLM_BASE_URL=http://127.0.0.1:9` 重启代理后测试，随后干净重启还原：

| 样例 | 返回标题 | source | 字数 | 合规 | 耗时 |
| --- | --- | --- | --- | --- | --- |
| 课程作业 | `通信原理` | rule | 4 | 是 | 2192 ms |
| 情绪 | `论文写作` | rule | 4 | 是 | 2046 ms |
| 规划 | `选校规划` | rule | 4 | 是 | 2073 ms |
| 短句 | `睡不着` | rule | 3 | 是 | 2064 ms |
| 空文本 | `新对话` | rule | 3 | 是 | 2070 ms |

离线直调（模块内清空 key）：5 条样例全部 `source=rule` 且合规。

### 3.7 回归脚本结果

```
[PASS] T01 py_compile  siu_deepseek_proxy.py
[PASS] T02 GET /health  status=200 key=True
[PASS] T03 GET /push/queue  items=0
[PASS] T04 /title [课程作业]  title='通信原理' source=rule len=4
[PASS] T04 /title [情绪]      title='论文写作' source=rule len=4
[PASS] T04 /title [规划]      title='选校规划' source=rule len=4
[PASS] T04 /title [短句]      title='睡不着' source=rule len=3
[PASS] T04 /title [超长句]    title='信号系统' source=rule len=4
[PASS] T05 /title 规则兜底(离线)  all rule 合规
[PASS] T06 /push/ack [空 ids]      status=200 removed=0
[PASS] T06 /push/ack [未知 id]     status=200 removed=0
[PASS] T06 /push/ack [非数组]      status=400 removed=0
[PASS] T06 /push/ack [非法 JSON]   status=400
[PASS] T07 /push/ack 移除往返      status=200 removed=1 still_present=False
汇总: 14/14 PASS
```

### 3.8 `GET /config` 回显 pushes / diary_remind（补丁复测）

补丁后干净重启（新 PID 43812），`GET /health` 200；`GET /config` 响应中服务端推送配置只读镜像如下（不含任何 key 字段）：

```json
{
  "pushes": {
    "work":  { "enabled": false, "tid": "", "time": "08:30", "tags": [], "last": "" },
    "life":  { "enabled": true,  "tid": "", "time": "21:30", "tags": [], "last": "" }
  },
  "diary_remind": { "enabled": true, "time": "21:30", "tid": "today", "last": "" }
}
```

- `pushes.life.enabled=true`、`pushes.work.enabled=false`、`life.time=21:30`、`diary_remind.time=21:30`，与 settings.json 一致。
- 同轮复测：`GET /push/queue` 200（items=0）；`POST /title {"text":"高频电路作业第三章习题"}` → 200 `{"title":"高频电路","source":"rule"}`。

### 3.9 推送口径文案修正（收口补丁复测）

纯文案替换，重启后新 PID 48508；`GET /health` 200、`GET /config` 回显 `work=false / life=true / diary=true`、`POST /title` 200、`GET /push/queue` 200（items=0）。

改动前 → 改动后（各一行）：

```
# 工具说明（SIU_PUSH 协议）
- 注意：到点真实推送尚在后续版本，设置会先保存；如实说明"设置已记下，到点推送功能随后上线"，不要声称已经在推送。
+ 到点会生成一条推送；页面关着也会生成并存入队列，下次打开页面时出现在对应对话；页面开着时不弹系统通知但仍会入队。如实告知用户推送已生效，不要承诺"实时弹窗必达"。

# 系统提示
- 当前推送设置：频率 %s，时间 %s（到点推送尚未上线，仅已保存）。
+ 当前推送设置：频率 %s，时间 %s。到点会生成一条推送，页面关着也会入队，下次打开页面时出现在对应对话；页面开着只跳过系统通知，仍会入队。
```

- grep 旧词（`后续版本 / 尚未上线 / 仅已保存 / 不要声称已经在推送 / 设置会先保存 / 随后上线`）：proxy 内 0 命中。
- 回归：`tests/acceptance_regression_check.py` 10/10 PASS（FAIL=0，exit 0）；`tests/push_title_check.py --no-wait` 14/14 PASS（exit 0）。

## 4. 恢复证据

- `settings.json` 与改动前备份 SHA256 一致：`settings hash equal: True`
- `pushes_queue.json` 与改动前备份 SHA256 一致：`queue hash equal: True`
- 还原后配置：`work.enabled=false`、`life.enabled=true`、`life.time=21:30`、`diary_remind.time=21:30`、各 `last` 为空；队列 `items=[]`。
- 坏 key / 不可达 base_url 仅经进程环境变量注入，干净重启后 `GET /health`：`provider=deepseek base=https://api.deepseek.com key=True model=deepseek-flash`，未改动第二个 key 来源文件。
- 未修改：`SIU对话原型.html`、`SIU桌面版.pyw`、`personas.json`、`siu_persona.json`、`siu_organize.json`、课程整理/看门狗/自启脚本、任何打包产物。

## 5. 边界与已知限制

- 旧路由 `GET /pending`（取空队列）保留给旧原型兼容；新前端应改用 `/push/queue` 拉取 + `/push/ack` 确认，不要再用 `/pending` 清空。
- 模型标题偶发返回不合规（带标点/超长）时自动降级 rule；`source` 字段用于区分来源。
- 标题规则词表覆盖课程/作业/规划/情绪常见词；未命中时取连续片段，纯拉丁/极短文本可能返回字母数字标题（仍满足 3~8 字、无标点）。
- `notify_windows` 与调度器内部异常均静默兜底；页面开着不弹通知由 `if not page_open` 守卫 + 进程观测双重确认。
- 测试期间观测到运行中的桌面 WebView 把 `life.enabled` 写为 `false`：根因是前端 `uiPrefs.pushes` 来自浏览器 localStorage（`loadUI()`，HTML 4424 行），页面加载后 `setTimeout(syncPushConfig, 2000)`（HTML 7847 行）把 localStorage 中的推送开关经 `POST /config` 回写到本机 settings.json；当 localStorage 里残留 `life.enabled=false` 时，每次页面重载都会覆盖文件中的备份值。本后端改动未改 HTML / pyw / localStorage；QA 开测前请重载前端或清掉 WebView 本地存储，让 settings 与前端偏好重新对齐。
- 代理 stderr 在隐藏启动下不落地到文件；调度/通知异常以 watchdog 健康日志 + 队列行为作为判据。

## 6. 未通过项

无阻塞未通过项。14/14 回归 PASS；到点入队、不重复、页面开着不丢队列且不弹通知、ack 移除、异常输入不 500、标题兜底均已实测通过。
