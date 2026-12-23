"""``atlr export`` (``atelier.export``, DESIGN 59) on the invented world: facts only, from a list of
columns, and never into a repository that anybody can see. Git runs on throwaway repositories."""

import csv
import json
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from research_fixture import LABS, PEOPLE, payload

from atelier import export as x
from atelier.views import View

PLANTED = "PRIVATE-MARKER"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(url: str, **_: Any) -> httpx.Response:
        raise AssertionError(f"asked {url}")

    monkeypatch.setattr(httpx, "head", refuse)


def rows(folder: Path, name: str) -> list[dict[str, str]]:
    with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def person(data: dict[str, Any], handle: str) -> dict[str, Any]:
    return next(i for i in data["items"] if i["id"] == PEOPLE[handle])  # type: ignore[no-any-return]


def rich() -> dict[str, Any]:
    """The invented world with one person of whom everything is known."""
    data = payload()
    solo = person(data, "solo")
    solo["extras"] = {
        "title": "Professor of Arguing",
        "citations": 120,
        "grants": [
            {"source": "NSF", "title": "Tides", "url": "https://nsf.example/1"},
            {"source": "NIH", "title": "Shores", "url": "https://nih.example/2"},
        ],
    }
    solo["recent"] = [{"date": "2026-11-04", "what": "=SUM(A1)", "url": "https://doi.org/1"}]
    solo["checked_facts"] = {d: "2026-12-20" for d in ("recent", "grants", "citations")}
    solo["contact_email"] = "wren@example.edu"
    solo["contacts"] = {"email": "wren@example.edu", "email_url": "https://cs.example.edu/wren"}
    solo["lab_crawl"] = {
        "signal": "welcomes",
        "evidence": "Come and argue.",
        "source_url": "https://lantern.example.edu/join",
    }
    return data


def plant(data: dict[str, Any]) -> dict[str, Any]:
    """The private marker in everything that says something about the user."""
    for rec in (*data["items"], *data["labs"]):
        rec.update(
            evidence={"fit": 5, "why": PLANTED, "thread": PLANTED},
            rating={"score": 3, "why": PLANTED},
            lab_fit={"why": PLANTED},
            fit_tier=PLANTED,
            fit_why=PLANTED,
            why_match=PLANTED,
            rec_why=PLANTED,
            note=PLANTED,
            a_key_of_tomorrow=PLANTED,
            search_blob={"tag": PLANTED},
        )
    data["fit"] = {"interests": [PLANTED]}
    data["marks"] = {PEOPLE["solo"]: {"note": PLANTED, "star": True, "star_at": "2026-12-20"}}
    return data


# ---- D219: the facts, and nothing about the user ------------------------------------------


@pytest.mark.parametrize("form", x.FORMS)
def test_D219_the_export_holds_facts_only(tmp_path: Path, form: str) -> None:
    files = x.export(plant(rich()), tmp_path / "out", form=form, with_contacts=True)
    assert sorted(f.name for f in (tmp_path / "out").iterdir()) == sorted(f.name for f in files)
    for file in files:
        assert PLANTED not in file.read_text(encoding="utf-8"), file.name


def test_the_columns_are_the_ones_on_the_list(tmp_path: Path) -> None:
    """A new column is added here on purpose: another project and its privacy rest on the list."""
    x.export(rich(), tmp_path)
    for name, columns in (("people", x.PEOPLE), ("labs", x.LABS), ("memberships", x.MEMBERSHIPS)):
        head = (tmp_path / f"{name}.csv").read_text(encoding="utf-8").splitlines()[0]
        assert head.split(",") == list(columns)
    assert (len(x.PEOPLE), len(x.LABS), len(x.MEMBERSHIPS)) == (32, 25, 4)
    about_you = ("fit", "rating", "star", "note", "why", "score", "interest", "email", "prestige")
    assert not [c for c in (*x.PEOPLE, *x.LABS) if any(w in c for w in about_you)]


