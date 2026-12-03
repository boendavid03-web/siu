# SIU 2.1 接口契约（人读版 · 唯一依据）

版本：v2.1-final ｜ 日期：2026-12-04 ｜ 对应代码：`feature/siu-2.1-integration`
机器可读版本：`docs/api_contract_2_1.json`，由 `tests/test_api_contract.py` 校验"文档有、代码也必须有"。

## 0. 通用约定

- 只监听 `127.0.0.1`；`Host` 必须命中 `127.0.0.1 / localhost / [::1]`（或 `SIU_ALLOWED_HOSTS`），否则 403。
- 身份：单用户模式（默认）无需 token，`user_id=u_local`；多账号模式需 `X-SIU-Token` 或 `siu_session` Cookie。
- 响应统一 `{"ok": true, ...}` / `{"ok": false, "error": "..."}`。
- 错误码：400 参数错；401 未登录；403 Host/跨站；404 不存在；409 `_rev` 冲突；428 缺 `_rev`；503 认知层模块缺失。

## 1. 健康、状态、鉴权

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | `ok, model, provider, base_url, key_configured, runtime{scope, reason, policy}` |
| GET | `/auth/me` | `single_user, user, account_count` |
| GET | `/auth/accounts` | 账号列表 |
| POST | `/auth/login`、`/auth/register`、`/auth/logout` | 2.0 行为不变 |
| GET/POST | `/state` | 带 `_rev` 乐观锁；缺 `_rev` → 428，不匹配 → 409 |

`runtime.scope` 只按 base_url 是否回环判定 `local|remote|unknown`，`reason` 明写"回环也可能是转发到远程的代理"；它不是对物理推理位置的承诺。

## 2. 记忆 `/memory/*`

### 2.1 字段

| 字段 | 说明 |
|---|---|
| `memory_id` | 主键，稳定不变 |
| `memory_type` | `semantic / episodic / preference / goal / task / reflection / interaction` |
| `content` | 正文（≤4000 字） |
| `importance` / `confidence` | 0–1 |
| `sensitivity` | `normal / sensitive` |
| `status` | 生命周期：`active / superseded / deleted` |
| **`usage_enabled`** | **模型使用权限**：1 允许、0 禁止（2.1 新增，与 status 正交） |
| `usage_updated_at` | 权限最近变更时间 |
| `participates` | 派生值 = `status=='active' and usage_enabled`（只读） |
| `source` / `external_id` / `supersedes` | 来源与迁移幂等键 |
| `created_at` / `updated_at` | ISO8601 |

`status` 与 `usage_enabled` **禁止互相表达**：删除 ≠ 禁止参与，过期 ≠ 敏感。

### 2.2 读

| 方法 | 路径 | 参数 | 响应 |
|---|---|---|---|
| GET | `/memory/list` | `type`（或 `types` 逗号分隔）、`status`、`limit`、`offset`、`q` | `{ok,total,items[]}`，**包含被禁用的记忆**（管理面板要能看到） |
| GET | `/memory/search` | `q`、`types`、`limit`、`token_budget` | 默认只返回 `usage_enabled=1` 且 active 的记忆 |
| GET | `/memory/stats` | — | `{ok,total,by_type,by_status,db_bytes,usage_disabled}` |
| GET | `/memory/history` | `memory_id` | `{ok,items[{action,snapshot,changed_at}]}`；action 含 `usage_enable/usage_disable` |
| GET | `/memory/export` | — | `{ok,memories[],history[]}` |

### 2.3 写

| 方法 | 路径 | 请求 | 说明 |
|---|---|---|---|
| POST | `/memory/add` | `{content, memory_type?, importance?, sensitivity?, source?, supersedes?}` | `supersedes` 把旧条置 `superseded` |
| POST | `/memory/update` | `{memory_id, content?, importance?, sensitivity?}` | 写历史快照 |
| **POST** | **`/memory/usage`** | `{memory_id, enabled: bool}` | **只改模型使用权限**；不改 status/ID/created_at |
| POST | `/memory/delete` | `{memory_id, hard?}` | 生命周期软删（`status=deleted`）；**不再用于"禁止参与"** |
| POST | `/memory/restore` | `{memory_id}` | 只把 `deleted→active`；**不会**把 `usage_enabled` 改回 1 |
| POST | `/memory/import` | `{memories[], dry_run?}` | `{found,added,skipped,invalid}` |
| POST | `/memory/migrate` | `{dry_run?}` | 从旧 JSON state 迁移（只补缺失，不覆盖） |

不变量（测试覆盖）：

- 禁用后：仍 active、仍能在 `/memory/list` 看到、仍能 `q` 搜到；`/memory/search` 与 `/chat` 不再返回。
- 恢复后：同一 `memory_id`、同一 `created_at`，`status` 不变，仅当其他隐私/检索条件满足时重新进入上下文。
- 已 `deleted` 的记忆：`/memory/usage {enabled:true}` 返回 200，但 `participates=false`，不复活。

