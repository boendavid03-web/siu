# SIU GPT Handoff · 最新

## 2.3.1（当前，2026-12-07）

- 分支：`feature/siu-2.3.1-integration`（PR #2 → `develop`，**未合并 main**，等确认）
- 基座：`origin/main@5e46e80`（2.2.1 之后）+ merge `feature/2.3-studio@f85b5d9`
- 状态：Studio 全量已并入，4 个 P0 缺陷修复，LLM 路由注入最小版完成
- 本地实测：`unittest` **370 OK**；`e2e_2_3.py` **57 断言 fail=0**；跨账号隔离 **10/10**；2.1 回归 **26/26**；2.2 回归 **8/8**
- 真实 8787 实例：**未停、未迁移、未读写**
- 未完成（如实）：契约细校验（entity 正则/label 长度/字段数/enum 去重/default 类型/max_len/timeline.date_field/组件必需字段）；SW 浏览器四态未验证；LLM 无流式、无真实模型评测
- 发布报告：`docs/SIU_2_3_1_RELEASE_REPORT.md`；产品线看板：`docs/SIU_ALPHA_SPRINT.md`

## 2.2.1（历史）

- 更新时间：2026-12-04
- 当前集成分支：`feature/siu-2.2.1-integration`
- 集成分支基座：2.2 最终树 `d050733`
- ChatGPT 修复分支：`feature/siu-2.2-review-fixes`，HEAD `b6d1a1303e0333e652f06426ec8f61ac6d7fcec4`
- 2.2.1 状态：**已发布并合并至 develop / main；CI 全绿**
- 远端集成分支 HEAD：`16516229d95daf9c8d4b8d11bb804c92b5826b31`
- PR #1：`https://github.com/boendavid03-web/siu/pull/1`（已合并）
- 远端 develop：`231c480ae3fd3cb78c13c31a7dad40be03990225`
- 远端 main：`0589f9088074bf5eb23d159a3909aef017807a1e`
- CI：集成 `47241845275`、main `47243245813`、develop `47243216836`，均 success
- 真实 8787 实例：**未停、未写、未迁移**

## 本轮完成

1. 独立审查 ChatGPT 两个提交；没有直接合并其红色 CI 分支。
2. 定位 CI 失败根因：`QuestionGenerator` 盲取前 8 个缺口，空画像 `missing` 挤掉有证据的 `changing`；改为确定性排序。
3. 递归 provenance：父来源禁用/删除/缺失/类型或敏感不允许/循环/超深 → 整条拒绝；去重不降权；`external_id` 幂等并合并父来源。
4. 缺口生成前过滤；`state()` 对 blocked gap 脱敏。
5. `answering` 15 分钟回收；保存失败返回 `saved=false/save_failed` 且可重试；确认必须显式 `accept`。
6. 预算原子预占、失败调用计数、Token 传递；`auto_analyze` 默认关闭。
7. 新增 12 项 2.2.1 回归 + 1 项 HTTP 无授权不调用模型。
8. 新增真实模型评测 dry-run 工具：`tools/eval_real_model_2_2_1.py`；方案见 `docs/SIU_REAL_MODEL_EVALUATION_PLAN.md`。

## 如何复现

```bash
cd <repo>
export NO_PROXY=localhost,127.0.0.1,127.0.0.2,::1
python -m unittest discover -s tests -p "test_*.py"
python tests/eval_synthetic_2_2.py
SIU_CHROME=/path/to/chromium python tests/e2e/e2e_2_2.py
SIU_CHROME=/path/to/chromium python tests/e2e/e2e_2_1.py
python tools/privacy_scan.py --strict
python tools/eval_real_model_2_2_1.py   # dry-run, no network
```

测试必须用临时目录、随机端口、假模型；不得连真实 8787。

## 当前结果

- Python：**198 / 198 OK**
- 2.1 E2E：**26 / 26 PASS**
- 2.2 E2E：**8 / 8 PASS**
- JS 语法：OK
- 隐私扫描：clean（131 files）
- SQLite 完整性：1,219 个临时测试库 `PRAGMA integrity_check=ok`
- 合成评测：策略符合率 100%；相关性（仅应问）100%；正确拒绝率 100%；隐私违规 0；事实错误 0
- 真实模型付费评测：**未执行**
- 远端 2.2.1 CI：集成 `47241845275` success；main `47243245813` success；develop `47243216836` success

## 尚未完成 / 下一步

- 2.2.1 代码已发布；本条文档更新为发布后状态。
- 真实模型评测需用户显式授权预算；不得默认 `--live`。
- 真实 8787 升级仍需用户确认后做：版本识别、SQLite Backup API 备份、迁移 dry-run、隔离启动、PWA/桌面端验证、回滚演练。
- 2.3 SIU Studio 未开始；本轮冻结非必要认知基础设施修改。

## 关键文件

- 发布报告：`docs/SIU_2_2_1_RELEASE_REPORT.md`
- 真实实例升级方案：`docs/SIU_2_2_1_UPGRADE_PLAN.md`
- 协同规范：`docs/SIU_AGENT_COLLABORATION.md`
- 真实评测方案：`docs/SIU_REAL_MODEL_EVALUATION_PLAN.md`
- 设计：`docs/SIU_2_2_ACTIVE_UNDERSTANDING_DESIGN.md`
- 合成评测：`docs/SIU_2_2_EVALUATION_REPORT.md`
- 核心：`siu_understanding/service.py`、`gaps.py`、`question_generator.py`、`siu_context/provenance.py`、`siu_memory/engine.py`
- 前端：`SIU对话原型.html`（自动分析开关、待确认回答）

## 已知风险

- 词面支撑守卫不是语义蕴含；真实模型可能误拒合理改写，也可能复制证据短语绕过。
- 主题匹配不解决中英文同义词。
- `auto_analyze` 默认关闭改变 2.2 面板行为。
- 旧 blocked gap 的原始描述仍留在 SQLite 本地表中，但 `state()` 已脱敏且不出站。
- 去重规则改为同 sensitivity 才合并，旧数据行为可能变化。
