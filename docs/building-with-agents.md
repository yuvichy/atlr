# How atlr was built

atlr was built by one person acting as product owner and designer, directing a team of [Claude Code](https://docs.claude.com/en/docs/claude-code) agents that wrote the code, the tests and the reviews. This document describes how that work was organised. The commits, tests and limits it names can be looked up in this repository. Before publication, old versions of the tests, the documents and some source files were replaced by their final text, because they held private data, so many commits show no change. How many tests there are and what they cover is in [results.md](results.md); there are about two lines of test for every line of source.

## Roles

**The human** wrote the goals and acceptance criteria, made every product and design decision, approved anything that touched a third party (which pages may be read in a browser, which may skip robots.txt), and judged the result by using it. Decisions that shaped the product are logged in [DESIGN.md](DESIGN.md) with the alternatives rejected and their cost.

**Implementer agents** each took one feature on its own branch in its own git worktree. They planned the work in small tasks, wrote tests first and committed in small conventional commits.

**Reviewer agents** were separate sessions with no part in the implementation. One kind audited each diff for security and correctness before merge. Another did visual QA of interface changes. The last word was the human's.

## The loop for one feature

1. **Spec.** A short design note: what the feature is for, what it must not do, and how it will be tested. Questions that needed a human answer were batched and asked once.
2. **Worktree.** `git worktree add ../<name> -b feat/<name> dev`. Independent features ran in parallel, each with its own test runs, so no agent waited on another and no two agents edited the same checkout.
3. **Test first.** A failing test, the least code that passes it, then refactoring. New code had to reach 100% line coverage and pass `mypy --strict` and ruff before it could be committed.
4. **Independent security review.** A reviewer agent read the full diff against `dev` and reported findings by severity (the commit history uses labels such as H1, M1–M4 and L1). HIGH findings were fixed before merge; lower ones were fixed or written down as accepted risks with a reason.
5. **Visual QA.** For interface work, a separate agent inspected full-resolution captures at 1280, 1440 and 1920 px for overlap, clipped text, misalignment and inconsistent spacing. The builder of a screen never graded it. The same widths are parametrized in the browser tests (`tests/test_todo_browser.py`), and row density was measured in headless Chromium at 1440×900 and 1920×1080.
6. **Merge.** Branches were merged into `dev` one at a time, and the full suite ran on the result. Long-running branches took `dev` back in before merging, which accounts for many of the merge commits.
7. **Squash.** Each worktree kept its own plans, notes and handoff files for the next session. Some large branches were squashed to one commit when they landed, so those files stay out of the history. The interface redesign and evidence rating, for example, is the single commit `87ab2f4`.

## What review caught

These are defects found by the reviewer agents, by the test suite or by CI, and each has a test now.

**ReDoS in a role-date regex.** `labsite.dated_roles` reads roster lines like "Name, Undergraduate 2018–2021". Its word quantifiers were unbounded (`+` and `*`), so a long hostile line kept it busy for many seconds. Each word is now capped at about 30 characters, blocks are cut at 5,000 characters before any regex runs, and two tests in `tests/test_labsite.py` guard it: one feeds hostile text to the parsers, and one runs every compiled pattern in `labsite` and `labcrawl` on repetitive input. Both check that the time does not run away as the text grows. Commit `d144cb8`.

**A depth cap that `<div/>` walked past.** The first `too_complex` scanned tags with a regex and treated `<div/>` as self-closing. Lexbor, like browsers, ignores the slash on a non-void element and nests it, so a page of nothing else passed the check and took far too long to walk. The check now counts elements and depth on the parsed tree, in one pass that stops at the cap, after a cheap text pre-check. Commit `73edceb`.

**A hard timeout that never fired.** The opt-in browser step closes a stuck window with a wall-clock timer that calls `_thread.interrupt_main`. Under `nohup` or in a background job SIGINT is ignored, and `interrupt_main` then does nothing, so the timer silently failed and backgrounded test runs hung. `HardLimit` now installs Python's default SIGINT handler on the main thread for the life of the block and restores the original afterwards. Commit `c8c1617`.

**A 6to4 address on Python 3.12.16.** Found by CI. On Python 3.12.16, `ipaddress` reports all of `2002::/16` as non-global, and `netguard._public_ip` checked that flag before unwrapping, so a 6to4 address around a public IPv4 was refused. Wrapped addresses are now judged only by the IPv4 inside them. Commit `fb128ea`.

**Prompt injection across a rating batch.** Ratings are requested eight people at a time. Home-page text for thin profiles is written by its owner, and a hostile page in a shared batch could try to set its neighbours' scores. `evidence._chunks` now rates anyone with home-page text alone, and `clean_page_text` strips instruction-like sentences first. An earlier review had accepted the same risk for one-liner batches, in writing, because a one-liner is 80 characters of plain text that is regenerated when the source changes; a rating changes the order of the whole table, so it got the stronger fix. Landed in `87ab2f4`.

Other review fixes in the history include switching off partial-chain TLS trust (review L1), pinning connections against DNS rebinding, a 500-event cap and atomic writes for the calendar feed, Retry-After parsing that cannot crash the link check, bounded output from the materials extractor, and requiring an AI "has undergraduates" verdict to name someone.

## Guardrails that made parallel agents safe

- **Injected world.** `pipeline.Env` and `Paths` carry every external dependency, so any agent could run the whole pipeline against fakes without touching the network or the user's data.
- **Personal data out of the tree.** Everything personal is in `local/`, which is gitignored, and example configs (`*.example.toml`) are committed in its place.
- **One run at a time.** A non-blocking `flock` on `data/run.lock` names its holder, so an agent starting a command while another runs gets a clear refusal.
- **Browser tests that cannot skip silently.** The suite skips Chromium tests when the browser cannot start, which is right on a laptop without it and wrong in CI. The workflow launches Chromium with its sandbox before the tests and fails if it cannot.
- **Shared contracts.** Where Python and JavaScript must agree (the smart-filter matcher), both are tested against one vector file, `tests/fixtures/smart_filter_vectors.json`.

## Limits

- A run fails when line coverage is below 100% (`--cov-fail-under=100` in `pyproject.toml`; CI checks the combined total of its parallel jobs). That says every line ran, not that every branch was taken or every result checked.
- The browser tests take most of CI's time.
- The lab crawl's accuracy was only spot-checked by hand, on real lab sites. There is no benchmark for it in this repository.
