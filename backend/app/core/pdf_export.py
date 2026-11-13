"""
BookReview/source/pdf_export.py
──────────────────────────────────
Generates a downloadable PDF from a query response.

Uses the built-in Helvetica font by default. If a custom TTF is placed at
BookReview/assets/fonts/CustomFont.ttf (e.g. to support quoted text in a
non-Latin script), it will be used automatically instead.

Helvetica (like all fpdf2 core fonts) only supports Latin-1 — it can't
render em dashes, curly quotes, ellipses, or other typographic Unicode
punctuation, which both this file's own templates and LLM-generated
answers use freely. All text is routed through PDF.safe_text() before
being written, which maps common typographic characters to plain ASCII
equivalents and falls back to dropping anything else unsupported, so
export never crashes regardless of what the answer text contains. If a
custom Unicode-capable font is bundled, sanitization is skipped entirely.

Layout:
  - App title header
  - Question
  - Structured answer:
      <Book Title> by <Author> — <Date>
      1. Section heading
         "Direct quote"
      2. Next section...
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from fpdf import FPDF

from app.core.answer_formatting import QUOTE_RE as _QUOTE_RE
from app.core.answer_formatting import SECTION_RE as _SECTION_RE
from app.core.answer_formatting import TITLE_RE as _TITLE_RE
from app.core.answer_formatting import strip_markdown_syntax

# Optional custom font — resolved relative to this file so it works
# regardless of CWD. Falls back to built-in Helvetica if not present.
# Optional custom font — resolved via app.config.FONT_DIR (backend/assets/fonts).
from app.config import FONT_DIR as _FONT_DIR
_FONT_PATH = str(Path(_FONT_DIR) / "CustomFont.ttf")

# Common typographic Unicode punctuation → closest Latin-1/ASCII equivalent.
# Applied only when falling back to a core (non-Unicode) font.
_ASCII_FALLBACKS = {
    "\u2014": "-",    # em dash —
    "\u2013": "-",    # en dash –
    "\u2018": "'",    # left single quote '
    "\u2019": "'",    # right single quote '
    "\u201c": '"',    # left double quote "
    "\u201d": '"',    # right double quote "
    "\u2026": "...",  # ellipsis …
    "\u2022": "-",    # bullet •
    "\u00a0": " ",    # non-breaking space
}


def _sanitize_for_core_font(text: str) -> str:
    """
    Map common typographic Unicode punctuation to ASCII, then drop/replace
    anything still outside Latin-1 as a safety net — guarantees multi_cell()
    never raises on unsupported characters when using a core font.
    """
    for uni, ascii_eq in _ASCII_FALLBACKS.items():
        text = text.replace(uni, ascii_eq)
    return text.encode("latin-1", errors="replace").decode("latin-1")


class _UnicodePDF(FPDF):
    """FPDF subclass that uses a custom font if available, else Helvetica."""

    def __init__(self):
        super().__init__()
        self.set_margins(20, 20, 20)
        self.set_auto_page_break(auto=True, margin=20)
        self.add_page()
        self._load_fonts()
        # Effective content width
        self.eff_w = self.w - self.l_margin - self.r_margin

    def _load_fonts(self):
        """Register a custom font if bundled; otherwise use Helvetica."""
        if os.path.exists(_FONT_PATH):
            self.add_font("Custom", style="", fname=_FONT_PATH)
            self._has_custom_font = True
        else:
            self._has_custom_font = False

    def set_body_font(self, size: int):
        if self._has_custom_font:
            self.set_font("Custom", size=size)
        else:
            self.set_font("Helvetica", size=size)

    def set_body_font_bold(self, size: int):
        if self._has_custom_font:
            # Variable/regular-only fonts have no separate bold file —
            # use a slightly larger size to imply emphasis.
            self.set_font("Custom", size=size + 1)
        else:
            self.set_font("Helvetica", style="B", size=size)

    def safe_text(self, text: str) -> str:
        """Sanitize *text* for whichever font is active. No-op for a
        genuine Unicode font; maps/strips unsupported characters for the
        Helvetica fallback so multi_cell() never raises."""
        return text if self._has_custom_font else _sanitize_for_core_font(text)


def generate_response_pdf(question: str, answer: str, model_name: str | None = None) -> bytes:
    """
    Convert a question + structured answer into a downloadable PDF.

    Parameters
    ----------
    question   : The user's query string.
    answer     : The LLM's structured answer text.
    model_name : Display name of the model that produced this answer
                 (e.g. "gemini-3.5-flash-lite"), shown in the header next
                 to the generation timestamp. Optional — a caller without
                 model context (there currently isn't one, but the
                 parameter stays optional rather than required) simply
                 omits this line rather than the whole PDF failing.

    Returns
    -------
    bytes — raw PDF content ready for st.download_button.
    """
    pdf = _UnicodePDF()
    w   = pdf.eff_w

    # ── App header ────────────────────────────────────────────────────────────
    pdf.set_x(pdf.l_margin)
    pdf.set_body_font_bold(16)
    pdf.set_text_color(200, 80, 0)
    pdf.multi_cell(w, 10, pdf.safe_text("Book Review Analysis"), align="L")

    pdf.set_x(pdf.l_margin)
    pdf.set_body_font(8)
    pdf.set_text_color(120, 120, 120)
    ts = datetime.now(timezone.utc).strftime("%B %d, %Y  %H:%M UTC")
    header_line = f"Generated: {ts}"
    if model_name:
        header_line += f"   |   Model: {model_name}"
    pdf.multi_cell(w, 5, pdf.safe_text(header_line), align="L")
    pdf.ln(2)

    pdf.set_draw_color(200, 80, 0)
    pdf.set_line_width(0.5)
    pdf.line(20, pdf.get_y() + 1, 190, pdf.get_y() + 1)
    pdf.ln(6)

    # ── Question ──────────────────────────────────────────────────────────────
    pdf.set_x(pdf.l_margin)
    pdf.set_body_font_bold(11)
    pdf.set_text_color(30, 30, 30)
    pdf.multi_cell(w, 7, pdf.safe_text("Question"), align="L")

    pdf.set_x(pdf.l_margin)
    pdf.set_body_font(10)
    pdf.set_text_color(60, 60, 60)
    pdf.multi_cell(w, 6, pdf.safe_text(question.strip()), align="L")
    pdf.ln(3)

    pdf.set_draw_color(180, 180, 180)
    pdf.set_line_width(0.3)
    pdf.line(20, pdf.get_y(), 190, pdf.get_y())
    pdf.ln(5)

    # ── Answer ────────────────────────────────────────────────────────────────
    pdf.set_x(pdf.l_margin)
    pdf.set_body_font_bold(11)
    pdf.set_text_color(30, 30, 30)
    pdf.multi_cell(w, 7, pdf.safe_text("Answer"), align="L")
    pdf.ln(2)

    for line in answer.split("\n"):
        stripped = line.strip()
        if not stripped:
            pdf.ln(2)
            continue

        # Book title header
        m = _TITLE_RE.match(stripped)
        if m:
            pdf.ln(4)
            pdf.set_x(pdf.l_margin)
            pdf.set_body_font_bold(12)
            pdf.set_text_color(200, 80, 0)
            pdf.multi_cell(w, 7, pdf.safe_text(strip_markdown_syntax(m.group(1).strip())), align="L")
            pdf.set_x(pdf.l_margin)
            pdf.set_body_font(9)
            pdf.set_text_color(150, 110, 0)
            pdf.multi_cell(w, 5, pdf.safe_text(f"— {strip_markdown_syntax(m.group(2).strip())}"), align="L")
            pdf.ln(2)
            continue

        # Numbered section heading
        m = _SECTION_RE.match(stripped)
        if m:
            pdf.ln(3)
            pdf.set_x(pdf.l_margin)
            pdf.set_body_font_bold(10)
            pdf.set_text_color(40, 70, 130)
            pdf.multi_cell(w, 6, pdf.safe_text(f"{m.group(1)}. {strip_markdown_syntax(m.group(2).strip())}"), align="L")
            continue

        # Quoted line
        m = _QUOTE_RE.match(stripped)
        if m:
            quote = strip_markdown_syntax(m.group(1).rstrip('"'))
            pdf.set_body_font(9)
            pdf.set_text_color(80, 80, 80)
            pdf.set_x(28)
            pdf.multi_cell(w - 8, 5, pdf.safe_text(f'"{quote}"'), align="L")
            pdf.set_x(pdf.l_margin)
            continue

        # Plain text
        pdf.set_x(pdf.l_margin)
        pdf.set_body_font(9)
        pdf.set_text_color(60, 60, 60)
        pdf.multi_cell(w, 5, pdf.safe_text(strip_markdown_syntax(stripped)), align="L")

    # ── Footer ────────────────────────────────────────────────────────────────
    pdf.set_auto_page_break(False)
    pdf.set_y(-14)
    pdf.set_body_font(7)
    pdf.set_text_color(160, 160, 160)
    pdf.multi_cell(
        w, 5,
        pdf.safe_text("Generated by Book Review Analysis App  |  AI-assisted — verify before use"),
        align="L",
    )

    buf = BytesIO()
    pdf.output(buf)
    buf.seek(0)
    return buf.getvalue()

