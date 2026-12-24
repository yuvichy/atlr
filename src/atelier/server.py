"""Local server for the site: static files plus the ``/api/state`` tracking store.

``atelier serve`` binds 127.0.0.1 only. The page switches to server mode when it is loaded
from ``http://127.0.0.1`` or ``http://localhost`` (see ``site/app.js``); it then keeps your
tracking (statuses, stars, dates, notes, your own entries and your lenses) in
``local/tracking.json`` instead of only in the browser.

Security:

* Loopback only: the socket is bound to 127.0.0.1, never 0.0.0.0.
* DNS-rebinding guard: every request must carry ``Host: 127.0.0.1:<port>`` or
  ``localhost:<port>``; anything else gets 403.
* Same origin only: no CORS headers are ever sent (a cross-origin PUT fails its preflight), an
  ``Origin`` header on a PUT must be our own origin, and a PUT must be ``application/json``.
* Only an allowlist of site files is served (no directory listing, no path walking).
* Bodies over ``MAX_BODY`` are refused before they are read; bodies must be strict JSON (no
  NaN, no duplicate keys) and pass the same v2 validation as the page's import.
* Writes are atomic (temp file, fsync, rename), keep rotating backups (``keep_recent`` newest
  plus the newest of each of the last ``keep_days`` days), and never overwrite a file that
  cannot be read: it is moved aside to ``tracking.json.corrupt-<date>`` first and a notice is
  logged (``atelier run`` also lists such files as a site warning).
* Request logs carry the request line only, never a body.

``GET /api/kit?name=<file>`` (v8) returns one application kit from ``local/applications`` as
the To do page's panel shows it (see ``atelier.kits``): one plain ``.md`` name, no path.
``GET /api/kits`` lists them all as typed blocks for the To do page's Apply list (see
``atelier.apply_kits``). ``GET /api/apply`` (P17) returns what each application asks for, for
the page's "copy for Docs" (``atelier.apply_details``; 404 without a writing folder).

Two more routes (v7): ``GET /api/status`` returns ``local/status.json`` as the Status tab shows
it (see ``atelier.status``), read on every request. ``GET /api/inbox`` lists the screenshots
waiting to be read and hands out the per-process upload token; ``POST /api/inbox`` stores one
uploaded file in ``local/inbox`` (see ``atelier.inbox``) and is stricter than the PUT: the
Origin header must be present and ours, ``Sec-Fetch-Site`` (when sent) must be same-origin, the
token must match (constant-time), the body must be ``application/octet-stream`` with the name
in ``X-Atelier-Filename``, and bodies over ``MAX_UPLOAD`` are refused unread.

Smart filters (docs/smart-filters-api.md): ``GET /api/smart_filters`` returns the per-process
expand token, the cached expansions and the limits; ``POST /api/expand`` takes
``{"interest": "..."}`` and returns ``{interest, terms, cached, source, note}``. The POST has
the inbox's checks (Origin present and ours, Sec-Fetch-Site, constant-time token) plus
``application/json`` only and a ``MAX_EXPAND_BODY`` byte limit; one expansion runs at a time and
runner calls are rate-limited (both 429 with ``Retry-After``).

Search by meaning (``atelier.meaning_search``): ``POST /api/expand-search`` takes
``{"query": "..."}`` and returns ``{query, terms: [{term, weight}], cached, source, note}``,
under exactly the same checks, token and limits as ``POST /api/expand`` (404 without the
service).

The /api/state contract (Task 10e, revisions from the final review I4): GET returns 200 with
the v2 state, or 204 when there is none yet, and always an ``ETag`` naming the stored revision
(a hash of the file, so it survives restarts and notices edits by hand). PUT takes the full v2
state and must carry ``If-Match`` with the revision it was based on: no header is 428, a
revision that is no longer current is 412 (with the current ``ETag``; nothing is written), and
a save answers 204 with the new ``ETag``. So a second tab, or the same page opened as
``localhost`` and as ``127.0.0.1`` (two separate browser storages), can never overwrite newer
tracking with an older copy: the page re-reads, merges and saves again.
"""

import contextlib
import hashlib
import hmac
import json
import re
import secrets
import shutil
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlsplit

from atelier.apply_details import listing_first_years, load_details
from atelier.apply_kits import list_kits
from atelier.calendar_feed import CALENDAR_PATH, build_calendar
from atelier.inbox import MAX_UPLOAD, Inbox, UnsupportedType, UploadError
from atelier.kits import KitError, load_kit
from atelier.marks import LEVELS
from atelier.me.areas import (
    MAX_BODY as WEIGHTS_MAX_BODY,
)
from atelier.me.areas import (
    InterestWeightsError,
    read_document,
    save_interest_weights,
)
from atelier.me.materials import MAX_BYTES as ME_MAX_UPLOAD
from atelier.me.materials import MaterialError, MissingMaterial, UnsupportedMaterial
from atelier.me.service import MeService
from atelier.refresh_health import REFRESH_FILE, summarize
from atelier.reminders import FILE_NAME as REMINDERS_FILE
from atelier.reminders import (
    LATE,
    PROGRAMS_FILE,
    ProgramList,
    closing,
    keep_setting,
    login_gone,
    own,
    read_settings,
    things,
)
from atelier.site import SCRIPTS
from atelier.smart_filters import MAX_INTEREST, MAX_TERM_CHARS, MAX_TERMS, Busy, RateLimited
from atelier.state import atomic_write_bytes, atomic_write_json, back_up_corrupt
from atelier.status import empty_status, load_status
from atelier.worth import TURNS
from atelier.writing import library, piece_text

if TYPE_CHECKING:  # pragma: no cover - types only
    from atelier.meaning_search import MeaningSearch
    from atelier.smart_filters import SmartFilters

DEFAULT_PORT = 8765
MAX_BODY = 5 * 1024 * 1024
STATE_VERSION = 2
LIMITS = {
    "id": 200,
    "note": 5000,
    "title": 300,
    "url": 2000,
    "items": 20000,
    "manual": 500,
    "moved": 16,
    "mine_why": 200,
}
APPS = ("planning", "applied", "interview", "decision")
KINDS = ("person", "position", "funding", "event", "other")
BAD_KEYS = frozenset({"__proto__", "constructor", "prototype"})
RECORD_KEYS = frozenset(
    {
        "level",
        "app",
        "nfm",
        "nfm_at",
        "note",
        "dates",
        "follow",
        "star",
        "star_at",
        "done",
        "done_at",
        "due",
        "moved_from",
        "same",
        "mine",
        "mine_fit",
        "mine_why",
        "mine_at",
        "worth",
        "worth_at",
        "series",
    }
)
_EVENT = re.compile(r"[0-9a-f]{16}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
# Your own email ("out") and to-do ("app") statuses, added after the built-in ones: a short
# lower-case name (letters, digits, spaces, hyphens, apostrophes), at most STATUS_MAX of each kind.
STATUS_KINDS = ("out", "app")
STATUS_MAX = 6
_STATUS_NAME = re.compile(r"[a-z0-9][a-z0-9 '\-]{0,23}")
MANUAL_KEYS = frozenset({"id", "title", "kind", "url", "added"})
STATE_KEYS = frozenset(
    {"version", "items", "manual", "lenses", "fit", "stories", "statuses", "order", "learned"}
)
# Your own order on Research (site/order.js): how many lists, moves, and labs before a moved one.
ORDER_LIMITS = {"lists": 1000, "moves": 4000, "after": 5}
MOVE_KEYS = frozenset({"after", "at"})
# What you say about what was learned from your marks (site/learned.js): entries, characters of one text.
LEARNED_LIMITS = {"entries": 500, "text": 200}
FIT_KEYS = frozenset({"interests", "exclude"})
STORY_KEYS = frozenset({"id", "title", "text", "added"})
YOU_LIMITS = {
    "stories": 200,
    "title": 120,
    "text": 20000,
    "exclude": 40,
    "term": 60,
    "total": 1500000,
}
LENS_KEYS = frozenset({"id", "name", "topics", "interest"})
LENS_LIMITS = {"lenses": 30, "name": 40, "topics": 40, "topic": 60}
_ISO = re.compile(
    r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:?(?P<off_min>\d{2}))?)?"
)

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
    **{f"/{name}": (name, "text/javascript; charset=utf-8") for name in SCRIPTS},
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/data.js": ("data.js", "text/javascript; charset=utf-8"),
    "/data.json": ("data.json", "application/json; charset=utf-8"),
}
API_STATE = "/api/state"
API_STATUS = "/api/status"


