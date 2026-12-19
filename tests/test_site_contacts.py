"""The site payload's derived lab link and search-found marks (atelier.site)."""

from dataclasses import replace
from datetime import UTC, date, datetime

from atelier.models import (
    LAB_FROM_PAGE,
    LAB_FROM_SEARCH,
    Contacts,
    LabProfile,
    OppType,
    make_opportunity,
)
from atelier.site import build_payload, lab_url

TODAY = date(2026, 12, 19)
BASE = make_opportunity(type=OppType.LAB, title="Ada Lovelace", today=TODAY)
PROFILE = LabProfile(
    lab_url="https://profile-lab.example",
    summary=None,
    own_words=None,
    own_words_url=None,
    tags=(),
    undergrad_quote=None,
    undergrad_quote_url=None,
    undergrad_policy="not_mentioned",
    strict_rule_quote=None,
    strict_rule_url=None,
    checked=TODAY,
)


def test_lab_url_precedence() -> None:
    page = Contacts(lab_url="https://page-lab.example", lab_status=LAB_FROM_PAGE)
    search = Contacts(lab_url="https://search-lab.example", lab_status=LAB_FROM_SEARCH)
    assert lab_url(BASE) is None
    assert lab_url(replace(BASE, contacts=page, profile=PROFILE)) == "https://page-lab.example"
    assert lab_url(replace(BASE, contacts=search, profile=PROFILE)) == (
        "https://profile-lab.example"
    )
    assert lab_url(replace(BASE, contacts=search)) == "https://search-lab.example"
    assert lab_url(replace(BASE, contacts=Contacts())) is None


def test_payload_marks_search_found_labs() -> None:
    search = Contacts(lab_url="https://search-lab.example", lab_status=LAB_FROM_SEARCH)
    item = replace(BASE, contacts=search, research_active=True, research_evidence=("x",))
    payload = build_payload(
        [item], coverage=[], failed=[], needs_check=[], warnings=[], now=datetime.now(UTC)
    )
    (got,) = payload["items"]
    assert got["lab_url"] == "https://search-lab.example"
    assert got["link_status"] == {"https://search-lab.example": LAB_FROM_SEARCH}
    assert got["contacts"]["lab_status"] == LAB_FROM_SEARCH
    assert got["research_active"] is True and got["research_evidence"] == ["x"]
