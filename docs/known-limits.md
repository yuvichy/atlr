# Known limits

Edge cases that adversarial review found in the heuristic code and that are deliberately not
chased, none of them high severity. They are recorded here, not fixed, so that the matching is not
widened to cover made-up inputs. One line each, with the probe and what it gives. The probes are
synthetic: as of 2026-12-21 none of them changed a real item or person, except where an AI-role
entry says so.

## People identity (`people_dedupe`)

- Nickname or leading-initial holders count as one person for a personal lab root (`_one_person`): "Phillip Roe" (PI, Chemistry) and "Phil Roe" (Physics) holding `https://roe-lab.org/` merge on `page`. Requiring `same` would also drop "Kris Quill" / "Kristopher Q. Quill" and "O. Anneka Harlow" / "Osric Anneka Harlow" style matches.
- A non-root lab page shared by a PI and a same-surname member is a concrete identifier with no one-person test: "Ailsa C. Roe" and "Ailsa B. Roe" holding `https://voices.uchicago.edu/roelab/` merge on `page` (real shared path lab URLs today all join different surnames, which never compare).
- A record read off a "* Division directory" makes any shared two-segment UChicago profile path aliased, whatever the other host: a record from an "Example Division directory" at `div-a.uchicago.edu/directory/mabon-example` and a record at `dept-b.uchicago.edu/directory/mabon-example` merge across families. Narrowing it to the division's hosts would split a professor whom two departments list under the same path pattern (`dept-a.example.edu/faculty/<surname>` and `dept-b.example.edu/faculty/<surname>`).
- Contradicting leading initials agree as `same`: "X. Wenxi Oy" and "Y. Wenxi Oy" merge on one shared work title.
- A single-target nickname is a strong `same`: "Zach Tse" (a standalone given name) and "Zachary Tse" merge on one shared paper; likewise "josh", "zach", "doug", "chuck", "charlie".

## Faculty status (`src/atelier/appointments.py`)

- Departure: "She has moved to Princeton for her sabbatical year." gives `moved`. A pronoun subject counts as the person, and a temporary move reads as a departure.
- Summary emeritus: "She collaborates with emeritus professor Becky Roe." and "He works with Professor Emeritus Becky Roe." give `emeritus`. The `{ROLE} emeritus` forms have no subject check.
- Summary emeritus: "Medicare is a retired-worker program she studies." gives `emeritus`. `_SUBJECT_IS` accepts any capitalized word.
- Summary trainee: "He is a postdoc mentor in the T32 program.", "She is the graduate student advisor for the department.", "Azra Example is the postdoctoral program director." and "Azra Example is a staff scientist liaison." give `trainee`. The role word is not required to be the noun.
- Summary trainee: "Chicago is the new postdoc hub." gives `trainee`. `_SUBJECT_IS` accepts any capitalized word.
- Incoming: "She will join the faculty at Harvard in July 2027." and "He joins the faculty of Stanford University in 2027." give `incoming`. "the faculty" is taken as UChicago's.
- Incoming: "She joins the University of Chicago in January 2027 as an assistant professor after a postdoc at MIT." gives `trainee`. Any trainee word in the sentence counts, not only the "as a ..." role.
- Title: "Professor Emerita Director of the Center for X" (no comma) loses "Emerita Director" and gives `core`. The admin-emeritus strip does not need a separator before the admin word.

## Contacts titles (`src/atelier/enrich/contacts.py`)

- `find_title` takes another person's title next to the name: "Jurek Bennett Related People Becky Roe Professor Emeritus of Physics", "Jurek Bennett Lab Members Becky Roe Professor Emeritus", "Jurek Bennett Contact Email: js@example.edu See also Becky Roe Professor Emeritus of Physics" and "Jurek Bennett Research interests: optics. Becky Roe, Professor Emeritus, is a frequent coauthor." all give "Professor Emeritus". `_adjacent` allows up to 6 capitalized words.
- `find_title` takes the title before the name: "Becky Roe Professor Emeritus Jurek Bennett" gives Becky Roe's title.
- `find_page_title`: when the main content names the person with no title, the whole page is read again, nav and footer included. A page whose h1 is "Jurek Bennett" and whose footer says "Professor Emeritus" gives "Professor Emeritus". In `_by_title`, that emeritus title then beats a correct profile title "Professor".

## Opportunity dedupe

- Dedupe survivor id: when an AI-found item and a catalogue entry for the same program fold, the AI item's id can survive (live probe: an AI-found summer-lab item absorbed the catalogue entry for the same program; same program, same date, neither id tracked).

## AI role labels (`me evidence`)

Label-only: none of these hides a person or moves user state; "uncertain" still passes the default Any AI filter.

