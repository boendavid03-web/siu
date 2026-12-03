# SIU 2.1 接口契约（前后端唯一依据）

版本：v2.1-draft ｜ 日期：2026-12-03 ｜ 适用：`feature/siu-2.1-context-core`（后端）与 `feature/siu-2.1-frontend`（前端）

约定：
- 所有接口只监听 `127.0.0.1`；请求 `Host` 必须是 `127.0.0.1` / `localhost` / `[::1]`（或 `SIU_ALLOWED_HOSTS` 白名单），否则 403。
- 身份：单用户模式（默认）下无需 token；多账号模式（`SIU_SINGLE_USER=0`）需 `X-SIU-Token` 或 `siu_session` Cookie。
- 所有响应对齐 `{"ok": true, ...}` / `{"ok": false, "error": "..."}`。
- 错误码：400 参数错；401 未登录；403 Host/跨站被拒；404 资源不存在；409 版本冲突/计划失效；428 需先预览或缺少 `_rev`；503 认知层不可用（模块缺失）。

---

## 1. 状态与鉴权

| 方法 | 路径 | 请求 | 响应 |
|---|---|---|---|
| GET | `/auth/me` | — | `{ok, single_user: bool, user: {id,name,email,passwordless,created_at} \| null, account_count}` |
| GET | `/auth/accounts` | — | `{ok, single_user, accounts: [...]}` |
| POST | `/auth/login` | `{identity, password?}` | `{ok, user, token}`（单用户模式下前端不调用） |
| POST | `/auth/logout` | — | `{ok}` |
| GET | `/state` | — | 状态对象 + `_rev` |
| POST | `/state` | 状态对象 + `_rev` | `{ok, _rev}`；缺 `_rev` → 428；不匹配 → 409 |

冷启动（无 `siu_auth.json`、无 `user_states/`）：单用户模式返回虚拟 owner `{id:"u_local", name:"本机"}`，`/state` 可读写，首次写入创建 `user_states/siu_state_u_local.json`；不创建 `siu_auth.json`。

---

## 2. 记忆 `/memory/*`

### 2.1 字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `memory_id` | string | 主键 |
| `memory_type` | enum | `semantic` / `episodic` / `preference` / `goal` / `task` / `reflection` / `interaction` |
| `content` | string | 正文（≤ 4000 字） |
| `importance` | 0–1 | 默认 0.5 |
| `confidence` | 0–1 | 默认 0.7 |
| `sensitivity` | enum | **`normal` / `sensitive`**；`sensitive` 在**远程模型**下不会出站 |
| `status` | enum | `active` / `superseded` / `deleted`（读接口默认只返回 active） |
| `source` | string | `chat` / `manual` / `migration` / `proactive` / `import` |
| `external_id` | string? | 迁移幂等键 |
| `supersedes` | string? | 被本条替代的旧 `memory_id` |
| `created_at` / `updated_at` | ISO8601 | — |

### 2.2 读

| 方法 | 路径 | 参数 | 响应 |
|---|---|---|---|
| GET | `/memory/list` | `q?`, `type?`, `status?`, `limit?(默认50)` | `{ok,total,items[]}` |
| GET | `/memory/search` | `q`, `limit?(≤20)`, `budget?(200–3000)` | `{ok,total,items[],tokens_used,truncated,strategy:"fts5"\|"like"\|"fts5+like"}` |
| GET | `/memory/stats` | — | `{ok,total,by_type{},by_status{},db_bytes}` |
| GET | `/memory/history` | `memory_id` | `{ok,items[]{action,snapshot,changed_at}}` |
| GET | `/memory/export` | — | `{ok,memories[],history[]}` |

### 2.3 写

| 方法 | 路径 | 请求 | 说明 |
|---|---|---|---|
| POST | `/memory/add` | `{content, memory_type?, importance?, sensitivity?, source?, supersedes?}` | `supersedes` 存在时把旧条置 `superseded` |
| POST | `/memory/update` | `{memory_id, content?, importance?, sensitivity?}` | 写历史快照 |
| POST | `/memory/delete` | `{memory_id, hard?:false}` | 软删；`hard=true` 物理删 |
| POST | `/memory/restore` | `{memory_id}` | 恢复为 active |
| POST | `/memory/import` | `{memories: [...], dry_run?:true}` | 返回 `{found,added,skipped,invalid,dry_run}` |
| POST | `/memory/migrate` | `{dry_run?}` | 从旧 JSON state 迁移，同形返回 |

**单一来源约定（2.1 起）**：`/chat` **不再接受** `payload["memories"]`；记忆只从 SQLite 检索。前端旧字段发送不报错但被忽略。

---

## 3. 画像 `/profile/*`

| 方法 | 路径 | 参数 | 响应 |
|---|---|---|---|
| GET | `/profile/snapshot` | — | `{ok,dimensions{DIM:[entry]},confirmed_dimensions[...]}`；读取前先把记忆投影为条目（`source:"memory"`, `confirmed:false`） |
| GET | `/profile/history` | `entry_id?` | `{ok,items[]}` |
| GET | `/profile/timeline` | `days?(默认30)` | `{ok,items[]}` |
| GET | `/profile/gaps` | — | `{ok,items[]{dimension,question,priority}}` |
| POST | `/profile/confirm` | `{entry_id}` | `{ok,entry}` |
| POST | `/profile/correct` | `{entry_id,value}` | `{ok,entry}` |
| POST | `/profile/delete` | `{entry_id}` | `{ok}` |

`entry` 字段：`entry_id, dimension, key, value, source(inferred|user|memory), memory_ids[], confidence, confirmed, updated_at`。

维度：`basic, role, interest_long, interest_short, project, goal_long, goal_short, skill, habit, interaction_pref, idea, experience`。

---

