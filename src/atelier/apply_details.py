"""What an application asks for, for the page's "copy for Docs" (P17; ``GET /api/apply``).

Joins the private files under ``local/writing/`` by item id, read on every request and never
written under ``site/`` (they hold verbatim prompts and Drive ids):

* the requirements reading (``application-requirements-all.json``, else the ``.jsonl``):
  ``{id, first_year_ok, materials, prompts: [{text, limit}], recommenders, url, note}``;
* what the program says about AI-written answers (``questions-audit.json``): ``{id, ai_rule,
  ai_rule_source}``, in its own words, or marked "(paraphrase)";
* the prompt matches (``prompt-matches.jsonl``): ``{opportunity_id, prompt, matches: [{piece,
  title, why_lines}]}``;
* the writing catalogue (``catalog.json``) with each piece's ``authorship``, and the Drive
  export's front matter (``docs/<id>.md``: ``mimeType``, ``viewUrl``).

Each prompt gets at most three of your past pieces, deduplicated, titles and links only: only
pieces marked ``authorship: user``, plus ``uncertain`` ones marked as such. The matched lines
(``why_lines``) are never sent. ``paraphrase`` is set when the reader's note, in the text or the
limit, says that these are not the form's own words, and ``question`` is the text without that
note (``as_asked``). When the requirements reading and the listing disagree outright on
first-years ("yes" against "no"), both are named.
"""

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_PIECES = 3
FIRST_YEAR = ("yes", "no", "unclear")

# How a reader says that a question is not in the form's own words ("paraphrased from the page",
# "exact form wording not visible", "no verbatim prompt"). In a question's own sentence the word
# "paraphrase" can be the task itself ("do not paraphrase"), so there only the plain statements
# count; in brackets and in a limit it is a note, unless it is told as a "do" or a "do not".
_WORDING = r"(?:prompt|question|wording|text)s?"
_UNSEEN = (
    rf"(?:\bno (?:exact|verbatim) {_WORDING}\b"
    rf"|(?:\b(?:exact|verbatim)(?: \w+){{0,2}}|\bform['’]s) {_WORDING}"
    r"(?:(?: \w+){0,3}? (?:is|are|was|were)(?:n['’]t| (?:not|only|behind|hidden))"
    r"| (?:not|only|behind|hidden))\b"
    r"|\bnot the form['’]s (?:own |exact )?(?:words|wording)\b)"
)
_NOTE = re.compile(
    r"(?<!not )(?<!n't )(?<!n’t )(?<!never )(?<!to )(?<!or )(?<!please )(?<!may )(?<!can )"
    rf"\bparaphras(?!e (?:the|this|your|an?|any|it)\b)|{_UNSEEN}"
    r"|^\[\s*not visible\b",
    re.IGNORECASE,
)
_BRACKETS = re.compile(r"\[[^\[\]]*\]|\((?:[^()]|\([^()]*\))*\)")
_PREFIX = re.compile(
    r"^\s*paraphrase(?:d\b| from\b| of\b|(?=:))[^:?.]{0,80}:\s*(?=\S)", re.IGNORECASE
)
_SENTENCE = re.compile(r"(?<=[.!?)])\s+[^.!?]+(?:[.!]|$)")
_UNSEEN_SENTENCE = re.compile(_UNSEEN, re.IGNORECASE)
_FROM_PAGE = re.compile(
    rf"\bparaphrased? (?:\w+ )?from the (?:\w+ ){{0,2}}(?:page|site|website|form|call|description)\b"
    rf"|{_UNSEEN}(?![^.!]*\?)",
    re.IGNORECASE,
)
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


_PARAPHRASED = re.compile(r"\s*\(paraphrase\)\s*$", re.IGNORECASE)


def _ai_rules(writing: Path) -> dict[str, dict[str, Any]]:
    """``{item id: {text, url, paraphrase}}``: each program's own rule on AI-written answers."""
    path = writing / "questions-audit.json"
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    out: dict[str, dict[str, Any]] = {}
    for row in rows if isinstance(rows, list) else ():
        rule = row.get("ai_rule") if isinstance(row, dict) else None
        if not isinstance(rule, str) or not rule.strip() or not isinstance(row.get("id"), str):
            continue
        url = row.get("ai_rule_source")
        out[row["id"]] = {
            "text": _PARAPHRASED.sub("", rule).strip(),
            "url": url
            if isinstance(url, str) and url.startswith(("https://", "http://"))
            else None,
            "paraphrase": _PARAPHRASED.search(rule) is not None,
        }
    return out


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


def as_asked(text: str, limit: object) -> tuple[str, bool]:
    """The question without the reader's note on it, and whether a note, in the text or in the
    limit, says that these are not the form's own words. A condition in brackets ("[Optional]")
    is no such note."""
    question = _BRACKETS.sub(lambda m: "" if _NOTE.search(m[0]) else m[0], text)
    question = _PREFIX.sub("", question)
    question = _SENTENCE.sub(lambda m: "" if _UNSEEN_SENTENCE.search(m[0]) else m[0], question)
    noted = question != text or bool(_FROM_PAGE.search(text))
    if noted:
        question = re.sub(r"\s+([.,;:])", r"\1", question).strip()
        question = re.sub(r"([.?!])\.$", r"\1", question)
    if not re.search(r"\w", question):
        question = text
    in_limit = isinstance(limit, str) and bool(_NOTE.search(limit))
    return question, noted or in_limit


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
    question, limit, paraphrase, pieces: [{title, url[, uncertain]}]}], url, note, ai_rule: {text,
    url, paraphrase} or None}}``. ``listing`` maps an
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
    rules = _ai_rules(writing)
    read = [r for r in _requirements(writing) if isinstance(r.get("id"), str)]
    known = {r["id"] for r in read}
    for req in [*read, *({"id": i} for i in rules if i not in known)]:
        item_id = req["id"]
        prompts = []
        for p in req.get("prompts") or ():
            if not isinstance(p, dict) or not isinstance(p.get("text"), str):
                continue
            text = p["text"]
            question, paraphrase = as_asked(text, p.get("limit"))
            prompts.append(
                {
                    "text": text,
                    "question": question,
                    "limit": p.get("limit"),
                    "paraphrase": paraphrase,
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
            "ai_rule": rules.get(item_id),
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
