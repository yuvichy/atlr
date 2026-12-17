"""The optional OpenAlex API key: loading, permission check, sending, budgets, never leaking."""

import logging
from datetime import date
from pathlib import Path

import httpx
import pytest

from atelier.collectors import openalex
from atelier.collectors.openalex import (
    KEY_ENV,
    MAX_PAGES,
    MAX_PAGES_WITH_KEY,
    author_stats,
    collect_labs,
    load_api_key,
    make_client,
    redact,
)
from atelier.models import SourceFailure

KEY = "sk-test-0123456789abcdef"
TODAY = date(2026, 12, 16)


def _key_file(tmp_path: Path, text: str = KEY + "\n", mode: int = 0o600) -> Path:
    path = tmp_path / "openalex_key"
    path.write_text(text)
    path.chmod(mode)
    return path


def test_no_file_and_no_env_gives_no_key(tmp_path: Path) -> None:
    warnings: list[str] = []
    assert load_api_key(tmp_path / "openalex_key", environ={}, warnings=warnings) is None
    assert warnings == []


def test_key_read_from_file_one_line_stripped(tmp_path: Path) -> None:
    warnings: list[str] = []
    assert load_api_key(_key_file(tmp_path), environ={}, warnings=warnings) == KEY
    assert warnings == []


def test_env_variable_wins_over_file(tmp_path: Path) -> None:
    path = _key_file(tmp_path, "file-key\n")
    assert load_api_key(path, environ={KEY_ENV: f" {KEY} "}, warnings=[]) == KEY


def test_empty_env_variable_falls_back_to_file(tmp_path: Path) -> None:
    assert load_api_key(_key_file(tmp_path), environ={KEY_ENV: "  "}, warnings=[]) == KEY


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644, 0o666])
def test_group_or_world_readable_file_warns_without_the_key(tmp_path: Path, mode: int) -> None:
    warnings: list[str] = []
    assert load_api_key(_key_file(tmp_path, mode=mode), environ={}, warnings=warnings) == KEY
    assert len(warnings) == 1
    assert "chmod 600" in warnings[0] and KEY not in warnings[0]


@pytest.mark.parametrize(
    "text", ["", "\n", "zqword1 zqword2\n", "zqline1\nzqline2\n", "zqtab1\tzqtab2"]
)
def test_malformed_key_file_is_ignored_with_a_warning(tmp_path: Path, text: str) -> None:
    warnings: list[str] = []
    assert load_api_key(_key_file(tmp_path, text), environ={}, warnings=warnings) is None
    assert len(warnings) == 1 and "ignored" in warnings[0]
    for part in text.split():
        assert part not in warnings[0]


def test_malformed_env_key_is_ignored_with_a_warning(tmp_path: Path) -> None:
    warnings: list[str] = []
    assert load_api_key(tmp_path / "none", environ={KEY_ENV: "a b"}, warnings=warnings) is None
    assert len(warnings) == 1 and KEY_ENV in warnings[0]


def test_unreadable_key_file_warns(tmp_path: Path) -> None:
    path = tmp_path / "openalex_key"
    path.mkdir()  # a directory cannot be read as a file
    warnings: list[str] = []
    assert load_api_key(path, environ={}, warnings=warnings) is None
    assert len(warnings) == 1 and "could not read" in warnings[0]


def test_redact_hides_the_key_parameter_and_the_literal_key() -> None:
    text = f"GET https://api.openalex.org/works?filter=x&api_key={KEY}&per-page=5 failed"
    assert KEY not in redact(text)
    assert "api_key=REDACTED&per-page=5" in redact(text)
    assert redact(f"bearer {KEY}", KEY) == "bearer REDACTED"
    assert redact("nothing here") == "nothing here"


def test_client_sends_api_key_on_every_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/authors":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, json={"meta": {"next_cursor": None}, "results": []})

    with make_client(KEY, transport=httpx.MockTransport(handler)) as client:
        collect_labs(client, ("machine learning",), TODAY, warnings=[])
        author_stats(client, ["https://openalex.org/A1"], warnings=[])
    assert [r.url.path for r in seen] == ["/works", "/authors"]
    for request in seen:
        assert request.url.params["api_key"] == KEY
        assert "filter" in request.url.params  # the request's own params are kept


def test_client_without_key_sends_no_api_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"meta": {"next_cursor": None}, "results": []})

    with make_client(transport=httpx.MockTransport(handler)) as client:
        collect_labs(client, ("machine learning",), TODAY, warnings=[])
    assert "api_key" not in seen[0].url.params


def test_max_pages_is_configurable_and_higher_with_a_key() -> None:
    assert MAX_PAGES_WITH_KEY > MAX_PAGES
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"meta": {"next_cursor": f"C{calls}"}, "results": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    collect_labs(client, ("machine learning",), TODAY, warnings=[], max_pages=MAX_PAGES_WITH_KEY)
    assert calls == MAX_PAGES_WITH_KEY


def test_transport_error_messages_never_carry_the_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    warnings: list[str] = []
    with make_client(KEY, transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SourceFailure) as caught:
            collect_labs(client, ("machine learning",), TODAY, warnings=warnings)
        author_stats(client, ["https://openalex.org/A1"], warnings=warnings)
    assert KEY not in str(caught.value)
    assert warnings and not any(KEY in w for w in warnings)


def test_httpx_request_logs_never_carry_the_key(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"meta": {"next_cursor": None}, "results": []})

    caplog.set_level(logging.DEBUG)
    with make_client(KEY, transport=httpx.MockTransport(handler)) as client:
        collect_labs(client, ("machine learning",), TODAY, warnings=[])
    assert any("HTTP Request" in r.getMessage() for r in caplog.records)
    assert not any(KEY in r.getMessage() for r in caplog.records)
    assert KEY not in caplog.text


def test_log_filter_passes_records_without_a_key() -> None:
    record = logging.LogRecord("httpx", logging.INFO, __file__, 1, "plain %s", ("x",), None)
    assert openalex._RedactFilter().filter(record) is True
    assert record.getMessage() == "plain x"


def _chain(exc: BaseException) -> list[BaseException]:
    """``exc`` and everything chained to it (``__cause__`` and ``__context__``)."""
    out: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and current not in out:
        out.append(current)
        current = current.__cause__ or current.__context__
    return out


@pytest.mark.parametrize(
    "answer",
    [
        lambda request: (_ for _ in ()).throw(httpx.ConnectError(f"cannot reach {request.url}")),
        lambda request: httpx.Response(500, text="oops"),
    ],
)
def test_failures_never_chain_the_key_bearing_request(answer: object) -> None:
    transport = httpx.MockTransport(answer)  # type: ignore[arg-type]
    with make_client(KEY, transport=transport) as client:
        with pytest.raises(SourceFailure) as page:
            openalex._fetch_page(client, "machine learning", "*", TODAY)
        with pytest.raises(SourceFailure) as batch:
            openalex._author_batch(client, ["A1"])
    for caught in (page.value, batch.value):
        chain = _chain(caught)
        assert chain == [caught]  # nothing chained: tracebacks cannot print the URL
        assert KEY not in str(caught)
