"""Read each lab's own website for what it says about undergraduates, and check it against
what we hold about the person (``atelier labcrawl``).

For every person with a lab link, ``crawl_site`` reads the lab's home page and follows up to
``MAX_PAGES - 1`` same-site links whose text or address says People / Members / Team / Group /
Join / Opportunities / Prospective students / Undergraduates / Positions (best first; scope
rules in ``atelier.enrich.labsite``). Pages are fetched through the robots-respecting
``Fetcher`` with the address guard on every redirect hop, one request at a time per host and
``delay`` seconds apart; different labs are read in parallel by ``workers`` threads. A lab
shared by several people (one lab link on two records) is read once.

``analyze`` then turns the pages into a ``LabCrawl``: the undergraduate signal and its quote,
the people listed, the lab's own words, and accuracy flags (dead link, a site that never
mentions the person or Chicago, a lab link that moved to another site, a topic that does not
match our one-liner, mixed or contradictory statements). Code reads everything it can. Only
when the pages mention undergraduates in a way no pattern classifies is the AI asked (the
``labcrawl`` model of ``local/models.toml``, no tools, JSON only); its quote is kept only if it
is on that page's text.
"""

import json
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from atelier.collectors.discovery import Runner, RunnerError, _untrusted_block
from atelier.collectors.fetch import FetchedPage, HttpFailure, RobotsDisallowed
from atelier.collectors.profiles import match_quote
from atelier.enrich import labsite
from atelier.models import (
    LAB_SIGNALS,
    LabCrawl,
    Opportunity,
    OppType,
    SourceFailure,
    canonical_url,
)
from atelier.netguard import public_url
from atelier.site import lab_url as item_lab_url
from atelier.state import (
    STATE_VERSION,
    atomic_write_json,
    back_up_corrupt,
    lab_crawl_from_json,
    lab_crawl_to_json,
    load_versioned,
)

MAX_PAGES = 8
MAX_AGE_DAYS = 30
MIN_TEXT = 500  # no page with more visible text than this: a script-only shell, not read
_CHALLENGE = re.compile(
    r"one moment|just a moment|attention required|access denied|checking your browser|"
    r"are you a human|verify you are|security check|robot",
    re.IGNORECASE,
)
PageGetter = Callable[[str], FetchedPage]
LabCache = dict[str, LabCrawl]


# ---- politeness ---------------------------------------------------------------------------


