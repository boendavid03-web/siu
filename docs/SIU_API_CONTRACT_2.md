# SIU 2.0 内部接口契约（并行开发用）

> **2.1 提示（2026-12-04）**：本文件保留 2.0 语义。2.1 的真实接口以
> [`docs/api_contract_2_1.json`](api_contract_2_1.json) 为准，并由
> `tests/test_api_contract.py` 校验与源码一致。2.1 主要变化：
>
> - `POST /memory/usage {memory_id, enabled}`：模型使用权限，独立于 `status`；
>   `/memory/delete|restore` 只表达生命周期。
> - `POST /profile/deny`、`POST /profile/suppress`、`GET /profile/suppressed`；
>   `/profile/snapshot` 增加 `denied / denials / suppressed`。
> - `POST /proactive/unmute`；`/proactive/mute` 支持 `permanent:true`；
>   `/proactive/queue` 增加 `pending_all / blocked_pending / counts / policy`。
> - `GET|POST /privacy/settings`；`/health` 增加 `runtime`。
> - `GET /export/bundle`、`POST /import/bundle`。
> - `/chat` 的 `memory_types` 三态语义（缺失/空/非法），SSE `context_used`
>   增加 `items` 与 `dropped` 计数（保留 `memory_used` 兼容）。
> - 旧文档里的 `/memory/create`、`/privacy/policy`、`/proactive/queue.pending`
>   **不存在**；对应正式接口见 JSON 契约的 `planned` 说明。

> 本文件是三个并行开发单元之间的唯一契约。任何一方不得修改其他方拥有的文件。
> 文件所有权（硬约束）：
> - `siu_deepseek_proxy.py`、`SIU对话原型.html`、`.gitignore`、`docs/SIU_2_ROADMAP.md` 等汇总文档 —— 主线程所有
> - `siu_memory/**`、`tests/test_memory_*.py` —— 记忆引擎开发单元
> - `siu_user_model.py`、`siu_proactive.py`、`tests/test_profile_*.py`、`tests/test_proactive_*.py` —— 认知层开发单元
> - `docs/SIU_ARCHITECTURE.md`、`docs/SIU_MEMORY_DESIGN.md`、`docs/SIU_USER_MODEL_DESIGN.md`、`docs/SIU_PROACTIVE_ENGINE_DESIGN.md`、`docs/SIU_CUSTOM_MODULE_DESIGN.md`、`docs/SIU_SECURITY_AND_PRIVACY.md` —— 文档单元

## 0. 运行环境

- Python 解释器（唯一）：`python`（3.10，sqlite 3.35.5，FTS5 可用）
- 代码根：`%USERPROFILE%\Desktop\SIU-lines\ui-prototype\`
- 真实实例 8787 正在运行：**禁止停止、重启、替换、向其写入任何数据**
- 隔离测试只用临时目录（`tempfile.mkdtemp()`）或 `_ppt_demo\` 副本；不得读写 `siu_state.json`、`user_states\`、`siu_auth.json`、`siu_invites.json`、`settings.json`、`pushes_queue.json`

## 1. 记忆引擎 `siu_memory`（Python 包）

```python
from siu_memory import MemoryStore
store = MemoryStore(db_path, user_id)     # db_path: Path/str；user_id: str（必填，所有查询强制按 user_id 隔离）
```

### 1.1 数据模型（SQLite 表 `memories`）

| 字段 | 类型 | 说明 |
|---|---|---|
| memory_id | TEXT PK | `m_` + uuid4 hex |
| user_id | TEXT NOT NULL | 账号隔离键 |
| memory_type | TEXT NOT NULL | semantic / episodic / preference / goal / task / reflection / interaction |
| content | TEXT NOT NULL | 自然语言陈述（1–2000 字） |
| structured_data | TEXT | JSON 字符串，可为 `{}` |
| source | TEXT | 来源标识，如 `chat`、`legacy:siu_state`、`manual`、`proactive` |
| external_id | TEXT | 迁移幂等键（旧数据 id） |
| created_at / updated_at / last_accessed_at | TEXT | ISO8601 |
| importance | REAL 0..1 | 重要度，参与排序 |
| confidence | REAL 0..1 | 置信度 |
| sensitivity | TEXT | normal / private / sensitive |
| status | TEXT | active / superseded / deleted |
| related_entities | TEXT | JSON 数组字符串 |
| supersedes | TEXT | 被本条替代的旧 memory_id |
| embedding_version | TEXT | 预留，默认 `''` |
| access_count | INTEGER | 检索命中次数（衰减用） |

附加表：`memory_history`（每次 update/delete/supersede 前写入旧值快照）、`memories_fts`（FTS5 external content，含 content 与 related_entities；`tokenize='unicode61'` 对中文按字符切分不够好，额外处理：content 写入时把中文按 2-gram 展开到 `content_ngram` 列参与检索）。
索引：`(user_id, status, memory_type)`、`UNIQUE(user_id, source, external_id) WHERE external_id IS NOT NULL`。

### 1.2 公开 API（签名固定，后端按此调用）

```python
store.add(memory_type, content, *, structured=None, source="chat", external_id=None,
          importance=0.5, confidence=0.7, sensitivity="normal", entities=None,
          supersedes=None, dedupe=True) -> dict          # 返回新行；dedupe=True 时同 user 同类型高相似内容直接返回旧行并 updated_at 刷新