def local_now() -> datetime:
    """The clock for the refresh health line (tests replace it)."""
    return datetime.now().astimezone()


API_INBOX = "/api/inbox"
API_KIT = "/api/kit"
API_KITS = "/api/kits"
API_APPLY = "/api/apply"
API_WRITING = "/api/writing"
API_EXPAND = "/api/expand"
API_EXPAND_SEARCH = "/api/expand-search"
API_SMART = "/api/smart_filters"
API_ME = "/api/me"
API_WEIGHTS = "/api/interest-weights"
API_REMINDERS = "/api/reminders"
ME_MATERIALS = "/api/me/materials"
ME_MAX_BODY = 64 * 1024
CALENDAR = CALENDAR_PATH
MAX_EXPAND_BODY = 1024
EXPAND_BODY_DEADLINE = 10.0  # seconds for the small JSON body
BUSY_RETRY = 5  # seconds the page waits after a 429 for an expansion already running
_URI_COMPONENT = re.compile(r"(?:[A-Za-z0-9\-_.!~*'()]|%[0-9A-Fa-f]{2}){1,3000}")
# A Content-Length the server will read: ASCII digits only (str.isdigit also takes "²", and
# int() refuses more than 4300 digits), at most 9 of them; anything else is a 411.
_LENGTH = re.compile(r"[0-9]{1,9}")
UPLOAD_DEADLINE = 120.0  # seconds for a whole upload body, however slowly it trickles in


def content_length(text: str | None) -> int | None:
    return int(text) if text is not None and _LENGTH.fullmatch(text) else None


CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


# ---- validation (mirrors validateState in site/app.js) ---------------------------------------


def _js_len(text: str) -> int:
    """Length in UTF-16 code units, as the browser counts it."""
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def _key(value: object, what: str) -> str:
    if not isinstance(value, str) or not value or _js_len(value) > LIMITS["id"]:
        raise ValueError(f"bad {what}")
    if value in BAD_KEYS:
        raise ValueError(f"forbidden key {value!r}")
    return value