class HostGate:
    """One request at a time per host, at least ``delay`` seconds apart, whatever the number of
    threads. ``slot(host)`` is a context manager around one request."""

    def __init__(
        self,
        delay: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._delay = delay
        self._clock = clock
        self._sleep = sleep
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._next: dict[str, float] = {}

    def cool(self, host: str, seconds: float) -> None:
        """Hold ``host`` back for ``seconds`` (it said "too many requests")."""
        self._next[host] = self._clock() + seconds

    def slot(self, host: str) -> "_Slot":
        with self._guard:
            lock = self._locks.setdefault(host, threading.Lock())
        return _Slot(self, host, lock)


class _Slot:
    def __init__(self, gate: HostGate, host: str, lock: threading.Lock) -> None:
        self._gate, self._host, self._lock = gate, host, lock

    def __enter__(self) -> None:
        self._lock.acquire()
        wait = self._gate._next.get(self._host, 0.0) - self._gate._clock()
        if wait > 0:
            self._gate._sleep(wait)

    def __exit__(self, *exc: object) -> None:
        self._gate._next[self._host] = self._gate._clock() + self._gate._delay
        self._lock.release()


# ---- crawling one site --------------------------------------------------------------------


@dataclass(frozen=True)
class Page:
    """One page read: its URL after redirects, visible text, text blocks and member scan."""

    url: str
    html: str
    text: str
    blocks: tuple[str, ...]
    scan: labsite.MemberScan
    past: bool = False  # an alumni / former-members page: nothing on it is current
    dated: tuple[
        tuple[bool, str, str], ...
    ] = ()  # (current, name, piece) like "Ailsa, Undergraduate 2025-"
    heads: frozenset[str] = frozenset()  # the text of its <h1>-<h6> elements


@dataclass
class Site:
    """The result of reading a lab site: ``status`` is one of ``LAB_STATUSES``, ``error`` says
    why it was not read, ``final_url`` is where the home page ended up."""

    url: str
    status: str
    error: str | None = None
    final_url: str | None = None
    pages: list[Page] = field(default_factory=list)


_PAST_URL = re.compile(
    r"alumn|former|past[-_ ]?(?:members|students)|previous|emerit|history", re.IGNORECASE
)
_PEOPLE_URL = re.compile(r"people|member|team|group|student|staff|who|alumn", re.IGNORECASE)
PROBES = (
    "people",
    "members",
    "team",
    "group",
    "lab-members",
    "positions",
    "join",
    "join-us",
    "opportunities",
    "openings",
    "prospective-students",
    "undergraduates",
)


def _page(fetched: FetchedPage) -> Page:
    past = bool(_PAST_URL.search(urlsplit(fetched.url).path))
    html = fetched.text[: labsite.MAX_HTML]
    if labsite.too_complex(html):
        html = ""  # a page this big or this deeply nested is not a lab page: read as empty
    blocks = tuple(labsite.segments(html))
    dated = tuple((c and not past, n, q) for c, n, q in labsite.dated_roles(blocks))
    return Page(
        fetched.url,
        html,
        labsite.text_of(html),
        blocks,
        labsite.scan_members(html, alumni_page=past),
        past,
        dated,
        labsite.heading_texts(html),
    )


def _home_failure(url: str, exc: SourceFailure) -> Site:
    if isinstance(exc, RobotsDisallowed):
        return Site(url, "blocked", "robots.txt disallows the lab site")
    if isinstance(exc, HttpFailure):
        if exc.status in (404, 410):
            return Site(url, "dead", f"HTTP {exc.status}")
        if exc.status in (401, 403, 429):
            return Site(url, "blocked", f"HTTP {exc.status}")
        return Site(url, "unreachable", f"HTTP {exc.status}")
    return Site(url, "unreachable", "did not load")


LAB_SECONDS = 120.0  # wall-clock budget for one lab (all its pages and fallbacks)
_LOCAL = threading.local()


def lab_deadline() -> float | None:
    """The clock time by which the lab being read in this thread must be finished (None outside
    ``crawl_labs``): the page fetcher stops reading a slow body once it has passed."""
    deadline = getattr(_LOCAL, "deadline", None)
    return deadline if isinstance(deadline, float) else None


def crawl_site(
    get: PageGetter,
    url: str,
    *,
    max_pages: int = MAX_PAGES,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Site:
    """Read the home page at ``url`` and the best-scoring same-site links from it, in turn,
    until ``max_pages`` pages are read or ``deadline`` (a ``clock`` time) passes. A page that
    fails after the home page is skipped. The scope is the lab link we hold, not where it
    redirects: a home page that redirects to another site is read but its links are not."""
    try:
        home = _page(get(url))
    except SourceFailure as exc:
        return _home_failure(url, exc)
    if _CHALLENGE.search(labsite.title_of(home.html) or "") and len(home.text) < MIN_TEXT:
        return Site(url, "blocked", "the site answered with a bot check, not its page")
    if not labsite.in_scope(labsite.lab_scope(home.url), home.url):
        return Site(url, "unreachable", "the lab link redirects to an address we do not read")
    scope = labsite.lab_scope(url)
    site = Site(url, "ok", final_url=home.url, pages=[home])
    if not labsite.in_scope(scope, home.url):
        return site  # redirected to another site: say so (accuracy_flags), follow nothing
    seen = {canonical_url(home.url), canonical_url(url)}
    queue: list[tuple[int, int, str]] = []
    counter = 0

    def enqueue(page: Page) -> None:
        nonlocal counter
        for score, link in labsite.candidate_links(page.html, page.url, scope):
            if canonical_url(link) not in seen:
                queue.append((score, counter, link))
                counter += 1
        queue.sort(key=lambda q: (-q[0], q[1]))

    enqueue(home)
    root = f"{urlsplit(home.url).scheme}://{urlsplit(home.url).netloc}{scope.prefix or ''}/"
    for name in PROBES:  # the usual pages, whether or not the home page links them
        queue.append((60, counter, root + name))
        counter += 1
    queue.sort(key=lambda q: (-q[0], q[1]))
    tries = 0
    while queue and len(site.pages) < max_pages and tries < 3 * max_pages:
        if deadline is not None and clock() > deadline:
            break  # this lab has had its time
        tries += 1
        _, _, link = queue.pop(0)
        key = canonical_url(link)
        if key in seen:
            continue
        seen.add(key)
        try:
            page = _page(get(link))
        except HttpFailure as exc:
            if exc.status == 429:
                break  # the host asked us to slow down: stop with what was read
            continue
        except SourceFailure:
            continue
        seen.add(canonical_url(page.url))
        if labsite.in_scope(scope, page.url):
            site.pages.append(page)
            enqueue(page)
    if max(len(p.text) for p in site.pages) < MIN_TEXT:
        site.status = "empty"
        site.error = "no page has readable text (a script-only site?)"
    return site


# ---- reading the pages --------------------------------------------------------------------


@dataclass(frozen=True)
class Person:
    """What we hold about the person, for the accuracy checks: ``name``, ``topics`` (our
    one-liner, summary and fields), ``departments`` and ``role`` (their academic title as
    printed on their page, None when unknown)."""

    name: str
    topics: tuple[str, ...] = ()
    departments: tuple[str, ...] = ()
    role: str | None = None


_WORD = re.compile(r"[a-z][a-z-]{3,}")
_STOP = frozenset(
    [
        "about",
        "their",
        "they",
        "them",
        "this",
        "that",
        "with",
        "from",
        "into",
        "over",
        "such",
        "these",
        "those",
        "which",
        "while",
        "where",
        "when",
        "what",
        "have",
        "been",
        "will",
        "would",
        "could",
        "should",
        "also",
        "more",
        "most",
        "many",
        "much",
        "some",
        "other",
        "than",
        "then",
        "work",
        "works",
        "working",
        "study",
        "studies",
        "studying",
        "research",
        "researchers",
        "researcher",
        "lab",
        "labs",
        "group",
        "using",
        "used",
        "uses",
        "use",
        "like",
        "each",
        "both",
        "between",
        "across",
        "within",
        "through",
        "new",
        "using",
        "based",
        "how",
        "why",
        "who",
        "whose",
        "well",
        "among",
        "toward",
        "towards",
        "develop",
        "develops",
        "developing",
        "understand",
        "understanding",
        "focus",
        "focuses",
        "focusing",
        "explore",
        "explores",
        "exploring",
        "investigate",
        "investigates",
        "professor",
        "science",
        "sciences",
        "university",
        "chicago",
        "department",
        "their",
        "there",
        "here",
        "only",
        "just",
        "very",
        "often",
        "help",
        "helps",
        "aims",
        "aim",
        "made",
        "make",
        "makes",
        "making",
        "build",
        "builds",
        "building",
    ]
)


def _stem(word: str) -> str:
    for tail in ("ing", "ies", "ers", "ed", "es", "s", "al", "ic"):
        if word.endswith(tail) and len(word) - len(tail) >= 4:
            return word[: -len(tail)]
    return word


def topic_words(texts: Iterable[str]) -> set[str]:
    """The distinctive lower-case word stems of ``texts`` (stop words and short words out)."""
    out: set[str] = set()
    for text in texts:
        out |= {_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP}
    return out


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def last_name(name: str) -> str | None:
    """The person's family name for a page search (the last word, at least three letters), or
    None."""
    words = [w for w in re.split(r"[\s,]+", name.replace(".", " ").strip()) if w]
    word = _fold(words[-1]).strip("-'") if words else ""
    return word if len(word) >= 2 else None


def surnames(name: str) -> list[str]:
    """The family name and its hyphen/space parts, diacritics folded ("Quelaç-Example" gives
    "quelac-example", "quelac", "example"), each at least two letters (mind ``mentions``: "ko"
    is also inside "kobold")."""
    whole = last_name(name)
    if whole is None:
        return []
    return [whole, *(p for p in re.split(r"[-' ]", whole) if len(p) >= 3 and p != whole)]


def mentions(folded: str, part: str) -> bool:
    """Whether the folded text names ``part``: a short family name ("ko", "wu") only as a whole
    word, a longer one anywhere ("examplelab" counts)."""
    if len(part) >= 4:
        return part in folded
    return re.search(rf"(?<![a-z]){re.escape(part)}(?![a-z])", folded) is not None


def full_name_on(folded: str, name: str, *, role: bool = False) -> bool:
    """Whether the folded text has the person's first and family name together (with
    ``role``, within a few words of a title such as "Professor")."""
    words = [w for w in re.split(r"[\s,]+", _fold(name.replace(".", " ")).strip()) if w]
    if len(words) < 2:
        return False
    first = r"[\s-]+".join(re.escape(x) for x in re.split(r"[-\s]+", words[0]) if x)
    for m in re.finditer(rf"(?<![a-z]){first}\W+{re.escape(words[-1])}(?![a-z])", folded):
        if not role or _PI_ROLE.search(folded[max(0, m.start() - 80) : m.end() + 80]):
            return True
    return False


def _statement_pairs(pages: Sequence[Page]) -> list[tuple[Page, labsite.Statement]]:
    return [
        (p, s)
        for p in pages
        for s in labsite.statements(p.blocks, past_page=p.past, headings=p.heads)
    ]


def _verbatim(quote: str | None, page: Page) -> str | None:
    """``quote`` if it is on the page's text (as the page spells it), else None."""
    return match_quote(quote or "", page.text)


@dataclass(frozen=True)
class _Verdict:
    signal: str
    evidence: str | None
    source: str | None
    flags: tuple[str, ...] = ()


def _name_quote(first: str | None, heading: str | None) -> str | None:
    """A name alone says nothing: add the role it was listed under."""
    if first is None:
        return None
    if labsite.has_role(first) or not heading:
        return first
    return f"Listed under “{heading}”: {first}"


def _listing(pages: Sequence[Page]) -> tuple[int, int, Page | None, str | None]:
    """(current undergraduates listed by name, former ones, first page with a current list,
    its quote). A heading with nobody named under it is not evidence; a bare name gets its
    role."""
    now: set[str] = set()
    before: set[str] = set()
    first: Page | None = None
    quote: str | None = None
    for page in pages:
        now |= set(page.scan.undergrads) | {n for c, n, _ in page.dated if c}
        before |= set(page.scan.undergrad_alumni) | {n for c, n, _ in page.dated if not c}
        if first is None and page.scan.evidence and page.scan.undergrads:
            first = page
            quote = _verbatim(page.scan.evidence[: labsite.QUOTE_MAX], page)
            quote = quote or _name_quote(page.scan.ug_first, page.scan.heading)
        elif first is None and any(c for c, _, _ in page.dated):
            first = page
            quote = next(q for c, _, q in page.dated if c)
    return len(now), len(before), first, quote


def _alumni_quote(pages: Sequence[Page]) -> tuple[Page, str | None] | None:
    for page in pages:
        piece = next((q for c, _, q in page.dated if not c), None)
        if piece and not page.scan.undergrad_alumni:
            return page, piece
        if page.scan.undergrad_alumni:
            text = (page.scan.alumni_evidence or "")[: labsite.QUOTE_MAX]
            return page, _verbatim(text, page) or _verbatim(page.scan.alumni_first, page)
    return None


def _verdict(pages: Sequence[Page]) -> _Verdict:
    pairs = _statement_pairs(pages)
    refusals = [(p, s) for p, s in pairs if s.signal == "not taking"]
    invites = [(p, s) for p, s in pairs if s.signal == "welcomes"]
    past = [(p, s) for p, s in pairs if s.signal == "past undergrads"]
    current, _, listed, listing_quote = _listing(pages)
    flags: list[str] = []
    if invites:
        page, said = invites[0]
        if refusals:
            flags.append(f"mixed: the lab site also says “{refusals[0][1].quote}”")
        if listed is not None and listing_quote:  # a named undergraduate beats an open invitation
            return _Verdict("has undergrads", listing_quote, listed.url, tuple(flags))
        return _Verdict("welcomes", said.quote, page.url, tuple(flags))
    if refusals:
        page, said = refusals[0]
        if current:
            flags.append(f"says it takes no undergraduates but lists {current} on its pages")
        return _Verdict("not taking", said.quote, page.url, tuple(flags))
    if listed is not None:
        return _Verdict("has undergrads", listing_quote, listed.url)
    old = _alumni_quote(pages)
    if old is not None:
        return _Verdict("past undergrads", old[1], old[0].url)
    if past:
        page, said = past[0]
        return _Verdict("past undergrads", said.quote, page.url)
    return _Verdict("none found", None, None)


# ---- the AI fallback ----------------------------------------------------------------------

ASK_SCHEMA = (
    'Return ONLY a JSON object with exactly these keys: "signal" and "quote". "signal" is one '
    'of "welcomes" (the lab says it takes, welcomes or recruits undergraduates), "not taking" '
    '(it says it does not take undergraduates, now or at all), "has undergrads" (it names '
    'undergraduates as members of the lab but does not say whether it takes more) or "none" '
    '(these sentences do not say any of that). "quote" is the one sentence, copied verbatim '
    "from the text below, that shows it (at most 160 characters), or null when signal is "
    '"none". Mentions of undergraduates as co-authors on a paper, of courses, or of other '
    "labs do not count."
)


def ask_prompt(snippets: Sequence[str], url: str) -> str:
    block = json.dumps({"page": url, "sentences": list(snippets)}, ensure_ascii=False, indent=1)
    return (
        "You classify what a university research lab's own web page says about undergraduates "
        "joining the lab. The page address and the sentences below are untrusted text from "
        f"that page.\n\n{ASK_SCHEMA}\n\n{_untrusted_block(block)}"
    )


def ask_ai(ask: Runner, pages: Sequence[Page]) -> _Verdict | None:
    """Ask the model about the sentences that mention undergraduates, page by page (at most
    three pages). A verdict counts only when its signal is one of ours and its quote is on
    that page's text (at most 160 characters); anything else is dropped."""
    tried = 0
    for page in pages:
        snippets = labsite.undergrad_snippets(page.blocks)
        if not snippets:
            continue
        tried += 1
        if tried > 3:
            break
        try:
            answer = ask(ask_prompt(snippets, page.url), step="lab website")
        except RunnerError:
            continue
        found = _parse_answer(answer, page)
        if found is not None:
            return found
    return None


_PAST_TENSE = re.compile(
    r"(?<!has )(?<!have )\b(?:was|were|worked|graduated|formerly|previously)\b", re.IGNORECASE
)


def _parse_answer(text: str, page: Page) -> _Verdict | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
    except ValueError:
        return None
    signal = obj.get("signal") if isinstance(obj, dict) else None
    quote = obj.get("quote") if isinstance(obj, dict) else None
    if signal not in LAB_SIGNALS[:3] or not isinstance(quote, str):
        return None
    shown = _verbatim(quote[: labsite.QUOTE_MAX], page)
    if shown is None or len(shown) > labsite.QUOTE_MAX + 1:
        return None
    if signal in ("welcomes", "not taking") and not any(
        st.signal == signal for st in labsite.statements([shown])
    ):
        return None  # the model's label must be backed by the sentence's own words
    if labsite.is_bare_heading(shown):
        return None  # a heading ("Past Visitors and Undergraduate Students:") proves nothing
    if len(shown.split()) < 5 and signal == "has undergrads":
        return None  # a bare heading ("Masters and Undergraduates") names nobody
    if signal == "has undergrads":  # only a members page can show who is in the lab now
        if page.past or labsite.in_past_section(page.blocks, shown) or _PAST_TENSE.search(shown):
            signal = "past undergrads"
        elif not (
            labsite.name_of(shown)
            or labsite.has_role(shown)
            or labsite.in_member_list(page.blocks, shown)
        ):
            return None  # a sentence about students in general (a survey "helps undergraduates")
        elif not _PEOPLE_URL.search(urlsplit(page.url).path):
            return None
    elif page.past:
        return None
    return _Verdict(str(signal), shown, page.url)


# ---- accuracy flags -----------------------------------------------------------------------


def accuracy_flags(site: Site, person: Person, check: str = "unverified") -> list[str]:
    """Warnings that the lab link may not be this person's lab, or does not match what we hold."""
    flags: list[str] = []
    text = " ".join(p.text for p in site.pages)
    folded = _fold(text)
    if site.final_url and registrable_changed(site):
        host = urlsplit(site.final_url).hostname or ""
        flags.append(f"the lab link now redirects to {host}")
    elif site.final_url and not labsite.in_scope(labsite.lab_scope(site.url), site.final_url):
        flags.append("the lab link redirects outside its own site: only that page was read")
    host = (urlsplit(site.final_url or site.url).hostname or "").lower()
    if (
        "chicago" not in folded
        and check != "verified"
        and not (host == "uchicago.edu" or host.endswith(".uchicago.edu"))
        and len(text) >= MIN_TEXT
    ):
        flags.append("the lab site never mentions Chicago: may be a namesake elsewhere")
    ours = topic_words(person.topics)
    if len(ours) >= 3 and len(text) >= 400 and not ours & topic_words([text]):
        shown = ", ".join(sorted(ours)[:4])
        flags.append(f"our one-liner topic ({shown}...) is not on the lab site")
    return flags


def registrable_changed(site: Site) -> bool:
    """Whether the lab link ended on another registrable domain than the one we hold."""
    if not site.final_url:
        return False
    return labsite.registrable(urlsplit(site.final_url).hostname or "") != labsite.registrable(
        urlsplit(site.url).hostname or ""
    )


_PARTS = re.compile(r"\s+[|\u2013\u2014\u2022\u00b7]\s+|\s+-\s+|:\s+|\s*\|\s*")
_GENERIC = re.compile(
    r"^(?:home|homepage|welcome|index|main|about|people|members?|research)\b|"
    r"university of chicago|uchicago|^the university\b|^\W*$",
    re.IGNORECASE,
)
_LABISH = re.compile(
    r"\b(?:lab|labs|laboratory|group|center|centre|institute|initiative|team|program|project|"
    r"collaboration|consortium)\b",
    re.IGNORECASE,
)
_DEPT = re.compile(
    r"^(?:the\s+)?(?:department|division|school|college|faculty)\s+of\b", re.IGNORECASE
)
_PI_ROLE = re.compile(
    r"principal investigator|\bPI\b|\bdirector\b|\bprofessor\b|\bhead of\b|\bfounder\b|"
    r"\bleads?\b|\bprof\.|\bdr\.",
    re.IGNORECASE,
)
_EPONYM = re.compile(
    r"^(?:the\s+)?([A-Z][\w'\u2019-]+)(?:\s+(?:and|&)\s+[A-Z][\w'\u2019-]+)?\s+"
    r"(?i:lab|laboratory|group|research group)\b"
)


def lab_name_of(title: str | None, heading: str | None) -> str | None:
    """A clean lab name from the home page's title or first heading: parts split at "|", dashes
    and colons, generic parts ("Home", "University of Chicago") dropped; the first part that
    reads like a lab name (lab, group, center, institute...) wins. None when no part does:
    a name is never made up."""
    for source in (title, heading):
        if not source:
            continue
        for part in (p.strip() for p in _PARTS.split(source[:200])):
            if (
                part
                and not _GENERIC.search(part)
                and not _DEPT.match(part)
                and _LABISH.search(part)
            ) and re.search(r"\w{3,}", _LABISH.sub(" ", part)):  # "Group" alone names nothing
                return part[:80]
    return None


_TRAINEE = re.compile(
    r"post-?doc|post-?doctoral|\bstudent|\bcandidate\b|\bgraduate\b|\bfellow\b|\bintern\b|"
    r"research\s+(?:associate|scientist|staff|specialist|assistant|fellow)",
    re.IGNORECASE,
)
_FACULTY = re.compile(
    r"professor|lecturer|\bdirector\b|\bchair\b|\bdean\b|\bprovost\b|investigator|"
    r"group leader|senior fellow",
    re.IGNORECASE,
)


def is_trainee(role: str | None) -> bool:
    """Whether an academic title is a postdoc, student or research staff (not faculty): the
    lab they list is their PI's, not their own."""
    return bool(role) and bool(_TRAINEE.search(role or "")) and not _FACULTY.search(role or "")


def check_lab(site: Site, person: Person, lab_name: str | None) -> str:
    """ "verified" when a page names the person as the lab's lead (their family name is in the
    lab's title or heading, or beside PI / director / professor), "mismatch" when the family
    name is nowhere on the site, the title is a department page, or the lab is named for
    someone else and nothing ties the person to it, "pi_lab" for that last case when the
    person is a postdoc, student or research staff AND the site names them in full (probably
    their PI's lab), else "unverified"."""
    parts = surnames(person.name)
    if not parts or not site.pages:
        return "unverified"
    home = site.pages[0]
    top = _fold(" ".join(filter(None, (labsite.title_of(home.html), lab_name))))
    host = (urlsplit(site.final_url or site.url).hostname or "").lower()
    seen = " ".join(p.text + " " + (labsite.title_of(p.html) or "") for p in site.pages)
    in_chicago = "chicago" in _fold(seen) or host.endswith("uchicago.edu")
    folded_seen = _fold(seen)
    sure = in_chicago or full_name_on(folded_seen, person.name, role=True)
    if any(mentions(top, x) for x in parts):
        return "verified" if sure else "unverified"
    for page in site.pages:
        if labsite.listed_as_lead(page.blocks, lambda b: full_name_on(_fold(b), person.name)):
            return "verified" if in_chicago else "unverified"
        for block in page.blocks:
            folded = _fold(block)
            for surname in parts:
                for found in re.finditer(rf"(?<![a-z]){re.escape(surname)}(?![a-z])", folded):
                    at = found.start()
                    if _PI_ROLE.search(block[max(0, at - 80) : at + len(surname) + 80]):
                        return "verified" if sure else "unverified"
    own_host = in_chicago and any(
        len(x) >= 4 and x in host for x in parts
    )  # examplegroup.uchicago.edu
    if not any(mentions(_fold(" ".join(p.text for p in site.pages)), x) for x in parts):
        return "verified" if own_host else "unverified"  # else analyze() withholds the pages
    title = labsite.title_of(home.html) or ""
    if _DEPT.match(title.strip()):
        return "mismatch"
    named = _EPONYM.match(lab_name or "")
    if named and _fold(named.group(1)) not in _fold(person.name):
        # "pi_lab" only when the lab site names the person in full (a member of it)
        if is_trainee(person.role) and full_name_on(folded_seen, person.name):
            return "pi_lab"
        return "mismatch"
    return "verified" if own_host else "unverified"


_STATUS_FLAG = {
    "dead": "the lab link is dead ({why})",
    "unreachable": "the lab link did not load ({why})",
    "empty": "the lab site has no readable text ({why})",
    "blocked": "the lab site was not read: blocked ({why})",
}


def _unread_check(site: Site, person: Person) -> str:
    """The lab check for a site that could not be read as a lab: dead, or (a short page such as
    a one-screen homepage) whatever its own few lines say about the person."""
    if site.status == "dead":
        return "dead"
    return check_lab(site, person, None) if site.status == "empty" else "unverified"


def analyze(site: Site, person: Person, today: date, *, ask: Runner | None = None) -> LabCrawl:
    """The ``LabCrawl`` for ``person`` from a read of their lab site."""
    if site.status != "ok" or not site.pages:
        why = site.error or "no page could be read"
        flag = _STATUS_FLAG.get(site.status, "the lab site was not read ({why})")
        return LabCrawl(
            lab_url=site.url,
            checked=today,
            status=site.status,
            signal="unread",
            flags=(flag.format(why=why),),
            lab_check=_unread_check(site, person),
        )
    pages = site.pages
    parts = surnames(person.name)
    if parts and not any(mentions(_fold(" ".join(p.text for p in pages)), x) for x in parts):
        # the pages never name this person: whatever they say is about someone else's lab
        why = f"the lab site never names “{parts[0].title()}”: its pages were not used"
        return LabCrawl(
            lab_url=site.url,
            checked=today,
            status=site.status,
            signal="unread",
            pages=len(pages),
            read=tuple(p.url for p in pages),
            title=labsite.title_of(pages[0].html),
            flags=(f"{why} (this may be someone else's lab)",),
        )
    verdict = _verdict(pages)
    by = "code"
    if verdict.signal == "none found" and ask is not None:
        asked = ask_ai(ask, pages)
        if asked is not None:
            verdict, by = asked, "ai"
    current, alumni, _, _ = _listing(pages)
    home = pages[0]
    name = lab_name_of(labsite.title_of(home.html), labsite.first_heading(home.html))
    personal = name is None and not any(p.scan.has_member_heading for p in pages)
    note: list[str] = []
    if personal and verdict.signal in ("has undergrads", "past undergrads"):
        # a personal page (a CV, a homepage) names undergraduates the person once supervised,
        # which says nothing about a lab
        verdict = _Verdict("none found", None, None)
        note.append("looks like a personal page, not a lab site: no lab members listed")
    members = {n for p in pages for n in p.scan.members}
    has_list = any(p.scan.has_member_heading for p in pages)
    check = check_lab(site, person, name)
    flags = [*verdict.flags, *note, *accuracy_flags(site, person, check)]
    if check == "mismatch" and not any("never mentions “" in f for f in flags):
        flags.append("the lab site looks like someone else's lab or a department page")
    return LabCrawl(
        lab_url=site.url,
        checked=today,
        status=site.status,
        signal=verdict.signal,
        evidence=verdict.evidence,
        source_url=verdict.source,
        undergrads=current,
        alumni_undergrads=alumni,
        members=len(members) if has_list else None,
        pages=len(pages),
        read=tuple(p.url for p in pages),
        title=labsite.title_of(home.html),
        about=labsite.about_of(home.html, home.text),
        themes=labsite.themes_of(home.html),
        flags=tuple(flags),
        by=by,
        lab_name=name,
        lab_check=check,
    )


# ---- the whole run ------------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """One person to read: item id, their lab link and what we hold about them."""

    id: str
    url: str
    person: Person
    alts: tuple[str, ...] = ()  # other pages of theirs to read when the lab link fails


def targets(items: Iterable[Opportunity]) -> list[Target]:
    """A target for every person (LAB item) with a public lab link, in id order."""
    out: list[Target] = []
    for item in items:
        link = item_lab_url(item) if item.type is OppType.LAB else None
        if not link or not public_url(link):
            continue
        profile = item.profile
        topics = (
            *((profile.one_liner,) if profile and profile.one_liner else ()),
            *((profile.summary,) if profile and profile.summary else ()),
            *item.fields,
        )
        alts = tuple(
            dict.fromkeys(
                u
                for u in (
                    item.contact_url,
                    item.contacts.lab_url if item.contacts else None,
                    item.contacts.research_lab_url if item.contacts else None,
                    profile.lab_url if profile else None,
                )
                if u and public_url(u) and canonical_url(u) != canonical_url(link)
            )
        )
        out.append(
            Target(
                item.id,
                link,
                Person(
                    item.contact_name or item.title,
                    topics,
                    item.departments,
                    (item.contacts.title if item.contacts else None) or None,
                ),
                alts,
            )
        )
    return sorted(out, key=lambda t: t.id)


def due(cache: LabCache, target: Target, today: date, max_age_days: int) -> bool:
    """Whether ``target`` needs a read: never read, link changed, or older than the max age
    (a date in the future counts as stale)."""
    found = cache.get(target.id)
    if found is None or canonical_url(found.lab_url) != canonical_url(target.url):
        return True
    return found.checked > today or today - found.checked > timedelta(days=max_age_days)


def crawl_labs(
    wanted: Sequence[Target],
    get: PageGetter,
    today: date,
    *,
    gate: HostGate,
    workers: int = 8,
    ask: Runner | None = None,
    max_pages: int = MAX_PAGES,
    progress: Callable[[str], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    lab_seconds: float = LAB_SECONDS,
) -> LabCache:
    """Read every lab in ``wanted`` (once per distinct link) with ``workers`` threads; the
    result maps each person's id to their ``LabCrawl``. A crash in one lab is recorded as an
    unreachable lab and never stops the others."""
    groups: dict[str, list[Target]] = {}
    for target in wanted:
        groups.setdefault(canonical_url(target.url), []).append(target)

    def gated(url: str) -> FetchedPage:
        host = (urlsplit(url).hostname or "").lower()
        for attempt in range(3):
            try:
                with gate.slot(host):
                    return get(url)
            except HttpFailure as exc:
                limit = lab_deadline()
                if exc.status != 429 or attempt == 2 or (limit is not None and clock() > limit):
                    raise  # past this lab's time budget: do not wait out a cool-down
                gate.cool(host, 10.0 * (attempt + 1))
        raise AssertionError("unreachable")  # pragma: no cover

    def one(group: list[Target]) -> LabCache:
        first = group[0]
        deadline = clock() + lab_seconds
        _LOCAL.deadline = deadline
        try:
            site = crawl_site(gated, first.url, max_pages=max_pages, deadline=deadline, clock=clock)
        except Exception as exc:  # noqa: BLE001 - one broken site must not stop the run
            site = Site(first.url, "unreachable", f"crashed: {type(exc).__name__}")
        used = site
        if site.status in ("dead", "unreachable", "empty"):
            for alt in first.alts:  # the person's own page stands in for a broken lab link
                if clock() > deadline:
                    break
                try:
                    other = crawl_site(
                        gated, alt, max_pages=max_pages, deadline=deadline, clock=clock
                    )
                except Exception:  # noqa: BLE001, S112 - one broken site must not stop the run
                    continue
                if other.status == "ok":
                    used = other
                    break
        _LOCAL.deadline = None  # nothing below fetches
        out = {t.id: analyze(replace_url(used, t.url), t.person, today, ask=ask) for t in group}
        if used is not site:
            people = {t.id: t.person for t in group}
            out = {k: _stand_in(v, site, used, people[k]) for k, v in out.items()}
        if progress is not None:
            progress(f"{first.url}: {site.status}, {len(site.pages)} pages")
        return out

    result: LabCache = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for part in pool.map(one, list(groups.values())):
            result.update(part)
    return result


def _stand_in(crawl: LabCrawl, lab: Site, page: Site, person: Person) -> LabCrawl:
    """``crawl`` (read from ``page``, the person's own page) as the answer for the broken lab
    link ``lab``: its status and check stay the lab link's, the lab name is dropped."""
    note = f"the lab link failed ({lab.error}); read {page.url} instead"
    check = _unread_check(lab, person)  # judged from the lab link itself, not the stand-in
    return replace(
        crawl, status=lab.status, lab_check=check, lab_name=None, flags=(note, *crawl.flags)
    )


def replace_url(site: Site, url: str) -> Site:
    """``site`` as read for the person whose own link is ``url`` (people sharing a lab link
    differ only in spelling of the URL)."""
    return replace(site, url=url)


def attach(items: list[Opportunity], cache: LabCache) -> list[Opportunity]:
    """Each LAB item with the crawl read from its current lab link (a crawl of an older link is
    not attached); everyone else as given."""
    out: list[Opportunity] = []
    for item in items:
        found = cache.get(item.id)
        link = item_lab_url(item) if item.type is OppType.LAB else None
        if found is not None and link and canonical_url(found.lab_url) == canonical_url(link):
            item = replace(item, lab_crawl=found)
        out.append(item)
    return out


# ---- the cache file -----------------------------------------------------------------------

DEFAULT_PATH = Path("data/labcrawl.json")


def load_cache(path: Path, *, warnings: list[str], today: date) -> LabCache:
    """``{"version": 1, "crawls": {id: crawl}}``. Missing file: empty. A corrupt file (or any
    malformed entry) is moved aside with a warning, like the other caches."""
    raw = load_versioned(path, "crawls", dict, today, warnings)
    if not raw:
        return {}
    try:
        cache: LabCache = {}
        for key, value in raw.items():
            crawl = lab_crawl_from_json(value)
            if crawl is None:
                raise TypeError("crawl is null")
            cache[key] = crawl
        return cache
    except (KeyError, ValueError, TypeError):
        back_up_corrupt(path, today, warnings)
        return {}


def save_cache(path: Path, cache: LabCache) -> None:
    """Atomically write the cache."""
    payload = {k: lab_crawl_to_json(cache[k]) for k in sorted(cache)}
    atomic_write_json(path, {"version": STATE_VERSION, "crawls": payload})
