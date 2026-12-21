"""Prestige index: a separate, transparent column next to fit. It never changes fit.

Professors (LAB items). Each component is a percentile among the swept faculty that have that
data, times its weight:

    prestige = 0.30 * pct(citations) + 0.25 * pct(h-index) + 0.20 * pct(active grant total)
             + 0.15 * pct(verified awards count) + 0.10 * title

* pct(v) = (number of people with data whose value is <= v) / (number of people with data),
  except that a value of 0 (no citations, no grants, no awards) scores 0. The top value is
  1.0 (100th pct).
* citations and h-index: OpenAlex (``extras.citations`` / ``extras.h_index``). A profile
  flagged ``extras.large_collab`` (publishes like a detector collaboration: thousands of
  author-list papers) contributes 0 for both and is left out of their populations, so an
  author-list h-index of 200 never outranks first-author impact (the value is still shown).
* active grant total: the sum of the NSF/NIH amounts in ``extras.grants`` (unknown amounts
  count 0); people have data when the grant APIs answered for them (``grants_checked``) or a
  grant was found.
* verified awards: the number of verified award quotes in the deep profile; people with a
  profile have data (0 awards is data).
* title (not a percentile): full professor 1.0, associate 0.6, assistant 0.3, any other title
  0, unknown 0, from the verified title quote in the profile (see ``title_rank``).

Programs (FUNDING and POSITION items):

    prestige = 0.5 * pct(amount) + 0.3 * scope + 0.2 * selectivity

* amount: the largest dollar figure in the verified ``evidence_quote`` (decimals and k, M,
  thousand or million suffixes understood), as a percentile among programs with an amount.
* scope, checked in this order: campus 0.4 when the quote or title restricts eligibility with a
  phrase naming UChicago ("UChicago students", "College students at UChicago", "open only to
  ... UChicago", "current UChicago undergraduates");
  national 1.0 on a positive national cue ("nationwide", "nationally competitive", "national
  competition", "students from any U.S. institution"; the bare word "national" does not count,
  since it also names Argonne National Laboratory, Fermilab, NSF and NIH); campus 0.4 on a
  campus cue that does not name UChicago ("the College", capitalised "College students"; lower-
  case "college students" is generic and ignored), a bare UChicago mention, or when every source
  page is on uchicago.edu; else unknown 0.
* selectivity: 1.0 when the verified quote states a selection cue (an acceptance rate, "N% of
  applicants", "N fellows are selected", "N awards" next to a selection word such as "awarded",
  "selected", "competitive" or "out of", "selective", "competitive selection", "highly
  competitive"), else 0. Pay phrasing ("competitive salary", "competitive hourly pay") never
  counts.

Every component appears in ``prestige_parts`` as (component, contribution, human-readable
value), e.g. ("h-index", 0.2273, "h-index 42 (91st pct)"); a component without data contributes
0 and reads "no data". Contributions are rounded to 4 decimals and ``prestige`` is their sum.
Pure and deterministic; events and other items are returned unchanged.
"""

import re
from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from urllib.parse import urlsplit

from atelier.models import Enrichment, Opportunity, OppType

PROFESSOR_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("citations", 0.30),
    ("h-index", 0.25),
    ("grants", 0.20),
    ("awards", 0.15),
    ("title", 0.10),
)
PROGRAM_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("amount", 0.5),
    ("scope", 0.3),
    ("selectivity", 0.2),
)
TITLE_VALUES = {"full": 1.0, "associate": 0.6, "assistant": 0.3, "other": 0.0}
SCOPE_VALUES = {"national": 1.0, "campus": 0.4}
NO_DATA = "no data"
LARGE_COLLAB = "large-collaboration author lists; not counted"
PROGRAM_TYPES = (OppType.FUNDING, OppType.POSITION)

