# atlr design decisions

The log of the choices that shape the interface, kept during development. Each entry gives the
choice, the alternatives that lost, and the cost.

## 1. A table, not cards

- **Chose:** one dense table per page. A header line, a toolbar, then rows.
- **Alternatives:** a sidebar + list + detail layout (felt like an afterthought next to the
  table), cards, and two-line rows.
- **Why:** the job is scanning hundreds of people and programs and comparing them. A table lets
  the eye run down one column. Nearly every pixel below the toolbar is rows.
- **Cost:** less room for long text. The details panel carries it (there are no tooltips, 13).

## 2. Column order: identity, explanation, actions

- **Chose:** who (name, department or lab), then why they are here (relevance, what they work
  on, signal), then what you can do (undergrads, status, links).
- **Alternatives:** links next to the name (splits the name from its explanation); status first
  (empty for almost every row).
- **Cost:** links sit far from the name on wide screens. Keyboard movement and ⌘⏎ make the
  distance irrelevant.

## 3. Fixed widths, one flexible column, no wrapping

- **Chose:** fixed column widths sized to real data; the "what they work on" column takes the
  rest. Text that does not fit ends in an ellipsis, and the full text is always in the panel.
- **Alternatives:** wrapping (row heights vary, which a sheet should not do); automatic layout
  (columns jump while you search).
- **Cost:** at 1280px the explanation column is short. It is written to lead with the concrete
  noun (see 7).

## 4. Density

- **Chose:** 32px rows: about 22 full rows at 1440×900 and 28 at 1920×1080 (measured in
  headless Chromium). A density setting trades this for more air.
- **Alternatives:** 44px rows (16 rows; reads like an app, not a sheet), ~30px (cramped once a
  cursor is drawn).

## 5. Keyboard first, everywhere

- **Chose:** every page is driven by arrow keys: ↑↓ rows, ←→ cells, the sidebar and toolbar
  are regions you arrow into. Single letters act on the current row (x star, s status, n note,
  d not for me), digits switch pages, ⌘K jumps anywhere, ⌘Z undoes anything, ? lists it all.
- **Alternatives:** Tab-based focus (slow across a 10-column row); vim-only keys (a learning
  wall).
- **Cost:** many bindings. The bottom line always shows the keys for the current page.

## 6. Colour means one thing, always with words

- **Chose:** ink on paper. Red is "closing soon" or "follow-up due", yellow is "worth a look",
  green with ✓ is good news (welcomes undergrads, replied). Every colour comes with a word, so
  nothing depends on colour vision. No accent blue.
- **Alternatives:** a coloured accent for focus and links (competes with the meanings above);
  icon badges (need a legend).
- **Cost:** a deliberately quiet page. The cursor is a filled cell rather than a coloured bar (12).

## 7. One ranking, one "why"

- **Chose:** a single 1–5 relevance per row, with one sentence that names a concrete project or
  paper of that person. Prestige is a separate signal, shown in its own column and used only to
  break ties.
- **Alternatives:** several scores side by side (four signals to reconcile); a weighted blend
  (you cannot say why row A beat row B); rule-based tiers (kept only to order the rows the AI has
  not rated yet; never shown as a rating).
- **Cost:** rating needs an AI pass. Unrated rows show no number instead of a guess.

## 8. Nothing is hidden

- **Chose:** filters narrow, but off-topic or "not for me" rows only sink and grey out. Every
  hidden-by-default group (for example people with no research signal) is counted and named.
- **Why:** the worst failure of a finder is the opportunity you never saw.
- **Amended (43):** nothing is hidden without a line that names it. A fold is one line that says
  what it holds and how many; Enter unfolds it.

## 9. Quote, never infer

- **Chose:** the undergrads column shows a short code (open, has, had, no, –) only when a lab's
  own page says so, and the details panel shows the sentence it came from. A page that says
  nothing is "not mentioned", not "no".
- **Alternatives:** an AI guess from the lab's size or field (plausible, unverifiable, and wrong
  in both directions).

## 10. Dark mode is its own palette

- **Chose:** a near-neutral dark grey with a trace of warmth, chosen over a warm brown (too warm)
  and a cool graphite (read as blue). The focused cell is lighter in dark mode than its light-mode
  twin is dark (2.16:1 against 1.44:1), because small steps read as nothing on a dark page (12).

## 11. Plain HTML, CSS and JavaScript

- **Chose:** a static page with no framework and no build step, a strict Content-Security-Policy
  (`default-src 'none'`, scripts from self only) and DOM writes through `textContent` only.
- **Why:** every string on the page comes from scraped web pages or an AI. Making injection
  structurally impossible beats sanitising it correctly every time.
- **Cost:** more hand-written DOM code.

## 12. Applications is its own page

- **v17 (2026-12-21):** it is now a tab of To do (To do · Applications · Done), still its own
  table and its own `#applications`; see 17.
- **Chose:** a page of its own (key `0`, under Done) with one row per application: program,
  deadline with the days left, stage, materials (your kit's own checklist, "kit · 1/3 ticked"),
  since (the day it reached its stage) and the form. Grouped in progress (by deadline), submitted
  and waiting, then results. A kit and its listing are one row; a kit means "working", and its
  To do tick and the stage move together, so To do, Done and Applications never disagree.
- **Why:** applications are ongoing work, so they get a section of their own, outside
  the to do / done pair. To do stays what needs doing; Applications is the workspace.
- **Alternatives:** a group inside To do (rejected: it is the to do / done pair again); separate
  submitted and result columns (rejected: at 1280px with the details open the program column
  fell to a few characters; the panel has both days instead).
- **Cost:** `0` no longer clears a smart filter (Esc and the `e` menu still do). atlr never
  writes or sends an application; the page only counts and links what you made.

## 13. The cursor is the cell you are on (v9, 2026-12-20)

The cursor could not be found in dark mode: its highlight was too faint. It has to be clear in both
schemes. The deep grey band across a whole Opportunities row was the opposite fault: only the place
you are at gets the deep highlight, and a lighter one than that band.

- **Chose:** the focused cell (the "place") is filled with `--focus`; the rest of its row gets only a
  whisper, `--cursor-row`, so the row can still be found. Menus, the sidebar and other one-column
  lists fill the focused item with the same `--focus`. Measured (WCAG ratios, `site/style.css`):

  |                                    | light                       | dark                        |
  | ---------------------------------- | --------------------------- | --------------------------- |
  | page                               | `#ffffff`                   | `#21201e`                   |
  | row whisper vs page                | `#f8f7f4` 1.07:1            | `#272624` 1.08:1            |
  | focused cell vs page               | `#dad7cf` 1.44:1 (was 1.56) | `#565451` 2.16:1 (was 1.58) |
  | focused cell vs its row            | 1.34:1                      | 2.00:1                      |
  | ink / ink-2 on the cell            | 9.9 / 6.2                   | 6.1 / 5.0                   |
  | dim, red, green, ochre on the cell | 5.2 / 5.8 / 5.5 / 5.6       | 4.9 / 4.6 / 5.1 / 5.2       |

  Under the cursor the dim and signal colours step one shade toward the ink (`--on-cursor-*`): darker
  in light mode (as before), lighter in dark mode (new: `#d2d0cd`, `#ffb9ad`, `#b0e0bb`, `#f2d382`),
  so every text colour stays at AA inside the cell. `tests/test_design_v9_browser.py` measures all of
  this on People, To do, Opportunities, Starred, Email list and Status, in both themes.

- **Revisits:** v16's "one cursor shade (1.56:1)" for the whole row and the cell alike. That made
  the row a deep band in light mode and, at the same ratio, a faint one in dark mode, with the cell
  inside it invisible (cell and row were the same colour).
- **Alternatives:** a bar or outline around the cell (shape is clear, but v16 removed bars at the
  user's request and an outline reads as a form field); keeping a row tint at ~1.2:1 (still a band);
  no row tint at all (on a wide screen the cell alone is hard to trace back to its name).
- **Cost:** in dark mode the cell is bright, so body ink on it is 6.1:1 rather than the 7:1 the
  other dark surfaces keep (still well above AA).
  Inside a chosen (⇧↑↓) range the cursor row keeps the chosen tint and only the cell marks it.

## 14. Nothing happens on hover (v9, 2026-12-20)

Nothing should appear on hover: details open with Enter, or are in the details panel.

- **Chose:** no `:hover` rule anywhere in the style sheet (a test keeps it so), no `title` tooltips on
  any page, and no dotted "hover for more" underline. Links keep their underline and pointer, keyboard
  focus keeps its styles, and a click still selects a row or cell.
- **Where the tooltips went:** the department's full name, the undergrads sentence and "your rating"
  were already in the details panel; the strip count's full words and the refresh button's detail
  moved to `aria-label` (screen readers) and the Coverage page; the column-header keys are in the `u`
  legend and the panel ("Who can apply" now says "No limits found on the program's page" when empty).
- **The unconfirmed date:** a quiet `~` hung in the date cell's left padding (dates still line up),
  once per row (not on "days left"); the band says "~ date not confirmed" and the panel's Date block
  says "Deadline unconfirmed". Rejected: the dotted underline (read as "hover for more"), a trailing
  "?" (dropped earlier for looking like a question), colour alone (red and ochre are taken).
- **Cost:** a little discoverability: nothing previews what a click will do. Enter and the panel do.

## 15. One order for every details panel (v9, 2026-12-20)

The details panel needed one clear order.

- **Chose:** the same order for people, programs, To do and Email list rows: who it is (name, title,
  departments, "inactive") → why it fits (Relevance, matches, why listed, why the AI picked it) →
  your status and actions (status, follow-up, note, to-do or outreach state) → key facts (what they
  work on, topics, undergrads, prestige; date, checks, who can apply) → evidence and quotes (their
  words, papers, grants, awards; source text) → related rows and links → how sure we are (profile
  checked, first seen, marks). One heading style, one spacing.
- **No fact twice:** the outreach block no longer repeats what they work on, a recent paper and the
  email (all in the person's own blocks); the saved-copy note is in the Date block, not also in
  Marks; with your own rating the AI's number is labelled "AI's fit".
- **Alternatives:** a tabbed panel (hides things, which decision 8 forbids); facts before status (the
  status buttons were found below the fold on long profiles).

## 16. Prestige, inactive researchers, opportunity types, one rating scale (v9, 2026-12-20)

- **Prestige:** the details panel shows the 0–1 score, "only breaks ties between equal fits", each part
  that counted (e.g. "citations · 24,811 citations (88th pct) · +0.26") and one quiet line naming the
  parts with no data. No hover.
- **Inactive:** most people are active, so only the others need a mark. On 2026-12-20 `research_active` is true for 1,577 of 1,863 people, unknown for 286,
  false for none, so only `false` is marked: the quiet faculty word "inactive" leading the department
  cell (the same slot as "unverified"), and "inactive (no recent research found)" on the panel's first
  line. Unknown is not marked (unknown is not inactive).
- **Opportunity types:** 608 programs carry `opp_type` (internship 98, fellowship 96, grant 66, …,
  hackathon 27, bootcamp 22). Opportunities gets a 112px "type" column (short words of at most 12
  characters: "travel grant", "first-year", "research"); the panel's first line has the full label.
  Sorting by the column groups the types and the search box matches them ("hackathon"). Types
  "other" or missing fall back to position / funding / event. With the panel open the column drops
  before "who can apply" (the panel says it). Rejected: a type dropdown filter (a new control for
  what sort + search already do).
- **One rating scale:** `r` now rates 1–5, the fit's own scale with its own words (1 off-topic,
  2 loose link, 3 some overlap, 4 strong overlap, 5 core; `atelier/me/evidence.py`). Stored as
  `mine_fit`; a rating saved as `mine` (0–3) loads as 1, 2, 4 or 5 and is saved back as `mine_fit`;
  the server accepts both and `atelier me` reads both. "unrated · rule-based guess" is gone: a row
  nothing rated shows no number. Rejected: reusing `mine` with a 1–5 range (1, 2 and 3 are valid on
  both scales, so old values could not be told apart).

## 17. The sidebar: six places, tabs inside, Due soon below (v17, 2026-12-21)

The sidebar looked unplanned, because most of it was empty.
A page that belongs to another page should live inside it: stars of people with People, the lists of
things to do together. The number boxes said nothing, and icons do more. In the Mac app the window
buttons sit inside the page's own top bar, clear of the logo.

- **Before (measured, 1440×900, headless Chromium):** ten entries with number boxes in an order
  that read as unconsidered (1 2 9 0 3 4 5 | 6 7 8); the column's content ended at y=420 and
  451px of blank sat above "? keys" (fill 0.48; 0.55 at 1280×800, 0.40 at 1920×1080). A wrapping
  "refreshing now (collect: browser pages)" line pushed the header around.
- **Six destinations.** People · To do · Opportunities, a rule, Status · You · Settings. Subsets
  became tabs of their parent: People has All · Starred · Email list (both are people), To do has
  To do · Applications · Done. Applications stays a separate tab and table, never merged into the
  to-do list (12: it is no part of the to do / done pair). Every tab keeps its page id,
  panel and `#fragment`, so old links, `?view=`, ⌘K and the Mac menu still land.
  Rejected: keeping ten sidebar entries with group labels (the first plan of this round; it
  answered the empty space but not where stars of people belong); the tabs as indented sidebar children (still sidebar clutter; the user asked for them
  inside the page).
- **The tab row** is one quiet 34px row above the toolbar, only on People and To do. The tab you
  are on is ink, weight 600, with a 2px ink underline; the others ink-3 (5.74:1 light, 7.96:1
  dark). Counts sit beside the tabs that are subsets (Starred 4, Applications 7); the first tab's
  count is already in the sidebar. The row is the title there, so the toolbar's page title steps
  aside (`sr-only`: still read out). It is a header row like the others: ← → between tabs, Enter
  opens one and keeps focus on the row, ← from the first tab reaches the sidebar. `{` `}` step
  tabs from anywhere but a text box. Rejected: `[` `]` (taken: they step smart filters on People);
  the tabs inline in the toolbar (measured: the People toolbar already overflows at 1280 and 1440,
  so there is no room); hover styles (14). Cost: one 34px row on those two pages, about one table
  row at 900px.
- **Keys in visual order.** 1 People · 2 To do · 3 Opportunities · 4 Status · 5 You, and Settings
  on `,` (⌘, everywhere on the Mac). 0 and 6–9 open nothing now. A one-time "Keys changed" notice
  (the x-stars mechanism, `atelier.notice.keys.v2`) tells anyone with saved state; both notices at
  once say both. Rejected: mapping the old Starred/Email keys (4, 5) to their tabs (they collide
  with the new Status/You; sequential keys were the point).
- **Icons instead of number boxes.** 16px monochrome line icons drawn with `createElementNS` in
  `ds.js` (people, checklist, compass, pulse, person, sliders), stroke 1.25 in `currentColor`: ink
  on the current page, ink-3 elsewhere, so they never out-shout the label. Rejected: an icon font
  or SVG files (CSP and one more asset), emoji (colour, platform-dependent), keeping the digits
  (they told a reader nothing; the keys are in `aria-keyshortcuts` and the ? sheet). Counts
  stay only where they inform: People's total, To do's open count, Status's "N to check" (22).
- **Due soon fills the column.** Under the pages, on every page: To do's next 7 days (`tdGroups`,
  the same groups as the strip and list, not a copy of the logic), follow-ups due (`dueFollowUps`,
  the Email list's rule) and applications in progress due within the week that To do does not
  already hold. One 26px line each, soonest first: "now" (a follow-up already due), "today",
  "1d" … "7d", then the title, ellipsised. Red only within 24 hours and for a due follow-up, as
  elsewhere. app.js measures the space and shows only whole rows (never a scrollbar, never a cut
  row), at most 12, then "+N more → To do"; empty, one muted "nothing due this week". The rows are
  in the sidebar's keyboard model: ↓ past the last page enters them, ↑ ↓ move, ↑ from the first
  returns to your page, Enter opens the item with its details (a kit opens on To do, an
  application on Applications with the panel, a program or person at its row with the panel).
  Focus is the v9 cursor fill; nothing on hover. Rejected: a cap of 6 (at 1920×1080 that left
  ~500px blank again); a scrolling list (the sidebar must never scroll); a second copy of the
  week's logic.
- **The date and refresh moved to the foot,** one 12px line beside a bare "?" (the key line
  already says "? all keys"): "updated Dec 20", or with the local server the refresh state in
  short words ("refreshing…", "! not refreshed 3d", "! refresh failed"). The server's whole
  sentence and the year are read out (aria-label) and on Coverage; Enter still opens Coverage.
  Rejected: the server's sentence with an ellipsis (it cut the useful part); wrapping (the old
  problem). Cost: the full refresh sentence is no longer on screen; it is one Enter away.
- **The Mac window.** No separate title bar: full-size content view, transparent title bar,
  hidden title (`window.title` stays "atlr" for the Window menu and Mission Control; the frame key
  stays `AtelierMainWindow`). The app adds "atlr-mac" to the user agent
  (`applicationNameForUserAgent`); theme.js, before the first paint, sets `html.in-mac-app`. The
  traffic lights keep their native 28px row to themselves; the brand starts below it (sidebar top
  padding 34px = 28 + the 6px rhythm) on the sidebar's one left edge, x=14, which the nav icons,
  Due soon rows and the foot share; the jump box's border sits on the same edge. Rejected: the brand
  on the buttons' row after a gap (it reads as a window title, and right-aligned it fought the
  counts' column); pushing the whole top bar down (only the sidebar needs the room; the top bar
  starts at y=0 in both modes). Folded below 1180px the app's column is 78px, not 56, to hold the
  ~70px of buttons. A transparent `DragStrip` over only the sidebar's top row (width 184/78, height
  the buttons' container, 28) moves the window and follows the system's double-click setting
  (zoom, minimize, nothing); the top bar's controls stay clickable. Cost: the window can be dragged
  only by that strip (the web view takes every other mouse-down). The View menu mirrors the
  sidebar: People ⌘1, To do ⌘2, Opportunities ⌘3, Status ⌘4, You ⌘5, each page's tabs indented
  under it without a key; Settings… is ⌘, in the atlr menu, where macOS puts it (so View's
  Settings has no key). ⌘0 is Actual Size alone again. Not verifiable headlessly: the real
  window (button positions, drag, double-click); the in-app CSS is screenshotted in Playwright
  with the buttons drawn as an overlay at their standard positions.
- **Measured after (demo state: 7 stars, one application planning, one follow-up due, real
  data.json of 2026-12-20, clock 2026-12-21 10:00 Chicago):** sidebar content ends at y=550 with
  9 Due soon rows; fill 0.71 at 1280×800, 0.63 at 1440×900, 0.52 at 1920×1080 (was 0.55 / 0.48 /
  0.40). The rest of the column is the Due soon region itself, so it grows with what is due (up to
  12 rows) instead of being dead space. Contrast: group label "Due soon", the "1d" column, the
  inactive tabs and the foot are ink-3, 5.74:1 on white and 7.96:1 on the dark page (tested ≥4.5 in
  both, `test_quiet_labels_still_read`); the current page's tint is 5.18:1 / 5.88:1 for ink-3.
- **Still weak:** with little due, 1920×1080 still shows ~500px of quiet space under the list. A
  candidate is "Closing this week" from the Opportunities you have not starred (the cannot-miss
  case), not built in this round.

## 18. A calmer cursor: soft fill and a foot rule (v18, 2026-12-21)

In dark mode the cursor was a flat mid-grey block behind an em dash: ugly, and too strong a contrast.

- **Before (measured):** dark focused cell #565451, 2.16:1 off the page and 2.0 off its row
  (#272624, 1.08:1), so the cell read as a pasted slab, worst on an empty or "—" cell where no
  text explains the block. Light: #dad7cf 1.44:1, row 1.07:1.
- **Chose:** a soft fill plus a 2px rule in ink-3 along the foot of the focused cell
  (`--cursor-mark: inset 0 -2px 0 var(--ink-3)`). Dark: cell #3e3d3b, 1.50:1 off the page,
  1.32:1 off its row; row #2b2a28, 1.14:1, so the eye finds the row first, then the cell. Light:
  cell #dcd9d1, 1.41:1 (1.32:1 off its row); row unchanged at 1.07:1 (a deeper band
  had been too heavy). Warm-neutral greys (OKLCH chroma 0.0037, hue 85), no blue. The same mark
  is on every cursor (sidebar, Due soon, menus, the jump box, Status/You rails) so the sidebar's
  focus stays distinct from the current page's tint (1.11:1 apart in dark; the rule does the work).
- **Text on the cell:** dark ink 8.7:1, ink-2 7.1, dim (on-cursor ink-3) 7.0, red 6.6, green
  7.3, ochre 7.4; light ink 10.0, on-cursor ink-3 5.3, red 5.9. The rule is a focus indicator at
  4.1:1 (light) and 5.3:1 (dark) against the fill, above the 3:1 non-text minimum.
