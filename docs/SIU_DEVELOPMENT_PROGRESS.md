# SIU 2.0 开发进度（SIU_DEVELOPMENT_PROGRESS）

版本：v2.0-dev ｜ 更新：2026-12-03 ｜ 每次开发结束更新本文与 `CHANGELOG.md`

## 本轮结论（一句话）

Phase 0 已完成并有自动化测试证据；Phase 1（本地长期记忆）、Phase 2（动态用户模型）、Phase 3（主动理解引擎）的后端与前端面板已落地并通过全量自动化测试（71 例 OK）与隔离实例端到端走查；Phase 4–7 未开始（Phase 6 仅有设计）。

### 收尾轮（本轮最后一次改动）

| 项 | 内容 | 证据 |
|---|---|---|
| 记忆 → 画像投影 | 新增 `_project_memories_to_profile()` + `_MEMORY_TO_DIMENSION`，`/profile/snapshot` 前把记忆投影为画像条目（`source=memory`、`confirmed=False`、带 `memory_ids`），只在 (维度, key) 不存在时写入 | 隔离 E2E：3 条记忆 → `dimensions` 3 项；回答一个问题后刷新变 4 项 |
| 主动队列键名 | `queue()` 三组条目统一为候选形状（`id` 为主键、`qid` 兼容别名，附 `status`/`why`/`expected_update`/`score_parts`） | `test_queue_items_use_id_shape`；E2E 用队列返回的 `id` 回答成功 |
| 单用户模式默认开 | `SIU_SINGLE_USER` 默认 1，登录门旁路（不删代码/接口），`=0` 一键回多账号；前端六类账号入口隐藏、401 不弹 gate | `docs/SIU_SINGLE_USER_MODE.md`；`tests/test_single_user_mode.py` 6 例；隔离实例子进程实测见下方 |
| 全量测试 | `Ran 77 tests / OK`（含单用户 6 例） | 见 `docs/SIU_TEST_REPORT.md` |
| 端到端 | 隔离实例走通注册→写记忆→迁移（幂等）→检索→画像→队列→回答→幂等 | 同文档第 4.5 节逐条实测 |


## 1. 环境与基线

| 项 | 值 |
|---|---|
| 代码根 | `%USERPROFILE%\Desktop\SIU-lines\ui-prototype` |
| 解释器 | `python`（3.10.0 / sqlite 3.35.5 / FTS5 可用） |
| 真实实例 | 8787 全程未停止、未写入（只在副本与 8801/随机端口上测试） |
| Git | 分支 `develop`；基线 `e0fcdf6`；Phase 0 `966c0f6`；Phase 1–3 `1f6be12` 及后续 |
| 用户数据备份 | `_data_backups/20261203_pre_siu2/`（13 个文件，哈希一致） |

## 2. 阶段状态

| 阶段 | 内容 | 状态 | 证据 |
|---|---|---|---|
| Phase 0 | Git 基线 / 7 项修复 / 测试骨架 / **单用户模式默认开（旁路登录门，env 可回退）** | ✅ 完成 | `tests/test_phase0_security.py`（11 例）、`tests/test_markers_validation.py`（10 例）、`tests/test_single_user_mode.py`（6 例） |
| Phase 1 | 记忆引擎 + 接口 + 迁移 + 管理界面 | ✅ 代码完成 | `tests/test_memory_engine.py`（11）、`tests/test_memory_migration.py`（5）、`tests/test_memory_api.py`（6） |
| Phase 2 | 用户模型 + 接口 +「AI 眼中的我」 | ✅ 代码完成 | `tests/test_profile_model.py`（8）、`tests/test_profile_api.py` 画像部分 |
| Phase 3 | 主动引擎 + 接口 + 提问中心 | ✅ 代码完成 | `tests/test_proactive_engine.py`（16）、`tests/test_profile_api.py` 主动部分 |
| Phase 4 | 统一时间线/认知辅助 | ⬜ 未开始 | 依赖 Phase 1–3 数据积累 |
| Phase 5 | 多人格升级 | ⬜ 未开始 | 现有 16 型人格保持原样（enabled:false / mode:off） |
| Phase 6 | 自定义模块 / SIU Studio | ⬜ 未实现 | 仅 `docs/SIU_CUSTOM_MODULE_DESIGN.md` |
| Phase 7 | 轻量 Agent Core | ⬜ 未开始 | 现有 2 个只读文件工具不变 |

## 3. 本轮改动的文件

