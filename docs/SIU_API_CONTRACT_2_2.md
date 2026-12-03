# SIU API 契约 · 2.2 增量

基线为 `docs/SIU_API_CONTRACT_2_1.md`；本文件只列 2.2 新增/变更。所有写接口要求登录态；单用户模式仍按既有旁路规则。

## 1. 主动理解

### GET `/understanding/state`

```json
{
  "ok": true,
  "settings": {"mode": "hybrid", "daily_llm_calls": 20, "max_questions_per_run": 2, "cooldown_minutes": 60, "allow_followup": true, "auto_extract": true, "auto_save": true, "require_confirm": false, "feedback_learning": true},
  "gaps": [{"gap_id": "g_...", "gap_type": "changing", "topic": "世界模型", "description": "...", "priority": "P1", "evidence_memory_ids": ["m_..."]}],
  "gaps_by_type": {"missing": 3, "changing": 1},
  "understanding": {
    "recent": [{"entry_id": "p_...", "dimension": "interest_long", "key": "research_direction", "value": "...", "confirmed": false}],
    "uncertain": [],
    "corrections": [],
    "denied": [],
    "suppressed": []
  },
  "feedback": {"stats": {}, "recent": []},
  "questions": [],
  "budget": {"day": "2026-12-04", "used": 2, "limit": 20, "remaining": 18, "tokens": 1400}
}
```

### GET/POST `/understanding/settings`

可写字段：`mode`（`rules|llm|hybrid`）、`daily_llm_calls`、`max_questions_per_run`、`cooldown_minutes`、`llm_token_budget`、`allow_followup`、`auto_extract`、`auto_save`、`require_confirm`、`feedback_learning`。部分更新；未知字段返回 400。

### POST `/understanding/analyze`

请求：`{"force": false, "trigger": "manual"}`。返回：

```json
{"ok": true, "gaps": 13, "generated": 1, "persisted": 1, "llm_called": true, "llm_error": "", "cached": false, "rejected": [{"index": 0, "reason": "duplicate"}], "mode": "llm", "budget": {"used": 22, "limit": 20, "remaining": 0}}
```

- `force=true` 跳过冷却缓存，但仍受每日模型预算限制。
- 模型失败/预算 0 时 `mode=rules`，不影响普通聊天。

## 2. 反馈与确认

### POST `/proactive/feedback`

`{"qid": "q_...", "verdict": "helpful|unnecessary|too_frequent|already_answered|wrong|mute_topic", "note": "可选"}`

- 幂等键 `(qid, verdict)`；重复提交不重复计数。
- `mute_topic` 同时永久静音该主题。

### POST `/proactive/confirm`

`{"qid": "q_...", "accept": true|false}`

- 仅对 `pending_confirm` 有效；`accept=false` 丢弃候选更新，问题标记已回答。

### POST `/proactive/answer`（变更）

请求：`{"qid": "...", "answer": "...", "auto_save": true|false}`。

返回新增字段：

```json
{"ok": true, "saved_memory_ids": ["m_..."], "profile_updates": [], "skipped": [], "already_answered": false, "status": "answered", "uncertain": true, "follow_up": null}
```

- `auto_save=false`：不写记忆/画像，只记录回答历史。
- `require_confirm=true`：返回 `status="pending_confirm"` 与 `extraction`，需再调 `/proactive/confirm`。
- 并发回答同一 qid 只有一个请求写入，其余返回 `already_answered` 或冲突。

## 3. 兼容性

- `/proactive/queue`、`/proactive/next`、`/proactive/settings`、`/proactive/skip`、`/proactive/mute`、`/proactive/unmute` 保持 2.1 形状；新增候选字段 `generated_by/gap_id/parent_qid/expires_at/evidence_ids`。
- `queue.pending` 只含当前可投递；`blocked_pending` 含来源被禁用、已否认、冷却、过期等，带 `block_reason`。
- 旧前端忽略新字段仍可工作；2.2 前端读取新字段失败时会显示降级文案。
