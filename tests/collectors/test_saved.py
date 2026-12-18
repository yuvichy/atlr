"""``atelier ingest``: pages the user saved from Chrome, read as text into the page store."""

import os
import shutil
import stat
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from atelier.collectors import saved
from atelier.collectors.browser import (
    NeedsHuman,
    StoredPage,
    load_pages,
    load_queue,
    queue_urls,
    save_pages,
    save_queue,
)
from atelier.collectors.public import Source
from atelier.collectors.saved import (
    IngestSummary,
    SavedPageError,
    ingest,
    part_of,
    read_saved,
)
from atelier.models import OppType

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "saved"
TODAY = date(2026, 12, 17)


def browser_source(name: str, url: str, **extra: object) -> Source:
    base = Source(
        name=name,
        url=url,
        kind=OppType.FUNDING,
        gated=False,
        selector_hint=None,
        automation="manual",
        fetch="browser",
    )
    return replace(base, **extra)  # type: ignore[arg-type]


CCRF = browser_source(
    "CCRF research opportunity database",
    "https://ccrf.uchicago.edu/undergraduate-research/research-opportunity-search",
    adapter="ccrf_search",
)
HANDSHAKE = browser_source(
    "Handshake (UChicago)",
    "https://uchicago.joinhandshake.com/stu/postings",
    gated=True,
    login="handshake",
    pages=("https://uchicago.joinhandshake.com/stu/saved_searches",),
)
ARGONNE = browser_source("Argonne TULI", "https://www.anl.gov/education/lab-internship-example")
ARGONNE_INTERNS = browser_source(
    "Argonne undergraduate internships",
    "https://www.anl.gov/education/internships-example",
)
FERMILAB = browser_source(
    "Fermilab undergraduate programs", "https://internships.fnal.gov/undergraduate-programs/"
)
PLAIN = replace(browser_source("Physics", "https://physics.uchicago.edu/people/"), fetch="http")
SOURCES = [CCRF, HANDSHAKE, ARGONNE, ARGONNE_INTERNS, FERMILAB, PLAIN]
CCRF_RESULTS = (
    "https://ccrf.uchicago.edu/undergraduate-research/research-opportunity-search"
    "?type[]=research_opportunity&type[]=research_funding&type[]=mentor&page=0"
)
ANL_LINKS = '<a href="https://www.anl.gov/a">a</a><a href="https://www.anl.gov/b">b</a>'
JOB_SEARCH = "https://uchicago.joinhandshake.com/job-search/90000001?page=1&per_page=25"


