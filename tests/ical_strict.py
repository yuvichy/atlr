"""A strict RFC 5545 reader for tests (the ``icalendar`` package is not a dependency).

It checks what a subscribing client relies on: CRLF line ends, lines of at most 75 octets,
folds only at a space or tab and never inside a UTF-8 character, well-formed content lines,
properly nested BEGIN/END, escaped TEXT values, required properties, valid dates and
durations and unique UIDs. Problems raise ``IcalError``."""

import re
from dataclasses import dataclass, field
from datetime import date

NAME = r"[A-Za-z0-9-]+"
LINE = re.compile(
    rf"^(?P<name>{NAME})(?P<params>(?:;{NAME}=(?:\"[^\"]*\"|[^\";:,]*)(?:,(?:\"[^\"]*\"|[^\";:,]*))*)*):(?P<value>.*)$"
)
BAD_TEXT = re.compile(r"(?<!\\)(?:\\\\)*[;,]")  # an unescaped ; or , in a TEXT value
_UTC = re.compile(r"^\d{8}T\d{6}Z$")
DURATION = re.compile(r"^-?P(\d+W|(\d+D)?(T(\d+H)?(\d+M)?(\d+S)?)?)$")
TEXT_PROPS = {"SUMMARY", "DESCRIPTION", "X-WR-CALNAME"}


class IcalError(ValueError):
    pass


@dataclass
class Component:
    name: str
    props: list[tuple[str, dict[str, str], str]] = field(default_factory=list)
    children: list["Component"] = field(default_factory=list)

    def get(self, name: str) -> str:
        values = [v for n, _, v in self.props if n == name]
        if len(values) != 1:
            raise IcalError(f"{self.name} needs exactly one {name}, has {len(values)}")
        return values[0]

    def params(self, name: str) -> dict[str, str]:
        return next(p for n, p, _ in self.props if n == name)

    def all(self, name: str) -> list["Component"]:
        return [c for c in self.children if c.name == name]


def unescape(value: str) -> str:
    out, i = [], 0
    while i < len(value):
        if value[i] == "\\":
            nxt = value[i + 1] if i + 1 < len(value) else ""
            if nxt not in ("\\", ";", ",", "n", "N"):
                raise IcalError(f"bad escape in {value!r}")
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
        else:
            out.append(value[i])
            i += 1
    return "".join(out)


def unfold(raw: bytes) -> list[str]:
    if not raw.endswith(b"\r\n"):
        raise IcalError("must end with CRLF")
    physical = raw[:-2].split(b"\r\n")
    logical: list[bytes] = []
    for line in physical:
        if b"\n" in line or b"\r" in line:
            raise IcalError("bare CR or LF")
        if len(line) > 75:
            raise IcalError(f"line over 75 octets: {len(line)}")
        if line[:1] in (b" ", b"\t"):
            if not logical:
                raise IcalError("fold with nothing to continue")
            logical[-1] += line[1:]
        else:
            logical.append(line)
    try:
        for line in physical:
            line.decode("utf-8")  # each physical line alone: no fold inside a character
        return [b.decode("utf-8") for b in logical]
    except UnicodeDecodeError as exc:
        raise IcalError("fold inside a UTF-8 character") from exc


def parse(raw: bytes) -> Component:
    stack: list[Component] = []
    root: Component | None = None
    for text in unfold(raw):
        m = LINE.match(text)
        if not m:
            raise IcalError(f"not a content line: {text!r}")
        name, value = m["name"].upper(), m["value"]
        params = dict(p.split("=", 1) for p in m["params"].split(";")[1:] if p)
        if name == "BEGIN":
            comp = Component(value)
            if stack:
                stack[-1].children.append(comp)
            elif root is not None:
                raise IcalError("second top-level component")
            stack.append(comp)
            root = root or comp
        elif name == "END":
            if not stack or stack[-1].name != value:
                raise IcalError(f"END:{value} does not match")
            stack.pop()
        else:
            if not stack:
                raise IcalError("property outside a component")
            if name in TEXT_PROPS:
                if BAD_TEXT.search(value):
                    raise IcalError(f"unescaped ; or , in {name}")
                unescape(value)
            stack[-1].props.append((name, params, value))
    if stack or root is None:
        raise IcalError("unclosed component")
    return root


def parse_date(value: str) -> date:
    if not re.fullmatch(r"\d{8}", value):
        raise IcalError(f"bad DATE {value!r}")
    return date(int(value[:4]), int(value[4:6]), int(value[6:]))


def validate(raw: bytes) -> Component:
    """Parse and check; the VCALENDAR with its events as children."""
    cal = parse(raw)
    if cal.name != "VCALENDAR":
        raise IcalError("not a VCALENDAR")
    if cal.get("VERSION") != "2.0":
        raise IcalError("VERSION must be 2.0")
    cal.get("PRODID")
    uids: set[str] = set()
    for ev in cal.children:
        if ev.name != "VEVENT":
            raise IcalError(f"unexpected {ev.name}")
        uid = ev.get("UID")
        if uid in uids:
            raise IcalError("duplicate UID")
        uids.add(uid)
        if not re.fullmatch(r"\d{8}T\d{6}Z", ev.get("DTSTAMP")):
            raise IcalError("DTSTAMP must be UTC")
        ev.get("SUMMARY")
        start_raw, end_raw = ev.get("DTSTART"), ev.get("DTEND")
        kinds = {ev.params("DTSTART").get("VALUE"), ev.params("DTEND").get("VALUE")}
        if kinds == {"DATE"}:
            start: object = parse_date(start_raw)
            end: object = parse_date(end_raw)
        elif kinds == {None} and all(
            re.fullmatch(r"\d{8}T\d{6}Z", v) for v in (start_raw, end_raw)
        ):
            start, end = start_raw, end_raw  # UTC date-times compare as text
        else:
            raise IcalError("all-day events need VALUE=DATE; timed events need UTC date-times")
        if end <= start:  # type: ignore[operator]
            raise IcalError("DTEND must be after DTSTART")
        if any(c.name != "VALARM" for c in ev.children):
            raise IcalError("only VALARM inside VEVENT")
        for alarm in ev.all("VALARM"):
            if alarm.get("ACTION") != "DISPLAY":
                raise IcalError("only display alarms")
            alarm.get("DESCRIPTION")
            fixed = alarm.params("TRIGGER").get("VALUE") == "DATE-TIME"
            if not (_UTC if fixed else DURATION).match(alarm.get("TRIGGER")):
                raise IcalError("bad TRIGGER")
    return cal
