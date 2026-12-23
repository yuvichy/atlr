"""The line "what they work on" without its filler opening (ledger D027).

The survey wrote most people and labs as sentences: "Works on tide tables", "Studies how tides
behave", "Our lab investigates ...". The column's heading already says that, so the line starts with
the substance. ``plain_line`` takes the opening away by rule, never by rewriting the rest:

* a verb that only says "this is their work" goes with its subject: "Works on tide tables" is "Tide
  tables", "Her research focuses on how tides turn" is "How tides turn", "Interests: tides" is "Tides";
* a verb that says something stays, without "we" or "my lab": "We build tide clocks" is "Builds tide
  clocks";
* a second thing they do stands behind a semicolon: "Studies tides and writes textbooks" is
  "Tides; writes textbooks".

When what is left cannot stand alone ("Works to restore the coast"), the sentence stays as it was
and the second value says so, so that the import can count it. A past tense ("Studied tides", of
somebody who retired) is a fact and stays.
"""

import re

_ADVERBS = r"(?:(?:also|mainly|primarily|currently|broadly|mostly|chiefly|largely|generally)\s+)*"
_KIND = r"(?:research|scholarly|academic|teaching|clinical)"
_WORK = (  # "lab", "research", "research interests", "work"
    r"(?:lab(?:oratory)?|group|team|cent(?:er|re)|project|scholarship|work|writing"
    rf"|(?:areas? of )?(?:{_KIND}\s+)?(?:programs?|groups?|labs?|teams?|agenda|projects?|focus|efforts?"
    r"|work|interests?(?:\s+and\s+research)?)|research)"
)
_CAPITAL = r"(?-i:[A-Z])[\w.-]*(?:[\u2019'](?-i:[A-Z])\w+)?"  # part of a name, whatever the flags
_NAMED = rf"(?:Dr\.|Prof(?:essor|\.)?)(?: {_CAPITAL}){{1,3}}"
_OWN = (  # whose lab or work: "Our", "Dr. Quill's", "Anwen Quill's", "The"
    rf"(?:my|our|his|her|their|its|the|this|{_NAMED}[\u2019']s?|{_CAPITAL}(?: {_CAPITAL})?[\u2019']s?|{_CAPITAL}s[\u2019'])"
)
_IN_LAB = r"(?:\s+in\s+(?:my|our|the)\s+lab(?:oratory)?)?"
# "He", "Dr. Quill", "Her clinical and research interests", "The Quill laboratory", "Research"
_SUBJECT = (
    rf"(?:(?:he|she|they|we|i|{_NAMED})"
    rf"|{_OWN}\s+(?:(?!is\b|are\b)[\w,&\u2019'-]+\s+){{0,4}}?{_WORK}{_IN_LAB}"
    rf"|research(?:\s+(?:interests?|focus))?{_IN_LAB})"
)
_UNDERSTAND = (
    r"(?:(?:in\s+|on\s+|to\s+|at\s+)?(?:better\s+)?"
    r"(?:understand(?:ing)?|stud(?:y|ying)|investigat(?:e|ing)|examin(?:e|ing)|explor(?:e|ing)"
    r"|elucidat(?:e|ing)|researching|(?:research|studies)\s+(?:on|into))\s+(?!and\b|or\b|of\b))?"
)
# verbs that say only "this is their work", with a subject before them or none
_PLAIN = (
    r"(?:works?\s+(?:on|in|across)|working\s+(?:on|in)|studies(?!\s+of\b)|studying|researches|researching"
    r"|investigat(?:es|ing)|explor(?:es|ing)|examin(?:es|ing)|speciali[sz](?:es|ing)\s+in"
    r"|(?:focus+es|focusing|cent(?:er|re)s)\s+(?:\w+ly\s+)?(?:on|around|upon)|interested\s+in"
    r"|conducts?\s+(?:\w+\s+){0,2}research\s+(?:on|in|into))"
)
_AIMS = r"(?:seeks?|aims?|strives?|tries|try)(?=\s+to\s+(?:better\s+)?(?:understand|study|investigate|elucidate))"
# ... and only behind a subject: "we study", "interests include", "research is focused on"
_BEHIND = (
    rf"(?:{_PLAIN}|study|research|investigate|explore|examine|speciali[sz]e\s+in|{_AIMS}"
    r"|(?:focus|cent(?:er|re))\s+(?:\w+ly\s+)?(?:on|around|upon)"
    r"|concerns?|includes?|covers?|spans?|lies?\s+(?:in|at)|revolves?\s+around"
    r"|ha(?:s|ve)\s+an?\s+(?:\w+\s+){0,2}interests?\s+in"
    r"|(?:is|are|am)\s+(?:\w+ly\s+)?(?:(?:focus+ed|cent(?:er|re)ed|based)\s+(?:on|around|upon)|concentrated\s+in"
    r"|(?:aimed|directed)\s+(?:at|toward)|dedicated\s+to|devoted\s+to|concerned\s+with|in|on"
    rf"|{_PLAIN})|(?<=interests )are|(?<=interests and research )are)"
)
_INTERESTS = re.compile(  # "Research interests: tides", "Listed interests: tides"
    rf"(?:listed\s+(?:{_KIND}\s+)?(?:interests?|areas?)|(?:{_KIND}\s+)?(?:interests?|focus|areas?)"
    r"(?:\s+listed)?)\s*:\s*(?:research\s+interests?\s*:\s*)?",
    re.IGNORECASE,
)
_ABOUT = re.compile(
    r"(?:(?:the\s+)?stud(?:y|ies)\s+of|research\s+(?:on|into)|research\s+in(?!\s+(?:my|our|the)\s+lab))\s+",
    re.IGNORECASE,
)
_IS_WORK = re.compile(
    rf"(?:{_ADVERBS}{_PLAIN}|{_SUBJECT}\s+{_ADVERBS}{_BEHIND}"
    rf"|{_OWN}\s+(?:\w+\s+){{0,3}}(?:fields?|areas?)\s+of\s+(?:research|study|interest)\s+(?:is|are|includes?))"
    rf"\s+{_UNDERSTAND}",
    re.IGNORECASE,
)
_PROJECT = re.compile(r"the\s+project:\s*", re.IGNORECASE)

