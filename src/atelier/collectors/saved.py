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
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from selectolax.lexbor import LexborHTMLParser

from atelier.collectors.browser import (
    SAVED,
    STORED_DAYS,
    StoredPage,
    fresh,
    load_pages,
    load_queue,
    prune_saved,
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


def _site(host: str) -> str:
    """The last two labels of a host (``news.fnal.gov`` -> ``fnal.gov``): links within one
    institution count as its own."""
    return ".".join(host.lower().split(".")[-2:])


def _links_agree(html: str, host: str) -> bool:
    """More than half of the page's absolute http(s) links point to ``host``'s site. A page
    without absolute links cannot vouch for a canonical link and fails."""
    hosts: list[str] = []
    for link in LexborHTMLParser(html).css("a[href]"):
        href = (link.attributes.get("href") or "").strip()
        parts = urlsplit(href)
        if parts.scheme in ("http", "https") or href.startswith("//"):
            hosts.append(_site(parts.hostname or ""))
    return bool(hosts) and 2 * hosts.count(_site(host)) > len(hosts)


def _mhtml(data: bytes) -> tuple[str | None, str, date | None]:
    """(Snapshot-Content-Location, decoded HTML of the main document, the Date: header's local
    date) of an MHTML file. With a Snapshot-Content-Location, the document is the part saved
    from that location; there must be one."""
    message: Any = email.message_from_bytes(data, policy=policy.default)
    location = str(message.get("Snapshot-Content-Location") or "").strip() or None
    parts = [p for p in message.walk() if p.get_content_type() == "text/html"]
    if location is not None:
        part: EmailMessage | None = next(
            (p for p in parts if str(p.get("Content-Location") or "").strip() == location), None
        )
        if part is None:
            raise SavedPageError("no part of the .mhtml file was saved from its snapshot location")
    else:
        part = parts[0] if parts else None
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
    try:
        stamp = parsedate_to_datetime(str(message.get("Date") or ""))
        sent: date | None = stamp.astimezone().date() if stamp.tzinfo else stamp.date()
    except (TypeError, ValueError):  # no Date header, or a malformed one
        sent = None
    return location, html, sent


def read_saved(path: Path) -> SavedPage:
    """The source URL, HTML and save date of a saved page. The date is the file's modification
    date, or for ``.mhtml`` the earlier of that and the file's ``Date:`` header. The URL is
    Chrome's own record (saved-from mark, Snapshot-Content-Location), else the page's
    canonical link or og:url. Either way, most of the page's own links must be on that
    site (a mark is only a comment anyone can write)."""
    size = path.stat().st_size
    if size > MAX_SAVED_BYTES:
        limit = MAX_SAVED_BYTES / 1e6
        raise SavedPageError(f"larger than {limit:g} MB ({size / 1e6:.1f} MB); not read")
    data = path.read_bytes()
    saved_on = datetime.fromtimestamp(path.stat().st_mtime).date()
    if path.suffix.lower() == ".mhtml":
        url, html, sent = _mhtml(data)
        saved_on = min(saved_on, sent) if sent is not None else saved_on
    else:
        html = data.decode("utf-8", errors="replace")
        url = _saved_from(html)
    url = url or _declared_url(html)
    if url is None:
        raise SavedPageError("no source URL (no saved-from mark, canonical link or og:url)")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SavedPageError(f"source URL {url!r} is not an http(s) page")
    if not _links_agree(html, parts.hostname):
        raise SavedPageError(
            f"most of the page's links are not on {parts.hostname}, so it may not be a copy "
            "of that page"
        )
    return SavedPage(urlunsplit(parts._replace(fragment="")), html, saved_on)


# "1-25 of 312", "Showing 26 to 50 of 1,204 results", "Page 2 of 7": how a list says it goes on
_RANGE = re.compile(
    r"\b(\d{1,6})\s?(?:-|\u2013|\u2014|to)\s?(\d{1,6}) of (?:about |over )?(\d{1,3}(?:,\d{3})+|\d{1,7})\b",
    re.IGNORECASE,
)
_PAGE_OF = re.compile(r"\bpage (\d{1,4}) of (\d{1,4})\b", re.IGNORECASE)
MAX_TEXT_SCAN = 2_000_000


def part_of(html: str) -> tuple[int, int] | None:
    """(page, pages) when a saved list says it is one page of several, else None. Only what the
    page itself prints counts; a count that makes no sense (26 to 25, page 9 of 7) is ignored."""
    body = LexborHTMLParser(html).body
    text = " ".join((body.text(separator=" ") if body else "")[:MAX_TEXT_SCAN].split())
    for m in _PAGE_OF.finditer(text):
        page, pages = int(m[1]), int(m[2])
        if 1 <= page <= pages and pages > 1:
            return page, pages
    for m in _RANGE.finditer(text):
        first, last, total = int(m[1]), int(m[2]), int(m[3].replace(",", ""))
        if 1 <= first <= last < total:  # the last page is a short one: its size says nothing
            size = last - first + 1
            return (first - 1) // size + 1, -(-total // size)
    return None


@dataclass(frozen=True)
class IngestSummary:
    """``ingested``: {file, url, source, saved_on, and ``page``/``pages`` when the saved list says
    it is one page of several}; ``skipped``: {file, reason}; ``remaining``: the URLs still queued
    for ``atelier unblock``."""

    ingested: list[dict[str, Any]]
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
    """Store every usable saved page of ``directory`` and clear the queue items its stored
    copies stand for. A file already stored unchanged is skipped as "already ingested"; a
    copy older than the one stored for the same URL is skipped too, unless that one is dated
    after today. Files dated after today, saved more than ``STORED_DAYS`` days ago, or
    symlinked are skipped; saved copies that are no longer fresh are dropped from the store."""
    loaded = load_pages(pages_path)
    stored = prune_saved(loaded, today)
    ingested: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    covered: set[str] = set()  # configured URLs a fresh stored copy stands for
    files = sorted(p for p in directory.iterdir() if p.suffix.lower() in SUFFIXES)
    for path in files:
        if path.is_symlink() or not path.is_file():
            if path.is_symlink():
                skipped.append(_skip(path, "a symbolic link; not followed"))
            continue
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
        source, configured = match
        if page.saved_on > today:
            skipped.append(_skip(path, f"dated {page.saved_on}, after today; check the clock"))
            continue
        if (today - page.saved_on).days > STORED_DAYS:
            skipped.append(
                _skip(path, f"saved on {page.saved_on}, more than {STORED_DAYS} days ago")
            )
            continue
        new = StoredPage(page.saved_on, page.html, SAVED, source.name, configured)
        old = stored.get(page.url)
        if old == new:
            skipped.append(_skip(path, "already ingested"))
        elif old is not None and page.saved_on < old.fetched <= today:
            skipped.append(_skip(path, f"a newer copy of {page.url} is stored ({old.fetched})"))
        else:
            stored[page.url] = new
            part = part_of(page.html)
            ingested.append(
                {
                    "file": path.name,
                    "url": page.url,
                    "source": source.name,
                    "saved_on": page.saved_on.isoformat(),
                    **({"page": part[0], "pages": part[1]} if part else {}),
                }
            )
        kept = stored[page.url]
        if kept.origin == SAVED and fresh(kept, today):
            covered.add(kept.page or source.url)
    if ingested or stored != loaded:
        save_pages(pages_path, stored)
    queue = load_queue(queue_path, queue_urls(sources))
    left = [e for e in queue if e.url not in covered]
    if len(left) != len(queue):
        save_queue(queue_path, left)
    return IngestSummary(ingested, skipped, [e.url for e in left])
