"""
BookReview API — app/core/wordcloud_service.py
────────────────────────────────────────────────
Ported from source/wordcloud_view.py. Tokenization/stopword logic unchanged.
st.cache_data → functools.lru_cache. The Streamlit tab-rendering function
(render_wordcloud_tab) is dropped entirely — the frontend fetches
GET /wordcloud and renders the image + word chips itself.
"""

from __future__ import annotations

import logging
import os
import re
from functools import lru_cache
from io import BytesIO

from app.core import storage
from app.core.embedder import extract_text_from_file

logger = logging.getLogger(__name__)

_ENGLISH_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "is", "are", "was", "were", "be",
    "been", "being", "to", "of", "in", "on", "at", "for", "with", "by",
    "from", "as", "this", "that", "these", "those", "it", "its", "we",
    "our", "you", "your", "i", "he", "she", "they", "them", "his", "her",
    "their", "will", "would", "can", "could", "should", "shall", "may",
    "might", "must", "have", "has", "had", "do", "does", "did", "not",
    "no", "so", "if", "than", "then", "there", "here", "what", "which",
    "who", "whom", "when", "where", "why", "how", "all", "each", "every",
    "both", "few", "more", "most", "other", "some", "such", "only",
    "own", "same", "very", "just", "also", "into", "over", "under",
    "again", "further", "once", "because", "while", "about", "above",
    "after", "before", "between", "during", "through", "out", "up",
    "down", "off", "now",
}
_BOOK_REVIEW_STOPWORDS = {
    "book", "books", "review", "reviews", "reviewer", "reviewed",
    "reading", "read", "reads", "reader", "readers", "author", "authors",
    "novel", "novels", "story", "stories", "chapter", "chapters",
    "page", "pages", "writing", "writes", "written", "write", "wrote",
    "publisher", "published", "publication", "title", "titled",
    "really", "well", "much", "many", "one", "two", "get", "gets",
    "got", "like", "likes", "way", "ways", "make", "makes", "made",
    # Corpus-specific high-frequency words identified from actual word
    # cloud output (frequency counts stripped, e.g. "285law" -> "law").
    "him", "let", "even", "people", "man", "us", "men", "nor", "any",
    "day", "food", "time", "himself", "son", "three", "without",
    "self", "present", "called", "thus", "take", "first",
    "whole", "come", "having", "form", "various", "become", "give",
    "body", "given",
    "others", "never", "place", "go", "therefore", "though", "upon",
    "always", "days", "times", "means", "another", "according", "alone",
    "say",
}
_ALL_STOPWORDS = _ENGLISH_STOPWORDS | _BOOK_REVIEW_STOPWORDS

# Plural/singular forms that should count as the SAME word in the cloud
# rather than splitting frequency across two separate entries — applied
# during tokenization, before the stopword check.
_WORD_MERGE_MAP = {
    "hindus": "hindu",
    "brahmanas": "brahmana",
    "vedas": "veda",
}
_NULLBYTE_RE = re.compile(r"\x00")
_TOKEN_RE = re.compile(r"[A-Za-z]+")


def _clean_text(raw: str) -> str:
    return _NULLBYTE_RE.sub(" ", raw)


def _tokenize(text: str) -> list[str]:
    cleaned = []
    for tok in _TOKEN_RE.findall(text):
        if len(tok) < 2:
            continue
        low = tok.lower()
        low = _WORD_MERGE_MAP.get(low, low)
        if low not in _ALL_STOPWORDS:
            cleaned.append(low)
    return cleaned


@lru_cache(maxsize=8)
def _load_combined_text(file_names: tuple[str, ...] | None = None) -> tuple[str, int, int]:
    if file_names:
        # Scoped to a specific selection (see BookPicker on the frontend) —
        # any PDF or DOCX works here, regardless of embedding status, since
        # this extracts raw text directly rather than querying FAISS.
        book_files = sorted(f for f in file_names if f.lower().endswith((".pdf", ".docx")))
    else:
        book_files = storage.list_files("books", suffix=(".pdf", ".docx"))
    if not book_files:
        return "", 0, 0
    parts, n_with_text = [], 0
    for file_name in book_files:
        try:
            local_path = storage.download_to_local(f"books/{file_name}")
        except FileNotFoundError:
            continue  # a stale selection shouldn't crash the whole word cloud
        text = extract_text_from_file(local_path)
        if text:
            parts.append(_clean_text(text))
            n_with_text += 1
    return "\n".join(parts), len(book_files), n_with_text


def clear_cache() -> None:
    _load_combined_text.cache_clear()
    generate_wordcloud_image.cache_clear()


@lru_cache(maxsize=8)
def generate_wordcloud_image(max_words: int = 50, width: int = 1200, height: int = 600,
                              file_names: tuple[str, ...] | None = None) -> tuple[bytes | None, dict, int, int]:
    from wordcloud import WordCloud
    import random

    combined_text, n_total, n_with_text = _load_combined_text(file_names)
    if not combined_text.strip():
        return None, {}, n_total, n_with_text

    tokens = _tokenize(combined_text)
    if not tokens:
        return None, {}, n_total, n_with_text

    freqs: dict[str, int] = {}
    for tok in tokens:
        freqs[tok] = freqs.get(tok, 0) + 1

    wc = WordCloud(width=width, height=height, background_color="#0A1520",
                   max_words=max_words, prefer_horizontal=0.92,
                   relative_scaling=0.5, collocations=False)

    _PALETTE = ["#FF6B00", "#E05A00", "#D4A017", "#F0EAD6", "#C8B89A", "#FFA552"]

    def _color_func(word, font_size, position, orientation, random_state=None, **kwargs):
        return random.choice(_PALETTE)

    wc.generate_from_frequencies(freqs)
    wc.recolor(color_func=_color_func)

    buf = BytesIO()
    wc.to_image().save(buf, format="PNG")
    buf.seek(0)

    top_words = dict(sorted(freqs.items(), key=lambda kv: kv[1], reverse=True)[:max_words])
    return buf.getvalue(), top_words, n_total, n_with_text
