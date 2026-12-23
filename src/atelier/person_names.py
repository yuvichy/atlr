"""People's names as rosters print them, cleaned and parsed for matching (``people_dedupe``).

Rosters print one person many ways: "Azra Example, PhD", "Jurek Doe – Example Imaging & AI",
"Bo Sample (Dept A)", "Zach Quill" next to "Zachary Quill", "Aldis P. Harlow" next
to "Aldis Harlow". ``parse_name`` turns each into a ``PersonName``: the display name with
credentials, parenthetical notes and " – topic" tails removed (the tail and notes are kept as
hints), and the parts used for matching (given name with nicknames mapped, middle initials,
surname, all accent-folded).

A few nicknames map to more than one given name ("Sam": Samuel or Samantha; "Alex": Alexander
or Alexandra): they are *ambiguous*, and two names that only agree through one need a concrete
shared identifier before they are merged (``names_agree``). So does a leading initial before
the name a person goes by ("Y. Quinn Doe" and "Yara Quinn Doe"). Only listed short forms agree:
a given name that merely starts another ("Yori" and "Yorin", "Wuxin" and "Wuxing", "Jolie" and
"Jolienne") is a different name.

Lab rows ("Quill Laboratory (Elspet Quill)", "Bo Sample Lab", "Harlow Lab",
"Quill - Example Imaging Laboratory") are read by ``parse_lab``: the PI's name
when the title gives it, else the surname the lab is named for.
"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

# Degrees and credentials printed after a name ("Name, MD PhD", "Name, PhD, MPH"). After a comma
# every one of these is dropped; without a comma only the unambiguous ones are (``_BARE``):
# "Ms", "Do" and "Ma" are surnames too.
_CREDENTIALS = frozenset(
    {
        "phd", "md", "mba", "mph", "ms", "msc", "ma", "mfa", "ba", "bs", "bsc", "jd", "llm",
        "dphil", "mbbs", "mbchb", "dds", "dmd", "do", "dvm", "pharmd", "rn", "bsn", "msn", "np",
        "dnp", "pa", "faan", "facs", "facp", "frcp", "frcpc", "fasco", "faha", "msw", "lcsw",
        "edd", "drph", "frs", "fba", "mhs", "mscr", "mpp", "mpa", "mhsa", "ms ed", "abpp", "jr", "sr", "ii",
        "iii", "iv",
    }
)  # fmt: skip
_BARE = _CREDENTIALS - {"ms", "do", "ma", "pa", "ba", "bs", "np", "ii", "iv"}
_TITLES = frozenset({"prof", "professor", "dr", "mr", "mrs", "ms", "assistant", "associate"})

# Nickname -> the given names it stands for. One name: mapped. Several: ambiguous.
NICKNAMES: dict[str, tuple[str, ...]] = {
    "nati": ("nathan",),
    "nate": ("nathan", "nathaniel"),
    "bob": ("robert",),
    "rob": ("robert",),
    "bobby": ("robert",),
    "bill": ("william",),
    "will": ("william",),
    "jim": ("james",),
    "jimmy": ("james",),
    "mike": ("michael",),
    "dave": ("david",),
    "ben": ("benjamin",),
    "chris": ("christopher", "christina", "christine"),
    "tom": ("thomas",),
    "dan": ("daniel",),
    "danny": ("daniel",),
    "sam": ("samuel", "samantha"),
    "alex": ("alexander", "alexandra"),
    "andy": ("andrew",),
    "tony": ("anthony",),
    "matt": ("matthew",),
    "steve": ("stephen", "steven"),
    "joe": ("joseph",),
    "nick": ("nicholas",),
    "greg": ("gregory",),
    "jeff": ("jeffrey",),
    "ed": ("edward",),
    "rick": ("richard",),
    "dick": ("richard",),
    "pete": ("peter",),
    "liz": ("elizabeth",),
    "beth": ("elizabeth",),
    "kate": ("katherine", "kathryn", "catherine"),
    "katie": ("katherine", "kathryn", "catherine"),
    "jen": ("jennifer",),
    "jenny": ("jennifer",),
    "tim": ("timothy",),
    "ken": ("kenneth",),
    "larry": ("lawrence",),
    "fred": ("frederick", "frederic"),
    "kris": ("kristian", "kristopher", "kristin", "kristen", "kristina"),
    "frank": ("francis", "franklin"),
    "pat": ("patrick", "patricia"),
    "kathy": ("katherine", "kathryn", "catherine"),
    "cathy": ("catherine", "katherine"),
    "nat": ("nathan", "nathaniel", "natalie"),
    "ted": ("edward", "theodore"),
    "phil": ("philip", "phillip"),
    "jerry": ("gerald", "jerome"),
    "harry": ("harold", "henry"),
    "max": ("maximilian", "maxwell"),
    "josh": ("joshua",),
    "zach": ("zachary",),
    "becky": ("rebecca",),
    "abby": ("abigail",),
    "doug": ("douglas",),
    "chuck": ("charles",),
    "charlie": ("charles",),
}

# Surnames shared by very many people (the largest in Chinese, Korean, Vietnamese and South
# Asian naming, where a handful of surnames cover much of the population), and very common
# English given name + surname pairs. Two records of such a name are merged only on a concrete
# shared identifier, never on context (department family, affiliate roster).
COMMON_SURNAMES = frozenset(
    {
        "wang", "li", "zhang", "liu", "chen", "yang", "huang", "zhao", "wu", "zhou", "xu",
        "sun", "ma", "zhu", "hu", "guo", "he", "lin", "gao", "luo", "zheng", "liang", "xie",
        "song", "tang", "han", "feng", "deng", "cao", "peng", "zeng", "xiao", "tian", "dong",
        "pan", "yuan", "cai", "jiang", "yu", "du", "ye", "cheng", "wei", "su", "lu", "ding",
        "ren", "shen", "yao", "zhong", "jin", "fan", "fang", "shi", "qian", "wong", "chan",
        "lee", "kim", "park", "choi", "jung", "jeong", "kang", "cho", "yoon", "jang", "lim",
        "shin", "oh", "seo", "kwon", "hwang", "ahn", "nguyen", "tran", "le", "pham",
        "hoang", "vu", "phan", "patel", "shah", "singh", "kumar", "gupta", "sharma", "khan",
        "ali", "ahmed", "rao", "reddy", "das", "chowdhury", "chang", "hsu", "tsai", "lai",
        "kuo", "chou", "chiang", "cheung", "leung", "lau", "ho", "ng", "tan", "chow", "yeung",
        "tse", "iyer", "nair", "joshi", "mehta", "jain", "agarwal", "ito", "sato", "suzuki",
        "tanaka", "watanabe", "yamamoto", "nakamura", "kobayashi",
    }
)  # fmt: skip
COMMON_WESTERN_SURNAMES = frozenset(
    {
        "smith", "johnson", "williams", "brown", "jones", "garcia", "miller", "davis",
        "rodriguez", "martinez", "hernandez", "lopez", "gonzalez", "wilson", "anderson",
        "thomas", "taylor", "moore", "jackson", "martin", "thompson", "white", "harris",
        "clark", "lewis", "robinson", "walker", "young", "allen", "king", "wright", "scott",
        "hill", "green", "adams", "baker", "nelson", "carter", "mitchell", "roberts",
        "turner", "phillips", "campbell", "evans", "edwards", "collins", "stewart", "murphy",
        "cook", "rogers", "morgan", "cooper", "peterson", "reed", "bailey", "bell", "kelly",
        "howard", "ward", "cox", "richardson", "wood", "watson", "brooks", "bennett", "gray",
        "james", "hughes", "price", "sanders", "myers", "long", "ross", "foster", "cohen",
        "levin", "friedman", "katz", "shapiro", "schwartz", "fischer", "meyer", "weber",
        "wagner", "becker", "schmidt", "muller", "mueller",
    }
)  # fmt: skip
COMMON_GIVEN = frozenset(
    {
        "james", "john", "robert", "michael", "william", "david", "richard", "joseph",
        "thomas", "charles", "christopher", "daniel", "matthew", "anthony", "mark", "steven",
        "stephen", "paul", "andrew", "joshua", "kevin", "brian", "george", "edward", "peter",
        "mary", "patricia", "jennifer", "linda", "elizabeth", "barbara", "susan", "jessica",
        "sarah", "karen", "nancy", "lisa", "margaret", "emily", "michelle", "laura", "anna",
        "jonathan", "benjamin", "samuel", "alexander", "eric", "jason", "jeffrey", "scott",
    }
)  # fmt: skip

_DASH_TAIL = re.compile(r"\s+[\u2013\u2014-]+\s+")
_PARENS = re.compile(r"\(([^)]*)\)")
_LAB_WORD = re.compile(r"\b(?:lab|laboratory|group)\b", re.IGNORECASE)
_POSSESSIVE = re.compile(r"['\u2019]s$")
# Words that make a phrase a department or topic, not a person's name.
_NOT_NAME = frozenset(
    {
        "of", "and", "for", "the", "in", "on", "at", "to", "with", "&", "ai", "lab", "labs",
        "laboratory", "group", "department", "dept", "center", "centre", "institute",
        "program", "school", "division", "section", "committee", "biology", "medicine",
        "surgery", "psychology", "neurobiology", "genetics", "chemistry", "evolution",
        "ecology", "anatomy", "physics", "neuroscience", "oncology", "pathology",
        "pediatrics", "microbiology", "engineering", "science", "sciences", "mathematics",
        "statistics", "economics", "imaging", "diagnosis", "research", "trials", "clinical",
        "medical", "biomedical", "molecular", "cellular", "computational", "data", "health",
        "neurology", "radiology", "psychiatry", "cancer", "deep", "learning", "precision",
        "human", "neurological", "organismal", "biochemistry", "biophysics", "systems",
        "studies", "public", "policy", "computer",
    }
)  # fmt: skip


# Lower-case name particles ("Ivor de la Mora", "Valdis van Dorne").
_PARTICLES = frozenset({"de", "van", "von", "der", "den", "del", "della", "la", "da", "di", "du"})


@dataclass(frozen=True)
class PersonName:
    """A person's name parsed for matching. ``display`` is the name to show (credentials,
    parenthetical notes and dash tails removed, original spelling and accents kept); ``tail``
    the dash tail ("Example Imaging & AI"), ``notes`` the parenthetical parts. ``given`` is the
    accent-folded given name with an unambiguous nickname mapped ("nati" -> "nathan"),
    ``middles`` the middle names' initials, ``surname`` the folded surname (hyphenated
    surnames joined: "sanzalonso"); ``initial`` a leading initial dropped before the given name
    ("y" in "Y. Quinn Doe")."""

    display: str
    given: str
    middles: tuple[str, ...]
    surname: str
    tail: str | None = None
    notes: tuple[str, ...] = ()
    initial: str = ""

    @property
    def key(self) -> str:
        """``given surname`` ("" when the name has no letters)."""
        return " ".join(t for t in (self.given, self.surname) if t)

    @property
    def common(self) -> bool:
        """A name shared by very many people (``COMMON_SURNAMES``, or a common English given
        name with a common surname, or a one- or two-letter given name)."""
        return (
            self.surname in COMMON_SURNAMES
            or (self.given in COMMON_GIVEN and self.surname in COMMON_WESTERN_SURNAMES)
            or len(self.given) <= 2
        )


def fold(text: str) -> str:
    """Accents stripped and casefolded ("Núñez" -> "nunez")."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _tokens(text: str) -> list[str]:
    joined = re.sub(r"(?<=\w)[-\u2010\u2011'\u2019](?=\w)", "", fold(text))
    return re.sub(r"[\W_]+", " ", joined).split()