# What somebody does besides: verbs that never read as a plural noun in these lines.
_DOES = (
    r"(?:writes|runs|leads|directs|teaches|builds|develops|designs|makes|engineers|evaluates|trains|advises|edits"
    r"|publishes|organi[sz]es|applies|creates|produces|curates|translates|provides|helps|uses|heads|keeps"
    r"|conducts|coordinates|excavates|composes|performs|finds|turns|manages|serves"
    r"|collects|analy[sz]es|consults|invents|founded|co-directs|co-leads|oversees|hosts|gives|mentors)"
)
_AND_DOES = re.compile(rf",?\s+and\s+(?:also\s+)?(?={_DOES}\s)", re.IGNORECASE)
_ALSO_DOES = re.compile(rf",\s+(?={_DOES}\s)", re.IGNORECASE)
_SAME_CLAUSE = re.compile(r"\b(?:he|she|it|they|that|which|who)\s+\w+$", re.IGNORECASE)
# ... and the ones that mean the person also in "how tides turn and writes textbooks"
_PERSON_DOES = re.compile(
    r"\s+and\s+(?:also\s+)?(?:writes|runs|leads|directs|teaches|builds|develops|designs|uses|evaluates"
    r"|trains|publishes|conducts)\s",
    re.IGNORECASE,
)
_VERB_FIRST = re.compile(r"and\s+(?:also\s+)?(?=[a-z]+s\s)")  # "Studies and controls tides"
_CLAUSE = re.compile(r"(?:how|what|why|where|when|whether|which|who|that)\b", re.IGNORECASE)
_BROKEN = re.compile(  # no topic: a verb, a preposition or nothing
    r"(?:to|and|or|but|with|as|at|by|out|from|also|is|are|has|have|not|was|were)\b|[,;:.)]",
    re.IGNORECASE,
)
_OURS = rf"(?:my|our)\s+(?:[\w-]+\s+){{0,3}}?{_WORK}"
_SAYS = (  # verbs that say something themselves: "we build"
    r"(?:build|develop|design|create|use|apply|combine|make|test|treat|conduct|integrate|run|engineer|model"
    r"|measure|help|support|address|write|teach|provide|collect|search|map|compare|train|bring)"
)
_WE = re.compile(rf"(?:we|i)\s+(?:also\s+)?({_SAYS})\s+", re.IGNORECASE)
_THIRD = re.compile(
    rf"{_OURS}\s+(?:is\s+(?:currently\s+)?(?=[a-z]+ing\s))?({_SAYS}e?s|[a-z]+ing)\s+", re.IGNORECASE
)
_FILLER = re.compile(
    rf"(?:{_ADVERBS}{_PLAIN}|works?\s+to\b|{_INTERESTS.pattern}|we\b|i\b(?!\.)|{_OURS})(?:\s|$)?",
    re.IGNORECASE,
)


