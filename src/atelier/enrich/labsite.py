"""Reading a lab's own website (pure code, no network): which of its pages to follow, what it
says about undergraduates, who it lists, and what it says it researches.

The crawl in ``atelier.enrich.labcrawl`` fetches pages; this module only parses them, so every
rule here is testable on a string of HTML.

* ``Scope`` keeps a crawl on the lab's own site: the same registrable domain, except on shared
  hosts (``uchicago.edu``, Google Sites, GitHub Pages...), where it is the same host *and* the
  lab's own path, so a department's people list is never read as one lab's members.
* ``candidate_links`` ranks the links worth following (undergraduate, join and positions
  pages before people/members/team pages).
* ``statement`` finds an explicit sentence about taking or not taking undergraduates.
* ``scan_members`` walks the headings and list items of a page and counts the people listed
  under "Undergraduates" (current, and alumni apart) and under the other current-member
  headings.

Everything returned that is shown to the user is a verbatim slice of the page text
(``page_text``), so a quote can be checked against the page.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import unquote, urldefrag, urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

from atelier.collectors.fetch import BLOCK_TAGS, drop_hidden, page_text
from atelier.models import canonical_url

QUOTE_MAX = 160
BLOCK_MAX = 5000  # a longer block is cut: no real paragraph, and it bounds every regex
MAX_HTML = 1_000_000  # bytes of a page we parse
MAX_TAGS = 20_000  # more elements than this (or nested deeper) is not a lab page
MAX_DEPTH = 300
ABOUT_MAX = 240
MAX_THEMES = 6

# ---- scope -------------------------------------------------------------------------------

# Hosts whose subdomains or paths belong to different people: the crawl stays on the lab's path.
SHARED_DOMAINS = frozenset(
    {
        "uchicago.edu",
        "google.com",
        "github.io",
        "github.com",
        "gitlab.io",
        "wordpress.com",
        "wixsite.com",
        "weebly.com",
        "notion.site",
        "squarespace.com",
        "blogspot.com",
        "netlify.app",
        "vercel.app",
        "medium.com",
        "sites.google.com",
    }
)
_SECOND_LEVELS = frozenset({"co", "ac", "com", "edu", "org", "gov", "net"})
_HOME_NAMES = frozenset({"home", "index", "index.html", "index.htm", "main", "welcome", "en"})
_SKIP_EXT = (
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".zip",
    ".doc",
    ".docx",
    ".ppt",
    ".pptx",
    ".xls",
    ".xlsx",
    ".mp4",
    ".mp3",
    ".xml",
    ".ics",
    ".csv",
    ".css",
    ".js",
    ".bib",
)


def registrable(host: str) -> str:
    """The registrable domain of ``host`` (a small heuristic: the last two labels, three under
    a two-letter country code with a ``co``/``ac``/``com``... second level)."""
    labels = host.lower().rstrip(".").split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVELS:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


@dataclass(frozen=True)
class Scope:
    """Where a crawl may go: ``domain`` (registrable) for an own-domain lab site, or on a shared
    host the exact ``host`` and path ``prefix``."""

    host: str
    domain: str
    prefix: str | None  # None: the whole registrable domain; else host + path prefix only


def _prefix(host: str, path: str) -> str:
    segments = [s for s in path.split("/") if s]
    keep = 2 if host == "sites.google.com" else len(segments)
    segments = segments[:keep]
    while keep > 1 and segments and segments[-1].lower() in _HOME_NAMES:
        segments.pop()
    if segments and segments[-1].lower() in _HOME_NAMES:
        segments.pop()
    return "/" + "/".join(segments) if segments else ""


_PERSONAL_HOSTS = frozenset({"faculty", "home", "people", "profiles", "homes", "personal"})


def _is_personal(host: str, path: str) -> bool:
    """A person's page on a school's site ("home.ttic.edu/~jane/", "faculty.x.edu/jane"): the
    rest of the school's site is not the lab."""
    segments = [x for x in path.split("/") if x]
    return bool(segments) and (
        segments[0].startswith("~") or host.split(".", 1)[0] in _PERSONAL_HOSTS
    )


def lab_scope(url: str) -> Scope:
    """The crawl scope for a lab whose home page is ``url`` (after redirects)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    domain = registrable(host)
    if domain in SHARED_DOMAINS or host in SHARED_DOMAINS or _is_personal(host, parts.path):
        return Scope(host, domain, _prefix(host, parts.path).lower())
    return Scope(host, domain, None)


def in_scope(scope: Scope, url: str) -> bool:
    """Whether ``url`` is a plain http(s) page inside ``scope``."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host or port is not None:
        return False
    if scope.prefix is None:
        return registrable(host) == scope.domain
    if host.removeprefix("www.") != scope.host.removeprefix("www."):
        return False
    path = unquote(parts.path).lower().rstrip("/")
    return path == scope.prefix or path.startswith(scope.prefix + "/") or not scope.prefix


# ---- links worth following ---------------------------------------------------------------

_LINK_RULES: tuple[tuple[int, re.Pattern[str]], ...] = (
    (100, re.compile(r"undergrad|prospective|bachelor", re.IGNORECASE)),
    (
        90,
        re.compile(
            r"\bjoin|opportunit|positions?\b|openings?\b|recruit|\bapply\b|work with us|"
            r"get involved|vacanc|hiring|open positions",
            re.IGNORECASE,
        ),
    ),
    (
        70,
        re.compile(
            r"\bpeople\b|\bmembers?\b|\bteam\b|personnel|\bstudents?\b|who we are|"
            r"our group|the group|\blab members|\bgroup\b|\bstaff\b|\balumni\b",
            re.IGNORECASE,
        ),
    ),
)


