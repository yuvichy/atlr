"""Listserv inbox: emails the user saved (``.eml``) or pasted into chat (``.txt``).

Login-only sources are handled without any browser automation: Handshake stays a manual,
gated source (``collect_public`` reports it as skipped), and listserv emails are dropped into
``local/inbox/`` (gitignored). This module only reads them; extracting opportunities is the AI
step's job, fed through ``inbox_source``.

Privacy: message text stays on this machine. Nothing here logs or reports a message body;
``errors`` entries name the file and the problem only. ``inbox_source`` uses a content-hash
pseudo-URL instead of the file path so the user's home directory never reaches the site.

Seen tracking: ``local/inbox/.seen.json`` holds the SHA-256 of each processed message's
whitespace-normalized text. ``read_inbox`` never marks anything seen; the caller runs
``mark_seen`` only after extraction succeeded, so a failed run retries the message.
"""

import email
import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from email import policy
from email.message import MIMEPart
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

from atelier.collectors.fetch import page_text
from atelier.collectors.public import Source
from atelier.models import OppType

DEFAULT_INBOX = Path(__file__).resolve().parents[3] / "local" / "inbox"
SEEN_FILE = ".seen.json"
SUFFIXES = (".eml", ".txt")
MAX_TEXT_CHARS = 200_000  # characters of body text kept per message
MAX_FILE_BYTES = 25_000_000  # larger files (huge attachments) are skipped unread
_STUB_RATIO = 0.2  # plain alternative shorter than this share of the HTML text is a stub
_HEADER = re.compile(r"(subject|from|date|to|cc|sent)\s*:\s*(.*)", re.IGNORECASE)
# Forward and reply markers (privacy: a forward is labelled by its inner sender, and in a reply
# thread the quoted sender may be the user, so those fall back to plain "listserv").
# Subject rules are searched anywhere in a subject, so leading list tags ("[ugrad-list] Re:")
# and Thunderbird's "[Fwd: ...]" are covered. Reply prefixes: English "Re", German "AW",
# Scandinavian "SV", Dutch "Antw", Italian "RIF" and "R", Chinese "回复" (deliberately small).
_FWD_SUBJECT = re.compile(r"\bfwd?\s*:", re.IGNORECASE)
_RE_SUBJECT = re.compile(
    r"(?<![^\s:\[\]()])(?:re|aw|sv|antw|rif|r)\s*:|回复\s*[:：]", re.IGNORECASE
)
_QUOTED_SUBJECT = re.compile(r"^[ \t>]*\*?subject:\*?[ \t]*(.*)$", re.IGNORECASE | re.MULTILINE)
_RE_LINE = re.compile(r"^[ \t>]*re[ \t]*:", re.IGNORECASE | re.MULTILINE)
_FWD_BODY = re.compile(
    r"-{2,}\s*forwarded message\s*-{2,}|^[ \t>]*begin forwarded message:|-{2,}\s*original message\s*-{2,}",
    re.IGNORECASE | re.MULTILINE,
)
_INLINE_FROM = re.compile(r"^[ \t>]*\*?From:\*?[ \t]*(\S[^\n]*)$", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class InboxMessage:
    path: Path
    subject: str
    sender: str
    date: date | None
    text: str
    forwarded: bool = False
    forwarded_from: str | None = None  # display name only (never an address)

    @property
    def content_hash(self) -> str:
        return content_hash(self.text)


def content_hash(text: str) -> str:
    """SHA-256 of the text with whitespace runs collapsed (re-saving or re-pasting the same
    email with different line breaks gives the same hash)."""
    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()


def inbox_source(msg: InboxMessage) -> Source:
    """The ``Source`` an inbox message is extracted under.

    ``kind`` is POSITION because listserv announcements are mostly RA, internship and
    fellowship postings; the extraction step still assigns each item its own type. ``url`` is
    an ``inbox:<hash>`` pseudo-URL (stable per message, no local path); it is not fetchable.

    ``name`` is copied into published records, so it carries only a display name
    (``"listserv: <display name>"``) or the fixed ``"listserv"``; never an address. A forwarded
    message (an rfc822 part, or a "Fwd:"/"FW:" subject) is labelled by the forwarded sender's
    display name, or plain ``"listserv"`` when that is unknown: its outer From is the user, so
    it is never used. The full sender stays on ``msg``.
    """
    display = msg.forwarded_from if msg.forwarded else _display_name(msg.sender)
    return Source(
        name=f"listserv: {display}" if display else "listserv",
        url=f"inbox:{msg.content_hash[:16]}",
        kind=OppType.POSITION,
        gated=False,
        selector_hint=None,
        automation="auto",
    )


def read_inbox(
    inbox_dir: Path, *, errors: list[str], include_seen: bool = False
) -> list[InboxMessage]:
    """Messages in ``inbox_dir`` (``.eml`` and ``.txt``, by file name), skipping ones already
    marked seen unless ``include_seen``, and returning each distinct text once.

    A missing directory gives [] (it is not created). Unreadable, malformed, empty or oversized
    files are appended to ``errors`` and skipped; over-long text is truncated with a note.
    """
    if not inbox_dir.is_dir():
        return []
    seen = set() if include_seen else _load_seen(inbox_dir, errors)
    messages: list[InboxMessage] = []
    for path in sorted(inbox_dir.iterdir()):
        if path.name.startswith(".") or path.suffix.lower() not in SUFFIXES:
            continue
        msg = _read_file(path, errors)
        if msg is None or msg.content_hash in seen:
            continue
        seen.add(msg.content_hash)
        messages.append(msg)
    return messages


def mark_seen(inbox_dir: Path, msgs: Iterable[InboxMessage]) -> None:
    """Record ``msgs`` as processed (union with what is already recorded). Creates the inbox
    directory if it is missing."""
    hashes = {m.content_hash for m in msgs}
    if not hashes:
        return
    inbox_dir.mkdir(parents=True, exist_ok=True)
    # A corrupt or malformed seen file contributes nothing and is overwritten here.
    hashes |= _load_seen(inbox_dir, [])
    target = inbox_dir / SEEN_FILE
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(hashes), indent=0), encoding="utf-8")
    tmp.replace(target)


