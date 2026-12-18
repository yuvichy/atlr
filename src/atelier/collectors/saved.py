"""``atelier ingest``: pages the user saved from their own Chrome feed the pipeline.

Some pages cannot be read automatically: Cloudflare walls (CCRF, Fermilab, Argonne) and the
Handshake login. The user opens them in their normal Chrome and presses Cmd-S into
``local/inbox/`` (gitignored, mode 700), as "Webpage, Single File" (``.mhtml``) or "Webpage,
Complete" (``.html`` plus a ``_files`` folder, which is ignored).

Each file is parsed as text (selectolax / the email parser); nothing is rendered, run or opened
in a browser. Its source URL comes from Chrome's ``<!-- saved from url=(NNNN)URL -->`` comment
(``.html``) or the ``Snapshot-Content-Location`` header (``.mhtml``, multipart with
quoted-printable parts), else the page's ``<link rel=canonical>`` or ``og:url``. Only http(s)
pages of configured browser sources are accepted (``browser.saved_page_source``); the page is
stored in ``local/browser-pages.json`` (mode 600, the store ``atelier unblock`` writes) under
the URL it was saved from, marked ``origin = "saved"`` with its source and the file's
modification date. For ``STORED_DAYS`` days the runs then serve that source from the saved
copies ("from your saved copy, DATE" on the Coverage tab) instead of opening it, and the
source's items leave ``local/needs_human.json``.

The files stay in the inbox: ingesting the same file again changes nothing.
"""

import email
import re
from dataclasses import dataclass
from datetime import date, datetime
from email import policy
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from selectolax.lexbor import LexborHTMLParser

from atelier.collectors.browser import (
    SAVED,
    STORED_DAYS,
    StoredPage,
    load_pages,
    load_queue,
    queue_urls,
    save_pages,
    save_queue,
    saved_page_source,
)
from atelier.collectors.public import Source

INBOX_DIR = Path("local") / "inbox"
SUFFIXES = (".html", ".mhtml")
MAX_SAVED_BYTES = 20_000_000  # larger files are refused unread
_SAVED_FROM = re.compile(r"<!--\s*saved from url=\((\d{4})\)")
_SCAN = 4096  # Chrome writes the comment right after the doctype


class SavedPageError(Exception):
    """A saved file that cannot be used; the message is the reason shown to the user."""


@dataclass(frozen=True)
class SavedPage:
    url: str
    html: str
    saved_on: date


def _saved_from(html: str) -> str | None:
    """The URL of Chrome's mark of the web: ``(NNNN)`` is the URL's length."""
    match = _SAVED_FROM.search(html[:_SCAN])
    if match is None:
        return None
    url = html[match.end() : match.end() + int(match[1])]
    return url.strip() or None


def _declared_url(html: str) -> str | None:
    """``<link rel=canonical>``, else ``og:url``."""
    tree = LexborHTMLParser(html)
    for node, attr in (
        (tree.css_first('link[rel="canonical"][href]'), "href"),
        (tree.css_first('meta[property="og:url"][content]'), "content"),
    ):
        value = (node.attributes.get(attr) or "").strip() if node is not None else ""
        if value:
            return value
    return None


def _mhtml(data: bytes) -> tuple[str | None, str]:
    """(Snapshot-Content-Location, decoded HTML of the main document) of an MHTML file."""
    message: Any = email.message_from_bytes(data, policy=policy.default)
    location = str(message.get("Snapshot-Content-Location") or "").strip() or None
    parts = [p for p in message.walk() if p.get_content_type() == "text/html"]
    main = next((p for p in parts if p.get("Content-Location") == location), None)
    part: EmailMessage | None = main or (parts[0] if parts else None)
    if part is None:
        raise SavedPageError("no HTML document inside the .mhtml file")
    # Chrome leaves the charset out of the part header (it is in the page's meta tag) and
    # writes UTF-8, so UTF-8 is the default rather than the email default of us-ascii.
    payload = part.get_payload(decode=True)
    charset = part.get_content_charset() or "utf-8"
    try:
        html = bytes(payload).decode(charset, errors="replace")
    except LookupError:
        raise SavedPageError(f"cannot decode the .mhtml file: unknown charset {charset}") from None
    return location, html


def read_saved(path: Path) -> SavedPage:
    """The source URL, HTML and save date (the file's modification time) of a saved page."""
    size = path.stat().st_size
    if size > MAX_SAVED_BYTES:
        raise SavedPageError(f"larger than 20 MB ({size / 1e6:.1f} MB); not read")
    data = path.read_bytes()
    if path.suffix.lower() == ".mhtml":
        url, html = _mhtml(data)
    else:
        html = data.decode("utf-8", errors="replace")
        url = _saved_from(html)
    url = url or _declared_url(html)
    if url is None:
        raise SavedPageError("no source URL (no saved-from mark, canonical link or og:url)")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SavedPageError(f"source URL {url!r} is not an http(s) page")
    saved_on = datetime.fromtimestamp(path.stat().st_mtime).date()
    return SavedPage(urlunsplit(parts._replace(fragment="")), html, saved_on)


@dataclass(frozen=True)
class IngestSummary:
    """``ingested``: {file, url, source, saved_on}; ``skipped``: {file, reason};
    ``remaining``: the URLs still queued for ``atelier unblock``."""

    ingested: list[dict[str, str]]
    skipped: list[dict[str, str]]
    remaining: list[str]


def _skip(path: Path, reason: str) -> dict[str, str]:
    return {"file": path.name, "reason": reason}


def ingest(
    directory: Path,
    sources: list[Source],
    *,
    pages_path: Path,
    queue_path: Path,
    today: date,
) -> IngestSummary:
    """Store every usable saved page of ``directory`` and clear its source from the queue.
    A file already stored unchanged is skipped as "already ingested"; a copy older than the
    one stored for the same URL is skipped too."""
    stored = load_pages(pages_path)
    ingested: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    served: set[str] = set()
    files = sorted(p for p in directory.iterdir() if p.suffix.lower() in SUFFIXES and p.is_file())
    for path in files:
        try:
            page = read_saved(path)
        except (SavedPageError, OSError) as exc:
            skipped.append(_skip(path, str(exc)))
            continue
        match = saved_page_source(page.url, sources)
        if match is None:
            skipped.append(
                _skip(path, f"{page.url} is not a page of a browser source in sources.toml")
            )
            continue
        source = match[0]
        age = (today - page.saved_on).days
        if age > STORED_DAYS:
            skipped.append(
                _skip(path, f"saved on {page.saved_on}, more than {STORED_DAYS} days ago")
            )
            continue
        new = StoredPage(page.saved_on, page.html, SAVED, source.name)
        old = stored.get(page.url)
        served.add(source.name)
        if old == new:
            skipped.append(_skip(path, "already ingested"))
            continue
        if old is not None and old.fetched > page.saved_on:
            skipped.append(_skip(path, f"a newer copy of {page.url} is stored ({old.fetched})"))
            continue
        stored[page.url] = new
        ingested.append(
            {
                "file": path.name,
                "url": page.url,
                "source": source.name,
                "saved_on": page.saved_on.isoformat(),
            }
        )
    if ingested:
        save_pages(pages_path, stored)
    by_name = {s.name: s for s in sources}
    cleared = {u for name in served for u in queue_urls([by_name[name]])}
    queue = load_queue(queue_path, queue_urls(sources))
    left = [e for e in queue if e.source not in served and e.url not in cleared]
    if len(left) != len(queue):
        save_queue(queue_path, left)
    return IngestSummary(ingested, skipped, [e.url for e in left])
