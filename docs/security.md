# Security

atlr reads thousands of pages it did not choose, follows links found on them, sends their text to a language model, and renders the results in a browser next to the user's private notes. This document lists what it defends against, how, and which tests hold each defence in place.

## Threat model

**Assets.** The user's machine and local network; the private files under `local/` (interest rubric, tracking, uploaded materials, API keys); the integrity of what the table shows; the goodwill of the sites atlr reads.

**Adversaries.**

1. A hostile or compromised web page anywhere in the crawl: a lab site, a listing, a redirect target, a DNS server.
2. Text on such a page, or in a mail in the inbox, aimed at the model (prompt injection).
3. Another website open in the user's browser, trying to reach the local server.
4. Pathological input that is not malicious but breaks naive parsers: huge pages, deep nesting, repetitive text, broken certificate chains.

**Out of scope.** A local attacker with the user's privileges; a compromised `claude` CLI or Python toolchain; Anthropic's handling of prompts sent through the user's own account.

## Network guard (`src/atelier/netguard.py`)

Every URL taken from a page or feed passes two checks.

`public_url` is static. It refuses:

- schemes other than `http` and `https` (`https` only where a caller asks);
- any userinfo (`user:pass@host`) and any explicit port, unless the caller allows ports;
- local names: anything ending in `localhost`, `local`, `internal`, `lan`, `home` or `arpa`;
- IP literals outside the public internet, and short numeric forms such as `127.1` or `0x7f.1`, which resolvers still accept.

`PinnedBackend` closes the DNS-rebinding gap. A check-then-connect guard resolves the name twice, and a hostile DNS server can answer with a public address for the check and `127.0.0.1` for the connection. `PinnedBackend` is the `httpcore` network backend of every client (`pinned_transport`). It resolves the name once at connect time, with a 5-second limit, refuses unless every returned address is public, and connects to that vetted IP. The Host header, SNI and certificate check still use the original name. A name that does not resolve, or whose lookup times out, is refused.

`_public_ip` decides what is public. IPv4-compatible `::/96` and local-use NAT64 `64:ff9b:1::/48` are refused. An address that wraps an IPv4 address (NAT64 `64:ff9b::/96`, 6to4 `2002::/16`) is judged by the IPv4 inside it, because that is what the gateway or relay connects to. Multicast is refused.

6to4 addresses are unwrapped before that flag is checked: on Python 3.12.16, `ipaddress` reports all of `2002::/16` as non-global, also around a public IPv4 address.

## TLS (`src/atelier/tls.py`)

Verification stays on (`CERT_REQUIRED`, hostname checks) for every request. Some university servers send an incomplete chain; browsers repair this through the certificate's AIA URL and OpenSSL does not. `certs/intermediates.pem` supplies the missing intermediates on top of certifi's roots, and each one still has to chain to a certifi root. Partial-chain trust is off. This was chosen over the macOS system store because it adds no dependency, behaves the same in CI, and trusts exactly one auditable file.

## Polite crawling (`src/atelier/collectors/fetch.py`)

- robots.txt is enforced by an in-house matcher (`_Robots`): `*` and `$` wildcards, longest match wins, Allow wins ties, and a group for atlr's own token overrides `*`. Only Allow/Disallow lines end a group, so `User-agent` lines that follow a `Crawl-delay` line still share its group (RFC 9309).
- Redirects are followed by hand, at most 5, with the robots check and the address guard on every hop, including hops to other hosts. A redirect with no `Location` is a source failure.
- A missing robots.txt (4xx other than 429) allows everything. An unreachable robots.txt, a 429 or a 5xx disallows everything for that host, but a transient failure (timeout, connection error, 429, 5xx) is first retried once after a short backoff (`Retry-After` honoured, capped at 30 s and at the time left in the per-lab fetch budget; none left means no retry), the reason is logged, and such a denial is re-checked after 10 minutes so a long run recovers. `Crawl-delay` is honoured per host as the larger of atlr's delay and the host's value, capped at 10 s (a 30 s delay across hundreds of pages would stall the run).
- Requests to one host are spaced (`DEFAULT_DELAY` is 1 second; the link checker uses 2). The lab crawl reads one page at a time per host.
- The User-Agent is `research-atelier/0.1`, with no email or name.
- Skipping robots.txt is possible only for browser sources marked `robots_override = true`, and the code refuses the flag on any source not in `public.APPROVED_OVERRIDE_DIGESTS`.

