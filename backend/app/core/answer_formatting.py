"""
BookReview API — app/core/answer_formatting.py
Shared regex patterns for parsing the structured LLM answer format.
Unchanged from the Streamlit app — no framework dependency to strip.
"""

from __future__ import annotations

import re

TITLE_RE = re.compile(
    r'^(.{10,}?)\s*[—\-–]\s*'
    r'((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*'
    r'\s+\d{1,2},?\s+\d{4}|\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4})',
    re.IGNORECASE,
)
SECTION_RE = re.compile(r'^\s*(\d+)\.\s+(.+)')
QUOTE_RE   = re.compile(r'^\s*"(.+)"?\s*$')
BULLET_RE  = re.compile(r'^\s*[-•]\s+(.+)')

# Markdown syntax the LLM sometimes produces despite the prompt asking for
# plain text (see _SYSTEM_PROMPT/_TEACHER_SYSTEM_PROMPT in query_engine.py)
# — neither renderer that consumes this text (AnswerBlocks.jsx on-screen,
# generate_response_pdf's fpdf output) understands markdown, so without
# this the raw **/*/# characters show up literally in both places. Applied
# as a defensive cleanup step regardless of the prompt instruction, since
# LLM instruction-following isn't 100% reliable.
_MD_BOLD_RE = re.compile(r'\*\*(.+?)\*\*')
_MD_ITALIC_RE = re.compile(r'(?<!\*)\*([^*\n]+?)\*(?!\*)')
_MD_HEADING_RE = re.compile(r'^#{1,6}\s+')
_MD_MARKDOWN_BULLET_RE = re.compile(r'^[*\-]\s+')


def strip_markdown_syntax(text: str) -> str:
    """
    Removes common markdown formatting syntax from a line of LLM output.
    Order matters: bold (**...**) is stripped before italic (*...*),
    since a naive italic pattern applied first would misfire on the inner
    asterisks of an unprocessed bold span.

    The emphasis/heading/bullet STYLING itself can't be preserved this
    way — neither renderer supports inline rich text or real bullet
    lists — but the actual content survives cleanly instead of showing
    raw asterisks and hash marks to the reader.
    """
    text = _MD_MARKDOWN_BULLET_RE.sub('• ', text)
    text = _MD_HEADING_RE.sub('', text)
    text = _MD_BOLD_RE.sub(r'\1', text)
    text = _MD_ITALIC_RE.sub(r'\1', text)
    return text
