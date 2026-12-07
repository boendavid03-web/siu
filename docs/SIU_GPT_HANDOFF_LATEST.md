# SIU GPT Handoff · 最新

- 更新时间：2026-12-07
- 冻结契约：`docs/studio/CONTRACT.md`（v2.3-frozen，唯一权威版本；旧 `siu_studio/CONTRACT.md` 仅草案保留）
- 后端基座：2.2 已发布并合并至 develop / main
- 真实 8787 实例：**未停、未写、未迁移**；所有测试必须走临时目录 + 随机端口 + 假模型，严禁连 8787

## 2.3 SIU Studio · 当前状态

### 已完成（有代码 / 单测支撑）

- **manifest 校验**：字段 / 组件 / 权限白名单、拒绝清单（禁词键、越界枚举、重复 key 等）、记录校验（未知字段丢弃、必填 / 类型 / enum / 区间 / 日期时间格式）。
  - 代码：`siu_studio/manifest.py`、`schema.py`、`store.py`
- **SQLite 持久化**：`studio_modules` / `studio_versions` / `studio_records` 三表，SQL 同时带 `user_id` 与 `module_id`，跨账号返回 `None`。
  - 代码：`siu_studio/store.py`
- **版本快照与非破坏性回滚**：安装 / 升级前存快照；回滚只退 manifest 指针，不删记录、不删版本行（响应 `records_kept`）。
  - 代码：`siu_studio/versions.py`、`siu_studio/routes.py`（`/rollback`）
- **NL 生成与修改**：描述 → manifest 走模板匹配 + 本地规则降级；`llm=None` 时不抛异常；模型输出不合规时降级，未校验内容不入库。
  - 代码：`siu_studio/generator.py`、`editor.py`、`nl.py`、`templates.py`
- **权限隔离**：策略层按 uid / 模块归属 / manifest 声明做显式授权；跨账号与不存在一律 404 `not_found`（不泄露存在性）；本人模块声明只读却写入才 403 `permission_denied`。
  - 代码：`siu_studio/permissions.py`、`siu_studio/routes.py`
- **16 条 REST 路由**：与契约 §2 一一对应（health / modules / preview / install / 详情 / records 增删改查 / revise / upgrade / versions / rollback / toggle / delete / 三个静态 JS）。
  - 代码：`siu_studio/routes.py`；接口说明见 `docs/studio/API.md`
- **前端三文件就位**：入口 `studio_ui.js`，纯渲染 `studio_ui/render.js`，预览 / 安装 / 版本面板 `studio_ui/install.js`。
- **E2E 脚本**：主闭环断言在 `tests/e2e/e2e_2_3.py`；正式入口 `tests/e2e/test_studio_loop.py`（薄封装，不复制逻辑、不定义 TestCase、import 不启动进程）。

### 测试数字（以最近一次实跑为准；未跑的标注「未验证」）

| 项目 | 数字 | 状态 |
|---|---|---|
| 后端单元测试（`python -m unittest discover -s tests -p "test_*.py"`） | **347 条，OK**（本轮实跑 71.5s） | ✅ 已验证 |
| 其中 Studio 子集（`test_studio_*.py`） | **149 条，OK**（3.5s） | ✅ 已验证 |
| E2E 2.3 主闭环浏览器断言 | 脚本内 **33 个 `ok()` 调用**（32 强制 + 1 可选条件断言 S10d） | ⚠️ **未验证**：本轮未跑主闭环浏览器流程（前端线修升级后重渲染中） |
| 2.1 / 2.2 E2E 回归 | 历史记录 **34 条**（2.1 26 + 2.2 8） | ⚠️ **未验证**：本轮未复跑 |
| 跨账号隔离段（I1–I10） | 10 条断言 | ✅ 已验证：本轮 `--isolation` 实跑 **10/10 PASS**，退出码 0（甲建模块写记录，乙看不到 / 读不到 / 写不进，甲侧记录未被污染） |

### 已知问题 / 风险

- 前端线正在修「升级后 pane 重渲染」；此前实跑出现过模块 tab 不挂载的产品 bug，已转前端线处理。
- 2.3 主闭环浏览器 E2E 必须等前端修复后再跑；在此之前不得把主闭环标记为通过。
- 真实模型付费评测未执行，默认走假模型 / 本地规则，不联网。
- 真实 8787 升级仍需用户确认：备份 → 迁移 dry-run → 隔离启动 → PWA / 桌面端验证 → 回滚演练。

### 下一步

1. 前端修好升级后重渲染 → 运行 `python tests/e2e/test_studio_loop.py` 跑主闭环 + 隔离段，回填本文件的 E2E 验证状态。
2. 复核 Studio 预览 / 安装 / 回滚在真实 Chrome 下的钩子选择器（契约 §3.4）。
3. 真实模型评测需用户显式授权预算，不得默认 `--live`。
4. 真实实例升级方案沿用 `docs/SIU_2_2_1_UPGRADE_PLAN.md` 的备份与回滚流程。

## 关键文件

- 冻结契约：`docs/studio/CONTRACT.md`
- 接口说明：`docs/studio/API.md`
- Studio 后端：`siu_studio/routes.py`、`store.py`、`manifest.py`、`schema.py`、`versions.py`、`permissions.py`、`generator.py`、`editor.py`、`nl.py`、`templates.py`
- Studio 前端：`studio_ui.js`、`studio_ui/render.js`、`studio_ui/install.js`
- E2E：`tests/e2e/e2e_2_3.py`、`tests/e2e/test_studio_loop.py`、`tests/e2e/siu_e2e_support.py`

## 附：2.2 已发布结论（历史归档）

- 2.2.1 已合并至 develop / main，远端 CI success；2.1 / 2.2 E2E 历史为 26/26、8/8 PASS（本轮未复跑）。
- 主动理解闭环：队列分析 → 模型问题卡片（依据 / 来源 / 反馈）→ 回答 → 结构化提取 → 画像 / 记忆更新。
- 旧 2.2 设计与评测：`docs/SIU_2_2_ACTIVE_UNDERSTANDING_DESIGN.md`、`docs/SIU_2_2_EVALUATION_REPORT.md`。
