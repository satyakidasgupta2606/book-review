"""
"Whole chapter" lesson mode for the Query page.

Similarity search can't answer "explain the whole chapter": it picks the k
chunks closest to one sentence (overview paragraphs and self-examination
questions score best, equation-heavy derivations worst), sends them in score
order, and a single LLM call then summarises. This module does it the way a
teacher plans a lecture instead:

  1. Take EVERY chunk tagged with the chapter, in book order (the FAISS
     index stores chunks in the order they were cut from the text), and
     stitch them back into the chapter's text, removing the chunk overlap.
  2. Find the chapter's own section headings in that text ("2.1.1 Waves of
     Action in the Hamilton-Jacobi Theory", …) and split the text at them.
     Exercises / self-examination sections are left out by default.
  3. Give each section a share of the requested lecture length (spoken
     speed, ~140 words per minute) in proportion to how much book text it
     has, then write each section in its own LLM call with only that
     section's text — so every subsection gets covered, in order, and no
     single answer has to be long enough to hit the model's habit of
     stopping early.
  4. Join the parts under numbered headings.
"""
from __future__ import annotations

import logging
import math
import re
import time
from typing import Any, Callable

from langchain_community.vectorstores import FAISS

from app.config import ReviewField, THINKING_LEVELS
from app.core.embedder import _is_rate_limit_error
from app.core.llm_response import extract_text
from app.core.token_tracker import (
    InsufficientBalanceError, invoke_tracked, reasoning_summary, truncation_note, truncation_of,
)

logger = logging.getLogger(__name__)

SPOKEN_WORDS_PER_MINUTE = 140      # an unhurried lecture pace
TOKENS_PER_WORD = 1.5              # generous: equations and symbols cost extra tokens
MAX_SECTIONS = 20                  # more parts than this → group at a coarser heading level
MIN_SECTION_CHARS = 400            # a heading with less text than this joins the next section
MAX_SECTION_CONTEXT_CHARS = 40_000 # book text sent with one part (~10k tokens)
NO_HEADING_PART_CHARS = 12_000     # chapters without numbered headings are cut into parts this size
MIN_WORDS_PER_SECTION = 150
MAX_WORDS_PER_SECTION = 2_000
RATE_LIMIT_RETRIES = 3

_HEADING_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,3})\.?\s+(\S.{1,100}?)\s*$")
_TRAILING_PAGE_RE = re.compile(r"\s+\d{1,4}$")
_EXCLUDED_TITLE_RE = re.compile(
    r"^(exercises?|problems?|self[- ]?examination questions|review questions|questions)\b", re.IGNORECASE)

_LESSON_SYSTEM_PROMPT = """\
You are an experienced, patient university teacher giving a spoken lecture on one chapter of a book.
You explain ideas in depth, derive results step by step, say what every symbol means and what each
result means physically or conceptually, and connect each idea to the ones before it.
Write in plain text only: no markdown, no bullet points, no numbered lists, no headings.
The student's request comes first: where it asks for something different from the teaching
instructions below (for example, not to derive equations), follow the student.
"""

_LESSON_PART_TEMPLATE = """\
The student asked: {question}

You are teaching the chapter "{chapter}" from "{book}" by {author}, as one continuous lecture of
about {minutes} minutes, delivered part by part. The lesson plan is:
{outline}

Now write ONLY part {index} of {total}: "{section}".

Length: about {words} words. This part's share of the lecture depends on it, so use the full length —
do not stop early and do not pad with repetition.

How to teach this part:
- Cover everything in this part's book text below, in the book's order.
- Motivate each idea before stating it. Unless the student asked otherwise, derive key equations
  step by step and explain each step. Write equations in readable plain-text notation (for example:
  i hbar d/dt psi(r,t) = H psi(r,t)) and say what every symbol in them means.
- Say what each result means and why it matters; add a short example or analogy where it helps.
- Continuous lecture prose, as spoken to a class. No lists, no headings (the heading is added for you).
{continuity}
The book text was extracted from a PDF, so some equations may be garbled. Reconstruct them from the
surrounding text where the meaning is clear; if you cannot, describe the result in words rather than
inventing a formula. Base the lecture on this book text.

Book text for part {index} ("{section}"):
{text}
"""


