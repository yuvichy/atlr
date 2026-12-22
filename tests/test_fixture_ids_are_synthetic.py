"""Record ids in the test fixtures are invented, never copied from a live page.

A real event, page-node, award or author id looks up the real record (and the person it names)
even after every name around it is changed. Invented ids sit in reserved ranges: tiny ones
(< 10), nav and page nodes from 9000, events (on any host) in 900000-999999, NSF awards in
9000000-9099999; OpenAlex author and work ids are zero-padded or short. Airtable record ids
are ``recEXAMPLE`` plus seven digits, UUIDs are zero-padded (``00000000-0000-0000-0000-9...``)
and an event-platform or form link (Luma, Partiful, Tally, Eventbrite) carries "example" or
"exmpl", or is at most two characters. A search-service app id or key and a CMS theme token or
site hash carry "EXAMPLE" or are all zeros. Runs on the fixtures alone, with no private data.
"""

import re
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
FILES = sorted(
    p
    for p in TESTS.rglob("*")
    if p.is_file() and p.suffix in {".html", ".json", ".ics", ".rss", ".toml", ".py", ".xml"}
)

EVENT = re.compile(r"/events?/(\d+)")
NODE = re.compile(
    r'(?:system-path="node/|page-node-|data-history-node-id="|about="/node/|currentPath":"node\\/)'
    r"(\d+)"
)
AWARD = re.compile(r"AWD_ID=(\d+)")
AUTHOR = re.compile(r"openalex\.org/([AW])(\d+)")
# a person's class-year slug ("#<first>-<last>-ab-24-photo") and a CDN token that pins one real photo
CLASS_YEAR = re.compile(
    r"(?<![a-z])[a-z]{2,}-[a-z]{2,}-(?:ab|bs|ba|sb|ma|ms|phd|md|jd|mba)-?\d{2}(?!\d)"
)
ITOK = re.compile(r"[?&](?:amp;)?itok=[\w-]+")
AIRTABLE = re.compile(r"(?<![A-Za-z0-9])rec[A-Za-z0-9]{14}(?![A-Za-z0-9])")
INVENTED_AIRTABLE = re.compile(r"recEXAMPLE\d{7}")
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SERVICE_KEY = re.compile(
    r'(?:algoliaApplicationId|algoliaApiKey|theme_token|permissionsHash|version_hash)"?\s*:\s*"([^"]*)"'
)
PLATFORM = re.compile(
    r"(?:lu\.ma|luma\.com|partiful\.com/e|tally\.so/r|eventbrite\.[a-z.]+/e)/(?:event/|ics/)?([\w-]+)"
)


def _invented(value: str, floor: int, ceiling: int | None = None) -> bool:
    n = int(value)
    return n < 10 or (n >= floor and (ceiling is None or n < ceiling))


# path words of the platforms themselves ("api.lu.ma/ics/get?...")
_ROUTES = frozenset({"get", "discover", "calendar", "user"})


def _placeholder_token(token: str) -> bool:
    low = token.lower()
    return len(token) <= 2 or low in _ROUTES or "example" in low or "exmpl" in low


@pytest.mark.parametrize(
    ("text", "flagged"),
    [
        ('"id": "recEXAMPLE0000001"', False),
        ('"id": "recAbCdEfGhIjKlMn"', True),
        ("searchId=00000000-0000-0000-0000-000000000000", False),
        ('"id":"12345678-abcd-4ef0-8123-456789abcdef"', True),
        ("https://luma.com/exmpl001 https://lu.ma/x https://tally.so/r/EXMPL1", False),
        ("https://luma.com/abc12xyz", True),
        ("https://partiful.com/e/AbCdEfGh12", True),
        ("https://luma.com/event/evt-EXAMPLE0000004 https://api.lu.ma/ics/get?id=1", False),
        ("https://luma.com/event/evt-AbCdEfGh12", True),
        ("https://www.eventbrite.com/e/example-900001", False),
    ],
)
def test_the_id_patterns_tell_invented_from_real(text: str, flagged: bool) -> None:
    hits = [m for m in AIRTABLE.findall(text) if not INVENTED_AIRTABLE.fullmatch(m)]
    hits += [m for m in UUID.findall(text) if not m.startswith("00000000-0000-0000-0000-")]
    hits += [m for m in PLATFORM.findall(text) if not _placeholder_token(m)]
    assert bool(hits) is flagged


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(TESTS)))
def test_fixture_record_ids_are_in_the_invented_ranges(path: Path) -> None:
    if path == Path(__file__).resolve():
        return  # its own examples of real-looking ids
    text = path.read_text(errors="replace")
    bad = [m.group(0) for m in EVENT.finditer(text) if not _invented(m.group(1), 900000, 1000000)]
    bad += [m.group(0) for m in NODE.finditer(text) if not _invented(m.group(1), 9000)]
    bad += [m.group(0) for m in AWARD.finditer(text) if not _invented(m.group(1), 9000000, 9100000)]
    bad += [
        m.group(0)
        for m in AUTHOR.finditer(text)
        if len(m.group(2)) > 4 and not m.group(2).startswith(("0000", "9000"))
    ]
    bad += CLASS_YEAR.findall(text.lower()) + ITOK.findall(text)
    bad += [m for m in AIRTABLE.findall(text) if not INVENTED_AIRTABLE.fullmatch(m)]
    bad += [m for m in UUID.findall(text) if not m.startswith("00000000-0000-0000-0000-")]
    bad += [m for m in PLATFORM.findall(text) if not _placeholder_token(m)]
    bad += [m for m in SERVICE_KEY.findall(text) if "EXAMPLE" not in m and set(m) != {"0"}]
    assert bad == [], f"real-looking record ids in {path.name}: {bad[:5]}"
