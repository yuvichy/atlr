"""Listserv inbox reader. Every fixture is synthetic (example.edu addresses, no real people)."""

import json
import subprocess
from collections.abc import Callable
from datetime import date
from email.message import EmailMessage
from pathlib import Path

import httpx
import pytest
from linear_timing import assert_linear, repeat_to

from atelier.collectors import inbox
from atelier.collectors.discovery import extract_from_page
from atelier.collectors.inbox import (
    DEFAULT_INBOX,
    MAX_TEXT_CHARS,
    SEEN_FILE,
    InboxMessage,
    content_hash,
    inbox_source,
    mark_seen,
    read_inbox,
)
from atelier.collectors.public import collect_public, load_sources
from atelier.models import OppType

ROOT = Path(__file__).parent.parent.parent
TODAY = date(2026, 12, 16)

PLAIN = "Summer RA position in the Example Lab.\nApply by January 15, 2027."
HTML = "<html><body><p>Summer <b>RA</b> position</p><p>Apply by January 15, 2027.</p></body></html>"


def _eml(
    *,
    plain: str | None = PLAIN,
    html: str | None = None,
    subject: str = "RA opening: Example Lab",
    sender: str = "Physics Undergrad List <phys-ugrad@example.edu>",
    when: str = "Mon, 14 Dec 2026 09:30:00 -0600",
) -> bytes:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = "student@example.edu"
    msg["Date"] = when
    if plain is not None:
        msg.set_content(plain)
        if html is not None:
            msg.add_alternative(html, subtype="html")
    elif html is not None:
        msg.set_content(html, subtype="html")
    return bytes(msg)


