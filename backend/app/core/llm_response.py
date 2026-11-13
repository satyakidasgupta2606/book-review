"""
BookReview API — app/core/llm_response.py
────────────────────────────────────────────
LangChain's BaseMessage.content is typed as str | list[str | dict] — most
models only ever return the plain-string form, so every call site in this
codebase historically just did response.content.strip() and never hit a
problem. gemini-3.5-flash-lite evidently returns the list-of-content-blocks
form (e.g. [{"type": "text", "text": "..."}], possibly alongside other
block types for richer/thinking responses) — the first model actually
exercising the documented-but-previously-unseen shape, which broke every
unguarded .content.strip() call across query_engine.py and embedder.py
simultaneously.
"""

from __future__ import annotations


def extract_text(content) -> str:
    """Normalizes response.content into a plain string regardless of which
    shape the model returned it in."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                # Common shapes seen across providers: {"type": "text", "text": "..."}
                # or just {"text": "..."}. Non-text blocks (e.g. thinking/tool-use
                # blocks) are skipped rather than stringified, since dumping their
                # raw dict repr into the answer would look broken to the user.
                if block.get("type", "text") == "text":
                    parts.append(str(block.get("text", "")))
            else:
                parts.append(str(block))
        return "".join(parts)
    return str(content) if content is not None else ""
