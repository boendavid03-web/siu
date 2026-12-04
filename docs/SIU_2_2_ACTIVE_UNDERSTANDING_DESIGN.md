# SIU 2.2 · Active User Understanding 主动用户理解引擎

> 版本基线：`4980bdfc9557debf7fb8c82b1a3cb478869cb7ee`（2.1.1）
> 本文件描述 2.2 已实现的行为、接口和边界；不把设计意图写成已完成事实。

## 1. 一句话目标

让 SIU 从「记录 + 模板提问」升级为「从真实上下文发现理解缺口 → 受控地生成问题 → 把回答拆成可确认的事实/推断 → 反馈影响下一次选择」。优化目标不是提问数量，而是每个问题更可能帮助 SIU 正确理解用户。

## 2. 模块与职责

```
siu_understanding/
├── gaps.py               # 七类认知缺口检测 + gap 持久化
├── question_generator.py # 受控 LLM/规则问题生成 + Schema/证据/重复校验
├── answer_extractor.py   # 回答的结构化提取（LLM + 确定性兜底）
├── feedback.py           # 反馈存储、主题冷却、轻量优先级偏置
└── service.py            # 编排：上下文权限、预算、生成、回答、确认、状态
```

`siu_proactive.py` 继续作为**唯一投递策略层**：总开关、暂停、静默时段、每日配额、主题黑白名单、永久/临时静音、来源权限、冷却、过期、展示幂等。LLM 只能产生候选，不能决定是否投递。

## 3. 认知缺口

`understanding_gaps` 表字段：`gap_id,user_id,gap_type,topic,dimension,key,description,evidence_ids,evidence_summary,confidence,priority,status,last_asked_at,created_at,updated_at`。
唯一 open 索引：`(user_id,gap_type,topic,key)`，避免同一主题每轮刷新重复堆积。

七类：

| 类型 | 触发 | 说明 |
|---|---|---|
| `missing` | 12 维画像为空 | 只作为候选；没有证据时规则问题不会硬造 |
| `uncertain` | 未确认且置信度 < 0.65，且有 memory_ids | 问题措辞为「我之前推断过…准确吗」 |
| `stale` | 条目超过 45 天未更新/已过期 | 需要用户确认是否仍有效 |
| `conflict` | 45 天内存在 `correct` 历史 | 旧值与新值冲突 |
| `changing` | 近 14 天实体频次 ≥ 3 且此前较少 | 只能写成「假设」，不得断言用户已改变方向 |
| `unfinished` | task 超 10 天、goal_long 超 30 天未更新 | 追问进度/阻碍 |
| `unexplored` | 30 天内实体 ≥ 4 且画像无对应 | 询问是否记为长期关注 |

检测尊重 `suppressed` 维度与 `denied` 画像；被禁止推断的维度不再生成缺口。

## 4. 问题生成契约

模型只接收 `Context Core` 已授权的条目（记忆 + 部分画像），提示中显式给出可用 `evidence_ids`。输出必须通过：

1. 字段白名单（禁止 `system/prompt/permissions/tools/command` 等）；
2. `question` 8–140 字，`why` 必填，枚举 `topic/gap_type/dimension`；
3. `evidence_ids` 非空且必须来自本次实际提供的 ID（不得虚构来源）；
4. 主题不得为空/含控制字符；真正的黑白名单与静音由策略层判定；
5. 与近 30 天问题 `difflib ≥ 0.85` 判重复；同主题 30 天内已有 pending/answered/skipped 也先不重复；
6. 生成后再过一次来源权限、`suppressed`、`denied`、主题冷却；
7. 任何模型异常（Key 未配置、超时、畸形 JSON、预算耗尽、全被拒）都降级到规则；规则只在有真实证据时出题。

模型失败不影响 `/chat` 与既有业务。

## 5. 回答理解

`answer()` 不再把回答原文机械写记忆。流程：

1. 用 `claim_answer` 做并发抢占（`pending → answering`），重复点击不会重复写；
2. `auto_save=false` 或 `auto_extract=false`：只把问题标为 answered，不写记忆/画像；
3. 结构化提取：记忆候选、画像候选、已解决/剩余缺口、冲突、最多一个追问；
4. 不确定表达（还没确定/可能/暂时）强制 `explicit=false`，置信度封顶；不得写成确定事实；
5. 已确认画像不会被未确认推断覆盖（`UserModelStore.upsert` + `_persist_extraction` 双重保护）；
6. `require_confirm=true` 时先写 `pending_confirm`，用户确认后才落库；
7. 记忆写入用 `external_id=proactive:<qid>:<i>` 幂等；画像更新与问题状态在同一流程收口，异常时回滚为 pending；
8. 最多追加一层追问；用户出现「不想/别问/跳过/结束这个话题」直接停止；追问仍计入配额与权限检查。

