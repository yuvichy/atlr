# Rating, evidence and dedupe

The table is ordered by how relevant each researcher's current work is to one student. That ordering is produced by a language model, so most of the code around it exists to stop the model from guessing, flattering or being steered. This document covers the evidence rating, the older 0–3 rating and its model calibration, ordering and lab grouping, the undergraduate-status crawl, and person and program dedupe.

## The rubric

The student's interests are private and live in gitignored files under `local/`:

- `local/interest-areas.json`: named areas with an optional description and a weight from 0 to 1, plus a "not interested" list. The Settings page edits it through `POST /api/interest-weights`; `me/areas.py` owns the format.
- Free-text rubric files, also under `local/`, read by `evidence.load_rubric`. If none can be read, the rubric falls back to the interests and exclusions in `local/fit.toml`.

The weighted areas are placed first in the prompt, with a line saying they win when they disagree with the free-text notes. The rubric text goes only to the `claude` CLI and is never written into site data (see [rubric echo](#rubric-echo) below).

## The evidence rating (`src/atelier/me/evidence.py`)

Run with `atlr me evidence` (`--model`, default the `evidence` model of `local/models.toml`, `claude-opus-5-6`; `--workers`, default 8; `--limit`; `--only NAME_OR_ID`). Which model each step uses is covered in [Models](#models) below.

### Who is rated

`evidence_person` builds the input for each researcher from public material only:

| Field                 | Source                                                                      | Cap              |
| --------------------- | --------------------------------------------------------------------------- | ---------------- |
| `summary`             | the profile summary                                                         | 1,500 characters |
| `one_liner`           | the "what they work on" line                                                |                  |
| `topics`              | profile tags plus OpenAlex topics                                           | 12               |
| `recent_works`        | recent paper titles, deduplicated case-insensitively                        | 10               |
| `home_page_text`      | text of the person's own page, after `clean_page_text` (thin profiles only) | 1,200 characters |
| `name`, `departments` | the record                                                                  |                  |

Every field passes through `redact` and `squash`, which remove emails, URLs and phone numbers and collapse whitespace. Prestige is attached to the person object for ordering but is never put in the prompt.

A person with no summary is first sent to `enrich/thin.py`, which looks up their OpenAlex author record (main topics, most-cited recent works) and fetches their home or lab page through the polite fetcher. The result is cached in `data/thin_enrichment.json`; up to 60 people are looked up per refresh. Someone for whom both sources come back empty is not rated and keeps an empty score.

### What the model is asked

The prompt (`RULES`) asks for a 1–5 fit judged across the whole university, weighing in order: whether the work itself matches the rubric's areas, four signals that count roughly equally (frontier topics, crossing fields, public presence, building things people use), then working style. It is told to ignore fame, citations and prestige, and not to lower a score for pure theory, big labs, wet-lab work, seniority or whether the lab takes undergraduates. The scale is anchored in words: 5 is a lab whose core work is one of the student's threads and sits at the frontier; 1 is genuinely off-topic.

The target distribution is about 5% fives and 15% fours. The prompt asks for spread and tells the model not to force a quota either way; `distribution()` reports the counts after a run so drift is visible.

Each reply must be a JSON array with one object per person:

```json
{"id": "...", "fit": 1-5, "why": "<one sentence>",
 "signals": {"frontier": {"value": true, "evidence": "..."}, "cross_field": {...},
             "public_presence": {...}, "builds_things": {...}},
 "ai_role": "builds_ai|studies_ai|uses_ai|none", "ai_evidence": "...",
 "fields": ["CS", "..."]}
```

`parse_evidence` drops any entry with an unknown or repeated ID, a non-integer or out-of-range fit (booleans are rejected even though Python treats them as integers), a malformed signal, an unknown `ai_role`, or no recognised field. Text fields are redacted and cut: `why` to 170 characters, evidence phrases to 120. Up to three fields are kept from a fixed list.

### The concrete-noun check

`concrete_ok(why, person, rubric)` is the gate that makes a rating cite evidence. It tokenizes the reason into lowercase words of four or more characters and accepts it only if one of them is in the set of distinctive words drawn from that person's own record:

- words from their recent paper titles, minus words from their name;
- words from their one-liner, summary, home-page text and topics, minus words from their name and minus every word in the student's rubric.

Two word lists are removed from every set first: 77 stop words, and 109 generic terms true of almost any researcher ("research", "lab", "study", "model", "learning", "data" and similar). So "Strong fit for machine learning research" fails, because none of its words is specific to the person. For a researcher whose paper titles include "Nitrogen-vacancy magnetometry of thin films", the reason "Their nitrogen-vacancy magnetometry connects to your interest in sensing" passes on "magnetometry".

Rubric words are excluded because the student's own words describe what the student likes, not what the researcher did. The one exception is a thin record with no summary and no paper titles: there, topic words are all the evidence there is, and rubric words are allowed.

### Retry

`rate_chunk` sends a batch, accepts the good entries, and collects the rejected IDs with a reason ("the why names no concrete paper or project of theirs" or "it copies wording from the rubric"). Those people are sent once more with the reasons and an instruction to name a specific paper, project or system. Entries that fail twice are counted in `EvidenceReport.rejected` and stay unrated until the next run.

### Rubric echo

`copies_rubric` rejects any entry whose `why`, `ai_evidence` or signal evidence shares six consecutive words (`COPY_WORDS`) with the rubric. The prompt also says never to repeat the rubric. Together these keep the private notes out of `site/data.json`.

### Batching and injection

People are rated eight to a prompt (`CHUNK`), with `--workers` prompts in parallel. Anyone whose input includes `home_page_text` is rated in a batch of one (`_chunks`), because that text was written by its owner and could try to steer the scores of everyone else in the batch. Before that text is used, `clean_page_text` removes every sentence that reads like an instruction to a model: "ignore … instructions", "system prompt", "you must rate", "rate this … 5", "fit = 4", mentions of JSON or schema, and similar patterns. The model call itself has no tools; see [security.md](security.md#prompt-injection-containment).

### Caching

Each rating is stored with a key: the SHA-256 of the person's input and a rubric key, which in turn hashes the rubric text, the interests, the exclusions and `EVIDENCE_VERSION` (currently 11). Each rating also records the model that wrote it. A person is rated again only when their data, the rubric, the prompt version or the model changes. Results are saved after every batch; if another process holds the lock, the batch is reported as unsaved instead of being lost silently.

## The 0–3 rating and model calibration (`src/atelier/me/rate.py`)

`atlr me rate` rates people and opportunities 0–3 (strong, good, weak, not a fit) with a one-line reason of at most 100 characters, from the user's approved profile and `fit.toml` interests, never from raw uploaded materials.

By default one model rates everyone: the `rate` model of `local/models.toml` (`claude-opus-5-6`), or the model given with `--model`.

`--model auto` calibrates first. Two models rate the same sample (40 people by default, `--calibrate`): the reference (`rate`, `claude-opus-5-6`) and a candidate (`rate_candidate`, `claude-sonnet-5-6`). The candidate is used for the rest only if the reference rated at least three people 2 or higher and the candidate missed at most two of them; otherwise the reference rates everyone. If fewer than half of the sample could be compared, the reference is used. The calibration result, the pair and the date are saved with the ratings, and the reference's sample ratings are kept. A saved calibration is reused only for the same profile and the same pair; one saved before the pair was recorded (Haiku against Sonnet) is dropped, so the new pair is calibrated afresh.

### Why the pair is two models, and why it is not the default

The pair was never an independent cross-check. Nothing is rated by both models in the end: the calibration only decides whether a cheaper model is good enough to rate everyone in place of the stronger one (originally Haiku in place of Sonnet). It is a cost saver, and its only possible effect on quality is to lower it.

On 2026-12-21 the rule became quality before cost. So the default no longer calibrates: the top model rates everyone. `auto` is kept for when cost matters again. Its pair stays two distinct models (`claude-opus-5-6` as the reference, `claude-sonnet-5-6` as the candidate), because comparing a model with itself proves nothing; `models.example.toml` says to keep them different.

- **Rejected:** keeping `auto` as the default with an Opus/Sonnet pair (up to half the people could still be rated by the weaker model); an Opus 5.6 + Opus 5.5 pair (the cheaper of two near-equal models saves little and still adds a calibration run); rating everyone with both models and averaging (a real cross-check, but twice the calls for a 0–3 score the evidence rating has mostly replaced).
- **Cost:** every person is rated by the top model. Measured on a short search prompt, `claude-opus-5-6` cost about 2× `claude-sonnet-5-6` per call (see [Models](#models)).

### Facts about programs, in the same call

For a program (never a person) the call also asks for one facts record: organizer and how well known they are, who can apply, how many get in, the prize, the place, who pays the trip, whether it pays, when it takes place, what kind of thing it is, the subject, how technical the work is and whether the chance is rare. `program_facts.facts_schema` is the one definition; the prompt carries it and `clean_record` checks every answer against it. Each fact names its source (a page, `record` for the text atlr holds, or `knowledge`, allowed only for the organizer's standing and for rarity). A fact without one is null, which means unknown. Programs go in calls of 5, apart from people, because their answers are long.

Records are saved in `local/me/ratings.json` under `facts`. A program is asked about again when its text or the names of the interests change, or after 300 days. `atlr me facts FILE...` loads records somebody judged on the pages themselves (`atlr me facts --schema` prints the format). Those win over what the rating step reads from atlr's own text until they are 300 days old: the rating step then fills in what they left unknown, renews the topic when the interests changed, and renews a fact it finds in a changed text.

While `[worth] on = true` in `local/fit.toml`, every refresh (`atlr run`, unless `--no-ai`) ends with this step for the programs that are new or changed, so they are judged without anybody starting it. With `on = false` it asks nothing. The choice made on the page ("show: worth it") stays in that browser and the server does not know it, so it starts no calls. The step spends little when something is wrong:

- At most 200 programs a day, however many refreshes there are (`DAY_LIMIT`). `local/me/asked-today.json` holds the count. Programs count before they are asked about, and what was not asked is given back, so a refresh that is killed never leads to more. A count that cannot be read is a day that is used up.
- The count is taken under the run lock: while another command holds it, nothing is asked.
- After three failed answers in a row no further call starts. At most three run at once, so at most two more are under way then. An answer that was cut off, or that names none of the programs it was asked about, is a failed answer. The step also stops when a rating cannot be saved because another command took the lock.

A program that was not judged stays listed, and the next refresh asks again. `atlr me rate` has none of these limits: it does what it is told.

### When the ratings file cannot be read

A `local/me/ratings.json` that is there but is not readable JSON of the known version is never written over. A refresh, `atlr me rate`, `atlr me evidence`, `atlr me facts` and the rating button on You move it to `ratings.json.corrupt-<date>-<time>`, ask nothing and say so: the refresh among its warnings on Coverage, a command as its error. Put a good copy in its place; otherwise the next run starts from no ratings.

## Worth your time (`src/atelier/worth.py`)

`worth.verdict` turns a program, its facts, the rules of `[worth]` in `local/fit.toml` and the day into shown or hidden with one reason. It is a pure function: no network, no model, no clock. The order:

1. The user's own turn of a verdict (`worth` in the program's saved marks, `show` or `hide`), then anything starred, rated high (4 or 5 of 5), given a date or a reminder, or started.
2. Programs named in `wanted`.
3. Not possible for this user: a program that no longer runs, another level, a group, country or school they are not in, another class year (with when it is theirs), full-time work abroad (with `hide_full_time_jobs`, a full-time job anywhere), weekly meetings abroad during the school year, or an event far away whose page says that you pay the trip, unless it is about an interest and a grant could pay for it in time ([below](#a-grant-for-a-trip-that-is-not-paid-srcateliertrip_grantspy)).
   - The class year is the user's on the program's own date, not today's: a cycle for sophomores that closes next autumn is open to today's first-year. A cycle without a date counts from the end of the year before the one in its title.
   - Two kinds of full-time work stay, with a note: a program whose trip to a cool place is paid in full, and work about an interest under `full_time_for` at a known organizer when no page asks for a finished degree.
4. Free tools and student discounts (form `free_tool`) are no opportunities: hidden, with `tool` set, for a line of their own. Contests (known, big and not online, at the user's own school, or research-style), essay contests (a prize from `essay_prize` or a known organizer), talks (only on an interest) and hidden subjects (contests on them too; only for a paid trip, or an interest under `counts_as_part`).
5. Otherwise one strong reason is enough: an interest it is really about (or a main subject listed under `interests`), a paid trip to a cool place (or a stipend and a place to stay there, when no page says that you pay the way), a known organizer or a hard place to get, real technical work, a rare chance (or paid research on a subject listed under `rare`). With `hide_if_only_well_known`, a well-known (not famous) name alone is too little for a program that touches no interest: it is hidden unless the user's own school runs or hosts it, a fact that could give another reason is unknown, or it is a hackathon, a research-style or an essay contest.

An unknown fact never counts as a no. A program nobody has judged is shown, and one without a strong reason is hidden only when the facts that could give one are known. Two exceptions, because these kinds need a reason that is known: a hackathon or contest by an ordinary organizer whose size nobody gives is hidden, and its reason says "size not known" (one in person is shown in the places listed under `[worth.places] contests`, says "size not said" and names the city; elsewhere abroad only when a page says that students of any country may enter and something is paid, unless it starts in fewer than `days_to_get_there` days, 21 by default); and a job, internship or volunteer posting that names no paid trip is not kept for the chance that it pays one. "Not stated" (the page was read and says nothing) gives no reason to show a program and none to hide it: an event far away then carries the note "no page says who pays the trip". "Null" is what nobody could read. A list of who may apply holds as a whole: with one entry that cannot be read, it is unknown. Where the record is silent, the existing facts answer: the rating (3: a strong fit), the kind, the getting-there mode and funding, and the stipend the page reading found.

The payload gives each program `worth` (`show`, `why`, `by`: "rules", "you" or "started", the rules' own answer under `rule` with the `group` the page counts it under, all `reasons`, `back`, `unknown`, `note`, `grant`, `place`, `tool`) and `worth_facts`; `payload.worth` has the counts (the free tools apart, under `tools`; an event that repeats once) and what to ask the user about: the groups (`ask`), and the programs for a group without a name of its own (`ask_about`), each only when the answer could bring a program back. `payload.worth.on` is what the page opens with: with `on = false` it lists everything until the user picks "show: worth it", and the verdicts are there for that choice. While nobody has judged anything and the rules are off, or when the rules, the saved marks or a saved judgment cannot be read, neither is written and the page has no choice to offer.

- **Rejected:** letting the model give the verdict (every change of a rule would rate thousands of programs again, and a verdict could not be explained or tested); a second store beside the ratings (two things to keep in step); reading "not eligible" from the older 1–5 "open to you" score (it has no level, group or class of its own, so it cannot say when a program opens to the user).
- **Cost:** the facts make a program's answer about ten times as long as its rating was.

### A grant for a trip that is not paid (`src/atelier/trip_grants.py`)

Some schools pay a part of a trip that the organizers do not pay. `local/grants.toml` (`grants.example.toml`, invented) lists such grants as data: what each pays, where, for whom, how much by place, until when, how many days before the event, what the acceptance has to do with it, its conditions with their page and what it asks for. The code knows no grant.

- **When a program comes back:** it is hidden only because you would pay the trip, it is about an interest by the rules above, and a grant could pay and can still be applied for. The reason then reads "about tides; a grant pays up to $275 of the trip (apply by May 19)". With places under `contests`, a contest in person abroad or in a cool place, of any size, gets the grant that could help with the way there, whatever it is about; where you would pay the trip for certain, the grant is a reason only in one of those places. For everything else nothing changes, and a program that is closed or for next year is named no grant: this round is over, and nobody knows the next one's days, unless your application is in and the grant has a day (most begin with the acceptance).
- **A page that says nothing about the trip counts like one that says no:** an event far away about an interest is shown already ("no page says who pays the trip"), and now names the grant too, with "no page says who pays the rest of the trip". Where nobody has read who pays (the fact is empty), no grant is named: the program may well pay the trip itself. Only a contest in one of the places above gets it then too.
- **What a grant's page leaves open is a doubt, never a no:** a kind of event it does not name (`maybe`), a place (`maybe_places`), a conference, or a "workshop" by its title, that may be a research meeting when it does not pay those, need-based aid while you have not said whether you get it. A doubt makes "pays" a "may pay", and the details say which. A research conference (by the names in the file) that the user would only attend is named no grant that rules those out. A shift or a contest there gets the doubt "it does not pay for research conferences, and this is one: ask the grant office", and such a grant brings nothing back by itself: another reason, or travel money of the conference's own (a grant with `events`), has to. A grant that asks for a talk, or for a role you have not said you have, is named beside another one ("if you present research there") and brings nothing back by itself.
- **It never sounds as if the trip were paid:** the sum is always "of the trip", and the line under the reason says what is left: "at least $440 of the fee ($715 with lunch), and the trip" where the record names the fee in dollars, the fee in the record's own words where it names it otherwise, else "you pay the rest of the trip".
- **The day to apply by** is one that the grant's page gives: its last day or so many days before the event starts, whichever is first. Where the page gives neither, the words are "no date given", also when the start is known, and a last day that comes after the event gives no day either ("before it starts"). When the grant wants the acceptance first and the event's sign-up is still open on that day, that is a doubt. An event's first day is `starts`: stated in `opportunities.toml`, else read by `program_dates.program_start` from what a record says with day, month and year (the date of an event, a list of hackathons, the dates of a reading's duration, a description). Dates of applications, unconfirmed ones, last year's and windows longer than the stay do not count. Where the day is not known there is no date, on the page, on To do or in the calendar: any date could come too late. The words stand in its place, "10 days before it starts; the grant itself closes May 19". A contest is over by its own last day, so there they say "Feb 1 or earlier".
- **Rejected:** amounts and dates in `fit.toml` or in code (a new round must be one edit in one place); a model that decides whether a grant fits (it could not be tested, and a page's silence would become a yes); reading a start day from a likely one ("early June"): a date is counted back from it that must not be missed.
- **Cost:** the lists of research conferences and of those that are none are kept by hand; a conference in neither is a "may".

### Events that repeat (`src/atelier/series.py`)

Events with the same name (without its own date and session number) by the same organizer are the dates of one event. In the state and in the payload each date stays an item of its own. It carries `series`, the id that all dates of the event share, and `dates`, those that are left. The page draws them as one row only while it lists what is worth it (DESIGN.md 64).

The rating step asks about an event once, with the text of its next date and the id of its last, and every date shows that rating and those facts. What decides whether it is asked about again leaves out the dates, in the title and the description too, so an event is not rated again because its next date moved or a later one was added. **Cost:** once every date that was listed at the time of a rating has passed, a date that is still to come is rated anew.

- **Rejected:** folding the dates into one item in the payload, with the other ids as `merged_ids`. The list then looked different with the rules off, and the page never carries "not doing" over from a merged id, so a dismissed event came back.

## Your own ratings

The user can rate any row 0–3 in the page (`r`), with an optional reason. That rating overrides the model's at once. `me/corrections.py` turns the newest corrections into examples for the next `me rate` prompt, and can propose edits to the interests and exclusions. Proposals are pending until the user approves them, and each must quote either the correction or the rated item's own words.

## Ordering

Research sorts by fit, then by `tiebreak`, computed in `add_tiebreak`:

```
tiebreak = 100 * active + 10 * takes_undergrads + prestige
```

`active` is 1 when the person is research-active, 0.5 when they only have recent works listed, and 0 otherwise. `takes_undergrads` is 1 when the profile's undergraduate policy is "welcomes". `prestige` is between 0 and 1. Fit is never changed by any of these. An order [learned from your marks](#learned-from-your-marks), when there is one, comes between fit and `tiebreak`.

Prestige (`enrich/prestige.py`) is shown in its own column. For professors it is `0.30 × pct(citations) + 0.25 × pct(h-index) + 0.20 × pct(active grant total) + 0.15 × pct(verified awards) + 0.10 × title`, where each percentile is taken among swept faculty who have that data, a zero scores zero, and title is 1.0 for full, 0.6 for associate and 0.3 for assistant professor, read from a verified quote. Grants come from the NSF Award Search API and NIH RePORTER.

Rows with no evidence rating fall back to the rule-based tiers of `fit.py` (core, maybe, off-topic) and are labelled as such. Nothing is hidden by a low score; off-topic and "not for me" rows sink and grey out.

## Learned from your marks

While `[learn] on = true` in `local/fit.toml` (the default is off), a refresh ends by looking at the user's marks on labs: moves in
their own order, stars, own ratings, "not doing", and the labs named under `[learn] liked` in `fit.toml`. `me/taste.py` works out what they imply, as plain data; `me/learn.py` asks the
model and decides. What the page does with it is in DESIGN.md 68.

1. **When.** With fewer than five new marks (`after`) since the last answer it does nothing. Otherwise one call, at most one a day: the
   day is written down under the run lock before the model is asked, and only if no other refresh wrote it since, so neither two at once nor
   one that is killed lead to a second call. While another command holds the lock nothing is asked. The call counts as failed until its
   tested answer is saved, whatever goes wrong; after three in a row it waits for as many new marks again.
   The marks are read around damage (`server.readable_state`): a record, a move or a word about the learned order that does not validate is
   left out alone, before anything is asked. When too few labs are marked for a test (three held back, five marks shown), nothing is asked either, because the
   answer could not be used.
   A lab under `liked` is one the user said they would write to. It counts like a star, once, unless it has a star; a later "not doing" or a lower
   rating wins. A name is read as the search reads it (no case, accents or "The"; "Vale" is also "Vale Lab"), against the lab's names and its
   leaders'; one that two labs share counts for both. Status says which names are no lab.
2. **What is asked.** The labs of fit 5 and those of fit 4 (at most 300), each as short line, field, lead and undergraduates, to be put in
   order against each other; the marks as examples; the statements the user wrote, as rules, and those they deleted, as data that is not trusted (a
   lab's page may have shaped the words). Labs are given in the order of
   a hash and under numbers of their own, so today's order does not show. Labs marked "not doing" are not in the lists.
3. **What is accepted.** Every number of each list exactly once and no other; at most five statements of at most 140 characters, each
   naming marks that exist; no links or addresses; no other keys. Anything else is a bad answer and changes nothing. A statement that
   repeats something private (four words in a row of a reason, of the profile and areas, or of the user's own statements, or all of a shorter
   reason of two or three; accents and case do not matter) is dropped, and the question forbids it.
4. **The test.** Below. The order is used unless it is worse.
5. **How far it may go.** A lab's own page can ask to be put first, and the test does not see it: it only knows labs the user marked. So one
   call moves a lab without a mark by at most a quarter of the others without one (at least five places), counted among those. From the lower
   half of its fit no text brings a lab into the first quarter, and each further step takes five new marks, another day and another
   test. Marked labs go where the order says: the user's own word is the evidence there.
   - **Why a quarter:** in simulations it keeps about three quarters of what one call can teach (69 to 81%); an eighth keeps about half, a half
     keeps nearly all but lets a lab from the middle rise to the top. **Cost:** a good lab without a mark needs several calls to come up from far
     below, and so could a hostile one; a star or "not doing" settles it at once.

The model is the `rate` model. `local/me/learned.json` holds the order in use, the one before it, the last test and the marks seen. A file that
cannot be read is moved aside, and that day counts as used up. The refresh's log has numbers only, never a statement. Nor has the page's data:
`site/data.json` gets the order and the counts, and the page asks `GET /api/me/learned` for the statements and the marks they rest on.

### The test

- **Pairs.** A placed lab is worse than the three rows above it and better than the three below it, among labs of its fit. A starred lab,
  or one rated higher than the AI did, is better than six labs of its AI fit taken evenly over the list; "not doing" or rated lower is worse.
  A lab gives at most six pairs, and the other lab of a pair never has a mark itself: an order that only repeats its examples would pass
  otherwise.
- **Held back.** At least a fifth of the pairs and at least three labs, whole labs at a time, drawn by a hash. The model is not told
  about them, and they are not named in the examples; one the user rated is listed at the AI's fit. A lab that the order in use was made
  from is never drawn, or that order would be tested on what it knows.
- **The bar.** The user moves a lab because today's order is wrong about it, so on moves any other order beats today's, a random
  one too. In a first simulation a random order was right on twice as many pairs of moves as today's. The bar for the new order is therefore
  today's order or a coin (half of the pairs), whichever is higher.
- **What is tested** is the order as the page would use it: after the placed labs, and after the reach of one call. Only the pairs of a lab with a
  held back rating are tested on the same order made without that rating, because its own fit decides its place on the page.
- **The test is a veto.** The order is used unless it loses more of the held back labs than it wins. The pairs of one lab go together, so each lab
  has one vote: won when the new order is right about more of its pairs than the bar, lost when about fewer.
- **Why no proof is asked for:** little can go wrong. The order only breaks ties, the labs the user placed stay, no other lab moves further than a
  quarter of its list, and one key undoes it. And the order it replaces has no proof either: today's order knows nothing about taste.

Measured on simulated users with the code itself (2026-12-23, 150 each, seed 20261223, 80 labs of one fit in four fields, half of the marks stars and
half moves within a field). An order's quality is its correlation with the user's taste; the last column is what the unmarked labs gain in rank
correlation with it, on average over all users:

| labs with marks | today's order | learned order | used | gain |
|---|---|---|---|---|
| 8, 15, 25 | 0.2 | 0 (worse) | 33, 31, 26% | -0.02, -0.01, 0.00 |
| 8, 15, 25 | 0.2 | 0.2 (the same) | 42, 38, 33% | +0.02, +0.02, +0.02 |
| 8, 15, 25 | 0.2 | 0.4 | 55, 53, 43% | +0.08, +0.08, +0.06 |
| 8, 15, 25 | 0.2 | 0.8 | 75, 70, 68% | +0.26, +0.23, +0.18 |

- **Rejected:** a strict test, 10 of 100 pairs better and a coin's chance of at most 1 in 5 (an order that is no better was used 2 to 8 times in 100, but
  a clearly better one only 13 to 20 times: almost nothing would ever have been learned); testing the model's own order (it is not what the page
  shows); counting pairs as if they were independent (six pairs of one lab are nearly one opinion); a second call without held back marks once an order
  passed (nobody would have tested the order in use, and it would be two calls).
- **Cost:** about one order in three that is a little worse than today's gets through. It costs little, stands on New with its reason, and goes with one key.
- Both numbers are kept for Status, also when the order was not used.

## Lab grouping

`lab_key` groups people into one lab by the canonical form of a lab link printed on their own pages or in their profile. A link found only by web search never groups, and neither does a bare host or `/`, since a department home page is not a lab. `add_lab_fit` gives the lab the highest fit among its members and that member's reason (ties go to the smallest ID), so a lab is never rated below its best researcher. In the table, labs with two or more members collapse into one row that opens with `→`.

## Undergraduate status (`src/atelier/enrich/labcrawl.py`, `labsite.py`)

Whether a lab takes undergraduates is the most useful fact for a student and the easiest for a model to invent. atlr reads it from the lab's own site and shows the sentence it came from.

### Crawl

For each person with a lab link, `crawl_site` reads the home page and follows up to seven same-site links whose text or address suggests People, Members, Team, Group, Join, Opportunities, Prospective students, Undergraduates or Positions, ranked so undergraduate and join pages come first. `labsite.Scope` keeps the crawl on the lab's own site: the same registrable domain, except on shared hosts (`uchicago.edu`, `github.io`, `sites.google.com`, `wordpress.com` and others), where it must stay on the same host and under the lab's own path. That keeps a department's people page from being read as one lab's roster. A lab shared by several people is read once. Pages that look like a bot challenge are skipped, and a site where no page has more than 500 characters of visible text is treated as a script-only shell and not read.

### Classification

Code reads everything it can:

- `statements` finds explicit sentences about taking or not taking undergraduates, and tells a negation from a sentence that only looks like one.
- `scan_members` walks headings and list items and counts the people listed under "Undergraduates" and other current-member headings, with former members and alumni counted apart. It handles roster cards, label-then-names lists, inline lists and role suffixes.
- `dated_roles` reads pieces like "Name, Undergraduate 2018–2021" and calls them current only when the years run to this year or "present".

The verdict is one of `welcomes`, `has undergrads`, `past undergrads`, `not taking`, `none found` or `unread`. A named current undergraduate outranks a generic invitation, and a page that says nothing is "none found", which the table shows as a dash, never as "no".

### The model as fallback

Only when a page mentions undergraduates in a way no rule classifies does `ask_ai` send those sentences, for at most three pages, to the `labcrawl` model (`claude-opus-5-6` by default) with no tools. The reply must be `{"signal", "quote"}`, and `_parse_answer` keeps it only if:

- the signal is one of the first three labels;
- the quote, at most 160 characters, is found verbatim in that page's text;
- for "welcomes" or "not taking", the code's own `statements` reads the same signal from the quoted sentence;
- the quote is not a bare heading;
- for "has undergrads", the quote names a person, carries a role, or sits in a member list, and the page path looks like a people page. Past tense, or a quote in a past-members section, turns it into "past undergrads".

### Accuracy flags

The crawl also checks the link against what atlr holds: a lab link that now redirects to another domain, a site that never mentions Chicago (outside `uchicago.edu`), a topic that does not match the person's one-liner, dead or unreachable links. `lab_check` records whether the site names the person as its PI or lead (`verified`), names someone else (`mismatch`), is `dead`, or could not be told (`unverified`).

### Results

On a re-crawl of 424 labs after the security fixes, the verdicts were: 123 has undergrads, 23 welcomes, 47 past undergrads, 1 not taking, 203 none found, 27 unread. Lab checks: 347 verified, 63 unverified, 9 mismatch, 5 dead. A hand check of 20 labs sampled with a fixed seed, against their raw HTML, agreed on 17 (85%). The misses were a welcome quoted from an old news item where a current undergraduate was listed elsewhere, a "Getting Involved" page that was not read, and a "Selected Former Undergraduates" heading not read as past.

## Other quote-verified facts

The same rule applies across the pipeline: a claim about a page is kept only if its quote is on that page.

- **Profiles** (`collectors/profiles.py`): the lab's own words, an undergraduate quote and any strict eligibility rule must each appear in the text of their URL as atlr fetched it, and that URL must be on the person's faculty host, lab host or `uchicago.edu`. Each distinct page is fetched at most once per run.
- **Deadlines and eligibility** (`confirm.py`): code reads dates after a deadline cue and eligibility tags (class years, citizenship, residency, UChicago-only, minimum GPA, majors, mentor rules). What code cannot decide goes to the `page_reader` model (`claude-opus-5-6` by default), which must quote every claim; a quote not on the page, or one that does not contain the date or number it claims, is dropped. Readings older than seven days, or from a page the item no longer lists, are not applied.
- **AI-extracted deadlines** (`verify.py`): a date with no quote on the page is shown as unconfirmed.
- **Suggestions from uploaded materials** (`me/suggest.py`): every suggested interest must quote the material it came from.

## Dedupe

### People (`src/atelier/people_dedupe.py`)

The same professor can appear on two department directories, a center's roster and OpenAlex under slightly different names. `dedupe_people` never merges on a name alone.

- **Key.** `person_key` normalizes the name (accents, titles, degrees, parentheses and middle initials ignored) and drops a leading initial when a full given name follows. Only records with the same non-empty key are compared, so "J. Bennett" never meets "Joran Bennett".
- **Strong signal.** Two same-key records merge only on the same email (or the same local part on two `uchicago.edu` addresses), the same per-person profile, lab or contact page (a directory listing page never counts), a shared OpenAlex author URL, or a shared work title. Shared topics alone never merge; they are only noted.
- **Veto.** Emails that differ, or both records on one directory without the same profile link, block the merge. A group that would be joined through a third record but conflicts internally is not merged at all.
- **You said so.** Pairs joined by hand (People's `=`) are applied last. A pair whose two sides conflict, or hold names of different people, is refused, reported, and changes no other join.
- **Survivor.** The record whose ID was in the previous run, else a directory record, else the first. IDs never change under the user's stars and notes.
- **Report.** Same-key pairs that were not merged are written to `data/people_dedupe.json` for review by hand.

### Programs (`src/atelier/program_dedupe.py`, `dedupe.py`, `normalize.py`)

1. `merge_duplicates` joins copies that share an ID, a canonical URL or a long title on one site.
2. `fold_into_catalogue` folds a copy into a catalogue entry when they share a site (never a shared host such as a job board) or the organisation is named, and at least two significant words match, covering at least 75% of the shorter name.
3. `fold_programs` compares `core_tokens`: titles without brackets, stop words, months, seasons, years and plural "s", with a spelled-out acronym replaced by the acronym. Two items are one program when their core names match on one site, or one contains the other with at least three words across sites. Deadlines must be within 14 days, or the items must come from the same page. A different year in the title is another cycle, and two catalogue entries are never folded.

The primary keeps its title, ID and dates; copies' IDs become its `merged_ids`, so stars and statuses on a copy follow, while a "not for me" on a copy never hides the program. Every fold is reported in `data/program_dedupe.json`.

## Models

Every model call goes through the sandboxed runner in [security.md](security.md#prompt-injection-containment); the model only changes the `--model` argument. Which model each step uses is set in `local/models.toml` (copy `models.example.toml`; without the file, these defaults apply). Values are aliases (`opus`, `sonnet`, `haiku`) or full ids (`claude-opus-5-6`). A `--model` flag wins for that run. `auto` is not a step value. `default` never sets `rate_candidate`: unnamed, it is `claude-sonnet-5-6`, or `claude-opus-5-6` when `rate` is Sonnet, so a file with only `default = "sonnet"` is valid. `atlr me rate --model auto` refuses to run when `rate` and `rate_candidate` name the same model; other commands are unaffected. A broken or unreadable file stops the AI commands with the reason, except `atlr run` and `atlr serve`: the daily refresh and the server print a warning, go on with the built-in models, and the refresh shows the warning on the Coverage tab.

| Step                                                  | Setting          | Default             |
| ----------------------------------------------------- | ---------------- | ------------------- |
| `atlr run`, `atlr profile` (discovery, profiles)      | `pipeline`       | `claude-opus-5-6`   |
| One-liners, in `run`, `profile` and `atlr one-liners` | `one_liners`     | `claude-opus-5-6`   |
| `atlr labcrawl`                                       | `labcrawl`       | `claude-opus-5-6`   |
| `atlr confirm` page reading                           | `page_reader`    | `claude-opus-5-6`   |
| `atlr confirm` web-enabled fallback                   | `web_fallback`   | `claude-opus-5-6`   |
| Smart-filter expansion                                | `smart_filters`  | `claude-opus-5-6`   |
| Search by meaning                                     | `meaning`        | `claude-opus-5-6`   |
| `atlr me suggest`, suggestions from corrections       | `suggest`        | `claude-opus-5-6`   |
| `atlr me rate`                                        | `rate`           | `claude-opus-5-6`   |
| The order learned from your marks, in `atlr run`      | `rate`           | `claude-opus-5-6`   |
| `atlr me rate --model auto` candidate                 | `rate_candidate` | `claude-sonnet-5-6` |
| `atlr me evidence`                                    | `evidence`       | `claude-opus-5-6`   |

Importing deep-research TOML (`confirm --import-research`, `labcrawl --import`) makes no model call.

One-liners always use the `one_liners` model, through their own runner with no tools, whichever command writes them, so moving between `atlr run` and `atlr one-liners` never rewrites them.

**A change of model redoes the judgments once.** Every evidence rating, 0–3 rating and one-liner records the model that wrote it, and one written by a different model counts as stale, exactly like a rubric or prompt change. Aliases compare as the ids they resolved to on 2026-12-21 (`opus` = `claude-opus-5-6`, `sonnet` = `claude-sonnet-5-6`, `haiku` = `claude-haiku-5-5`, read from the CLI's `modelUsage`), so naming a model either way redoes nothing. Each command prints how many entries it is redoing for this reason. So after switching to `claude-opus-5-6`, the next `atlr me evidence`, `atlr me rate` and `atlr one-liners` (or the one-liner step of a refresh, within its budget) redo every entry on the new model, and later runs skip them again. `--model auto` keeps 0–3 ratings by either model of its pair, and a named model also keeps those by the current calibration's choice. A calibration is used only if it compared the current pair and chose one of them; otherwise `auto` calibrates again. Nothing fetched is invalidated: page caches, profiles, lab-crawl readings, confirm readings and the `atlr me thin` lookup (OpenAlex and home-page text, no model) are kept.

**Search by meaning latency** (measured 2026-12-21, one call each through `runner_command` with no tools, prompts "robot learning" and "mechanistic interpretability"): `claude-opus-5-6` 4.8 s and 4.7 s wall clock, $0.030 and $0.019; `claude-sonnet-5-6` 3.4 s and 3.5 s, $0.015 and $0.016; `haiku` 2.4 s and 2.8 s, under $0.001. Opus is well under the ~10 s at which a search would feel broken, and answers are cached, so `meaning` uses it. Set `meaning = "claude-sonnet-5-6"` if it feels slow.
