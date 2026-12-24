"""Core data models for the atelier pipeline."""

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from typing import Literal
from urllib.parse import urlsplit

from atelier.person_names import looks_like_name, parse_lab


class DeadlineKind(StrEnum):
    REAL = "real"
    PLACEHOLDER = "placeholder"
    UNCONFIRMED = "unconfirmed"
    NONE = "none"


class OppType(StrEnum):
    LAB = "lab"
    POSITION = "position"
    FUNDING = "funding"
    EVENT = "event"


class Status(StrEnum):
    ACTIVE = "active"
    PAST = "past"
    DISMISSED = "dismissed"


class SourceFailure(Exception):
    """Raised when a data source cannot be fetched or parsed."""


ORIGINS = ("parser", "openalex", "ai", "directory", "catalogue", "reporter")


# "welcomes": the lab invites undergraduates; "has": a roster or bio line shows undergraduates
# (no invitation; the profiles gate no longer produces it, kept for old data and the crawl
# signal); "past": only former undergraduates or an old quote (``quote_year`` before the
# current academic year); "no": it says it does not take them (``collectors.profiles``).
UndergradPolicy = Literal["welcomes", "has", "past", "no", "not_mentioned"]
UNDERGRAD_POLICIES: tuple[UndergradPolicy, ...] = ("welcomes", "has", "past", "no", "not_mentioned")
CoverageStatus = Literal["ok", "failed", "empty", "skipped"]


@dataclass(frozen=True)
class Quote:
    """Text found literally on the page at ``url`` (verified by us before it is kept)."""

    text: str
    url: str


@dataclass(frozen=True)
class Grant:
    """One active public award (NSF or NIH) with the person as PI at the University of
    Chicago. ``amount`` is whole US dollars (None when the API gives none); ``end`` is the
    award's end date (never before the day it was fetched); ``fiscal_year`` the latest US
    fiscal year the project was funded in (NIH RePORTER; None when not known)."""

    source: str
    title: str
    amount: int | None
    end: date
    url: str
    fiscal_year: int | None = None


@dataclass(frozen=True)
class DatedWork:
    """One publication with its OpenAlex publication date and its page (the DOI, else the OpenAlex
    record; None in records saved before links were kept)."""

    title: str
    date: date
    url: str | None = None


@dataclass(frozen=True)
class Fact:
    """One thing a program page states about who can apply: ``kind`` ("years", "citizenship",
    "uchicago", "gpa", "major", "mentor"), the ``tag`` shown in "who can apply", the verbatim
    ``quote`` it rests on and ``by`` ("code" or "ai")."""

    kind: str
    tag: str
    quote: str
    by: str


PERK_KINDS = ("travel", "stipend", "housing", "credits", "prize", "fee_waiver", "equipment")
TRAVEL_VALUES = ("full", "partial", "none")
FUNDED_KINDS = frozenset({"travel", "stipend", "housing", "credits"})
PROVENANCES = ("page", "web-fetch (Claude)", "deep research")


@dataclass(frozen=True)
class Perk:
    """Something a program gives regardless of fit (``atelier.assess``): ``kind`` is one of
    ``PERK_KINDS``; ``value`` is "full", "partial" or "none" for travel (None otherwise);
    ``amount`` the sum as the page writes it ("$5,000", "$20/hour"); ``provider`` the credit
    provider ("AWS", "OpenAI"); ``quote`` the verbatim sentence; ``by`` "code" or "ai"."""

    kind: str
    quote: str
    by: str
    value: str | None = None
    amount: str | None = None
    provider: str | None = None

    @property
    def funds(self) -> bool:
        """Whether this perk pays for something (travel, stipend, housing or credits)."""
        return self.kind in FUNDED_KINDS and self.value != "none"


@dataclass(frozen=True)
class Standing:
    """How open a program is to a current first-year undergraduate, 1-5 (``atelier.assess``):
    5 explicitly for first-years or all undergraduates; 4 undergraduates, no year limit stated;
    3 unclear, or eligible but aimed at older students; 2 strongly favours juniors, seniors or
    graduate students, or asks for experience a first-year rarely has; 1 excludes them.
    ``reason`` is one line; ``quote`` the verbatim sentence it rests on (None only for
    "nothing stated"); ``by`` "code", "ai" or "catalogue"."""

    score: int
    reason: str
    quote: str | None
    by: str


