"""DeepSeek-backed model adapter and strict analysis response parsing."""

from __future__ import annotations

import json
import socket
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from .config import WorkerConfig
from .domain import AnalysisResult, OcrProcessingResult
from .errors import PermanentProcessingError, RetryableProcessingError
from .ports import ModelClient

_EXPECTED_KEYS = (
    "title_zh",
    "summary_zh",
    "key_points_zh",
    "topic_tags_zh",
    "follow_up_items_zh",
    "limitations_zh",
)
_LIST_KEYS = ("key_points_zh", "topic_tags_zh", "follow_up_items_zh")
_SCALAR_KEYS = ("summary_zh", "limitations_zh")
_OCR_RECONSTRUCTION_KEY = "reconstructed_text"
_JSON_SCHEMA_INSTRUCTION = (
    "请只返回有效 JSON 对象，且必须包含以下六个键："
    "title_zh、summary_zh、key_points_zh、topic_tags_zh、"
    "follow_up_items_zh、limitations_zh。"
    "title_zh、summary_zh 和 limitations_zh 必须是字符串；"
    "title_zh 规范化后不能为空且最长 120 个字符；"
    "key_points_zh、topic_tags_zh、follow_up_items_zh 必须是字符串数组。"
)
_OCR_JSON_SCHEMA_INSTRUCTION = (
    "请只返回有效 JSON 对象，且必须包含以下七个键："
    "reconstructed_text、title_zh、summary_zh、key_points_zh、topic_tags_zh、"
    "follow_up_items_zh、limitations_zh。"
    "reconstructed_text 必须是对输入原始 OCR 文本的保真重建：只可恢复段落、标题、"
    "列表、换行、空格，并修复非常明显的 OCR 错误；不得总结、翻译、改写、补写或猜测，"
    "无法确认的内容保留原状或标记 [无法辨认]。"
    "reconstructed_text、title_zh、summary_zh 和 limitations_zh 必须是字符串；"
    "title_zh 规范化后不能为空且最长 120 个字符；"
    "key_points_zh、topic_tags_zh、follow_up_items_zh 必须是字符串数组。"
)


class _Opener(Protocol):
    def open(self, request: Request, *, timeout: int) -> Any: ...


def _as_string_list(payload: object, *, field_name: str) -> tuple[str, ...]:
    if not isinstance(payload, list) or any(not isinstance(item, str) for item in payload):
        raise RetryableProcessingError(f"analysis field {field_name} must be a list of strings")
    return tuple(payload)


def parse_analysis_response(payload: str) -> AnalysisResult:
    """Validate the exact six-key JSON schema and return an immutable result."""
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise RetryableProcessingError("analysis response was not valid JSON") from exc

    if not isinstance(parsed, dict):
        raise RetryableProcessingError("analysis response must be a JSON object")

    parsed_keys = tuple(parsed.keys())
    if set(parsed_keys) != set(_EXPECTED_KEYS) or len(parsed_keys) != len(_EXPECTED_KEYS):
        raise RetryableProcessingError("analysis response must contain exactly the expected six keys")

    title = parsed["title_zh"]
    if not isinstance(title, str):
        raise RetryableProcessingError("analysis field title_zh must be a string")
    title = title.strip()
    if not title:
        raise RetryableProcessingError("analysis field title_zh must not be empty")
    if len(title) > 120:
        raise RetryableProcessingError("analysis field title_zh must be at most 120 characters")

    scalars: dict[str, str] = {}
    for field_name in _SCALAR_KEYS:
        value = parsed[field_name]
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            value = "\n".join(value)
        elif not isinstance(value, str):
            raise RetryableProcessingError(f"analysis field {field_name} must be a string")
        scalars[field_name] = value

    lists = {
        field_name: _as_string_list(parsed[field_name], field_name=field_name)
        for field_name in _LIST_KEYS
    }

    return AnalysisResult(
        title_zh=title,
        summary_zh=scalars["summary_zh"],
        key_points_zh=lists["key_points_zh"],
        topic_tags_zh=lists["topic_tags_zh"],
        follow_up_items_zh=lists["follow_up_items_zh"],
        limitations_zh=scalars["limitations_zh"],
    )


def parse_ocr_processing_response(payload: str) -> OcrProcessingResult:
    """Validate the exact OCR reconstruction plus six-field analysis contract."""
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise RetryableProcessingError("OCR processing response was not valid JSON") from exc

    if not isinstance(parsed, dict):
        raise RetryableProcessingError("OCR processing response must be a JSON object")

    expected_keys = {_OCR_RECONSTRUCTION_KEY, *_EXPECTED_KEYS}
    if set(parsed) != expected_keys or len(parsed) != len(expected_keys):
        raise RetryableProcessingError(
            "OCR processing response must contain exactly the expected seven keys"
        )

    reconstructed_text = parsed[_OCR_RECONSTRUCTION_KEY]
    if not isinstance(reconstructed_text, str) or not reconstructed_text.strip():
        raise RetryableProcessingError(
            "OCR processing field reconstructed_text must be a non-empty string"
        )

    analysis_payload = {
        field_name: parsed[field_name] for field_name in _EXPECTED_KEYS
    }
    return OcrProcessingResult(
        reconstructed_text=reconstructed_text,
        analysis=parse_analysis_response(
            json.dumps(analysis_payload, ensure_ascii=False)
        ),
    )


