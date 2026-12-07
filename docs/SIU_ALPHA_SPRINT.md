# SIU Alpha 冲刺看板（唯一真相源）

- 建立：2026-12-07
- 窗口：Day1 今晚（收口 Studio P0 + 定契约）→ Day5 冻结（只修发布阻塞 + 演示验收）
- 口径：**「已实现」= 仓库里有代码且有能跑起来的测试/脚本；「开发中」= 本次窗口内正在动；「未实现」= 只有文档或演示假数据。不许把没接线的写成已实现。**
- 验收锚点：三条演示闭环 A 认知 / B 功能 / C 交互+执行（见文末）。

| # | 维度 | 负责线 | 已实现 | 开发中 | 阻塞 | 是否进 Alpha | 测试状态 |
|---|---|---|---|---|---|---|---|
| 1 | 对话与多人格（Persona 12 类型 × 7 场景） | alpha-persona | Day2 已落地：`PersonaEngine.list_personas()` 读 16 人格、`respond_multi()` 逐人格拼风格 prompt → 逐次调用 → ≥2 段成功后综合；`alpha_ui/persona.js`；`test_persona_engine.py` 7 条 | 记忆/画像注入未接（`used_memory_ids` 恒空）；超时/限流仅字段占位 | 无 | 是 | `test_persona_engine` 7 条 + `test_alpha_routes` 里 4 条 HTTP 联调 ✅ |
| 2 | 长期记忆（写入/召回/去重/来源） | alpha-proactive | `siu_memory/` 完整（`test_memory_engine`、`test_memory_api`、`test_memory_usage`、`test_memory_migration`） | 无 | 无 | 是 | 已进 347 基线 ✅ |
| 3 | 用户画像 12 维（含来源与置信度） | alpha-proactive | `siu_user_model.py` + `siu_understanding/`；`test_profile_model`、`test_profile_api`、`test_profile_deny`、`test_understanding_core` | 画像纠偏入口的 UI 打磨 | 无 | 是 | 已进 347 基线 ✅ |
| 4 | 主动服务（缺口发现→主动提问→反馈→策略） | alpha-proactive | 2.2 主动理解：缺口排序、问题生成、反馈影响策略、来源可解释；`test_understanding_2_2_1`、`test_proactive_engine`、`test_proactive_policy` | Alpha 里把节奏改成"每天 N 条以内"的策略参数 | 无 | 是 | 已进 347 基线 + `e2e_2_2.py` 8/8 ✅ |
| 5 | 上下文融合（记忆/画像注入对话） | alpha-agent-runtime | `siu_context/`（`test_context_core`）、隐私闸门 `siu_privacy.py`（`test_privacy_gateway`） | 多人格并行时的上下文隔离（待 Runtime 契约） | 无 | 是 | 已进 347 基线 ✅ |
| 6 | 功能工坊 Studio（一句话建模块→预览→安装→增删改） | alpha-studio | 2.3：`siu_studio/` 16 条路由 + 三文件前端 + 5 模板；`test_studio_*` 9 个文件 | P0 收口修 4 个缺陷（隐私扫描、回滚丢字段、SW 缓存、版本不可变） | CI 隐私扫描（今晚修） | 是 | 347 里 Studio 子集 149 条；`e2e_2_3.py` 44 条 ✅ |
| 7 | 版本与回滚（不可变快照 / 非破坏回滚） | alpha-studio | 版本快照、非破坏回滚（记录不删）、`test_studio_versions` 6 条 | 改不可变快照 + 同版本禁重写 + 回滚后新增版本不覆盖旧号 | 无 | 是 | 修完随 `test_studio_versions` 结算 |
| 8 | 权限与隐私（声明/隔离/隐私扫描/无私人信息入 prompt） | alpha-integration | Studio `permissions.py`（只读 403、跨账号 404）、`siu_privacy_settings`、CI `privacy_scan --strict`、`test_phase0_security` | 把"默认不带私人上下文"写成 Runtime 契约条款 | 无 | 是 | 347 基线 + `--isolation` 10/10 ✅ |
| 9 | Agent Runtime 工具执行（读课表/待办→计划→确认后写入） | alpha-agent-runtime | Day2 已落地：`ToolRegistry` / `RuntimeEngine`（plan / dispatch / run_many / propose / 审计 / 幂等 / 超时 / 输出截断）；工具 `read_todos`（只读）+ `write_todo`（写，必须 `confirmation_id`，否则 403 不落盘）；`alpha_ui/runtime.js`；`test_runtime_engine.py` 10 条 | 课表/记忆/目标/文件/Studio 记录等只读工具；多人格并行调度；确认状态机持久化；审计 JSONL 落盘 | 无 | 是 | `test_runtime_engine` 10 条 + `test_alpha_routes` 里 4 条 HTTP 联调 + 浏览器 E2E 5 条 ✅ |
| 10 | 推送与通知（本机托盘 / 待办提醒） | alpha-product | 后端 `/push/queue` + 托盘只读通道（`_tray_mode` 三重条件）、`tests/push_title_check.py` | 与企业微信/系统通知的正式接线 | 无 | 是 | 脚本级可跑，未纳入 unittest 基线 |
| 11 | 交付形态（PWA + 桌面壳 + Android 骨架） | alpha-product | `sw.js` + `manifest.webmanifest` + `icons/`；`SIU桌面版.pyw`（pywebview）；`android/` + `capacitor-www/` 骨架 | SW 私有接口改 network-only（今晚）；安装包与首启引导（Day4） | 无 | 是 | `tests/pwa_sw_check.py`、`acceptance_pwa_check.py` 脚本级 |
| 12 | 演示与验收（三闭环 + CI 守门） | alpha-integration | 四份 E2E：`e2e_2_1.py` 26 条、`e2e_2_2.py` 8 条、`e2e_2_3.py` 57 条（Studio 线）、`e2e_alpha_panel.py` 17 条（C 闭环：浮球点击→多人格→综合→执行→确认写入）；GitHub Actions（Python + JS 语法 + unittest + 隐私扫描） | 三闭环串成一条连续演示脚本（Day4） | 无 | 是 | CI 绿 = 唯一合并门槛；`e2e_alpha_panel.py` 17/17、单测 247 条 ✅ |

