# Architecture

atlr is a Python package (`src/atelier`), a static web interface (`site/`), a local HTTP server and a small native macOS app (`app/macos/`). The command-line entry points `atlr` and `atelier` are the same program (`atelier.cli:main`). Runtime dependencies are `httpx` for HTTP and `selectolax` (Lexbor) for HTML parsing; everything else is the standard library.

## Layout

| Path                       | Contents                                                                                                                  |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `demo/`                    | Invented demo data in the real formats: a source registry, a catalogue and an acceptance list (`atelier.datadir`).       |
| `fields.toml`              | The fields Research groups labs and people by, and its home organization and partners.                                    |
| `private-data/`            | Gitignored: the user's own `sources.toml`, `opportunities.toml`, `known.toml`, `approvals.toml`, rosters, `labs.toml`, `directory.json` and `reach.jsonl`, a private repository (or `$ATELIER_DATA`). |
| `src/atelier/pipeline.py`  | The full run and the light refresh.                                                                                       |
| `src/atelier/collectors/`  | Fetching and one module per source type.                                                                                  |
| `src/atelier/enrich/`      | Steps that add to records already collected.                                                                              |
| `src/atelier/me/`          | The user's interest areas, ratings and corrections.                                                                       |
| `src/atelier/server.py`    | The loopback server.                                                                                                      |
| `site/`                    | `index.html`, `app.js`, `style.css`, `ds.js`, `smart.js`, `todo.js`, `theme.js`. No framework, no build. |
| `site/when.js`, `starred.js` | The date words and the Starred part every page shares.                                                                    |
| `site/worth.js`            | "show: worth it" on Opportunities: what is under the line, in which words, the verdict you turn round, and the grant for a trip. |
| `site/research*.js`        | The Research page, with `labmarks.js`, `labpanel.js` and `compare.js`; checked by `research_contract.py`.      |
| `site/order.js`            | The user's own order of the labs and headings on Research: how it is kept, and the keys and the mouse that change it.     |
| `site/learned.js`          | The order of labs of equal fit learned from the user's marks: where a lab stands, what New, You and Status say about it.   |
| `app/macos/`               | The Swift app and `build.sh` / `test.sh`.                                                                                 |
| `scripts/*.plist.template` | LaunchAgent templates that `atlr install` fills in.                                                                       |
| `data/` (gitignored)       | Generated state and caches.                                                                                               |
| `local/` (gitignored)      | Everything personal: profile, fit rules, rubric, interest areas, tracking, inbox, uploaded materials, keys.               |

## Dependency injection

`pipeline.Env` carries everything that touches the outside world: the page client, the OpenAlex client, the grant-API client, the AI runner (or `None` for `--no-ai`), today's date, a monotonic clock, `sleep`, a step logger, the link-check client and the optional browser step. `pipeline.Paths` carries every file location. Tests build both from fakes, so the full pipeline, including retries, rate limits and failures, runs without the network. `atlr run --dry-run` does the same from the command line.

## The full run

`atlr run` executes the steps in `pipeline.FULL_STEPS` in order. Every collector and enrichment step runs inside `_guard`: an exception, including one raised while parsing untrusted model output, becomes a `SourceFailure` with a name and a warning, and the run continues.

1. **Collect.**
   - `collectors/browser.py`: the opt-in headless Chrome step for `fetch = "browser"` sources (see below).
   - `collectors/faculty.py`: every directory in `sources.toml`, read with a `selector_hint` of the form `card :: name :: link`, or the `cqe_json` adapter for the Chicago Quantum Exchange feed. Paginated directories are followed past their listed pages while the last page is as full as the first, up to a cap.
   - `enrich/facts.py`: dated works and citations for last run's people, before the sweep below can use up OpenAlex's free day.
   - `collectors/openalex.py`: UChicago-affiliated authors with recent works on the profile's topics. Works are paged and grouped by author locally, because `group_by=authorships.author.id` counts every co-author of a matching work and returns no titles. Author stats come from `/authors` in batches of 50 ids.
   - Link publications to directory people, then contacts for people found only through OpenAlex.
   - `collectors/public.py`: program, funding and event pages with a `selector_hint`.
   - `collectors/inbox.py`: listserv messages saved as `.eml` or `.txt` in `local/inbox/`. A message is marked seen by the SHA-256 of its normalized text only after extraction succeeds.
   - AI extraction for pages with no `selector_hint`, then AI discovery. Every extracted deadline is checked against page text with `verify.py`; one that cannot be found is shown as unconfirmed.
   - `catalogue.py`: `opportunities.toml`, each value checked. A wrong one leaves out only its entry, which stays as the last run knew it; a file that is no TOML is replaced by the last good one (`data/opportunities.good.toml`). Either is a problem: the run saves everything else and exits 1, and `atlr health`, the sidebar and the first line of Status name it. A few official pages are re-read per run and changes are flagged. A wrong value in `local/grants.toml` (`trip_grants.py`) is a problem in the same way and leaves out only its grant.
   - `collectors/aisafety.py`: AISafety.com feeds, switched on from the catalogue.
