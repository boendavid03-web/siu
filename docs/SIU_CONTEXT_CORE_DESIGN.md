# SIU Context Core 设计（2.1）

版本：v2.1 ｜ 日期：2026-12-03 ｜ 状态：核心模块【已实现】，proxy 接线【进行中】

## 1. 为什么要有它

2.1 之前，`/chat` 的 system 由约 17 段字符串在 `siu_deepseek_proxy.py` 里顺序拼接，其中"随用户数据变化"的部分（记忆、画像、课表、兴趣、复盘数据、习惯清单）散落在各处：

- 记忆有**两套来源**：前端传的 `memories[]`（最多 40 条全量注入）+ SQLite 按需检索（最多 6 条）。两套并存导致"面板删了记忆，对话里还在"。
- 画像/时间线完全没有进入对话，只存在于面板。
- 每段各自截断（`[:40]`、`[:30]`、`[:3000]`），**没有总量预算**，也没有"为什么这条被注入"的记录。
- 隐私（`sensitivity`）只存在字段里，从未参与出站判定。

Context Core 的目标不是"再造一套拼接逻辑"，而是把上面这些**数据驱动的块**收口到一个模块，统一做：挑选 → 排序 → 预算截断 → 隐私过滤 → 来源记账。

明确不接管：协议固定文案（人格语气、模式说明、附件规则、工具说明、协议段落）。这些与数据无关，留在 proxy，避免把整段 prompt 搬进新模块造成回归。

## 2. 接口

```python
from siu_context import build_context, ContextBudget

res = build_context(
    payload,            # /chat 请求体（读 messages / use_memory / memory_budget / memory_query / schedule / interests）
    store=memory_store, # 需有 search(q, limit, token_budget)
    profile=profile_store,  # 需有 snapshot()，可选 timeline(days)
    local_model=False,  # base_url 是否本机
    budget=ContextBudget(),  # total=3000, memory=900, profile=300, schedule=400, interest=200, timeline=200, max_memories=6
    privacy=privacy_obj,    # 需有 allows(item, *, local) -> bool
)
# res.system_extra : str          —— 追加到 system 的文本（段落标题固定）
# res.context_used : dict         —— 前端渲染与测试断言用的账本
```

`context_used` 形状与 `docs/SIU_API_CONTRACT_2_1.md` §5 一致：`local_model / budget / tokens{system,memories,profile,schedule,timeline,interest,total} / blocks[] / blocked[] / dropped[]`。

## 3. 块的类型与优先级

| kind | 来源 | 单块内容 | 分类预算 | 优先级 |
|---|---|---|---:|---|
| `memory` | SQLite 检索 | `- [type] 正文（≤400 字）` | 900 | 10+（按检索分数） |
| `profile` | 画像 snapshot | `- [dim] value（推断，未确认）` | 300 | 100+（维度顺序 + 是否确认 + 置信度） |
| `schedule` | payload.schedule | `- 周X 时间 课程（教室）` | 400 | 200+ |
| `interest` | payload.interests | `- 主题：细化项` | 200 | 300+ |
| `timeline` | 画像 timeline(7 天) | `- 日期 动作 值` | 200 | 400+ |

优先级数字越小越先保留；同类累计超过分类预算即丢弃后项，记入 `dropped[{kind,id,reason:"budget"}]`。总量超过 `total` 时，按 `timeline → interest → schedule → profile → memory` 的顺序整体丢弃，直到 ≤ 预算。

## 4. 去重

画像条目与记忆正文常是同一件事（记忆投影会生成画像条目）。builder 用归一化（去空白、小写）后的**互相包含**或**前 12 字相同**判定重复，重复的画像条目不进入 block。这样"28Fall 目标"不会既作为记忆又作为画像出现两遍。

## 5. 隐私

- `privacy.allows(item, local=...)` 由 `siu_privacy` 提供：远程模型时 `sensitivity=="sensitive"` 的记忆不进入 block，记入 `blocked[{kind:"memory", id, reason:"remote_sensitive_memory"}]`。
- `blocked` 只含 id 与原因，**不含正文**；`context_used` 通过 SSE 发给前端也不会泄露敏感内容。
- builder 本身不做"判定"，只调用注入的策略——判定逻辑集中在一处（`endpoint_is_local`），便于单测与审计。

## 6. 预算证明（实测）

合成数据：1000 条记忆（七类循环、随机中文正文、每 20 条 1 条 sensitive）+ 2 条强相关记忆（1 条 sensitive、1 条 normal）+ 1 条画像。

