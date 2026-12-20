"""Faculty rosters: each source's selector_hint, run on an invented fixture page
(tests/fixtures/rosters/) laid out like that kind of directory, gives the expected people.
Every person, page address and profile link in the fixtures is made up."""

from pathlib import Path

import pytest

from atelier.collectors.faculty import _html_cards, normalized_name
from atelier.collectors.public import Source
from atelier.models import OppType

FIXTURES = Path(__file__).parent.parent / "fixtures" / "rosters"
# Each roster's directory URL and card selector (``card :: name :: link``): the parser
# settings each fixture's layout is read with, kept here rather than in a registry file.
ROSTERS: dict[str, tuple[str, str]] = {
    "Sociology": (
        "https://sociology.example.edu/people/faculty",
        "div.views-row :: h2 a :: h2 a",
    ),
    "History": (
        "https://history.example.edu/people/faculty",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Anthropology": (
        "https://anthropology.example.edu/people/faculty",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Classics": (
        "https://classics.example.edu/people/faculty",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Cinema and Media Studies": (
        "https://cms.example.edu/people/profiles",
        "div.views-row :: h2 a :: h2 a",
    ),
    "English Language and Literature": (
        "https://english.example.edu/people/faculty-and-lecturers",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Music": (
        "https://music.example.edu/people/faculty-lecturers",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Comparative Literature": (
        "https://complit.example.edu/people/profiles",
        "div.views-row :: h2 a :: h2 a",
    ),
    "East Asian Languages and Civilizations": (
        "https://ealc.example.edu/people/faculty-lecturers",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Near Eastern Languages and Civilizations": (
        "https://nelc.example.edu/people/profiles",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Romance Languages and Literatures": (
        "https://rll.example.edu/people/faculty-instructors",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Slavic Languages and Literatures": (
        "https://slavic.example.edu/people/faculty-instructional-professors",
        "div.views-row :: h2 a :: h2 a",
    ),
    "South Asian Languages and Civilizations": (
        "https://salc.example.edu/people/profiles",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Creative Writing": (
        "https://creativewriting.example.edu/people",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Humanities Division directory": (
        "https://humanities.example.edu/about/directory",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Political Science": (
        "https://polisci.example.edu/people/faculty",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Political Science faculty associates": (
        "https://polisci.example.edu/people/faculty-associates",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Comparative Human Development": (
        "https://humdev.example.edu/people/faculty",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Comparative Human Development faculty associates": (
        "https://humdev.example.edu/people/faculty-associates",
        "div.views-row :: h2 a :: h2 a",
    ),
    "Art History": (
        "https://arthistory.example.edu/faculty/faculty-profiles",
        'li.menu-item:not(.menu-item--expanded) :: a[href^="/faculty/profiles/"] :: a[href^="/faculty/profiles/"]',
    ),
    "Divinity School": (
        "https://divinity.example.edu/directory/faculty",
        'div.faculty-detail-section :: h5.name-faculty :: a[href^="/directory/"]',
    ),
    "Crown Family School of Social Work": (
        "https://socialwork.example.edu/research-faculty/faculty-directory",
        "div.views-row :: h3 a :: h3 a",
    ),
    "Law School": (
        "https://law.example.edu/directory?profile_type=faculty",
        "li.profile-list__item :: div.profile-list--item__name a :: div.profile-list--item__name a",
    ),
    "Becker Friedman Institute": (
        "https://bfi.example.edu/scholars/",
        "div.card--person :: .card__title :: a.card__url",
    ),
    "EPIC scholars": (
        "https://epic.example.edu/scholars/",
        "div.card--person :: .card__title :: a.card__url",
    ),
    "Computer Science affiliated faculty": (
        "https://cs.example.edu/people/affiliated-faculty/",
        "div.card--person :: .card__title :: a.card__url",
    ),
    "Computer Science MPCS faculty": (
        "https://cs.example.edu/people/mpcs-faculty/",
        "div.card--person :: .card__title :: a.card__url",
    ),
    "Example Collegium": (
        "https://collegium.example.edu/people",
        "article.searchBio--people :: h3.searchBio-title a :: h3.searchBio-title a",
    ),
    "Institute for Mind and Biology": (
        "https://imb.example.edu/faculty/",
        "h2.p1 :: strong",
    ),
    "Institute for Biophysical Dynamics": (
        "https://ibd.example.edu/directory/faculty/",
        "div.et_pb_team_member :: h4.et_pb_module_header",
    ),
    "Materials Research Science and Engineering Center": (
        "https://mrsec.example.edu/about-us/faculty/",
        "div.et_pb_team_member :: h2.et_pb_module_header",
    ),
    "Computational and Applied Mathematics affiliates": (
        "https://cam.example.edu/people/",
        "li.mix.affiliates :: span :: a",
    ),
    "Mansueto Institute for Urban Innovation": (
        "https://urban.example.edu/our-people/",
        "div.et_pb_team_member :: h4.et_pb_module_header",
    ),
    "James Franck Institute": (
        "https://jfi.example.edu/people/",
        "li.mix.faculty :: span :: a",
    ),
    "Enrico Fermi Institute": (
        "https://efi.example.edu/people/",
        "li.mix.faculty :: span :: a",
    ),
    "Statistics affiliates and visiting scholars": (
        "https://stat.example.edu/people/",
        "li.mix.affiliates, li.mix.visiting-scholars :: span :: a",
    ),
    "Astronomy and Astrophysics research faculty and associates": (
        "https://astro.example.edu/people/",
        "li.mix.research-faculty, li.mix.associates-and-visitors :: span :: a",
    ),
    "Mathematics instructional and research faculty": (
        "https://math.example.edu/people/",
        "li.mix.instructional-faculty, li.mix.research-professors, li.mix.visiting-faculty :: span :: a",
    ),
    "Geophysical Sciences research faculty": (
        "https://geosci.example.edu/people/",
        "li.mix.research-faculty :: h2 a :: h2 a",
    ),
    "Kavli Institute for Cosmological Physics associates": (
        "https://cosmo.example.edu/people/",
        "li.mix.senior-associates, li.mix.senior-researchers, li.mix.associate-fellows :: span :: a",
    ),
    "Enrico Fermi Institute research faculty": (
        "https://efi.example.edu/people/",
        "li.mix.research-faculty :: span :: a",
    ),
    "Physics research scientists": (
        "https://physics.example.edu/people/",
        "li.mix.research-scientists :: span :: a",
    ),
    "James Franck Institute research staff": (
        "https://jfi.example.edu/people/",
        "li.mix.research-staff :: span :: a",
    ),
    "Neurosurgery": (
        "https://neurosurgery.example.edu/people/faculty",
        "div.c-card :: h2.c-card__heading a :: h2.c-card__heading a",
    ),
    "Anesthesia and Critical Care": (
        "https://anesthesia.example.edu/people/physicians-and-scientists",
        "figure.c-avatar :: p.c-avatar__title :: div.c-avatar__link a",
    ),
    "Institute for the Study of Ancient Cultures (ISAC)": (
        "https://ancient.example.edu/people/search?sort_by=last_name_asc",
        "article.profile-teaser :: h3.profile-teaser__name a :: h3.profile-teaser__name a",
    ),
}
REGISTRY = {
    name: Source(name, url, OppType.LAB, False, hint, "auto")
    for name, (url, hint) in ROSTERS.items()
}

