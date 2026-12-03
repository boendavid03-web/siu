# SIU 2.0 测试报告（SIU_TEST_REPORT）

版本：v2.0-dev ｜ 日期：2026-12-03 ｜ 全部数字来自本机真实运行输出，未估算

## 0. 测试环境

| 项 | 值 |
|---|---|
| 机器 | Windows，本机 full-access |
| 解释器 | `python`（Python 3.10.0） |
| SQLite | 3.35.5，FTS5 实测可用 |
| pytest | **未安装**（`No module named pytest`），全部用 `unittest`；测试类同时兼容 pytest 发现规则 |
| 隔离方式 | 每个测试把后端复制到 `tempfile.mkdtemp()`，随机端口起真实 HTTP 服务；不触碰 8787 与真实用户数据 |
| 数据 | 全部合成数据（1000 条记忆、测试账号「甲同学/乙同学」等），无真实用户内容 |

## 1. 一键全量结果

```
> python -m unittest discover -s tests -p "test_*.py"
Ran 71 tests in 8.187s

OK
```

| 测试文件 | 用例数 | 结果 | 覆盖 |
|---|---:|---|---|
| `test_markers_validation.py` | 10 | OK | 标记白名单/畸形 JSON/越权字段/长度与枚举/单轮上限/截断尾巴 |
| `test_phase0_security.py` | 11 | OK | 统一鉴权、状态隔离、推送隔离与 ack、多账号调度、DPAPI 拒绝明文、附件隔离、托盘放行、旧接口不退化 |
| `test_memory_engine.py` | 11 | OK | 1000 条检索、过滤与预算、去重、supersede、软删/恢复/硬删、账号隔离、衰减降权、空格中文召回、英文召回、覆盖率排序 |
| `test_memory_migration.py` | 5 | OK | 迁移计数、幂等、逐字保留、回滚、CLI |
| `test_memory_api.py` | 6 | OK | 记忆 HTTP 全链路（增删改查/历史/导出导入/迁移/隔离） |
| `test_profile_model.py` | 8 | OK | 画像 upsert→confirm→correct→history、未确认视图、gaps/stale/timeline、6 个历史问题、隔离 |
| `test_proactive_engine.py` | 16 | OK | 评分分项、配额、跨午夜静默、黑白名单、静音、回答落库与画像同步、幂等、队列条目 `id` 形状、静音条目形状、隔离 |
| `test_profile_api.py` | 4 | OK | 画像与主动引擎的 HTTP 闭环 |

## 2. 验收标准逐条对照

| 验收项 | 要求 | 结果 | 证据 |
|---|---|---|---|
| 数据迁移 | 原始记录完整保留，重复迁移不重复写入 | ✅ | `test_memory_api.test_migrate_from_legacy_state_twice`：4 条→added=3/invalid=1；第二次 added=0、skipped=3；`test_memory_migration.test_content_verbatim_and_ts_preserved` 逐字相等 |
| 记忆检索 | 至少 1,000 条合成记忆中命中相关记录 | ✅ | `test_1000_synthetic_search_hit_and_timing`：命中 3/3，耗时 **111.09 ms**（另一轮 217–239 ms）；「实验报告」召回 total=366 |
| 记忆更新 | 正确处理旧偏好与新偏好 | ✅ | `test_supersede_chain` + `test_memory_api.test_preference_superseded`：旧行 `superseded`、默认列表隐藏、status=superseded 可查、指针正确 |
| 账号隔离 | 不检索其他用户数据 | ✅ | 引擎 list/search/stats + HTTP `/memory/search` 三处验证（`test_account_isolation`、`test_user_isolation`） |
| 主动提问 | 根据画像缺失生成相关问题 | ✅ | `test_generate_candidates_persists_to_queue`：空画像生成 12 条候选并落库 pending，含 why/expected_update/score_parts |
| 画像更新 | 回答后更新记忆与画像 | ✅ | `test_answer_saves_memory_and_updates_profile` + HTTP `/proactive/answer` 返回 `saved_memory_ids` 非空 |
| 人格交互 | 同一问题产生可辨识分析角度差异 | ❌ 未实现 | Phase 5 未开始（现有 16 型人格 `enabled:false / mode:off` 保持原样） |
| 自定义模块 | 自然语言生成真实可用页面 | ❌ 未实现 | Phase 6 仅有设计文档 |
| 版本恢复 | 恢复旧模块版本且不覆盖新数据 | ❌ 未实现 | 依赖 Phase 6 |
| 安全 | 未授权 API 与越权调用被拒 | ✅ | 7 个 GET + 5 个 POST 未登录全部 401；`user_id` 请求字段被忽略；越权标记字段被拒 |
| 稳定性 | Work/Life/文件整理/校园功能不退化 | ⚠️ 部分验证 | 登录后 `/fs/status`、`/fs/log`、`/persona/config`、`/rain/status`、`/autostart`、`/push/queue`、`/config` 全部 200（接口级）；**未做浏览器点击回归** |
| 本地化 | 无未经授权的用户数据传输 | ⚠️ 静态验证 | 记忆/画像/主动队列默认只写本地 `user_memory/<uid>/memory.db`；只有 `/chat` 会随对话把检索到的少量记忆发给所配置的模型服务商；未做的：出站前敏感字段过滤 UI |