def _link_score(text: str, href: str) -> int:
    path = unquote(urlsplit(href).path).replace("-", " ").replace("_", " ").replace("/", " ")
    best = 0
    for score, pattern in _LINK_RULES:
        if pattern.search(text) or pattern.search(path):
            best = max(best, score)
    return best


def candidate_links(html: str, base: str, scope: Scope) -> list[tuple[int, str]]:
    """``(score, url)`` for each in-scope link whose text or address says People / Members /
    Team / Group / Join / Opportunities / Prospective students / Undergraduates / Positions,
    best first (ties in page order), each page once, fragments dropped."""
    seen: set[str] = set()
    found: list[tuple[int, int, str]] = []
    for order, anchor in enumerate(LexborHTMLParser(html).css("a[href]")):
        href = (anchor.attributes.get("href") or "").strip()
        if not href or href.lower().startswith(("mailto:", "tel:", "javascript:")):
            continue
        url = urldefrag(urljoin(base, href))[0]
        if url.lower().split("?")[0].endswith(_SKIP_EXT) or not in_scope(scope, url):
            continue
        text = " ".join(anchor.text(deep=True, separator=" ").split())[:80]
        score = _link_score(text, url)
        key = canonical_url(url)
        if score and key not in seen:
            seen.add(key)
            found.append((score, order, url))
    found.sort(key=lambda f: (-f[0], f[1]))
    return [(score, url) for score, _, url in found]


# ---- statements about undergraduates -----------------------------------------------------

