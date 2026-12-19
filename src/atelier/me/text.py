"""Text helpers shared by the suggest and rate steps."""

import json
import re
from collections.abc import Iterable
from typing import Any

from atelier.collectors.discovery import _fenced_blocks, _json_starts

REMOVED = "[removed]"
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_PHONE = re.compile(
    r"(?<![\w-])(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"
)


def redact(text: str, replacement: str = REMOVED) -> str:
    """``text`` without email addresses, URLs or phone numbers (``[removed]`` in their place):
    contact details are never sent to the model and never come back out of it."""
    for pattern in (_EMAIL, _URL, _PHONE):
        text = pattern.sub(replacement, text)
    return text


def squash(text: str) -> str:
    """Whitespace collapsed to single spaces."""
    return " ".join(text.split())


def parse_object(text: str, keys: Iterable[str]) -> dict[str, Any] | None:
    """The first JSON object in the model's text (fenced, or inside prose) that has any of
    ``keys``; None when there is none."""
    wanted = set(keys)
    decoder = json.JSONDecoder()
    for body in [*_fenced_blocks(text), text]:
        for start in _json_starts(body):
            try:
                value = decoder.raw_decode(body, start)[0]
            except (ValueError, RecursionError):
                continue
            if isinstance(value, dict) and wanted & set(value):
                return value
    return None
