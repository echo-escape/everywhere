"""Small helpers for keeping operational logs useful without leaking data."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Mapping, Sequence


_MAX_MESSAGE_LENGTH = 240
_STRUCTURED_TRUNCATION_MESSAGE = '{"redacted":true,"truncated":true}'
_SENSITIVE_KEY_SUFFIXES = (
    "apikey",
    "accesstoken",
    "refreshtoken",
    "token",
    "secret",
    "password",
    "authorization",
)
_ASSIGNMENT_PATTERN = re.compile(
    r"""(?ix)
    (?P<name>\b[a-z][a-z0-9_-]*)
    (?P<separator>\s*[:=]\s*)
    (?:
        "(?P<double_value>(?:\\.|[^"\\])*)"
        | '(?P<single_value>(?:\\.|[^'\\])*)'
        | (?P<unquoted_value>[^\s,;"']+)
    )
    """
)
_RAW_API_KEY_PATTERN = re.compile(r"(?i)\bsk-[a-z0-9][a-z0-9._~+/=-]*")
_AUTHORIZATION_PATTERN = re.compile(
    r"(?im)(?P<name>(?<![\"'])\bauthorization\b)"
    r"(?P<separator>\s*[:=]\s*|\s+)(?P<value>[^\r\n]+)"
)
_QUOTED_AUTHORIZATION_PATTERN = re.compile(
    r'''(?isx)
    (?:
        "(?P<double_header>\bauthorization\b(?:\s*[:=]\s*|\s+)
            (?:(?:\\.)|[^"\\])*)"
        |
        '(?P<single_header>\bauthorization\b(?:\s*[:=]\s*|\s+)
            (?:(?:\\.)|[^'\\])*)'
    )
    '''
)
_BEARER_PATTERN = re.compile(
    r"""(?ix)
    (?P<prefix>\bAuthorization\s*:\s*|\bAuthorization\s+)?
    \bBearer\s+
    (?:
        "(?:\\.|[^"\\])*"
        | '(?:\\.|[^'\\])*'
        | [^\s,;]+
    )
    """
)


def _is_sensitive_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    normalized = _normalize_key(key)
    return any(
        normalized == suffix or normalized.endswith(suffix)
        for suffix in _SENSITIVE_KEY_SUFFIXES
    )


def _normalize_key(key: str) -> str:
    return re.sub(r"[_-]", "", key).casefold()


def _safe_string(value: object) -> str:
    try:
        return str(value)
    except Exception:
        return "<unprintable>"


def _parse_literal_structure(text: str) -> object | None:
    try:
        parsed = ast.literal_eval(text)
    except Exception:
        return None
    return parsed if _is_structured(parsed) else None


def _redact_structured(value: object, seen: set[int]) -> object:
    if isinstance(value, str):
        return _redact_text(value)
    if _is_structured(value):
        object_id = id(value)
        if object_id in seen:
            return "<cycle>"
        seen.add(object_id)

    if isinstance(value, Mapping):
        try:
            redacted: dict[str, object] = {}
            for key, item in value.items():
                safe_key = _safe_string(key)
                redacted[safe_key] = (
                    "<redacted>"
                    if _is_sensitive_key(safe_key)
                    else _redact_structured(item, seen)
                )
            return redacted
        finally:
            seen.remove(id(value))
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        try:
            return [_redact_structured(item, seen) for item in value]
        finally:
            seen.remove(id(value))
    return value


def _is_structured(value: object) -> bool:
    return isinstance(value, Mapping) or (
        isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))
    )


def _redact_text(text: str) -> str:
    literal_structure = _parse_literal_structure(text)
    if literal_structure is not None:
        redacted = _redact_structured(literal_structure, set())
        return json.dumps(redacted, ensure_ascii=False, default=_safe_string)

    safe = _redact_embedded_python(text)
    safe = _redact_embedded_json(safe)
    safe = _QUOTED_AUTHORIZATION_PATTERN.sub(_replace_quoted_authorization, safe)
    safe = _AUTHORIZATION_PATTERN.sub(_replace_authorization, safe)
    safe = _RAW_API_KEY_PATTERN.sub("sk-<redacted>", safe)
    safe = _BEARER_PATTERN.sub(_replace_bearer, safe)
    return _ASSIGNMENT_PATTERN.sub(_replace_assignment, safe)


def _message_text(message: object) -> str:
    if _is_structured(message):
        redacted = _redact_structured(message, set())
        return json.dumps(redacted, ensure_ascii=False, default=_safe_string)
    return _safe_string(message)


def _replace_assignment(match: re.Match[str]) -> str:
    if not _is_sensitive_key(match.group("name")):
        return match.group(0)
    unquoted_value = match.group("unquoted_value")
    if (
        _normalize_key(match.group("name")) == "authorization"
        and unquoted_value is not None
        and unquoted_value.casefold() in {"bearer", "<redacted>"}
    ):
        return match.group(0)
    if match.group("double_value") is not None:
        quote = '"'
    elif match.group("single_value") is not None:
        quote = "'"
    else:
        quote = ""
    return f"{match.group('name')}{match.group('separator')}{quote}<redacted>{quote}"


def _replace_bearer(match: re.Match[str]) -> str:
    prefix = match.group("prefix") or ""
    return f"{prefix}Bearer <redacted>"


def _replace_authorization(match: re.Match[str]) -> str:
    value = match.group("value").strip()
    prefix = f'{match.group("name")}{match.group("separator")}'
    if re.match(r"(?i)^Bearer(?:\s|$)", value):
        return f"{prefix}Bearer <redacted>"
    return f"{prefix}<redacted>"


def _replace_quoted_authorization(match: re.Match[str]) -> str:
    header = match.group("double_header") or match.group("single_header")
    quote = '"' if match.group("double_header") is not None else "'"
    authorization = _AUTHORIZATION_PATTERN.fullmatch(header)
    if authorization is None:
        return f"{quote}Authorization: <redacted>{quote}"
    return f"{quote}{_replace_authorization(authorization)}{quote}"


def _parse_escaped_json_candidate(
    candidate: str, decoder: json.JSONDecoder
) -> object | None:
    try:
        decoded = json.loads('"' + candidate + '"')
        parsed, end_offset = decoder.raw_decode(decoded)
    except (TypeError, json.JSONDecodeError):
        return None
    if end_offset != len(decoded):
        return None
    return parsed


def _redact_embedded_python(text: str) -> str:
    replacements: list[tuple[int, int, str]] = []
    search_from = 0
    while True:
        starts = [
            position
            for position in (text.find("{", search_from), text.find("[", search_from))
            if position >= 0
        ]
        if not starts:
            break
        start = min(starts)
        end = _find_python_literal_end(text, start)
        if end is None:
            search_from = start + 1
            continue
        parsed = _parse_literal_structure(text[start:end])
        if parsed is None:
            search_from = start + 1
            continue
        redacted = json.dumps(
            _redact_structured(parsed, set()),
            ensure_ascii=False,
            default=_safe_string,
        )
        replacements.append((start, end, redacted))
        search_from = end

    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    return text


def _find_python_literal_end(text: str, start: int) -> int | None:
    closers = {"{": "}", "[": "]", "(": ")"}
    opening = text[start]
    if opening not in closers:
        return None
    stack = [closers[opening]]
    quote: str | None = None
    escaped = False

    for position in range(start + 1, len(text)):
        character = text[position]
        if quote is not None:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            continue

        if character in "'\"":
            quote = character
        elif character in closers:
            stack.append(closers[character])
        elif character in "}])":
            if not stack or character != stack[-1]:
                return None
            stack.pop()
            if not stack:
                return position + 1
    return None


def _redact_embedded_json(text: str) -> str:
    decoder = json.JSONDecoder()
    replacements: list[tuple[int, int, str]] = []
    search_from = 0
    while True:
        starts = [
            position
            for position in (
                text.find("{", search_from),
                text.find("[", search_from),
            )
            if position >= 0
        ]
        if not starts:
            break
        start = min(starts)
        try:
            parsed, end_offset = decoder.raw_decode(text[start:])
        except json.JSONDecodeError:
            parsed = None
            end_offset = 0
            for end in range(start + 1, len(text)):
                if text[end] not in "}]":
                    continue
                candidate = text[start : end + 1]
                parsed_candidate = _parse_escaped_json_candidate(candidate, decoder)
                if parsed_candidate is not None:
                    parsed = parsed_candidate
                    end_offset = end - start + 1
                    break
            if end_offset == 0:
                search_from = start + 1
                continue
        if _is_structured(parsed):
            redacted = json.dumps(
                _redact_structured(parsed, set()),
                ensure_ascii=False,
                default=_safe_string,
            )
            replacements.append((start, start + end_offset, redacted))
            search_from = start + end_offset
        else:
            search_from = start + 1

    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    return text


def redact_message(message: object) -> str:
    """Redact structured or textual credentials, then cap log message size."""
    structured_input = _is_structured(message)
    if not structured_input:
        structured_input = _is_full_structured_text(_safe_string(message))
    safe = _message_text(message)
    if not _is_structured(message):
        safe = _redact_text(safe)
    if len(safe) > _MAX_MESSAGE_LENGTH:
        if structured_input:
            return _STRUCTURED_TRUNCATION_MESSAGE
        return safe[: _MAX_MESSAGE_LENGTH - 3] + "..."
    return safe


def _is_full_structured_text(text: str) -> bool:
    if _parse_literal_structure(text) is not None:
        return True
    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return False
    return _is_structured(parsed)
