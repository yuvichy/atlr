"""The run pipeline behind ``atelier run`` / ``atelier profile``.

Everything that touches the outside world is passed in through ``Env`` (HTTP clients, the AI
runner, today's date, the clock, sleep and a step logger) and every file through ``Paths``, so
tests run the whole pipeline against fakes.

Full run, in this order (``FULL_STEPS``; every collector and every enrichment step is
isolated by ``_guard``, so one crashing step, including the AI steps that parse untrusted model
output, becomes a failed source and a warning while the run continues to save the state and
write the site):

1. collect: the opt-in browser step (``fetch = "browser"`` sources rendered in Chrome, handed
   to the steps below through ``BrowserPages``), faculty directories (``collect_faculty``),
   recent work and citations for last run's people (``enrich.facts``: the ones you marked first,
   before anything else spends OpenAlex's day; kept on them by ``keep_facts``),
   OpenAlex labs (``collect_labs``), link
   publications, contacts for OpenAlex-only people (``enrich_contacts``), public pages
   (``collect_public``), the listserv inbox (``read_inbox`` + ``extract_from_page``), AI
   extraction of hint-less pages and AI discovery (with the CCRF pages as places), then the
   curated opportunity catalogue (``opportunities.toml``, ``atelier.catalogue``) with its page
   check (a few official pages re-read politely per run; changed pages are flagged) and the
   AISafety.com feeds (``collectors.aisafety``; switched on in the catalogue);
2. ``merge_duplicates`` (by id, URL and same-site title), then ``fold_into_catalogue`` (copies of
   catalogued programs, by site or organisation plus a fuzzy name) and ``fold_cycles`` (an
   undated listing folded into its next cycle, cohorts of one application into one; both
   counted on the coverage panel as "Opportunity dedupe"), the faculty check for people found
   only through OpenAlex (``check_people``: merged into a people-page record, kept as listed
   or unverified, or hidden into ``data/openalex_unmatched.json``), own program pages read for a
   missing deadline and eligibility tags (``follow_program_pages``; AI items from a listing
   were first given their own page from its links, ``link_own_pages``), ``rank``,
   ``profile_people``, ``write_one_liners`` (the table's "what they work on" line, cached by
   summary hash), enrichment (OpenAlex author stats,
   NSF/NIH grants, upcoming talks by swept people from the UChicago events calendar
   (``collectors.talks``; ``[feeds] uchicago_events`` in the catalogue) and, from the same
   read, campus and club events matching your interests (``collectors.campus_events``; also
   Blueprint's public RSS and club iCal calendars; ``[feeds] campus_events``), connections, digest,
   prestige; rebuilt every run), ``rank`` again;
3. ``carry_over`` (with ``unavailable`` = configured sources that failed, were skipped or were
   not run this run, so their items are kept rather than dropped), then ``tidy`` (gatherings
   typed as events, and the dedupe steps again over the whole list, so carried copies fold too),
   people folded once more now that carried records and lab sites are in (``_dedupe_carried``),
   then ``hide_unchecked``
   (carried OpenAlex-only people without a faculty check are hidden unless tracked);
4. ``apply_placeholders``, 5. ``rank``, 6. ``apply_status``, then past and no-longer-listed
   talks and campus events dropped (``prune_talks``, ``prune_events``) and talks linked to their
   speakers again (``link_talks``);
7. the weekly link check (``atelier.links``: only due links, own budget, cached in
   ``data/links.json``; skipped when ``Env.links`` is None);
8. ``save_state``, ``save_profiles``, ``write_site``; the state keeps the collectors' URLs and
   the site gets the cached link results applied (``apply_links``: redirects replaced, broken
   contact and lab pages dropped or replaced, ``link_status`` marks); then inbox messages are marked seen and
   the run is recorded in ``data/last_run.json`` (with the site's coverage, failures,
   check-by-hand list and warnings, which the light refresh reuses). The full-run date is
   advanced only when the sweep substantially succeeded (``_sweep_succeeded``: at least one
   faculty directory read), so an offline run leaves the next full run due.

The light refresh re-reads only the public program pages (``collect_public``: no topic sweep, no
directories, no AI), reads the sources that no run has read yet (``never_read``: directories, pages
that need the AI, at most ``NEW_SOURCES_A_DAY``), looks up recent work for the people who are due and, every two weeks, grants
(``_facts_step``), reads the local catalogue (edits show at once; no page check) and the UChicago
events calendar with the campus and club events (talks replaced by a successful read,
``merge_talks``; campus events per source read, ``merge_events``), updates the deadlines of items it finds again, adds new ones, recomputes
placeholders and status (after ``tidy`` over the combined list), runs the link check (so links are re-checked about weekly between
full runs) and regenerates the site. A profile backfill applies cached link results only.

If ``claude`` is missing or not signed in, the AI step is recorded as the failed source
``AI discovery`` and the run goes on without it.
"""

import fcntl
import json
import math
import os
import re
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlsplit

import httpx

from atelier import directory
from atelier.apply_kits import list_kits
from atelier.catalogue import (
    DEFAULT_OPP_TYPES,
    Catalogue,
    Problem,
    catalogue_items,
    entry_id,
    load_catalogue,
    refresh_entry,
    typed,
)
from atelier.catalogue import SOURCE_NAME as CATALOGUE_SOURCE
from atelier.collectors.aisafety import FEEDS, collect_aisafety
from atelier.collectors.browser import (
    PAGES_FILE,
    QUEUE_FILE,
    BrowserPages,
    BrowserStep,
    health_line,
    load_queue,
    queue_contact_pages,
    registry_urls,
    save_queue,
    saved_pages,
    stored_contact_pages,
)
from atelier.collectors.campus_events import (
    EventRules,
    EventsRead,
    collect_events,
    interest_terms,
    is_campus_event,
    load_rules,
    merge_events,
    prune_events,
    rules_file,
)
from atelier.collectors.discovery import (
    CCRF_HOST,
    DISCOVERY,
    Runner,
    RunnerError,
    Step,
    ccrf_sources,
    discover,
    extract_from_page,
)
from atelier.collectors.faculty import collect_faculty, join_people, link_publications
from atelier.collectors.fetch import DEFAULT_DELAY, MAX_BYTES, FetchedPage, Fetcher, page_text
from atelier.collectors.inbox import InboxMessage, inbox_source, mark_seen, read_inbox
from atelier.collectors.labstaff import (
    STAFF_LABS,
    collect_lab_staff,
    merge_lab_staff,
    staff_source,
)
from atelier.collectors.listings import attach_listed_people
from atelier.collectors.openalex import (
    MAX_PAGES,
    MAX_PAGES_WITH_KEY,
    AuthorStats,
    apply_author_stats,
    author_institutions,
    author_stats,
    author_urls,
    collect_labs,
    source_name,
)
from atelier.collectors.page_check import LABEL as PAGE_CHECK_LABEL
from atelier.collectors.page_check import changed_pages, check_pages, load_checks, save_checks
from atelier.collectors.profiles import (
    BACKFILL_WARNING,
    ProfileCache,
    follow_former_ids,
    load_profiles,
    profile_people,
    save_profiles,
)
from atelier.collectors.profiles import LABEL as PROFILES_LABEL
from atelier.collectors.programs import LABEL as PROGRAMS_LABEL
from atelier.collectors.programs import follow_program_pages, link_own_pages
from atelier.collectors.programs import trusted as trusted_page
from atelier.collectors.public import (
    LISTING_ADAPTERS,
    Source,
    collect_public,
    enrich_contacts,
    load_sources,
)
from atelier.collectors.reporter import SOURCE as REPORTER_SOURCE
from atelier.collectors.reporter import by_department, collect_reporter
from atelier.collectors.talks import HOME as TALKS_HOME
from atelier.collectors.talks import SOURCE as TALKS_SOURCE
from atelier.collectors.talks import merge_talks, prune_talks, read_calendar, talks_from
from atelier.confirm import (
    DEFAULT_BUDGET as CONFIRM_BUDGET,
)
from atelier.confirm import (
    DEFAULT_MAX_AGE as CONFIRM_MAX_AGE,
)
from atelier.confirm import (
    DEFAULT_MINUTES as CONFIRM_MINUTES,
)
from atelier.confirm import DEFAULT_WEB_BUDGET as CONFIRM_WEB_BUDGET
from atelier.confirm import (
    apply_readings,
    confirm_pages,
    load_readings,
    merge_readings,
    save_readings,
)
from atelier.datadir import DEMO_DIR, PRIVATE_DIR, resolve_data
from atelier.dedupe import fold_cycles, fold_into_catalogue
from atelier.directory_import import FIXES, SurveyReport, collect, read_fixes
from atelier.enrich import facts as person_facts
from atelier.enrich import lab_research, labcrawl, labs_file
from atelier.enrich.connections import apply_connections, link_talks
from atelier.enrich.contacts import (
    CONTACTS_FILE,
    distrust_old_titles,
    load_contacts,
    read_contacts,
    save_contacts,
)
from atelier.enrich.digest import LABEL as DIGEST_LABEL
from atelier.enrich.digest import digest_people
from atelier.enrich.grants import collect_grants, grants_due
from atelier.enrich.one_liner import DEFAULT_BUDGET as ONE_LINER_BUDGET
from atelier.enrich.one_liner import LABEL as ONE_LINER_LABEL
from atelier.enrich.one_liner import write_one_liners
from atelier.enrich.prestige import apply_prestige
from atelier.enrich.thin import ThinReport, enrich_thin
from atelier.enrich.thin import load_cache as load_thin
from atelier.enrich.thin import save_cache as save_thin
from atelier.faculty_check import (
    Hidden,
    check_people,
    hide_unchecked,
    needs_institutions,
    save_unmatched,
    tracked_ids,
)
from atelier.fields import load_fields
from atelier.fit import FitConfig, config_json, load_fit
from atelier.fit import annotate as annotate_fit
from atelier.links import LinkCache, apply_links, check_links, load_links, save_links
from atelier.me.learn import FILE_NAME as LEARNED_FILE
from atelier.me.ratings import export_evidence, export_facts, export_ratings
from atelier.models import (
    LAB_VERIFIED,
    Coverage,
    LabProfile,
    Opportunity,
    OppType,
    PageReading,
    SourceFailure,
    Status,
    canonical_url,
    from_snapshot,
)
from atelier.netguard import public_url, safe_url
from atelier.normalize import apply_placeholders, apply_status, merge_duplicates, refresh_deadline
from atelier.normalize_tidy import tidy
from atelier.orphans import orphan_notes, repair_tracking_orphans
from atelier.people_dedupe import (
    Ambiguous,
    Merge,
    PeopleReport,
    dedupe_people,
    said_same,
    save_report,
    split_conflicts,
)
from atelier.profile import Profile, Researchers, load_profile
from atelier.program_dedupe import ProgramMerge, fold_programs
from atelier.program_dedupe import save_report as save_program_report
from atelier.rank import rank, unverified
from atelier.reach import ReachConfig, load_config, load_rows
from atelier.recommend import LABEL as RECOMMEND_LABEL
from atelier.recommend import annotate, load_recommend
from atelier.researchers import (
    NON_RESEARCH_FILE,
    lookup_works,
    mark_research,
    researchers_only,
    save_non_research,
)
from atelier.server import corrupt_tracking_files, damage_note
from atelier.site import lab_url as site_lab_url
from atelier.site import write_site
from atelier.state import (
    STATE_VERSION,
    atomic_write_json,
    back_up_corrupt,
    carry_over,
    follow_moved,
    is_dismissed,
    keep_marked,
    load_dismissed,
    load_state,
    save_state,
)
from atelier.trip_grants import FILE_NAME as GRANTS_FILE
from atelier.trip_grants import load_trip_grants
from atelier.web_fallback import (
    import_research,
    make_fallback,
    unreadable_items,
    unreadable_prompt,
)
from atelier.worth import WorthInput

ROOT = Path(__file__).resolve().parents[2]
FULL_INTERVAL_DAYS = 14
AI_SOURCE = "AI discovery"
DEDUPE_UNIT = "Opportunity dedupe"
PEOPLE_DEDUPE_UNIT = "People dedupe"
INBOX_SOURCE = "Listserv inbox"
DSI_HOST = "datascience.uchicago.edu"
MAX_CONSECUTIVE_AI_FAILURES = 2
_BACKFILL = re.compile(re.escape(BACKFILL_WARNING).replace(r"\{n\}", r"\d+"))


AI_UNAVAILABLE = "AI step unavailable"


def _stale_after_backfill(warning: str) -> bool:
    """Saved run warnings a profile backfill supersedes: the "not yet profiled" count and the
    run's own profile-, one-liner- and digest-step warnings (e.g. batches lost to a usage
    limit, people without a profile or digest); the backfill makes profiles, one-liners and
    digests and reports its own."""
    return bool(_BACKFILL.fullmatch(warning)) or warning.startswith(
        (PROFILES_LABEL, ONE_LINER_LABEL, DIGEST_LABEL)
    )


def _stale_after_ai_backfill(warning: str) -> bool:
    """As ``_stale_after_backfill``, plus the run's "AI step unavailable" line: a backfill in
    which the AI answered shows the AI works again. (A discovery that did not run stays in the
    failed sources.)"""
    return _stale_after_backfill(warning) or warning.startswith(AI_UNAVAILABLE)


def _stale_link_summary(warning: str) -> bool:
    """A saved link-check summary; a light refresh runs its own check and reports that."""
    return warning.startswith("Link check: ")


FACTS_STEP = "recent work and grants (starred people first)"
# People looked up per run (``enrich.facts``): four a second, about $0.20 and $0.06 of OpenAlex's
# free $1 a day, so the topic sweep and the contacts step after it still have theirs.
FACTS_BUDGET_FULL = 1000
FACTS_BUDGET_LIGHT = 300
# Sources no run has read yet that a light refresh reads, so that a new one does not wait for the
# next full run (``FULL_INTERVAL_DAYS``).
NEW_SOURCES_A_DAY = 15
FULL_STEPS = (
    "collect: browser pages",
    "collect: faculty directories",
    "collect: OpenAlex labs",
    "collect: link publications",
    "collect: contacts for OpenAlex-only people",
    "collect: public pages",
    "collect: listserv inbox",
    "collect: AI extraction of hint-less pages",
    "collect: AI discovery",
    "collect: opportunity catalogue",
    "check: catalogue pages",
    "collect: AISafety.com feeds",
    "merge duplicates",
    "check: OpenAlex-only people are UChicago faculty",
    "program pages (deadlines, eligibility)",
    "rank",
    "profiles",
    "enrich: one-liners",
    "enrich: OpenAlex author stats",
    "enrich: NSF/NIH grants",
    "collect: UChicago talks and campus events",
    "enrich: connections",
    "enrich: digest",
    "enrich: prestige",
    "enrich: contacts and research activity",
    "rank (with profiles and enrichment)",
    "carry over",
    "placeholders",
    "rank",
    "status",
    "check links",
    "save state and profiles",
    "write site",
)
LIGHT_STEPS = (
    "light: re-check program pages",
    "light: read new sources",
    "light: opportunity catalogue",
    "light: UChicago talks and campus events",
    "light: update deadlines",
    FACTS_STEP,
    "placeholders",
    "rank",
    "status",
    "check links",
    "save state",
    "write site",
)

T = TypeVar("T")
_Public = tuple[list[Opportunity], list[str], list[tuple[str, str]]]


# ---- configuration --------------------------------------------------------------------------