## Bounded parsing and ReDoS

Every limit is a constant next to the code it bounds.

| Limit                          | Where                               | Value        |
| ------------------------------ | ----------------------------------- | ------------ |
| Decoded response body          | `fetch.MAX_BYTES`                   | 5 MB         |
| Lab page parsed                | `labsite.MAX_HTML`                  | first 1 MB   |
| Elements per lab page          | `labsite.MAX_TAGS`                  | 20,000       |
| Nesting depth                  | `labsite.MAX_DEPTH`                 | 300          |
| Text block handed to any regex | `labsite.BLOCK_MAX`                 | 5,000 chars  |
| Pages per lab                  | `labcrawl.MAX_PAGES`                | 8            |
| Wall-clock time per lab        | `labcrawl.LAB_SECONDS`              | 120 s        |
| Saved page or upload           | `inbox.MAX_UPLOAD`                  | 20 MB        |
| Zip members / unpacked size    | `inbox.MAX_MEMBERS`, `MAX_UNZIPPED` | 500 / 100 MB |

`labsite.too_complex` counts elements and depth on the parsed tree in one pass and stops at the cap. A cheap text pre-check runs first, because parsing deeply nested markup is itself quadratic. It counts on the tree and not on the text, because Lexbor nests `<div/>` like `<div>`: a tag that looks closed is a level too.

Hidden elements are removed before any text is extracted (`fetch.drop_hidden`): `hidden`, `aria-hidden="true"`, `display:none`, `visibility:hidden`, zero font size, large negative offsets, `clip: rect(0…)`, and the `sr-only`, `visually-hidden` and `screen-reader-text` classes. Text planted for a crawler or a model never reaches a parser.

Timing tests (in `tests/test_labsite.py`, `test_labcrawl.py`, `test_confirm.py` and `test_contacts.py`):

- `test_every_module_regex_is_linear_on_repetitive_input` iterates over every compiled pattern in `labsite` and `labcrawl` and runs each against eight adversarial strings (`"A" * 3000`, runs of spaces, `"Ab Cd, "` repeated, unbalanced parentheses and others). Any pattern taking over a second fails the test.
- `test_hostile_text_cannot_make_the_parsers_quadratic` feeds 50,000-character inputs to `dated_roles`, `name_of`, `scan_members` and `statements` with a 0.5 to 1 second budget. `dated_roles` holds the role-date pattern, whose repeats are bounded for this.
- `test_hostile_page_shapes_are_rejected_in_well_under_a_second` covers 60,000 `<div/>`, 60,000 stray closing tags, 19,000 nested divs, a 1 MB unterminated tag and long attribute runs.
- `test_four_hundred_kilobytes_of_abbreviations_read_in_under_a_second` and its neighbours bound the deadline reader in `confirm.py`, which also reads only the first 200 KB of a page.

## Prompt-injection containment

All model calls go through `collectors/discovery.default_runner`, which runs the user's own `claude` CLI as a child process. It is the only function in `src/` that starts it. It takes the name of the step it works for, and looks the step's tools up in one table, `STEP_TOOLS`: a step that is not in the table cannot start.

**The process.** The prompt is sent on stdin, so it never shows in the process list. The command line of a call with no tools, built by `runner_command`:

```
claude -p --output-format json --tools "" --disallowedTools Bash,Edit,Write,…,mcp__*,WebSearch,WebFetch
       --permission-mode dontAsk --permission-prompts none --restricted
       --setting-sources "" --strict-mcp-config --disable-slash-commands --no-session-persistence [--model …]
```