def test_ratings_change_no_byte(tmp_path: Path) -> None:
    """facts_do_not_depend_on_interests: not the cells, and not the order either."""
    data = rich()
    x.export(data, tmp_path / "a")
    for rec in data["items"]:
        rec["evidence"] = {"fit": 1 + len(rec["title"]) % 5, "why": "x"}
        rec["fit_tier"], rec["score"] = "core", 0.1
    x.export(data, tmp_path / "b")
    for file in (tmp_path / "a").iterdir():
        assert file.read_bytes() == (tmp_path / "b" / file.name).read_bytes()


def test_a_person_with_everything_known(tmp_path: Path) -> None:
    x.export(rich(), tmp_path)
    solo = next(r for r in rows(tmp_path, "people") if r["id"] == PEOPLE["solo"])
    want = {
        "name": "Wren Halloway",
        "title": "Professor of Arguing",
        "org": "UChicago",
        "units": "Computer Science",
        "field_main": "ai",
        "field_others": "soc",
        "works_on": "How people argue with machines.",
        "ai_use": "builds",
        "ai_use_judged_by": "a model",
        "undergrads_code": "open",
        "undergrads_quote": "Come and argue.",
        "undergrads_url": "https://lantern.example.edu/join",
        "undergrads_source": "lab site",
        "latest_date": "2026-11-04",
        "latest_url": "https://doi.org/1",
        "grants": "NSF: Tides; NIH: Shores",
        "grant_urls": "https://nsf.example/1; https://nih.example/2",
        "citations": "120",
        "status": "core",
    }
    assert {k: solo[k] for k in want} == want
    assert solo["latest_what"] == "'=SUM(A1)"  # a spreadsheet must not run a title


def test_not_looked_up_is_not_none_found(tmp_path: Path) -> None:
    data = rich()
    other = person(data, "duo_a")
    other["extras"] = {"citations": 7, "grants": []}  # a number nobody dated
    x.export(data, tmp_path)
    got = next(r for r in rows(tmp_path, "people") if r["id"] == other["id"])
    assert (got["citations"], got["grants_checked"], got["recent_checked"]) == ("", "", "")


def test_labs_and_who_is_in_them(tmp_path: Path) -> None:
    x.export(rich(), tmp_path)
    labs = {r["id"]: r for r in rows(tmp_path, "labs")}
    assert set(labs) == set(LABS.values())
    lantern = labs[LABS["one_leader"]]
    assert (lantern["leader_ids"], lantern["leader_names"]) == (PEOPLE["solo"], "Wren Halloway")
    assert lantern["how_to_join"].startswith("Write to us") and lantern["how_to_join_url"]
    assert lantern["latest_what"] == "A paper on arguing"
    assert labs[LABS["leader_unlisted"]]["leader_names"] == "Dorrit Example"
    ties = [r for r in rows(tmp_path, "memberships") if r["lab_id"] == LABS["one_leader"]]
    assert [(t["person_name"], t["role"], bool(t["person_id"])) for t in ties] == [
        ("Wren Halloway", "leader", True),
        ("Tamsin Orrell", "member", True),
        ("Nils Example", "member", False),
        ("Percival Stroud", "alumni", True),
    ]


@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r"])
def test_no_cell_can_run_as_a_formula(start: str) -> None:
    assert x._cell(f"{start}1") == f"'{start}1"
    assert x._cell("–") == "–" and x._cell(0) == "0"


def test_json_keeps_lists_and_the_field_names(tmp_path: Path) -> None:
    (file, readme) = x.export(rich(), tmp_path, form="json")
    got = json.loads(file.read_text(encoding="utf-8"))
    assert (got["schema"], got["home"], got["date"]) == (1, "UChicago", "2026-12-17")
    assert {"id": "ai", "name": "AI and machine learning"} in got["fields"]
    solo = next(p for p in got["people"] if p["id"] == PEOPLE["solo"])
    assert solo["grants"] == ["NSF: Tides", "NIH: Shores"] and solo["citations"] == 120
    assert solo["latest_what"] == "=SUM(A1)"
    assert len(got["labs"]) == len(LABS) and got["memberships"]
    assert readme.name == "README.md"