_OTHER_TITLE = re.compile(
    r"\b(?:emerit\w*|visiting|adjunct|clinical|instructional|lecturer|practice)\b"
)
_PROFESSOR = re.compile(r"\bprofessor\b")
_DOLLARS = re.compile(
    r"\$\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,12}(?:\.\d+)?)\s?(million|thousand|k|m)?\b",
    re.IGNORECASE,
)
_MULTIPLIERS = {"k": 1000, "thousand": 1000, "m": 1_000_000, "million": 1_000_000}
# Positive national-programme cues only: the bare word "national" also names Argonne National
# Laboratory, Fermi National Accelerator Laboratory, the National Science Foundation and the
# National Institutes of Health, which say nothing about who may apply.
_NATIONAL = re.compile(
    r"\b(?:nationwide|nationally competitive|national (?:competition|search)"
    r"|(?:students|undergraduates|applicants) (?:from|at) any (?:accredited )?(?:u\.s\. )?"
    r"(?:college|university|institution|school)"
    r"|any (?:accredited )?(?:u\.s\. )?(?:college or university|institution of higher education))\b",
    re.IGNORECASE,
)
_UC = r"(?:uchicago|university of chicago)"
# Campus eligibility that names UChicago: wins over any national cue.
_CAMPUS_UCHICAGO = re.compile(
    rf"\b(?:{_UC}(?: college)? (?:students|undergraduates|undergrads)"
    rf"|college (?:students|undergraduates) (?:at|of|in) (?:the )?{_UC}"
    rf"|open only to [^.;]{{0,30}}\b{_UC}"
    rf"|(?:current|enrolled) {_UC}(?: college)? (?:students|undergraduates))\b",
    re.IGNORECASE,
)
# "The College" (capital C, UChicago's own name for its undergraduate division): a campus cue
# that does not name UChicago, so an explicit national cue beats it. Lower-case "college
# students" is generic and never a campus cue.
_CAMPUS_COLLEGE = re.compile(
    r"\b(?:[Tt]he College(?:'s)?\b|College (?:[Ss]tudents|[Uu]ndergraduates)\b)"
)
_CAMPUS_MENTION = re.compile(rf"\b{_UC}\b", re.IGNORECASE)
# Pay phrasing, allowing one qualifier word ("competitive hourly pay", "annual stipend").
_PAY = (
    r"(?!(?:\s+[\w-]+)?\s+(?:salary|salaries|stipends?|pay|compensation|wages?|benefits"
    r"|rates?|package)\b)"
)
_SELECTIVE = re.compile(
    r"acceptance rate[^.;]{0,40}|\d+(?:\.\d+)?\s?% of applicants[^.;]{0,30}"
    r"|\b\d+ (?:students|fellows|scholars|awards|applicants|participants)\b[^.;]{0,40}?"
    r"\b(?:selected|chosen|awarded|admitted|accepted)\b"
    r"|\b\d+ (?:awards|fellowships|scholarships)\b[^.;]{0,40}?\b(?:competitive|out of)\b"
    r"|\b(?:selected|competitive|out of)\b[^.;]{0,40}?\b\d+ (?:awards|fellowships|scholarships)\b"
    rf"|\b(?:highly |very |extremely )?selective\b{_PAY}"
    r"|\bcompetitive (?:selection|application|admissions?|process|review)\b"
    rf"|\b(?:highly|very|extremely) competitive\b{_PAY}",
    re.IGNORECASE,
)


def percentile(value: float, population: Sequence[float]) -> float:
    """Share of ``population`` at or below ``value``; 0 for a value of 0 or less or an empty
    population."""
    if value <= 0 or not population:
        return 0.0
    return sum(1 for v in population if v <= value) / len(population)


def ordinal(n: int) -> str:
    """1 -> "1st", 22 -> "22nd", 13 -> "13th"."""
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _pct(p: float) -> str:
    return f"({ordinal(round(p * 100))} pct)"


def title_rank(title: str | None) -> tuple[float, str | None]:
    """(value, label) for an academic title: "assistant professor" 0.3, "associate professor"
    0.6, other professor titles 1.0 (named chairs, "distinguished service"), except emeritus,
    visiting, adjunct, clinical, instructional, lecturer or "of practice" titles, which are
    "other" (0); no title is (0, None)."""
    if title is None:
        return 0.0, None
    text = title.casefold()
    if "assistant professor" in text:
        label = "assistant"
    elif "associate professor" in text:
        label = "associate"
    elif _OTHER_TITLE.search(text) or not _PROFESSOR.search(text):
        label = "other"
    else:
        label = "full"
    return TITLE_VALUES[label], label


def program_amount(item: Opportunity) -> int | None:
    """The largest dollar figure in the verified evidence quote ("$5,000", "$1.5k",
    "$1.5 million", "$2M", "$2 thousand")."""
    amounts: list[int] = []
    for number, suffix in _DOLLARS.findall(item.evidence_quote or ""):
        value = Decimal(number.replace(",", "")) * _MULTIPLIERS.get(suffix.lower(), 1)
        amounts.append(int(value))
    return max(amounts) if amounts else None


def program_scope(item: Opportunity) -> str | None:
    """ "national", "campus" or None (see the module docstring)."""
    text = f"{item.title} {item.evidence_quote or ''}"
    if _CAMPUS_UCHICAGO.search(text):
        return "campus"
    if _NATIONAL.search(text):
        return "national"
    hosts = [(urlsplit(u).hostname or "").lower() for u in item.source_urls]
    on_campus = bool(hosts) and all(
        h == "uchicago.edu" or h.endswith(".uchicago.edu") for h in hosts
    )
    if _CAMPUS_COLLEGE.search(text) or _CAMPUS_MENTION.search(text) or on_campus:
        return "campus"
    return None


def selectivity_quote(item: Opportunity) -> str | None:
    """The part of the verified evidence quote that states selectivity, or None."""
    found = _SELECTIVE.search(item.evidence_quote or "")
    return " ".join(found.group(0).split()) if found else None


