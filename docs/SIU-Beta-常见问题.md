# SIU Beta · 常见问题

> 最后核对时间：2026-11-27。以下步骤基于本机实际文件与接口；标注「待复测」的条目表示代码已就绪、本轮未在真实数据上跑通。
>
> 自查接口速查：

| 检查项 | 访问地址 | 正常表现 |
| --- | --- | --- |
| 代理健康 | `http://127.0.0.1:8787/health` | `ok: true` |
| 文件管家状态 | `http://127.0.0.1:8787/fs/status` | `target_ok: true`，含 `actions` / `dedupe` / `trash_dir` |
| 查重预览 | `http://127.0.0.1:8787/fs/dedupe/scan` | `ok: true`，`errors` 为空数组 |
| 回收站批次 | `http://127.0.0.1:8787/fs/trash` | `ok: true`，`batches` 为数组 |
| 雨课堂登录态 | `http://127.0.0.1:8787/rain/login/status` | `logged_in: true` |

---

## A. 启动与连接

### A1. 桌面版打不开，或一直转圈

| 步骤 | 操作 |
| --- | --- |
| 1 | 先用浏览器访问 `http://127.0.0.1:8787/health`，确认代理是否在跑 |
| 2 | 若健康检查失败，查看项目根 `proxy_stderr.log` 末尾是否有 Python 报错 |
| 3 | 开发环境确认 Python 3.10 可用：`%LOCALAPPDATA%\Programs\Python\Python310\pythonw.exe` 是否存在；不存在则检查系统 `py -3` |
| 4 | 代理健康但窗口没出来：开窗后端依次为 pywebview → PySide6 → Edge `--app`。本机 `pywebview` 未安装属正常，会自动降级；若 PySide6 也异常，会再试 Edge |
| 5 | 启动器两级兜底：pythonw 拉起后等 10 秒，不健康则只结束自己拉起的子进程，改用隐藏窗口的 `python.exe` 再拉一次、等 15 秒；仍失败弹原生错误提示 |
| 6 | 仍失败：按错误提示记录内容；可先双击 `启动SIU对话.bat`，或等 watchdog 约 30 秒自动重启 |

### A2. 8787 端口被占用

**现象：** 代理起不来、`/health` 打不开、日志里反复出现连接失败。

**先理解单实例约束：**

- 代理启动时占用命名互斥体 `Local\SIUProxyInstance_8787`（按端口命名）；同一端口已有实例在跑时，新实例直接以退出码 0 退出，stderr 写一行「已有实例在运行，退出」。
- 不同端口可以并存：例如 8787 与 8799 可同时各跑一个实例，互不影响。

**排查：**

1. 查看谁占用了 8787：

   ```powershell
   Get-NetTCPConnection -LocalPort 8787 -State Listen | Select-Object LocalAddress, LocalPort, OwningProcess
   ```

2. 按 `OwningProcess` 查进程名：

   ```powershell
   Get-Process -Id <进程号>
   ```

3. 若占用者不是 SIU 代理：先关闭占用程序，再重新双击桌面版入口。
4. 若怀疑是 SIU 自身重复进程，见 D1「重复代理进程排查」。

> 代理默认端口来自环境变量 `SIU_PROXY_PORT`，未设置时为 `8787`；桌面启动器的健康检查与窗口地址固定指向 `127.0.0.1:8787`，改动端口需同步调整启动器，Beta 阶段不建议自行改端口。

### A3. 页面提示「本地服务没在运行」

前端在代理不可用时会走 try/catch 优雅提示，不会阻塞页面。处理顺序：

1. 确认代理进程存在（见 D1）；
2. 访问 `/health` 看是否 `ok: true`；
3. 若代理刚启动，等待最多两级兜底时长（10s + 15s）再刷新；
4. 仍不行看 `watchdog.log` 与 `proxy_stderr.log`。

## B. 模型与对话

### B1. 密钥无效 / 对话报错

| 现象 | 排查 |
| --- | --- |
| 测试连接返回「失败：…」 | 先核对提供商、Base URL、模型名是否与服务商控制台一致；自定义提供商两项都必填 |
| 保存后对话仍报错 | 访问 `/health` 看 `key_configured` 是否为 `true`；为 `false` 说明密钥没读到，重新在「AI 连接」里填写并保存 |
| 提示模型不存在 / 无权限 | 模型名需照抄服务商控制台；部分服务商对模型名大小写敏感 |
| 网络类错误 | 确认本机到服务商 Base URL 的网络连通性；Ollama 本地模型需先把 Ollama 跑起来 |

**注意：** 密钥只保存在本机 `settings.json`，页面与接口都不会回显；不要把密钥贴到对话、截图或反馈里。

### B2. 对话没有流式输出 / 中途断开

- 代理以 SSE 流式回传；中途断开多为服务商侧超时或网络波动，重试即可。
- `proxy_stderr.log` 里偶发 `ConnectionResetError [WinError 10054]`（对端关闭连接）属于客户端断开的常见记录，不代表代理损坏；若伴随持续 500 错误再上报。

## C. 文件管家

