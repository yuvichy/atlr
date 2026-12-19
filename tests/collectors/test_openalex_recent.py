"""OpenAlex recent-work counts per person (``recent_work_counts``). Fakes are shaped like the
real /authors response (checked live 2026-12-19: ``counts_by_year`` entries with ``year`` and
``works_count``); nothing touches the network."""

from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from atelier.collectors.openalex import UCHICAGO_INSTITUTION_IDS, recent_work_counts


def author(aid: str, name: str, years: dict[int, int]) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/{aid}",
        "display_name": name,
        "counts_by_year": [{"year": y, "works_count": n} for y, n in years.items()],
    }


def client(
    by_name: dict[str, Any], by_id: dict[str, dict[str, Any]], seen: list[str]
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(urlsplit(str(request.url)).query)
        flt = query["filter"][0]
        if flt.startswith("ids.openalex:"):
            ids = flt.removeprefix("ids.openalex:").split("|")
            seen.append("ids:" + ",".join(ids))
            return httpx.Response(200, json={"results": [by_id[a] for a in ids if a in by_id]})
        assert flt == f"affiliations.institution.id:{'|'.join(UCHICAGO_INSTITUTION_IDS)}"
        name = query["search"][0]
        seen.append(f"search:{name}")
        reply = by_name.get(name, [])
        if isinstance(reply, int):
            return httpx.Response(reply)
        if reply == "down":
            raise httpx.ConnectError("down")
        if reply == "garbage":
            return httpx.Response(200, text="not json")
        return httpx.Response(200, json={"results": reply})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_counts_works_since_the_year_by_id_and_by_name() -> None:
    seen: list[str] = []
    fake = client(
        {
            "Odrin Vasquel": [
                author("A1", "Odrin V. Vasquel", {2023: 9, 2024: 2, 2025: 3}),
                author("A2", "O. Vasquel", {2026: 1}),  # a split profile: summed
                author("A3", "Aurick Smith", {2025: 50}),  # another person: ignored
            ],
            "Nobody Here": [],
            "Bo Example": [author("A4", "Rowena Example", {2025: 4})],
        },
        {"A9": author("A9", "Ulvar Brockwater", {2024: 1, 2026: 2, 2020: 7})},
        seen,
    )
    warnings: list[str] = []
    got = recent_work_counts(
        fake,
        {
            "vasquel": ("Odrin Vasquel, PhD", ()),
            "ulvar": ("Ulvar Brockwater", ("https://openalex.org/A9",)),
            "none": ("Nobody Here", ()),
            "bo": ("Bo Example", ()),
        },
        since_year=2024,
        warnings=warnings,
    )
    # An author search that finds nobody is unknown (None), not a real zero: it must not let
    # the person be marked as having no research activity.
    assert got == {"vasquel": 6, "ulvar": 3, "none": None, "bo": None}
    assert seen[0] == "ids:A9"
    assert sorted(seen[1:]) == [
        "search:Bo Example",
        "search:Nobody Here",
        "search:Odrin Vasquel",
    ]
    assert warnings == []


def test_failures_are_unknown_and_rate_limit_stops() -> None:
    seen: list[str] = []
    fake = client(
        {"Ulvar Brockwater": 500, "Gwenna Marlish": "garbage", "Kat Johnson": 429}, {}, seen
    )
    warnings: list[str] = []
    got = recent_work_counts(
        fake,
        {
            "a": ("Ulvar Brockwater", ()),
            "g": ("Gwenna Marlish", ()),
            "k": ("Kat Johnson", ()),
            "z": ("Zed Last", ()),
            "nameless": ("Dr.", ()),
        },
        since_year=2024,
        warnings=warnings,
    )
    assert got == {"a": None, "g": None, "k": None, "z": None, "nameless": None}
    assert "search:Zed Last" not in seen
    assert len(warnings) == 1 and "3 of 4" in warnings[0] and "rate limit" in warnings[0]


def test_malformed_records_count_as_unknown() -> None:
    seen: list[str] = []
    bad = {"id": "https://openalex.org/A1", "display_name": "Ulvar Brockwater", "counts_by_year": 3}
    odd = {"id": "https://openalex.org/A2", "display_name": 7, "counts_by_year": []}
    rows = {
        "id": "https://openalex.org/A3",
        "display_name": "Ulvar Brockwater",
        "counts_by_year": [{"year": "2025", "works_count": 1}, 5],
    }
    fake = client({"Ulvar Brockwater": [bad, odd, rows]}, {}, seen)
    got = recent_work_counts(fake, {"a": ("Ulvar Brockwater", ())}, since_year=2024, warnings=[])
    assert got == {"a": 0}
    fake = client({"Ulvar Brockwater": {"not": "a list"}}, {}, seen)
    assert recent_work_counts(
        fake, {"a": ("Ulvar Brockwater", ())}, since_year=2024, warnings=[]
    ) == {"a": None}


def test_connection_error_is_unknown() -> None:
    fake = client({"Ulvar Brockwater": "down"}, {}, [])
    warnings: list[str] = []
    got = recent_work_counts(
        fake, {"a": ("Ulvar Brockwater", ())}, since_year=2024, warnings=warnings
    )
    assert got == {"a": None} and "author search failed" in warnings[0]


def test_records_without_yearly_counts_are_unknown_not_zero() -> None:
    seen: list[str] = []
    bare = {"id": "https://openalex.org/A1", "display_name": "Ulvar Brockwater"}
    fake = client({"Ulvar Brockwater": [bare]}, {"A1": bare}, seen)
    people = {
        "by_id": ("Ulvar Brockwater", ("https://openalex.org/A1",)),
        "by_name": ("Ulvar Brockwater", ()),
    }
    got = recent_work_counts(fake, people, since_year=2024, warnings=[])
    assert got == {"by_id": None, "by_name": None}


def test_a_known_nickname_matches_its_formal_name_when_it_is_the_only_one() -> None:
    seen: list[str] = []
    fake = client(
        {
            "Vicky Example": [author("A1", "Victoria Example", {2025: 4})],
            "Bill Xample": [
                author("A2", "William Xample", {2025: 2}),
                author("A3", "Ed Xample", {}),
            ],
            # two nickname matches are two people as far as we can tell: neither is taken
            "Will Quixby": [
                author("A4", "William Quixby", {2025: 9}),
                author("A5", "Wilbur Quixby", {2025: 9}),
                author("A6", "Billy Quixby", {2025: 9}),
            ],
            # an exact match wins over a nickname match
            "Trish Exact": [
                author("A7", "Trish Exact", {2025: 1}),
                author("A8", "Patricia Exact", {2025: 5}),
            ],
        },
        {},
        seen,
    )
    people = {
        "vicky": ("Vicky Example", ()),
        "bill": ("Bill Xample", ()),
        "will": ("Will Quixby", ()),
        "trish": ("Trish Exact", ()),
    }
    got = recent_work_counts(fake, people, since_year=2024, warnings=[])
    assert got == {"vicky": 4, "bill": 2, "will": None, "trish": 1}


@pytest.mark.parametrize(
    ("wanted", "found"),
    [
        ("Jerome Lee", "Theodora Lee"),
        ("Dyfan Smith", "Douglasina Smith"),
        ("Merrit Cheung", "Merritt Cheung"),
        ("Meriel Johnson", "Merie Johnson"),
        ("Xiaoyu Zhang", "Xiaoming Zhang"),
        ("Yuxen Chao", "Yuxiang Chao"),
        ("Jiaxuming Tsai", "Jiaxu Tsai"),
    ],
)
def test_first_names_sharing_a_prefix_are_different_people(wanted: str, found: str) -> None:
    fake = client({wanted: [author("A1", found, {2025: 7})]}, {}, [])
    got = recent_work_counts(fake, {"k": (wanted, ())}, since_year=2024, warnings=[])
    assert got == {"k": None}