## 3. 画像 `/profile/*`

| 方法 | 路径 | 参数 | 响应 |
|---|---|---|---|
| GET | `/profile/snapshot` | — | `{ok,dimensions,confirmed_dimensions,denied[],denials[],suppressed[]}` |
| **POST** | **`/profile/deny`** | `{entry_id, reason?}` | `{ok,denied{entry_id,dimension,key,denied_at}}`；维度/键由服务端查 |
| **POST** | **`/profile/suppress`** | `{dimension, enabled, reason?}` | `{ok,suppressed}`；关闭该维度自动推断，用户手填条目保留 |
| **GET** | **`/profile/suppressed`** | — | `{ok,items[],denied[]}` |
| POST | `/profile/confirm` / `correct` / `delete` | 2.0 行为 | 2.0 语义不变 |
| GET | `/profile/history` / `timeline` / `gaps` | 2.0 参数 | timeline 会剔除被禁用记忆产生的变更 |

四态：`confirmed`（用户确认）/ `inferred`（模型推断）/ `superseded`（过时）/ `denied`（用户否认），均为后端持久化状态。

否认规则：

- tombstone 唯一键 `(user_id, dimension, canonical_key)`；换 `entry_id`、重启、清 localStorage、换浏览器都不复活。
- 原始记忆可保留，但不得再作为该画像的替代事实注入。
- 新证据只能产生"待确认候选"，不能自动恢复原结论。
- `source=user` 的写入可撤销否认（用户主动覆盖），`source=inferred|memory` 命中即返回 `None`。

## 4. 主动提问 `/proactive/*`

| 方法 | 路径 | 请求/参数 | 响应 |
|---|---|---|---|
| GET | `/proactive/queue` | — | `{ok,pending,pending_all,blocked_pending,answered,skipped,muted,counts,policy}` |
| GET | `/proactive/next` | — | `{ok,candidate|null,reason}`，与 queue 共用策略 |
| GET/POST | `/proactive/settings` | `enabled,paused,max_per_day,quiet_start,quiet_end,allow_topics,block_topics` | `{ok,settings}` |
| POST | `/proactive/answer` | `{qid, answer}` | `{ok,saved_memory_ids,profile_updates}` |
| POST | `/proactive/skip` | `{qid}` | `{ok}` |
| **POST** | **`/proactive/mute`** | `{topic, days?, permanent?}` | `{ok}`；`permanent=true → until_at=null` |
| **POST** | **`/proactive/unmute`** | `{mute_id}` 或 `{topic}` | `{ok,removed}` |

`counts = {candidates_count, eligible_pending, blocked_count, answered, skipped, muted}`；`policy = {status, reason, ...}`，`status ∈ disabled|paused|quiet_hours|daily_quota_exhausted|enabled`。

- `pending` 只含当前策略可见项（暂停/静默/额度用尽时为空）；`pending_all` 是内部候选；`blocked_pending` 带 `block_reason`（`blocked_topic / not_in_allowlist / muted_topic / expired`）。
- 额度按"实际展示/回答"计数，刷新页面不加额度。
- 解除静音只恢复资格，不补发历史问题。

## 5. 对话 `/chat`（SSE）

请求体同 2.0，新增/变更：

| 字段 | 语义 |
|---|---|
| `use_memory` | `false` → 所有长期记忆注入路径关闭（含画像派生、摘要、标题、主动提问） |
| `memory_types` | 缺失/`null`=不限；`[]`=零类型（**不回退全量**）；数组=只这些；非法值忽略；服务端白名单只能进一步收窄 |
| `memory_budget` | 记忆块 token 预算上限 |

**`memories` 字段已废弃**：发送不报错但被忽略；SQLite `MemoryStore` 是唯一事实来源。

类型级限制覆盖派生块：只允许某些 `memory_types` 时，来源类型全部不在允许集合内的画像条目与对应时间线变更也会被剔除（`dropped.reason=memory_type`）；`use_memory=false` 时画像与时间线一并关闭（`dropped.reason=use_memory_off`）。

### 5.1 派生信息的来源规则（2.1.1）

画像、时间线等派生块按 **全部来源** 判定，任一来源不通过则整条不发送：

| `dropped.reason` | 含义 |
|---|---|
| `usage_disabled` | 至少一个来源记忆 `usage_enabled=0` |
| `source_lifecycle` | 至少一个来源是 deleted / superseded |
| `memory_type` | 至少一个来源类型不在允许集合 |
| `privacy` | 至少一个来源敏感等级不允许（远程默认只 normal） |
| `provenance_missing` | 有 `memory_ids` 但查不到记录；或 `source=memory` 却没有来源 ID |
| `provenance_unavailable` | 权限查询异常（fail-closed，不放宽） |

