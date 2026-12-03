# -*- coding: utf-8 -*-
"""SIU 2.2 主动用户理解（Active User Understanding）。

- ``gaps``：证据支撑的认知缺口（missing / uncertain / stale / conflict /
  changing / unfinished / unexplored）。
- ``question_generator``：受控 LLM 问题生成 + 确定性校验/降级。
- ``answer_extractor``：回答的结构化提取（事实/偏好/临时状态/推断分开）。
- ``feedback``：用户反馈与个性化排序倾向。
- ``service``：串起缺口、生成、回答落库、反馈与调用预算。

所有数据按 ``user_id`` 隔离；进入模型的文本必须先通过
``siu_context.ProvenancePolicy`` 的逐来源校验。
"""

from .gaps import GAP_TYPES, GapDetector, GapStore
from .question_generator import QuestionGenerator, validate_questions
from .answer_extractor import AnswerExtractor
from .feedback import FeedbackStore
from .service import UnderstandingService

__all__ = [
    "GAP_TYPES", "GapStore", "GapDetector",
    "QuestionGenerator", "validate_questions",
    "AnswerExtractor", "FeedbackStore", "UnderstandingService",
]