`--restricted` ignores user, project and local settings, so no settings file can widen the tool set or add hooks. `--strict-mcp-config` makes the CLI skip the MCP servers set up in `.mcp.json`, in `~/.claude.json` or by a plugin, and load only those passed with `--mcp-config`; atlr passes none. By the CLI's documentation it may still load its own built-in server, `claude-artifacts`, and `--tools` does not touch MCP tools. So every call also denies `mcp__*`, which takes every tool of every MCP server away. The child starts in a fresh empty temporary directory. Its environment (`runner_env`) is eight variables handed on when they are set (`PATH`, `HOME`, `USER`, `LOGNAME`, `LANG`, `LC_ALL`, `TMPDIR`, `SHELL`) and one that atlr sets, `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`. That keeps out a parent session's `CLAUDE*` socket and token, any `ANTHROPIC_API_KEY`, and `OPENALEX_API_KEY`, the one variable atlr itself reads. It runs in its own session; on timeout the whole process group gets SIGKILL. Model names are checked against a strict pattern before they reach argv.

**What the CLI adds to the prompt.** None of your own instructions: no `CLAUDE.md` or `AGENTS.md` (yours, a project's or an organisation's), rules, memory, settings, skills, agents or output styles. Two documented switches see to that, `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` and `--setting-sources ""`, in every call and whatever its tools; `--restricted` has the same effect, though its documentation speaks only of settings. `--bare` would do it too, but never reads the subscription's sign-in. Checked on 2026-12-23 with Claude Code 2.1.357: a throwaway home folder with a planted heading in each of these files, and a fake API on this machine that keeps the request. Plain `claude -p` sent every one of them (`AGENTS.md` where there is no `CLAUDE.md`); atlr's command line sent none, also without `--restricted`. What the CLI does add is its own system prompt, today's date, the operating system, the path of the empty temporary folder, and the account's email address (below).

**Which calls have tools.** Three, because they have to read the web. A step that only reads text it is given has none: a hostile page or mail in its prompt could otherwise have the model open an address with private text in it.

### Every model call

This is `STEP_TOOLS` in `src/atelier/collectors/discovery.py`. `tests/test_model_calls.py` runs each step with a faked process, reads its tools off the command line and compares them with this table. It also reads the source: it fails when a function starts a process that is not in its list, in whatever way, and when a step's name stands anywhere but in the one function that makes its call. `mypy` refuses a call that names no step or an unknown one.

| Step | What it does | Run by | Tools | Untrusted text in the prompt | Yours in the prompt |
| ---- | ------------ | ------ | ----- | ---------------------------- | ------------------- |
| `inbox mail` | finds opportunities in a mail | `atlr run` | none | the mail, without addresses and header lines | the mail |
| `unread page` | finds opportunities on a page no rule reads, fetched or saved | `atlr run`, also `--light` | none | the page | nothing |
| `web discovery` | searches for new opportunities | `atlr run` | `WebSearch, WebFetch` | the pages the model opens | your interests (`include_fields` and `openalex_topics`) |
| `professor profiles` | reads up on a professor | `atlr run`, `atlr profile` | `WebSearch, WebFetch` | names, departments and page addresses; the pages the model opens | nothing |
| `one-liner` | writes what somebody works on | `atlr run`, `atlr profile`, `atlr one-liners` | none | names, summaries, words of lab pages, paper titles | nothing |
| `relevance digest` | picks what is relevant for you about somebody | `atlr run`, `atlr profile` | none | names, titles of talks, grants and programs | your interests |
| `lab website` | what a lab says about undergraduates | `atlr labcrawl` | none | sentences of the lab's pages | nothing |
| `program page` | deadline and who can apply | `atlr confirm` | none | the page, the program's name | nothing |
| `refused program page` | the same, where the page refuses atlr | `atlr confirm` | `WebFetch(domain:<the host of the item's page>)` | the program's name, organisation and address; the pages the model opens | the fixed words "a current first-year undergraduate at a US university" |
| `smart filter` | related words for a filter | the page | none | what you typed | what you typed |
| `search by meaning` | related words for a search | the page | none | what you typed | what you typed |
| `interests from materials` | suggests interests | the page, `atlr me suggest` | none | your files | your files, interests and exclusions |
| `interests from corrections` | suggests interests | the page | none | names and topics of what you rated | your ratings with their reasons, interests and exclusions |
| `rating 0-3` | the 0 to 3 rating and the facts of a program | the page, `atlr me rate`, every refresh (new programs) | none | names, summaries, program texts | your profile text, interests, exclusions and corrections |
| `rating 1-5` | the fit of a person | `atlr me evidence` | none | names, summaries, home pages, paper titles | your rubric and weighted areas |
| `learned order` | the order of labs of equal fit | every refresh | none | names and lines of labs | your marks with their reasons, profile text, areas, interests and exclusions |

