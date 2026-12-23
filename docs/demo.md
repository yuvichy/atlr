# The public demo page

The real page over invented data, as one folder of static files. No name in it is real (`demo/page/*.toml`).

    uv run python scripts/demo_site.py            # writes dist/demo; open its index.html, no server needed
    uv run pytest -q --no-cov tests/test_demo_site.py tests/test_demo_browser.py

To publish it, build into a checkout of the branch `gh-pages`, which holds nothing else:

    git worktree add --orphan -b gh-pages ../atlr-pages      # once; later: git worktree add ../atlr-pages gh-pages
    cp .gitleaks.toml ../atlr-pages/                         # once: the reviewed non-secrets of app.js
    uv run python scripts/demo_site.py ../atlr-pages
    git -C ../atlr-pages add -A && git -C ../atlr-pages commit -m "docs: the demo page" && git -C ../atlr-pages push -u origin gh-pages

Then, once: the repository's Settings › Pages › "Deploy from a branch", `gh-pages`, `/ (root)`. Dates move on by themselves; build again only when the page or its data changed.