### C1. 收件箱为空

1. 访问 `/fs/status`，检查 `inbox` 列表里的目录是否存在；
2. 收件箱里只识别 `pdf / ppt / pptx / doc / docx / xls / xlsx / zip`，其他类型不会被整理；
3. 文件名以 `~$` 开头的临时文件、0 字节文件会被跳过；
4. 点「预览下一批」（`GET /fs/plan`）确认是否有待整理项；空结果说明当前没有符合条件的新文件。

### C2. 微信 / 企业微信目录找不到

1. `/fs/status` 中：`roots` 是已启用的目录，`found` 是后端实际扫到的目录；两者不一致时以 `found` 为准；
2. 在整理设置里点「＋ 添加文件夹」，通过系统选择框指定接收目录（`POST /fs/pick`）；
3. 微信新版（xwechat_files）与旧版（WeChat Files）目录结构不同，若自动探测不到，手动添加对应 `msg\file` 或 `FileStorage\File` 目录；
4. 企业微信缓存目录通常在 `Documents\WXWork\<账号>\Cache\File` 下，多账号可添加多条。

### C3. 企微 / 微信选了「移动」后，聊天里的文件消失了，怎么恢复

**先理解风险：** 微信 / 企微默认是「复制」。一旦改成「移动」，整理时会把原文件从接收目录移走，聊天记录里将无法再下载原文件。

**恢复途径：**

| 场景 | 恢复方式 |
| --- | --- |
| 最近一批整理，想整体回退 | 文件管家点「撤销」（`POST /fs/undo`）：移动的文件移回原目录，复制产生的副本删除；仅撤销最近一批 |
| 单个文件需要拿回聊天目录 | 先到课程归档目录找到该文件，手动复制回微信 / 企微接收目录；重名时系统自动加 `(2)` 序号，不会覆盖 |
| 确认是误判 | 见 D2「查重误判怎么恢复」 |

> 建议：试用阶段微信 / 企微保持「复制」；只有在明确不需要聊天记录内原文件时，才考虑改成「移动」。

### C4. 整理后课程归类不对 / 同名文件没有跳过

- 课程与类别按目录层级识别：一级为课程，二级为类别（`课件 / 作业 / 实验 / 资料`），其余按目录名；
- 同名且同大小的文件会跳过；同名不同内容不会覆盖、不会删除；
- 归类规则与课程别名在后端代码中固定，Beta 阶段不提供网页端自定义别名；如发现归类错误，先在「预览下一批」里核对，再决定是否正式整理。

## D. 查重与回收站

### D1. 查重误判了，怎么从回收站恢复

1. 文件管家回收站区（`#orgTrashList`）找到对应批次，点「恢复」；或调用 `POST /fs/trash/restore`，body `{"batch": "<批次号>"}`；
2. 恢复后文件回到原路径；若原路径已被占用，会自动改名为 `xxx (2).pdf`，不会覆盖现有文件；
3. 可在 `GET /fs/trash` 查看批次的文件数、大小、是否已部分恢复；
4. 回收站目录默认为 `C:\Users\DBY\Desktop\SIU回收站`，批次内 `manifest.json` 记录了每个文件的原路径与哈希，需要人工找回时可对照。

> 查重只在同一课程、同一类别内判重；跨课程内容相同不会被处理。0 字节、`~$` 临时文件、符号链接不参与查重。

### D2. 回收站会不会自动清空

- Beta 包内**没有**自动清空回收站的逻辑；批次与 `manifest.json` 会一直保留，直到你手动删除回收站目录。
- 回收站只存放查重移入的文件；整理归档产生的副本不在回收站，撤销走「撤销最近一批」。

## E. 进程、日志与守护

### E1. 怎么排查重复代理进程

1. 列出命令行包含 `siu_deepseek_proxy.py` 的进程：

   ```powershell
   Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe'" |
     Where-Object { $_.CommandLine -like '*siu_deepseek_proxy*' } |
     Select-Object ProcessId, CommandLine
   ```

2. 正常情况下同一端口应只有一个代理实例。代理互斥体 `Local\SIUProxyInstance_<PORT>` 会阻止同端口重复启动；若仍看到多个：
   - 先确认哪个进程在监听 8787：`Get-NetTCPConnection -LocalPort 8787`；
   - 不监听端口、已退出的残留进程可忽略；仍在运行的多余代理进程可结束；
   - 看门狗发现代理不健康会重启它；不要手动批量按名字杀进程；
   - 检查是否同时运行了 `启动SIU对话.bat`、看门狗手动重启与桌面版入口。

### E2. 日志位置一览