@dataclass(frozen=True)
class Round:
    """One application round of a program: the ``day`` it closes, a ``word`` for it ("early",
    "second") and, when the program states the time, the exact instant ``at`` (ISO-8601 with its
    offset; ``day`` is then the date it names)."""

    day: date
    word: str = ""
    at: str | None = None

    def last_day(self) -> date:
        """The last date here on which it is open: 11:59 PM anywhere on Earth is the next day."""
        return datetime.fromisoformat(self.at).astimezone().date() if self.at else self.day


def round_to_show(rounds: tuple[Round, ...], today: date) -> Round:
    """The next round still open on ``today``, else the last one."""
    return next((r for r in rounds if r.last_day() >= today), rounds[-1])


@dataclass(frozen=True)
class PageReading:
    """What re-reading an item's own page (``url``, on ``checked``) showed (``atelier.confirm``).
    ``deadline`` is the application deadline the page states, with its verbatim ``deadline_quote``
    (``deadline_by``: "code" or "ai"); ``closed_quote`` is the sentence saying applications are
    closed. ``first_year`` ("yes", "no" or "unclear") is read from ``facts`` and
    ``first_year_quote`` is the quote that decides it. Facts always carry a quote found on the
    page; nothing is recorded without one.

    ``deadline_at`` is the deadline's exact instant (ISO-8601 with offset; None when the page
    states no time and zone) with ``deadline_text`` (the verbatim sentence giving the time) and
    ``deadline_note`` (what was assumed; ``atelier.deadline_time``). ``standing`` is the 1-5
    "open to a first-year" score and ``perks`` what the program pays for (``atelier.assess``).
    ``provenance`` is one of ``PROVENANCES``: "page" (atlr read the page itself and found every
    quote on it), "web-fetch (Claude)" (atlr could not read the page; a web-enabled model call
    read ``source_url`` and atlr could not re-check its quotes) or "deep research" (imported
    from a deep-research answer). ``unreadable`` says why no page could be read (then nothing
    else is known). ``tried`` is the last day atlr tried the page again and kept this reading
    (a failed fetch, or a page that no longer names the program); None: not since ``checked``."""

    checked: date
    url: str
    deadline: date | None = None
    deadline_quote: str | None = None
    deadline_by: str | None = None
    closed_quote: str | None = None
    first_year: str = "unclear"
    first_year_quote: str | None = None
    facts: tuple[Fact, ...] = ()
    deadline_at: str | None = None
    deadline_text: str | None = None
    deadline_note: str | None = None
    standing: Standing | None = None
    perks: tuple[Perk, ...] = ()
    provenance: str = "page"
    source_url: str | None = None
    unreadable: str | None = None
    tried: date | None = None


@dataclass(frozen=True)
class DigestItem:
    """One line of the AI "What's relevant for you" list; ``url`` is always one of the
    candidate URLs the model was given."""

    text: str
    url: str


@dataclass(frozen=True)
class LabProfile:
    """Deep profile of a professor's lab (filled by the AI profile step, re-checked about every
    60 days). Quotes carry the URL of the page they appear on literally; ``undergrad_policy``
    is "no" only when the lab explicitly says it will not take undergraduates and "welcomes" only
    when it says it takes them; any other mention of undergraduates keeps its
    ``undergrad_quote`` with "not_mentioned".
    ``email`` is the verified public address (cached so later runs keep it).
    ``title`` (the person's academic title) and ``awards`` are verified quotes, host-ruled like
    ``own_words``. ``digest`` is the cached AI digest, valid while ``digest_key`` equals the hash
    of the current candidate set and ``digest_checked`` is younger than the profile max-age.
    ``one_liner`` is the AI-written line (at most 80 characters, no name, role, obvious opener
    or restated field) saying what the person is working on now, valid while ``one_liner_key``
    equals the hash of its inputs and model (``atelier.enrich.one_liner``); an empty or refused line is
    kept as None with its key (the site then shows no line).
    ``stub`` marks a placeholder profile made only to hold a one-liner written from recent
    paper titles (no AI profile yet: the profiler treats it as due). ``quote_year`` is the
    latest year that dates ``undergrad_quote`` ("updated 2025", "summer 2026", "2024-25";
    None: no such year). ``departure_claim`` holds the
    summary sentences that said the person left UChicago without citing a source: they are
    taken out of ``summary`` and kept here for the status check and for review."""

    lab_url: str | None
    summary: str | None
    own_words: str | None
    own_words_url: str | None
    tags: tuple[str, ...]
    undergrad_quote: str | None
    undergrad_quote_url: str | None
    undergrad_policy: UndergradPolicy
    strict_rule_quote: str | None
    strict_rule_url: str | None
    checked: date
    email: str | None = None
    title: Quote | None = None
    awards: tuple[Quote, ...] = ()
    digest: tuple[DigestItem, ...] = ()
    digest_key: str | None = None
    digest_checked: date | None = None
    one_liner: str | None = None
    one_liner_key: str | None = None
    one_liner_model: str | None = None  # the model that wrote ``one_liner`` (None: unrecorded)
    # The model last asked for this line, even when its empty answer kept the old line: a
    # model that has had its try is not asked again until the input changes (None: unrecorded).
    one_liner_tried: str | None = None
    stub: bool = False
    quote_year: int | None = None
    departure_claim: str | None = None