2. **Merge.** `normalize.merge_duplicates` (same id, canonical URL, or a long title on one site), `dedupe.fold_into_catalogue`, `dedupe.fold_cycles` and `program_dedupe.fold_programs`; `people_dedupe.dedupe_people` for people. See [rating.md](rating.md#dedupe).
3. **Faculty check.** `faculty_check.check_people` shows a person found only through OpenAlex when their name is on an official UChicago people page, or when OpenAlex's last known institution is UChicago and they clear minimum counts of UChicago works and h-index. Others go to `data/openalex_unmatched.json`.
4. **Program pages.** `follow_program_pages` reads each program's own page for a missing deadline and eligibility tags.
5. **Rank and profile.** `rank.py` scores topical fit by whole-word matching (it never uses pay, class year, citizenship or deadline). `collectors/profiles.py` builds deep profiles with the model, keeping each quote only if it appears on a page atlr fetched from the person's faculty host, lab host or `uchicago.edu`.
6. **Enrich.** One-liners (`enrich/one_liner.py`), OpenAlex author stats, NSF and NIH grants (`enrich/grants.py`), connections (`enrich/connections.py`: similar professors by Jaccard over fields and tags, UChicago co-authors, talks naming the person, funding routes), digest, prestige (`enrich/prestige.py`), contacts and research activity (`enrich/contacts.py`, `researchers.py`), and the thin-profile lookup (`enrich/thin.py`, 60 people per refresh).
7. **Carry over.** Items from sources that failed or were skipped this run are kept from the previous state, so an outage never empties the table.
8. **Placeholders, rank, status.** `apply_placeholders` clears any made-up date, so an item with no real or unconfirmed deadline stays undated instead of sorting among real ones. Items are re-ranked with enrichment and statuses are computed.
9. **Link check.** `links.py` re-checks each shown link after 7 days (1 day for unknown results), within 300 links and 600 seconds per run, 2 seconds between requests to one host, HEAD before GET, at most 5 hops, and never before a server's `Retry-After`.
10. **Save and write.** State, profiles and `data/last_run.json` are written atomically; `site.py` writes `site/data.json` and `site/data.js` (the second exists because a page opened from `file://` cannot `fetch`). Control and format characters are stripped from every displayed string here, so bidi overrides and zero-width characters never reach the page.

A full run only advances the full-run date when at least one faculty directory was read, so a run with no network leaves the next full run due.

## The light refresh

`pipeline.LIGHT_STEPS`: re-check program pages, read the sources no run has read yet (at most 15 a day, untried ones first; `last_run.json` keeps what was read and tried), read the catalogue, talks and events, update deadlines, look up recent work and grants, clear placeholders, rank, status, link check, save, write. It asks OpenAlex only about saved people who are due (300 a day, the ones you marked first), and reads the two grant lists every two weeks. Of the directories it reads only the new ones, and it asks a model only about a new page that no rule reads. After it, as after a full run, `cmd_run` has new programs rated and, when that is on, the order of labs learned from your marks.

After either refresh has written the site and let go of the run lock, `atlr run` rates the new and changed programs and asks for their facts, while `[worth] on = true` (`cli._rate_new_programs`; see [rating.md](rating.md#facts-about-programs-in-the-same-call)). `--no-ai` skips it, and a failure there never fails the refresh.

## Steps run on their own

| Command            | Module                  | What it does                                                                                               |
| ------------------ | ----------------------- | ---------------------------------------------------------------------------------------------------------- |
| `atlr labcrawl`    | `enrich/labcrawl.py`    | Reads lab websites for undergraduate status, members and accuracy flags. 8 workers, 30-day re-read.        |
| `atlr directory`   | `directory_import.py`   | `import FOLDER` folds a survey of every department into the private directory. No page is fetched.         |
| `atlr confirm`     | `confirm.py`            | Re-reads program pages for deadlines and eligibility, with a 60-second limit per AI call.                  |
| `atlr contacts`    | `enrich/contacts.py`    | Reads profile pages for emails and lab links. An address counts only when its local part matches the name. |
| `atlr facts`       | `enrich/facts.py`       | Dated recent work, citations, grants. Marked people first, then best rated. Each fact keeps its day.       |
| `atlr export`      | `export.py`             | The facts for another project, CSV or JSON, from a list of columns. No rating, star or note. `--view`.     |
| `atlr one-liners`  | `enrich/one_liner.py`   | Fills missing "what they work on" lines, saving as it goes.                                                |
| `atlr me evidence` | `me/evidence.py`        | The 1–5 evidence rating. See [rating.md](rating.md).                                                       |
| `atlr me rate`     | `me/rate.py`            | The 0–3 rating of people and opportunities, with optional two-model calibration (`--model auto`).          |
| `atlr me facts`    | `program_facts.py`      | Loads files of judged facts about programs; `--schema` prints their format.                                 |
| `atlr me thin`     | `enrich/thin.py`        | OpenAlex and home-page text for people with no profile summary.                                            |
| `atlr unblock`     | `collectors/browser.py` | One Chrome window for the pages queued in `local/needs_human.json`.                                        |
| `atlr ingest`      | `collectors/saved.py`   | Uses pages the user saved from Chrome (`.mhtml` or `.html`) for browser sources, for 14 days.              |
| `atlr check`       | `check.py`              | Fails if any `known.toml` entry is missing from the state.                                                 |
| `atlr health`      | `refresh_health.py`     | Reports how the last scheduled run ended. A run still "current" after 6 hours counts as interrupted.       |
| `atlr calendar`    | `calendar_feed.py`      | Writes the RFC 5545 deadline feed that `atlr serve` also answers at `/calendar.ics`.                       |

Commands that write state take an exclusive, non-blocking `flock` on `data/run.lock` (`pipeline.run_lock`). The lock file names its holder, so a blocked command can say what it is waiting for, and a crashed process never leaves a stale lock.

## Browser step

Pages behind a JavaScript challenge or a login are listed with `fetch = "browser"` and `automation = "manual"`, so the HTTP collectors never request them. With the browser step on (`local/browser.toml` or `--browser`), they are rendered in Chrome's new headless mode on a persistent profile. A non-interactive challenge gets a 15-second passive wait; nothing is clicked. A page still walled is served from a copy saved by `atlr unblock` or `atlr ingest`, else a Wayback Machine snapshot at most 548 days old, parsed as of the snapshot's date and shown as unconfirmed. What remains is queued in `local/needs_human.json` for a human. robots.txt is honoured here too, except on sources with `robots_override = true`, which the code accepts only for an approved list in `public.APPROVED_OVERRIDE_DIGESTS`.

## Data model

`models.py` defines frozen dataclasses. The central one is `Opportunity`, used for people and programs alike, with `type` one of `OppType` (`lab`, `position`, `funding`, `event`). Around it:

- `LabProfile`: the model-built profile. Summary, `own_words` and its URL, tags, `undergrad_quote` and URL, `undergrad_policy`, a strict-rule quote, title and awards as `Quote(text, url)`, the one-liner and its cache key.
- `LabCrawl`: the lab-site crawl result. `status`, `signal`, `evidence` and `source_url`, counts of current and former undergraduates and members, pages read, flags (dead link, site never names the person, moved, topic mismatch), `by` (`code` or `ai`) and `lab_check`.
- `Enrichment`: title, h-index, citations, `Grant` records, awards, similar people, collaborators, talks, funding routes, prestige and its parts.
- `Contacts`: email and the page it came from, lab URL and how it was found (`lab_status`), title, research-text flag.
- `PageReading` and `Fact`: what `confirm` read from a program page, each with its quote and whether code or the model read it.
- `DeadlineClaim`: every date any source claimed, with its kind, quote, URL and source.

IDs are stable across runs. A merged person keeps the ID it had last run; folded program copies list their IDs in `merged_ids`, and renamed items keep up to 16 `former_ids`, so stars, notes and statuses follow the record.

### Marks under old ids

A refresh can give an item another id while no page is open. The page moves the marks when it next opens (`followFormerIds` and `combineRecords` in `site/app.js`); until then the calendar and the reminders read them where they are (`marks.py`). Both follow these rules, and `tests/fixtures/mark_cases.json` is one table of cases that each is tested against.

- An item's marks are the record under its own id, then those under its `former_ids`, then those under its `merged_ids`, each in the order listed. They are combined into one; no record hides another.
- An id that is an item's own now is never taken from it. An old id that two items list goes to the first.
- Star, done and not doing: where two records both say when, the later word counts, also one that took it back; else any record that has it. Not doing on a merged copy never counts: a dismissed copy must not hide the program.
- Of a star and a dismissal the newer one counts, where both say when, also in one record.
- Application stage, target date and follow-up are the current id's if it has them, else the first older one's. So are the dates of each status. Notes are joined.
- The higher outreach status wins (your own statuses are above the built-in ones). Your rating is the current id's if it has one; of two words on whether a program is worth it, the later.
- The marks on a program's grant (`grant:<id>`) move with it, by the same rules. On a merged copy "not doing" counts there: it is one trip.
- A record remembers the merged copies it came from (`moved_from`). If one is listed on its own again, it gets the marks back and the program keeps them too; after several merges in a row each has what the later ones say. The page folds two rows of one person by itself, which only it knows, so `marks.py` never does this for people.

## State files

| File                                                  | Written by               | Notes                                                                            |
| ----------------------------------------------------- | ------------------------ | -------------------------------------------------------------------------------- |
| `data/state.json`                                     | every run                | Versioned (`STATE_VERSION`). A corrupt file is moved aside before anything else. |
| `data/profiles.json`                                  | profile step             | Deep profiles, keyed and cached.                                                 |
| `data/labcrawl.json`                                  | `labcrawl`               | One `LabCrawl` per lab URL.                                                      |
| `data/labs.json`                                      | every build              | The labs of the last build, so a renamed lab keeps its marks.                    |
| `data/readings.json`                                  | `confirm`                | Applied when the site is written; the saved state is never changed.              |
| `data/links.json`                                     | link check               | Results and next-check dates.                                                    |
| `data/people_dedupe.json`, `data/program_dedupe.json` | merge step               | Every fold and every unresolved pair, for review by hand.                        |
| `data/last_run.json`                                  | every run                | Coverage, failures, the check-by-hand list and warnings.                         |
| `local/tracking.json`                                 | the server               | Stars, statuses, notes, entries, lenses, own order. Rotating backups.            |
| `local/*.last-good.json`                              | the server               | The last good copy of the marks and of the programs (see Reminders).             |
| `local/reminders.json`                                | the server               | How often the summary comes, whether atlr starts with the Mac, whether macOS lets it announce anything. |
| `private-data/labs.toml`                               | you, by hand             | Who leads which lab, checked by hand; beats every collected link. Only read.     |
| `private-data/directory.json`                          | `directory import`       | Every lab and person of the university, with sources; `directory-fixes.toml` corrects it. |
| `private-data/short-lines.json`                        | written outside atlr     | Optional: what a lab works on in at most 60 characters, by lab id. Read by every build of the site; no import needed. |
| `local/me/ratings.json`                               | `me rate`, `me evidence`, `me facts` | Ratings keyed by a hash of the inputs, and the facts of programs.     |
| `local/me/asked-today.json`                           | `run`                    | How many programs the refreshes of the day asked a model about (at most 200).    |
| `local/me/learned.json`                               | `run`                    | The order learned from the user's marks, the one before it, and the last test.   |

All JSON is written through `state.atomic_write_json`: a temporary file from `mkstemp` (mode 600), `fsync`, then rename.

An event's id has its date in it. When a refresh finds an event moved (one of that name was ahead, and exactly one of that name is on the same page now; "RESCHEDULED:" is no part of a name), `state.follow_moved` makes the old id a former one, so the marks go along. An event the user marked stays until its date when no source lists it any more (`state.keep_marked`), so it is still known when it comes back.

## Reminders

`reminders.py` says what is due; the page's rules, once in Python. The calendar below and the notifications of the Mac app both read its list (`things`), so they cannot differ. Each function names the one of `site/app.js` it follows, and `tests/test_reminders_browser.py` holds the page and the list against each other on the same programs, kits and marks.

**Yours, with a notice of its own** (`own`): applications (chosen in `recommend.toml`, begun, or with a kit), starred programs, and whatever the user gave a date: a program, an entry, also one whose program left the list. Never what is submitted, done or not doing. Submitted is any stage past "working": the user's, the data's, a status of their own, or a ticked kit.

**The grant for a trip to one of them** ([rating.md](rating.md#a-grant-for-a-trip-that-is-not-paid-srcateliertrip_grantspy)) is a thing of its own beside the program: "Grant for <program>", "apply by Jan 9, up to $275", with the mark `grant:<program id>`. It ends with its own tick, or when the program is marked not doing or dismissed; not when the program is done or submitted, as most grants ask for the acceptance. One with no real day to apply by is on To do without a date and is never announced. The summary leaves grants out.

**Which date:** the earlier one that is still ahead of the program's and the user's own. The program's is that of the next round still open, and the earlier of what its page and its kit say (`kit_links.py` finds the kit; one that is more than a day off is for another round). A stated moment counts, not the day.

**The one summary** (`closing`): what else closes within the week and the page lists while "worth it" is on. One line, at 9:00, when something in it is new. `local/reminders.json` holds how often (daily, weekly, off), whether atlr starts with the Mac (both from the Settings page), and what macOS last allowed the app.

The app asks `GET /api/reminders` every 15 minutes, in the minute before it speaks, after every wake, and at once when the page inside it saves a mark. The answer has every date of a thing: the user's, the program's and its later rounds. The app only decides when to speak (`app/macos/Logic.swift`; `tests/test_notices.py` plays whole weeks through these rules):

- 7 days before, 2 days before and on the last morning that leaves 3 hours, at 9:00. The dates of one thing follow each other; one that closes in the night after a date of the user's still has its last morning. A missed step comes at once when it was this morning's, or when atlr first hears of it and the deadline is within 24 hours; else the next morning. Of several missed ones only the latest.
- Nothing from 22:00 to 8:00, but for what the user typed in and is due within 12 hours: that comes at once, once. And what was missed and closes before the next morning: that comes at once too, unless the user marked it within the last hour (`Heard`: it is new to an app that was listening).
- Never more than three at one moment; the rest of them are one more, which says how many are over by then ("1 more due soon, 4 were due"). So a first start or a lost log floods nobody.
- macOS is given the notices of the next 30 days (`UNCalendarNotificationTrigger`; the nearest 60, as it keeps 64), so they come while the app is closed. Each check gives what changed and takes back what is finished. The cost: with the app closed, something finished in the browser is still announced.
- A notice counts as said when it stands in Notification Center, was clicked, or macOS no longer has it and the app was running at that moment. A Mac that is off at 9:00 drops it, so then it is said at the next chance: "due today", or "was due yesterday". Once too often is better than never.
- What was said is in `notified.json`, by program and date, and counts under every id the program had. A refused notice is tried again. A new date is announced anew.
- Nothing waits for the answer to the permission question. A change in System Settings is seen within a minute. While nothing gets through, the menu-bar menu, Status and To do say so.
- A server that does not answer, or that was started before an update and does not know the address, is a line in the menu; after a day one notice says so.
- atlr starts with the Mac: the app writes `~/Library/LaunchAgents/com.atelier.app.plist`, which opens it in the menu bar at login. Settings › Reminders switches it off; `atlr uninstall` removes it.
- One copy: `build.sh` builds a folder that is no app yet and moves it to `~/Applications`; it names other copies that macOS could open instead. Of two running ones the installed one stays (else the first), shows its window, and the other is gone (`copyThatStays`). macOS does not reopen atlr after a restart (`disableRelaunchOnLogin`), as the login job opens it without a window.
- Status and To do say when the login job opens an app that is not there any more.

**Damaged files.** The server keeps `tracking.last-good.json` and `programs.last-good.json` beside the marks. A tracking file that cannot be read is moved aside and the copy takes its place; for a `data.json` that cannot be read the copy stands in until the next refresh. Both are said on Status, on To do and in the app's menu.

### On a real Mac

No test can see what macOS does with a notice. After a change to `Notifier.swift` or the build, ten minutes with the installed copy (always by its path: `open -a atlr` may take another one). Each start: quit atlr, then

```sh
open -a ~/Applications/atlr.app --args --test-notices
```

"Test 1 of 2" comes at once and "Test 2 of 2" two minutes later. What counts as said: `plutil -extract sent json -o - ~/Library/Application\ Support/atlr/notified.json`.

1. Quit atlr after the first. The second comes while atlr is closed.
2. `open -a ~/Applications/atlr.app` again: within a minute both stand in the list above (`test|<day>|<moment>-1` and `-2`), and neither comes again.
3. Start it again and close the lid at once, for three minutes. The second comes when the lid opens, once.
4. Start it again and shut the Mac down at once, for three minutes. After the start the second comes as "macOS did not say this one": that is how a deadline is caught up that the Mac was off for.
5. Log out and in, with "Reopen windows" ticked: atlr stands in the menu bar, once, and no window opens.
6. `open -n -a ~/Applications/atlr.app`: the window of the running atlr comes to the front, and there is still one icon in the menu bar.

## Calendar

`calendar_feed.events` takes the user's own things from the list above and the red recommendations. A date the user set is an event of its own beside the program's, and so is the last day to apply for the grant that could pay the trip to one of theirs ([rating.md](rating.md#a-grant-for-a-trip-that-is-not-paid-srcateliertrip_grantspy)). Only what is the user's own and not submitted has alarms, at 9:00 where the Mac is: a week before, the day before, and on the last morning. Two things render them: the .ics feed (`/calendar.ics`, `atelier calendar --write`) for Apple Calendar, and a Google Calendar change set. atlr cannot call Google; an assistant with a Google Calendar connector does.

1. `atelier calendar --gcal-plan` prints `{"calendar": "atlr", "create": [], "update": [], "delete": []}`. Each event has a stable key, `atlr-` plus a hash of the item id and kind (not the date, so a moved deadline updates), stored in the Google event's `extendedProperties.private.atlrKey`, and a content hash. The plan is the feed against the ledger `local/gcal-sync.json` (key to Google event id and last-pushed hash). Event bodies carry what the .ics carries: title, apply link, stage, the same reminders.
2. The assistant applies the plan with the connector (creates, updates by `google_event_id`, deletes).
3. It writes `applied.json`, `{"applied": [{"key", "google_event_id", "hash"}], "deleted": ["key"]}`, and runs `atelier calendar --gcal-record applied.json`, which updates the ledger atomically. A re-plan is then empty until something changes.

Follow-ups of people the user has emailed are in both, as events of their own.

## Autopilot

`atlr install` writes two LaunchAgents from `scripts/*.plist.template`, with absolute paths for `uv`, the repository and `claude` (launchd gives jobs a minimal `PATH`), all values XML-escaped:

- `com.atelier.serve` runs `atlr serve` at login and keeps it alive.
- `com.atelier.refresh` runs `atlr run --no-open --if-due` daily at a set time: a full run when 14 days have passed (`FULL_INTERVAL_DAYS`), otherwise a light refresh.

Each agent is reloaded with `launchctl bootout` then `bootstrap` in the `gui/<uid>` domain. `refresh_health.py` records each run's start, current step and outcome in `local/refresh-status.json`, which the sidebar shows as a health line. `atlr uninstall` removes only files that carry atlr's label or a loopback URL.

## The server and the page

`atlr serve` binds `127.0.0.1:8765` and serves an allowlist of site files plus a small API: `/api/state` (tracking, with ETag and `If-Match`), `/api/status`, `/api/inbox` (screenshot uploads), `/api/kit` and `/api/kits`, `/api/reminders` (what the Mac app announces), `/api/me` (materials, suggestions, ratings; `/api/me/learned`: what was learned from the marks, in words), `/api/expand` (smart-filter expansion), `/api/expand-search` (search by meaning) and `/calendar.ics`. The security rules for each route are in [security.md](security.md#the-local-server).

The page detects whether it was loaded from the server or from disk. From the server it keeps tracking in `local/tracking.json`; from disk it uses browser storage. When two tabs, or `localhost` and `127.0.0.1`, both save, the second `PUT` gets a 412 with the current ETag, and the page re-reads, merges and saves again.

The tracking state also holds `order`, the user's own order of the labs and headings: `{list: {id: {after: [id, …], at}}}`, checked by `check` in `site/order.js` and `_order` in `server.py`. A save without `order` comes from a window that has none or was loaded before the field existed, so the server keeps the stored one; taking it back is an empty object. The pipeline and both exports read only the marks.

`learned`, kept the same way, is what the user says about the order learned from their marks: `{"run:<id>": {at}}` for one taken back, `{"said:<id>": {at, was, text}}` for a statement in their words, or deleted (`text` is empty). Only the page writes it; `me/learn.py` reads it (`check` in `site/learned.js`, `_learned` in `server.py`).

Smart filters and search by meaning share one index format (`search_index.py`), and the JavaScript matcher must agree with the Python reference on every vector in `tests/fixtures/smart_filter_vectors.json`. The format is specified in [smart-filters-api.md](smart-filters-api.md).
