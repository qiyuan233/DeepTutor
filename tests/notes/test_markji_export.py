from deeptutor.notes.markji_export import render_markji_export


def test_markji_export_groups_pages_and_uses_import_delimiters():
    text = render_markji_export(
        [
            {"page_title": "Lesson 1", "front": "handbag", "back": "手提包"},
            {"page_title": "Lesson 1", "front": "Is this your handbag?", "back": "这是你的手提包吗？"},
            {"page_title": "Lesson 2", "front": "Thank you.", "back": "谢谢。"},
        ]
    )

    assert text.startswith("### Lesson 1\n\n")
    assert "\n\n—\n\n" in text
    assert "\n\n===\n\n" in text
    assert "### Lesson 2\n\nThank you.\n\n—\n\n谢谢。" in text
    assert text.endswith("\n")


def test_markji_export_does_not_emit_literal_separator_lines_from_card_text():
    text = render_markji_export(
        [{"page_title": "Lesson 3", "front": "a\n===\nb", "back": "answer"}]
    )

    assert "a\n===\nb" not in text
    assert "a\n​===\nb" in text
