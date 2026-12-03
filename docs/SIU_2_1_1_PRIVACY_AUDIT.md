# SIU 2.1.1 隐私审计与加固报告

日期：2026-12-04 ｜ 分支 `feature/siu-2.1.1-privacy-hardening` ｜ 基线 `2fb9852`

## 0. 结论

| 问题 | 是否复现 | 状态 |
|---|---|---|
| 多来源派生信息：任一来源受限仍可能整条进入模型 | 是（新增测试稳定复现） | 已修 |
| 时间线依赖画像前 6 条与预算截断 | 是 | 已修（逐条独立判定） |
| 敏感等级不沿派生路径传播 | 是（摘要/改写改变字面量后 `scrub_sensitive` 失效） | 已修（按来源权限阻断，不靠字面替换） |
| `store.list(limit=1000)` 作为权限全集 | 是（第 1001 条来源不可判） | 已修（按 ID 批量查询，无固定窗口） |
| 来源无法解析 / 查询失败时默认放行 | 是 | 已修（fail-closed） |
| 旧前端把"禁止参与"退回软删除、否认退回本地账本、永久静音退回 3650 天 | 是 | 已移除，改为明确提示升级 |
| CI 在 Windows 上实际失败 | 是（`UnicodeEncodeError`，根因是 `/chat` 里的中文 `strftime`） | 已修（`_today_cn()`，不再经过 locale） |
| 发布报告含真实账号标识 | 是 | 已脱敏 |

## 1. 多来源派生信息

**根因**：`builder.py` 用交集判断——
`if mids and not (mids & participating)` 与 `if src_types and not (src_types & effective_types)`。
只要有一条来源可用，整条画像就通过；融合内容里另一条被禁用/敏感来源的信息随之出站。

**修复**：新增 `siu_context/provenance.py`。

- `ProvenancePolicy.check(entry)`：对 `memory_ids` **逐条**调用 `check_memory`
  （lifecycle → usage → 类型 → 敏感），任一失败即整体拒绝。
- 不存在"删掉来源 ID 继续发送"的路径：判定直接作用于原条目，不做来源裁剪。
- 用户独立填写（`source=user/manual`，无 `memory_ids`）放行；`source=memory` 却没有来源 ID 视为来源不完整，拒绝。
- `inferred` 且无 `memory_ids` 属于画像库原生记录，按画像数据处理（仍受否认/维度抑制约束）。

**代码位置**：`siu_context/provenance.py`、`siu_context/builder.py`（画像块、时间线块、记忆块）。

**测试**：P01–P04、P08–P12、P16、P17；HTTP 出站 `test_provenance_http.py`。

## 2. 时间线独立过滤

**根因**：时间线只检查 `dropped_profile_ids`，而画像每维度只遍历前 6 条；排在第 7 条之后的受限画像，其时间线变更仍会出站。

**修复**：`builder.py` 对每条时间线记录独立 `check_entry`，附带 `snapshot.memory_ids`（历史快照里的来源也参与判定），不再依赖画像是否入选、排序或预算。

**测试**：P05/P06——同一维度 7 条画像，受限条目排在第 7 条且在时间线中，断言出站无该正文且 `dropped_items` 有 `timeline/usage_disabled`。

## 3. 敏感等级沿派生路径传播

**根因**：`privacy.allows()` 只作用于原始记忆块；画像/时间线只要字面量不同，`scrub_sensitive()` 就匹配不到。

**修复**：派生条目的来源在 `ProvenancePolicy` 里重新走一遍 `privacy.allows(source, local=...)`；远程默认只允许 `normal`。`scrub_sensitive` 保留为额外防线，不再是权限系统。

**测试**：P04（normal+sensitive 融合）、P12（敏感原文 → 摘要改写）、P16（同一内容 local 放行 / remote 阻断）、HTTP 出站（`H-7788` 与摘要均不出站）。

**关于 localhost**：`/health.runtime.scope` 与 `_ContextPrivacy` 仍按 base_url 是否回环判定，并在 `reason` 中声明"回环也可能是转发到远程的代理"。本轮没有把"localhost 一定安全"写进任何文档或 UI 承诺。

## 4. 规模边界与 fail-closed

**根因**：`_build_context` 用 `store.list(status="active", limit=1000)` 构造"可用集合"，超过 1000 条时窗口外来源被判为不可用或漏判；查询异常时退回宽松默认。

**修复**：
- 新增 `MemoryStore.get_many(ids)`：SQL `IN` 分块（400/块），**无固定上限**，包含 deleted/superseded 以便区分"不存在"和"已删除"。
- 来源判定按需查询，不再预加载全表。
- 查询异常 → `R_ERROR`（`provenance_unavailable`），派生信息不发送；对话仍可正常进行，只是不带个人上下文。
- 来源缺失 → `R_MISSING`；不默认允许。

**测试**：P07（1005 条记忆，第 1005 条禁用仍被准确拦下）、P11（`get_many` 抛异常 → 不出站、不崩溃）。

## 5. 旧前端兼容路径

**修改**（`SIU对话原型.html`）：

