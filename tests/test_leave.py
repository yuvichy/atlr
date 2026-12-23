"""Leave, as department pages and a reader's notes put it (DESIGN 60)."""

import pytest

from atelier.leave import leave_of


@pytest.mark.parametrize(
    ("status", "text", "until"),
    [
        ("on academic leave AY2026-2027", "on leave 2026-27", "2027-06-30"),
        ("on research leave 2026-2027; studies tide tables", "on leave 2026-27", "2027-06-30"),
        ("on leave until spring 2027", "on leave until spring 2027", "2027-03-20"),
        (
            "on leave autumn and winter (year not printed; read as 2026-27)",
            "on leave autumn and winter",
            None,
        ),
        ("on leave winter and spring 2027 (poet)", "on leave winter and spring 2027", "2027-06-15"),
        (
            "on leave autumn 2026; no leave listed for winter or spring 2027",
            "on leave autumn 2026",
            "2026-12-20",
        ),
        ("on leave fall 2026-27", "on leave autumn 2026-27", "2026-12-20"),
        ("on leave", None, None),
        ("on leave this year", None, None),
        ("current: joined 2026-27", None, None),
        (None, None, None),
    ],
)
def test_leave(status: str | None, text: str | None, until: str | None) -> None:
    got = leave_of(status)
    if text is None:
        assert got is None
    elif until is None:  # the year a reader gave in brackets counts
        assert got == {"text": f"{text} 2026-27", "until": "2027-03-20"}
    else:
        assert got == {"text": text, "until": until}
