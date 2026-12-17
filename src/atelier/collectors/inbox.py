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
from email.utils import parsedate_to_datetime
from pathlib import Path

from atelier.collectors.fetch import page_text
from atelier.collectors.public import Source
from atelier.models import OppType

DEFAULT_INBOX = Path(__file__).resolve().parents[3] / "local" / "inbox"
SEEN_FILE = ".seen.json"
SUFFIXES = (".eml", ".txt")
MAX_TEXT_CHARS = 200_000  # characters of body text kept per message
MAX_FILE_BYTES = 25_000_000  # larger files (huge attachments) are skipped unread
_HEADER = re.compile(r"(subject|from|date|to|cc|sent)\s*:\s*(.*)", re.IGNORECASE)


@dataclass(frozen=True)
class InboxMessage:
    path: Path
    subject: str
    sender: str
    date: date | None
    text: str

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
    """
    return Source(
        name=f"listserv: {msg.sender}",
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
    """Record ``msgs`` as processed (union with what is already recorded)."""
    hashes = {m.content_hash for m in msgs}
    if not hashes:
        return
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
        subject, sender, sent, text = parse(raw)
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
    return InboxMessage(path, subject, sender, sent, text)


def _parse_eml(raw: bytes) -> tuple[str, str, date | None, str]:
    msg = email.message_from_bytes(raw, policy=policy.default)
    subject = " ".join(str(msg.get("Subject", "")).split()) or "(no subject)"
    sender = " ".join(str(msg.get("From", "")).split()) or "unknown"
    plain = msg.get_body(preferencelist=("plain",))
    text = _part_text(plain).strip() if plain is not None else ""
    if not text:
        html = msg.get_body(preferencelist=("html",))
        if html is not None:
            text = page_text(_part_text(html))
    return subject, sender, _parse_date(str(msg.get("Date", ""))), text


def _part_text(part: MIMEPart) -> str:
    """Decoded text of a part; unknown or lying charsets fall back to UTF-8 with replacement."""
    try:
        return str(part.get_content())
    except (LookupError, UnicodeError):
        payload = part.get_payload(decode=True)
        return payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else ""


def _parse_txt(raw: bytes) -> tuple[str, str, date | None, str]:
    """A pasted email: an optional leading ``Subject:`` / ``From:`` / ``Date:`` block (``To``,
    ``Cc`` and ``Sent`` are tolerated), a blank line, then the body."""
    lines = raw.decode("utf-8-sig", errors="replace").splitlines()
    headers: dict[str, str] = {}
    i = 0
    while i < len(lines) and (match := _HEADER.fullmatch(lines[i].strip())):
        key = match.group(1).lower()
        headers.setdefault("date" if key == "sent" else key, match.group(2).strip())
        i += 1
    if headers and i < len(lines) and not lines[i].strip():
        i += 1
    subject = headers.get("subject") or "(pasted email)"
    sender = headers.get("from") or "unknown"
    return subject, sender, _parse_date(headers.get("date", "")), "\n".join(lines[i:])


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