class NullModelClient(ModelClient):
    """Deterministic no-op analysis client used when AI is disabled."""

    def analyze(self, text: str) -> AnalysisResult:
        return AnalysisResult()

    def analyze_ocr(self, raw_text: str) -> OcrProcessingResult:
        return OcrProcessingResult(reconstructed_text=raw_text, analysis=AnalysisResult())


@dataclass(frozen=True, slots=True)
class DeepSeekClient(ModelClient):
    """OpenAI-compatible DeepSeek chat completions adapter."""

    config: WorkerConfig
    opener: _Opener | None = None

    def analyze(self, text: str) -> AnalysisResult:
        if not self.config.deepseek_api_key:
            raise PermanentProcessingError("deepseek api key is not configured")
        if not self.config.deepseek_model:
            raise PermanentProcessingError("deepseek model is not configured")
        if not self.config.deepseek_base_url:
            raise PermanentProcessingError("deepseek base url is not configured")

        request = Request(
            url=self._endpoint_url(),
            data=json.dumps(
                {
                    "model": self.config.deepseek_model,
                    "messages": [
                        {"role": "system", "content": _JSON_SCHEMA_INSTRUCTION},
                        {"role": "user", "content": text},
                    ],
                    "response_format": {"type": "json_object"},
                },
                ensure_ascii=False,
            ).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.config.deepseek_api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with self._opener().open(
                request, timeout=self.config.request_timeout_seconds
            ) as response:
                response_text = response.read().decode("utf-8")
        except HTTPError as exc:
            raise self._map_http_error(exc) from exc
        except URLError as exc:
            raise RetryableProcessingError("deepseek request failed") from exc
        except socket.timeout as exc:
            raise RetryableProcessingError("deepseek request timed out") from exc

        return parse_analysis_response(self._extract_content(response_text))

    def analyze_ocr(self, raw_text: str) -> OcrProcessingResult:
        if not self.config.deepseek_api_key:
            raise PermanentProcessingError("deepseek api key is not configured")
        if not self.config.deepseek_model:
            raise PermanentProcessingError("deepseek model is not configured")
        if not self.config.deepseek_base_url:
            raise PermanentProcessingError("deepseek base url is not configured")

        request = Request(
            url=self._endpoint_url(),
            data=json.dumps(
                {
                    "model": self.config.deepseek_model,
                    "messages": [
                        {"role": "system", "content": _OCR_JSON_SCHEMA_INSTRUCTION},
                        {"role": "user", "content": raw_text},
                    ],
                    "response_format": {"type": "json_object"},
                },
                ensure_ascii=False,
            ).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.config.deepseek_api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with self._opener().open(
                request, timeout=self.config.request_timeout_seconds
            ) as response:
                response_text = response.read().decode("utf-8")
        except HTTPError as exc:
            raise self._map_http_error(exc) from exc
        except URLError as exc:
            raise RetryableProcessingError("deepseek request failed") from exc
        except socket.timeout as exc:
            raise RetryableProcessingError("deepseek request timed out") from exc

        return parse_ocr_processing_response(self._extract_content(response_text))

    def _opener(self) -> _Opener:
        if self.opener is not None:
            return self.opener
        return build_opener()

    def _endpoint_url(self) -> str:
        return f"{self.config.deepseek_base_url.rstrip('/')}/chat/completions"

    def _extract_content(self, response_text: str) -> str:
        try:
            payload = json.loads(response_text)
        except json.JSONDecodeError as exc:
            raise RetryableProcessingError("deepseek response was not valid JSON") from exc

        if not isinstance(payload, dict):
            raise RetryableProcessingError("deepseek response must be a JSON object")

        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise RetryableProcessingError("deepseek response choices were missing")

        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            raise RetryableProcessingError("deepseek response choice shape was invalid")

        message = first_choice.get("message")
        if not isinstance(message, dict):
            raise RetryableProcessingError("deepseek response message shape was invalid")

        content = message.get("content")
        if not isinstance(content, str):
            raise RetryableProcessingError("deepseek response content was invalid")

        return content

    def _map_http_error(self, exc: HTTPError) -> Exception:
        if exc.code in {400, 401, 403, 404, 422}:
            return PermanentProcessingError(
                f"deepseek request failed with non-retryable status {exc.code}"
            )
        if exc.code in {408, 409, 425, 429} or 500 <= exc.code <= 599:
            return RetryableProcessingError(
                f"deepseek request failed with retryable status {exc.code}"
            )
        return RetryableProcessingError(
            f"deepseek request failed with unexpected status {exc.code}"
        )