## 4. 主动提问 `/proactive/*`

| 方法 | 路径 | 请求/参数 | 响应 |
|---|---|---|---|
| GET | `/proactive/queue` | — | `{ok,pending[],answered[],skipped[],muted[]}`；条目含 `id,qid(别名),question,why,topic,expected_update,score,score_parts{},type,status,created_at` |
| GET | `/proactive/next` | — | `{ok,candidate\|null,reason}` |
| GET | `/proactive/settings` | — | `{ok,settings{enabled,paused,max_per_day,quiet_start,quiet_end,allow_topics[],block_topics[]}}` |
| POST | `/proactive/answer` | `{qid,answer}` | `{ok,saved_memory_ids[],profile_updates[],already_answered?}` |
| POST | `/proactive/skip` | `{qid}` | `{ok}`；未知 qid → 404 |
| POST | `/proactive/mute` | `{topic,until_at?}` | `{ok}` |
| POST | `/proactive/settings` | 部分 settings | `{ok,settings}` |

---

## 5. 对话 `/chat`（SSE）

请求（JSON，≤32MB）：
```json
{
  "messages": [{"role": "user|assistant", "content": "..."}],
  "thread_title": "...", "you_md": "...",
  "use_memory": true, "memory_budget": 900, "memory_query": "...",
  "mode": "general|study|fun", "study_sub": "...", "relax": false,
  "persona": {...}, "schedule": [...], "interests": [...], "push_cfg": {...},
  "attachments": [...], "file_refs": [...],
  "web_search": true, "review": false, "review_data": {...},
  "synthesis": false, "candidates": [...], "existing_tasks": [...],
  "habits": [...], "reminders": {...},
  "expenses": [...], "subscriptions": [...]
}
```
- `memories` 字段：**已废弃**，2.1 起被忽略（不报错）。

响应：`text/event-stream`，帧类型：
| 帧 | 载荷 |
|---|---|
| 增量 | `{"delta": "文本"}` |
| 附件状态 | `{"attachments": [...]}` |
| 文件引用 | `{"file_refs": [...]}` |
| 记忆命中（兼容保留） | `{"memory_used": [{memory_id, memory_type, content}]}` |
| **上下文用量（2.1 新增）** | `{"context_used": {...}}`，见下 |
| 结束 | `{"done": true}` |

`context_used` 形状（前端按此渲染"本次参考"面板）：
```json
{
  "local_model": false,
  "budget": 3000,
  "tokens": {"system": 1520, "memories": 210, "profile": 80, "schedule": 0, "timeline": 0, "total": 1810},
  "blocks": [
    {"kind": "memory", "id": "m_...", "source": "sqlite", "why": "覆盖率 0.62；重要度 0.8"},
    {"kind": "profile", "id": "goal_long:28Fall", "source": "profile", "why": "与当前问题同维度"}
  ],
  "blocked": [
    {"kind": "memory", "id": "m_...", "reason": "remote_sensitive_memory"}
  ]
}
```
- `blocks` 只列**真正进入 system 的内容**；`blocked` 只列**因隐私被剔除**的条目，且不含正文。
- `local_model` 由 `base_url` 判定：`127.0.0.1`/`localhost`/`::1` 为 true，其余（含无法解析）为 false。

---

## 6. 上下文预览 `/context/*`（2.1 新增）

| 方法 | 路径 | 参数 | 响应 |
|---|---|---|---|
| GET | `/context/preview` | `q`, `budget?` | `{ok, context_used}`：不调用模型、不写库，只算"如果现在问 q 会注入什么" |
| GET | `/context/sources` | — | `{ok, sources:[{kind,count,bytes}]}`：当前账号可用的上下文来源统计 |

用途：前端调试面板、"为什么它记得/不记得"的可解释入口；测试用它验证预算与隐私，不需要真调模型。

---

## 7. 隐私（跨切面）

- 判定：`endpoint_is_local(base_url)`；`sensitivity=="sensitive"` 的记忆在远程时不进入任何出站请求。
- 纯函数入口（供单测直接调用）：
```python
filter_context_for_model(payload: dict, *, base_url: str, sensitive_texts: list[str] | None = None) -> dict
# -> {"payload": 深拷贝后的过滤结果, "blocked": [{"kind","id","reason"}], "local": bool}
# 原因取值：remote_sensitive_memory / remote_scrub
```
- 覆盖范围：`/chat` 各轮、`call_plain`（复盘/推送/摘要）、`_model_title`、主动提问与画像的模型调用、后台线程。
- 日志：只允许记录条数与 id 后缀，不得记正文。

---

## 8. 兼容与废弃

| 项 | 2.1 行为 | 计划 |
|---|---|---|
| `/chat` 的 `memories` 字段 | 忽略 | 2.2 移除文档与前端发送 |
| SSE `memory_used` | 保留（前端 chip 仍可用） | `context_used` 成为主入口，`memory_used` 至少保留到 2.2 |
| `GET /memory/search` 的 `strategy` | 不变 | — |
| `_rev` 版本号 | 不变 | — |

---

## 9. 前端需要的最小改动（供线 2 参考）

1. 记忆面板：请求/提交 `sensitivity`（`normal|sensitive`）；列表项显示敏感标记。
2. 对话：删除 `payload.memories` 的发送；监听 `context_used`，渲染"本次参考 N 条（M 条因隐私未发送）"。
3. 删除记忆后：调用 `/memory/delete`，并**不要**再把该条塞回任何本地数组；区分"删除记忆"与"删除聊天记录"的文案。
4. 冷启动：`/auth/me` 返回 `user.id=="u_local"` 时显示"本机"，不弹登录。
5. 错误处理：403 `host not allowed` 显示"请用 127.0.0.1 打开"；503 显示"认知层未就绪"。