| 操作 | 旧行为 | 现在 |
|---|---|---|
| 禁止参与 | 404/405 时回退 `/memory/delete` 软删除 | 明确提示"缺少 /memory/usage，请升级"，不改状态 |
| 恢复参与 | 回退 `/memory/restore` | 同上 |
| 否认画像 | 回退 `/profile/delete` + localStorage 账本 | 明确提示"缺少 /profile/deny"，不改状态 |
| 禁止推断 | 本地 `blockedDims` 假生效 | 明确提示"缺少 /profile/suppress" |
| 永久静音 | 回退 `days: 3650` | 明确提示"缺少 permanent"，不静音 |

删除记忆（`/memory/delete`）与恢复已删除（`/memory/restore`）仍保留，但只表达生命周期，不再被当作"禁止参与"。

**测试**：`tests/test_frontend_compat.py`（5 项静态断言，P18）。

## 6. 测试结果

```
python -m unittest discover -s tests -p "test_*.py"
Ran 148 tests — OK
```

| 层级 | 结果 |
|---|---|
| 单元 / HTTP（Python 3.10，Windows） | 148 OK（2.1 的 125 + 新增 23） |
| 新增来源权限单测 | 16（P01–P17，P05/P06 合并为一个场景） |
| 真实出站（`/chat` → 假模型，非回环地址） | 2 项，断言请求正文不含混合来源/敏感摘要 |
| 浏览器 E2E（真实 Chromium + 代理 + 假模型） | **26/26 PASS**（T13 改为 DOM 条目数 == `context_used.items` 长度；新增 T13b 派生块） |
| JS 语法 | 1 文件 ok |
| 隐私扫描 | 109 文件 clean |
| CI | 见第 8 节 |

E2E 证据：`tests/e2e/e2e_2_1.py`，输出摘要 `pass=26 fail=0`。

## 7. 未验证 / 仍存在的限制

1. 真实 DeepSeek 端点的语义质量与远程出站未在本轮实测；远程测试使用可控假端点（`127.0.0.2` + 假模型）。
2. "localhost 是否为转发代理"无法从进程内证明；只能提示，不能保证。若要强保证，需要用户显式声明，或改用可验证的本地回环 socket。
3. 附件"读取"与"发往远程模型"仍无独立授权 UI。
4. 摘要、复盘、主动问题的生成路径目前只做 `scrub_sensitive`；它们的**产物**若写入画像/记忆，会继承来源规则，但生成当下的输入仍是原始对话（不是记忆派生）。
5. 多账号隔离由 store 的 `user_id` 约束覆盖（P17），但浏览器 E2E 仍是单用户。
6. 迁移只做"加列/加表"，旧"软删除即禁止参与"的数据不自动解释。

## 8. CI

GitHub Actions（windows-latest, Python 3.10）在 `2fb9852` 上即已失败。分支推送后共跑了三轮：

| 运行 | 提交 | 结果 | 失败点 |
|---|---|---|---|
| 47155442470 | `5b3a7e8` | failure | 测试输出编码 |
| 47156395352 | `f5cb729` | failure | `UnicodeEncodeError` 仍出现；`test_provenance_http` 两例 `RemoteDisconnected` |
| 47158970778 | `9afcd0a` | **success** | — |

第三轮的根因不是假模型监听/回环地址，而是 **`/chat` 处理线程在构造系统提示时崩溃**，连接被直接关闭：

- `siu_deepseek_proxy.py` 用 `datetime.now().strftime("%Y年%m月%d日 %A")` 生成中文日期。Windows runner 的 locale 编码为 cp1252，`strftime` 遇到格式串里的中文字面量抛 `UnicodeEncodeError: 'locale' codec can't encode character '\u5e74'`，请求线程直接异常退出，客户端看到的就是 `RemoteDisconnected`。
- 修复：新增 `_today_cn()`，用整数拼接日期与中文星期表，完全不经过 `strftime`；`/chat` 与日记提示两处调用统一替换（`9afcd0a`）。
- 另外保留前一轮的两项防御：测试里的中文 `print` 改为 ASCII；工作流测试步骤加 `PYTHONIOENCODING=utf-8` / `PYTHONUTF8=1`。

最终 CI（https://github.com/boendavid03-web/siu/actions/runs/47158970778）全部步骤 success：Python syntax、JavaScript syntax、Unit tests（`Ran 148 tests … OK`）、Privacy scan（`clean: 111 files scanned`）。

- 状态：**通过**（`9afcd0a`）。

## 9. 数据迁移与回滚

- 升级不需要改表结构（2.1.1 只改代码与判定）；启动迁移仍只补 `usage_enabled` 列。
- 真实实例升级流程见 `docs/SIU_2_1_1_UPGRADE_PLAN.md`，未获确认前不停止/替换 8787。
- 回滚：`git revert <merge_commit>`；数据库无需回滚（没有新表/新列）。
- 用户数据备份：升级前复制 `user_states/` 与 `user_memory/`，并跑 `GET /export/bundle`。

## 10. 交付

- 分支：`feature/siu-2.1.1-privacy-hardening`
- 关键提交：`5b3a7e8`（来源策略与测试）→ `f5cb729`（文档与 CI 编码）→ `9afcd0a`（`/chat` 中文日期去 `strftime`）→ `e334cd1`（CI 记录，主分支顶端）
- 已 fast-forward 合并：`develop`、`main` 均为 `e334cd1`
- 通过运行：https://github.com/boendavid03-web/siu/actions/runs/47160303222（`e334cd1`）
- 本报告：`docs/SIU_2_1_1_PRIVACY_AUDIT.md`
