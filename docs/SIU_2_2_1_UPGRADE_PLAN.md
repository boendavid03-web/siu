# SIU 2.2.1 真实实例升级方案（待用户确认执行）

> 本文件只记录准备结果和升级步骤。真实实例 `127.0.0.1:8787` 本轮**未停止、未替换、未迁移**。

## 1. 当前真实实例识别（只读）

| 项目 | 实测值 |
|---|---|
| 监听 | `127.0.0.1:8787`，PID `7824` |
| 启动方式 | `python.exe C:\Users\DBY\Desktop\SIU-lines\ui-prototype\siu_deepseek_proxy.py` |
| 进程启动时间 | 2026-12-03 21:41:18 |
| 代码目录 | `C:\Users\DBY\Desktop\SIU-lines\ui-prototype` |
| Git 分支 / HEAD | `feature/siu-2.1-context-core` / `bd9da6dcbeabc306b1e4fe0574c8978e3927365f` |
| 版本判断 | 2.1 后期代码，**不是 2.2 / 2.2.1** |
| 模型配置 | `deepseek-flash`，`https://api.deepseek.com`，key 已配置；未读取或输出密钥 |
| 桌面进程 | `pythonw.exe` PID `55592`，托盘/桌面壳 |
| 守护 | 计划任务 `SIU Guard`（Ready），入口 `siu_watchdog_hidden.vbs` → `siu_watchdog.ps1` |
| 桌面框架 | `SIU桌面版.pyw`：pywebview → PySide6 QtWebEngine → Edge `--app` 逐级降级 |
| GUI 依赖 | PySide6 `6.11.2` 已安装；pywebview **未安装**，实际会走 PySide6 |
| 开机入口 | `启动SIU后台.vbs` 以 `--tray` 启动 |

## 2. 用户数据

- 记忆库：`user_memory\u_85882a906e1adba4\memory.db`，另有 `-wal` 约 408 KB、`-shm`。
- 状态：`siu_state.json`（约 124 KB）、`user_states\siu_state_u_85882a906e1adba4.json`（约 137 KB）。
- 其他：`siu_invites.json`、`siu_auth.json`、`personas.json`、`siu_rain.json`、`siu_organize*.json`。
- 旧库表：`memories`、`memory_history`、`profile_entries`、`proactive_questions`、`proactive_settings` 等；无 2.2 的 `understanding_*` 表。

## 3. 已完成的准备（实测）

### 3.1 一致性备份

- 目录：`C:\Users\DBY\Desktop\SIU-lines\upgrade_backups\2.2.1-prep-20261204-093702`
- 方法：SQLite Backup API，源库以 `mode=ro` 只读打开；JSON 逐个复制；生成 `MANIFEST.json`（12 个文件，含 SHA-256）。
- 备份库校验：`PRAGMA integrity_check=ok`；`memories=4`，`proactive_questions=9`。
- 备份未写入仓库，未包含在公开仓库；未打印任何密钥。

### 3.2 迁移 dry-run

在备份副本上实例化 2.2.1 `UnderstandingService`，不连接真实库：

- 新建 `understanding_settings`、`understanding_llm_calls`、`understanding_runs`、`understanding_gaps`、`understanding_feedback`；
- 旧数据保留：`proactive_questions=9`，`memories=4`；
- `PRAGMA integrity_check=ok`；
- 新设置 `auto_analyze=False`，符合默认低打扰。

### 3.3 新版本隔离启动

- 目录：`C:\Users\DBY\Desktop\SIU-lines\upgrade_backups\isolated-2.2.1-run`
- 方式：复制 2.2.1 代码与本轮备份库，端口 `8899`，独立数据目录。
- 结果：`/health` 200；`/` 200（621,671 bytes）；`/manifest.webmanifest` 200（857 bytes）；日志 `SIU 对话代理已启动: http://127.0.0.1:8899`。
- 未调用真实模型：页面加载未触发 UnderstandingService；未产生模型请求。
- 已停止隔离进程，`8899` 已释放；`8787` 仍在运行。

## 4. 尚未验证

- 真实实例停止/替换/迁移未执行；
- PWA 旧缓存升级后的离线壳行为未在真实浏览器验证；当前 `sw.js` 仍为 `siu-pwa-v1.0.4-u`，未为 2.2.1 提升缓存版本（HTML 导航是 network-first，在线首开可取到新页面，但离线壳可能仍旧）；
- PySide6 桌面窗口实际打开、托盘交互未在新版本上跑；
- 回滚脚本只做了静态准备，未对真实实例实跑。

## 5. 升级步骤（需用户明确确认）

建议在用户不使用 SIU 的时间窗执行，执行前再次确认备份目录存在且 `integrity_check=ok`。

1. **暂停守护与入口**
   - 设置 `siu_background.off`，避免 watchdog 立刻拉起；
   - 退出桌面/托盘进程；
   - 停止 `siu_deepseek_proxy.py`（PID 7824）；
   - 确认 `8787` 无监听。
2. **保留旧版本**
   - 记录 `git -C C:\Users\DBY\Desktop\SIU-lines\ui-prototype rev-parse HEAD` = `bd9da6d`；
   - 不删除旧目录，不删除旧 `memory.db`。
3. **部署 2.2.1 代码**
   - 将已验证的 2.2.1 代码复制到新目录或覆盖旧目录的代码文件；
   - **排除** `user_memory\`、`user_states\`、`siu_state.json`、`siu_auth.json`、`siu_invites.json`、`personas.json`、`siu_rain.json`、`siu_organize*.json`、`*.log`、`siu_background.off`。
4. **迁移**
   - 首次启动会 `CREATE TABLE IF NOT EXISTS` 建 `understanding_*` 表，并对旧表做 `ALTER TABLE`；
   - 启动后检查 `/health`、`/`、`/manifest.webmanifest`；
   - 检查 `PRAGMA integrity_check` 与旧数据条数。
5. **升级后验收**
   - 打开面板时不自动调用模型（`auto_analyze=False`）；
   - 显式点击分析才允许调用；
   - 主动问题、记忆、画像页面可读；
   - PWA 强制刷新一次，确认新前端；桌面端能开窗、托盘可用；
   - 观察 10 分钟，确认无异常模型调用、无重复问题。
6. **回滚**
   - 停止新版本与守护；
   - 将当前 `memory.db`、`-wal`、`-shm` 移到隔离目录；
   - 从备份目录恢复 `memory.db` 与 JSON；
   - 代码回到 `bd9da6d`；
   - 启动并检查 `/health` 与旧数据条数；
   - 恢复 `siu_background.off` 与 `SIU Guard` 原状态。

## 6. 升级确认入口

用户确认以下全部条件后，才可执行：

- 确认时间窗与可接受的中断时长；
- 确认使用本轮备份目录；
- 确认允许停止/重启 `8787` 与 `SIU Guard`；
- 确认不调用付费真实模型，或单独授权评测预算。
