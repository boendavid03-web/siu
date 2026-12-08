# SIU · System In You

> 一个本地优先（local-first）、模型可替换、由你自己掌控的个人 AI 助手。
> 目标不是再做一个"什么都能干"的 Agent，而是让 AI 慢慢理解你，并且**你能看见、能改、能带走**。

[![status](https://img.shields.io/badge/status-active-brightgreen)]() [![python](https://img.shields.io/badge/python-3.10%2B-blue)]() [![license](https://img.shields.io/badge/license-MIT-green)]()

---

## 这是什么，以及不是什么

**是**：一个跑在你自己电脑上的单人 AI 助手。它有长期记忆（SQLite + FTS5 全文检索）、用户画像、主动提问、16 型人格交互、课表/作业管理、课程文件自动整理、桌面托盘与定时推送。

**不是**：

- 不是通用任务执行型 Agent。没有浏览器自动化、没有任意 Shell、没有"帮我订机票"这类开放域执行。
- 不是多 Agent 系统。人格是**同一次生成内的分段输出**，不是并发多个 Agent。
- 不是云端服务。没有账号体系、没有遥测、没有自有服务器中转；所有数据留在本机。
- 不是开箱即用的成品。单用户 Windows 环境为主，macOS/Linux 未验证。

一句话定位：**带定时后台例程的个人 AI 助手，正在往"主动理解型个人 Agent"演进。**

---

## 2.3 新增：功能工坊（一句话建一个自己的功能）

2.3 让 SIU 不只是"理解你"，还能**按你的说法长出新功能**：

- **自然语言 → 模块**：一句话描述（"帮我管科研论文"），生成一份 manifest（存哪些字段、界面长什么样、能碰哪些数据），manifest 只是数据，系统不执行它；
- **两阶段安装**：预览先拿 `plan_token`，安装/升级必须带 token，防止模型直接改线上；
- **非破坏回滚**：回滚只把"模块长什么样"退回旧版本，已经录入的数据一条都不删；回滚视角下改记录也不会丢旧版本才有的字段；
- **历史不可变**：同一版本号不许存两份不同 manifest；回滚后再改功能会生成新版本号，旧版原样留在历史里；
- **权限最小化**：模块要读哪些记忆/画像必须显式声明，没声明就是只读；跨账号一律 404，不泄露存在性。

技术要点见 [docs/studio/CONTRACT.md](docs/studio/CONTRACT.md)（冻结契约）与 [docs/studio/API.md](docs/studio/API.md)（16 条 REST 路由）。

## 2.2.1 新增：隐私闭环、递归来源与可恢复保存

2.2.1 是对 2.2 的加固，不新增“更会聊天”的能力：

- **递归来源权限**：记忆带 `provenance`，派生记忆必须逐层检查父来源；任一父来源被禁用、删除、替代、类型不允许、敏感不允许或缺失，整条派生内容和引用它的画像都不再进入模型。循环引用与超过 8 层按 fail-closed 处理；
- **去重不降权**：同内容但不同敏感级别不再合并；同 `external_id` 重试幂等，并合并新增父来源，避免“重新生成 memory_id”绕过权限；
- **缺口生成前过滤**：认知缺口的记忆、画像、旧值摘要全部经过当前权限；证据失效的旧缺口在 UI 中标记为 blocked 并隐藏原文；
- **可恢复保存**：`answering` 超过 15 分钟自动回收；记忆/画像写入失败时不再返回 `saved=true`，问题保持可重试，错误可见；确认操作必须显式 `accept=true`；
- **预算**：模型调用在发网络请求前用 SQLite `BEGIN IMMEDIATE` 原子预占；失败调用也计入额度；`max_tokens` 真实传到请求；
- **低打扰默认**：`auto_analyze` 默认关闭；打开面板不会自动把个人上下文发给远程模型，必须显式点“让 SIU 现在更深入地理解我”或开启开关；
- **问题质量**：证据型缺口优先于空画像；真实 evidence_id + 完全编造内容会被词面支撑守卫拒绝（不是语义蕴含，仍有误拒/绕过可能）。

真实模型评测工具默认 dry-run，不会产生费用：`python tools/eval_real_model_2_2_1.py`。真实调用必须显式授权，见 [`docs/SIU_REAL_MODEL_EVALUATION_PLAN.md`](docs/SIU_REAL_MODEL_EVALUATION_PLAN.md)。

## 2.2 新增：主动理解，而不是更多问卷

2.2 把主动提问从「模板候选」升级为「证据支撑的主动理解」：

- **七类认知缺口**：missing / uncertain / stale / conflict / changing / unfinished / unexplored，来自真实记忆、画像、历史回答与纠正记录；
- **受控 LLM 问题生成**：只读 Context Core 已授权条目，输出必须通过 Schema、证据真实性、来源权限、主题、重复与冷却校验；模型失败自动降级规则；
- **结构化回答理解**：区分事实/偏好/临时状态/未确认推断，已确认事实不会被推断覆盖；支持 `auto_save=false`、`auto_extract=false`、保存前确认；
- **反馈学习**：有帮助/没必要/太频繁/已回答/理解有误/不再问；只调整候选优先级与冷却，不当成人格事实；
- **有限追问**：每次最多一层，拒绝即停，仍计入配额；
- **前端**：提问中心展示「为什么问 / 依据 / 模型还是规则 / 预期更新」；「AI 眼中的我」展示最近新增、待确认、纠正与还需了解。

合成评测 30 例的策略符合率 30/30，但这是**合成评测**，不代表真实用户体验；详见 [`docs/SIU_2_2_EVALUATION_REPORT.md`](docs/SIU_2_2_EVALUATION_REPORT.md)。

## 2.1 新增：用户控制权不再只是界面状态

| 你在界面做的操作 | 后端真实变化 |
|---|---|
| 禁止某条记忆参与对话 | `POST /memory/usage {enabled:false}` → 记忆仍 active、仍可查看，但检索/画像派生/出站请求都不再使用 |
| 恢复参与 | 同接口 `enabled:true`；不改 ID、创建时间，也不会把已删除记忆复活 |
| 否认一条画像 | `POST /profile/deny` → 写 `(dimension, key)` tombstone；重启、清缓存、换设备都不复活 |
| 禁止某类推断 | `POST /profile/suppress` → 该维度的自动推测停止，用户手填的保留 |
| 暂停/静音提问 | `/proactive/queue.pending` 与 `/proactive/next` 用同一套 `policy_status`，不会一个拦一个放 |
| 调隐私策略 | `POST /privacy/settings` 写 SQLite；`/health.runtime` 暴露 local/remote/unknown 与策略档位 |

机器可读接口契约见 [`docs/api_contract_2_1.json`](docs/api_contract_2_1.json)（契约测试会校验它和源码一致）。

测试（不碰真实实例，随机端口 + 临时目录 + 假模型）：

```bash
python -m unittest discover -s tests -p "test_*.py"
```

---

## 核心能力

| 能力 | 现状 | 说明 |
|---|---|---|
| 对话与多模型 | ✅ | OpenAI 兼容协议，可切 DeepSeek / 任意兼容端点 / 本地 Ollama |
| 长期记忆 | ✅ | 七类记忆、FTS5 中文检索、supersede 链、软删恢复、导出导入；**2.1 起"删除"与"禁止 AI 使用"分离** |
| 用户画像 | ✅ | 12 维度，带来源/置信度/更新时间；2.1 起否认与"禁止该类推断"由后端 tombstone 持久化 |
| 主动提问 | ✅ | 候选问题带 why 与预期更新；2.1 起 queue/next/通知共用同一策略，支持永久静音与解除；2.2 起支持证据缺口、受控 LLM 问题、结构化回答与反馈学习 |
| 隐私策略 | ✅ | 2.1 起后端持久化 allow_memory / 类型白名单 / 本地与远程敏感级别，清缓存不丢 |
| 人格交互 | ✅ | 16 型 MBTI + 5 个可配置维度，多人格同答（单次生成分段） |
| 课表与课程 | ✅ | 教务导入（中山大学一键 / 任意学校可见浏览器登录 / 截图 / ICS） |
| 课程文件整理 | ✅ | 按课程归档 + 判重 + 回收站 + 撤销，这是目前唯一真正动磁盘的闭环 |
| 桌面托盘与推送 | ✅ | Windows 托盘常驻、每日推送、点击回到应用 |
| 用户自定义功能 | 🚧 | 只有声明式模块草案，**尚未开放任意代码生成** |
| 多设备 | ⚠️ | PWA/Android 壳为实验性，未验证 |

完整能力矩阵与五态标注见 [`docs/SIU_ARCHITECTURE.md`](docs/SIU_ARCHITECTURE.md)。

---

## 架构（当前真实状态）

```mermaid
flowchart TB
    subgraph Client["本机客户端"]
        UI["单文件前端 SIU对话原型.html<br/>原生 JS，无框架"]
        TRAY["桌面壳 SIU桌面版.pyw<br/>纯标准库，Edge/可选 PySide6 降级"]
    end

    subgraph Server["本地进程 127.0.0.1:8787"]
        HTTP["http.server 单进程<br/>do_GET / do_POST"]
        CHAT["/chat 主链路<br/>prompt 拼接 + 工具循环（≤4 轮）"]
        TOOLS["只读工具<br/>list_local_dir / read_local_file"]
        BG["后台线程<br/>scheduler / dedupe / organizer / rain"]
        MARK["标记校验器<br/>[[SIU_*]] 白名单 + 结构校验"]
    end

    subgraph Data["本地数据"]
        STATE["user_states/siu_state_*.json"]
        MEM["user_memory/&lt;uid&gt;/memory.db<br/>SQLite + FTS5"]
        FILES["课程目录 / 回收站 / 日志"]
    end

    LLM["云端或本地模型<br/>OpenAI 兼容 API"]

    UI -->|HTTP + SSE| HTTP
    TRAY --> UI
    HTTP --> CHAT --> LLM
    CHAT --> TOOLS --> FILES
    HTTP --> BG
    HTTP --> MARK
    CHAT --> MEM
    BG --> STATE
    MEM --> CHAT
    STATE --> UI
```

要点：**模型不直接改状态**。它输出 `[[SIU_TASK]]`、`[[SIU_MEMORY]]` 这类标记，由后端校验器验证结构、前端确认后才写入。写文件走后端规则引擎，不交给模型。

---

## 快速开始

1. **获取**：打开 https://github.com/boendavid03-web/siu → `Code` → `Download ZIP`（推荐，包内已带 Python 运行时，无需安装 Python 或 Git）；或 `git clone https://github.com/boendavid03-web/siu.git`
2. **启动**：进入 `SIU-Windows` 目录，双击 `启动SIU对话.bat`（包内 Python 运行时，无需另装）；或在命令行执行 `python siu_deepseek_proxy.py`，浏览器打开 `http://127.0.0.1:8787/`
3. **首启**：按引导填写 DeepSeek API Key → 填写名字与身份 → 其余步骤可跳过

> 没有 API Key 时：双击 演示模式.bat 可直接看完整界面与合成数据（角标标注"演示模式 · 合成数据"）。

### 桌面托盘（进 zip，装一次即可）

桌面壳是**打进发布包**的可选增强：`SIU-Windows.zip` 里已经带 `SIU桌面版.pyw`、`启动SIU桌面版.vbs`、`安装桌面壳.bat`。

- **要托盘常驻的桌面窗口**：先双击 `安装桌面壳.bat`（需要联网，会在程序目录建 `desktop_venv` 并安装 PySide6），看到 `[SIU] PySide6 x.y.z 已就绪` 后，再双击 `启动SIU桌面版.vbs`。
- **不想装**：直接双击 `启动SIU对话.bat` 用浏览器；或者双击 `启动SIU桌面版.vbs`——检测到没有 PySide6 时会**自动改用浏览器窗口打开**，并在页面底部显示一条说明条（写清楚缺什么、怎么装），不会出现“双击没反应”。
- 关闭窗口 = 收进系统托盘、后台继续跑；要真正退出请用托盘菜单 `退出 SIU（停止后台）`。
- 桌面壳日志：`%TEMP%\siu_desktop.log`（启动参数、端口、异常栈；不含 Key）。

> 口径说明：上面说的 zip 指**仓库内随 main 构建的包**。`v1.0` 那次发布的旧包构建于本次改动之前，里面还没有 `安装桌面壳.bat`；用旧包又想要托盘桌面窗口时，在解压目录里执行两行即可：
> `python -m venv desktop_venv` 然后 `desktop_venv\Scripts\python.exe -m pip install PySide6`，之后双击 `启动SIU桌面版.vbs` 就会优先用这个环境。

### 可选依赖（不装不影响主流程）

- `playwright`：用于"任意学校可见浏览器登录导入课表"；不装则只用截图 / ICS / URL 导入。
- `pywebview` / `PySide6`：桌面壳的窗口后端；缺失时自动降级到 Edge 应用窗口或系统默认浏览器（并给出说明条）。

### 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `SIU_PROXY_PORT` | `8787` | 本地端口 |
| `SIU_SINGLE_USER` | `1` | 单用户模式：跳过登录/注册/邀请码；设 `0` 恢复多账号 |
| `SIU_DEMO` | — | `1` = 演示模式：本地假模型 + 临时数据目录 + 界面角标，不读写真实 state |
| `SIU_ALPHA_DIR` | 程序目录下 `alpha_demo/` | Alpha 演示数据目录（待办/人格演示数据写入位置） |
| `SIU_OWNER_ID` | 自动推断 | 单用户模式下指定 owner 账号 |
| `SIU_LLM_PROVIDER` | `deepseek` | 模型供应商 |
| `SIU_LLM_BASE_URL` | — | 自定义 OpenAI 兼容端点 |
| `SIU_LLM_MODEL` | — | 模型名 |
| `SIU_LLM_API_KEY` / `DEEPSEEK_API_KEY` | — | 密钥；也可在设置页填写（本地保存） |

---

## 数据与隐私

所有数据都在项目目录内，**没有一个字节经 SIU 自有服务器**：

```
user_states/siu_state_<uid>.json    # 任务、日记、习惯、设置
user_memory/<uid>/memory.db         # 记忆库（SQLite + FTS5）
settings.json                       # 模型配置（含密钥，勿提交）
pushes_queue.json                   # 推送队列
```

- 只有对话内容会发给**你自己配置的模型端点**；记忆按相关度挑选后随对话发送，不整库上传。
- 单用户模式下 `127.0.0.1:8787` **没有鉴权**，本机任何进程都能读写。**不要把它暴露到局域网或公网。**
- 想恢复多账号隔离：`SIU_SINGLE_USER=0`。
- 仓库里不含任何用户数据；`.gitignore` 已挡住状态、账号、邀请码、日志、Cookie、密钥。

详见 [`docs/SIU_SECURITY_AND_PRIVACY.md`](docs/SIU_SECURITY_AND_PRIVACY.md) 与 [`docs/SIU_SINGLE_USER_MODE.md`](docs/SIU_SINGLE_USER_MODE.md)。

---

## 测试

```bash
python -m unittest discover -s tests -v
```

当前基线：**370 项 Python 单元/HTTP 测试通过**（2.3.1 本地验证，含 Studio 校验/存储/版本/权限/路由/LLM 接线），另有 Chromium E2E：功能工坊主闭环 **57 条断言全过**（含跨账号隔离 10 条）、2.1 回归 26 条、2.2 回归 8 条。测试全部使用临时目录与合成数据，不触碰真实状态与真实模型。

---

## 文档

| 文档 | 内容 |
|---|---|
| [SIU_ARCHITECTURE.md](docs/SIU_ARCHITECTURE.md) | 当前架构、模块职责、能力边界 |
| [SIU_MEMORY_DESIGN.md](docs/SIU_MEMORY_DESIGN.md) | 记忆 schema、检索、冲突与衰减 |
| [SIU_USER_MODEL_DESIGN.md](docs/SIU_USER_MODEL_DESIGN.md) | 用户画像维度与置信度 |
| [SIU_PROACTIVE_ENGINE_DESIGN.md](docs/SIU_PROACTIVE_ENGINE_DESIGN.md) | 主动提问的评分与打扰控制 |
| [SIU_CUSTOM_MODULE_DESIGN.md](docs/SIU_CUSTOM_MODULE_DESIGN.md) | 自定义模块（规划态） |
| [SIU_API_CONTRACT_2.md](docs/SIU_API_CONTRACT_2.md) | HTTP 接口契约 |
| [SIU_SECURITY_AND_PRIVACY.md](docs/SIU_SECURITY_AND_PRIVACY.md) | 权限模型与已知风险 |
| [SIU_2_ROADMAP.md](docs/SIU_2_ROADMAP.md) | 分阶段路线与验收标准 |
| [CHANGELOG.md](CHANGELOG.md) | 变更记录 |

---

## 已知限制（不藏着）

1. 单文件后端与单文件前端，尚未完成模块化拆分；改动集中在两个大文件里。
2. 主动行为目前是**定时触发**，不是模型自主决定何时开口。
3. 16 人格差异体现在语气与结构，分析骨架收敛；MBTI 是交互风格标签，不是科学人格诊断。
4. 自定义功能模块**未实现**任意代码生成，只有声明式草案。
5. 教务一键登录只适配中山大学统一认证；其他学校走可见浏览器 / 截图 / ICS。
6. 仅在 Windows + Python 3.10 环境实测；macOS/Linux 未验证。

---

## License

MIT，见 [LICENSE](LICENSE)。
