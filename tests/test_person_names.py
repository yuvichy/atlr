"""Names as rosters print them: cleaned for display, parsed for matching."""

import pytest

from atelier.person_names import (
    looks_like_name,
    names_agree,
    parse_lab,
    parse_name,
    strip_credentials,
)


def test_display_name_drops_credentials_notes_and_topic_tails() -> None:
    vebean = parse_name("Geketh Vebean, PhD")
    assert vebean.display == "Geketh Vebean" and vebean.key == "geketh vebean"
    assert parse_name("Geketh  Vebean").key == "geketh vebean"
    doe = parse_name("Jurek Doe – Example Imaging & AI")
    assert doe.display == "Jurek Doe" and doe.tail == "Example Imaging & AI"
    thiskeanysk = parse_name("Bexa Thiskeanysk (Dept A)")
    assert thiskeanysk.display == "Bexa Thiskeanysk" and thiskeanysk.notes == ("Dept A",)
    assert parse_name("Ruvull Zaill, MD MS").display == "Ruvull Zaill"
    assert parse_name("Dr. Jorén Núñez, MD PhD").key == "joren nunez"
    assert parse_name("Dr. Jorén Núñez").display == "Dr. Jorén Núñez"


def test_credentials_without_a_comma_only_when_unambiguous() -> None:
    assert strip_credentials("Jurek Roe MD") == "Jurek Roe"
    assert strip_credentials("Jurek Do") == "Jurek Do"
    assert strip_credentials("Sunita Prokall, PhD, MPH") == "Sunita Prokall"
    assert strip_credentials("Roe, Jurek") == "Roe, Jurek"


def test_matching_parts() -> None:
    assert parse_name("Zach Neaprebylt").key == "zachary neaprebylt"
    assert parse_name("Bill Selim").key == "william selim"
    assert parse_name("Jerry Grusydriv").key == "jerry grusydriv"  # ambiguous: kept as printed
    assert parse_name("R. Tamsin Oyelle (Tam)").key == "tamsin oyelle"
    assert parse_name("Dyfan Roth-Lyll").surname == "rothlyll"
    assert parse_name("Bifosk O'Drithul").surname == "odrithul"
    assert parse_name("Simisk D. Geprouv Muth").middles == ("d", "g")
    assert parse_name("Dr.").key == ""
    assert parse_name("Ailsa Roe MS").key == "ailsa roe"  # display keeps an ambiguous "MS"
    assert parse_name("Jurek Do").key == "jurek do"
    assert parse_name("Madonna").key == "madonna" and parse_name("Madonna").given == ""


def test_names_agree() -> None:
    def agree(a: str, b: str) -> str | None:
        return names_agree(parse_name(a), parse_name(b))

    assert agree("Zach Neaprebylt", "Zachary Neaprebylt") == "same"
    assert agree("Aldis P. Desk", "Aldis Desk") == "same"
    assert agree("Simisk Geprouv Muth", "Simisk D. Geprouv Muth") == "same"
    assert agree("Jerry Grusydriv", "Gerald Grusydriv") == "nickname"
    assert agree("Gerald Grusydriv", "Jerry Grusydriv") == "nickname"
    assert agree("Joran A. Doe", "Joran B. Doe") == "middle"
    assert agree("J. Bennett", "Joran Bennett") is None
    assert agree("Ailsa Roe", "Becky Roe") is None
    assert agree("Ailsa Roe", "Ailsa Poe") is None
    assert agree("Madonna", "Madonna") is None


def test_names_agree_through_a_listed_short_form_or_a_leading_initial() -> None:
    """A listed short form of the given name ("Kris" for "Kristopher", "Kris" for "Kristian")
    and a leading initial before the name used ("Y. Quinn Doe" for "Yara Quinn Doe") are
    weak agreements: they need a concrete shared identifier before a merge."""

    def agree(a: str, b: str) -> str | None:
        return names_agree(parse_name(a), parse_name(b))

    assert agree("Kris Roe", "Kristopher Q. Roe") == "nickname"
    assert agree("Kris Roe", "Kristian Roe") == "nickname"
    assert agree("Kristian Roe", "Kris Roe") == "nickname"
    assert agree("Al Roe", "Alan Roe") is None
    assert agree("Ailsa Roe", "Becky Roe") is None
    assert parse_name("Y. Quinn Doe").initial == "y"
    assert parse_name("Yara Quinn Doe").initial == ""
    assert agree("Y. Quinn Doe", "Yara Quinn Doe") == "initial"
    assert agree("Dorita Anneka Quill", "D. Anneka Quill") == "initial"
    assert agree("D. Anneka Q. Quill", "Dorita Anneka Q. Quill") == "initial"
    assert agree("D. Anneka Quill", "Pelagia Anneka Quill") is None  # initial disagrees
    assert agree("D. Anneka Quill", "Dorita Brannoc Quill") is None  # middle disagrees
    assert agree("D. Anneka Quill", "Dorita Quill") is None  # no middle to match
    assert agree("D. Anneka Q. Quill", "Dorita Anneka R. Quill") is None