| 场景 | memory tokens | blocks | blocked | total tokens | 敏感正文是否进入 system |
|---|---:|---:|---:|---:|---|
| `local_model=False`（远程） | 26 | 2 | 1 | 37 | 否 |
| `local_model=True`（本机） | 49 | 3 | 0 | 60 | 是 |

断言：`tokens.memories ≤ 900`、`tokens.total ≤ budget.total`、memory block 数 ≤ 6 —— 三条均通过。

> 说明：该轮 `memory tokens` 偏低是因为查询词只命中少数条目；预算上限的验证在 1000 条数据下仍然成立（单条 ≤400 字，最多 6 条，硬上限 6×~400≈600 tokens 正文 + 类型前缀）。

### 6.1 满负载压力（合成 store/profile，2026-12-03 实测）

数据：500 条长记忆（每条约 360 字正文）+ 画像 12 条（goal_long/role 各 6）+ 时间线 20 条 + 课表 40 条 + 兴趣 30 条。

| 指标 | 实测 | 预算 | 结论 |
|---|---:|---:|---|
| `tokens.memories` | 726 | 900 | 通过 |
| `tokens.profile` | 298 | 300 | 通过 |
| `tokens.schedule` | 400 | 400 | 通过 |
| `tokens.interest` | 182 | 200 | 通过 |
| `tokens.timeline` | 180 | 200 | 通过 |
| `tokens.total` | 1786 | 3000 | 通过 |
| memory blocks | 2（长正文被 400 字截断，单条已占 363 tok） | ≤6 | 通过 |
| 因预算被裁的块 | 79 | — | 记录在 `context_used.dropped` |

边界行为：把 `memory_budget` 压到 200 时，builder 保留 1 条截短记忆（196 tok），不会出现"预算调小 → 一条记忆都进不去"。

### 6.2 真实 `/chat` 路径（temp 树 + mock 模型捕获）

| 指标 | 实测 |
|---|---|
| `tokens.system`（静态 system 估算） | 5056 |
| `tokens.total`（上下文块） | 622（memory 22 + schedule 400 + interest 200） |
| `tokens.grand_total` | 5678 |
| 捕获到的出站请求体含 `【本地长期记忆·按需检索】/【课表】/【兴趣档案】` | 是（各出现 1 次，无重复段） |
| `/context/preview` 是否产生模型请求 | 否（mock 捕获 0 条） |
| 远程模型时敏感记忆 | 未进入请求体，`blocked` 记 1 条 `remote_sensitive_memory` |

## 7. 与 `/chat` 的接线（已实现）

```mermaid
sequenceDiagram
    participant B as 浏览器
    participant P as proxy /chat
    participant C as siu_context.build_context
    participant M as memory.db
    participant U as profile store

    B->>P: POST /chat（不再传 memories）
    P->>C: payload + store + profile + local_model + privacy
    C->>M: search(q, limit=6, budget=900)
    C->>U: snapshot() / timeline(7d)
    C-->>P: system_extra + context_used
    P->>P: system = 固定协议文案 + system_extra
    P-->>B: SSE {context_used}（首次，随后增量）
    P->>B: SSE {memory_used}（兼容保留）
```

接线后必须保证：

1. proxy 里旧的 `payload["memories"]` 注入被**删除**（不是注释掉）；——已删除（A1）
2. 旧的 schedule / interests 段落由 builder 输出，proxy 不再重复拼接（否则同一段出现两次）；——已删除，实测各出现 1 次
3. `memory_used` 仍发（前端旧 chip 不炸），`context_used` 新增；——已实现
4. 记忆检索失败时 builder 返回空块，不影响对话。——已实现（`_build_context` 全包 try，降级为空）

调用链落点：`do_POST /chat` → `_build_context(payload, messages)` → `siu_context.build_context(..., privacy=_ContextPrivacy())`；
`POST /context/preview` 复用同一 `_build_context`，保证"预览"和"真正发出去"用的是同一条路径（不会出现预览与实际不一致）。

## 8. 边界与未验证

- 【未验证】真实模型下"画像块是否让回答更贴合"——只验证了不超预算、不泄露。
- 【未验证】timeline 块的收益：近 7 天变更条数少时信息量低，可能长期看是噪声，需要真实使用 1–2 周后决定是否默认关闭。
- 【已知取舍】`interest` 块沿用 payload 传入的兴趣档案，未迁移到画像库；两套结构的合并在 2.2 处理。
- 【已知取舍】profile 的 `confirmed` 只影响排序与文案，不阻止未确认条目进入上下文（用户可在面板删除）。

---