`scripts/measure_smart_filters.py`, which you run by hand, makes the smart filter call, also with no tools.

**What private text a call with web tools can give away.** Such a call reads pages nobody vetted, and one of them could tell the model to open an address that carries words of its prompt. So those prompts hold as little as the step can work with:

- *Web discovery* carries your interests. It cannot search for what fits you without them, and they also reach the search engine as queries. It never carries your class year, citizenship, pay, exclusions, ratings, marks, notes, materials or mail.
- *Professor profiles* carry nothing about you. Which professors it asks about does follow your ranking. Somebody only a mail in your inbox names is never asked about, and a warning counts them. Somebody a directory, a paper, a grant or a page names too keeps their own record and is asked about by the name that source gives, never by the mail's words. Every function that joins two records ends with `models.named_apart_from_mail`, and a record only a mail made never leads one; `tests/test_mail_names.py` finds those functions in the source and runs mail records through all of them. Their page address is left out, because it may come from the mail.
- *What goes in as a name* is decided by `atelier.look_up`. Degrees, brackets, quotation marks, hidden characters and a topic behind a dash are left out, and a lab's title gives its leader's name. What is left must be at most 80 characters of letters, with no word that holds a dot unless it follows an initial, so an address never goes. A title that a model read off a page must also be two to five words that begin with a capital (lower-case parts such as "van" and "al-" aside), none of them a word of a department. A name from a directory, OpenAlex or NIH RePORTER may have one to seven words, be in any script, or be a short one like "Ai" or "To". So a sentence or an address never goes in; a page title of a few capitalised words that is no name still can. Whoever has no such name is left out and counted in the same warning.
- *Program pages that refuse atlr*: see the next section. It can open the host of the item's page and the documentation sites the CLI approves itself, no others.
- All three run in the `claude` CLI, which puts the signed-in account's email address in the model's context itself (next section). The fallback is held to one host and those documentation sites; discovery and the profiles can open any host, so there a hostile page could have the address sent to its own server. This is not mitigated. No documented switch of the CLI leaves the address out (tried on 2026-12-23: `--safe-mode`, `--setting-sources ""`, `--system-prompt`, `--exclude-dynamic-system-prompt-sections`); only a second configuration folder (`CLAUDE_CONFIG_DIR`) with a sign-in of its own does. `--no-ai` removes it, with every other AI step.

What discovery returns is re-fetched by atlr and validated: `uchicago.edu` https URLs only, ISO dates, a known type, and a deadline kept as confirmed only if atlr finds it on its own fetch of the page. Every quote in a profile is looked for on atlr's own fetch of its page and dropped when it is not there.

**The input.** Untrusted text is wrapped by `_untrusted_block` between `<<<BEGIN UNTRUSTED DATA n>>>` and `<<<END UNTRUSTED DATA n>>>`, where `n` is 24 hex characters from `secrets.token_hex(12)`, fresh for each call, with an instruction to treat the contents as data. A page cannot close the block because it cannot predict the nonce. Email addresses are removed first, and listserv header lines are dropped. Before a home page goes into a rating prompt, `evidence.clean_page_text` also removes any sentence that reads like an instruction to a model ("ignore previous instructions", "you must rate", "fit = 5", "system prompt" and similar patterns).

