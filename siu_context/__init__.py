# -*- coding: utf-8 -*-
"""SIU 2.1 Context Core（上下文核心）。

目标：把"随数据变化的上下文"（记忆 / 画像 / 课表 / 兴趣 / 最近变化）收口到
**一个 builder**，统一负责挑选、排序、截断、隐私过滤与来源记录，输出：

1. `system_extra`：要追加到 system 的文本（按固定顺序，段落标题稳定）；
2. `context_used`：给前端/测试的结构化账本（哪些块进了、为什么、花了多少 token、
   哪些因隐私被剔除）。

边界（刻意不接管）：协议固定文案（人格、模式、附件规则、工具说明、协议段落）
仍由调用方拼接——builder 只处理"会随用户数据变化"的部分，避免把整段 prompt
搬进新模块造成回归。

设计约束：
- 纯计算：只读传入的 store/profile（duck-typing），不写库、不发网络请求。
- 可注入隐私策略：`privacy` 需提供 `allows(memory_item, local=bool) -> bool`；
  未提供时视为"全部允许"（调用方负责传入真实策略）。
- 预算可证明：所有块先估算 token 再入列，超预算按优先级丢弃，绝不静默超限。
"""

from .builder import (
    Block,
    ContextBudget,
    ContextResult,
    build_context,
    estimate_tokens,
)
from .provenance import (
    ProvenancePolicy,
    Verdict,
    check_entry,
)

__all__ = [
    "Block",
    "ContextBudget",
    "ContextResult",
    "build_context",
    "estimate_tokens",
    "ProvenancePolicy",
    "Verdict",
    "check_entry",
]