LAB_SIGNALS = (
    "has undergrads",
    "welcomes",
    "not taking",
    "past undergrads",
    "none found",
    "unread",
)
LAB_STATUSES = ("ok", "dead", "unreachable", "blocked", "empty")
LAB_CHECKS = ("verified", "mismatch", "pi_lab", "dead", "unverified")


@dataclass(frozen=True)
class LabCrawl:
    """What a read of the lab's own website found (``atelier.enrich.labcrawl``).

    ``signal`` is one of ``LAB_SIGNALS``: "welcomes" (the lab says it takes or welcomes
    undergraduates), "has undergrads" (undergraduates are listed as members or alumni, or the
    lab says it has worked with them), "past undergrads" (only former undergraduates or old
    news: the lab has taken them before), "not taking" (it says it does not), "none found" (the
    pages read say nothing) or "unread" (no page could be read: see ``flags``). ``evidence`` is a quote of at most 160 characters copied from the
    page at ``source_url``. ``undergrads`` counts the current undergraduates listed,
    ``alumni_undergrads`` the former ones, ``members`` the current members listed (None: the
    pages have no member list we could read). ``pages`` is how many pages were read and
    ``read`` their URLs. ``status`` is one of ``LAB_STATUSES`` ("dead": the link gives 404/410;
    "unreachable": it did not load; "blocked": the site refuses robots or automated reads;
    "empty": no readable text). ``title`` is the lab home page's title, ``about`` a sentence in
    the lab's own words, ``themes`` its research list. ``flags`` are accuracy warnings against
    what we hold (dead link, a site that never mentions the person, another topic...). ``by`` is
    "code" or "ai" (the model read the page text the code could not classify).
    ``lab_name`` is the lab's name cleaned from its site's title or heading (None when the site
    gives none: never guessed). ``lab_check`` is one of ``LAB_CHECKS``: "verified" (the site
    names this person as its PI or lead), "mismatch" (it is someone else's lab or a generic
    department page), "pi_lab" (the person is a postdoc, student or research staff and the link
    is their PI's lab, named for the PI: not a mismatch), "dead" (the link is broken) or "unverified" (could not tell)."""

    lab_url: str
    checked: date
    status: str
    signal: str
    evidence: str | None = None
    source_url: str | None = None
    undergrads: int = 0
    alumni_undergrads: int = 0
    members: int | None = None
    pages: int = 0
    read: tuple[str, ...] = ()
    title: str | None = None
    about: str | None = None
    themes: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    by: str = "code"
    lab_name: str | None = None
    lab_check: str = "unverified"

    @property
    def evidence_kind(self) -> str:
        """ "summary" when ``evidence`` was assembled by the crawler ("Listed under ...: name"),
        else "quote" (words found on the page)."""
        return "summary" if (self.evidence or "").startswith("Listed under ") else "quote"


