"""Links and credits in the tracked tree are invented, never copied from a live page.

A shared-document id, a booking link, a mail-filter wrapper or a tracking id still opens the
real document, calendar or site even after every name around it is changed, and a mail-filter
wrapper encodes who received the message. Runs on the tree alone, with no private data (the
fuller name and record checks need the private data and run outside the repository).
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEXT = {".html", ".json", ".ics", ".rss", ".toml", ".py", ".xml", ".md", ".js", ".css", ".txt"}


def _tracked() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True
        ).stdout.split("\n")
    except (OSError, subprocess.CalledProcessError):  # pragma: no cover - not a git checkout
        return sorted(p for p in (ROOT / "tests").rglob("*") if p.suffix in TEXT)
    return sorted(ROOT / f for f in out if f and Path(f).suffix in TEXT)


FILES = [p for p in _tracked() if p.is_file()]
# A shared Google document, drive file, form or calendar booking page: the id must be a
# placeholder (short, or carrying "example").
GOOGLE = re.compile(
    r"https?://(?:docs|drive|calendar)\.google\.com/[^\s\"'<>]*?/(?:d|appointments)/"
    r"([A-Za-z0-9_=-]+)"
)
WRAPPER = re.compile(r"urldefense\.(?:com|proofpoint\.com)|safelinks\.protection\.outlook")
# Site analytics and video channel ids name one real site or channel.
TRACKING = re.compile(r"\b(?:UA-\d{4,}-\d+|G-[A-Z0-9]{8,}|GTM-[A-Z0-9]{6,})\b")
# A campaign or click id in a link (a newsletter's campaign slug, a Mailchimp campaign or
# subscriber id, a HubSpot or Marketo token, an ad click id, a bot check's session key) names
# one real mailing or visit.
CAMPAIGN = re.compile(
    r"[?&](?:utm_(?:campaign|content|term|id)|mc_[ce]id|_hsenc|_hsmi|mkt_tok|gclid|fbclid|gk"
    r"|msclkid|dclid|igshid)=([^&#\s\"'<>\\]+)"
)
# A site's own analytics or ownership key (a search-console verification token, a Segment
# write key, a Constant Contact account id) names one real site's account.
SITE_KEY = re.compile(
    r"(?:google-site-verification\"\s+content=\"|segment(?:Id|WriteKey)[\"']?\s*[:=]\s*[\"']"
    r"|_ctct_m\s*=\s*[\"'])([^\"']+)"
)
# A web-font kit or project id (Font Awesome kit, Adobe Fonts project, Hoefler cloud project)
# is tied to one real site's font account.
FONT_KIT = re.compile(
    r"(?:kit\.fontawesome\.com/|use\.typekit\.net/|cloud\.typography\.com/)"
    r"([\w-]+(?:/[\w-]+)?)(?=\.js|\.css|/css)"
)
CHANNEL = re.compile(r"youtube\.com/(?:channel/|playlist\?list=)([\w-]{12,})")
# A record id in a link: an Airtable base, share, table or view (records: see
# tests/test_fixture_ids_are_synthetic.py), a Luma calendar in a query, or a session or access
# token. Each opens one real form, calendar or visit, so the id must carry "example" (or be all
# zeros).
AIRTABLE = re.compile(r"airtable\.com/[^\s\"'<>]*")
AIRTABLE_ID = re.compile(r"(?<![A-Za-z0-9])(?:app|shr|tbl|rec|viw|pag)[A-Za-z0-9]{6,}")
RECORD = re.compile(
    r"lu\.ma/[^\s\"'<>]*?[?&]id=(cal-[A-Za-z0-9]+)"
    r"|(?i:[;?&](?:jsessionid|phpsessid|sessionid|session_id|sid|access_token|auth_token)=)"
    r"([^&#\s\"'<>\\]+)"
)


def _record_ids(text: str) -> list[str]:
    bad = [
        m.group(0)
        for m in RECORD.finditer(text)
        if not _invented(next(g for g in m.groups() if g is not None))
    ]
    for url in AIRTABLE.findall(text):
        bad += [i for i in AIRTABLE_ID.findall(url) if not _invented(i)]
    return bad


CREDIT = re.compile(
    r"(?:credit=[\"']|photo(?:graph)?(?:\s+credit)?\s*(?:by|:))\s*([^\"'<\n]*)", re.IGNORECASE
)


def _placeholder(token: str) -> bool:
    return len(token) <= 8 or "example" in token.lower()


def _invented(value: str) -> bool:
    return "example" in value.lower() or re.fullmatch(r"0+(?:ex\d*)?", value) is not None


def _invented_kit(value: str) -> bool:
    return all(_invented(part) for part in value.split("/"))


def _real_tracking(token: str) -> bool:
    return "EXAMPLE" not in token and not re.fullmatch(r"UA-0+-\d+", token)


def _real_credit(value: str) -> bool:
    bare = re.sub(r"^(?:photo|image|credit)\s*:\s*", "", value.strip(), flags=re.IGNORECASE)
    return bool(re.match(r"[A-Z][a-z]+", bare)) and not bare.lower().startswith("example")


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_links_and_credits_are_invented(path: Path) -> None:
    if path == Path(__file__).resolve():
        return  # this file names the patterns it looks for
    text = path.read_text(errors="replace")
    bad = [m.group(0) for m in GOOGLE.finditer(text) if not _placeholder(m.group(1))]
    bad += WRAPPER.findall(text)
    bad += [t for t in TRACKING.findall(text) if _real_tracking(t)]
    bad += [m.group(0) for m in CHANNEL.finditer(text) if not _placeholder(m.group(1))]
    bad += _record_ids(text)
    bad += [m.group(0) for m in CAMPAIGN.finditer(text) if not _invented(m.group(1))]
    bad += [m.group(0) for m in SITE_KEY.finditer(text) if not _invented(m.group(1))]
    bad += [m.group(0) for m in FONT_KIT.finditer(text) if not _invented_kit(m.group(1))]
    bad += [m.group(0) for m in CREDIT.finditer(text) if _real_credit(m.group(1))]
    assert bad == [], f"copied links or credits in {path.name}: {bad[:5]}"


@pytest.mark.parametrize(
    ("text", "copied"),
    [
        ("https://docs.google.com/document/d/1Qx7Zr9Vb2Lm4Np6Tt8Wy0Ac3Ed5Gh7Jk/edit", True),
        ("https://docs.google.com/document/d/EXAMPLE-doc-a/edit", False),
        ("https://docs.google.com/forms/d/abc/viewform", False),
        ("https://calendar.google.com/calendar/u/0/appointments/Zq9Xw8Vu7Ts6Rq5Po4Nm3Lk=", True),
        ("https://urldefense.com/v3/__https:/x.org/__;!!abc$", True),
        ("gtag('config', 'G-QZ7RW3KX9P')", True),
        ("gtag('config', 'G-EXAMPLE')", False),
        ("_gaq.push(['_setAccount', 'UA-1234567-1'])", True),
        ("_gaq.push(['_setAccount', 'UA-0000000-1'])", False),
        ("https://www.youtube.com/channel/UCq1w2e3r4t5y6u7i8o9p0", True),
        ("https://www.youtube.com/channel/UCexample-channel-1", False),
        ("https://x.example.org/?mc_cid=4f2a9c71d8", True),
        ("https://x.example.org/?mc_cid=0000ex0001", False),
        ("https://x.example.org/a?utm_source=list&utm_campaign=spring-cohort-launch", True),
        ("https://x.example.org/a?utm_source=list&utm_campaign=example-campaign", False),
        ("https://x.example.org/?utm_source=feed&utm_medium=board", False),
        ("https://x.example.org/?_hsenc=p2ANqtz-8Kq1Zr7", True),
        ("https://x.example.org/?fbclid=IwAR3kq9Zx", True),
        ("//duckduckgo.com/anomaly.js?sv=html&gk=7d3f9a1c5e2b8d4f6a0c3e5b7d9f1a2c&r=use", True),
        ("//duckduckgo.com/anomaly.js?sv=html&gk=000000000000000000000000000000ex", False),
        ('<meta name="google-site-verification" content="Qz7Xw2Lm9Rt4Vb6Np8Kc1Hd3Fg5Js0Ae">', True),
        ('<meta name="google-site-verification" content="EXAMPLE-verification">', False),
        ('segmentId:"Zr8Kq2Lm7Xw4Vb9Np3Tc6Hd1"', True),
        ('segmentId:"EXAMPLEsegment"', False),
        ('var _ctct_m = "7c1e9a4b2d8f6e3a5c0b9d7e1f2a4c6b";', True),
        ('var _ctct_m = "000000000000000000000000000000ex";', False),
        ('<script src="https://kit.fontawesome.com/4b7c2e9a1f.js"></script>', True),
        ('<script src="https://kit.fontawesome.com/0000000000.js"></script>', False),
        ("https://use.typekit.net/qz7xw2l.css", True),
        ("https://use.typekit.net/example.css", False),
        ("https://cloud.typography.com/0000000/7319264/css/fonts.css", True),
        ("https://cloud.typography.com/0000000/0000000/css/fonts.css", False),
        ("https://airtable.com/appQ7xZr2Lm9Vb4Np/shrK3dT8wYq1Hc6Ae", True),
        ("https://airtable.com/appEXAMPLE/shrEXAMPLE", False),
        ("https://airtable.com/appQ7xZr2Lm9Vb4Np/shrEXAMPLE", True),
        ("https://lu.ma/ics/get?entity=calendar&id=cal-Zq8Xw2Lm7Rt4Vb", True),
        ("https://lu.ma/ics/get?entity=calendar&id=cal-EXAMPLE0000001", False),
        ("https://x.example.org/apply;jsessionid=9F2C7A41B8D3E6", True),
        ("https://x.example.org/apply?sid=example-session", False),
        ('credit="Photo: Jane Roe"', True),
        ('credit="Photo: Example"', False),
    ],
)
def test_the_checks_tell_copied_from_invented(text: str, copied: bool) -> None:
    found = (
        [m for m in GOOGLE.finditer(text) if not _placeholder(m.group(1))]
        + WRAPPER.findall(text)
        + [t for t in TRACKING.findall(text) if _real_tracking(t)]
        + [m for m in CHANNEL.finditer(text) if not _placeholder(m.group(1))]
        + _record_ids(text)
        + [m for m in CAMPAIGN.finditer(text) if not _invented(m.group(1))]
        + [m for m in SITE_KEY.finditer(text) if not _invented(m.group(1))]
        + [m for m in FONT_KIT.finditer(text) if not _invented_kit(m.group(1))]
        + [m for m in CREDIT.finditer(text) if _real_credit(m.group(1))]
    )
    assert bool(found) is copied