_UG = r"undergrad(?:uate)?s?\b"
_GAP = r"[^.!?]{0,80}?"
_NEG_VERB = (
    r"(?:accept(?:ing)?|tak(?:e|ing)|host(?:ing)?|recruit(?:ing)?|supervis(?:e|ing)|"
    r"mentor(?:ing)?|hir(?:e|ing)|look(?:ing)? for|seek(?:ing)?|consider(?:ing)?|open to|"
    r"offer(?:ing)?|have (?:any )?(?:room|space|capacity|openings?|positions?|slots?|spots?)|"
    r"able to (?:take|accept|host|supervise|mentor|hire)|work(?:ing)? with)"
)
_NEGATIVE = (
    re.compile(
        rf"(?:\b(?:not|never|no longer|unable to|cannot|can not)|n['’]t)\s+(?:currently\s+|"
        rf"presently\s+|be\s+|able to\s+)?{_NEG_VERB}\b{_GAP}\b{_UG}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bno\s+(?:\w+\s+){{0,2}}?{_UG}\s+(?:\w+\s+){{0,2}}?"
        r"(?:positions?|openings?|slots?|spots?|vacanc\w+|opportunit\w+|students?|"
        r"researchers?|assistants?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b{_UG}{_GAP}\b(?:are|is)\s+(?:currently\s+|presently\s+)?(?:not|no longer)\s+"
        r"(?:being\s+)?(?:accept\w*|consider\w*|tak\w+|admit\w*|needed|available|open)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b{_UG}\s+(?:\w+\s+){{0,3}}?(?:positions?|openings?|slots?|spots?|opportunities)"
        r"\s+(?:are\s+|is\s+)?(?:currently\s+|presently\s+)?(?:full|filled|closed|unavailable|"
        r"not available)",
        re.IGNORECASE,
    ),
)
_POSITIVE = (
    re.compile(
        rf"\b(?:we|our (?:lab|group)|the (?:lab|group)|i|lab|group)\b{_GAP}\b(?:welcom|encourag|"
        r"accept|tak(?:e|ing)|host|recruit|mentor|supervis|hir(?:e|ing)|look(?:ing)? for|"
        r"seek|open to|invit|happy to|eager to|always)\w*\b"
        rf"{_GAP}\b{_UG}",
        re.IGNORECASE,
    ),
    re.compile(rf"\b{_UG}{_GAP}\b(?:welcom|encourag|invit)\w*", re.IGNORECASE),
    re.compile(
        rf"\b(?:prospective|interested|motivated|talented|enthusiastic|curious)\s+"
        rf"(?:\w+\s+){{0,2}}?{_UG}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b{_UG}\s+(?:\w+\s+){{0,3}}?(?:positions?|openings?|opportunit\w+)\s+"
        r"(?:are\s+|is\s+)?(?:currently\s+)?(?:available|open)\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:positions?|openings?|opportunit\w+)\s+(?:are\s+)?(?:available\s+)?for\s+"
        rf"(?:\w+\s+){{0,2}}?{_UG}",
        re.IGNORECASE,
    ),
    re.compile(rf"\bif you(?:'re| are)\s+(?:an?\s+)?(?:\w+\s+){{0,3}}?{_UG}", re.IGNORECASE),
    re.compile(
        rf"\b{_UG}{_GAP}\b(?:email|contact|apply|reach out|get in touch|write to)\b", re.IGNORECASE
    ),
)
_PAST = re.compile(
    rf"\b(?:have|has|had)\s+(?:also\s+)?(?:\w+\s+)?(?:mentored|trained|supervised|hosted|"
    rf"advised|worked with)\b{_GAP}\b{_UG}",
    re.IGNORECASE,
)
_NOT_A_NEGATION = re.compile(
    r"\bnot\s+(?:only|just|limited)\b|\bno\s+(?:prior|previous)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Statement:
    """What the page says: ``signal`` "welcomes", "not taking" or "past undergrads" (undergraduates the lab
    had), with the verbatim ``quote``."""

    signal: str
    quote: str


def window(text: str, start: int, end: int, limit: int = QUOTE_MAX) -> str:
    """The sentence around ``text[start:end]`` as a verbatim slice of at most ``limit``
    characters, cut at word boundaries."""
    left = max(text.rfind(c, 0, start) for c in ".!?")
    first = left + 1 if left >= 0 else 0
    if start - first > 100:
        first = start - 100
    cut = [i for i in (text.find(c, end) for c in ".!?") if i >= 0]
    last = min(cut) + 1 if cut else len(text)
    if last - end > 100:
        last = end + 100
    if last - first > limit:
        first = max(first, start - max(0, (limit - (end - start)) // 2))
        last = min(last, first + limit)
    piece = text[first:last]
    if first > 0 and not text[first - 1].isspace() and " " in piece:
        piece = piece.split(" ", 1)[1]
    if last < len(text) and not text[last].isspace() and " " in piece:
        piece = piece.rsplit(" ", 1)[0]
    return piece.strip()


_YEAR = re.compile(r"\b(20\d\d)\b")


_FORMER_START = re.compile(r"(?:former|past|previous|alumni)\b", re.IGNORECASE)


def is_bare_heading(quote: str) -> bool:
    """A short label that ends in a colon, or a heading about former members: not a sentence."""
    text = quote.strip()
    if len(text.split()) <= 8 and text.endswith(":"):
        return True
    if _ALUMNI_HEAD.match(text):
        return True
    return len(text.split()) <= 12 and bool(_FORMER_START.match(text)) and not text.endswith(".")


_INVITING = re.compile(
    r"\b(?:appl(?:y|ications?)|join|welcome\w*|invit\w+|seeking|looking|recruit\w*|accepting|"
    r"open\s+to|interested|contact|e-?mail|host\w*|offers?)\b",
    re.IGNORECASE,
)
_REU_HEAD = re.compile(
    r"\bREUs?\b|research experiences? for undergraduates|"
    r"undergraduate research (?:positions?|opportunit\w+|openings?|assistantships?)",
    re.IGNORECASE,
)


def statements(
    blocks: Iterable[str],
    *,
    past_page: bool = False,
    year: int | None = None,
    headings: frozenset[str] = frozenset(),
) -> list[Statement]:
    """Every explicit sentence about undergraduates in ``blocks`` (the page's text one block
    at a time, see ``segments``), in page order, once each. A sentence that matches both a
    refusal and an invitation counts only as the refusal. On a ``past_page`` (alumni, former
    members) or in a sentence dated before ``year`` (default: this year) nothing is current:
    refusals are dropped and the rest is "past undergrads"."""
    this_year = year if year is not None else date.today().year
    out: list[Statement] = []
    seen: set[str] = set()
    pages = list(blocks)
    for i, text in enumerate(pages):
        if (
            text in headings  # a real <h1>-<h6>, not a bold line or a list item
            and len(text.split()) <= 8
            and _REU_HEAD.search(text)
            and i + 1 < len(pages)
            and _INVITING.search(pages[i + 1])
        ):
            after = pages[i + 1]
            quote = f"{text.rstrip(':')} {after}"[: QUOTE_MAX + 1]
            quote = quote.rsplit(" ", 1)[0] if len(after.split()) >= 5 else ""
            if quote and quote not in seen:
                seen.add(quote)
                old = any(int(y) < this_year for y in _YEAR.findall(text))
                out.append(Statement("past undergrads" if old or past_page else "welcomes", quote))
    for text in pages:
        hits: list[tuple[int, str, str]] = []
        for signal, patterns in (("not taking", _NEGATIVE), ("welcomes", _POSITIVE)):
            for pattern in patterns:
                for m in pattern.finditer(text):
                    if not _NOT_A_NEGATION.search(text[max(0, m.start() - 30) : m.end() + 10]):
                        hits.append((m.start(), signal, window(text, m.start(), m.end())))
        for m in _PAST.finditer(text):
            hits.append((m.start(), "past undergrads", window(text, m.start(), m.end())))
        refused = {q for _, sig, q in hits if sig == "not taking"}
        done = {
            q for _, sig, q in hits if sig == "past undergrads"
        }  # "has mentored": past, not an offer
        for _, signal, quote in sorted(hits):
            if quote in seen or (signal != "not taking" and quote in refused):
                continue
            if signal == "welcomes" and quote in done:
                continue
            if is_bare_heading(quote):
                continue  # "Opportunities for Undergraduate Students:" says nothing yet
            old = any(int(y) < this_year for y in _YEAR.findall(quote))
            if past_page or old:
                if signal == "not taking":
                    continue
                signal = "past undergrads"
            seen.add(quote)
            out.append(Statement(signal, quote))
    return out


_UG_SNIPPET = re.compile(r"undergrad|\bB\.?[SA]\.? students?\b|college students?", re.IGNORECASE)


def undergrad_snippets(blocks: Iterable[str], limit: int = 4) -> list[str]:
    """Up to ``limit`` verbatim sentences (at most 300 characters) that mention undergraduates,
    for the AI fallback."""
    out: list[str] = []
    for text in blocks:
        for m in _UG_SNIPPET.finditer(text):
            piece = window(text, m.start(), m.end(), 300)
            if piece not in out:
                out.append(piece)
            if len(out) >= limit:
                return out
    return out


# ---- people listed -----------------------------------------------------------------------

_UG_HEAD = re.compile(
    r"^(?:(?:current|former|past|previous)\s+)?"
    r"(?:undergrad(?:uate)?s?(?:\s+(?:researchers?|students?|members?|research\s+assistants?|"
    r"interns?|alumni|alumnae|team|group|volunteers?|research))?"
    r"|(?:b\.?[sa]\.?|bachelor'?s)\s+students?|college\s+students?)$",
    re.IGNORECASE,
)
_ALUMNI = re.compile(
    r"\b(?:alumni|alumnae|former|past|previous|graduated|emeriti|visitors?|"
    r"where\s+are\s+they\s+now)\b",
    re.IGNORECASE,
)
_UG_ANY = re.compile(r"undergrad", re.IGNORECASE)
_MIXED_UG = re.compile(
    r"\b(?:masters?|ms|graduate|grad|ph\.?d\.?s?)\b.{0,12}\bundergrad|"
    r"undergrad\w*.{0,12}\b(?:masters?|graduate|grad|ph\.?d\.?s?)\b",
    re.IGNORECASE,
)
_MEMBER_HEAD = re.compile(
    r"^(?:(?:current|lab|group|research|past|former|previous|recent|summer)\s+)*(?:members?|people|team|personnel|"
    r"(?:graduate|grad|ph\.?d\.?|doctoral|masters?|master's|m\.?s\.?)\s+students?|"
    r"students?|postdocs?|post-?doctoral(?:\s+(?:fellows?|researchers?|scholars?))?|"
    r"post-?docs?|research\s+(?:scientists?|associates?|staff|assistants?|fellows?)|staff|"
    r"technicians?|lab\s+managers?|managers?|principal\s+investigators?|"
    r"interns?|researchers?|scientists?|engineers?|fellows?|trainees?|visitors?|"
    r"visiting\s+\w+|collaborators?|affiliates?|associates?|faculty|"
    r"high\s+school\s+students?|junior\s+researchers?)(?:\s+and\s+\w+(?:\s+\w+){0,2})?$",
    re.IGNORECASE,
)
_ALUMNI_HEAD = re.compile(
    r"^(?:former|past|previous|alumni)\b[\w ,/&-]{0,70}\b(?:students?|members?|interns?|"
    r"researchers?|fellows?|postdocs?|visitors?|alumni)$",
    re.IGNORECASE,
)
_NOT_CURRENT = re.compile(
    r"\b(?:visitors?|visiting|collaborators?|affiliates?|faculty)\b", re.IGNORECASE
)
_ROLE_UG = re.compile(
    r"\bundergrad(?:uate)?s?\b|\b(?:B\.S\.|B\.A\.|BS|BA)\s+(?:student|candidate|researcher|"
    r"intern)\b|\bcollege\s+student\b",
    re.IGNORECASE,
)
_ROLE_WORDS = (
    r"(?i:undergrad(?:uate)?s?(?:\s+(?:student|researcher|research\s+assistant|intern|trainee))?"
    r"|(?:B\.?[SA]\.?)\s+(?:student|candidate)|REU(?:\s+student)?|college\s+student)"
)
# "(Example State undergraduate)", "Undergraduate Student": the role right after the name, or alone
_ROLE_AFTER = re.compile(rf"^(?:[A-Z][\w.&-]*\s+){{0,3}}?{_ROLE_WORDS}\b")
_SINGULAR = re.compile(
    r"(?i:undergrad(?:uate)?(?:\s+(?:student|researcher|research\s+assistant|intern|trainee))?)"
    r"\s*[)\]]?$"
)
_ROLE_LABEL = re.compile(rf"^[(\[]?\s*(?:[A-Z][\w.&-]*\s+)?{_ROLE_WORDS}\s*[)\]]?$")
_PARTICLES = frozenset({"van", "de", "der", "den", "von", "da", "di", "del", "bin", "al", "el"})
_NOT_NAME = frozenset(
    {
        "researcher",
        "researchers",
        "summer",
        "open",
        "position",
        "job",
        "jobs",
        "lab",
        "laboratory",
        "group",
        "research",
        "team",
        "students",
        "student",
        "university",
        "department",
        "institute",
        "center",
        "centre",
        "chicago",
        "alumni",
        "members",
        "people",
        "join",
        "contact",
        "news",
        "publications",
        "teaching",
        "about",
        "home",
        "none",
        "current",
        "former",
        "undergraduates",
        "undergraduate",
        "graduate",
        "postdocs",
        "postdoc",
        "welcome",
        "we",
        "our",
        "the",
        "and",
        "for",
        "of",
        "in",
        "to",
        "a",
        "an",
        "is",
        "are",
        "with",
        "at",
        "on",
        "professor",
        "associate",
        "assistant",
        "scientist",
        "fellow",
        "school",
        "college",
        "science",
        "sciences",
        "engineering",
        "email",
        "website",
        "present",
        "interested",
        "applicants",
        "positions",
        "opportunities",
        "projects",
        "project",
        "software",
        "data",
        "physics",
        "biology",
        "chemistry",
        "mathematics",
        "computer",
        "statistics",
        "medicine",
        "neuroscience",
    }
)
_TITLES = re.compile(r"^(?:dr|prof|professor|mr|ms|mrs|mx)\.?\s+", re.IGNORECASE)
_NAME_END = re.compile(r"\s{0,3}(?:[,;|(\u2013\u2014:]|\s-\s|\s{1,3}is\s{1,3}|\s{1,3}was\s{1,3})")
_TOKEN = re.compile(r"[A-Z][\w'’.-]*$|[A-Z]\.$")
_ITEM_TAGS = frozenset({"li", "tr", "p", "dd", "dt", "figcaption"})
_CARD_CLASS = re.compile(r"member|person|people|profile|bio|student|card|team", re.IGNORECASE)


def name_of(text: str) -> str | None:
    """The person's name at the start of a list item ("Jurek Q. Doe, BS student" -> "Jurek Q.
    Doe"), None when the text does not start like a name."""
    head = _NAME_END.split(_TITLES.sub("", text.strip()[:120]), maxsplit=1)[0].strip()
    tokens = head.split()
    if not 2 <= len(tokens) <= 4 or len(head) > 40:
        return None
    for token in tokens:
        low = token.lower().strip(".")
        if low in _PARTICLES:
            continue
        if low in _NOT_NAME or not _TOKEN.match(token) or any(ch.isdigit() for ch in token):
            return None
        if token.isupper() and len(token) <= 3 and "." not in token:
            return None  # "AM Quill": a site title, not a person
    return " ".join(tokens)


@dataclass
class MemberScan:
    """The people a page lists. ``undergrads`` / ``undergrad_alumni`` are names; ``members``
    are the names under current-member headings (undergraduates included, alumni and
    visitors not). ``heading`` is the raw text of the first undergraduate heading found and
    ``evidence`` that heading followed by the first people listed under it, as the page
    text has them."""

    undergrads: list[str] = field(default_factory=list)
    undergrad_alumni: list[str] = field(default_factory=list)
    members: list[str] = field(default_factory=list)
    has_member_heading: bool = False
    alumni_evidence: str | None = None
    alumni_first: str | None = None
    ug_first: str | None = None
    heading: str | None = None
    evidence: str | None = None


def _clean_heading(text: str) -> str:
    return re.sub(r"\s*[\(\[]\s*\d+\s*[\)\]]\s*$", "", text).strip(" :-\u2013\u2014\u2022").strip()


_WHERE_NOW = re.compile(r"where\s+are\s+they\s+now\??", re.IGNORECASE)


def _is_heading_text(text: str) -> bool:
    clean = _clean_heading(text)
    if clean and len(clean) <= 90 and _ALUMNI_HEAD.match(clean):
        return True  # "Former MSc Students, Interns, Visiting and Undergraduate Students"
    if not clean or len(clean) > 45:
        return False
    if _WHERE_NOW.fullmatch(clean):
        return True
    return bool(_UG_HEAD.match(clean) or _MEMBER_HEAD.match(clean) or _ALUMNI.fullmatch(clean))


def _has_inner(node: LexborNode, selector: str) -> bool:
    """Whether ``node`` has a descendant matching ``selector`` (``css`` also returns the node
    itself when it matches)."""
    return any(inner != node for inner in node.css(selector))


def _link_groups(tree: LexborHTMLParser) -> frozenset[int]:
    """The parents holding at least three links (counted once, in one pass)."""
    counts: dict[int, int] = {}
    for link in tree.css("a"):
        parent = link.parent
        if parent is not None:
            counts[parent.mem_id] = counts.get(parent.mem_id, 0) + 1
    return frozenset(k for k, n in counts.items() if n >= 3)


def _is_item_node(node: LexborNode, link_groups: frozenset[int] = frozenset()) -> bool:
    if node.tag == "a":  # a group of links, one per person: "<div><a>Ailsa</a><a>Bo</a>...</div>"
        return node.parent is not None and node.parent.mem_id in link_groups
    if node.tag in _ITEM_TAGS:
        return not _has_inner(node, "li,tr,p,dd,dt")
    if node.tag == "div":
        classes = node.attributes.get("class") or ""
        return bool(_CARD_CLASS.search(classes)) and not _has_inner(node, "li,tr,p,div,dd,dt")
    return False


_PSEUDO_TAGS = frozenset({"p", "div", "span", "strong", "b", "dt", "em"})


_CONTAINER = re.compile(
    r"^(?:(?:current|lab|group|past|former|previous)\s+)?(?:members?|people|team|personnel)$",
    re.IGNORECASE,
)


def _is_section(heading: str) -> bool:
    """A heading that names one kind of member (a peer of the others), not the whole list."""
    return bool(_UG_HEAD.match(heading) or _MEMBER_HEAD.match(heading)) and not _CONTAINER.match(
        heading
    )


def _heading_rank(tag: str, text: str) -> int:
    """1-6 for an ``<h1>``-``<h6>``, 7 for a short bold/paragraph line that is a section name
    ("Postdocs"), else 0."""
    if len(tag) == 2 and tag[0] == "h" and tag[1] in "123456":
        return int(tag[1])
    return 7 if tag in _PSEUDO_TAGS and len(text) <= 90 and _is_heading_text(text) else 0


_INLINE = re.compile(
    r"^(?P<head>(?:current\s+)?undergrad(?:uate)?s?(?:\s+(?:students?|researchers?|members?))?)\s+"
    r"(?P<names>(?:[A-Z][\w'\u2019.-]*\s+){1,7}[A-Z][\w'\u2019.-]*)$",
    re.IGNORECASE,
)


def _inline_list(html: str, scan: MemberScan) -> None:
    """Undergraduates named outside list items: "UNDERGRADUATES Azra Example Bo Sample" in one
    block (a bold label then plain text), or the label in a block of its own followed by one
    block per name. Stops at an alumni heading, so nobody from there is counted."""
    blocks = segments(html)
    for i, block in enumerate(blocks):
        if len(block.split()) <= 4 and _ALUMNI.search(block):
            return
        m = _INLINE.match(block)
        if m is not None:
            words = m.group("names").split()
            names = [" ".join(words[j : j + 2]) for j in range(0, len(words), 2)]
            if len(words) % 2:
                names = [" ".join(words)]
            head = m.group("head")
        elif _UG_HEAD.match(block):
            names = []
            for after in blocks[i + 1 : i + 7]:
                if name_of(after) != after:
                    break
                names.append(after)
            head = block
        else:
            continue
        if not names or any(name_of(n) != n for n in names):
            continue
        scan.undergrads.extend(names)
        scan.ug_first = f"{head} {names[0]}"
        scan.heading = head
        shown = " ".join([head, *names])
        scan.evidence = shown if len(shown) <= QUOTE_MAX else shown[:QUOTE_MAX].rsplit(" ", 1)[0]
        return


_ROLE_LINE = re.compile(
    r"(?:(?:research|postdoctoral|graduate|phd|ph\.d\.|masters?|doctoral)\s+)?"
    r"(?:assistant|student|fellow|associate|researcher|scholar|scientist|postdoc|intern|"
    r"technician)",
    re.IGNORECASE,
)


_GRAD_WORDS = re.compile(r"\b(?:ph\.?d\.?|graduate|masters?|postdoc\w*|doctoral)\b", re.IGNORECASE)
_FORMER_LINE = re.compile(r"^(?:former|past|previous)\s+\w+\s*:", re.IGNORECASE)
_UG_IN_PARENS = re.compile(
    r"(?P<name>(?-i:[A-Z][\w'\u2019.-]{0,30}(?:\s+[A-Z][\w'\u2019.-]{0,30}){1,2}))\s*"
    r"\([^)]{0,80}undergrad[^)]{0,80}\)",
    re.IGNORECASE,
)


def _follows_name(node: LexborNode, name: str) -> bool:
    """Whether ``node`` (not a heading tag) is the element right after the one holding
    ``name``: a role line under a person's name."""
    if (node.tag or "") in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return False
    before = node.prev
    while before is not None and before.tag in ("-text", "#text", "-comment"):
        before = before.prev
    if before is None:
        return False
    return " ".join(before.text(deep=True, separator=" ").split()).startswith(name)


def scan_members(html: str, *, alumni_page: bool = False) -> MemberScan:
    """Walk the page in order, tracking the stack of section headings, and collect the people
    listed under them (see ``MemberScan``)."""
    tree = LexborHTMLParser(html)
    tree.strip_tags(["script", "style", "noscript", "template", "nav", "footer"], recursive=True)
    drop_hidden(tree)
    groups = _link_groups(tree)
    scan = MemberScan()
    stack: list[tuple[int, str]] = []
    seen: dict[str, set[str]] = {"ug": set(), "alumni": set(), "members": set()}
    shown: list[str] = []
    shown_alumni: list[str] = []
    last_pseudo = ""
    raw_heading = ""
    prev: str | None = None

    def record(
        name: str,
        text: str,
        ug_context: bool,
        alumni: bool,
        role: bool,
        *,
        member_context: bool = True,
        heads: list[str] | None = None,
    ) -> None:
        if ug_context or (member_context and role):
            kind = "alumni" if alumni else "ug"
            if name not in seen[kind]:
                seen[kind].add(name)
                (scan.undergrad_alumni if alumni else scan.undergrads).append(name)
                if not alumni and ug_context and scan.heading is None:
                    found = next(
                        (h for h in heads or [] if _UG_HEAD.match(h) or _MIXED_UG.search(h)), None
                    )
                    scan.heading = raw_heading or found
                if not alumni and scan.ug_first is None:
                    scan.ug_first = text
                if not alumni and scan.heading is not None and len(shown) < 1:
                    shown.append(text)
                if alumni and len(shown_alumni) < 4:
                    shown_alumni.append(text)
                if not alumni and scan.heading is None and not scan.evidence:
                    scan.evidence = text  # "Ailsa Leung, undergraduate researcher"
        if (
            member_context
            and not alumni
            and not any(_NOT_CURRENT.search(h) for h in heads or [])
            and name not in seen["members"]
        ):
            seen["members"].add(name)
            scan.members.append(name)

    body = tree.body
    nodes = list(body.traverse(include_text=False)) if body is not None else []
    # a singular "Undergraduate Student" repeated under each name is a role label; once, it is
    # a section heading
    singles = sum(
        1
        for n in nodes
        if (t := " ".join(n.text(deep=True, separator=" ").split()))
        and len(t) <= 40
        and _ROLE_LABEL.match(t)
        and _SINGULAR.search(t)
        and n.tag in _PSEUDO_TAGS | {"li", "td"}
    )
    for node in nodes:
        text = " ".join(node.text(deep=True, separator=" ").split())
        label = (
            prev is not None
            and len(text) <= 40
            and _ROLE_LABEL.match(text) is not None
            and (
                text.startswith(("(", "["))
                or (
                    _SINGULAR.search(text) is not None
                    and (singles >= 2 or _follows_name(node, prev))
                )
            )
        )
        rank = 0 if label or not text else _heading_rank(node.tag or "", text)
        if rank == 7 and prev is not None and _ROLE_LINE.fullmatch(text):
            rank = 0  # "Research Assistant" under a name is that person's role, not a section
        name = None if label else (name_of(text) if text else None)
        if text and not label and node.tag in _ITEM_TAGS:
            bold = node.css_first("strong,b")  # "<p><b>Ailsa Leung <span>Intern</span></b></p>"
            if bold is not None and text.startswith(" ".join(bold.text(deep=True).split())):
                own = " ".join(bold.text(deep=False).split())
                name = name_of(own) or name if own else name
        if rank and not (rank < 7 and name is not None and not _is_heading_text(text)):
            if rank == 7 and text == last_pseudo:
                continue  # <p><b>Postdocs</b></p>: the same heading seen twice
            last_pseudo = text if rank == 7 else ""
            while stack and (stack[-1][0] >= rank or (rank == 7 and _is_section(stack[-1][1]))):
                stack.pop()
            stack.append((rank, _clean_heading(text)))
            prev = None
            scan.has_member_heading = scan.has_member_heading or _is_heading_text(text)
            clean = _clean_heading(text)
            if (_UG_HEAD.match(clean) or _MIXED_UG.search(clean)) and not _ALUMNI.search(text):
                raw_heading = text if not raw_heading or scan.heading is None else raw_heading
            continue
        if not (rank or label or _is_item_node(node, groups)):
            continue  # cards often have no headings at all: a name and a role line
        heads = [h for _, h in stack]
        alumni = alumni_page or any(_ALUMNI.search(h) for h in heads)
        ug_context = any(_UG_HEAD.match(h) for h in heads) or any(
            _MIXED_UG.search(h) or (alumni and _UG_ANY.search(h)) for h in heads
        )  # "Masters & Undergrads"; "Alumni > Masters/Undergraduate Students"
        member_context = ug_context or any(_MEMBER_HEAD.match(h) for h in heads)
        if name is None:
            # "Ailsa Leung" in one block and "Undergraduate Student" / "(Undergraduate)" in the next
            if label and prev is not None:
                record(prev, f"{prev} {text}", ug_context, alumni, True)
            elif _FORMER_LINE.match(text):
                for gone in _UG_IN_PARENS.finditer(text):
                    record(gone.group("name"), gone.group(0), True, True, True)
            elif prev is not None and (bio := _BIO_UG.search(text)):
                said = window(text, bio.start(), bio.end())
                if not _GRAD_WORDS.search(said):  # "college student in the PhD program"
                    record(prev, said, True, alumni, True)
            continue
        prev = name
        role = _ROLE_AFTER.match(text[len(name) :].lstrip(" ,;:(-\u2013\u2014")) is not None
        record(name, text, ug_context, alumni, role, member_context=member_context, heads=heads)
    if scan.heading is not None:
        scan.evidence = " ".join([scan.heading, *shown])
    if not scan.undergrads and not alumni_page:
        _inline_list(tree.html or "", scan)
    if shown_alumni:
        scan.alumni_evidence = " ".join(shown_alumni)
        scan.alumni_first = shown_alumni[0]
    return scan


_YEAR_WORD = r"(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)"
_BIO_UG = re.compile(
    rf"\b(?:I am|I'm|is)\s+(?:currently\s+|now\s+)?(?:an?\s+)?(?:[\w'-]+\s+){{0,2}}?{_YEAR_WORD}[- ]year"
    r"(?:\s+in\s+the\s+College\b|(?:\s+[\w'-]+){0,4}?\s+(?:students?|undergraduates?|majors?)\b)"
    r"|\b(?:I am|I'm|is)\s+(?:currently\s+|now\s+)?(?:an?\s+)?(?:[\w'-]+\s+){0,2}?"
    r"(?:undergraduate|college\s+student)\b"
    rf"|\bjoined\s+(?:the\s+)?(?:lab|group|labs)\s+as\s+(?:an?\s+)?(?:\w+\s+){{0,2}}?{_YEAR_WORD}[- ]year\s+"
    r"(?:undergraduate|student)\b",
    re.IGNORECASE,
)

_DATED = re.compile(
    r"(?P<name>(?:[A-Z][\w'\u2019-]{1,30}|[A-Z]\.)(?: (?:[A-Z][\w'\u2019-]{1,30}|[A-Z]\.)){1,3}),\s+"
    r"(?:[A-Z][\w.&-]{0,30}\s+){0,2}"
    r"(?i:undergrad(?:uate)?|REU(?:\s+student)?)(?:\s+student)?\s+(?P<y1>20\d\d)"
    r"(?:\s*[-\u2013]\s*(?P<y2>20\d\d|[Pp]resent))?"
)


def has_role(text: str) -> bool:
    """Whether ``text`` (a list item) names the person's role as undergraduate."""
    name = name_of(text)
    return (
        name is not None
        and _ROLE_AFTER.match(text[len(name) :].lstrip(" ,;:(-\u2013\u2014")) is not None
    )


def dated_roles(blocks: Iterable[str], *, year: int | None = None) -> list[tuple[bool, str, str]]:
    """``(current, name, piece)`` for roster pieces like "Pell Quarry, Undergraduate 2018-2021":
    current when the years run to this year or "present". ``piece`` is verbatim from the
    block. Only dated pieces are read, so an undated name is left to ``scan_members``."""
    this_year = year if year is not None else date.today().year
    out: list[tuple[bool, str, str]] = []
    for block in blocks:
        text = block[:BLOCK_MAX]
        for m in _DATED.finditer(text):
            end = m.group("y2") or m.group("y1")
            current = end.lower() == "present" or int(end) >= this_year
            out.append((current, m.group("name"), m.group(0)))
    return out


# ---- the lab's own words -----------------------------------------------------------------

_ABOUT = re.compile(
    r"\b(?:research|study|studies|investigat\w+|develop\w+|explor\w+|interested in|focus\w*|"
    r"work on|aims? to|our lab|our group|the lab|laboratory)\b",
    re.IGNORECASE,
)
_RESEARCH_HEAD = re.compile(
    r"research\s+(?:areas?|interests?|themes?|topics?|directions?|projects?|focus)|"
    r"^research$|what we do|our research|areas of (?:research|interest)",
    re.IGNORECASE,
)


def title_of(html: str) -> str | None:
    """The page ``<title>`` (whitespace collapsed, at most 120 characters), or its first
    ``<h1>``."""
    tree = LexborHTMLParser(html)
    for selector in ("title", "h1"):
        node = tree.css_first(selector)
        if node is not None:
            text = " ".join(node.text(deep=True, separator=" ").split())
            if text:
                return text[:120]
    return None


def first_heading(html: str) -> str | None:
    """The text of the first ``<h1>`` (collapsed, at most 120 characters), or None."""
    node = LexborHTMLParser(html).css_first("h1")
    text = " ".join(node.text(deep=True, separator=" ").split()) if node is not None else ""
    return text[:120] or None


def about_of(html: str, text: str) -> str | None:
    """A sentence of the lab's own description of its research: the meta description if it has
    one, else the first sentence of the page text that talks about research (at most
    ``ABOUT_MAX`` characters, verbatim from the visible text when it is one)."""
    tree = LexborHTMLParser(html)
    for selector in ('meta[name="description"]', 'meta[property="og:description"]'):
        node = tree.css_first(selector)
        content = " ".join((node.attributes.get("content") or "").split()) if node else ""
        if len(content) >= 40:
            return content[:ABOUT_MAX]
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if 60 <= len(sentence) <= ABOUT_MAX and _ABOUT.search(sentence):
            return sentence
    return None


def themes_of(html: str) -> tuple[str, ...]:
    """Up to ``MAX_THEMES`` short items (headings or list entries, at most 70 characters) listed
    under the lab's own "Research" / "Research areas" heading."""
    tree = LexborHTMLParser(html)
    out: list[str] = []
    if tree.body is None:  # pragma: no cover - lexbor always creates a body
        return ()
    active: int | None = None
    for node in tree.body.traverse(include_text=False):
        tag = node.tag or ""
        text = " ".join(node.text(deep=True, separator=" ").split())
        if len(tag) == 2 and tag[0] == "h" and tag[1] in "123456":
            level = int(tag[1])
            if _RESEARCH_HEAD.search(text) and len(text) <= 40:
                active = level
            elif active is not None and level <= active:
                active = None
            elif active is not None and 3 <= len(text) <= 70 and text not in out:
                out.append(text)
        elif (
            active is not None
            and tag == "li"
            and 3 <= len(text) <= 70
            and text not in out
            and not _has_inner(node, "li")
        ):
            out.append(text)
    return tuple(out[:MAX_THEMES])


def text_of(html: str) -> str:
    """The page's visible text (``page_text``)."""
    return page_text(html)


def segments(html: str) -> list[str]:
    """The page's visible text one block at a time (paragraph, list item, heading, table
    cell...), each a verbatim slice of ``text_of(html)``; sentences are never joined across
    blocks."""
    tree = LexborHTMLParser(html)
    tree.strip_tags(["script", "style", "noscript", "template"], recursive=True)
    drop_hidden(tree)
    for node in tree.css(BLOCK_TAGS):
        node.insert_before("\n")
        node.insert_after("\n")
    body = tree.body
    raw = body.text() if body is not None else ""
    return [" ".join(line.split())[:BLOCK_MAX] for line in raw.split("\n") if line.strip()]


def in_past_section(blocks: Iterable[str], quote: str) -> bool:
    """Whether ``quote`` sits under an alumni / former / visitors / "where are they now"
    heading: the nearest heading above it (within 30 blocks) says so."""
    lines = [" ".join(b.split()) for b in blocks]
    at = next((i for i, b in enumerate(lines) if quote in b), None)
    if at is None:
        return False
    for line in reversed(lines[max(0, at - 30) : at]):
        if len(line.split()) <= 8 and _is_heading_text(line):
            return bool(_ALUMNI.search(line) or _WHERE_NOW.search(line))
    return False


def in_member_list(blocks: Iterable[str], quote: str) -> bool:
    """Whether ``quote`` sits under a members / students / undergraduates heading (not an
    alumni one): the nearest heading above it, within 30 blocks, says so."""
    lines = [" ".join(b.split()) for b in blocks]
    at = next((i for i, b in enumerate(lines) if quote in b), None)
    if at is None:
        return False
    for line in reversed(lines[max(0, at - 30) : at]):
        if len(line.split()) <= 8 and _is_heading_text(line):
            return not (_ALUMNI.search(line) or _WHERE_NOW.search(line))
    return False


_PI_HEAD = re.compile(
    r"\b(?:faculty|principal investigators?|PIs?|directors?|head|investigators?)\b", re.IGNORECASE
)


def listed_as_lead(blocks: Iterable[str], name_in: Callable[[str], bool]) -> bool:
    """Whether a short block that ``name_in`` accepts (the person's name) sits directly under
    a "Faculty" / "Principal Investigator" / "Director" heading."""
    lines = [" ".join(b.split()) for b in blocks]
    for i, line in enumerate(lines):
        if len(line.split()) > 8 or not name_in(line):
            continue
        for above in reversed(lines[max(0, i - 12) : i]):
            if len(above.split()) <= 4 and _is_heading_text(above):
                if _PI_HEAD.search(above):
                    return True
                break
    return False


def too_complex(html: str) -> bool:
    """Whether the parsed page has more than ``MAX_TAGS`` elements or nests deeper than
    ``MAX_DEPTH`` (counted on the real tree, one pass, stopping at the cap): walking such a page
    is quadratic, so it is not read."""
    # cheap guard first: parsing deeply nested markup is itself quadratic, so never parse more
    # opening tags than we would walk
    if html.count("<") - html.count("</") - html.count("<!") > MAX_TAGS:
        return True
    body = LexborHTMLParser(html).body
    node = body.child if body is not None else None
    count = depth = 1
    while node is not None:
        if not (node.tag or "").startswith("-"):  # an element, not a text/comment node
            count += 1
            if count > MAX_TAGS or depth > MAX_DEPTH:
                return True
        if node.child is not None:
            node, depth = node.child, depth + 1
            continue
        while node is not None and node.next is None:
            node = node.parent
            depth -= 1
            if node is None or (body is not None and node.mem_id == body.mem_id):
                return False
        node = node.next if node is not None else None
    return False


def heading_texts(html: str) -> frozenset[str]:
    """The text of every ``<h1>``-``<h6>`` (whitespace collapsed, at most 80 characters)."""
    tree = LexborHTMLParser(html)
    drop_hidden(tree)
    out = (
        " ".join(n.text(deep=True, separator=" ").split()) for n in tree.css("h1,h2,h3,h4,h5,h6")
    )
    return frozenset(t for t in out if t and len(t) <= 80)
