"""Chunked analysis and final synthesis orchestration."""

from __future__ import annotations

import json

from .content import chunk_text
from .domain import AnalysisResult
from .errors import RetryableProcessingError
from .ports import ModelClient


def analyze_text(
    text: str,
    *,
    model_client: ModelClient,
    max_text_chars: int,
) -> AnalysisResult:
    """Analyze text in chunks and synthesize one final six-field result."""
    chunks = chunk_text(text, max_chars=max_text_chars) or [text]
    partials = [model_client.analyze(chunk) for chunk in chunks]
    if not all(isinstance(item, AnalysisResult) for item in partials):
        raise RetryableProcessingError("analysis result was invalid")
    if len(partials) == 1:
        return partials[0]
    return model_client.analyze(_synthesis_prompt(partials))


def _synthesis_prompt(partials: list[AnalysisResult]) -> str:
    serialized = [
        {
            "title_zh": result.title_zh,
            "summary_zh": result.summary_zh,
            "key_points_zh": list(result.key_points_zh),
            "topic_tags_zh": list(result.topic_tags_zh),
            "follow_up_items_zh": list(result.follow_up_items_zh),
            "limitations_zh": result.limitations_zh,
        }
        for result in partials
    ]
    return (
        "请根据以下各分块的六字段分析，输出一个唯一的最终六字段 JSON 结果。"
        "请生成一个统一标题，不要简单拼接分块标题；合并摘要，并对关键观点、"
        "主题标签和后续事项去重，合并局限性。只能返回符合六字段合同的 JSON 对象。\n"
        "各分块分析：\n"
        f"{json.dumps(serialized, ensure_ascii=False)}"
    )
