# SIU 2.1 前端 → 后端接口需求清单（更新版）

> 基线：`feature/siu-2.1-frontend`，补全后端 2.1 契约后的实测记录。
> 验证方式：真实 Chromium（headless）+ 真实本地代理（随机端口）+ 独立临时数据目录 + 假 OpenAI 兼容服务。
> 假模型只用于捕获出站请求，不代表真实模型的理解能力。

## 0. 本轮结论（前端侧）

| 能力 | 旧实现（2.1 初版） | 现在（2.1 补全） |
| --- | --- | --- |
| 禁止记忆参与 | `POST /memory/delete` 软删除 | `POST /memory/usage {memory_id, enabled:false}`；记忆仍 active、仍可见、可搜索 |
| 恢复参与 | `POST /memory/restore` | 同一个 `/memory/usage {enabled:true}`；不改 ID、不改创建时间、不复活已删除条目 |
| 画像否认 | `/profile/delete` + 本地账本 | `POST /profile/deny {entry_id, reason}`，以 `/profile/snapshot.denied` 为准；本地账本降级为离线兜底 |
| 禁止某类推断 | 仅本地 `blockedDims` | `POST /profile/suppress {dimension, enabled}`；`GET /profile/suppressed` 回读 |
| 静音主题 | 只有 `mute`，永久用 3650 天近似 | `POST /proactive/mute {topic, permanent:true}` → `until_at=null`；`POST /proactive/unmute {mute_id|topic}` |
| 队列一致性 | `pending` 不过滤静音主题 | `/proactive/queue` 的 `pending` 只含当前策略可见项，另给 `counts` / `policy` / `pending_all` / `blocked_pending` |
| 上下文 chip | 只认 `memory_used` | `context_used.items[]` 为权威；分组数组只做兼容，不重复计数 |
| 隐私策略 | 仅 localStorage | `GET/POST /privacy/settings` 持久化；`allow_memory` ↔ 暂停个人上下文；`allowed_memory_types` ↔ 类型开关 |
| 运行位置 | 按 base_url 猜 | 优先 `GET /health.runtime.scope`（local/remote/unknown），猜地址只作兜底 |

## 1. 记忆：生命周期与使用权限已分离

**实测（隔离实例）**

- `POST /memory/usage {memory_id, enabled:false}` → `memory.status` 仍为 `active`，`usage_enabled=false`，`participates=false`。
- 禁止后：`GET /memory/list?status=active` 仍返回该条；`GET /memory/search?q=…` 仍可主动搜到（用户主动搜索不受限）。
- 恢复：同一接口 `enabled:true`，`memory_id` / `created_at` / `status` 均不变。
- 删除后再恢复参与：`status` 仍为 `deleted`，不会复活。
- 后端重启后 `usage_enabled` 保持。

**前端改哪里**

- 隐私面板单条记忆按钮：`data-pact="pv-usage"` → `_pvSetUsage()`，统一走 `/memory/usage`。
- 记忆页卡片增加「禁止参与 / 恢复参与」按钮与「禁止参与」徽标，数据取自 `usage_enabled` / `participates`。
- 旧本地字段 `privacyPrefs.excluded` 只在后端缺少 `/memory/usage`（404/405）时作为兼容提示，且提示语明确写「旧版兼容」。

**兼容策略**：后端返回 404/405 才退回 `/memory/delete` / `/memory/restore`；正常情况不再软删除。
不自动迁移历史软删除记录（其中可能是用户真正想删除的数据）。

## 2. 画像：否认与禁止推断已落库

**实测**

- `POST /profile/deny {entry_id, reason:"user"}` → `{ok, denied:{entry_id, dimension, key, denied_at}}`。
- 之后多次 `GET /profile/snapshot`：同 key 不再出现在 `dimensions`，而是进入 `denied[]`。
- 重启后端、清空 `localStorage`、换一个全新浏览器 profile：`denied` 仍然存在（前端渲染为「用户已否认」）。
- `POST /profile/suppress {dimension, enabled:true}` → `GET /profile/suppressed` 返回 `items[{dimension, enabled, reason}]`；刷新后该维度的未确认推断不再展示。
- `POST /profile/suppress {enabled:false}` 恢复该维度推断。