def test_the_readme_says_what_each_column_is_and_how_full(tmp_path: Path) -> None:
    x.export(rich(), tmp_path)
    text = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert text.startswith(x.TITLE) and "**Private.**" in text
    for column in (*x.PEOPLE, *x.LABS, *x.MEMBERSHIPS):
        assert f"| `{column}` |" in text
    assert "| `citations` | OpenAlex citations; not comparable between fields | 1 |" in text


# ---- what has to be asked for -------------------------------------------------------------


def test_addresses_and_marks_go_to_files_of_their_own(tmp_path: Path) -> None:
    data = rich()
    data["marks"] = {
        PEOPLE["solo"]: {"star": True, "star_at": "2026-12-20", "level": "emailed", "mine_fit": 4},
        PEOPLE["duo_a"]: {"nfm": True, "nfm_at": "2026-12-19"},
        LABS["one_leader"]: {"note": "Ask in May."},
    }
    person(data, "duo_a")["profile"] = {"email": "ilse@example.edu"}
    x.export(data, tmp_path, with_contacts=True, with_mine=True)
    contacts = {r["person_id"]: r for r in rows(tmp_path, "contacts")}
    assert contacts[PEOPLE["solo"]]["email"] == "wren@example.edu"
    assert contacts[PEOPLE["solo"]]["email_url"] == "https://cs.example.edu/wren"
    assert contacts[PEOPLE["duo_a"]]["email_url"] == "" and len(contacts) == 2
    mine = {r["id"]: r for r in rows(tmp_path, "mine")}
    solo = mine[PEOPLE["solo"]]
    assert (solo["starred_on"], solo["email_status"], solo["your_fit"], solo["ai_fit"]) == (
        "2026-12-20",
        "emailed",
        "4",
        "5",
    )
    assert mine[PEOPLE["duo_a"]]["not_doing_on"] == "2026-12-19"
    assert mine[LABS["one_leader"]]["note"] == "Ask in May."
    assert PEOPLE["listed"] not in mine
    assert "wren@example.edu" not in (tmp_path / "people.csv").read_text(encoding="utf-8")
    # and an export without them takes the old ones away
    x.export(data, tmp_path)
    assert not (tmp_path / "contacts.csv").exists() and not (tmp_path / "mine.csv").exists()


def test_marks_under_an_earlier_id_are_exported_too(tmp_path: Path) -> None:
    data = rich()
    person(data, "solo")["former_ids"] = ["solo-old"]
    data["marks"] = {
        PEOPLE["solo"]: {"note": "x"},
        "solo-old": {"star": True, "star_at": "2026-12-20"},
    }
    x.export(data, tmp_path, with_mine=True)
    (solo,) = (r for r in rows(tmp_path, "mine") if r["id"] == PEOPLE["solo"])
    assert (solo["note"], solo["starred_on"]) == ("x", "2026-12-20")


