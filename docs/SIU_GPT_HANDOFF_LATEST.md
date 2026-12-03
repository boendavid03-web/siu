# SIU GPT Handoff · 最新

- 更新时间：2026-12-04
- 当前分支：`feature/siu-2.2-active-understanding`
- 2.2 本地功能提交：`21efe025a545e0f7f6900ff37091e7d1fd64233d`（文档提交 `efca92c`）
- 2.2 远端提交：`4b66ddf599fcbb2c35f3930f2d2810ae5e43a667`（内容与本地最终树一致）
- 远端 CI：run 47172049333，**success**
- 合并状态：已合并 `develop` / `main`，以远端分支 HEAD 为准
- 基线：`4980bdfc9557debf7fb8c82b1a3cb478869cb7ee`（2.1.1）
- 真实 8787 实例：**未停、未写、未迁移**

## 本轮已完成

1. `siu_understanding/` 五个模块：缺口、问题生成、回答提取、反馈、编排服务。
2. 七类缺口 + 证据链 + 来源权限 + 否认/抑制/静音/冷却/配额。
3. LLM 问题生成 Schema 校验；模型失败降级规则；重复刷新缓存。
4. 回答结构化提取；不确定表达不写成事实；已确认画像不被覆盖；三种保存权限分离；并发 claim。
5. 反馈学习与有限追问（最多一层）。
6. `/understanding/*`、`/proactive/feedback`、`/proactive/confirm`、`/proactive/answer` 服务化。
7. 前端主动提问中心与「AI 眼中的我」2.2 区块。
8. 176 Python 测试、Chromium E2E 8/8、2.1 E2E 26/26、30 例合成评测。

## 如何复现

```bash
cd <repo>
python -m unittest discover -s tests -p "test_*.py"
python tests/eval_synthetic_2_2.py
SIU_CHROME=/path/to/chromium python tests/e2e/e2e_2_2.py
SIU_CHROME=/path/to/chromium python tests/e2e/e2e_2_1.py
```

测试必须用临时目录/随机端口/假模型，不得连真实实例。

## 尚未完成 / 下一步

- 远端 CI 已触发并通过；后续文档提交需再核对一次 Actions。
- 已合并 `develop`/`main`；后续改动继续走分支，不 force push。
- 真实模型小规模语义评测需用户授权与预算；当前只有脚本模型合成评测。
- 真实实例升级需按 `docs/SIU_2_1_1_UPGRADE_PLAN.md` 做 WAL 一致性备份（SQLite Backup API）、`/export/bundle` 覆盖核对、隔离演练；未获确认前不得停/换实例。
- P2 未做：普通对话内主动提问、桌面主动通知、更复杂时机判断。

## 关键文件

- 设计：`docs/SIU_2_2_ACTIVE_UNDERSTANDING_DESIGN.md`
- 评测：`docs/SIU_2_2_EVALUATION_REPORT.md`
- 发布：`docs/SIU_2_2_RELEASE_REPORT.md`
- 核心：`siu_understanding/service.py`、`gaps.py`、`question_generator.py`、`answer_extractor.py`、`feedback.py`
- 前端：`SIU对话原型.html`（`_pRenderProactiveUnderstanding`、`_pRenderUnderstanding`、`_pProcCard`）

## 已知风险

- 主题校验放宽为「非空、无控制字符」，黑名单/静音由策略层负责；如果下游依赖固定枚举需同步调整。
- 合成评测 100% 只是脚本期望命中，不能对外宣称真实用户体验提升。
- 启发式评分/置信度不是校准概率。
- 回滚到 2.1.1 后旧代码不会执行 2.2 投递前来源复核，不能以“数据库兼容”作为隐私安全回滚依据。