@dataclass(frozen=True)
class Enrichment:
    """Research enrichment of one item (Task 10d). Everything is optional: an item without
    enrichment still renders. ``similar``/``collaborators`` are faculty ids, ``talks`` event
    ids, ``funding_routes`` program ids. ``grants_checked`` is True when the grant APIs were
    queried for the person (so an empty ``grants`` means "none found", not "no data").
    ``prestige`` is on a 0-1 scale and equals the sum of the contributions in
    ``prestige_parts`` (component, contribution, human-readable value).

    Freshness (``collectors.openalex``): ``last_work_date`` is the date of the latest OpenAlex
    work seen with a publication date, ``last_work_year`` the latest year with any work
    (OpenAlex ``counts_by_year``), ``works_24mo`` the works in the last 24 months (None: OpenAlex
    was not asked; yearly counts only count whole calendar years inside the window, so it can
    undercount) and ``recent_works_dated`` the newest works with their dates. ``large_collab``:
    the OpenAlex profile publishes like a large collaboration (very many works a year, e.g.
    detector author lists), so its h-index and citations say little about the person.

    ``works_checked``, ``grants_checked_on`` and ``citations_checked`` are the days the person was
    looked up (``enrich.facts``, ``enrich.grants``, ``collectors.openalex``). None: nobody has
    looked, so an empty list says nothing."""

    title: str | None = None
    h_index: int | None = None
    citations: int | None = None
    grants: tuple[Grant, ...] = ()
    awards: tuple[Quote, ...] = ()
    similar: tuple[str, ...] = ()
    collaborators: tuple[str, ...] = ()
    talks: tuple[str, ...] = ()
    funding_routes: tuple[str, ...] = ()
    digest: tuple[DigestItem, ...] = ()
    prestige: float | None = None
    prestige_parts: tuple[tuple[str, float, str], ...] = ()
    grants_checked: bool = False
    last_work_date: date | None = None
    last_work_year: int | None = None
    works_24mo: int | None = None
    recent_works_dated: tuple[DatedWork, ...] = ()
    large_collab: bool = False
    works_checked: date | None = None
    grants_checked_on: date | None = None
    citations_checked: date | None = None


MAX_DATED_WORKS = 5


def _latest(*days: date | None) -> date | None:
    return max((d for d in days if d is not None), default=None)


def _newer_grant(a: Grant, b: Grant) -> Grant:
    return b if (b.fiscal_year or 0, b.end) > (a.fiscal_year or 0, a.end) else a


def merge_extras(a: Enrichment | None, b: Enrichment | None) -> Enrichment | None:
    """Two copies' enrichment as one, for merges of the same person (people audit: an
    OpenAlex copy and a directory or RePORTER copy must not lose each other's freshness or
    grants). Field-wise: the newest ``last_work_date`` and ``last_work_year``, the larger
    ``works_24mo``, ``recent_works_dated`` united by title (each at its newest date, with a link
    if either has one, newest first, at most ``MAX_DATED_WORKS``), ``grants`` united by (source, title) keeping the
    latest fiscal year, ``grants_checked``/``large_collab`` if either, the later day of each
    check. Every other field is
    ``a``'s. Either side None gives the other unchanged."""
    if a is None or b is None:
        return a if b is None else b
    dated: dict[str, DatedWork] = {}
    for w in (*a.recent_works_dated, *b.recent_works_dated):
        old = dated.get(w.title, w)
        dated[w.title] = DatedWork(w.title, max(w.date, old.date), old.url or w.url)
    works = sorted(dated.values(), key=lambda w: w.date, reverse=True)[:MAX_DATED_WORKS]
    grants: dict[tuple[str, str], Grant] = {}
    for g in (*a.grants, *b.grants):
        key = (g.source, g.title)
        grants[key] = _newer_grant(grants[key], g) if key in grants else g
    years = [y for y in (a.last_work_year, b.last_work_year) if y is not None]
    counts = [n for n in (a.works_24mo, b.works_24mo) if n is not None]
    return replace(
        a,
        last_work_date=_latest(a.last_work_date, b.last_work_date),
        last_work_year=max(years, default=None),
        works_24mo=max(counts, default=None),
        recent_works_dated=tuple(works),
        grants=tuple(grants.values()),
        grants_checked=a.grants_checked or b.grants_checked,
        large_collab=a.large_collab or b.large_collab,
        works_checked=_latest(a.works_checked, b.works_checked),
        grants_checked_on=_latest(a.grants_checked_on, b.grants_checked_on),
        citations_checked=_latest(a.citations_checked, b.citations_checked),
    )


# Where a lab link came from (``Contacts.lab_status``): printed on the person's own profile
# page (or their lab page), only found by a web search (the user should check it), or supplied
# by a hand-checked lab-site research file (``atelier.enrich.lab_research``).
LAB_FROM_PAGE = "on profile page"
LAB_FROM_SEARCH = "unverified (found by search)"
LAB_FROM_RESEARCH = "from lab-site research"
# ... or a link on their profile page whose text is a lab's own name, with nothing that says the
# lab is theirs ("Lantern Lab"): usually their lab, sometimes a former or a collaborator's one.
LAB_NAMED_ON_PAGE = "unconfirmed (named on profile page)"
LAB_UNCONFIRMED = (LAB_FROM_SEARCH, LAB_NAMED_ON_PAGE)  # shown with a warning, evidence of nothing
# ... or from the user's own list of who leads which lab (``atelier.enrich.labs_file``).
LAB_VERIFIED = "verified by hand"


