# SIU Beta · 快速上手

> 适用对象：第一次拿到 SIU Beta 的试用者。本文只写本机实际可用的内容；尚未落地或本轮未复测的部分会明确标注，不做承诺。
>
> 最后核对时间：2026-11-27。核对方式：读取项目内真实文件 + 实测本机 `127.0.0.1:8787` 接口返回。

## 0. 环境前提

SIU 有两种分发形态，按你拿到的方式选择：

| 形态 | 适用场景 | 是否需要 Python |
| --- | --- | --- |
| 绿色 / 开发环境形态 | 本机已装有 Python 3.10 的机器，直接运行项目目录内启动器 | 需要 Python 3.10 |
| 打包安装包（zip） | 发给试用者的一键包，解压后脚本安装、快捷方式启动 | 不需要 Python，包内自带冻结程序 |

通用前提：

| 项目 | 要求 / 现状 | 备注 |
| --- | --- | --- |
| 操作系统 | Windows 10 / 11（64 位） | 本 Beta 不含 macOS、Linux、移动端安装包 |
| 模型服务 | 自备一家兼容 OpenAI 接口的模型服务密钥（DeepSeek / OpenAI / Kimi / 智谱 / SiliconFlow / OpenRouter / Ollama / 自定义） | 密钥只保存在本机，不上传、不回显 |
| 网络 | 与所选模型服务之间能正常访问；本机回环 `127.0.0.1:8787` 不对外暴露 | 雨课堂同步需能访问雨课堂站点 |

## 1. 项目文件与打包产物

开发环境项目根目录：`C:\Users\DBY\Desktop\SIU-lines\ui-prototype`

| 文件 / 目录 | 作用 |
| --- | --- |
| `SIU桌面版.pyw` | 桌面版主启动逻辑（`pythonw` 运行，无控制台） |
| `启动SIU桌面版.vbs` | 静默入口，由 wscript 拉起 `.pyw` |
| 桌面快捷方式 `SIU 桌面版.lnk` | 指向 `wscript.exe` + vbs 绝对路径 |
| `siu_deepseek_proxy.py` | 本地代理：对话转发、文件整理、查重/回收站、雨课堂、推送调度 |
| `SIU对话原型.html` | 前端页面（由代理 `GET /` 直接读盘返回，可热更新） |
| `siu_organize.json` | 文件管家配置（来源目录、课程、处理方式、查重开关等） |
| `settings.json` | 模型提供商/密钥状态、每日推送与日记提醒设置 |
| `packaging\SIU-Beta-20261127.zip` | 可分发安装包，约 9.12 MB（9,568,031 字节） |

## 2. 启动 SIU

### 路径 A：本机开发环境（已装 Python 3.10）

| 操作 | 成功时看到 | 失败时先查 |
| --- | --- | --- |
| 双击桌面的 **「SIU 桌面版」** 快捷方式（等价于双击目录内 `启动SIU桌面版.vbs`） | 不出现黑色命令行窗口；稍候弹出标题为 **SIU** 的独立窗口（约 1280×860），页面加载本地服务 | 1. 代理是否在跑：浏览器访问 `http://127.0.0.1:8787/health`；2. 看 `proxy_stderr.log`；3. 见《常见问题》「桌面版打不开」 |

### 路径 B：拿到 zip 安装包的试用者

1. **解压**：把 `SIU-Beta-20261127.zip` 解压到任意目录（路径建议不含特殊字符）。
2. **安装**：在解压目录里打开 PowerShell（或终端），执行：

   ```powershell
   pwsh -ExecutionPolicy Bypass -File .\install.ps1
   ```

   脚本会把程序复制到 `%LOCALAPPDATA%\SIU`，首次运行从模板生成空 `settings.json` / `siu_organize.json`（不携带密钥或聊天数据），并在桌面、开始菜单创建快捷方式；开机自启仅在你确认后才创建。
3. **启动**：双击桌面「SIU 桌面版」；首次启动先探测本地代理，未就绪则在后台拉起，再打开窗口。包内另附 `README-BETA.md` 与 `PACKAGE-MANIFEST.txt`。
4. **卸载**（如需）：

   ```powershell
   pwsh -ExecutionPolicy Bypass -File "%LOCALAPPDATA%\SIU\install.ps1" -Uninstall
   ```

