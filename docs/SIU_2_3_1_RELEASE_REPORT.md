# SIU 2.3.1 发布报告（Studio 收口 + 缺陷修复 + 分支整合）

- 日期：2026-12-07
- 分支：`feature/siu-2.3.1-integration`（PR #2 → `develop`）
- 基线：`origin/main@5e46e80`（2.2.1 之后）
- 定位：**收口版本**，不加新功能；把 2.3 Studio 合入 2.2.1 基线并修掉已知缺陷

## 1. 一句话结论

2.3 Studio 已经能在 2.2.1 的安全基线上跑通「一句话建模块 → 预览 → 安装 → 录数据 → 自然语言改 → 升级 → 回滚 → 数据还在」，CI 隐私扫描由红转绿，4 个已确认缺陷修复，本地 370 条单测 + 57 条浏览器断言全过。

## 2. 做了什么（逐条可查证）

| # | 事项 | 结论 | 证据 |
|---|---|---|---|
| 1 | CI 隐私扫描 | 2 命中 → 0 | 干净 clone `privacy_scan.py --strict` exit 0；`--history` 高危密钥 0 |
| 2 | 分支整合 | 完成，未覆盖 2.2.1 | merge 冲突处取 main 版；合并后 347→370 全绿，2.1/2.2 回归 26+8 全过 |
| 3 | 回滚丢数据 | 修复 | 真库单测 2 条 + Chromium E2E S11–S16（57 断言全过） |
| 4 | PWA 缓存 | 修复（策略级） | `test_sw_cache_policy.py` 11 条；浏览器四态**未验证** |
| 5 | 版本不可变 | 修复 | `test_studio_versions` 9 条 + `test_studio_store` 14 条 |
| 6 | LLM 路由注入（P1 最小版） | 完成最小链路 | `test_studio_llm_wiring.py` 5 条，证据来自真实 `POST /studio/preview` |
| 7 | 契约细校验（P1） | **未完成** | 明确放弃：entity 正则、label 长度、字段数、enum 去重、default 类型、max_len、timeline.date_field、组件必需字段 |

## 3. 测试数字（全部本地实跑，2026-12-07）

| 项目 | 数字 | 命令 |
|---|---|---|
| 单元/HTTP 测试 | **370 OK** | `python -m unittest discover -s tests -p "test_*.py"` |
| Studio 主闭环 E2E | **57 断言，fail=0** | `python tests/e2e/e2e_2_3.py` |
| 跨账号隔离 | **10/10** | `python tests/e2e/e2e_2_3.py --isolation` |
| 2.1 回归 | **26/26** | `python tests/e2e/e2e_2_1.py` |
| 2.2 回归 | **8/8** | `python tests/e2e/e2e_2_2.py` |
| CI | 见 PR #2 checks | GitHub Actions：py_compile/compileall + JS 语法 + unittest + 隐私扫描 |

## 4. 合并策略（为什么这样解冲突）

| 冲突文件 | 处理 | 理由 |
|---|---|---|
| `siu_understanding/{__init__,answer_extractor,feedback}.py` | 取 main | main 有 2.2.1 的三处安全修复（预算原子预占、确认前复核、缺口排序），Studio 侧是同一份代码的另一条分支线 |
| `siu_user_model.py` | 取 main | 同上，差异全是 EOL 层面的重排 |
| `docs/SIU_2_2_RELEASE_REPORT.md`、`docs/SIU_API_CONTRACT_2_2.md` | 取 main | 2.2.1 发布后已更新，Studio 侧是旧副本 |
| `tests/siu_test_support.py`、`tests/e2e/siu_e2e_support.py` | 取并集 | main 结构 + 追加 `siu_studio`/`studio_ui`/`studio_ui.js` 复制项 |
| `CHANGELOG.md` | 取并集 | 保留 dark-mode 的字号条目 + main 的 2.2.1 条目 |

## 5. 已知风险（不藏）

1. **SW 缓存只做到策略级**：network-only 前缀、`SW_VERSION` 升级、清旧 cache、`no-store` 响应头都有测试，但没在真实浏览器里观测「离线 → 登出 → 换账号」后是否有缓存残留。
2. **LLM 注入是薄封装**：没有流式、没有多轮、没有真实付费模型的质量与成本评测；prompt 注入仅靠 manifest 校验兜底，没有额外的提示词隔离层。
3. **契约细校验缺口**：冻结契约 §1.2/§1.3 里 entity 正则、label ≤20、字段数 1–20、enum 去重与数量、default 类型匹配、max_len 上下限、`timeline.date_field` 类型约束、组件必需字段都**未实现**，当前对非法 manifest 的接受面比契约宽。这会在用户手写 manifest 时表现为"该拒的没拒"。

## 6. 下一步（交给 Alpha 冲刺）

- Day2 起按 `docs/SIU_ALPHA_SPRINT.md` 推进；Studio 线只修发布阻塞，不再扩功能。
- 契约细校验排进 Day3–Day4 的空档，或由 Studio 线单独出一个 `2.3.2` 补丁。
- 真实 8787 实例的升级仍需单独确认：备份 → 迁移 dry-run → 隔离启动 → PWA/桌面端验证 → 回滚演练。