store.get(memory_id) -> dict | None                       # 仅本 user
store.update(memory_id, *, content=None, importance=None, confidence=None,
             sensitivity=None, status=None, structured=None) -> dict
store.delete(memory_id, hard=False) -> bool               # 默认软删除 status='deleted'，可 restore
store.restore(memory_id) -> bool
store.search(query, *, types=None, since=None, until=None, limit=20,
             token_budget=1200, include_superseded=False) -> dict
       # 返回 {"items":[row...], "total": int, "tokens_used": int, "truncated": bool, "strategy": "fts5|like|hybrid"}
       # 排序：0.55*相关性 + 0.25*importance + 0.10*新近度 + 0.10*访问频次；衰减只降权不删除
store.list(*, types=None, status="active", limit=100, offset=0, since=None, until=None,
           q=None) -> dict   # {"items":[...], "total": int}
store.get_history(memory_id) -> list[dict]
store.stats() -> dict            # {"total":int,"by_type":{...},"by_status":{...},"db_bytes":int}
store.export_all() -> dict       # 含 deleted；结构 {"schema_version":1,"user_id":...,"exported_at":...,"memories":[...]}
store.import_all(data, *, dry_run=False) -> dict   # {"added":int,"skipped":int,"updated":int}
store.find_conflicts(memory_type, content, threshold=0.75) -> list[dict]   # 同 user 同类型候选冲突（实体重叠 + 字符相似度）
store.supersede(old_id, new_id) -> bool
```

### 1.3 迁移

```python
from siu_memory.migration import migrate_state_memories
migrate_state_memories(store, state: dict, *, dry_run=False) -> dict
# 读 state["memories"]: [{id,text,section,ts}]，section→memory_type 映射（偏好→preference、方向→semantic、方式→preference、状态→episodic、其他→semantic）
# 幂等：external_id = 旧 id；已存在则 skipped；dry_run 只统计不写
# 返回 {"found":int,"added":int,"skipped":int,"invalid":int,"dry_run":bool}
```

CLI：`python -m siu_memory.migration --state <state.json> --db <db> --user-id <uid> [--dry-run]`

### 1.4 测试要求（必须真跑，输出贴进交付）

`tests/test_memory_engine.py`：
1. 1000 条合成记忆（七类各若干，中英混合），检索"具身智能 世界模型"能命中已知 3 条且 top1 正确；记录耗时。
2. 时间过滤、类型过滤、token_budget 截断（`tokens_used <= budget`）。
3. 重复 add 不产生第二行。
4. 旧偏好被新偏好 supersede：旧行 status='superseded'，默认检索不返回，`include_superseded=True` 能返回，supersedes 链正确。
5. 软删→restore→可检索；hard delete 后不可见但 history 仍在。
6. 账号隔离：两个 user_id 同库，A 搜不到 B 的任何行（list/search/stats 都验证）。
7. 衰减只降权：构造 last_accessed 很旧、access_count=0 的行，仍在结果里但排序靠后。

`tests/test_memory_migration.py`：
1. 用构造 state（5 条，含 1 条非法 caused by text 为空）迁移：added=4 invalid=1。
2. 再跑一次：added=0 skipped=4（幂等）。
3. 原内容逐字一致（text/content 相等）、ts 保留到 created_at。
4. 迁移失败回滚：db 只读/路径不可写时抛错且不留下半截数据（用事务）。

## 2. 用户模型 `siu_user_model.py`

```python
from siu_user_model import UserModelStore
um = UserModelStore(db_path, user_id)
um.upsert(dimension, key, value, *, source="inferred|user|memory", memory_ids=None,
          confidence=0.6, confirmed=False, valid_from=None, expires_at=None) -> dict