- AI role wording (`src/atelier/me/evidence.py` `rests_on_one_title`): a sure role that rests on at most one AI paper title is exported as "uncertain" unless the rater's `ai_evidence` itself names AI (`_AI_WORDS`, or `ratings.names_ai`, which covers "ChatGPT", "AI Umpires", "algorithmic"). REAL-data limit, measured 2026-12-21 on a read-only copy of local/me/ratings.json (re-rate assumed to return the stored role and evidence): 49 of 697 sure-role people would show "uncertain" instead of dev's role (an earlier count, before the `ai_evidence` exemption, was 146). It only takes effect after a re-rate. The intended ones are among them (papers on learning algorithms in physics, diffusion models, agentic markets), but so are ML methods that name no AI word: transfer learning, federated learning, active learning, self-supervised learning, multi-task learning, RNNs, learned reconstruction. Label-only: they keep their fit and stay under Any AI; they drop out of the Builds/Studies/Uses AI filters until a re-rate's evidence names AI.
- `doubtful_study` treats physics-framed learning-algorithm papers as not studying AI (probe: an invented title on contrastive relaxation in spin chains), so a "studies AI" role there exports as "uncertain". Label-only; the person stays listed.
- `_AI_WORDS` `neural net` misses the hyphenated "Neural-network" (seen in the real data: one person, fit 4, stale), so a re-rate can export that role as "uncertain". Label-only.
- `doubtful_study` at re-rate: a "studies AI" evidence phrase about how systems break down can name no `_ABOUT_AI`/`_AI_OBJECT` word (seen in the real data: one person, fit 5, stale), so the planned `--stale` run would export it as "uncertain". Label-only; it still passes Any AI.
- Export-time `doubtful_study` (measured 2026-12-21 on a read-only copy of local/me/ratings.json, dev vs this branch): exactly 2 `ai_role` values change, both studies_ai to uncertain. "adversarial" is in `_ABOUT_AI` so AI-security evidence (adversarial examples) keeps studies_ai.
## People (profiles, OpenAlex)

- Undergrad gate: the model's "welcomes" stands unless the quote is past-only, so a roster
  or bio line it labels "welcomes" stays "welcomes" (no "has" demotion: one quoted sentence
  cannot see an invitation in the surrounding text, and the demotion wrongly hit 68 real
  recruiting pages such as join-us pages). Probes: "Undergraduate Researcher in the Example
  Lab", "Ailsa is a second-year undergraduate...", "Undergraduate Students".
