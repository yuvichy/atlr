# Where atlr finds funded opportunities

atlr keeps two questions apart: **does this fit what I work on?** (fit tiers, ratings,
recommendations) and **what does it pay for?** (travel, stipend, housing, credits, prizes,
fee waivers, equipment). An opportunity can be off-topic and still worth applying to because it
flies you somewhere or gives you compute credits. This page describes how atlr finds those,
how often it looks, how it marks them, and where the gaps are.

## The `funded` flag and perks

`atelier confirm` reads each program's own page once and records, with the sentence each claim
comes from (`src/atelier/assess.py`):

| Perk         | What counts                                                                                                                           |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------- |
| `travel`     | `full` (covered, reimbursed, all-expenses-paid), `partial` (travel grants, "up to $X", subsidies) or `none` ("travel is not covered") |
| `stipend`    | stipend, salary, honorarium, paid position, hourly pay; the amount as written                                                         |
| `housing`    | housing, lodging or room and board provided or covered                                                                                |
| `credits`    | API, compute, cloud or GPU credits; the provider (AWS, OpenAI, ...) and amount                                                        |
| `prize`      | prizes, cash awards, prize pools                                                                                                      |
| `fee_waiver` | registration or application fees waived, free registration, no cost                                                                   |
| `equipment`  | laptops, hardware or kits provided                                                                                                    |

`funded` is true when any of travel (full or partial), stipend, housing or credits is present.
It is independent of fit: the site can list every funded opportunity regardless of topic.
Each item also gets the 1-5 "open to a first-year" score, so "funded and open to me" is one
filter.

Code reads the common phrasings; what code cannot read goes to the AI step (no tools, the page
text only), whose every perk must quote a sentence found on the page that names the perk.
Pages atlr cannot fetch go to the web-enabled fallback, and then to deep research (below);
those readings are marked low confidence. Details and risks: [security.md](security.md).

## Sources

| Source                                                                     | What it adds                                                                                                                                                                                  | How it is read                                                            | Refresh                                                              |
| -------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| Catalogue `opportunities.toml`, category `travel`                          | conference travel grants, conference financial aid and volunteering, travel support for events, university travel and conference grants                                                                 | curated entries, each with its official page; `confirm` re-reads the page | `confirm` re-reads each page after 7 days; the page check flags changed pages |
| Catalogue, category `ai_tools`                                             | free or discounted API, compute and cloud credits, student developer packs                                                                                                                    | curated                                                                   | as above                                                             |
| Catalogue, categories `fellowship`, `industry`, `competition`, `ai_safety` | funded fellowships, first-year industry programs with flyouts, competitions with prizes and travel to finals                                                                                  | curated                                                                   | as above                                                             |
| AISafety.com Data API (`[feeds] aisafety`)                                 | AI-safety training programs, events, funding for individuals                                                                                                                                  | public JSON API (CC-BY 4.0)                                               | every full run                                                       |
| Devpost (`Devpost hackathons` source)                                      | open and upcoming hackathons, many with prizes and some with travel                                                                                                                           | Devpost's public JSON listing                                             | every full run                                                       |
| Job boards (`eighty_k_api` and `ea_board_api` sources)                     | internships, fellowships, courses and funding calls from the 80,000 Hours job board and the EA Opportunities Board                                                                            | the public JSON each board's own page loads                               | every full run                                                       |
| NSF REU sites (`NSF REU sites` source)                                     | every active NSF REU site in the configured disciplines: REUs pay a stipend and usually housing and travel                                                                                    | NSF Award API (no deadlines: each site's page is read by `confirm`)       | every full run                                                       |
| Campus events and UChicago calendars (`[feeds]`)                           | talks and events (some free to attend)                                                                                                                                         | public calendars                                                          | every run                                                            |
| Web discovery (`atlr run`)                                                 | new UChicago pages the registry does not list yet                                                                                                                                             | sandboxed model call with web tools; every item is re-fetched by atlr     | every full run                                                       |
| Deep-research imports (`atelier confirm --import-research`)                | readings of pages atlr cannot fetch, and new programs you choose to add                                                                                                                       | a deep-research run of your own, pasted back as TOML                      | when you run it                                                      |

A full run (`atlr run`) is due every 14 days by default (`FULL_INTERVAL_DAYS`); light runs and `atelier
confirm` (budget 150 pages, 25 web-fallback calls per run) fill in between. Re-runs only read
pages whose reading is older than 7 days (45 days for a deep-research reading), so the steady
state is about one seventh of the catalogue per day.

## Gaps

- **Pages that refuse automated reading.** Some company and scholarship pages return 403 or show
  a bot check, to atlr and to the model's web fetch alike. They appear in
  `atelier confirm --unreadable`; the browser step (`fetch = "browser"`) and `atelier unblock`
  can also read them in your own Chrome.
- **Travel grants nobody lists.** Many societies announce student travel awards only on their
  conference page, a few weeks before the deadline. The catalogue covers the big ML,
  neuroscience and physics meetings; smaller ones need the conference-travel template below.
- **Credits programs change fast.** Cloud and model providers start, rename and end student
  credit programs often; the `ai_tools` entries need a periodic sweep (template below).
- **University funds.** Department and college travel funds are often on intranet pages that
  need a login; atlr cannot read those.
- **EA Global and EA Summit** have no feed; their entries are curated by hand.

## Deep-research prompt templates

Paste one of these into a deep-research run, then add the programs it finds to
`opportunities.toml`, or import readings with `atelier confirm --import-research FILE` when the
prompt came from `atelier confirm --unreadable`. All three ask for verbatim quotes, so the
same checks apply.

### Travel grants for undergraduates

> Find travel grants and travel scholarships that a first-year undergraduate at a US research
> university can apply to in the next 12 months: student travel awards from academic
> societies, foundations and companies, in any field. For each, give the official page URL,
> the organisation, the next deadline with its time and time zone as stated, who may apply
> (copy the eligibility sentence exactly), and what is covered (airfare, lodging, registration,
> per diem; copy the sentence and the amount exactly). Use only official pages, not
> aggregators. Answer as TOML `[[opportunity]]` blocks with fields `name`, `organisation`,
> `url`, `deadline` (YYYY-MM-DD), `deadline_quote`, `eligibility_quote`, `perks_quote`,
> `category = "travel"`.

### Conference travel awards and volunteering

> List conferences in [your fields, for example machine learning, physics and mathematics]
> held in the next 12 months that offer undergraduate travel awards, diversity or
> first-time-attendee grants, registration waivers, or student volunteer programs that waive
> fees or cover travel. For each: conference name and dates, official page URL for the award
> or volunteer program, the application deadline with time and time zone as stated, the
> eligibility sentence copied exactly (does it admit undergraduates? first-years?), and the
> sentence stating what is covered, copied exactly. Official conference or society pages
> only. Answer as TOML `[[opportunity]]` blocks as above, with `kind = "funding"`.

### Free credits programs

> Find programs that give students free API, compute, GPU or cloud credits (for example from
> cloud providers, model providers, GPU clouds and research programs), currently accepting
> applications. For each: provider, program name, official page URL, who is eligible (copy
> the sentence exactly; note whether undergraduates and first-years qualify), the amount of
> credits as stated, how to apply, and any deadline with its time zone. Official provider
> pages only. Answer as TOML `[[opportunity]]` blocks with `category = "ai_tools"` and a
> `perks_quote` field.
