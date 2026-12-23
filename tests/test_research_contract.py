"""The frozen shape Research is built on (DESIGN.md 53): the invented world holds it, and every way
of breaking it is named. Python side; the page's shared parts are in test_research_parts_browser.py.
"""

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import research_fixture as F

from atelier import fields
from atelier.me.ratings import FIELDS
from atelier.research_contract import (
    LAB_KEYS,
    PERSON_KEYS,
    ROLES,
    TYPE_WORDS,
    UNDERGRAD_CODES,
    lab_id,
    problems,
)
from atelier.site import SCRIPTS, STATIC_DIR

Payload = dict[str, Any]


def lab(payload: Payload, handle: str) -> dict[str, Any]:
    out: dict[str, Any] = next(x for x in payload["labs"] if x["id"] == F.LABS[handle])
    return out


def who(payload: Payload, handle: str) -> dict[str, Any]:
    out: dict[str, Any] = next(i for i in payload["items"] if i["id"] == F.PEOPLE[handle])
    return out


# ---- the invented world -----------------------------------------------------------------------


def test_the_invented_world_holds_the_contract() -> None:
    payload = F.payload()
    assert problems(payload) == []
    people = [i for i in payload["items"] if i["type"] == "lab"]
    assert (len(people), len(payload["labs"])) == (60, 25)
    assert len({p["title"] for p in people}) == 60


def test_the_invented_world_has_every_case() -> None:
    p = F.payload()
    leaders = {h: len(lab(p, h)["leaders"]) for h in F.LABS}
    assert leaders["one_leader"] == 1 and leaders["two_leaders"] == 2
    assert leaders["no_leader"] == 0 and lab(p, "no_leader")["members"] == []
    unlisted = lab(p, "leader_unlisted")
    assert unlisted["leaders"] == [] and unlisted["members"][0]["id"] is None
    # somebody in two labs, and two labs of one name
    assert len(who(p, "both")["labs"]) == 2
    a, b = lab(p, "same_name_a"), lab(p, "same_name_b")
    assert a["name"] == b["name"] and a["id"] != b["id"]
    # a joint appointment is home; the lab is where its own page says
    joint = who(p, "joint")
    assert (joint["org"], joint["joint"]) == ("UChicago", ["TTIC"])
    assert lab(p, "at_ttic")["org"] == "TTIC"
    assert {x["org"] for x in p["labs"]} == {"UChicago", "TTIC", "Argonne", "Fermilab", "MBL"}
    # an artist with a lab and one without; nobody's lab; no field; no post; not current; silent
    assert who(p, "artist")["art_software"] and who(p, "artist")["labs"]
    assert who(p, "nolab_artist")["art_software"] and not who(p, "nolab_artist")["labs"]
    assert who(p, "nofield")["field_main"] is None
    assert not who(p, "listed")["post_confirmed"] and who(p, "listed")["post_page"]
    assert who(p, "retired")["faculty_status"] == "emeritus"
    assert who(p, "silent")["research_active"] is False
    # both kinds of not knowing, and every code
    codes = {x["undergrads"] and x["undergrads"]["code"] for x in p["labs"]}
    assert codes == {None, *UNDERGRAD_CODES}
    assert {m["role"] for x in p["labs"] for m in x["members"]} == set(ROLES)
    # groups that fold (six labs, eight people with no lab) and fields with no lab at all
    mains = [x["field_main"] for x in p["labs"]]
    assert mains.count("neuro") == 6
    assert {"law", "edu", "phil", "hist"}.isdisjoint(mains)
    alone = [i for i in p["items"] if i.get("field_main") == "ai" and not i["labs"]]
    assert len(alone) > 5


# ---- what breaks it ---------------------------------------------------------------------------


def _set(handle: str, **values: Any) -> Callable[[Payload], None]:
    def change(p: Payload) -> None:
        rec = lab(p, handle) if handle in F.LABS else who(p, handle)
        rec.update(values)

    return change


