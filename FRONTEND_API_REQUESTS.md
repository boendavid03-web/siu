# SIU 2.1 前端 → 后端接口需求清单

> 来源：前端 5 个功能在真实隔离实例（端口 58634，假 OpenAI 兼容服务 9021）上的实测。
> 每条都写清楚「前端现在怎么做」「缺什么」「后端补上后前端改哪里」。
> 基线：`feature/siu-2.1-context-core` @ `f2b54d4`。

## 1. 画像条目「用户否认」后不从记忆复活（最高优先）

**现状（实测）**：前端点「否认」时先 `POST /profile/delete {entry_id}`，后端把该条目 `status=deleted`；
但 `_project_memories_to_profile` 下次投影时，同一 `key` 会由原记忆重新生成一条新的 active 条目
（实测：否认后 `GET /profile/snapshot` 又出现同 key、新 `entry_id` 的条目）。
前端只能在本地账本（`localStorage.siu_privacy_v1.deniedProfile`）按 `dimension+key` 拦住它，
所以「本机刷新不复活」成立，**换设备/清缓存就会复活**。

**需要的后端能力**（二选一即可）：

- A. 否认落库：`POST /profile/deny {entry_id, key, dimension, reason?}`，投影时按 `key` 跳过；或
- B. 在 `_project_memories_to_profile` 里尊重 tombstone：同 `(user_id, dimension, key)` 存在 `status=deleted`
  且 `reason=user` 的记录时不重建，并让 `/profile/snapshot` 返回一个 `denied` 分组。

**前端改哪里**：`_profileLedgerHit` / `_profileDeniedRecords`（当前文件约 9600–9640 行）可以退化成纯后端读，
本地账本仅作离线兜底。

## 2. 「禁止此类推断」缺少后端端点

**现状**：前端 `_pfBlockDim` 只能隐藏当前这一条 + 写本地 `blockedDims`，刷新后靠本地账本继续隐藏。

**需要**：`POST /profile/suppress {dimension}`（或 `{dimension, until?}`）+ `GET /profile/suppressed`，
并在投影阶段直接不产出该维度条目。

## 3. `/proactive/mute` 没有「取消静音」

**现状**：静音后只能等 `until_at` 到期；前端「永久不再问」用 `days: 3650` 近似（实测 `until_at=2036-11-30`）。

**需要**：`DELETE /proactive/mute?topic=` 或 `POST /proactive/unmute {topic}`，以及 `/proactive/queue.muted`
里带上 `mute_id`（当前已带 `mute_id`，但没有任何接口能按它删除）。

## 4. `/proactive/queue.pending` 不跟随静音主题过滤

**现状（实测）**：把主题 `basic` 静音后，`muted` 从 0→1，但 `pending` 仍返回 12 条同主题候选。
`/proactive/next` 已经正确排除（reason 会变成 `no_eligible_candidate`），所以只是「展示层还没过滤」，
界面上会出现「已静音却还列在待回答里」。

**需要**：`/proactive/queue` 的 `pending` 按 `muted` + `block_topics` 过滤，或返回 `pending[].muted=true` 让前端自己标记。

## 5. `/chat` 的类型级发送控制（memory_types）

**现状**：前端已把 `memory_types`（`privacyPrefs.blockTypes` 的补集）放进 `/chat` 请求体，
后端当前只保证 `use_memory` 整体开关生效；类型过滤是否生效前端无法验证。

**需要**：`/chat` 接受并执行 `memory_types: string[]`（只检索这些类型）；
可选 `exclude_memory_ids: string[]`（单条级）——注意：单条排除前端当前用 `POST /memory/delete` 实现，
软删除后检索确实拿不到（实测 `/memory/search` 无命中），所以 `exclude_memory_ids` 不紧急。

## 6. `context_used` SSE 事件（上下文可解释 chip）

**现状**：`/chat` SSE 只回 `memory_used=[{memory_id, memory_type, content}]`。
前端 chip 只能显示「1 条记忆」，画像 / 任务 / 时间线三类**没有数据来源**，现在靠
`renderCtxChip(mem, ctxObj)` 的第二个参数（仅测试/未来接口可用）。

**需要**：

```
event: context_used
data: {
  "memory":  [{"memory_id","memory_type","content","reason"}],
  "profile": [{"dimension","key","value","reason"}],
  "task":    [{"task_id","title","reason"}],
  "timeline":[{"window","reason"}],
  "token_estimate": 123,
  "dropped": [{"kind","reason"}]     // 因预算/敏感度被丢掉的
}
```

前端已就绪：`_ctxNormalize` 支持 `{memory, profile, task, timeline, dropped}` 四组 + 每类 `reason`，
拿到后把 `data-ctx-source` 从 `memory_used` 切成 `context_used`，点击条目跳记忆页/画像页/任务页。

## 7. 隐私策略（普通/私人/敏感）目前只有前端语义

**现状**：策略只决定前端 `POST /memory/add` 时带的 `sensitivity`（实测切到 sensitive 后新记忆 `sensitivity=sensitive`），
以及「私人/敏感」是否随对话发送（后端说没有策略字段，所以发送与否由前端在 `memory_types` 层面表达）。

**需要的后端能力**：`/config` 或 `/privacy/policy` 暴露一个持久化的全局策略，语义建议：

| policy | 记忆写入 | 是否随 /chat 发送 | 是否允许云端推理 |
| --- | --- | --- | --- |
| normal | 普通 | 是 | 是 |
| private | private | 仅本地/私有端点 | 否（provider 为远程时拒绝） |
| sensitive | sensitive | 否 | 否 |

## 8. `/health`、`/config` 缺「本地 / 远程」与策略字段

**现状**：前端 `_inferLocal(base_url)` 按 hostname 猜（`127.0.0.1`/`localhost`/`192.168.*`/`10.*`/`*.local` → 本地）。
实测假模型 `http://127.0.0.1:9021/v1` 正确显示「本地推理」，但用户真实配置
`https://api.deepseek.com` 只能显示「远程推理」——猜得对，但**没有权威来源**。

**需要**：

```
GET /health → 追加 "runtime": {"scope": "local"|"remote"|"lan", "policy": "normal|private|sensitive"}
```

（并保留现有 `provider / provider_label / model / base_url / key_configured` 不变。）

## 9. 已有但前端未用、建议后端保持稳定的接口

`GET /memory/stats`（面板「已有 N 条」「类型计数」）、`GET /memory/export`（导出 JSON）、
`POST /memory/import {dry_run}`、`POST /memory/migrate {dry_run}`（旧 localStorage 迁移）、
`GET /profile/gaps`、`GET /profile/timeline?days=30`、`GET /profile/history`、
`GET /proactive/settings` 的 `auto_save / require_confirm`（前端暂未做成开关，语义需要后端先定）。

## 10. 文档与实现的 16 处不一致（前端按源码为准）

`docs/` 里写的 `/memory/create`、`/memory/list?types=`（复数）、`/profile/suppress`、`/proactive/unmute` 等
在 `f2b54d4` 源码里**不存在**或参数不同。前端已按源码实现：

- 写入：`POST /memory/add`（不是 `/memory/create`）
- 列表：`GET /memory/list?type=&status=&limit=&offset=&q=`（单数 `type`）
- 画像确认：`POST /profile/confirm {entry_id}`；纠正：`POST /profile/correct {entry_id, value}`；删除：`POST /profile/delete {entry_id, reason}`
- 主动提问：`/proactive/{queue,settings,next,answer,skip,mute}`，**没有** `/proactive/unmute`

建议后端把 `docs/` 对齐源码，否则下一个前端还会踩。
