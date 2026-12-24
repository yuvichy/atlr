# Using atlr

atlr keeps two lists, the labs at your university and the programs you could apply to, both sorted by how close they are to your interests. Star a program and it goes on a to-do list with its deadline.

Everything can be clicked, but it's built for the keyboard. `1`, `2` and `3` open Research, To do and Opportunities, and `{` `}` switch between the tabs on a page. Arrows move the cursor, `Enter` opens what's under it, `Esc` backs out. `⌘K` jumps to any lab, person or program by name, `/` searches the page you're on, and `⌘Z` undoes. The line at the bottom has the main keys for the page you're on, and `?` lists all of them.

[Try the demo](https://yuvichy.github.io/atlr/): it runs in the browser, and everything here works in it except what is marked *Mac app*. The names there and in the screenshots are made up, so the links in it lead nowhere.

## Research

![Research page: labs grouped by field, with fit, undergrads and what they work on. One lab is open and shows its people.](images/guide/research.webp)

Labs are grouped by field, best fit first, with your starred ones on top. `Enter` on a name shows who's in the lab. `Enter` on the description opens the details: how to join, what they say about undergrads, recent papers. With the details open, `j` and `k` step through the list.

**Fit** runs from 5 (core to your interests) to 1 (off-topic). It's an AI's estimate from a person's pages and papers, and it says nothing about how good the lab is. The details explain each score, and `r` replaces it with your own.

**Undergrads** comes from the lab's website. *open* means they say they take undergrads, *has* and *had* mean some work or worked there, and *no* is a no. A dash means the site doesn't say, and blank means it hasn't been read.

To narrow things down, `f` picks a field and `a` filters by how they use AI. `g` switches between labs, people and both, and `b` drops the grouping for one long list. `e` saves a search as a filter that pushes matches up without hiding anything. When you're torn between labs, `⌘`-click them and press `v` to see them side by side.

`d` files a lab under "Not doing" at the bottom of the page. Press it again there to bring the lab back.

### Emailing a lab

Starring a lab puts its leaders on the Email list tab. `c` copies an address, and the details give you something specific to write about. You write and send the email yourself; atlr only keeps track. Press `s` once it's sent, again when they reply, and again when you have a meeting.

If a week passes without a reply, a follow-up lands on To do. You can change the wait for one person in their details, or for everyone in Settings.

### Reordering

`⌥⇧↑` and `⌥⇧↓` move a lab, or you can drag it. The sort menu has "forget my order" if you want the default back.

*Mac app:* atlr can also pick up on what you star and move, and use that to break ties between labs with the same fit. Turn it on under `[learn]` in `local/fit.toml`. What it has learned is listed on the You page, where you can edit or delete any of it.

## Opportunities

![Opportunities page: programs grouped by deadline, with days left, kind, how open they are to first-years and what the trip costs.](images/guide/opportunities.webp)

Fellowships, internships, grants, contests and events, sorted by deadline.

- **date** is the last day to apply, in your time zone. If you see something like 5:59 AM, the real deadline is midnight somewhere else, so send it the night before. A `~` means nobody has confirmed the date on the program's own page.
- **not announced** covers two cases: the date isn't out yet, or there isn't one because they take applications all year. The details say which.
- **open** is how likely they are to take a first-year, from 5 (yes) to 1 (no). A dash means the page isn't clear.
- **getting there** is how far away it is and who pays for the trip.

In a narrow window some columns drop out. The details always have everything.

The list can leave out what isn't worth your time by your own rules. The demo does; in the *Mac app* you switch it on under `[worth]` in `local/fit.toml`. What the rules leave out is folded into one line at the bottom, with the reason for each. `w` overrules a verdict, and "show" at the top lists it all.

The **Funded** tab has the programs that pay for something. *Mac app:* "trip grant" next to a name means one of the grants in your `local/grants.toml` could pay for part of a trip the program doesn't cover.

### Applying

`x` stars a program and puts it on To do. `⇧C` copies its application questions with space for your answers, ready to paste into a Google Doc. Press it twice to get every program in the list as a table.

Once you've started, press `s`. The program moves from To do to the Applications tab, and `s` again marks it submitted.

## To do

![To do page: tasks grouped by due date, with the next step and days left.](images/guide/todo.webp)

To do fills itself with starred programs that have a date, follow-ups, and applications that have a kit (below). If a starred program has no date, set a target date in its details and it will show up. `n` adds something of your own, with dates like "fri" or "in 3 days".

On this page `x` means done, not starred. Finished items stay under "Done" in case you hit it by accident.

**Applications** holds everything you've started. "Due soon" in the sidebar covers the next seven days across both tabs, so that's the one place to look when you're in a hurry.

A *kit* is a text file in `local/applications` with an application's questions, what's still missing and how to submit. `Enter` opens it, and `c` copies a section.

## Reminders and calendar

*Mac app.* You get a notification a week before, two days before and on the morning of the last day, for anything you've starred, started or given a date. A daily one lists other programs closing that week, which you can turn off in Settings. `⌃⌥Space` adds a to-do from any app.

For your calendar, the feed in Settings stays in sync with Apple Calendar. The Google option is a one-time import, so later changes won't show up there.

## Settings, You and Status

![Settings page: interest areas with their weights, appearance, lists and statuses.](images/guide/settings.webp)

**Settings** (`,`) has the look, the lists, the statuses and the calendar. In the *Mac app* it is also where you change your interest areas and how much each one counts; scores catch up at the next refresh.

![You page: what you want in your own words, what atlr has learned, and your files.](images/guide/you.webp)

**You** (`5`, *Mac app*) holds what atlr knows about you: your interests in your own words, your resume, and what it has learned from your stars.

![Status page: what needs attention, the last refresh and what failed.](images/guide/status.webp)

**Status** (`4`, *Mac app*) shows how fresh the data is. Once `atlr install` has [set it up](your-data.md), atlr refreshes every morning at 9. If a refresh fails, you keep yesterday's data, and Status says what went wrong.

## If something looks off

**A program is missing.** Look for it with `⌘K`. If atlr has it, the details say why it isn't in the list. If it doesn't, save the program's web page and drop the file onto Status (*Mac app*).

**A date looks wrong.** `l` opens the program's own page. Trust that over atlr.

**You dismissed something by accident.** `⌘Z`, or find it under "Not doing" at the bottom and press `d`.

**What leaves your computer?** Your stars and notes are kept in a file on your Mac. To build the lists, the app reads public web pages and looks up researchers by name. The AI parts send text to Claude through your own account: your interests, your ratings, files you've added, mail you've given it and, with `[learn]` on, what you starred and moved. [security.md](security.md#every-model-call) has the full list. The demo sends nothing.

## All keys

| Key | What it does | Where |
| --- | --- | --- |
| `1` `2` `3` · `,` | Research, To do, Opportunities · Settings | everywhere |
| `4` `5` | Status, You | Mac app |
| `{` `}` | previous, next tab | pages with tabs |
| `⌘↑` `⌘↓` | previous, next page | everywhere |
| `⌘K` | jump to a name | everywhere |
| `?` | all keys | everywhere |
| `↑` `↓` `←` `→` | move | everywhere |
| `Home` `End` · `PgUp` `PgDn` | first, last row · ten rows | lists |
| `Enter` | open | everywhere |
| `Esc` | back out | everywhere |
| `Tab` | next part of the window | everywhere |
| `⌘Z` `⇧⌘Z` | undo, redo | everywhere |
| `/` | search this page | Research, Opportunities |
| `⌘Enter` | in the search box: search by meaning (Mac app) · on a link: open it in the background | Research, Opportunities |
| `l` | open the row's web page | Research, Opportunities |
| `⌘C` | copy the name, the link or the selected rows | lists |
| `⇧↑` `⇧↓` | select rows | Research, Opportunities |
| `o` | sort by this column, again to reverse | Research, Opportunities |
| `x` | star · **done** on To do | lists |
| `d` | not doing, or bring it back | lists |
| `n` | note · on To do a new to-do · on Settings a new interest area (Mac app) | lists |
| `r` | your own fit, 1 to 5 | Research, Opportunities |
| `s` | next step of an email or an application | Research, Opportunities, Applications |
| `p` | only what you starred | Research, Opportunities |
| `j` `k` | next and previous row | details |
| `g` | labs, people, everything | Research |
| `b` | by field, or one list | Research |
| `f` · `a` | one field · how they use AI | Research |
| `e` · `]` `[` | new filter · next, previous filter | Research |
| `u` | what the undergrads words mean | Research |
| `v` | compare labs | Research |
| `⌥↓` `⌥↑` | next, previous heading | Research |
| `⌥⇧↑` `⌥⇧↓` | move a lab | Research |
| `c` | copy the address · copy the kit · mark a starred program done | Email list · To do · Opportunities |
| `w` | overrule "worth it" | Opportunities |
| `y` | only programs open to first-years (4 and 5) | Opportunities |
| `t` | show talks | Opportunities |
| `⇧C` | copy the questions, twice for the whole list | Opportunities |
| `f` | open the application form | To do, Applications, Opportunities |
| `h` | hide what is done | To do |
| `⌃⌥Space` | add a to-do from any app | Mac app |