def _text(value: object, limit: int, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{what} is not text")  # noqa: TRY004
    if _js_len(value) > limit:
        raise ValueError(f"{what} is too long")
    return value


def _iso(value: object, what: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f"{what} is not a date")  # noqa: TRY004
    match = _ISO.fullmatch(value)
    # offset minutes 60+ are refused like the page does (Python would roll them over)
    if not match or int(match.group("off_min") or 0) > 59:
        raise ValueError(f"{what} is not a date")
    try:
        if "T" in value:
            datetime.fromisoformat(value)
        else:
            date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{what} is not a date") from None


def _day(value: object, what: str) -> None:
    """A strict calendar day, YYYY-MM-DD (the page's checkDay)."""
    if not isinstance(value, str) or not _DAY.fullmatch(value):
        raise ValueError(f"{what} is not a day")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{what} is not a day") from None


def _only(obj: dict[str, Any], allowed: frozenset[str], what: str) -> None:
    for key in obj:
        if key not in allowed:
            raise ValueError(f"unknown field {key!r} in {what}")


def _statuses(raw: object) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The user's extra statuses ``{"out": [...], "app": [...]}`` (both optional), validated;
    returns the allowed email levels and to-do stages (built-in names first)."""
    if not isinstance(raw, dict):
        raise ValueError("statuses must be an object")  # noqa: TRY004
    _only(raw, frozenset(STATUS_KINDS), "statuses")
    seen = set(LEVELS) | set(APPS) | BAD_KEYS
    extra: dict[str, list[str]] = {}
    for kind in STATUS_KINDS:
        names = raw.get(kind, [])
        if not isinstance(names, list) or len(names) > STATUS_MAX:
            raise ValueError(f"at most {STATUS_MAX} extra {kind} statuses")
        for name in names:
            if not isinstance(name, str) or not _STATUS_NAME.fullmatch(name):
                raise ValueError("a status is 1 to 24 characters: a-z, 0-9, spaces, - and '")
            if name in seen:
                raise ValueError(f"status {name!r} is already taken")
            seen.add(name)
        extra[kind] = names
    return LEVELS + tuple(extra["out"]), APPS + tuple(extra["app"])


def _record(
    raw: object,
    item_id: str,
    levels: tuple[str, ...] = LEVELS,
    apps: tuple[str, ...] = APPS,
) -> dict[str, Any]:
    """The record with unknown fields dropped (a newer build's field must not invalidate the
    whole state); forbidden keys and bad values of known fields still raise."""
    if not isinstance(raw, dict):
        raise ValueError(f"record for {item_id} is not an object")  # noqa: TRY004
    for key in raw:
        if key in BAD_KEYS:
            raise ValueError(f"forbidden key {key!r}")
    raw = {k: v for k, v in raw.items() if k in RECORD_KEYS}
    if "level" in raw and raw["level"] != "" and raw["level"] not in levels:
        raise ValueError("unknown status")
    if "app" in raw and raw["app"] != "" and raw["app"] not in apps:
        raise ValueError("unknown application status")
    if "nfm" in raw and not isinstance(raw["nfm"], bool):
        raise ValueError("not-for-me is not true/false")
    if raw.get("nfm_at") is not None:
        _iso(raw["nfm_at"], "date")
    if "star" in raw and not isinstance(raw["star"], bool):
        raise ValueError("star is not true/false")
    if raw.get("star_at") is not None:
        _iso(raw["star_at"], "date")
    if "note" in raw:
        _text(raw["note"], LIMITS["note"], "note")
    if "mine" in raw and (
        isinstance(raw["mine"], bool)
        or not isinstance(raw["mine"], int)
        or not 0 <= raw["mine"] <= 3
    ):
        raise ValueError("your rating is not 0 to 3")
    # v9: your rating is on the fit's 1 to 5 scale; ``mine`` (0 to 3) is what older pages saved
    if "mine_fit" in raw and (
        isinstance(raw["mine_fit"], bool)
        or not isinstance(raw["mine_fit"], int)
        or not 1 <= raw["mine_fit"] <= 5
    ):
        raise ValueError("your rating is not 1 to 5")
    if "mine_why" in raw:
        _text(raw["mine_why"], LIMITS["mine_why"], "rating reason")
    if raw.get("mine_at") is not None:
        _iso(raw["mine_at"], "date")
    # your own turn of a verdict (``atelier.worth``): it wins over every rule; "" takes it back
    if "worth" in raw and raw["worth"] not in ("", *TURNS):
        raise ValueError("worth is not show or hide")
    if raw.get("worth_at") is not None:
        _iso(raw["worth_at"], "date")
    # the event that a marked date belongs to (``atelier.series``): the mark outlives that date
    if "series" in raw and not (isinstance(raw["series"], str) and _EVENT.fullmatch(raw["series"])):
        raise ValueError("series is not an event's id")
    if "follow" in raw and raw["follow"] not in ("", "off"):
        _day(raw["follow"], "follow-up")
    if "done" in raw and not isinstance(raw["done"], bool):
        raise ValueError("done is not true/false")
    if raw.get("done_at") is not None:
        _iso(raw["done_at"], "date")
    if "due" in raw and raw["due"] != "":
        _day(raw["due"], "target date")
    if "moved_from" in raw:
        moved = raw["moved_from"]
        if not isinstance(moved, list) or len(moved) > LIMITS["moved"]:
            raise ValueError("moved_from is not a short list")
        for old in moved:
            _key(old, "moved_from id")
    if "same" in raw:
        # Re-QA (DESIGN 50): the rows you said are one person (People's =, this row's
        # own id with them), for the dedupe
        same = raw["same"]
        if not isinstance(same, list) or len(same) > LIMITS["moved"]:
            raise ValueError("same is not a short list")
        for other in same:
            _key(other, "same id")
    if "dates" in raw:
        dates = raw["dates"]
        if not isinstance(dates, dict):
            raise ValueError("dates are not an object")
        for key, value in dates.items():
            if key not in levels and key not in apps:
                raise ValueError(f"unknown date {key!r}")
            _iso(value, "date")
    return raw


def _entry_url(url: str) -> None:
    """safeUrl in site/app.js: an entry link is empty, or an http/https link with a host, or
    a mailto link with an address. Anything else (javascript:, inbox:, plain text) is refused."""
    raw = url.strip()
    if not raw:
        return
    parts = urlsplit(raw)
    ok = (parts.scheme in ("http", "https") and parts.netloc) or (
        parts.scheme == "mailto" and parts.path
    )
    if not ok:
        raise ValueError("entry url must be an http, https or mailto link")


def _manual(raw: object) -> str:
    if not isinstance(raw, dict):
        raise ValueError("entry is not an object")  # noqa: TRY004
    _only(raw, MANUAL_KEYS, "entry")
    entry_id = _key(raw.get("id"), "entry id")
    if not entry_id.startswith("manual:"):
        raise ValueError("entry id must start with manual:")
    if not _text(raw.get("title"), LIMITS["title"], "entry title").strip():
        raise ValueError("entry has no title")
    if raw.get("kind") not in KINDS:
        raise ValueError("unknown entry kind")
    _entry_url(_text(raw.get("url", ""), LIMITS["url"], "entry url"))
    _iso(raw.get("added"), "entry date")
    return entry_id


def _lenses(raw: object) -> None:
    """The page's lenses (validateLenses in site/app.js): a short list of {id, name, topics}
    with unique ids, a non-blank name and short text topics. A smart filter also carries
    ``interest`` (short text, what the user typed); its ``topics`` are the expanded terms."""
    if not isinstance(raw, list) or len(raw) > LENS_LIMITS["lenses"]:
        raise ValueError("lenses must be a short list")
    ids: set[str] = set()
    for lens in raw:
        if not isinstance(lens, dict):
            raise ValueError("lens is not an object")  # noqa: TRY004
        _only(lens, LENS_KEYS, "lens")
        lens_id = _key(lens.get("id"), "lens id")
        if lens_id in ids:
            raise ValueError("duplicate lens id")
        ids.add(lens_id)
        if not _text(lens.get("name"), LENS_LIMITS["name"], "lens name").strip():
            raise ValueError("lens has no name")
        topics = lens.get("topics")
        if not isinstance(topics, list) or len(topics) > LENS_LIMITS["topics"]:
            raise ValueError("lens topics must be a short list")
        for topic in topics:
            _text(topic, LENS_LIMITS["topic"], "topic")
        if "interest" in lens:
            _text(lens["interest"], LENS_LIMITS["topic"], "lens interest")


def _fit(raw: object) -> None:
    """The You page's edits (validateFit in site/app.js): interests (lens-shaped) and a short
    list of excluded terms."""
    if not isinstance(raw, dict):
        raise ValueError("fit must be an object")  # noqa: TRY004
    _only(raw, FIT_KEYS, "fit")
    _lenses(raw.get("interests"))
    if any("interest" in lens for lens in raw["interests"]):
        raise ValueError("fit interests carry only id, name and topics")
    exclude = raw.get("exclude")
    if not isinstance(exclude, list) or len(exclude) > YOU_LIMITS["exclude"]:
        raise ValueError("exclusions must be a short list")
    for term in exclude:
        _text(term, YOU_LIMITS["term"], "exclusion")


def _stories(raw: object) -> None:
    """The story bank (validateStories in site/app.js): the user's own text, never generated."""
    if not isinstance(raw, list) or len(raw) > YOU_LIMITS["stories"]:
        raise ValueError("stories must be a list")
    ids: set[str] = set()
    total = 0
    for story in raw:
        if not isinstance(story, dict):
            raise ValueError("story is not an object")  # noqa: TRY004
        _only(story, STORY_KEYS, "story")
        story_id = _key(story.get("id"), "story id")
        if not story_id.startswith("story:") or story_id in ids:
            raise ValueError("bad story id")
        ids.add(story_id)
        if not _text(story.get("title"), YOU_LIMITS["title"], "story title").strip():
            raise ValueError("story has no title")
        total += _js_len(_text(story.get("text"), YOU_LIMITS["text"], "story text"))
        if total > YOU_LIMITS["total"]:
            raise ValueError("the stories are too long together")
        _iso(story.get("added"), "story date")


def _order(raw: object) -> None:
    """Your own order of the labs and headings (``check`` in site/order.js):
    ``{list: {id: {"after": [id, ...], "at": ISO}}}``."""
    if not isinstance(raw, dict):
        raise ValueError("order must be an object")  # noqa: TRY004
    if len(raw) > ORDER_LIMITS["lists"]:
        raise ValueError("too many ordered lists")
    count = 0
    for name, moves in raw.items():
        _key(name, "list name")
        if not isinstance(moves, dict):
            raise ValueError("the moves of a list must be an object")  # noqa: TRY004
        count += len(moves)
        for item_id, move in moves.items():
            _key(item_id, "moved id")
            if not isinstance(move, dict):
                raise ValueError("bad move")  # noqa: TRY004
            _only(move, MOVE_KEYS, "move")
            after = move.get("after")
            if not isinstance(after, list) or not 0 < len(after) <= ORDER_LIMITS["after"]:
                raise ValueError("a move stands after a short list")
            for before in after:
                _key(before, "id before a move")
            _iso(move.get("at"), "move date")
    if count > ORDER_LIMITS["moves"]:
        raise ValueError("too many moves")


def _learned(raw: object) -> None:
    """What you say about what was learned from your marks (``check`` in site/learned.js):
    ``{"run:<id>": {"at"}, "said:<id>": {"at", "was", "text"}}``."""
    if not isinstance(raw, dict):
        raise ValueError("learned must be an object")  # noqa: TRY004
    if len(raw) > LEARNED_LIMITS["entries"]:
        raise ValueError("too many words about what was learned")
    for key, entry in raw.items():
        _key(key, "learned id")
        said = key.startswith("said:")
        if not isinstance(entry, dict) or not (said or key.startswith("run:")):
            raise ValueError("bad entry about what was learned")
        _only(entry, frozenset({"at", "was", "text"} if said else {"at"}), "learned entry")
        _iso(entry.get("at"), "learned date")
        for part in ("was", "text") if said else ():
            _text(entry.get(part), LEARNED_LIMITS["text"], "statement")


# The parts of the state that say how labs are sorted. A window that was open before the update does not
# know them, and one that is damaged is left out alone.
_SORTING = {"order": _order, "learned": _learned}


def _sound(part: object, check: Callable[[str, Any], object]) -> dict[str, Any]:
    """The entries of ``part`` that ``check`` (key, value) does not refuse."""
    out = {}
    for key, value in part.items() if isinstance(part, dict) else ():
        with contextlib.suppress(ValueError):
            check(key, value)
            out[key] = value
    return out


def _without_bad_order(raw: Any) -> Any:
    """What was read from the file, without an ``order`` that does not validate, and without what does not
    in ``learned``: one bad word there does not take the others with it."""
    for name, check in _SORTING.items():
        if isinstance(raw, dict) and name in raw:
            try:
                check(raw[name])
            except ValueError:
                what = (
                    "your own order" if name == "order" else "what you said about the learned order"
                )
                print(f"atelier serve: {what} could not be read and is left out", file=sys.stderr)
                kept = _sound(raw[name], lambda key, value: _learned({key: value}))
                raw = {k: v for k, v in raw.items() if k != name}
                if name == "learned" and kept:
                    raw[name] = kept
    return raw


def validate_state(raw: object) -> dict[str, Any]:
    """Return a copy of ``raw`` if it is a valid v2 tracking state, with unknown record fields
    dropped; raise ValueError saying what is wrong otherwise (unknown top-level or entry keys,
    bad values, forbidden keys, over-long text)."""
    if not isinstance(raw, dict):
        raise ValueError("state must be an object")  # noqa: TRY004
    _only(raw, STATE_KEYS, "state")
    if raw.get("version") != STATE_VERSION or isinstance(raw.get("version"), bool):
        raise ValueError(f"not version {STATE_VERSION}")
    items = raw.get("items", {})
    manual = raw.get("manual", [])
    if not isinstance(items, dict):
        raise ValueError("items must be an object")  # noqa: TRY004
    if not isinstance(manual, list):
        raise ValueError("manual entries must be a list")  # noqa: TRY004
    if len(items) > LIMITS["items"]:
        raise ValueError("too many items")
    if len(manual) > LIMITS["manual"]:
        raise ValueError("too many entries")
    levels, apps = _statuses(raw["statuses"]) if "statuses" in raw else (LEVELS, APPS)
    clean_items = {
        item_id: _record(record, _key(item_id, "item id"), levels, apps)
        for item_id, record in items.items()
    }
    if "lenses" in raw:
        _lenses(raw["lenses"])
    if "fit" in raw:
        _fit(raw["fit"])
    if "stories" in raw:
        _stories(raw["stories"])
    for name, check in _SORTING.items():
        if name in raw:
            check(raw[name])
    seen: set[str] = set()
    for entry in manual:
        entry_id = _manual(entry)
        if entry_id in seen:
            raise ValueError("duplicate entry id")
        seen.add(entry_id)
    out = dict(raw)
    if "items" in raw:
        out["items"] = clean_items
    return out


def readable_state(path: Path) -> dict[str, Any]:
    """Your records, your own order and what you said about the learned one, for a reader that must not
    stop at a damaged part (``atelier.me.learn``): what does not validate is left out alone, record by
    record, move by move, word by word. No file is an empty state; ValueError for one that holds none."""
    raw = parse_json(path.read_bytes()) if path.exists() else {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name} is not a tracking file")  # noqa: TRY004

    def move_in(name: str) -> Callable[[str, Any], object]:
        return lambda key, value: _order({name: {key: value}})

    levels: tuple[str, ...] = LEVELS
    apps: tuple[str, ...] = APPS
    with contextlib.suppress(ValueError):
        levels, apps = _statuses(raw.get("statuses", {}))
    order = raw.get("order")
    lists = {
        name: _sound(moves, move_in(name))
        for name, moves in (order.items() if isinstance(order, dict) else ())
    }
    return {
        "items": _sound(
            raw.get("items"), lambda key, record: _record(record, _key(key, "id"), levels, apps)
        ),
        "order": {name: moves for name, moves in lists.items() if moves},
        "learned": _sound(raw.get("learned"), lambda key, value: _learned({key: value})),
    }


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def _no_constants(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def parse_json(body: bytes) -> object:
    """Strict JSON: UTF-8, no NaN/Infinity, no duplicate keys, bounded nesting."""
    try:
        return json.loads(
            body.decode("utf-8"),
            object_pairs_hook=_no_duplicates,
            parse_constant=_no_constants,
        )
    except RecursionError:
        raise ValueError("JSON nested too deeply") from None


# ---- the store --------------------------------------------------------------------------------


PIN_DROP = 0.2  # a save that removes more than this share of records pins a backup
EMPTY_REVISION = '"empty"'


class StaleRevision(Exception):
    """A write was based on a revision that is no longer the stored one."""

    def __init__(self, current: str) -> None:
        super().__init__(f"stale revision; current is {current}")
        self.current = current


def _matches(if_match: str, current: str) -> bool:
    """Whether an If-Match header value (one or more comma-separated ETags) names ``current``."""
    return current in (part.strip() for part in if_match.split(","))


def _size(state: dict[str, Any]) -> int:
    return len(state.get("items", {})) + len(state.get("manual", []))


def _drops_many(old: dict[str, Any], new: dict[str, Any]) -> bool:
    before, after = _size(old), _size(new)
    return before > 0 and (after == 0 or before - after > PIN_DROP * before)


def damage_note(path: Path) -> Path:
    """Where ``TrackingStore`` says that the tracking file at ``path`` could not be read."""
    return path.with_name(f"{path.stem}.damage{path.suffix}")


def damage_words(note: Path, now: datetime) -> str:
    """The note that ``TrackingStore`` left when the tracking file could not be read, in words."""
    try:
        said = json.loads(note.read_text(encoding="utf-8"))
        at, restored = datetime.fromisoformat(said["at"]), said["restored"]
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    if now.replace(tzinfo=None) - at.replace(tzinfo=None) > timedelta(days=DAMAGE_DAYS):
        return ""
    what = "went back to its last good copy" if restored else "has no copy of them"
    return (
        f"Your saved marks could not be read on {at:%b} {at.day}. atlr {what}; "
        "the damaged file is kept in local/."
    )


def corrupt_tracking_files(path: Path) -> list[Path]:
    """Files that an unreadable tracking file was moved aside to (newest name last)."""
    if not path.parent.is_dir():
        return []
    return sorted(path.parent.glob(f"{path.name}.corrupt-*"))


DAMAGE_DAYS = 7  # how long a damaged file is spoken of


class TrackingStore:
    """``local/tracking.json`` with atomic writes, rotating backups and corrupt-file guard. A copy of
    what was last read or written stands beside it (``tracking.last-good.json``): a file that cannot
    be read is moved aside and the copy takes its place, so no reader takes it for no marks at all."""

    def __init__(
        self,
        path: Path,
        *,
        backups: Path,
        clock: Callable[[], datetime] = datetime.now,
        keep_recent: int = 5,
        keep_days: int = 30,
    ) -> None:
        self.path = path
        self.backups = backups
        self.clock = clock
        self.keep_recent = keep_recent
        self.keep_days = keep_days
        self.last_good = path.with_name(f"{path.stem}.last-good{path.suffix}")
        self.note = damage_note(path)
        self.notices: list[str] = []
        self._kept = b""  # what ``last_good`` holds, as far as this process knows
        self._lock = threading.Lock()

    @staticmethod
    def _parse(data: bytes) -> dict[str, Any]:
        """A damaged ``order`` is left out alone: how labs are sorted must never hide what was
        starred or written."""
        return validate_state(_without_bad_order(parse_json(data)))

    def _keep(self, data: bytes) -> None:
        if data != self._kept:
            with contextlib.suppress(OSError):  # a full disk: the file itself is still good
                atomic_write_bytes(self.last_good, data)
                self._kept = data

    def _copy(self) -> bytes | None:
        """The last good copy, else the newest backup that can be read."""
        older = sorted(self.backups.glob("tracking-*.json"), key=lambda p: p.name, reverse=True)
        for path in (self.last_good, *older):
            with contextlib.suppress(OSError, ValueError):
                data = path.read_bytes()
                self._parse(data)
                return data
        return None

    def _load(self) -> dict[str, Any] | None:
        """The stored state, None when there is none. A file that cannot be read or does not
        validate is moved aside, and the last good copy takes its place; with no copy, ValueError
        naming the file moved aside."""
        if not self.path.exists():
            return None
        try:
            data = self.path.read_bytes()
            state = self._parse(data)
        except (OSError, ValueError):
            return self._recover()
        self._keep(data)
        return state

    def _recover(self) -> dict[str, Any]:
        before = len(self.notices)
        aside = back_up_corrupt(self.path, self.clock().date(), self.notices)
        copy = self._copy()
        note = {"at": self.clock().isoformat(), "kept": aside.name, "restored": copy is not None}
        atomic_write_json(self.note, note)
        print(f"atelier serve: {self.notices[before]}", file=sys.stderr)
        if copy is None:
            raise ValueError(self.notices[before])
        atomic_write_bytes(self.path, copy)
        return self._parse(copy)

    def known(self) -> dict[str, Any] | None:
        """The state for a reader that must not take a missing file for no marks at all (the
        calendar, the reminders): the last good copy stands in. The page fills the file again."""
        with self._lock:
            state = self._load()
            copy = self._copy() if state is None else None
            return self._parse(copy) if copy is not None else state

    def damage(self, now: datetime) -> str:
        """What happened to a file that could not be read, for a week; "" otherwise."""
        return damage_words(self.note, now)

    def _revision(self) -> str:
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return EMPTY_REVISION
        return f'"{hashlib.sha256(data).hexdigest()[:32]}"'

    def read(self) -> dict[str, Any] | None:
        with self._lock:
            return self._load()

    def read_with_revision(self) -> tuple[dict[str, Any] | None, str]:
        """The stored state (as ``read``) and its revision, read together."""
        with self._lock:
            state = self._load()
            return state, self._revision()

    def write(self, state: dict[str, Any], *, if_match: str | None = None) -> str:
        """Back up the current file (moved aside instead if unreadable), then write ``state``
        atomically and return the new revision. ``state`` must already be validated. With
        ``if_match``, the write happens only if it names the stored revision (checked under
        the same lock as the write); otherwise ``StaleRevision`` is raised and nothing
        changes. A ``state`` without ``order`` or ``learned`` comes from a window that has none or
        does not know it: the stored one stays (taking it back is an empty one)."""
        with self._lock:
            try:
                current = self._load()
            except ValueError:
                current = None
            if if_match is not None and not _matches(if_match, self._revision()):
                raise StaleRevision(self._revision())
            if current is not None:
                self._backup()
                if _drops_many(current, state):
                    self._pin()
                state = {**{k: current[k] for k in _SORTING if k in current}, **state}
            atomic_write_json(self.path, state)
            self._keep(self.path.read_bytes())
            return self._revision()

    def _target(self, prefix: str) -> Path:
        self.backups.mkdir(parents=True, exist_ok=True)
        stamp = self.clock().strftime("%Y%m%dT%H%M%S%f")
        target = self.backups / f"{prefix}-{stamp}.json"
        n = 0
        while target.exists():
            n += 1
            target = self.backups / f"{prefix}-{stamp}-{n}.json"
        return target

    def _backup(self) -> None:
        shutil.copyfile(self.path, self._target("tracking"))
        self._prune()

    def _pin(self) -> None:
        """A copy outside rotation: kept when a save empties the state or drops many records."""
        target = self._target("pinned")
        shutil.copyfile(self.path, target)
        print(f"atelier serve: a save removed many records; kept {target}", file=sys.stderr)

    def _prune(self) -> None:
        files = sorted(self.backups.glob("tracking-*.json"), key=lambda p: p.name, reverse=True)
        keep = set(files[: self.keep_recent])
        days: dict[str, Path] = {}
        for p in files:  # newest first: the first file seen for a day is its newest
            days.setdefault(p.name.split("-")[1][:8], p)
        keep.update(days[d] for d in sorted(days, reverse=True)[: self.keep_days])
        for p in files:
            if p not in keep:
                p.unlink()


def program_list(data_json: Path, store: TrackingStore) -> ProgramList:
    """The programs of the site data at ``data_json`` for the calendar and the reminders, with their
    last good copy beside the user's marks."""
    return ProgramList(data_json, store.path.with_name(PROGRAMS_FILE))


def feed_text(
    programs: ProgramList,
    store: TrackingStore,
    kits: Path | None = None,
    *,
    now: datetime | None = None,
) -> str:
    """The calendar feed for ``programs`` (none yet: no events), the stored tracking state and the
    applications in the folder ``kits``; OSError or ValueError when one cannot be read."""
    now = now or datetime.now(UTC)
    items, names, _ = programs.read()
    text, _ = build_calendar(
        items, store.known(), now=now, names=names, kits=list_kits(kits) if kits else ()
    )
    return text


# ---- HTTP ---------------------------------------------------------------------------------------


class AtelierServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        port: int,
        site_dir: Path,
        store: TrackingStore,
        *,
        status_path: Path | None = None,
        inbox: Inbox | None = None,
        kits_dir: Path | None = None,
        smart: "SmartFilters | None" = None,
        me: MeService | None = None,
        meaning: "MeaningSearch | None" = None,
        weights_path: Path | None = None,
        writing_dir: Path | None = None,
        clock: Callable[[], datetime] = lambda: local_now(),
        agents: Path | None = None,
    ) -> None:
        self.clock = clock
        self.agents = agents
        self.programs = program_list(site_dir / "data.json", store)
        self.writing_dir = writing_dir
        self.me = me
        self.weights_path = weights_path
        self.weights_token = secrets.token_urlsafe(32)
        self.site_dir = site_dir
        self.store = store
        self.status_path = status_path
        self.inbox = inbox
        self.kits_dir = kits_dir
        self.smart = smart
        self.meaning = meaning
        self.smart_token = secrets.token_urlsafe(32)
        self.upload_deadline = UPLOAD_DEADLINE
        self.expand_deadline = EXPAND_BODY_DEADLINE
        super().__init__(("127.0.0.1", port), _Handler)


class _Handler(BaseHTTPRequestHandler):
    server: AtelierServer
    timeout = 15
    server_version = "atelier"
    sys_version = ""

    # -- helpers --

    def _read_body(self, length: int, deadline: float) -> bytes | None:
        """Up to ``length`` bytes (fewer if the client stops), or None when the whole body
        does not arrive within ``deadline`` seconds: a slow trickle cannot hold a thread."""
        end = time.monotonic() + deadline
        chunks: list[bytes] = []
        left = length
        try:
            while left:
                # Past the deadline the next read times out at once (a timeout of 0 would mean
                # non-blocking, so the floor is a millisecond).
                self.connection.settimeout(max(end - time.monotonic(), 0.001))
                chunk = self.rfile.read1(min(left, 1 << 16))
                if not chunk:
                    break
                chunks.append(chunk)
                left -= len(chunk)
        except TimeoutError:
            return None
        finally:
            self.connection.settimeout(self.timeout)
        return b"".join(chunks)

    def _send(
        self,
        status: int,
        body: bytes = b"",
        ctype: str = "text/plain; charset=utf-8",
        *,
        etag: str | None = None,
    ) -> None:
        self.send_response(status)
        if body or status not in (HTTPStatus.NO_CONTENT, HTTPStatus.NOT_MODIFIED):
            self.send_header("Content-Type", ctype)
        if etag is not None:
            self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def _origins(self) -> tuple[str, ...]:
        port = self.server.server_address[1]
        return (f"127.0.0.1:{port}", f"localhost:{port}")

    def _host_ok(self) -> bool:
        return (self.headers.get("Host") or "").strip().lower() in self._origins()

    def _path(self) -> str:
        return self.path.split("?", 1)[0].split("#", 1)[0]

    def _guard(self) -> bool:
        if self._host_ok():
            return True
        self._send(HTTPStatus.FORBIDDEN, b"forbidden host\n")
        return False

    # -- methods --

    def do_GET(self) -> None:
        if not self._guard():
            return
        path = self._path()
        if path == API_STATE:
            self._get_state()
            return
        if path == API_STATUS:
            self._get_status()
            return
        if path == API_KIT:
            self._get_kit()
            return
        if path == API_KITS:
            self._get_kits()
            return
        if path == API_APPLY:
            self._get_apply()
            return
        if path == API_WRITING:
            self._get_writing()
            return
        if path == API_INBOX:
            if self.server.inbox is None:
                self._send(HTTPStatus.NOT_FOUND, b"not found\n")
                return
            self._json(HTTPStatus.OK, self.server.inbox.listing())
            return
        if path == API_SMART:
            self._get_smart()
            return
        if path == API_ME:
            self._get_me()
            return
        if path == f"{API_ME}/learned":
            self._get_learned()
            return
        if path == API_WEIGHTS:
            self._get_weights()
            return
        if path == CALENDAR:
            self._get_calendar()
            return
        if path == API_REMINDERS:
            self._get_reminders()
            return
        entry = STATIC.get(path)
        file = self.server.site_dir / entry[0] if entry else None
        if entry is None or file is None or not file.is_file():
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return
        self._send(HTTPStatus.OK, file.read_bytes(), entry[1])

    do_HEAD = do_GET

    def _get_calendar(self) -> None:
        """``GET /calendar.ics``: the deadline feed (``atelier.calendar_feed``), built fresh from
        ``data.json`` and the tracking file; the same host check as every route."""
        try:
            text = feed_text(self.server.programs, self.server.store, self.server.kits_dir)
        except (OSError, ValueError) as exc:
            print(f"atelier serve: calendar unavailable: {exc}", file=sys.stderr)
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, b"calendar unavailable\n")
            return
        self._send(HTTPStatus.OK, text.encode("utf-8"), "text/calendar; charset=utf-8")

    def _get_reminders(self) -> None:
        """``GET /api/reminders``: what the Mac app announces (``atelier.reminders``), read fresh:
        ``{own, closing, summary, login, notice}`` (``login``: the app starts with the Mac; ``notice``:
        what of the user's files could not be read). The same Host and Origin checks as ``/api/kits``."""
        if not self._same_origin(required=False):
            self._send(HTTPStatus.FORBIDDEN, b"forbidden origin\n")
            return
        store, now = self.server.store, self.server.clock()
        try:
            items, names, notice = self.server.programs.read()
            folder = self.server.kits_dir
            kits = list_kits(folder) if folder else []
            found = things(items, store.known(), now, names=names, kits=kits)
        except (OSError, ValueError) as exc:
            print(f"atelier serve: reminders unavailable: {exc}", file=sys.stderr)
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, b"reminders unavailable\n")
            return
        kept = read_settings(store.path.parent / REMINDERS_FILE)
        out = {
            "own": own(found, now, back=LATE),
            "closing": closing(found, now),
            "summary": kept["summary"],
            "login": kept["login"] == "on",
            "notice": store.damage(now) or notice,
        }
        self._json(HTTPStatus.OK, out)

    def _put_reminders(self, body: bytes) -> None:
        """``PUT /api/reminders``: how often the summary comes (from the page) or what macOS allows
        (from the app)."""
        try:
            keep_setting(self.server.store.path.parent / REMINDERS_FILE, parse_json(body))
        except ValueError as exc:
            self._send(HTTPStatus.BAD_REQUEST, f"{exc}\n".encode())
        except OSError as exc:
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, f"not saved: {exc}\n".encode())
        else:
            self._send(HTTPStatus.NO_CONTENT)

    def _get_state(self) -> None:
        try:
            state, revision = self.server.store.read_with_revision()
        except ValueError as exc:
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, f"{exc}\n".encode())
            return
        if state is None:
            self._send(HTTPStatus.NO_CONTENT, etag=revision)
            return
        body = json.dumps(state, sort_keys=True, ensure_ascii=True).encode()
        self._send(HTTPStatus.OK, body, "application/json; charset=utf-8", etag=revision)

    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, sort_keys=True, ensure_ascii=True).encode()
        self._send(status, body, "application/json; charset=utf-8")

    def _same_origin(self, *, required: bool) -> bool:
        """The Origin header names this server (and, when sent, Sec-Fetch-Site agrees);
        ``required``: a request without Origin is refused too."""
        origin = self.headers.get("Origin")
        ours = {f"http://{o}" for o in self._origins()}
        if origin is None:
            ok = not required
        else:
            ok = origin.lower() in ours
        site = self.headers.get("Sec-Fetch-Site")
        return ok and (site is None or site == "same-origin")

    def do_POST(self) -> None:
        """``POST /api/inbox``: one file as the raw body (``application/octet-stream``) with
        ``X-Atelier-Filename`` (encodeURIComponent of its name), optional
        ``X-Atelier-Modified`` (its lastModified, ms) and ``X-Atelier-Token`` (from ``GET
        /api/inbox``). Stricter than the PUT: Origin must be present and ours, the token is
        per process and only readable same-origin, and the custom headers and content type
        force a CORS preflight that this server never answers."""
        if not self._guard():
            return
        if self._path() == API_EXPAND:
            self._post_expand()
            return
        if self._path().startswith(API_ME + "/"):
            self._post_me(self._path())
            return
        if self._path() == API_EXPAND_SEARCH:
            self._post_expand_search()
            return
        if self._path() == API_WEIGHTS:
            self._post_weights()
            return
        if self._path() != API_INBOX:
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"method not allowed\n")
            return
        inbox = self.server.inbox
        if inbox is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return
        if not self._same_origin(required=True):
            self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden origin"})
            return
        if not hmac.compare_digest(
            (self.headers.get("X-Atelier-Token") or "").encode(), inbox.token.encode()
        ):
            self._json(HTTPStatus.FORBIDDEN, {"error": "missing or stale upload token; reload"})
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/octet-stream":
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "expected the raw file"})
            return
        raw_name = self.headers.get("X-Atelier-Filename") or ""
        modified = self.headers.get("X-Atelier-Modified")
        try:
            if not _URI_COMPONENT.fullmatch(raw_name):
                raise ValueError("bad name")
            name = unquote(raw_name, errors="strict")
            modified_ms = None if modified is None else int(modified)
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "bad file name or date header"})
            return
        length = content_length(self.headers.get("Content-Length"))
        if length is None:
            self._send(HTTPStatus.LENGTH_REQUIRED, b"content length required\n")
            return
        if length > MAX_UPLOAD:
            limit = MAX_UPLOAD // 10**6
            self._json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": f"{name} is larger than {limit} MB"}
            )
            return
        data = self._read_body(length, self.server.upload_deadline)
        if data is None:
            self.close_connection = True
            self._json(HTTPStatus.REQUEST_TIMEOUT, {"error": f"{name} took too long to arrive"})
            return
        if len(data) < length:
            self._json(HTTPStatus.BAD_REQUEST, {"error": f"{name} arrived incomplete"})
            return
        try:
            result = inbox.save(name, data, modified_ms)
        except UnsupportedType as exc:
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": str(exc)})
            return
        except UploadError as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        except OSError as exc:
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"not saved: {exc}"})
            return
        self._json(HTTPStatus.CREATED, result)

    def _get_smart(self) -> None:
        """``GET /api/smart_filters``: the per-process expand token, the cached expansions and
        the limits (docs/smart-filters-api.md). Readable same-origin only (no CORS)."""
        smart = self.server.smart
        if smart is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return
        limits = {"interest": MAX_INTEREST, "terms": MAX_TERMS, "term": MAX_TERM_CHARS}
        self._json(
            HTTPStatus.OK,
            {"token": self.server.smart_token, "expansions": smart.cached(), "limits": limits},
        )

    def _too_many(self, retry_after: int, message: str) -> None:
        body = json.dumps({"error": message}, sort_keys=True).encode()
        self.send_response(HTTPStatus.TOO_MANY_REQUESTS)
        self.send_header("Retry-After", str(retry_after))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _post_expand(self) -> None:
        """``POST /api/expand`` with ``{"interest": "..."}``: the inbox's checks (Origin
        present and ours, Sec-Fetch-Site same-origin when sent, the per-process token from
        ``GET /api/smart_filters``), ``application/json`` only, at most ``MAX_EXPAND_BODY``
        bytes read within ``EXPAND_BODY_DEADLINE``. One expansion at a time and a rate limit
        (429 with Retry-After); the runner call itself has a hard timeout."""
        smart = self.server.smart
        if smart is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return

        def answer(value: object) -> dict[str, Any]:
            result = smart.expand(value)
            return {
                "interest": result.interest,
                "terms": result.terms,
                "cached": result.cached,
                "source": result.source,
                "note": result.note,
            }

        self._expansion("interest", answer)

    def _post_expand_search(self) -> None:
        """``POST /api/expand-search`` with ``{"query": "..."}``: ``_post_expand``'s checks
        and limits, for ``atelier.meaning_search``."""
        meaning = self.server.meaning
        if meaning is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return

        def answer(value: object) -> dict[str, Any]:
            result = meaning.expand(value)
            return {
                "query": result.query,
                "terms": result.terms,
                "cached": result.cached,
                "source": result.source,
                "note": result.note,
            }

        self._expansion("query", answer)

    def _expansion(self, field: str, answer: Callable[[object], dict[str, Any]]) -> None:
        if not self._same_origin(required=True):
            self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden origin"})
            return
        if not hmac.compare_digest(
            (self.headers.get("X-Atelier-Token") or "").encode(), self.server.smart_token.encode()
        ):
            self._json(HTTPStatus.FORBIDDEN, {"error": "missing or stale token; reload"})
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "expected application/json"})
            return
        length = content_length(self.headers.get("Content-Length"))
        if length is None:
            self._send(HTTPStatus.LENGTH_REQUIRED, b"content length required\n")
            return
        if length > MAX_EXPAND_BODY:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body too large"})
            return
        data = self._read_body(length, self.server.expand_deadline)
        try:
            if data is None or len(data) < length:
                self.close_connection = True
                raise ValueError("the body arrived incomplete")
            body = parse_json(data)
            if not isinstance(body, dict) or set(body) != {field}:
                raise ValueError(f'expected {{"{field}": "..."}}')
            result = answer(body[field])
        except (ValueError, UnicodeDecodeError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        except Busy as exc:
            self._too_many(BUSY_RETRY, str(exc))
            return
        except RateLimited as exc:
            self._too_many(exc.retry_after, str(exc))
            return
        self._json(HTTPStatus.OK, result)

    def _get_weights(self) -> None:
        """``GET /api/interest-weights``: your interest areas and weights (``local/interest-
        weights.json``, atelier.me.areas) plus the per-process token the POST needs. Same
        Host and Origin checks as ``/api/kits``: a page on another origin cannot read it."""
        path = self.server.weights_path
        if path is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return
        if not self._same_origin(required=False):
            self._send(HTTPStatus.FORBIDDEN, b"forbidden origin\n")
            return
        doc = read_document(path, path.with_name("fit-profile.md"))
        self._json(HTTPStatus.OK, {**doc, "token": self.server.weights_token})

    def _post_weights(self) -> None:
        """``POST /api/interest-weights`` with ``{"areas": [{"name", "weight", "description"}, ...],
        "not_interested": [...]}``: Origin
        present and ours, the token from the GET (constant-time), ``application/json`` only, at
        most ``WEIGHTS_MAX_BODY`` bytes within the small-body deadline; strictly validated."""
        path = self.server.weights_path
        if path is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return
        if not self._same_origin(required=True):
            self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden origin"})
            return
        if not hmac.compare_digest(
            (self.headers.get("X-Atelier-Token") or "").encode(),
            self.server.weights_token.encode(),
        ):
            self._json(HTTPStatus.FORBIDDEN, {"error": "missing or stale token; reload"})
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "expected application/json"})
            return
        length = content_length(self.headers.get("Content-Length"))
        if length is None:
            self._send(HTTPStatus.LENGTH_REQUIRED, b"content length required\n")
            return
        if length > WEIGHTS_MAX_BODY:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body too large"})
            return
        data = self._read_body(length, self.server.expand_deadline)
        try:
            if data is None or len(data) < length:
                self.close_connection = True
                raise InterestWeightsError("the body arrived incomplete")
            body = parse_json(data)
            if not isinstance(body, dict) or set(body) != {"areas", "not_interested"}:
                raise InterestWeightsError('expected {"areas": [...], "not_interested": [...]}')
            save_interest_weights(path, body["areas"], body["not_interested"])
        except (ValueError, UnicodeDecodeError) as exc:  # InterestWeightsError is a ValueError
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        self._json(HTTPStatus.OK, {**read_document(path), "token": self.server.weights_token})

    def _get_status(self) -> None:
        """``local/status.json`` as the page shows it (atelier.status), read on every request."""
        path = self.server.status_path
        out = load_status(path) if path is not None else empty_status("missing")
        if path is not None:
            out["refresh"] = summarize(path.parent / REFRESH_FILE, local_now())
        store = self.server.store
        out["reminders"] = {
            **read_settings(store.path.parent / REMINDERS_FILE),
            "notice": store.damage(self.server.clock()) or self.server.programs.notice(),
            "login_gone": login_gone(self.server.agents),
        }
        self._json(HTTPStatus.OK, out)

    def _get_kit(self) -> None:
        """``local/applications/<name>`` as the To do panel shows it (atelier.kits): the name is
        one plain ``.md`` file name, given exactly once; a symlink or anything else is a 400."""
        if self.server.kits_dir is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return
        if not self._same_origin(required=False):
            self._send(HTTPStatus.FORBIDDEN, b"forbidden origin\n")
            return
        query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        names = query.get("name", [])
        if len(names) != 1:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "give one kit name"})
            return
        try:
            kit = load_kit(self.server.kits_dir, names[0])
        except KitError as exc:
            status = HTTPStatus.NOT_FOUND if exc.missing else HTTPStatus.BAD_REQUEST
            self._json(status, {"error": str(exc)})
            return
        self._json(HTTPStatus.OK, kit)

    def _get_kits(self) -> None:
        """``GET /api/kits``: every kit in ``local/applications`` for the To do page's Apply
        list (atelier.apply_kits). Read-only; the same Host and Origin checks as ``/api/kit``
        (and as the read side of ``/api/me``): a page on another origin cannot read it."""
        if not self._same_origin(required=False):
            self._send(HTTPStatus.FORBIDDEN, b"forbidden origin\n")
            return
        # no kits folder configured: an empty list, so the page's request is never a 404
        kits = [] if self.server.kits_dir is None else list_kits(self.server.kits_dir)
        self._json(HTTPStatus.OK, {"kits": kits})

    def _get_apply(self) -> None:
        """``GET /api/apply``: what each application asks for, for the page's "copy for Docs"
        (``atelier.apply_details``), read fresh from ``local/writing``; 404 without it. The
        same Host and Origin checks as ``/api/kits``: a page on another origin cannot read it.
        Never written under ``site/``: it holds verbatim prompts and Drive links."""
        if self.server.writing_dir is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return
        if not self._same_origin(required=False):
            self._send(HTTPStatus.FORBIDDEN, b"forbidden origin\n")
            return
        try:
            listing = listing_first_years(self.server.site_dir / "data.json")
            details = load_details(self.server.writing_dir, listing)
        except (OSError, ValueError) as exc:
            print(f"atelier serve: application details unavailable: {exc}", file=sys.stderr)
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, b"application details unavailable\n")
            return
        self._json(HTTPStatus.OK, {"apply": details})

    def _get_writing(self) -> None:
        """``GET /api/writing``: your past pieces (``atelier.writing``); with ``?id=`` the text of
        one. Read-only, 404 without the folder, and the same Host and Origin checks as
        ``/api/apply``: a page on another origin cannot read it."""
        writing = self.server.writing_dir
        if writing is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return
        if not self._same_origin(required=False):
            self._send(HTTPStatus.FORBIDDEN, b"forbidden origin\n")
            return
        asked = parse_qs(urlsplit(self.path).query, keep_blank_values=True).get("id", [])
        try:
            if not asked:
                self._json(HTTPStatus.OK, {"pieces": library(writing)})
                return
            text = piece_text(writing, asked[0])
        except (OSError, ValueError) as exc:
            print(f"atlr serve: past writing unavailable: {exc}", file=sys.stderr)
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, b"past writing unavailable\n")
            return
        if text is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "no such piece, or its text is not saved"})
            return
        self._json(HTTPStatus.OK, {"id": asked[0], "text": text})

    def do_PUT(self) -> None:
        if not self._guard():
            return
        path = self._path()
        if path not in (API_STATE, API_REMINDERS):
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"method not allowed\n")
            return
        if not self._same_origin(required=False):
            self._send(HTTPStatus.FORBIDDEN, b"forbidden origin\n")
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, b"expected application/json\n")
            return
        length = content_length(self.headers.get("Content-Length"))
        if length is None:
            self._send(HTTPStatus.LENGTH_REQUIRED, b"content length required\n")
            return
        if length > (MAX_BODY if path == API_STATE else MAX_EXPAND_BODY):
            self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"body too large\n")
            return
        if path == API_REMINDERS:
            self._put_reminders(self.rfile.read(length))
            return
        try:
            state = validate_state(parse_json(self.rfile.read(length)))
        except ValueError as exc:
            self._send(HTTPStatus.BAD_REQUEST, f"invalid state: {exc}\n".encode())
            return
        if_match = self.headers.get("If-Match")
        if if_match is None:
            self._send(
                HTTPStatus.PRECONDITION_REQUIRED, b"If-Match with the revision read is required\n"
            )
            return
        try:
            revision = self.server.store.write(state, if_match=if_match)
        except StaleRevision as exc:
            body = b"the saved state changed since it was read; read it again\n"
            self._send(HTTPStatus.PRECONDITION_FAILED, body, etag=exc.current)
            return
        except OSError as exc:
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, f"not saved: {exc}\n".encode())
            return
        self._send(HTTPStatus.NO_CONTENT, etag=revision)

    # -- /api/me: your materials, suggestions and ratings (atelier.me) --

    def _me_service(self, *, write: bool) -> MeService | None:
        """The service when the request passes the inbox's checks (None after sending the
        refusal): ``me`` configured, Origin ours (present when writing), and, when writing, the
        per-process token ``GET /api/me`` hands out (the inbox's token does not open it)."""
        me = self.server.me
        if me is None:
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return None
        if not self._same_origin(required=write):
            self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden origin"})
            return None
        if write:
            sent = (self.headers.get("X-Atelier-Token") or "").encode()
            if not hmac.compare_digest(sent, me.token.encode()):
                self._json(HTTPStatus.FORBIDDEN, {"error": "missing or stale token; reload"})
                return None
        return me

    def _get_me(self) -> None:
        me = self._me_service(write=False)
        if me is not None:
            self._json(HTTPStatus.OK, me.state())

    def _get_learned(self) -> None:
        """What was learned from your marks, in words. It may repeat what you wrote, so it is said here
        and never in the page's data (``atelier.me.learn``)."""
        me = self._me_service(write=False)
        if me is not None:
            self._json(HTTPStatus.OK, me.learned_words())

    def _me_body(self, limit: int, deadline: float, ctype_want: str) -> bytes | None:
        """The request body (None after sending the error): the right content type, a length,
        at most ``limit`` bytes, arriving within ``deadline`` seconds."""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != ctype_want:
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": f"expected {ctype_want}"})
            return None
        length = content_length(self.headers.get("Content-Length"))
        if length is None:
            self._send(HTTPStatus.LENGTH_REQUIRED, b"content length required\n")
            return None
        if length > limit:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "body too large"})
            return None
        data = self._read_body(length, deadline)
        if data is None or len(data) < length:
            self.close_connection = True
            self._json(HTTPStatus.BAD_REQUEST, {"error": "the body arrived incomplete"})
            return None
        return data

    def _post_me(self, path: str) -> None:
        me = self._me_service(write=True)
        if me is None:
            return
        if path == ME_MATERIALS:
            self._post_material(me)
            return
        if path == f"{API_ME}/about":
            self._post_about(me)
            return
        if path not in (f"{API_ME}/suggest", f"{API_ME}/rate", f"{API_ME}/suggestions/apply"):
            self._send(HTTPStatus.NOT_FOUND, b"not found\n")
            return
        data = self._me_body(ME_MAX_BODY, self.server.expand_deadline, "application/json")
        if data is None:
            return
        try:
            body = parse_json(data) if data.strip() else {}
            ids, action = (
                (body.get("ids"), body.get("action")) if isinstance(body, dict) else (None, None)
            )
            if not isinstance(body, dict) or (
                path.endswith("/apply") and not (isinstance(action, str) and isinstance(ids, list))
            ):
                raise ValueError('expected {"ids": [...], "action": "apply" or "dismiss"}')
            if path.endswith("/apply"):
                self._json(HTTPStatus.OK, me.apply(ids, action))  # type: ignore[arg-type]
                return
            source = body.get("from", "materials")
            if source not in ("materials", "corrections"):
                raise ValueError('"from" is "materials" or "corrections"')
        except (ValueError, UnicodeDecodeError) as exc:  # MeError is a ValueError
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        started = (
            me.start_suggest(from_corrections=source == "corrections")
            if path.endswith("/suggest")
            else me.start_rate()
        )
        self._json(HTTPStatus.ACCEPTED, {"running": True, "started": started})

    def _post_about(self, me: MeService) -> None:
        """``POST /api/me/about`` with ``{"key": "..."}``: the summary the page showed is right."""
        data = self._me_body(ME_MAX_BODY, self.server.expand_deadline, "application/json")
        if data is None:
            return
        try:
            body = parse_json(data)
            key = body.get("key") if isinstance(body, dict) else None
            self._json(HTTPStatus.OK, {"about": me.confirm(str(key))})
        except (ValueError, UnicodeDecodeError) as exc:  # MeError is a ValueError
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    def _post_material(self, me: MeService) -> None:
        """One file as the raw body (``application/octet-stream``) with ``X-Atelier-Filename``
        (or ``X-Filename``; encodeURIComponent of its name) and ``X-Atelier-Kind`` (or
        ``X-Kind``): resume, writing or other."""
        raw_name = self.headers.get("X-Atelier-Filename") or self.headers.get("X-Filename") or ""
        kind = self.headers.get("X-Atelier-Kind") or self.headers.get("X-Kind") or "other"
        try:
            if not _URI_COMPONENT.fullmatch(raw_name):
                raise ValueError("bad name")
            name = unquote(raw_name, errors="strict")
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "bad file name header"})
            return
        data = self._me_body(ME_MAX_UPLOAD, self.server.upload_deadline, "application/octet-stream")
        if data is None:
            return
        try:
            files = me.materials.add(name, kind, data)
        except UnsupportedMaterial as exc:
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": str(exc)})
            return
        except MaterialError as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        except OSError as exc:
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"not saved: {exc}"})
            return
        self._json(HTTPStatus.CREATED, {"materials": files})

    def do_DELETE(self) -> None:
        """``DELETE /api/me/materials/<name>`` (the name encodeURIComponent-ed)."""
        if not self._guard():
            return
        path = self._path()
        if not path.startswith(ME_MATERIALS + "/"):
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"method not allowed\n")
            return
        me = self._me_service(write=True)
        if me is None:
            return
        raw = path[len(ME_MATERIALS) + 1 :]
        try:
            if not _URI_COMPONENT.fullmatch(raw):
                raise ValueError("bad name")
            files = me.materials.remove(unquote(raw, errors="strict"))
        except MissingMaterial as exc:
            self._json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            return
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "bad file name"})
            return
        except OSError as exc:
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"not removed: {exc}"})
            return
        self._json(HTTPStatus.OK, {"materials": files})

    def _not_allowed(self) -> None:
        if self._guard():
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, b"method not allowed\n")

    do_OPTIONS = do_PATCH = _not_allowed