def strip_credentials(text: str) -> str:
    """``text`` without trailing degrees and credentials ("Elspet Quill, PhD" -> "Elspet
    Quill"; "Jurek Roe MD" -> "Jurek Roe"); "Jurek Do" is left alone."""
    head, _, rest = text.partition(",")
    if rest and all(t in _CREDENTIALS for t in _tokens(rest)):
        text = head
    words = text.split()
    while len(words) > 1 and fold(words[-1]).strip(".") in _BARE:
        words.pop()
    return " ".join(words).strip(" ,")


@lru_cache(maxsize=65536)  # one build reads the same few thousand names many times over
def parse_name(raw: str) -> PersonName:
    """``raw`` parsed into a ``PersonName`` (see the module docstring)."""
    notes = tuple(n.strip() for n in _PARENS.findall(raw) if n.strip())
    text = _PARENS.sub(" ", raw)
    name, *tails = _DASH_TAIL.split(text)
    tail = " - ".join(t.strip() for t in tails if t.strip()) or None
    display = " ".join(strip_credentials(name).split())
    tokens = _tokens(display)
    while tokens and tokens[0] in _TITLES:
        tokens.pop(0)
    while len(tokens) > 1 and tokens[-1] in _CREDENTIALS - {"do", "ma"}:
        tokens.pop()
    initial = ""
    if len(tokens) >= 3 and len(tokens[0]) == 1 and len(tokens[1]) > 1:
        initial, *tokens = tokens  # "A. Robin Ashgrove": the given name is the second
    if not tokens:
        return PersonName(display, "", (), "", tail, notes)
    if len(tokens) == 1:
        return PersonName(display, "", (), tokens[0], tail, notes)
    given = tokens[0]
    mapped = NICKNAMES.get(given, ())
    if len(mapped) == 1:
        given = mapped[0]
    middles = tuple(t[0] for t in tokens[1:-1])
    return PersonName(display, given, middles, tokens[-1], tail, notes, initial)