### 新增
- `siu_memory/__init__.py`、`siu_memory/engine.py`（858 行）、`siu_memory/migration.py`（119 行）
- `siu_user_model.py`（594 行）、`siu_proactive.py`（853 行）
- `siu_markers.py`（标记白名单校验器）
- `tools/repair_state_markers.py`（历史脏标记清洗，默认 dry-run）
- `tests/siu_test_support.py`、`tests/test_phase0_security.py`、`tests/test_markers_validation.py`、`tests/test_memory_engine.py`、`tests/test_memory_migration.py`、`tests/test_memory_api.py`、`tests/test_profile_model.py`、`tests/test_proactive_engine.py`、`tests/test_profile_api.py`
- `docs/SIU_2_ROADMAP.md`、`docs/SIU_API_CONTRACT_2.md`、`docs/SIU_ARCHITECTURE.md`、`docs/SIU_MEMORY_DESIGN.md`、`docs/SIU_USER_MODEL_DESIGN.md`、`docs/SIU_PROACTIVE_ENGINE_DESIGN.md`、`docs/SIU_CUSTOM_MODULE_DESIGN.md`、`docs/SIU_SECURITY_AND_PRIVACY.md`、`docs/SIU_TEST_REPORT.md`、`CHANGELOG.md`、本文件

### 修改
- `siu_deepseek_proxy.py`：统一鉴权闸门、`scheduler_tick()` 多账号、DPAPI 拒绝明文、附件隔离、`/markers/validate`、21 个认知层端点、`/chat` 按需记忆检索（SSE `memory_used`）
- `SIU对话原型.html`：reviews 清洗、401 统一处理、标记先经服务端校验、三个新面板（个人记忆 / AI 眼中的我 / 主动提问中心）
- `SIU桌面版.pyw`：托盘轮询 `/push/queue` 带 `X-SIU-Tray: 1`
- `.gitignore`：新增数据/记忆库/备份目录规则

## 4. 尚未解决的问题 / 新增技术债务

1. **单文件架构未拆**：后端 5k+ 行、前端 8.6k+ 行仍是单文件；本轮只是"外围加模块"，未做 Phase 0 计划里的目录迁移。分拆需要专门的回归窗口。
2. **记忆检索**：无向量检索；相似度是字符 2-gram，近义表述（"早起" vs "清晨"）识别弱；`embedding_version` 仅占位。
3. **主动引擎**：候选问题是模板化规则，未接 LLM 语义改写；"未完成任务"用"7 天未更新"推断，属启发式。
4. **人格系统**：仍是 Prompt 层语气差异，Phase 5 未动。
5. **托盘鉴权**：`/push/queue` 对本机托盘有窄口放行（`X-SIU-Tray` + 回环来源 + 心跳文件 <120s），属于已知取舍，已写入安全文档。
6. **前端无浏览器自动化回归**：环境无 Playwright，面板交互只做了接口级与静态断言验证。
7. **旧数据迁移只覆盖 `memories[]`**：`interests`、`tasks` 等未迁入记忆库（保持原结构，避免破坏现有功能）。

## 5. 下一步建议（按性价比排序）

1. 用真实使用 1–2 周的数据观察记忆检索质量与主动提问打扰率，再调权重与阈值。
2. 把 `/chat` 的标记落库彻底改为"服务端结构化工具"，前端只渲染（Phase 7 的第一步，能一次性消掉大部分标记协议债）。
3. 拆分 `siu_deepseek_proxy.py`：先抽 `core/auth.py`、`core/state.py`、`routers/memory.py`，每步跑全量测试。
4. Phase 5 人格维度改成可配置参数并接入多视角独立调用（需明确展示额外 token 成本）。
5. Phase 6 功能工坊先做"只读模块 + 声明式渲染"，不做任意代码执行。

## 6. 回滚

```powershell
cd %USERPROFILE%\Desktop\SIU-lines\ui-prototype
git log --oneline            # 找到目标提交
git reset --hard 966c0f6     # 回到 Phase 0 完成态
# 或只回滚本轮认知层：
git revert 1f6be12
# 用户数据：用 _data_backups\20261203_pre_siu2\ 覆盖回原位置
# 记忆库：删除 user_memory\<user_id>\memory.db（不影响旧 JSON 数据）
```

---

## 2026-12-04 · 2.1 Personal Context Core

| 阶段 | 内容 | 状态 |
|---|---|---|
| A 记忆权限 | usage_enabled 与 status 分离；`/memory/usage`；检索/投影/派生过滤 | 已实现 · 实测 |
| B 画像否认 | `profile_denials` + `profile_suppressions`；`/profile/deny|suppress|suppressed` | 已实现 · 实测 |
| C 主动提问 | 单一 `policy_status`；queue 可见性；永久静音/解除 | 已实现 · 实测 |
| D 上下文 | memory_types 三态；context_used items/dropped；派生旁路 | 已实现 · 实测 |
| E 隐私 | 后端持久化策略；`/health.runtime`；出站统一遮盖 | 已实现 · 实测（远程场景用 preview 验证） |
| F 契约 | `api_contract_2_1.json` + 契约测试；旧文档冲突修正 | 已实现 · 实测 |
| G 端到端 | 后端 store/HTTP/出站捕获 119 项；浏览器 E2E 由前端分支负责 | 部分（浏览器断言未在本分支跑） |
| H 发布 | 分支提交、隐私扫描、推送、合并 | 进行中 |

遗留：真实 8787 实例仍是 2.0 进程；迁移到 `usage_enabled` 需要用户重启后由启动迁移补列（只补列，不改数据）；旧"软删除即禁止参与"的记录不自动迁移。