# ── 1. Chapter text in book order ───────────────────────────────────────────

def _docs_in_book_order(vs: FAISS) -> list:
    """Every document in the index, in the order the chunks were cut from the
    book (FAISS assigns positions 0..n-1 in insertion order)."""
    id_map = getattr(vs, "index_to_docstore_id", {}) or {}
    docs = []
    for pos in sorted(id_map):
        doc = vs.docstore.search(id_map[pos])
        if doc is not None and not isinstance(doc, str):
            docs.append(doc)
    return docs


def _join_chunks(chunks: list[str]) -> str:
    """Rebuilds continuous text from overlapping chunks: where the next chunk
    starts with the end of the previous one (the splitter's overlap), the
    repeated part is dropped."""
    out = ""
    for c in chunks:
        if not out:
            out = c
            continue
        overlap = 0
        for size in range(min(len(out), len(c), 600), 19, -1):
            if out.endswith(c[:size]):
                overlap = size
                break
        out += c[overlap:] if overlap else "\n" + c
    return out


# ── 2. Sections ──────────────────────────────────────────────────────────────

def _num_tuple(num: str) -> tuple[int, ...]:
    return tuple(int(x) for x in num.split("."))


def _find_headings(text: str) -> list[dict]:
    """Numbered section headings ("2.1", "2.1.1 …") in the chapter text, in
    order. Keeps only headings of the chapter's own number, each number once
    (running headers repeat them), and only increasing numbers (drops stray
    cross-references and leftover header lines)."""
    candidates = []
    pos = 0
    for line in text.split("\n"):
        stripped = line.strip()
        m = _HEADING_RE.match(stripped)
        if m:
            title = _TRAILING_PAGE_RE.sub("", m.group(2)).strip()
            # A heading's title starts with a capital letter and isn't a TOC
            # line (dot leaders) or an equation/sentence fragment.
            if (title[:1].isupper() and "..." not in title and "…" not in title
                    and not title.endswith((",", ";", "=")) and len(title.split()) <= 14):
                candidates.append({"num": m.group(1), "title": title, "pos": pos})
        pos += len(line) + 1
    if not candidates:
        return []

    firsts = [c["num"].split(".")[0] for c in candidates]
    chapter_no = max(set(firsts), key=firsts.count)
    headings, seen, last = [], set(), ()
    for c in candidates:
        if c["num"].split(".")[0] != chapter_no or c["num"] in seen:
            continue
        t = _num_tuple(c["num"])
        if t <= last:
            continue
        seen.add(c["num"])
        last = t
        headings.append(c)
    return headings


def _split_sections(text: str, headings: list[dict]) -> list[dict]:
    sections = []
    if headings and headings[0]["pos"] > 0:
        intro = text[:headings[0]["pos"]].strip()
        if intro:
            sections.append({"num": "", "title": "Introduction", "text": intro})
    for i, h in enumerate(headings):
        end = headings[i + 1]["pos"] if i + 1 < len(headings) else len(text)
        body = text[h["pos"]:end].strip()
        sections.append({"num": h["num"], "title": h["title"], "text": body})
    return sections


def _group_to_level(sections: list[dict], depth: int) -> list[dict]:
    """Merges sections into their parent at the given heading depth
    (depth 2: 2.1.1, 2.1.2 … fold into 2.1)."""
    grouped: list[dict] = []
    for s in sections:
        parts = s["num"].split(".") if s["num"] else []
        if grouped and len(parts) > depth and grouped[-1]["num"] and \
                grouped[-1]["num"].split(".")[:depth] == parts[:depth]:
            grouped[-1]["text"] += "\n" + s["text"]
        else:
            grouped.append(dict(s))
    return grouped


def _merge_small(sections: list[dict]) -> list[dict]:
    """A heading with almost no text of its own (e.g. "2.3 The Momentum
    Operator" directly followed by "2.3.1 …") joins the next section."""
    out: list[dict] = []
    carry = ""
    for s in sections:
        text = (carry + "\n" + s["text"]).strip() if carry else s["text"]
        if len(s["text"]) < MIN_SECTION_CHARS and s is not sections[-1]:
            carry = text
            continue
        carry = ""
        out.append({**s, "text": text})
    if carry:
        if out:
            out[-1]["text"] += "\n" + carry
        else:
            out.append({"num": "", "title": "Chapter text", "text": carry})
    return out


