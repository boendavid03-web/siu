# SIU 双 Agent 协同开发规范

> 目的：让 ChatGPT（GitHub 侧）与本地开发 Agent 都能改代码，但不会互相覆盖、不会把未验证提交当成稳定版本。
> 本文件是工程状态入口；源码、测试和 CI 才是事实来源。

## 1. 当前活跃分支

| 分支 | 用途 | 状态 |
|---|---|---|
| `main` | 稳定发布 | 2.2，`5ce7665718ad291df19dd49d6d50488dd9439ebb` |
| `develop` | 集成分支 | 2.2，`41fc546b63c87cf087807bff1371e46a1b8a44ff` |
| `feature/siu-2.2-review-fixes` | ChatGPT 修复分支 | `b6d1a1303e0333e652f06426ec8f61ac6d7fcec4`；CI 红，未合并 |
| `feature/siu-2.2.1-integration` | 本地 2.2.1 集成 | 基于 2.2 最终树 + ChatGPT `b6d1a13` + 本地修复；**本地未推送** |

不得 force push，不得覆盖未知远程提交。每轮开始先 fetch；若 `github.com:443` 不可达，改用 GitHub API / codeload 读取真实 SHA，不得用旧快照冒充远程。

## 2. 模块所有权

| 模块 | 主写方 | 说明 |
|---|---|---|
| `siu_context/provenance.py` | 本地 Agent | 递归来源、循环/深度、fail-closed |
| `siu_memory/engine.py` | 本地 Agent | 幂等、去重、provenance 合并 |
| `siu_understanding/*` | 双方 | ChatGPT 提交必须先由本地 Agent 独立复现测试 |
| `siu_proactive.py` | 本地 Agent | claim/release、stale 恢复、主题匹配 |
| `siu_deepseek_proxy.py` | 双方 | API 契约、出站策略；改动需 HTTP 测试 |
| `SIU对话原型.html` | 双方 | 前端交互；改动需 Chromium E2E |
| `tests/*` | 双方 | 不得删除测试/弱化断言换绿 |
| `docs/*` | 双方 | 发布/交接文档以最终源码为准 |

共享文件修改前，先在本文档记录“谁在改、改什么”；冲突时以最新远程 SHA 为基线，不覆盖对方已推送提交。

## 3. 分支与提交规则

1. 每个 Agent 使用独立分支；小粒度、可回滚提交。
2. 不重写历史；不 force push；不覆盖未知提交。
3. 提交前必须：Python 语法、相关单元/HTTP 测试、隐私扫描；涉及前端加 Chromium E2E。
4. 未通过测试不合并 `develop/main`。
5. 真实用户数据、付费模型调用、真实 8787 实例替换/迁移，必须单独获得用户授权。
6. 完成且脱敏的工作及时提交并推送；无法直连 GitHub 时用 GitHub API 写入真实 commit，并在本文档记录 SHA。

## 4. 接口契约（2.2.1 相关）

- `/understanding/analyze`：显式触发；服务端先做来源权限过滤，`allow_memory=false` 时返回空统计且不调用模型。
- `/understanding/settings`：新增 `auto_analyze`（默认 false）；保存后立即生效。
- `/proactive/queue`、`/proactive/next`：只有 `auto_analyze=true` 才自动分析；否则只读已有候选。
- `/proactive/answer`：保存失败返回 `ok=false, status=save_failed, saved=false, errors`；`pending_confirm` 返回 `ok=true` 但 `saved=false`，等待确认。
- `/proactive/confirm`：`accept` 必须是布尔；`accept=true` 还要求服务端 `auto_save` 与 `allow_memory` 同时允许；并发确认返回 `confirmation_in_progress`。
- 缺口 `evidence_available=false` 时，`state()` 返回 `blocked=true` 并隐藏原始描述/摘要。

## 5. 本轮已完成（本地 2.2.1）

- 独立审查 ChatGPT `6abacab` / `b6d1a13`；定位 CI 红根因为缺口排序，不是测试错误。
- 递归 provenance、去重不降权、缺口生成前过滤、blocked gap 脱敏。
- `answering` 15 分钟回收；保存失败可见、可重试；确认显式授权。
- 预算原子预占、失败计数、Token 传递；`auto_analyze` 默认关闭。
- 新增 12 项 2.2.1 回归 + 1 项 HTTP 无授权不调用模型。
- 本地验证：Python 198/198 OK；2.1 E2E 26/26；2.2 E2E 8/8；JS OK；隐私扫描 clean（131 files）；30 例合成评测策略符合率 100%。

## 6. 待集成 / 待验证

- 2.2.1 集成分支尚未推送；远端 CI 未触发。
- 真实付费模型评测未执行；`tools/eval_real_model_2_2_1.py` 默认 dry-run。
- 真实 8787 实例未停/未写/未迁移；升级准备见 `docs/SIU_2_1_1_UPGRADE_PLAN.md`。
- 已知限制：词面支撑守卫不是语义蕴含；主题匹配不解决中英文同义词；`auto_analyze` 默认关闭改变 2.2 面板行为；去重规则变化需说明。

## 7. 下一阶段

完成 2.2.1 远端 CI、合并与发布报告后，冻结非必要认知基础设施修改；进入 SIU Studio（自然语言创建功能、数据结构/表单生成、模块安装、权限、版本/回滚）。Studio 不在 2.2.1 提前实现。

## 8. 更新记录

- 2026-12-04：创建本文档，记录 2.2.1 集成状态与双方边界。