## 9. 2.1 增量（已接线，有测试）

### 9.1 memory_types 三态语义

| 请求 | 语义 |
|---|---|
| 字段缺失 / `null` | 不限制（按服务端白名单） |
| `[]` | 一类都不检索（**不能**回退成全类型） |
| `["preference"]` | 只检索这些类型 |
| `["bogus"]` | 非法值忽略；若没有合法项 → 零类型 |

服务端 `privacy.allowed_memory_types` 与请求取交集，只能进一步收窄，不能扩权。

### 9.2 记忆使用权限与派生旁路

`usage_enabled=0` 的记忆：
- `store.search()` 默认不返回；
- `_project_memories_to_profile()` 不投影；
- builder 再用 `participating_memory_ids` 做第二道闸：源记忆全部不可用时，
  由它派生的画像条目与对应时间线变更一并丢弃（`dropped.reason=memory_disabled`）。

### 9.3 context_used 结构（2.1）

```json
{
  "local_model": true,
  "budget": 3000,
  "tokens": {"system": 742, "memories": 96, "profile": 120,
             "schedule": 0, "timeline": 0, "interest": 0, "task": 0,
             "total": 216, "grand_total": 958},
  "items": [
    {"id": "m_...", "type": "memory", "label": "用户偏好……",
     "reason": "按相关度与重要度检索命中", "source": "sqlite", "confirmed": true}
  ],
  "dropped": {"privacy": 1, "budget": 2, "disabled": 1, "type": 0},
  "dropped_items": [{"kind": "memory", "id": "m_...", "reason": "usage_disabled"}],
  "blocked": [{"kind": "memory", "id": "m_...", "reason": "remote_sensitive_memory"}],
  "memory": [], "profile": [], "task": [], "timeline": []
}
```

- `items` 是权威来源，只包含**真正进了 system** 的块（预算裁剪后）；
- `memory/profile/task/timeline` 分组数组仅为旧前端兼容，值完全相同；
- `dropped` 是计数（可解释），`dropped_items` 是明细；
- `tokens.grand_total = total + system`，由 `/chat` 在拼完静态 system 后补。

### 9.4 仍然受限

- `schedule` / `interest` 仍由前端在请求体提供，后端只做预算与拼接，不做来源校验；
- `timeline` 默认开启，是否默认关闭留给 2.2 决定；
- 任务类只识别 `memory_type=task`，没有独立任务库。

### 9.5 派生块的类型闸门（2026-12-04 补）

前端实测发现：只发 `memory_types=["goal"]` 时，一条 `preference` 记忆仍通过画像投影进了
system（`items` 同时出现 profile 与 timeline）。这是检索级过滤没有覆盖派生路径。

修复：`build_context` 接收 `memory_type_by_id`（memory_id → memory_type），对任何带
`memory_ids` 的画像条目，若其源记忆类型与 `effective_types` 无交集，则连同时间线变更
一并丢弃，`dropped.reason=memory_type`。同时 `use_memory=false` 时画像与时间线整块关闭
（`dropped.reason=use_memory_off`），不再只关记忆检索。

单测：`test_profile_derived_from_other_type_not_injected`、
`test_use_memory_false_drops_profile_and_timeline`。


---

## 10. 2.1.1：来源权限（Provenance）

### 10.1 为什么需要

2.1 的类型/权限过滤用"交集"判断：一条画像有多个来源时，只要还有一个来源可用，整条就放行。
融合内容里被禁用/敏感来源的部分因此可能出站。时间线又只按 `dropped_profile_ids` 过滤，
画像每维度只取前 6 条，第 7 条之后的受限画像会从时间线漏出去。

### 10.2 判定模型

```
entry(memory_ids[]) ──> 每个 id: lifecycle → usage → type → sensitivity
                          └─ 任一失败 → 整条拒绝（reason=第一个失败原因）
无 memory_ids ──> source=user/manual/explicit → 允许
                 source=memory → provenance_missing（不完整）
                 source=inferred → 画像原生，允许（仍受否认/抑制约束）
查询异常 ──> provenance_unavailable（fail-closed）
```

### 10.3 数据访问

`MemoryStore.get_many(ids)`：SQL `IN` 分块 400，无 1000 条窗口，包含 deleted/superseded。
按需查询来源，不预加载全表；查询失败只影响派生块，不影响普通对话。

### 10.4 与遮盖的关系

`scrub_sensitive()` 仍是出站前最后一道字符串遮盖，但权限判定在构建上下文时完成；
摘要/改写改变字面量后仍会因"来源不允许"被阻断。
