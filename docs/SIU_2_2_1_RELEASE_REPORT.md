# SIU 2.2.1 发布报告

- 版本：2.2.1（隐私闭环、递归来源、可恢复保存）
- 集成分支：`feature/siu-2.2.1-integration`
- 基座：2.2 最终树 `d050733`（内容对应远端 2.2）
- ChatGPT 修复分支：`feature/siu-2.2-review-fixes`
  - `6abacab84f89dd837b119a234d71de1db55e8c43`
  - `b6d1a1303e0333e652f06426ec8f61ac6d7fcec4`
- 远端集成分支 HEAD：`16516229d95daf9c8d4b8d11bb804c92b5826b31`
- PR：`https://github.com/boendavid03-web/siu/pull/1`（已合并）
- 远端 CI：`https://github.com/boendavid03-web/siu/actions/runs/47241845275`，**success**
- develop 合并提交：`231c480ae3fd3cb78c13c31a7dad40be03990225`
- main 发布合并提交：`0589f9088074bf5eb23d159a3909aef017807a1e`（此后的文档同步提交不改变代码，见 `git log`）
- main / develop 发布 CI：run `47243245813` / `47243216836`，均 **success**
- 真实 8787 实例：**未停、未写、未迁移。**

> 本报告区分【实测】【静态】【未验证】。没有执行的能力不写成已实现。

## 1. ChatGPT 两个提交的独立审查

### 1.1 保留的有效修复

- 认知缺口生成前的来源过滤、`allow_memory` 总开关传递。
- 回答前/确认前的证据权限复核；回答提取调用额度检查；`evidence_ids` JSON 字段解析修复。
- 模型调用额度原子预占、并发预算保护、失败调用计入预算、Token 上限传递。
- 并发确认保护；服务端自动保存优先；待确认保留原始回答；确认必须显式授权。

### 1.2 未机械接受的部分

- ChatGPT 的缺口隐私测试在本地真实失败：`test_review_disabled_gap_text_never_sent`。
- 两个远端 CI（`47234896831`、`47235509597`）都在 `Unit tests` 失败，分别 181/185 tests、1 failure，失败测试相同。
- 没有删除测试、弱化断言或跳过测试；修正的是产品排序逻辑。

## 2. CI 失败真实根因

失败断言：

```
AssertionError: '公开主题' not found in '...【缺口】...'
```

根因不是语法、SQLite 或 Windows 环境，而是：

- `QuestionGenerator.build_prompt()` 直接 `gaps[:8]`；
- 8 个空画像 `missing` 缺口排在前面，把有 3 条证据的 `changing` 缺口（topic=`公开主题`）挤出提示词；
- 模型请求里只剩空泛 `missing`，测试看不到“公开主题”。

修复：`_rank_gaps()` 按 `conflict > changing > unfinished > uncertain > unexplored > stale > missing`，再按优先级、证据数、置信度、topic 稳定排序；`build_prompt()` 和 `rules()` 共用。原测试通过，断言未改。

## 3. 修改的代码

| 文件 | 变更 |
|---|---|
| `siu_context/provenance.py` | `check_memory` 递归检查 `structured_data.provenance.parents`；父来源缺失/禁用/删除/类型/敏感不允许 → 整条拒绝；循环、深度 >8 fail-closed |
| `siu_memory/engine.py` | `add(provenance=...)`；同 `external_id` 幂等并合并父来源；去重只匹配 active + usage_enabled + 同 sensitivity；新增 lineage 合并 |
| `siu_understanding/gaps.py` | `GapDetector(policy=...)` 生成前过滤记忆/画像/旧值；`conflict` 描述不再引用无来源旧值 |
| `siu_understanding/service.py` | `_gap_evidence_allowed`；`auto_analyze`；blocked gap 脱敏；provenance 写入；保存失败可见；确认显式授权；预算原子预占 |
| `siu_understanding/question_generator.py` | `_rank_gaps`；`support_text` 词面 bigram 守卫；不再盲取前 8 |
| `siu_proactive.py` | `claimed_at/claimed_from`；15 分钟 stale `answering` 回收；topic 归一化匹配 |
| `siu_deepseek_proxy.py` | `auto_analyze` gate；`max_tokens` 传递；`allow_memory` 策略；隐私读取失败 fail-closed；保存失败 HTTP `ok=false` |
| `SIU对话原型.html` | 自动分析开关；待确认回答显式确认/丢弃 |
| `tests/eval_synthetic_2_2.py` | 相关性只算应问案例；新增正确拒绝率；修正 stale 案例画像证据范围 |