### 启动器的实际流程（代码一致）

1. 先访问 `http://127.0.0.1:8787/health`，1.5 秒超时，最多重试 3 次；
2. 健康 → 直接开窗；不健康 → 拿命名 Mutex 防重复，仍不健康时两级兜底拉起代理：
   - 第一阶段：`pythonw.exe`（隐藏窗口、分离进程），最多等 **10 秒**；
   - 第二阶段：若仍不健康，只结束自己刚拉起并记录的子进程（不按名字批量杀），改用同目录 `python.exe` + 隐藏窗口再拉一次，最多等 **15 秒**；
   - 两次都失败弹原生错误提示后退出（提示可双击 `启动SIU对话.bat` 或等 watchdog 重启）；
3. 开窗后端按顺序降级：pywebview → PySide6 QtWebEngine → Edge `--app` 窗口；
4. 关闭窗口不会杀掉后台代理；重复双击只开窗，不会重复拉起代理。

> 本机实测：`pywebview` 未安装，`PySide6` 已安装，因此开发机实际走 PySide6 后端；若 PySide6 也不可用，会再降级到 Edge 应用窗口。

### 代理单实例约束

- 代理启动时按端口占用命名互斥体 `Local\SIUProxyInstance_<PORT>`：同一端口已有实例在跑时，新实例直接以退出码 0 退出（写一行「已有实例在运行，退出」到 stderr）。
- 不同端口可以并存：例如 8787 与 8799 可同时各跑一个实例。
- 当前 8787 为单实例，实测健康。

## 3. 确认本地代理健康

浏览器（或桌面版窗口内）访问：

```
http://127.0.0.1:8787/health
```

应返回 JSON，关键字段：

| 字段 | 含义 | 实测当前值 |
| --- | --- | --- |
| `ok` | 代理是否正常 | `true` |
| `model` | 当前模型名 | `deepseek-flash` |
| `provider_label` | 提供商名称 | `DeepSeek` |
| `key_configured` | 是否已配置密钥 | `true` |
| `vision` | 是否支持图片输入 | `true` |

## 4. 配置模型连接

| 操作 | 说明 |
| --- | --- |
| 在页面打开「AI 连接 / 模型设置」弹窗 | 入口会读取本机现有配置并回填 |
| 选择提供商 | 支持 DeepSeek、OpenAI、Kimi、智谱 GLM、SiliconFlow、OpenRouter、Ollama 本地、自定义（OpenAI 兼容） |
| 填写 Base URL、模型名 | 自定义提供商两项都必填；预置提供商可带默认值 |
| 填写密钥 | 留空则保持原密钥不变；保存时只写本机 `settings.json`，接口与页面都不会回显密钥 |
| 点「测试连接」 | 走 `POST /config/test`；成功提示「已连接 · 模型名 · 延迟 ms」，失败显示错误原因 |
| 保存 | 走 `POST /config`；成功后弹窗关闭并提示已连接 |

## 5. 打开文件管家，完成首次整理

| 操作 | 看到什么 | 说明 |
| --- | --- | --- |
| 进入「文件管家」页 | 最近整理结果、收件箱、微信/企微目录状态、查重面板、回收站列表 | 状态来自 `GET /fs/status` |
| 检查来源目录 | `wechat.roots` / `wecom.roots` 是已启用目录，`found` 是后端实际扫到的目录 | 找不到目录时，在设置里用「＋ 添加文件夹」选择，走 `POST /fs/pick` |
| 点「预览下一批」 | 列出本次将要复制/移动的文件（课程 / 类别 / 动作），确认前不落盘 | 走 `GET /fs/plan` |
| 确认后点「立即整理」 | 返回移动数、复制数、错误数；结果写入 `siu_organize_log.jsonl` | 走 `POST /fs/run`；也可等待后台按周期自动跑（当前周期 15 分钟） |
| 出错可撤销 | 最近一批可通过「撤销」回退：复制产生的副本被删除；移动回去的文件移回原目录（重名自动加序号） | 走 `POST /fs/undo`，仅撤销最近一批 |