@dataclass(frozen=True)
class Paths:
    sources: Path
    profile: Path
    state: Path
    profiles: Path
    dismissed: Path
    inbox: Path
    tracking: Path
    site: Path
    known: Path
    last_run: Path
    lock: Path
    openalex_key: Path
    needs_human: Path
    links: Path
    browser_pages: Path
    openalex_unmatched: Path
    contacts: Path
    non_research: Path
    opportunities: Path
    recommend: Path
    fit: Path
    page_checks: Path
    readings: Path
    people_dedupe: Path
    thin: Path
    program_dedupe: Path
    program_dedupe_light: Path
    me: Path
    events: Path
    events_example: Path
    private: Path  # the folder of the files that never belong in this repository

    @property
    def labcrawl(self) -> Path:
        """The lab-site crawl cache, next to the state file."""
        return self.state.with_name("labcrawl.json")

    @property
    def lab_research(self) -> Path:
        """Hand-researched lab sites (``atelier labcrawl --import``), with the personal files:
        which people were researched says what the user is interested in."""
        return self.profile.with_name(lab_research.FILE_NAME)

    @property
    def labs(self) -> Path:
        """The labs verified by hand (``atelier.enrich.labs_file``): private data."""
        return self.private / labs_file.FILE_NAME

    @property
    def directory(self) -> Path:
        """Every lab and person of the university with sources (``atlr directory import``):
        private data."""
        return self.private / directory.FILE_NAME

    @property
    def good_opportunities(self) -> Path:
        """The last ``opportunities.toml`` that could be read (``catalogue.load_catalogue``)."""
        return self.state.with_name("opportunities.good.toml")

    @property
    def lab_ids(self) -> Path:
        """The labs of the last build, so that a renamed one keeps its marks."""
        return self.state.with_name("labs.json")

    @property
    def reach_rows(self) -> Path:
        """The imported getting-there readings (``atlr reach import``): private data,
        never in ``site/``."""
        return self.private / "reach.jsonl"

    @property
    def reach_config(self) -> Path:
        """Your bases and distances for getting there (``reach.example.toml``)."""
        return self.profile.with_name("reach.toml")

    @property
    def grants(self) -> Path:
        """What you could apply for to pay a trip (``grants.example.toml``)."""
        return self.profile.with_name(GRANTS_FILE)

    @property
    def writing(self) -> Path:
        """The private writing catalogue and application requirements (``GET /api/apply``)."""
        return self.profile.with_name("writing")

    @classmethod
    def under(cls, root: Path, data: Path | None = None) -> "Paths":
        """The standard layout: personal files in ``local/``, generated data in ``data/``, and
        the data files (registry, catalogue, acceptance list) in ``data`` (default: the folder
        ``atelier.datadir.resolve_data`` picks: private data, else the demo). The private files
        live with them, or in ``private-data/`` beside the code when that folder is the code's own
        root or its demo."""
        data = resolve_data(root).path if data is None else data
        return cls(
            sources=data / "sources.toml",
            profile=root / "local" / "profile.toml",
            state=root / "data" / "state.json",
            profiles=root / "data" / "profiles.json",
            dismissed=root / "local" / "dismissed.json",
            inbox=root / "local" / "inbox",
            tracking=root / "local" / "tracking.json",
            site=root / "site",
            known=data / "known.toml",
            last_run=root / "data" / "last_run.json",
            lock=root / "data" / "run.lock",
            openalex_key=root / "local" / "openalex_key",
            needs_human=root / QUEUE_FILE,
            links=root / "data" / "links.json",
            browser_pages=root / PAGES_FILE,
            openalex_unmatched=root / "data" / "openalex_unmatched.json",
            contacts=root / CONTACTS_FILE,
            non_research=root / NON_RESEARCH_FILE,
            opportunities=data / "opportunities.toml",
            recommend=root / "local" / "recommend.toml",
            fit=root / "local" / "fit.toml",
            page_checks=root / "data" / "page_checks.json",
            readings=root / "data" / "readings.json",
            people_dedupe=root / "data" / "people_dedupe.json",
            thin=root / "data" / "thin_enrichment.json",
            program_dedupe=root / "data" / "program_dedupe.json",
            program_dedupe_light=root / "data" / "program_dedupe_light.json",
            me=root / "local" / "me",
            events=root / "local" / "events.toml",
            events_example=root / "events.example.toml",
            private=root / PRIVATE_DIR if data in (root, root / DEMO_DIR) else data,
        )


@dataclass
class Env:
    """The outside world. ``client`` fetches pages and grant APIs (generic User-Agent),
    ``openalex`` talks to OpenAlex (``openalex_keyed``: it sends an API key, so the larger
    budget applies); ``runner`` is the AI step (None: disabled, ``--no-ai``), which gives
    each step the tools it is listed with (``discovery.STEP_TOOLS``);
    ``links`` is the link checker's client (None: no link check, cached results still apply);
    ``clock`` is a monotonic clock (link-check spacing and time budget).
    ``setup_warnings`` (e.g. a key file readable by others) are shown on the Coverage tab.
    ``browser`` is the opt-in Chrome step for ``fetch = "browser"`` sources (None: off)."""

    today: date
    now: datetime
    client: httpx.Client
    openalex: httpx.Client
    runner: Runner | None
    delay: float = DEFAULT_DELAY
    sleep: Callable[[float], None] = time.sleep
    log: Callable[[str], None] = print
    note: Callable[[str], None] = lambda _line: None
    """A line about how a step went that is no warning (``atlr facts`` prints it)."""
    openalex_keyed: bool = False
    setup_warnings: list[str] = field(default_factory=list)
    browser: BrowserStep | None = None
    links: httpx.Client | None = None
    reporter: httpx.Client | None = None
    clock: Callable[[], float] = time.monotonic
    fresh_client: Callable[[], httpx.Client] | None = None
    """A client that keeps no response bodies (the lab crawl reads thousands of pages)."""
    web_runner: Runner | None = None
    """The runner ``atelier confirm`` uses for pages atlr cannot read itself
    (``atelier.web_fallback``); None: off."""
    one_liner_runner: Runner | None = None
    """The runner on the ``one_liners`` model that writes one-liners in full runs and
    profile backfills; None: ``runner`` writes them (dry runs, tests)."""
    problems: list[Problem] = field(default_factory=list)
    """What this run could not use of the files you write (``opportunities.toml``): everything else
    is saved, then ``atlr run`` ends with an error."""
    one_liner_model: str | None = None
    """The model one-liners are written with (``one_liners`` of ``local/models.toml``), saved
    with each line so a new model writes every line again once; None: unrecorded."""


# ---- AI runner guard -------------------------------------------------------------------------


def _one_liner_ai(env: "Env", ai: "GuardedRunner") -> "GuardedRunner":
    """The guarded one-liner runner: ``env.one_liner_runner`` when set, else ``ai``. A main
    guard that already tripped (claude signed out, hung or at its limit) is returned as is,
    so the one-liners inherit its reason instead of a fresh budget of failing calls."""
    if env.one_liner_runner is None or (ai.enabled and not ai.available):
        return ai
    return GuardedRunner(env.one_liner_runner)


def _carry_trip(lines: "GuardedRunner", ai: "GuardedRunner") -> None:
    """Trip ``ai`` when the separate one-liner guard ``lines`` tripped (claude hung, signed
    out or at its limit during the one-liners), so the AI steps after them send no more
    failing calls and the warning names the reason. A failure streak that started but did
    not trip carries over too, so the guards trip after as many failing calls in a row as
    one shared guard would."""
    if lines is ai or not lines.enabled:
        return
    if not lines.available:
        ai.reason = lines.reason
    ai._streak += lines._streak


class GuardedRunner:
    """Wraps the AI runner. After ``MAX_CONSECUTIVE_AI_FAILURES`` failures in a row, or a
    missing ``claude`` binary, the AI step is unavailable for the rest of the run: every further
    call raises at once (so a signed-out ``claude`` costs two quick failures, not one per
    batch). ``None`` gives a disabled runner (``--no-ai``)."""

    def __init__(self, inner: Runner | None) -> None:
        self._inner = inner
        self.enabled = inner is not None
        self.reason: str | None = None if inner is not None else "disabled (--no-ai)"
        self.failures = 0
        self.successes = 0
        self._streak = 0

    @property
    def available(self) -> bool:
        return self.reason is None

    def __call__(self, prompt: str, /, *, step: Step, host: str | None = None) -> str:
        if self._inner is None or self.reason is not None:
            raise RunnerError(f"AI unavailable: {self.reason}")
        try:
            out = self._inner(prompt, step=step, host=host)
        except RunnerError as exc:
            self.failures += 1
            self._streak += 1
            if "not found" in str(exc) or self._streak >= MAX_CONSECUTIVE_AI_FAILURES:
                self.reason = str(exc)
            raise
        self._streak = 0
        self.successes += 1
        return out


# ---- HTTP cache ------------------------------------------------------------------------------

_DROP_HEADERS = ("content-encoding", "content-length", "transfer-encoding")


# Wall-clock seconds for one response body. httpx's read timeout is per chunk, so a server that
# trickles bytes never trips it; this total deadline does.
REQUEST_DEADLINE = 30.0


def _read_capped(
    response: httpx.Response,
    *,
    clock: Callable[[], float] = time.monotonic,
    deadline: float = REQUEST_DEADLINE,
) -> bytes:
    """The decoded body, read in chunks and refused past MAX_BYTES or ``deadline`` seconds. It
    must cap here: this transport reads the body before the Fetcher's own size check ever sees
    it."""
    stop = clock() + deadline
    body = bytearray()
    for chunk in response.iter_bytes():
        body += chunk
        if len(body) > MAX_BYTES:
            response.close()
            raise httpx.ReadError(f"response larger than {MAX_BYTES} bytes")
        if clock() > stop:
            response.close()
            raise httpx.ReadTimeout(f"response body took longer than {deadline:.0f} s")
    return bytes(body)


class CachingTransport(httpx.BaseTransport):
    """Serves repeated GETs of the same URL from memory for one run (200 responses only), so
    the contact lookup and the profile step do not fetch directory and faculty pages twice."""

    def __init__(self, inner: httpx.BaseTransport, *, clock: Callable[[], float] = time.monotonic):
        self._inner = inner
        self._clock = clock
        self._cache: dict[str, tuple[int, list[tuple[str, str]], bytes]] = {}

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        key = str(request.url)
        if request.method == "GET" and key in self._cache:
            status, headers, content = self._cache[key]
            return httpx.Response(status, headers=headers, content=content, request=request)
        response = self._inner.handle_request(request)
        # Every body is read under the deadline, including redirects and errors: httpx would
        # otherwise read those with only its per-chunk timeout.
        content = _read_capped(response, clock=self._clock)
        headers = [(k, v) for k, v in response.headers.items() if k.lower() not in _DROP_HEADERS]
        if request.method != "GET" or response.status_code != 200:
            return httpx.Response(
                response.status_code, headers=headers, content=content, request=request
            )
        self._cache[key] = (response.status_code, headers, content)
        return httpx.Response(
            response.status_code, headers=headers, content=content, request=request
        )

    def close(self) -> None:
        self._inner.close()


# ---- last run record --------------------------------------------------------------------------


@dataclass(frozen=True)
class LastRun:
    """When the last full run and light refresh succeeded, and the site sections of the last
    full run (kept so a light refresh or a profile backfill can regenerate the whole site).
    ``read``: the sources a run has read at least once; ``tried``: the day each was last tried
    (``never_read``)."""

    full: date | None = None
    light: date | None = None
    coverage: list[Coverage] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    needs_check: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    read: list[str] = field(default_factory=list)
    tried: dict[str, date] = field(default_factory=dict)


def _opt_date(value: object) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("date is not a string")
    return date.fromisoformat(value)


def _strings(value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise TypeError("not a list of strings")
    return list(value)


def _pair(raw: object) -> tuple[str, str]:
    values = _strings(raw)
    if len(values) != 2:
        raise ValueError("needs_check entry is not [name, url]")
    return values[0], values[1]


def _coverage(raw: object) -> Coverage:
    if not isinstance(raw, dict):
        raise TypeError("coverage row is not an object")
    row = Coverage(raw["unit"], raw["url"], raw["status"], raw["people"], raw["note"])
    texts = (row.unit, row.url, row.note)
    if not all(isinstance(t, str) for t in texts) or not isinstance(row.people, int):
        raise TypeError("malformed coverage row")
    if row.status not in ("ok", "failed", "empty", "skipped"):
        raise ValueError("unknown coverage status")
    return row


def load_last_run(path: Path, *, today: date, warnings: list[str]) -> LastRun | None:
    """The record, None if missing; a corrupt file is moved aside with a warning (None)."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            raise ValueError("unsupported last-run shape or version")
        pairs = data.get("needs_check", [])
        if not isinstance(pairs, list):
            raise TypeError("needs_check is not a list")
        tried = data.get("tried", {})
        if not isinstance(tried, dict):
            raise TypeError("tried is not an object")
        return LastRun(
            full=_opt_date(data.get("full")),
            light=_opt_date(data.get("light")),
            coverage=[_coverage(c) for c in data.get("coverage", [])],
            failed=_strings(data.get("failed", [])),
            needs_check=[_pair(p) for p in pairs],
            warnings=_strings(data.get("warnings", [])),
            read=_strings(data.get("read", [])),
            tried={name: date.fromisoformat(day) for name, day in tried.items()},
        )
    except (OSError, ValueError, KeyError, TypeError):
        back_up_corrupt(path, today, warnings)
        return None


def save_last_run(path: Path, last: LastRun) -> None:
    atomic_write_json(
        path,
        {
            "version": STATE_VERSION,
            "full": last.full.isoformat() if last.full else None,
            "light": last.light.isoformat() if last.light else None,
            "coverage": [asdict(c) for c in last.coverage],
            "failed": last.failed,
            "needs_check": [list(p) for p in last.needs_check],
            "warnings": last.warnings,
            "read": last.read,
            "tried": {name: day.isoformat() for name, day in last.tried.items()},
        },
    )


def is_due(last: LastRun | None, today: date) -> bool:
    """A full run is due when none has succeeded for ``FULL_INTERVAL_DAYS`` days (or the
    recorded date is in the future, which means the clock or the file is wrong)."""
    if last is None or last.full is None or last.full > today:
        return True
    return (today - last.full).days >= FULL_INTERVAL_DAYS


# ---- lock -------------------------------------------------------------------------------------


class LockBusy(RuntimeError):
    """Another run holds the lock."""


def _holder_text(path: Path) -> str:
    """What holds the lock, from its file ("<pid> <command>"), in words."""
    words = path.read_text(encoding="utf-8", errors="replace").split()  # exists while locked
    holder = words[1] if len(words) > 1 else ""
    if holder == "run":
        return "another atelier run is in progress"
    if holder:
        return f"an `atelier {holder}` session is open"
    return "another atelier command is in progress"


@contextmanager
def run_lock(path: Path, *, holder: str = "run") -> Iterator[None]:
    """An exclusive, non-blocking ``flock`` on ``path`` (released when the process ends, so a
    crashed run never leaves a stale lock). The file names the ``holder`` command, so a
    blocked command can say what it waits for (``LockBusy``)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LockBusy(f"{_holder_text(path)} (lock: {path})") from None
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()} {holder}\n".encode())
        yield
    finally:
        os.close(fd)