def _profile_facts(item: Opportunity) -> Enrichment:
    """The item's extras with the verified title and awards copied from its profile."""
    extras = item.extras or Enrichment()
    if item.profile is None:
        return extras
    title = item.profile.title.text if item.profile.title else None
    return replace(extras, title=title, awards=item.profile.awards)


def _round(value: float) -> float:
    return round(value, 4)


def _finish(extras: Enrichment, parts: list[tuple[str, float, str]]) -> Enrichment:
    return replace(
        extras,
        prestige=_round(sum(v for _, v, _ in parts)),
        prestige_parts=tuple(parts),
    )


def _professors(items: list[Opportunity]) -> dict[int, Enrichment]:
    facts = {i: _profile_facts(item) for i, item in enumerate(items) if item.type is OppType.LAB}

    def grant_total(e: Enrichment) -> int:
        return sum(g.amount or 0 for g in e.grants)

    def has_grants(e: Enrichment) -> bool:
        return e.grants_checked or bool(e.grants)

    solo = [e for e in facts.values() if not e.large_collab]
    cites = [e.citations for e in solo if e.citations is not None]
    hs = [e.h_index for e in solo if e.h_index is not None]
    totals = [grant_total(e) for e in facts.values() if has_grants(e)]
    awards = [len(prof.awards) for i in facts if (prof := items[i].profile) is not None]
    weights = dict(PROFESSOR_WEIGHTS)
    out: dict[int, Enrichment] = {}
    for i, e in facts.items():
        parts: list[tuple[str, float, str]] = []
        if e.citations is None:
            parts.append(("citations", 0.0, NO_DATA))
        elif e.large_collab:
            parts.append(("citations", 0.0, f"{e.citations:,} citations ({LARGE_COLLAB})"))
        else:
            p = percentile(e.citations, cites)
            parts.append(
                (
                    "citations",
                    _round(weights["citations"] * p),
                    f"{e.citations:,} citations {_pct(p)}",
                )
            )
        if e.h_index is None:
            parts.append(("h-index", 0.0, NO_DATA))
        elif e.large_collab:
            parts.append(("h-index", 0.0, f"h-index {e.h_index} ({LARGE_COLLAB})"))
        else:
            p = percentile(e.h_index, hs)
            parts.append(
                ("h-index", _round(weights["h-index"] * p), f"h-index {e.h_index} {_pct(p)}")
            )
        if not has_grants(e):
            parts.append(("grants", 0.0, NO_DATA))
        else:
            total = grant_total(e)
            p = percentile(total, totals)
            if not e.grants:
                text = "no active grants"
            elif all(g.amount is None for g in e.grants):
                text = f"{len(e.grants)} active grants, amount unknown"
            else:
                text = f"{len(e.grants)} active grants, ${total:,}"
            parts.append(("grants", _round(weights["grants"] * p), f"{text} {_pct(p)}"))
        profile = items[i].profile
        if profile is None:
            parts.append(("awards", 0.0, NO_DATA))
        else:
            n = len(profile.awards)
            p = percentile(n, awards)
            parts.append(
                ("awards", _round(weights["awards"] * p), f"{n} verified awards {_pct(p)}")
            )
        value, label = title_rank(e.title)
        if label is None:
            parts.append(("title", 0.0, NO_DATA))
        else:
            parts.append(("title", _round(weights["title"] * value), f"{e.title} ({label})"))
        out[i] = _finish(e, parts)
    return out


def _programs(items: list[Opportunity]) -> dict[int, Enrichment]:
    chosen = {i: item for i, item in enumerate(items) if item.type in PROGRAM_TYPES}
    amounts = {i: program_amount(item) for i, item in chosen.items()}
    population = [a for a in amounts.values() if a is not None]
    weights = dict(PROGRAM_WEIGHTS)
    out: dict[int, Enrichment] = {}
    for i, item in chosen.items():
        parts: list[tuple[str, float, str]] = []
        amount = amounts[i]
        if amount is None:
            parts.append(("amount", 0.0, NO_DATA))
        else:
            p = percentile(amount, population)
            parts.append(("amount", _round(weights["amount"] * p), f"${amount:,} {_pct(p)}"))
        scope = program_scope(item)
        if scope is None:
            parts.append(("scope", 0.0, NO_DATA))
        else:
            parts.append(("scope", _round(weights["scope"] * SCOPE_VALUES[scope]), scope))
        quote = selectivity_quote(item)
        if quote is None:
            parts.append(("selectivity", 0.0, NO_DATA))
        else:
            parts.append(("selectivity", weights["selectivity"], f'"{quote}"'))
        out[i] = _finish(item.extras or Enrichment(), parts)
    return out


def apply_prestige(items: list[Opportunity]) -> list[Opportunity]:
    """Set ``extras.prestige`` and ``prestige_parts`` on professors and programs (and copy each
    professor's verified title and awards into ``extras``). Same order; fit, ids and every
    other field are unchanged; other item types are returned as they are."""
    computed = {**_professors(items), **_programs(items)}
    return [
        replace(item, extras=computed[i]) if i in computed else item for i, item in enumerate(items)
    ]