## 3. 性能与资源基线（实测）

测试数据：1000 条记忆（七类循环、中英混合、含空格中文）。

| 指标 | 实测值 | 说明 |
|---|---|---|
| 批量写入 1000 条 | 788–988 ms | 逐条事务提交路径 |
| 检索「具身智能 世界模型」 | 111–239 ms | 1000 条规模，含 FTS + LIKE 合并 |
| 检索「实验报告」（空格召回修复后） | 76–82 ms | total=366，覆盖率排序 |
| 检索「world model」 | 30–32 ms | 英文路径 |
| 数据库体积 | 561 KB → 614 KB / 1000 条 | 含 FTS 索引 |
| 旧方案对照 | 每轮固定注入前 40 条、无检索（0 ms，但无相关性与预算控制） | 静态对照，非同数据集压测 |

## 4. 安全用例明细（Phase 0）

| 用例 | 断言 | 结果 |
|---|---|---|
| 未登录读 | `/state`、`/push/queue`、`/pending`、`/config`、`/fs/status`、`/persona/config`、`/memory/list` → 401 | 通过 |
| 未登录写 | `/state`、`/chat`、`/push/ack`、`/markers/validate`、`/config` → 401 | 通过 |
| 公开路径 | `/health`、`/` 可访问 | 通过 |
| 账号隔离 | A 写入的任务 B 看不到；状态文件物理分离 | 通过 |
| 推送隔离 | A 看不到/删不掉 B 的推送；B 的 state 没有 pushId 时 A 的带 revision ack 返回 409 | 通过 |
| 多账号调度 | 两个账号各生成 1 条，二次调度不重复 | 通过 |
| DPAPI 故障 | 返回 500 且 settings.json 不含明文密钥 | 通过 |
| 附件注入 | 正文被 `<untrusted_document>` 包裹 | 通过 |
| 标记校验 | 合法+非法混合：markers=1、rejected=2、clean 无残留 | 通过 |
| 托盘放行 | 三条件缺一即 401；只放行 `/push/queue` | 通过 |

## 4.5 隔离实例端到端走查（实测）

方式：把后端 + `siu_markers.py` + `siu_memory/` + `siu_user_model.py` + `siu_proactive.py` + 前端 HTML 复制到 `tempfile.mkdtemp()`，用随机端口以子进程启动真实 HTTP 服务，注册测试账号后只用 HTTP 接口走完整业务链路（不触碰 8787、不触碰真实用户数据）。

| 步骤 | 请求 | 实测结果 |
|---|---|---|
| 注册 | `POST /auth/register` | 200，拿到 token 与 user id |
| 写记忆 | `POST /memory/add` ×2（goal / preference） | 均 200 |
| 迁移（首次） | `POST /memory/migrate` | `found=1 added=1 skipped=0 invalid=0` |
| 迁移（二次） | `POST /memory/migrate` | `found=1 added=0 skipped=1` → 幂等成立 |
| 中文检索 | `GET /memory/search?q=世界模型` | 200，`total=1`，`strategy=fts5+like` |
| 无命中检索 | `GET /memory/search?q=实验报告` | 200，`total=0`（该账号无相关记忆，符合预期） |
| 类型过滤 | `GET /memory/list?type=goal` | 200，`total=1` |
| 统计 | `GET /memory/stats` | 200，`total=3`，`by_type={goal:1,preference:1,semantic:1}`，`db_bytes=4096` |
| 画像 | `GET /profile/snapshot` | 200，`dimensions` 3 项（goal_long / interaction_pref / interest_long 各 1） |
| 缺口 | `GET /profile/gaps` | 200，`items=9` |
| 时间线 | `GET /profile/timeline` | 200，`items=3` |
| 主动队列 | `GET /proactive/queue` | 200，`pending=9`，条目含 `id`、`why`、`expected_update`、`score_parts`(7 项) |
| 回答 | `POST /proactive/answer`（用队列返回的 `id`） | 200，`saved_memory_ids`=1、`profile_updates`=1 |
| 回答幂等 | 再次 `POST /proactive/answer` 同 id | 返回 `already_answered=true` |
| 队列刷新 | `GET /proactive/queue` | `answered=1`、`pending=8` |
| 画像刷新 | `GET /profile/snapshot` | `dimensions` 增至 4 项（basic/goal_long/interaction_pref×2/interest_long） |
| 未登录 | `GET /proactive/queue`、`GET /profile/snapshot` | 均 401 |
| 前端页面 | `GET /` | 200，542,866 字节，含 `loadMemoryPanel` / `loadProfilePanel` / `loadProactivePanel` |