def _load_seen(inbox_dir: Path, errors: list[str]) -> set[str]:
    path = inbox_dir / SEEN_FILE
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, list) or not all(isinstance(h, str) for h in data):
        errors.append(f"{SEEN_FILE}: unreadable or malformed; treating every message as new")
        return set()
    return set(data)


def _read_file(path: Path, errors: list[str]) -> InboxMessage | None:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            errors.append(f"{path.name}: too large (over {MAX_FILE_BYTES} bytes); skipped")
            return None
        raw = path.read_bytes()
    except OSError as exc:
        errors.append(f"{path.name}: unreadable ({type(exc).__name__}); skipped")
        return None
    parse = _parse_eml if path.suffix.lower() == ".eml" else _parse_txt
    try:
        subject, sender, sent, text, inner = parse(raw)
    except Exception as exc:  # noqa: BLE001 - one bad file must never stop the run
        errors.append(f"{path.name}: malformed ({type(exc).__name__}); skipped")
        return None
    text = text.strip()
    if not text:
        errors.append(f"{path.name}: no text body; skipped")
        return None
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
        errors.append(f"{path.name}: text truncated to {MAX_TEXT_CHARS} characters")
    forwarded = inner is not None or _is_forward(subject, text)
    if forwarded and inner is None:
        inner = _inline_forward_from(text)
    if forwarded and (_is_reply(subject, text) or _same_address(inner or "", sender)):
        inner = None  # a reply thread or a self-forward may name the user
    return InboxMessage(path, subject, sender, sent, text, forwarded, _display_name(inner or ""))


def _display_name(sender: str) -> str | None:
    """The display name of a From value with whitespace collapsed, or None when there is none
    or it contains an address. A bare name with no address gives None (it could be anyone,
    including the user)."""
    display = " ".join(parseaddr(sender)[0].split())
    return display if display and "@" not in display else None


def _inline_forward_from(text: str) -> str | None:
    """The quoted ``From:`` line of an inline forward ("---- Forwarded message ----"), or None
    when there is not exactly one (a quoted reply thread may name the user)."""
    found = _INLINE_FROM.findall(text)
    return found[0].strip() if len(found) == 1 else None


def _quoted_subjects(text: str) -> list[str]:
    return [m.strip() for m in _QUOTED_SUBJECT.findall(text)]


def _is_forward(subject: str, text: str) -> bool:
    """A forward marker in the subject or a quoted subject, or an inline-forward body marker
    ("---------- Forwarded message ---------", "Begin forwarded message:",
    "-----Original Message-----")."""
    subjects = [subject, *_quoted_subjects(text)]
    return any(_FWD_SUBJECT.search(s) for s in subjects) or bool(_FWD_BODY.search(text))


