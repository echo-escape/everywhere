from __future__ import annotations

import json
import socket
from urllib.error import HTTPError, URLError

import pytest

from knowledge_worker.config import WorkerConfig
from knowledge_worker.domain import AnalysisResult, OcrProcessingResult
from knowledge_worker.errors import PermanentProcessingError, RetryableProcessingError
from knowledge_worker.deepseek import (
    DeepSeekClient,
    NullModelClient,
    parse_analysis_response,
    parse_ocr_processing_response,
)


def make_config(**overrides: object) -> WorkerConfig:
    values: dict[str, object] = {
        "deepseek_api_key": "test-api-key",
        "deepseek_model": "deepseek-chat",
        "deepseek_base_url": "https://api.deepseek.com",
        "request_timeout_seconds": 45,
    }
    values.update(overrides)
    return WorkerConfig(**values)


def model_response(content: str) -> dict[str, object]:
    return {"choices": [{"message": {"content": content}}]}


class FakeHTTPResponse:
    def __init__(self, payload: object) -> None:
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class FakeOpener:
    def __init__(self, response: object | None = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.requests: list[tuple[object, int]] = []

    def open(self, request: object, *, timeout: int) -> FakeHTTPResponse:
        self.requests.append((request, timeout))
        if self.error is not None:
            raise self.error
        return FakeHTTPResponse(self.response)


def test_parse_analysis_response_converts_json_lists_to_tuples() -> None:
    result = parse_analysis_response(
        json.dumps(
            {
                "title_zh": "自动标题",
                "summary_zh": "摘要",
                "key_points_zh": ["要点一", "要点二"],
                "topic_tags_zh": ["主题"],
                "follow_up_items_zh": [],
                "limitations_zh": "限制",
            },
            ensure_ascii=False,
        )
    )
    assert result == AnalysisResult(
        title_zh="自动标题",
        summary_zh="摘要",
        key_points_zh=("要点一", "要点二"),
        topic_tags_zh=("主题",),
        follow_up_items_zh=(),
        limitations_zh="限制",
    )


def test_parse_ocr_processing_response_returns_reconstructed_text_and_analysis() -> None:
    result = parse_ocr_processing_response(
        json.dumps(
            {
                "reconstructed_text": "标题\n\n第一项\n第二项",
                "title_zh": "自动标题",
                "summary_zh": "摘要",
                "key_points_zh": ["要点一"],
                "topic_tags_zh": ["主题"],
                "follow_up_items_zh": ["后续"],
                "limitations_zh": "限制",
            },
            ensure_ascii=False,
        )
    )

    assert result == OcrProcessingResult(
        reconstructed_text="标题\n\n第一项\n第二项",
        analysis=AnalysisResult(
            title_zh="自动标题",
            summary_zh="摘要",
            key_points_zh=("要点一",),
            topic_tags_zh=("主题",),
            follow_up_items_zh=("后续",),
            limitations_zh="限制",
        ),
    )


@pytest.mark.parametrize(
    "payload",
    [
        json.dumps(
            {
                "reconstructed_text": "正文",
                "title_zh": "标题",
                "summary_zh": "摘要",
                "key_points_zh": [],
                "topic_tags_zh": [],
                "follow_up_items_zh": [],
                "limitations_zh": "",
                "extra": "not allowed",
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "reconstructed_text": "   ",
                "title_zh": "标题",
                "summary_zh": "摘要",
                "key_points_zh": [],
                "topic_tags_zh": [],
                "follow_up_items_zh": [],
                "limitations_zh": "",
            },
            ensure_ascii=False,
        ),
    ],
)
def test_parse_ocr_processing_response_rejects_an_invalid_contract(payload: str) -> None:
    with pytest.raises(RetryableProcessingError):
        parse_ocr_processing_response(payload)


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        json.dumps([]),
        json.dumps({"summary_zh": "only missing fields"}),
        json.dumps(
            {
                "title_zh": "自动标题",
                "summary_zh": "摘要",
                "key_points_zh": ["要点"],
                "topic_tags_zh": ["主题"],
                "follow_up_items_zh": [],
                "limitations_zh": "限制",
                "extra": "not allowed",
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "title_zh": "自动标题",
                "summary_zh": "摘要",
                "key_points_zh": ["要点", 3],
                "topic_tags_zh": ["主题"],
                "follow_up_items_zh": [],
                "limitations_zh": "限制",
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "title_zh": "自动标题",
                "summary_zh": None,
                "key_points_zh": ["要点"],
                "topic_tags_zh": ["主题"],
                "follow_up_items_zh": [],
                "limitations_zh": "限制",
            },
            ensure_ascii=False,
        ),
    ],
)
def test_parse_analysis_response_rejects_malformed_or_invalid_schema(
    payload: str,
) -> None:
    with pytest.raises(RetryableProcessingError) as exc_info:
        parse_analysis_response(payload)

    assert "not json" not in str(exc_info.value)
    assert "summary_zh" in str(exc_info.value) or "analysis" in str(exc_info.value)