um.list(dimension=None, *, include_deleted=False) -> dict  # {"items":[...]}
um.confirm(entry_id) / um.correct(entry_id, value) / um.delete(entry_id, reason=None)
um.snapshot() -> dict      # {"dimensions":{dim:[entries]},"updated_at":...}
um.history(entry_id=None, *, since=None) -> list[dict]     # 变更历史（含旧值）
um.gaps() -> list[dict]    # 缺失维度 → [{"dimension","key","question","priority"}]
um.stale(days=90, now=None) -> list[dict]
um.timeline(days=30, now=None) -> list[dict]  # “我最近一个月在关注什么”类问题
um.answers_to_history_questions(now=None) -> dict  # 固定 6 问的答案（见文档）
```
维度固定：`basic / role / interest_long / interest_short / project / goal_long / goal_short / skill / habit / interaction_pref / idea / experience`。
每条必须带 `source`、`updated_at`、`confidence`、`confirmed`。

## 3. 主动引擎 `siu_proactive.py`

```python
from siu_proactive import ProactiveEngine
pe = ProactiveEngine(db_path, user_id, user_model, memory_store)
pe.settings() / pe.update_settings({...})   # enabled, max_per_day, quiet_start, quiet_end, allow_topics[], block_topics[], auto_save, require_confirm, paused
pe.generate_candidates(now=None) -> list[dict]  # {"id","question","why","topic","expected_update","score","score_parts":{...},"type"}
pe.select_next(now=None) -> dict | None         # 应用评分+每日配额+静默时段+主题黑白名单；返回 {"candidate","reason"} 或 None
pe.answer(qid, answer_text, *, auto_save=None) -> dict   # 抽取信息→写 memory(user_model 同步)；返回 {"saved_memory_ids":[...],"profile_updates":[...]}
pe.skip(qid) / pe.mute_topic(topic, days=30) / pe.queue() -> dict  # {"pending":[...],"answered":[...],"skipped":[...],"muted":[...]}
```
评分规则（透明可解释，先规则后 LLM）：`score = 0.30*相关性 + 0.25*信息增益 + 0.15*时间敏感 + 0.10*任务帮助 - 0.15*打扰成本 - 0.10*隐私敏感 - 0.20*已回答过`，各项 0..1，score_parts 必须返回。
候选来源：用户模型 gaps、stale 条目、记忆里高频重复主题（7 天内 ≥3 次）、未完成任务（>7 天未动）、长期目标 30 天未更新。

## 4. 后端 HTTP 端点契约（主线程实现，前端按此对接）

统一：全部要求登录会话（Cookie `siu_session` 或 `X-SIU-Token`），失败 401 `{"ok":false,"error":"请先登录"}`；`user_id` 一律从会话取，**请求体里的 user_id 一律忽略**。

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| GET | `/memory/list` | `?type=&status=active&q=&limit=50&offset=0` | `{ok,total,items:[{memory_id,memory_type,content,importance,confidence,sensitivity,status,source,created_at,updated_at,last_accessed_at,supersedes}]}` |
| GET | `/memory/search` | `?q=&types=a,b&token_budget=1200&limit=20` | `{ok,items,total,tokens_used,truncated,strategy}` |
| POST | `/memory/add` | `{content,memory_type,importance?,sensitivity?,source?}` | `{ok,memory}` |
| POST | `/memory/update` | `{memory_id,content?,importance?,sensitivity?,status?}` | `{ok,memory}` |
| POST | `/memory/delete` | `{memory_id}` | `{ok}` |
| POST | `/memory/restore` | `{memory_id}` | `{ok}` |
| GET | `/memory/history` | `?memory_id=` | `{ok,items}` |
| GET | `/memory/stats` | — | `{ok,total,by_type,by_status,db_bytes}` |
| GET | `/memory/export` | — | `{ok,data:{schema_version,user_id,exported_at,memories}}` |
| POST | `/memory/import` | `{data,dry_run?}` | `{ok,added,skipped,updated}` |
| POST | `/memory/migrate` | `{dry_run?}` | `{ok,found,added,skipped,invalid,dry_run}` |
| GET | `/profile/snapshot` | — | `{ok,dimensions,updated_at}` |
| GET | `/profile/history` | `?entry_id=&since=` | `{ok,items}` |
| POST | `/profile/confirm` | `{entry_id}` | `{ok,entry}` |
| POST | `/profile/correct` | `{entry_id,value}` | `{ok,entry}` |
| POST | `/profile/delete` | `{entry_id}` | `{ok}` |
| GET | `/profile/timeline` | `?days=30` | `{ok,items}` |
| GET | `/profile/gaps` | — | `{ok,items}` |
| GET | `/proactive/queue` | — | `{ok,pending,answered,skipped,muted}` |
| GET | `/proactive/next` | — | `{ok,candidate|null,reason}` |
| POST | `/proactive/answer` | `{qid,answer,auto_save?}` | `{ok,saved_memory_ids,profile_updates}` |
| POST | `/proactive/skip` | `{qid}` | `{ok}` |
| POST | `/proactive/mute` | `{topic,days?}` | `{ok}` |
| GET | `/proactive/settings` | — | `{ok,settings}` |
| POST | `/proactive/settings` | settings 字段 | `{ok,settings}` |

`/chat` 扩展：请求体可带 `use_memory:true` 与 `memory_budget`（默认 900 tokens）；服务端从会话用户检索后注入 system，并通过 SSE 事件 `{"memory_used":[{"memory_id","content"}...]}` 告知前端。默认 `use_memory` 缺省 = true（有会话时）。

## 5. 前端面板（`SIU对话原型.html` 内实现，主线程或前端单元所有）

新增路由/板块：`#memory`（个人记忆）、`#profile`（AI 眼中的我）、`#proactive`（主动提问中心）。
要求：真实 fetch 上述端点；空态给"还没有记忆，去聊两句"；每条记忆显示类型徽标/重要度/来源/时间；支持改、删、恢复、按类型筛选、搜索；AI 眼中的我按维度分组，显示来源、置信度、"已确认/未确认"、"已过期"，可确认/纠正/删除；主动提问中心显示问题、为什么问、回答会更新什么，可回答/跳过/不再问。
禁止占位假数据；接口失败显示错误条，不伪造内容。
