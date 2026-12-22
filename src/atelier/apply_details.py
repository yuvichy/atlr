"""What an application asks for, for the page's "copy for Docs" (P17; ``GET /api/apply``).

Joins three private files under ``local/writing/`` by item id, read on every request and never
written under ``site/`` (they hold verbatim prompts and Drive ids):

* the requirements reading (``application-requirements-all.json``, else the ``.jsonl``):
  ``{id, first_year_ok, materials, prompts: [{text, limit}], recommenders, url, note}``;
* the prompt matches (``prompt-matches.jsonl``): ``{opportunity_id, prompt, matches: [{piece,
  title, why_lines}]}``;
* the writing catalogue (``catalog.json``) with each piece's ``authorship``, and the Drive
  export's front matter (``docs/<id>.md``: ``mimeType``, ``viewUrl``).

Each prompt gets at most three of your past pieces, deduplicated, titles and links only: only
pieces marked ``authorship: user``, plus ``uncertain`` ones marked as such. The matched lines
(``why_lines``) are never sent. A prompt that starts with "[" is the program page's paraphrase,
not the form's own wording (``paraphrase``). When the requirements reading and the listing
disagree outright on first-years ("yes" against "no"), both are named.
"""

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_PIECES = 3
FIRST_YEAR = ("yes", "no", "unclear")
_MIME_URLS = {
    "application/vnd.google-apps.document": "https://docs.google.com/document/d/{}/edit",
    "application/vnd.google-apps.presentation": "https://docs.google.com/presentation/d/{}/edit",
    "application/vnd.google-apps.spreadsheet": "https://docs.google.com/spreadsheets/d/{}/edit",
}
_DRIVE_ID = re.compile(r"^[A-Za-z0-9_-]{10,100}$")


def _jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    return [r for r in rows if isinstance(r, dict)]


def _requirements(writing: Path) -> list[dict[str, Any]]:
    full = writing / "application-requirements-all.json"
    if full.exists():
        rows = json.loads(full.read_text(encoding="utf-8"))
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
    return _jsonl(writing / "application-requirements.jsonl")


def front_matter(path: Path) -> dict[str, str]:
    """The ``key: "value"`` lines between a Markdown file's leading ``---`` fences."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if sep:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            out[key.strip()] = value
    return out


def drive_url(doc_id: str, mime: str | None, view_url: str | None) -> str | None:
    """The Drive link for a piece: the editor that fits its type (Docs, Slides, Sheets), else
    its own view link with the tracking parameters (``ouid``, ``usp``) taken out."""
    if not _DRIVE_ID.match(doc_id):
        return None
    if mime in _MIME_URLS:
        return _MIME_URLS[mime].format(doc_id)
    if not view_url or not view_url.startswith("https://"):
        return None
    parts = urlsplit(view_url)
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k not in ("ouid", "usp")])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def _pieces(writing: Path) -> dict[str, dict[str, Any]]:
    """Every catalogued piece, by its canonical id and each draft's id."""
    path = writing / "catalog.json"
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for piece in raw.get("pieces", []) if isinstance(raw, dict) else []:
        if not isinstance(piece, dict) or not isinstance(piece.get("canonical_id"), str):
            continue
        out[piece["canonical_id"]] = piece
        for draft in piece.get("drafts") or ():
            draft_id = draft.get("id") if isinstance(draft, dict) else draft
            if isinstance(draft_id, str):
                out.setdefault(draft_id, piece)
    return out


def _piece_link(writing: Path, piece: Mapping[str, Any]) -> dict[str, Any]:
    doc_id = str(piece["canonical_id"])
    doc = writing / "docs" / f"{doc_id}.md"
    meta = front_matter(doc) if doc.is_file() else {}
    url = drive_url(doc_id, meta.get("mimeType"), meta.get("viewUrl") or piece.get("url"))
    out: dict[str, Any] = {"title": str(piece.get("title") or ""), "url": url}
    if piece.get("authorship") == "uncertain":
        out["uncertain"] = True
    return out


def past_pieces(
    writing: Path, matches: Iterable[Mapping[str, Any]], catalog: Mapping[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Up to three of your own pieces for one prompt: titles and links, no matched lines."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for match in matches:
        piece = catalog.get(str(match.get("piece")))
        if piece is None or piece.get("authorship") not in ("user", "uncertain"):
            continue
        key = str(piece["canonical_id"])
        if key in seen:
            continue
        seen.add(key)
        out.append(_piece_link(writing, piece))
        if len(out) == MAX_PIECES:
            break
    return out


def load_details(writing: Path, listing: Mapping[str, str | None]) -> dict[str, dict[str, Any]]:
    """``{item id: {first_year_ok, first_year_listed, materials, recommenders, prompts: [{text,
    limit, paraphrase, pieces: [{title, url[, uncertain]}]}], url, note}}``. ``listing`` maps an
    item id to its listed ``first_year``; ``first_year_listed`` is set only when it contradicts
    the reading. Missing files give an empty answer."""
    catalog = _pieces(writing)
    by_prompt: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for m in _jsonl(writing / "prompt-matches.jsonl"):
        key = (str(m.get("opportunity_id")), str(m.get("prompt")))
        by_prompt.setdefault(key, []).extend(
            x for x in m.get("matches") or () if isinstance(x, dict)
        )
    out: dict[str, dict[str, Any]] = {}
    for req in _requirements(writing):
        item_id = req.get("id")
        if not isinstance(item_id, str):
            continue
        prompts = []
        for p in req.get("prompts") or ():
            if not isinstance(p, dict) or not isinstance(p.get("text"), str):
                continue
            text = p["text"]
            prompts.append(
                {
                    "text": text,
                    "limit": p.get("limit"),
                    "paraphrase": text.lstrip().startswith("["),
                    "pieces": past_pieces(writing, by_prompt.get((item_id, text), ()), catalog),
                }
            )
        ok = req.get("first_year_ok") if req.get("first_year_ok") in FIRST_YEAR else "unclear"
        listed = listing.get(item_id)
        contradicts = {ok, listed} == {"yes", "no"}
        out[item_id] = {
            "first_year_ok": ok,
            "first_year_listed": listed if contradicts else None,
            "materials": [str(m) for m in req.get("materials") or () if isinstance(m, str)],
            "recommenders": req.get("recommenders")
            if isinstance(req.get("recommenders"), str)
            else None,
            "prompts": prompts,
            "url": req.get("url") if isinstance(req.get("url"), str) else None,
            "note": req.get("note") if isinstance(req.get("note"), str) else None,
        }
    return out


def listing_first_years(data_json: Path) -> dict[str, str | None]:
    """``{item id: first_year}`` from the site's ``data.json`` (empty when it is missing)."""
    if not data_json.exists():
        return {}
    raw = json.loads(data_json.read_text(encoding="utf-8"))
    return {
        str(i["id"]): i.get("first_year")
        for i in raw.get("items", [])
        if isinstance(i, dict) and isinstance(i.get("id"), str)
    }
