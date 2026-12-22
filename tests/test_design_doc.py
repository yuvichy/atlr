"""docs/DESIGN.md keeps one blank line before every entry, so each renders as its own block."""

from pathlib import Path

DESIGN = Path(__file__).resolve().parents[1] / "docs" / "DESIGN.md"


def test_every_entry_starts_after_a_blank_line() -> None:
    lines = DESIGN.read_text(encoding="utf-8").splitlines()
    cramped = [
        f"{n + 1}: {line}"
        for n, line in enumerate(lines)
        if n and line.startswith("## ") and lines[n - 1].strip()
    ]
    assert cramped == []