> 注：早前一轮此脚本出现「中文检索 total=0」，经查是脚本自身对 query 二次百分号编码（`quote` 两次）导致的假失败，不是引擎缺陷；修正编码后如上行所示命中正常。

## 5. 未验证 / 局限（如实列出）

1. **浏览器端未做点击级回归**：环境无 Playwright，前端面板只做了 `node --check` 语法检查、接口级验证与源码断言。
2. **真实数据未回灌**：未用真实 `siu_state.json` 的脏标记做清洗演练，只在合成数据上验证 `tools/repair_state_markers.py` 逻辑（默认 dry-run）。
3. **LLM 相关路径未联网实测**：本机无可用密钥时 `/chat` 直接返回 500 提示；流式对话、工具调用、记忆注入后的回答质量未在真实模型上评测。
4. **长期稳定性**：未做 24h 以上 soak（旧版有 soak 记录，本轮未重复）。
5. **并发**：SQLite 用 WAL + 进程内锁；多进程同时写未压测。
6. **检索准确率**：OR 召回偏宽（「实验报告」366 条候选），精确率依赖覆盖率排序，未做标注集评估。

## 6. 复现命令

```powershell
cd %USERPROFILE%\Desktop\SIU-lines\ui-prototype
& python -m unittest discover -s tests -p "test_*.py" -v
# 单独跑：
& python -m unittest tests.test_phase0_security -v
& python -m unittest tests.test_memory_engine tests.test_memory_migration tests.test_memory_api -v
```

---

## 2.1 后端测试结果（2026-12-04）

命令（后端 worktree，Python 3.10）：

```
python -m unittest discover -s tests -p "test_*.py"
Ran 119 tests — OK
```

| 层级 | 覆盖 | 结果 |
|---|---|---|
| 单元（store） | 记忆权限位/重启持久化/删除不复活/导出导入；画像 tombstone/抑制/换实例；主动提问政策/永久静音/解除；隐私策略默认值与临时授权；builder 的 memory_types 语义与画像旁路 | 通过 |
| HTTP 集成 | `/memory/usage`、`/profile/deny`、`/profile/suppress`、`/profile/suppressed`、`/proactive/unmute`、`/privacy/settings`、`/export|import/bundle`、`/context/preview` | 通过 |
| 契约 | `docs/api_contract_2_1.json` 与源码路由一致（implemented 必须存在，planned 不得存在） | 通过 |
| 出站捕获（假模型） | 真实 `/chat` → mock 记录请求体：正常参与出现；禁用后 3 轮不含；重启后仍不含；恢复后出现；删除后恢复权限不复活；`memory_types=[]`、`use_memory=false`、`allow_memory=false` 三路全关 | 12/12 通过 |

新增测试文件：`test_memory_usage.py`、`test_profile_deny.py`、`test_proactive_policy.py`、`test_privacy_settings.py`、`test_privacy_gateway.py`、`test_context_core.py`、`test_backup_bundle.py`、`test_api_contract.py`。

**未覆盖 / 未验证**：真实模型质量（假模型只证明"发了什么"，不证明"理解得对"）；GitHub Actions 未在远端实跑；浏览器 DOM 断言由前端分支负责；真实 8787 实例仍是 2.0 进程，未重启验证。

## 2.1 集成分支测试结果（2026-12-04 · `feature/siu-2.1-integration`）

合并 backend + quality + frontend 后重跑，未在合并后出现回归：

```
python -m unittest discover -s tests -p "test_*.py"
Ran 123 tests — OK          # 119 后端 + 4 质量基建（mock server / 契约 / 扫描器自检）

python tools/js_syntax_check.py
[js] ok: 1 file(s)

python tools/privacy_scan.py --strict
[privacy] clean: 104 files scanned

python tests/e2e/e2e_2_1.py
== SUMMARY == pass=25 fail=0
```