def _cut_into_parts(text: str) -> list[dict]:
    """For chapters without numbered headings: equal parts, cut at paragraph
    (blank line) or line boundaries."""
    n = max(1, math.ceil(len(text) / NO_HEADING_PART_CHARS))
    size = math.ceil(len(text) / n)
    parts, start = [], 0
    for i in range(n):
        end = len(text) if i == n - 1 else start + size
        if end < len(text):
            cut = text.rfind("\n\n", start + size // 2, end + size // 4)
            if cut == -1:
                cut = text.rfind("\n", start + size // 2, end + size // 4)
            end = cut if cut != -1 else end
        parts.append({"num": "", "title": f"Part {i + 1}", "text": text[start:end].strip()})
        start = end
    return [p for p in parts if p["text"]]


def plan_sections(chapter_text: str, include_exercises: bool = False) -> tuple[list[dict], list[str]]:
    """Returns (sections to teach, titles left out)."""
    headings = _find_headings(chapter_text)
    if not headings:
        return _cut_into_parts(chapter_text), []
    sections = _split_sections(chapter_text, headings)
    skipped = []
    if not include_exercises:
        kept = []
        for s in sections:
            if _EXCLUDED_TITLE_RE.match(s["title"]):
                skipped.append(f'{s["num"]} {s["title"]}'.strip())
            else:
                kept.append(s)
        sections = kept
    sections = _merge_small(sections)
    for depth in (2, 1):
        if len(sections) <= MAX_SECTIONS:
            break
        sections = _merge_small(_group_to_level(sections, depth))
    return sections, skipped


def _allocate_words(sections: list[dict], minutes: int) -> list[int]:
    total_words = minutes * SPOKEN_WORDS_PER_MINUTE
    total_chars = sum(len(s["text"]) for s in sections) or 1
    return [max(MIN_WORDS_PER_SECTION, min(MAX_WORDS_PER_SECTION,
                round(total_words * len(s["text"]) / total_chars)))
            for s in sections]


def _label(s: dict) -> str:
    return f'{s["num"]} {s["title"]}'.strip()


# ── 3./4. Writing the lesson ────────────────────────────────────────────────

def build_lesson(question: str, file_name: str, vs: FAISS, chapter: str, book_meta: dict,
                 llm: Any, session_id: str, minutes: int,
                 db=None, email: str | None = None, model_id: str | None = None,
                 max_tokens: int | None = None, include_exercises: bool = False,
                 progress_cb: Callable[[int, int, str], None] | None = None,
                 thinking: str | None = "auto") -> dict:
    title = book_meta.get(ReviewField.TITLE) or file_name
    author = book_meta.get(ReviewField.AUTHOR) or "Unknown"
    date = book_meta.get(ReviewField.DATE) or "Unknown"

    chunks = [d.page_content for d in _docs_in_book_order(vs) if d.metadata.get("chapter") == chapter]
    if not chunks:
        raise RuntimeError(f'No text is tagged with the chapter "{chapter}". Re-embed the book after '
                           f"saving its chapters (Book Details → Save Chapters & Re-embed).")
    chapter_text = _join_chunks(chunks)
    sections, skipped = plan_sections(chapter_text, include_exercises)
    words = _allocate_words(sections, minutes)
    outline = "\n".join(f"{i + 1}. {_label(s)} (about {w} words)" for i, (s, w) in enumerate(zip(sections, words)))

    parts_out, prompts, passages, warnings, section_stats = [], [], [], [], []
    reasoning: list[dict] = []   # reasoning summary per part (Reasoning button)
    n = len(sections)
    for i, (s, w) in enumerate(zip(sections, words)):
        label = _label(s)
        if progress_cb:
            progress_cb(i + 1, n, label)

        if n == 1:
            continuity = "- This is the whole lecture: open by saying what the chapter is about, and end with a short recap."
        elif i == 0:
            continuity = (f'- This is the opening part: begin by saying what the chapter is about and why it matters. '
                          f'End with one sentence leading into the next part, "{_label(sections[1])}".')
        elif i == n - 1:
            continuity = (f'- Continue directly from the previous part ("{_label(sections[i - 1])}"): no greeting, '
                          f"no re-introduction. Finish with a short recap of the whole chapter's main ideas.")
        else:
            continuity = (f'- Continue directly from the previous part ("{_label(sections[i - 1])}"): no greeting, '
                          f'no re-introduction, no summary of earlier parts. End with one sentence leading into '
                          f'the next part, "{_label(sections[i + 1])}".')

        text = s["text"]
        if len(text) > MAX_SECTION_CONTEXT_CHARS:
            text = text[:MAX_SECTION_CONTEXT_CHARS]
            warnings.append(f'Part {i + 1} ("{label}") is very long; only its first '
                            f"{MAX_SECTION_CONTEXT_CHARS:,} characters were sent.")
        prompt = _LESSON_SYSTEM_PROMPT + "\n" + _LESSON_PART_TEMPLATE.format(
            question=question, chapter=chapter, book=title, author=author, minutes=minutes,
            outline=outline, index=i + 1, total=n, section=label, words=w,
            continuity=continuity, text=text)

        needed = int(w * TOKENS_PER_WORD) + 300
        call_cap = min(needed, max_tokens) if max_tokens else needed
        if max_tokens and max_tokens < needed and not any("Max Token" in x for x in warnings):
            warnings.append(f"Max Token ({max_tokens:,}) is below what some parts need (up to {needed:,}); "
                            f"raise it in the sidebar if parts end abruptly.")

        answer = ""
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            try:
                response = invoke_tracked(llm, prompt, session_id, label="ChapterLesson",
                                          db=db, email=email, model_id=model_id, user_max_tokens=call_cap,
                                          thinking=THINKING_LEVELS.get("lesson") if thinking == "auto" else thinking,
                                          want_reasoning=True)
                answer = extract_text(response.content).strip()
                why = reasoning_summary(response)
                if why:
                    reasoning.append({"batch": i + 1, "books": [label], "text": why})
                cut = truncation_note(truncation_of(response), what=f'Part {i + 1} ("{label}")')
                if cut:
                    warnings.append(cut)
                    if answer:
                        answer += "\n[This part was cut off at the output limit.]"
                break
            except InsufficientBalanceError as ex:
                warnings.append(f"Stopped after part {i} of {n}: {ex}")
                answer = None
                break
            except Exception as ex:
                if _is_rate_limit_error(ex) and attempt < RATE_LIMIT_RETRIES:
                    time.sleep(20 * (attempt + 1))
                    continue
                logger.exception("Chapter lesson part %d failed", i + 1)
                warnings.append(f'Part {i + 1} ("{label}") failed: {str(ex)[:300]}')
                answer = ""
                break
        if answer is None:      # out of credit: stop, keep what was written
            break

        written = len(answer.split())
        section_stats.append({"part": i + 1, "title": label, "words_target": w, "words_written": written})
        prompts.append({"batch": i + 1, "books": [label], "prompt": prompt})
        passages.append({"order": i + 1, "batch": i + 1, "file_name": file_name, "book": f"{title} — {label}",
                         "author": author, "text": s["text"], "chars": len(s["text"]), "ranker_truncated": False,
                         "similarity_score": None, "rerank_score": None})
        if answer:
            parts_out.append(f"{i + 1}. {label}\n{answer}")

    if not parts_out:
        raise RuntimeError(warnings[0] if warnings else "The lesson could not be written.")

    words_written = sum(x["words_written"] for x in section_stats)
    return {
        "answer": "\n\n".join(parts_out),
        "sources": [{"file_name": file_name, "title": title, "author": author, "date": date,
                     "retrieval_scores": [], "rerank_scores": []}],
        "warnings": warnings,
        "prompts": prompts,
        "reasoning": reasoning,
        "passages": passages,
        "pulled_count": len(chunks),
        "lesson": {
            "target_minutes": minutes,
            "words_target": sum(words),
            "words_written": words_written,
            "spoken_minutes": round(words_written / SPOKEN_WORDS_PER_MINUTE, 1),
            "sections": section_stats,
            "skipped": skipped,
            "chunks_used": len(chunks),
        },
    }
