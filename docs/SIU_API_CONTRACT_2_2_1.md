# SIU API 契约 · 2.2.1 增量

基线为 `docs/SIU_API_CONTRACT_2_2.md`；本文件只列 2.2.1 新增/变更。未标注的接口形状保持不变。

## 1. `/understanding/settings`

新增字段：

```json
{"auto_analyze": false}
```

- 默认 `false`。为 `false` 时，`GET /proactive/queue`、`GET /proactive/next` 不会自动调用 `/understanding/analyze`。
- 显式 `POST /understanding/analyze` 不受此开关影响。
- 部分更新；未知字段仍按 2.2 行为忽略/返回 400（以实现为准）。

## 2. `/proactive/queue` / `/proactive/next`

- 只在 `auto_analyze=true` 时触发分析；否则只读已有候选。
- 不会因为打开面板而把个人上下文发给远程模型。

## 3. `/proactive/answer`

成功保存：

```json
{"ok": true, "saved_memory_ids": ["m_..."], "profile_updates": [], "skipped": [],
 "already_answered": false, "status": "answered", "saved": true}
```

待确认：

```json
{"ok": true, "status": "pending_confirm", "saved": false, "extraction": {}}
```

来源被阻断：

```json
{"ok": false, "status": "blocked", "saved": false, "reason": "provenance_blocked"}
```

保存失败（记忆或画像写入异常）：

```json
{"ok": false, "status": "save_failed", "saved": false, "reason": "save_failed",
 "errors": [{"kind": "memory", "error": "..."}], "saved_memory_ids": []}
```

- 保存失败时问题保持可重试（`pending`），不会返回 `saved=true`。
- `auto_save=false` 或 `auto_extract=false` 属于用户主动关闭，返回 `saved=false` 但 `ok=true`，原因分别是 `auto_save_off` / `auto_extract_off`。

## 4. `/proactive/confirm`

```json
{"qid": "q_...", "accept": true}
```

- `accept` 必须是布尔；缺失/非布尔返回 `ok=false, reason="explicit_confirmation_required"`。
- `accept=true` 还要求服务端 `auto_save=true` 且 `allow_memory=true`；否则 `saving_disabled`。
- 并发确认只有一个成功；其余 `confirmation_in_progress`。
- 确认前会再次复核问题证据；来源已失效返回 `provenance_blocked`。
- 保存失败返回 `ok=false, reason="save_failed"`，问题回到 `pending_confirm` 可重试。

## 5. `/understanding/state`

- `gaps[]` 新增 `blocked: true` 与 `evidence_available: false`（当证据来源已不可用时）。
- blocked gap 的 `description` 被替换为“该缺口的来源已不可用，暂不参与分析”，`evidence_summary` 置空；原始文本不出站。
- `settings` 包含 `auto_analyze`。

## 6. 来源语义

- 记忆 `structured_data.provenance` 支持：

```json
{"origin": "user_answer|model_inference|...", "parents": ["m_..."],
 "question_id": "q_...", "gap_id": "g_..."}
```

- 任一父来源不可用 → 整条记忆不可用；循环/深度 >8 → fail-closed；父来源缺失 → fail-closed。
- 同 `external_id` 重试幂等；重复内容去重只匹配 active、usage_enabled=1、同 sensitivity，并合并 lineage。

## 7. 兼容性

- 2.2 前端忽略 `auto_analyze` 时，服务端默认 `false`：面板不再自动分析，属于行为变更，需要发布说明。
- 旧客户端调用 `confirm` 不传 `accept` 将失败；这是有意的显式授权要求。
- 旧代码回滚后不会执行递归 provenance 与保存失败可见性；不能以“数据库能打开”作为隐私安全回滚依据。