### 浏览器 E2E（真实 Chromium 123 + 真实本地代理 + 假模型，临时目录/随机端口）

| 用例 | 断言 | 结果 |
|---|---|---|
| T01a | 正常记忆进入出站请求正文 | PASS |
| T01b | 禁止参与后连续 3 轮出站不含该记忆 | PASS |
| T01c | 禁止后记忆面板仍可见、`status=active` | PASS |
| T02 | 恢复参与后再次出现在请求正文 | PASS |
| T03 | 重启后端后仍禁止 | PASS |
| T04 | 清 localStorage / 换 Profile 后隐私配置仍生效 | PASS |
| T05 | 否认画像 → 重新投影 3 次不复活 | PASS |
| T06 | 禁止某维度推断后不再生成该维度自动条目 | PASS |
| T07 | 暂停后 `eligible_pending=0`，DOM 待回答为 0 | PASS |
| T08 | 静音主题后 queue 与 next 一致，DOM 有已静音区块 | PASS |
| T09 | 永久静音 `until_at=null`；解除后从 muted 移除 | PASS |
| T10 | `memory_types=['goal']` 时出站只含 goal 正文；`[]` 时全关；请求体无 `memories` 字段 | PASS |
| T11 | `use_memory=false` 时所有记忆正文消失 | PASS |
| T13 | `context_used.items` 与 chip 条目数一致，无分组重复计数 | PASS |
| T15 | 已删除记忆恢复权限后 `status` 仍为 deleted | PASS |

E2E 产物：`tests/e2e/e2e_2_1.py`（可复跑）、`tests/e2e/siu_e2e_support.py`（隔离后端 + CDP 浏览器）。
脚本默认以自身仓库为后端/前端源，可用 `SIU_BACKEND_ROOT` / `SIU_FRONT_ROOT` 指向其他 worktree。

**仍然未验证**：真实 DeepSeek 端点的远程出站（本轮远程策略只用 `/context/preview` 断言）；GitHub Actions 远端执行；Windows 安装包内嵌 WebView2 的点击回归；真实 8787 实例（未重启，仍跑 2.0）。


## 2.1.1 隐私加固测试结果（2026-12-04 · `feature/siu-2.1.1-privacy-hardening`）

```
python -m unittest discover -s tests -p "test_*.py"
Ran 148 tests — OK

python tests/e2e/e2e_2_1.py
== SUMMARY == pass=26 fail=0

python tools/js_syntax_check.py
[js] ok: 1 file(s)

python tools/privacy_scan.py --strict
[privacy] clean: 109 files scanned
```

新增用例（`tests/test_provenance_policy.py`，16 个场景）：

| 编号 | 场景 | 结果 |
|---|---|---|
| P01 | 单来源类型限制 | PASS |
| P02 | 多来源类型限制（goal+preference 融合） | PASS |
| P03 | 多来源使用权限（enabled+disabled） | PASS |
| P04 | 多来源敏感等级（normal+sensitive，远程） | PASS |
| P05/P06 | 时间线独立检查；受限画像在第 7 条（前 6 条之外）仍被拦 | PASS |
| P07 | 记忆库 1005 条，第 1005 条来源禁用仍被准确拦下 | PASS |
| P08 | 来源记忆被删除（source_lifecycle） | PASS |
| P09 | 来源记忆被替代（superseded） | PASS |
| P10 | 来源 ID 无法解析（provenance_missing） | PASS |
| P11 | 权限查询异常（provenance_unavailable，fail-closed） | PASS |
| P12 | 敏感记忆经摘要/改写后仍按来源阻断 | PASS |
| P13 | `use_memory=false` 关闭记忆+画像+时间线 | PASS |
| P14 | `memory_types=[]` 全关 | PASS |
| P15 | `context_used.items` 与实际 system 一致 | PASS |
| P16 | 同一内容 local 放行 / remote 阻断 | PASS |
| P17 | 多账号权限隔离（跨账号 ID → missing） | PASS |

出站捕获（`tests/test_provenance_http.py`，假模型监听 `0.0.0.0`、代理指向 `127.0.0.2` 视为远程）：

- 混合来源画像（goal + preference）在 `memory_types=['goal']` 下不出现在请求正文；`/profile/snapshot` 确认条目真实存在。
- sensitive 记忆及其画像摘要均不出现在远程请求正文；`dropped.privacy >= 1`。

前端兼容（`tests/test_frontend_compat.py`，P18）：禁止参与/否认/永久静音/维度抑制均不再回退旧语义。

**未验证**：真实 DeepSeek 端点；远程真实服务；多账号浏览器 UI；附件独立授权。