def make_server(
    site_dir: Path,
    store: TrackingStore,
    *,
    port: int = DEFAULT_PORT,
    status_path: Path | None = None,
    inbox: Inbox | None = None,
    kits_dir: Path | None = None,
    smart: "SmartFilters | None" = None,
    me: MeService | None = None,
    meaning: "MeaningSearch | None" = None,
    weights_path: Path | None = None,
    writing_dir: Path | None = None,
    clock: Callable[[], datetime] = lambda: local_now(),
    agents: Path | None = None,
) -> AtelierServer:
    """A server bound to 127.0.0.1:``port`` (0 picks a free port); ``status_path`` is the
    ``local/status.json`` that ``GET /api/status`` reads; ``kits_dir`` the
    ``local/applications`` folder that ``GET /api/kit`` reads; ``smart`` serves the
    smart-filter routes (``/api/expand``, ``/api/smart_filters``; 404 without it) and
    ``meaning`` the search-by-meaning route (``/api/expand-search``; 404 without it) and
    ``weights_path`` the ``/api/interest-weights`` file (404 without it). ``clock`` says what is
    over for the reminders, ``agents`` (~/Library/LaunchAgents) whether the Mac app still starts."""
    return AtelierServer(
        port,
        site_dir,
        store,
        status_path=status_path,
        inbox=inbox,
        kits_dir=kits_dir,
        smart=smart,
        me=me,
        meaning=meaning,
        weights_path=weights_path,
        writing_dir=writing_dir,
        clock=clock,
        agents=agents,
    )
