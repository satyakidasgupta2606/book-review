"""Reading a JSON object out of a model's reply (code fences and LaTeX backslashes tolerated)."""

from __future__ import annotations

import json
import re


def json_from(text: str) -> dict:
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("the reply had no JSON")
    s = s[a:b + 1]
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        # \frac, \alpha … written unescaped: double every backslash that isn't a JSON escape.
        return json.loads(re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", s))