- **Rejected:** a lighter flat fill alone (at ~1.4:1 an empty cell nearly vanishes: you lose where
  you are); a left edge (reads as the row bar rejected in v9; `test_there_is_no_left_bar`);
  an outline box (the existing "outline" cursor style, kept as an option; busier on links); a
  faint rule (#9a968e etc.: under 3:1 on the fill, so it fails as a focus indicator).
- **Checked on:** an empty cell, a "—" cell, a link mark (⌂, the rule sits under the 16px slot)
  and an ellipsised cell, at 1440 in both themes (before/after crops in the screenshot folder).
- **Cost:** one more visual element on the cursor; the "outline" style drops the rule
  (`--cursor-mark: none`).

## 19. Starred opportunities are pinned on top (v18, 2026-12-21)

Starring an opportunity seemed to do nothing. A starred one should go to the top of its page.

- **Found:** the star was saved (x on an Opportunities row stores `star: true` and draws the x),
  but the row stayed in its date group and the only other feedback was for screen readers, so on
  a long list it looked like nothing happened.
- **Chose:** a "Starred" group at the top of Opportunities, always on (not behind "starred
  first", which is now hidden on Opportunities and stays on People), soonest deadline first,
  undated last. Only programs: a starred person's "email X" to-do keeps its own place. Not for
  me wins over the star (the row sinks, it is not pinned). Unstarring puts the row back in its
  date group.
- **The cursor keeps its place** (as x does everywhere since v7b) and the status line says where
  the row went: "Starred · pinned to the top, under Starred" (or "Unstarred · back in
  its date group"). Rejected: the cursor following the row to the top (you lose your place in a
  long list and cannot star the next row with one more x; triage goes down the list).
- **Cost:** a row you star leaves the screen when you are far down the list; the line says where
  it went and ⌘Z brings it back.

## 20. Done is a section of To do, not a tab (v18, 2026-12-21)

To do and Done belong on one page, as two sections.

- **Chose:** the To do page lists what is open (Due today, tomorrow, … Missed, as before), then a
  "Done N" section in the same table: everything finished (ticked to-dos, submitted applications
  and results, people who replied or met you), newest first. Each row has one shape: ✓, what,
  its status word (done, submitted, result, replied, meeting) and the day it finished. A ticked
  to-do's ✓ is a stop, so x or Enter there unticks it, as before. The newest 5 show; a fold row
  ("▸ N older · Enter lists them") lists the rest. h (hide done) hides the whole section.
- **Tabs:** To do now has two, To do · Applications. `#done` (old links, the Mac menu's View >
  Done) lands on To do with the cursor on the newest finished row; the address becomes `#todo`.
  Applications stays its own tab: it is a different table (stages, materials), not a list of
  finished things.
- **Rejected:** keeping the old three groups (Applications / To do / Email list) inside the
  section (three headers for a few rows; one newest-first list answers "what did I finish
  lately"); showing every finished row (after a term the open list would sit above a long tail;
  5 covers about a week); keeping the Done tab as well (two places for one list).
- **Cost:** the old Done page's per-kind grouping is gone; the status word says the kind. The
  ticked to-do's row now shows the day it was finished instead of its deadline.

## 21. One "not doing" mark for every row (v18, 2026-12-21)

It should be easy to mark any row, of any kind, as one you are not doing.

- **Chose:** d on any row marks it not doing: a person (People, Starred, Email list), a program
  (Opportunities), a to-do (To do, and its Done section to take it back), an application
  (Applications, the listing and its kit together) and a Due soon row (the thing behind it;
  the focus stays in Due soon). The details panel has a "not doing (d)" button, pressed while
  marked; from the panel the row's section opens so the row stays under the cursor. d again
  or ⌘Z takes it back.
- **Where it goes:** out of its group into a folded "Not doing (N)" row at the foot of the page
  (Enter or → lists, ← folds; a search lists it). On To do it is finished as "skipped" in the
  Done section (– instead of ✓). On Applications the fold reads "Not applying (N)". It leaves
  Due soon, follow-ups and the counts (Starred, Applications, To do).
- **Not doing wins over a star:** a starred program marked not doing is not in Opportunities'
  Starred group; a starred person marked not doing folds on Starred and Email list too.
- **Data:** stored as `nfm`/`nfm_at`, v7's "not for me", so saved state, exports and the v1
  migration (`notforme`) keep working; only the words changed ("not for me" is gone from the UI).
- **The line says where the row went**, without an undo hint: "Not doing · moved to Not doing at
  the bottom", "Not doing · moved to Done, marked skipped", "Not applying · moved to Not applying
  at the bottom", "Back in its place". The coordinator's draft had "· d undoes"; that conflicts
  with v7b's rule (no message carries "again" or "undoes"; `test_no_message_carries_an_again_or_undo_hint`),
  and the older rule was kept. v18's star line lost its "⌘Z undoes" for the same reason.
- **Rejected:** greying in place (v7: the row stayed in its group, greyed; on a long list that
  read as nothing happening, as with the star in 19); hiding outright (nothing is ever hidden:
  the fold says how many and lists them); a separate Not doing page (one more place to look).
- **Cost:** a marked row leaves the screen; the fold row and the line say where it is.

## 22. Design QA pass on v17/v18 (2026-12-21)

An independent review of the sidebar, cursor, Done and not-doing work, on a copy of the real
data (2026-12-20 `data.json`, the live tracking state) served headless at 1280×800, 1440×810/900
and 1920×1080, light and dark, plus the Mac overlay (`atlr-mac` user agent, traffic lights drawn
at x = 14–66, y = 8–20). The checklist: a sidebar that
uses its space, the deep highlight only on the place you are at, a cursor that is not too stark,
nothing on hover, To do and Done on one page as two sections, and a logo that stays clear of the
window buttons. Before/after crops were kept with the session, not in the repo.

- **The deadline column vanished below 1180px (bug).** The sidebar's Due soon section had
  class `due`, and so does every Applications deadline cell (`td.due`): the sidebar's rules gave
  each deadline cell a top border (a brighter rule segment on every row, visible in dark) and,
  folded, `display: none`, so stage, materials and since slid one column left under the wrong
  headers. **Chose:** rename the section `due-soon`. A scan of every `cell("…")` class against
  the style sheet's unscoped selectors found no other collision. Rejected: scoping as
  `nav .due` (leaves the same trap for the next table column named "due"). Test:
  `test_the_deadline_column_is_drawn_whole_at_every_width` (fails on the old class).
- **Done's columns were labelled "due" and "left" (bug the builder named).** **Chose:** the
  Done group row names its own columns, "status" over the status word and "finished" over the
  day, in the cells' own boxes (same x and width, same alignment; 12px ink-3, 5.74:1 / 7.96:1).
  Rejected: renaming the table's header to "due · status" (two meanings in one label); a second
  header row (34px for one word each); blank headers (the values would still sit under "due").
  Cost: none visible; the group row was already there.
- **Cursor: cell 1.32:1 off its row in both themes, a touch weak.** The target was a cell that
  is clearly visible but soft, 1.35–1.5:1 against a barely tinted row. **Chose:** light cell
  `#dcd9d1` → `#d8d5cd` (1.47:1 off the page, 1.37:1 off its row; row unchanged at 1.07);
  dark row `#2b2a28` → `#292826` (1.11:1 off the page, was 1.14), cell unchanged `#3e3d3b`
  (1.50:1 off the page, now 1.36:1 off its row). Both themes now have the same cell-to-row
  step. Text on the light cell: ink 9.7, ink-2 6.0, on-cursor ink-3 5.1, red 5.7, green 5.4,
  ochre 5.5; the ink-3 foot rule 3.9:1 on the fill (≥ 3:1 for a focus indicator). Rejected:
  a deeper dark cell (2.16:1 is too strong a contrast); a deeper light row (a band
  across the row was too heavy before). `test_the_cursor_is_the_cell_and_the_row_only_whispers` now
  pins 1.35–1.5 for cell vs row.
- **The sidebar was still 55–67% blank with real data.** On 2026-12-21 only one thing was due
  this week (one catalogue course, 6d), so Due soon held one row: fill 0.45 / 0.44 / 0.33 (1280 /
  1440 / 1920). v17 named the candidate: "Closing this week" from the Opportunities you have not
  starred (no opportunity should be missed). **Chose:** the whole rows left over after Due
  soon (never at its expense; the "+N more → To do" row still wins) hold a "Closing this week"
  label and the programs closing within 7 days that are not starred, not marked not doing, not
  passed, not ineligible and not talks (the lead line's `nextDeadlines` rule), soonest first,
  then "+N more → Opportunities" if they do not all fit. Never red: red means yours and urgent,
  and these are not yours yet. The label is `aria-hidden` and not a stop (↓ skips it; each row's
  label says "closes in N days"). Enter opens the program with its details; d marks it not
  doing. Fill after: 0.68 / 0.68 / 0.50, and the rest is honest (nothing else closes this week).
  Rejected: a 14-day window (two different "soon"s in one column); the fit filter (the sidebar
  would change with a page's control); a scrolling list (v17: never scroll). Cost: up to ~7
  more lines in the sidebar that are not commitments; when the week is busy, Due soon takes the
  room first and Closing disappears. Test: `test_closing_this_week_fills_the_rows_due_soon_leaves`.
- **↓ through the sidebar fell into Status (bug, also on HEAD before v18).** ↓ from
  Opportunities shows Status; its server data arrived afterwards and redrew with focus, pulling
  the cursor out of the sidebar into the orphan rows, so the next ↓ walked Status instead of
  reaching You. **Chose:** the late redraw keeps the focus where it is unless it was already on
  Status (or nowhere). Test: `test_stepping_through_the_sidebar_keeps_the_focus_in_the_sidebar`.
- **Starred passed rows sat on top of Opportunities.** All five of the user's stars were past
  their date, so the top of the page was five "passed" rows above eight closing this week.
  **Chose:** within Starred, open dates soonest first, then undated, then passed. Rejected:
  dropping passed stars into Passed (the user starred them; the star should still hold them
  together). Test: `test_a_starred_opportunity_whose_date_passed_sinks_below_the_open_ones`.
- **Small ones.** Applications' "Dec 20 · closed 1 …" was cut at every width: now "Dec 20 ·
  closed" (the date says when) and the column 168 → 184px so "in 120 days" fits. To do's band
  said "nothing left to do" above a Missed group: now "nothing due · 2 missed". The "~" of an
  unconfirmed date touched the focused title's fill on To do (the date column follows the wide
  title): 16px left padding there, header included. People's "ug" column had 0 padding, so
  "open" touched the focused name's fill: 8px on the left (the 52px column still holds "open").
  the hints of the AI's picks still said "d dismisses it for good" (v21 made d reversible): now
  "x stars it (it joins To do) · d marks it not doing".
  Folded below 1180px the brand was left-aligned while the icons are centred: 8px off their
  axis in the Mac's 78px column. It is centred now (on the icons' axis, x = 38.5, and under the
  window buttons' group); unfolded it stays on the shared x = 14 edge.
- **Judged fine:** no `:hover` rule and no `title` tooltips (grep and the existing test);
  brand at x = 14, y = 34 in the Mac window, 14px under the buttons and on the icons' edge,
  with the tab row's words level with the buttons; icons 16px, one stroke, ink-3 / ink on the
  current page; every quiet text colour measured is ≥ 5.18:1 light and ≥ 5.88:1 dark (group
  counts, headers, Due soon, foot, Done rows, the done strike-through title at ink-3 5.74:1).
- **Taste calls made while the user was away (each easy to revert):**
  - Status's sidebar count says "N to check" (was "N to do"): it sat right under To do, which
    showed no count, and read as To do's. Rejected: dropping the count (it is the one signal
    that Status needs you); "N issues" (most are harmless orphan records).
  - Closing this week under Due soon (above): kept, for the reasons given.
  - The toolbar row on To do and Applications holds only "…" (~50px) since the tab row took the
    title. Left as is: removing it moves the sticky header, the band and every scroll test, and
    the "…" menu needs a home; a candidate is to put "…" on the tab row's right and drop the
    row on those two pages. Cost of waiting: one row of height on two pages.
    Done in v19 (27).

## 23. Deadlines at their own hour, in your time zone (v19, 2026-12-21)

A deadline at 11:59 PM "anywhere on Earth" falls on the next morning in the US, so the page shows local time.

- **Chose:** when a program's page states the time and zone (`assessment.deadline_at`, an ISO
  instant with offset), every place a deadline is read uses that instant in the viewer's own
  zone: the date cell says "Dec 21, 6:59 AM" (Jan 10 11:59 PM AoE seen from New York is the next
  morning), days left, the date groups, the sidebar's Due soon and Closing this week, To do's
  buckets and "Nh left", and "passed" (a deadline whose hour went by this morning is passed now,
  not "today"). `recommend._days_left` counts to the same local day on the machine, so red and
  "closes Jan 11" agree with the page. Without an instant nothing changes (the date alone, due at
  the end of its day).
- **The words behind it** sit in the details' Date block, not on hover (14): "Closes Dec 21,
  2026, 6:59 AM EST (your time)", the page's own sentence as a quote ("Applications close
  December 20 at 11:59 PM AoE.") and `deadline_note`, what was assumed, in dim.
- **Width:** the date column is 96px for a date and 148px when any row on screen has an hour
  ("Dec 17, 12:00 PM" measured at 141px with padding; a test checks no date cell is cut). The
  extra 52px comes out of the flexible item column, only while such a row exists.
- **Rejected:** showing the page's own zone ("11:59 PM AoE": the very confusion this is to end);
  both zones in the cell (two times to read on every row; the panel has the source sentence);
  a time column of its own (an empty column on most rows); rounding to the day (an AoE deadline
  would be a day early or late depending on the reader's zone).
- **Cost:** on rows with an hour the item column is 52px narrower; the hour depends on the
  machine's clock zone, so a screenshot from another zone reads differently (as it should).

## 24. "Open to you": how open each program is to a first-year (v19, 2026-12-21)

Each program should say how open it is for somebody in their first year: one for senior professionals
is no real option.

- **Chose:** an "open" column on Opportunities, right after "days left", reading the 1–5 of
  `assessment.open_score` as the digit and one short word: "5 open", "4 likely", "3 ?",
  "2 stretch", "1 no". 5 is green (good news, 6), "?" is ink-3 (nothing stated), the rest ink-2.
  92px holds "2 stretch". The column drops out when no row on screen has a reading (old data),
  and its priority (1.2) keeps it over "type" when the width runs out.
- **Low confidence** (atlr could not find the model's quote on the page, or only the catalogue
  said it) is the same quiet "~" as an unconfirmed date, hung in the left padding, so the digits
  still line up. Not on "3 ?": that already says "we don't know" (1,430 of 1,722 readings on
  2026-12-21 are catalogue "unclear"; a "~" on each would be noise).
- **Keyboard:** the sort menu has "open to you" (most open first, again reverses), and `y`
  ("1st-years only") now trusts the page's reading when it says something (4–5 kept, 1–2 not)
  and falls back to the listed class years for "?" or no reading.
- **Details:** an "Open to you" block before "Who can apply": "1 of 5 · not open", the reason,
  the page's sentence as a quote, citizenship on its own line (never folded into the score), and
  "~ low confidence: …" saying which kind.
- **Rejected:** the bare digit (next to the fit digit, two unlabelled 1–5s in a row read as one
  scale); five dots (unreadable at 13px and no word for the "?" case); colouring 1 red (red means
  closing soon, 6); hiding "1 no" rows (8: nothing is hidden; `y` narrows on request); the user's
  own slang for 1 (opaque to anyone else reading the screen).
- **Cost:** 92px on Opportunities, taken from the flexible item column.

## 25. Funded is a tab of Opportunities (v19, 2026-12-21)

Programs that pay for travel, expenses or usage credits are worth seeing whatever their fit, so they
get a tab of their own.

- **Chose:** a second tab on Opportunities, Opportunities · Funded, in the v17 tab row (the same
  row People and To do have; `{` `}` step it, ← → and Enter on the row, `#funded` opens it, its
  count beside it). It lists every program whose page says it pays for travel, a stipend,
  housing or credits (`assessment.funded`), whatever its fit: the fit filter does not apply and
  nothing folds under "everything else". Search and `y` still narrow it. It is the same table,
  cursor, groups (Starred, Closing this week, … Passed) and keys as Opportunities: under the hood
  it is Opportunities in a funded mode (`ui.funded`), as `#done` is To do's last section (20), so
  x, d, s, f and the panel behave exactly as they do one tab over.
- **Perk chips:** a "covers" column after the item, words in the who-can-apply tag style, travel
  first and in ink, the rest ink-2: "travel", "travel (part)", "stipend $1,500", "housing",
  "credits AWS", "prize $500", "fee waived", "equipment". A perk the page denies ("travel is not
  covered") is not a chip. The column sorts "travel first" (full, then partial, then none).
  The details panel's "Pays for" block lists each with the page's own sentence.
- **Rejected:** a toggle in the toolbar (the People and To do toolbars already overflow at 1280,
  17; a toggle hides its state in a "[x]" that is easy to miss, while a tab with a count says
  there is something there); `[` `]` (those step smart filters on People, 17); a separate page in
  the sidebar (a seventh destination for a subset of one, which 17 moved into tabs); perk chips on
  the main Opportunities list too (on 2026-12-21 no reading is funded yet and the column would be
  empty; the panel shows "Pays for" on every tab).
- **Cost:** `3` and the tab row's first tab always land on plain Opportunities (the funded mode
  is not remembered across pages, like People's tabs). The tab row now also shows on
  Opportunities: one 34px row, about one table row at 900px.

## 26. Not enough public info is "?", and "moved" is a faculty word (v19, 2026-12-21)

- **"?" fit:** a rating whose text described no work (`evidence.fit` null with
  `evidence.insufficient` true; 1,065 people on 2026-12-21) shows "?" in ink-3 in the fit cell
  and "? · not enough public info to rate the fit" with the rater's reason in the details. It
  sorts with the unrated rows (by the rule-based order), never as a low fit. Rejected: a blank
  (reads as "not rated yet", which is untrue and hides that the rater looked); 1 (absence of
  evidence is not a poor fit: it would sink people who simply have a thin web page); a word in
  the cell ("thin", "n/a": 64px holds it, but every other fit cell is one character). A null
  `lab_fit` (all of a lab's members insufficient) adds no "Lab fit" line.
- **"moved":** a person found only through OpenAlex with no recent UChicago work
  (`faculty_status` "moved") gets the quiet word "moved" leading the department cell, like
  "unverified", and sits in the "not current UChicago faculty" fold with them. "non-tenure line"
  gets its own word too (it fell back to "not current faculty", which is wrong for a lecturer).
- **rank_group** (0 core, 1 appointment elsewhere or part-time, 2 unverified or moved) is shown
  by those same words; it is not used as a sort key, so a strong fit is never pushed under a
  weak one by its group. Note: the existing fold of "not current UChicago faculty" (since v16)
  already sets non-core people apart below the core list; this pass leaves that as it was.
- **Cost:** none visible beyond one character per thin row.

## 27. Design QA nits from 22, closed (v19, 2026-12-21)

- **Sidebar titles cut hard.** Due soon and Closing this week rows had ~124px for the title
  (about 17 characters at 12px), so "Neuroscience summer…" said little. **Chose:** a title takes
  a second line before its ellipsis (`-webkit-line-clamp: 2`): one-line rows keep 26px, two-line
  rows are 42px. The fill is now measured: rows go in while the whole row fits, and when one
  does not, rows come back out until "+N more" fits; still never a cut row and never a scrollbar.
  Rejected: a smarter abbreviation (dropping "(Summer 2027)", years, "Program": guesses about
  which words matter, and it fails on the titles that are long for real); a wider sidebar (184px
  is the layout's one fixed column; every page would lose the width); the full title on hover
  (14). Cost: a busy week shows fewer rows (each long title takes 1.6 rows).
- **"Next 7 days / missed" repeated the Missed group.** The strip's muted "missed" line listed
  the same items as the Missed group right below it. **Chose:** drop the line; the band keeps
  the count ("nothing due · 2 missed") and the group lists them. Rejected: dropping the Missed
  group instead (the group is where you act on them: d, x, Enter).
- **The toolbar row on To do and Applications held only "⋯".** **Chose:** the right-hand group
  ("⋯" and its rare warnings: disk note, retry server, start fresh) moves to the right end of the
  tab row on those two pages, reached by → past the last tab, and the toolbar row folds to
  nothing (its sr-only page title stays, read out). Everywhere else it is back at the toolbar's
  end. The list gains 40px (more than one row at 900px). Rejected: a "⋯" in the band (the band
  is information, not controls); dropping the menu there (export, import and appearance must be
  reachable from every page).
- **"no refresh yet" with data on the page.** With the local server but no refresh record, the
  foot said "no refresh yet" although the page showed data from a run. **Chose:** "updated
  Dec 21, 9:00 AM", from the data's own `generated_at` (the last run), with "no refresh recorded
  yet; data from the last run, …" read out. "no refresh yet" stays for a page with no data.

## 28. Funded also reads the catalogue (v19, 2026-12-21)

With real data the Funded tab (25) was empty: no page reading is funded yet, while the
catalogue already marks funding.

- **Chose:** Funded = the page reading says funded (`assessment.funded`) OR the catalogue marks
  travel (`category = "travel"` or a "travel" field) OR usage credits (`opp_type =
"credits_tools"`; usage credits are part of the request) OR a grant (`paid = true` on a funding-kind
  entry: grants, scholarships, travel funds, funding fellowships). Chips come from the reading
  first; the catalogue adds "travel", "credits" or "grant" only for kinds the reading does not
  mention, so a page that says "travel is not covered" wins over the catalogue's tag. The
  details' "Pays for" marks those "from the catalogue entry (no page reading says so yet)".
- **Not funded:** `paid = true` on a position (research programs, internships: 224 of the 400
  paid entries). Their pay is a wage for a job, not "expenses paid"; with them Funded would be
  most of the catalogue and stop meaning "free travel, grants, credits". Search or `y` on
  Opportunities still finds them.
- **Measured** (site data of 2026-12-21 09:00, headless, read-only copy): 230 rows, 223 open
  (7 passed); chips travel 99, grant 143, credits 22; 142 have no date yet. The 691-entry
  catalogue on dev marks 301 entries by the same rule.
- **Rejected:** `paid` alone (above); `category = "ai_tools"` (tools, not all with credits;
  `credits_tools` is the specific type); waiting for page readings (the tab would stay empty
  for days, and the catalogue facts were read from the official pages).
- **Cost:** catalogue chips have no quote; the panel says where they came from.

## 29. The top model for every judgment, set in one file (2026-12-21)

Quality comes before cost here: the best model for every judgment. The model calls were
hard-coded to small models: Haiku for page reading, lab-site sentences and search by meaning,
Sonnet for the web fallback, evidence and suggestions, and a Haiku-against-Sonnet calibration
for the 0–3 rating.

- **Chose:** one user-adjustable file, `local/models.toml` (example: `models.example.toml`),
  with a `default` and one setting per step, each an alias or a full id. Every judgment step
  defaults to `claude-opus-5-6`. A `--model` flag still wins for one run; a broken file stops
  the AI commands with the reason. The table of steps is in [rating.md](rating.md#models).
- **Search by meaning on the top model too.** Measured one call per model: Opus 5.6 about
  4.8 s, Sonnet 5.6 3.5 s, Haiku 2.6 s. Under the ~10 s at which a search would feel broken,
  and answers are cached, so quality wins; `meaning = "claude-sonnet-5-6"` is the documented
  escape hatch.
- **The 0–3 rating calls one model by default.** The Haiku/Sonnet pair was a cost saver (use
  the cheap model if it agrees on a sample), not an independent cross-check, so under "maximize
  quality" the top model rates everyone. `--model auto` keeps the calibration with two distinct
  models, `claude-opus-5-6` as the reference and `claude-sonnet-5-6` as the candidate, and a
  saved calibration is reused only for the same pair. Reasons in
  [rating.md](rating.md#why-the-pair-is-two-models-and-why-it-is-not-the-default).
- **The You page names full ids as they are** ("by claude-opus-5-6"); aliases still read as
  names ("by Sonnet"). The calibration line names both models instead of "Haiku" and "Sonnet".
- **Rejected:** a single global model setting (cannot keep the rating pair distinct, or move
  search alone to a faster model); per-command flags only (nothing persistent, and the
  scheduled refresh and the server take no model flag); an environment variable (invisible,
  and the runner deliberately passes the child an eight-variable allowlist).
- **Unchanged:** the sandbox. The model only changes `--model`; tool lists, the per-host
  `WebFetch(domain:…)` rule, the Agent/Task denial and the name check in `runner_command` are
  untouched, and the config accepts only names that check would accept.
- **Cost:** roughly 2× Sonnet and 20–40× Haiku per call (search-prompt measurement above), on
  every refresh, confirm, lab crawl and rating.
- **A new model redoes the judgments once.** Evidence ratings, 0–3 ratings and one-liners
  record their model; one by another model is stale, like a rubric or prompt change, so the
  next `me evidence`, `me rate` and `one-liners` redo everything on Opus 5.6, once. Fetched
  data (page caches, profiles, crawl and confirm readings, `me thin`) is kept. **Rejected:**
  a manual `--force` (easy to forget, and everything should be on the new model);
  invalidating fetched caches too (no judgment in them, and refetching costs hours).
- **Hardening after the security review (no HIGH findings).** A broken `models.toml` no
  longer stops the daily refresh or the server: they warn and use the built-in models (other
  AI commands still stop with the reason). Aliases compare as their resolved ids, a named
  model keeps ratings by the current calibration's choice, a calibration is trusted only if it
  chose within its pair, and one-liners always use the `one_liners` model on a no-tools
  runner, so no switch of command or spelling rewrites work. Each redo prints its count.

## 30. Nothing dated hides on Opportunities (v20, 2026-12-21)

No opportunity should be missed. With real data the date groups listed 58 rows; the
rest of the open, dated programs sat folded under "everything else" or were dropped as "events".

- **Chose:** an event you apply to (hackathon, conference, school, competition: about 245
  hackathons and 70 others) is a program. Only a talk is a talk: a campus event, a talk-like
  `opp_type` (seminar, lecture, colloquium, info session, panel), named speakers, the campus
  events calendar as its source, or a seminar-like title off a calendar (`isTalk`). Programs
  show in Opportunities, the sidebar's "Closing this week" and the lead line.
- **Chose:** every dated program that has not passed, is not dismissed and is not "not doing"
  sits in its date group (Closing this week, Next few weeks, Later), a pick or not. Only the
  undated (and the passed) fold under "everything else". Relevance marks and orders rows; the
  relevance menu still narrows when you choose it.
- **Measured** (live data of 2026-12-21 17:13, headless, read-only, 1440x900): date-group rows
  58 before (5 starred, 8 this week, 45 next few weeks) → 654 after (5, 43, 344, 262 later).
- **Rejected:** keeping the fold and raising its count (the fold is where programs got missed);
  a relevance cut-off (any threshold hides something the user would want).
- **Cost:** a long list; the date groups and the search carry it.

## 31. Funded travel needs words that say it is paid for (v20, 2026-12-21) — REVERTED

**Reverted (same day, fifth review).** Funded is back to 28 exactly: the catalogue's travel tag,
credits and paid grants, and the page reading. Each of four reviews found real programs the
wording scan got wrong, and the fifth found 24 programs whose travel really is paid (the
catalogue keeps that in `cadence`, which the scan never read: "travel and a room
fully covered", "$380 for a room and $210 for travel") dropped from Funded,
two programs whose support is "unverified" added with travel and housing chips, and amount
asides and quoted aims read as restrictions or denials. Measured on read-only copies of the
live data: Funded 659 on dev, 589 with the scan. **Chose** the convergence rule: a heuristic
that keeps regressing goes back to dev's behaviour rather than gaining more patterns.
**Cost:** travel-tagged conferences whose pages say nothing about support show as funded again
(28's known weakness); the page reader (`assess.py`), which reads the whole page, is the place
to settle them. The text below is the record of what was tried.


Changes 28: a "travel" category or field marks travel as the point of a program, not that
anyone pays for it, so conferences whose page says nothing about support showed as funded.

- **Chose:** travel and housing chips come from the entry's own words (title, description,
  eligibility, evidence quote; `fundedWords`, ported from the page reader `assess.py`):
  "travel grants", "airfare is covered", "the host pays airfare and hotel", "free housing",
  "$6,500 stipend plus housing and travel", "fully funded" (shown as "expenses paid"). A
  "not", "no", "without", "unable" or "responsibility" within 40 characters cancels the words
  ("travel grants not stated on the page"); "no tuition", "fee waivers" and "not guaranteed"
  do not. An entry that says you pay ("$4,900 tuition", "Cost: $…", "you pay") gets no chip
  from its words. A bare stipend or salary is never a perk (28: a wage). The chip quotes the
  sentence; `assessment.funded`, the page reading's perks, credits and paid grants are as in 28.
- **Measured** (same data): Funded 384 before → 361 after. Of 213 travel-tagged entries, 117
  keep travel by their words; 55 untagged entries gain a travel or housing chip.
- **Rejected:** the tag alone (above); an AI reading per entry (slow, and the page reader will
  do it); counting any "stipend" (every paid job would be funded).
- **Cost:** regex wording misses odd phrasings; the page reading, when it runs, still wins.
- **Review fixes (same day).** 28 stands for positions: a paid position's housing allowance
  or corporate housing is part of its pay, so a paid `position` gets only a travel chip from
  its words (covered travel, "fully funded"), never housing. A review counted 110 of the 172
  word-marked items as positions, most by housing at a paid internship. Support kept for
  someone else cancels the sentence wherever it says so ("only for people living in …",
  "partner universities", "only citizens", "only students from …", "limited to EU citizens",
  "reserved for … the Global South", "participants from developing countries"), and
  "self-funds" reads like "self-funded". Who the whole program is open to is not a
  restriction on its funding: "only to undergraduates" and "limited to 20 participants" keep
  the chip. **Chose** the whole sentence over a window near the funding words: the
  restriction is often at the far end ("covers travel and stay for students from partner
  universities only"). On real data only one entry changes (a summer school whose travel is
  for partner universities). A page reading that says funded still wins.
- **Second review (same day).** The restriction now reaches the page reading too: a reading's
  travel or housing perk is dropped when its own quote keeps it for others, or when the entry
  has a sentence about that kind of support that a restriction cancels and none that offers
  it to you (the summer school's reading said "the funder pays travel and stay for about
  20 students"; its entry says partner schools only). A reading whose every perk is
  dropped no longer makes the program Funded. 28 now holds for readings as for words: a paid
  position is Funded only by a perk beyond its pay (travel, a fee waiver, credits, a grant, a
  prize, equipment), never by a reading that found only its stipend or housing allowance.
  More restrictions: invitation-only or a "related/separate/other posting", another class
  year than a first-year's ("for sophomores", "rising seniors"), "low- and middle-income
  countries"/"LMIC", "nationals/citizens/residents of ..." (not the US), "non-US",
  "exclusively", "graduate students only", "students from/enrolled at ..." (not any, all,
  outside, the US or UChicago), and, case-sensitively, a proper name before the people ("for
  EU nationals", "to German students", "for PhD students"), unless the name is in the
  program's own title ("for POE students" in POE). Open to you, so kept: "only to first- and
  second-year students", "limited to undergraduates enrolled at a US college", "only to US
  citizens", "limited to the first 25", "applicants from outside the UK". **Measured** on
  real data: Funded 352 -> 324: the 27 paid positions read as funded by their wage or
  housing alone (REUs with stipend and housing among them; covered travel, when a reading or
  the entry says so, keeps one) and one event whose travel and hotel were for sophomores in
  a related, invitation-only posting; the summer school stays Funded by its tuition, without
  the travel chip. **Cost:** a proper-name pattern can still catch an odd phrasing ("for
  Hyde Park students"); the page reading settles those.
  The words are the listing's, not the page's: the details show the sentence without quote
  marks, "from the catalogue entry" for catalogue entries and "from the listing's
  description, not the page" for scraped or searched ones (they may paraphrase).
- **Third review (same day).** A reading's travel or housing is also dropped when the entry
  denies that support ("we cannot provide housing or transport", "No housing is
  provided") and offers it nowhere: the reading had quoted only the FAQ's question. "Not
  stated on the page" denies nothing. A paid position's own pay now also covers its
  hardware (equipment) and a "fee waiver" whose quote names no fee, tuition or registration
  (free housing read as one); so 28 holds for 4 more live jobs (one residency's "no cost
  to you" goes with them). The words scan now hears "travel coverage", "one round-trip air
  ticket", "on us", "paid by the program" (not by the participant), "complimentary travel"
  and "includes airfare", so two programs whose travel only the catalogue tag carried (a
  week-long intensive, a lab internship abroad) are back with a travel chip. More
  restrictions: "for sophomore/second-year/graduate/doctoral/master's students",
  "upperclassmen" (unless "and first-year" follows), "X-based", "who live/reside in" (not
  the US or Chicago), "EU/EEA citizens"; "exclusively for undergraduates" and "from other
  universities" keep the chip. **Rejected:** treating "for international students" as kept
  for others: for an event abroad a US student is the international one.
- **Fourth review (same day): three restrictions read too wide on live items.** "X-based"
  now needs a people noun after it ("Europe-based students") and never a kind of need or
  merit, so "Need-based awards toward airfare" and "Need-based travel
  grants" keep their travel chip. "Live/reside in" needs a person
  before it and not housing after it ("required to live in the program's summer housing"
  keeps its housing chip). A pay rate ("$900 per week for graduate students",
  in a pay table) restricts nothing. Live: 5 items gain a chip, Funded +1. Other
  review probes that no live item hits are listed in [known-limits.md](known-limits.md).

## 32. Passed, starred and named once (v20, 2026-12-21)

- **Passed means passed.** A program whose status is past or whose applications are closed
  (`open_status = "closed"`) is in Passed whatever its date says, never "Next few weeks"; the
  lead line and the sidebar skip it too. **Chose** the data's status over the date: the date is
  often the next cycle's guess. A program the data marks as rolling or open
  (`open_status`) whose only date is unconfirmed is not passed when that date goes by: the
  date is an aggregator's guess and the page says rolling (a starred fellowship moved to
  Passed while its page said "read as they come, no deadline").
- **Only open stars pin.** Starred on top holds what you can still apply to; a passed star is
  in Passed (with real data all 5 pinned stars had passed). Rejected: sinking them to the
  bottom of Starred (v18): the top of the page still opened on dead rows.
- **People: starred first by default** (p still turns it off). The stars are the people you
  chose; relevance orders the rest.
- **One row per program in the sidebar.** Due soon and Closing this week drop a second listing
  with the same words in organization and title ("Northlight Impact: Kite Safety course"
  and "Northlight Kite Safety course" by Northlight Impact), or the same page with the same
  distinctive words (Jaccard >= 0.8 after dropping years, months, seasons and filler, so
  "2027" or "Summer" never makes two programs one). No real deadline is hidden: another
  deadline is another row, as are other cycles ("Fall 2026" and "Summer 2027") and two
  organizations; a missing organization is not a wildcard (the same title merges only with
  the same organization or the same page). A shared page alone is not enough: a review found
  23 groups of different dated programs on one department listing page, and the second of
  each vanished from Closing this week; a second review still found 10 merged pairs ("Iliad
  Fellowship" and "Iliad Intensive", two "Specialized Internship"s); on real data there are
  now none. A follow-up is about a person, so it hides no closing row. Your own items (stars, kits,
  manual tasks) are never merged with each other; only an application or a closing program
  already among them is dropped. A closing date that is unconfirmed shows "3d?" and reads
  "unconfirmed", as on the lead line.
- **A role-only title names its organization**: "Fake Org: Volunteer", "Org: Expression of
  Interest", "Org: Chapter Leader" (`displayTitle`), everywhere the title shows.
- **The lead line says "today"**: "then X today" (was "X in 0").
- **A heading under the cursor (Status, You)** gets the faint row tint (`--cursor-row`) and the
  deep fill (`--cursor-fill`) only on its title, as a table row and its cell: the
  deep highlight marks only the place you are at, never a whole row.

## 33. Stars on top, Opportunities is programs only (design pass P1, 2026-12-22)

The Starred section should not sit in the middle of the page, between two other groups. On the
integrated dev it still did, in a third form: the page opened on
one greyed star (a rolling program whose date had gone by), four more stars sat in "Passed"
about 31,000px down, and the starred professors sat in "No date yet" as "email …" rows
between programs. This amends 32's "Only open stars pin".

- **Chose: Opportunities and Funded list programs only.** A row where `isFacultyItem` is true
  is left out of both tabs, and the groups are exactly Starred · Closing this week · Next few
  weeks · Later · No date yet · Passed ("Emails in progress" and "Done" are gone). The starred
  people keep their home in People › Email list, which already lists them all with each sent date
  and follow-up. **Reason:** one row type per page, and the same words on many rows say nothing.
- **Chose: every star lives in Starred, the first group, and only there.** Open stars come
  first, soonest first, then the undated ones A-Z. A star that has passed, by the same rule
  that puts an unstarred row in "Passed" (`dateGroup`: closed, past, or its date gone by), folds
  into one line, the group's last row: "▸ 5 starred have passed · Enter lists them" ("1 starred
  has passed" in the singular). Enter or a click lists them in place under the line; a search
  lists its matches; ⌘K opens the fold to reach one. The header counts what it lists, and with
  no open star it shows "Starred" alone over the fold line. A done star keeps its place, marked
  done (the stage column says so), so c never moves a row.
- **Chose: p on Opportunities and Funded says "Starred always sits on top here."** and changes
  nothing. It used to toggle People's "starred first" and say "Starred rows sorted like the
  rest.", which was false here.
- **Rejected:** passed stars in "Passed" (32): the stars scatter, which is the complaint.
  Passed stars unfolded at the bottom of Starred (v18): the page opens on dead rows. Keeping
  rolling stars whose guessed date went by listed as open (32's rolling rule, for stars only):
  that row is already greyed as past, so the page still opened on a dead-looking star; it now
  folds with the others, one Enter away. Pinning the starred people in Starred: two row types,
  and a repeat of Email list. A "starred first" toggle on Opportunities: never asked for.
- **Cost:** one fold line. Someone who used Opportunities as the union of everything starred
  now finds people only in People › Email list. A person's "Target date" (only reachable from
  an Opportunities "email …" row) has no row to set it from, and nothing else reads it now; no
  live person has one, and a sent email's follow-up date is in Email list. Whether the person
  panel on Email list gets a "Target date" (p6's code) is a review item.
- **QA fixes (2026-12-22):** ⌘K to a passed star only lists the passed stars; it no longer
  clears the search and filters and opens the 1,252-program "everything else" fold first (live:
  953 rows → 958, the same groups and columns; it was 2,210). Under a search the line says
  "▾ 1 starred has passed · Enter folds them" and Enter does fold them, for that search; the
  next search lists its own matches again. Undo puts the fold back (both this fold and
  "everything else" are in the undo snapshot), so "Undid: list the passed stars." is true.
  Opportunities and Funded each keep their own fold for the session, like "Not doing"; a reload
  folds it again, so the page never opens on dead rows.
- **Measured** (live data, 1440 light; the same at 1280 and 1920, light and dark): Starred is
  the first group at y=145 with "▸ 5 starred have passed" under it; Enter lists the five.
  Funded: Starred at y=145, "▸ 2 starred have passed". "email …" rows: all gone; "No date yet" 34 → 21; Opportunities'
  "Passed 4" (all stars) is gone from the top level.

## 34. Pages and keys: the ? sheet is a concise inventory, grouped by page (2026-12-22)

Nothing in the app said everything it can do. One place should list all of it, briefly, without
overwhelming the reader. Readable does not mean less information: it means information that is well
separated. (Design plan P2; entry 33 is reserved for P1.)

- **Chose:** the ? sheet keeps its key and becomes "Pages and keys": one scrolling list, grouped
  by page in sidebar order (Everywhere · People · To do · Opportunities · Status · You ·
  Settings), one line per feature in three aligned columns, what it is · its key or way in · a
  few words ("Funded · { } or #funded · programs that pay travel, a stipend, housing or
  credits"). Every tab and every page with no sidebar entry has exactly one line (Starred, Email
  list, Applications, Done, Funded, New, Coverage), and a test cross-checks them against
  `PAGES`. Everywhere's 30 lines are four runs (getting around, rows, your marks, what marks
  mean) parted by space alone, no sub-headings. **Reason:** a sheet that already exists, behind a
  key the user already knows, adds nothing to any page; grouping by page is the separation the
  user asked for, and the feature-name column reads as an inventory, which a key-first cheat
  sheet does not.
- **Opens on the page you are on.** ? scrolls the list so that page's group heading sits under
  the title, the heading under the cursor (the deep fill and the rule on its words only, as on
  Status, entry 32); the groups above stay a scroll away, so nothing is hidden. New opens on
  Everywhere, Coverage on Settings, a tab on its page.
- **Fits every window.** The overlay centres with `align-items: safe center` and the box is at
  most the window less 32px, scrolling inside with the title held at its top (sticky, on the
  page colour). ↑↓ move it a line, PgUp PgDn a screen, Home End the ends; Esc or ? closes.
  Before: at 1280x800 the box was 890px tall, its last 89px cut and its title unreachable at
  1280x720 (S0), and ↓ did nothing.
- **Nothing stale, nothing promised.** Gone: "c marks a chosen row done" (now "c · marks a
  starred row done; again brings it back"), "a dotted underline" (the mark is "~"), the people
  vocabulary "blank → interested → emailed → replied", and the fit menu's "nothing is hidden
  unless you pick a tier". The stage words on the s lines are read from Settings when the sheet
  opens (renames and your own statuses included). x, c and d are described as they are today:
  what they should mean is review item R5. Kept from p6: "rate the row 1–5" (now the r line),
  "p · g" (two lines) and "↑↓ · j k" in the details.
- **Calendar feed in Settings › Data & refresh**, next to Last refresh: "calendar.ics", a real
  `webcal://` link to the local server's `/calendar.ics` (Enter subscribes); a static copy says
  "needs atelier serve" and has no link. The Status rail line stays until P11 shortens it.
- **Rejected:** an onboarding tour or overlay hints (new chrome, revealed on events); an "About"
  page in the sidebar (one more place, for something read rarely); listing every key as before
  (too much to take in at once); keys in the first column (a cheat sheet, not an
  inventory); a sub-heading per Everywhere run (four more labels for what space already parts);
  reordering groups so the current page comes first (the order would change under the user).
- **Cost:** the sheet is no longer one glance at three balanced columns: it scrolls (1,749px
  of list in an 866px box at 1440x900), and Everywhere alone is 30 lines. Settings gains one row. The
  People email column still shows the stored words (interested, emailed) while the sheet, the
  panel and Settings say drafted, sent: that mismatch is P8's (a word means one thing).
- **Measured** (headless Chromium, tests/test_pages_and_keys_browser.py): 71 lines in 7 groups;
  every line at most 12 words, keys not counted; no line wraps at 1280, 1440 or 1920 (box
  878px); no bold but the title; no text under 12px. Box inside the window at 1280x720,
  1280x800, 1440x900 and 1920x1080, title and last line both reachable. Group headings are
  `--ink-3` (5.7:1 light, 7.9:1 dark), glosses `--ink-2` (8.9:1 light, 10.5:1 dark), names and
  keys `--ink`.
- **After QA (qa-P2).** The heading the sheet opens on steps its dim text to
  `--on-cursor-ink-3` on the fill, as `.cursor-scope` does (it was 3.92:1 in light; now 5.08:1
  light, 7.05:1 dark), and drops the global `:focus-visible` underline that ran its full 836px
  width (only the place you are at is marked). The sheet rests only on whole lines: ↑↓ step one line (they
  stepped 40px, about two), PgUp PgDn snap to a line, and at End the foot grows by the few pixels
  that put a whole line under the title, so no cut heading or glyph specks show beneath it. No
  rule under the title was added (that would be new chrome). Trackpad scrolling can still stop
  mid-line. c's refusal on Opportunities now says "c marks a starred row done; x stars this one
  first", the sheet's word.

## 35. One cursor everywhere (P3, 2026-12-22)

The deep highlight belongs to the place you are at, never to a whole row, and nothing shows on
hover. After this, the deep fill (`--cursor-fill`) means the
place the keys go, and it appears once on screen.

- **Status and You rows** do what 32 did for their headings: the row under the cursor is the
  whisper (`--cursor-row`), and the deep fill and the 2px foot rule (`--cursor-mark`) sit on its
  title only. The title is a path or saved item's label, else the row's first bold words, else
  a plain line's own text. `cursorTitle` (app.js) marks it `.st-t` when the row first takes
  focus, so the 20-odd row builders stay as they are. The fill bleeds 6px each side with
  negative margins, so nothing moves (tested at 1280 and 1920). The drop zone's lines now align
  to the start, so its fill fits "Drop saved pages or screenshots here" and not the box.
- **A link stop has no ring**: the same fill and foot rule as a cell. Its underline already
  sets it apart. This retires v6's ring on links, which predates v18's foot rule.
- **The remembered cell whispers when focus is in another region** (the sidebar, the toolbar,
  the panel, a menu or a dialog: the regions `onKey` hands the keys to). It takes `--cursor-row`
  and keeps its foot rule, so your place still shows, quietly. The rule names those regions
  (`body:has(:is(#pages, .top, #detail, #menu, .overlay, #note-editor):focus-within)`), not
  "focus is not in the table": on load, and after a click on blank space, focus is on `<body>`
  and the keys still drive the table, so the cell keeps the deep fill (QA round 2: the first
  build whispered it on six pages there, a regression from dev).
- **The details panel's stops** (links, buttons, p6's "More" line) take the cursor fill and foot
  rule, with no ring. The "More" line names what it holds ("More · Why listed, Prestige, In
  their words, …"), so it wraps to two or three lines on real data; its fill sits on "▸ More"
  only (a `.d-more-t` span in `personDetail`, one line), like a Status title. (The first build
  gave the summary `width: fit-content` and claimed it fit its words; on real data it was a
  full-width band two or three lines tall.)
- **You's Exclusions row** reads like an interest: a short title ("9 terms") with the terms on
  the line under it, and the rule ("Matches here and no interest: off-topic …") as the
  section's hint under the list, where Interests keeps its own. "Enter edits" moves to the
  heading, where "n adds one" sits for Interests, so the count is not said twice. Before, the
  title was the whole term list, an 842px band (99% of the row at 1280).
- **A suggestion's title is its whole phrase**: "research gap detection in AI for science", the
  term with its group, not the bold term alone with the fill stopping mid-phrase.
- **A kit section** is the whisper with no ring and no border change. Its heading fits its words
  (an auto margin keeps "copy (c)" on the right) and carries the fill and foot rule. The prose
  stays on paper.
- **Settings** calls the default style "cell tint" (it said "full-row tint", the rejected look),
  and its note says "how where you are is shown" (it said "the row you are on").
- **The outline style is unchanged**: v16 defines it as "a hairline box on the quiet tint" round
  the row, and tables draw it on `tr.sel` (`test_design_system_browser`). Status rows keep the
  same box, so the two agree. Only the kit heading and the panel's "▸ More" add the hairline,
  since neither has a row box.
- **Deviation from the plan:** P3 said the kit heading gets only the foot rule. It gets the fill
  too, so a focused kit has one deep fill like every other list. The plan's own acceptance
  ("exactly one element ... equals `--cursor-fill`") needs that.

**Rejected:** a ring everywhere (v7b had neither rings nor rounded corners). Hiding the remembered cell when
focus leaves (you lose your place coming back from the sidebar). A left bar (this design
uses none anywhere). Wrapping every row's title in markup at build time (twenty call sites in a 17k
line file, and P11 owns those builders). Filling the row's whole first line (`::first-line`
takes no box-shadow and does not apply to flex rows).

**Cost:** a fainter sense of "the row I'm on" on Status and You, which the whisper keeps. A
keyboard user loses the 2px ring on links, but the 2px ink-3 foot rule replaces it at 5.7:1
(light) on the page. On a plain line of Status text, the first focus wraps its text in one span.
Round 2 touches two builders after all, each by one line: You's `exclusionsSection` (P11's
region; P11's branch leaves that function alone) and p6's More summary in `personDetail`. If P11
changes which words lead a Status or You row, the every-row test is the check to re-run.

**Measured** (`tests/test_one_cursor_browser.py`, 1440×900, light and dark):

- one deep fill on People, Starred, Email list, To do, Opportunities, Funded, Settings and
  Coverage after ↓ and →;
- one deep fill, inside the row and under 60% of its width, on 40 ↓ presses through Status and
  through You;
- the Status orphan row that S0 measured at 1008×54 is now the whisper with "starred" filled;
- a link has `outline-style: none` and the cell's fill and foot rule;
- with focus in the sidebar, the remembered cell is `--cursor-row` with its foot rule
  unchanged, on People, Opportunities and To do;
- with focus in the panel, its stop is the one fill on every ↓ down to "More", and the cell
  whispers;
- the kit section has no outline, and its heading is filled and under half the section's width;
- hovering cells, links and Status rows changes no computed colour, shadow or outline;
- (round 2) on load, with focus on `<body>`, the cursor cell is the one deep fill on People,
  Opportunities, Funded, Starred, Email list and New; after a click on blank space too, and ↓
  still moves it; with focus in the search box it whispers. On the real data, 60 of 60
  page × width × theme loads show one fill, on the cell;
- (round 2) every Status and You row, focused one by one (not a 40-press walk): one fill, inside
  the row, at most half its width (fixture at 1280 and 1920). The bound that holds everywhere is
  "one line of the row's own words": on the real data at 1280, four You rows pass half the
  848px column, each a one-line fill of words and never a band: a long suggestion phrase
  (474px, 56%; 47% at 1440) and the plain lines "+ 197 more
  core, in People with the core filter (Enter)" and "+ 546 more core…" (442px each, 52%);
  "9 terms" is 67px;
- (round 2) "▸ More" is 55×18px at 1280, 1440 and 1920 while the line wraps to 58px and 40px.
  (round 3) the summary itself has no ring and no box-shadow, so the generic `:focus-visible`
  foot rule no longer draws a second line under the wrapped text (QA measured it 288–399px).
- (merge with P11) P11's rows kept their words, and the fill kept to a title: the drop row's
  title is "Drop saved pages or screenshots here" (the " · Enter chooses files" hint follows it
  unfilled), and a fold line fills only its name ("▸ 3 suggestions"), not its qualifier or key
  hint (`foldSection` takes [name, qualifier]). Both had filled 466px and 521px of an 808px row
  at 1280.

## 36. Column economy on Opportunities and Funded (design pass P4, 2026-12-22)

Readable means well separated, not less. Repeated information does not help, so repetition that
matters to nobody goes, and so does the clutter of "?" marks. Plan P4 as trimmed by the critic (C5) and re-measured by S0.

- **Chose: needs mentor, stage and your x are sparse columns** (`sparse: true`, the 15% share
  that already hid "who can apply"). On the live data they were blank on 98.7%, 99.3% and
  99.0% of Opportunities' 971 rows yet held 316px at 1440. Their words move, not go: a
  mentor answer follows the title ("needs a mentor" when no listed rule already says it, "no
  mentor needed"; the check's "unknown" stays in the details, it says no more than a blank);
  your x is the details' "A funding route for N people (M starred)"; a stage comes **first
  after the title and never ellipsises** ("Northlight Kite Safety course · not started ·
  your application"). The share is recomputed on every render, so a search or filter that
  narrows to such rows brings the column back (and its words leave the item).
- **Chose: the item cell's tail gives way first, all of it, then the title.** Title, stage,
  rest: the rest is a flex item with basis 0 (`.pw`), so it only takes what the title leaves.
  This reverses the v12 rule ("the title gives way, the words stay", `.pt` min 14ch): the
  title is how a row is recognised (DESIGN 3), and Funded read "Lakemont S… · faculty
  mentor needed …". The plan's `min(100%, 32ch)` floor was not used: as a flex min-width it
  pads a short title out to 32ch; with basis 0 the title is never cut while any tail shows,
  which is stronger. The " · " between the parts keeps its leading space (`white-space: pre`;
  a flex item drops it) and is set like the why's own dot (sans, ink-2), so every item cell
  spaces and colours alike; the parts share one baseline (`align-items: baseline`), the plain
  rows' baseline.
- **Chose: a tail shows whole-ish or not at all** (QA). A title that left the tail 1–30px
  ended in a stub ("· …", "×…", "…", or nothing below about 5px): 7 + 4 rows at 1280, 2 + 6 at
  1440 (Opportunities + Funded). The tail's words now sit in `.pwi` inside `.pw`, a size
  container, and `@container (width < 8ch)` hides them, so the title simply ends. Rejected:
  wrapping the tail to a clipped second line (the stage, a sibling, would wrap with it; a
  nested wrap needs a spacer item and `max(100cqw, 8ch)`; the next entry adopts the nested
  wrap for the tags, inside `.pwi`), and measuring in JS (resize).
  Cost: a tail shorter than 8ch in a room under 8ch is hidden though it would fit; on the
  live data that is 0 of the 45 tails hidden at 1280 and 1440.
- **Chose: a tag shows whole or not at all** (QA, second pass). Past 8ch a tail still cut its
  first tag partway (Opportunities 24 / 13 / 1 and Funded 6 / 23 / 3 rows at 1280 / 1440 /
  1920), and an eligibility tag cut short loses what it restricts ("✕ only: …") or reads as
  another rule ("✕ only: 2…" for "only: 2nd–3rd years"). Each " · " and its part are now one
  nowrap piece (`.pp`), and `.pwi` is one clipped line (`height: 1lh`) of pieces that wrap: a
  piece that does not fit goes to the hidden second line. A zero-width `::before` (a
  zero-width space, so it carries the line's height and baseline) holds the first line, so
  even the first tag drops when it alone does not fit. The why is prose and stays the one part
  cut with an ellipsis (`max-width: 100%` keeps it on the first line). Measured on the live
  data after the change (`p4fix/probe_cut.py`): 0 tags cut, 0 tails off the title's baseline,
  at all three widths, both themes, both pages. Rejected: an ellipsis on every tag (the
  stub this fixes) and measuring in JS (resize). Cost: no "· …" says that tags dropped (the
  details list them all), and a single tag wider than the whole tail never shows in the row.
- **Review item (for the user's veto, not changed):** a long title hides all of its tags,
  restriction tags included, and the 8ch and whole-tag rules hide a few more tails than
  before (Funded 1440: 25 of 94 tails show). The details always show every tag. The
  alternative, a title floor that keeps the first restriction tag, would cut more titles.
- **Chose: one mentor tag in the tail.** With its column gone, a listing that states the rule
  three ways (Commons: "faculty mentor needed", the page's sentence about "their faculty
  mentor's research", and "needs a mentor" shortened from a fourth) keeps only the first;
  the shown column still filters them all, as before.
- **Chose: the tail repeats no column.** The data's why line ("AI safety · first-year:
  unclear · funded · closes Dec 31") loses the date phrase beside the date column
  ("closes Dec 31", "on Jan 3?"), the first-year words beside the open column (and "first-year
  eligible" when a ✓ tag already says it), and "funded" / "funded travel" on Funded, where
  every row is and "covers" says what. The lens word and what no column says ("rolling",
  "funded" on Opportunities) stay. Rule 6: only repeats were deleted.
- **Chose: open score 3 is a dim "–"**, the mark People's ug column already uses for "the
  page doesn't say", not "3 ?" on half the rows. Its aria-label ("3 of 5, unclear") and the
  details ("3 of 5 · unclear") keep the word. Amends 24 ("3 ?", ink-3), whose rejected list
  did not consider the dash, and 26's "?" only for the open column (fit's "?" is unchanged).
- **Rejected:** shrinking fonts; a column picker (new chrome); dropping the open column ("4
  likely", "5 open" and "1 no" are the useful readings and now stand out); a merged "you"
  column (C5: a vague header for two unrelated values, both sparse anyway); "not sent" on every
  Email list row (C5: per-row repetition; p6 owns that list); People widths (p6's);
  hiding the x column on Funded when no row is starred (it is the x key's own cell, a control).
- **Cost:** the header changes between filters (already true for who and open); the "–" is
  ambiguous between "not read" and "unclear" (a row with no reading has a blank cell; the
  details resolve it); your x's one-click jump to Starred, narrowed, is reachable only when
  the column shows (the details list the same people as jump links); a long title now hides
  its tags entirely (the details have them).
- **Measured** (live data generated 2026-12-21, before and after, headless,
  writes blocked; `design/p4/probe.py`):

  | Page, width            | item before → after | titles cut before → after | repeat hits  | "?" in open      |
  | ---------------------- | ------------------- | ------------------------- | ------------ | ---------------- |
  | Opportunities, 1280    | 290 → 522px         | 579 → 126                 | 172 → 1      | 483 → 0 (–: 483) |
  | Opportunities, 1440    | 366 → 682px         | 435 → 17                  | 172 → 1      | 483 → 0          |
  | Opportunities, 1920    | 846 → 1162px        | 25 → 1                    | 172 → 1      | 483 → 0          |
  | Funded, 1440           | 322 → 442px         | 428 → 205                 | 45 → 0       | 244 → 0          |
  | Funded, 1920           | 606 → 922px         | 73 → 3                    | 45 → 0       | 244 → 0          |

  At 1440 the sparse columns give back 316px on Opportunities (acceptance: 200, of which P7's
  wider sidebar takes 40). Funded at 1280 had no sparse column on screen, so it is unchanged
  (282px). "Lakemont Summer Undergraduate Research Program (LSURP) 2027" needs 470px of
  13px mono: at 1440 its 426px show the title to "(SUR…" with no tag beside it; at 1920 it is
  whole. Every stage word on screen is whole at all three widths (7 rows on Opportunities, 2
  on Funded). "Repeat hits" adds up the item cells containing "closes", "on Dec", "on Jan",
  "first-year: unclear" and "first-year eligible"; the one left on Opportunities is a title
  that names its own month.
- **Merge with P7 (2026-12-22).** P7's 224px sidebar (DESIGN 39) takes 40px from every table,
  so two of the gains above shrink at 1440. On Funded the item column is 454px, 32px short of
  "Lakemont Summer Undergraduate Research Program (LSURP) 2027": its tags give way first, all
  of them, and the title is cut by about four characters; it is whole from 1480. In To do with
  the panel open, days left gives way below 1500 again (P4 had kept it from 1440). Both are
  P7 costs added to its list for the same one-word veto. The " · " between a tail's parts is
  set in sans like the why's own, the one sans rule besides the explanations (`test_site_tokens`).

## 37. A program's panel says why once, in the person panel's order (design P5, 2026-12-22)

Repetition that does not matter goes, and every line in the panel needs a reason. A program's panel had up to three "why" blocks (Why they
fit, why the AI picked it, Why listed), copy errors ("today left", "for 1 people") and how-to
lines under its buttons. p6 (DESIGN 15, `bd2a66c`) had already put a person's links and actions
first; programs had not followed.

- **Chose: one "Why it's here" line under "Fit".** An AI pick gives its lens, the first part
  of `rec_why` ("AI safety"); the rest of `rec_why` repeats the subtitle ("funded" = "paid"),
  Open to you ("first-year eligible") and the date ("closes Jan 10"), so it goes. Then the
  reason: a talk's topics, else `why_match` ("AI safety · matches your interests: ai, ml"). An
  event with no talk hits now says what it matched (it said nothing). `recWhy`'s fallback to the
  verified note is dropped: the "Checked by" heading already shows it. A program's "Fit" block holds
  only a fit number and the AI's sentence ("4 of 5 · strong overlap"), and is there only when a
  number is (on live data, 0 of 452 program panels have one); a person's keeps "Why they fit"
  (p6). The field ("Field: biology, travel") and the AI role are what the program is about, so
  they are the why block's second line, not a block of their own under a heading that names
  something absent. When the why says "mostly outside your interests", Marks no longer says
  "maybe (mostly outside your interests)" too.
- **Chose (QA fix): a why that gives no reason is dim**, as "Why listed" was on dev: "No match
  with your interests" (178 of 452) and "Mostly outside your interests" (20). With a lens, only
  the no-match part is dim ("Funded travel" stays ink: it is the reason). "(biology)" goes when
  the field line names it, and the field line goes when the matched interests already name
  every field it would ("Matches your interests: neuroscience" over "Field: neuroscience", 13
  of 452 panels); a field that adds a word ("Field: physics, travel") stays. The line starts with a capital whatever the lens ("Quantum", not
  "quantum"), and a lens the reason or field already says goes ("quantum" · "…, quantum"; "ML"
  · "machine learning"; "AI safety" · Field: AI safety).
- **Chose (QA fix): "Open to you" answers without saying "open" again.** Its line was the
  assessment's label ("4 of 5 · likely open", "1 of 5 · not open", 212 of 452 panels); it now
  gives the answer: "4 of 5 · likely", "1 of 5 · no", "5 of 5 · yes" ("unclear" and "long
  shot" have no "open" and stay). The table's open column keeps its words ("4 likely", "5
  open"), where no heading says "open" above them. "yes" is the one new word: "5 of 5 · open"
  would repeat the heading, and the label's "open to first-years" repeats it too.
- **Chose (QA fix): pages that would read the same say which page.** "Source page ↗
  (northlight.example)" three times (35 of 452 panels) now reads "(core-course-project)",
  "(core-course)", "(northlight.example)": the last part of the path in the domain's place, the
  site for its front page, the whole path only when the last parts are alike too. The same page
  listed twice ("www.", a trailing slash) is one line. Campus pages, which show no domain, get
  the same quiet span. A program with one page, or pages whose labels differ, is unchanged.
  Second QA round: some line names the site, so when none of the pages is the front page the
  first keeps its domain ("(www.kestrelfellows.example)", "(summer-2027)"; 8 panels named no site); and
  the hyphenated words every shown slug of one site begins with go, each slug keeping one
  ("(applied-safety-project)", "(applied-safety)" → "(safety-project)", "(safety)"; Northlight's
  course's first line no longer wraps). A slug with a query ("show-award?AWD_ID=…") stays whole.
  Rejected: the whole path (three of them wrapped mid-word over six lines at 1440); one line
  per label (it drops real pages, against "readable is separated, not reduced"); the domain
  and the slug together on the first line (longer, so more wraps); cutting a long slug to a
  fixed length (it breaks mid-word, as the wrap did). Cost: a first line that keeps its domain
  no longer says which page it is; the other lines and the link itself do.
- **Chose: p6's order for programs.** Subtitle → one block of links and actions (its pages, one
  a line as the Links block had them since they often share a label; star; your stage, except
  where To do's or Applications' own Stage control is; not doing) → Fit → Why it's here →
  the page's own blocks (To do, Stage and the kit) → Your note → When → the facts. The Links
  block, the "Your status" heading and the not-doing line at the foot are gone (each moved, not
  repeated). An application's long kit text now follows the why instead of pushing the actions,
  fit and why below it.
- **Copy:** "today left" → "closes today" (an event: "today"); "A funding route for 1 person".
  "Date" → "When": its lines say "Event date" and "Suggested date". The how-to lines "nothing
  yet · x stars, s advances the status", "d on any row: …" and "x stars it (it joins To do) · d
  marks it not doing" go: the buttons say "star (x)" and "not doing (d)" (as before for
  people). "none · n writes one" stays, as in the person panel.
- **PgUp/PgDn inside the panel** scroll it a screen (less the sticky bar and two lines) and
  leave the table cursor where it was; focus moves to the first control now on screen, else to
  the panel itself. Before, they fell through and moved the table cursor 10 rows. From the panel
  itself, ↓ takes the first control fully on screen and ↑ the last, as PgDn's own focus rule
  does; with none on screen they do nothing, so you stay where you read (QA: ↓ after PgDn ×3
  on one course jumped 1904px back to "Source page"; in the second round ↑ jumped 1797px up to
  "open the real form", and on another program 2708px, because it took any control above the screen's
  foot). Cost: from a screen of prose ↓ no longer reaches the next control below; PgDn does.
  A redraw of the same item while you are in the panel (a kit's load, the server's answer,
  another tab's preference) keeps your place; it drew the panel at the top, throwing a PgDn
  reader back to the start (found as a flaky test, 1 run in about 10).
- **Rejected:** a tabbed panel (new chrome); re-ordering the person panel again (p6's stands);
  one "Why it's here" block holding the fit number too (the plan keeps Fit separate, and the
  person panel's Fit is its own block); links inline with " · " as the person panel has them
  (three "Source page ↗ (northlight.example)" in one line read as a stutter); a "PgUp PgDn" hint in
  the panel's key line (a new visible element; the help sheet, P2, can list it).
- **Cost:** The reason for a pick loses its heading, so the panel no longer says the pick was
  the AI's (P13 names AI attributions "AI" where they remain). A pick's "first-year eligible · funded · closes" summary is no longer
  in one line: it is in the subtitle, Open to you and When. On Opportunities, a starred or
  applied program's To do and Stage blocks now follow the why (they followed the fit).
- **Measured** (live data, 150 program panels on Opportunities at 1440, headless, every non-GET
  `/api` aborted): panels with 2 or 3 "why" headings 117 → 0 (every one has exactly 1); "today
  left" 7 → 0; "1 people" 1 → 0; "nothing yet" 148 → 0; "d on any row" 150 → 0; a heading
  word repeated in its own lines: "Date" 66 → 0, "Your status" 148 → 0. After the QA fixes
  (452 program panels on Opportunities, Funded and Applications): a "Fit" heading over no fit
  450 → 0; a loud no-reason why 198 → 0; "open" in the Open to you line 212 → 0; repeated link
  lines 35 → 0; a why line in lower case 0. Second QA round (452 panels, 1440 light): a field
  line the matched interests already say 13 → 0; multi-page panels that name no site 11 → 3
  (the 3 are campus pages, which show no domain on dev either); wrapped link lines 93 → 90;
  ↑ after PgDn on the two long panels stays at 1370 and 2740 (it jumped to 93 and 32). **Still
  weak:** a long single slug still wraps (one page's
  "(a-boat-house-with-nine-words-in-its-own-name)" and two others), and most wrapped link lines are "(may need a
  browser)" after a domain, which predates P5. "Open to you" adds a period to a reason that
  ends in one ("..", 21 panels): the line is dev's, left for its owner. Also: the page's own reason under Open to
  you still says "open" in 39 panels ("Explicitly open to first-years."): it is the
  assessment's sentence, not the line. A lens can share a word with the field ("Funded travel"
  · Field: …, travel; 8 panels): the lens is the pick's reason, the field what it is about, so
  both stay. Three "Who can apply" blocks repeat "can apply" inside a quoted page sentence.

## 38. One header y per page, and the band names what is next for you (P6, 2026-12-22)

Repeated information does not help; and the plan's test: the table must not move between one page's
tabs. Measured on dev `8d5f006` with real data at 1440 (S0): People's table header at
y=75 on All and Starred but 111 on Email list (and 111 on All at 1280, where the count took a
line of its own); the band on Opportunities and Funded named a maybe-tier hackathon that is not
in Funded, then "then <two more hackathons> today";
the † legend on To do, whose rows carry no link and so never a †; Coverage spending a line on one
sentence; and with a "not saved" note shown, ⋯ 242–328px off the right edge on People.

- **The right-hand group ends the tab row on every page with tabs** (People, Opportunities, as
  To do already did): a notice, the count and ⋯. People's count and the Email list's words ("N
  to email · 0 waiting · 0 replied") sit there, so All, Starred and Email list share one header
  y. **Measured after:** 75 on all three at 1280, 1440 and 1920 (was 111/75/111 at 1280 and
  75/75/111 above); Opportunities and Funded 111 and 111. **Rejected:** the count on the toolbar
  line, as p6 had it and the plan asked: at 1280 People's toolbar has 51px left and "393 shown"
  needs 86px, and at 1440 the count was cut to "393 shown", dropping "552 folded · 2,125 filtered
  out" (readable is separated, not reduced); squeezing the toolbar's gaps or labels to make room
  (28px from 16→12px gaps is not enough, and every control would change). **Cost:** ⋯ moves up a
  row on People and Opportunities, and the toolbar line is controls only.
- **A strip of words only joins that group**: People's and Starred's count, the Email list's
  words and Coverage's count (on Coverage's toolbar line; its table moves up 36px, 77 → 41). A
  strip with a control (To do's "hide done", the Opportunities band, focus chips, "esc clears")
  keeps its line. If the row cannot hold it, the words shorten to their first part, then take a
  line of their own, as before.
- **The header never scrolls.** A long "! not saved to disk (kept in this browser): …" note
  gives way with "…" (never below "! not saved"; the whole note stays its aria-description)
  before ⋯ could leave the screen.
- **No † legend.** Its one page, To do, has no link column, so the line explained a mark it
  never shows (the person panel says it, as p6 decided for People). The element is gone.
- **The band names one item, from the tab on screen:** "next for you: Northlight Technical AI
  Safety course · Dec 26, 10:00 PM · 4 days". It is the soonest open item that is yours (star,
  kit, application, a note), else the soonest core one, by P7's order (`forYouRank`, the same
  function the sidebar sorts Closing this week by), so the band and the sidebar put the same
  thing first. It comes from the rows the tab lists (`bandPrograms`: Funded's funded rows,
  Opportunities' rows after the fit menu), so Funded names a Funded item ("an AI ethics conference
  (Paris) · Dec 30 · 8 days") and a fit-menu choice never leaves it naming a hidden row. When no
  row is yours or core it names nothing rather than a maybe. No "then …" tail and no group
  count ("41 close this week" repeats "Closing this week 41"). An unconfirmed date carries the
  table's "~" ("~Jan 26"), and the "~ date not confirmed" note shows only when a row of this tab
  has one. **Rejected:** row 1 of the table (usually a hackathon closing today, and the table
  already shows it one row down); a maybe-tier item ("next for you" would not be true).
  **Cost:** the absolute soonest deadline is no longer named in the band; the first date group
  shows it. The days stay in words ("4 days"), as the band always said; "6d" is the sidebar's
  compact form, and one date form is P12's.
- **Funded says how many pay for travel** ("450 pay for travel", filtered as the tab's own
  number is, open and not marked not doing, but from the rows the list shows), the one count its table does not say; free travel is
  what the tab is opened for. Set as a count, right of the "~" note. **QA fix:** it counts the rows the
  list shows (`bandPrograms`, so the 1st-years filter too: 450 → 198 on real data), and it steps
  aside while a search is on, when "N match" is the one number the band needs. Before, it read
  "450 pay for travel   0 match", two counts side by side with no separator that read as one
  contradictory phrase. **Rejected:** keeping a filtered count during a search ("2 pay for
  travel   9 match"), because two unseparated counts still read as one phrase, and each row's
  "covers" cell already says travel.
- **QA fix, the not-saved note in the tab row:** on a page with tabs the right-hand group sits in
  `.subtabs`, which (unlike `.toolbar`) has no `nowrap`. So a note with the server's reason (a
  400) or the 412 text wrapped to three lines: the first line sat above the screen (y=-12.8 at
  1280) and the last overlapped the toolbar's controls. `.bar-right` now sets `nowrap`, so the
  note stays one line at y=6.8 ending in "…", with ⋯ on screen, on all six tabbed pages at 1280,
  1440 and 1920. The tabs also get a list of their own (`#subtab-list`, `role=tablist`), so the
  tablist holds only tabs and ⋯ and the count sit beside it. Measured: the header crops are
  pixel-identical to before at 1440 in both themes.
- **Final QA fix, the reason survives the "…":** with a reason, the visible note was "! not saved
  to disk (kept in this browser): " plus the reason, and that 44-character prefix used up the row:
  on real data the 412 text lost "reload this page", the one thing to do, on People and the Email
  list at 1280 and 1440, and a 400 reason shrank to "the ser…". With a reason the note now reads
  "! not saved: <reason>" ("! not saved: another tab keeps saving; reload this page", whole on
  People, Starred, Email list and Coverage at 1280 and 1440); the whole sentence stays its
  aria-description. Without a reason it is unchanged ("! not saved to disk (kept in this
  browser)"). **Rejected:** hover tooltips (v7b: none anywhere); a second line (the header never
  grows). **Cost:** sighted users no longer read "kept in this browser" when there is a reason.
- Every number in these bands has its noun on the same line (Rule 7; a test splits the header
  text on " · " and fails on a bare number). Coverage's "5100" without a separator is P13's.
- **Left as found:** To do's table still sits 36px below Applications' (107 vs 71, was 131 vs
  71): the difference is the "Next 7 days" strip, P12's. Status's band still names the table's
  first row ("next deadline: <a hackathon> …"): `statusBand` is P11's. The "fit" menu shows on
  Funded although Funded ignores it ("regardless of fit"): a review item.
- **Review items (QA, left as they are):** the band's "next for you" and
  the sidebar's Due soon lead with the same item (by design: one rule, so they never disagree),
  and that item can carry three names (the title, the sidebar's short form, the row's); the Email
  list reads "N to email" in the count and "To email N" in its group header (the plan allows a
  number at most twice); P7's 7-day window for Due soon is P7's design question. Also found by
  QA and also on dev, not P6's: the band's "regardless of fit" lags one render after { or }
  between Opportunities and Funded; after x, x on People the table scrolls, and on Funded the
  first group label sits half under the sticky column header.

Tests: `tests/test_header_bands_browser.py` (header y per tab at three widths, the group in the
tab row, the not-saved note, Coverage, the † legend, the band's item on Opportunities and Funded,
with a star, with the fit menu, an unconfirmed date, Rule 7; QA: a long 400 reason and the 412
text stay one line at three widths, the travel count follows the 1st-years filter and steps aside
in a search, the tablist holds only tabs; final QA: with a reason the note reads "! not saved:
<reason>" and the 412 text fits whole at 1280 and 1440). Updated: the lead-line assertions
in `test_opp_visibility_browser.py` and `test_status_browser.py`, and `test_ui_pass_browser.py`'s
⋯ check (People has tabs, so ⋯ ends its tab row; Coverage keeps it on the toolbar), and (final
QA) `test_email_list_browser.py`'s stage count (now in `#tb-count`) and `test_focus_browser.py`'s
"next for you:".

## 39. Due soon you can read: for you first, 13px, 224px, one "~" (P7, 2026-12-22)

Due soon and Closing this week, in the sidebar, were hard to read. Measured on dev (`8d5f006`, live data, headless, 1280/1440/1920,
light and dark): titles 12px under 13px page names; a 116px measure (108 after "today?"), about
15 characters a line; 4 of 10, 5 of 13 and 5 of 13 visible titles cut; titles starting at x=57.3
or 64.6; "Due soon" and "Closing this week" set identically; "+28 more → Opportunities" clipped
(scrollWidth 187 > 183); and Closing this week all maybe-tier hackathons and roles, with
a core program 6 days out in no width's list.

- **For you first.** Inside the week, Closing this week is core, then maybe (untiered counts as
  maybe), each soonest first; your own items are already above it in Due soon. Off-topic
  programs are not rows but are counted in "+N more" (30: nothing dated hides). The order is
  `forYouRank(item)` (0 yours: starred, noted, applied or a kit; 1 core; 2 maybe; 3 off-topic),
  by the fixed rule tier, never the fit menu, so the sidebar is the same on every page; P6's
  lead line calls the same function, so the two name the same next item. Rejected: a 3-day
  window (a core program 6 days out still drops off); hiding hackathons (30); picks only (R1).
  Cost: a "today" hackathon can sit below a core program due in 6 days, so the list is no
  longer strictly soonest first. On live data the when column reads "today, ~today, 5d, 5d, 5d,
  5d, 6d, today" at 1440 (at 1920: "…, 6d, today, today, today, 1d, 2d"). Nothing marks where
  core ends and maybe begins, so a "today" hackathon under a "6d" core program can read as a
  sorting bug. The plan accepted this, but the user has not seen it. No chrome is added for it here: a
  space-only boundary is R1's decision. The order is only as good as the tier data. Core
  includes two hackathons the fit words over-match (`fit_tier=core` in data.json), so they
  come before that program. That is R6's
  (the fit words and tiers), not this rule's.
- **One unconfirmed mark.** An unconfirmed date hangs the tables' "~" in the row's left padding
  (`.unc` on the when: "~today", "~1d"); the "?" is gone, the aria label still says
  "unconfirmed". This revises 32's "3d?". Every title starts at x=57.3.
- **13px titles in a 224px sidebar.** `.due-title` is 13px, the page names' size, still ink-2
  (8.86:1 light, 10.68:1 dark); the when stays 12px ink-3 (5.74:1, 7.96:1), red only for your
  own items within a day, on the title's first baseline. `--side-w` 184 → 224 (one variable: the
  panel's clamp, the message line and the Mac app's drag strip read it; `main.swift`'s
  `sidebarWidth` follows). The measure is 157px, about 20 characters a line. This revises 17
  and 27, which kept 184 because every page loses the width. Rejected: 13px in 184px (about 14
  characters a line, more cuts); the when on its own line (three lines a row, half the rows);
  one line a row with the when right-aligned (about 19 characters before the ellipsis); moving
  Due soon off the sidebar (the user named it and wants to see it).
- **Three lines before the ellipsis** (27 had two). With two lines in 224px the real week still
  cut 4, 4 and 5 titles at 1280, 1440 and 1920 (a course title with its
  organiser's name and a hackathon with a year); with three, 1, 2 and 2 (a bracketed cohort
  note and a hackathon's tagline). A title stays whole: the short-title heuristic was
  reverted twice (`a48e5b1`), so no shortening. Rows are 27px one line, 44 two, 61 three
  (13px on a 17px line). Cost: fewer rows, and a taller, more ragged column. At 1440×900 the
  column holds 9 titles (dev: 13, 5 of them cut); at 1280×800, 8 (dev 10, 4 cut); at 1920×1080,
  13 (dev 13, 5 cut; `DUE_MAX`). The rows are easier to read partly because there are fewer, and the
  plan rejected another three-line layout for that same cost. **Three lines is this package's
  choice, not the plan's.** The other
  option is two lines at 224px: about 12 or 13 rows, but 4 or 5 titles cut, which misses the
  plan's limit of 2 cuts at 1440 and 1920 (3 at 1280).
- **Two lists.** "Closing this week" has 10px more above it than the gap between two rows: space
  only, the same words, no rule, no colour, no bold.
- **"+N more →".** The overflow line is "+32 more →"; where it goes is its aria label ("32 more
  closing this week, in Opportunities", "N more due soon, in To do"), and it ellipsises rather
  than clips if a column is ever narrower. It fits at every width (223 ≤ 223 at 1440).
- **Cost of the 40px: every column it takes** (live data, 2026-12-22, headless, the save
  answered so no "not saved" note shows). Each one is listed so the user
  can veto it in one word (readable does not mean less information). A column that drops
  is still in the details panel.
  - Opportunities at 1280 drops **needs mentor** (112px; item 290 → 362px, about 46
    characters, so P4's 32-character floor holds).
  - Funded at 1280 drops **type** (112px; item 282 → 354px). With the panel open, covers goes
    205 → 177px.
  - Funded at 1920 with the panel open drops **needs mentor** (item 446 → 518px; the rows in
    view had it empty).
  - Applications at 1440 with the panel open drops **link** (56px; program 263 → 291px).
  - People, Starred and the Email list keep every column, but **what they work on** is 40px
    narrower at every width (People 1440: 500 → 460, panel open 365 → 337; Email list 1440:
    664 → 624).
  - The item column elsewhere is 40px narrower: Opportunities 1440 is 366 → 326, Funded 1440 is
    322 → 282, and with the panel open Opportunities 1440 is 501 → 473.
  - Only in the test fixture, which has emailed people and so an email column: at 1440 with the
    panel open the department gives way (19px short), and at 1280 the links column gives way to
    the email column (even 192px loses it). Live data has no email column yet.
  - After P4 merged (DESIGN 36, test fixture): Funded 1440's item column is 454px, so a title
    like Lakemont's (486px) is cut by about four characters once its tags have given way (whole
    from 1480); and To do with the panel open drops **days left** below 1500, where P4 alone kept
    it from 1440.
  The details panel's clamp reads the variable, so it shrinks 12px and never covers the table
  (at 1280 the table ends at 947 and the panel starts at 963). Rejected: 208px below 1440, the
  plan's fallback. Measured at 1280 with 208px, Funded still drops type, Opportunities still
  drops needs mentor, and the fixture's links still drop, while P4's title floor already holds
  at 224.
- **Merge with or after P6, never alone.** On this branch alone, People at 1440 is 40px short
  for "393 shown" on the toolbar line. The count takes its own line, and the table header moves
  from y=75 to y=111, so People's table starts 36px lower than Starred's. That is the within-page
  jump C7 is about. An earlier version of this entry said the count "was already on its own
  line at 1440 on dev". That was wrong: it is only true while the "not saved to disk" note
  shows. Likewise, with that note showing, Opportunities at 1280 overflows by 11px and the
  toolbar's ⋯ ends at x=1291, off-screen (dev fits). P6 (`a50b48a`, DESIGN 38) fixes both by
  moving the right-hand group (note, count, ⋯) to the tab row and ellipsizing a long note. This
  was checked on a trial merge (`git merge-tree` of P6 `a50b48a` and this branch; only
  DESIGN.md conflicts): People, Starred and the Email list have their header at y=75 at 1280,
  1440 and 1920; with the note, ⋯ ends at 1264 at 1280; and `test_header_bands_browser`,
  `test_due_soon_p7_browser`, `test_sidebar_v17_browser` and `test_chrome_browser` pass (101
  passed, 1 xfailed). The trial merge also shows P6's lead line and the sidebar naming the same
  item ("next for you: Northlight Kite Safety course"). On this branch alone, the lead line
  still says "next: <a hackathon> …".
- **Left as is:** at 1920, `DUE_MAX` (12 a list) leaves 64px under "+28 more →" (dev left
  198px). The cap is older than this package. It keeps the column to one screen of reading
  rather than as many rows as fit; filling it would add about one row.
- **Not done here:** the junk "plus" hackathon (Devpost, maybe tier) is still in the data:
  `normalize_tidy.is_junk` already matches it, but `tidy` is called only from the full run
  (`pipeline.py`), so the 23:02 data most likely came from a run that skips it (inferred). It now sits below the core rows. That is a
  pipeline fix, outside this package.
- **Measured** with a probe (live server 127.0.0.1:8765, app.js and style.css
  from this worktree, every non-GET `/api` aborted): titles 13px, one left edge, cuts 1/2/2,
  the more line unclipped, the sidebar identical on People, To do, Status, You and
  Opportunities. Tests: `tests/test_due_soon_p7_browser.py`.

## 40. One set of status words, one stage per program (P8, 2026-12-22)

- **The panel's status buttons read the words, never the stored keys.** An unstarred program's
  panel said "planning · applied · interview · decision · none" while the stage column,
  Applications and Settings said "not started · working · submitted · result"; a person's panel
  said "interested · emailed" while To do, Done and Settings said "drafted · sent". Every place
  that shows a stage now reads the one word table Settings renames (`APP_WORDS`, `OUT_WORDS`):
  the panel buttons and their dated trail (`statusControl`, `trackingText`), the status cell
  (`cycleCell`: People's email column and Opportunities' stage), and the "Marked …" message
  (`setStatus`). The stored keys do not change. A rename made in
  Settings now shows everywhere. **Chose** the Settings words over the keys because Settings is
  where the user names them, and it is the only place a word can be changed.
- **A program's buttons start at "not started"**, the order To do and Applications already use
  ("not started · working · submitted · result"), instead of a trailing "none". A person's blank
  stays last and still says "none": the email words have no blank word, and inventing one
  ("not emailed") would overlap "drafted". Rejected: a new word for it (rule 1, no new words).
- **One stage per program.** Applications read a kit as "working" (its To do tick as
  "submitted") while Opportunities read the same four programs (four fixture programs with
  a kit) as a dim "not started". **Chose** Applications' rule for
  every page (`liveStage`: your stage, else the kit's, else the data's; a stage you marked sent
  wins over the kit), because the kit is real evidence that you started and the rule was already
  the one in `appsEntry`, which now calls the same `kitStage`. The stage column, the panel's "on"
  button and Applications all read it. A kit's word is not dim: dim stays for the data's own
  seed. Rejected: the stored status winning, which would show "not started" for an application
  you have materials for.
- **Cost:** no new element, colour or weight; the People email column now says "drafted today"
  and "sent 5d" where it said "interested today" and "emailed 5d" (the same words as Settings,
  To do and Done). Still raw elsewhere and left to their owners: the Status page's orphan line
  "status: interested" (P11) and the ? sheet's "blank → interested → emailed → replied" (P2).
- **Measured** (headless, live data, 1440 light and dark, every non-GET /api aborted): a hackathon's
  panel went from "planning · applied · interview · decision · none" to "not started · working ·
  submitted · interview · result"; a person's from "interested · emailed · replied · meeting ·
  none" to "drafted · sent · replied · meeting · none"; the stage column for every program with
  a kit went from "not started (dim)" to "working", which matches Applications on all of
  them. Tests: `tests/test_status_words_browser.py`.
- **QA fixes (same day): every choice the panel offers shows once chosen, and a program has one
  stage control.** The QA found the kit rule had made "not started" a dead button on Opportunities
  (it said "Status cleared." while the row and panel stayed "working"; s on a kit program said "Marked
  working." with no change), and that Opportunities' buttons never moved the kit's To do tick, so
  "working" after a tick said "Marked working." while every page read "submitted".
  - **One row, one write, one cycle.** `stageRow` draws the buttons on every program panel
    (Opportunities' "Stage", the To do section's applications, Applications), `kitSync` moves the
    kit's tick with the stage for Opportunities (`setProgramStage`) and Applications
    (`setAppStage`) alike, and s steps through the same buttons from the stage the page shows
    (`nextStage(liveStage)`), on every page.
  - **"not started" is offered only where it can show**: not with a kit (a kit means you are on
    it) and not when the data seeds a stage that clearing would bring back (`clearedStage`).
    **Chose** that over storing an explicit "not started" that beats the kit: a marker is a new
    saved field the page, the local server and the merge rules would all have to learn, for a
    case the kit rule already answers; to drop such a program, d marks it not doing.
  - **One control, one name.** An unmarked program showed "Your status" with five buttons and
    the dated trail; once marked it moved to "Stage" with four and no trail. Both are now "Stage"
    (the column's word) with the same four buttons and the trail. **"interview" is not a
    button**, as it never was in To do, Applications or the s cycle; a program at it lights
    "submitted" everywhere (the Opportunities panel lit "result", Applications "submitted", which
    is where Applications groups it). The key and its Settings word stay, and the stage column
    still reads "interview" if one is set. The trail names only steps taken (dated, or the
    current one) and dates "submitted" from the kit's tick.
  - **Measured** (live data, headless, 1280/1440/1920, light and dark, non-GET /api aborted):
    the four buttons sit on one line at 1440 and 1920 (five wrapped at every width); at 1280
    "result" wraps, as dev's four-button "Stage" already did. A kit program, five presses of s:
    submitted, result, working, submitted, result, each in the message, the row and the panel.
    Another: "working · submitted · result"; submitted ticks the kit, working unticks it.
- **Final QA fixes (same day).**
  - **"interview" is settable again.** Dev's Opportunities panel offered it, and nothing the page
    could do is taken away unasked. It is a button on every program panel, between
    "submitted" and "result" (`stageChoices`), and a program at it lights "interview", the word
    its cell and trail read (the QA saw "interview 2d" in the cell beside a lit "submitted"). s
    still steps past it, from it to "result", as To do and Applications always did (`stageCycle`),
    so s presses on those two pages are unchanged. This revises the bullet above.
  - **A row outside To do's sections reads the panel's stage.** A kit program marked not doing
    sat in Opportunities' Not doing fold with a blank cell ("Application: none") while its panel
    lit "working". `cycleCell` and `stageWords` now read `liveStage` for a program on every row.
  - The empty trail says "s advances the stage" for a program ("status" stays for a person).
  - **Review items for the user** (one-word veto each):
    1. **Keep "interview" as a button?** It is back because dev had it. Cost: five buttons wrap
       to two lines on a narrow panel: the five need 413px, so they fit the live 1920 panel
       (440px) and wrap at 1440 (377px) and 1280 (329px), "interview · result" or "result"
       on the second line.
       Nothing is cut or overlaps (tested at 1280, 1440 and 1920). Veto: drop it, and a program
       at interview lights "submitted", where Applications files it.
    2. **s skips "interview"** on every page (dev's Opportunities s went through it). Veto: put
       it in the cycle, one more press on To do and Applications.
    3. **A kit program marked not doing reads "working"** in its cell and panel (dev read blank
       and "none" in both). Veto: a not-doing program reads blank everywhere.
  - **Merge note:** this package also renames programDetail's heading "Your status" → "Stage",
    P5's region; merge after P5 or resolve that one hunk by hand.
  - **Merged after P5 (2026-12-22).** P5 had already moved the program panel's stage row into
    its links-and-actions block, which has no heading, so the hunk kept P5's layout: on
    Opportunities the one stage row (P8's `stageRow`, the same buttons as everywhere) sits
    there unheaded, and "Stage" heads it in To do's application section and on Applications.
    P5 also drops the empty trail's how-to line on Opportunities, so "s advances the stage"
    reads only where To do and Applications draw the trail. P4 leaves the sparse stage column
    out, so on Opportunities a row's stage is the " · working" after its title; the tests read
    either.

## 41. Keys say what they did, Esc goes up one level, Tab goes by region (P9, 2026-12-22)

The arrow keys should reach everything, and no state should change without
a word. Bug fixes only: no letter changes meaning here (what x, c and d mean on each page is
review item R5).

- **No silent keys.** Every key that changes saved state leaves one line in the status bar. x
  says "Starred · pinned to the top" when the row moves up into the starred rows, "Starred" when
  it stays put (People with the pin off), and "Unstarred", on every page (People said nothing,
  and v7b's "the x in the row is the feedback" is retired). Rejected: "Starred · now under
  Starred", the first build's line: it named a heading People never shows and claimed a move
  that, with the pin off, did not happen. x on To do or in a kit says "Done · moved
  to Done (⌘Z undoes)" or "Back in To do". A letter that does nothing where it is pressed says
  so: "t: Opportunities only" when it works on one or two pages, else "x does nothing on
  Applications" (Applications' x, n and o, Coverage's x, d, s, n and o, New's o, Status, You,
  Settings and a kit). A fold row says it is a group for every letter that acts on one row (x, d,
  s, c, n, r; on Applications s and d), and a lab row says "→ opens the lab" for n, r and s
  (x and d act on its professors). c on an unstarred Opportunities row says "c marks a starred row done; x stars this one
  first" (never "chosen", which is the ⇧ choice). The line names what the fold is not: "not one
  application" on Applications, "not one person" on the Email list (every row there is a
  person), "not one person or program" elsewhere.
  **Rejected:** a sound or a flash on the row (new chrome); staying silent on letters with no
  meaning (the user cannot tell a dead key from a broken one).
- **To do's check is for the mouse.** Enter on the check cell marked a row done without a word,
  and ← from the title landed there. The check leaves the arrow path (← from the title goes to
  the sidebar); a click still marks done, and the cursor stays on the title. x is the key.
- **Esc goes up one level.** In the search box, Esc with text clears it (one undo step, ⌘Z
  brings it back) and stays; Esc on an empty box goes to the table. In the table, the chain is:
  menu, chosen rows, meaning search, "only these", the follow-up filter, the fit tier, narrow,
  details, smart filter, **search text**, then the sidebar. Before, Esc left "hackathon" in the
  box and went to the sidebar. Clearing the search puts the cursor back on the row it was on
  before the search, unless you moved to another result (then it stays on that one). Emptying
  the box and typing again is the same search, so Esc still goes back to the row from before
  the first letter. A new visit to an empty box starts over.
- **x walks down.** When x moves the row (pinned to the top, or out of Starred), the cursor goes
  to the row that followed it in the old order, so x twice stars two consecutive rows going
  down. Before, it kept the old index, which after a pin holds the row above, so a second x
  starred the neighbour above. A move is a new index **or a new group**: starring the first
  row when no Starred group sits above it keeps index 0 but puts a new "Starred" label over it
  (Funded from load, Opportunities once no open star is pinned), and the QA build, which read
  only the index, left the cursor there, so a second x unstarred the same row. Unstarring the
  last starred row into the first row of the next group is the same case the other way.
- **A kit goes back where it came from.** Opened from Applications (Enter on materials), its
  link reads "← Applications (Esc)" and Esc returns to the same Applications row. From To do or
  Due soon it is still "← To do (Esc)".
- **The footer's ⏎ is live.** It reads the cursor cell's action: "⏎ details", "⏎ star", "⏎ open
  page", "⏎ next stage", "⏎ list" / "⏎ fold" on a fold, and so on. The duplicate "space details"
  is gone (Space still opens the details). Coverage's footer drops "x star · d not doing", which
  meant nothing there.
- **A group's first row clears the sticky header and its label.** `scroll-margin-top` on the row
  after a group label is the header plus one group row (36px + `--row-h` + 1px). Measured at
  1440×600 on the test data: moving ↑ onto "Next few weeks"' first row put the label's top at
  127px under a header ending at 145px (18px hidden); now the label starts at the header's
  bottom.
- **Tab by region.** Tab and ⇧Tab move sidebar → toolbar (the control used last) → table (the
  cursor cell) → details (when open), and wrap; they never reach the page body. A region counts
  as reached only when focus is really there. New and Coverage have no sidebar entry, so an
  entry stands in for Tab, Esc and ← (the first build focused their hidden entry, which took no
  focus, and Tab stayed on the table). Coverage's stand-in is Status, because Coverage opens
  from "updated …", the refresh status. New's is the first entry, People (New's band and
  columns are People's). The first QA build used People for both, so Coverage read "you are on
  People". ↑ ↓ step from the stand-in (they stepped from the page's own entry, which these
  pages lack, so both opened People), and at an end the page stays open. **Rejected:** a
  separate focus style for a stand-in, which would be new chrome. From the body,
  Tab lands on the cursor. "updated …" (#refresh-health) is out of the order; a click still
  opens Coverage. A page digit pressed in the sidebar lands in the page, at its cursor (it used to
  leave focus in the sidebar). Measured: from load, Tab reached the table in 11 presses
  through the body, the ⌘K button, the refresh line and every toolbar control (S0); now 1.
  **Rejected:** native Tab through every control (11 stops before the table, and the sidebar
  was skipped); a full letter remap or a "vim mode" (breaks learned keys, adds a concept).
- **Cost:** Tab no longer visits each toolbar control (← → do, as before). Three earlier tests
  changed with it: the digit in the sidebar, x's silence, and x keeping its index.

**The key table** (the single source; the ? sheet and the footers follow it):

| Key            | Lists (People, Starred, Email list, Opportunities, Funded, New)                                 | To do · kit                                       | Applications                 | Status · You · Settings                          |
| -------------- | ----------------------------------------------------------------------------------------------- | ------------------------------------------------- | ---------------------------- | ------------------------------------------------ |
| ↑ ↓            | row (↑ on the first: toolbar)                                                                   | row · section                                     | row                          | row                                              |
| ← →            | cell; past the edge: sidebar · details                                                          | ← sidebar, → the kit · ← Esc back                 | cell, then regions           | ← sidebar                                        |
| Tab ⇧Tab       | region: sidebar → toolbar → table → details                                                     | same                                              | same                         | same                                             |
| ⏎              | the cell's action, named in the footer                                                          | open the kit or row                               | the cell's action            | act · edit · change                              |
| Space · i      | details                                                                                         | Space: open the kit                               | details                      | —                                                |
| Esc            | one level up (above), then the sidebar                                                          | kit: back to where it was opened                  | details, then the sidebar    | the sidebar                                      |
| x              | star                                                                                            | done                                              | says it does nothing (R5)    | says it does nothing                             |
| d              | not doing                                                                                       | not doing · kit: full deadline text (R5)          | not applying                 | You: remove or dismiss                           |
| c              | Opportunities: done (starred rows) · Email list: copy address                                   | copy the kit · kit: copy the section · C the kit  | says it does nothing         | Status: copy the path · You: copy a story        |
| s              | status · stage · Email list: sent → replied                                                     | —                                                 | stage                        | —                                                |
| f · l · o      | f: People field, Opportunities form · l: link · o: sort by the column (New: nothing)            | f, o: the form                                    | f, l: the form · o: nothing  | —                                                |
| n · r          | n: note · r: rate (a person)                                                                    | —                                                 | says it does nothing         | n: add (Settings, You)                           |
| page-only      | t talks, y first-years (Opportunities) · g labs, a AI (People) · e smart filters · u undergrads | h hide done                                       | —                            | j k sections (Status, You)                       |
| 1–5 , { } / ?  | pages (from the sidebar too, landing in the page) · tabs of a page · search · all keys          | same                                              | same                         | same                                             |
| ⌘K ⌘Z ⌘C ⌘⏎    | jump · undo · copy · background tab                                                             | same                                              | same                         | same                                             |

Coverage lists sources in a fixed order: ↑ ↓, ← →, ⏎ and l work there; x, d, s, n and o say they
do nothing.
p (starred first) is P1's and not changed here.

## 42. ⌘K finds labs and exact names (design plan P10, 2026-12-22)

Some labs are known by the lab's name, not by a professor's, and searching for one was not intuitive.
Measured on live data before the
change: the lab's acronym put an internship of that name, another program starting with it and
a board-member listing above the lab; the lab's professor was not in the top 10; the
professor's surname typed whole put a person whose first name only starts with it above them;
and one person read three times showed 3 times. The examples below are the test fixture's
invented people and labs (`tests/test_jump_labs_browser.py`).

- **An exact whole word scores 120**, above the start of the name's first word (110) and the
  start of another word (100). Every occurrence counts, so "fen" in "Fenwick Fen" is whole.
- **Ties go to your star, then fit, then the shorter name** (was: the shorter name only).
- **Labs are results.** Each named lab, keyed and named as People keys and names it (p6's
  `labKeyOf`, `labNameOf`), is one result: "Lakeshore Interactive Fabrics Lab (WEFT)" with the
  note "lab · Orrin Fen", or "lab · 2 professors", the lab row's own words. Enter lands on the
  lab row when People draws one (two or more professors, or labs first), else on the professor,
  whose dept/lab cell reads "WEFT". An unnamed lab is not a result: "<name> lab" would only
  repeat the professor's name.
- **A lab is found by the acronym it goes by**: one in brackets in its name or a professor's
  summary that abbreviates the lab's name ("(QMG)" for Quantum Matter Group; "(NSF)" in the
  same summary names a funder and is not taken), or three or more capitals right before "Lab"
  or "Group" ("the TIDE Lab"). A person whose lab has no name in the data takes that acronym
  themselves, so "tide" lists that person first. An acronym matches only whole or by its
  start, never as scattered letters.
- **One result per person.** Results never share an id. Records with one name that no
  identifier tells apart (`idTie` is not "differ") are one result, landing on the starred,
  then best-rated record: "Lio-Ren Abercast" shows once. Two people who share a name keep one
  result each, told apart by department ("Lee Park · Physics"). People itself still lists the
  three records: merging them is p6's matcher (a review item).
- **Jumping from another page no longer loosens a row that is there.** The target list is
  drawn first if it was waiting to be drawn, so Enter on a lab from Opportunities keeps People's
  search and filters ("393 shown") instead of clearing them.
- **Rejected:** fuzzy semantic search (a dependency, and slow); a "labs" section header in the
  list (new chrome; the note already says "lab"); showing every same-name record with its
  department (three lines that land on one person); taking every bracketed acronym as an alias
  ("nsf" would list a physicist).
- **Cost:** no new colour, weight or element; the one visible addition is the kind note "lab ·
  …" and, only when two people share a name, the department after "person". Opening the box
  reads the candidates once (about 11 ms on live data, was 3–5 ms); each key is 3.5–4 ms, was
  5–6 ms.
- **Measured** (live data, headless, 1440): the acronym, the whole surname and the hyphenated
  first name each put the lab or person first, once. Tests: `tests/test_jump_labs_browser.py`.

**Amended after QA (2026-12-22).** The first build broke three things the tests did not guard.

- **Pages lost their prefixes.** A whole word (120) beat a page's prefix (110 + 5): "fund"
  put Funded 34th behind a wall of "… Fund", and "s" lost Status, Starred and Settings to
  initials ("C.", "S.") and the "s" of a possessive lab name. Now a page whose words start the
  way the query's do comes first, scored as before with no whole-word lift, so every page is
  result 1 after one or two letters again, in dev's order ("do": Done, then To do). One letter
  alone is never a whole word; beside other words it is ("sorrel s. thistlewood" finds the S.).
- **A department note clipped the name to 0px** (a name against "Computer Science affiliates and
  visiting scholars, Computational and Applied Mathematics"). The note now names departments, not rosters ("CS,
  Applied Math" / "Near Eastern Languages and Civilizations", People's own short names), lists at most
  two that the other same-name person lacks ("no department listed" when it has none), and is
  capped at 45% of the line with an ellipsis, so the name keeps the rest. p6's matcher still
  reads such records as two people (two personal addresses); that is p6's rule, a review item,
  not changed here.
- **Merging by name hid names.** Merging dropped middle initials, so "Ambrose T. Marsh" (×2)
  merged into Ambrose Marsh, a different person. Now only records of one name as written merge
  (Ambrose T. Marsh once), and a person is also found by the names of the copies People folded
  into the row ("Nora P. Quell" finds Nora Quell; dev missed 8 such names on live data, now 0).
  Folded spellings and records titled as a lab are the only names still shown under another
  spelling.
- **One line per thing.** A lab whose name only repeats a person's name ("Vale Lab", "Dunmore's
  Group Home Page", "<surname>-lab") is no result: the person is, found by the lab's name too,
  a word only the lab's name has scoring 15 lower so a name of one's own comes first ("rowse":
  Fintan Rowse, then the lab's members). A record titled as a lab that has a result
  ("Lakeshore Interactive + Fabrics (WEFT) Lab") is no second "person" line; its title finds the
  lab. A lab's note names its professors ("lab · Ines Brackwell and Tavish Aster", "lab ·
  <name> and 4 others"), each once ("Marisol I." is "Marisol Ione"). Two programs of one name
  say who runs them ("Tidepool Hacks · program · Major League Hacking"). A match through a lab's
  name or acronym says so ("Bram Ostrow · person · TIDE Lab"). One letter never matches a
  lab's name or acronym.
- **Accents are letters**: names and queries are folded (NFD, marks stripped), so "ch" no
  longer ranks "Hằng Chiêu Lộc" first as a whole word, and "chieu" finds them.
- **Measured** (live, 1440): all 13 pages rank as on dev for every prefix (probe2: 0
  regressions); a name with a middle initial typed in full finds that record once; a lab's
  surname lists its professor, then the members; each key 3.4–4.9 ms (dev 6.0–6.8 on the same
  run). Contrast unchanged (note 5.74 light / 7.96 dark).

**Amended after the second QA (2026-12-22).** The fix above added two visible defects and left
three small ranking and wording faults.

- **A note is cut only when the line needs the room.** The fixed 45% cap cut "person ·
  Near Eastern Languages…" with half the line empty. The row is now a two-column grid (`minmax(0,
  auto) minmax(0, max-content)`): when name and note fit, both are whole; when they don't, the
  free room is shared equally, so the shorter of the two stays whole ("program" beside a long
  title, a short name beside a long note) and the longer gives way, never below about half the
  line. Rejected: QA's flex suggestion (note `flex: 0 1 auto`, name `min-width: 40%`), because
  flex shrinks in proportion to width and cut "program" to "pr…" beside a long title; a wider
  fixed cap (still cuts with room to spare).
- **Copies of one title say what tells them apart, not what they share.** The organiser is named
  only when the organisers differ (Tidepool Hacks: Example Data Science Club / Major League Hacking); copies
  from one organiser say their day ("Gallery Night · program · Jan 8", "… Jan 9"). Rejected:
  one result for all copies (each day stays reachable, as on dev).
- **A page leads by a later word only when no person has the query as a name.** "li" is a
  person surnamed Li, not Email list; "to" is still To do, then a person surnamed To; "do" is
  Done, then To do. Every prefix of all 13 page names ranks as on dev (0 differences). Kept on
  purpose: "lis" still gives Email list first, since no one is named "Lis".
- **A name typed exactly wins a tie** before your star and fit: "lucan hallam-greer" lists Lucan
  Hallam-Greer, then Lucan Pryor Hallam-Greer.
- **A lab's name reads as a name.** The page and roster words a crawl ends a lab name with go
  ("Home Page", "Website", "members"), so does a sentence that runs on from it ("… Group is now
  recruiting …", no longer a lab result), and an all-lower-case name in a note is capitalised:
  "rowse" lists the members as "person · Rowse Lab" (was "rowse lab" and "rowse lab members");
  "home page" and "website" find no person by a lab label.
- **Measured** (live, headless, read-only): both notes of a same-name pair whole at 1280, 1440
  and 1920 in both themes; each key 3.7 ms median (dev 5.9). No new colour, weight or element.
- **Left alone (before P10, or another package's):** records titled as labs still read
  "person"; Enter on a talk does not land (as on dev); a landed People row can sit low on the
  screen (as on dev); the index.html copy is P13's.

## 43. Status and You: every number says what it is, Suggestions folds (P11, 2026-12-22)

The Status page was a set of numbers that did not say what they count, which made them useless. The
suggestions should be optional and foldable, so the page is easier to move through. And here too,
readable means well separated, not less.

- **Every number has its noun on its line (Rule 7).** The Status and You rails list section
  names only. Each count they held repeated its section's heading, which now carries the noun:
  "7 saved pages wait for the next refresh · 0 screenshots wait to be read" (was "0 screenshots
  waiting · 7 saved pages in the inbox", beside a rail "0"), "38 of 40 people rated", "33 core
  items you have not touched", "22 people". The sidebar's Status count is only what needs you
  now ("2 to check"); with nothing to do it is blank. Old saved items no longer count there.
  - **Rejected:** keeping the rail counts with a unit each ("needs you · 3"): the same number,
    twice on one screen.
- **Status starts with what it watches.** Its first line is the last refresh and its outcome,
  in words: "Last refresh today 7:45 PM · every source read · next 9:00 AM tomorrow", or "12
  sources failed (Coverage lists them) · 13 pages need a human click (run atelier unblock)": each
  problem says where to look or what to run, the line runs the column's width, and it breaks
  only after a "·". "Nothing reported yet." is gone. The band names only what needs you ("2
  things need you · 2 stars and 2 email statuses lost their person · see old saved items
  below", the fold's own name) or is empty. The next deadline left the band (it is To do's), and so did the boxed
  "2", a key hint that read as a count. The time on the right says what it is: "report updated".
- **Old saved items fold to the end of Status.** "▸ 4 old saved items no longer match · Enter
  lists them". Each row says what it was in words: "starred · Corin A. Halloway · How tide pools
  recover after storms", "email status ‘replied’ · set Dec 17". The
  16-hex id is a dim line under it. The words come from the pipeline (`orphan_notes`,
  `data.orphans`): the name and kind from the newest state file in `local/backups`, and the
  checked one-liner from `data/profiles.json`. "Enter moves the star to Corin Halloway · same name
  without the middle initial" is offered only with evidence: `data/people_dedupe.json` folded the
  id into that person, or exactly one current person has the same name. The evidence says how the
  names match ("same name" only when they read the same), because "same name" under "Corin A.
  Halloway" and "Corin Halloway" read as false; two different middle initials are two people, so no
  move. A why text that mentions someone is never evidence. Enter merges the record into the
  person's (one state PUT); Ctrl+Z undoes it. `d` forgets the item under the cursor (You's "d
  remove or dismiss"; the footer names it only while the items are listed), and Enter on a
  forgotten one restores it. After a move or a forget the cursor goes to the next item, else
  the one before, else the fold's heading, never back to the page's top. A record that keeps
  nothing (an old star_at with the star off) is not listed or counted, and nothing is written
  for it.
  - **Rejected:** moving stars automatically (it decides for you; ra-orphans' review forbids it
    without evidence); naming the person from a why text (the draft's guess from a name in a why text).
- **You leads with you.** The order is: Your materials (with what you seem drawn to and the
  approve line first), then Suggestions folded, Interests, Exclusions, Ratings, What you might
  be missing, Story bank, and last, folded, "Rule-based order for unrated rows" (the old "Fit
  tiers", with the method sentence the band used to carry). The band names the one next step
  ("Next: approve your profile so ratings can use it", "Next: rate people") or is empty.
- **Suggestions fold, nothing is removed.** "▸ 5 suggestions from your materials and corrections
  · Enter opens". Each interest shows one line of terms (72 characters, the column's measure),
  then "… 22 more terms · Enter shows them", which becomes "fewer terms · Enter folds them". Every
  fold is remembered with the display preferences (`prefs.open`). `a` (approve all) asks you to
  open the fold first, so it never approves what you cannot see.
  - **Rejected:** removing Suggestions (every feature stays on the page); a
    Settings switch (the fold is already the option, with no second place to look); folding
    every section (only the long, rarely used ones fold).
- **No vague why, no "today left".** What you might be missing says "closes in 29 days" (an
  event "happens in 14 days") and names the matched term only when it differs from the
  interest's name ("AI safety", never "AI safety: ai safety"). Its programs overflow reads
  "+ 5 more core, in Opportunities (Enter)", and Enter goes to Opportunities with fit on core
  (was People). Ratings says its count once, on its first row ("38 of 40 people rated by …");
  the heading carries no copy of it 36px above. The folded rule-based section's meta is only
  "fit.toml" (its title already says rule-based).
- **Plain rows, not stock widgets.** The drop zone is a rule row, "Drop saved pages or
  screenshots here · Enter chooses files". It has no side borders, so its text lines up with
  every row (x=426), and the cursor on it is the one every row has (no extra outline box). The
  dashed outline appears only during a drag, as an outline, so nothing shifts. `k` back to the
  first section scrolls to the column's top, so the refresh line is never cut under the band. The
  rail's calendar line is "Subscribe in Calendar" (the webcal address is its href) over "c
  copies the link", on two lines, so no address wraps mid-token and no "·" hangs. c on a Status
  row with no path copies that link.
- **Cost:** one Enter to unfold Suggestions, the rule-based section or an interest's terms; the
  pipeline reads the backups and profiles once per site build while orphans exist. The You
  method sentence is one fold away. `d` for forget is one more letter meaning on one page; R5
  (letters × pages) may rename it.
- **Measured** (the test fixture, 1440×900, light): the rails hold no digit; a text dump of
  Status and You finds no bare number (`tests/test_status_you_numbers_browser.py`). Suggestions
  folded is 46px (454px unfolded in the fixture, about 916px with the real data in S0); the You
  column is 3,223px with the folds closed and 4,289px with them all unfolded. The old saved items
  are one 46px line until unfolded. Text keeps the existing tokens: ink 13px, ink-2 13px, ink-3
  12px (5.74:1 light, 7.96:1 dark per S0).

## 44. To do and Applications: one name, one date form, one red (P12, 2026-12-22)

- **The strip's items line went; its events line stays.** "Next 7 days" above To do named what
  the groups right under it name, so one course was on To do three times for one window
  (the sidebar's "4d", the strip's "4 days", the group's "in 4 days"). Repeating it
  does not help. What stays is the one thing no group holds, this week's campus
  events, as one muted line labelled "Events this week", and only when there are any. This
  continues DESIGN 27, which dropped the strip's "missed" line. **Rejected:** dropping the
  group instead, since the group is where you act (x, Enter, f). **Cost:** To do loses its
  at-a-glance line; the sidebar's Due soon still carries it on every page.
- **The 7-day group is "Closing this week"**, the name Opportunities and the sidebar use (it
  was "This week"). "Due soon" stays only as the sidebar's section label.
- **A kit goes by its program's name.** To do called a kit by the kit's own title ("Northlight
  Impact: Kite Safety course") while Applications, Opportunities and the sidebar
  called the same program "Northlight Kite Safety course". A kit's row, its kit view and
  the sidebar now use the linked listing's `displayTitle`. The kit's own title is the
  Applications panel's "Your kit:" line, so nothing is lost. A kit with no listing keeps its
  own title. **Rejected:** the kit's title everywhere, since the kit is your file and the
  listing is what Opportunities and search find.
- **A submitted kit is one row** (DESIGN 12, a regression S0 found). The slug
  matcher (`kitListing`) missed "skyward-intensive-workshop" against "Skyward workshop for
  student newsletter editors", because the listing lacks "intensive". When no
  listing has every word of a slug of three or more words, the matcher now takes the one
  listing due on the kit's own day that has all but one of them, a distinctive one among
  them. It never runs when some listing has every word: two other programs of one organiser
  can share a listing's day, and that listing still matches its own kit. A kit also counts as done once
  its program is submitted, and To do's Done shows that program's row, not a second one.
  The workshop was in To do's Missed (the kit) and in Done (the listing), and in Applications'
  Submitted and its missed fold. It is now once on each page, as "submitted".
- **One date form in every cell**, Opportunities' own (`cellDate`): "Dec 26", then ", 10:00
  PM" when the hour is known (the page states it, or the kit's own "Due:" line does). The
  year shows only beyond twelve months, with no weekday and no zone, because the hour is
  already in your zone. **One countdown:** "today", "1d", "5d", "2d ago". To do said "Sat,
  Dec 26 · 10:00 PM EST | in 4 days" and Applications said "Dec 26 · in 4 days". Done's
  "finished" day and the Aim note use the same form. The Aim note now says "aim Dec 19, 9:00
  PM": the old "due Mon 5:59 AM" repeated the date cell, with a weekday. A kit without its
  own "Due:" line shows the day only, because its 11:59 PM was an assumption. It keeps the
  "~" mark. Panels and the kit view keep the long form ("due Sat, Dec 26 · 10:00 PM EST"),
  since that is where full detail belongs. **Rejected:** "6h left" inside two days. The hour
  is in the date cell beside it, and "6h left" was a third form.
- **A listing with no date of its own takes its kit's stated one** (`kitInstant`). A conference's
  first-timer grant was "missed, Dec 20" on To do and "no date" on Opportunities. When the
  listing has a date, the kit still counts only within a day of it, as before.
- **One red** (`isUrgent`): red on a deadline means due within a day, the sidebar's rule. The
  rule is now shared by Applications (it was within 7 days) and the kit view (it was the
  calendar day, so tomorrow at 2 PM, 20 hours away, was yellow). To do's rows stay uncoloured,
  because their group header already says "Due today". `ACT_DAYS`'s comment no longer says it
  is red.
- **Applications' deadline column is 216px** (was 184), so "Dec 19, 10:00 PM · 3d ago" is
  drawn whole. To do's column widths are unchanged. **Rejected:** narrowing To do's due and
  left columns to fit the shorter forms. Titles are now the short program names, so the
  space bought little and would have been one more visible change. **Cost:** the 32px come
  out of the program column. Most cells use about 150 of the 216px, and the widest is the
  missed fold's. At 1280 the program column cuts a long bracketed program name and the
  workshop's title, and with the details panel open it cuts a course title that was whole at
  184px. The panel and the cursor still
  give the whole name.
- **Handed on:** Applications' band wording "0 results" goes to P6 (conflict map). The ?
  sheet's "next 7 days on top" (`index.html`) is stale and goes to P2.
- **Measured** (headless, live data, 1440, every non-GET /api aborted):
  - To do's table header moved from y=131 to y=95. The 60px jump between To do and
    Applications (71) is now 24px.
  - a course's title appears 2× → 1× on To do, and the workshop's 2× → 1×.
  - Missed went from 5 to 4.
  - Cells with a weekday or zone went from 9 to 0 on To do and from 0 to 0 on Applications,
    at 1280, 1440 and 1920, light and dark, with no clipped cell and no page error.
  - Red: Applications went from 1 row (a course, 4 days) to 0, since nothing is due within a
    day.
  - Tests: `tests/test_todo_apps_p12_browser.py`. Existing assertions that encoded "in 4 days",
    "6h left", "Sat, Dec 19 · 11:59 PM CST", "This week", the strip, and the kit's title on To
    do now read the new forms.
- **QA fixes (2026-12-22).** QA passed the five acceptance items and found two date
  disagreements, two loose ends and two older rough edges in P12's regions.
  - **One count of days left.** After one countdown form, the two counts read as a bug: a program
    (Jan 11, 5:59 AM) was "19d" on To do and Applications and "20d" on Opportunities, and
    on Jan 10 at 10 AM it was "today" on three pages and "1d" on the fourth. Opportunities'
    days left (`leftText`) now counts as `countdown` does (`dayBucket`): a deadline before
    6 AM is the evening before's, and a day with no hour counts to its own end, so
    date-only counts are unchanged. **Rejected:**
    calendar days everywhere. To do's groups ("Due today") follow the evening rule, so a
    calendar count would put "1d" under "Due today". (Round 2 below extends this one count
    to Opportunities' groups and the sidebar.)
  - **A slug-matched kit dates its listing.** `kitOf` followed only kits that the data
    names, so the workshop read "~Dec 19" on Opportunities (the listing) and "Dec 20, 5:59 AM"
    on Applications and in the kit view (the kit). That is the reverse of what
    `kitRowDue` promises. `kitOf` now uses `kitNameOf`, which covers slug matches, so the
    listing's effective due is the kit's on every page, as for a kit the data names. The
    listing's "~" stays on Opportunities, because the listing itself is unconfirmed.
  - **Submitted means no tick count.** Applications' materials cell for a submitted program
    says "kit", not "kit · 0/3 ticked", which read as unfinished while To do counted it
    done. The panel's "Your kit: … · 0 of 3 ticked" line keeps the count.
  - **x on a kit done by its submission says why** (P9's "no silent changes"). x wrote a
    tick that nothing showed. Now it writes nothing and says "Done because it is submitted:
    change its stage on Applications to reopen it." The kit view's keys line drops "x done"
    for such a kit, and the check's label reads "Done, submitted".
  - **The Applications panel states a kit's deadline once.** Its "due Sun, Dec 20 · 2:00 PM
    CST" line repeated the listing's own "Closes … (your time)" line below it. The line now
    shows only when the listing states no instant or a different one, or when the kit has
    no listing.
  - **Rule 8:** the kit view's hour (`.td-time`, "9:00 PM CST") is 12px (was 11.5px).
  - **A missed row is quiet across.** To do dimmed a missed row's title but not its date or
    countdown (`.todo-row td.date` outranked `tr.is-grey > td`). All three are now the dim
    ink.
  - Tests: eight more in `tests/test_todo_apps_p12_browser.py`, and
    `test_applications_browser.py`'s panel check reads the listing's "Closes" line.
- **QA round 2 (2026-12-22).** Counting days left with `dayBucket` on
  Opportunities moved the two-numbers defect instead of removing it, in two places.
  - **A row's group counts its own number.** A deadline before 6 AM exactly eight calendar
    days out read "7d" but sat under "Next few weeks", while every other "7d" sat under
    "Closing this week" (a program due Jan 14, 5:59 AM, seen at Jan 6, 10 AM; two more the same;
    19 listings close before 6 AM). `oppGroup` now groups by `daysLeft`, the
    one count `leftText` shows, so "Closing this week" means n ≤ 7 on To do and Opportunities.
    Passed is still judged by the calendar day and the instant, and a row dated only by your
    own follow-up or due day keeps its calendar count. **Rejected:** going back to calendar
    days on Opportunities. That brings back "20d" beside To do's "19d".
  - **The sidebar's "Closing this week" counts as Opportunities does.** `dueWhen` and
    `closingSoon` (P7's) counted calendar days, so a listing due Dec 25, 2:00 AM read "1d" in the
    sidebar and "today" on Opportunities at Dec 24, 10 AM. Both now use `daysLeft`, so the row
    that reads "7d" is listed and counts "7d" in both places. It is still never red.
  - **Review item (P4's grouping):** this moves a pre-6 AM listing one group up,
    from "Next few weeks" to "Closing this week", at the 8-day edge. It changes no row's date,
    hides nothing and removes nothing. It follows
    the rule that one deadline shows one number in one place.
  - Tests: two more in `tests/test_todo_apps_p12_browser.py` (an unstarred listing due
    Mon Dec 28, 1:59 AM: "7d" under "Closing this week" at Sun Dec 20, 10 AM; "today" in the
    sidebar and on Opportunities at Sun Dec 27, 10 AM).
  - **Left as found (pre-existing, not P12's):** on To do, x on the workshop's Done row (the
    listing, not its kit) sends a write that changes `star_at` and says nothing; Enter there
    opens the listing on Opportunities and Esc lands on the tab bar, so its kit is reached
    only from Applications' materials cell; Applications' due cell draws no "~" for an
    unconfirmed date (`appsDueCell` does not use `uncCell`); missed rows in Applications'
    fold are not dimmed (`appsRow` sets `is-grey` only for "progress"); one course's panel states
    its deadline twice and "No time of day stated" contradicts its "Closes … 9:00 PM" line;
    the workshop kit's "about 6 AM Mon" on a Sunday and "aim for tonight" on a past kit (data);
    the course's "closes Dec 27" meta beside "Dec 26, 9:00 PM"; and round 1's (a) "0 results",
    (c) the bracketed fold count, (d) To do's "†" band line, (f) Esc from a kit opened via
    Applications landing on To do.
- **QA round 3 (2026-12-22): soonest first is the order the counts say.** Every list sorted
  "soonest first" ordered by calendar day, then title, while its labels count `daysLeft`, so
  within one calendar day a pre-6 AM deadline ("today") could sit under a same-day listing with
  no hour ("1d"). On Opportunities the days left stepped backwards down the page; in the
  sidebar's "Closing this week", which cuts its rows to fit, the "today" row could be the one
  cut. One key now orders them all: `dueKey`, the instant `daysLeft` counts from (the page's or
  kit's time, else the end of the day; a follow-up or target date ends its own day), with the
  title as the last tie (`bySoonest`). It never disagrees with the count, since a later instant
  never has fewer days left.
  - Changed: Opportunities' date and days-left columns and the starred group, the relevance
    tie-break, the sidebar's `closingSoon` (within P7's core-before-maybe rank), the "next:" lead line (`nextDeadlines`), You's
    "What you might be missing" and "Events this week". The lead line also counted calendar
    days ("1 day" beside the row's "today") and named a deadline whose instant had passed; it
    now uses `daysLeft` and skips a passed instant, as its row says "passed".
  - Already right, unchanged: To do (`tdGroups`, by effective instant), Applications (by its
    instant) and the sidebar's Due soon (by instant).
  - Tests: seven more in `tests/test_todo_apps_p12_browser.py`, at Sun Dec 27, 4 AM (before
    6 AM), Sun 11:30 PM and Mon 12:30 AM (across midnight), with a listing due Mon 1:59 AM and
    one due Mon with no hour whose title sorts first. Within each Opportunities date group and
    in the sidebar, days left never goes down.
- **Merge onto dev (2026-12-22): the deadline column is as wide as its widest date.** Dev's
  table is narrower at 1280 with the details panel open (707px), so the fixed 216px left the
  program column 227px, under Applications' 240px floor (`APPS_PROGRAM_MIN`;
  `test_nothing_overflows_sideways` failed). **Chose** `dueColW`: the widest due text of every
  Applications row (folded ones too, so opening a fold never moves the columns), measured in
  the table's font, plus the cell's padding, between 184 and 216px. With no hour-and-"ago" date
  the column is back to 184 and the program to 259px; with one it is drawn whole, as P12 ruled.
  **Rejected:** a fixed 203px (cuts "Dec 18, 5:59 AM · 1d ago"); lowering the floor; dropping
  materials at 1280. **Cost:** when a row does show the long form, the program column is again
  227px at 1280 with the panel open (the panel and the cursor give the whole name). Tests:
  `test_nothing_overflows_sideways` (no due cell cut) and P12's long-cell check, with the panel
  open.

## 46. The Email list keeps its links, and the header names each mark (P14, 2026-12-22)

The links belong on the Email list too, and the arrow keys should walk it, without making the page
uglier. (Reserved
as 45 in the plan; S0 moved the reservations up one, since 32 was taken.)

- **Links are the last column the Email list gives up.** The marks (⌂ lab, ↗ page, @ email)
  were already in every row with the panel closed, and → already walked them. But the panel
  opens on Enter, and with it open at 1280 and 1440 the links column (priority 2.8) was the
  first to go, so → went from "what they work on" straight into the panel and the row showed no
  links at all. By the column arithmetic (computed, not shot: no one on real data has an email
  status yet) the same would happen at 1280 with the panel closed once anyone has one: the
  170px status · follow-up column needs 1090px of a 1064px table, and links went first. **Chose** priority 1.4 for links
  on the Email list only: dept, then status · follow-up, then ug give way first, and the panel
  shows all three for the current row. Measured on real data: links are in the row at all
  three widths with the panel open and closed (before: missing at 1280 and 1440 with the panel
  open); at 1440 with the panel open the row is name, fit, ug, what they work on (413px),
  links (dept goes; before, links went); at 1280 with the panel open it is name, fit, what
  they work on (383px), links (ug goes too: the 727px table cannot hold both). → walks ⌂ ↗ @
  and then enters the panel; ↑ ↓ stay on the same mark; Enter opens it (all already true,
  now reachable). **Rejected:** a 1.4 everywhere (People keeps its order: there the links are
  one column among many and dept names the lab); widening the table or narrowing the "what
  they work on" minimum (300px with the panel open) for it. **Cost:** with the panel open,
  dept (and at 1280 ug) leave the row for the panel.
- **The header names the marks at 12px, and each mark sits under its word.** The sub-labels
  ("undergrads", "lab page email") were 10px, under the 12px floor (Rule 8). **Chose** glyphs
  with a 12px header over words in every row: "lab · page · email" on every row is the
  repetition rejected before (one label printed on 25 rows), and the marks are the accessible names' short form already. At 12px "lab page email"
  is 101.2px (mono), which made the marks (packed into the left 55px) sit under the wrong words,
  @ under "page". So the slots are now set in the header's 12px ch and each 13px mark starts
  half its width before its word's middle (lab 1.5ch, page 6ch, email 11.5ch); a trailing ? *
  or † never pulls a mark off its word, since the mark starts its slot rather than being
  centred. Measured: every mark within 1.5px of its word's middle at 1280, 1440 and 1920, on
  People and the Email list. **Fit without wider columns:** "lab page email" may use the links
  header's own 8px right padding (101.2px in a 112px column whose text box is 96px), so the
  links column keeps 112px and its place at 1280 on People (+8px there would have dropped it
  whenever an email status column shows); ug goes 80 → 82px for "undergrads" (72.3px; its
  header has no right padding), 9.8px clear of the next header. **Rejected:** widening links to
  120 and ug to 84 (People at 1280 with an email status lost its links column); 11px (still
  under the floor); dropping the sub-line (p6 chose the two-line header; changing it is a
  review item). **Cost:** 2px from "what they work on" on People, Starred and Email list; the
  header's two lines are now the same size and colour (the label is the code, the line under
  it says it).
- **Contrast and links:** the sub-label is --ink-3 (5.7:1 light, 7.9:1 dark) and the marks pass
  AA in both themes (tested). On real data every web link on the Email list answered 200 to a GET
  but one, a lab site with an expired TLS certificate (a data issue for the link checker, not
  this page).
- Tests: `tests/test_email_links_keys_browser.py`.

## 47. One kind word: what you do, then what it is (P15, 2026-12-22)

- **The "type" column becomes "kind": a verb in ink, then a dim noun** ("apply fellowship",
  "attend conference", "compete hackathon"). A conference is not the same thing as an
  application for a fellowship, and the list has to say which is which.
  **Chose** three verbs (apply, attend, compete), because the verb is the decision; the noun
  comes from one fixed list of 18 words, each 12 characters or fewer. A noun that only
  repeats the verb (competition, event, other) is left out, so the cell reads `compete`.
  **Rejected:** a separator in the cell (the dim weight already separates them) and a kind
  filter (no one asked; sorting by the column groups verbs, then nouns). Copied text uses
  `apply · fellowship`.
- **Source:** the evidence-read reachability row when there is one (1,181 of 1,183 catalogue
  rows), else a fixed map from `opp_type` and `type` in `kind.py`. The map is code, not
  config: it is a classification, not a preference.
- **The date says what it is.** A deadline prints bare, as before; a date that is the day the
  thing happens reads `on Mar 19` (one dim word, only on those rows). The panel says
  `Apply by …`, `Enter by …` (compete), `Happens … · register-by date not stated` or
  `Not announced`. The role comes from where the date came from (the calendars, or a catalogue
  event whose date text names no apply or register date), not from the kind: on the real data
  most attend rows carry an application deadline, and they keep "Apply by". A catalogue event
  with no date text of its own is decided by its reading: a date inside the dates its duration
  names ("3 days (January 19-21, 2027)") is the day an attend or compete event happens, a date
  before them closes (a register-by date), and an apply reading's date closes. QA found the
  first version gave 0 of 972 listed rows an `on` date, because those events carry no date
  text.
- **Cost:** the column is 48px wider (112 → 160). The longest words, "apply travel grant" and
  "attend insight day", need 157px; at 150 QA found them cut with an ellipsis, so the
  browser test now carries both. **Measured** on the real data (2026-12-22, after the QA
  fixes): 2,317 programs; 1,761 apply, 361 compete, 195 attend; 993 dates close, 104 happen
  (20 of them catalogue events, 0 before), 1,220 have no role (no date, or the evidence does
  not decide); no noun over 12 characters. Of the 100 catalogue events, 59 have no date, 20
  happen, 11 close and 10 stay undecided (their reading names no dates).

## 48. Getting there and length, facts first (P16 Half A, 2026-12-22)

- **Two cells on Opportunities and Funded:** `getting there` (190px: the longest,
  "no flight · not stated", needs 188) says the decision word
  first, then who pays when a trip costs something: `remote`, `no trip`, `Chicago`,
  `near <base>`, `no flight · you pay`, `flight · paid`, `abroad · not stated`, `–`. `length`
  (56px, the lowest priority) says `4 h`, `3 d`, `10 wk`, `5 mo`, `1 yr` or `–`; when it does
  not fit (1280, or the panel open) its word joins the item's tail, where it never gives way:
  the title takes the ellipsis, because a number without its noun ("· 11…") breaks "every
  number has its noun". Hours win over the days only for a program of a day or less, and
  hours a week (or a month, or a day) are a load, not a length: "about 1 month, 2-4
  hours/week" is `4 wk`, not `4 h` (QA found 12 such rows). Long or
  far programs are not removed: the list shows how near they are, so that they can be told apart
  and ordered. Nothing is reordered yet (`order = "off"`): the facts ship now, the
  order after the questions (Half B).
- **Words:** "paid" means travel is paid in full; an unknown fare is "not stated", never
  "paid" or "~" ("~" stays "not confirmed"). Hybrid with a city is a real trip; a format the
  page does not state, with a place, counts as in person, and the panel says so. A program
  that moves between sites counts its farthest; otherwise the nearest site counts.
  **Rejected:** state lists for "near" (a whole state counts as near, however far across
  it a city is): distances are great-circle km from an offline gazetteer at import time
  (`atlr reach import`, GeoNames via `geonamescache`, MIT; the data CC BY 4.0, recalled),
  so a site build never geocodes. A place's own name wins over another place's alternate
  name (GeoNames lists one Oregon town among a California city's alternates).
- **The panel block** "Getting there" sits after "Why listed": the words, the place and the
  miles from the nearer base, then Travel and Housing with the page's own quote. Unknowns are
  sentences: "the page doesn't say. Counted as you pay.", "page not read (it blocks automated
  reading). Not denied, only unknown.", "the reading said funded but quoted nothing about
  travel; treated as not stated.", "Length: not stated. Counted as 2 days."
- **Funded** keeps its rows; its covers cell drops "travel" when getting there already states
  the fare (one fact in one place).
- **Config:** `local/reach.toml` (`reach.example.toml` committed with no bases), validated
  like `fit.toml`; a broken file is the failed step "Getting there"; a base with
  `when = "breaks"` counts on breaks only, judged by the program's own dates: the first day
  its reading's duration names (you travel then), else the one season it names, else the
  item's term, and only then the deadline. The first version used the deadline for almost
  every row, so a May program with a December deadline counted a break-only base in winter
  break. The example's breaks are summer, winter and spring (`03-08` to `03-16`), as in the
  spec. The tests' bases are invented (Chicago and "Second"): a real one says where the user
  lives.
- **Private data:** the readings live in `private-data/reach.jsonl` (gitignored), never under
  `site/`; `atlr reach import` refuses a path this checkout would commit. The demo build
  writes no `reach`, and both columns hide. A reading is untrusted text: a `days` that is not
  a finite length up to a hundred years is unstated, duration and place texts are read to 200
  characters, and a failure in the cells is the failed step "Getting there", never a failed
  build.
- **Measured** on the real data (2026-12-22): 1,183 readings imported, 725 with a located
  place, 55 named places not found (mostly "various host sites"); 1,325 of 2,317 programs
  carry a cell (campus rows with no place count as Chicago). Words: Chicago 241, `–` 213,
  flight · not stated 181, abroad · not stated 111, remote 105, flight · part-paid 101,
  flight · paid 82, no trip 77, abroad · part-paid 66, abroad · paid 45, the rest under 31
  each. 11 travel and 11 housing claims were downgraded for saying nothing about it; 2 reading
  rows join no program (a warning).
- **The page's words are whole words.** The import matched "trip" in "ASTRIP", "board" in
  "Leaderboard" and "hous" in "MoonHouse", so unrelated text showed as the page's words and
  a claim with no real quote escaped the "not stated" rule. Now whole words only ("board" but
  not "board of"). After the re-import: 14 housing and 2 travel quotes changed, one housing
  claim fell to not stated; 11 travel and 12 housing claims are now unquoted.
- **With the panel open, kind and getting there leave the list** (both, at 1280 and 1440 on
  the real list).
  **Chose** to accept it: the panel's first line repeats the kind (`apply · fellowship · 10
  wk`) and its Getting there block says the rest, so nothing is lost, only moved beside the
  row. **Cost:** P15's "same place, every page" holds for the list with the panel closed, not
  while it is open. **Rejected:** narrowing the title below its 32-character floor to keep
  them, because the title is what the user reads first.

## 49. Copy an application into Google Docs as a table (P17, 2026-12-22)

*One program is now a document, not a table: entry 61. The list (`C` twice) is as below.*

- **`C` on a program row (Opportunities, Funded, Starred) or in its panel** copies that
  program as a two-column table: name and kind, deadline (your zone first, then AoE), apply
  link, official page, first-years, materials, letters, each prompt byte for byte with its
  limit, your past pieces (up to three linked titles per prompt, yours only, "authorship
  uncertain" marked), getting there and "check the form before you submit". **`C` again
  within 4 s** copies one table of every program row shown (first 300). The copy goes into
  Google Docs as a table, and one program's copy holds what filling out its application needs.
  **Chose** shift-C because in a To do kit
  it already means "copy everything for an application", so the letter keeps one meaning.
  **Rejected:** ⌘C (the browser's copy and today's copy-name), ⌘⇧C (Chrome's inspector), a
  new letter. Discoverable through one link-styled stop in the panel, `copy for Docs (C)`, and
  four words on the existing `t y c f` line of the `?` sheet ("C copies for Docs": the sheet is full at 1440x900, so "Google" did not fit); no new button chrome.
- **Past pieces are titles only** (decided on review): the matched lines are an AI judgment
  about the user's writing that they have not reviewed, so `/api/apply` never sends them.
- **Paste-safe HTML:** table, b, a (https only), ul and li, with borders and padding inline and
  no colour, background, font or class, so a dark page never pastes pale text. Plain text is
  `Field<TAB>Value` (one program) or TSV with a header (the list).
- **Data path:** `GET /api/apply` (served mode only) joins the private requirements, prompt
  matches and writing catalogue under `local/writing/`; it is read on every request and never
  written under `site/`. The page preloads it at idle so the copy runs inside the key press.
  Static mode copies the item rows and says "materials and prompts need atlr serve".
- **Not measured yet:** paste fidelity in a real Google Doc (queued for a human check).
- **Merge onto dev (2026-12-22), entries 47–49 with P1–P14.** "copy for Docs (C)" sits in
  the program panel's actions line beside the star: P5 moved the pages into that block and
  dropped the Links section it used to close. The getting-there block follows why it is here,
  and the panel's date line is P15's ("Apply by …", "Happens …") inside P5's "When" section.
  The length word in the item tail is set like P4's stage (`.pl`, never cut) ahead of the parts
  that give way. **Costs found:** the 160px kind column (was 112) leaves Funded's item column
  406px at 1440, so Lakemont's title is whole from 1528, not 1480 (its tags still give way
  first). A narrower item column also showed a P4 edge: with every tail part dropped, the
  title sat 0.5px above a plain row's; the tail's empty first line is now set in the " · "'s
  font (`.pwi::before`), so it keeps the baseline. The same 48px can push Opportunities' stage
  column (pri 2) out where it just fit (the To do fixtures at 1440); the stage then reads
  whole after the title, as P4 set it ("Argonne summer internship · done"). The ? sheet's
  Opportunities group gains "Copy for Docs · C".

## 50. Combined QA after P1–P17: where the packages met (2026-12-22)

The combined QA pass ran every page on the merged dev at 1280, 1440 and 1920, light and dark,
partly on a scratch copy of the data with the reach readings joined (the live `site/data.json`
was written at 09:25, before the kind and reach commits). Each fix below has a browser test
with invented fixtures (`tests/test_cqa_*_browser.py`, `tests/test_cqa_pipeline.py`).

- **The live site has no kind or reach yet: not fixed here.** None of the 5,398 live items has a
  `kind` or `reach` key, so the kind column shows the old nouns and getting there and length
  are hidden. The code is right; the data needs writing again. **Chose** not to rewrite the
  user's site from a worktree: the next daily refresh after merge (or `atlr run --light`) writes it.
  **Cost:** until then the live page shows none of P15–P17's columns.
- **Kind outranks getting there and length.** Getting there was priority 1.4, above kind's 1.5,
  so at 1280 kind left first; with the panel open, kind (3.5) left before length (3.3).
  **Chose** getting there 1.6, and with the panel open length 3.9 and getting there 3.55, so
  length leaves first, then getting there, then kind, as entry 48 says. Before a column under
  priority 2 leaves, the wide columns narrow towards their floor first (Funded's covers,
  240 → 150px): Funded at 1280 lost its kind for want of 50px (re-QA below: it was 139px, and
  the narrowing now happens only when it keeps the column). **Rejected:** a fixed column set
  per width. **Cost:** at 1440 Funded can lose getting there where it used to lose kind; the
  covers cell then says "travel" (next point), and the panel says the rest.
- **Funded's covers keep "travel" while getting there is off screen.** It dropped "travel"
  whenever the reading stated a fare, even with that column hidden: 111 Funded rows then read
  "Covers: nothing stated". Now "one fact in one place" holds only while the place is on
  screen.
- **A title keeps P4's 32 characters beside its stage and length word.** Funded at 1440 cut
  titles to 22–24 characters ("Skyward bootcamp for u… · submitted · 12 d"). The item
  column's floor is now the widest row's first 32 characters plus the words that never give
  way beside it (the stage, and the length word when its column is gone; re-QA below: the
  plain row's floor), measured in the
  table's font; columns drop by priority until it fits. **Rejected:** letting the length word
  give way (a number keeps its noun, entry 48) and a CSS `min-width` on the title (it pads a
  short title, entry 36). **Cost:** a column more can leave at 1280 when a row has a long stage.
- **A fold row's cursor fills its words, not the row.** "▸ 3 starred have passed · Enter lists
  them" is one cell across all columns, so the deep fill was the table's width. The user wants the
  deep fill only where the cursor is, never along a whole row. Every fold row's words
  now sit in a span that takes the fill and the foot rule; the cell keeps the row's whisper.
- **The Docs copy says first-years as the list does.** It read the application page's reading or
  the listing's word, the list read `open_score`: about 100 of 300 rows disagreed, and "~4
  likely" copied as "yes". The copy now leads with the list's words ("~4 likely (low
  confidence)", "unclear" for the list's "–", "1 no") and names a source that disagrees ("· the
  application page: yes"). **Rejected:** dropping the other readings (they are evidence).
- **"not announced", not "no date".** The list said "no date" and grouped it under "No date
  yet" while the panel and the copy said "Not announced" (the lead's date rule). One word now:
  the cell "not announced" (the date column widens to 122px when a row needs it), the group
  "Not announced", Applications' cell too. A kit of your own with no listing keeps "no date".
- **Skyward is one row again.** The live listing became "(future cohorts)" with no date, and P12
  only paired a kit with a listing due on the kit's own day, so the kit came back as a missed
  row beside the submitted listing. **Chose** also pairing on the site the kit's Link line names
  (the kit's `form_url` host equals one of the listing's hosts), still only for a listing with
  all of the slug's words but one, a distinctive one among them. **Rejected:** matching on the
  listing's stage (it changes as you work; the match is cached per kit list) and on
  `former_ids` (a kit names no id).
- **To do starts on the first thing due.** Before the kits arrive the first row is a listing;
  the cursor followed that listing into Missed. As on Applications, a cursor still on row 0 when
  the kits come stays on row 0.
- **Applications: a mostly empty "since" goes before link,** and both give way while a program
  name that would fit without them is cut (at 1440 with the panel open, four of eight names were
  cut while since, empty on seven rows, kept 80px). At 1280 with the panel open the cut stays
  (entry 44).
- **Due soon is a Tab region:** sidebar → Due soon → toolbar → table → details. ↓ through the
  sidebar opened every page on the way. The ? sheet says "Tab from the sidebar"; its cost is
  below.
- **People duplicates: a light refresh folds people too.** The People rows came from the last
  full run, made before the dedupe fixes of 21 Dec; a light refresh reused them unchanged.
  `run_light` now runs `dedupe_people` over them (no report, no new emails, so nothing new
  contradicts). Measured on the live state: 99 duplicated names → 68. **Not
  fixed:** the 68 left are the dedupe's deliberate "ambiguous" pairs (a common name with no shared
  identifier; rosters in different families). Loosening those rules risks moving a star to a stranger; they stay in `data/people_dedupe.json` for a check by hand.
- **People: links keep their place at 1280 with a status** (entry 46): before the links column
  leaves, name and dept narrow. **Status words are whole:** a column whose words are known
  sizes to its widest cell (People's email 100 → up to 160px for "drafted today"; the Email
  list's status · follow-up 170 → up to 240px for "Dec 22 · follow up Dec 29").
- **Starred's band counts only what is folded:** "10 shown · 3 folded" was said over three
  listed rows under a caption. **A star is never filtered out of the pin:** "Any AI" hid a
  starred person from All's "starred first" block while Starred and the Email list had them.
  **A search lists names the AI filter leaves out,** under "left out by the filter “Any AI”
  (N), they match the search · a changes the AI filter" (People's search said nothing matched a
  fit-5 person whom You and ⌘K listed). **Rejected:** dropping the filter under a search (a
  filtered search is a real question).
- **Keys:** → in the details stays there (it fell through to the table and threw focus to a
  cell); a menu a key opened from the table (a, f, e) gives focus back to the table on a pick
  or Esc; a and f open their menus from the toolbar too, so the button named "(a)" answers a.
- **The ? sheet names what the pages have:** You's sections (materials, suggestions,
  interests, exclusions, ratings, missing, story bank) and "Rule-based order", Status's
  sections and "Old saved items · ⏎ · d", People's fit tier filter "from You's rule-based
  order".
- **Coverage has one home, Settings:** the sidebar lights Settings on Coverage, and Esc from its
  table goes back to the Settings row you opened it from. **One set of failure words:**
  Coverage's band and Settings say "12 failed · 29 warnings" (the band said "0 failed", counting
  units only, over "Failed sources (12)"; Settings said "41 issues").
- **You › Ratings says what it counts:** the rater rates every row the site lists, people and
  open programs, so "5324 of 5364 people rated" sat over a People page of 3,070. It now reads
  "5324 of 5364 people and programs rated". **Rejected:** counting People's rows in the page
  (a rating run updates the store, not the page's data, so its progress would read 0 until the
  next refresh). **Esc that clears the fit filter** keeps focus and the cursor on its row.
- **Tab now has four stops,** sidebar → Due soon → toolbar → table (→ details), where P9 had
  three; Due soon is skipped when it is empty. **Cost:** one more Tab from the sidebar to the
  toolbar; Shift+Tab from the toolbar reaches Due soon in one.
- **Settings:** the "now" column is as wide as its widest value (200 to 400px), so "· next
  9:00am tomorrow" shows; the interest areas' explanation wraps. "Not interested in" says it
  is the AI rating's list and names You › Exclusions (N terms) for the rule-based order; the
  Exclusions hint names Settings back. **Rejected:** merging the two lists (different jobs:
  the AI rating's prompt, and the rule tiers); a merge is a review item. **New's band** shortens
  its count when the lens note beside it is cut, not only when the whole strip overflows.

### 50, re-QA: what the first round of fixes broke or left (2026-12-22)

The re-QA served this worktree's site files over the live data (reach readings joined on a
scratch copy), headless Chromium at 1280, 1440 and 1920, light and dark, panel open and closed.
The widths below are measured the same way after these fixes. Each fix has a browser test with
invented fixtures (`tests/test_cqa_*_browser.py`, `test_status_you_numbers_browser.py`) that
fails on the first round's `app.js`.

- **The title floor is the plain row's.** The floor above took the widest row, its stage and
  length word included, so one row ("Skyward bootcamp for university " · submitted · 12 d,
  419px) set the item column for 944 and getting there left Opportunities at 1440 for want of
  about 15px; P16's columns showed only at 1920. **Chose:** the floor is 32 characters and the
  length word; a row with a stage (about 5 of 940, all yours) keeps the stage whole in the
  length word's place and at least 24 characters of its title (24 + "not started" is 318px,
  under the plain rows' 333, so no stage row sets the floor). **Rejected:** a percentile floor
  (a rule nobody can predict from the screen) and the old widest-row floor. **Cost:** a stage
  row's length is in the panel and To do, not the list; at 1440 its title shows about 30
  characters. Measured: Opportunities at 1440 now keeps kind, getting there and length (item
  348px); a stage row never changes the column set (a test compares with and without one).
- **The length word joins the item whenever its column is gone,** also with getting there gone
  (1280, the panel open). It joined only while getting there was on screen, so at 1280 it was
  nowhere in the list.
- **A wide column narrows only when that keeps the column, and only as far as 9 in 10 of its
  cells stay whole.** The first round narrowed covers 240 → 150 and then dropped kind anyway
  at 1280 (315 of 913 covers cut, 280 with travel, for nothing). Now the narrowing happens only
  if it alone saves the column, down to the width that keeps 90% of the column's cells whole
  (covers with travel needs all 240). The one exception is the last resort: with nothing left to
  drop (Funded at 1280 with the panel open), covers narrows before a title goes under its floor
  (it kept 240 while 439 titles fell under 32 characters). **Cost:** Funded at 1440 with the
  panel open drops open and link (the panel has both) where covers used to be cut.
- **Funded at 1280 has no kind column: decided, not fixed.** With the panel closed it needs
  x 34 + date 148 + days 84 + open 92 + kind 160 + item 333 + covers 240 + link 72 = 1163px
  of 1024. Keeping it means cutting covers (Funded's reason to exist) and titles under their
  floor, or dropping open and link, two columns for one. **Chose** covers whole and kind in the
  panel's first line; Funded keeps kind from 1440. The first round's line "Funded at 1280 lost
  its kind for want of 50px" was wrong: it was 139px.
- **People keeps its links at 1280 without narrowing the names.** To keep them beside an email
  status the first round narrowed name 176 → 136 and ug 82 → 62 (107 of 379 names cut,
  "underg…"). Now "what they work on", cut on most rows at 1280 anyway (343 of 379, now 361),
  gives down to 300px, the floor it has with the panel open; names and ug stay whole. It gives
  that room for the email status, the department and the links only, and with the panel open
  down to 216px (~25 characters; the panel shows the selected row's whole) for the status alone:
  at 1280 with the fit column the status (120px) left for want of 77px. **Rejected:** dropping
  dept (lab-first) or the links (DESIGN 46) at 1280. **Cost:** where the explanation cannot give
  enough, a column leaves instead of a name narrowing: the links at 1024, and the department at
  1440 with the panel open (19px short, as before DESIGN 50; the panel names it).
- **A search counts the names the filter leaves out:** "2 of 3,070 match · 2 of them left out
  by the filter" (it said "0 of 3,070 match · 947 after the filters" over the two rows under
  the caption), and the columns fit the rows listed, those under the caption too (an all-empty
  email column showed while "what they work on" was cut).
- **Settings: the now column says when, the about column what comes next.** "refreshed today
  9:25am · next 9:00am tomorrow" widened now to 371px and 13 about cells were cut at 1280 beside
  values like "on". Now the value is "refreshed today 9:25am" (now stays 200px) and "next 9:00am
  tomorrow · Enter opens the coverage report" is the about text; an about text too long for its
  column wraps onto a second line (the "Not interested in" cross-reference), one-line rows keep
  their 32px. Measured: 0 cut cells at 1280, 1440 and 1920 (was 13, 1 and 0).
- **Dates and kinds in the list are whole.** "Nov 29, 2027, 6:59 AM" was cut in the 148px date
  column (2 rows): a date that needs its year leaves its hour to the panel. "attend travel
  grant" needs 167px of kind's 160 (2 rows): kind is as wide as its longest words on screen, up
  to 176. Measured: 0 cut date or kind cells on Opportunities and Funded.
- **A jump lands on its row:** a jump to a program under "▸ N starred have passed" (To do's
  Enter on a missed row, a link to `#item=`) left the cursor on the first row; it now lists the
  fold, or loosens the filters step by step, as ⌘K does. **Enter on a Done row whose program
  has a kit opens the kit** (Skyward went to Opportunities, Northlight opened its kit); Esc comes
  back to the row.
- **Covers read out a fare getting there states:** a blank covers cell said "Covers: nothing
  stated" to a screen reader on 110 rows at 1920; it says "travel (getting there: flight ·
  paid)".
- **One person, two rows: = says so.** The light refresh's dedupe folded four people (63 → 49
  duplicated names); 49 stay apart because nothing proves them one person: a common surname on two or three rosters, or two rosters of
  different families, also where both describe the same work. The rules that keep them apart also
  keep two real people of one name apart, in two departments. **Chose** the check by hand
  the report promised, made one key: on a row whose name another row has, the panel lists the other rows and = records them
  as one person (`same` in the tracking record, the server checks it like `moved_from`); the
  next refresh, light or full, folds them as on a concrete identifier ("you said so"), the star
  and notes following through `merged_ids`. A conflict (two different own emails) still keeps
  them apart, and the report says "you said one person, but …". = again undoes it.
  **Rejected:** loosening the common-name and family rules (a star moves to a stranger), and
  folding in the page at once (the site's own fold runs before your records load; a fold the
  refresh makes is one the whole pipeline agrees with). **Cost:** the rows stay two until the
  next refresh, and the 49 names wait for you to look at them.

### 50, re-QA 2: = reaches every row the dedupe would fold (2026-12-22)

The second re-QA ran this branch's dedupe over a copy of the live state: 91 groups of one name
key stay two or more rows, and 30 of them are printed differently ("Wren M Hollis" / "Wren
M. Hollis" / "Wren Hollis", "Pat Tamsin" / "Patricia L. Tamsin"; names invented here). = matched printed
names, so on those rows the panel had no block and = said "has one row, nothing to join" over the second row. The "49 stay
apart" above counted identical names only. Each fix has a test that fails on the first
re-QA's `app.js` (`test_cqa_people_browser.py`, `test_cqa_opps_browser.py`,
`test_status_you_numbers_browser.py`) or a Python test (`test_people_dedupe.py`,
`test_cqa_pipeline.py`).

- **The page reads the dedupe's own reading of names.** **Chose:** the site build ships, on
  every People row, `namesakes`: the rows whose names `names_agree` reads as maybe one person's
  ("same", "nickname", "initial"; the same parse, nickname map and middle-initial rule), each
  with the conflict that keeps the two apart even when you say so (`apart`: "different
  emails", "one directory lists the name twice", or null). The panel's block ("Another row
  that may be this person", a jump to each, the department beside each name) and = use it.
  Measured on the live state after the dedupe: all 91 groups are reached (was 61), plus 20 rows
  the name key alone misses ("Sam Orley" / "Samuel Orley", "Oskar Venn" /
  "Oskar Venn lab"); 6 rows of three people, each printed
  alike, carry different own emails. **Rejected:** a JS port of `person_key` (a second copy of
  the credential, nickname and particle rules that drifts from the Python, and the key alone
  both misses nickname and lab-row pairs and includes names with different middle initials,
  which the dedupe never folds), and shipping only the key (the same two faults). **Cost:**
  about 15 bytes per People row in `data.js` (45 KB of 25 MB), and the live page shows the
  wider reach only after the next refresh writes the data; until then it falls back to rows
  printed alike, as before.
- **= never promises a fold the refresh refuses.** A pair with a conflict is listed with
  "kept apart: different emails", the note says "= cannot join them", and = says "the refresh
  keeps Sam Orley's rows apart (different emails), so = cannot join them" and saves
  nothing. Before, = saved `same` and said "the next refresh folds them", and the refresh kept
  them apart (the report's "you said one person, but …"). Of several rows, = joins only those
  with no conflict or name clash between them (the dedupe keeps a whole group apart when two
  members clash). Names with different middle initials are not offered at all. **Not covered:**
  a pair the contacts step split within a run (`apart` ids) is not known at site build; the
  report still says why.
- **Settings' now column stays narrow while a refresh runs.** "refreshing now (light: update
  deadlines)" has no " · ", so the whole line went to the now column (332px, 400 in another
  run; about 13 about cells wrapped at 1280). **Chose:** the step goes to the about column, as
  "next …" does: now reads "refreshing now", about "at the step “light: update deadlines” ·
  Enter opens the coverage report"; a failed or stopped refresh likewise ("last refresh
  failed" · "at the step “write site”"). Measured with a test at 1280: the now column is 200px
  for these lines and 206px for "not refreshed for 3 days", the refresh row one line high.
  **Rejected:** a hard 200px cap with an ellipsis (it cuts the value) and changing the health
  line's text (the status bar and the tooltip read it whole).
- **One bracket in the covers label:** partial travel read "travel (part) (getting there: abroad
  · part-paid)"; it now reads "travel (part; getting there: abroad · part-paid)".
- **A People search nothing matches says only that:** "0 of 3,070 match · 947 of 3,070 after
  the filters" over an empty list now reads "0 of 3,070 match"; the filters' count was about
  rows the search does not list. **Not changed:** Applications at 1280 with the panel open cuts
  titles to 29 characters, as before (entry 44 keeps that cut).

### 50, re-QA 3: = promises only what the refresh does (2026-12-22)

The third re-QA found 2 rows of 368 where = still promised a fold the refresh refused, and
where saying it undid a fold the refresh makes by itself: a name that fits one of two rows a
shared page joins ("Alder", "D. Alder", "Dorita Alder"). It also found that = on a row two
different people's rows fit joined the first one listed without naming it, and that = did not
look at what you had already said of the other row.

- **What you said joins last.** **Chose:** the dedupe applies its own proofs first, then each
  pair you said, and refuses a pair whose two sides hold a conflict or a clash of names. A
  refused pair changes no other join, and the report names it. **Rejected:** letting your word
  overrule a name clash with a third record (you judged the two rows you saw, not the third).
- **`apart` is the dedupe's answer, not a reading of two rows.** For each pair of `namesakes`
  the site build asks the dedupe itself what "you said so" on that pair does. Checked on the
  live state, before and after folding: all 227 and all 138 pairs do what `apart` says in the
  real `dedupe_people`, and none loses a join. **Cost:** 0.3 s to 1.3 s per site build.
- **The page counts what you said since.** = is offered only when every two rows of the whole
  group, with what you said of each, have no `apart`. A pair saved before a conflict showed
  reads "the refresh keeps them apart", never "folds".
- **= never picks for you.** When the rows it could join clash with each other, = joins none
  and says to press it on the one that is this person; there the choice is plain. Otherwise
  the panel marks each row ("= joins it", "kept apart: …", "you said one person") and the
  message names what was joined. **Rejected:** joining the first and naming it (a wrong guess
  is one key press from being saved).
- **Data without `namesakes` promises nothing.** The fallback to rows printed alike could not
  know what the refresh would refuse, so it is gone: = says the next refresh works it out.
  **Cost:** no = on old data until that refresh.

### 50, re-QA 4: a join holds whichever row you press (2026-12-22)

The fourth re-QA found that a join was lost at a later full refresh when = was pressed on the
row whose id the fold drops: B's record said "same as A", the page moved it to A after the
fold, and a record on A saying "same as A" says nothing. Tests: `test_cqa_same_browser.py`
(the real full and light refreshes with the real page opened between them).

- **`same` names the whole join, its own row included.** **Chose:** = saves the ids of all the
  rows, the pressed one too, and the dedupe reads every two ids of the set as one person. The
  set means the same under any record, so moving or combining records cannot lose a join.
  **Rejected:** rewriting ids each time a record moves (three places move records, and a
  missed one loses the join again), and writing the pair on both rows' records (two writes to
  keep in step, and undo has to find both). **Cost:** one more id in a record that has a join;
  the list keeps its cap of 16 ids.
- **Undo takes out the row you are on, and nothing else.** Earlier joins already folded into a
  row, and joins between the other rows, stay: = then = leaves what was saved before. When
  other rows stay joined the panel says so before you press ("= takes this row out; 2 other
  rows stay joined") and the message after. **Rejected:** dissolving the whole group (it
  dropped joins you made earlier and were not looking at).
- **The message always reaches its end.** With long department names the ellipsis took "The
  next refresh folds …" and "= undoes". When the full message does not fit the line, the rows'
  names give way ("Jun Park and 2 other rows in the panel: one person. …"); the panel names
  them in full. It says "until then = undoes": once folded, there is one row and no = on it.
  **Rejected:** a two-line message (it would cover a table row).

## 51. The redesign: Opportunities, People and the parts they share (2026-12-22)

Two prototypes were approved, one per page. This entry is what was built from them, where the two
disagreed, and what each choice costs. Tests: `tests/test_redesign_browser.py`, written against the
version before, where they fail. Measured on the live data, 945 programs and 381 people listed,
headless Chromium.

**The list, both pages**

- **The footer never slices a row.** The list's box now ends where a row ends (`fitFoot`), with the
  few pixels left under it blank. **Rejected:** scroll snapping (it moves the page under you) and a
  cover over the cut row (rows pop in as you scroll). **Cost:** less than a row of blank above the
  footer; a mouse wheel can still stop halfway through a row. Whole rows on screen are unchanged:
  17, 20 and 26 programs, 20, 23 and 29 people at 1280, 1440 and 1920.
- **A group's name is 13px semibold ink on the edge its rows' words start on,** with 8px more above
  it, on every page. It was 12px grey, fainter than the rows it heads. **Rejected:** a tinted band
  (it reads as a cursor). **Cost:** 8px a group, and "bold is for page titles only" now includes
  the title of a group. Starred's "Not current UChicago faculty" is headed the same way.
- **One fold line** (`foldLine`): "▸" in the gutter, what it holds, then what Enter does, dim. The
  cursor fills what it holds only, never the whole row. Every fold says what Enter does, open or closed. **Rejected:** the prototype's
  "Not doing 3" (the other folds read "(3)", and one form is enough). **Cost:** none found.
- **A link fills its cell or slot,** so a mark is a target of at least 24px and the cursor is the
  slot. Marks (⌂ ↗ @) lose their underline, since their header names them; the word "form" keeps
  it. **Rejected:** a bigger arrow. **Cost:** a mark looks less like a link.

**Opportunities**

- **Open moves right of the item; "days left" is "left".** The facts read from the page sit
  together and the item starts nearer its date. **Rejected:** the item straight after the date (at
  1920 it puts a gap between a title and its kind). **Cost:** ←→ meets open after the item.
- **The hour is 12px and dim**, and a day something happens leaves its hour to the panel, which
  states the hour, and the year of a far date. **Cost:** a 3 AM deadline is quieter in the row.
- **From 1500px of table, getting there names the place.** Not on Funded, where covers needs the
  room. **Cost:** 11 titles cut at 1920, was 3. Elsewhere fewer are: 456 → 333 at 1440, 313 → 252
  at 1280, 251 → 203 at 1440 with the panel open.
- **One dash, not two,** when nothing is known about a trip; a tag after a title shows whole or not
  at all, and so does a why of a word or two. **Cost:** a blank length cell, which ←→ skips.

**People**

- **"What they work on" is sized to be read whole; "signal" needs 1500px of table.** Below that the
  panel says the signal, and sorting by it brings the column back. Explanations cut at 1440:
  262 → 32 of 381. **Rejected:** smaller type, two-line rows. **Cost:** awards cannot be compared
  down the list at 1440, and names are 200px at 1920 (they were 220).
- **The department and lab stay at 1440 with the panel open.** The prototype hid them to widen the
  explanation; the lab is how this list is read. The column is 160px there (18 characters: 33 of
  48 lab names whole, and the lab leads, so a long one is cut at its end), 136 when an email status
  shows. The email status now leaves before it, because the panel's strip shows it. **Rejected:**
  dropping undergrads. **Cost:** the explanation is about 310px there and cut on nearly every row
  (361 of 381, was 353); the panel has it whole. At 1280 with the panel open there is no room for
  both, so the lab is only in the panel, as before.
- **Departments are whole units and a count: "CS, Physics +1".** The cell's name and the panel have
  them all. **Rejected:** more abbreviations. **Cost:** you open the panel to see which; one unit
  too long for the column still ends in "…".
- **Headers are one line:** "undergrads", "lab page email", "your email". **Cost:** none found;
  undergrads widens by 12px only while it is sorted, for its arrow.
- **Notes keep their mark at 1440** (the prototype lost it): the explanation gives it 40px.

**The details panel: one set of parts for every page**

- **The bar is the name and stays as you read.** It said "details". **Rejected:** the name in the bar
  for people only, as the prototypes had it. **Cost:** a long program title keeps two or three lines
  of the panel; the hint is "i closes" (space still works).
- **Answers are label and value rows** (`facts`, `fact`): "apply by / where / open" for a program,
  above its links; "fit / AI role / field / signal" for a person. The sections below keep only
  the evidence, so nothing is said twice and an empty section goes. **Cost:** there is no "When"
  section when the page gave no quote.
- **No fact ends or starts a line on a " · "** (`dotted`): each part carries its dot in its own left
  padding, and the dot that would start a line is clipped. The text is unchanged, so copying and
  screen readers get "a · b". A date after a paper's title stays with its last word (`tailed`).
  **Rejected:** a no-break space (the dot then starts the next line). **Cost:** a part too long
  for the rest of the line starts a new one.
- **Actions are words with the key first** ("x star"), as in the footer, on both pages. **Rejected:**
  boxed buttons, and People's "star (x)". **Cost:** they look less like buttons.
- **One stage strip** (`stageStrip`): a label, a word per stage, the current one ink, semibold and on
  a 2px line like the current tab. The prototypes had two: words for a program, a boxed strip for a
  person. **Chose** the words, because five long stages do not fit one box row at 1440 and wrap
  cleanly as words, and a fill is then only ever the cursor. **Cost:** at 1440 a program's stages
  take two lines, and a person's boxes are gone.
- **A date sits with what it dates:** "starred Dec 9, 2026" is under the actions, a stage's steps are
  under the strip (all of them were under the stage, so a star's date read as the email's).
  **Cost:** a starred, emailed person has two such lines, not one.
- **An application's form is one link, first,** instead of a source page and "open the real form",
  often the same address. Its stage moves up beside it. **Cost:** the "f opens it" hint is gone from
  the panel (f works; ? lists it). Applications still shows its own Stage section.
- **A sentence is sans, everything else mono,** as in the list. The prototypes set People's short
  facts in sans; here a value is mono and only the sentence in it is sans. **Cost:** two faces in
  one block, and long topic lists wrap a little sooner.
- **Measured:** the panel is shorter (median of 60 rows at 1440: programs 880 → 795px, people 1196 →
  1136px). In 110 panels a page and width, nothing overflows and no control in the actions block is
  under 24px. Contrast was read on a sample of them (every 10th dark, every 25th light): no text in
  the list or the panel is under 4.5:1.

## 52. A lab is found by its own name (2026-12-22)

The user typed the name of a lab that is not named after its leader. The leader was in atlr with
the best rating, and neither People search nor ⌘K listed them: nothing on the record held the
lab's name, and the next re-read would have stored a directory page as their lab.

- **`private-data/labs.toml`, checked by hand, says who leads which lab** (`labs_file.py`), one
  `[[person]]` table per person and lab: `id`, `name`, `lab_name`, `lab_url` (optional), `role`,
  `evidence_url`, `checked`. A bad row is left out and says why on Coverage. **Chose** a file
  beside the other private data: a named lab cannot be recognised as someone's from its address.
  **Rejected:** `labcrawl --import`, which needs an undergraduate stance and replaces a
  person's whole entry, and a table in the public code. **Cost:** it is kept by hand; `checked`
  says how old a row is, and nothing reminds you yet.
- **Only a leader's row changes the person.** It beats a link from their page, a search, research
  or a crawl that disagrees, through every kind of refresh. A leader whose lab has no site keeps
  the link that was collected, which then never carries the lab's name. Members, staff,
  affiliates and alumni are read and checked, and change nothing on the page: working in a lab
  is not leading it. Deleting a row takes its lab back. A file that cannot be parsed changes
  nothing: every command, also one that reads the profile pages again, keeps the labs saved before
  it, and Coverage says what is wrong until the file is mended.
- **People search reads the lab's name,** the one the row shows. A name from a crawl counts
  only when the crawl did not find someone else's lab. **Cost:** "lab" is now a word on some
  300 people, so the fold of loosely related rows under such a search is longer (225 rows for a
  two-word query that had 195). It stays closed.
- **A lab on the list needs no crawl** to be a ⌘K result, a lab row (two or more people, or `g`)
  or a link in its panel.
- **⌘K names and lands on the leader first,** then the starred, then the best rated. When the
  better-rated member is folded away as not current faculty, Enter no longer opens that fold.
- **The dept / lab cell drops the words a name spells out in brackets** ("Lantern Lab", not
  "Lantern Lab (Light, ...)"); the panel and ⌘K keep them. An acronym in brackets still stands for the
  whole name.
- **A "Homepage" link to another directory page is nobody's lab** (`contacts.off_directory`, now
  one rule for the page reader and the research import).
- **A lab a page only names is a candidate, never a fact.** When a profile page gives no better
  link and names exactly one lab in a link ("Lantern Lab"), that link is kept with the status
  `unconfirmed (named on profile page)`. It finds the person in search and in ⌘K ("person ·
  Lantern Lab, unconfirmed"); the panel says "lab link unverified"; the row, which has no room
  for the warning, does not name it. **It never takes anything from a lab they already had:** a
  name on the list is theirs whatever its link's status, and a link their profile gives too is
  read as any other. A crawl whose pages name the person as its lead lets the row name the lab.
  That crawl, or the profile giving the same link, also ends the warning (the first version kept
  it, so links that had been clean gained one after a refresh); the same now holds for a link
  found by search.
  **Measured** on 3,416 saved profile pages, by reading the page around each link and the site
  behind it: of the 53 links whose text does not name the person, 48 lead to a lab the person
  leads or works in (90.6%; 47 if one founding member of a shared lab is not counted). The five
  others: two labs they trained in, one they left, a funder's page and a dead link. Of the 33
  with no better link on the page, the ones atlr would use, 32 are right. The rule was written
  after looking at some of these pages, so expect a little less on new ones.
  **Rejected:** groups and centres, as first planned: 12 of 49 were the person's own, which
  would have made the whole rule right about half the time (44 of 82).
- **Not done:** a "People" list with roles in the lab panel, a row
  for a lab whose other members are not current faculty, and labs first by default.

## 53. Research, the contract: labs as records, one Starred part, one set of date words (2026-12-22)

Research (labs and people together, by field) is built by several people at once, so what they share
was settled first. This entry holds the decisions of that step; the page itself follows.

**One set of date words** (`site/when.js`, used by every list, the sidebar, the band and the panel)

- **Chose** hours inside a day: a deadline whose time is stated reads "6 hours left", then "40 minutes
  left", and stays right while the page is open. It counts to the exact instant and rounds down, so it
  never promises more time than there is. **A date with no stated time never shows hours:** it says
  "today". The user asked for the countdown; entry 44 had rejected it as a third form of one fact.
- **Red is 3 days or less, everywhere a deadline is shown** (it was one day, entry 44). It is judged by
  the number the words show, so "3d" is red and "4d" is not. A thing that happens is not a deadline,
  and what you sent, finished or put aside is no longer yours to do: neither is red. Programs you have
  not starred now turn red too, also in the sidebar's "Closing this week".
- **An "anywhere on Earth" deadline is said in both clocks** in the panel: "Jan 11, 5:59 AM CST · Jan 10,
  11:59 PM anywhere on Earth". Other zones are left to the page's own sentence, quoted below it.
- **A deadline that passed today says "passed"**, not "today", which is still ahead.
- **Rejected:** "6h left" (the user asked for whole words); one function per page, which is how three
  thresholds for red came about.
- **Cost:** Opportunities' `left` column is 136px instead of 64 while a row counts hours, and the title
  gives up the difference. In the sidebar the words take a line of their own. Applications leaves the
  hour of the date to the panel in those rows ("Dec 20 · 20 hours left"), so the program's name keeps
  its room. The page redraws its lists when a deadline passes or a day begins; it waits while you type.

**Starred is a section, not a sort** (`site/starred.js`, for Research and Opportunities)

- **Chose** a small Starred section on top and the complete table below it, which still holds the
  starred rows in their own place, as the user asked. A row in the section is a copy with the key
  "star:<id>", so the cursor knows which of the two it is on. Starring never moves the row you are on,
  neither in the table nor under the eye.
- The section holds every star, labs and people, whatever the page lists at the moment. A starred
  person who leads a starred lab is inside that lab's row.
- **"see starred" stands beside labs, people and everything**, one word on the tab row, and alone in the
  same place on Opportunities. **Rejected:** a toggle in the toolbar, where "starred first" was.
- **Cost:** a starred row is on the page twice, and the section pushes the table down by its height.

**A lab is a record of its own** (`research_contract.py`)

- Its id comes from its organization, name and first leader: two labs of one name stay two. The old id
  is kept in `former_ids` after a new name or leader. **Rejected:** the web address, which moves and
  which two labs can share.
- **Two ways of not knowing never mix.** No value: nobody has looked. A value with the day it was read
  and no quote: the pages say nothing.
- **A lab shows the star of any of its leaders** until you mark the lab itself, so the stars you had
  carry over with no migration. "Not doing" is a decision about the lab: it is taken over only when
  every leader has it. `x` on a lab stars its leaders, never its members, and a leader keeps the star
  while another starred lab of theirs has it. Taking a lab's star off leaves the stars you gave its
  leaders yourself (entry 60).
- `fields.toml` lists the 18 fields, so another project can bring its own.
- Data written before labs were records keeps today's People table until the next build.

**What a saved choice becomes** (`site/research-state.js`): labs first and starred first are dropped, the
AI filter starts at any, and an old field stands for every new field it covered, so that a saved filter
never leaves somebody out. The page opens on labs every time, so that choice is not saved.

Tests: `tests/test_when_browser.py`, `tests/test_research_parts_browser.py`, `tests/test_research_contract.py`,
on the invented world of `tests/research_fixture.py` (60 people, 25 labs).

## 54. Every lab, laid over the people atlr already knew (2026-12-22)

The data under Research: `directory_import.py` folds a survey of every department into one private
file, `directory.py` turns its names into the people and labs of today, `lab_records.py` takes labs out
of the list of people, `fields.place` says where somebody stands. Shapes are entry 53's.

**A lab is never listed as a person**

- **Chose** to fold a saved "person" that is a lab into the professor who leads it, so its star, note,
  status and old ids go where the professor's are, and the lab shows the star because its leader has it
  (entry 53). When the leader has no record, the lab's record becomes that person under its own id. When
  several people lead it, or nobody is known to, its id stays with the lab, in `former_ids`.
- "Lantern Language Lab" reads like a name and is none. The words before "Lab" count as a person only
  when somebody of that name is listed or in the directory.
- **Rejected:** giving the id to both the lab and its leader: one note would show in two places.
- **Cost:** the saved state keeps the record, so it is still rated. The fold happens at every build.

**One row per person**

- The directory lists every department, so one entry with two of our rows' units or pages, or the only
  entry of a name, is one person. Of a common name only rows read off a roster count, because a paper or
  a grant may be a namesake's. Different emails, two middle names, or one roster listing both still keep
  rows apart.
- **Of two copies' ratings** the one with quotes stands, then the later day, then the higher fit. The
  longer sentence decided before: an earlier, weaker model's words beat today's rating, and a lab's
  record took a professor from fit 5 to 4. **Cost:** where two ratings of one day disagree, the kinder
  one shows until the merged person is rated once.
- A one-liner, or a lab's name, that only one copy has comes along.

**What counts as a lab**

- Rows of one lab in several parts of the survey are folded when the organization is the same and the
  name and a leader agree, or the site and a leader, or both are named for the one person who leads them.
  Two labs of one name with different leaders stay two. After that nothing is merged: two labs with one
  id stop the import, the old file stays, and `directory-fixes.toml` says which one is right.
- Student groups, graduate workshops and core facilities nobody leads, courses, exhibitions, offices and
  what has ended are left out, and the import prints how many of each.
- **A lab stands where its own page says.** Outside the partners that can be "Several universities",
  "Independent" or a museum's own name; those stand under "Outside UChicago" too. A lab at another
  university is not listed.
- **A home page many people link is nobody's lab.** A division's home stood as the lab of over fifty
  professors. The rule: four surnames or more, and none of them known to lead it.

**Only what a page says**

- A date needs its day. "2026" or "March 2026" is dropped, so some labs look quieter than they are.
- A sentence about undergraduates gets its code from its own words; one that fits no code, or is about
  teaching, is left out. A reader's note about how to join is not shown as a quotation.
- **Quotation marks are a promise (D030, D028).** The survey does not say which sentences its readers
  copied and which they wrote ("Listed in the 2025 database: paid yes"). So a line gets marks only when it
  speaks as the lab itself ("we", "our", "my") or the reader put marks round it (`quotes.survey_words`,
  `own` in the contract). Every other line is shown plainly with the same link, and what a reader added
  in brackets is cut. On the real data 175 of 392 lines on undergraduates and 88 of 151 on joining keep
  their marks. **Cost:** a sentence copied from a page that names itself ("The Tide Lab is looking for
  ...") loses them too. **Rejected:** marks on all but known reader's phrases: the next phrase is wrong again.

**What they work on starts with the substance (D027)**

- **The line atlr wrote and checked for somebody stays;** the survey's sentence had replaced 683 of them.
  Everybody else's sentence loses the opening the column's heading already says ("Works on", "Studies",
  "Her research focuses on", "Interests:"), by rule and with nothing rewritten (`work_line.py`). "We
  build" is "Builds", and a second thing somebody does stands behind a semicolon.
- **A lab keeps its own words (D004).** Only where the survey has nothing but such an opening, for the one
  lab of its one leader, does that leader's better line stand; never for a center or a program.
- What cannot stand alone ("Works to restore the coast") stays as it was, and the import prints how many.
  On the real data the named openings went from 488 labs and 1,071 people to none and one; twelve
  lines in all still open with some filler.
- **Cost:** the survey's sentence is not shown where atlr's line stays. A past tense ("Studied tides", of
  somebody retired) is a fact and stays.
- When the directory is silent, the crawl of the lab's own site speaks, also to say "read, not stated".

**Who can be emailed**

- **Being on a page is not a post.** A post takes a title or an address of the organization, a faculty
  roster, a grant held there, or a title read in the directory. Everybody else is marked unverified, with
  the page that named them. Somebody marked unverified whose title was read on their unit's list is not
  any more, and the unit also says who retired, visits or left.
- An affiliate or joint roster is no post by itself: a partner's professor stays at the partner.

**Field** comes from the directory, then a hand correction, then the department (`fields.toml` has the
words). A correction in `directory-fixes.toml` is written into the directory and marked "hand", so it
wins and survives the next import.

**If the file breaks,** "Research directory" is a failed step on Status and the page shows the labs atlr
knew without it. The ids of the last good build are kept, so marks find their labs again.

Tests: `tests/test_directory.py`, `test_directory_import.py`, `test_directory_pipeline.py`,
`test_fields_place.py`, and `test_labname.py` for short names. Invented people only.

### 54, after the first QA: once each, and only labs are labs (2026-12-22)

**The survey**

- The finished survey (its parts joined, with ids of the people it found) is imported as it is, from its
  folder or as one file. Its parts then only say which lists were read; any other file there is named and
  not read. It is the better source: it points at the exact person who leads a lab, so a "Ivo Brask" finds
  his record by an id and not by a guess.
- **An import never leaves less.** It stops with a sentence when fewer than half the rows of a file have a
  name, when no lab was read, or when it would leave under three quarters of the labs or people there now.
  Before, a survey in other words gave 315 labs in place of 2,009 and said "site written".
- **Cost:** a survey that is smaller on purpose needs the old file moved away first.

**Once each** (ledger D001, D005, D043, D179)

- **A lab** under two names is one when the same person alone leads both and: the site is the same (also
  as `voices.uchicago.edu/x` and `x.uchicago.edu`); or both names carry the surname and only one says more;
  or one name says nothing but whose it is and has no address, and there is only one other lab it can be.
  Two addresses, two leaders, or a lab and a center keep them apart, and so does a second candidate.
  A site shared by two labs with different leaders joins nothing: that takes a line in the fixes file.
- Turned round: two rows of one name and leader, one without an address, stopped the load. Nothing
  contradicts them, so they are one now. Two addresses still stop it.
- The merged lab keeps every old id in `former_ids`, by any name it went by, then by its site.
- **A person** is found by the ids the survey read, beside pages and units. Different emails still keep two
  records apart, unless somebody looked (`same` in the fixes file).

**"Labs" counts labs** (addendum 10 and 20 to entry 53)

- A trial, a cohort, a study, a grant (SPORE, IRG) is none, whatever a reader called it. A working or
  reading group is none. A named group is one, also when a reader noted its project, if somebody leads it.
- What only a reader calls a lab needs a leader; "Quill research (tides)" needs Quill to lead it.
- A facility or a graduate workshop somebody leads is listed under centers and programs; one nobody leads
  is left out and counted, as before.
- **Rejected:** a list of real names in the code. What only looking can settle is in the private fixes
  file, which can now also say what something is (`kind`), that its leader left (`status`), who it belongs
  to (`to_org`), and which rows are one (`merge`, `aka`); `[[not_ours]]` keeps out a lab atlr read elsewhere.

**A lab whose leader has left** (ledger D044, D045)

- It says "leader has left" beside its name, or "inactive", and stands with the centers and programs, not
  among today's labs. Its old invitation to undergraduates is not shown. It counts as left when a reader
  saw it, or when everybody who leads it has moved.
- ~~Rejected for now: a group of its own at the bottom, as people have.~~ It has one now (below).

**Short names** (ledger D008; entry 60)

- What stands before a dash, a slash or "at UChicago" is the name only when it says what it is; else the
  row read as a whole hospital or telescope. Letters in brackets are used only when they are the name's
  own. No lab goes by an organization's name, or by its leader's.
- Two labs whose names differ never share a short name: each shows more of its own. Two whose names are
  the same ("Quill Lab" twice) keep it, and the lead beside them tells them apart.
- Turned round: "Tides at Fermilab" was cut to "Tides".

### 54, the other names of a lab, and labs that no longer run (2026-12-22)

**Whatever name you type finds the lab** (`other_names` in `labname.py`, `nameAnswers` in `research.js`;
`test_a_lab_is_found_by_its_other_names`, `test_an_other_name_comes_after_the_lab_whose_own_it_is`)

- The survey knew a second name for a quarter of the labs, and the page's data left them out, so a search
  for one found nothing. **Chose** `other_names` on the lab's record: the survey's, those of rows that
  were one lab, those a hand gave, and the survey's own where `labs.toml` has another. **Rejected:** the
  titles atlr read off pages (many are no names) and the name the last build had (atlr's, not the lab's).
- **Each name once.** The rule that compares two names is the one the search uses, in Python and in
  JavaScript: case, accents, punctuation, "&", "The", "Laboratory" and the university in front make no new
  name. Only what the search would miss is written down. On the real data 632 names became 368 on 321 labs.
- **A reader's note in brackets is not a name.** Of "Lamp Lab (…)" the brackets are kept when they are its
  letters, what its letters stand for, one word, or say what they are ("Quill Group"); not a subject, a
  leader, a place, or another lab, which is where it belongs. **Cost:** a real second name of several plain
  words in brackets is lost.
- **Order:** the name in full, then another name in full, then what begins with it. So "Shore Lab" shows the
  Shore Lab before a lab that is also called so. Typed with brackets behind it, as pages write it, what
  stands before them counts, and the letters or the leader in them tell two labs of one name apart.
- ⌘K asks the same function, and its line ends in "also called …" when that is how the lab was found. The
  panel has them on one line under the units.

**Labs that no longer run have the last group,** "No longer running here", under the fields
(`test_labs_that_no_longer_run_stand_last`)

- They stood among the centers and programs of their field. The rows still say why ("leader has left",
  "inactive") and now name their field. They are in no field's count, nor in the number beside "labs".
  Nothing there says "open" to undergraduates: the row had taken that from the page of the leader.
- **Rejected:** a closed fold as people have: a fold is a lab you can miss (D005, D013). A partner's stay
  with the partner, because "here" is the home organization.
- A professor does not go with such a lab: under "everything" they have a row of their own.

**Two organizations the survey read as one** are taken apart by a hand (`split` in `directory-fixes.toml`).
It says the new row's name, address, leaders and work; names, pages, news and people that are its own come
along. Whoever a hand names leads it, and nobody beside them. **Cost:** older code reads a file with
`split` and leaves the two as one.

## 55. The Research page: labs and people together, by field (2026-12-22)

Research takes the place of People. It lists labs and people in one table, grouped by what they work
on, and opens on labs only. `site/research.js` decides what is listed (`model`), draws it (`draw`) and
answers the keys that open and close things (`turn`); `app.js` keeps the shared parts and hands them over.

**What is listed**

- **Chose** three words that are always on the tab row, "labs", "people" and "everything", with "starred"
  after them. `g` steps through the three, `p` turns "starred" on and off. The page opens on labs every
  time; the choice holds until atlr is closed. **Rejected:** opening where you last were, and a menu.
  **Cost:** `g` used to switch labs first on and off, and `p` starred first. A notice says so once.
- **A lab is one row that stands for its leaders,** also with one leader. `→` on its name opens it to
  everyone its page lists, each with a role; `←` closes it. A leader has no second row under
  "everything". A lab with one leader carries that person's page, address and email status.
- **Under "labs" nothing is folded and no name is cut:** a long name takes a second line, and so does a
  lab's name beside a person. The lead is written whole, with an initial, or as a surname, never cut.
- **Opening on labs hides nobody.** A search reads the names of leaders and members too. A lab found by a
  member alone opens to show them, and one line says how many people with no lab match as well.
- **No filter is on at the start** (it was "Any AI", which left out two people in three). What a filter
  leaves out is counted beside ⋯, and Esc clears it. A search still lists the matches a filter leaves out.
- **The Starred tab opens on everything you starred,** not on labs: its number counts labs and people, and
  half of the stars would seem lost. **Cost:** the two tabs start differently.

**Groups and order**

- By field (the start), organization, department or nothing (`b`). Labs come first in each group, then
  the people who have no lab of their own. Ungrouped, the two are mixed, because ranking one against the
  other is the reason to choose it.
- **Partners always stand apart,** under "Outside UChicago", by partner, whichever grouping is on. The home
  organization is a setting in `fields.toml`, not a word in the code.
- Fields keep one order. Those with nothing listed share one line, so none looks forgotten. Work that is
  listed under another field is one sentence under the heading, and opens to rows that name their field.
- People who are not current, have no confirmed post or show no research are counted folds at the page's
  end, whatever the order. `⌥↓` and `⌥↑` go from heading to heading; `→` on a heading shows all of it.
- **Equal rows fall back to fit, then activity and prestige, then the name.** Under every other sort of
  People ties used to go to labs that take undergraduates; that is now only a sort you choose. How easy a
  lab is to join never ranks it by itself. The tie-break number that comes with a rating still has a part
  for undergraduates in it; that belongs to the rating.
- A sort of the menu is kept; the other columns and a reversed order last until you leave.
- **Cost:** a person with fit 5 can stand below a lab with fit 3, and five rows of a group are shown before
  the rest is one key away.

**Starred, and your marks on a lab**

- The Starred section stands above the complete table, whatever the page lists or a filter leaves out; only
  a search narrows it. Starring moves neither the row nor the cursor, and says nothing: the x and the
  section are the answer.
- `x` and `d` on a lab mark the lab and its leaders in one undo step, never its members. `n` writes the
  lab's own note. `s` and `r` are about a person: with one leader they act on that leader and say the name,
  with several the lab opens to choose.

**How it looks**

- Everything starts 58px in: names, headings, folds and lines.
- **A field is a word, everywhere.** Its heading is the group heading of every other page (13px semibold, then
  the count in the quiet ink), a row has its short word, and the panel, the comparison, the field menu and
  ⌘K print the name. A heading sticks under the column header while you scroll. **Tried and rejected, both:**
  a color or a small box for a field, and a printed picture. Nothing takes their place: a
  field needs no sign beside its name. **Cost:** none found; a heading takes 18px less than with a picture.
- The name takes about two fifths of what the fixed columns leave, 232 to 344px, and counts every lab, so
  the columns stand still when you press `g`. Your email status and notes have a column only when a row has
  one, and "signal" only from 1500px of table; the panel says all three.
- **Cost:** grouped by department at 1280, "what they work on" keeps about 20 characters.
- The number beside the page in the sidebar is gone: the count of labs stands on the tab row.

**What stays:** the page's id is still `people` in the code, `#people` and `?view=people` still open it, on
people, because the link says so; its own address is `#research`. Old data without lab records keeps the
older People table (entry 53).

Tests: `tests/test_research_page_browser.py`, on the invented world of `tests/research_fixture.py`.

## 56. A lab's panel, a person's panel on Research, and labs side by side (2026-12-22)

`site/labpanel.js` reads a lab or a person once (`known`) and both the panel and `site/compare.js` print
from that reading, so the two never disagree.

**What somebody does, never what they do not** (ledger D027, D036)

- **Chose** to print the rating's words on AI only for people who do such work. For everyone else the row
  now says what the rating's reason says of the work itself, without the clause on what is missing
  ("with no AI angle described"), without how near it is to you, and without a first "Studies". On the
  real data the lines that said what somebody does not do went from about 1,660 to none, and 260 rows
  show a dash because their pages say nothing of the work.
- A bare paper title gives way to the same words when there are any.
- When the line comes from the reason, the panel says it once, under "Why they fit".
- **Rejected:** a fixed "not about AI" label (the same on half the page); writing 1,600 new lines first.
- **Cost:** the trimming is a rule on English sentences, so a line can end a little abruptly.

**A lab's line is its own site's words** (D004), in the row, the panel and compare. A leader's research
line stands in only when the lab has none, and then the panel says whose it is.

**Not read is not silent** (D031)

- "Not read yet" with the reason: nobody opened the pages, no lab site is known, the link does not open.
  "Not stated on their pages" and "none found after reading 6 lab pages" need pages that were read.
- When neither undergraduates nor how to join was read, one line says so for both.
- **Undergraduates and how to join are quoted** with their source (D020). A leader's panel uses their
  lab's page when their own row was never read, and names the lab.

**The lab's panel** has the person's order: links and actions, why it fits, undergrads, how to join, about,
recent work, awards and grants, people, note. A lab with one leader carries that person's page, address
and email status; with several, each keeps their own. A star the lab takes over from a leader says from
whom. **Rejected:** listing the leaders again under People.

**An artist's panel** shows what they make, works to look at with links, what is on now or next, what was
shown lately ("Lately"), courses and the page's words on students. Whether a show is on is read from the dates the
page gives. A year alone proves nothing, so such an entry goes under "Lately" with the page's words.
A studio with one leader shows the same. The data is `art_profile` on the person, only where their pages were read.

**Compare (`v`)** (D011)

- Labs are columns, facts are rows, "Yours" (overlap, email, note) is a part of its own at the foot. It
  takes the rows you chose, or on Starred your starred labs. Three, four or five fit by width.
- What no lab in the table has is said once under the facts. An empty cell says whether nobody looked or
  nothing was found.
- The cursor is one filled cell. `x`, `d` and `n` act on that lab and say nothing (D082); Enter opens the
  fact's source, or says that none is recorded; undo keeps the table open; Esc returns to the row.
- **Rejected:** a page or tab of its own; a score per lab; bold names (bold is for titles); names cut to fit.
- **Cost:** letters that steer the list rest while the table is open, and say so.

Tests: `tests/test_research_panel_browser.py`. Two tests that locked the old behaviour were turned round:
the professor's line on a lab's row, and a paper's title as the line of a rated person.

## 57. Opportunities, Funded, To do, Applications and the sidebar (2026-12-22)

The ids are those of the decision ledger, which is private. Tests: `tests/test_work_pages_browser.py`
(one a decision) and `tests/test_todo_js_browser.py`. Measured on the live data, headless Chromium.

**Starred is a section, not a sort (D038; entry 53's part)**

- **The complete table keeps every starred row in the place its date gives it,** and the Starred
  section above it holds a copy. A row's place never depends on its star, so `x` moves nothing: the
  list scrolls by what the section grew, and the cursor stays on its row. This replaces entry 33's "a
  star lives in one place" and entry 41's "x x stars two rows": `x x` now stars and unstars one row.
- **"see starred"** stands after the tabs, on Opportunities and on Funded, and `p` is its key. Esc goes
  back to everything. The choice is not saved. **Cost:** `p` on these pages means something new.
- **No line is written when you star (D082),** and "⌘Z undoes" is gone from To do.

**What a row says**

- **Kind stays at every width from 1280, on both tabs (D103).** Entry 50 had decided that Funded has no
  kind at 1280; the ledger wins. Who can apply is now the first column to leave: with the undated
  listed it took kind's place at 1440.
- **Getting there stays in the row from 1280 (D111).** Before a column leaves, two say the same in fewer
  letters: getting there drops "not stated" (159px, was 190) and open keeps its number (54px, was 100).
  At 1280 the title has 361px. **Rejected:** the trip as a word in the kind or link cell (two facts in
  one cell, and neither column sorts). **Cost:** at 1280 "4 likely" is "4", and "flight" alone means that
  the page does not say who pays; the panel says both. On Funded at 1280 the trip leaves, because covers
  names the travel; at 1440 it stays, and link leaves there (`l` opens it from any cell).
- **A hackathon board's own "Online" is "remote", a place is "in person"** when no page reading covers the
  listing: all 193 such rows said "–", and 89 of them say "Online" themselves. The panel names the place and adds "from the listing". No
  distance is worked out from a place name, so "in person" has no rank when you sort.
- **Days of seminars you apply to are "apply seminar"**, not "apply talk", and an application whose
  reading says "other" keeps the noun of its own type. Both show after the next build of the data.

**What has no date (D119, D129, D130)**

- "Everything else in the list: 1,252 programs" was one line for three things. Each now folds at the end
  of its own group: "1,051 more with no date announced", "89 more for next year, closed to you now",
  "113 more passed". A program closed for this cycle reads "next year" in the date cell and "this year's
  round is closed" in the panel; a closed one with no date reads "closed", not "not announced".
- **Not here:** last cycle's real date in the panel. The data has no field for it yet.

**What Funded holds (D105)**

- **A trip that is paid is funding.** The row said "flight · paid" and Funded did not list the program,
  because only the first reading's perks counted. The reading of how to get there counts too, and "covers"
  and "Pays for" say "travel" with its sentence. A part-paid trip counts when there is a trip. On the real
  data 1,130 rows became 1,175.
- **A small prize heads nothing.** Within a date group, a row whose only cover is a prize under $1,000, or of
  no stated size, stands behind the rows that cover a cost. It stays in the list, and a sort you choose is
  left alone. **Rejected:** taking prizes out of Funded. **Cost:** such a row can stand below a later date.

**The sidebar**

- **"Next for you" heads it on every page (D133):** one row with its next step ("kit · 1 of 4 ticked",
  "follow up"). It is what closes within 3 days, else the first thing due this week, else the band's own
  choice. Due soon holds the rest. **Rejected:** the band's line on the first page: it costs a header
  line on every tab of that page, or the table jumps between tabs.
- **Closing this week reads soonest first (D191).** Core programs are still the ones chosen when not all
  fit. **Each says why it is there (D137),** in at most 21 characters ("AI safety · funded"), and `x` takes
  it: starred, so it stands above. `d` still dismisses. **Cost:** a line a row, so at 1440 x 900 seven
  suggestions show where nine did.

**To do**

- **It holds everything to act on (D135).** A follow-up that is due is a row under "Due today"; `x` moves
  its reminder on, `d` ends it. The people still to be written to are one line, which opens the Email
  list. `n` adds a to-do with a date read as you type it ("Jan 5", "fri", "in 3 days"), and you stay on the
  page. A task is on To do only, no longer among the programs, and Enter opens the form you wrote it in.
- **A "next step" column** says what the row needs: the kit and how much of it is ticked, what the program
  is, the mail a follow-up is about, your aim. It is as wide as its longest words. **Rejected:** the aim
  beside the countdown, where 34 characters met 220px.
- **`d` works on every open row (D086),** a kit together with its program. Only what is finished refuses.

**A kit, and Applications**

- **Each question is a stop with its own copy (D139),** in the format the user chose: Times New Roman 11,
  the question in bold, the limit in parentheses, three empty lines. ↑↓ go through the questions, `j` `k`
  through the sections, as on Status and You. An application's panel lists the questions to write, from
  the kit or from the program's pages; name, email and the like are counted, not listed.
- **The form's own questions win over a kit's (D139, D143).** Where atlr has read the form, the panel, the
  kit and its copy show those, the same as the row's copy for Docs. A kit written before anybody could
  read the form lists "typical questions, unverified": that part gives way to the real ones, and so does
  its box that asks you to paste them. With nothing read, the panel says "not known", and a guess has no
  copy button. **Rejected:** replacing the part of a kit whose author read the form: it also lists the
  form fields and hints.
- **Overlaps are worked out from the questions (D141),** never by AI and with no list kept by hand
  (`site/todo.js`): a shared theme ("why this program", "a project you did"), or most of the telling words.
  They are shown under the question, in the kit and in the panel, for what is due within 45 days, with
  the other form's own words. **Cost:** the themes are a fixed list of patterns. A question put in an
  unusual way is missed, and "asks this too" can be generous: the quote lets you judge.
- **A kit reads like the rest of the app:** sections are headings and rules, not boxes, prose is sans, it
  starts on the page's left edge, and its line of keys is gone (the footer says the same).
- **Applications uses the shared panel parts:** one form link, one stage strip, then your kit and the
  questions, before why the program is here. With the panel open at 1280 the deadline leaves its hour to
  the panel, so three of five names are read whole; two were, and the longest had 29 characters.
- Your own entries use the same parts.

## 58. Status, You, Settings, New, Coverage, the ? sheet, ⌘K and the shared keys (2026-12-22)

These pages were left as they were while Opportunities and People were redesigned (entry 51). They now
use the same parts, and the decisions about them that had been lost are back, each with a test that
names it (`tests/test_system_pages_browser.py`).

**Keys every page shares**

- **A star is silent (D082).** `x` writes no line on any page, and no message says "⌘Z undoes". The x in
  the row is the answer; a screen reader still hears the name. Entry 41 had put a line back without
  asking. **Cost:** on a page where the starred row is out of sight, nothing says it worked.
- **Nothing on hover (D079).** The tooltip on lines the rater wrote is gone; the panel says whose words
  they are. No test person had such a line, which is how it passed.
- **Undo returns to the tab it was done on (D083).** Funded is Opportunities in another mode, and undo
  forgot which: a star taken back on Funded left you on Opportunities, on another row.
- **⌘Z takes back every action (D083)**, the AI and field filters and everything in Settings included. An
  undo step holds the display preferences whole, so a new setting is covered without more code, and an
  undone weight is saved to the file like any other change.
- **Enter steps the email status on both pages (D150).** It opened the details on the Email list.
- **The note box has one edge (D154):** a 1px border, no ring and no shadow. The caret says where the keys go.
- **"⌘↵ by meaning" always shows while you type (D091, D092).** Where the toolbar has no room, at 1280 and
  1440, it stands before the count on the tab row. **Rejected:** hiding it there, as before: those are the
  widths most used, so nobody could learn that it exists.

**One scale for fit (D033).** The fit menu says "5", "4 and up", "3 and up", the numbers of the fit column.
"Core, maybe, off-topic" beside 1 to 5 were two vocabularies in which "core" meant two things. A program's
0 to 3 rating is placed on the scale as your own rating is placed on its (5 is 3). A row nothing has rated
counts as the rules place it, 3, 2 or 1, and You says so in words. **Rejected:** keeping the tiers as a
second menu. **Cost:** there is no way left to list only what the rules exclude.

**Settings**

- **The areas are the ones the ratings use (D059).** The page read the file with a stricter rule than the
  rater, rejected it, and showed other areas in its place; the first change there would have replaced the
  real file. One reader serves both now. A file that cannot be read whole is an error in red, with nothing
  to edit, and neither a save nor the rater's own seed writes over it.
- **A sentence is said once (D177, D179).** What Enter does to a status stands under the heading, not on
  eight rows, and a row says what its status stands for ("Email they answered") beside the word itself.
- "Starred first" is gone: Starred is a section, not a sort (entry 53).

**Google Calendar, in any account.** Nothing is connected and atlr holds no Google login: the user asked
for a button that works later, with whichever account they are signed in to.

- One deadline, from the ⋯ menu of To do and Applications, opens Google's own new-event page filled in;
  you choose the account and save. All deadlines, there or in Settings, save an .ics file and open Google's
  import page, with one line on what to do. Only pressing one of these opens a page.
- **The page says it is a snapshot:** a later change of date does not follow, and the event says so too.
  Google cannot read the feed on this computer, and the feed is never published to make that work.
- A stated hour becomes that exact instant; a day with no stated hour is an all-day event. Unconfirmed
  dates are left out of the file and counted; a single one is marked in its title.
- **Rejected:** connecting an account now; Google's subscribe-by-address, which needs a public feed.
  **Cost:** after a date moves you add it again. The addresses of Google's two pages are not a promised
  interface, so they can change.

**Status (D193, D195, D160)**

- It opens with one sentence on what it is for, then Data: the refresh, what was read and failed, what waits
  for a click, and which lists of labs could not be read, by name. Label and value rows, as in a panel.
- Only what waits is counted. Every saved page in the folder was said to wait, though a refresh had read
  them; now only files added since the last good refresh began.
- Failures are counted one way on Status, Coverage and Settings, by the page, whatever number the refresh
  wrote down. The sidebar's foot gives the refresh's hour.
- **"Could not load" is not "empty".** Without its list the page counts nothing, says your marks are safe and
  offers to try again. It used to say "0 people".
- "Add from Handshake" is "Add saved pages or screenshots". When a saved list prints that it goes on ("1-25
  of 312"), the upload says "page 1 of 13". Only what the page prints counts; a last page alone says nothing.

**You (D155, D156, D157)**

- **What you want comes first:** the summary of your own words that the ratings read, with the areas they
  use, and Enter to say it is right. It asks again when the words change. The page led with a profile drawn
  from the resume alone, which left out half of the interests; that now stands under the files, named for
  what it is. **Rejected:** a new summary written by a model: the text the ratings read is the one to check.
- **Who moved:** a new rating keeps the fit it replaced, so Ratings lists who moved in the last run that
  moved anyone, from what to what, and why. It starts with the next rating; older moves were not kept.
- **Past writing** is a folded section, read only: Enter shows a piece in place, c copies it, l opens its
  document. A program's panel has its questions, each with the pieces of yours that come near it.
- "Not calibrated" and its two file names are gone: they gave you nothing to decide.

**New and Coverage (D072, D075, D177, D180, D182)**

- New shares the kind column, says "lab" for a lab, says the day once over its rows, and shows what a
  program is instead of "Matches your interests:". **What did not match is never said**, here or in the panel.
  Its focus words are set like "see", not as boxes.
- Coverage is one table with the failures first. The failed sources and the warnings stood under it as
  lists no key reached. Its cells answer ← and →, and the cursor fills the words, never the row.

**The ? sheet (D174, D192, D200)** begins with "What atlr does", ten lines, one key away (Home) from
wherever it opened. Every line was checked against the page. The name you read is atlr everywhere; the
server's own sentences are reworded as they are shown.

**⌘K** finds a lab by its name, its short name or an acronym in either. The line gives its field, who leads
it and, for a partner, where it is, so two labs of one name are told apart.

## 59. Dated work, grants and the export: why everybody was empty (2026-12-22)

Nobody of 3,103 people had a dated recent work, 28 had a grant, and nobody could be marked inactive.
The page asked for these facts in three places and always showed the gap.

**The cause, three faults that added up**

- Works had dates only when the topic sweep happened to meet them. That sweep, and one search per
  person after it, cost more than the $1 a day OpenAlex gives. A search costs ten times a filtered list,
  so the run after a busy day got "HTTP 429" at its first request.
- Every full run built each person anew and threw away what the last one knew.
- Grants were asked for by name, two requests a person, for the 60 best rated of each run.

**What it does now** (`enrich/facts.py`, `enrich/grants.py`)

- **People, not topics, and the ones that matter first:** those you marked, then fit 5, fit 4, lab
  leaders, everybody else. This comes before the sweep. Forty names share one search. The daily light
  refresh takes 300 people who are due (30 days), a full run 1,000; `atlr facts` takes everybody.
- **Grants: both agencies' whole lists,** 19 requests for everybody instead of two each, every two weeks.
- **What was found stays** through full runs, each fact with the day it was looked up.
- **Rejected:** a paid OpenAlex plan (the waste was ours); a cache file of its own (the saved people
  already are one).

**Whose paper is it** decides whether the facts can be trusted.

- A paper counts only when it names the person at the university or a partner. One record held a
  computer scientist's papers and three by others of that name, on cancer drugs and lasers.
- An author is taken by name only when the research topics fit what is known of the person. A linked
  author is never used alone: it was often the small half of a split record.
- **Nobody is called inactive by mistake.** An empty list is believed only when no recent paper names
  anybody here with that surname and first initial. The first version called ten active people idle.
- When two large records of one name both fit and share no topic, no citations are given.
- January 1 is what OpenAlex writes for "some time that year", so it is not shown as a date.
- National laboratory staff stay "not collected" for grants: neither agency's list covers them.
- **Cost:** 63 of the 415 people rated 4 or 5 stay unknown: visitors from other universities, second
  records of one person, team names, and some whose first name OpenAlex spells in full.
- **Measured** on a copy of the real data, people rated 4 or 5: with a dated work 0 → 347 of 415, grants
  checked 53 → 327; two people come out inactive.

**Talking points** on the Email list take dated papers with their month and page, up to two of them. The
line the row already shows stands in only when there are fewer than two facts.

**The Email list's order (D040).** Equal fits go by who is active now, then by who takes undergraduates (as
the undergrads column says), then by prestige. The rating's tie-break came first before: it has prestige in
it, so nobody's openness ever counted. Research keeps its order, where openness is a sort you choose (D039,
D042). **Cost:** within one fit, somebody close to your own threads can stand under somebody more open.

**The export** (`atlr export`, `export.py`)

- **Chose** a list of columns: what is not named does not leave, so a new rating or note cannot slip out.
  Rows are in alphabetical order, because an order by fit would be a rating too. Addresses and your own
  marks need a flag each and get files of their own.
- It adds to the specification's columns the grants, the citations, the page of the newest work, and the
  day each was looked up. Without the day another project would read "nobody looked" as "none".
- It refuses a folder that a public repository would pick up, and one that has a README of its own.
- A view also brings the leaders of the labs it lists, so that every leader id can be looked up. A view of
  your stars is refused: stars are not facts.
- **Rejected:** writing it on every refresh (nobody reads it yet); leaving columns out by name (a new
  private column would be exported until somebody noticed).
- **Cost:** a new fact is not exported until it is added to the list.

**"Best in field" stays hidden** (`best.py`). The rule is code now: a field is ready when 60% of its five or
more labs have "active now" and one other part looked up; 80% of such fields must be ready; and a person
must have opened the sources of the top labs. The last one is a constant set by hand.

Tests: `test_facts.py`, `test_grants.py`, `test_export.py`, `test_export_browser.py`, `test_views.py`,
`test_best.py`, and the light and full runs in `test_pipeline.py`.

## 60. Putting the redesign together, and what changed after the first look (2026-12-22)

The branches of entries 54 to 59 and 61 met here. This entry holds what was decided when they were put
together and what the user said on seeing the result. Tests are named in each line.

**A field is a word** (`test_d074_a_field_is_a_word_with_no_picture_or_colour`)

- **The user turned down both ideas for marking a field:** a coloured box, whose colour meant nothing to a
  reader, and a printed picture for each. Nothing takes their place. A heading
  is the group heading of every page, 13px semibold and its count; a row, a menu, the panel, the
  comparison and ⌘K print the field's name. **Cost:** none found. Entry 6 stands: colour has one meaning.

**The details open with Enter and close with Esc** (`test_panel_keys_browser.py`)

- **The user asked for one way in and one way out,** and for the cursor to be inside once it is open. Enter puts the cursor on the first thing in the
  details; ↑ ↓ go line by line, ← → along a line; Esc closes and gives the same cell back. `←` from the
  leftmost item goes back to the row and leaves the details open (entry 63 put this right). Esc closes the
  details before it clears a filter. `→` stops at the last cell of a row, on every page, and `i` and Space
  no longer do anything there. A click on a name still opens the details beside the list.
- **This replaces** "→ from the last cell goes into the panel" (entries 5, 35, 41 and 50), `i` and Space (entries 15 and 34), and "i closes" in the bar (entry 51).
- **Kept:** Enter on a cell that is a control does what the control is for: it opens a link, copies, moves
  the email status or the stage one step, stars, opens the note (ledger D073, D150). **Rejected:** Enter
  opening the details from those cells too; the status box would then need a letter key. **Cost:** on five
  kinds of cell Enter does not open the details; the footer says what it does on each.
- To do has no side panel: Enter opens a kit's own page, and `→` no longer does.

**Labs means labs** (`lab_kind.py`, `test_labs_means_labs_and_groups`)

- With the whole directory in, the page said 2,009 labs. Half were centers, programs, projects, journals and
  divisions. **Chose** labs and research groups first in each field, then a quiet line "centers and programs
  · 12" and those rows; the number beside "labs" counts labs and groups only. Nothing is dropped, and a search
  finds both. **What calls itself a lab is one** ("Quill Impact Lab"), whatever a reader of the survey called
  it: the user looks for it there. Not so a national laboratory, a computing resource center or a training
  center. Any other record is what the survey's note says, else its own name; where neither says it, a
  professor's named work at home is a lab in the fields that work in labs (`lab_fields` in `fields.toml`)
  and a project elsewhere. **Rejected:** leaving centers out (some take undergraduates), and a second page.
  **Cost:** about 70 records with a bare name are placed by that last rule, and some will be wrong.
- **A name is never changed.** The first version ended every name in a type word ("Q8R Group"), so that a lab
  would not read as a person. Now a name only loses words (brackets, a subtitle, "The"), and what the record
  is stands beside it in quiet ink when the name does not say it ("Word & Coast  journal"). The arrow, the
  block and the lead column tell a lab from a person. **Cost:** "Center for Tides" is no longer turned into
  "Tides Center", so centers more often take a second line.

**A search for a name finds that name first** (`test_a_search_for_a_labs_name_puts_that_lab_first`)

- The groups keep their order under a search, so the lab you typed stood below three others. The record whose
  name answers the search best (it is the name, begins with it, holds it, has each word) now stands above the
  headings, once, with its field in the row; the first ↓ lands on it. "University of Chicago" or "UChicago" in
  front of a name says where the lab is and does not count against it: "University of Chicago Buoy Lab" is
  "Buoy Lab". Of equal answers one at home comes before one outside, then the page's order decides.
  **Rejected:** ordering the groups by their best answer (every key press would move the whole page). **Cost:**
  its own group's count is one less while the search is on, and a name that a filter leaves out still stands
  at the end, under "left out by".

**A star shows what you starred** (`test_a_star_on_a_lab_shows_the_lab_and_on_a_professor_the_professor`)

- Starring one professor put the two labs they lead in the Starred section, and not them. A star on a person
  now shows that person, with their lab named in the row; a star on a lab shows the lab. `x` on a lab still
  stars its leaders, who stand in the lab's row unless you starred them yourself at another time. In the
  complete table a lab still shows the x of a starred leader (entry 53). **Cost:** a professor and their lab
  can both be there when you starred both.
- **Taking a lab's star off takes only what that star gave** (ledger D011;
  `test_d011_taking_a_labs_star_off_leaves_the_star_you_gave_its_professor`,
  `test_d011_x_on_a_lab_twice_leaves_its_professors_own_star`). It used to take the star of every leader,
  also one you had given them yourself, and said nothing. A leader now loses the star only when the same `x`
  set it, which the time of both shows. On a lab that only shows its leader's star, `x` takes the x off the
  lab and leaves the leader. When a leader's other lab was starred later, that lab takes them over, with its
  time. **Rejected:** a field that says where a star came from (the time says it, in saved states too).
  **Cost:** to drop a professor and their lab, both starred by you, takes two presses.

**Said where it matters**

- **On leave.** The art roster and profiles say who is on leave and until when (`leave.py`). The row and the
  panel say "on leave 2026-27" until its last day; a leave with no year is not shown.
- **A program's rule on AI-written answers** stands above its questions, in the kit and at the top of the copy
  for Google Docs, in the program's own words; a reader's paraphrase is marked as one. It is read from
  `questions-audit.json` in the private writing folder.
- **A kit goes by its program's current date** when the two differ by more than a day, and the row says "moved
  from Dec 14". It stood under Missed while the program was open. **Cost:** a kit linked to the wrong round
  follows that round.
- **An artist's reason** does not end on what they do not do ("but shows no AI angle"): art is an interest of
  its own. The clause is left out until they are rated again.
- **You** shows an interest area whole that an older seed had cut at 60 letters. The stored name stays, because
  a new one would have everybody rated again.

**Sentences are set in Charter,** 13.5px, wherever the system sans was. The user chose it from samples; it
comes with macOS, so nothing is bundled. **Cost:** another system without it falls back to Georgia.

**One copy of each part.** Where two branches had written the same thing, one stayed: the words after the tabs
(`renderSee`), the redraw after a star (`redrawStarred`), a lab's marks (`markEdits`), the questions of an
application (`questionsBlock`, now with your earlier pieces, who else asks, and the AI rule), the page for
Google Docs (`docPage` in `todo.js`), and ⌘K's reading of the labs. The leaders the directory names are
looked up as lab leaders, not only those of `labs.toml`.

**A star, an undo and the details answer at once** (`test_a_long_page_answers_at_once_and_holds_every_row`)

- With 2,000 labs each key took about a second: every row was drawn again, and the quiet cursor was a
  `body:has(… :focus-within)` rule, which has the browser restyle the whole page after any change. **Chose** to
  keep a row that says the same, to add a long table's rows after the first 160 in short steps, and to put the
  quiet cursor on a class of the page (`body.away`). Measured on the real page at 1440: a star 910 → 189 ms, an
  undo 1,937 → 216, opening the details 716 → 130. **Rejected:** drawing only the rows in view (find in page,
  End and screen readers would each need a special case). **Cost:** a key that needs the last row draws the
  rest first, and that one press is slower.
- **Since 2026-12-23 also where the table stays and only its rows change** (`b`, by field or best fit first), and looking for the
  cursor's row reads the rows still to come before it asks for all of them. 5,000 rows in one list: 0.6 s before, 0.3 s now.

## 61. A copy cell in every row, and one document to write in (2026-12-22)

The user asked for a copy cell in the table itself, that looks like a link and copies on Enter: Times New
Roman 11, titles in bold, each limit in parentheses, three empty lines to write in. Tests: `tests/test_docs_cell_browser.py`.

- **Chose a "to Docs" column straight after "link", `copy 4 q`,** on Opportunities and Funded. The
  word is underlined like the links; the count says the questions are known, `copy –` that they
  are not (the site's dash for "not known"), and `copy` alone that they are still loading. Enter
  or a click copies, the cell says "copied" for 1.8 s, and the message names the program and the
  count. **Rejected:** a second link in the "link" cell (one cell, two meanings of Enter), an icon
  (it needs explaining), a bordered button (nothing else in a row has a border), a bare "4 q"
  (24px narrower, but not a button to look at). **Cost:** 88px in every row. "q" is short for
  questions; the cell's name, the message and `?` say it in full. An entry you added has no copy.
- **What gives way** (real list, 944 rows on Opportunities and 916 on Funded). The column is
  priority 0, so it never leaves; the others follow the priorities they had. The item's width
  goes first, and a column goes only when the item would fall under its floor.

  | page, width | panel | left the row | item, px | titles cut |
  | --- | --- | --- | --- | --- |
  | Opportunities 1280 | closed | nothing | 404 → 316 | 380 → 563 |
  | Opportunities 1280 | open | link | 453 → 437 | 272 → 313 |
  | Opportunities 1440 | closed | length (joins the title) | 348 → 316 | 458 → 563 |
  | Opportunities 1440 | open | open | 473 → 477 | 210 → 238 |
  | Opportunities 1920 | closed | nothing | 828 → 740 | 3 → 12 |
  | Opportunities 1920 | open | nothing | 548 → 460 | 97 → 228 |
  | Funded 1280 | closed | open | 354 → 358 | 452 → 459 |
  | Funded 1280 | open | nothing (covers 177 → 150) | 348 → 287 | 478 → 612 |
  | Funded 1440 | closed | getting there | 324 → 426 | 584 → 293 |
  | Funded 1440 | open | nothing (covers 240 → 201) | 397 → 348 | 360 → 478 |
  | Funded 1920 | closed | nothing | 588 → 500 | 69 → 170 |
  | Funded 1920 | open | getting there | 448 → 550 | 310 → 100 |

  **Rejected:** dropping getting there or kind at 1280 and 1440 to keep the titles whole: both
  were asked for by name, and the panel has the whole title. **Cost:** at 1280 and 1440, six titles
  in ten end in "…", from four or five in ten. In the test data,
  a checked deadline's notes column needs 1528px (it fit at 1440; the panel has the note), and the
  longest title kept whole on Funded needs 1616 (was 1528). Where the link column leaves, `l` still
  opens the row's page (it said "This row has no link").
- **One document for the cell, `C` and the panel's button** (`docsDoc`): the name in bold, the
  deadline, the link, materials and letters on a line each, then every question in bold with its
  limit in parentheses and three empty lines, then "Past pieces" by title. The font is on each
  paragraph and each run, so the empty lines have it too. **Rejected:** entry 49's two-column table
  for one program (you cannot write an answer in it comfortably), and its kind, first-years,
  getting there and "check the form" rows (they are on the page). **Cost:** those facts no longer
  travel with the copy. Only `C` twice copies the list as a table; Enter or the button twice is
  the same program twice.
- **Links are set to black.** Without a colour a pasted link takes the browser's blue. **Cost:** in
  an editor with a dark page they are dark; Google Docs' page is white.
- **A limit is a few words, never the note** (`docsLimit`): "Maximum 2,500 characters (approx. 410
  words)" is (2,500 characters), "part of the 5-6 page fake plan" is (5–6 pages in all), and
  "about", "under", "at least", "each" and double spacing stay, because they change the answer.
  Text that says none is stated, or that it does not recognise, is (no limit given). **Rejected:**
  printing the note, and reading a limit out of the question's own words. **Cost:** "optional" and
  a form's own cap, when the note says no limit is stated, are not printed; a limit worded in a
  new way reads as (no limit given) until the pattern learns it. A number is read whole or not at
  all: "1.5 pages" is no 5, the 4 of "A4" is no limit, and "0,5 pages", "10 000 characters" and
  "twenty-five words" are (no limit given) rather than a part of the number.
- **"(not the form's exact words)" only where a note says so** (`apply_details.as_asked`):
  "paraphrased from the page", "exact form wording not visible", "no verbatim prompt", in the
  text or in the limit. The note itself is taken out of the bold question. **Rejected:** the first
  rule, a text that starts with "[": it called real questions with a condition ("[Optional]",
  "[Round 9, per fake judge]") paraphrases and missed every note at the end. Also rejected: any use
  of the word, since "do not paraphrase" can be the question's own. **Cost:** a paraphrase that
  nobody marked cannot be told, and a note worded in a new way stays in the question until the
  pattern learns it. On the saved questions it labels 14 of 948, each read by eye.
- **Materials and letters are left out only when the text says they are not known** ("not listed on
  page", "unclear: ..."). "Not mandatory" and "not required" are answers and are copied.
- **Asked for before the details are in,** the copy is promised to the browser inside the key press
  and lands when they arrive (`copyLate`); a refusal or a failed load says that nothing was copied.
  The failure takes the "it copies when they are in" message back, and the next try takes the
  failure back, so two opposite messages never stand together.
  **Rejected:** "press C again". **Cost:** for a moment the clipboard still has what it had.
- **Not measured:** how a real Google Doc treats the paste. A person has to look.

## 62. An address copies, and never opens mail (2026-12-22)

The user does not want a mail window; they want the address. Tests: `tests/test_address_copy_browser.py`.

- **Chose one button for every place an address stands:** the @ of a row, the word "email" on To do, the
  address in the panel, each leader's in the panel of a lab with several. Enter or a click puts the plain
  address on the clipboard and nothing opens. The mark reads "copied" for 1.8 s, as the "to Docs" cell does, and
  the message names the address, with "(AI research, unverified)" where no page gives it. ⌘C on it copies the
  same, in the panel too, and `c` still copies from anywhere on a row of the Email list.
- In the panel the address stays readable while "copied" stands beside it.
- **No mail link is made by any file of the site,** and a test reads the files for one. An entry you added
  with such a link keeps it in the saved state, and shows its address to copy.
- `l` opens a row's page as before and says "This row has no link" where only an address stands.
- **Rejected:** a mail link with a copy key beside it (a click would still open mail), and copying "Name
  <address>" (it has to be cut down again in most forms). **Cost:** writing to somebody takes a paste; the word
  "copied" is wider than the @ it replaces, so for a moment it reaches 10px towards the page's mark.
- With the details open, the stage column now leaves before the kind (entry 50 kept kind to the end): "to
  Docs" had taken the room for both at 1920, and the stage follows the title when its column is gone.

## 63. What a review of the whole site found (2026-12-22)

Two readers went through every page with the keys and by eye. Each fix is here with its ledger id. Tests:
`tests/test_site_review_browser.py`.

**The open details follow the list** (D080; it corrects entry 60, which had `←` stay inside)

- **Chose** that they follow: `←` from the leftmost item goes back to the
  row's cell and leaves the details open; ↑ ↓ then change what they show; Enter goes in again; Esc closes from
  either side; → never goes in. The two tests that held the wrong rule were turned round.
- **A key pressed in the details keeps your place there.** `x`, `s`, `n`, `r` and the filter menus put the
  cursor back on the control you were on, found by what it does and not by its words ("star", "starred"), also
  after the box of a note or a rating closes. When the record leaves the list (`d`, or `x` on the Starred tab)
  you go on in the list, at the row that took its place; before, a second Enter would have starred somebody
  else. Home and End go to the first and last item. A redraw at midnight keeps the place too.
  **Rejected:** always giving the list back (the cursor left while the details stayed, so the next ↓ changed
  the row).

**Undo goes back to where the undone action began** (D074, D083)

- Each undo step now holds its place: the row, a row of Due soon, a control of the toolbar, a control of the
  details. On Settings, `⌘Z` in Due soon put the cursor in the table, where the next `d` removed an interest
  area. **Cost:** after a filter chosen on the toolbar, undo leaves you on the toolbar, one ↓ from the list.

**A deadline keeps its words and its red beside the details** (D174)

- The "left" column has no room there at 1280 and 1440, so rows due today read "Dec 22" in plain ink. **Chose**
  to put its words in the date cell, "Dec 22 · today", as on Applications, under the heading "date · left".
  The date's own hour goes to the details, open beside it. **Rejected:** keeping the column (it is 64px and its
  padding, and the kind or the name would pay), and a red date without words (red always comes with words,
  entry 6). **Cost:** the date cell is as wide as its longest line ("Nov 30, 2027 ·
  348d"). At 1280 the item goes from 449 to 418px (74 more of about 940 titles end in "…"); at 1440 on
  Opportunities the "open" number gives way to it, and the details say it. At 1920 nothing changes.

**`l` opens the row's link on every list,** also where its column has given way: a lab's site or its one
leader's page, a person's lab or page, a program's page or form. It said "This row has no link".

**Side by side, every link is reached by the keys** (D072, D073)

- Enter on a cell with one link opens it, as before. With several it goes to the first; the arrows go through
  them, Enter opens the one you are on, and Esc, or ← ↑ before the first, gives the cell back. `⌘C` on a link
  copies it. **Rejected:** ↓ stopping at every link on the way down (one awards cell alone can hold four).
  **Cost:** one more press to open the first of several.

**Each thing is said once, and says what it is** (D043, D129, D179, D182)

- **The heading over a lead names the field when a row does:** "field · lead · dept". "Engineering · Lantern
  Lab" read as a department. **Rejected:** a column of its own (140px at 1280, on rows whose group already
  says the field). **Cost:** under a field's own heading the rows have no field, and the heading still names it.
- **The pages a person was read from** are listed once each, by site ("stat.example.edu"), else by the last
  part of the path; the lab's "Entry checked" line does the same where it said "source, source, source".
- **A leader whom two lists hold** is named once: same name, and the same address or only one between them. The
  facts are still read from both records. The join itself is the data's work.
- **Applications marks an unconfirmed date with "~",** and its band says what the mark means.
- **Settings shows an interest area whole,** in the words You uses. What the file itself cut at its limit ends
  in "…". **Cost:** for a moment, until You's words are read, such a name ends in "…" too.

**Small ones.** A lab opened at the foot of the list scrolls its people into view. The last row is whole after
a jump to a heading: the edge is measured where the list stands, not from its top (entry 51), because rows have
two heights. Esc leaves "see starred" on Research as on Opportunities. The ⋯ button is 24px, with its ring
clear of the dots.

### 63, putting it together with the decisions check (2026-12-22)

- **Settings shows what an interest area covers, whole** (D183), from your own line in the profile file, where
  the file's limit had cut it; "…" stays only until those words are read. The stored text is not changed, so
  nobody is rated again. A text you shortened yourself is shown as you left it.
- **"Not read yet: nobody has looked for it on their lab's pages"** (D031). It said that nobody had opened the
  pages, right above a line quoted from one of them.
- **When the list did not load,** its sorts, filters and "see" buttons are not shown either (D195).

## 64. "show: worth it" on Opportunities (2026-12-22)

2,600 programs are listed, and most are not for the person who reads them: another class year, a small
online hackathon, a subject they never asked for. The verdicts are the server's (`src/atelier/worth.py`,
[rating.md](rating.md)); this is what the page does with them (`site/worth.js`). Tests:
`tests/test_worth_browser.py`. Measured on a private copy of the real data, headless Chromium.

**A choice in the toolbar, and off it changes nothing** (`test_with_the_rules_off_only_the_choice_and_the_line_in_the_details_are_new`)

- **"show: everything ▾"** stands after "fit", in the same words and menu, with what each choice lists now
  ("everything 2,555", "worth it 1,413"). It starts as `on` in the rules says, is kept in this browser and
  undoes with `⌘Z`. Esc does not clear it: it is a standing choice, not a search. Opportunities and Funded
  share it, as they share "see starred". The header says how many are "under the line", on each tab its own.
- **While everything is listed nothing is new** but that button and one line in the details. So a contest's
  prize and "full-time during the school year" stand on a row only while "worth it" is on. With nothing
  judged yet the button is not there: it would have nothing to choose.
- **Rejected:** a checkbox as "[ ] talks" has (it cannot say what the other half is called); a tab of its own
  (two places for one table). **Cost:** a fourth control in the toolbar; at 1280 it still has room.

**The rest is one line, and it opens by reason**

- Below the last date group: "▸ 1,113 not worth it by your rules", then "▸ 29 free tools and discounts", which
  are no opportunities at all. Enter lists the reasons first, one line each with its count ("168 for another
  class year"), and Enter on a reason lists its programs, soonest first, where they stand. Each row adds what
  its heading leaves out ("juniors and seniors only · back next year") as far as the title leaves room. What a line
  opened scrolls into view, and the line stays on screen.
- **This is entry 8's rule:** nothing is hidden without a line that names it, and nothing is taken away: what you
  starred or started stays in the list whatever the rules say, and "everything" is one choice away.
- **Rejected:** all 1,113 rows at once under group headings (a mistake is found by looking at the reasons, and
  the ninth reason would stand 800 rows down); grey rows in their date groups, as off-topic ones once were
  (the week's ten real deadlines stood among 43); the reason in every row in place of the title's end
  (at 1280 a title would keep 16 letters). **Cost:** two presses to see a program there; a long title
  hides the row's own words, and the details have them.
- **A search opens the line** for what it finds, under the same reasons, and `⌘K` says "under the line: small
  online hackathon" in the place of "program". Going there opens the line and that reason, and clears no
  filter. While "worth it" is on, both also reach the talks that the list leaves out.
- **What is offered first agrees with the list:** "next for you" and the sidebar's suggestions leave out
  what is under the line; the sidebar counts it in "+N more", as it does what is off your subjects.

**One line in the details, and `w`**

- "Worth it: Tern Labs is well known", or "Under the line: sophomores and juniors only, back next year" (while
  everything is listed there is no line, so it says "Not worth it by your rules: sophomores and juniors only"); under
  it, quiet, what to know first ("no page says who pays the trip"), and what the rules say where your star or your
  word decides. It stands after the links and actions, so Enter still puts you on the program's page first.
- **`w` turns the verdict round,** as the button "w hide this" does. The key was free, and D073 has letters
  only as shortcuts for what Enter can do. From the list the next row takes the cursor, as with `d`. From the
  details the row stays where it is, under you, and takes its place when you leave it: the panel would
  otherwise jump to another program under the button you pressed. Your word is kept only while it differs
  from what holds without it, so `w` twice leaves nothing behind but the time, which a merge needs.
- **Settings lists the verdicts you turned,** with what the rules say, and Enter takes one back. The section is
  there only when there is one.
- **Rejected:** a mark on the rows you turned round (the list would carry a second star); a note on why (the
  star and the note exist). **Cost:** a program you both starred and hid stays in the Starred section and
  leaves the table.

**While "worth it" is on, a repeating event is one row** (`src/atelier/series.py`, `events` in `site/worth.js`)

- It shows the next date. "5 dates" stands after its title and is never cut; the details list the days that are
  left, each a link to its own page. With everything listed each date is a row, as it always was: off changes nothing.
- **The page folds, the data does not.** Every date keeps its own record and no mark is moved, so nothing can be lost
  by turning the choice on, off, or by a refresh.
- **What you starred or started on one date is the event's row,** in place of the next date. With two such dates there
  are two rows, and a date you marked not doing beside them stands in the "Not doing" fold.
- **"Not doing" on any date means the event,** unless you started on another of its dates, and `d` on the row marks
  every date. The record keeps the event's id (`series`), so a date that is added after the marked one has passed does
  not bring the event back; `d` in the fold does. Your own verdict (`w`) holds for the event in the same way.
- **This is not the rule for merged ids.** There "not doing" is left behind on purpose: the copies are records that a
  matching rule took for one person or program, and dismissing a wrong copy must not hide the real one. That rule stands.
  The dates of an event are no copies: they are the same thing on other days.
- **Rejected:** one item in the data (see [rating.md](rating.md#events-that-repeat-srcatelierseriespy)); marking a new
  date by itself when it arrives (the choice "everything" would then differ from what you did there).
- **Cost:** a title that names its own day ("… – January 14") keeps it beside "2 dates"; `⌘K` lists every date, and
  each leads to the one row; one date dismissed under "everything" hides the event under "worth it", in the fold.

## 65. The lists read without opening anything (2026-12-23)

Decided after a day of reading the labs in the list. This entry wins over the lab part of entry 60 and D080, and
over entry 60's "sentences are set in Charter" for lists. Tests: `tests/test_lists_read_browser.py`. Measured on
a private copy of the real data, headless Chromium.

**What Enter does depends on the cell; → and ← only move** (Research and its Starred tab)

- **Chose:** Enter on a lab's name, fit, undergrads, field or lead shows its people below it, and Enter again hides
  them. Enter on "what they work on" opens the details with the cursor inside. The star, email status and link
  cells keep what they did. A person has nothing to open down, so every such cell of theirs opens the details.
  → and ← never open or fold a lab: walking along a row used to throw the list about under the cursor.
- **The footer says which:** "⏎ show people", "⏎ hide people", "⏎ details", by the cell the cursor is on.
- **Esc folds the opened lab the cursor is in,** and leaves the cursor on the lab. The order is: menu, chosen rows,
  details, opened lab, search and filters, sidebar. A lab that a search opened is the search's: Esc clears that.
- By mouse a click on the name or its ▸ opens and folds, and a click on the words opens the details, as Enter does.
- On a heading, → and ← still show more or less of the group: a heading has no other cells to move to.
- **Rejected:** Enter always opening the details, as in entry 60 (then nothing but → was left to open a lab); a
  letter for it (D073: a letter only repeats what Enter can do). **Cost:** the details of a lab are one or more →
  away from its name, and Enter means two things on one row, which only the footer tells.

**One font in every list** (it takes back entry 60's Charter, and entry 5's sans before it, for tables)

- **Chose:** every cell of every table is in the 13px mono: "what they work on", the words after a program's title,
  what a new program is, and side by side. Two faces in one row made the sentence look like something pasted in.
  Charter stays where you have opened something to read it: the details, You's reading text, a kit.
- **Rejected:** Charter for the whole row (codes, dates and counts no longer line up down a column).
  **Cost:** mono is about a quarter wider, so a line holds fewer words: with the font alone, the labs at 1440 whose
  words stood whole on their one line fell from 36% to 18%, before the columns below were set anew.

**"What they work on" can be read in the list** (labs, people, Starred, Email list)

- **Chose:** the words take up to two lines and end in "…" only after the second. Every row starts its first line at the
  same height, in every cell, with the same padding; a row of one line is as high as on every other page, and
  one of two lines is 17px higher. Nothing changes height when the cursor moves.
- **The width comes from the name and the lead** (`SHARE` in `research.js`): at 1440 the name goes from 268 to 238px, the
  lead from 232 to 158, the words from 386 to 490, 60 characters a line. A long name wraps, as before; a lab's
  units stand under its lead; after a field's word the lead takes the second line rather than lose a part.
- **Beside the open details the lead's column leaves below 1700px** when labs are listed: the details name the lead. In
  the list of people the lab beside a name stays (it is how that list is read).
- In an opened lab, "leads", "staff" and "member" stand below each other in the lead's column.
- **Measured** on the first 200 labs, those whose words are whole, and the labs that fit on a screen (800, 900 and
  1080px high):

| width | details | whole before | whole now | labs on screen before | now |
|---|---|---|---|---|---|
| 1280 | closed | 24% | 68% | 18 | 12 |
| 1280 | open | 31% | 40% | 17 | 12 |
| 1440 | closed | 36% | 92% | 22 | 14 |
| 1440 | open | 12% | 84% | 20 | 14 |
| 1920 | closed | 80% | 99% | 27 | 21 |
| 1920 | open | 66% | 98% | 27 | 19 |

- **Rejected:** three lines (at 1440 at most 16 of 198 labs would gain, and every one of them takes room); the words in a second
  row across the table (the columns no longer line up); a smaller size (12px is for quiet text). **Cost:** about a
  third fewer labs on a screen, as the table says; at 1280 a third of the labs still end in "…".

**One list by fit, a key away** (Research and Starred)

- **Chose:** the toolbar's word says how the list is laid out: "list: by field", "list: best fit first". `b` flips between that
  one list and the last grouping, and the cursor stays on its lab; `⌘Z` takes it back. Enter on the word opens the menu, in
  which "best fit first" stands second. The footer and the ? sheet name what `b` would do now. The list existed as
  "group: nothing", a name nobody would look under. Labs outside the university keep groups of their own below it.
- With another sort chosen the word is "list: no groups", because it is then not by fit.
- **The field stands before the lead** on every row no heading names it for, below 1700px, where it had a column of 140px: the
  words of 92% of the first 200 labs are then whole at 1440 too (74% with a narrower column). From 1700px it has its column.
- **Rejected:** a view of its own beside labs, people and everything (it is the same labs in another order).
  **Cost:** `b` no longer opens the menu, so organization and department take a click or Enter on the word; after a
  reload `b` goes back to "by field", whichever grouping came before; below 1700px the list does not sort by field.

**One look for "you are here", also outside the tables** (it replaces the 2px focus ring of v6 and v7b's toolbar rule)

- **Chose:** whatever has the focus (a tab, a "see" word, a word of the toolbar, the search box, a page in the sidebar, a menu entry,
  a button or a link in the details) looks as a table's cell does: the soft fill and a 2px rule at its foot. No box: the ring
  around "Email list" was the loudest thing on the page, on a word that only waited to be pressed.
- **Chosen and here are two things.** Chosen is bold with a dark rule, and keeps both under the cursor; here is the fill with the
  grey rule. The words have their 6px of room at rest, so nothing moves by a pixel when the cursor comes.
- **One rule in `style.css` draws it** (`:is(#here, :focus-visible)…`); the 20 or so rules that each part had are gone, with their
  two tokens. A heading, a section of a kit and a row of Status fill only their words, as before. The search box has one thin
  line at rest, so that the cursor's rule there is seen too.
- **Measured:** the rule is at least 3:1 against the page and against its fill, in light and dark, on every stop that a walk by the
  keys reaches on twelve pages (`tests/test_one_focus_look_browser.py`). With colours forced by the system it is a 2px line.
- **Rejected:** the fill alone (1.5:1, too faint to be the only sign); a thinner ring (still a box around a word).
  **Cost:** the id in the selector wins over every part's colours, so an exception has to be named in that one rule.

**The header stands still from tab to tab**

- **Chose:** All, Starred and Email list have the same four words in the same places, "see labs people everything starred". They used
  to leave on the Email list and lose one on Starred. A word that does not apply to the tab (the Email list holds people only)
  is a shade quieter and leads to All with that choice; `⌘Z` goes back. On the Email list "people" is the chosen one.
- Each count has the room of All's, so a word stands where it stood; a quiet word shows All's count, which is what it leads to.
- In the row below, "list: …" has the room of its longest words from 1180px, so sort and fit do not move either. What does not
  apply (AI and field on Starred, all but the search on the Email list) leaves from the end of the row, so nothing takes its place.
- To do and Applications, and Opportunities and Funded, already stood still; the test now holds all three families at three widths.
- **Rejected:** greying the words out (a dead word says nothing about where to go). **Cost:** a gap of about 50px after "list: by
  field"; the words that apply went one shade darker, so that quiet can be seen.

**The pointer can do what the keys can** (`tests/test_mouse_only_browser.py` presses no key)

- **Chose:** a word that names a key presses it when clicked. "esc closes" in the details, "esc clears" in a count or an empty list,
  "Esc cancels" in a box, the ? sheet's own hint, `⌘K`'s foot, the numbers in the rating box and every action in the footer
  ("x star", "b best fit first", "⏎ show people"). The click sends the key itself to where the cursor is, so there is
  no second way to do a thing. The targets are 28px high; the words for Esc carry the quiet underline of words that act.
- **"esc clears" clears and "esc closes" closes,** also when Esc would first do something else (with the details open, Esc closes them
  before it clears a filter).
- A click on a lab's name shows its people, on the words the details. Its fit, undergrads and lead only take the cursor when
  clicked: a row needs a place to point at. No click takes the cursor away from what was clicked.
- **A key the footer has no room for is a click away in the ? sheet:** a click on a letter there closes the sheet and presses it.
- Side by side, "→ past the last one shows the next" does so when clicked, and "← shows the one before" stands beside it.
- **Not reached by the pointer:** moving the cursor by whole pages or to a heading other than by scrolling and clicking;
  `⌘⏎`, which a browser allows only from the real key (`⌘`-click does the same).
- **Rejected:** underlining every action in the footer (a dozen lines under a quiet line of text). A click outside a box you
  type in (an entry, a filter, an area) does not close it: it would throw the text away; "Esc cancels" and "cancel" do.
  **Cost:** nothing in the footer shows that it can be clicked but the pointer over it.

**A short line for the list** (`_short_lines` in `src/atelier/directory.py`)

- **Chose:** a lab may have a second text, `line`, of at most 60 characters, written to be read in a list. The list shows it, and the
  lab's own words where there is none, still on up to two lines. The details, side by side and the export keep the whole
  `works_on`; a search finds a lab by both.
- It comes from a private file of its own beside the directory, `{"lines": {lab id: text}}`, and is laid over the labs by every build of
  the site, so `atlr run --light` shows a changed line without a new import. A lab whose id changed is found by an old one. The file
  is optional: a missing one says nothing, and one that cannot be read, or a text over 60 characters, is left out with a warning.
- **Measured** as above, with a line for 1,944 of 2,088 labs and centers:

| width | details | whole now | labs on screen | with the whole words |
|---|---|---|---|---|
| 1280 | closed | 100% | 13 | 68%, 12 |
| 1280 | open | 100% | 12 | 40%, 12 |
| 1440 | closed | 100% | 21 | 92%, 14 |
| 1440 | open | 100% | 18 | 84%, 14 |
| 1920 | closed | 100% | 26 | 99%, 21 |
| 1920 | open | 100% | 25 | 98%, 19 |

- **Rejected:** shortening `works_on` itself (the details would lose the lab's own words); cutting it by rule at 60 characters (what
  is left is often not a sentence). **Cost:** two texts to keep: a line does not follow when a lab's own words change.

## 66. Your own order of the labs and the headings (2026-12-23)

Many labs have the same fit, so the page's order between them says nothing. They can be put in an order of one's own,
by dragging and by keys. Tests: `tests/test_order_scheme.py` (the scheme), `test_order_server.py`,
`test_order_browser.py`.

**What can be moved, and where to** (`site/order.js`)

- **Chose:** a lab within its group, in every listing (by field, organization or department, best fit first) and in the
  Starred section; the heading of a field or department, with all of its group. An open lab takes its people along. The
  labs of a group and its centers and programs stay two parts.
- Each list has an order of its own: a lab has one place in Starred, one in its field, one in the straight list. The Starred
  tab without groups is the Starred section's list; by field it has the fields' order.
- **Rejected:** moving a lab to another field by dragging (the field is a fact about the lab, not a place); moving people
  (their groups fold after five, and most stand inside a lab). The partners' headings and "No longer running here" stay last.

**Keys: ⌥⇧↑ and ⌥⇧↓ by one place; ⌘⌥⇧↑ ⌘⌥⇧↓, or ⌥⇧Home and ⌥⇧End, to the top or bottom**

- They were free: ⌥↑ ⌥↓ go from heading to heading, ⇧↑ ⇧↓ choose rows, and the page did nothing with ⌥ and ⇧ together. macOS
  gives them a meaning only in a text field (choose to the start or end of the paragraph), and there they keep it. On a Mac
  they do nothing together with ⌃, which with ⌥ belongs to VoiceOver.
- The cursor stays on the row and the row in view. Held down, the key runs on, and the whole run is one step for `⌘Z`;
  each press of its own is a step of its own.
- Where a row cannot be moved the key says why, once.

**By mouse**

- **Chose:** a press is a click until the pointer has moved 5px. Then the row follows it in the cursor row's own tint, and a 2px
  line in ink shows where it would land. No line, no change: over its own place, past its group, outside the list. Esc puts
  the row, the scroll and the focus back. Within 56px of an edge the list scrolls, faster the nearer.
- **While a heading is held only the headings are listed,** the held one under the pointer; let go, the groups are open again.
  A field can be 350 labs long: without this a heading would be dragged past thousands of pixels to pass one other.
- **Rejected:** the browser's own drag and drop (it draws a ghost image, and Esc comes late); a handle or another cursor
  shape at rest (no decoration; the ? sheet and the footer name the keys); rows that make room as one passes (everything would move
  under the eye). **Cost:** nothing at rest shows that a row can be dragged; the words of a lab's row can no longer be
  selected with the mouse (`⌘C` copies the name, the details can be selected).

**What is remembered: only what was moved, as "right after this one"**

- **Chose:** a moved row keeps the time and up to four of the rows that stood before it, nearest first; it stands right after the
  first of them that is still in the list. "^" and "$" are the ends of a list. Every other row keeps its place by fit and
  prestige. So a new lab comes in where its fit puts it; when the lab before a moved one is gone, the one before that counts;
  a lab that is rated anew stays where it was put; an id that changed is followed as the marks are (`former_ids`).
- **Moving a row away leaves the others where they stand,** also those that were put after it. A row moved back to its place by
  fit is no longer remembered. 1,800 random moves are checked for both in the tests.
- With a filter or a search on, the order is worked out over the whole group and then narrowed: what is hidden keeps its place.
- **Rejected:** a number for every row (each refresh would leave a frozen order of all labs, and two windows would
  overwrite each other's); numbers between two neighbours (they mean nothing once the neighbours are rated anew); a
  personal bonus on the fit (it would change a number that stands for something else).
- **Cost:** when the lab that a moved one stands after is rated anew, the moved one goes with it.

**Saved with the marks** (`order` in `local/tracking.json`; [architecture.md](architecture.md#the-server-and-the-page))

- Two windows merge move by move, as marks do: what one of them changed stands, and of two moves of one lab the newer.
  Two labs put after each other in two windows make no circle: the newer move holds.
- **A window that was open before the update cannot erase it.** It sends no `order`, and then the server and the other windows keep
  theirs. For that, an order that was taken back is saved as an empty one. At most 4,000 moves are kept; the oldest go first.
- The exported file leaves it out, and an import keeps the order there is.

**What the page says**

- The toolbar's word is "sort: fit, your order" while something in the list is moved. Its menu then ends in "forget my order",
  which is for the list that is shown, with its headings and Starred; `⌘Z` brings it back.
- Another sort, fit turned round, a search by meaning and a smart filter show themselves, without the moves and also without
  the moved headings. Back on fit they are there again. **Cost:** a field put first is not first while the sort is another.
- The footer has "⌥⇧↑↓ move" only while the cursor is on a row that can go somewhere; the ? sheet has one line.

**Measured** on a private copy of the real list, headless Chromium, from the key or the release to the next frame. The rows change
places in the table that is there; it is not drawn anew.

| labs listed | moved | one place | a heading with its group | a drop | `⌘Z` |
|---|---|---|---|---|---|
| 900 | 600 | 16 ms | 27 ms | 16 ms | 127 ms |
| 2,088 | 600 | 17 ms | 61 ms | 24 ms | 234 ms |

- **Cost:** `⌘Z` draws the whole page anew, as it does for every action.
- **A damaged order is left out alone** when the file or the browser copy is read; stars, notes and
  stages stay. Saving stays strict. Rejected: moving the whole file aside, as for other damage.

## 67. Small faults of real use (2026-12-23)

**A wrong entry in `opportunities.toml` is loud** (`load_catalogue` in `src/atelier/catalogue.py`, `src/atelier/refresh_health.py`)

- One wrong date had left out the whole catalogue; the run kept the old entries, ended well and said so only in a warning.
- **Chose:** a wrong value leaves out only its own entry (or setting). The entry stays on the page as the last run knew it, so
  no program is lost over a typing mistake. A file that is no TOML at all is replaced by the last one that was.
- `atlr run` saves everything else, then ends with 1. `atlr health` and Status say it first, in red, with the entry's id and the
  reason; the sidebar says "updated, 1 problem" and leads to Status. One notification, not one a day.
- The red line stands above the sentence that says what Status is for: it is rare, and it is the one thing there to do.
- **Rejected:** counting it as a failed refresh (the lists were read, and "refresh failed" would send one looking in the wrong
  place); a feed switched off by a wrong value (a full run would drop what it had found, so it is read instead).
- **Cost:** a corrected file is said to be right only after the next run (`atlr run --light` is enough).

**A new source is read the next day, not in two weeks** (`never_read` in `src/atelier/pipeline.py`)

- **Chose:** the daily light refresh also reads sources that no run has ever read: faculty lists and pages that need the AI, at
  most 15 a day, untried ones first. They go through the full run's own steps: robots.txt, one page at a time, the same pauses.
- Someone on a new list who is already known keeps their row and gets the department added, by the full run's rules (one
  profile link, or one name with a shared host or field). Their details still come with the next full run.
- One that fails is tried again the next day, after the untried. A page only Chrome can open is tried once, without a window,
  and then waits for the full run or for a copy you save: a bot check does not go away by itself.
- **Rejected:** reading all new ones at once (a list of forty new departments would be a full run in disguise).

**A program with several rounds shows the next one** (`rounds` in `opportunities.toml`, `nextRound` in `site/when.js`)

- **Chose:** an entry may list its rounds, a date (or a time with its zone) and a word for each. The list shows the next one still
  open everywhere a deadline stands. The refresh moves on once a day; the page also does when it opens and at the very
  minute a round closes while it is open. The details list all rounds, each with what is left.
- "Still open" follows the exact time: 11:59 PM anywhere on Earth is open until 5:59 the next morning in Chicago.
- Another source, or the program's own page, that names one of the rounds does not disagree with the list and does not
  hold the date back; a date that is none of them is still said as a disagreement. The sentence read about a round goes with it.
- **Rejected:** a row for each round (one program would fill the list); a time with no zone taken as Chicago's (a guess about a
  deadline: the entry is named as wrong instead). **Cost:** a new round has to be written into the entry.

**Each page keeps its own search** (`searchFor` in `site/app.js`; test: `tests/test_own_search_browser.py`)

- A word typed on Research stayed in Opportunities' box and hid everything there. No decision asked for a shared search.
- **Chose:** Research, Opportunities and New each have a text of their own, with the terms found by meaning, and find it
  again when you come back. The tabs of one page (All, Starred, Email list; Opportunities, Funded) share theirs: they are the
  same list, narrowed. To do and the other pages with no box have no search at all.
- A jump clears only the search of the page it lands on, and `⌘Z` puts each text back on its page.
- **Cost:** a search on one page is no longer drawn ahead for the others, so the first look at another page after a search draws
  its table then.

**Applications: x in the details, and one count for a kit**

- The details offered "x star" there and the key did nothing. **Chose:** it does what a click on it does, on the program behind
  the application. A kit with no listing has nothing to star, so neither the details nor the footer offer it. In the list x
  still does nothing: it has no column for the mark, and starring says nothing by itself (D082).
- A kit's line that asks for the real questions goes once atlr has read them, so the kit has one box less. To do was drawn again
  when they came in and Applications was not: "0/4" beside "0 of 3". Both are drawn again now, and count with one function.

**"not:" on You lists only exclusions** (`is_exclusion` in `src/atelier/me/areas.py`)

- A line under "Not interested" in the profile file that explains the list ("The point of this list: …") stood there as if
  it were a topic to avoid. **Chose:** a line that opens as a remark ("The point of", "Note", "Why", "This means") or says what to
  recommend, miss, hide, drop or skip is no exclusion. It is not shown, and a new `interest-areas.json` does not take it in.
- A file made earlier keeps the line: taking it out would change the rating's instructions and have everybody rated again.
  **Cost:** Settings, which edits that very file, still lists it until you remove it there.

## 68. An order learned from your marks, in the background (2026-12-23)

Labs of one fit stood in the order of activity and prestige, which says nothing about taste. The daily refresh now learns an
order from what the user does anyway: labs they move, star, rate or put aside. No button, nothing to start, off unless
`[learn] on = true` in `local/fit.toml`. How it is asked, checked and tested: [rating.md](rating.md#learned-from-your-marks).
Tests: `test_me_taste.py`, `test_me_learn.py`, `test_learn_pipeline.py`, `test_learned_scheme.py`, `test_learned_server.py`,
`test_learned_browser.py`.

**What it may change** (`site/learned.js`; `order` in `site/research.js`)

- **Chose:** only the order of rows with the same fit, and only when nothing else decides: your placed labs, then fit, then the learned
  order, then activity and prestige, then the name. No fit, no number and no group changes, and nothing is hidden.
- A lab the order does not name (new since, another fit now, a person) stands where its activity and prestige put it among those that
  are named, so new labs never pile up at the end.
- **A lab you placed never moves,** in any list. It hangs on the row it was put after, so that row keeps its number too, and the
  other labs change places only within the lists they share (`taste.steady`). 400 random worlds check it.
- **One call moves a lab the user never marked by a quarter of its fit at most:** the model reads what labs write about themselves, and a page
  can ask to be put first ([rating.md](rating.md#learned-from-your-marks)). Marked labs go where the order says.
- **Rejected:** a learned bonus on the fit (a number that stands for something else); letting a placed lab go along with the one it
  hangs on, as happens when that one is rated anew (the user put it at a place); freezing everything above a placed lab (with a dozen
  placed labs nothing was left to learn).
- **Cost:** a row that a placed lab hangs on keeps its place even if the learned order would move it. A lab placed after an order was
  learned hangs on a row of that order: when the user takes the order back, it goes with that row, as it does when the row is rated anew.

**What the page says**

- **New, one line for a week:** "moved 9 labs: you put birdsong above tides · Enter undoes it". The number is the fewest labs one
  would have to move by hand to get the new order. Undone, the order before it is back, and the same line uses it again. `⌘Z` works
  as everywhere: it puts a whole state back, so once another window has saved a change the page forgets its steps, or undo would take that
  window's change with it. The line, and the last one on You, are no step back and work then too.
- **You, "Learned from your marks"** under what you want: each statement with the marks it rests on. Enter edits, `d` deletes, and
  the last line takes the whole order back, also after the week. What you write counts as true the next time; what you delete is not
  learned again, also in other words.
- **Status, one line:** on how many of the held back pairs the learned order and the order before it were right, whether it is used, and that it is "used unless the test says it is worse".
  A second line names the labs under `[learn] liked` that atlr knows none of, while there are any (said by the local server too).
- When the new order is worse than today's, it is not used, and New and You say nothing. **Chose** a veto over a proof: it only breaks ties,
  placed labs stay, no other lab moves further than a quarter of its list, one key undoes it, and today's order knows nothing about taste. With a
  strict test a clearly better order was used 13 to 20 times in 100 ([the numbers](rating.md#the-test)).
- **The statements come from the local server** and are never in `site/data.json` or `data.js`: a model that read the user's reasons may
  repeat one. **Cost:** a page opened from the disk sorts by the learned order but says "moved 9 labs, after your marks", without why.
- **Rejected:** a mark on the rows that moved (decoration, and it would say little: the reason is about all of them); showing the first 20
  before switching it on (it must never wait for the user; the test decides, and one key undoes it).
- **Cost:** an edited or deleted statement changes the order only at the next call, which waits for new marks; until then "undo" is the
  way to be rid of its effect.

**Saved with the marks,** as `learned` in `local/tracking.json`: an order you took back, a statement in your words. Only the page writes
it and only the refresh writes `local/me/learned.json`, so neither can undo the other. It merges entry by entry between two
windows, and a window that does not know it never erases it, as with your own order. Both exports leave it out.

## 69. A public page with invented data, also on a phone (2026-12-23)

The README links to the page itself, so that somebody who never installs atlr sees it work. How to build and publish it:
[demo.md](demo.md). Tests: `test_demo_site.py`, `test_demo_browser.py`.

**The real page, not a copy** (`scripts/demo_site.py`, `demo/page/`)

- **Chose:** the files of `site/`, and 58 labs, 86 people and 41 programs written by hand as plain facts. The app's own code
  makes the data from them: the lists, the "worth it" verdicts with their reasons, getting there. Nothing in the files says what is under the line.
- **No comment is published** (`scripts/strip_comments.py`, a small scanner checked against two other parsers): comments are notes for
  whoever works on the code. The default smart filters and the short department names, which are
  written into the code, are replaced by the demo's own.
- Every name is invented and every address ends in `example.edu` or `example.org`. A click on one opens nothing and says why.
  Only the towns exist, so that "abroad · paid" and the miles are true.
- **The data say that it is the demo** (`DEMO` in `site/app.js`), so no server is ever asked, also when the page is opened from this
  machine. Status and You show the work of the local program, so they are not offered there.
- **Dates never run out:** they are written as days from the build, and the page moves them on by the days since. A star, a note, an own
  order stay in the visitor's browser; a first visit finds a few marks, or Starred, To do and the Email list would be empty.
- **One quiet note** says what atlr is, that all is invented, and where the source is: at the foot of the sidebar, over the list where the
  sidebar is folded.
- **One application is complete** (`demo/page/kits/`): its questions with their limits, what another application asks too, what is still
  needed. `getJson` reads the server's answers from the data there. "talks" and "copy –" are not shown where they lead nowhere.
- **The browser's back button** (`demo/page/back.js`) goes through the pages, the details, the filters and the search, and leaves the site only from
  the first page. The Mac app has no such button, so the page itself still keeps no history.
- **Rejected:** a recording or a page drawn for show (it would age, and it proves nothing); real public pages as data (the catalogue is
  private); a build that runs every day only to keep the dates right; a banner.
- **Cost:** a change of `site/index.html` that moves a line the demo hangs on stops its build. The page is not made smaller: 0.33 MB over the
  line, 0.2 s to the first list on a laptop, about 2 s on a phone with 9 Mbit/s and 5 s with 1.6.

**On a phone** (`demo/page/phone.css`, `demo/page/phone.js`; up to 1000px wide, or a phone on its side)

- **Chose:** one narrow column, laid over the page's own rows: name and number, what it is about, small facts. Two bars, four pages.
  A lab's name folds it open, the rest of the row opens the details, back leads to the same row at the same height.
- The bars and the filters press the page's own controls, so there is one set of rules. What a phone has no room for is left to a
  laptop: keys, columns, compare, notes, settings.
- **Only the demo has it.** The page the local server serves holds neither file; a test asks it for them.
- **Rejected:** a second page for phones (two lists that must agree); the wide table to push sideways; tinted bars and bold bands.
- **Cost:** `phone.css` names the page's classes, so a change of the rows can break it. The tests read the labs, turn "worth it" round and
  search at 360, 390 and 430px, and fail when anything is wider than the screen.

**Back from a to-do** (`backToTodo` in `site/app.js`; test: `test_back_to_todo_browser.py`)

- A follow-up on To do opens the Email list, a program its row on Opportunities, and Esc then stayed there.
- **Chose:** Esc, or a click on "esc closes", leads back to the to-do, with the cursor on it, as Esc on Coverage leads back to Settings (50).
  Only while the cursor is still on the row the to-do opened: once you moved on, Esc means what it means on that page.
- **Cost:** to stay on that page after reading the details, move the cursor first or press the page's number.

## 70. A grant for a trip that is not paid (2026-12-23)

A good event abroad is worth going to when a grant can pay for the trip. Until now an event far away whose page pays no
trip was under the line. The rule is
the server's (`src/atelier/trip_grants.py`,
[rating.md](rating.md#a-grant-for-a-trip-that-is-not-paid-srcateliertrip_grantspy)); this is what the page does with
it. Tests: `test_trip_grants.py`, `test_worth_grants.py`, `test_grants_browser.py`, `test_calendar_feed.py`.

**One reason, and what is left to pay right under it**

- "Worth it: about tides; a grant may pay up to $275 of the trip (apply by May 19)", and quiet under it "you pay the
  rest: at least $440 of the fee ($715 with lunch), and the trip". "Pays" only when nothing is open; else "may pay".
- A row says "trip grant" or "maybe a trip grant" straight after its title, in the same place in every row and never
  cut, only while "worth it" is on (64). "Trip", because many rows of this list are grants themselves. The length word
  and the other quiet words give way to it, as they do to a stage (50), and the title keeps 22 letters where the
  column is narrowest. How much stands in the details: the same sum on forty rows says nothing, and its twelve letters
  came out of the title. No column leaves for it (measured at 1280, 1440 and 1920, with and without the details).
- **Rejected:** "trip partly paid" in the getting-there column (the organizers pay nothing, and a grant is not won
  yet); the apply-by date in the row (a second date beside the program's own reads as the program's); the city after
  the title at every width (with a grant it left eight letters of some names, or cost the list "open", "length" and
  "link" at 1440).
- **A research conference comes back only when something else speaks for it.** The grant's page sends such conferences
  elsewhere, and the money there is for a talk. For one you would only attend no grant is named: "ask the grant
  office" about an answer that already stands on its page is a wasted walk. For a shift or a contest there the page
  says nothing, so the grant is named as a question for its office, and is no reason. Travel money of the
  conference's own is one.
- **It is never behind "no date announced".** A program with no date of its own stands under its grant's, "grant May
  19", in the group of that day; where that is not known either, in "Not announced" with the undated ones that are
  listed. Behind that line nobody would see that such a program is back. The day is
  the grant's: To do and Applications never take it for the program's, and it does not open what is for next year. A
  program that is closed names no grant, unless your application is in: most grants begin with the acceptance, so there it
  keeps a grant that has a day.

**One part in the details, "A grant for the trip", after "Getting there"**

- In this order: which grant and how much; by when, with the days left and where the day comes from ("10 days before
  it starts on Mar 28"); what is not certain; its conditions, quiet; what it asks for; the other grants, a line each
  ("Or: …") with the last day of each. Plain lines as in "Getting there", no box and no mark.
- **Rejected:** all grants in full (three times the same facts, for one trip); the grants as a page of their own (they
  matter beside an event); a draft or a prompt for the letter (applications are the user's own words, 12).

**To do has it by its own day**

- Once the program is yours (starred, started on, or given a date by you), "<program> · grant" stands on To do, with "apply, up to $275" as
  the next step; "Grant for <program>" in Due soon, "<program>: apply for <grant>" in the calendar. **The program
  comes first**, because it is what tells one of these rows from the next: with "Apply for <grant> · for …" first,
  three rows for one grant read the same at 1280. A name too long for the row loses its end, "grant" never does. The
  to-do has its own `x` and `d` (kept under "grant:<program id>"), and a tick on the program does not end it: most
  grants ask for the acceptance first. Enter opens the program at its grant, Esc comes back.
- **It is announced like any date of yours** (71): "Grant for <program>", "apply by Jan 9, up to $275", a week before, two days before and on the day, and it
  counts among the three at one moment. A click opens the program at its grant. The daily summary leaves grants out: they are only named for what you chose.
  **Rejected:** ending it when the program is submitted (that is when most grants begin).
- **While nobody knows when the event starts there is no date:** the row is under "No date" and says "apply 10 days
  before it starts". Nothing stands in the calendar. The details add "the grant itself closes May 19", and for a
  contest that has a last day of its own "Feb 1 or earlier, as it ends Feb 11".
- **Nor is there a date that no page gives.** A grant whose page names no day says "no date given", in the details, on
  To do and nowhere in the calendar, also when the start is known.
- **Rejected:** "the day before it starts" for such a grant (built so first: one row said "Jun 15" for a fund whose page
  names no day at all, and money cannot be asked for the evening before); the grant's own last day as a date, also as
  "by May 19 at the latest" (it was built so first: for an
  event in January it is months too late, and a calendar cannot say "or sooner"); one to-do for a grant however
  many programs it is for (each trip is an application of its own); the to-do for every program that is shown (a list
  of things nobody chose).

**A contest whose size nobody gives** (`[worth.places] contests`)

- It is shown for its place: "hackathon in Lima, size not said", with the grant that could help with the way there.
  The places are a list of their own, countries, "Europe" and cities by name. Empty hides them all, as before.
- **Not "abroad", as it was built first:** then 20 more were listed, most of them college hackathons in suburbs and in
  towns nobody asked for. A city by its own name is none of its suburbs. Elsewhere abroad a page has to say that
  students of any country may enter, and something has to be paid.
- **A contest by a high school is hidden,** and one that its list calls "women/non-binary focused" is for that group,
  whether or not the record names one.
- A well-known contest abroad whose page says that you pay the trip stays hidden, unless it is in one of those places:
  one program outside the interests came back so.
- **Its row says where it is,** because the place is the reason it is listed: "in Lima" under "getting there", where a
  board says only "in person". Beside the open details that column is gone, and the city follows the title and the
  grant, unless the title names it.
- **It needs time to get there:** one that starts in fewer than 21 days (`days_to_get_there`) is under the line, "too
  soon to get there". A sign-up that closes soon does not count: the event may be half a year away. One of the first
  list closed the next day in another part of the world and stood second in the sidebar. A day nobody states hides
  nothing. A big or well-known contest abroad stays listed as before, and names the grant too. One that is only for
  students of that country or college is hidden by the rule for every program.
- **Rejected:** showing them all (most are small and near, and nobody travels for them).

**What it changes, and its cost**

- **Measured** on the real data, read only: 9 programs come back by a grant, all about an interest, and no other
  verdict changes. 8 of the 84 contests of unknown size are shown for their place (28 when it was "abroad"), and one
  well-known contest with them. 6 of the 9 have no date of their own. A record states the first day in full for
  696 of 2,920 programs.
- **Cost:** a reason can take four lines in the narrow details. A grant whose day passes between two refreshes is
  shown until the next one. The words "may pay" stand on most rows, because pages say little about trips abroad; one
  answer of the grant's office, written into the file, turns them into "pays". Exams and classes in the same week are
  not looked at.

## 71. A deadline is never missed because of atlr (2026-12-23)

What reminds the user and when: [architecture.md](architecture.md#reminders). The choices that show:

- **Only what is yours has a notice of its own:** starred, applied to, or given a date by you, and the grant for a trip to one of them (70). **Rejected:** also
  what atlr recommends (280 notices in two weeks, 79 in one morning: nobody reads the one that matters among them). In two weeks of the real data it is now
  22, 8 of them the user's own.
- **The rest is one line a day:** "Closing this week, not on your list: A, B, C and 4 more", at 9:00, only when something in it is new; a click opens Opportunities.
  Settings › Reminders has every day, on Mondays, never. **Cost:** it names three.
- **At most three at one moment,** then "4 more due soon". What was missed waits for the morning, unless it is due within a day.
- **Nothing from 22:00 to 8:00,** but for what you typed in yourself and is due within 12 hours, and for what was missed and closes before the morning (the Mac
  was off all day, and it is 22:10): then a notice in the night is better than none. **Rejected:** saying it at once after a star given at 23:00: you have just
  seen its date, so it waits an hour.
- **Once too often rather than never.** When nobody can know whether a notice came (the Mac was off, or atlr closed and Notification Center empty), it is said
  again, "was due yesterday" too; of many at one moment those still open come first, then "1 more due soon, 4 were due". The date always stands in it, as
  macOS says a notice late after sleep: "Due in 2 days, Sun Jan 10".
- **atlr starts with the Mac,** in the menu bar, without a window; Settings › Reminders has the switch. **Rejected:** off by default (a closed app knows only
  what it knew, for 30 days).
- **One copy runs,** or everything is said twice: the installed one stays, as another may be an old build. **Rejected:** the first one always (then an old copy
  that macOS opened by itself keeps the new one out).
- **The last reminder leaves 3 hours** and says the time as it is here: "Due tomorrow, 2:00 AM". **Rejected:** always at 9:00 on the day named by the
  page (21 programs of 2,982 were over by then: 17:00 in Tokyo is 3:00 in New York). **Cost:** nothing comes on the day itself of a deadline before noon.
- **Two dates, both shown.** A date you set stays when a refresh finds the program's. To do goes by the earlier one still ahead and names the other in "next
  step"; Opportunities goes by the program's, and by yours once that is over; the details have both. **Rejected:** a second date column (empty on most rows).
- **What you gave a date is on To do** also without a star, since it is announced.
- **When nothing gets through, it is said** in one quiet line on Status and To do, with what to do, and in the app's menu. The same for files that could not
  be read. **Rejected:** a red banner: nothing is lost, and one of the two is a choice of the user's.
- **The calendar feed** has your own dates ("Prize: your date") and nothing that is done. Only what is yours rings, at 9:00; recommendations and what is submitted
  stand there silently.
