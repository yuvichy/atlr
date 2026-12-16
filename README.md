# atlr

A Mac app that finds research at a university. It crawls faculty, grant and program sources (150+ in the private setup), matches people across OpenAlex, NSF and NIH, and ranks every lab against your interests with an LLM that has to cite its evidence.

[Try the demo](https://yuvichy.github.io/atlr/): the same page over invented data, on a laptop or a phone.

<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/images/atlr-still-dark.webp">
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/atlr-still-light.webp">
  <source media="(-webkit-video-playable-inline) and (prefers-color-scheme: dark)" srcset="docs/images/atlr-film-safari-dark.webp">
  <source media="(-webkit-video-playable-inline)" srcset="docs/images/atlr-film-safari-light.webp">
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/atlr-film-dark.webp">
  <img src="docs/images/atlr-film-light.webp" width="100%" alt="A film of the Mac app, 20 seconds, with invented data. A lab opens to show its people and details. A search for robots finds eight labs, and three of them are compared side by side. In the list of programs by deadline one is starred. A to-do is ticked off, an application opens and one of its questions is copied. At the end the search jumps to a lab by name.">
</picture>

## What it does

- Every lab with its people, recent work, undergraduate openings and how to join, each linked to its source
- A fit from 1 to 5 for each, with one sentence why
- Programs, grants and talks by deadline, in your time zone, and one switch that hides what isn't worth your time
- The grant that could pay toward a trip when the program doesn't
- One key copies an application's questions and limits, laid out to paste into a document
- `⌘K` finds a lab by any name it goes by

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/atlr-opportunities-dark.webp">
  <img src="docs/images/atlr-opportunities-light.webp" width="100%" alt="Programs by deadline in the Mac app, with the time left, how open each is, who pays the trip and a copy of its questions, all with invented data.">
</picture>

## Using it

Research lists labs and the people in them, Opportunities lists programs by deadline, and To do collects the programs you star and the emails you owe. All of it works from the keyboard, `⌘Z` undoes, and `?` shows every shortcut. The [guide](docs/guide.md) covers each page.

## Under the hood

- **Evidence-gated ratings.** Model replies are strict JSON, rejected unless the reason uses words specific to that person's own record. Deadlines and openings count as confirmed only with a verbatim quote found on the page.
- **Defensive crawler.** `robots.txt` on every redirect hop, DNS resolved once and pinned to a public IP against SSRF and rebinding, hard limits on size, nesting and regex input, no file or shell tools for any model call, and no web access for those that are handed pages or mail.
- **Entity resolution.** People merge on email, page, author ID or paper, never on a name alone. IDs survive merges, so stars and notes do too.
- **Fault-isolated pipeline.** 33 steps that fail alone and keep their last good data. Network, model and clock are injected, so the tests run all of it against fakes.
- **Reminders with the app closed.** One list of deadlines feeds the calendar and the app. macOS holds the notices of the next 30 days, and one missed while the Mac was off comes at the next chance.
- **Small stack.** Two Python dependencies, plain JavaScript with no framework or bundler, a native Swift shell.
- **11,000+ tests** at 100% line coverage, `mypy --strict`, layouts checked at three widths in light and dark.

## Run it

macOS, Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/yuvichy/atlr.git && cd atlr
uv sync
uv run atlr run --no-ai   # demo sources and public feeds, about 5 minutes; opens the page
uv run atlr serve         # http://127.0.0.1:8765
```

The repository holds the code and invented demo data; the real data is private. The code is here to read and try, [all rights reserved](LICENSE).

[Architecture](docs/architecture.md) · [Security](docs/security.md) · [Ranking and matching](docs/rating.md) · [Design](docs/DESIGN.md) · [Results](docs/results.md) · [How it was built](docs/building-with-agents.md) · [Contributing](CONTRIBUTING.md)
