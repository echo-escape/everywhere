from knowledge_worker.retention import ContentMode, RetentionDecision, decide_retention


def test_text_retention_is_full_text_below_limit() -> None:
    below_limit = decide_retention(
        input_kind="excerpt", content_type="excerpt", text="字" * 1499
    )

    assert below_limit == RetentionDecision(ContentMode.FULL_TEXT, "字" * 1499, False)


def test_text_retention_boundary_is_inclusive_at_1500() -> None:
    at_limit = decide_retention(
        input_kind="excerpt", content_type="excerpt", text="字" * 1500
    )
    over_limit = decide_retention(
        input_kind="excerpt", content_type="excerpt", text="字" * 1501
    )

    assert at_limit == RetentionDecision(ContentMode.FULL_TEXT, "字" * 1500, False)
    assert over_limit == RetentionDecision(ContentMode.SUMMARY_ONLY, None, False)


def test_regular_attachment_is_summary_only_without_drive_archive() -> None:
    decision = decide_retention(
        input_kind="attachment", content_type="pdf", text="短正文"
    )

    assert decision == RetentionDecision(ContentMode.SUMMARY_ONLY, None, False)


def test_image_attachment_uses_text_threshold() -> None:
    decision = decide_retention(
        input_kind="attachment", content_type="image", text="OCR正文"
    )

    assert decision.mode is ContentMode.FULL_TEXT


def test_image_retention_uses_raw_ocr_length_but_keeps_reconstructed_text() -> None:
    short = decide_retention(
        input_kind="attachment",
        content_type="image",
        text="原始\nOCR 文本",
        body_text="原始 OCR 文本",
    )
    long = decide_retention(
        input_kind="attachment",
        content_type="image",
        text="原" * 1501,
        body_text="整理后很短",
    )

    assert short == RetentionDecision(ContentMode.FULL_TEXT, "原始 OCR 文本", False)
    assert long == RetentionDecision(ContentMode.SUMMARY_ONLY, None, False)