## 6. 反馈学习

`understanding_feedback` 以 `(qid,verdict)` 唯一，支持：

- `helpful`：主题偏置 `+0.03 × min(count,3)`；
- `unnecessary/too_frequent/wrong/already_answered`：负偏置，`too_frequent` 冷却 7 天，`unnecessary` ≥2 冷却 14 天；
- `mute_topic`：永久静音该主题；
- 总偏置区间 `[-0.2, +0.08]`，只影响候选排序，不改变已确认事实；
- `feedback_learning=false` 时偏置与冷却恒为 0，可随时关闭。

统计倾向不是人格事实；反馈只用于「这个问题类别值不值得再问」。

## 7. 成本与后台

`understanding_settings` 持久化：模式（rules/llm/hybrid）、每日模型调用上限、单次 token 预算、每轮问题数、冷却分钟、追问开关、自动提取、自动保存、确认、反馈学习。

`understanding_llm_calls` 记录用途/估算 token/成败；`understanding_runs` 记录上下文指纹与结果。相同指纹在冷却期内直接复用，不重复调用；页面刷新、重复 `/proactive/queue`、重复 `/proactive/next` 不会消耗额度。预算为 0 时自动走规则。

## 8. HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/understanding/state` | 缺口、最近新增/待确认/纠正/否认/抑制、反馈、问题、预算 |
| GET | `/understanding/settings` | 2.2 设置 |
| POST | `/understanding/settings` | 部分更新，落 SQLite |
| POST | `/understanding/analyze` | `{force?,trigger?}`，返回 gaps/generated/persisted/llm_called/rejected/budget |
| POST | `/proactive/feedback` | `{qid,verdict,note?}` |
| POST | `/proactive/confirm` | `{qid,accept}`，处理 pending_confirm |
| POST | `/proactive/answer` | 优先走 `UnderstandingService.answer`，保留旧字段兼容 |

`/proactive/queue`、`/proactive/next` 会在原有候选生成后尝试一轮主动分析；模块不可用/模型失败时吞异常降级，不影响旧队列。

## 9. 前端

- 主动提问中心：概览（缺口/预算/反馈）、问题卡片显示「为什么问」「证据条数/来源标识」「模型/规则/追问」「预期更新」，支持有帮助/没必要/太频繁/已回答/理解有误/不再问；
- AI 眼中的我：新增「SIU 最近对你的理解」区块，展示最近新增、尚待确认、用户纠正、还需要了解；
- 设置：规则/智能/混合、每日模型调用、每轮上限、冷却、追问、自动提取、自动保存、确认、反馈学习；
- 视觉沿用现有卡片/徽标体系，不引入新框架。

## 10. 隐私与安全

- LLM 生成只走 `Context Core` + `ProvenancePolicy`，不直接读全量记忆；
- 回答提取同样按出站策略过滤，模型不能执行命令；
- 证据逐条 `check_memory`，多来源继承最严格权限；任一来源禁用/删除/替代/类型不允许/敏感不允许/无法解析 → 整条不投递；
- 投递前重新验证来源，已生成但未投递的问题在来源禁用后进入 `blocked_pending`；
- `source=inferred` 且缺 `memory_ids` 的画像默认不自动注入后续模型请求；新增推断必须保留生成依据；
- 本轮没有用「原文字符串遮盖」作为唯一防线；权限判定在结构化条目层完成。

## 11. T01–T22 覆盖

