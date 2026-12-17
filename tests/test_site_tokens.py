"""The colour tokens in site/style.css (v6: ink on white paper) meet WCAG AA and keep their
one-meaning-each palette (docs/DESIGN.md).

Text tokens (ink, ink-2, ink-3, red, green) reach 4.5:1 on the page and on every highlight
(current row, current cell, selected chip). ``faint`` is decoration only and never text. There
is one red (a confirmed deadline within 7 days) and one green (good news). Monospace is the
default; the reading font only for sentences you open, never in a table.
"""

import re
from pathlib import Path

import pytest

RAW = (Path(__file__).resolve().parent.parent / "site" / "style.css").read_text(encoding="utf-8")
CSS = re.sub(r"/\*.*?\*/", "", RAW, flags=re.DOTALL)  # rules only, no comments


def root_tokens() -> dict[str, str]:
    block = re.search(r":root\s*\{(.*?)\}", CSS, re.DOTALL)
    assert block, "style.css has no :root block"
    return {
        m.group(1): m.group(2).strip()
        for m in re.finditer(r"--([\w-]+)\s*:\s*([^;]+);", block.group(1))
    }


TOKENS = root_tokens()


def rgb(value: str) -> tuple[float, float, float]:
    h = value.strip().lower()
    assert re.fullmatch(r"#[0-9a-f]{6}", h), f"unsupported colour {value!r}"
    return (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))


