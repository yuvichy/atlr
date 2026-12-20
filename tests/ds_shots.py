"""Headless screenshots of every page, light and dark, at 1280 and 1440 (a tool, not a test).

    uv run python tests/ds_shots.py OUT_DIR

Uses the same synthetic site and kits as the To do browser tests, the real local server, and the
clock pinned to Sat 19 Dec 2026, 18:00 in Chicago. Chromium runs headless with its sandbox on.
"""

import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from playwright.sync_api import sync_playwright
from test_todo_page_browser import DUE, KIT, KITS, NOW
from v6_helpers import answer_locally, patch_items, write_v6

from atelier.server import TrackingStore, make_server


def main(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        site = root / "site"
        write_v6(site)
        patch_items(site, lambda items: None)
        kits = root / "local" / "applications"
        kits.mkdir(parents=True)
        for slug, title in KITS.items():
            due = f"- **Due:** {DUE[slug]} (the kit's own words)\n" if slug in DUE else ""
            text = KIT.format(title=title, slug=slug, note=f"{slug[:10]} at midnight", due=due)
            (kits / f"{slug}.md").write_text(text, encoding="utf-8")
        local = root / "local"
        srv = make_server(
            site,
            TrackingStore(local / "tracking.json", backups=local / "backups"),
            port=0,
            kits_dir=kits,
        )
        threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            tabs = ["people", "todo", "deadlines", "starred", "email", "status", "you", "settings"]
            for scheme in ("light", "dark"):
                for width in (1280, 1440):
                    ctx = browser.new_context(
                        viewport={"width": width, "height": 900},
                        color_scheme=scheme,
                        reduced_motion="reduce",
                        timezone_id="America/Chicago",
                    )
                    ctx.route(
                        "**/*",
                        lambda r: (
                            r.continue_()
                            if r.request.url.startswith(("file:", "http://127.0.0.1"))
                            else answer_locally(r)
                        ),
                    )
                    page = ctx.new_page()
                    page.on("pageerror", lambda e: print("PAGE ERROR", e))
                    page.clock.set_fixed_time(NOW)
                    page.goto(url)
                    page.wait_for_selector(".panel:not([hidden])")
                    for tab in tabs:
                        page.evaluate(f"location.hash = '#{tab}'")
                        page.wait_for_timeout(500)
                        page.keyboard.press("ArrowDown")
                        page.keyboard.press("ArrowDown")
                        page.wait_for_timeout(100)
                        page.screenshot(path=str(out_dir / f"{tab}-{scheme}-{width}.png"))
                    ctx.close()
            browser.close()
        srv.shutdown()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