@pytest.mark.parametrize("title", ["", "   ", "题" * 121, None])
def test_parse_analysis_response_rejects_invalid_title(title: object) -> None:
    payload = {
        "title_zh": title,
        "summary_zh": "摘要",
        "key_points_zh": [],
        "topic_tags_zh": [],
        "follow_up_items_zh": [],
        "limitations_zh": "",
    }

    with pytest.raises(RetryableProcessingError):
        parse_analysis_response(json.dumps(payload, ensure_ascii=False))


def test_null_model_client_returns_deterministic_empty_analysis_result() -> None:
    client = NullModelClient()

    result = client.analyze("ignored input")

    assert result == AnalysisResult()


def test_deepseek_client_uses_configured_request_payload_headers_and_timeout() -> None:
    opener = FakeOpener(
        response=model_response(
            json.dumps(
                {
                    "title_zh": "自动标题",
                    "summary_zh": "摘要",
                    "key_points_zh": ["要点"],
                    "topic_tags_zh": ["主题"],
                    "follow_up_items_zh": [],
                    "limitations_zh": "限制",
                },
                ensure_ascii=False,
            )
        )
    )
    client = DeepSeekClient(make_config(), opener=opener)

    result = client.analyze("请总结这段内容")

    assert result.summary_zh == "摘要"
    assert result.key_points_zh == ("要点",)
    assert len(opener.requests) == 1
    request, timeout = opener.requests[0]
    assert timeout == 45
    assert request.full_url == "https://api.deepseek.com/chat/completions"
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer test-api-key"
    assert request.get_header("Content-type") == "application/json"
    payload = json.loads(request.data.decode("utf-8"))
    assert payload == {
        "model": "deepseek-chat",
        "messages": [
            {
                "role": "system",
                "content": (
                    "请只返回有效 JSON 对象，且必须包含以下六个键："
                    "title_zh、summary_zh、key_points_zh、topic_tags_zh、"
                    "follow_up_items_zh、limitations_zh。"
                    "title_zh、summary_zh 和 limitations_zh 必须是字符串；"
                    "title_zh 规范化后不能为空且最长 120 个字符；"
                    "key_points_zh、topic_tags_zh、follow_up_items_zh 必须是字符串数组。"
                ),
            },
            {"role": "user", "content": "请总结这段内容"},
        ],
        "response_format": {"type": "json_object"},
    }


def test_deepseek_client_returns_ocr_reconstruction_and_analysis_in_one_request() -> None:
    opener = FakeOpener(
        response=model_response(
            json.dumps(
                {
                    "reconstructed_text": "会议纪要\n\n- 确认范围",
                    "title_zh": "会议纪要",
                    "summary_zh": "项目范围已确认。",
                    "key_points_zh": ["确认范围"],
                    "topic_tags_zh": ["项目"],
                    "follow_up_items_zh": ["安排开发"],
                    "limitations_zh": "原图局部模糊。",
                },
                ensure_ascii=False,
            )
        )
    )
    client = DeepSeekClient(make_config(), opener=opener)

    result = client.analyze_ocr("会议纪要\n确认范围")

    assert result.reconstructed_text == "会议纪要\n\n- 确认范围"
    assert result.analysis.title_zh == "会议纪要"
    assert result.analysis.key_points_zh == ("确认范围",)
    assert len(opener.requests) == 1
    request, _ = opener.requests[0]
    payload = json.loads(request.data.decode("utf-8"))
    assert payload["messages"][1] == {"role": "user", "content": "会议纪要\n确认范围"}
    assert "保真重建" in payload["messages"][0]["content"]
    assert payload["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize(
    ("error", "expected_exception"),
    [
        (
            HTTPError(
                url="https://api.deepseek.com/chat/completions",
                code=401,
                msg="Unauthorized",
                hdrs=None,
                fp=None,
            ),
            PermanentProcessingError,
        ),
        (
            HTTPError(
                url="https://api.deepseek.com/chat/completions",
                code=429,
                msg="Too Many Requests",
                hdrs=None,
                fp=None,
            ),
            RetryableProcessingError,
        ),
        (URLError(socket.timeout("timed out")), RetryableProcessingError),
        (URLError("temporary dns failure"), RetryableProcessingError),
    ],
)
def test_deepseek_client_maps_http_and_network_failures_without_leaking_response_bodies(
    error: Exception, expected_exception: type[Exception]
) -> None:
    opener = FakeOpener(error=error)
    client = DeepSeekClient(make_config(), opener=opener)

    with pytest.raises(expected_exception) as exc_info:
        client.analyze("request body must stay hidden")

    assert "request body must stay hidden" not in str(exc_info.value)
    assert "test-api-key" not in str(exc_info.value)


def test_deepseek_client_rejects_missing_api_key_without_network_call() -> None:
    opener = FakeOpener(response=model_response("{}"))
    client = DeepSeekClient(make_config(deepseek_api_key=""), opener=opener)

    with pytest.raises(PermanentProcessingError):
        client.analyze("ignored")

    assert opener.requests == []


def test_deepseek_client_retries_invalid_response_shape_without_exposing_content() -> None:
    opener = FakeOpener(response={"choices": []})
    client = DeepSeekClient(make_config(), opener=opener)

    with pytest.raises(RetryableProcessingError) as exc_info:
        client.analyze("ignored")

    assert "choices" in str(exc_info.value) or "response" in str(exc_info.value)
    assert "ignored" not in str(exc_info.value)