@dataclass(frozen=True)
class Contacts:
    """Contact details read from a person's public pages (``atelier.enrich.contacts``).

    ``email`` is printed on ``email_url`` (their profile or lab page) and its local part matches
    their name; it is never guessed. ``lab_url`` is their lab or personal site, with
    ``lab_status`` ``LAB_FROM_PAGE`` or ``LAB_FROM_SEARCH``. ``page_url`` is the profile page
    read, ``page_read`` whether it was read successfully (so "nothing found" is real), ``title``
    their academic title as printed there (the lab check reads it as ``labcrawl.Person.role``;
    a trainee title only when written right after their name), ``research_text`` whether the page describes
    their research ("research interests", "her lab studies"), ``checked`` the day it was read,
    ``lab_name`` the lab's name as its page titles it (never guessed; see ``atelier.labname``),
    or, with ``lab_name_status`` ``LAB_VERIFIED``, as the hand-verified list gives it (then
    ``lab_status`` is ``LAB_VERIFIED`` too when the list gives the lab's site).
    ``undergrads`` (one of ``LAB_SIGNALS``) and ``undergrad_quote`` come only from lab-site
    research (``atelier.enrich.lab_research``): what the lab's site was found to say about
    undergraduates, a fallback the page shows when neither the crawl nor the profile says.
    ``research_lab_url`` is the researched lab link (the crawler's alternative when it is not
    the lab link) and ``research_email`` the researched address, used only when no page or
    profile gives one (never copied into ``contact_email``)."""

    email: str | None = None
    email_url: str | None = None
    lab_url: str | None = None
    lab_status: str | None = None
    page_url: str | None = None
    title: str | None = None
    page_read: bool = False
    research_text: bool = False
    checked: date | None = None
    lab_name: str | None = None
    undergrads: str | None = None
    undergrad_quote: str | None = None
    research_lab_url: str | None = None
    research_email: str | None = None
    lab_name_status: str | None = None


@dataclass(frozen=True)
class DeadlineClaim:
    """One source's statement of an item's deadline: the date, how sure we are of it, the
    quote and page it came from and the source (registry name or collector) that read it.
    Kept on an item while its sources disagree (``normalize.merge_duplicates``); a single claim
    (never shown) records a date that a program page filled (``normalize.refresh_deadline``)."""

    deadline: date
    kind: DeadlineKind
    quote: str | None
    url: str
    source: str


@dataclass(frozen=True)
class Coverage:
    """One unit (directory or hand-checked page) in the coverage panel: how many people were
    found there, or why it failed, was empty, or was skipped."""

    unit: str
    url: str
    status: CoverageStatus
    people: int
    note: str


