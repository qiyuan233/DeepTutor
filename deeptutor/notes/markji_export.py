"""Render notebook flashcards as Markji (墨墨记忆卡) text import.

Markji's text importer uses ``###`` for an optional chapter, ``===`` on its
own line to split cards, and ``—`` on its own line to separate the question
from the answer. Separator lines need blank lines around them so Markdown does
not consume them as setext headings.

The exported file creates one import batch. Markji imports the batch into one
deck; the ``###`` headings become chapters inside that deck.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

_SEPARATOR_LINE = re.compile(r"^\s*(?:===\s*|—\s*|###(?:\s.*)?)$")
_HEADING_PREFIX = "### "


def _safe_text(value: Any) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines: list[str] = []
    for line in text.split("\n"):
        # A card containing a literal import separator would split the batch.
        # A zero-width space keeps the visible text unchanged while preventing
        # Markji's line-based delimiter from matching it.
        if _SEPARATOR_LINE.match(line):
            line = "​" + line
        lines.append(line)
    return "\n".join(lines).strip("\n")


def _safe_title(value: Any) -> str:
    title = str(value or "").replace("\r", " ").replace("\n", " ").replace("\x00", "").strip()
    return title or "Untitled"


def _card_block(card: Mapping[str, Any]) -> str:
    front = _safe_text(card.get("front")) or "(empty)"
    back = _safe_text(card.get("back")) or "(empty)"
    return f"{front}\n\n—\n\n{back}"


def render_markji_export(cards: Sequence[Mapping[str, Any]]) -> str:
    """Render cards as Markji text with one chapter per notebook page."""
    groups: list[tuple[str, list[str]]] = []
    for card in cards:
        title = _safe_title(card.get("page_title"))
        if not groups or groups[-1][0] != title:
            groups.append((title, []))
        groups[-1][1].append(_card_block(card))

    if not groups:
        return ""

    chapters: list[str] = []
    for title, blocks in groups:
        chapters.append(f"{_HEADING_PREFIX}{title}\n\n" + "\n\n===\n\n".join(blocks))
    return "\n\n===\n\n".join(chapters) + "\n"
