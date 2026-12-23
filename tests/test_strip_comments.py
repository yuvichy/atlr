"""Comments go, every other token stays (``scripts/strip_comments.py``): the marks of a comment inside a
string, a template or a regular expression are text. The page's own files are checked against a second
lexer (pygments) and by node."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from pygments.lexers.css import CssLexer
from pygments.lexers.javascript import JavascriptLexer
from pygments.token import Comment

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from strip_comments import strip_css, strip_js, tokens

FILES = sorted([*(ROOT / "site").glob("*.js"), *(ROOT / "demo" / "page").glob("*.js")])


@pytest.mark.parametrize(
    ("js", "bare"),
    [
        ("// a note\na = 1; // more\n\n\nb();\n", "a = 1;\nb();\n"),
        ("/* one\n * two */\nlet a;", "let a;"),
        ("f(a /* first */, b);", "f(a , b);"),
        ("return/* a */x", "return x"),
        ("a\n/* two\nlines */b", "a\nb"),  # the line's end stays: a statement may end there
        ("a = 'http://x'; b = \"/* no */\"; // yes", "a = 'http://x'; b = \"/* no */\";\n"),
        (r"a = 'it\'s // here';", r"a = 'it\'s // here';"),
        ("r = /[/*]+\\/\\/x/g.test(s); // yes\n", "r = /[/*]+\\/\\/x/g.test(s);\n"),
        ("return /\\/*$/.test(s)", "return /\\/*$/.test(s)"),
        ("a = b / c; // d / e\n", "a = b / c;\n"),
        ("a = (b) / 2 / c[0] / 3; i++ / 2; // x\n", "a = (b) / 2 / c[0] / 3; i++ / 2;\n"),
        ("/a/.test(s)", "/a/.test(s)"),
        ("t = `// no ${f(a /* gone */, `/* ${b} */`, {c: 1})} \\` /* no */`;", "t = `// no ${f(a , `/* ${b} */`, {c: 1})} \\` /* no */`;"),
        ("`  \n\n  a`", "`  \n\n  a`"),
    ],
)  # fmt: skip
def test_only_comments_go(js: str, bare: str) -> None:
    assert strip_js(js) == bare


def test_a_style_sheet() -> None:
    css = '/* a\n b */\n:root {\n  --a: 1; /* c */\n\n  --b: url(x/*y);\n}\na::after { content: "/* no */"; }/* d */b{}\n'
    assert strip_css(css) == (
        ':root {\n  --a: 1;\n  --b: url(x/*y);\n}\na::after { content: "/* no */"; } b{}\n'
    )


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_the_pages_own_scripts(path: Path, tmp_path: Path) -> None:
    js = path.read_text(encoding="utf-8")
    bare = strip_js(js)

    def kept(text: str) -> list[tuple[str, str]]:
        return [t for t in tokens(text) if t[0] not in ("space", "comment")]

    assert kept(bare) == [
        (kind, strip_js(text) if kind == "template" else text) for kind, text in kept(js)
    ]
    assert not [t for kind, t in JavascriptLexer().get_tokens(bare) if kind in Comment]
    (tmp_path / path.name).write_text(bare, encoding="utf-8")
    node = shutil.which("node")
    if node:
        done = subprocess.run(
            [node, "--check", str(tmp_path / path.name)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert done.returncode == 0, done.stderr


@pytest.mark.parametrize(
    "path", [ROOT / "site" / "style.css", ROOT / "demo" / "page" / "phone.css"]
)
def test_the_pages_own_styles(path: Path) -> None:
    css = path.read_text(encoding="utf-8")
    bare = strip_css(css)

    def kept(text: str) -> str:
        return "".join(
            "".join(t.split())
            for kind, t in CssLexer().get_tokens(text)
            if kind not in Comment or kind in Comment.Preproc
        )

    assert not [t for kind, t in CssLexer().get_tokens(bare) if kind is Comment.Multiline]
    assert kept(bare) == kept(css)