| 日志 / 数据 | 路径（项目根 `C:\Users\DBY\Desktop\SIU-lines\ui-prototype`） | 看什么 |
| --- | --- | --- |
| 看门狗与守护记录 | `watchdog.log` | 心跳、代理不健康、重启成功 / 失败 |
| 代理标准错误 | `proxy_stderr.log` | Python 异常栈、请求状态码 |
| 代理标准输出 | `proxy_stdout.log` | 启动与运行期标准输出 |
| 整理动作明细 | `siu_organize_log.jsonl` | 每行一条：时间、批次、动作、源、目标、大小、是否成功 |
| 最近一批整理 | `siu_organize_last.json` | 撤销依据 |
| 已见过文件 | `siu_organize_seen.json` | 去重与跳过判断依据 |
| 模型 / 推送设置 | `settings.json` | 提供商状态、推送开关与时间、日记提醒 |
| 推送排队 | `pushes_queue.json` | 待弹出的 Work / Life / 提醒条目 |
| 雨课堂缓存 | `siu_rain.json` | 登录态、课程与作业缓存 |

### E3. 看门狗历史上出现过重启失败，现在正常吗

- 2026-11-27 凌晨 00:27–00:59 期间，`watchdog.log` 记录了数次 `WARN proxy not healthy; restarting` 与 `ERROR proxy restart failed`；00:35 之后没有新的 ERROR，00:46 与 00:59 两次记录 `OK proxy restarted and healthy`，现已自愈。
- 若再次遇到代理长时间不健康：先看 `watchdog.log` 末尾是 WARN 还是 ERROR；再用 E1 的命令按进程命令行匹配 `siu_deepseek_proxy.py`，确认监听端口与存活进程；必要时手动重启代理或等看门狗下一轮检查。

### E4. 整理日志里出现自测路径记录是什么

- `siu_organize_log.jsonl` 中曾出现路径含 `siu_dedupe_e2e`、`siu_dedupe_r4`、`SIU回收站_selftest` 的 dedupe/restore 行，属查重端到端自测的临时演练记录。
- 这些残留记录已由主控清理，当前日志只保留真实批次；演练临时目录也已清理，**不影响任何真实课程文件**。
- 若以后在日志中再次看到这类路径，说明是自测未清理，可忽略。

### E5. 看门狗、自启、计划任务分别是什么

| 机制 | 作用 | 不要做的事 |
| --- | --- | --- |
| 看门狗 `siu_watchdog_daemon.ps1` | 周期检查代理，异常重启 | 不要手动改脚本内的端口或解释器路径 |
| Startup `SIU Watchdog.vbs` | 登录时静默拉起看门狗 | 不要删除后再重复添加自启项 |
| 计划任务 `\SIU Guard`（`siu_guard.ps1`） | 定时检查代理与看门狗存活 | 不要在任务计划程序里重复创建同名任务 |

## F. 打包版与功能边界

### F1. 打包版里哪些功能不可用

安装包 `SIU-Beta-20261127.zip` 明确排除了 `playwright`、`websockets`、`pypdf`、`certifi` 四个依赖：

| 被排除依赖 | 受影响能力 |
| --- | --- |
| playwright | 教务系统自动登录抓取（`/schedule/login`）不可用 |
| websockets | 依赖 WebSocket 的相关路径不可用 |
| pypdf | PDF 解析相关路径不可用 |
| certifi | 证书校验相关内置兜底不可用 |

打包版的代理程序是控制台子系统，由 `启动SIU.vbs` 以隐藏窗口、分离进程方式拉起，终端用户看不到黑窗；这不是 windowed 冻结模式。

### F2. 打包版安装 / 卸载要点

- 安装：解压后在解压目录执行 `pwsh -ExecutionPolicy Bypass -File .\install.ps1`；程序复制到 `%LOCALAPPDATA%\SIU`，配置从空模板生成，不携带密钥或聊天数据。
- 卸载：`pwsh -ExecutionPolicy Bypass -File "%LOCALAPPDATA%\SIU\install.ps1" -Uninstall`；先删快捷方式，再询问是否保留本地数据。
- 安装脚本会先检查 8787 是否被占用，被占用时给出提示。

## G. 同步与提醒

### G1. 雨课堂掉线、作业没更新

1. `GET /rain/login/status` 看 `logged_in`；`false` 则在页面重新扫码登录（`POST /rain/login`）；
2. `GET /rain/status` 看 `last_sync_at`、`syncing`、`error`；`syncing: true` 表示正在同步，稍等再刷新；
3. 手动触发一次 `POST /rain/sync`；
4. 同步设置可通过 `POST /rain/config` 调整启用与间隔分钟数。

### G2. 到点没有收到推送 / 日记提醒

1. 检查 `settings.json`：`pushes.work.enabled`、`pushes.life.enabled`、`diary_remind.enabled`；当前 Beta 包两类推送默认关闭；
2. 页面开着时，推送由前端轮询处理；页面关闭后才由后台队列补发；
3. `pushes_queue.json` 的 `items` 是排队条目，`last` 记录当天已推送的板块；
4. 无模型密钥时后台不会生成摘要推送。

## H. 何时需要反馈给开发者

反馈时请附上（**不要附密钥、Cookie、Token**）：

- 复现步骤与页面入口；
- `/health`、`/fs/status` 对应关键字段；
- `watchdog.log`、`proxy_stderr.log` 末尾 20 行；
- 涉及文件整理的，附 `siu_organize_log.jsonl` 相关批次条目（可隐去个人路径中的用户名）。

---

最后核对时间：2026-11-27