def _swap(p: Payload) -> None:
    lab(p, "neuro_5")["id"] = lab(p, "neuro_6")["id"]


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (lambda p: p.pop("labs"), "payload: no labs"),
        (lambda p: p.update(research_schema=2), "research_schema is not 1"),
        (lambda p: p["field_aliases"].update(CS=["alchemy"]), "field_aliases names an unknown"),
        (_swap, "two labs share one id"),
        (
            lambda p: lab(p, "renamed").update(former_ids=[F.LABS["studio"]]),
            "a former id is a lab's id today",
        ),
        (lambda p: lab(p, "studio").pop("short"), "keys differ: ['short']"),
        (lambda p: who(p, "solo").pop("joint"), "person Wren Halloway: no joint"),
        (_set("studio", field_main="alchemy"), "unknown field alchemy"),
        (_set("studio", field_others=["art"]), "not up to 2 other known fields"),
        (_set("studio", field_others=["cs", "ai", "bio"]), "not up to 2 other known fields"),
        (_set("nofield", field_source="hand"), "field_source does not go with field_main"),
        (_set("studio", org=""), "org is empty"),
        (_set("joint", joint=["UChicago"]), "org is empty or repeated in joint"),
        (_set("studio", recent=[{"date": "spring"}]), "recent is not dated"),
        (_set("one_leader", checked_facts={}), "recent has items but no day"),
        (_set("studio", checked_facts={"rank": F.READ}), "checked_facts is not known facts"),
        (_set("studio", art_software={"kind": "art"}), "unknown art_software kind"),
        (_set("studio", id="lab:studio"), "id is not lab: and 16 hex digits"),
        (_set("studio", kind="Studio"), "a kind that is not one plain word"),
        (_set("studio", other_names=["Ink Lab", "Ink Lab"]), "other_names repeats a name"),
        (_set("studio", other_names=["Paper Machines Studio"]), "other_names repeats a name"),
        (_set("studio", sources=[]), "no source or no day"),
        (
            _set("studio", how_to_join={"quote": "Write.", "url": None, "checked": F.READ}),
            "how_to_join needs a quote and its page",
        ),
        (
            _set("studio", how_to_join={"quote": None, "url": None, "checked": None}),
            "how_to_join has no day it was read",
        ),
        (
            _set(
                "studio", undergrads={"code": "open", "quote": None, "url": None, "checked": F.READ}
            ),
            "undergrads code does not go with its quote",
        ),
        (
            _set("one_leader", members=[{"id": F.PEOPLE["member"], "name": "T", "role": "leader"}]),
            "T has the role leader",
        ),
        (
            _set("two_leaders", members=[{"id": F.PEOPLE["duo_a"], "name": "I", "role": "staff"}]),
            "somebody is listed twice",
        ),
        (_set("studio", leaders=["0" * 16]), "nobody has the id"),
        (_set("artist", labs=[]), "does not name this lab as leader"),
        (
            _set("nolab", labs=[{"id": F.LABS["studio"], "role": "member"}]),
            "names a lab that does not list them",
        ),
    ],
)
def test_every_break_is_named(change: Callable[[Payload], None], says: str) -> None:
    payload = F.payload()
    change(payload)
    found = problems(payload)
    assert any(says in p for p in found), found


def test_a_lab_id_keeps_two_labs_of_one_name_apart() -> None:
    one = lab_id("UChicago", "The Tarwyk Lab", "aaaa")
    assert re.fullmatch(r"lab:[0-9a-f]{16}", one)
    # case, spaces and punctuation do not make a new lab; a leader or an organization does
    assert lab_id("uchicago ", "the  Tarwyk-Lab", "aaaa") == one
    assert len({one, lab_id("UChicago", "The Tarwyk Lab", "b"), lab_id("TTIC", "The Tarwyk Lab", "aaaa"),
                lab_id("UChicago", "The Tarwyk Lab", None)}) == 4  # fmt: skip


# ---- the field list ---------------------------------------------------------------------------


def test_the_field_list_is_data() -> None:
    got = fields.load_fields()
    assert got.ids == (
        "ai", "cs", "math", "phys", "chem", "eng", "earth", "bio", "neuro", "med", "econ", "law",
        "soc", "edu", "art", "film", "hist", "phil",
    )  # fmt: skip
    assert got.home == "UChicago" and "TTIC" in got.partners
    # every field of the rater has a place here, so no saved filter is dropped in silence
    assert set(got.old) == set(FIELDS)
    assert got.old["Biology/Medicine"] == ("bio", "med") and got.old["Other"] == ()


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ('home = "X"', "needs home and"),
        ('home = "X"\n[[field]]\nid = "a"', "needs home and"),
        ("TWICE", "used twice"),
        ('ONCE[old]\n"Old" = ["b"]', "unknown fields: b"),
    ],
)
def test_a_field_list_that_cannot_be_used_says_why(tmp_path: Path, text: str, says: str) -> None:
    one = '[[field]]\nid = "a"\nname = "A"\nshort = "A"\nsaid = "a"\n'
    text = text.replace("TWICE", 'home = "X"\n' + one + one).replace("ONCE", 'home = "X"\n' + one)
    path = tmp_path / "fields.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=says):
        fields.load_fields(path)


# ---- the page's files ---------------------------------------------------------------------------


def test_every_script_is_loaded_in_order_and_served() -> None:
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert re.findall(r'<script src="([^"]+)"', page) == ["theme.js", "data.js", *SCRIPTS]
    assert SCRIPTS[-1] == "app.js"


def test_the_contract_names_what_the_record_holds() -> None:
    """A new key is a change of the contract: it is added here on purpose, never by the way."""
    assert len(LAB_KEYS) == 25 and len(PERSON_KEYS) == 14
    assert "Lab" in TYPE_WORDS and "Studio" in TYPE_WORDS