| 编号 | 验收点 | 证据 |
|---|---|---|
| T01 | 真实可追溯上下文生成个性化问题 | `test_understanding_core.T01`、`test_understanding_http.closed_loop`、E2E E02 |
| T02 | 模型不能虚构用户经历 | `T02 fabricated_evidence` |
| T03 | 不确定表达不写成确定事实 | `T03` |
| T04 | 识别新旧冲突 | `T04 conflict_gap` |
| T05 | 已确认画像不被未确认推断覆盖 | `T05` |
| T06 | 关闭自动保存后不静默持久化 | `T06`、HTTP `auto_save_off` |
| T07 | 模型失败正常降级 | `T07`、HTTP `model_failure` |
| T08 | 重复刷新不重复调用 | `T08`、HTTP `repeat_refresh` |
| T09 | 重复问题抑制 | 单元 `T09` + `duplicate_topic` |
| T10 | 每日配额真实生效 | `T10` |
| T11 | 静音主题不通过智能生成复活 | `T11` |
| T12 | 否认画像不复活 | `T12` + `suppressed_or_denied` |
| T13 | 敏感来源不外发 | HTTP `outbound_capture` |
| T14 | 多来源派生继承最严格权限 | `T14` |
| T15 | 来源禁用后阻断已生成未投递问题 | `T15`、HTTP `disabled_source` |
| T16 | 拒绝追问后立即停止 | `T16` |
| T17 | 反馈影响未来优先级 | `T17` |
| T18 | 多账号隔离 | `T18` |
| T19 | 并发回答不重复记录 | `T19` |
| T20 | Chromium 完整主动理解闭环 | `tests/e2e/e2e_2_2.py` 8/8 |
| T21 | 重启后缺口/反馈/配置不丢 | `T21` |
| T22 | 成本上限与冷却生效 | `T22`、HTTP `repeat_refresh` |

## 12. 已知限制

- 合成评测使用脚本模型，不能替代真实模型语义能力评测；本轮未获授权调用真实模型做付费评测。
- 启发式评分不是经过校准的信息增益概率；置信度也只是排序信号。
- 主题从固定枚举放宽为「非空、无控制字符」；真正的黑白名单/静音由策略层负责，模型仍不能扩大权限。
- 真实 8787 实例未停、未写、未迁移；升级演练与 WAL 一致性备份方案在 `docs/SIU_2_1_1_UPGRADE_PLAN.md` 框架下另行执行。
- 前端只做桌面 Chromium 验证；移动端/其他浏览器未验证。

## 13. 2.2.1 设计增量：递归来源与可恢复保存

### 13.1 递归 provenance

记忆 `structured_data.provenance`：

```json
{"origin": "user_answer|model_inference|...", "parents": ["m_..."],
 "question_id": "q_...", "gap_id": "g_..."}
```

`ProvenancePolicy.check_memory()` 不仅检查当前行，还递归检查 `parents`：

- 任一父来源 status 非 active、usage_enabled=0、类型不允许、敏感不允许、缺失、查询异常 → 整条拒绝；
- 循环引用、深度 >8、父来源 >32 → fail-closed；
- `origin=user_answer` 且无 parents 的直接陈述可作为独立来源；其他“派生但无 parents”拒绝；
- 去重只匹配 active + usage_enabled=1 + 同 sensitivity；`external_id` 重试幂等并合并 parents，避免重新生成 ID 绕过。

### 13.2 缺口与提示词

- `GapDetector(policy=...)` 在生成前过滤记忆/画像/旧值；`conflict` 不再把旧值原文写进描述。
- `UnderstandingService._gap_evidence_allowed`：gap 的任一 memory evidence 不可用 → 整条不进入提示词；持久化 gap 仅用于 UI，`state()` 标记 blocked 并脱敏。
- `QuestionGenerator._rank_gaps`：证据型缺口优先于空画像；`support_text` 词面 bigram 守卫只防“真实 ID + 完全编造”，不是语义蕴含。

### 13.3 保存与恢复

- `proactive_questions.claimed_at/claimed_from`；启动时回收 >15 分钟的 `answering`。
- `answer/confirm` 的写入失败返回 `save_failed/saved=false/errors`，问题保持可重试；不再用 `saved=true` 掩盖异常。
- `confirm` 必须显式布尔 `accept`，并同时满足服务端 `auto_save` 与 `allow_memory`。
- 没有跨模块单一事务；采用 claim + 幂等 + 失败释放 + 启动恢复。

### 13.4 预算与低打扰

- `_llm_call` 在 HTTP 前 `BEGIN IMMEDIATE` 预占；失败调用保留 `ok=0` 计入额度；`max_tokens` 传入真实请求。
- `auto_analyze` 默认 false；打开面板不自动调用模型。

### 13.5 2.2.1 已知限制

- 词面守卫不是语义蕴含；真实模型合理转述可能误拒，复制证据短语可能绕过。
- 主题匹配只处理格式/近似字符串，不解决中英文同义词。
- 去重规则变化可能影响旧数据；需要发布说明。
- 旧 blocked gap 的原始描述仍留在本地 SQLite 表中，但不出站、`state()` 已脱敏。
