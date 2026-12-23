"""JavaScript and CSS without their comments, every other token as it was.

The public demo page is built from the page's own files (``scripts/demo_site.py``). Their comments are
notes for whoever works on them, not something to publish, so the build leaves them out. A small scanner,
not a search and replace: a comment's marks inside a string, a template or a regular expression are text.
"""

import re
from collections.abc import Iterator

Token = tuple[str, str]  # (kind, text); kinds: space, comment, word, string, template, regex, mark

_SPACE = re.compile(r"\s+")
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
_STRING = re.compile(r"'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"", re.DOTALL)
_WORD = re.compile(r"[\w$]+")
_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/[a-z]*")
_MARK = re.compile(r"\+\+|--|.", re.DOTALL)
# After one of these words a "/" begins a regular expression; after any other word it divides.
_BEFORE_REGEX = frozenset(
    [
        "return",
        "typeof",
        "case",
        "in",
        "of",
        "delete",
        "void",
        "throw",
        "new",
        "else",
        "do",
        "instanceof",
        "yield",
        "await",
    ]
)


def _regex_may_start(last: Token | None) -> bool:
    """What a "/" is depends on what stands before it: a value is divided, anything else is not."""
    if last is None:
        return True
    kind, text = last
    if kind == "word":
        return text in _BEFORE_REGEX
    return kind == "mark" and text not in {")", "]", "}", "++", "--"}


def _template(js: str, at: int) -> tuple[str, int]:
    """The template that starts at ``at``, its ``${…}`` parts without comments too, and its end."""
    out, i = "`", at + 1
    while js[i] != "`":
        if js[i] == "\\":
            out, i = out + js[i : i + 2], i + 2
        elif js.startswith("${", i):
            inner = list(_scan(js, i + 2, nested=True))
            i += 2 + sum(size for _, size in inner)
            out += "${" + _joined([token for token, _ in inner])
        else:
            out, i = out + js[i], i + 1
    return out + "`", i + 1


def _scan(js: str, at: int = 0, *, nested: bool = False) -> Iterator[tuple[Token, int]]:
    """Each token with the length it had in ``js``; ``nested``: up to the "}" that ends a "${"."""
    last: Token | None = None
    depth = 0
    while at < len(js):
        kind, end = "", at
        for name, rx in (
            ("space", _SPACE),
            ("comment", _COMMENT),
            ("string", _STRING),
            ("word", _WORD),
        ):
            if found := rx.match(js, at):
                kind, end = name, found.end()
                break
        text = js[at:end]
        if not kind and js[at] == "`":
            text, end = _template(js, at)
            kind = "template"
        elif (
            not kind
            and js[at] == "/"
            and _regex_may_start(last)
            and (found := _REGEX.match(js, at))
        ):
            kind, text, end = "regex", found.group(), found.end()
        elif not kind:
            found = _MARK.match(js, at)
            assert found is not None  # "." matches anything
            kind, text, end = "mark", found.group(), found.end()
        yield (kind, text), end - at
        at = end
        if kind not in ("space", "comment"):
            last = (kind, text)
        depth += {"{": 1, "}": -1}.get(text, 0) if kind == "mark" else 0
        if nested and depth < 0:
            return


def _gap(parts: list[Token]) -> str:
    """What stands between two tokens once the comments are gone. A line's end stays one: JavaScript
    may end a statement there."""
    text = "".join(t if kind == "space" else "\n" if "\n" in t else " " for kind, t in parts)
    if "\n" not in text:
        return text if len(parts) == 1 else " "
    return "\n" + text.rsplit("\n", 1)[1] if parts[-1][0] == "space" else "\n"


def _joined(found: list[Token]) -> str:
    out: list[str] = []
    gap: list[Token] = []
    for token in found:
        if token[0] in ("space", "comment"):
            gap.append(token)
            continue
        if gap:
            out.append(_gap(gap))
            gap = []
        out.append(token[1])
    return "".join(out) + ("\n" if gap else "")


def tokens(js: str) -> list[Token]:
    return [token for token, _ in _scan(js)]


def strip_js(js: str) -> str:
    return _joined(tokens(js)).lstrip()


_CSS = re.compile(r"/\*.*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|url\([^)\"']*\)", re.DOTALL)


def strip_css(css: str) -> str:
    """A comment parts two words in CSS as a space does. No string of ours holds a line's end."""
    bare = _CSS.sub(lambda m: " " if m.group().startswith("/*") else m.group(), css)
    return re.sub(r"[ \t]*\n(?:[ \t]*\n)*", "\n", bare).lstrip()