**The output.** Every reply must be strict JSON in a declared shape, and every field is type- and range-checked. Unknown IDs, duplicate IDs and malformed entries are dropped. Free text is stripped of URLs, emails and phone numbers and cut to a fixed length. Any reply that shares six consecutive words with the private rubric is rejected. Claims about a page (undergrad status, deadlines, eligibility, profile quotes) are kept only when their quote is found in text atlr fetched itself.

**Batch isolation.** Rating prompts carry up to eight people. A hostile home page in a shared batch could try to set its neighbours' scores, so `evidence._chunks` puts anyone with home-page text in a batch of one. The one-liner step still batches up to 20 people; that residual risk is accepted because each line is at most 80 characters, must pass `check_one_liner`, renders as plain text, and is regenerated when the source summary changes.

**Failure.** `pipeline.GuardedRunner` disables the AI for the rest of a run after two consecutive failures or a missing binary, so a signed-out CLI costs two quick failures. Every AI step runs inside `_guard`, so an exception while parsing hostile output becomes a failed source.

## Web-enabled fallback in `atelier confirm` (`src/atelier/web_fallback.py`)

Some official program pages refuse atlr's own fetcher: a 403, a Cloudflare bot check, a robots.txt that cannot be read (treated as disallowed), or a JavaScript wall. Observed on 2026-12-21: the model's web fetch returned real content for two pages atlr could not read, while three others refused both. For an item none of whose pages atlr can read, `confirm` makes **one separate model call** (`make_fallback`), at most `--web-budget` (default 25) per run, which `--no-web` turns off.

**Containment.**