@dataclass(frozen=True)
class Opportunity:
    """One record. Events store their event date in ``deadline`` (the site labels it).

    ``sources`` names the registry sources or collectors that produced the item; ``origin``
    says how it was extracted (one of ORIGINS); ``general`` marks items open to all fields.
    ``departments`` lists the faculty directories (units) a person appears on; ``profile`` is
    the person's deep lab profile, if one has been made; ``extras`` the research enrichment
    (prestige, grants, connections, digest), if any. ``former_ids`` are ids this item had in
    earlier runs (newest first; set by ``carry_over`` when it matches a re-keyed item by URL),
    so the page can move the user's tracking from an old id to the current one.
    ``merged_ids`` are ids of duplicate records folded into this one (e.g. a person the AI
    read off a roster, joined to their directory entry): the page moves stars, notes and
    statuses saved under them to this item, but never a not-for-me, and a dismissal of a
    merged id never dismisses this item (unlike ``former_ids``).
    ``source_snapshot`` is the date of the Wayback Machine snapshot the item was read from when
    the live page was walled (None: read live); such an item is unconfirmed (``from_snapshot``).
    ``saved_copy``: that copy is a page the user saved from their own Chrome (``atelier
    ingest``), not a Wayback Machine snapshot.
    ``link_status`` holds ``(url, status)`` pairs for links the link check found broken,
    wrong-landing or bot-blocked (``atelier.links.apply_links``; set only for the site data).
    ``deadline_claims`` lists each source's date while two sources disagree (earliest first);
    the item then shows the earliest (upcoming) date as unconfirmed. Empty when they agree.
    ``faculty_check`` (OpenAlex-only people; ``atelier.faculty_check``) says why the person is
    shown: "listed" (name on a UChicago people page), "affiliation" (OpenAlex says UChicago,
    unverified), "tracked" (kept for the user's tracking, unverified) or "kept" (the tracking
    file could not be read, so nobody was hidden; unverified). None for everyone else.
    ``faculty_status`` (people only; ``atelier.appointments``): "core", "elsewhere", "adjunct",
    "emeritus", "visiting", "non_tenure_line" or "unverified"; non-core people carry a short
    ``faculty_note`` ("primary appointment elsewhere: Example State University"), as do core
    joint appointees ("Argonne joint appointment"). The site pins non-core people in a
    separate group at the bottom. ``status_note`` is the reason for the status in a few words
    ("profile page gone; lab now at Rice"; people-audit contract).
    ``contacts`` (people only; ``atelier.enrich.contacts``): email and lab link read from the
    person's own pages. ``research_active`` (``atelier.researchers``): True with
    ``research_evidence`` (short reasons) when a research signal fired, False only when every
    check answered and none fired, or when OpenAlex answered and shows no work in the
    ``recent_years`` window ("quiet"); None when unknown (never hidden).
    ``speakers`` (talks only; ``atelier.collectors.talks``): the display names of the swept
    people who speak at this event; when set, only they get the talk in their connections.

    Opportunity-catalogue fields (``atelier.catalogue``, the AISafety.com feed; None/False on
    everything else, so the site degrades gracefully): ``category`` (one of
    ``catalogue.CATEGORIES``), ``organisation``, ``description`` (one line), ``eligibility``
    (free text), ``first_year`` ("yes", "no" or "unclear": can a first-year apply this
    cycle?), ``verified`` (ISO date the official page was read, or "unverified"),
    ``open_status`` (one of ``catalogue.OPEN_STATUSES``; "next_year" is the watchlist),
    ``cadence`` (when an undated program recurs), ``page_changed`` (the date the page check saw
    the official page change since it was last read: re-verify the date), ``opp_type`` (one of
    the configured opportunity types, e.g. "hackathon"; ``catalogue.infer_opp_type`` fills it
    for other items when the site data is written) and ``apply_url`` (the direct application
    page, when known) with ``apply_source`` ("page": read on the official page; "search":
    found by a web search, e.g. for a page that blocks automated reading). ``rounds``: every round
    of a program that has several, in order; ``deadline`` is the next one still open
    (``normalize.next_round``). ``starts``: the day the program itself begins, where the catalogue
    states it; the page also gets the day that a record says in full (``program_dates.program_start``).
    Site-only fields, set when the site data is written (``atelier.recommend``) and never
    saved in the state: ``rec_level`` ("red": act this week, "yellow": worth a look, or None),
    ``rec_why`` (one-line reason), ``application`` (one of the user's chosen applications),
    ``stage`` (its stage, e.g. "not started"), ``kit`` (the file name of its kit in
    ``local/applications/``; never its contents) and ``reading`` (the page re-read that
    confirmed its deadline and eligibility, ``atelier.confirm``) with ``assessment`` (exact
    deadline instant, the 1-5 "open to a first-year" score and the perks, ``atelier.assess``).
    """

    id: str
    type: OppType
    title: str
    source_urls: tuple[str, ...]
    deadline: date | None
    deadline_kind: DeadlineKind
    evidence_quote: str | None
    fields: tuple[str, ...]
    restrictions: tuple[str, ...]
    paid: bool | None
    score: float
    maybe: bool
    status: Status
    first_seen: date
    last_checked: date
    needs_login: bool
    new: bool
    contact_name: str | None
    contact_url: str | None
    contact_email: str | None
    recent_works: tuple[str, ...]
    why_match: str
    sources: tuple[str, ...] = ()
    stale: bool = False
    term: str | None = None
    origin: str = "parser"
    in_directory: bool = False
    general: bool = False
    departments: tuple[str, ...] = ()
    profile: LabProfile | None = None
    extras: Enrichment | None = None
    lab_crawl: LabCrawl | None = None
    former_ids: tuple[str, ...] = ()
    merged_ids: tuple[str, ...] = ()
    source_snapshot: date | None = None
    saved_copy: bool = False
    link_status: tuple[tuple[str, str], ...] = ()
    deadline_claims: tuple[DeadlineClaim, ...] = ()
    faculty_check: str | None = None
    faculty_status: str | None = None
    faculty_note: str | None = None
    status_note: str | None = None
    contacts: Contacts | None = None
    research_active: bool | None = None
    research_evidence: tuple[str, ...] = ()
    speakers: tuple[str, ...] = ()
    category: str | None = None
    organisation: str | None = None
    description: str | None = None
    eligibility: str | None = None
    first_year: str | None = None
    verified: str | None = None
    open_status: str | None = None
    cadence: str | None = None
    page_changed: date | None = None
    rec_level: str | None = None
    rec_why: str | None = None
    fit_tier: str | None = None
    fit_why: str | None = None
    application: bool = False
    stage: str | None = None
    kit: str | None = None
    opp_type: str | None = None
    apply_url: str | None = None
    apply_source: str | None = None
    rounds: tuple[Round, ...] = ()
    starts: date | None = None
    reading: PageReading | None = None
    assessment: "Assessment | None" = None