**前端改哪里**

- `_pfDeny()` → `/profile/deny`；本地 `deniedProfile` 只在 404/405 时写入（离线兜底）。
- `_profileLedgerHit()` 在 `snapshot.denied` 存在时直接返回 false：联网状态以后端为准，避免本地账本误伤用户后来重新确认的条目。
- `_pRenderSnapshot(dimensions, denied, suppressed)`：四态 + 「已禁止自动推断的维度」区块，可逐维度恢复。
- 四态语义：`confirmed` / `inferred` / `stale`（超过 90 天）/ `denied`（`status=denied|deleted` 或命中 `denied[]`）。

**遗留**：`source=memory` 的画像条目与记忆条目的联动（记忆被「禁止参与」后其派生画像是否仍进入上下文）由后端 `_project_memories_to_profile()` 的 `usage_enabled` 过滤保证；前端不重复判断。

## 3. 主动提问：统一策略与解除静音

**实测**

- `/proactive/queue` 新增 `counts{candidates_count, eligible_pending, blocked_count, answered, skipped, muted}` 与 `policy{status, reason}`。
- `pending` 只含当前策略可见项；`pending_all` / `blocked_pending` 保留内部全量，前端只显示计数提示。
- 静音 `basic` 后：`pending` 不再含 `basic`；`/proactive/next` 返回的其他主题候选也不会是 `basic`。
- `POST /proactive/mute {topic, permanent:true}` → `until_at=null`、`permanent=true`；`POST /proactive/unmute {mute_id}` 或 `{topic}` 移除静音。
- 暂停后：`policy.status=paused`、`eligible_pending=0`，前端「待回答」为空并显示「已暂停提问」。

**前端改哪里**

- `_paMutePerma()` → `permanent:true`（旧后端 400/404 才退回 `days:3650`）。
- 已静音主题列表每条带「解除静音」按钮（优先 `mute_id`，退回 `topic`）。
- 队列头部展示 `counts` 与 `policy`；扩展了 `muted_topic / blocked_topic / not_allowed_topic / already_answered / expired / not_shown` 的中文文案。

**语义提醒**：解除静音只恢复提问资格，不补发历史问题；永久静音必须 `until_at=null`，不再用天数近似。

## 4. `context_used`：items 为权威，分组数组仅兼容

实测 `/chat` SSE 首帧：

```json
{"context_used": {
  "local_model": true, "budget": 3000,
  "tokens": {"system": 4416, "memories": 11, "profile": 0, "schedule": 0,
             "timeline": 0, "interest": 0, "task": 0, "total": 11, "grand_total": 4427},
  "items": [{"id": "m_…", "type": "memory", "label": "…", "reason": "按相关度与重要度检索命中",
             "source": "sqlite", "confirmed": true}],
  "memory": [...], "profile": [], "task": [], "timeline": [],
  "blocked": [], "dropped": {"privacy": 0, "budget": 0, "disabled": 0, "type": 0},
  "dropped_items": []
}}
```

**前端规则**

- `_ctxNormalize()` 先判 `Array.isArray(contextUsed.items)`：有 `items` 就只用 `items`，不再遍历 `memory/profile/task/timeline` 分组数组（否则会重复计数）。
- `dropped` 只做计数展示（隐私未发送 / 已禁止参与 / 超出预算 / 类型未允许），不显示正文。
- `memory_used` 仍被兼容：只有 `context_used` 为空时才回退。
- `data-ctx-source="context_used"` 表示来源为新结构。

实测：一次对话 chip 显示「1 条记忆 · 1 条画像 · 2 条时间线」，明细条目数 = `items.length`（4），无重复。

## 5. 隐私配置与运行位置

**实测**

