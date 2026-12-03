# SIU 终验报告（第二轮，2026-11-27 01:10）

验收角色：只读验收，未修改产品代码。本轮针对新代码（单实例互斥）补测 + 关键回归 + 迷你端到端抽测。

## 1. 回归脚本结果（beta_check.py r4：11/11 PASS）

| 编号 | 验收项 | 结果 | 关键证据 |
|---|---|---|---|
| C01 | 后端/启动器语法 | PASS | py_compile 通过；pyw AST 通过 |
| C02 | /health ok=true | PASS | HTTP 200，ok=true |
| C03 | GET / 200 + 面板/引导步骤 | PASS | text/html; charset=utf-8；`orgDedupePanel`、`data-ob-step="actions"` 在位 |
| C04 | 头像 200 / 404 / 防穿越 | PASS | ENFJ.png 200；不存在 404；`..%2F` 404 |
| C05 | status 含 actions/dedupe/trash_dir | PASS | actions=copy/copy/move；dedupe 五键齐全；trash_dir=`C:\Users\DBY\Desktop\SIU回收站` |
| C06 | scan 只读不改真实文件 | PASS | 扫描前后 409→409、最大 mtime 不变 |
| C07 | apply 未确认 400 | PASS | 三种未确认 body 均 400 |
| C08 | actions 保存→读回→还原 | PASS | 读回一致，已还原 |
| C09 | plan 逐源 action 映射 | PASS | inbox=move / wechat=copy / wecom=move |
| C10 | 15 分钟节奏 / 无日期目录 / auto 关 | PASS | interval_min=15；日期目录记录=0；dedupe.auto=false |
| C11 | 桌面入口 / lnk / 代理唯一 | PASS | 文件齐全；lnk→wscript.exe+vbs；代理进程=1 |

机器结果 JSON：`...\agents\s_000i4o66Mho\beta_check_result_r4.json`。

## 2. 互斥体语义补测（端口隔离）

实现位置：`siu_deepseek_proxy.py` `_acquire_instance_mutex()`（L54-71），互斥名 `Local\SIUProxyInstance_<PORT>`；主流程 L3319-3321 未获锁则 `stderr "已有实例在运行，退出"` 并 `sys.exit(0)`。

### a) 同端口重复实例 → 立即退出 ✅
- 前置：8787 LISTENING PID 37700。
- 以 `SIU_PROXY_PORT=8787` 再起一个 `python.exe siu_deepseek_proxy.py`。
- 实测：stderr 输出「已有实例在运行，退出」；**退出码 0**；8787 监听仍为 37700；无新代理进程。

### b) 异端口实例 → 独立监听、健康正常 ✅
- 以 `SIU_PROXY_PORT=8803` 起实例：PID **43924**，`127.0.0.1:8803 LISTENING`，`/health` ok=true。
- 同期 8787 仍由 37700 服务，互不影响（按端口隔离成立）。
- 测完仅关闭 8803 进程树：43924 已终止，其子进程 conhost 11312 随父退出；8803 无残留监听。

### c) 复核 8787 状态 ✅
- 复核时 8787 **单实例，PID 37700**（启动 2026-11-27 00:59:17），health ok=true。
- watchdog 时间线（`watchdog.log`）：00:57:54 / 00:58:00 两次 WARN restarting → 00:59:10 / 00:59:28 OK；期间代理 PID 由上一轮的 10172 变更为 37700。

## 3. 迷你端到端查重抽测（临时根，已清理）

临时根 `C:\Users\DBY\Desktop\siu_dedupe_r4`（6 文件：2 组重复 + 1 对跨课程同内容）。

| 阶段 | 数值 |
|---|---|
| scan（只读） | files=6, hashed=6, **groups=2, dups=2, reclaim_bytes=18**, errors=0 |
| apply(confirm=true) | **moved=2**, reclaim=18，batch=`dedupe-20261127-0106-c89c`，manifest 已写，errors=[] |
| `/fs/trash` | 批次 count=2, bytes=18, restored=0 |
| restore | **restored=2, failed=[]**；6 文件全部复原，组内哈希一致；跨课程 `shared.zip` 两份均保留 |
| 配置复位 | target_root 已还原为 `大三上`；配置文件与演练前备份逐字节一致 |
| 清理 | 临时根与临时回收站已删除，桌面无 `siu_dedupe*` 残留目录；8803/8799 无监听 |

## 4. 真实 `大三上` 复核（未 apply，零写入）

- 文件数 **406**，目录 8；哈希集合前后对比 **406=406，only-now=0，only-before=0**（无新增/删除/改动）。
- 只读 scan：files=224, hashed=2, **groups=0, dups=0, reclaim_bytes=0**, errors=0。
- 真实回收站批次=0；`dedupe.last_summary={}`、`auto=false`。

## 5. 桌面入口复核

- 启动前：代理 1，cmd/conhost=27。
- 经 vbs 启动后：新增 pythonw `SIU桌面版.pyw`（PID 4288）+ QtWebEngineProcess 1 个；代理仍为 37700（未重复拉起）；cmd/conhost 仍 27（无新增控制台）；4288 与 8787 建立 4 条 ESTABLISHED。
- 关闭窗口后：pyw=0、Qt=0，代理仍 1，health ok=true。

## 6. 日志残留复查（未删除，仅列数量与时间）

- 旧批次 `siu_dedupe_e2e`：**8 行**
  - 2026-11-27 00:02:40 ×4（dedupe：report_a.docx / lecture_a 副本.pdf / lecture_a.pdf / slides_b.zip）
  - 2026-11-27 00:02:59 ×4（restore 同上 4 个）
- 本轮 `siu_dedupe_r4`：**4 行**
  - 2026-11-27 01:06:14 ×2（dedupe：lec.pdf / rep.docx）
  - 2026-11-27 01:06:25 ×2（restore：lec.pdf / rep.docx）
- 按要求未删除；如需清理可仅剔除含 `siu_dedupe_e2e` / `siu_dedupe_r4` 的行，不影响其余审计记录。

## 7. 缺陷与观察（按优先级）

- **P1 仍存在：watchdog 双重启**。23:55、00:57:54/00:58:00 两次出现连续 WARN restarting，短暂双代理；当前均已收敛为单实例。建议重启分支加“旧进程退出确认 + 冷却节流”。疑似 `siu_watchdog_daemon.ps1`。
- **P2：00:34:57 watchdog 记录 `ERROR proxy restart failed`**，stderr 无对应 traceback；原因未定位，建议后续观察是否为健康检查超时或端口占用。
- **P3 性能：`/fs/plan` 冷启动约 6 秒**（实测 5.96s 返回 items=0）；同步遍历微信/企微接收目录所致，慢盘下前端易超时。建议 plan 异步化或缓存目录扫描结果。
- 互斥体本身工作正常：同端口二次实例退出码 0、无新监听；异端口隔离成立。互斥句柄随进程退出由系统释放，未见泄漏。
- 备注：互斥测试中 8803 实例由命令行直接拉起（未隐藏窗口），其子进程带了一个 conhost；桌面 vbs 启动路径不受此影响（实测无新增控制台）。

## 8. 最终状态

- 8787 最终代理 PID **37700**，单实例，health ok；`大三上` 406 文件零改动；真实回收站空；临时目录与临时回收站清理干净；配置已复位。