@dataclass(frozen=True)
class Assessment:
    """The site's summary of one opportunity (``atelier.assess.assess``; site-only, never
    saved in the state). ``deadline_at`` is the exact instant (ISO-8601 with offset; None: date
    only) with ``deadline_text`` (verbatim) and ``deadline_note``; ``open_score`` 1-5 for a
    first-year (``Standing``) with ``open_label``, ``open_reason``, ``open_quote`` and
    ``open_by``; ``citizenship`` the citizenship or residency rule (kept apart from the score)
    with its quote; ``perks`` and ``funded`` (any travel, stipend, housing or credits);
    ``provenance`` ("page", "web-fetch (Claude)", "deep research" or "catalogue"),
    ``confidence`` ("high": atlr read a deadline or first-year quote on the page with code; "medium": a model read it and
    atlr found the quote on the page; "low": atlr could not check the quote, or the page gave neither) and ``source_url``
    (the page the facts come from); ``unreadable`` why atlr could not read the page."""

    open_score: int
    open_label: str
    open_reason: str
    open_quote: str | None
    open_by: str
    provenance: str
    confidence: str
    funded: bool
    perks: tuple[Perk, ...] = ()
    deadline_at: str | None = None
    deadline_text: str | None = None
    deadline_note: str | None = None
    citizenship: str | None = None
    citizenship_quote: str | None = None
    source_url: str | None = None
    unreadable: str | None = None


def from_snapshot(
    item: Opportunity, taken: date, today: date, *, saved: bool = False
) -> Opportunity:
    """``item`` parsed (as of ``taken``) from a copy of its page (an archived snapshot, or
    one the user saved when ``saved``): marked with the copy's date, its deadline downgraded
    to unconfirmed, seen and checked ``today``."""
    kind = (
        DeadlineKind.UNCONFIRMED if item.deadline_kind is DeadlineKind.REAL else item.deadline_kind
    )
    return replace(
        item,
        source_snapshot=taken,
        saved_copy=saved,
        deadline_kind=kind,
        first_seen=today,
        last_checked=today,
    )


# ---- id contract ------------------------------------------------------------------------
#
# The id is the identity used for merging, dismissals and "new" detection. Type is never part
# of it (collectors disagree on types). The rules, applied by ``opportunity_id``:
#   * labs: key_url = canonical contact_url if known, else the OpenAlex author URL;
#   * events with a date: title + event date (a recurring seminar gives one record per date);
#   * everything else: key_url = the item's own page when it has one, else the title scoped by
#     where it was found (e.g. the canonical listing URL), so equal headings on two listings
#     stay apart. A deadline is an attribute (it can be extended), never part of the id.
# A listing-page URL shared by several items must never be used as a key_url.


def canonical_url(url: str) -> str:
    """https, lower-case host, no fragment and no trailing slash (path case and query kept)."""
    parts = urlsplit(url.strip())
    path = parts.path.rstrip("/")
    query = f"?{parts.query}" if parts.query else ""
    return f"https://{parts.netloc.lower()}{path}{query}"


def make_id(
    title: str,
    *,
    date: date | None = None,
    key_url: str | None = None,
    scope: str | None = None,
) -> str:
    """Deterministic id. With ``key_url`` the title (and ``scope``) are ignored: the URL is the
    identity. Otherwise the title is case- and whitespace-insensitive and ``scope`` (e.g. the
    canonical listing URL of a page-less item) keeps equal titles in different places apart.
    ``date`` is appended when given."""
    if key_url:
        key = f"url:{canonical_url(key_url)}"
    else:
        key = f"title:{' '.join(title.lower().split())}"
        if scope:
            key += f"#in={scope}"
    if date is not None:
        key += f"@{date.isoformat()}"
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def opportunity_id(
    type: OppType,
    title: str,
    *,
    date: date | None = None,
    key_url: str | None = None,
    scope: str | None = None,
) -> str:
    """Apply the id contract above (callers pass the right key_url for the type). ``scope``
    applies only to page-less items (no ``key_url``)."""
    if type is OppType.EVENT and date is not None:
        return make_id(title, date=date, scope=None if key_url else scope)
    return make_id(title, key_url=key_url, scope=scope)