支持归档的文件类型：`pdf / ppt / pptx / doc / docx / xls / xlsx / zip`。
类别目录：`课件 / 作业 / 实验 / 资料`；不在这四类里的按目录名本身归类，直接放在课程根下的文件类别记为「根目录」。

## 6. 查重与回收站恢复

| 步骤 | 操作 | 说明 |
| --- | --- | --- |
| 1 预览 | 文件管家查重面板点 **「预览重复」** | 走 `GET /fs/dedupe/scan`；只读，不改动任何文件。先按文件大小分组，大小相同且 ≥2 个才算 SHA-256 内容哈希 |
| 2 确认 | 有重复时，**「确认移入回收站」** 按钮才可用；点击后提交 `{"confirm": true}` | 走 `POST /fs/dedupe/apply`；未确认直接调用会返回 400 |
| 3 恢复 | 回收站区列出批次，每批有「恢复」按钮 | 走 `POST /fs/trash/restore`；文件回到原路径，原路径被占用时自动改名为 `xxx (2).pdf` |

查重范围与边界：只在课程根目录（当前 `C:\Users\DBY\Desktop\大三上`）内、同一课程同一类别中判重；跨课程内容相同不处理；**绝不读取、移动或删除微信 / 企业微信源目录里的文件**。

## 7. 自检：三分钟内确认各模块活着

| 检查项 | 怎么查 | 正常表现 |
| --- | --- | --- |
| 代理健康 | 访问 `http://127.0.0.1:8787/health` | `ok: true` |
| 文件管家状态 | 访问 `http://127.0.0.1:8787/fs/status` | `target_ok: true`，含 `actions` / `dedupe` / `trash_dir` |
| 查重预览 | 访问 `http://127.0.0.1:8787/fs/dedupe/scan` | `ok: true`，`stats` 含 files / hashed / groups / dups / reclaim_bytes，`errors` 为空数组 |
| 回收站列表 | 访问 `http://127.0.0.1:8787/fs/trash` | `ok: true`，`batches` 为批次数组（空时为 `[]`） |
| 看门狗 | 查看项目根 `watchdog.log` | 周期性出现 `OK proxy healthy`；代理异常时会有 `WARN proxy not healthy; restarting` 与重启成功记录 |
| 雨课堂 | 访问 `http://127.0.0.1:8787/rain/login/status` | `logged_in: true` 为已登录；`status` 为当前二维码/同步状态 |

## 8. 文件与数据位置一览

| 内容 | 路径 |
| --- | --- |
| 开发项目根 | `C:\Users\DBY\Desktop\SIU-lines\ui-prototype` |
| 打包安装目录（zip 安装后） | `%LOCALAPPDATA%\SIU`（程序在 `app` / `web`，配置在程序旁） |
| 课程归档根 | `C:\Users\DBY\Desktop\大三上`（配置项 `target_root`） |
| 回收站默认位置 | `C:\Users\DBY\Desktop\SIU回收站`（配置项 `trash_dir` 为空时的默认值） |
| 收件箱 | 配置项 `inbox`，当前为 `C:\Users\DBY\Desktop\SIU收件箱` |
| 整理日志 | `siu_organize_log.jsonl`（每行一条 JSON：时间、批次、动作、源、目标、大小、是否成功） |
| 最近一批整理 | `siu_organize_last.json`（撤销依据） |
| 已见过文件清单 | `siu_organize_seen.json` |
| 代理标准错误输出 | `proxy_stderr.log`；标准输出 `proxy_stdout.log` |

## 9. 下一步建议

1. 先用「预览下一批」看一遍将要归档的文件，确认课程归类无误再正式整理；
2. 微信 / 企业微信默认 **复制**（保留聊天里的原文件）；除非你清楚风险，不要改成 **移动**；
3. 第一次正式整理后，跑一次「预览重复」熟悉查重与回收站恢复流程；
4. 详细能力与边界见《SIU-Beta-功能说明》；出问题先翻《SIU-Beta-常见问题》。

---

最后核对时间：2026-11-27