- Undergrad gate: the model's "not_mentioned" is never promoted to "past" by past wording
  (dev's behaviour). Of the 5 cached quotes it would promote, only one is a former lab member
  (a probe shaped like such a quote: "Pat spent the summer of 2001 as a visiting undergraduate."); the others are a
  teaching aide line, the person's own degree, or a lab at another university.
- Departure claims: career history can read as a departure and leave the summary empty
  (the claim is kept in `departure_claim` for review). Probes: "He previously joined
  Columbia University as an assistant professor and moved to UChicago in 2016.", "She joined
  Johns Hopkins University School of Medicine in 2005 and then UChicago in 2015.", "She moved
  to New York for her postdoc, then joined UChicago.", "He relocated to Hyde Park in 2012.",
  "He left Chicago for graduate school and returned in 2010.", "He is currently at Google
  DeepMind on sabbatical." (No cached summary has such a sentence: all 17 matches are real.)
- Departure claims: `_UCHICAGO_PLACE` matches the bare city, so a move to another Chicago
  institution is missed (the sentence stays in the summary). Probes: "She joined Loyola
  University Chicago.", "He is now at University of Illinois Chicago.", "She moved to Rush
  University Medical Center in Chicago." (No cached summary has such a sentence.)
- Quote dating: a bare "in|for YYYY" dates the statement, so a roster line can read "past".
  Probes: "Pat Doe (joined in 2025)", "Undergraduate RA, funded for 2024". (No cached quote
  is gated "past" by such a phrase.)
- OpenAlex (predates this branch): a directory person whose name search returns several
  same-name UChicago records gets all their works summed, and "J. Tsai" merges with
  "Jiaxu Tsai". Probe: a UChicago Medicine namesake of a directory professor who is not in
  the directory.

- Research quiet verdict: a name-search OpenAlex count (no linked author) of 0 still says
  quiet for a person with no other research evidence, and a split same-name record can cause
  that (same as dev). With any undated signal it now stays True/None; 13 live people who were
  False on dev through a weak signal are None (unknown) instead. A real zero for such a person
  shows up as quiet only once an author record is linked.

## Hand-offs (not fixed on the people branch)

- Extras dropped by downstream merges: `models.merge_extras` exists, but
  `faculty._attach`, `faculty_check._merge`, `people_dedupe` and `enrich/grants.collect_grants`
  do not call it yet. `_attach` drops a linked author's `last_work_date`
  (strict xfail in `tests/collectors/test_faculty.py`), and `collect_grants` replaces
  `grants` instead of uniting them, so an empty NIH name lookup can erase RePORTER grants.
  Same behaviour as dev; owners of the faculty, dedupe and grants packages to adopt
  `merge_extras`.
## Funded and perks (`assess.text_perks`)

- A price for housing or travel phrased with a verb not on the price list still counts as the perk: "'$1,200 housing fee.'", "'Estimated housing cost: $1,200.'", "'Airfare averages $800 round-trip.'" (travel full), "'There is a $350 travel surcharge.'", "'Expect roughly $800 in airfare.'", "'Flights from Chicago are roughly $600.'", "'Students pay their own way; flights are usually around $500.'", "'Students should budget approximately $1,500 for housing and meals.'", "'A $500 housing deposit is required.'", "'Housing near campus averages $1,400 per month.'", "'Plan on $1,200 for housing.'", "'Housing will set you back $1,200.'", "'Housing ranges from $900 to $1,400 a month.'", "'The dorm rate is $45 per night.'"
- `_PRICE_BEFORE` reads "contribute ... toward" as the applicant's price whoever the subject is (a missed perk, the conservative side): "'The program contributes $1,500 toward travel.'", "'Organizers contribute about $800 toward airfare.'", "'We contribute $500 toward travel costs for every participant.'", "'The institute contributes $2,000 for housing.'"
- `_FUNDER_AFTER` reads an organizing committee as another funder (a missed perk): "'Participants can apply for travel support from the organizing committee.'"
- A travel contribution is missed by the text reader (the catalogue's own travel tag still shows it): "'A sum to contribute toward the way back'"
- A denial anywhere in a perk's comma piece drops it, even when it denies something else (conservative): "'Campus housing and meals (amounts not stated).'"
- Self-paid travel with a hardship exception reads no travel (conservative): "'travel is self-paid, though the hosts help in cases of hardship'"
- A doubt outside an aside drops its whole segment, perks it also names included (conservative): "'$580 stipend and free housing, travel not mentioned.'", "'Funding: a 'tiny stipend', the sum not stated.'", "'Travel is typically covered.'"
- A kind a doubting segment names is claimed by no other segment of the item (conservative): "'Housing is provided. Housing details unverified.'"
- Any "only" or "most" in a segment makes its travel partial, even when it limits something else (conservative): "'Travel is fully covered, and only students may apply.'"

## Deadline times (`deadline_time`)

- A program's own start time on the deadline day becomes the deadline (the start clause is blanked before the opening check): "'The program starts January 6 at 9 AM ET; applications are due January 6.'", "'The course starts January 6 at 9 AM ET. Deadline: January 6.'", "'The cohort begins January 6 at 6 PM ET with a kickoff call; apply by January 6.'", "'The fellowship begins on January 6 at 10 AM ET, and applications close January 6.'", "'Internships starting January 6 at 9 AM ET; deadline January 6.'", "'Students starting January 6 at 9 AM ET must apply by January 6.'"
- `_after_another_date` takes a kickoff's time after an opening date: "'Applications open December 1, 2026, with a launch January 6, 2027 at 3 PM ET; due January 6, 2027.'", "'Applications open December 1 and January 6 at 3 PM ET we host a kickoff; due January 6.'"
- "open until/through <date> at <time>" closes whatever its subject (the session check is a denylist): "'Our AMA is open until January 6 at 2 PM ET; applications due January 6.'", "'The showcase is open through January 6 at 6 PM ET; applications due January 6.'", "'Ticket sales are open until January 6 at noon ET; applications due January 6.'", "'Mentoring hours run through January 6 at 3 PM ET; ...'", "'Q&A calls continue until January 6 at noon ET; ...'", "'Interviews run through January 6 at 5 PM ET; applications due January 6.'" (also campus tours, drop-in advising, panels)

## Open to a first-year (`assess._text_standing`, `assess._catalogue_standing`)

- Any "aimed at" or "tailored to" makes a class-year "no" a long shot (2), even a firm one (conservative): "'This program is aimed at juniors and seniors only.'"
- A sentence with "appears", "possibly" or "confirm whether" decides nothing in a catalogue entry's first_year reading, whatever it says (conservative): "'The deadline appears to be firm; first-years are welcome.'"
- The early-career and postdoc limits are skipped for any clause naming students, even graduate students: "'For postdocs and PhD students.'" (falls to the graduate-students long shot)

## Site (`site/app.js`)

- site/app.js `idTie`: one canonical `contact_url` counts as a shared identifier with no check
  that the page names one person, so two same-name directory records pointing at one department
  contact page would fold into one row (probe: two "Jo Doe" records, both
  `contact_url=https://dept.example.edu/contact` -> 1 row). No shared `contact_url` among the
  3184 lab records in the live data.
- site/app.js `labLinkKey`: an unnamed, unverified lab link that is a division home page still
  groups unrelated professors under one lab row on People (display only; it predates P6). Live
  data: 40 Humanities faculty share `https://artshumanities.uchicago.edu`, drawn as one
  "<first professor> lab" row. x and d on a lab row that names no lab now act on nobody
  (probe: two professors, `lab_crawl.lab_url=https://division.example.edu`, `lab_check=unverified`,
  no `lab_name` -> one lab row; x says "no name of its own" and stars no one).