def luminance(c: tuple[float, float, float]) -> float:
    def channel(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(fg: str, bg: str) -> float:
    hi, lo = sorted((luminance(rgb(fg)), luminance(rgb(bg))), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


TEXT = ["ink", "ink-2", "ink-3", "red", "green"]
SURFACES = ["bg", "here", "cursor-row", "focus"]


@pytest.mark.parametrize("name", TEXT)
@pytest.mark.parametrize("surface", SURFACES)
def test_text_tokens_meet_aa_on_every_surface(name: str, surface: str) -> None:
    # on the (darker) cursor row and focused cell the dim and signal text steps one shade darker
    key = (
        f"on-cursor-{name}"
        if surface in ("cursor-row", "focus") and f"on-cursor-{name}" in TOKENS
        else name
    )
    assert contrast(TOKENS[key], TOKENS[surface]) >= 4.5, (name, surface)


def test_the_page_is_white_and_the_text_is_near_black_ink() -> None:
    assert TOKENS["bg"].lower() == "#ffffff"
    assert contrast(TOKENS["ink"], TOKENS["bg"]) >= 14
    assert contrast(TOKENS["ink"], TOKENS["bg"]) > contrast(TOKENS["ink-2"], TOKENS["bg"])
    assert contrast(TOKENS["ink-2"], TOKENS["bg"]) > contrast(TOKENS["ink-3"], TOKENS["bg"])


HUES = (
    "red",
    "red-bg",
    "yellow",
    "yellow-bg",
    "green",
    "on-cursor-red",
    "on-cursor-yellow",
    "on-cursor-green",
)


def test_one_red_one_yellow_and_one_green() -> None:
    """v8 adds the yellow "worth a look" and the two highlight tints; nothing is blue."""
    plain = [k for k in TOKENS if not k.startswith("on-cursor")]
    reds = [k for k in plain if "red" in k]
    greens = [k for k in plain if "green" in k]
    yellows = [k for k in plain if "yellow" in k]
    assert reds == ["red", "red-bg"] and greens == ["green"]
    assert yellows == ["yellow", "yellow-bg"]
    for name in ("red", "red-bg"):
        r, g, b = rgb(TOKENS[name])
        assert r > g and r > b, name
    for name in ("yellow", "yellow-bg"):
        r, g, b = rgb(TOKENS[name])
        assert r >= g > b, name  # yellow to ochre, never blue
    r, g, b = rgb(TOKENS["green"])
    assert g > r and g > b
    # nothing else is coloured: every other token is a grey or a warm paper tone
    for name, value in TOKENS.items():
        if name in HUES or not value.startswith("#"):
            continue
        r, g, b = rgb(value)
        assert max(r, g, b) - min(r, g, b) <= 16, name


# Decoration that happens to be a glyph: the " · " between who-can-apply tags and the faint x
# an unstarred cursor row previews (the cell says "Not starred" in words).
DECORATIVE = {
    "td.who .sep, td.program .sep",
    "tr.sel td.star:not(.on)::after",
    "tr.sel td.check:not(.on)::after",
}


def test_faint_is_never_used_for_text() -> None:
    faint = {
        m.group(1).strip()
        for m in re.finditer(r"([^{}]+)\{[^}]*(?<![-\w])color\s*:\s*var\(--faint\)", CSS)
    }
    assert faint == DECORATIVE
    assert contrast(TOKENS["faint"], TOKENS["bg"]) < 4.5  # why: it would not read


def test_red_and_green_are_used_only_for_their_meanings() -> None:
    uses = {
        m.group(1).strip()
        for m in re.finditer(r"([^{}]+)\{[^}]*(?<![-\w])color\s*:\s*var\(--red\)", CSS)
    }
    assert uses, "red is never used"
    for selector in uses:
        assert re.search(r"urgent|warn|error|disk-note|claims|flag-red", selector), selector
    greens = {
        m.group(1).strip()
        for m in re.finditer(r"([^{}]+)\{[^}]*(?<![-\w])color\s*:\s*var\(--green\)", CSS)
    }
    for selector in greens:
        assert re.search(r"good", selector), selector


def test_monospace_by_default_and_the_reading_font_only_for_what_you_open() -> None:
    assert re.search(r"body\s*\{[^}]*font:[^;]*var\(--mono\)", CSS)
    sans = [
        m.group(1).strip()
        for m in re.finditer(r"([^{}]+)\{[^}]*font-family\s*:\s*var\(--sans\)", CSS)
    ]
    assert [s.split("*/")[-1].strip() for s in sans] == [
        ".quote, .d-prose, .d-p.why, .d-list li",
        ".me-profile",
        ".kit-body",
        ".st-note.st-top, .about-point, .piece-text",
    ]  # v8, v13: Claude's profile of you; DESIGN 51: in the panel, sentences only (quotes, reasons,
    # summaries, lists of papers); DESIGN 57, 58: the same in a kit, and on Status and You (what the
    # page is for, your own words). DESIGN 65, item 22: no table's cell is on this list any more
    assert TOKENS["sans"].startswith("Charter,")  # the user's choice for sentences (DESIGN 60)
    assert "ui-monospace" in TOKENS["mono"]


def test_no_external_resources_or_imports() -> None:
    assert "@import" not in CSS
    assert not re.search(r"url\(\s*['\"]?(https?:)?//", CSS)


def test_one_tint_for_you_are_here() -> None:
    # v7: the current cell box (--cell) and the chip tint (--tint) are gone; --here does it all.
    assert "cell" not in TOKENS and "tint" not in TOKENS and "row" not in TOKENS
    assert "var(--cell)" not in CSS and "var(--tint)" not in CSS and "var(--row)" not in CSS


def _contrast(fg: str, bg: str) -> float:
    def lum(hexv: str) -> float:
        lin = [
            c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
            for c in (x / 255 for x in rgb(hexv))
        ]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    a, b = sorted([lum(fg), lum(bg)], reverse=True)
    return (a + 0.05) / (b + 0.05)


@pytest.mark.parametrize(
    ("fg", "bg"), [("red", "red-bg"), ("yellow", "yellow-bg"), ("yellow", "bg")]
)
def test_the_highlights_pass_aa(fg: str, bg: str) -> None:
    assert _contrast(TOKENS[fg], TOKENS[bg]) >= 4.5


# ---- dark mode (spec 2026-12-18) -------------------------------------------------------------
#
# The dark palette is one set of tokens, written twice: once for macOS in dark mode (unless the
# page is set to light) and once for the manual "dark" choice. Both copies must be identical.

DARK_AUTO = re.compile(
    r"@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*"
    r':root:not\(\[data-theme="light"\]\)\s*\{(.*?)\}\s*\}',
    re.DOTALL,
)
DARK_MANUAL = re.compile(r':root\[data-theme="dark"\]\s*\{(.*?)\}', re.DOTALL)


def _tokens(body: str) -> dict[str, str]:
    return {m.group(1): m.group(2).strip() for m in re.finditer(r"--([\w-]+)\s*:\s*([^;]+);", body)}


def dark_tokens() -> dict[str, str]:
    auto, manual = DARK_AUTO.search(CSS), DARK_MANUAL.search(CSS)
    assert auto and manual, "style.css needs both dark blocks"
    a, m = _tokens(auto.group(1)), _tokens(manual.group(1))
    assert a == m, "the system and manual dark palettes differ"
    return a


DARK = dark_tokens()
COLOURS = [k for k, v in TOKENS.items() if v.startswith("#")]


def test_dark_redefines_every_colour_token() -> None:
    for name in COLOURS:
        assert name in DARK and DARK[name].startswith("#"), name


def test_color_scheme_follows_the_choice() -> None:
    root = re.search(r":root\s*\{(.*?)\}", CSS, re.DOTALL)
    assert root and re.search(r"color-scheme:\s*light dark;", root.group(1))
    assert re.search(r'\[data-theme="light"\]\s*\{[^}]*color-scheme:\s*light;', CSS)
    assert re.search(r"color-scheme:\s*dark;", DARK_MANUAL.search(CSS).group(1))  # type: ignore[union-attr]


@pytest.mark.parametrize("name", TEXT)
@pytest.mark.parametrize("surface", SURFACES)
def test_dark_text_tokens_meet_aa_on_every_surface(name: str, surface: str) -> None:
    # v9: on the (lighter) focused cell the dim and signal text steps one shade lighter
    key = (
        f"on-cursor-{name}"
        if surface in ("cursor-row", "focus") and f"on-cursor-{name}" in DARK
        else name
    )
    assert contrast(DARK[key], DARK[surface]) >= 4.5, (name, surface)


@pytest.mark.parametrize("surface", SURFACES)
def test_dark_body_text_stays_at_7(surface: str) -> None:
    # v18: the focused cell is a soft fill (1.50:1), so ink on it is 8.7
    assert contrast(DARK["ink"], DARK[surface]) >= 7
    # ink-2 keeps its distance from ink (1.2:1); on the focused cell it is still AA
    assert contrast(DARK["ink-2"], DARK[surface]) >= (4.5 if surface == "focus" else 7)


@pytest.mark.parametrize(
    ("fg", "bg"),
    [("red", "red-bg"), ("yellow", "yellow-bg"), ("yellow", "bg"), ("yellow", "here")],
)
def test_dark_highlights_pass_aa(fg: str, bg: str) -> None:
    assert contrast(DARK[fg], DARK[bg]) >= 4.5


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_selected_text_reads(theme: str) -> None:
    t = TOKENS if theme == "light" else DARK
    assert contrast(t["ink"], t["sel"]) >= 7
    assert re.search(r"::selection\s*\{[^}]*background:\s*var\(--sel\)", CSS)
    assert re.search(r"::selection\s*\{[^}]*color:\s*var\(--ink\)", CSS)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_focus_marks_are_visible(theme: str) -> None:
    """The 2px ink-2 rule and the 1px ink-3 underline are non-text marks: 3:1 (WCAG 1.4.11)."""
    t = TOKENS if theme == "light" else DARK
    for surface in SURFACES:
        assert contrast(t["ink-2"], t[surface]) >= 3
        assert contrast(t["ink-3"], t[surface]) >= 3


def oklch_chroma(value: str) -> float:
    """Chroma of an sRGB hex colour in OKLCH (Ottosson's OKLab matrices)."""

    def lin(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(c) for c in rgb(value))
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    b2 = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return float((a * a + b2 * b2) ** 0.5)


def oklch_hue(value: str) -> float:
    def lin(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(c) for c in rgb(value))
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    import math

    a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    b2 = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return math.degrees(math.atan2(b2, a)) % 360


def test_dark_paper_is_deep_graphite_with_a_hint_of_warmth_not_black() -> None:
    r, g, b = rgb(DARK["bg"])
    assert min(r, g, b) >= 0x18, "no harsh black"
    assert luminance((r, g, b)) < 0.03, "deep, so the page reads as dark paper"
    assert 0.0035 <= oklch_chroma(DARK["bg"]) <= 0.0055, (
        "warmer than the first hint, less than the old brown (0.0064)"
    )
    assert 60 <= oklch_hue(DARK["bg"]) <= 90, "warm, never cool or blue"
    ink = rgb(DARK["ink"])
    assert max(ink) < 0xF5, "no glaring white"
    assert 11 <= contrast(DARK["ink"], DARK["bg"]) <= 15


def test_dark_hues_keep_their_meanings_and_nothing_is_blue() -> None:
    for name in ("red", "red-bg"):
        r, g, b = rgb(DARK[name])
        assert r > g and r > b, name
    for name in ("yellow", "yellow-bg"):
        r, g, b = rgb(DARK[name])
        assert r >= g > b, name
    r, g, b = rgb(DARK["green"])
    assert g > r and g > b
    for name, value in DARK.items():
        if not value.startswith("#"):
            continue
        r, g, b = rgb(value)
        if name not in HUES:
            assert 0.0035 <= oklch_chroma(value) <= 0.0055, (
                name
            )  # every dark grey: a hint of warmth
            assert 60 <= oklch_hue(value) <= 90, name
        else:
            assert b <= max(r, g), name  # hues do not lean blue


def test_dark_surfaces_step_like_the_light_ones() -> None:
    """The highlights stay visible: each surface is a step away from the page."""
    for t in (TOKENS, DARK):
        assert 1.05 <= contrast(t["here"], t["bg"]) < contrast(t["focus"], t["bg"])
        assert contrast(t["rule"], t["bg"]) >= 1.25  # a border you can see
        assert contrast(t["faint"], t["bg"]) < 4.5  # still decoration only


def test_no_colour_outside_the_token_blocks() -> None:
    """Every colour goes through a token, so the dark palette reaches everything."""
    rules = re.sub(r":root\s*\{.*?\}", "", CSS, count=1, flags=re.DOTALL)
    rules = DARK_AUTO.sub("", rules)
    rules = DARK_MANUAL.sub("", rules)
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(|\bwhite\b(?!-)|\bblack\b", rules)


# ---- v14: the cursor, hover and scrollbar tokens (in dark mode the cursor was hard to see and
# too warm; the scroll bar follows the theme) -------------------------------------------------


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_cursor_is_the_cell_and_the_row_only_whispers(theme: str) -> None:
    """v9 (only the place you are at), calmed in v18 (it stood out too strongly): a soft cell fill in both themes (light 1.47:1, dark 1.50:1, was 2.16) with
    a 2px ink-3 rule along its foot; the row a whisper in light (1.07), a touch more in dark (1.11)
    so the eye finds the row, then the cell. v18 QA: the cell is 1.35-1.5:1 off its row in both."""
    t = TOKENS if theme == "light" else DARK
    row = contrast(t["cursor-row"], t["bg"])
    cell = contrast(t["focus"], t["bg"])
    assert (1.03 <= row <= 1.08) if theme == "light" else (1.10 <= row <= 1.15), row
    assert 1.35 <= contrast(t["focus"], t["cursor-row"]) <= 1.5
    assert 1.35 <= cell <= 1.55, cell
    # the rule is a focus indicator: at least 3:1 against the fill it sits on
    assert contrast(t["ink-3"], t["focus"]) >= 3
    assert "--cursor-mark: inset 0 -2px 0 var(--ink-3)" in CSS
    assert contrast(t["ink-3"], t["bg"]) >= 3  # and against the page (item 25: there is no ring)


def test_there_is_no_left_bar_anywhere() -> None:
    assert not re.search(r"--rule-(left|cursor|quiet)|--quiet|var\(--cursor\)", CSS)
    assert not re.search(r"inset\s+[2-9]px\s+0\s+0", CSS)
    rules = re.findall(r"([^{}]+)\{([^}]*)\}", CSS)
    assert not [
        sel
        for sel, body in rules
        if re.search(r"border-left:\s*[2-9]px", body) and ".me-quote" not in sel
    ]


def test_the_cursor_style_is_one_token_with_three_values() -> None:
    assert TOKENS["cursor-style"] == "tint"
    for value in ("outline", "strong-tint"):
        assert f"@container style(--cursor-style: {value})" in CSS
    assert re.search(r"\.grid tr\.sel > td\s*\{\s*background:\s*var\(--cursor-row\)", CSS)
    assert re.search(
        r'\.grid td\.stop\[tabindex="0"\][^{]*\{\s*background:\s*var\(--cursor-fill\)', CSS
    )
    assert "--cursor-fill: var(--focus)" in CSS


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_nothing_changes_on_hover(theme: str) -> None:
    """v9: nothing shows on hover; --hover is only the outline style's fill."""
    t = TOKENS if theme == "light" else DARK
    assert t["hover"] != t["here"]
    assert ":hover" not in CSS


def test_dark_cursor_row_is_a_clear_step_off_the_page() -> None:
    assert contrast(DARK["here"], DARK["bg"]) >= 1.3  # was 1.19 (warm)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_scrollbar_thumb_is_visible_and_brightens_on_hover(theme: str) -> None:
    t = TOKENS if theme == "light" else DARK
    assert contrast(t["thumb"], t["track"]) >= (3 if theme == "dark" else 1.8)
    assert contrast(t["thumb-hover"], t["track"]) >= 4.5
    assert contrast(t["thumb-hover"], t["track"]) > contrast(t["thumb"], t["track"])
    assert contrast(t["track"], t["bg"]) < 1.2  # a low-contrast track


def test_scrollbars_use_webkit_pieces_and_standard_properties_for_the_rest() -> None:
    assert "::-webkit-scrollbar-thumb:active" in CSS and ":hover" not in CSS
    assert re.search(r"width:\s*8px", CSS) and "background-clip: padding-box" in CSS
    gated = re.search(
        r"@supports not selector\(::-webkit-scrollbar\)\s*\{(.*?)\}\s*\}", CSS, re.DOTALL
    )
    assert (
        gated and "scrollbar-color" in gated.group(1) and "scrollbar-width: thin" in gated.group(1)
    )


def test_chosen_rows_keep_a_quiet_tint_and_no_bar() -> None:
    assert re.search(r"\.grid tr\.picked > td\s*\{[^}]*var\(--here\)", CSS)


@pytest.mark.parametrize(
    "selector",
    [
        r":is\(#here, :focus-visible\)",  # item 25: one rule for the sidebar, tabs, words and links
        r"\.jump-opt\[aria-selected",
        r"\.opt, \.kit-ask",
        r"\.st-col \.st-row:focus",
    ],
)
def test_menus_and_the_sidebar_use_the_one_cursor_fill(selector: str) -> None:
    assert re.search(selector + r"[^{]*\{[^}]*var\(--cursor-fill\)", CSS), selector


def test_dark_focus_cell_is_distinct_from_the_cursor_row_and_hover_stays_below_it() -> None:
    # v18: the fill is close to the chosen tint (1.11:1); the foot rule tells them apart
    assert contrast(DARK["focus"], DARK["here"]) >= 1.1
    assert contrast(DARK["hover"], DARK["bg"]) < contrast(DARK["here"], DARK["bg"])


def test_the_page_gives_back_the_styled_scrollbar_width() -> None:
    assert re.search(
        r"@supports selector\(::-webkit-scrollbar\)\s*\{\s*\.views\s*\{\s*padding-right:\s*8px", CSS
    )


def test_inside_a_chosen_range_the_cursor_row_keeps_the_chosen_tint() -> None:
    assert re.search(r"\.grid tr\.sel\.picked > td\s*\{[^}]*var\(--here\)", CSS)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_row_steps_whisper_chosen_cell_differ(theme: str) -> None:
    t = TOKENS if theme == "light" else DARK
    steps = [contrast(t[k], t["bg"]) for k in ("cursor-row", "here", "focus")]
    assert steps == sorted(steps) and len(set(steps)) == 3
    assert steps[2] - steps[1] >= 0.1  # the focused cell is a real step above chosen rows


def test_bold_is_only_for_titles() -> None:
    bold = {
        m.group(1).strip()
        for m in re.finditer(r"([^{}]+)\{[^}]*font-weight:\s*(?:600|700|bold)", CSS)
    }
    # v17: the current tab is the title on pages with tabs; DESIGN 51: so is a group's name, and
    # in the panel what is on (the stage you are at, a mark you set) reads as the current tab. DESIGN 53: so
    # does the chosen "see" word, which stands on the tab row, and DESIGN 58 New's focus word.
    # DESIGN 57: a kit's section is a group of rows, so its name is set as a group's; so is the
    # heading over the partners (DESIGN 60)
    assert all(
        re.search(
            r"page-title|brand|kit-title|d-title|\.strong|h2|subtab\.active|see-word|grp-name|act\.on"
            r"|chip\[data-lens\]\.on|kit-sh h3|band-name",
            sel,
        )
        for sel in bold
    ), bold