## 4. 新增测试

`tests/test_understanding_2_2_1.py` 新增 12 项：

1. 父记忆禁用后派生 D、二次派生 E、引用 E 的画像全部拒绝；
2. 缺失父来源与 A↔B 循环 fail-closed；
3. 同内容重复写入合并 lineage，禁用任一父来源后整体阻断；
4. 去重复用 disabled 记忆、不同 sensitivity 不合并；
5. 30 分钟 stale `answering` 重启恢复；
6. 同 `external_id` 幂等；
7. 真实 evidence_id + 编造“三只猫”被拒绝；
8. 有文本支撑的问题通过；
9. topic 空格/连字符变体匹配，无关主题不匹配；
10. 记忆写入失败返回 `save_failed`、`saved=false`、问题保持 pending；
11. 画像写入失败保持可重试；
12. blocked gap 在 `state()` 中隐藏原文。

`tests/test_understanding_http.py` 新增：`auto_analyze` 关闭时 queue/next 不调用模型，显式 analyze 才调用。

## 5. 实际测试结果（本地隔离环境）

| 项目 | 结果 | 说明 |
|---|---|---|
| Python 单元/HTTP | **198 / 198 OK** | `python -m unittest discover -s tests -p "test_*.py"`；独立临时目录、假模型 |
| Python 语法 | OK | `python -m compileall -q .`（仅既有 tools 脚本 SyntaxWarning） |
| JavaScript 语法 | OK（1 文件） | `python tools/js_syntax_check.py` |
| 2.1 Chromium E2E | **26 / 26 PASS** | 随机端口、临时 appdir |
| 2.2 Chromium E2E | **8 / 8 PASS** | 随机端口、临时 appdir、假模型 |
| 严格隐私扫描 | clean（131 files） | `python tools/privacy_scan.py --strict` |
| SQLite 完整性 | 1,219 个临时测试库 `PRAGMA integrity_check=ok` | 只读检查临时目录，不触碰真实实例 |
| 30 例合成评测 | SIU 策略符合率 **100%**；相关性（仅应问）100%；正确拒绝率 100%；隐私违规 0；事实错误 0；证据真实性 100% | 脚本化期望，不是真实语义能力 |
| GitHub Actions | **success** | 集成分支 run `47241845275`；main `47243245813`、develop `47243216836` |

补充说明：

- 全量测试曾出现一次 Windows `WinError 10053` 连接中断，随后同命令重跑 198/198 OK；属于测试 HTTP 服务器的本地连接竞态，不是断言失败。发布前应以最后一次完整通过为准。
- 合成评测中 SIU 的“问题具体程度”为 56.7%，低于模板基线 76.7%；这是保守词面守卫导致部分真实改写被拒后降级规则的结果，不能宣称 2.2.1 在所有维度优于基线。

## 6. 派生来源权限验证

已实测：

- `A → 问题 B → 回答 C → 记忆 D → 画像 E` 链中，禁用 A 后 D 与 E 均被 `ProvenancePolicy` 拒绝；
- 多父来源合并：同一内容两次写入携带不同父来源，lineage 合并；禁用任一父来源即整体阻断；
- 父来源不存在 → `R_MISSING`；循环引用/深度超限 → `R_ERROR`；查询异常 → fail-closed；
- `external_id` 重试不新增第二行，且合并新增父来源；
- 去重不会复用 disabled 记忆，也不会把 private 与 normal 合并；
- 尚未实现“知识图谱式”任意深度/多跳证明；当前是 SQLite 上的受控递归，深度上限 8、父来源上限 32。