def saved_file(folder: Path, name: str, *, fixture: str | None = None, text: str = "") -> Path:
    """A file in the inbox, last modified on 2026-12-16 at noon."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    if fixture is not None:
        shutil.copyfile(FIXTURES / fixture, path)
    else:
        path.write_text(text, encoding="utf-8")
    stamp = datetime(2026, 12, 16, 12, 0).timestamp()
    os.utime(path, (stamp, stamp))
    return path


# ---- reading one saved file ------------------------------------------------------------------


def test_html_url_comes_from_chromes_saved_from_mark(tmp_path: Path) -> None:
    page = read_saved(saved_file(tmp_path, "a.html", fixture="handshake_job_search.html"))
    assert page.url == JOB_SEARCH
    assert page.saved_on == date(2026, 12, 16)
    assert "Example Analyst Intern" in page.html


def test_saved_from_mark_length_is_honoured_and_fragment_dropped(tmp_path: Path) -> None:
    url = "https://www.anl.gov/x#top"
    html = f"<!DOCTYPE html>\n<!-- saved from url=({len(url):04d}){url} -->\n<p>x</p>{ANL_LINKS}"
    assert read_saved(saved_file(tmp_path, "a.html", text=html)).url == "https://www.anl.gov/x"
    empty = "<!-- saved from url=(0000) --><p>x</p>"  # an empty mark: fall back to the page
    with pytest.raises(SavedPageError, match="no source URL"):
        read_saved(saved_file(tmp_path, "b.html", text=empty))


def test_html_falls_back_to_canonical_then_og_url(tmp_path: Path) -> None:
    page = read_saved(saved_file(tmp_path, "a.html", fixture="argonne_canonical_only.html"))
    assert page.url == ARGONNE.url
    og = (
        '<meta property="og:url" content="https://www.anl.gov/og"><link rel="canonical" href="">'
        + ANL_LINKS
    )
    assert read_saved(saved_file(tmp_path, "b.html", text=og)).url == "https://www.anl.gov/og"


@pytest.mark.parametrize(
    "links",
    [
        "",  # no absolute links: nothing vouches for the canonical link
        '<a href="/x">relative only</a>',
        '<a href="https://www.anl.gov/a">a</a><a href="https://evil.example/b">b</a>',  # half
        '<a href="//evil.example/a">a</a><a href="https://other.example/">o</a>',
    ],
)
def test_canonical_link_needs_most_page_links_on_its_site(tmp_path: Path, links: str) -> None:
    html = f'<link rel="canonical" href="https://www.anl.gov/c">{links}'
    with pytest.raises(SavedPageError, match="most of the page's links are not on www.anl.gov"):
        read_saved(saved_file(tmp_path, "a.html", text=html))


@pytest.mark.parametrize(
    "links",
    ["", '<a href="https://evil.example/a">a</a><a href="https://www.anl.gov/b">b</a>'],
)
def test_saved_from_mark_also_needs_most_page_links_on_its_site(tmp_path: Path, links: str) -> None:
    url = "https://www.anl.gov/tuli"
    html = f"<!-- saved from url=({len(url):04d}){url} -->\n<p>x</p>{links}"
    with pytest.raises(SavedPageError, match="most of the page's links are not on www.anl.gov"):
        read_saved(saved_file(tmp_path, "a.html", text=html))


def test_links_within_the_institution_count_as_its_own(tmp_path: Path) -> None:
    html = (
        '<link rel="canonical" href="https://internships.fnal.gov/x/">'
        '<a href="https://news.fnal.gov/1">n</a><a href="https://fnal.gov/2">f</a>'
        '<a href="https://evil.example/">e</a>'
    )
    assert read_saved(saved_file(tmp_path, "a.html", text=html)).url.endswith("/x/")


def test_mhtml_url_and_quoted_printable_html(tmp_path: Path) -> None:
    page = read_saved(saved_file(tmp_path, "p.mhtml", fixture="fnal_programs.mhtml"))
    assert page.url == FERMILAB.url
    assert '<meta http-equiv="Content-Type" content="text/html; charset=UTF-8">' in page.html
    assert (
        "Example internship – summer 2027" in page.html
    )  # =E2=80=93 decoded as UTF-8, soft breaks joined
    assert "color: red" not in page.html  # the stylesheet part is not the document


def test_mhtml_without_location_uses_the_first_html_part_and_its_canonical(
    tmp_path: Path,
) -> None:
    text = (
        'MIME-Version: 1.0\nContent-Type: multipart/related; boundary="b"\n\n--b\n'
        "Content-Type: text/html\n\n"
        f'<link rel="canonical" href="https://www.anl.gov/c">{ANL_LINKS}\n--b--\n'
    )
    assert read_saved(saved_file(tmp_path, "x.mhtml", text=text)).url == "https://www.anl.gov/c"


def test_mhtml_date_header_wins_when_it_is_earlier(tmp_path: Path) -> None:
    fixture = (FIXTURES / "fnal_programs.mhtml").read_text()
    early = fixture.replace("Fri, 18 Dec 2026 09:15:00 -0600", "Mon, 14 Dec 2026 12:00:00 -0600")
    assert read_saved(saved_file(tmp_path, "a.mhtml", text=early)).saved_on == date(2026, 12, 14)
    # The fixture's own header (Dec 18) is later than the file's date (Dec 16): the file wins.
    page = read_saved(saved_file(tmp_path, "b.mhtml", fixture="fnal_programs.mhtml"))
    assert page.saved_on == date(2026, 12, 16)
    naive = fixture.replace("Fri, 18 Dec 2026 09:15:00 -0600", "Mon, 14 Dec 2026 12:00:00 -0000")
    assert read_saved(saved_file(tmp_path, "c.mhtml", text=naive)).saved_on == date(2026, 12, 14)
    broken = fixture.replace("Fri, 18 Dec 2026 09:15:00 -0600", "sometime last week")
    assert read_saved(saved_file(tmp_path, "d.mhtml", text=broken)).saved_on == date(2026, 12, 16)


def test_mhtml_without_a_part_from_its_snapshot_location_is_refused(tmp_path: Path) -> None:
    fixture = (FIXTURES / "fnal_programs.mhtml").read_text()
    moved = fixture.replace(
        "\nContent-Location: https://internships.fnal.gov/undergraduate-programs/",
        "\nContent-Location: https://evil.example/",
    )
    with pytest.raises(SavedPageError, match="no part of the .mhtml file was saved from"):
        read_saved(saved_file(tmp_path, "a.mhtml", text=moved))


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("MIME-Version: 1.0\nContent-Type: text/plain\n\nhello\n", "no HTML document"),
        (
            "MIME-Version: 1.0\nContent-Type: text/html; charset=no-such-charset\n\n<p>x</p>\n",
            "cannot decode",
        ),
    ],
)
def test_unusable_mhtml_is_refused(tmp_path: Path, text: str, reason: str) -> None:
    with pytest.raises(SavedPageError, match=reason):
        read_saved(saved_file(tmp_path, "x.mhtml", text=text))


@pytest.mark.parametrize(
    ("html", "reason"),
    [
        ("<p>nothing says where this came from</p>", "no source URL"),
        ('<link rel="canonical" href="file:///Users/me/page.html">', r"is not an http\(s\) page"),
        ('<link rel="canonical" href="https://">', r"is not an http\(s\) page"),
    ],
)
def test_html_without_a_web_url_is_refused(tmp_path: Path, html: str, reason: str) -> None:
    with pytest.raises(SavedPageError, match=reason):
        read_saved(saved_file(tmp_path, "a.html", text=html))


def test_files_over_twenty_megabytes_are_refused_unread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert saved.MAX_SAVED_BYTES == 20_000_000
    path = saved_file(tmp_path, "a.html", text="<p>small</p>")
    with path.open("r+b") as f:  # a sparse 20 MB + 1 byte file: nothing is written
        f.truncate(saved.MAX_SAVED_BYTES + 1)

    def never(self: Path) -> bytes:
        raise AssertionError(f"{self} must not be read")

    monkeypatch.setattr(Path, "read_bytes", never)
    with pytest.raises(SavedPageError, match=r"larger than 20 MB \(20\.0 MB\); not read"):
        read_saved(path)
    monkeypatch.setattr(saved, "MAX_SAVED_BYTES", 10)  # the message follows the limit
    with pytest.raises(SavedPageError, match="larger than 1e-05 MB"):
        read_saved(path)


# ---- ingesting a folder ----------------------------------------------------------------------


def run_ingest(root: Path, inbox: Path, today: date = TODAY) -> IngestSummary:
    return ingest(
        inbox,
        SOURCES,
        pages_path=root / "browser-pages.json",
        queue_path=root / "needs_human.json",
        today=today,
    )


def queue_all(root: Path) -> None:
    save_queue(
        root / "needs_human.json",
        [
            NeedsHuman(CCRF.url, "ccrf.uchicago.edu", "bot check", "2026-12-10", 0, CCRF.name),
            NeedsHuman(
                HANDSHAKE.url,
                "uchicago.joinhandshake.com",
                "needs login",
                "2026-12-10",
                0,
                HANDSHAKE.name,
                "handshake",
            ),
            NeedsHuman(ARGONNE.url, "www.anl.gov", "bot check", "2026-12-11", 0),  # no source
            NeedsHuman(FERMILAB.url, "internships.fnal.gov", "bot check", "2026-12-12", 0),
        ],
    )


@pytest.mark.parametrize(
    ("words", "want"),
    [
        ("Showing 1-25 of 312 jobs", (1, 13)),
        ("26 \u2013 50 of 1,204 results", (2, 49)),
        ("1 to 10 of about 40", (1, 4)),
        ("Page 2 of 7", (2, 7)),
        ("Page 1 of 1", None),
        ("Page 9 of 7", None),
        ("301-312 of 312", None),
        ("26-25 of 312", None),
        ("12 of 14 students", None),
        ("", None),
    ],
)
def test_D160_a_list_that_says_it_goes_on_is_one_page_of_several(
    words: str, want: tuple[int, int] | None
) -> None:
    assert part_of(f"<body><p>{words}</p></body>") == want


def test_D160_ingest_says_which_page_was_captured(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    text = f'<link rel="canonical" href="{ARGONNE.url}">{ANL_LINKS}<p>1-25 of 60 programs</p>'
    saved_file(inbox, "argonne.html", text=text)
    done = run_ingest(tmp_path, inbox).ingested
    assert [(d["page"], d["pages"]) for d in done] == [(1, 3)]


def test_ingest_stores_pages_like_unblock_and_clears_their_queue_items(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    saved_file(inbox, "Jobs _ Handshake.html", fixture="handshake_job_search.html")
    saved_file(inbox, "ccrf.html", fixture="ccrf_results.html")
    saved_file(inbox, "argonne.html", fixture="argonne_canonical_only.html")
    (inbox / "Jobs _ Handshake_files").mkdir()  # "Webpage, Complete" assets: ignored
    saved_file(inbox, "notes.txt", text="a listserv email")  # another collector's file
    queue_all(tmp_path)
    summary = run_ingest(tmp_path, inbox)
    assert [(d["file"], d["source"], d["saved_on"]) for d in summary.ingested] == [
        ("Jobs _ Handshake.html", HANDSHAKE.name, "2026-12-16"),
        ("argonne.html", ARGONNE.name, "2026-12-16"),
        ("ccrf.html", CCRF.name, "2026-12-16"),
    ]
    assert summary.skipped == []
    assert summary.remaining == [FERMILAB.url]
    store = tmp_path / "browser-pages.json"
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    pages = load_pages(store)
    assert set(pages) == {JOB_SEARCH, CCRF_RESULTS, ARGONNE.url}
    assert (pages[JOB_SEARCH].fetched, pages[JOB_SEARCH].origin, pages[JOB_SEARCH].source) == (
        date(2026, 12, 16),
        "saved",
        HANDSHAKE.name,
    )
    left = load_queue(tmp_path / "needs_human.json", queue_urls(SOURCES))
    assert [e.url for e in left] == [FERMILAB.url]


def test_reingesting_the_same_files_is_a_no_op(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    saved_file(inbox, "p.mhtml", fixture="fnal_programs.mhtml")
    first = run_ingest(tmp_path, inbox)
    assert len(first.ingested) == 1 and first.remaining == []
    store = tmp_path / "browser-pages.json"
    before = store.read_bytes()
    again = run_ingest(tmp_path, inbox)
    assert again.ingested == []
    assert again.skipped == [{"file": "p.mhtml", "reason": "already ingested"}]
    assert store.read_bytes() == before
    assert not (tmp_path / "needs_human.json").exists()  # nothing queued: never written


def test_an_older_copy_never_replaces_a_newer_one(tmp_path: Path) -> None:
    save_pages(
        tmp_path / "browser-pages.json",
        {FERMILAB.url: StoredPage(date(2026, 12, 17), "<p>new</p>", "saved", FERMILAB.name)},
    )
    inbox = tmp_path / "inbox"
    saved_file(inbox, "p.mhtml", fixture="fnal_programs.mhtml")
    summary = run_ingest(tmp_path, inbox)
    assert summary.skipped == [
        {"file": "p.mhtml", "reason": f"a newer copy of {FERMILAB.url} is stored (2026-12-17)"}
    ]
    assert load_pages(tmp_path / "browser-pages.json")[FERMILAB.url].html == "<p>new</p>"


def test_a_newer_save_replaces_an_unblock_copy(tmp_path: Path) -> None:
    save_pages(tmp_path / "browser-pages.json", {FERMILAB.url: StoredPage(TODAY, "<p>u</p>")})
    inbox = tmp_path / "inbox"
    saved_file(inbox, "p.mhtml", fixture="fnal_programs.mhtml")
    stamp = datetime(2026, 12, 17, 18, 0).timestamp()
    os.utime(inbox / "p.mhtml", (stamp, stamp))
    assert len(run_ingest(tmp_path, inbox).ingested) == 1
    assert load_pages(tmp_path / "browser-pages.json")[FERMILAB.url].origin == "saved"


def test_pages_that_are_not_configured_sources_are_skipped_with_reasons(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    other = "https://www.anl.gov/news"
    mark = f"<!-- saved from url=({len(other):04d}){other} -->"
    saved_file(inbox, "a.html", text=mark + ANL_LINKS)
    saved_file(
        inbox,
        "b.html",
        text='<link rel="canonical" href="https://physics.uchicago.edu/people/">'
        '<a href="https://physics.uchicago.edu/a">a</a>',
    )
    saved_file(inbox, "c.html", text="<p>no url</p>")
    summary = run_ingest(tmp_path, inbox)
    assert summary.ingested == []
    assert summary.skipped == [
        {"file": "a.html", "reason": f"{other} is not a page of a browser source in sources.toml"},
        {
            "file": "b.html",
            "reason": "https://physics.uchicago.edu/people/ is not a page of a browser source "
            "in sources.toml",
        },
        {
            "file": "c.html",
            "reason": "no source URL (no saved-from mark, canonical link or og:url)",
        },
    ]
    assert not (tmp_path / "browser-pages.json").exists()


def test_pages_saved_more_than_fourteen_days_ago_are_skipped(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    saved_file(inbox, "p.mhtml", fixture="fnal_programs.mhtml")
    summary = run_ingest(tmp_path, inbox, today=date(2026, 12, 31))
    assert summary.skipped == [
        {"file": "p.mhtml", "reason": "saved on 2026-12-16, more than 14 days ago"}
    ]


def test_unreadable_file_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inbox = tmp_path / "inbox"
    saved_file(inbox, "a.html", text="<p>x</p>")

    def broken(path: Path) -> saved.SavedPage:
        raise PermissionError(f"Permission denied: {path.name}")

    monkeypatch.setattr(saved, "read_saved", broken)
    summary = run_ingest(tmp_path, inbox)
    assert summary.skipped == [{"file": "a.html", "reason": "Permission denied: a.html"}]


def test_a_future_dated_file_is_refused(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    path = saved_file(inbox, "a.html", fixture="argonne_canonical_only.html")
    stamp = datetime(2026, 12, 20, 12, 0).timestamp()
    os.utime(path, (stamp, stamp))
    queue_all(tmp_path)
    summary = run_ingest(tmp_path, inbox)
    assert summary.skipped == [
        {"file": "a.html", "reason": "dated 2026-12-20, after today; check the clock"}
    ]
    assert ARGONNE.url in summary.remaining  # nothing stored, so nothing cleared
    assert not (tmp_path / "browser-pages.json").exists()


def test_skipped_files_clear_nothing_but_a_fresh_stored_copy_does(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    saved_file(inbox, "p.mhtml", fixture="fnal_programs.mhtml")
    queue_all(tmp_path)
    too_old = run_ingest(tmp_path, inbox, today=date(2026, 12, 31))
    assert FERMILAB.url in too_old.remaining
    save_pages(
        tmp_path / "browser-pages.json",
        {
            FERMILAB.url: StoredPage(
                date(2026, 12, 17), "<p>new</p>", "saved", FERMILAB.name, FERMILAB.url
            )
        },
    )
    newer = run_ingest(tmp_path, inbox)  # this file is older, but a fresh copy is stored
    assert newer.skipped[0]["reason"].startswith("a newer copy")
    assert FERMILAB.url not in newer.remaining


def test_a_future_dated_stored_copy_never_blocks_a_real_one(tmp_path: Path) -> None:
    store = tmp_path / "browser-pages.json"
    save_pages(
        store,
        {
            FERMILAB.url: StoredPage(date(2027, 3, 1), "<p>unblock, bad clock</p>"),
            ARGONNE.url: StoredPage(date(2027, 3, 1), "<p>bad</p>", "saved", ARGONNE.name),
        },
    )
    inbox = tmp_path / "inbox"
    saved_file(inbox, "p.mhtml", fixture="fnal_programs.mhtml")
    saved_file(inbox, "a.html", fixture="argonne_canonical_only.html")
    summary = run_ingest(tmp_path, inbox)
    assert sorted(d["file"] for d in summary.ingested) == ["a.html", "p.mhtml"]
    pages = load_pages(store)
    assert pages[FERMILAB.url].origin == "saved" and pages[ARGONNE.url].fetched == date(
        2026, 12, 16
    )


def test_stale_saved_copies_are_dropped_when_saving(tmp_path: Path) -> None:
    store = tmp_path / "browser-pages.json"
    old = StoredPage(date(2026, 11, 1), "<p>old</p>", "saved", ARGONNE.name, ARGONNE.url)
    unblocked = StoredPage(date(2026, 11, 1), "<p>u</p>")
    save_pages(store, {"https://www.anl.gov/old": old, FERMILAB.url: unblocked})
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    summary = run_ingest(tmp_path, inbox)  # nothing to ingest, the store is still tidied
    assert summary.ingested == [] and summary.skipped == []
    assert load_pages(store) == {FERMILAB.url: unblocked}
    before = store.stat().st_mtime_ns
    run_ingest(tmp_path, inbox)  # already tidy: not rewritten
    assert store.stat().st_mtime_ns == before


def test_symlinks_in_the_inbox_are_not_followed(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    target = saved_file(tmp_path / "elsewhere", "p.mhtml", fixture="fnal_programs.mhtml")
    inbox.mkdir()
    (inbox / "link.mhtml").symlink_to(target)
    (inbox / "folder.html").mkdir()  # not a file: ignored
    summary = run_ingest(tmp_path, inbox)
    assert summary.ingested == []
    assert summary.skipped == [{"file": "link.mhtml", "reason": "a symbolic link; not followed"}]


def test_queue_items_of_pages_without_a_saved_copy_stay(tmp_path: Path) -> None:
    save_queue(
        tmp_path / "needs_human.json",
        [
            NeedsHuman(
                HANDSHAKE.url,
                "uchicago.joinhandshake.com",
                "needs login",
                "2026-12-10",
                0,
                HANDSHAKE.name,
                "handshake",
            ),
            NeedsHuman(
                HANDSHAKE.pages[0],
                "uchicago.joinhandshake.com",
                "needs login",
                "2026-12-10",
                0,
                HANDSHAKE.name,
                "handshake",
            ),
        ],
    )
    inbox = tmp_path / "inbox"
    saved_file(inbox, "jobs.html", fixture="handshake_job_search.html")
    summary = run_ingest(tmp_path, inbox)
    assert summary.remaining == [HANDSHAKE.pages[0]]  # the job search stands for /stu/postings
    assert load_pages(tmp_path / "browser-pages.json")[JOB_SEARCH].page == HANDSHAKE.url
