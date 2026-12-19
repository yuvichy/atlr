"""Text extraction for uploaded materials; the macOS tools are faked."""

from pathlib import Path

import pytest

from atelier.me import extract
from atelier.me.extract import ExtractError, clean, extract_text


def test_markdown_and_text_are_read_directly(tmp_path: Path) -> None:
    f = tmp_path / "a.md"
    f.write_text("# Hi\r\n\r\n\r\n\r\nthere\x00 you  \n", encoding="utf-8")
    assert extract_text(f, ".md") == "# Hi\n\nthere  you"


def test_invalid_utf8_is_refused(tmp_path: Path) -> None:
    f = tmp_path / "a.txt"
    f.write_bytes(b"\xff\xfe\xfa")
    with pytest.raises(ExtractError, match="UTF-8"):
        extract_text(f, ".txt")
    with pytest.raises(ExtractError, match="UTF-8"):
        extract_text(tmp_path / "missing.txt", ".txt")


def test_docx_goes_through_textutil(tmp_path: Path) -> None:
    seen: list[list[str]] = []

    def run(argv: list[str]) -> str:
        seen.append(argv)
        return "from docx\n"

    f = tmp_path / "a.docx"
    assert extract_text(f, ".docx", run) == "from docx"
    assert seen == [["textutil", "-convert", "txt", "-stdout", str(f)]]


def test_pdf_goes_through_pdfkit_with_the_path_as_an_argument(tmp_path: Path) -> None:
    seen: list[list[str]] = []

    def run(argv: list[str]) -> str:
        seen.append(argv)
        return "from pdf"

    f = tmp_path / "a b.pdf"
    assert extract_text(f, ".pdf", run) == "from pdf"
    assert seen[0][:3] == ["osascript", "-l", "JavaScript"]
    assert seen[0][-1] == str(f)
    assert "PDFKit" in seen[0][4]


def test_no_text_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ExtractError, match="no text"):
        extract_text(tmp_path / "s.pdf", ".pdf", lambda argv: "  \n ")


def test_clean_caps_the_length(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "MAX_TEXT", 5)
    assert clean("abcdefghij") == "abcde"


def test_the_real_runner_reports_failures() -> None:
    with pytest.raises(ExtractError, match="could not read"):
        extract._run(["false"])


def test_the_real_runner_reads_a_docx(tmp_path: Path) -> None:
    src = tmp_path / "d.txt"
    src.write_text("hello docx", encoding="utf-8")
    import shutil
    import subprocess

    if shutil.which("textutil") is None:  # pragma: no cover - not macOS
        pytest.skip("textutil is macOS only")
    subprocess.run(
        ["textutil", "-convert", "docx", str(src), "-output", str(tmp_path / "d.docx")],
        check=True,
    )
    assert extract_text(tmp_path / "d.docx", ".docx") == "hello docx"


def test_a_missing_tool_is_an_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(*a: object, **k: object) -> None:
        raise FileNotFoundError("textutil")

    monkeypatch.setattr(extract.subprocess, "Popen", boom)
    with pytest.raises(ExtractError, match="could not run"):
        extract_text(tmp_path / "x.docx", ".docx")


def test_the_tool_output_is_capped_and_the_tool_killed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "MAX_TEXT", 1000)
    out = extract._run(["yes"])  # endless output
    assert 0 < len(out) <= 1000 * 4 + 65536


def test_a_slow_tool_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "TOOL_TIMEOUT", 0.2)
    with pytest.raises(ExtractError, match="too long"):
        extract._run(["sleep", "5"])


def _zip(sizes: list[int]) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, size in enumerate(sizes):
            zf.writestr(f"w{n}.xml", b"\0" * size)
    return buf.getvalue()


def test_a_docx_that_unpacks_huge_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extract, "MAX_UNZIPPED", 1000)
    extract.check_docx(_zip([400, 400]))
    with pytest.raises(ExtractError, match="unpacks"):
        extract.check_docx(_zip([600, 600]))
    with pytest.raises(ExtractError, match="not a valid"):
        extract.check_docx(b"PK\x03\x04junk")