def test_a_folder_with_another_readme_is_left_alone(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# My notes\n")
    (tmp_path / "mine.csv").write_text("mine\n")
    with pytest.raises(ValueError, match="README.md of its own"):
        x.export(rich(), tmp_path)
    assert sorted(f.name for f in tmp_path.iterdir()) == ["README.md", "mine.csv"]


def test_another_projects_interests_add_two_columns(tmp_path: Path) -> None:
    fit = tmp_path / "other-fit.toml"
    fit.write_text('[fit]\nexclusions = []\n[fit.interests]\narguing = ["invented paper"]\n')
    x.export(rich(), tmp_path / "out", interests=fit)
    got = {r["id"]: r for r in rows(tmp_path / "out", "people")}
    assert got[PEOPLE["solo"]]["interest_match"] == "maybe"
    assert "invented paper" in got[PEOPLE["solo"]]["interest_reason"]
    assert got[PEOPLE["nolab"]]["interest_reason"] == "no interest or exclusion matched"
    fit.write_text("[fit]\nenabled = false\n")
    x.export(rich(), tmp_path / "out", interests=fit)
    assert rows(tmp_path / "out", "people")[0]["interest_match"] == ""


# ---- views --------------------------------------------------------------------------------


def test_a_view_takes_its_rows_and_the_leaders_of_its_labs(tmp_path: Path) -> None:
    data = rich()
    data["views"] = [View("Harbor", where={"undergrads": ["has"], "field": ["ai"]})]
    x.export(data, tmp_path, view="harbor")
    assert [r["id"] for r in rows(tmp_path, "labs")] == [LABS["two_leaders"]]
    assert {r["id"] for r in rows(tmp_path, "people")} == {PEOPLE["duo_a"], PEOPLE["duo_b"]}
    affiliate = rows(tmp_path, "memberships")[-1]
    assert (affiliate["person_name"], affiliate["role"]) == ("Bertram Oakes", "affiliate")
    assert "The view is “Harbor”" in (tmp_path / "README.md").read_text(encoding="utf-8")


def test_a_built_in_view_works_without_a_file_and_an_unknown_one_names_them(tmp_path: Path) -> None:
    x.export(rich(), tmp_path, view="Everyone A–Z")
    assert rows(tmp_path, "labs") == [] and len(rows(tmp_path, "people")) == len(PEOPLE)
    with pytest.raises(ValueError, match="there are: Labs by field, Everything by field"):
        x.export(rich(), tmp_path, view="Best")


def test_refusals(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="the format is one of csv, json"):
        x.export(rich(), tmp_path, form="xlsx")
    with pytest.raises(ValueError, match="before labs had records"):
        x.export({**rich(), "research_schema": None}, tmp_path)


# ---- where it may go ----------------------------------------------------------------------


def repository(folder: Path, remote: str | None) -> Path:
    folder.mkdir()
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    (folder / ".gitignore").write_text("data/\n")
    if remote:
        subprocess.run(["git", "-C", str(folder), "remote", "add", "origin", remote], check=True)
    return folder


def test_a_repository_anybody_can_see_is_refused(tmp_path: Path) -> None:
    repo = repository(tmp_path / "repo", "https://github.com/example/public.git")
    asked: list[str] = []

    def public(remote: str) -> bool:
        asked.append(remote)
        return True

    with pytest.raises(ValueError, match="choose a folder that git ignores"):
        x.refuse_public(repo / "facts" / "new", public=public)
    assert asked == ["https://github.com/example/public.git"]
    x.refuse_public(repo / "data" / "export", public=public)  # ignored there
    x.refuse_public(repo / "facts", public=lambda _: False)  # a private repository
    x.refuse_public(repository(tmp_path / "local", None) / "facts", public=public)  # no remote
    x.refuse_public(tmp_path / "plain", public=public)  # no repository
    assert len(asked) == 1


@pytest.mark.parametrize(
    ("remote", "status", "public"),
    [
        ("https://github.com/example/facts.git", 200, True),
        ("git@github.com:example/facts.git", 404, False),
        ("https://github.com/example/facts", 500, True),
        ("https://git.example.edu/facts.git", None, True),
        ("https://github.com/example/facts", None, True),
    ],
)
def test_who_can_see_a_repository(
    monkeypatch: pytest.MonkeyPatch, remote: str, status: int | None, public: bool
) -> None:
    def head(url: str, **_: Any) -> httpx.Response:
        assert url == "https://github.com/example/facts"
        if status is None:
            raise httpx.ConnectError("down")
        return httpx.Response(status)

    monkeypatch.setattr(httpx, "head", head)
    assert x.anyone_can_see(remote) is public


def test_marks_are_read_from_the_tracking_file(tmp_path: Path) -> None:
    path = tmp_path / "tracking.json"
    assert x.saved_marks(path) == {}
    path.write_text('{"items": {"a": {"star": true}}}')
    assert x.saved_marks(path) == {"a": {"star": True}}
    path.write_text('{"items": []}')
    assert x.saved_marks(path) == {}