def _write(path: Path, data: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    return path


# ---- .eml ---------------------------------------------------------------------------------


def test_eml_with_text_and_html_prefers_plain(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", _eml(plain=PLAIN, html=HTML))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert errors == []
    assert msg.path == tmp_path / "a.eml"
    assert msg.subject == "RA opening: Example Lab"
    assert msg.sender == "Physics Undergrad List <phys-ugrad@example.edu>"
    assert msg.date == date(2026, 12, 14)
    assert msg.text.strip() == PLAIN
    assert "<b>" not in msg.text


def test_eml_html_only_goes_through_page_text(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", _eml(plain=None, html=HTML))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert errors == []
    assert msg.text == "Summer RA position Apply by January 15, 2027."


def test_eml_empty_plain_part_falls_back_to_html(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", _eml(plain="   \n", html=HTML))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert msg.text == "Summer RA position Apply by January 15, 2027."


def test_eml_decodes_charsets(tmp_path: Path) -> None:
    raw = (
        "Subject: =?utf-8?q?Caf=C3=A9_seminar?=\r\n"
        "From: list@example.edu\r\n"
        "Date: Tue, 15 Dec 2026 10:00:00 +0000\r\n"
        "Content-Type: text/plain; charset=iso-8859-1\r\n"
        "Content-Transfer-Encoding: quoted-printable\r\n\r\n"
        "Caf=E9 seminar on quantum sensing.\r\n"
    ).encode("ascii")
    _write(tmp_path / "a.eml", raw)
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert errors == []
    assert msg.subject == "Café seminar"
    assert msg.text.strip() == "Café seminar on quantum sensing."


def test_eml_unknown_charset_is_decoded_safely(tmp_path: Path) -> None:
    raw = (
        b"Subject: Talk\r\nFrom: list@example.edu\r\n"
        b"Content-Type: text/plain; charset=x-no-such-charset\r\n\r\n"
        b"Neural coding talk \xff today.\r\n"
    )
    _write(tmp_path / "a.eml", raw)
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert errors == []
    assert msg.text.startswith("Neural coding talk ")
    assert "today." in msg.text


def test_eml_missing_headers_use_defaults(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", b"Content-Type: text/plain\r\n\r\nJust a body.\r\n")
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert (msg.subject, msg.sender, msg.date) == ("(no subject)", "unknown", None)


def test_eml_bad_date_is_none(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", _eml(when="sometime next week"))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert msg.date is None


def test_eml_without_text_part_is_reported(tmp_path: Path) -> None:
    msg = EmailMessage()
    msg["Subject"] = "Attachment only"
    msg["From"] = "list@example.edu"
    msg.add_attachment(b"\x00\x01", maintype="application", subtype="octet-stream")
    _write(tmp_path / "bad.eml", bytes(msg))
    _write(tmp_path / "good.eml", _eml())
    errors: list[str] = []
    msgs = read_inbox(tmp_path, errors=errors)
    assert [m.path.name for m in msgs] == ["good.eml"]
    assert len(errors) == 1 and "bad.eml" in errors[0] and "no text" in errors[0]


# ---- .txt (pasted) ------------------------------------------------------------------------


def test_pasted_txt_with_header_block(tmp_path: Path) -> None:
    body = "Quantum engineering REU, summer 2027.\nDeadline: February 1, 2027."
    text = (
        "Subject: REU announcement\nFrom: PME Undergrad <pme-ugrad@example.edu>\n"
        "Date: Fri, 11 Dec 2026 08:00:00 -0600\n\n" + body + "\n"
    )
    _write(tmp_path / "pasted.txt", text)
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert errors == []
    assert msg.subject == "REU announcement"
    assert msg.sender == "PME Undergrad <pme-ugrad@example.edu>"
    assert msg.date == date(2026, 12, 11)
    assert msg.text.strip() == body


def test_pasted_txt_iso_date_and_partial_headers(tmp_path: Path) -> None:
    _write(tmp_path / "p.txt", "date: 2026-12-10\nsubject: Talk\n\nA talk on ML theory.\n")
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert (msg.subject, msg.sender, msg.date) == ("Talk", "unknown", date(2026, 12, 10))
    assert msg.text.strip() == "A talk on ML theory."


def test_pasted_txt_unparseable_date_is_none(tmp_path: Path) -> None:
    _write(tmp_path / "p.txt", "Subject: Talk\nDate: soon\n\nBody.\n")
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert msg.date is None


def test_pasted_txt_without_headers(tmp_path: Path) -> None:
    _write(tmp_path / "p.txt", "Hi all,\nThe Example Lab is hiring an undergraduate RA.\n")
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert (msg.subject, msg.sender, msg.date) == ("(pasted email)", "unknown", None)
    assert msg.text.startswith("Hi all,")


def test_pasted_body_starting_with_date_line_keeps_every_line(tmp_path: Path) -> None:
    text = "Date: Thursday, January 21, 2027\nTime: 4pm\nPlace: Example Hall 101\n"
    _write(tmp_path / "p.txt", text)
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert (msg.subject, msg.sender, msg.date) == ("(pasted email)", "unknown", None)
    assert msg.text == text.strip()


def test_pasted_body_starting_with_from_line_keeps_every_line(tmp_path: Path) -> None:
    text = "From: the Example Lab, we are hiring.\nApply by March 1, 2027.\n"
    _write(tmp_path / "p.txt", text)
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert msg.sender == "unknown"
    assert msg.text == text.strip()


def test_pasted_header_block_at_end_of_file_is_parsed(tmp_path: Path) -> None:
    _write(tmp_path / "p.txt", "Subject: Only headers\nFrom: list@example.edu")
    errors: list[str] = []
    assert read_inbox(tmp_path, errors=errors) == []
    assert len(errors) == 1 and "no text" in errors[0]


def test_pasted_txt_invalid_utf8_is_decoded_safely(tmp_path: Path) -> None:
    _write(tmp_path / "p.txt", b"Subject: Talk\n\nBody \xff here.\n")
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert msg.text.strip() == "Body � here."


def test_empty_file_is_reported(tmp_path: Path) -> None:
    _write(tmp_path / "empty.txt", "Subject: Nothing\n\n   \n")
    errors: list[str] = []
    assert read_inbox(tmp_path, errors=errors) == []
    assert len(errors) == 1 and "empty.txt" in errors[0] and "no text" in errors[0]


# ---- directory handling -------------------------------------------------------------------


def test_missing_inbox_returns_empty_and_is_not_created(tmp_path: Path) -> None:
    missing = tmp_path / "local" / "inbox"
    errors: list[str] = []
    assert read_inbox(missing, errors=errors) == []
    assert errors == []
    assert not missing.exists()


def test_other_files_are_ignored_and_order_is_by_name(tmp_path: Path) -> None:
    _write(tmp_path / "b.TXT", "Second message.")
    _write(tmp_path / "a.eml", _eml())
    _write(tmp_path / "notes.md", "not an email")
    _write(tmp_path / ".DS_Store", b"\x00")
    errors: list[str] = []
    msgs = read_inbox(tmp_path, errors=errors)
    assert [m.path.name for m in msgs] == ["a.eml", "b.TXT"]
    assert errors == []


def test_unreadable_file_is_reported_not_fatal(tmp_path: Path) -> None:
    (tmp_path / "folder.eml").mkdir()
    _write(tmp_path / "ok.txt", "A fine message.")
    errors: list[str] = []
    msgs = read_inbox(tmp_path, errors=errors)
    assert [m.path.name for m in msgs] == ["ok.txt"]
    assert len(errors) == 1 and "folder.eml" in errors[0] and "unreadable" in errors[0]


def test_parse_crash_is_reported_not_fatal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(raw: bytes) -> tuple[str, str, date | None, str]:
        raise ValueError("synthetic parser failure")

    monkeypatch.setattr(inbox, "_parse_eml", boom)
    _write(tmp_path / "a.eml", _eml())
    _write(tmp_path / "b.txt", "A fine message.")
    errors: list[str] = []
    msgs = read_inbox(tmp_path, errors=errors)
    assert [m.path.name for m in msgs] == ["b.txt"]
    assert len(errors) == 1 and "a.eml" in errors[0] and "malformed" in errors[0]


def test_errors_never_contain_message_bodies(tmp_path: Path) -> None:
    secret = "PRIVATE-BODY-TEXT " * 20_000
    _write(tmp_path / "big.txt", "Subject: Big\n\n" + secret)
    _write(tmp_path / "empty.txt", "")
    errors: list[str] = []
    read_inbox(tmp_path, errors=errors)
    assert errors and all("PRIVATE-BODY-TEXT" not in e for e in errors)


# ---- size limits --------------------------------------------------------------------------


def test_large_text_is_capped_with_a_note(tmp_path: Path) -> None:
    _write(tmp_path / "big.txt", "x" * (MAX_TEXT_CHARS + 500))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert len(msg.text) == MAX_TEXT_CHARS
    assert len(errors) == 1 and "big.txt" in errors[0] and "truncated" in errors[0]


def test_huge_file_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inbox, "MAX_FILE_BYTES", 100)
    _write(tmp_path / "huge.eml", _eml(plain="y" * 500))
    errors: list[str] = []
    assert read_inbox(tmp_path, errors=errors) == []
    assert len(errors) == 1 and "huge.eml" in errors[0] and "too large" in errors[0]


# ---- seen hashes --------------------------------------------------------------------------


def test_content_hash_ignores_whitespace() -> None:
    assert content_hash("a  b\n c") == content_hash(" a b c ")
    assert content_hash("a b c") != content_hash("a b d")
    assert len(content_hash("x")) == 64


def test_mark_seen_then_skipped_unless_include_seen(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", _eml())
    _write(tmp_path / "b.txt", "Another message.")
    errors: list[str] = []
    first = read_inbox(tmp_path, errors=errors)
    assert len(first) == 2
    # Reading alone never marks anything seen: extraction might still fail.
    assert len(read_inbox(tmp_path, errors=errors)) == 2
    mark_seen(tmp_path, first[:1])
    assert [m.path.name for m in read_inbox(tmp_path, errors=errors)] == ["b.txt"]
    assert len(read_inbox(tmp_path, errors=errors, include_seen=True)) == 2
    stored = json.loads((tmp_path / SEEN_FILE).read_text())
    assert stored == [first[0].content_hash]
    mark_seen(tmp_path, first)  # union, no duplicates
    assert sorted(json.loads((tmp_path / SEEN_FILE).read_text())) == sorted(
        m.content_hash for m in first
    )
    assert errors == []


def test_same_text_in_two_files_is_returned_once(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", _eml(plain=PLAIN))
    _write(tmp_path / "b.txt", "Subject: RA opening\n\n" + PLAIN.replace("\n", "  \n"))
    errors: list[str] = []
    msgs = read_inbox(tmp_path, errors=errors)
    assert [m.path.name for m in msgs] == ["a.eml"]


def test_corrupt_seen_file_is_reported_and_ignored(tmp_path: Path) -> None:
    _write(tmp_path / "a.txt", "A message.")
    _write(tmp_path / SEEN_FILE, "{not json")
    errors: list[str] = []
    assert len(read_inbox(tmp_path, errors=errors)) == 1
    assert len(errors) == 1 and SEEN_FILE in errors[0]


def test_seen_file_with_wrong_shape_is_reported(tmp_path: Path) -> None:
    _write(tmp_path / "a.txt", "A message.")
    _write(tmp_path / SEEN_FILE, json.dumps({"seen": "nope"}))
    errors: list[str] = []
    assert len(read_inbox(tmp_path, errors=errors)) == 1
    assert len(errors) == 1 and SEEN_FILE in errors[0]


def test_mark_seen_with_nothing_writes_nothing(tmp_path: Path) -> None:
    missing = tmp_path / "inbox"
    mark_seen(missing, [])
    assert not missing.exists()


def test_mark_seen_creates_missing_inbox(tmp_path: Path) -> None:
    missing = tmp_path / "local" / "inbox"
    msg = InboxMessage(missing / "a.txt", "s", "unknown", None, "hello")
    mark_seen(missing, [msg])
    assert json.loads((missing / SEEN_FILE).read_text()) == [msg.content_hash]


def test_mark_seen_keeps_existing_entries_and_tolerates_corruption(tmp_path: Path) -> None:
    _write(tmp_path / SEEN_FILE, "{not json")
    msg = InboxMessage(tmp_path / "a.txt", "s", "unknown", None, "hello")
    mark_seen(tmp_path, [msg])
    assert json.loads((tmp_path / SEEN_FILE).read_text()) == [msg.content_hash]


# ---- source for extraction ----------------------------------------------------------------


def test_inbox_source() -> None:
    msg = InboxMessage(
        Path("/x/local/inbox/a.eml"), "RA", "list@example.edu", None, "Body of the email."
    )
    src = inbox_source(msg)
    assert src.name == "listserv"  # a bare address never reaches the site
    assert "example.edu" not in src.name and "list" not in src.name.removeprefix("listserv")
    assert src.kind is OppType.POSITION
    assert src.gated is False and src.automation == "auto"
    assert src.selector_hint is None
    # No local filesystem path (it would leak the user's home directory onto the site).
    assert "/x/" not in src.url and src.url == f"inbox:{msg.content_hash[:16]}"


def test_sender_never_names_the_source() -> None:
    for sender in ("Physics Undergrad List <phys-ugrad@example.edu>", "Pat Student", "x@y.edu"):
        msg = InboxMessage(Path("a.eml"), "RA", sender, None, "Body.")
        assert inbox_source(msg).name == "listserv"
        assert msg.sender == sender  # the full sender stays on the local message


# ---- body layouts -------------------------------------------------------------------------


def test_html_body_with_plain_footer_in_mixed_keeps_both(tmp_path: Path) -> None:
    msg = EmailMessage()
    msg["Subject"] = "Seminar"
    msg["From"] = "list@example.edu"
    msg.set_content(HTML, subtype="html")
    msg.make_mixed()
    footer = EmailMessage()
    footer.set_content("To unsubscribe, email list-leave@example.edu.")
    msg.attach(footer)
    _write(tmp_path / "a.eml", bytes(msg))
    errors: list[str] = []
    [got] = read_inbox(tmp_path, errors=errors)
    assert "Summer RA position Apply by January 15, 2027." in got.text
    assert "To unsubscribe" in got.text
    assert got.text.index("Summer RA") < got.text.index("To unsubscribe")


def test_alternative_prefers_html_when_plain_is_a_stub(tmp_path: Path) -> None:
    long_html = "<p>" + "Quantum sensing fellowship details. " * 20 + "</p>"
    _write(tmp_path / "a.eml", _eml(plain="View this email in a browser.", html=long_html))
    errors: list[str] = []
    [got] = read_inbox(tmp_path, errors=errors)
    assert "Quantum sensing fellowship details." in got.text
    assert "View this email" not in got.text


@pytest.mark.parametrize("disposition", ["attachment", "inline", None])
def test_forwarded_rfc822_body_is_appended(tmp_path: Path, disposition: str | None) -> None:
    inner = EmailMessage()
    inner["Subject"] = "RA opening"
    inner["From"] = "Example Lab <lab@example.edu>"
    inner.set_content(PLAIN)
    outer = EmailMessage()
    outer["Subject"] = "Fwd: RA opening"
    outer["From"] = "student@example.edu"
    outer.set_content("fyi")
    outer.make_mixed()
    part = EmailMessage()
    part.set_content(inner)
    if disposition is not None:
        part["Content-Disposition"] = disposition
    outer.attach(part)
    _write(tmp_path / "a.eml", bytes(outer))
    errors: list[str] = []
    [got] = read_inbox(tmp_path, errors=errors)
    assert errors == []
    assert got.text.startswith("fyi")
    assert "Summer RA position in the Example Lab." in got.text


def test_non_text_inline_parts_are_ignored(tmp_path: Path) -> None:
    msg = EmailMessage()
    msg["From"] = "list@example.edu"
    msg.set_content("Talk on Thursday.")
    msg.make_mixed()
    img = EmailMessage()
    img.set_content(b"\x89PNG", maintype="image", subtype="png", disposition="inline")
    msg.attach(img)
    _write(tmp_path / "a.eml", bytes(msg))
    errors: list[str] = []
    [got] = read_inbox(tmp_path, errors=errors)
    assert got.text == "Talk on Thursday."


# ---- privacy ------------------------------------------------------------------------------


def test_default_inbox_is_under_gitignored_local() -> None:
    assert DEFAULT_INBOX == ROOT.resolve() / "local" / "inbox"
    assert DEFAULT_INBOX.relative_to(ROOT.resolve() / "local")
    probe = DEFAULT_INBOX / "probe.eml"
    result = subprocess.run(
        ["git", "check-ignore", "-q", str(probe)], cwd=ROOT, check=False, capture_output=True
    )
    assert result.returncode == 0, "local/inbox/ must be gitignored"


def test_handshake_stays_manual_and_is_never_fetched() -> None:
    sources = load_sources(ROOT / "tests" / "fixtures" / "registry" / "sources.toml")
    [handshake] = [s for s in sources if s.login == "handshake"]
    assert handshake.gated is True and handshake.automation == "manual"

    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected request to {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(refuse))
    items, failed, skipped = collect_public(client, [handshake], TODAY, delay=0)
    assert items == [] and failed == []
    assert skipped == [(handshake.name, "gated")]


# ---- labels come from List-Id only (never From, Sender, Reply-To or quoted senders) -------

PAT = "Pat Student <student@example.edu>"


def _with_list_id(list_id: str | None, *, sender: str = PAT, body: str = PLAIN) -> bytes:
    msg = EmailMessage()
    msg["Subject"] = "RA opening"
    msg["From"] = sender
    msg["Sender"] = "Pat Student <student@example.edu>"
    msg["Reply-To"] = "Example Lab <lab@example.edu>"
    if list_id is not None:
        msg["List-Id"] = list_id
    msg.set_content(body)
    return bytes(msg)


@pytest.mark.parametrize(
    ("list_id", "name"),
    [
        ("UGrad Physics <ugrad-physics.lists.uchicago.edu>", "listserv: UGrad Physics"),
        ('"UGrad   Physics" <ugrad-physics.lists.uchicago.edu>', "listserv: UGrad Physics"),
        ("<ugrad-physics.lists.uchicago.edu>", "listserv: ugrad-physics"),
        ("ugrad-physics.lists.uchicago.edu", "listserv: ugrad-physics"),
        ("<student@example.edu>", "listserv"),
        ("Pat <student@example.edu>", "listserv"),
        ("student@example.edu <x.lists.example.edu>", "listserv"),
        ("<>", "listserv"),
        ("   ", "listserv"),
        # A local id must be one token: whitespace or quotes mean it is not a list id.
        ("Pat Student", "listserv"),
        ('"Pat Student"', "listserv"),
        ('"patstudent"', "listserv"),
        ("pat'student.lists.example.edu", "listserv"),
        ("<pat student.lists.example.edu>", "listserv"),
        # The name is capped at 100 characters.
        ("A" * 300 + " <x.lists.uchicago.edu>", "listserv: " + "A" * 100),
        ("b" * 300 + ".lists.uchicago.edu", "listserv: " + "b" * 100),
        ("<" + "c" * 300 + ".lists.uchicago.edu>", "listserv: " + "c" * 100),
    ],
)
def test_list_id_names_the_source(tmp_path: Path, list_id: str, name: str) -> None:
    _write(tmp_path / "a.eml", _with_list_id(list_id))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert inbox_source(msg).name == name


def test_no_list_id_is_plain_listserv(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", _with_list_id(None))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert msg.list_id is None
    assert inbox_source(msg).name == "listserv"


def test_list_id_is_recorded_on_the_message(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", _with_list_id("UGrad Physics <ugrad-physics.lists.uchicago.edu>"))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert msg.list_id == "UGrad Physics <ugrad-physics.lists.uchicago.edu>"


def test_pasted_txt_list_id_line(tmp_path: Path) -> None:
    text = (
        "Subject: RA\nFrom: Pat Student <student@example.edu>\n"
        "List-Id: UGrad Physics <ugrad-physics.lists.uchicago.edu>\n\n" + PLAIN
    )
    _write(tmp_path / "a.txt", text)
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert inbox_source(msg).name == "listserv: UGrad Physics"


def test_pasted_txt_without_list_id_is_plain_listserv(tmp_path: Path) -> None:
    _write(tmp_path / "a.txt", "Subject: RA\nFrom: Example Lab <lab@example.edu>\n\n" + PLAIN)
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    assert inbox_source(msg).name == "listserv"


def _forward_from_user(*, outer_list_id: str | None) -> bytes:
    inner = EmailMessage()
    inner["Subject"] = "RA opening"
    inner["From"] = "Example Lab <lab@example.edu>"
    inner["List-Id"] = "Inner List <inner.lists.example.edu>"
    inner.set_content(PLAIN)
    outer = EmailMessage()
    outer["Subject"] = "Fwd: RA opening"
    outer["From"] = PAT
    if outer_list_id is not None:
        outer["List-Id"] = outer_list_id
    outer.set_content(
        "fyi\n\n---------- Forwarded message ---------\nFrom: Pat Student <student@example.edu>"
    )
    outer.make_mixed()
    part = EmailMessage()
    part.set_content(inner)
    outer.attach(part)
    return bytes(outer)


@pytest.mark.parametrize(
    ("outer_list_id", "name"),
    [
        (None, "listserv"),
        ("UGrad Physics <ugrad-physics.lists.uchicago.edu>", "listserv: UGrad Physics"),
    ],
)
def test_forward_from_the_user_never_carries_the_user_name(
    tmp_path: Path, outer_list_id: str | None, name: str
) -> None:
    _write(tmp_path / "a.eml", _forward_from_user(outer_list_id=outer_list_id))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    label = inbox_source(msg).name
    assert label == name
    assert "Pat" not in label and "Example Lab" not in label and "@" not in label
    assert "Summer RA position in the Example Lab." in msg.text  # rfc822 body still extracted


def test_extraction_prompt_has_no_sender_name_or_address(tmp_path: Path) -> None:
    _write(tmp_path / "a.eml", _forward_from_user(outer_list_id=None))
    errors: list[str] = []
    [msg] = read_inbox(tmp_path, errors=errors)
    prompts: list[str] = []

    def runner(prompt: str, **_options: object) -> str:
        prompts.append(prompt)
        return "[]"

    extract_from_page(runner, msg.text, inbox_source(msg), TODAY, warnings=[])
    [prompt] = prompts
    assert "Pat Student" not in prompt and "student@example.edu" not in prompt
    assert "@" not in prompt


@pytest.mark.parametrize(
    "chunk", ["-", "[", "]", "Re: ", "Fwd: ", "> From: ", "Subject: [x] Re: ", "-- "]
)
@pytest.mark.parametrize("suffix", [".eml", ".txt"])
def test_hostile_bodies_parse_in_linear_time(tmp_path: Path, chunk: str, suffix: str) -> None:
    def make(size: int) -> Callable[[], object]:
        body = repeat_to(chunk, size)
        head = body[: size // 40]  # 5,000 characters at full size; scales with the body
        data: bytes | str
        if suffix == ".eml":
            data = _eml(plain=body, subject=head)
        else:
            data = f"Subject: {head}\nList-Id: {head}\n\n{body}"
        folder = tmp_path / str(size)
        _write(folder / f"a{suffix}", data)

        def parse() -> None:
            errors: list[str] = []
            [msg] = read_inbox(folder, errors=errors)
            inbox_source(msg)

        return parse

    assert_linear(make, MAX_TEXT_CHARS)