# (source name, fixture, names, first profile link or None for name-only lists)
CASES = [
    (
        "Sociology",
        "sociology.html",
        ["Ottoline Nalken", "Gwenllian Wouskane", "Urbano Quyxen"],
        "https://sociology.example.edu/directory/ottoline-nalken",
    ),
    (
        "History",
        "history.html",
        ["Fiora Wimbey Kiontax", "Ilse Fleiltow", "F. Sylvan Quaelen"],
        "https://history.example.edu/directory/fiora-wimbey-kiontax",
    ),
    (
        "Anthropology",
        "anthropology.html",
        ["Zephyrine Trintince", "Orsolya Washince", "Vireo Cuspane"],
        "https://anthropology.example.edu/directory/zephyrine-trintince",
    ),
    (
        "Classics",
        "classics.html",
        ["Sorrel Skeilmolt", "Zoltan A. Cerard", "Mireille Hudgeard"],
        "https://classics.example.edu/people/sorrel-skeilmolt",
    ),
    (
        "Cinema and Media Studies",
        "cinema_and_media_studies.html",
        ["T. Marisol Ziffince", "Quinby Cembion Moudgeion", "A. Beatrix Virkax"],
        "https://cms.example.edu/people/t-marisol-ziffince",
    ),
    (
        "English Language and Literature",
        "english_language_and_literature.html",
        ["Nell Naemane", "Kittredge Feivrince", "Brielle Soumbolt-Nuffey"],
        "https://english.example.edu/people/nell-naemane",
    ),
    (
        "Music",
        "music.html",
        ["Q. Ignatia Bodgeard", "Corentin R. Vioney", "Hesper N. Raerkince"],
        "https://music.example.edu/directory/q-ignatia-bodgeard",
    ),
    (
        "Comparative Literature",
        "comparative_literature.html",
        ["Philippa W. Weilkard", "Halvard da Quountell", "Lumen Quantock Baskute"],
        "https://complit.example.edu/faculty/weilkard",
    ),
    (
        "East Asian Languages and Civilizations",
        "east_asian_languages_and_civilizations.html",
        ["Orrin Stythard", "Jules T. Vyskince", "Hollis Tuskow"],
        "https://ealc.example.edu/directory/orrin-stythard",
    ),
    (
        "Near Eastern Languages and Civilizations",
        "near_eastern_languages_and_civilizations.html",
        ["Gilda R. Quioltion", "Silas Jiospard", "Merrick Tioshion"],
        "https://nelc.example.edu/gilda-r-quioltion",
    ),
    (
        "Romance Languages and Literatures",
        "romance_languages_and_literatures.html",
        ["Xiomara Budgeane", "Orsolya Dredgeane-Traentow", "Bettina Kimbith"],
        "https://rll.example.edu/directory/xiomara-budgeane",
    ),
    (
        "Slavic Languages and Literatures",
        "slavic_languages_and_literatures.html",
        ["Yolanda Baspolt", "Juniper A. Skambow", "Cassius Woster"],
        "https://slavic.example.edu/profiles/yolanda-baspolt",
    ),
    (
        "South Asian Languages and Civilizations",
        "south_asian_languages_and_civilizations.html",
        ["Leopold Groskince", "I. Ulric Dorvey", "Greer Abu Flaevrax"],
        "https://salc.example.edu/leopold-groskince",
    ),
    (
        "Creative Writing",
        "creative_writing.html",
        ["Lavinia Kaedgeith", "Tullia Wudgeith", "Dov Pexell"],
        "https://creativewriting.example.edu/people/lavinia-kaedgeith",
    ),
    (
        "Humanities Division directory",
        "humanities_division_directory.html",
        ["Jasper Doudgeey", "Caspian B. Lulane", "Z. Linnet Quidgeock"],
        "https://humanities.example.edu/directory/jasper-doudgeey",
    ),
    (
        "Political Science",
        "political_science.html",
        ["Quillon D. Gourney", "Wendeline Skurker", "Gisela Thiffith"],
        "https://polisci.example.edu/directory/quillon-d-gourney",
    ),
    (
        "Political Science faculty associates",
        "political_science_faculty_associates.html",
        ["Calla Karver", "Evadne C. Thaspard", "V. Jaromir Kinell"],
        "https://polisci.example.edu/directory/calla-karver",
    ),
    (
        "Comparative Human Development",
        "comparative_human_development.html",
        ["Hamza Fleinter-Flarkax", "Rosamund Jiombard", "Ondrin Zestard"],
        "https://humdev.example.edu/directory/hamza-fleinter-flarkax",
    ),
    (
        "Comparative Human Development faculty associates",
        "comparative_human_development_faculty_as.html",
        ["Mabel Thaney-Gralmick", "Taveth N. Jombard", "G. Delia Quiondute"],
        "https://humdev.example.edu/directory/mabel-thaney-gralmick",
    ),
    (
        "Art History",
        "art_history.html",
        ["Vashti Findell", "Kestrel Rioshell", "Isolde Baevrey"],
        "https://arthistory.example.edu/faculty/profiles/findell",
    ),
    (
        "Divinity School",
        "divinity_school.html",
        ["Fergus Skeimen Kyskow", "Iselde Abu Greimbey", "Rafferty Veispion"],
        "https://divinity.example.edu/directory/fergus-skeimen-kyskow",
    ),
    (
        "Crown Family School of Social Work",
        "crown_family_school_of_social_work.html",
        ["Dagmar Droullard, MBA", "Aurelio Ridgeard, PhD", "Sunniva T. Brushow, PhD, MSW"],
        "https://socialwork.example.edu/directory/dagmar-droullard",
    ),
    (
        "Law School",
        "law_school.html",
        ["W. Idony Kremince", "Piers Briltick", "Wolfram Drournith"],
        "https://law.example.edu/faculty/kremince",
    ),
    (
        "Becker Friedman Institute",
        "becker_friedman_institute.html",
        ["K. Pell Wulkute", "Pippa Souvrion", "Oleander O. Kriondolt"],
        None,
    ),
    (
        "EPIC scholars",
        "epic_scholars.html",
        ["Briallen Thoundell-Thaexolt", "Elowen Broshane Cindard", "Ansel Jaestute"],
        None,
    ),
    (
        "Computer Science affiliated faculty",
        "computer_science_affiliated_faculty.html",
        ["Ximena Paellion Savren", "Odalric de Stydgeith", "Filippo J. Deimow"],
        "https://cs.example.edu/people/ximena-paellion-savren/",
    ),
    (
        "Computer Science MPCS faculty",
        "computer_science_mpcs_faculty.html",
        ["Nerissa Ryffax", "Blaise da Thostey", "Jethro Vyllen"],
        "https://cs.example.edu/people/nerissa-ryffax/",
    ),
    (
        "Example Collegium",
        "neubauer_collegium.html",
        ["P. Una Zaeffince", "Gideon Rernard", "Katell Riomince Foxolt"],
        "https://collegium.example.edu/people/p-una-zaeffince",
    ),
    (
        "Institute for Mind and Biology",
        "institute_for_mind_and_biology.html",
        ["Honora Plouskane PhD", "Vesper Krumbell PhD", "Ivo Ciontick PhD"],
        None,
    ),
    (
        "Institute for Biophysical Dynamics",
        "institute_for_biophysical_dynamics.html",
        ["Ulla Jeishion", "Teodric Thimith-Krouspey", "Seren Rultard"],
        None,
    ),
    (
        "Materials Research Science and Engineering Center",
        "materials_research_science_and_engineeri.html",
        ["Davrin Trasher", "Wynter Skaspey", "Dulcie Thiorver"],
        None,
    ),
    (
        "Mansueto Institute for Urban Innovation",
        "mansueto_institute_for_urban_innovation.html",
        ["Teodor Virven", "M. Cosimo Thoskith", "Eulalia F. Hyvrard"],
        None,
    ),
    (
        "James Franck Institute",
        "james_franck_institute.html",
        ["Hester Trolmer", "Liesel Dyskard", "Osric Skeintince Brallax"],
        "https://jfi.example.edu/people/profile/hester-trolmer/",
    ),
    (
        "Enrico Fermi Institute",
        "enrico_fermi_institute.html",
        ["Emeric Thyrnell", "N. Yarrick Plousper", "Mattheus Tistax"],
        "https://efi.example.edu/people/profile/emeric-thyrnell/",
    ),
    (
        "Computational and Applied Mathematics affiliates",
        "computational_and_applied_mathematics_af.html",
        ["Saoirse Tiolkion", "Zinnia Krorvick-Grarkell", "Ysabel Goullolt"],
        "https://cam.example.edu/people/profile/saoirse-tiolkion/",
    ),
    (
        "Statistics affiliates and visiting scholars",
        "statistics_affiliates_and_visiting_schol.html",
        ["Nikolai Vedgeion", "Lorcan El Cyffard", "Halden Juthey"],
        "https://stat.example.edu/people/profile/nikolai-vedgeion/",
    ),
    (
        "Astronomy and Astrophysics research faculty and associates",
        "astronomy_and_astrophysics_research_facu.html",
        ["Pellam Zumber", "Keturah Lyrken Nioltion", "Yestin Quindax"],
        "https://astro.example.edu/people/profile/pellam-zumber/",
    ),
    (
        "Mathematics instructional and research faculty",
        "mathematics_instructional_and_research_f.html",
        ["Yannick Abu Triostow", "Elske Dulten", "Ottoline G. Zoumock"],
        "https://math.example.edu/people/profile/yannick-abu-triostow/",
    ),
    (
        "Geophysical Sciences research faculty",
        "geophysical_sciences_research_faculty.html",
        ["Urbano Tolmane", "Fiora Zeirvow-Neirnince", "Ilse Trendion"],
        "https://geosci.example.edu/people/urbano-tolmane",
    ),
    (
        "Kavli Institute for Cosmological Physics associates",
        "kavli_institute_for_cosmological_physics.html",
        ["Fennick Varnion-Flunolt", "Sylvan Neshock", "Zephyrine Brallock"],
        "https://cosmo.example.edu/people/profile/fennick-varnion-flunolt/",
    ),
    (
        "Enrico Fermi Institute research faculty",
        "enrico_fermi_institute_research_faculty.html",
        ["Orsolya Zeixow", "Vireo Plombock", "Sorrel Breithane"],
        "https://efi.example.edu/people/profile/orsolya-zeixow/",
    ),
    (
        "Physics research scientists",
        "physics_research_scientists.html",
        ["Zoltan Valane-Rulmen", "Alvar M. Rerkith", "Tamsyn Zountith"],
        "https://physics.example.edu/people/profile/zoltan-valane-rulmen/",
    ),
    (
        "James Franck Institute research staff",
        "james_franck_institute_research_staff.html",
        ["M. Quinby Gioffard", "Anouk Houdgeolt", "Beatrix Keimince"],
        "https://jfi.example.edu/people/profile/m-quinby-gioffard/",
    ),
    (
        "Neurosurgery",
        "neurosurgery.html",
        ["Nell Treisholt, MD", "Kittredge Truspince, MD", "Brielle Drimbell, MD, PhD"],
        "https://neurosurgery.example.edu/faculty/nell-treisholt",
    ),
    (
        "Anesthesia and Critical Care",
        "anesthesia_and_critical_care.html",
        ["Quillan Zeffock Pervey, MD", "Ignatia Jaevrow, MD", "Corentin R. Brumbince, MD"],
        "https://anesthesia.example.edu/faculty/quillan-zeffock-pervey-md",
    ),
    (
        "Institute for the Study of Ancient Cultures (ISAC)",
        "institute_for_the_study_of_ancient_cultu.html",
        ["Hesper Gronith Stioltard", "Norberto Pleilax", "Philippa El Trimax"],
        "https://ancient.example.edu/people/gronith-stioltard-hesper",
    ),
]


@pytest.mark.parametrize(("name", "fixture", "names", "first_url"), CASES)
def test_roster_selector_reads_the_people(
    name: str, fixture: str, names: list[str], first_url: str | None
) -> None:
    source = REGISTRY[name]
    cards = _html_cards(source, source.url, (FIXTURES / fixture).read_text())
    assert [c.name for c in cards] == names
    assert cards[0].url == first_url


def test_a_middle_initial_normalizes_like_the_short_name() -> None:
    assert normalized_name("Odalys P. Quarnwell") == normalized_name("Odalys Quarnwell")


def test_degrees_in_directory_names_are_dropped() -> None:
    assert normalized_name("Sunniva T. Brushow, PhD, MSW") == normalized_name("Sunniva Brushow")
    assert normalized_name("Dagmar Droullard, MBA") == "dagmar droullard"
