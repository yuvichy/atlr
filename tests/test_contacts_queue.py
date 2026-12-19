"""Bot-walled profile pages and the ``atelier unblock`` queue (collectors.browser)."""

import json
from datetime import date
from pathlib import Path

from atelier.collectors.browser import (
    CONTACTS_SOURCE,
    StoredPage,
    contact_pages,
    load_queue,
    queue_contact_pages,
    registry_urls,
    save_pages,
    stored_contact_pages,
)
from atelier.enrich.contacts import Entry, save_contacts
from atelier.models import Contacts

TODAY = date(2026, 12, 19)
WALLED = "https://medicine.uchicago.edu/faculty/walled"


def write_cache(path: Path) -> None:
    save_contacts(
        path,
        {
            "https://medicine.uchicago.edu/faculty/walled": Entry(
                Contacts(page_url=WALLED, checked=TODAY), blocked=True
            ),
            "https://dept.uchicago.edu/ok": Entry(
                Contacts(page_url="https://dept.uchicago.edu/ok", page_read=True)
            ),
        },
    )


def test_contact_pages_reads_only_blocked_entries(tmp_path: Path) -> None:
    path = tmp_path / "contacts.json"
    assert contact_pages(path) == frozenset()
    write_cache(path)
    assert contact_pages(path) == {WALLED}
    path.write_text("not json")
    assert contact_pages(path) == frozenset()
    path.write_text(json.dumps({"people": {"k": {"blocked": True, "contacts": {"page_url": 3}}}}))
    assert contact_pages(path) == frozenset()


def test_queue_and_allowlist(tmp_path: Path) -> None:
    contacts = tmp_path / "data" / "contacts.json"
    write_cache(contacts)
    queue = tmp_path / "local" / "needs_human.json"
    queue_contact_pages(queue, [], TODAY)
    assert not queue.exists()
    queue_contact_pages(queue, [WALLED, WALLED], TODAY)
    queue_contact_pages(queue, [WALLED], date(2026, 12, 25))  # keeps first_seen
    allowed = registry_urls(tmp_path / "sources.toml", contacts=contacts)
    assert allowed == {WALLED}
    (entry,) = load_queue(queue, allowed)
    assert (entry.url, entry.host, entry.source, entry.priority, entry.first_seen) == (
        WALLED,
        "medicine.uchicago.edu",
        CONTACTS_SOURCE,
        2,
        "2026-12-19",
    )
    assert load_queue(queue, registry_urls(tmp_path / "sources.toml")) == []


def test_stored_contact_pages(tmp_path: Path) -> None:
    pages = tmp_path / "browser-pages.json"
    save_pages(
        pages,
        {
            WALLED: StoredPage(TODAY, "<p>ok</p>"),
            "https://old.example/": StoredPage(date(2026, 1, 1), "<p>old</p>"),
            "https://saved.example/": StoredPage(TODAY, "<p>s</p>", origin="saved"),
        },
    )
    assert stored_contact_pages(pages, TODAY) == {WALLED: "<p>ok</p>"}


def test_paths_agree() -> None:
    from atelier.collectors.browser import CONTACTS_PATH
    from atelier.enrich.contacts import CONTACTS_FILE

    assert CONTACTS_PATH == CONTACTS_FILE


def test_only_https_uchicago_pages_are_queued(tmp_path: Path) -> None:
    contacts = tmp_path / "contacts.json"
    bad = [
        "http://medicine.uchicago.edu/faculty/x",
        "https://evil.example/x",
        "https://localhost:8000/",
        "https://uchicago.edu.evil.example/",
    ]
    save_contacts(
        contacts,
        {u: Entry(Contacts(page_url=u, checked=TODAY), blocked=True) for u in bad},
    )
    assert contact_pages(contacts) == frozenset()
    queue = tmp_path / "needs_human.json"
    queue_contact_pages(queue, bad, TODAY)
    assert not queue.exists()