## 7. 事务/恢复验证

已实测：

- `answering` 超过 15 分钟：有 extraction → `pending_confirm`，否则 `pending`；
- 并发回答只有一个请求 claim 成功；重复确认返回 `confirmation_in_progress`；
- 记忆写入失败、画像写入失败均返回 `saved=false, status=save_failed`，问题保持可重试，错误列表可见；
- 同 `external_id` 重试幂等，不会重复写同一条主动回答记忆；
- 尚未实现跨模块单一 SQLite 事务；采用“claim + 幂等写入 + 失败释放 + 启动恢复”的可恢复机制。进程在极端时点崩溃仍可能留下部分写入，但不会静默报告 `saved=true`。

## 8. 模型预算

- 调用前 `BEGIN IMMEDIATE` 预占；两个 `UnderstandingService` 实例共享同一 SQLite 时只允许一个成功；
- 失败调用保留 `ok=0`，计入每日额度；
- 预算为 0 / mode=rules 时不发起 HTTP；
- `max_tokens` 来自 `llm_token_budget` 并传入真实请求；
- `auto_analyze` 默认 false，打开面板不自动调用模型；
- 真实付费模型评测 **未执行**，未产生外部费用；脚本与预算见 `docs/SIU_REAL_MODEL_EVALUATION_PLAN.md`。

## 9. 剩余问题

1. `support_text` 只是词面 bigram 守卫，不是语义蕴含；真实模型合理转述可能被误拒，复制证据短语也可能绕过。
2. `topic_matches` 只处理格式/近似字符串，不能解决“世界模型 vs world model”这类真正同义词；需要显式 alias 或人工映射。
3. `auto_analyze` 默认关闭改变 2.2 面板行为：打开面板不再自动产生新问题，必须显式分析或开启开关。
4. 缺口证据失效后旧 gap 仍在表中；`state()` 已脱敏并标 blocked，但数据库仍保留旧描述（本地可见，不出站）。
5. `MemoryStore` 去重改为同 sensitivity 才合并，可能改变旧数据去重结果；需要发布说明。
6. 真实模型质量、成本、延迟未验证；30 例合成评测不能证明真实用户体验。
7. 真实 8787 实例未做升级演练。

## 10. 真实实例升级准备状态

- 未停止、未替换、未迁移 `127.0.0.1:8787`。
- 已完成只读识别：真实实例为 2.1 后期代码 `bd9da6d`，运行目录 `C:\Users\DBY\Desktop\SIU-lines\ui-prototype`，PID 7824，端口 8787；守护任务 `SIU Guard`；桌面壳 PySide6 `6.11.2`（pywebview 未安装）。
- 已完成一致性备份：`C:\Users\DBY\Desktop\SIU-lines\upgrade_backups\2.2.1-prep-20261204-093702`，12 个文件，SQLite Backup API，`integrity_check=ok`，`memories=4`、`proactive_questions=9`。
- 已完成迁移 dry-run：在备份副本上建 5 张 `understanding_*` 表，旧数据保留，`integrity_check=ok`，`auto_analyze=False`。
- 已完成 2.2.1 隔离启动：端口 8899，`/health` 200、`/` 200、`manifest.webmanifest` 200，未调用模型；已停止隔离进程。
- 未验证：真实实例停换、PWA 离线旧壳、PySide6 桌面实开、回滚实跑。
- 回滚脚本 `tools/rollback_2_2_1.ps1` 默认 dry-run 已跑通；`-Execute` 未对真实实例执行。
- 详细步骤与回滚：`docs/SIU_2_2_1_UPGRADE_PLAN.md`。
- 升级确认入口：需用户明确确认后，才可停止/替换/迁移真实实例。

## 11. 尚未验证的能力

- 真实 LLM 语义质量与事实一致性；
- 多进程/多实例并发（当前只验证同库多 service 线程）；
- 移动端/Safari/Firefox；
- 真实用户数据迁移与回滚；
- SIU Studio（2.3，未开始实现）。