## 图例与纪律

- **测试状态只写实测数字**：`347` 指 `python -m unittest discover -s tests -p "test_*.py"` 的通过条数；E2E 数字指脚本内断言 pass 数。
- 五天内任何"看起来像功能"的入口，如果没有后端接线，一律在本表写「未实现」，不许造假按钮、假数据页。
- 单人独占文件：`siu_deepseek_proxy.py`、`SIU对话原型.html` 只允许集成线改。

## Day1（2026-12-07 晚）完成状态

| 事项 | 状态 | 证据 |
|---|---|---|
| CI 隐私扫描 2 命中 → 0 | ✅ 完成 | `ef0e01e`；干净 clone `privacy_scan --strict` exit 0；历史高危密钥 0 |
| 与 main 集成分支 | ✅ 完成 | `feature/siu-2.3.1-integration`（基 `origin/main@5e46e80`，merge Studio）；PR #2 → develop |
| 回滚不丢历史字段 | ✅ 完成 | `cf6e78a`；真库单测 2 条 + Chromium E2E S11–S16；E2E 57 断言 fail=0 |
| SW 私有接口 network-only | ✅ 完成（策略级） | `180a68a`；`test_sw_cache_policy.py` 11 条；浏览器四态**未验证** |
| 版本历史不可变 | ✅ 完成 | `faa55ab`；`test_studio_versions` 9 条 + `test_studio_store` 14 条 |
| LLM 路由注入（最小版） | ✅ 完成 | `2efbd24`；`test_studio_llm_wiring.py` 5 条，证据来自真实 `POST /studio/preview` |
| P1 契约细校验 | ⛔ 未完成（主动放弃） | 与"今晚只收口"冲突，改排 Day3–4 |
| 两份 Alpha 契约 + 空实现 | ✅ 完成 | `d52561a`（`docs/alpha/PERSONA_CONTRACT.md`、`RUNTIME_CONTRACT.md`、`siu_agent/`） |
| 6 条 alpha 分支 | ✅ 完成 | 均自 `origin/main@5e46e80` 建线并推送 |

**Demo B 可演性**：`python tests/e2e/e2e_2_3.py` 以真实 Chromium 点击 + 真实 SQLite 跑完整条链路（一句话建模块 → 预览 → 安装 → 录数据 → 自然语言改 → 升级 → 回滚 → 数据还在），57 条断言 fail=0。

