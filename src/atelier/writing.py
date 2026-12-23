"""Your past writing, for the Writing section of the You page (``GET /api/writing``): the private
library under ``local/writing`` (a catalogue of pieces, repeats already merged, and one Markdown
file per document), read on every request and never written, here or anywhere under ``site/``.

* ``library`` lists every piece: title, what it is, what it was for, its date and length, how many
  drafts it stands for, and its Drive link. Pieces that are not yours (a classmate's notes, a
  report) are listed last and marked, never mixed with your own words.
* ``piece_text`` is one piece's text, exactly as saved, for reading and copying."""

import json
from pathlib import Path
from typing import Any

from atelier.apply_details import drive_url, front_matter

AUTHORSHIP = ("user", "uncertain", "not user")
MAX_TEXT = 200_000


def _catalogue(writing: Path) -> list[dict[str, Any]]:
    path = writing / "catalog.json"
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    pieces = raw.get("pieces") if isinstance(raw, dict) else None
    return [
        p
        for p in pieces or ()
        if isinstance(p, dict) and isinstance(p.get("canonical_id"), str) and p["canonical_id"]
    ]


def _document(writing: Path, doc_id: str) -> Path | None:
    """The piece's Markdown file, never outside ``docs`` and never through a link."""
    path = writing / "docs" / f"{doc_id}.md"
    if "/" in doc_id or "\\" in doc_id or path.is_symlink() or not path.is_file():
        return None
    return path


def _word(piece: dict[str, Any], key: str) -> str:
    value = piece.get(key)
    return value.strip() if isinstance(value, str) else ""


def _entry(writing: Path, piece: dict[str, Any]) -> dict[str, Any]:
    doc_id = piece["canonical_id"]
    doc = _document(writing, doc_id)
    meta = front_matter(doc) if doc else {}
    drafts, words = piece.get("drafts"), piece.get("words")
    author = piece.get("authorship")
    return {
        "id": doc_id,
        "title": _word(piece, "title") or _word(piece, "drive_title") or "untitled",
        "kind": _word(piece, "kind"),
        "target": _word(piece, "target"),
        "date": _word(piece, "date")[:10],
        "words": words if isinstance(words, int) and not isinstance(words, bool) else None,
        "drafts": len(drafts) if isinstance(drafts, list) else 0,
        "author": author if author in AUTHORSHIP else "uncertain",
        "url": drive_url(doc_id, meta.get("mimeType"), meta.get("viewUrl") or _word(piece, "url")),
        "readable": doc is not None,
    }


def library(writing: Path) -> list[dict[str, Any]]:
    """Every piece, your own first, newest first in each part (undated last)."""
    found = [_entry(writing, p) for p in _catalogue(writing)]
    found.sort(key=lambda e: e["title"].casefold())
    found.sort(key=lambda e: e["date"], reverse=True)
    return sorted(found, key=lambda e: e["author"] == "not user")


def piece_text(writing: Path, doc_id: str) -> str | None:
    """The text of one catalogued piece without its front matter; None when there is none."""
    if doc_id not in {p["canonical_id"] for p in _catalogue(writing)}:
        return None
    doc = _document(writing, doc_id)
    if doc is None:
        return None
    text = doc.read_text(encoding="utf-8", errors="replace")
    if text.startswith("---\n"):
        _, _, text = text[4:].partition("\n---\n")
    return text.strip()[:MAX_TEXT]
