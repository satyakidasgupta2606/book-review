from __future__ import annotations

import base64

from fastapi import APIRouter, Depends, Query

from app.core import wordcloud_service
from app.deps import get_current_user

router = APIRouter(prefix="/wordcloud", tags=["wordcloud"])


@router.get("")
def get_wordcloud(
    refresh: bool = Query(False),
    books: list[str] = Query([]),
    user: dict = Depends(get_current_user),
):
    """books: specific file names to scope to, matching the RAG query
    pattern — empty/omitted means every PDF in the Books folder, same as
    before this endpoint supported scoping at all."""
    if refresh:
        wordcloud_service.clear_cache()

    # tuple, not list — lru_cache requires hashable args, and a distinct
    # selection naturally gets its own cache entry this way.
    file_names = tuple(sorted(books)) if books else None

    png_bytes, top_words, n_total, n_with_text = wordcloud_service.generate_wordcloud_image(file_names=file_names)
    return {
        "image_base64": base64.b64encode(png_bytes).decode("ascii") if png_bytes else None,
        "top_words": top_words,
        "n_total": n_total,
        "n_with_text": n_with_text,
    }