## Day2 完成状态（Persona / Runtime / Product 三线 + 集成接线）

| 事项 | 状态 | 证据 |
|---|---|---|
| Persona 多人格 + 综合 | ✅ 完成 | `6350cc0`（`feature/alpha-persona`）；调用次数 = 角色数 + 1；`test_persona_engine` 7 条 |
| Agent Runtime 读写 + 确认闸门 | ✅ 完成 | `63091a9`（`feature/alpha-agent-runtime`）；`test_runtime_engine` 10 条 |
| 产品壳 / 演示数据 / 打包 dry-run | ✅ 完成 | `16aba61`（`feature/alpha-product`）；`alpha_ui/shell.js`、`tools/demo_data.py`、`packaging/build_windows.ps1 -DryRun` |
| 三线合并 + 契约 smoke 对齐 | ✅ 完成 | `3a4b8fe`；237 条全绿（212 基线 + 7 + 10 + 8） |
| Alpha 接真实前端（HTTP + 浮球面板） | ✅ 完成 | `e37058d`；`POST /alpha/persona/respond`、`/alpha/runtime/{tools,run,confirm}` 全通；`test_alpha_routes` 10 条；**单测 247 条 OK** |
| 浏览器真点击演示（闭环 C） | ✅ 完成 | `tests/e2e/e2e_alpha_panel.py` 17 断言 fail=0（浮球 → 选 2 人格 → 两段回答不同 + 综合段 → 切 Tab 不丢结果 → 读待办出方案 → 确认写入真实落盘 +1 条） |
| 记忆/画像注入多人格 | ⛔ 未实现 | 契约 §5.1 闸门未落地，`used_memory_ids` 恒空 |
| 课表等其他只读工具 | ⛔ 未实现 | 本批只降级出 `read_todos` + `write_todo` 两只 |
| 审计 JSONL 落盘 / 429 限流 / 撤销栈 | ⛔ 未实现 | 审计仅内存记录；限流只有"单次 ≤4 人格"这一条硬约束 |

## Day3 集成状态（一个分支同时可演 B 与 C）

| 事项 | 状态 | 证据 |
|---|---|---|
| Studio 2.3.1 集成分支与 Alpha 集成分支合并 | ✅ 完成 | `feature/alpha-demo`，merge commit `7263fdd`；proxy 里 alpha/studio 两段转交并存，HTML 四个 script 全保留 |
| 合并后单测 | ✅ 完成 | **419 条 OK**（`unittest discover -s tests -p "test_*.py"`） |
| 合并后 Studio 闭环 B | ✅ 完成 | `e2e_2_3.py` **57 断言 fail=0**（真实 Chromium 点击 + 真实 SQLite） |
| 合并后 Alpha 闭环 C | ✅ 完成 | `e2e_alpha_panel.py` **17 断言 fail=0** |
| 现场演示手册 | ✅ 完成 | `docs/SIU_ALPHA_DEMO_RUNBOOK.md`（隔离端口起实例、两闭环点击顺序、兜底 API、真假边界） |

## 三条演示闭环（所有实现的验收锚点）

- **A 认知**：对话 → 提取记忆 → 主动提问 → 更新画像 → 用户可纠正 → 后续回答体现。
- **B 功能**：一句话建模块 → 预览安装 → 录数据 → 自然语言改 → 升级 → 回滚 → 数据不丢。
- **C 交互 + 执行**：复杂任务 → 多人格独立分析 → 综合结论 → Agent 读课表/待办 → 给计划 → 确认后写入待办。

## Day 计划

| Day | 主题 | 交付 |
|---|---|---|
| Day1（今晚） | 收口 + 定契约 | Studio P0 五项；`PERSONA_CONTRACT.md` / `RUNTIME_CONTRACT.md` + 空实现 + smoke；6 条 alpha 分支；本表 |
| Day2 | Persona MVP + Runtime MVP | 人格切换可用；工具注册 + 读类工具 + 确认后写类工具 |
| Day3 | 主动服务 + 上下文融合 | 主动节奏参数化；多人格并行分析并汇总 |
| Day4 | 集成与产品化 | 安装包 / 首启引导 / 演示数据；三闭环串成一条演示 |
| Day5 | 冻结 | 只修发布阻塞 + 演示验收；不再加功能 |
