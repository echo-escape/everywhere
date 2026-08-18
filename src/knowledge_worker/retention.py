"""Pure content retention decisions for captured knowledge records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


FULL_TEXT_LIMIT = 1500


class ContentMode(StrEnum):
    FULL_TEXT = "full_text"
    SUMMARY_ONLY = "summary_only"
    FILE_LINK_ONLY = "file_link_only"


@dataclass(frozen=True, slots=True)
class RetentionDecision:
    mode: ContentMode
    body_text: str | None
    requires_drive_link: bool


def decide_retention(
    *,
    input_kind: Literal["excerpt", "attachment", "link"],
    content_type: str,
    text: str,
) -> RetentionDecision:
    if input_kind == "attachment" and content_type != "image":
        return RetentionDecision(ContentMode.FILE_LINK_ONLY, None, True)
    if len(text) <= FULL_TEXT_LIMIT:
        return RetentionDecision(ContentMode.FULL_TEXT, text, False)
    return RetentionDecision(ContentMode.SUMMARY_ONLY, None, False)