def test_a_given_name_starting_another_is_a_different_person() -> None:
    """Regression: any given name starting another was read as a short form, so co-authors
    of a common surname (Yori and Yorin Kobayashi, Wuxin and Wuxing Kobayashi) agreed as one person and
    merged on one shared paper. Only listed short forms agree, and a short form with
    contradicting middle initials is a different person."""

    def agree(a: str, b: str) -> str | None:
        return names_agree(parse_name(a), parse_name(b))

    for a, b in [
        ("Yori S. Kobayashi", "Yorin P. Kobayashi"),
        ("Yori Kobayashi", "Yorin Kobayashi"),
        ("Yori Kobayashi", "Yorimar Kobayashi"),
        ("Wuxin Kobayashi", "Wuxing Kobayashi"),
        ("Jiaxu Wu", "Jiaxun Wu"),
        ("Lowri Roe", "Lowrina Roe"),
        ("Jun Roe", "Junjie Roe"),
        ("Jolie Roe", "Jolienne Roe"),
        ("Doug Roe", "Dougal Roe"),
    ]:
        assert agree(a, b) is None, (a, b)
    assert agree("Kris A. Roe", "Kristopher B. Roe") is None
    assert agree("Kris A. Roe", "Kristopher B. Roe") is None


@pytest.mark.parametrize(
    ("name", "common"),
    [
        ("Orrin Cheung", True),
        ("Bo Kobayashi", True),
        ("Wenxi Tsai", True),
        ("Ysolde Tse", True),
        ("Macsen Phan", True),
        ("Patricia Muller", True),
        ("Wu Grouquyr", True),
        ("Bexa Thiskeanysk", False),
        ("Jarlath Thiskeanysk", False),
        ("Zach Neaprebylt", False),
    ],
)
def test_common_names(name: str, common: bool) -> None:
    assert parse_name(name).common is common


def test_looks_like_name() -> None:
    assert looks_like_name("Dorita Yevrandt")
    assert looks_like_name("Sunita Prokall, PhD")
    assert looks_like_name("Juan de la Cruz")
    assert not looks_like_name("Human Genetics")
    assert not looks_like_name("Signal & Pattern-Based Methods")
    assert not looks_like_name("Harlow")
    assert not looks_like_name("dorita yevrandt")
    assert not looks_like_name("Room 101 Smith")


@pytest.mark.parametrize(
    ("title", "pi", "surname"),
    [
        (
            "Yevrandt Laboratory (Dorita Yevrandt)",
            "dorita yevrandt",
            "yevrandt",
        ),
        (
            "Yevrandt Laboratory – Dorita Yevrandt (Neurobiology)",
            "dorita yevrandt",
            "yevrandt",
        ),
        ("Bexa Thiskeanysk Lab", "bexa thiskeanysk", "thiskeanysk"),
        ("Nora Vell Group", "nora vell", "vell"),
        ("Prokall Laboratory (Sunita Prokall, PhD)", "sunita prokall", "prokall"),
        (
            "Pralt R. Veapren Lab (Dept A)",
            "pralt veapren",
            "veapren",
        ),
        ("Kadrilt Quarnet - Example Imaging Laboratory (QuarnetLab)", "kadrilt quarnet", "quarnet"),
        ("XYZQ Lab – Nikodem Prekazyr (Dept B)", "nikodem prekazyr", "prekazyr"),
        ("Mugryr Ottilie Skuteask, MD – Q.R.S. Surgery Lab", "mugryr skuteask", "skuteask"),
        (
            "Laboratory of Example Biology (Preatosk R. Brisoul, MD PhD)",
            "preatosk brisoul",
            "brisoul",
        ),
        ("Quypurn's Lab (Zachary Quypurn)", "zachary quypurn", "quypurn"),
        ("Brestaiv Lab", None, "brestaiv"),
        ("Bazyll Lab", None, "bazyll"),
    ],
)
def test_lab_titles(title: str, pi: str | None, surname: str) -> None:
    lab = parse_lab(title)
    assert lab is not None and lab.surname == surname
    assert (lab.pi.key if lab.pi else None) == pi


def test_lab_hints_and_non_labs() -> None:
    lab = parse_lab("Pralt R. Veapren Lab (Dept A)")
    assert lab is not None and lab.hints == ("Dept A",)
    assert parse_lab("Astronomy undergraduate research groups (open group meetings)") is None
    assert parse_lab("Deep Example Imaging Laboratory") is None
    assert parse_lab("the lab") is None
    assert parse_lab("Dorita Yevrandt") is None