def _fits(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """Middle initials that do not contradict: the shorter list in order within the longer
    ("Azra Quill Example" fits "Azra D. Quill Example")."""
    short, long = sorted((a, b), key=len)
    rest = iter(long)
    return all(m in rest for m in short)


def _initial_form(a: PersonName, b: PersonName) -> bool:
    """``a`` writes ``b``'s given name as a leading initial and goes by ``b``'s first middle
    name ("Y. Quinn Doe" and "Yara Quinn Doe"), other middle initials not contradicting."""
    return (
        bool(a.initial and b.middles)
        and b.given.startswith(a.initial)
        and b.middles[0] == a.given[:1]
        and _fits(a.middles, b.middles[1:])
    )


def names_agree(a: PersonName, b: PersonName) -> str | None:
    """How two parsed names agree: "same" (same surname and given name, middle initials not
    contradicting), "nickname" (they agree only through an ambiguous nickname in ``NICKNAMES``,
    e.g. "Sam" and "Samuel", "Kris" and "Kristian", middle initials not contradicting),
    "initial"
    (one writes the other's given name as a leading initial: "Y. Quinn Doe" and "Yara
    Quinn Doe"), "middle" (same given name and surname, different middle initials), or None
    (a different person's name; an initial alone, "J. Bennett", never matches "Joran Bennett"; a
    given name that only starts the other, "Yan" and "Yang", is a different name)."""
    if not a.surname or a.surname != b.surname or not a.given or not b.given:
        return None
    if a.given != b.given:
        nick = b.given in NICKNAMES.get(a.given, ()) or a.given in NICKNAMES.get(b.given, ())
        if nick:
            return "nickname" if _fits(a.middles, b.middles) else None
        return "initial" if _initial_form(a, b) or _initial_form(b, a) else None
    return "same" if _fits(a.middles, b.middles) else "middle"


def looks_like_name(text: str) -> bool:
    """A person's name: two to five words, each capitalised or an initial, none of them a
    department or topic word ("Human Genetics", "Signal & Pattern-Based Methods" are not)."""
    words = strip_credentials(text).split()
    if not 2 <= len(words) <= 5:
        return False
    for w in words:
        if fold(w).strip(".,") in _NOT_NAME or any(c.isdigit() for c in w):
            return False
        if not (w[:1].isupper() or fold(w) in _PARTICLES):
            return False
    return True


@dataclass(frozen=True)
class LabTitle:
    """A lab row's title read for its PI: ``pi`` when the title names them, else ``surname``
    (folded) of the person the lab is named for ("Harlow Lab"); ``hints`` the title's other
    parts (a department in parentheses, a topic after a dash)."""

    pi: PersonName | None
    surname: str
    hints: tuple[str, ...]


def parse_lab(title: str) -> LabTitle | None:
    """``title`` read as a lab row ("<Name> Lab", "<Surname> Laboratory (<PI>)", "<PI> Group",
    "<PI> - <Something> Laboratory"), or None when it does not name a lab, group or laboratory
    outside parentheses."""
    parens = [p.strip() for p in _PARENS.findall(title) if p.strip()]
    segments = [s.strip() for s in _DASH_TAIL.split(_PARENS.sub(" ", title)) if s.strip()]
    lab_seg = next((s for s in segments if _LAB_WORD.search(s)), None)
    if lab_seg is None:
        return None
    found = _LAB_WORD.search(lab_seg)
    assert found is not None
    before = _POSSESSIVE.sub("", lab_seg[: found.start()].strip()).strip()
    others = [s for s in segments if s is not lab_seg]
    candidates = [before] if len(before.split()) >= 2 else []
    candidates += [*others, *parens]
    pi_text = next((c for c in candidates if looks_like_name(c)), None)
    hints = tuple(c for c in [*others, *parens] if c != pi_text)
    if pi_text is not None:
        pi = parse_name(pi_text)
        return LabTitle(pi, pi.surname, hints)
    words = before.split()
    if len(words) == 1 and words[0][:1].isupper() and fold(words[0]) not in _NOT_NAME:
        return LabTitle(None, _tokens(words[0])[0], hints)
    return None