def _is_reply(subject: str, text: str) -> bool:
    """A reply prefix in the subject or in any quoted ``Subject:`` value, or a body line that
    starts with ``Re:``."""
    subjects = [subject, *_quoted_subjects(text)]
    return any(_RE_SUBJECT.search(s) for s in subjects) or bool(_RE_LINE.search(text))


def _same_address(inner: str, outer: str) -> bool:
    """True when the forwarded sender's address is the outer sender's (a self-forward)."""
    a, b = parseaddr(inner)[1].lower(), parseaddr(outer)[1].lower()
    return bool(a) and a == b


_Parsed = tuple[str, str, date | None, str, str | None]


def _parse_eml(raw: bytes) -> _Parsed:
    """Subject, sender, date, body text and, for a message with a forwarded rfc822 part, the
    inner message's From ("" when it has none); None when nothing is attached as rfc822."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    subject = " ".join(str(msg.get("Subject", "")).split()) or "(no subject)"
    sender = " ".join(str(msg.get("From", "")).split()) or "unknown"
    inner: str | None = None
    for part in msg.walk():
        if part.get_content_type() == "message/rfc822":
            payload = part.get_payload()
            first = payload[0] if isinstance(payload, list) and payload else None
            inner = str(first.get("From", "")) if isinstance(first, MIMEPart) else ""
            break
    return subject, sender, _parse_date(str(msg.get("Date", ""))), _body_text(msg), inner


def _body_text(part: MIMEPart) -> str:
    """Readable text of a MIME tree.

    * multipart/alternative: one representation. Plain is preferred unless it is blank or
      under ``_STUB_RATIO`` of the rich (HTML) text's length ("view this in a browser").
    * other multiparts (mixed, related, ...): every non-attachment body part, in order, so an
      HTML body followed by a plain listserv footer keeps both.
    * message/rfc822 (a forwarded email, inline or attached): its body, parsed recursively.
    * text/plain, text/html (through ``page_text``); anything else contributes nothing.
    """
    ctype = part.get_content_type()
    if ctype == "message/rfc822":
        inner = part.get_payload()
        first = inner[0] if isinstance(inner, list) and inner else None
        return _body_text(first) if isinstance(first, MIMEPart) else ""
    if ctype == "multipart/alternative":
        children = [c for c in part.iter_parts() if not c.is_attachment()]
        plain = next((c for c in children if c.get_content_type() == "text/plain"), None)
        rich = [c for c in children if c is not plain]
        plain_text = _body_text(plain).strip() if plain is not None else ""
        rich_text = _body_text(rich[-1]).strip() if rich else ""
        if plain_text and len(plain_text) >= _STUB_RATIO * len(rich_text):
            return plain_text
        return rich_text or plain_text
    if part.is_multipart():
        texts = (
            _body_text(c)
            for c in part.iter_parts()
            if c.get_content_type() == "message/rfc822" or not c.is_attachment()
        )
        return "\n\n".join(t for t in (t.strip() for t in texts) if t)
    if ctype == "text/plain":
        return _part_text(part)
    if ctype == "text/html":
        return page_text(_part_text(part))
    return ""


def _part_text(part: MIMEPart) -> str:
    """Decoded text of a part; unknown or lying charsets fall back to UTF-8 with replacement."""
    try:
        return str(part.get_content())
    except (LookupError, UnicodeError):
        payload = part.get_payload(decode=True)
        return payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else ""


def _parse_txt(raw: bytes) -> _Parsed:
    """A pasted email: an optional leading ``Subject:`` / ``From:`` / ``Date:`` block (``To``,
    ``Cc`` and ``Sent`` are tolerated), a blank line, then the body.

    The block counts only if it ends at a blank line or the end of the file; otherwise the
    lines are body text that merely look like headers ("Date: Thursday ...\\nTime: 4pm")."""
    lines = raw.decode("utf-8-sig", errors="replace").splitlines()
    headers: dict[str, str] = {}
    i = 0
    while i < len(lines) and (match := _HEADER.fullmatch(lines[i].strip())):
        key = match.group(1).lower()
        headers.setdefault("date" if key == "sent" else key, match.group(2).strip())
        i += 1
    if i < len(lines) and lines[i].strip():
        headers, i = {}, 0  # not a header block: keep every line as body
    elif headers and i < len(lines):
        i += 1  # skip the blank separator
    subject = headers.get("subject") or "(pasted email)"
    sender = headers.get("from") or "unknown"
    return subject, sender, _parse_date(headers.get("date", "")), "\n".join(lines[i:]), None


def _parse_date(value: str) -> date | None:
    value = value.strip()
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).date()
    except (TypeError, ValueError):
        pass
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None
