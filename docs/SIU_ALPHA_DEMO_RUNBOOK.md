# SIU Alpha 演示手册（23:00 现场版）

> 适用分支：`feature/alpha-demo`（= Alpha 集成分支 + Studio 2.3.1 集成分支合并）
> 硬约束：**不要动 127.0.0.1:8787**（那是长跑真实实例）。演示一律用隔离端口 + 临时目录。

## 0. 三分钟自检（上台前跑）

```powershell
cd C:\Users\DBY\Desktop\SIU-lines\wt-demo
C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe -m unittest discover -s tests -p "test_*.py"
C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe tests\e2e\e2e_2_3.py
C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe tests\e2e\e2e_alpha_panel.py
```

期望：单测 `OK`（419 条）；两份 E2E 的 `== SUMMARY ==` 都是 `fail=0`。
两份 E2E 都会自己起隔离实例、自己开 Chromium、跑完自己关，**不需要你提前开服务**。

## 1. 演示形态选择

| 场景 | 用什么 | 说明 |
|---|---|---|
| 只演功能闭环 B（Studio） | `python tests\e2e\e2e_2_3.py` | 真实 Chromium 点击 + 真实 SQLite，全程 57 条断言 |
| 只演交互+执行闭环 C（Alpha） | `python tests\e2e\e2e_alpha_panel.py` | 浮球面板真实点击，17 条断言 |
| 要自己手动点（临时起实例） | 见第 2 节 | 隔离端口，不碰 8787 |

## 2. 手动起一个隔离演示实例

```powershell
cd C:\Users\DBY\Desktop\SIU-lines\wt-demo
$env:SIU_PROXY_PORT = "8899"
$env:SIU_SINGLE_USER = "1"
$env:SIU_ALPHA_DIR = "$env:TEMP\siu_demo_alpha"
C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe siu_deepseek_proxy.py
```

浏览器打开 `http://127.0.0.1:8899/`（单用户模式直接进主界面，不需要登录）。

## 3. 闭环 B：功能工坊（一句话建模块 → … → 回滚数据不丢）

页面里找到功能工坊入口，按下面顺序点（每步都能看到落库结果）：

1. 输入一句话：「做一个科研论文管理模块，字段：标题、期刊/会议、状态、投稿日期、笔记」→ 预览出字段表。
2. 点安装 → 模块出现在工作区。
3. 录两条记录（Test Paper A / B）。
4. 再说一句自然语言改：「加一个链接字段」→ 预览 → 升级到 0.1.2（旧记录不丢）。
5. 录第三条带链接的记录。
6. 回滚到 0.1.0（链接字段从表单消失，但第三条记录的链接值留在库里）。
7. 再升级回 0.1.2 → 链接重新出现，且旧值还在。

## 4. 闭环 C：多人格 + Agent 执行

1. 页面右下角点 **Alpha** 浮球（`#siuAlphaFab`）。
2. 「多人格」页：点 2 个角色 → 输入「这周该先做哪件事？」→ 出两段口吻不同的回答 + 一段综合。
3. 切「执行」页：点「让 Agent 看一遍」→ 它读待办、给方案（列出真实待办标题）。
4. 点「确认写入待办」→ 按钮变「已写入 ✓」，`alpha_demo/todos.json` 真的多一条。

> 假模型：回答由本机 `siu_agent/demo_llm.py` 按人格名生成，不联网、不花钱；响应里 `manifest_by=demo` 标明。

## 5. 讲清楚「哪些是真、哪些还没接」

- **真**：Studio 全链路（SQLite 落库、版本快照不可变、回滚保字段、跨账号隔离）；Alpha 的 HTTP 入口、人格引擎、工具执行与确认闸门、审计字段。
- **假**：模型回答是本地假模型；工具只有 `read_todos` / `write_todo` 两只；课表等其它只读工具、记忆/画像注入多人格、审计 JSONL 落盘、429 限流都还没接（见 `docs/SIU_ALPHA_SPRINT.md` 的「未实现」列）。

## 6. 出问题时的兜底

- 浏览器起不来：直接打 API 演示（同样能看到真实落库）：
  ```powershell
  curl.exe -s -X POST http://127.0.0.1:8899/alpha/runtime/run -H "Content-Type: application/json" -d "{\"task\":\"看看这周的待办\"}"
  ```
- 端口被占：换 `SIU_PROXY_PORT`；确认没有连到 8787。
- 现场别跑 `privacy_scan --strict`：本机工作区有未跟踪备份文件会刷出大量噪声，扫描口径以干净 clone 为准。