- 多来源不会"删掉受限来源后继续发送融合内容"。
- 用户独立填写（`source=user`，无 `memory_ids`）不参与该判定。
- 时间线逐条独立判定，不依赖画像是否进入上下文。
- 实现：`siu_context/provenance.py::ProvenancePolicy`；`MemoryStore.get_many(ids)` 按 ID 批量查询，无固定条数窗口。

SSE 帧：`{"delta"}`、`{"attachments"}`、`{"file_refs"}`、`{"memory_used"}`（兼容保留）、`{"context_used"}`、`{"done":true}`。

`context_used` 结构（2.1）：

```json
{
  "local_model": true,
  "budget": 3000,
  "tokens": {"system": 5056, "memories": 210, "task": 0, "profile": 80,
             "schedule": 400, "timeline": 0, "interest": 200,
             "total": 890, "grand_total": 5946},
  "items": [
    {"id": "m_...", "type": "memory", "label": "用户偏好……",
     "reason": "按相关度与重要度检索命中", "source": "sqlite", "confirmed": true}
  ],
  "dropped": {"privacy": 1, "budget": 2, "disabled": 1, "type": 0},
  "dropped_items": [{"kind": "memory", "id": "m_...", "reason": "usage_disabled"}],
  "blocked": [{"kind": "memory", "id": "m_...", "reason": "remote_sensitive_memory"}],
  "memory": [], "profile": [], "task": [], "timeline": [],
  "blocks": []
}
```

- `items` 是权威，只含**真正进入 system** 的块；`type ∈ memory|profile|task|timeline`。
- `memory/profile/task/timeline` 数组仅做旧前端兼容，内容与 items 一致 —— 前端必须"若 `Array.isArray(items)` 则只用 items"，否则会重复计数。
- `dropped` 是计数，`dropped_items` 是明细（不含正文）；`blocked` 只给 id 与 reason，不给正文。
- `reason` 来自真实检索/策略依据，不编造模型内部推理。
- `tokens.grand_total = system + total`；启发式估算，不是计费口径。

## 6. 上下文预览 `/context/*`

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/context/preview` | 与 `/chat` 同 body，**不调用模型、不写库**，返回 `{ok,local_model,system_extra,context_used,memory_used}` |
| GET | `/context/sources` | `{ok,local_model,budget,sources[]}`；`available:false` 表示认知层缺失 |

用途：验证"如果现在发这条消息，模型会收到什么"，不消耗额度。

## 7. 隐私 `/privacy/*`（2.1 新增持久化）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/privacy/settings` | `{ok,settings{allow_memory, allowed_memory_types[], remote_sensitivity[], local_sensitivity[], temporary_grants[], policy}}` |
| POST | `/privacy/settings` | 部分更新；SQLite 持久化，重启/清缓存/换浏览器仍生效 |

默认：`allow_memory=true`、七类全允许、`remote_sensitivity=["normal"]`、`local_sensitivity` 全级别、`temporary_grants=[]`。

出站闸门（代码层，非 System Prompt）：

- 远程模型只发 `remote_sensitivity` 允许的级别；`sensitive` 默认不出远程。
- `allow_memory=false` → 记忆检索关闭，画像/时间线/摘要同路径关闭。
- 覆盖 `/chat` 各轮、`/title`、复盘、推送摘要、画像提取、主动提问、工具执行结果与后续工具轮次。
- 被过滤内容只记录条数与 id 后缀，不记正文。

## 8. 备份 `/export/bundle`、`/import/bundle`

- `GET /export/bundle` → `{ok,bundle{schema_version:2, memories[], profile{entries,denials,suppressions}, proactive{settings,mutes,questions}, privacy{settings}}}`
- `POST /import/bundle` → `{ok, dry_run, memories, profile, proactive}`（各段返回 found/added/skipped），幂等，不覆盖已有行

## 9. 文档里出现过但**从未实现**的路径

| 路径 | 正确做法 |
|---|---|
| `/memory/create` | `/memory/add` |
| `/proactive/queue.pending` | 是 `/proactive/queue` 的字段，不是接口 |
| `/privacy/policy` | 已合并进 `/privacy/settings` |
| `/profile/restore` | 不存在；否认后由用户重新填写（`source=user`）覆盖 |

## 10. 2.2 待办（已知缺口）

1. 单条记忆的"临时授权"只有数据与判定，没有 UI。
2. `sensitivity` 只有 `normal|sensitive`，"private"目前只是远端策略收紧，不落到记忆字段。
3. 附件"读取"与"发往远程模型"没有独立授权 UI。
4. 会话 token 仍明文落盘。
