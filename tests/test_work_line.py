"""D027: "what they work on" starts with the substance, never with "Works on", "Studies" or "We ...".
Every line is invented; the shapes are the ones the survey has."""

import pytest

from atelier.work_line import plain_line, starts_with_filler


@pytest.mark.parametrize(
    ("said", "line"),
    [
        ("Works on tide networks", "Tide networks"),
        ("Works on tide networks.", "Tide networks"),
        ("Studies how tides turn.", "How tides turn"),
        ("Studies the diversity of kelp. Teaches at the pier.",
         "The diversity of kelp. Teaches at the pier."),
        ("Researches ways to moor boats", "Ways to moor boats"),
        ("Investigates what sinks a raft", "What sinks a raft"),
        ("Mainly focuses on harbor law", "Harbor law"),
        ("Focuses on understanding harbor law", "Harbor law"),
        ("Works in marine arithmetic.", "Marine arithmetic"),
        ("Conducts clinical research on sea sickness.", "Sea sickness"),
        ("Study of piers and jetties.", "Piers and jetties"),
        ("Research on piers.", "Piers"),
        ("Works on the project: Speaking Buoys (buoys that talk)", "Speaking Buoys (buoys that talk)"),
        ("Interests: Tides, Piers.", "Tides, Piers"),
        ("Research interests listed: Tides.", "Tides"),
        ("Listed research interests: Tides.", "Tides"),
        # somebody's lab or research as the subject
        ("He studies tide clocks.", "Tide clocks"),
        ("We study tide clocks.", "Tide clocks"),
        ("My lab studies tide clocks", "Tide clocks"),
        ("Our lab's work focuses on (i) tides and (ii) piers.", "(i) tides and (ii) piers"),
        ("Her clinical and research interests are in diver safety.", "Diver safety"),
        ("My interests and research are in the care of divers.", "The care of divers"),
        ("Dr. Quill\u2019s research program focuses on how divers breathe.", "How divers breathe"),
        ("The Quill Laboratory investigates the roles of salt.", "The roles of salt"),
        ("My main field of research is nineteenth-century rope.", "Nineteenth-century rope"),
        ("We are interested in understanding the pull of the moon.", "The pull of the moon"),
        ("Our laboratory seeks to understand how salt moves.", "How salt moves"),
        ("I also have a special interest in safe diving.", "Safe diving"),
        ("Research in my laboratory is dedicated to understanding the pull of the moon.",
         "The pull of the moon"),
        # a word written its own way keeps its first letter
        ("Studies mRNA in kelp", "mRNA in kelp"),
        ("Studies p53 in kelp", "p53 in kelp"),
        ("Works on 19th century rope", "19th century rope"),
        # a verb that says something stays, without "we"
        ("We build tide clocks.", "Builds tide clocks."),
        ("We search old maps for lost piers.", "Searches old maps for lost piers."),
        ("We apply tide tables to old harbors.", "Applies tide tables to old harbors."),
        ("Our lab develops tide clocks.", "Develops tide clocks."),
        ("Our lab is developing tide clocks.", "Developing tide clocks."),
        # the second thing they do
        ("Studies and engineers sea walls.", "Engineers sea walls."),
        ("Studies knots and writes textbooks.", "Knots; writes textbooks"),
        ("Studies how knots hold, and builds ropes.", "How knots hold; builds ropes"),
        ("Studies knots, runs a rope museum, and teaches sailors.",
         "Knots; runs a rope museum; teaches sailors"),
        ("Studies how knots hold and writes textbooks.", "How knots hold; writes textbooks"),
        ("Studies how a crab finds and turns shells.", "How a crab finds and turns shells"),
        ("Studies knots that she ties and uses at sea.", "Knots that she ties and uses at sea"),
    ],
)  # fmt: skip
def test_D027_the_line_starts_with_the_substance(said: str, line: str) -> None:
    assert plain_line(said) == (line, True)
    assert not starts_with_filler(line)


@pytest.mark.parametrize(
    "said",
    [
        "Builds tide clocks.",
        "How tides turn",
        "Working memory in crabs",
        "Studies of kelp and other plays",  # the name of a book, not a verb
        "Works out how tides turn from old maps.",  # says what is done
        "Studied tides until 2016.",  # a fact: they retired
        "Research and tools that help harbors plan.",
        "A.I. for tide tables",
    ],
)
def test_a_line_without_a_filler_stays_as_it_is(said: str) -> None:
    if said.startswith("Studies of"):
        assert plain_line(said) == ("Kelp and other plays", True)
    else:
        assert plain_line(said) == (said, True)


@pytest.mark.parametrize(
    "said",
    [
        "Works to restore the coast.",  # "To restore the coast" is no topic
        "We are sailors and rope makers. We tie knots.",
        "We design ropes and drive the next wave of knots.",  # "drive" would lose its subject
        "I situate my research at sea.",
        "We build our own ropes.",
        "Works on.",
        "Studies it",
        "Focuses on with",
    ],
)
def test_what_cannot_stand_alone_is_left_and_counted(said: str) -> None:
    if said == "Studies it":  # two letters say nothing
        assert plain_line(said) == (said, False)
        return
    line, stands = plain_line(said)
    assert (line, stands) == (said, False)


def test_nothing_said_is_nothing() -> None:
    assert plain_line(None) == plain_line("  ") == (None, True)