- `GET /privacy/settings` → `settings{allow_memory, allowed_memory_types[], remote_sensitivity[], local_sensitivity[], temporary_grants[], policy}`。
- `POST /privacy/settings` 为部分更新；只提交 `{allow_memory:false}` 时其余字段保持不变。
- 清空 `localStorage` 后刷新：页面按后端 `allow_memory=false` 渲染为「已暂停」。
- `GET /health.runtime` → `{scope:"local"|"remote"|"unknown", policy, reason}`；`base_url` 指向回环地址时 `scope=local`，但 `reason` 明确提示「仍可能是本机转发到远程的代理」。

**前端映射**

| 前端操作 | 请求字段 |
| --- | --- |
| 暂停个人上下文 | `allow_memory=false` |
| 类型开关关闭 | `allowed_memory_types` = 剩余允许类型 |
| 数据策略 normal/private/sensitive | `remote_sensitivity` / `local_sensitivity` 的收紧组合（服务器可更严格） |

后端不可用时（404）面板明确显示「当前设置仅保存在本机 localStorage」，不伪装成已持久化。

## 6. `memory_types` 语义（前端已按契约发送）

- 未配置 → 不发送该字段（后端按全类型处理）。
- 关闭部分类型 → 发送允许类型的补集数组。
- 全部关闭 / 暂停个人上下文 → `use_memory=false` 且 `memory_types=[]`（**不能发 `undefined`**，否则后端会当成「未配置=全类型」）。

实测：只允许 `goal` 时，出站请求含 goal 记忆正文、不含 semantic 记忆正文；暂停后两类正文均不出站。

## 7. 仍然存在的缺口 / 注意事项

1. **单条记忆的「临时授权」**：`temporary_grants` 字段后端已返回，前端暂未做入口（下一轮）。
2. **private 敏感级**：后端记忆敏感度目前为 `normal|sensitive`；前端「私人」只映射为远端收紧策略，不作为记忆字段写入。
3. **远程模型的真实位置**：`runtime.scope` 只能判断地址，无法证明本机代理是否转发到远程；界面按后端 `reason` 原样展示，不做过度承诺。
4. **未验证项**：真实模型（DeepSeek 等）下的语义质量、远程端点下 sensitive 的端到端出站，本轮只有假模型与本地端点证据。
5. **多账号隔离**：本轮前端 E2E 使用单用户模式；多账号隔离由后端单元/HTTP 测试覆盖。
6. **[已修复 · 2.1-integration] memory_types 未约束「画像 / 时间线」派生块**：实测只发送
   `memory_types=["goal"]` 时，一条 `preference` 记忆仍通过画像投影进入 system：
   `context_used.items` 同时出现 `profile` 与 `timeline` 两条同一内容
   （`E2E合成：我偏好先讲底层原理…`），假模型捕获的 system 里也能读到该正文。
   即：类型级限制只作用于记忆检索，`_project_memories_to_profile()` 与时间线没有按
   来源记忆类型/usage_enabled 过滤，构成派生路径绕过。前端无法在客户端修正，
   后端已在 builder 增加 `memory_type_by_id` 过滤，`dropped.reason=memory_type`；`use_memory=false` 同时关闭画像与时间线（证据脚本：`probe_profile_bypass.py`）。
7. `dropped.type` 计数后端已返回，chip 会显示「N 条类型未允许」，但该计数不改变上面的派生块问题。

## 8. 文档与实现的历史不一致（保留记录）

`docs/` 早期版本里的 `/memory/create`、`/memory/list?types=`（复数）、`/proactive/unmute` 等与 `f2b54d4` 源码不一致。当前以本文件与 `docs/SIU_API_CONTRACT_2_1.md` 为准：

- 写入：`POST /memory/add`
- 列表：`GET /memory/list?type=&status=&limit=&offset=&q=`
- 画像：`confirm / correct / delete / deny / suppress / suppressed / snapshot`
- 主动提问：`queue / settings / next / answer / skip / mute / unmute`
- 隐私：`GET|POST /privacy/settings`
