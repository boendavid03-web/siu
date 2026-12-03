# SIU 2.1 交接说明（给独立审查者）

> 生成时间：2026-12-04 · 分支 `feature/siu-2.1-integration`
> 这份文档只描述**代码里真实存在**的行为。标注约定：【实测】有测试或真实请求证据；【静态】只有代码/结构；【规划】未实现。

## 1. 一句话

2.1 把"用户在界面上做的禁止/否认/暂停/删除/恢复"从视觉状态改成**后端持久化状态 + 出站请求行为变化**：
记忆有独立的模型使用权限位，画像有否认 tombstone，主动提问只有一个策略判断入口，隐私策略存在 SQLite 并在每次出站前强制执行。

## 2. 数据模型变化

| 表 | 变化 | 迁移 |
|---|---|---|
| `memories` | 新增 `usage_enabled INTEGER DEFAULT 1`、`usage_updated_at TEXT` | 启动时 `PRAGMA table_info` 检查后 `ALTER TABLE ADD COLUMN`，只补列不改数据；2.0 库自动升级 |
| `profile_denials`（新） | `(user_id, dimension, key)` 唯一 tombstone，含 entry_id/memory_ids/reason/status | 建表即生效 |
| `profile_suppressions`（新） | `(user_id, dimension)` 主键，enabled/reason | 建表即生效 |
| `privacy_settings`（新） | `user_id` 主键 + JSON data | 建表即生效，缺省保守 |

**有意不做**：不把 2.0 时期"用软删除实现的禁止参与"自动迁移成 `usage_enabled=0`。原因：无法区分"用户真的想删"和"用户只是想暂时不让 AI 用"，自动恢复会违背删除意图。只有能证明来源的迁移才允许手工做。

## 3. 行为语义

- `status`：`active / superseded / deleted`，只表达生命周期。
- `usage_enabled`：只表达"是否允许进入模型上下文"。`participates = (status=='active' and usage_enabled)`。
- 恢复使用权限不会改 `status`，也不会改 memory_id / created_at；对 deleted 记忆设置 `enabled=true` 依然不参与。
- 检索：`MemoryStore.search()` 默认 `usage_enabled=1`；`list()/get()` 不过滤（管理面板要能看到）。
- 画像派生：`_project_memories_to_profile()` 跳过禁用记忆、跳过被否认的 `(dimension,key)`、跳过被抑制的维度；builder 再用 `participating_memory_ids` 二次过滤派生画像与时间线。
- 画像推断：`UserModelStore.upsert(source=inferred|memory)` 命中 tombstone/抑制时返回 `None`；`source=user` 可以覆盖并撤销否认。
- 主动提问：`policy_status()` 返回 `enabled/disabled/paused/quiet_hours/daily_quota_exhausted`；`queue.pending` 只含可见候选，`pending_all`/`blocked_pending` 保留内部全量；`/proactive/next` 用同一函数。
- 隐私：默认 `remote_sensitivity=["normal"]`，即 private/sensitive 不出远程；`temporary_grants` 到期自动失效；`/health.runtime.scope` 只声明 base_url 是否回环，不声称物理推理位置。

## 4. HTTP 接口（2.1 新增/变更）

机器可读版本：`docs/api_contract_2_1.json`（契约测试会校验它和源码一致）。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/memory/usage` | `{memory_id, enabled}`，独立于删除 |
| POST | `/profile/deny` | `{entry_id, reason?}`，服务端查维度/键 |
| POST | `/profile/suppress` | `{dimension, enabled, reason?}` |
| GET | `/profile/suppressed` | `{items, denied}` |
| POST | `/proactive/unmute` | `{mute_id}` 或 `{topic}` |
| POST | `/proactive/mute` | 新增 `permanent:true → until_at=null` |
| GET/POST | `/privacy/settings` | 后端持久化策略 |
| GET | `/export/bundle` | 记忆+画像否认/抑制+提问设置/静音+隐私策略 |
| POST | `/import/bundle` | 幂等恢复 |
| POST | `/context/preview` | 与 `/chat` 同 body，不发模型；用于零额度验证 |
| GET | `/health` | 新增 `runtime.{scope,reason,policy}` |
| POST | `/chat` | `memory_types` 三态；SSE `context_used.items` |

## 5. 验证证据

```
python -m unittest discover -s tests -p "test_*.py"
Ran 119 tests — OK
```

真实出站捕获（mock OpenAI 兼容服务，随机端口，临时目录）：12/12 通过，覆盖正常参与、禁止参与、重启后仍禁止、恢复、删除不复活、`memory_types=[]`、`use_memory=false`、`allow_memory=false`。

远程隐私：`/context/preview` 断言 sensitive 不进 system、private 需授权、`allow_memory=false` 全关。

**没有验证**：真实模型理解质量；GitHub Actions 远端实跑；真实 8787 实例（仍是 2.0 进程）；Windows 桌面端 UI 点击级回归需要前端分支的 Chromium 结果。

## 6. 已知限制

1. Prompt Injection 不能靠"文档标签"根除；工具结果与附件仍需继续收紧。
2. 附件"读取"与"发往远程模型"目前是同一个动作的上下游，没有独立授权 UI。
3. `schedule` / `interest` 仍由前端请求体提供，后端不做来源证明。
4. 任务只有 `memory_type=task`，没有独立任务库。
5. 会话 token 仍明文落盘（2.0 遗留）。
6. 隐私策略的"临时授权"只有数据结构和判定，没有专门 UI（可由设置页写 `temporary_grants`）。

## 7. 回滚

- 代码：`git revert <merge_commit>` 或切回 2.0 tag/commit；2.1 的库是**兼容升级**（只加列/加表），回滚到 2.0 代码后旧代码会忽略新列与新表，不会崩，但会失去权限/否认语义。
- 数据：`GET /export/bundle` 先备份；必要时用 `POST /import/bundle` 恢复到新实例。
- 真实实例：本轮未停止、未重启、未写入 8787；如需生效必须由用户自行重启，启动时会自动补列。
