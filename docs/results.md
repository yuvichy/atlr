# Results

What atlr covers with its private data, what it still missed, how fast it is and how it is tested. The data is not in this repository, so the first two parts cannot be checked from here. The numbers are counts from December 2026, for one large university.

## What it covers

| | |
| --- | --- |
| Labs, centers and projects | 2,085, of which 952 are labs |
| Open programs, grants and events judged | 2,603 |
| Sources set up | 152: 103 faculty lists, 25 program pages, 17 funding pages, 7 event pages |

## What it still missed

**Blind searches.** Searches a student would type were made on the web without looking at atlr, and every find was then looked up in it.

| Round | Finds | Already there | There with a wrong detail | Missing |
| --- | --- | --- | --- | --- |
| 1: labs, programs, campus, paid trips | 107 | 84 | 7 | 16 (15%) |
| 2: aimed at the areas that looked weakest | 88 | 49 | 4 | 35 (40%) |

- Labs were the strongest part (2 of 27 missing). The weakest was where art meets technology (12 of 20), then small pages inside the university (13 of 29).
- A few of the 35 are the same find twice, or a page that only lists others.
- Most of what was missing and worth having was added, so these searches cannot be used as a test again.

**A held-out sample.** 150 research leaders were drawn from public grant and paper records, and 72 of them have a lab. atlr had 69 of those 72 (96%), but linked the lab's own site for only 51 (71%). That flatters it: 41 of the 72 came from a grant database that atlr reads too. Of the 90 leaders drawn from the other records, lab or not, it had 76 (84%). The lab directory was imported after this, and the sample has not been drawn again since.

**What neither test can see:** a lab with no web page, grant or recent paper.

## Speed

Measured in headless Chromium, all but the last on a private copy of the real list, which had 2,088 entries that day.

| | |
| --- | --- |
| A key typed in the jump box | about 4 ms |
| Moving a lab by one place | 17 ms |
| Undo, which draws the page again | 234 ms |
| Drawing one list of 5,000 rows | 0.3 s |
| The public demo, first list on a laptop | 0.2 s |

How each was measured is in [DESIGN.md](DESIGN.md).

## Tests

11,987 tests, 2,445 of them in headless Chromium, cover every line of the Python code; a run below 100% fails. Types are checked with `mypy --strict`. The tests use invented data only, and the network, the models and the clock are replaced by fakes, so a run needs no account and no connection.