- Same runner as every other call (`discovery.default_runner`), scoped per call: `--tools WebFetch` and `--allowedTools "WebFetch(domain:<host of the item's page>)"`, so with `--permission-mode dontAsk` a fetch of another host is denied, except of the hosts the CLI approves itself: "a built-in set of preapproved documentation domains" ([tools reference](https://code.claude.com/docs/en/tools-reference#webfetch-tool-behavior)), which it does not list. Checked on 2026-12-23 with Claude Code 2.1.357 and the rule for `example.org`: `example.org`, `docs.python.org` and `react.dev` opened, `example.com` was refused. No deny rule closes the set: a deny rule always wins over an allow rule, so `WebFetch(domain:*)` refuses the item's own host too, and denying hosts one by one needs the list. No `WebSearch` (it is in `--disallowedTools`); `Bash`, `Edit`, `Write`, `Read`, `Glob`, `Grep`, `Agent` and the rest are in `--disallowedTools`; `--restricted`, `--strict-mcp-config` with no config, `mcp__*` denied, `--permission-mode dontAsk`, no session persistence; a fresh empty temporary working directory; the minimal environment (no `CLAUDE*` or `ANTHROPIC*` variables); its own process group with a hard timeout (240 s).
- **No private data in the prompt.** `web_prompt` sends only the program's name and organisation, the URL, today's date and the reader's public standing ("a current first-year undergraduate at a US university"). It never sends the user's name, university, interests, ratings, tracking or materials. Items found in the user's mail (`listserv` sources) are never sent (`may_send`), and only public https URLs are (`netguard.public_url`).
- **Strict output.** The answer must be one JSON object in a declared shape and name the https `official_url` it read (checked by `public_url`). Every claim goes through the same validators as a claim about a page atlr fetched (`confirm.validate_ai`, `assess.validate_standing`, `assess.validate_perks`), run against the answer's own quotes: a deadline's quote must state that date as an application deadline, a class-year quote must read as those years when code reads it, a perk's quote must name the perk, an amount or provider must appear in its quote, a standing's quote must point the way its score does. Reasons are stripped of links and emails and cut to 140 characters.

**Residual risks (accepted, and shown to the user).**

- atlr cannot see the page, so it cannot check that the quotes are really on it. A hostile or wrong page (or a model error) can still state a false deadline, eligibility or perk. Such readings are therefore marked `provenance = "web-fetch (Claude)"` and `confidence = "low"`; their deadline stays **unconfirmed** (never `real`), they never mark an item verified, and a "closed" claim from them is dropped, so they can never close or hide an item.
- **The CLI puts the account's email in the model's context.** atlr's prompt holds no private data, but the `claude` CLI itself injects the signed-in account's email address (`userEmail`) into the model's context on every call, and `--restricted` does not remove it. A hostile page could try to make the model send it somewhere, for example inside a URL it fetches. The scoping above is the mitigation: the call can reach the host of the item's own page and the CLI's built-in documentation hosts, and no search engine. So a page can make the model request a URL on its own host, whose operator would then see the email in a request, or on a documentation site, whose operator would. That residual exposure is limited to those hosts, to pages the user chose to track, and to pages atlr itself could not read; `--no-web` removes it entirely.
- Prompt injection on the fetched page can steer this one call. It has no secrets, files or shell to reach and nothing to act on (no write tools); apart from the email exposure above, the worst outcome is a wrong but schema-valid reading, labelled as above. The answer cannot widen its own reach: the official URL it reports is only displayed, never fetched by atlr.
- The fallback costs one subscription call (often several web fetches) per unreadable page; the per-run budget bounds it, and readings are cached for `--max-age` days like every other reading.

**Closing the loop.** Pages that neither atlr nor the fallback could read get an `unreadable` reading. `atelier confirm --unreadable` prints a ready-to-paste deep-research prompt for them (program name, organisation and URL only; mail items are left out) asking for TOML in a fixed format; `atelier confirm --import-research FILE` reads the answer back through the same validators, as `provenance = "deep research"` with low confidence, kept for 45 days. With `--verified` (for answers a second pass re-checked on the official pages) a block may go to any item, but it is kept as a separate reading beside the page reading: it never replaces the page's facts or moves the item's date, it may only give the exact time of the date the item already shows, and a different date is shown as a note ("the official page says …").

## The local server

`src/atelier/server.py`, started by `atlr serve`:

- Binds `127.0.0.1` only.
- Rejects any request whose `Host` is not `127.0.0.1:<port>` or `localhost:<port>`, which stops DNS rebinding from another site.
- Sends no CORS headers, so a cross-origin `PUT` fails its preflight. A `PUT` with an `Origin` must carry atlr's own origin and `application/json`.
- Serves an allowlist of site files: no directory listing, no path walking.
- Refuses bodies over the limit before reading them (5 MB for tracking, 64 KB for `/api/me`, 20 MB for uploads). JSON must be strict: no `NaN`, no duplicate keys.
- `/api/state` requires `If-Match`: no header is 428, a stale revision is 412, so an old tab can never overwrite newer tracking.
- Uploads and AI endpoints are stricter: `Origin` must be present and atlr's own, `Sec-Fetch-Site` must be same-origin when sent, a per-process token must match (compared with `hmac.compare_digest`), and the content type must be non-simple. Expansion calls run one at a time, six per minute, and answer 429 with `Retry-After` beyond that.
- Uploaded files are checked by their first bytes against an allowlist, given safe basenames, created with `O_EXCL | O_NOFOLLOW` and mode 600 in mode-700 folders; a symlinked inbox is refused.
- Normal responses carry `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Cross-Origin-Resource-Policy: same-origin` and `Cache-Control: no-store`. Request logs carry the request line only, never a body.
- Writes are atomic with rotating backups. A file that cannot be read is moved aside, never overwritten.

## The page

Every string on the page comes from a scraped page or a model, so the page is built to make injection structurally impossible.

- `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`. No inline script, no `eval`.
- All DOM text is written with `textContent`. No file under `site/` uses `innerHTML`, `insertAdjacentHTML`, `eval` or `new Function`.
- Links are parsed with `new URL()` and kept only for `https:` and `http:` (`safeUrl`). An email address is a button that copies it: no mail link is made anywhere (`addressButton`).
- `site.py` strips Unicode control and format characters from every displayed string, so bidi overrides and zero-width characters never reach the page.

## The macOS app

`app/macos/main.swift` loads only `http://127.0.0.1:8765` in its WKWebView; any other http(s) link opens in the default browser. App Transport Security allows local networking only. There is no `file://` access and no JavaScript bridge beyond one message, which accepts exactly `auto`, `light` or `dark` (the page's theme) and `saved` (a mark was saved, so the app asks the server what is due). The app never runs JavaScript in the page. The one file it writes outside its own folder is its login job, `~/Library/LaunchAgents/com.atelier.app.plist`, and only for an installed copy; a file there that is not its own is left alone. A second copy of the app asks the first to show its window with a notification between processes that carries nothing.

## Privacy

- Personal configuration (rubric, interest areas, fit rules, recommendation rules), tracking, the inbox and uploaded materials live in `local/`, which is gitignored. Generated data lives in `data/`, also gitignored. `site/data.json` and `site/data.js` are gitignored.
- What each model call is told about you is in [the table above](#every-model-call). No prompt takes your class year, citizenship or pay from `local/profile.toml`; some say "a first-year" student as fixed words, the same for everybody who runs atlr. The private rubric goes only to the `claude` CLI, in calls with no tools, and rating replies that echo it are rejected.
- The OpenAlex key is read from `OPENALEX_API_KEY` or `local/openalex_key`, a group- or world-readable key file triggers a warning, and the key is redacted from error text and httpx's request log.
- Inbox sources are identified by a content hash, so local file paths never reach the site.
- `--no-ai` skips every AI step.

### What atlr itself searches for

Apart from the model calls above, atlr sends these words to others. Each request carries the generic User-Agent and nothing about you; an OpenAlex request also carries your key, if you set one. `tests/test_name_searches.py` reads the source for searches and fails when there is one more.

| To | What is sent | When |
| -- | ------------ | ---- |
| OpenAlex | each phrase of your `openalex_topics` | full run |
| OpenAlex | the name of a person atlr lists, to find their author record; the last name alone, before somebody is called quiet; their OpenAlex ids once known | full run, `--light`, `atlr contacts`, `atlr facts`, `atlr me thin` |
| DuckDuckGo | `"<name>" lab "University of Chicago"`, for a person with no known lab link | the same run that reads contacts; off with `search = false` under `[researchers]` in `local/profile.toml` |
| web.archive.org | the address of a source in `sources.toml` that Chrome could not open | the browser step |

NSF and NIH are asked by the university's name, never by a person's or a topic of yours. Everything else is opening an address: the sources, the pages they link, lab sites, program pages, and the link check, which also opens an address that a mail gives for an opportunity.

**A mail's words are in none of these.** A person's name comes from `models.given_name`, which is empty for somebody whom only a mail in your inbox names: they are not searched for, neither at DuckDuckGo nor at OpenAlex. Somebody another source knows too is searched for by the name that source gives.

## Hostile feeds and listings (campus events, talks, Devpost, NSF)

- One malformed record never costs the rest: a wrong-typed field in a Devpost hackathon or NSF award, an out-of-range date (`DTSTART:00010101T000000Z`, an RSS date in year 9999: `OverflowError`) or a bad `date_iso` in the UChicago calendar skips that record only.
- One feed never costs the others: an unexpected exception from one API adapter marks that source failed (logged), and one failing iCal or RSS calendar is listed in `failed` while the rest are still read.
- iCal parsing is linear (folded lines are joined once) and capped at 200,000 raw lines and 5,000 events per calendar (`MAX_ICAL_LINES`, `MAX_ICAL_EVENTS`).
- Event links from calendars, RSS and the UChicago feed must pass `netguard.public_url`; an event whose only link is private (for example `http://192.168.1.1/...`) is skipped, and an iCal event with a private `URL` falls back to the calendar's page.