@contextmanager
def readings_lock(paths: Paths) -> Iterator[None]:
    """An exclusive, blocking ``flock`` held only while ``data/readings.json`` is read, merged
    and written, so a ``confirm`` run and a deep-research import never overwrite each other's
    readings. Its holders keep it for a moment only, so waiting is safe (unlike ``run_lock``,
    which a whole run holds)."""
    path = paths.lock.with_suffix(".readings.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


# ---- helpers ----------------------------------------------------------------------------------


def blocked_hosts(sources: Iterable[Source]) -> frozenset[str]:
    """Hosts the profile step must never fetch: hosts of manual or gated sources that no
    automatic source uses (bot checks, logins), plus the CCRF and Data Science Institute hosts."""
    sources = list(sources)

    def host(s: Source) -> str:
        return (urlsplit(s.url).hostname or "").lower()

    auto = {host(s) for s in sources if s.automation == "auto" and not s.gated}
    manual = {host(s) for s in sources if s.automation != "auto" or s.gated}
    return frozenset((manual - auto) | {CCRF_HOST, DSI_HOST})


def _listing_urls(sources: Iterable[Source]) -> frozenset[str]:
    return frozenset(u for s in sources for u in (s.url, *s.pages))


def _guard[T](
    name: str, fn: Callable[[], T], fallback: T, failed: list[str], warnings: list[str]
) -> tuple[T, bool]:
    """Run one step; any exception becomes the failed source ``name`` plus a warning."""
    try:
        return fn(), True
    except Exception as exc:  # noqa: BLE001 - one broken step must never stop the run
        _add(failed, name)
        warnings.append(f"{name} failed: {type(exc).__name__}: {exc}")
        return fallback, False


def _add(target: list[str], *names: str) -> None:
    for name in names:
        if name not in target:
            target.append(name)


TRACKING_WARNING = "Your tracking file was unreadable"


def _tracking_warnings(paths: Paths, warnings: list[str]) -> None:
    if damage_note(
        paths.tracking
    ).exists():  # the server put the last good copy back, and the page says so itself
        return
    for aside in corrupt_tracking_files(paths.tracking):
        warnings.append(
            f"{TRACKING_WARNING} and was moved to {aside}; restore it by hand "
            "or import an export, then delete that file."
        )


def _known_urls(items: Iterable[Opportunity]) -> set[str]:
    return {
        canonical_url(u)
        for i in items
        for u in (*i.source_urls, *([i.contact_url] if i.contact_url else []))
    }


def _check_links(
    paths: Paths, env: Env, items: list[Opportunity], failed: list[str], warnings: list[str]
) -> None:
    """The weekly link check (``atelier.links``): only due links, within its own budget,
    guarded like every step (reading and writing the cache included); results are cached in
    ``data/links.json``."""
    client = env.links
    if client is None:
        return

    def check() -> None:
        cache = load_links(paths.links, today=env.today, warnings=warnings)
        found = check_links(
            client, items, cache, env.today, warnings=warnings, sleep=env.sleep, clock=env.clock
        )
        save_links(paths.links, found)

    _guard("Link check", check, None, failed, warnings)


def _site_items(
    paths: Paths,
    items: list[Opportunity],
    today: date,
    failed: list[str],
    warnings: list[str],
) -> list[Opportunity]:
    """The items as the site shows them: cached link results applied (``apply_links``). A
    corrupt cache is moved aside with a warning; an unreadable one (OSError) becomes the
    failed step "Link results" and the site is written without link results. Every
    opportunity without a type gets one inferred from the catalogue's ``[opp_types]`` (``catalogue.typed``); a broken
    catalogue (already reported by the run) falls back to the default types."""
    no_cache: LinkCache = {}
    cache, _ = _guard(
        "Link results",
        lambda: load_links(paths.links, today=today, warnings=warnings),
        no_cache,
        failed,
        warnings,
    )
    catalogue = load_opportunities(paths, [], []) if paths.opportunities.exists() else None
    types = catalogue.opp_types if catalogue is not None else DEFAULT_OPP_TYPES
    no_readings: dict[str, PageReading] = {}
    readings, _ = _guard(
        "Page readings",
        lambda: load_readings(paths.readings, today=today, warnings=warnings),
        no_readings,
        failed,
        warnings,
    )
    read = apply_readings(apply_links(items, cache), readings, today, max_age=CONFIRM_MAX_AGE)
    return _researchers_only(paths, typed(read, types), today, failed, warnings)


def _recommended(
    paths: Paths,
    items: list[Opportunity],
    today: date,
    failed: list[str],
    warnings: list[str],
) -> list[Opportunity]:
    """``items`` with the recommendations and chosen applications of ``recommend.toml``
    (``atelier.recommend``; site-only fields, never saved in the state). It runs after the
    fit tiers, because yellow follows the tier; a broken file is the failed step
    "Recommendations" and the site is written without them."""
    if not paths.recommend.exists():
        return items
    rec, _ = _guard(
        RECOMMEND_LABEL, lambda: load_recommend(paths.recommend), None, failed, warnings
    )
    if rec is None:
        return items
    return annotate(items, rec, today, warnings=warnings)


def _fit(
    paths: Paths, items: list[Opportunity], failed: list[str], warnings: list[str]
) -> tuple[list[Opportunity], dict[str, Any] | None]:
    """The items with their fit tiers (``atelier.fit``; site-only fields) and the config for the
    You page. No ``fit.toml`` means no tiers; a broken one is the failed step "Fit tiers"."""
    if not paths.fit.exists():
        return items, None
    config, ok = _guard("Fit tiers", lambda: load_fit(paths.fit), FitConfig(), failed, warnings)
    if not ok or not config.enabled:
        return items, None
    return annotate_fit(items, config), config_json(config)


def _marks(path: Path) -> dict[str, dict[str, Any]]:
    """Your saved marks (``local/tracking.json``) by id; none without the file. Raises ValueError
    for one that cannot be read, so that nothing of yours is hidden by mistake."""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    records = data.get("items", {}) if isinstance(data, dict) else None
    if not isinstance(records, dict):
        raise ValueError(f"{path.name} is not a tracking file")  # noqa: TRY004
    return {str(i): r for i, r in records.items() if isinstance(r, dict)}


def _worth(paths: Paths, failed: list[str], warnings: list[str]) -> WorthInput | None:
    """What decides which programs are worth your time (``atelier.worth``); None, and the page has no
    choice to offer, while the rules are off and nobody has judged anything. Broken rules are the failed step "Fit tiers"
    already; marks that cannot be read are the failed step "Worth your time"."""

    def read() -> WorthInput | None:
        try:
            fit = load_fit(paths.fit) if paths.fit.exists() else FitConfig()
        except (OSError, ValueError):
            return None
        facts = export_facts(paths.me / "ratings.json")
        if not fit.worth.on and not facts:
            return None
        return WorthInput(
            rules=fit.worth,
            interests=tuple(i.label for i in fit.interests),
            facts=facts,
            marks=_marks(paths.tracking),
            grants=load_trip_grants(paths.grants),  # what is wrong in it: _check_grants
            kits=tuple(list_kits(paths.tracking.with_name("applications"))),
        )

    got, _ = _guard("Worth your time", read, None, failed, warnings)
    return got


GRANTS_LABEL = "Your grants"


def _check_grants(paths: Paths, warnings: list[str], problems: list[Problem]) -> None:
    """What is wrong in ``local/grants.toml``: a warning on Coverage and a problem of the run, as in
    ``opportunities.toml``. The grants that can be read are used."""
    found = load_trip_grants(paths.grants).problems
    warnings += [f"{GRANTS_LABEL}: {p.line()}" for p in found]
    problems += found


def _learned(paths: Paths) -> Path | None:
    """The file with the order learned from your marks (``atelier.me.learn``), while ``[learn]`` in
    ``fit.toml`` is on; None, and the page sorts without it, when it is off or cannot be read."""
    try:
        on = paths.fit.exists() and load_fit(paths.fit).learn.on
    except (OSError, ValueError):  # the failed step "Fit tiers" already
        return None
    return paths.me / LEARNED_FILE if on else None


def _reach(
    paths: Paths, failed: list[str], warnings: list[str]
) -> tuple[list[dict[str, Any]], ReachConfig] | None:
    """The getting-there rows and config for the site (``atelier.reach``); None without
    imported rows (the demo build writes no ``reach``). A broken config or rows file is the
    failed step "Getting there", and the site is written without it."""
    if not paths.reach_rows.exists():
        return None
    got, _ = _guard(
        "Getting there",
        lambda: (load_rows(paths.reach_rows), load_config(paths.reach_config)),
        None,
        failed,
        warnings,
    )
    return got


def _researchers_only(
    paths: Paths, items: list[Opportunity], today: date, failed: list[str], warnings: list[str]
) -> list[Opportunity]:
    """The site's people minus those marked not research-active (``[researchers]
    only_active``), who are written to ``data/non_research_faculty.json``; tracked people
    always stay. Any failure (an unreadable profile, a write error) shows everyone."""

    def split() -> list[Opportunity]:
        config = load_profile(paths.profile).researchers
        tracked = tracked_ids(paths.tracking, [])
        kept, moved = researchers_only(items, tracked, config, warnings)
        if config.only_active:
            save_non_research(paths.non_research, moved, today, config)
        if moved:
            warnings.append(
                f"Researchers only: {len(moved)} people with no research signal are not shown "
                f"(listed in {NON_RESEARCH_FILE}; set [researchers] only_active = false to "
                "show them)"
            )
        return kept

    kept, _ = _guard("Researchers only", split, items, failed, warnings)
    return kept


@dataclass
class _Run:
    """What one full run has gathered so far."""

    paths: Paths
    env: Env
    sources: list[Source]
    profile: Profile
    ai: GuardedRunner
    fetcher: Fetcher
    warnings: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    unread: set[str] = field(default_factory=set)  # non-directory sources not read
    unavailable: set[str] = field(default_factory=set)
    joint_staff: set[str] = field(default_factory=set)
    coverage: list[Coverage] = field(default_factory=list)
    items: list[Opportunity] = field(default_factory=list)
    coauthors: dict[str, set[str]] = field(default_factory=dict)
    author_works: dict[str, set[str]] = field(default_factory=dict)
    author_latest: dict[str, str] = field(default_factory=dict)
    tracked: set[str] | None = field(default_factory=set)
    hidden: list[Hidden] = field(default_factory=list)
    seen: list[InboxMessage] = field(default_factory=list)
    rate_limited: bool = False
    talks_feed: bool = False  # ``[feeds] uchicago_events`` in the catalogue
    campus_feed: bool = False  # ``[feeds] campus_events`` in the catalogue
    campus_sources: set[str] = field(default_factory=set)  # sources of last run's campus events
    browser: BrowserPages | None = None
    people_merges: list[Merge] = field(default_factory=list)  # ``dedupe_people`` this run
    people_groups: dict[str, list[Opportunity]] = field(default_factory=dict)  # survivor: originals
    people_apart: set[str] = field(default_factory=set)  # ids of merges ``split_conflicts`` undid
    dismissed: set[str] = field(default_factory=set)  # ids the user dismissed (local/dismissed)
    said: tuple[tuple[str, str], ...] | None = None  # pairs the user said are one person

    def step(self, name: str) -> None:
        self.env.log(name)

    def page(self, name: str, url: str, *, allow: Callable[[str], bool] | None = None) -> str:
        return self.fetcher.text(name, url, allow=allow)

    def source_pages(self, source: Source) -> list[str]:
        """The HTML of a source for AI extraction: every page the browser rendered for a
        browser source, else our HTTP fetch of its URL."""
        result = self.browser.result(source.name) if self.browser is not None else None
        if result is not None and source.fetch == "browser" and result.status == "ok":
            return list(result.pages.values())
        return [self.page(source.name, source.url)]

    def source_snapshot(self, source: Source) -> date | None:
        """The oldest copy date (Wayback Machine snapshot or saved page) among the pages
        ``source_pages`` gave."""
        result = self.browser.result(source.name) if self.browser is not None else None
        if result is None or source.fetch != "browser" or result.status != "ok":
            return None
        return min(result.snapshots.values(), default=None)


# ---- collection -------------------------------------------------------------------------------


def _live_days(previous: list[Opportunity]) -> dict[str, date]:
    """For each source, the latest day an item of it was read from the live page (never a copy)."""
    days: dict[str, date] = {}
    for item in previous:
        if item.source_snapshot is None and not item.saved_copy:
            for name in item.sources:
                days[name] = max(days.get(name, item.last_checked), item.last_checked)
    return days


def _collect_browser(run: _Run, previous: list[Opportunity]) -> None:
    """Render the ``fetch = "browser"`` sources in Chrome (opt-in; at human pace). Without the
    browser step, the sources with pages the user saved (``atelier ingest``) are still served
    from those copies."""
    run.step(FULL_STEPS[0])
    step = run.env.browser
    if step is None:
        run.browser = saved_pages(run.sources, run.paths.browser_pages, run.env.today)
        return
    if not any(s.fetch == "browser" for s in run.sources):
        return
    nothing = BrowserPages()
    run.browser, _ = _guard(
        "Browser",
        lambda: step(run.sources, run.fetcher, last_live=_live_days(previous)),
        nothing,
        run.failed,
        run.warnings,
    )


def _collect_lab_staff(run: _Run, topics: tuple[str, ...]) -> list[Opportunity]:
    """Argonne and Fermilab staff from OpenAlex (``atelier.collectors.labstaff``). Skipped, with
    the labs reported unavailable (their people are carried), after an HTTP 429 earlier."""
    env = run.env
    failed: list[str] = []
    no_staff: list[Opportunity] = []
    if run.rate_limited:
        failed = [staff_source(lab) for lab in STAFF_LABS]
        run.warnings.append("OpenAlex lab staff: skipped after HTTP 429 earlier this run")
        staff: list[Opportunity] = []
    else:
        staff, ok = _guard(
            "OpenAlex lab staff",
            lambda: collect_lab_staff(
                env.openalex,
                STAFF_LABS,
                topics,
                env.today,
                warnings=run.warnings,
                failed=failed,
                joint=run.joint_staff,
                max_pages=MAX_PAGES_WITH_KEY if env.openalex_keyed else MAX_PAGES,
            ),
            no_staff,
            [],
            run.warnings,
        )
        if not ok:
            failed = [staff_source(lab) for lab in STAFF_LABS]
    _add(run.failed, *failed)
    run.unavailable.update(failed)
    return staff


def _collect_reporter(run: _Run) -> list[Opportunity]:
    """NIH RePORTER PIs: they only add people (unfunded faculty are missing), and never replace
    a directory, whatever the directories returned. Off without ``env.reporter``."""
    client = run.env.reporter
    if client is None:
        return []
    no_people: list[Opportunity] = []
    people, ok = _guard(
        REPORTER_SOURCE,
        lambda: collect_reporter(client, run.env.today, warnings=run.warnings, sleep=run.env.sleep),
        no_people,
        run.failed,
        run.warnings,
    )
    if not ok:
        run.unavailable.add(REPORTER_SOURCE)
    depts = by_department(people)
    top = ", ".join(f"{d} {n}" for d, n in depts.most_common(5))
    run.coverage.append(
        Coverage(
            REPORTER_SOURCE,
            "https://reporter.nih.gov/",
            "ok" if ok and people else "failed" if not ok else "empty",
            len(people),
            "UChicago principal investigators with an NIH project in the last two fiscal years "
            "(adds people; unfunded faculty are missing, so directories stay primary)"
            + (f". Largest departments: {top}" if top else ""),
        )
    )
    return people


def _collect_people(run: _Run, previous: list[Opportunity]) -> None:
    env, today = run.env, run.env.today
    run.step(FULL_STEPS[1])
    no_people: tuple[list[Opportunity], list[Coverage]] = ([], [])
    (directory, coverage), ok = _guard(
        "Faculty directories",
        lambda: collect_faculty(
            env.client, run.sources, today, delay=env.delay, browser=run.browser
        ),
        no_people,
        run.failed,
        run.warnings,
    )
    if not ok:
        # No coverage rows came back: every directory is unavailable (its labs are carried, not
        # dropped), and each one that would have been fetched is a failed source.
        dirs = [s for s in run.sources if s.kind is OppType.LAB]
        run.unavailable.update(s.name for s in dirs)
        _add(run.failed, *(s.name for s in dirs if s.automation == "auto" and not s.gated))
    run.coverage = coverage
    for row in coverage:
        if row.status == "failed":
            _add(run.failed, row.unit)
        elif row.status == "empty":
            run.warnings.append(f"{row.unit}: directory listed no people (empty); check by hand")
        if row.status != "ok":
            run.unavailable.add(row.unit)

    run.step(FULL_STEPS[2])
    # Before the topic sweep: that sweep and the searches after it can use up OpenAlex's day.
    known = _look_up_facts(
        run.paths, env, previous, run.failed, run.warnings, budget=FACTS_BUDGET_FULL
    )
    topics = run.profile.openalex_topics
    oa_failed: list[str] = []
    no_labs: list[Opportunity] = []
    labs, ok = _guard(
        "OpenAlex",
        lambda: collect_labs(
            env.openalex,
            topics,
            today,
            warnings=run.warnings,
            failed=oa_failed,
            coauthors=run.coauthors,
            max_pages=MAX_PAGES_WITH_KEY if env.openalex_keyed else MAX_PAGES,
            author_works=run.author_works,
            author_latest=run.author_latest,
        ),
        no_labs,
        [],
        run.warnings,
    )
    if not ok:
        oa_failed = [source_name(t) for t in topics]
    _add(run.failed, *oa_failed)
    run.unavailable.update(oa_failed)
    run.rate_limited = any("HTTP 429" in w for w in run.warnings)
    staff = _collect_lab_staff(run, topics)
    run.rate_limited = any("HTTP 429" in w for w in run.warnings)
    labs = labs + _collect_reporter(run)

    run.step(FULL_STEPS[3])
    people, _ = _guard(
        "Link publications",
        lambda: link_publications(
            directory,
            labs,
            coauthors=run.coauthors,
            previous_ids={i for p in previous for i in (p.id, *p.former_ids)},
        ),
        directory + labs,
        run.failed,
        run.warnings,
    )
    people = merge_lab_staff(people, staff, joint=run.joint_staff)

    run.step(FULL_STEPS[4])
    linked = [p for p in people if p.in_directory]
    only = [p for p in people if not p.in_directory]
    only, _ = _guard(
        "Contact lookup",
        lambda: enrich_contacts(env.client, only, run.sources, delay=env.delay),
        only,
        run.failed,
        run.warnings,
    )
    run.items = person_facts.keep_facts(linked + only, known, today)


def _collect_public(run: _Run) -> list[Source]:
    """Public pages; returns the hint-less sources left to the AI step."""
    run.step(FULL_STEPS[5])
    pages = [s for s in run.sources if s.kind is not OppType.LAB]
    nothing: _Public = ([], [], [])
    (public, failed, skipped), ok = _guard(
        "Public pages",
        lambda: collect_public(
            run.env.client,
            run.sources,
            run.env.today,
            delay=run.env.delay,
            browser=run.browser,
        ),
        nothing,
        run.failed,
        run.warnings,
    )
    if not ok:
        run.unread.update(s.name for s in pages)
    run.items += public
    _add(run.failed, *failed)
    run.unread.update(failed)
    reasons = dict(skipped)
    run.unread.update(name for name, why in reasons.items() if why != "needs_ai")
    # Directories the browser read but no selector can parse: their people come from the AI.
    browser_labs = [
        s
        for s in run.sources
        if s.kind is OppType.LAB
        and s.selector_hint is None
        and s.adapter is None
        and run.browser is not None
        and run.browser.readable(s)
    ]
    hintless = [s for s in pages if reasons.get(s.name) == "needs_ai"] + browser_labs
    # Pages read with the user's sign-in (Handshake) never go to the AI step.
    for s in hintless:
        if s.login is not None:
            run.unread.add(s.name)
            run.warnings.append(
                f"{s.name}: no postings were parsed from its pages; signed-in pages are never "
                "sent to the AI step, so check it by hand"
            )
    return [s for s in hintless if s.login is None]


def _collect_inbox(run: _Run, previous: list[Opportunity]) -> None:
    run.step(FULL_STEPS[6])
    # Messages are extracted once (then marked seen), so their items never come back from a
    # later run: listserv sources always count as unavailable and their items are carried.
    run.unavailable.update(
        s for p in previous for s in p.sources if s == "listserv" or s.startswith("listserv: ")
    )
    if not run.ai.available:
        return
    errors: list[str] = []
    no_messages: list[InboxMessage] = []
    messages, _ = _guard(
        INBOX_SOURCE,
        lambda: read_inbox(run.paths.inbox, errors=errors),
        no_messages,
        run.failed,
        run.warnings,
    )
    run.warnings += [f"listserv inbox: {e}" for e in errors]
    for msg in messages:
        if not run.ai.available:
            # The guard tripped: later calls are refused without counting as failures, so stop
            # here and leave the remaining messages unseen for the next run.
            break
        before = run.ai.failures
        nothing: list[Opportunity] = []
        found, ok = _guard(
            INBOX_SOURCE,
            partial(
                extract_from_page,
                run.ai,
                msg.text,
                inbox_source(msg),
                run.env.today,
                warnings=run.warnings,
            ),
            nothing,
            run.failed,
            run.warnings,
        )
        run.items += found
        # A message that crashed stays unseen, so the next run tries it again.
        if ok and run.ai.failures == before:
            run.seen.append(msg)


def _extract_pages(run: _Run, hintless: list[Source]) -> None:
    """The AI reads the pages no selector can (``hintless``)."""
    for source in hintless:
        if not run.ai.available:
            run.unread.add(source.name)
            continue
        try:
            pages = run.source_pages(source)
        except SourceFailure as exc:
            run.warnings.append(f"{source.name}: could not fetch the page for AI extraction: {exc}")
            _add(run.failed, source.name)
            run.unread.add(source.name)
            continue
        before = run.ai.failures
        nothing: list[Opportunity] = []
        taken = run.source_snapshot(source)  # an archived copy: read as of its date
        found, ok = _guard(
            source.name,
            partial(
                extract_from_page,
                run.ai,
                " ".join(page_text(html) for html in pages),
                source,
                taken or run.env.today,
                warnings=run.warnings,
            ),
            nothing,
            run.failed,
            run.warnings,
        )
        if taken is not None:
            saved = run.browser is not None and run.browser.from_saved(source.name)
            found = [from_snapshot(i, taken, run.env.today, saved=saved) for i in found]
        found = link_own_pages(found, pages, source)
        run.items += found
        if not ok or run.ai.failures > before:
            run.unread.add(source.name)
        elif source.kind is OppType.LAB:
            _count_people(run, source, found)


def _collect_ai(run: _Run, hintless: list[Source]) -> None:
    run.step(FULL_STEPS[7])
    _extract_pages(run, hintless)
    run.step(FULL_STEPS[8])
    if not run.ai.available:
        run.unavailable.add(DISCOVERY)
        if run.ai.enabled:  # the AI failed before discovery: it did not run
            _add(run.failed, AI_SOURCE)
        return
    before = run.ai.failures
    known = _known_urls(run.items)
    no_finds: list[Opportunity] = []
    found, ok = _guard(
        AI_SOURCE,
        lambda: discover(
            run.ai,
            run.profile,
            known,
            run.env.today,
            fetch=lambda url: run.page(DISCOVERY, url),
            warnings=run.warnings,
            places=[s.url for s in ccrf_sources(run.sources)],
        ),
        no_finds,
        run.failed,
        run.warnings,
    )
    run.items += found
    if not ok or run.ai.failures > before:
        run.unavailable.add(DISCOVERY)
        _add(run.failed, AI_SOURCE)


def load_opportunities(
    paths: Paths, failed: list[str], warnings: list[str], problems: list[Problem] | None = None
) -> Catalogue | None:
    """The opportunity catalogue, or None: no ``opportunities.toml`` (not an error), or one that
    cannot be read when no earlier one was kept. What is wrong with the file is added to
    ``problems`` and ``warnings``; a file that cannot be read at all is the failed source
    ``Opportunity catalogue`` too."""
    if not paths.opportunities.exists():
        return None
    before = len(warnings)
    catalogue, _ = _guard(
        CATALOGUE_SOURCE,
        lambda: load_catalogue(paths.opportunities, last_good=paths.good_opportunities),
        None,
        failed,
        warnings,
    )
    name = paths.opportunities.name
    if catalogue is None:
        found = [Problem(name, w) for w in warnings[before:]]
    else:
        found = list(catalogue.problems)
        warnings += [f"{CATALOGUE_SOURCE}: {p.line()}" for p in found]
        if any(p.id == name for p in found):
            _add(failed, CATALOGUE_SOURCE)
    if problems is not None:
        problems += found
    return catalogue


def _left_out(catalogue: Catalogue, previous: Iterable[Opportunity]) -> list[Opportunity]:
    """What the last run knew of the entries that cannot be read now: they stay as they were."""
    ids = {entry_id(p.id) for p in catalogue.problems} - {entry_id(e.id) for e in catalogue.entries}
    return [i for i in previous if i.id in ids]


def _collect_catalogue(run: _Run, previous: Iterable[Opportunity]) -> Catalogue | None:
    """The curated catalogue's items, marked where the page check saw the official page
    change (a few due pages re-read per run through the polite fetcher; ``page_check``)."""
    run.step(FULL_STEPS[9])
    catalogue = load_opportunities(run.paths, run.failed, run.warnings, run.env.problems)
    _check_grants(run.paths, run.warnings, run.env.problems)
    run.step(FULL_STEPS[10])
    if catalogue is None:
        if CATALOGUE_SOURCE in run.failed:
            run.unavailable.add(CATALOGUE_SOURCE)  # last run's items are carried over
        return None
    known = load_checks(run.paths.page_checks, warnings=run.warnings)
    loaded = catalogue

    def check() -> dict[str, date]:
        found = check_pages(
            lambda url: run.page(PAGE_CHECK_LABEL, url), loaded, known, run.env.today
        )
        save_checks(run.paths.page_checks, found)
        return changed_pages(found)

    changed, _ = _guard(PAGE_CHECK_LABEL, check, changed_pages(known), run.failed, run.warnings)
    run.items += catalogue_items(catalogue, run.env.today, changed=changed)
    run.items += _left_out(catalogue, previous)
    return catalogue


def _collect_feeds(run: _Run, catalogue: Catalogue | None) -> None:
    """The AISafety.com feeds (``[feeds] aisafety = true`` in the catalogue): each feed is its
    own source, so a failed one has its items carried over."""
    run.step(FULL_STEPS[11])
    run.talks_feed = catalogue is not None and catalogue.talks_feed
    run.campus_feed = catalogue is not None and catalogue.campus_feed
    if catalogue is None or not catalogue.aisafety_feed:
        return
    nothing: tuple[list[Opportunity], list[str], list[Coverage]] = ([], [], [])
    (found, failed, coverage), ok = _guard(
        "AISafety.com feeds",
        lambda: collect_aisafety(run.page, run.env.today),
        nothing,
        run.failed,
        run.warnings,
    )
    if not ok:
        failed = [f.source for f in FEEDS]
    run.items += found
    _add(run.failed, *failed)
    run.unavailable.update(failed)
    run.coverage += coverage


CAMPUS_LABEL = "Campus and club events"


@dataclass(frozen=True)
class _EventsResult:
    """The calendar's talks and the campus events of one read. ``talks`` is None when talks
    are off or the calendar failed; ``events`` None when campus events are off or failed as a
    whole; ``unavailable`` names the sources whose last items are kept."""

    talks: list[Opportunity] | None
    talks_coverage: Coverage | None
    events: EventsRead | None
    unavailable: set[str]


def _event_rules(paths: Paths, failed: list[str], warnings: list[str]) -> EventRules | None:
    """``local/events.toml``, else ``events.example.toml``, else no rules; None when the file
    is broken (the failed source ``Campus and club events``)."""
    path = rules_file(paths.events, paths.events_example)
    if path is None:
        return EventRules()
    rules, _ = _guard(CAMPUS_LABEL, lambda: load_rules(path), None, failed, warnings)
    return rules


def _event_terms(paths: Paths, profile: Profile, rules: EventRules) -> tuple[str, ...]:
    """Your interests for events: ``fit.toml`` interests (a broken file counts as none: the fit
    step reports it), ``profile.toml`` include_fields (not weighted 0) and the rules' own."""
    fit: tuple[str, ...] = ()
    if paths.fit.is_file():
        try:
            fit = tuple(t for i in load_fit(paths.fit).interests for t in i.terms)
        except (OSError, ValueError):
            fit = ()
    weights = profile.fit.term_weights
    include = [t for t in profile.include_fields if weights.get(t.lower(), 1.0) > 0]
    return interest_terms(fit, include, rules.interests)


def _calendar_and_events(
    fetch: Callable[[str, str], str],
    *,
    talks_on: bool,
    campus_on: bool,
    people: list[Opportunity],
    known: list[Opportunity],
    campus_sources: set[str],
    paths: Paths,
    profile: Profile,
    today: date,
    failed: list[str],
    warnings: list[str],
) -> _EventsResult:
    """Read the UChicago events calendar once (when talks or campus events are on), then the
    talks by ``people`` and the campus and club events not already in ``known``."""
    unavailable: set[str] = set()
    calendar = None
    if talks_on or campus_on:
        calendar, _ = _guard(
            TALKS_SOURCE, lambda: read_calendar(fetch, today), None, failed, warnings
        )
    talks: list[Opportunity] | None = None
    coverage: Coverage | None = None
    if talks_on and calendar is None:
        unavailable.add(TALKS_SOURCE)
        coverage = Coverage(TALKS_SOURCE, TALKS_HOME, "failed", 0, "calendar feed not read")
    elif talks_on and calendar is not None:
        talks, coverage = talks_from(calendar, people, today)
    events: EventsRead | None = None
    if campus_on:
        rules = _event_rules(paths, failed, warnings)
        if rules is not None:
            terms = _event_terms(paths, profile, rules)
            seen = known + (talks or [])
            events, _ = _guard(
                CAMPUS_LABEL,
                lambda: collect_events(fetch, calendar, rules, terms, today, known=seen),
                None,
                failed,
                warnings,
            )
        if events is None:
            unavailable |= campus_sources
        else:
            _add(failed, *events.failed)
            unavailable |= set(events.failed)
    return _EventsResult(talks, coverage, events, unavailable)


def _collect_talks(run: _Run) -> None:
    """Upcoming talks by the swept people (``collectors.talks``; ``[feeds] uchicago_events``)
    and campus and club events matching your interests (``collectors.campus_events``;
    ``[feeds] campus_events``), from one read of the UChicago events calendar. A failed read
    keeps last run's items (carried over as unavailable sources)."""
    run.step(FULL_STEPS[20])
    if not run.talks_feed and not run.campus_feed:
        return
    found = _calendar_and_events(
        run.page,
        talks_on=run.talks_feed,
        campus_on=run.campus_feed,
        people=[i for i in run.items if i.type is OppType.LAB],
        known=run.items,
        campus_sources=run.campus_sources,
        paths=run.paths,
        profile=run.profile,
        today=run.env.today,
        failed=run.failed,
        warnings=run.warnings,
    )
    run.unavailable |= found.unavailable
    if found.talks_coverage is not None:
        run.coverage.append(found.talks_coverage)
    run.items += found.talks or []
    if found.events is not None:
        run.items += found.events.items
        run.coverage += found.events.coverage


def _count_people(run: _Run, source: Source, found: list[Opportunity]) -> None:
    """A browser-read directory's coverage row gets the number of people the AI extracted."""
    people = sum(i.type is OppType.LAB for i in found)
    if not people:
        run.unavailable.add(source.name)
    run.coverage = [
        replace(row, people=people, status="ok" if people else "empty")
        if row.unit == source.name
        else row
        for row in run.coverage
    ]


def _ai_unavailable(run: _Run) -> None:
    """One warning when the AI guard tripped. "AI discovery" is a failed source only when
    discovery itself failed or did not run (``_collect_ai``), not when a later step hit the
    limit."""
    if run.ai.reason is None or not run.ai.enabled:
        return
    run.warnings.append(
        f"{AI_UNAVAILABLE} ({run.ai.reason}); the AI steps after that point (of listserv "
        "extraction, discovery, profiles, one-liners and digest) were skipped for the rest of "
        "this run. Check that `claude` is installed and signed in."
    )


def _check_faculty(run: _Run, previous: list[Opportunity]) -> None:
    """The faculty check (``atelier.faculty_check``): people found only through OpenAlex are
    merged into a people-page record, kept (listed, affiliation or tracked) or hidden. The
    last-known-institution lookup is skipped after an OpenAlex rate limit (last run's verdicts
    stand in). If the check itself crashes, the items pass unchanged and ``hide_unchecked``
    hides every unchecked OpenAlex-only person after carry-over."""
    run.step(FULL_STEPS[13])
    config = run.profile.faculty_check
    run.tracked = tracked_ids(run.paths.tracking, run.warnings)
    urls = needs_institutions(run.items, run.author_works, config)
    institutions: dict[str, frozenset[str]] = {}
    h_indexes: dict[str, int | None] = {}
    if run.rate_limited and urls:
        run.warnings.append(
            "OpenAlex: rate limit or daily budget hit earlier this run; last known institutions "
            "not looked up (last run's faculty-check verdicts are reused)"
        )
    elif urls:
        institutions, _ = _guard(
            "OpenAlex last known institutions",
            lambda: author_institutions(
                run.env.openalex, urls, warnings=run.warnings, h_indexes=h_indexes
            ),
            institutions,
            run.failed,
            run.warnings,
        )
    items = run.items
    unchanged: tuple[list[Opportunity], list[Hidden]] = (items, [])
    (run.items, run.hidden), _ = _guard(
        "Faculty check",
        lambda: check_people(
            items,
            author_works=run.author_works,
            author_latest=run.author_latest,
            institutions=institutions,
            h_indexes=h_indexes,
            config=config,
            tracked=run.tracked,
            previous={p.id: p.faculty_check for p in previous},
            today=run.env.today,
        ),
        unchanged,
        run.failed,
        run.warnings,
    )


def _tidy(
    items: list[Opportunity],
    today: date,
    listing: Iterable[str],
    failed: list[str],
    warnings: list[str],
) -> list[Opportunity]:
    """The whole list tidied once carried and added items have joined this run's (gatherings
    retyped, repeats folded: ``normalize_tidy.tidy``); a crash keeps the list as it was."""
    out, _ = _guard(
        "Tidy",
        lambda: tidy(items, today=today, listing_urls=listing),
        items,
        failed,
        warnings,
    )
    return out


def _fold_programs(
    items: list[Opportunity],
    report: Path,
    today: date,
    failed: list[str],
    warnings: list[str],
) -> tuple[list[Opportunity], int]:
    """Fold one program listed by several sources into one row (``atelier.program_dedupe``),
    write the report (the full run's ``data/program_dedupe.json``; a light run writes
    ``data/program_dedupe_light.json`` so it never overwrites the full run's) and return the items and how many rows were removed."""
    none: list[ProgramMerge] = []
    (out, merges), _ = _guard(
        "Program dedupe", lambda: fold_programs(items, today=today), (items, none), failed, warnings
    )
    _guard(
        "Program dedupe report",
        lambda: save_program_report(report, merges, today),
        None,
        failed,
        warnings,
    )
    return out, sum(len(m.ids) - 1 for m in merges)


def _dedupe_people(run: _Run, previous: list[Opportunity], *, last: bool = False) -> None:
    """Fold records of one cross-listed person into one (``atelier.people_dedupe``). Runs after
    the faculty check (directory data) and again after the contacts step (emails and lab pages,
    ``last``): merges the new emails contradict are undone first (``split_conflicts``), then
    the report (``data/people_dedupe.json``) and the coverage row are written."""
    if last:
        run.items, split = split_conflicts(run.items, run.people_groups)
        run.people_apart = {o.id for s in split for o in run.people_groups[s]}
        run.people_merges = [m for m in run.people_merges if m.survivor not in split]
    run.items, report = _fold_people(run, run.items, previous, "People dedupe")
    if last:
        _people_report(run, report.ambiguous)


def _fold_people(
    run: _Run, items: list[Opportunity], previous: list[Opportunity], label: str
) -> tuple[list[Opportunity], PeopleReport]:
    """``dedupe_people`` over ``items`` (isolated under ``label``), its merges recorded on the
    run; merges ``split_conflicts`` undid (``run.people_apart``) are never redone."""
    known = {i for p in previous for i in (p.id, *p.former_ids)}
    listings = _listing_urls(run.sources)
    if run.said is None:
        run.said = said_same(run.paths.tracking, run.warnings)
    together = run.said
    before = {i.id: i for i in items}
    empty = PeopleReport((), ())
    (out, report), _ = _guard(
        label,
        lambda: dedupe_people(
            items,
            previous_ids=known,
            listing_urls=listings,
            apart=run.people_apart,
            dismissed=run.dismissed,
            together=together,
        ),
        (items, empty),
        run.failed,
        run.warnings,
    )
    run.people_merges += report.merges
    for m in report.merges:
        run.people_groups[m.survivor] = [
            o for i in m.ids for o in run.people_groups.get(i, [before[i]])
        ]
    return out, report


def _dedupe_carried(
    run: _Run, items: list[Opportunity], previous: list[Opportunity]
) -> list[Opportunity]:
    """Fold people once more after carry-over, once every record is in and every lab site is
    attached: last run's records carried past a failed step (a rate-limited OpenAlex run
    leaves its people to carry-over) and lab sites attached after the contacts step
    (``_researched``, ``labcrawl.attach``) were never compared. The report and coverage row
    are written again (unless the pass failed and gave the items back unchanged)."""
    out, report = _fold_people(run, items, previous, "People dedupe after carry-over")
    if out is not items:
        _people_report(run, report.ambiguous)
    return out


def _people_report(run: _Run, ambiguous: Sequence[Ambiguous]) -> None:
    """Write ``data/people_dedupe.json`` and the run's one coverage row for it."""
    _guard(
        "People dedupe report",
        lambda: save_report(run.paths.people_dedupe, run.people_merges, ambiguous, run.env.today),
        None,
        run.failed,
        run.warnings,
    )
    run.coverage = [c for c in run.coverage if c.unit != PEOPLE_DEDUPE_UNIT]
    removed = sum(len(m.ids) - 1 for m in run.people_merges)
    if removed or ambiguous:
        run.coverage.append(
            Coverage(
                PEOPLE_DEDUPE_UNIT,
                "",
                "ok",
                removed,
                f"{removed} duplicate rows of cross-listed people folded into one; "
                f"{len(ambiguous)} same-name pairs left apart without proof they are one "
                "person (data/people_dedupe.json)",
            )
        )


THIN_BUDGET = (
    200  # people with no summary looked up per refresh (the rest wait; `me thin` does more)
)


def _thin_people(run: _Run) -> None:
    """Find what people with no profile summary work on (OpenAlex topics and works, home-page
    text through the polite fetcher) so they can still be rated; cached, new people each run."""
    if run.rate_limited:
        return
    env = run.env
    items = run.items
    cache = load_thin(run.paths.thin)
    fetcher = Fetcher(env.client, env.delay, sleep=env.sleep)
    (cache, report), _ = _guard(
        "People with no summary",
        lambda: enrich_thin(
            items,
            cache,
            openalex=env.openalex,
            fetcher=fetcher,
            today=env.today,
            warnings=run.warnings,
            budget=THIN_BUDGET,
        ),
        (cache, ThinReport()),
        run.failed,
        run.warnings,
    )
    _guard(
        "Save thin enrichment",
        lambda: save_thin(run.paths.thin, cache),
        None,
        run.failed,
        run.warnings,
    )
    if report.empty:
        run.warnings.append(
            f"{len(report.empty)} people have no text at all (no OpenAlex record, no home page) "
            "and stay unrated: " + ", ".join(sorted(report.empty)[:20])
        )


def _hidden_summary(hidden: list[Hidden], items: list[Opportunity]) -> str | None:
    shown = sum(unverified(i) for i in items)
    if not hidden and not shown:
        return None
    return (
        f"Faculty check: {len(hidden)} people found only through OpenAlex are hidden (not on a "
        f"UChicago people page; see data/openalex_unmatched.json); {shown} shown at the "
        "bottom as unverified"
    )


def _save_hidden(
    paths: Paths,
    hidden: list[Hidden],
    items: list[Opportunity],
    today: date,
    run_warnings: list[str],
    failed: list[str],
) -> None:
    _guard(
        "OpenAlex hidden people record",
        lambda: save_unmatched(
            paths.openalex_unmatched, hidden, items, today=today, warnings=run_warnings
        ),
        None,
        failed,
        run_warnings,
    )


# ---- full run --------------------------------------------------------------------------------


def _sweep_succeeded(run: _Run) -> bool:
    """Whether this full run counts as the last full run for ``--if-due``.

    Rule: at least one faculty directory was read (coverage ``ok``). A registry with no
    fetchable directory needs at least one parsed program page read instead. An offline or
    mostly failed sweep (say a wake-time run before Wi-Fi is up) is therefore not recorded,
    and the next scheduled run tries a full sweep again instead of waiting 14 days.
    """

    def fetchable(s: Source) -> bool:
        return s.automation == "auto" and not s.gated

    if any(s.kind is OppType.LAB and fetchable(s) for s in run.sources):
        others = {DEDUPE_UNIT, PEOPLE_DEDUPE_UNIT, *(f.source for f in FEEDS)}
        return any(row.status == "ok" and row.unit not in others for row in run.coverage)
    parsed = [
        s.name
        for s in run.sources
        if s.kind is not OppType.LAB and fetchable(s) and s.selector_hint is not None
    ]
    return any(name not in run.unread for name in parsed)


def _enrich(run: _Run, cache: ProfileCache, budget: int) -> ProfileCache:
    env, today = run.env, run.env.today
    run.step(FULL_STEPS[18])
    if run.rate_limited:
        run.warnings.append(
            "OpenAlex: rate limit or daily budget hit earlier this run; author stats skipped "
            "(citations and h-index show no data)"
        )
    else:
        urls = [u for i in run.items for u in author_urls(i)]
        no_stats: AuthorStats = {}
        stats, _ = _guard(
            "OpenAlex author stats",
            lambda: author_stats(env.openalex, urls, warnings=run.warnings),
            no_stats,
            run.failed,
            run.warnings,
        )
        run.items = apply_author_stats(run.items, stats)

    run.step(FULL_STEPS[19])
    items = run.items
    run.items, _ = _guard(
        "NSF/NIH grants",
        lambda: collect_grants(env.client, items, today, warnings=run.warnings, sleep=env.sleep),
        items,
        run.failed,
        run.warnings,
    )

    _collect_talks(run)

    run.step(FULL_STEPS[21])
    # Connections read item status (upcoming talks, open programs): compute it first; the
    # final status is recomputed after carry-over.
    items = run.items
    run.items, _ = _guard(
        "Connections",
        lambda: apply_connections(apply_status(items, today), coauthors=run.coauthors),
        items,
        run.failed,
        run.warnings,
    )

    run.step(FULL_STEPS[22])
    items, before = run.items, cache
    (run.items, cache), _ = _guard(
        "Digest",
        lambda: digest_people(
            run.ai,
            items,
            before,
            today,
            profile=run.profile,
            budget=budget if run.ai.available else 0,
            warnings=run.warnings,
        ),
        (items, before),
        run.failed,
        run.warnings,
    )

    run.step(FULL_STEPS[23])
    items = run.items
    run.items, _ = _guard(
        "Prestige", lambda: apply_prestige(items), items, run.failed, run.warnings
    )
    return cache


def _contacts_step(
    paths: Paths,
    env: Env,
    fetcher: Fetcher,
    config: Researchers,
    items: list[Opportunity],
    warnings: list[str],
    *,
    openalex_ok: bool,
) -> list[Opportunity]:
    """Contacts from profile pages, OpenAlex recent works, then the research signal; cached
    in ``data/contacts.json``. Bot-walled profile pages join the unblock queue."""
    cache = load_contacts(paths.contacts, today=env.today, warnings=warnings)
    found, cache, blocked = read_contacts(
        fetcher,
        items,
        cache,
        env.today,
        config=config,
        warnings=warnings,
        stored=stored_contact_pages(paths.browser_pages, env.today),
    )
    if openalex_ok:
        cache = lookup_works(env.openalex, found, cache, config, env.today, warnings=warnings)
    else:
        warnings.append("OpenAlex: rate limit hit earlier this run; recent works skipped")
    save_contacts(paths.contacts, cache)
    queue_contact_pages(paths.needs_human, blocked, env.today)
    return mark_research(found, cache, config, env.today)


def _contacts(run: _Run) -> None:
    run.step(FULL_STEPS[24])
    items = run.items
    run.items, _ = _guard(
        "Contacts",
        lambda: _contacts_step(
            run.paths,
            run.env,
            run.fetcher,
            run.profile.researchers,
            items,
            run.warnings,
            openalex_ok=not run.rate_limited,
        ),
        items,
        run.failed,
        run.warnings,
    )


def run_full(paths: Paths, env: Env, *, profile_budget: int = 60) -> Path:
    """The full pipeline; returns the path of the site's ``index.html``."""
    today = env.today
    sources = load_sources(paths.sources)
    profile = load_profile(paths.profile)
    run = _Run(
        paths=paths,
        env=env,
        sources=sources,
        profile=profile,
        ai=GuardedRunner(env.runner),
        fetcher=Fetcher(env.client, env.delay, sleep=env.sleep),
    )
    run.warnings += env.setup_warnings
    previous = load_state(paths.state, today=today, warnings=run.warnings)
    run.campus_sources = {s for i in previous if is_campus_event(i) for s in i.sources}
    dismissed = run.dismissed = load_dismissed(paths.dismissed, today=today, warnings=run.warnings)
    _tracking_warnings(paths, run.warnings)
    if not run.ai.available:
        run.warnings.append(
            "AI steps skipped (--no-ai): listserv inbox, hint-less pages, discovery, new "
            "profiles and digests"
        )

    _collect_browser(run, previous)
    _collect_people(run, previous)
    hintless = _collect_public(run)
    _collect_inbox(run, previous)
    _collect_ai(run, hintless)
    _collect_feeds(run, _collect_catalogue(run, previous))

    run.step(FULL_STEPS[12])
    listing = _listing_urls(sources)
    listed = {s.name for s in sources if s.adapter in LISTING_ADAPTERS}
    run.items = merge_duplicates(
        attach_listed_people(run.items, listed), listing_urls=listing, today=today
    )
    run.items, folded = fold_into_catalogue(run.items, today=today, listing_urls=listing)
    run.items, repeats = fold_cycles(run.items, today=today)
    run.items, programs = _fold_programs(
        run.items, run.paths.program_dedupe, today, run.failed, run.warnings
    )
    repeats += programs
    if any(CATALOGUE_SOURCE in i.sources for i in run.items):
        run.coverage.append(
            Coverage(
                DEDUPE_UNIT,
                "",
                "ok",
                folded + repeats,
                f"{folded} cop{'y' if folded == 1 else 'ies'} of catalogued programs (feeds, listings, "
                f"AI finds) merged into their catalogue entries; {repeats} repeat "
                f"listing{'' if repeats == 1 else 's'} of one program (an undated listing and its "
                "cycles, cohorts of one application, or one program listed by several "
                "sources: data/program_dedupe.json) folded into one",
            )
        )
    _check_faculty(run, previous)
    _dedupe_people(run, previous)
    run.step(FULL_STEPS[14])
    merged = run.items
    source_hosts = frozenset((urlsplit(s.url).hostname or "").lower() for s in sources)
    run.items, _ = _guard(
        "Program pages",
        lambda: follow_program_pages(
            merged,
            # every redirect hop must stay on a trusted host too
            lambda url: run.page(
                PROGRAMS_LABEL, url, allow=lambda hop: trusted_page(hop, source_hosts)
            ),
            today,
            listing_urls=listing,
            blocked_hosts=blocked_hosts(sources),
            source_hosts=source_hosts,
            warnings=run.warnings,
        ),
        merged,
        run.failed,
        run.warnings,
    )
    run.step(FULL_STEPS[15])
    run.items = rank(run.items, profile)

    run.step(FULL_STEPS[16])
    cache = load_profiles(paths.profiles, warnings=run.warnings, today=today)
    ranked, loaded = run.items, cache
    (run.items, cache), _ = _guard(
        "Profiles",
        lambda: profile_people(
            run.ai,
            lambda url: run.page("ai-profiles", url),
            ranked,
            loaded,
            today,
            budget=profile_budget if run.ai.available else 0,
            blocked_hosts=blocked_hosts(sources),
            warnings=run.warnings,
        ),
        (ranked, loaded),
        run.failed,
        run.warnings,
    )
    run.step(FULL_STEPS[17])
    lines_ai = _one_liner_ai(run.env, run.ai)
    profiled, before = run.items, cache
    (run.items, cache), _ = _guard(
        "One-liners",
        lambda: write_one_liners(
            lines_ai,
            profiled,
            before,
            budget=ONE_LINER_BUDGET if lines_ai.available else 0,
            warnings=run.warnings,
            model=run.env.one_liner_model,
            log=run.env.log,
        ),
        (profiled, before),
        run.failed,
        run.warnings,
    )
    _carry_trip(lines_ai, run.ai)
    cache = _enrich(run, cache, profile_budget)
    _contacts(run)
    _dedupe_people(run, previous, last=True)
    _thin_people(run)
    run.step(FULL_STEPS[25])
    run.items = rank(run.items, profile)
    _ai_unavailable(run)

    previous_run = load_last_run(paths.last_run, today=today, warnings=run.warnings)
    succeeded = _sweep_succeeded(run)
    if not succeeded:
        run.warnings.append(
            "Full sweep not recorded as complete: no faculty directory (or program page) could "
            "be read, so the next scheduled run will try a full sweep again"
        )

    run.step(FULL_STEPS[26])
    unavailable = run.unavailable | run.unread | set(run.failed)
    items = carry_over(
        previous,
        run.items,
        today,
        dismissed=dismissed,
        unavailable=unavailable,
        listing_urls=listing,
    )
    items = follow_moved(items, previous, {i.id for i in run.items}, today)
    items = _tidy(items, today, listing, run.failed, run.warnings)
    items, cache = follow_former_ids(items, cache)
    items = _researched(paths, items, today, run.warnings, previous=previous)
    items = labcrawl.attach(
        items, labcrawl.load_cache(paths.labcrawl, warnings=run.warnings, today=today)
    )
    items = _dedupe_carried(run, items, previous)
    # TODO(integration): call P4's ``rerate_stale`` here, so a merged person is rated once
    # from the merged record instead of keeping whichever copy's rating was better evidenced.
    items, carried_hidden = hide_unchecked(
        items, config=profile.faculty_check, tracked=run.tracked, today=today
    )
    items, _ = _guard(
        "Saved-record repair",
        lambda: repair_tracking_orphans(
            items,
            paths.tracking,
            paths.tracking.with_name("backups"),
            run.warnings,
            listing,
            today=today,
        ),
        items,
        run.failed,
        run.warnings,
    )
    hidden = run.hidden + carried_hidden
    summary = _hidden_summary(hidden, items)
    if summary:
        run.warnings.append(summary)
    run.step(FULL_STEPS[27])
    items = apply_placeholders(items, today)
    run.step(FULL_STEPS[28])
    items = rank(items, profile)
    run.step(FULL_STEPS[29])
    # Talks are linked again now that carry-over and status are final: past and unlisted
    # talks are dropped, and talks kept from a failed read still reach their speakers.
    items = link_talks(prune_events(prune_talks(apply_status(items, today), today), today))
    items = keep_marked(items, previous, run.tracked or set(), today)
    run.step(FULL_STEPS[30])
    _check_links(paths, env, items, run.failed, run.warnings)

    run.step(FULL_STEPS[31])
    save_state(paths.state, items)
    save_profiles(paths.profiles, cache)
    _save_hidden(paths, hidden, items, today, run.warnings, run.failed)
    run.step(FULL_STEPS[32])
    needs_check = [
        (s.name, s.url) for s in sources if s.kind is not OppType.LAB and s.name in run.unread
    ]
    site_items, fit = _fit(
        paths, _site_items(paths, items, today, run.failed, run.warnings), run.failed, run.warnings
    )
    site_items = _recommended(paths, site_items, today, run.failed, run.warnings)
    site_items, found = _laid_over(paths, site_items, run.failed, run.warnings)
    index = write_site(
        site_items,
        fit=fit,
        coverage=run.coverage,
        failed=run.failed,
        needs_check=needs_check,
        warnings=run.warnings,
        out_dir=paths.site,
        now=env.now,
        health=feed_health(paths),
        ratings=export_ratings(paths.me / "ratings.json"),
        evidence=export_evidence(paths.me / "ratings.json"),
        orphans=_orphan_notes(paths, site_items, found),
        reach=_reach(paths, run.failed, run.warnings),
        worth=_worth(paths, run.failed, run.warnings),
        learned=_learned(paths),
        directory=found,
        listing_urls=_listing_urls(sources),
    )
    mark_seen(paths.inbox, run.seen)
    save_last_run(
        paths.last_run,
        LastRun(
            full=today if succeeded else previous_run.full if previous_run else None,
            light=None if succeeded or previous_run is None else previous_run.light,
            coverage=run.coverage,
            failed=run.failed,
            needs_check=needs_check,
            warnings=run.warnings,
            read=sorted({*(previous_run.read if previous_run else ()), *_read_ok(run)}),
            tried={s.name: today for s in sources},
        ),
    )
    return index


# ---- sources no run has read yet -------------------------------------------------------------


def _read_ok(run: _Run) -> list[str]:
    """The sources this run read, as its own notes have it."""
    bad = run.unread | run.unavailable | set(run.failed)
    return [
        s.name
        for s in run.sources
        if s.name not in bad and not s.gated and (s.automation == "auto" or s.fetch == "browser")
    ]


def never_read(
    sources: Iterable[Source],
    last: LastRun,
    previous: Iterable[Opportunity],
    *,
    ai: bool,
    chrome: bool,
    saved: Collection[str],
) -> list[Source]:
    """The sources that no run has read and that a light refresh can read, but does not on its own
    (it reads the program pages that need no AI). The ones not tried yet come first, then those
    tried longest ago. A page that Chrome could not open once waits for the full run, or for a copy
    you save (``saved``): a bot check does not go away by itself."""
    rows = {row.unit: row.status for row in last.coverage}
    read = {*last.read, *(s for i in previous for s in i.sources)}
    read |= {unit for unit, status in rows.items() if status == "ok"}

    def wanted(s: Source) -> bool:
        if s.name in read or s.gated:
            return False
        parsed = s.selector_hint is not None or s.adapter is not None
        if s.fetch == "browser":
            fresh = chrome and s.name not in last.tried and s.name not in rows
            return (fresh or s.name in saved) and (parsed or ai)
        if s.automation != "auto":
            return False
        return parsed if s.kind is OppType.LAB else (not parsed and ai)

    return sorted((s for s in sources if wanted(s)), key=lambda s: last.tried.get(s.name, date.min))


def _read_new_sources(
    paths: Paths,
    env: Env,
    sources: list[Source],
    profile: Profile,
    previous: list[Opportunity],
    last: LastRun,
    failed: list[str],
    warnings: list[str],
) -> _Run:
    """Read up to ``NEW_SOURCES_A_DAY`` sources that no run has read, with the steps of a full run
    (its polite fetchers, robots.txt, headless Chrome at human pace): ``items`` is what they gave."""
    ai = GuardedRunner(env.runner)
    copies = saved_pages(sources, paths.browser_pages, env.today)
    new = never_read(
        sources,
        last,
        previous,
        ai=ai.available,
        chrome=env.browser is not None,
        saved={s.name for s in sources if copies is not None and copies.result(s.name)},
    )[:NEW_SOURCES_A_DAY]
    run = _Run(
        paths=paths,
        env=replace(env, log=lambda _step: None),
        sources=new,
        profile=profile,
        ai=ai,
        fetcher=Fetcher(env.client, env.delay, sleep=env.sleep),
    )
    if not new:
        return run
    names = {s.name for s in new}
    allowed = registry_urls(paths.sources, contacts=paths.contacts)
    waiting = [e for e in load_queue(paths.needs_human, allowed) if e.source not in names]
    try:
        _collect_browser(run, previous)
    finally:  # the browser step leaves only the pages of its own sources in the queue
        if waiting:
            here = load_queue(paths.needs_human, allowed)
            save_queue(paths.needs_human, [*waiting, *(e for e in here if e.source in names)])
    nobody: tuple[list[Opportunity], list[Coverage]] = ([], [])
    (people, run.coverage), ok = _guard(
        "Faculty directories",
        lambda: collect_faculty(env.client, new, env.today, delay=env.delay, browser=run.browser),
        nobody,
        run.failed,
        run.warnings,
    )
    if not ok:
        run.unavailable |= names
    _extract_pages(run, _collect_public(run))
    run.items += people
    for row in run.coverage:
        if row.status == "failed":
            _add(run.failed, row.unit)
        if row.status != "ok":
            run.unavailable.add(row.unit)
    _add(failed, *run.failed)
    warnings += run.warnings
    return run


def _with_new_sources(last: LastRun, run: _Run) -> LastRun:
    """The record of the last run with what ``_read_new_sources`` found out about its sources."""
    read = set(_read_ok(run))
    rows = {row.unit: row for row in run.coverage}
    known = {row.unit for row in last.coverage}
    return replace(
        last,
        coverage=[rows.get(row.unit, row) for row in last.coverage]
        + [row for unit, row in rows.items() if unit not in known],
        failed=[name for name in last.failed if name not in read],
        needs_check=[pair for pair in last.needs_check if pair[0] not in read],
        read=sorted({*last.read, *read}),
        tried={**last.tried, **{s.name: run.env.today for s in run.sources}},
    )


# ---- light refresh, backfill, regenerate -----------------------------------------------------


def feed_health(paths: Paths) -> list[str]:
    """Feed-health items for the site (not errors): pages waiting for `atelier unblock`."""
    line = health_line(paths.needs_human, registry_urls(paths.sources, contacts=paths.contacts))
    return [line] if line else []


def regenerate_site(
    paths: Paths,
    items: list[Opportunity],
    warnings: list[str],
    *,
    today: date,
    now: datetime,
    failed: Iterable[str] = (),
    drop: Callable[[str], bool] = lambda _w: False,
) -> tuple[Path, LastRun]:
    """Write the site from ``items`` with the last full run's coverage, failures and
    check-by-hand list (``drop`` removes stale saved warnings), plus ``warnings``."""
    saved: list[str] = []
    last = load_last_run(paths.last_run, today=today, warnings=saved) or LastRun()
    all_failed = list(last.failed)
    _add(all_failed, *failed)
    link_warnings: list[str] = []
    site_items, fit = _fit(
        paths,
        _site_items(paths, items, today, all_failed, link_warnings),
        all_failed,
        link_warnings,
    )
    site_items = _recommended(paths, site_items, today, all_failed, link_warnings)
    site_items, found = _laid_over(paths, site_items, all_failed, link_warnings)
    reach = _reach(paths, all_failed, link_warnings)
    worth = _worth(paths, all_failed, link_warnings)
    # what the next refresh reads as listing pages, for People's = (``namesakes``)
    listings, _ = _guard(
        "Listing pages",
        lambda: _listing_urls(load_sources(paths.sources) if paths.sources.exists() else ()),
        frozenset[str](),
        all_failed,
        link_warnings,
    )
    index = write_site(
        site_items,
        fit=fit,
        coverage=last.coverage,
        failed=all_failed,
        needs_check=last.needs_check,
        warnings=[w for w in last.warnings if not drop(w)] + saved + warnings + link_warnings,
        out_dir=paths.site,
        now=now,
        health=feed_health(paths),
        ratings=export_ratings(paths.me / "ratings.json"),
        evidence=export_evidence(paths.me / "ratings.json"),
        orphans=_orphan_notes(paths, site_items, found),
        reach=reach,
        directory=found,
        listing_urls=listings,
        worth=worth,
        learned=_learned(paths),
    )
    return index, last


def _laid_over(
    paths: Paths, items: list[Opportunity], failed: list[str], warnings: list[str]
) -> tuple[list[Opportunity], directory.Directory | None]:
    """The people as the page lists them, with the directory laid over them (``directory.research``):
    records that are labs leave the list, and every lab stands on its own. A directory that cannot be
    used is the failed step "Research directory"; the labs atlr knows without it are shown."""
    # what is wrong with labs.toml, ``_researched`` has said
    labs = labs_file.load_labs(paths.labs, items, warnings=[]) or {}
    try:
        fields = load_fields()
    except (OSError, ValueError) as exc:
        _add(failed, "Research directory")
        warnings.append(f"Research directory: {exc}")
        return items, None
    previous = directory.load_previous(paths.lab_ids)
    for path in (paths.directory, paths.directory.with_suffix(".none")):
        try:
            out, found = directory.research(
                path, items, labs, fields, previous=previous, warnings=warnings
            )
        except directory.DirectoryError as exc:
            _add(failed, "Research directory")
            warnings.append(f"Research directory: {exc}")
            continue
        if path == paths.directory:  # a build without it must not forget the ids of its labs
            atomic_write_json(paths.lab_ids, {"version": 1, "labs": list(found.labs)})
        return out, found
    return items, None  # the People table, as before labs were records


def _orphan_notes(
    paths: Paths, items: list[Opportunity], found: directory.Directory | None = None
) -> dict[str, dict[str, Any]]:
    """What the Status page can say about saved records that match no item (the last-known
    name and one-liner, and a move it may offer: ``atelier.orphans.orphan_notes``)."""
    notes = orphan_notes(
        paths.tracking,
        items,
        paths.tracking.with_name("backups"),
        paths.profiles,
        paths.people_dedupe,
    )
    # a mark on a lab stands under the lab's own id, or one it had before
    labs = {i for lab in found.labs for i in (lab["id"], *lab["former_ids"])} if found else set()
    return {key: note for key, note in notes.items() if key not in labs}


def _fold_people_light(
    items: list[Opportunity],
    previous: list[Opportunity],
    sources: Iterable[Source],
    dismissed: set[str],
    failed: list[str],
    warnings: list[str],
    together: Iterable[tuple[str, str]] = (),
) -> list[Opportunity]:
    """``dedupe_people`` over the people a light refresh reuses from the last full run, so a fix
    to the dedupe reaches the site at the next refresh, not the next full sweep (combined QA:
    one professor was two People rows that the current rules fold), and so do the rows you
    said are one person (``together``, re-QA). The full run's report and its undone merges stay
    as they were: no email is read here, so nothing new contradicts."""
    known = {i for p in previous for i in (p.id, *p.former_ids)}
    (out, _), _ = _guard(
        "People dedupe (light)",
        lambda: dedupe_people(
            items,
            previous_ids=known,
            listing_urls=_listing_urls(sources),
            dismissed=dismissed,
            together=together,
        ),
        (items, PeopleReport((), ())),
        failed,
        warnings,
    )
    return out


def _look_up_facts(
    paths: Paths,
    env: Env,
    items: list[Opportunity],
    failed: list[str],
    warnings: list[str],
    *,
    budget: int | None,
    save: Callable[[list[Opportunity]], None] = lambda _items: None,
) -> list[Opportunity]:
    """Dated works and citations for the people who are due: those you marked, then the best
    rated, then lab leaders, then the rest (``enrich.facts``)."""
    labs = labs_file.load_labs(paths.labs, items, warnings=[]) or {}
    leaders = {i for i, rows in labs.items() if any(r.role == labs_file.LEADER for r in rows)}
    # the directory names many more than labs.toml: the labs of the last build
    leaders |= {i for lab in directory.load_previous(paths.lab_ids) for i in lab["leaders"]}
    order = person_facts.lookup_order(
        items,
        marked=tracked_ids(paths.tracking, []) or (),
        fits={i: e["fit"] for i, e in export_evidence(paths.me / "ratings.json").items()},
        leaders=leaders,
    )

    def look() -> list[Opportunity]:
        found, report = person_facts.look_up_works(
            env.openalex,
            items,
            env.today,
            order=order,
            budget=budget,
            save=save,
            warnings=warnings,
        )
        env.note(report.line())
        return found

    out, _ = _guard("Recent work", look, items, failed, warnings)
    return out


def _facts_step(
    paths: Paths,
    env: Env,
    profile: Profile,
    items: list[Opportunity],
    failed: list[str],
    warnings: list[str],
    *,
    budget: int | None = FACTS_BUDGET_LIGHT,
    save: Callable[[list[Opportunity]], None] = lambda _items: None,
) -> list[Opportunity]:
    """Recent work and grants on saved people, then what follows from them: who is still
    publishing, and prestige. Grants are read again after ``grants.RECHECK_DAYS``."""
    items = _look_up_facts(paths, env, items, failed, warnings, budget=budget, save=save)
    if grants_due(items, env.today):
        looked = items
        items, _ = _guard(
            "NSF/NIH grants",
            lambda: collect_grants(
                env.client, looked, env.today, warnings=warnings, sleep=env.sleep
            ),
            looked,
            failed,
            warnings,
        )
    cache = load_contacts(paths.contacts, today=env.today, warnings=warnings)
    return apply_prestige(mark_research(items, cache, profile.researchers, env.today))


def _stale_catalogue(warning: str) -> bool:
    """A saved line about ``opportunities.toml`` or your grants; each refresh reads them again."""
    said = (f"{CATALOGUE_SOURCE}: ", f"{CATALOGUE_SOURCE} failed: ", f"{GRANTS_LABEL}: ")
    return warning.startswith(said)


def _stale_facts(warning: str) -> bool:
    """A saved line of an earlier lookup; the next one says how it went itself."""
    return warning.startswith(("Recent work", "grants: ", "NSF grants: ", "NIH grants: "))


def run_facts(paths: Paths, env: Env, *, budget: int | None = None) -> Path:
    """``atlr facts``: recent work, citations and grants for the saved people, saved after each
    round, then the site again. ``budget`` None: everybody who is due."""
    warnings: list[str] = []
    failed: list[str] = []
    profile = load_profile(paths.profile)
    items = load_state(paths.state, today=env.today, warnings=warnings)
    env.log(FACTS_STEP)
    items = _facts_step(
        paths,
        env,
        profile,
        items,
        failed,
        warnings,
        budget=budget,
        save=lambda so_far: save_state(paths.state, so_far),
    )
    items = rank(items, profile)
    env.log("save state")
    save_state(paths.state, items)
    env.log("write site")
    index, _ = regenerate_site(
        paths, items, warnings, today=env.today, now=env.now, failed=failed, drop=_stale_facts
    )
    return index


def run_light(paths: Paths, env: Env) -> Path:
    """Re-check the public program pages, update deadlines, look up recent work and grants for the
    people who are due, regenerate the site."""
    today = env.today
    warnings: list[str] = list(env.setup_warnings)
    failed: list[str] = []
    sources = load_sources(paths.sources)
    profile = load_profile(paths.profile)
    previous = load_state(paths.state, today=today, warnings=warnings)
    dismissed = load_dismissed(paths.dismissed, today=today, warnings=warnings)
    _tracking_warnings(paths, warnings)

    env.log(LIGHT_STEPS[0])
    nothing: _Public = ([], [], [])
    (fresh, pub_failed, _), _ = _guard(
        "Public pages",
        lambda: collect_public(env.client, sources, today, delay=env.delay),
        nothing,
        failed,
        warnings,
    )
    _add(failed, *pub_failed)

    env.log(LIGHT_STEPS[1])
    last = load_last_run(paths.last_run, today=today, warnings=warnings) or LastRun()
    new = _read_new_sources(paths, env, sources, profile, previous, last, failed, warnings)
    fresh += [i for i in new.items if i.type is not OppType.LAB]

    env.log(LIGHT_STEPS[2])
    catalogue = load_opportunities(paths, failed, warnings, env.problems)
    _check_grants(paths, warnings, env.problems)
    left_out: list[Opportunity] = []
    if catalogue is not None:
        changed = changed_pages(load_checks(paths.page_checks, warnings=warnings))
        left_out = _left_out(catalogue, previous)
        fresh = catalogue_items(catalogue, today, changed=changed) + left_out + fresh

    env.log(LIGHT_STEPS[3])
    talks: list[Opportunity] | None = None  # None: not read (switched off or failed)
    events: EventsRead | None = None
    if catalogue is not None and (catalogue.talks_feed or catalogue.campus_feed):
        fetcher = Fetcher(env.client, env.delay, sleep=env.sleep)
        read = _calendar_and_events(
            fetcher.text,
            talks_on=catalogue.talks_feed,
            campus_on=catalogue.campus_feed,
            people=[i for i in previous if i.type is OppType.LAB],
            known=[i for i in previous if not is_campus_event(i)] + fresh,
            campus_sources=set(),
            paths=paths,
            profile=profile,
            today=today,
            failed=failed,
            warnings=warnings,
        )
        talks, events = read.talks, read.events

    env.log(LIGHT_STEPS[4])
    merged = merge_duplicates(fresh, listing_urls=_listing_urls(sources), today=today)
    merged, _ = fold_into_catalogue(merged, today=today, listing_urls=_listing_urls(sources))
    merged, _ = fold_cycles(merged, today=today)
    merged, _ = _fold_programs(merged, paths.program_dedupe_light, today, failed, warnings)
    found = {f.id: f for f in merged}
    unread = {i.id for i in left_out}
    read_now = {*found, *(i.id for i in (*(talks or ()), *(events.items if events else ())))}
    items: list[Opportunity] = []
    for item in previous:
        again = found.pop(item.id, None)
        if again is not None and item.id not in unread:
            item = refresh_entry(refresh_deadline(item, again, today), again)
            item = replace(item, last_checked=today, stale=False)
        if item.id in dismissed:
            item = replace(item, status=Status.DISMISSED)
        items.append(item)
    items += [
        replace(f, new=True, status=Status.DISMISSED if is_dismissed(f, dismissed) else f.status)
        for f in found.values()
    ]
    items, people = join_people(items, [i for i in new.items if i.type is OppType.LAB])
    items += [
        replace(p, new=True, status=Status.DISMISSED if p.id in dismissed else p.status)
        for p in people
    ]
    items = _tidy(items, today, _listing_urls(sources), failed, warnings)
    together = said_same(paths.tracking, warnings)
    items = _fold_people_light(items, previous, sources, dismissed, failed, warnings, together)
    if talks is not None:
        items = merge_talks(items, talks, dismissed=dismissed)
    if events is not None:
        items = merge_events(items, events.items, read=events.read, dismissed=dismissed)
    items = follow_moved(items, previous, read_now, today)
    # State written before the faculty check existed: hide its unchecked OpenAlex-only people.
    tracked = tracked_ids(paths.tracking, warnings)
    items, hidden = hide_unchecked(
        items,
        config=profile.faculty_check,
        tracked=tracked,
        today=today,
    )

    env.log(LIGHT_STEPS[5])
    items = _facts_step(paths, env, profile, items, failed, warnings)

    env.log(LIGHT_STEPS[6])
    items = apply_placeholders(items, today)
    # saved titles an older contacts parser read (page menus) must not rank anyone
    items = distrust_old_titles(
        items, load_contacts(paths.contacts, today=today, warnings=warnings)
    )
    env.log(LIGHT_STEPS[7])
    items = rank(items, profile)
    env.log(LIGHT_STEPS[8])
    items = link_talks(prune_events(prune_talks(apply_status(items, today), today), today))
    items = keep_marked(items, previous, tracked or set(), today)
    env.log(LIGHT_STEPS[9])
    _check_links(paths, env, items, failed, warnings)
    env.log(LIGHT_STEPS[10])
    save_state(paths.state, items)
    if hidden:
        _save_hidden(paths, hidden, items, today, warnings, failed)
    env.log(LIGHT_STEPS[11])
    when = f"last full sweep {last.full.isoformat()}" if last.full else "no full run yet"
    warnings.append(
        f"Light refresh on {today.isoformat()}: program-page deadlines re-checked ({when}); "
        "faculty lists and AI results are from the last full run"
    )
    last = _with_new_sources(last, new)
    if catalogue is not None:  # read just now: what a run before said about it is over
        last = replace(last, failed=[name for name in last.failed if name != CATALOGUE_SOURCE])
    save_last_run(paths.last_run, last)
    index, last_run = regenerate_site(
        paths,
        items,
        warnings,
        today=today,
        now=env.now,
        failed=failed,
        drop=lambda w: (
            _stale_link_summary(w)
            or _stale_facts(w)
            or _stale_catalogue(w)
            or w.startswith(TRACKING_WARNING)
        ),
    )
    save_last_run(paths.last_run, replace(last_run, light=today))
    return index


def run_profiles(paths: Paths, env: Env, *, budget: int) -> Path:
    """Backfill deep profiles and their digests (no other collection), then regenerate the
    site; the run's stale profile, digest and (when the AI answered) AI-unavailable warnings
    are replaced by the backfill's own."""
    today = env.today
    ai = GuardedRunner(env.runner)
    if not ai.available:
        raise ValueError("`atelier profile` needs the AI step (it cannot run with --no-ai)")
    warnings: list[str] = []
    sources = load_sources(paths.sources)
    profile = load_profile(paths.profile)
    items = load_state(paths.state, today=today, warnings=warnings)
    cache = load_profiles(paths.profiles, warnings=warnings, today=today)
    fetcher = Fetcher(env.client, env.delay, sleep=env.sleep)
    env.log("profiles")
    items, cache = profile_people(
        ai,
        lambda url: fetcher.text("ai-profiles", url),
        items,
        cache,
        today,
        budget=budget,
        blocked_hosts=blocked_hosts(sources),
        warnings=warnings,
    )
    env.log("one-liners")
    failed: list[str] = []
    profiled, before = items, cache
    lines_ai = _one_liner_ai(env, ai)
    (items, cache), _ = _guard(
        "One-liners",
        lambda: write_one_liners(
            lines_ai,
            profiled,
            before,
            budget=ONE_LINER_BUDGET,
            warnings=warnings,
            model=env.one_liner_model,
            log=env.log,
        ),
        (profiled, before),
        failed,
        warnings,
    )
    _carry_trip(lines_ai, ai)
    env.log("enrich: digest")
    items, cache = digest_people(
        ai,
        items,
        cache,
        today,
        profile=profile,
        budget=budget if ai.available else 0,
        warnings=warnings,
    )
    env.log("enrich: prestige")
    items = apply_prestige(items)
    env.log("rank")
    items = distrust_old_titles(
        items, load_contacts(paths.contacts, today=today, warnings=warnings)
    )
    items = rank(items, profile)
    env.log("save state and profiles")
    save_state(paths.state, items)
    save_profiles(paths.profiles, cache)
    if ai.failures and not ai.successes:
        failed.append(AI_SOURCE)
        warnings.append(f"{AI_UNAVAILABLE} ({ai.reason or 'every call failed'}); no profiles made")
    env.log("write site")
    index, _ = regenerate_site(
        paths,
        items,
        warnings,
        today=today,
        now=env.now,
        failed=failed,
        drop=_stale_after_ai_backfill if ai.successes else _stale_after_backfill,
    )
    return index


ONE_LINER_TIERS = ("core", "non_tenure_line", "unverified", "elsewhere")


def run_one_liners(
    paths: Paths,
    env: Env,
    *,
    thin_min_works: int = 2,
    chunk: int = 60,
    limit: int | None = None,
) -> Path | None:
    """Fill the missing one-liners only (no collection, no profiling), core faculty first, then
    the other appointment kinds. Each chunk of ``chunk`` people is saved at once, under the run
    lock and merged into whatever is on disk, so an interruption loses at most one chunk.
    People with no summary are written from their recent works when they have at least
    ``thin_min_works``; anyone with less is left empty. Returns the site index (None when
    nothing changed)."""
    ai = GuardedRunner(env.runner)
    if not ai.available:
        raise ValueError("`atelier one-liners` needs the AI step (it cannot run with --no-ai)")
    warnings: list[str] = []
    today = env.today
    items = load_state(paths.state, today=today, warnings=warnings)
    cache = load_profiles(paths.profiles, warnings=warnings, today=today)
    labs = [i for i in items if i.type is OppType.LAB]
    rank_of = {t: n for n, t in enumerate(ONE_LINER_TIERS)}
    labs.sort(key=lambda i: (rank_of.get(str(i.faculty_status), 99), -i.score, i.id))
    done = 0
    changed_any = False
    for start in range(0, len(labs), chunk):
        if limit is not None and done >= limit:
            break
        if not ai.available:
            break
        part = labs[start : start + chunk]
        _, new = write_one_liners(
            ai,
            part,
            cache,
            budget=chunk,
            thin_min_works=thin_min_works,
            warnings=warnings,
            model=env.one_liner_model,
            log=env.log,
        )
        changed = {pid: p for pid, p in new.items() if cache.get(pid) != p}
        loaded = cache
        cache = new
        if not changed:
            continue
        done += len(changed)
        changed_any = True
        with run_lock(paths.lock, holder="one-liners"):
            # A concurrent run may have written fresher profiles since ours were loaded: add
            # only the one-liner fields to the on-disk profile, and skip anyone whose
            # on-disk profile is no longer the one the line was written from.
            disk = load_profiles(paths.profiles, warnings=[], today=today)
            merged: dict[str, LabProfile] = {}
            for pid, mine in changed.items():
                theirs = disk.get(pid)
                if theirs != loaded.get(pid):
                    continue
                merged[pid] = (
                    mine
                    if theirs is None
                    else replace(
                        theirs,
                        one_liner=mine.one_liner,
                        one_liner_key=mine.one_liner_key,
                        one_liner_model=mine.one_liner_model,
                        one_liner_tried=mine.one_liner_tried,
                    )
                )
            disk.update(merged)
            save_profiles(paths.profiles, disk)
            state = load_state(paths.state, today=today, warnings=[])
            state = [
                replace(i, profile=merged[i.id]) if i.type is OppType.LAB and i.id in merged else i
                for i in state
            ]
            save_state(paths.state, state)
        env.log(f"saved {done} lines so far (tier chunk {start // chunk + 1})")
    for w in warnings:
        env.log(f"warning: {w}")
    if not changed_any:
        return None
    with run_lock(paths.lock, holder="one-liners"):
        state = load_state(paths.state, today=today, warnings=[])
        index, _ = regenerate_site(paths, state, [], today=today, now=env.now)
    return index


LABCRAWL_CHUNK = 60


def run_labcrawl(
    paths: Paths,
    env: Env,
    *,
    budget: int | None = None,
    workers: int = 8,
    max_age_days: int = labcrawl.MAX_AGE_DAYS,
    force: bool = False,
) -> Path:
    """``atelier labcrawl``: read each person's lab website (``atelier.enrich.labcrawl``) for
    what it says about undergraduates and for accuracy checks, attach the result to the saved
    items, save the cache and the state, then regenerate the site. At most ``budget`` due labs
    are read (all by default); ``force`` rereads fresh ones too. The AI step (the ``labcrawl``
    model, no tools) is used only when the runner is available."""
    warnings: list[str] = []
    today = env.today
    items = _researched(
        paths, load_state(paths.state, today=today, warnings=warnings), today, warnings
    )
    cache = labcrawl.load_cache(paths.labcrawl, warnings=warnings, today=today)
    wanted = [
        t for t in labcrawl.targets(items) if force or labcrawl.due(cache, t, today, max_age_days)
    ]
    if budget is not None:
        wanted = wanted[:budget]
    own_client = env.fresh_client() if env.fresh_client is not None else None
    fetcher = Fetcher(
        own_client or env.client,
        0.0,
        sleep=env.sleep,
        deadline=labcrawl.lab_deadline,
        clock=env.clock,
    )
    gate = labcrawl.HostGate(env.delay, sleep=env.sleep)
    env.log(f"lab sites: reading {len(wanted)} labs")
    done = 0

    def get(url: str) -> FetchedPage:
        return fetcher.page("lab-site", url, allow=public_url)

    try:
        for start in range(0, len(wanted), LABCRAWL_CHUNK):  # saved per chunk: resumable
            fresh = labcrawl.crawl_labs(
                wanted[start : start + LABCRAWL_CHUNK],
                get,
                today,
                gate=gate,
                workers=workers,
                ask=env.runner,
                progress=lambda line: env.log(line),
                clock=env.clock,
            )
            cache = {**cache, **fresh}
            done += len(fresh)
            labcrawl.save_cache(paths.labcrawl, cache)
    finally:
        if own_client is not None:
            own_client.close()
    labcrawl.save_cache(paths.labcrawl, cache)
    items = labcrawl.attach(items, cache)
    env.log(f"save state ({done} labs read)")
    save_state(paths.state, items)
    index, _ = regenerate_site(paths, items, warnings, today=today, now=env.now, drop=_stale_labs)
    return index


def _researched(
    paths: Paths,
    items: list[Opportunity],
    today: date,
    warnings: list[str],
    *,
    previous: Sequence[Opportunity] = (),
) -> list[Opportunity]:
    """``items`` with the hand-researched lab sites laid over their contacts, then the labs
    verified by hand (``labs.toml``), which win. A broken ``labs.toml`` changes nothing: a
    command that rebuilt the contacts gives the people saved before it as ``previous``, and
    their verified labs are kept."""
    found = lab_research.load_research(paths.lab_research, today=today, warnings=warnings)
    labs = labs_file.load_labs(paths.labs, items, warnings=warnings)
    if labs is None:
        out = labs_file.keep_labs(lab_research.apply_research(items, found), previous)
    else:
        out = lab_research.apply_research(labs_file.clear_labs(items), found)
        out = labs_file.apply_labs(out, labs)
    # a crawl of the link they had before a row came or went is another site's
    return [
        _drop_stale_crawl(new) if _hand_linked(old) or _hand_linked(new) else new
        for old, new in zip(items, out, strict=True)
    ]


def _hand_linked(item: Opportunity) -> bool:
    return item.contacts is not None and item.contacts.lab_status == LAB_VERIFIED


def _stale_labs(warning: str) -> bool:
    """A saved run's warning about ``labs.toml``: every command that reads the file again says
    what is wrong with it now."""
    return warning.startswith(labs_file.FILE_NAME)


def _drop_stale_crawl(item: Opportunity) -> Opportunity:
    """``item`` without a lab crawl of a link that is no longer its lab link."""
    crawl, link = item.lab_crawl, site_lab_url(item)
    if crawl is None or (link and canonical_url(crawl.lab_url) == canonical_url(link)):
        return item
    return replace(item, lab_crawl=None)


def run_import_labs(
    paths: Paths, env: Env, sources: Sequence[Path]
) -> tuple[Path, lab_research.Report]:
    """``atelier labcrawl --import FILE...``: check the researched lab sites in ``sources``
    against the saved people, merge the accepted ones into ``local/lab_research.json``, lay
    them over the people, save the state and rewrite the site; (index, report). Nothing is
    fetched (``atelier labcrawl`` then reads the new links). The caller holds the run lock.
    Raises ValueError (naming the file) for a file that is not usable TOML; nothing is
    written then."""
    warnings: list[str] = []
    today = env.today
    items = load_state(paths.state, today=today, warnings=warnings)
    blocks: list[object] = []
    for source in sources:
        try:
            blocks += lab_research.read_file(source)
        except ValueError as exc:
            raise ValueError(f"{source.name}: {exc}") from None
    found, report = lab_research.validate(blocks, items, today)
    stored = lab_research.load_research(paths.lab_research, today=today, warnings=warnings)
    merged = lab_research.merge(stored, found)
    lab_research.save_research(paths.lab_research, merged)
    items = [_drop_stale_crawl(i) for i in _researched(paths, items, today, warnings)]
    items = labcrawl.attach(
        items, labcrawl.load_cache(paths.labcrawl, warnings=warnings, today=today)
    )
    save_state(paths.state, items)
    index, _ = regenerate_site(paths, items, warnings, today=today, now=env.now, drop=_stale_labs)
    return index, report


def _not_less(path: Path, raw: Mapping[str, Any]) -> None:
    """Stop an import that would leave the directory much emptier than it is: its files were read in
    part, or are not the ones that made it."""
    if not raw["labs"]:
        raise ValueError("no lab was read from the survey; the directory stays as it is")
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        had = {k: len(old[k]) for k in ("labs", "people")}
    except (OSError, ValueError, KeyError, TypeError):
        return
    for what, n in had.items():
        if 4 * len(raw[what]) < 3 * n:
            raise ValueError(
                f"the survey gives {len(raw[what])} {what} and {path.name} has {n}; it stays as it is"
                " (move it away first when fewer is right)"
            )


def run_import_directory(
    paths: Paths, env: Env, survey: Path, art: Sequence[Path]
) -> tuple[Path, SurveyReport, directory.Directory]:
    """``atlr directory import``: the survey's parts folded into ``private-data/directory.json``, with the
    corrections of ``directory-fixes.toml`` beside it, then the site rewritten. The new file is tried
    against the saved people first; one that cannot be used (two labs with one id) raises ValueError
    and leaves the old file in place. The caller holds the run lock."""
    parts = [survey] if survey.is_file() else sorted(survey.glob("*.json"))
    if not parts:
        raise ValueError(f"{survey}: no .json files")
    fields = load_fields()
    fixes = read_fixes(paths.directory.with_name(FIXES))
    raw, report = collect(parts, art, fields, fixes)
    _not_less(paths.directory, raw)
    warnings: list[str] = []
    today = env.today
    items = load_state(paths.state, today=today, warnings=warnings)
    labs = labs_file.load_labs(paths.labs, items, warnings=warnings) or {}
    paths.directory.parent.mkdir(parents=True, exist_ok=True)
    trial = paths.directory.with_suffix(".new")
    try:
        atomic_write_json(trial, raw)
        _, found = directory.research(trial, items, labs, fields, warnings=warnings)
        left = directory.filler_left(found)
        report.notes.append(f"lines on their work that keep a filler opening: {left}")
        os.replace(trial, paths.directory)
    finally:
        trial.unlink(missing_ok=True)
    index, _ = regenerate_site(paths, items, warnings, today=today, now=env.now, drop=_stale_labs)
    return index, report, found


def _curated_pages(paths: Paths, warnings: list[str]) -> dict[str, tuple[str, ...]]:
    """The pages ``opportunities.toml`` lists for each catalogue item (its url, also_urls and an
    apply_url found on the official page), by item id: the only pages a catalogue item is read
    at. No file or a broken one gives none (catalogue items then count as any other item)."""
    catalogue = load_opportunities(paths, [], warnings)
    if catalogue is None:
        return {}
    return {
        entry_id(e.id): (
            e.url,
            *e.also_urls,
            *((e.apply_url,) if e.apply_url and e.apply_source != "search" else ()),
        )
        for e in catalogue.entries
    }


def run_confirm(
    paths: Paths,
    env: Env,
    *,
    budget: int = CONFIRM_BUDGET,
    max_age: int = CONFIRM_MAX_AGE,
    only: str | None = None,
    minutes: float = CONFIRM_MINUTES,
    web_budget: int = CONFIRM_WEB_BUDGET,
) -> Path:
    """``atelier confirm``: re-read the own page of every program (polite fetcher, robots.txt,
    address guard on every hop), confirm its deadline and who can apply from the page text (code
    first, then the AI (the ``page_reader`` model) for what code leaves open; every claim keeps
    a verbatim quote),
    cache the readings and regenerate the site. Readings younger than ``max_age`` days are
    kept; at most ``budget`` pages are read and the run stops after ``minutes``. Readings are
    saved at once (every few pages, and at the end, outside the run lock), and the state is
    read again under the run lock just before the site is written. Each save takes the
    readings lock and merges with the file as it is then (``merge_readings``), so a
    deep-research import that ran meanwhile is never overwritten. A program none of whose pages can be read goes to the web-enabled
    fallback (``env.web_runner``, at most ``web_budget`` per run)."""
    if budget < 0 or max_age < 0 or web_budget < 0 or not math.isfinite(minutes) or minutes <= 0:
        raise ValueError(
            "--budget, --max-age and --web-budget cannot be negative; --minutes must be positive"
        )
    warnings: list[str] = []
    today = env.today
    items = load_state(paths.state, today=today, warnings=warnings)
    sources = load_sources(paths.sources)
    readings = load_readings(paths.readings, today=today, warnings=warnings)
    base = dict(readings)

    def save(ours: dict[str, PageReading]) -> None:
        with readings_lock(paths):
            disk = load_readings(paths.readings, today=today, warnings=[])
            save_readings(paths.readings, merge_readings(disk, base, ours))

    ai = GuardedRunner(env.runner)
    web = GuardedRunner(env.web_runner)
    fetcher = Fetcher(env.client, env.delay, sleep=env.sleep)
    env.log("page re-read")
    end = env.clock() + minutes * 60

    readings = confirm_pages(
        items,
        readings,
        lambda url: fetcher.text("page re-read", url, allow=lambda u: safe_url(u, https_only=True)),
        ai if ai.enabled else None,
        today,
        listing_urls=_listing_urls(sources),
        blocked_hosts=blocked_hosts(sources),
        source_hosts=frozenset((urlsplit(s.url).hostname or "").lower() for s in sources),
        curated=_curated_pages(paths, warnings),
        stop=lambda: env.clock() > end,
        budget=budget,
        max_age=max_age,
        only=only,
        warnings=warnings,
        log=env.log,
        checkpoint=save,
        fallback=make_fallback(web, today) if web.enabled else None,
        web_budget=web_budget,
    )
    for w in warnings:
        env.log(f"warning: {w}")
    env.log("write site")
    save(readings)  # first: a busy run lock must not lose the reading
    with run_lock(paths.lock, holder="confirm"):
        items = load_state(paths.state, today=today, warnings=[])
        index, _ = regenerate_site(paths, items, [], today=today, now=env.now)
    return index


def unreadable_report(paths: Paths, today: date) -> tuple[str, int]:
    """``atelier confirm --unreadable``: (the deep-research prompt for every program whose page
    neither atlr nor the web fallback could read, how many there are). Nothing is fetched."""
    warnings: list[str] = []
    items = load_state(paths.state, today=today, warnings=warnings)
    readings = load_readings(paths.readings, today=today, warnings=warnings)
    rows = unreadable_items(items, readings)
    return (unreadable_prompt(rows, today) if rows else ""), len(rows)


def run_import_research(
    paths: Paths, env: Env, source: Path, *, verified: bool = False
) -> tuple[Path, int]:
    """``atelier confirm --import-research FILE``: fold the deep-research TOML answers into the
    readings (provenance "deep research"), then regenerate the site; (index, readings added).
    ``verified`` (``--verified``): answers a second pass checked, kept beside any item's page
    reading (``web_fallback.import_research``). The load, merge and save run under the run lock
    and the readings lock (a ``confirm`` run saves its readings under the readings lock and
    merges, so neither overwrites the other). Raises ValueError for a file that is not TOML or is
    too large."""
    warnings: list[str] = []
    today = env.today
    with run_lock(paths.lock, holder="confirm"):
        items = load_state(paths.state, today=today, warnings=warnings)
        with readings_lock(paths):  # a confirm run saves its readings under this lock only
            before = load_readings(paths.readings, today=today, warnings=warnings)
            after = import_research(
                source, items, before, today, warnings=warnings, verified=verified
            )
            save_readings(paths.readings, after)
        added = sum(1 for k, v in after.items() if before.get(k) is not v)
        for w in warnings:
            env.log(f"warning: {w}")
        index, _ = regenerate_site(paths, items, [], today=today, now=env.now)
    return index, added


def _stale_contacts(warning: str) -> bool:
    return _stale_labs(warning) or warning.startswith(
        ("Contacts:", "Research activity:", "Researchers only:")
    )


def run_contacts(paths: Paths, env: Env, *, budget: int | None = None) -> Path:
    """``atelier contacts``: read profile pages for emails and lab links, look up recent works,
    mark research activity on the saved items (no other collection), then regenerate the
    site. ``budget`` overrides ``[researchers] budget`` for this run."""
    warnings: list[str] = []
    config = load_profile(paths.profile).researchers
    if budget is not None:
        config = replace(config, budget=budget)
    items = load_state(paths.state, today=env.today, warnings=warnings)
    fetcher = Fetcher(env.client, env.delay, sleep=env.sleep)
    env.log(FULL_STEPS[24])
    saved = items
    items = _contacts_step(paths, env, fetcher, config, items, warnings, openalex_ok=True)
    items = _researched(paths, items, env.today, warnings, previous=saved)
    env.log("save state")
    save_state(paths.state, items)
    env.log("write site")
    index, _ = regenerate_site(
        paths, items, warnings, today=env.today, now=env.now, drop=_stale_contacts
    )
    return index
