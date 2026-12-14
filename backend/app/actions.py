"""Parse phone ACTION tags from assistant replies."""

from __future__ import annotations

import json
import re
from typing import Any

ACTION_RE = re.compile(r"<<ACTION>>\s*(\{.*?\})\s*<<ACTION>>", re.DOTALL)


def split_actions(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Return (spoken_text_without_tags, list_of_action_dicts)."""
    actions: list[dict[str, Any]] = []

    def _collect(match: re.Match[str]) -> str:
        raw = match.group(1)
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and obj.get("type"):
                actions.append(obj)
        except json.JSONDecodeError:
            pass
        return " "

    cleaned = ACTION_RE.sub(_collect, text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, actions
