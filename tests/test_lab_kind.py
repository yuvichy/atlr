"""What a record is, read from what a reader noted and from its own name (DESIGN 60)."""

import pytest

from atelier.lab_kind import calls_itself_a_lab, lab_kind


@pytest.mark.parametrize(
    ("name", "said", "beside", "lab"),
    [
        ("Lantern Language Lab (LLL)", None, None, True),
        ("FoldLab", None, None, True),
        ("Tide Memory Laboratory / Tarwyk Research", None, None, True),
        ("Laboratory for Tides and Markets", None, None, True),
        ("Harbor Vision Group", None, None, True),
        ("Paper Machines Studio", None, None, True),
        ("Deep Tide Survey", "experiment team", "team", True),
        ("Center for the Study of Tides", None, None, False),
        ("Azra B. Quill Center for Tides", None, None, False),
        ("Tide Atlas: A Journal of Coasts", None, None, False),
        ("Tide Atlas", "journal", "journal", False),
        ("Applied Tides Division", None, None, False),
        # what calls itself a lab is one, whatever a reader called it
        ("Quill Impact Lab", "program", None, True),
        ("Lantern Laboratory", "center", None, True),
        ("Tide Labs II", "project", None, True),
        ("Center for Early Tides (Tidelab)", "center", None, True),
        ("Quill Lab / Center for Tides", "center", None, True),
        ("Quill research program (T.I.D.E. Lab)", None, None, True),
        ("Tarwyk International Research Laboratory", "center", None, True),
        # except a national laboratory, a computing resource center and a training center
        ("Tarwyk National Laboratory", None, None, False),
        ("Tarwyk National Tide Laboratory", "center", None, False),
        ("Mill Laboratory Computing Resource Center", None, None, False),
        ("Sailor Training Center (Tide Laboratory)", None, None, False),
        ("Tide Collab", None, None, None),  # not the word
        ("Quill Group", "program", None, False),  # elsewhere a reader's note wins, the name stays
        ("Quill Lab", "group", None, True),
        ("Tides and Moons", "centre or group", None, None),  # says nothing
        ("Quill research (tides)", None, None, True),
        ("Q8R", None, None, None),
        # a trial, a cohort, a grant is nobody's lab, whatever a reader called it
        ("HARBOR-3 trial", "lab", None, False),
        ("Harbor Cohort", None, None, False),
        ("Coastal Cancer SPORE", None, None, False),
        ("TIDE IRG 2: Soft Coasts", "lab", None, False),
        ("Deep Tide", "center or institute", "center", False),
        ("Harbor Dance Room", "not a lab", None, False),
        # a named group is one, though a reader noted its project; a group that only meets is none
        ("Tide Dynamics Group", "project", None, True),
        ("Tide Dynamics Group, Materials Division", "facility", None, True),
        ("Quill Group and Institute for Coastal Studies", "lab", None, True),
        ("Critical Tides Working Group", None, None, False),
        ("Tide Theory Reading Group", "lab", None, False),
        ("Tide Collaboratory", None, None, None),
    ],
)
def test_what_it_is(name: str, said: str | None, beside: str | None, lab: bool | None) -> None:
    assert lab_kind(name, said) == (beside, lab)


def test_a_national_laboratory_does_not_call_itself_a_lab() -> None:
    assert calls_itself_a_lab("FoldLab") and not calls_itself_a_lab("Tarwyk National Laboratory")