# ---- what a mail of the user's says ------------------------------------------------------


def is_mail(source: str) -> bool:
    """Whether a source is the user's inbox (``collectors.inbox.inbox_source``)."""
    return source.startswith(("listserv", "inbox"))


def from_mail(item: Opportunity) -> bool:
    """Whether a mail of the user's names ``item``: its words may be that mail's words, so they
    go to no model call that has web tools."""
    return any(map(is_mail, item.sources))


def only_mail(item: Opportunity) -> bool:
    """Whether nothing but a mail of the user's names ``item``."""
    return from_mail(item) and all(map(is_mail, item.sources))


def given_name(item: Opportunity) -> str | None:
    """What a person's record is called by a source other than a mail, None when only a mail names them.
    Every search atlr sends out by a person's name, and every model call that has web tools, takes the
    name from here."""
    if not from_mail(item):
        return item.contact_name or item.title
    return None if only_mail(item) else item.contact_name


# Sources whose records are people: what stands there is a name, however short or unusual.
LISTS_PEOPLE = ("directory", "openalex", "reporter")


def _persons_name(item: Opportunity) -> str | None:
    """The person a record no mail made stands for: None for a lab that says no more than a surname."""
    if item.contact_name:
        return item.contact_name
    lab = parse_lab(item.title)
    if lab is not None:
        return lab.pi.display if lab.pi is not None else None
    listed = item.origin in LISTS_PEOPLE or looks_like_name(item.title)
    return item.title if listed else None


def named_apart_from_mail(merged: Opportunity, copies: Iterable[Opportunity]) -> Opportunity:
    """``merged``, the record made of ``copies``, a person under the name that a source other than a mail
    gives them. Every function that joins two records ends with this (``tests/test_mail_names.py`` finds
    them all). So ``contact_name`` of somebody a mail names is never the mail's words, and it is all that
    ``given_name`` takes of them."""
    known = [c for c in copies if not from_mail(c) or (c.contact_name and not only_mail(c))]
    if merged.type is not OppType.LAB or not known or not from_mail(merged):
        return merged
    name = next((n for c in known if (n := _persons_name(c))), None)
    return replace(merged, title=name or known[0].title, contact_name=name)


def make_opportunity(
    *,
    type: OppType,
    title: str,
    today: date,
    source_urls: tuple[str, ...] = (),
    id: str | None = None,
    key_url: str | None = None,
    deadline: date | None = None,
    deadline_kind: DeadlineKind | None = None,
    evidence_quote: str | None = None,
    fields: tuple[str, ...] = (),
    restrictions: tuple[str, ...] = (),
    paid: bool | None = None,
    needs_login: bool = False,
    contact_name: str | None = None,
    contact_url: str | None = None,
    contact_email: str | None = None,
    recent_works: tuple[str, ...] = (),
    sources: tuple[str, ...] = (),
    term: str | None = None,
    origin: str = "parser",
    general: bool = False,
) -> Opportunity:
    """Build a fresh record with neutral defaults.

    ``id`` defaults to the id contract: for labs the key is ``key_url``, else ``contact_url``,
    else the first source URL; for other types only an explicit ``key_url`` is used. A dated
    item without ``deadline_kind`` is UNCONFIRMED (never REAL by default).
    """
    if origin not in ORIGINS:
        raise ValueError(f"unknown origin {origin!r}; expected one of {ORIGINS}")
    if id is None:
        if type is OppType.LAB:
            key_url = key_url or contact_url or (source_urls[0] if source_urls else None)
        id = opportunity_id(type, title, date=deadline, key_url=key_url)
    if deadline_kind is None:
        deadline_kind = DeadlineKind.NONE if deadline is None else DeadlineKind.UNCONFIRMED
    return Opportunity(
        id=id,
        type=type,
        title=title,
        source_urls=source_urls,
        deadline=deadline,
        deadline_kind=deadline_kind,
        evidence_quote=evidence_quote,
        fields=fields,
        restrictions=restrictions,
        paid=paid,
        score=0.0,
        maybe=False,
        status=Status.ACTIVE,
        first_seen=today,
        last_checked=today,
        needs_login=needs_login,
        new=False,
        contact_name=contact_name,
        contact_url=contact_url,
        contact_email=contact_email,
        recent_works=recent_works,
        why_match="",
        sources=sources,
        term=term,
        origin=origin,
        general=general,
    )