def _start(text: str) -> str:
    """The first letter in capitals, unless the word is written its own way ("mRNA", "p53")."""
    word = re.match(r"[^\W\d_]+", text)
    after = text[word.end() : word.end() + 1] if word else ""
    own_way = word is None or not word[0].islower() or after.isdigit() or not word[0][0].isascii()
    return text if own_way else text[0].upper() + text[1:]


def _bare_end(text: str) -> str:
    """A phrase has no full stop; two sentences keep theirs."""
    return text[:-1] if text.endswith(".") and not re.search(r"[.!?]\s", text) else text


def starts_with_filler(text: str) -> bool:
    """Whether the line opens as D027 forbids: "Works on", "Studies", "We ...", "My lab ..."."""
    return _FILLER.match(text) is not None


def _topic(text: str) -> str | None:
    """The line without its opening; None when it has none of these."""
    for rule in (_INTERESTS, _ABOUT):
        found = rule.match(text)
        if found is not None:
            return text[found.end() :]
    found = _IS_WORK.match(text)
    return text[found.end() :] if found else None


def _own_verb(text: str) -> str | None:
    """ "We build tide clocks" as "Builds tide clocks"; None when it is not that simple."""
    found = _THIRD.match(text) or _WE.match(text)
    if found is None:
        return None
    verb, rest = found[1].lower(), text[found.end() :]
    if found.re is _WE:
        # "we design molecules and drive ...": the second verb would lose its subject
        if re.search(r"\band\s+[a-z]+\s+(?:the|new|a|our)\b", re.split(r"[.;]", rest)[0]):
            return None
        verb = (
            f"{verb}es"
            if verb.endswith(("ch", "ss"))
            else re.sub(r"(?<![aeiou])y$", "ie", verb) + "s"
        )
    return None if re.match(r"(?:my|our)\b", rest) else f"{verb} {rest}"


def plain_line(text: str | None) -> tuple[str | None, bool]:
    """``(line, stands)``: the line without its filler opening. ``stands`` is False when it still has
    one, because the rest would not stand alone."""
    said = " ".join((text or "").split())
    if not said:
        return None, True
    rest = _topic(said)
    if rest is None:
        own = _own_verb(said)
        line = _start(own) if own else said
        return line, not starts_with_filler(line)
    rest = _PROJECT.sub("", rest, count=1) if _PROJECT.match(rest) else rest
    also = _VERB_FIRST.match(rest)
    if also is not None:  # "Studies and engineers proteins"
        return _start(rest[also.end() :]), True
    second = _topic(rest) if starts_with_filler(rest) else None
    rest = second or rest
    if _BROKEN.match(rest) or len(rest.strip(" .")) < 3:
        return said, not starts_with_filler(said)
    more = _AND_DOES.search(rest)
    if more is not None and (
        not _CLAUSE.match(rest) or more[0].startswith(",") or _PERSON_DOES.match(rest, more.start())
    ):
        topic = rest[: more.start()]
        if not _SAME_CLAUSE.search(topic):
            rest = _ALSO_DOES.sub("; ", topic) + "; " + rest[more.end() :]
    return _start(_bare_end(rest)), True
