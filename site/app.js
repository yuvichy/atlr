// atlr UI: a keyboard-first spreadsheet over window.ATELIER_DATA.
//
// Security rules: data is only ever placed with textContent / createElement; hrefs are only
// set for http: and https: URLs parsed by new URL(); inbox: and every other scheme stay plain
// text; an email address is a button that copies it (DESIGN 62); links open with rel="noopener noreferrer". Saved state (statuses, notes,
// manual entries) is validated like untrusted input wherever it comes from (localStorage, an
// imported file or the local server) and kept in prototype-free maps.
//
// Keyboard model: the page has two zones. The header is a set of rows ([data-tb-row]) of
// controls (.tb): Left/Right move within a row, Up/Down between rows, Down from the last row
// returns to the table. The table is an ARIA grid with a roving tabindex: every row with
// data-nav is a row; its ".stop" elements are the cells you can act on. Up from the first row
// enters the header. Enter runs the focused stop's data-action.
"use strict";

(function () {
  const LINK_SCHEMES = ["https:", "http:"];
  const CONTROL_CHARS = /[\p{Cc}\p{Cf}]/gu;
  const CONTROL_CHARS_BUT_NEWLINE = /(?!\n)[\p{Cc}\p{Cf}]/gu;
  const V1_KEY = "atelier.status.v1";
  const V2_KEY = "atelier.status.v2";
  const DIRTY_KEY = "atelier.status.v2.dirty";
  const EXPORT_FORMAT = "atelier-status";
  const STATE_VERSION = 2;
  const API_STATE = "/api/state";
  const SAVE_DEBOUNCE_MS = 300;
  const LEVEL_BASE = ["interested", "emailed", "replied", "meeting"];
  const APP_BASE = ["planning", "applied", "interview", "decision"];
  // The built-in statuses followed by your own (state.statuses, synced by store.state's setter).
  const LEVELS = LEVEL_BASE.slice();
  const APPS = APP_BASE.slice();
  // Your own statuses: a short lower-case name, at most STATUS_MAX of each kind (statuses in
  // server.py: _STATUS_NAME, STATUS_MAX).
  const STATUS_KINDS = ["out", "app"];
  const STATUS_MAX = 6;
  const STATUS_RE = /^[a-z0-9][a-z0-9 '-]{0,23}$/;
  const KINDS = ["person", "position", "funding", "event", "other"];
  const BAD_KEYS = ["__proto__", "constructor", "prototype"];
  const V1_FLAGS = ["interested", "emailed", "replied", "notforme"];
  const PAGE_ROWS = 10;
  // rank.py: a person with no topical match scores 0.1 (excluded ones 0.05 and maybe), so
  // "matched" means a score above this floor.
  const NO_MATCH_SCORE = 0.1;
  const AI_FILTERS = [
    ["any-ai", "Any AI"],
    ["any", "Any"],
    ["builds", "Builds AI", "Builds"],
    ["studies", "Studies AI (safety, ethics, philosophy, HCI)", "Studies"],
    ["uses", "Uses AI in another field", "Uses"],
  ];
  const CURSOR_STYLES = ["tint", "outline", "strong-tint"];
  const UI_KEY = "atelier.ui.v1";
  const FOLLOW_DEFAULT = 7; // v8: follow-up due a week after "sent"
  const FOLLOW_CHOICES = [7, 10, 14, 21, 30, 0];
  const THEMES = ["auto", "light", "dark"];
  const THEME_LABELS = { auto: "follow the system", light: "light", dark: "dark" };
  const UNDO_LIMIT = 200;
  const MAX_IMPORT_BYTES = 2000000;
  const LIMITS = {
    id: 200,
    note: 5000,
    title: 300,
    url: 2000,
    items: 20000,
    manual: 500,
  };
  const TYPE_LABELS = {
    position: "position",
    funding: "funding",
    event: "event",
    lab: "person",
  };
  // v9: the specific type a program carries (opp_type, from the catalogue's [opp_types]; 608 of
  // 608 programs on 2026-12-20): the full words for the details, a short word (at most 12
  // characters) for the Opportunities "type" column. "other" and unknown types fall back to
  // position / funding / event.
  const OPP_TYPE_WORDS = {
    hackathon: ["hackathon", "hackathon"],
    competition: ["competition", "competition"],
    bootcamp: ["bootcamp", "training bootcamp"],
    course: ["course", "course"],
    first_year_program: ["first-year", "first-year program / flyout"],
    internship: ["internship", "internship"],
    research_program: ["research", "research program"],
    scholarship: ["scholarship", "scholarship"],
    fellowship: ["fellowship", "fellowship"],
    conference_travel: ["travel grant", "conference / travel grant"],
    grant: ["grant", "grant / funding"],
    credits_tools: ["credits", "credits / tools"],
  };
  function oppTypeWord(item, full) {
    if (item.manual) return clean(item.kind);
    const t = typeof item.opp_type === "string" ? clean(item.opp_type) : "";
    if (t && t !== "other")
      return own(OPP_TYPE_WORDS, t)
        ? OPP_TYPE_WORDS[t][full ? 1 : 0]
        : t.replace(/_/g, " ");
    return TYPE_LABELS[item.type] || clean(item.type);
  }
  // P15: what you do and what it is (kind.py): {verb: apply | attend | compete, noun} or null.
  // The list prints the verb in ink and the noun dim; copied text reads "apply · fellowship".
  const KIND_VERBS = ["apply", "attend", "compete"];
  function kindOf(item) {
    const k = item && !item.manual && isObj(item.kind) ? item.kind : null;
    if (!k || !KIND_VERBS.includes(k.verb)) return null;
    return { verb: k.verb, noun: typeof k.noun === "string" ? clean(k.noun) : "" };
  }
  function kindText(item) {
    const k = kindOf(item);
    return k ? k.verb + (k.noun ? " · " + k.noun : "") : oppTypeWord(item, true);
  }
  // One config per page (site/ds.js builds the sidebar entry, the panel and the band from it; the
  // footer hints, the toolbar controls and the renderer are read from it). A new page is one more
  // object here: docs/design/site-v6-DESIGN.md, "How to add a page".
  function settingsHints() {
    return [["↑↓ rows", 1], ["⏎ change", 1], ["n add area", 2], ["e edit", 3], ["d remove", 3], ["←→ regions", 2]];
  }
  // The Email list's own keys (the audit: it showed the generic table keys).
  const EMAIL_HINTS = () => [
    ["↑↓ rows", 1],
    ["c copy address", 1],
    ["s sent → replied", 1],
    ["⇧↑↓ choose", 2],
    [MOD + "C copy chosen", 2],
    [enterHint(), 3],
    ["←→ regions", 3],
    ["d not doing", 4],
    ["x unstar", 5],
  ];
  // P9 (DESIGN 41): the footer's one ⏎ entry says what Enter does on the cursor's cell.
  const ENTER_WORDS = {
    star: "star",
    link: "open page",
    "cov-open": "open page",
    panel: "details",
    level: "next status",
    app: "next stage",
    "apps-stage": "next stage",
    "apps-kit": "open the kit",
    done: "done",
    note: "note",
    jump: "go there",
    "learned-undo": "undo",
    "learned-again": "use it again",
    fans: "your starred people",
    "td-open": "open",
    "done-open": "open",
    "to-email": "open the Email list",
    docs: "copy for Docs",
    setting: "change",
    weight: "change",
  };
  function enterHint() {
    const cur = current();
    const st = cur ? cur.stop : null;
    const a = st ? st.dataset.action || "" : "";
    if (a === "none" || (a === "cov-open" && !rowLink(cur.row, st))) return ""; // Enter has nothing to do there
    if (a === "rs-people") return "⏎ show them";
    if (a === "lab-open" || a === "lab-toggle")
      return "⏎ " + (cur.row.getAttribute("aria-expanded") === "true" ? "hide" : "show") + " people";
    if (/^fold|^rs-|^nd-fold$|^done-more$/.test(a)) {
      const shown =
        st.getAttribute("aria-expanded") === "true" ||
        /^\s*▾/.test(st.textContent) ||
        (a === "rs-head" && cur.row.getAttribute("aria-expanded") === "true");
      return "⏎ " + (shown ? "fold" : "list");
    }
    return "⏎ " + (own(ENTER_WORDS, a) ? ENTER_WORDS[a] : "details");
  }
  // DESIGN 66: only while the cursor is on a row that has somewhere to go
  function moveHint() {
    const cur = current();
    const place = cur && onResearch() ? RS.standing(ui.tab, cur.row) : null;
    return place && place.list.free && place.list.ids.length > 1 ? (IS_MAC ? "⌥⇧" : "Alt+Shift+") + "↑↓ move" : "";
  }
  // Coverage lists sources, not people or programs: no star, no not doing (S0).
  const COVERAGE_HINTS = () => [
    ["↑↓ rows", 1],
    ["←→ cells · regions", 3],
    [enterHint(), 1],
    [BG_HINT, 2],
    [MOD + "C copy", 5],
  ];
  const GRID_HINTS = () => [
    ["↑↓ rows", 1],
    ["←→ cells · regions", 3],
    ...(ui.tab === "people"
      ? [
          ...(RESEARCH ? [] : [["g labs first", 5]]),
          ["a AI · f field", 4],
        ]
      : []),
    ...(RESEARCH && (ui.tab === "people" || ui.tab === "starred")
      ? [
          ["g see", 2],
          ["b " + listWord(flipTo()), 1],
          [moveHint(), 1],
          [(IS_MAC ? "⌥" : "Alt+") + "↓ next heading", 5],
        ]
      : []),
    ...(ui.tab === "people" || ui.tab === "starred"
      ? [["e smart filters", 5]]
      : []),
    [enterHint(), 1],
    ["⇧↑↓ choose", 6],
    ["x star", 1],
    ["d not doing", 2],
    [BG_HINT, 2],
    ...(ui.tab === "deadlines"
      ? [
          ["c done", 4],
          ["f form", 6],
          ["s stage", 7],
        ]
      : [["s status", 7]]),
    // New keeps its own order (most relevant first): o says it does nothing there
    ...(ui.tab === "new" ? [] : [["o sort", 5]]),
    ...(ui.tab === "starred"
      ? []
      : [
          ui.tab === "deadlines"
            ? ["p see starred", 3]
            : [RESEARCH ? "p see starred" : "p starred first", 7],
        ]),
    ["/ search", 4],
    [MOD + "C copy", 5],
    [MOD + "Z undo", 6],
  ];
  // v17 (DESIGN.md 17): six destinations in the sidebar. Starred and Email list are tabs of
  // People, Applications a tab of To do (`parent`); each tab keeps its own id, panel and
  // #fragment, so old links and the Mac menu still land. v18: Done is the To do page's last
  // section, not a tab; #done lands on it. The number keys follow the
  // sidebar's visual order (1 People · 2 To do · 3 Opportunities · 4 Status · 5 You), and
  // Settings is ",".
  const PAGES = [
    {
      id: "people",
      icon: "people",
      tabLabel: "All",
      label: "Research", // D014: labs and people in one place; #people still opens it
      slug: "research",
      search: true,
      lists: true,
      fit: true,
      render: (focus) => renderPeople("people", focus),
      hints: GRID_HINTS,
      band: () => peopleBand(),
      // Research says its numbers once, on the tab row ("labs 190  people 2,303")
      count: () =>
        RESEARCH
          ? ""
          : fmtN(
              faculty.length +
                manualItems().filter((m) => m.kind === "person").length,
            ),
    },
    {
      id: "starred",
      parent: "people",
      label: "Starred",
      search: true,
      lists: true,
      fit: true,
      render: (focus) => renderPeople("starred", focus),
      hints: GRID_HINTS,
      band: () => peopleBand(),
      // the rows the tab lists: two starred leaders of one lab are one
      count: () =>
        String(
          RESEARCH
            ? RS.counts("starred").starred
            : faculty.filter((i) => isStarred(i) && !isGrey(i)).length,
        ),
    },
    {
      id: "email",
      parent: "people",
      label: "Email list",
      search: true,
      lists: false,
      render: (focus) => renderEmail(focus),
      hints: EMAIL_HINTS,
      band: () => emailBand(),
      count: () => String(faculty.filter((i) => isStarred(i) && !isGrey(i)).length || ""),
    },
    {
      id: "todo",
      icon: "todo",
      label: "To do",
      search: false,
      lists: false,
      render: (focus) => renderTodo(focus),
      hints: () => todoHints(),
      band: () => todoBand(),
      count: () => String(todoOpenCount() || ""),
    },
    {
      id: "applications",
      label: "Applications",
      parent: "todo",
      search: false,
      lists: false,
      render: (focus) => renderApps(focus),
      hints: () => [
        ["↑↓ rows", 1],
        [enterHint(), 1],
        ["s stage", 1],
        ["d not applying", 2],
        ["f form", 2],
        ["←→ cells", 2],
      ],
      band: () => appsBand(),
      count: () =>
        String(appsEntries().filter((e) => e.group === "progress").length || ""),
    },
    {
      id: "done",
      label: "Done",
      // v18: a section at the foot of To do, no longer a tab; #done lands there (showTab)
      sidebar: false,
      search: false,
      lists: false,
      render: () => {},
      hints: () => [],
      band: () => [],
      count: () => "",
    },
    {
      id: "deadlines",
      icon: "compass",
      label: "Opportunities",
      search: true,
      lists: true,
      fit: true,
      talks: true,
      render: (focus) => renderDeadlines(focus),
      hints: GRID_HINTS,
      band: () => deadlinesBand(),
      count: () => "",
    },
    // v19: a tab of Opportunities, not a page of its own: the same table and keys, listing what
    // pays for travel, a stipend, housing or credits, regardless of fit (showTab sets ui.funded)
    {
      id: "funded",
      parent: "deadlines",
      label: "Funded",
      search: true,
      lists: false,
      render: () => {},
      hints: GRID_HINTS,
      band: () => deadlinesBand(),
      count: () => String(fundedCount() || ""),
    },
    {
      id: "status",
      icon: "pulse",
      label: "Status",
      search: false,
      lists: false,
      sepBefore: true,
      render: (focus) => renderStatus(focus),
      hints: () => statusHints(),
      band: () => statusBand(),
      count: () => {
        // P11: only what needs you now; old saved items wait at the end of the page
        const needs =
          statusData.data && statusData.data.state === "ok"
            ? statusNeeds().now.length
            : 0;
        // v18 QA: "to check", not "to do": it sat right under To do and read as its count
        return needs ? needs + " to check" : "";
      },
    },
    {
      id: "you",
      icon: "you",
      label: "You",
      search: false,
      lists: false,
      render: (focus) => renderYou(focus),
      hints: () => youHints(),
      band: () => youBand(),
      count: () => "",
    },
    {
      id: "settings",
      icon: "settings",
      numKey: ",", // the standard Preferences key (⌘, in the Mac app)
      label: "Settings",
      search: false,
      lists: false,
      render: (focus) => renderSettings(focus),
      hints: () => settingsHints(),
      band: () => [
        el(
          "span",
          "lead",
          "Changes save as you make them · interest areas re-rate on the next refresh",
        ),
        el("span", "lens-topics", ""),
      ],
      count: () => "",
    },
    // reachable by ⌘K, the hash and the filters, but not in the sidebar
    {
      id: "new",
      label: "New",
      sidebar: false,
      search: true,
      lists: false,
      render: (focus) => renderNew(focus),
      hints: GRID_HINTS,
      band: () => peopleBand(),
      count: () => fmtN(newItems().length),
    },
    {
      id: "coverage",
      label: "Coverage",
      sidebar: false,
      // DESIGN 50: one home, Settings › Data (the ? sheet's, and where Enter opens it from);
      // it stood in Status, so Esc went to a page you never visited
      stand: "settings", // its sidebar stand-in (sideTab)
      countId: "issues",
      search: false,
      lists: false,
      render: (focus) => renderCoverage(focus),
      hints: COVERAGE_HINTS,
      band: () => coverageBand(),
      count: () => "",
    },
  ];
  // What the public demo page (docs/demo.md) says of itself in its data: no local program stands behind it,
  // wherever it is opened, so nothing is asked of one and the two pages that show its work are not offered.
  const DEMO = Boolean(window.ATELIER_DATA && window.ATELIER_DATA.demo);
  if (DEMO) for (const p of PAGES) if (p.id === "status" || p.id === "you") p.sidebar = p.jump = false;
  // the number keys follow the sidebar order; tabs and hidden pages have none
  let digit = 0;
  for (const p of PAGES)
    p.key = p.sidebar === false || p.parent ? "" : p.numKey || String(++digit);
  const TABS = PAGES.map((p) => p.id);
  const pageOf = (id) => PAGES.find((p) => p.id === id);
  // What a page is called in the address ("#research"), and the page an address names.
  const slugOf = (id) => (pageOf(id) && pageOf(id).slug) || id;
  const tabOfSlug = (name) => {
    const p = PAGES.find((x) => x.id === name || x.slug === name);
    return p && p.jump !== false ? p.id : null;
  };
  // The sidebar destination a page belongs to (a tab's parent, else itself), and the tabs of
  // that destination in order (just the page itself when it has none).
  const familyOf = (id) => pageOf(id).parent || id;
  const familyTabs = (id) =>
    PAGES.filter((p) => p.id === familyOf(id) || p.parent === familyOf(id));
  // The page a key opens ("1" to "5" and ","), or null.
  const pageForKey = (key) => {
    const p = key ? PAGES.find((x) => x.key === key) : null;
    return p ? p.id : null;
  };
  // The sidebar entry of the page you are on. New and Coverage have none (their entry is hidden),
  // so the sidebar's first page stands in: focus on a hidden button goes nowhere, and Tab, Esc
  // and ← from the table were stuck there (P9 QA).
  // Coverage stands in Settings, its one home (Settings › Data; DESIGN 50: it stood in Status,
  // while the ? sheet filed it under Settings).
  const sideTab = () => {
    const own = $("tab-" + familyOf(ui.tab));
    if (own && own.getClientRects().length) return own;
    const stand = pageOf(ui.tab).stand && $("tab-" + pageOf(ui.tab).stand);
    if (stand && stand.getClientRects().length) return stand;
    return (
      Array.from(document.querySelectorAll("#tabs [id^='tab-']")).find(
        (b) => b.getClientRects().length,
      ) || own
    );
  };
  window.AtlrDS.mountShell(
    PAGES,
    document.getElementById("tabs"),
    document.getElementById("views"),
  );
  const DEFAULT_COL = {
    people: "name",
    starred: "name",
    todo: "title",
    done: "title",
    applications: "title",
    email: "name",
    settings: "value",
    deadlines: "program",
    status: "row",
    new: "title",
    coverage: "unit",
    you: "row",
  };

  const data = window.ATELIER_DATA;
  const RS = window.AtlrResearch;
  // Labs are records in this data: the Research page (research.js) draws All and Starred. Data
  // written before that keeps the older People table until the next build (DESIGN 53).
  const RESEARCH = RS.ready(data);
  const LABS = RESEARCH ? data.labs : [];
  const $ = (id) => document.getElementById(id);

  // ---- small DOM helpers (text only) ----------------------------------------------------

  function clean(value) {
    return value == null ? "" : String(value).replace(CONTROL_CHARS, "");
  }

  function cleanNote(value) {
    return value == null
      ? ""
      : String(value)
          .replace(/\r\n?/g, "\n")
          .replace(CONTROL_CHARS_BUT_NEWLINE, "");
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = clean(text);
    return node;
  }

  function isUchicago(host) {
    return host === "uchicago.edu" || host.endsWith(".uchicago.edu");
  }

  function safeUrl(url) {
    const raw = clean(url).trim();
    if (!raw || raw.toLowerCase().startsWith("inbox:")) return null;
    let parsed;
    try {
      parsed = new URL(raw);
    } catch (e) {
      return null;
    }
    if (!LINK_SCHEMES.includes(parsed.protocol)) return null;
    // Match the server (Python urlsplit): http(s) needs a host. The browser parser accepts
    // "https:example.com"; the server refuses it, which would make every save fail.
    return raw.includes("//") && parsed.host ? parsed : null;
  }

  // The address in a saved entry whose link is a mail link (the server accepts those, as long as
  // they have one): it is shown and copied, never opened. "" when there is none. Decoded when it
  // can be, raw when the escape is broken (decodeURIComponent throws on "a%E0@x.edu", and a throw
  // here would stop every render).
  function addressIn(url) {
    let parsed;
    try {
      parsed = new URL(clean(url).trim());
    } catch (e) {
      return "";
    }
    if (parsed.protocol !== "mailto:") return "";
    try {
      return decodeURIComponent(parsed.pathname);
    } catch (e) {
      return parsed.pathname;
    }
  }

  // A link for a safe URL, plain text otherwise. Non-uchicago web links show their domain.
  // The details panel's shared parts (site/ds.js, DESIGN 51): every page's panel is built of these.
  const { dotted, tailed, facts, fact, keyAct } = window.AtlrDS;

  function link(url, label) {
    const text = clean(label || url);
    const parsed = safeUrl(url);
    if (!parsed && addressIn(url)) return addressNode(addressIn(url));
    if (!parsed) return el("span", "nolink", text);
    const wrap = el("span", "link");
    const a = el("a", null, text);
    a.href = parsed.href;
    a.rel = "noopener noreferrer";
    a.target = "_blank";
    a.tabIndex = -1; // the grid's roving tabindex owns keyboard focus
    wrap.appendChild(a);
    if (!isUchicago(parsed.hostname)) {
      wrap.appendChild(el("span", "domain", " (" + parsed.hostname + ")"));
    }
    return wrap;
  }

  function sourceLabel(url) {
    const parsed = safeUrl(url);
    const host = parsed ? parsed.hostname : "";
    return host === "openalex.org" || host.endsWith(".openalex.org")
      ? "OpenAlex page"
      : "Source page";
  }

  function isObj(v) {
    return v !== null && typeof v === "object" && !Array.isArray(v);
  }

  function own(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  }

  // ---- dates -----------------------------------------------------------------------------

  function parseDay(iso) {
    if (!iso) return null;
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso));
    return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : null;
  }

  // One formatter each: toLocaleDateString builds a new Intl formatter on every call, which
  // was the biggest single cost of a table rebuild.
  const FMT_FULL = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
  const FMT_SHORT = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
  });

  const MONTH_YEAR = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric" });

  function fmt(d) {
    return FMT_FULL.format(d);
  }

  function fmtShort(d) {
    return FMT_SHORT.format(d);
  }

  // "Deadline passed" and "9d ago" are judged by the viewer's clock (the moment the page is
  // opened), not by the date the data was generated. Tests pin the browser clock instead.
  // DESIGN 53: a page left open reads the clock again when a day begins or a deadline passes.
  const TODO = window.AtlrTodo; // todo.js: typed dates, a kit's questions, overlaps
  const STARRED = window.AtlrStarred; // starred.js: the Starred section and "see starred"
  const ORDER = window.AtlrOrder; // order.js: your own order of the labs and headings on Research
  const LEARNED = window.AtlrLearned; // learned.js: the order learned from your marks
  const WHEN = window.AtlrWhen; // when.js: the one place for the words and the red of a date
  let now;
  let today;
  function readClock() {
    now = new Date();
    today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  }
  readClock();

  function daysFrom(d) {
    return Math.round((d - today) / 86400000);
  }

  // The exact instant a deadline closes when its page states the time and zone
  // (assessment.deadline_at, ISO-8601 with an offset: "2027-01-10T23:59:00-12:00" is 11:59 PM
  // AoE), else null. Shown and counted in the viewer's own time zone: AoE 11:59 PM is the next
  // morning in Chicago or New York. Placeholders and your own entries never have one.
  // Your application kit's own "Due:" line times its program too (effective due): the earlier
  // of the two, so Opportunities and To do always agree (kitInstant).
  const INSTANT_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/;
  function pageInstant(item) {
    if (!item || item.manual || item.deadline_kind === "placeholder") return null;
    const a = isObj(item.assessment) ? item.assessment : null;
    const at = a && typeof a.deadline_at === "string" ? a.deadline_at : "";
    if (!INSTANT_RE.test(at)) return null;
    const d = new Date(at);
    return isNaN(d) ? null : d;
  }
  function dueInstant(item) {
    const page = pageInstant(item);
    const kit = kitInstant(item);
    return page && kit ? (kit < page ? kit : page) : page || kit;
  }
  // Whether the instant shown is your kit's (an assumed time), not the page's.
  function dueFromKit(item) {
    const kit = kitInstant(item);
    const page = pageInstant(item);
    return Boolean(kit) && (!page || kit < page);
  }

  // "6:59 AM" (Intl puts a narrow no-break space before AM; the page uses a plain one).
  const FMT_HM = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit" });
  const FMT_HM_ZONE = new Intl.DateTimeFormat("en-US", {
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });
  function dayOf(d) {
    return new Date(d.getFullYear(), d.getMonth(), d.getDate());
  }
  const hm = (d) => FMT_HM.format(d).replace(/\u202f/g, " ");
  const hmZone = (d) => FMT_HM_ZONE.format(d).replace(/\u202f/g, " ");

  // P12 (DESIGN.md 44): one date form in every table cell, Opportunities' own: "Dec 26", then
  // ", 10:00 PM" when the hour is known (in your zone, so no zone is named), the year only when
  // the day is not within the coming twelve months, never a weekday. Panels keep the long form.
  function cellDate(at, exact) {
    // Re-QA (DESIGN 50): a date that needs its year leaves its hour to the panel: "Nov 29,
    // 2027, 6:59 AM" was cut in the 148px date column; the hour of a deadline a year out is
    // not what the list is read for (when.js, dateWords)
    return WHEN.dateWords(at, exact, now);
  }

  function localDay(iso) {
    const d = new Date(iso);
    return isNaN(d)
      ? null
      : new Date(d.getFullYear(), d.getMonth(), d.getDate());
  }

  function ago(iso) {
    const d = localDay(iso);
    if (!d) return "";
    const n = -daysFrom(d);
    return n <= 0 ? "today" : n + "d ago";
  }

  // What the date cell says, and its style. Placeholder and unconfirmed win over every type,
  // events included: a fake or unverified date must never look like a real one. Placeholders
  // are never overdue.
  function dateInfo(item) {
    const at = dueInstant(item);
    const d = at ? dayOf(at) : parseDay(item.deadline);
    const kind = item.deadline_kind;
    if (kind === "placeholder") {
      return {
        cls: "kind-placeholder",
        label: "Suggested date (not a real deadline)",
        date: d,
      };
    }
    if (kind === "unconfirmed") {
      return {
        cls: "kind-unconfirmed",
        label: "Deadline unconfirmed",
        date: d,
      };
    }
    if (item.type === "event") {
      return { cls: "kind-event", label: "Event date", date: d };
    }
    // a listing with no date of its own whose kit states one (kitInstant) is due then (P12)
    if ((kind === "real" || at) && d) {
      const overdue = d < today;
      return {
        cls: "kind-real" + (overdue ? " overdue" : ""),
        label: overdue ? "Deadline passed" : "Deadline",
        date: d,
      };
    }
    return { cls: "kind-none", label: "No deadline", date: null };
  }

  // ---- saved state: validation -----------------------------------------------------------
  //
  // State v2: { version: 2, items: { <id>: Record }, manual: [Manual] }
  //   Record: { level: "" | interested | emailed | replied,
  //             app: "" | planning | applied | interview | decision,
  //             nfm: bool, nfm_at: ISO | null, note: string,
  //             dates: { <level or app name>: ISO },
  //             follow: "" | "off" | "YYYY-MM-DD",
  //             star: bool, star_at: ISO | null,
  //             worth: "show" | "hide", worth_at: ISO,   (a verdict you turned round, worth.js)
  //             series: the id of the event this date belongs to (src/atelier/series.py),
  //             mine_fit: 1..5, mine_why: string, mine_at: ISO }   (every key optional; star_at
  //             and nfm_at are the last toggle time, kept when switched off; mine_fit is your own
  //             rating of the row on the fit's 1 to 5 scale, which beats the AI's; mine_at stays
  //             when it is cleared. A rating saved before v9, mine: 0..3, loads as mine_fit
  //             1, 2, 4 or 5 and is saved back as mine_fit.)
  //   follow is the person's own follow-up setting (a day to be reminded, or "off"); absent
  //   means "use the default". Records written before it existed load unchanged.
  //   Unknown record fields are dropped (so a newer build's field never makes the state
  //   unreadable); unknown top-level, file or entry fields are still refused.
  //   Manual: { id: "manual:...", title, kind: person|position|funding|event|other,
  //             url, added: ISO }
  //   lenses (optional): [{ id, name, topics: [lower-case text] }], the page's lenses; absent
  //   means "the defaults". They live in the state so they reach the local server and survive
  //   a browser reset.
  //   order (optional): your own order of the labs and headings on Research (order.js, DESIGN 66).
  //   learned (optional): what you say about what was learned from your marks (learned.js, DESIGN 68).
  // Everything is checked and copied into prototype-free objects; any problem throws an Error
  // that says what is wrong, and nothing is half-applied.

  // Dates are checked numerically so the page accepts exactly what the local server's
  // Python date/datetime parsing accepts (year 1+, real days, hour <= 23, offset < 24h).
  const ISO_RE =
    /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,6})?)?(Z|[+-](\d{2}):?(\d{2}))?)?$/;
  const RECORD_KEYS = [
    "level",
    "app",
    "nfm",
    "nfm_at",
    "note",
    "dates",
    "follow",
    "star",
    "star_at",
    "done",
    "done_at",
    "due",
    "moved_from",
    "same",
    "mine_fit",
    "mine_why",
    "mine_at",
  ];
  const MAX_MOVED = 16;
  const MINE_WHY_MAX = 200; // LIMITS["mine_why"] in server.py
  // a rating saved before v9 (mine: 0 to 3, from "not a fit" to "strong") on the 1 to 5 scale
  const LEGACY_MINE_FIT = [1, 2, 4, 5];
  const DAY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
  const MANUAL_KEYS = ["id", "title", "kind", "url", "added"];

  function checkKey(key, what) {
    if (typeof key !== "string" || !key || key.length > LIMITS.id) {
      throw new Error("bad " + what);
    }
    if (BAD_KEYS.includes(key))
      throw new Error("forbidden key " + JSON.stringify(key));
  }

  function checkStr(v, max, what) {
    if (typeof v !== "string") throw new Error(what + " is not text");
    if (v.length > max) throw new Error(what + " is too long");
    return v;
  }

  function realDay(y, m, d) {
    if (y < 1 || m < 1 || m > 12 || d < 1) return false;
    const leap = (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
    const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    return d <= days[m - 1];
  }

  function checkIso(v, what) {
    const m = typeof v === "string" ? ISO_RE.exec(v) : null;
    const n = (i) => (m[i] == null ? 0 : Number(m[i]));
    if (
      !m ||
      !realDay(n(1), n(2), n(3)) ||
      n(4) > 23 ||
      n(5) > 59 ||
      n(6) > 59 ||
      n(8) > 23 ||
      n(9) > 59
    ) {
      throw new Error(what + " is not a date");
    }
    return v;
  }

  // A calendar day "YYYY-MM-DD" that exists (no 2027-02-30, no year 0000).
  function checkDay(v, what) {
    const m = typeof v === "string" ? DAY_RE.exec(v) : null;
    if (!m || !realDay(Number(m[1]), Number(m[2]), Number(m[3])))
      throw new Error(what + " is not a day");
    return v;
  }

  function onlyKeys(obj, allowed, what) {
    for (const k of Object.keys(obj)) {
      if (!allowed.includes(k))
        throw new Error("unknown field " + JSON.stringify(k) + " in " + what);
    }
  }

  function validateRecord(raw, id, levels, apps) {
    if (!isObj(raw)) throw new Error("record for " + id + " is not an object");
    // Unknown fields (from a newer build) are dropped, never fatal; forbidden keys still are.
    for (const k of Object.keys(raw)) {
      if (BAD_KEYS.includes(k))
        throw new Error("forbidden key " + JSON.stringify(k));
    }
    const rec = emptyRecord();
    if (own(raw, "level")) {
      if (raw.level !== "" && !levels.includes(raw.level))
        throw new Error("unknown status");
      rec.level = raw.level;
    }
    if (own(raw, "app")) {
      if (raw.app !== "" && !apps.includes(raw.app))
        throw new Error("unknown application status");
      rec.app = raw.app;
    }
    if (own(raw, "nfm")) {
      if (typeof raw.nfm !== "boolean")
        throw new Error("not-for-me is not true/false");
      rec.nfm = raw.nfm;
    }
    if (own(raw, "nfm_at") && raw.nfm_at !== null)
      rec.nfm_at = checkIso(raw.nfm_at, "date");
    if (own(raw, "note"))
      rec.note = cleanNote(checkStr(raw.note, LIMITS.note, "note"));
    if (own(raw, "dates")) {
      if (!isObj(raw.dates)) throw new Error("dates are not an object");
      for (const k of Object.keys(raw.dates)) {
        if (!levels.includes(k) && !apps.includes(k))
          throw new Error("unknown date " + JSON.stringify(k));
        rec.dates[k] = checkIso(raw.dates[k], "date");
      }
    }
    if (own(raw, "star")) {
      if (typeof raw.star !== "boolean")
        throw new Error("star is not true/false");
      rec.star = raw.star;
    }
    if (own(raw, "star_at") && raw.star_at !== null)
      rec.star_at = checkIso(raw.star_at, "date");
    if (own(raw, "follow") && raw.follow !== "") {
      rec.follow =
        raw.follow === "off" ? "off" : checkDay(raw.follow, "follow-up");
    }
    if (own(raw, "done")) {
      if (typeof raw.done !== "boolean")
        throw new Error("done is not true/false");
      rec.done = raw.done;
    }
    if (own(raw, "done_at") && raw.done_at !== null)
      rec.done_at = checkIso(raw.done_at, "date");
    if (own(raw, "due") && raw.due !== "")
      rec.due = checkDay(raw.due, "target date");
    if (own(raw, "mine_fit") && raw.mine_fit !== null) {
      if (
        !Number.isInteger(raw.mine_fit) ||
        raw.mine_fit < 1 ||
        raw.mine_fit > 5
      )
        throw new Error("your rating is not 1 to 5");
      rec.mine_fit = raw.mine_fit;
    } else if (own(raw, "mine") && raw.mine !== null) {
      if (!Number.isInteger(raw.mine) || raw.mine < 0 || raw.mine > 3)
        throw new Error("your rating is not 0 to 3");
      rec.mine_fit = LEGACY_MINE_FIT[raw.mine];
    }
    if (own(raw, "mine_why"))
      rec.mine_why = checkStr(raw.mine_why, MINE_WHY_MAX, "rating reason");
    if (own(raw, "mine_at") && raw.mine_at !== null)
      rec.mine_at = checkIso(raw.mine_at, "date");
    if (own(raw, "worth")) {
      if (!["", "show", "hide"].includes(raw.worth)) throw new Error("worth is not show or hide");
      rec.worth = raw.worth;
    }
    if (own(raw, "worth_at") && raw.worth_at !== null)
      rec.worth_at = checkIso(raw.worth_at, "date");
    if (own(raw, "series") && raw.series !== "") {
      if (!/^[0-9a-f]{16}$/.test(raw.series)) throw new Error("series is not an event's id");
      rec.series = raw.series;
    }
    if (own(raw, "moved_from")) {
      // the ids this record was moved from when duplicates were merged (so it can move back)
      if (!Array.isArray(raw.moved_from) || raw.moved_from.length > MAX_MOVED)
        throw new Error("moved_from is not a short list");
      for (const o of raw.moved_from) {
        checkKey(o, "moved_from id");
        if (!rec.moved_from.includes(o)) rec.moved_from.push(o);
      }
    }
    if (own(raw, "same")) {
      // Re-QA (DESIGN 50): the rows you said are one person (People's =; the dedupe reads it)
      if (!Array.isArray(raw.same) || raw.same.length > MAX_MOVED)
        throw new Error("same is not a short list");
      for (const o of raw.same) {
        checkKey(o, "same id");
        if (!rec.same.includes(o)) rec.same.push(o);
      }
    }
    return rec;
  }

  // An entry link the page would not open (javascript:, inbox:, not a URL) is dropped, so
  // an imported file never leaves a state the server refuses (server.py _entry_url).
  function entryUrl(url) {
    return url && (safeUrl(url) || addressIn(url)) ? url : "";
  }

  function validateManual(raw) {
    if (!isObj(raw)) throw new Error("entry is not an object");
    onlyKeys(raw, MANUAL_KEYS, "entry");
    checkKey(raw.id, "entry id");
    if (!raw.id.startsWith("manual:"))
      throw new Error("entry id must start with manual:");
    const title = clean(
      checkStr(raw.title, LIMITS.title, "entry title"),
    ).trim();
    if (!title) throw new Error("entry has no title");
    if (!KINDS.includes(raw.kind)) throw new Error("unknown entry kind");
    return {
      id: raw.id,
      title,
      kind: raw.kind,
      url: entryUrl(
        clean(
          checkStr(own(raw, "url") ? raw.url : "", LIMITS.url, "entry url"),
        ).trim(),
      ),
      added: checkIso(raw.added, "entry date"),
    };
  }

  // {out: [...], app: [...]} (either may be absent): your own statuses, after the built-in ones.
  function validateStatuses(raw) {
    if (!isObj(raw)) throw new Error("statuses must be an object");
    onlyKeys(raw, STATUS_KINDS, "statuses");
    const seen = new Set(LEVEL_BASE.concat(APP_BASE, BAD_KEYS));
    const out = { out: [], app: [] };
    for (const kind of STATUS_KINDS) {
      const names = own(raw, kind) ? raw[kind] : [];
      if (!Array.isArray(names) || names.length > STATUS_MAX)
        throw new Error("at most " + STATUS_MAX + " extra " + kind + " statuses");
      for (const n of names) {
        if (typeof n !== "string" || !STATUS_RE.test(n))
          throw new Error("a status is 1 to 24 characters: a-z, 0-9, spaces, - and '");
        if (seen.has(n)) throw new Error("status " + JSON.stringify(n) + " is already taken");
        seen.add(n);
        out[kind].push(n);
      }
    }
    return out;
  }

  // A damaged order of the labs, or what you said about the learned one, is left out alone: a sort must
  // never hide the stars and notes.
  function orderOrNone(raw, of = ORDER) {
    try {
      return of.check(raw, checkKey, checkIso);
    } catch {
      return null;
    }
  }

  function validateState(raw) {
    if (!isObj(raw)) throw new Error("state must be an object");
    if (raw.version !== STATE_VERSION)
      throw new Error("not version " + STATE_VERSION);
    const items = own(raw, "items") ? raw.items : {};
    const manual = own(raw, "manual") ? raw.manual : [];
    if (!isObj(items)) throw new Error("items must be an object");
    if (!Array.isArray(manual))
      throw new Error("manual entries must be a list");
    const ids = Object.keys(items);
    if (ids.length > LIMITS.items) throw new Error("too many items");
    if (manual.length > LIMITS.manual) throw new Error("too many entries");
    const out = {
      items: Object.create(null),
      manual: [],
      lenses: own(raw, "lenses") ? validateLenses(raw.lenses) : null,
      fit: own(raw, "fit") ? validateFit(raw.fit) : null,
      stories: own(raw, "stories") ? validateStories(raw.stories) : [],
      statuses: own(raw, "statuses")
        ? validateStatuses(raw.statuses)
        : { out: [], app: [] },
      order: own(raw, "order") ? orderOrNone(raw.order) : null,
      learned: own(raw, "learned") ? orderOrNone(raw.learned, LEARNED) : null,
    };
    const levels = LEVEL_BASE.concat(out.statuses.out);
    const apps = APP_BASE.concat(out.statuses.app);
    for (const id of ids) {
      checkKey(id, "item id");
      const rec = validateRecord(items[id], id, levels, apps);
      if (!isEmptyRecord(rec)) out.items[id] = rec;
    }
    const seen = new Set();
    for (const m of manual) {
      const entry = validateManual(m);
      if (seen.has(entry.id)) throw new Error("duplicate entry id");
      seen.add(entry.id);
      out.manual.push(entry);
    }
    return out;
  }

  // v1: { id: [flags] } with flags among interested/emailed/replied/notforme. The highest of
  // the three levels wins; not-for-me carries over. v1 kept no dates.
  function migrateV1(raw) {
    if (!isObj(raw)) throw new Error("statuses must be an object");
    const out = {
      items: Object.create(null),
      manual: [],
      lenses: null,
      fit: null,
      stories: [],
      statuses: { out: [], app: [] },
      order: null,
      learned: null,
    };
    for (const id of Object.keys(raw)) {
      checkKey(id, "item id");
      const flags = raw[id];
      if (!Array.isArray(flags))
        throw new Error("flags for " + id + " are not a list");
      for (const f of flags) {
        if (!V1_FLAGS.includes(f))
          throw new Error("unknown flag " + JSON.stringify(f));
      }
      const rec = emptyRecord();
      for (const lvl of LEVELS) if (flags.includes(lvl)) rec.level = lvl;
      rec.nfm = flags.includes("notforme");
      if (!isEmptyRecord(rec)) out.items[id] = rec;
    }
    return out;
  }

  function emptyRecord() {
    return {
      level: "",
      app: "",
      nfm: false,
      nfm_at: null,
      note: "",
      dates: Object.create(null),
      follow: "",
      star: false,
      star_at: null,
      done: false,
      done_at: null,
      due: "",
      moved_from: [],
      same: [],
      mine_fit: null,
      mine_why: "",
      mine_at: null,
      worth: "",
      worth_at: null,
      series: "",
    };
  }

  // star_at and nfm_at keep the last toggle time even when off, so an unstar made later
  // than a star in another window wins the merge; such a record is kept for that date.
  function isEmptyRecord(r) {
    return (
      !r.level &&
      !r.app &&
      !r.nfm &&
      !r.nfm_at &&
      !r.note &&
      !r.follow &&
      !r.star &&
      !r.star_at &&
      !r.done &&
      !r.done_at &&
      !r.due &&
      r.mine_fit == null &&
      !r.mine_why &&
      !r.mine_at &&
      !r.worth &&
      !r.worth_at &&
      !r.same.length &&
      !Object.keys(r.dates).length
    );
  }

  // Canonical: item ids and date keys sorted (the server also sends sorted keys), so two
  // copies of the same state always serialise to the same text.
  function serialise(state) {
    const items = Object.create(null); // JSON.stringify handles prototype-free objects
    for (const id of Object.keys(state.items).sort()) {
      const r = state.items[id];
      if (isEmptyRecord(r)) continue;
      const out = {};
      if (r.level) out.level = r.level;
      if (r.app) out.app = r.app;
      if (r.nfm) out.nfm = true;
      if (r.nfm_at) out.nfm_at = r.nfm_at;
      if (r.note) out.note = r.note;
      const days = Object.keys(r.dates).sort();
      if (days.length) {
        out.dates = {};
        for (const k of days) out.dates[k] = r.dates[k];
      }
      if (r.follow) out.follow = r.follow;
      if (r.star) out.star = true;
      if (r.star_at) out.star_at = r.star_at;
      if (r.done) out.done = true;
      if (r.done_at) out.done_at = r.done_at;
      if (r.due) out.due = r.due;
      if (r.mine_fit != null) out.mine_fit = r.mine_fit;
      if (r.mine_why) out.mine_why = r.mine_why;
      if (r.mine_at) out.mine_at = r.mine_at;
      if (r.worth) out.worth = r.worth;
      if (r.worth_at) out.worth_at = r.worth_at;
      if (r.series) out.series = r.series;
      if (r.moved_from.length) out.moved_from = r.moved_from.slice();
      if (r.same.length) out.same = r.same.slice();
      items[id] = out;
    }
    const out = {
      version: STATE_VERSION,
      items,
      manual: state.manual.map((m) => Object.assign({}, m)),
    };
    if (state.lenses)
      out.lenses = state.lenses.map((l) =>
        Object.assign(
          { id: l.id, name: l.name },
          l.interest ? { interest: l.interest } : {},
          { topics: l.topics.slice() },
        ),
      );
    if (state.fit)
      out.fit = {
        interests: state.fit.interests.map((l) => ({
          id: l.id,
          name: l.name,
          topics: l.topics.slice(),
        })),
        exclude: state.fit.exclude.slice(),
      };
    if (state.stories.length)
      out.stories = state.stories.map((m) => Object.assign({}, m));
    if (state.statuses.out.length || state.statuses.app.length)
      out.statuses = {
        out: state.statuses.out.slice(),
        app: state.statuses.app.slice(),
      };
    if (state.order) out.order = ORDER.plain(state.order);
    if (state.learned) out.learned = LEARNED.plain(state.learned);
    return out;
  }

  // Saved lenses count as data: a server copy holding only your lenses is still adopted.
  function hasData(state) {
    return (
      Object.keys(state.items).length > 0 ||
      state.manual.length > 0 ||
      state.stories.length > 0 ||
      state.statuses.out.length > 0 ||
      state.statuses.app.length > 0 ||
      Boolean(state.fit) ||
      Boolean(state.lenses) ||
      ORDER.any(state.order) ||
      LEARNED.any(state.learned)
    );
  }

  // ---- storage adapter -------------------------------------------------------------------
  //
  // file:// (or any non-local origin): localStorage only.
  // Served by the local server (protocol http:, host 127.0.0.1 or localhost; Task 11): the server owns the
  // state. GET /api/state on load, PUT /api/state (full v2 state, debounced) after each
  // change; localStorage is a write-through cache. A missing server copy is seeded
  // once from the local copy (v2, or v1 migrated). Server errors never block: a small
  // "not saved to disk" notice shows and the local copy is kept.
  // Until a PUT succeeds, DIRTY_KEY marks the local copy as newer than the server's: on the
  // next load it is pushed instead of being replaced by the server copy. Leaving the page
  // (pagehide) flushes a pending save at once with a keepalive request.
  //
  // Several copies of the page (two tabs, or localhost and 127.0.0.1, which have separate
  // browser storage) never overwrite each other's tracking (final review I4):
  // * every PUT carries If-Match with the server revision (ETag) this copy last read or
  //   wrote; a stale copy gets 412, re-reads the server and merges (``merge3``: records this
  //   copy changed since that revision win, everything else comes from the server, and a
  //   record both changed keeps the newer dated value per field, ``mergeRecord``), then
  //   saves the merge;
  // * a ``storage`` event (another tab of the same origin saved) merges the same way at once;
  // * in server mode the page re-reads the server when it becomes visible again.
  // ``storage.base`` is the serialised state of that last shared revision. In server mode the
  // revision and its state are also kept in localStorage (SYNC_KEY), so a page reopened with
  // unsaved changes saves against the revision it last shared, not the one it just read: a
  // newer server copy then gets a 412 and a proper merge instead of being overwritten.
  // A missing server file (ETag MISSING_REV: moved aside as corrupt, deleted, another
  // checkout's server) never counts as "everything deleted": the server is refilled from this
  // copy. A file that exists but holds no records was emptied on purpose (another window
  // removed everything): it merges like any other revision, so the removals stand.

  const MAX_MERGE_RETRIES = 3;
  const SYNC_KEY = V2_KEY + ".synced";
  const MISSING_REV = '"empty"'; // the server's ETag when there is no tracking file at all

  // Key order never matters: objects are compared with their keys sorted (recursively).
  function canonical(v) {
    if (Array.isArray(v)) return v.map(canonical);
    if (v && typeof v === "object") {
      const out = {};
      for (const k of Object.keys(v).sort()) out[k] = canonical(v[k]);
      return out;
    }
    return v;
  }

  function sameJson(a, b) {
    return (
      JSON.stringify(canonical(a == null ? null : a)) ===
      JSON.stringify(canonical(b == null ? null : b))
    );
  }

  function emptySerial() {
    return { version: STATE_VERSION, items: {}, manual: [] };
  }

  // A record changed on both sides since ``base`` (e.g. this copy's save landed but its answer
  // was lost, and another window then moved the same person on). It is merged per field group;
  // a group moves whole, so a status never ends up with the other side's dates:
  // * status (level and its dates), application (app and its dates), not-for-me (nfm and
  //   nfm_at), note, follow-up, star (star and star_at);
  // * a group only one side changed comes from that side;
  // * a group both sides changed goes to the side with the newer timestamp: the newest of
  //   the group's dates (status, application), nfm_at or star_at, compared as instants. A dated value
  //   beats an undated one (a cleared status keeps no date). On a tie, and for the undated
  //   note and follow-up, this copy's value wins (as for any record changed only here).
  const MERGE_GROUPS = [
    { keys: ["level"], dates: LEVELS },
    { keys: ["app"], dates: APPS },
    { keys: ["nfm", "nfm_at"], dates: [] },
    { keys: ["note"], dates: [] },
    { keys: ["follow"], dates: [] },
    { keys: ["star", "star_at"], dates: [] },
    { keys: ["done", "done_at"], dates: [] },
    { keys: ["due"], dates: [] },
    { keys: ["mine_fit", "mine_why", "mine_at"], dates: [] },
    { keys: ["worth", "worth_at"], dates: [] },
    { keys: ["series"], dates: [] },
    { keys: ["moved_from"], dates: [] },
    { keys: ["same"], dates: [] },
  ];

  function fieldGroup(rec, group) {
    const out = { dates: {} };
    if (!rec) return out;
    for (const k of group.keys) if (own(rec, k)) out[k] = rec[k];
    for (const n of group.dates)
      if (rec.dates && own(rec.dates, n)) out.dates[n] = rec.dates[n];
    return out;
  }

  // The newest instant in a field group (ms), or null when it carries no date.
  function groupStamp(g) {
    let best = null;
    const stamps = Object.values(g.dates);
    if (g.nfm_at) stamps.push(g.nfm_at);
    if (g.star_at) stamps.push(g.star_at);
    if (g.done_at) stamps.push(g.done_at);
    if (g.mine_at) stamps.push(g.mine_at);
    if (g.worth_at) stamps.push(g.worth_at);
    for (const v of stamps) {
      const t = Date.parse(v);
      if (!Number.isNaN(t) && (best === null || t > best)) best = t;
    }
    return best;
  }

  function mergeRecord(base, local, remote) {
    const out = {};
    const dates = {};
    for (const group of MERGE_GROUPS) {
      const b = fieldGroup(base, group);
      const l = fieldGroup(local, group);
      const r = fieldGroup(remote, group);
      let win = l;
      if (sameJson(l, b)) win = r;
      else if (!sameJson(r, b)) {
        const ls = groupStamp(l);
        const rs = groupStamp(r);
        if (rs !== null && (ls === null || rs > ls)) win = r;
      }
      for (const k of group.keys) if (own(win, k)) out[k] = win[k];
      Object.assign(dates, win.dates);
    }
    if (Object.keys(dates).length) out.dates = dates;
    return Object.keys(out).length ? out : undefined;
  }

  // Three-way merge of serialised states: for each item record and each entry of your own,
  // the local version wins where it differs from ``base`` (a change made here, including a
  // removal), otherwise the remote version is taken. A record that both sides changed is
  // merged field group by field group (``mergeRecord``). Entries and lenses merge per id
  // (``mergeById``) and keep the remote order, then local additions. A missing lens list
  // means the default lenses, so the first edit of a default lens merges like any other.
  // Per-id three-way merge of {id, ...} lists. A side that left an element as it was in
  // ``base`` takes the other side's version (an edit or a deletion); when both changed it,
  // an edit beats a deletion and otherwise yours wins.
  function mergeById(base, local, remote) {
    const byId = (list) => new Map(list.map((m) => [m.id, m]));
    const mb = byId(base);
    const ml = byId(local);
    const mr = byId(remote);
    const out = [];
    const done = new Set();
    for (const m of remote.concat(local)) {
      if (done.has(m.id)) continue;
      done.add(m.id);
      const b = mb.get(m.id);
      const l = ml.get(m.id);
      const r = mr.get(m.id);
      const v = sameJson(l, b) ? r : sameJson(r, b) ? l : l || r;
      if (v) out.push(v);
    }
    return out;
  }

  // Three-way merge of a list of plain strings: what a side added or removed since ``base``.
  function mergeSet(base, local, remote) {
    const out = [];
    for (const t of remote.concat(local)) {
      if (out.includes(t)) continue;
      const inBase = base.includes(t);
      if (inBase && (!local.includes(t) || !remote.includes(t))) continue; // removed by a side
      out.push(t);
    }
    return out;
  }

  function merge3(base, local, remote) {
    const items = {};
    const ids = new Set(
      Object.keys(base.items)
        .concat(Object.keys(local.items))
        .concat(Object.keys(remote.items)),
    );
    for (const id of ids) {
      const b = base.items[id];
      const l = local.items[id];
      const r = remote.items[id];
      const v = sameJson(l, b) ? r : sameJson(r, b) ? l : mergeRecord(b, l, r);
      if (v) items[id] = v;
    }
    const manual = mergeById(base.manual, local.manual, remote.manual);
    const out = { version: STATE_VERSION, items, manual };
    if (local.lenses || remote.lenses) {
      const list = (x) => x || lenses.defaults;
      out.lenses = mergeById(
        list(base.lenses),
        list(local.lenses),
        list(remote.lenses),
      ).slice(0, LENS_MAX);
    }
    if (local.fit || remote.fit) {
      const f = (x) => x.fit || fitCfg.defaults;
      const [b, l, r] = [f(base), f(local), f(remote)];
      out.fit = {
        interests: mergeById(b.interests, l.interests, r.interests).slice(
          0,
          LENS_MAX,
        ),
        exclude: mergeSet(b.exclude, l.exclude, r.exclude).slice(
          0,
          FIT_EXCLUDE_MAX,
        ),
      };
    }
    const stories = mergeById(
      base.stories || [],
      local.stories || [],
      remote.stories || [],
    );
    if (stories.length) out.stories = stories.slice(0, STORIES_MAX);
    const statuses = {};
    for (const kind of STATUS_KINDS) {
      const side = (x) => (x.statuses && x.statuses[kind]) || [];
      const names = mergeSet(side(base), side(local), side(remote)).slice(
        0,
        STATUS_MAX,
      );
      if (names.length) statuses[kind] = names;
    }
    if (Object.keys(statuses).length) out.statuses = statuses;
    const order = ORDER.merge(base.order, local.order, remote.order);
    if (order) out.order = order;
    const learned = LEARNED.merge(base.learned, local.learned, remote.learned);
    if (learned) out.learned = learned;
    return out;
  }

  const serverMode =
    !DEMO &&
    location.protocol === "http:" &&
    (location.hostname === "127.0.0.1" || location.hostname === "localhost");

  const storage = {
    timer: null,
    pending: null,
    rev: null, // server mode: the revision (ETag) of the last read or successful write
    base: null, // the serialised state of that revision (file mode: of the last save)
    retries: 0,
    seq: 0, // bumped on every change; a PUT clears the dirty mark only if nothing came after
    dirty() {
      return this.readLocal(DIRTY_KEY) === "1";
    },
    setDirty(on) {
      try {
        if (on) window.localStorage.setItem(DIRTY_KEY, "1");
        else window.localStorage.removeItem(DIRTY_KEY);
      } catch (e) {
        /* the notice already says the disk copy may be behind */
      }
    },
    // The revision this copy last shared with the server and its state (server mode).
    remember(rev, base) {
      this.rev = rev;
      this.base = base;
      try {
        window.localStorage.setItem(SYNC_KEY, JSON.stringify({ rev, base }));
      } catch (e) {
        /* best effort: without it a reload falls back to the revision it reads */
      }
    },
    recall() {
      try {
        const raw = JSON.parse(this.readLocal(SYNC_KEY));
        if (!isObj(raw) || typeof raw.rev !== "string" || raw.rev.length > 200)
          return false;
        this.base = serialise(validateState(raw.base));
        this.rev = raw.rev;
        return true;
      } catch (e) {
        return false;
      }
    },
    readLocal(key) {
      try {
        return window.localStorage.getItem(key);
      } catch (e) {
        return null;
      }
    },
    writeLocal(text) {
      try {
        window.localStorage.setItem(V2_KEY, text);
        return true;
      } catch (e) {
        return false;
      }
    },
    // Once a state holding lenses is saved, the legacy lens key is done with for good.
    noteLenses(state) {
      if (!state.lenses) return;
      try {
        window.localStorage.setItem(LENS_DONE_KEY, "1");
      } catch (e) {
        // not saved: adoption is retried next time, which is harmless
      }
    },
    save(state) {
      const body = JSON.stringify(serialise(state));
      const ok = this.writeLocal(body);
      if (ok) this.noteLenses(state);
      if (!serverMode && ok) this.base = JSON.parse(body);
      if (serverMode) {
        this.seq += 1;
        this.setDirty(true);
        this.pending = body;
        clearTimeout(this.timer);
        this.timer = setTimeout(() => this.flush(), SAVE_DEBOUNCE_MS);
      } else if (!ok) {
        say(
          "This browser would not save your changes (they last until you close the page).",
          true,
        );
      }
    },
    flush(keepalive) {
      const body = this.pending;
      const seq = this.seq;
      clearTimeout(this.timer);
      this.pending = null;
      if (body == null) return Promise.resolve();
      const headers = { "Content-Type": "application/json" };
      if (this.rev != null) headers["If-Match"] = this.rev;
      return fetch(API_STATE, {
        method: "PUT",
        headers,
        body,
        cache: "no-store",
        keepalive: Boolean(keepalive),
      }).then(
        (r) => {
          if (r.ok) {
            diskNotice(false);
            this.remember(r.headers.get("ETag") || this.rev, JSON.parse(body));
            this.retries = 0;
            if (seq === this.seq && this.pending == null) this.setDirty(false);
            tellApp("saved");
            return;
          }
          if (r.status === 412 || r.status === 428) {
            // Another copy saved since this one read the server: re-read, merge, save again.
            if (this.pending == null) this.pending = body;
            if (this.retries >= MAX_MERGE_RETRIES) {
              this.retries = 0;
              return diskNotice(
                true,
                "another tab keeps saving; reload this page",
              );
            }
            this.retries += 1;
            return pullServer(true);
          }
          if (r.status !== 400) return diskNotice(true);
          // The server says why it refused the save: show it.
          return r.text().then(
            (t) =>
              diskNotice(
                true,
                t
                  .replace(/^invalid state:\s*/, "")
                  .trim()
                  .slice(0, 200),
              ),
            () => diskNotice(true),
          );
        },
        () => diskNotice(true),
      );
    },
    // Resolves to { state, status, rev, missing } where status is "ok", "empty" or "error",
    // rev is the server's revision (ETag) of what was read and ``missing`` says there is no
    // tracking file at all (204/404, or the server's MISSING_REV), as opposed to a file that
    // holds no records.
    fetchServer() {
      let rev = null;
      let missing = false;
      return fetch(API_STATE, { cache: "no-store" })
        .then((r) => {
          rev = r.headers.get("ETag");
          missing = rev === MISSING_REV;
          if (r.status === 404 || r.status === 204) {
            missing = true;
            return null;
          }
          if (!r.ok) throw new Error("HTTP " + r.status);
          return r.text();
        })
        .then((text) => {
          if (text == null || !text.trim())
            return { state: null, status: "empty", rev, missing };
          const raw = JSON.parse(text);
          if (raw === null || (isObj(raw) && !Object.keys(raw).length)) {
            return { state: null, status: "empty", rev, missing };
          }
          const state = validateState(raw);
          const status = hasData(state) ? "ok" : "empty";
          return { state, status, rev, missing };
        })
        .catch(() => ({
          state: null,
          status: "error",
          rev: null,
          missing: false,
        }));
    },
  };

  // One notice in the top bar: an unreadable saved state (saving paused) wins over a failed
  // save to disk.
  const notice = { disk: false, reason: "" };

  function renderNotice() {
    const note = $("disk-note");
    let text = "";
    let title = "";
    if (store.locked) {
      text = "saved status unreadable · saving paused";
      title =
        "Your saved status could not be read. " +
        (store.stashKey
          ? "It was kept aside in this browser"
          : "There was no room to keep a copy, so export it first (“export unreadable” in the header)") +
        "; nothing is saved until you start fresh or import a file.";
    } else if (notice.disk) {
      title =
        "not saved to disk (kept in this browser)" +
        (notice.reason ? ": " + notice.reason : "");
      // P6 QA: with a reason, the long prefix used up the row and cut the reason (the one thing
      // to do, "reload this page") to "…"; the visible note keeps the reason, the whole sentence
      // is read out
      text = notice.reason ? "not saved: " + notice.reason : title;
    }
    note.textContent = text ? "! " + text : "";
    // v7b: no hover tooltips anywhere; the longer explanation is for screen readers.
    if (title) note.setAttribute("aria-description", title);
    else note.removeAttribute("aria-description");
    note.hidden = !text;
    renderRecovery();
  }

  // Header buttons that only exist while the saved state is unreadable (or the server read
  // failed): export the unreadable copy as it was, retry the server, start fresh.
  function renderRecovery() {
    $("unreadable-export").hidden = !(
      store.unreadable != null || store.stashKey
    );
    $("retry-sync").hidden = !(
      serverMode &&
      store.locked &&
      store.sync === "error"
    );
    const fresh = canStartFresh();
    $("start-fresh").hidden = !fresh;
    if (fresh)
      $("start-fresh").setAttribute(
        "aria-description",
        store.stashKey
          ? "The unreadable copy stays kept aside in this browser"
          : "You exported the unreadable copy",
      );
  }

  function diskNotice(on, reason) {
    notice.disk = on;
    notice.reason = on && reason ? clean(reason) : "";
    renderNotice();
  }

  const STASH_PREFIX = V2_KEY + ".unreadable-";

  // Keep an unreadable saved state aside under its own key (once per distinct text).
  function stashUnreadable(raw) {
    try {
      const ls = window.localStorage;
      for (let i = 0; i < ls.length; i++) {
        const k = ls.key(i);
        if (k && k.startsWith(STASH_PREFIX) && ls.getItem(k) === raw) return k;
      }
      let key = STASH_PREFIX + Date.now();
      for (let n = 1; ls.getItem(key) !== null; n++)
        key = STASH_PREFIX + Date.now() + "-" + n;
      ls.setItem(key, raw);
      return key;
    } catch (e) {
      return null;
    }
  }

  // Bumped whenever something the cells are computed from (lens hits, fit tiers) is reset, so
  // the cached rows of personRow are dropped.
  let rowEpoch = 0;

  const store = {
    _state: {
      items: Object.create(null),
      manual: [],
      lenses: null,
      fit: null,
      stories: [],
      statuses: { out: [], app: [] },
      order: null,
      learned: null,
    },
    get state() {
      return this._state;
    },
    // Replacing the state also replaces the status lists the page checks and shows. Once there was an
    // order of your own, a state without one (undo of the first move) says so: it takes it back.
    set state(next) {
      if (this._state.order && !next.order) next.order = {};
      if (this._state.learned && !next.learned) next.learned = {};
      this._state = next;
      syncStatuses(next.statuses);
    },
    changed: false,
    // An unreadable saved state is kept aside and saving pauses until the user acts
    // (“start fresh” in the header, or an import), or a readable server copy replaces it.
    locked: false,
    stashKey: null, // where the unreadable text was kept aside (null if storage refused)
    unreadable: null, // the unreadable text itself, kept in memory for Export
    exported: false, // the user exported it this session
    // Server mode: "pending" until the first answer, then "ok", "empty" or "error".
    sync: serverMode ? "pending" : "none",
    // Local copy: v2 if present and valid; else v1 migrated (v1 itself is never touched).
    loadLocal() {
      const v2 = storage.readLocal(V2_KEY);
      if (v2) {
        try {
          this.state = validateState(JSON.parse(v2));
          return;
        } catch (e) {
          this.unreadable = v2;
          this.stashKey = stashUnreadable(v2);
          this.locked = true;
          storage.setDirty(false);
          renderNotice();
          say(
            this.stashKey
              ? "Saved status could not be read; it was kept aside and saving is paused (export unreadable / start fresh in the header)."
              : "Saved status could not be read and there was no room to keep a copy: saving is paused. Export it first (export unreadable, in the header).",
            true,
          );
          return;
        }
      }
      const v1 = storage.readLocal(V1_KEY);
      if (!v1) return;
      try {
        this.state = migrateV1(JSON.parse(v1));
        if (!serverMode)
          storage.writeLocal(JSON.stringify(serialise(this.state)));
      } catch (e) {
        say(
          "Saved status could not be read; starting empty until you change something.",
          true,
        );
      }
    },
    saves: 0, // so that what is read from the marks once is read again after a change
    save() {
      this.changed = true;
      this.saves += 1;
      if (this.locked) {
        // after the action's own message, so this one is what stays on screen
        setTimeout(() => {
          if (this.locked)
            say(
              "Saving is paused: your saved status could not be read. Start fresh (in the header) to save again.",
              true,
            );
        }, 0);
        return;
      }
      storage.save(this.state);
    },
    unlock() {
      this.locked = false;
      renderNotice();
    },
    // The ids of a row's folded copies that have a saved record (foldCopies: display only).
    copied(id) {
      return list(copyIds.get(id)).filter((c) => c !== id && this.state.items[c]);
    },
    // A row's record, read with its folded copies' records (never their not doing, so a dismissed
    // copy cannot hide the person). Nothing is written.
    rec(id) {
      const own = this.state.items[id] || emptyRecord();
      const copies = this.copied(id);
      if (!copies.length) return own;
      let out = own;
      for (const c of copies)
        out = combineRecords(
          out,
          Object.assign({}, this.state.items[c], { nfm: false, nfm_at: null }),
        );
      return out;
    },
    // Changing a folded person writes the row's record as you saw it (its copies' included) and
    // drops the copies' records, so an unstar is not undone by a copy's star. The copies' ids
    // go into moved_from, so if they are ever listed apart again followFormerIds gives the
    // record back to them.
    edit(id, fn) {
      if (BAD_KEYS.includes(id)) return;
      const copies = this.copied(id);
      const r = copies.length ? this.rec(id) : this.state.items[id] || emptyRecord();
      if (copies.length)
        r.moved_from = Array.from(new Set(list(r.moved_from).concat(copies))).slice(0, MAX_MOVED);
      fn(r);
      newerMark(r); // starred again after "not doing"
      r.series = r.nfm || r.worth_at ? EVENTS.eventOf(id, r) : "";
      for (const c of copies) delete this.state.items[c];
      if (isEmptyRecord(r)) delete this.state.items[id];
      else this.state.items[id] = r;
      this.save();
    },
    nfm(id) {
      const r = this.state.items[id];
      return Boolean(r && r.nfm);
    },
  };

  // Server mode: reconcile with the server copy once it answers.
  function syncWithServer() {
    storage.fetchServer().then(({ state, status, rev, missing }) => {
      store.sync = status;
      renderRecovery();
      if (status === "error") {
        diskNotice(true);
        return;
      }
      const unsynced = storage.dirty();
      const remembered = storage.rev != null;
      // A readable server copy replaces an unreadable local one (which stays kept aside);
      // a state that came from a failed load is never pushed.
      if (status === "ok" && (store.locked || (!store.changed && !unsynced))) {
        storage.remember(rev, serialise(state));
        const moved =
          followFormerIds(state) + (adoptLegacyLenses(state) ? 1 : 0);
        store.state = state;
        store.changed = false;
        store.unlock();
        diskNotice(false); // the server answered: an earlier failed read is over
        if (storage.writeLocal(JSON.stringify(serialise(state))))
          storage.noteLenses(state);
        history.undo = []; // undo must not restore a pre-sync state over the server's
        history.redo = [];
        if (moved) store.save(); // write the moved records (and lenses) back to the server
        rerenderAll();
        return;
      }
      if (store.locked) return;
      // Status lists old saved items only once the server has answered (orphanRecords): this copy
      // is kept, so nothing else draws them now
      if (ui.tab === "status")
        renderStatus(panel("status").contains(document.activeElement));
      // Server file missing: refill it from ours. Otherwise (the browser copy has changes the
      // server never got, the user changed something meanwhile, or the server file was emptied
      // on purpose) push ours against the revision this copy last shared: a newer server copy
      // answers 412 and is merged, so a deliberate clear elsewhere merges as deletions.
      // Without a remembered revision (a copy saved before revisions existed) the one just
      // read is used.
      if (missing) storage.remember(rev, emptySerial());
      else if (!remembered)
        storage.remember(rev, state ? serialise(state) : emptySerial());
      if (hasData(store.state) || store.changed || unsynced) {
        storage.seq += 1;
        storage.pending = JSON.stringify(serialise(store.state));
        if (storage.writeLocal(storage.pending))
          storage.noteLenses(store.state);
        storage.flush();
      }
    });
  }

  // Merge a newer shared copy (``remote``, serialised) into this page: changes made here since
  // ``storage.base`` are kept on top of it. Returns the merged serialised state.
  function adoptRemote(remote) {
    const local = serialise(store.state);
    const merged = merge3(storage.base || emptySerial(), local, remote);
    if (!sameJson(merged, local)) {
      store.state = validateState(merged);
      followFormerIds(store.state);
      history.undo = []; // undo must not restore a state from before the other copy's changes
      history.redo = [];
      rerenderAll();
      say("Your tracking was updated from another tab or window.");
    }
    return serialise(store.state);
  }

  // Server mode: re-read the server and merge (after a 412, or when the page is shown again).
  // ``push``: save the merge even if it equals what this page holds (a refused save).
  function pullServer(push) {
    return storage.fetchServer().then(({ state, status, rev, missing }) => {
      if (status === "error") return diskNotice(true);
      if (store.locked) return;
      if (missing) {
        // A missing file is never "everything was deleted": refill the server from this copy.
        storage.remember(rev, emptySerial());
        if (!hasData(store.state)) return;
        storage.seq += 1;
        storage.pending = JSON.stringify(serialise(store.state));
        storage.setDirty(true);
        return storage.flush();
      }
      // A file emptied on purpose (another window removed every record) merges as deletions.
      const remote = state ? serialise(state) : emptySerial();
      const merged = adoptRemote(remote);
      storage.remember(rev, remote);
      if (sameJson(merged, remote)) {
        storage.pending = null;
        storage.retries = 0;
        storage.writeLocal(JSON.stringify(merged));
        storage.setDirty(false);
        diskNotice(false);
        return;
      }
      if (!push && storage.pending == null && !storage.dirty()) return;
      storage.seq += 1;
      storage.pending = JSON.stringify(merged);
      storage.writeLocal(storage.pending);
      storage.setDirty(true);
      return storage.flush();
    });
  }

  // Another tab of this origin saved: merge its copy now, before this page saves over it.
  function onStorage(e) {
    if (e.key !== V2_KEY || e.newValue == null || store.locked) return;
    let remote;
    try {
      remote = serialise(validateState(JSON.parse(e.newValue)));
    } catch (err) {
      return; // an unreadable copy is that tab's problem: keep ours
    }
    const merged = adoptRemote(remote);
    // File mode: localStorage is the shared copy. Server mode: the base stays the last server
    // revision (the other tab's copy may never reach the server); If-Match settles races.
    if (!serverMode) storage.base = remote;
    if (sameJson(merged, remote)) return;
    if (serverMode) {
      storage.save(store.state);
    } else if (storage.writeLocal(JSON.stringify(merged))) {
      storage.base = merged;
    }
  }

  // Feedback (copy, errors, what a key did) on the quiet line at the bottom (v8c): it never
  // shifts the table. A plain message fades after 4 seconds; an error stays until the next one.
  let briefTimer = 0;
  let fadeTimer = 0;
  let briefText = null;
  const FADE_MS = 400;

  function say(text, isError, ms) {
    const msg = $("msg");
    clearTimeout(briefTimer);
    clearTimeout(fadeTimer);
    briefText = null;
    msg.classList.remove("fading");
    msg.textContent = clean(text);
    msg.classList.toggle("error", Boolean(isError));
    pressable(msg);
    if (isError || !msg.textContent) return;
    const life = ms || 4000;
    briefText = msg.textContent;
    fadeTimer = setTimeout(() => {
      if ($("msg").textContent === briefText) $("msg").classList.add("fading");
    }, life - FADE_MS);
    briefTimer = setTimeout(clearBrief, life);
  }

  // A passing remark ("Choice cleared.", "Copied 3 rows."): every plain message is one now.
  function sayBrief(text, ms) {
    say(text, false, ms);
  }

  // For screen readers only (an off-screen aria-live region): what the eye already sees, like
  // the x appearing when a row is starred.
  function saySr(text) {
    const box = $("sr-say");
    box.textContent = "";
    setTimeout(() => (box.textContent = clean(text)), 30);
  }

  function clearBrief() {
    if (briefText != null && $("msg").textContent === briefText) say("");
    briefText = null;
  }

  // ---- data ------------------------------------------------------------------------------

  // ---- one person, one row ------------------------------------------------------------------
  //
  // A guard until the pipeline merges every copy of a person (a directory record and its OpenAlex
  // or roster copy). A shared name (middle initials dropped) is never enough: two records become
  // one row only with something that names one person, i.e. the same specific lab link, the same
  // address or contact page, or one's OpenAlex id among the other's sources; or when one of them
  // is a bare copy (OpenAlex or roster, no profile) that fits exactly one record of that name.
  // Different lab links or different addresses are two people. A nickname ("Kris" for
  // "Kristopher") counts only with the same specific lab link. Every record of a row must match
  // every other (never a chain A ~ B ~ C).
  //
  // The fold is display only: the best-informed record leads, the copies leave the list, and
  // the copies' saved records are read with the row's (store.rec) without being moved. Only
  // when you change the person are the copies' records folded into the row's (store.edit). The
  // pipeline's own merges (merged_ids) are what migrate saved state on load.
  function personNameKey(title) {
    const words = clean(title)
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/\([^)]*\)/g, " ")
      .replace(/[.,'’]/g, " ")
      .split(/\s+/)
      .filter(Boolean);
    return words
      .filter((w, n) => !(w.length === 1 && n > 0 && n < words.length - 1))
      .join(" ");
  }

  function canonLink(url) {
    const u = clean(url || "")
      .toLowerCase()
      .replace(/^[a-z]+:\/\//, "")
      .replace(/^www\./, "")
      .replace(/[?#].*$/, "")
      .replace(/\/+$/, "");
    return u;
  }

  // A lab link that names one group: not a department or division home page.
  function specificLink(url) {
    const u = canonLink(url);
    if (!u) return "";
    const slash = u.indexOf("/");
    const host = slash < 0 ? u : u.slice(0, slash);
    const generic = /(^|\.)uchicago\.edu$/.test(host) && host.split(".").length <= 3 && slash < 0;
    return generic ? "" : u;
  }

  function identityLink(item) {
    const c = isObj(item.lab_crawl) ? item.lab_crawl : null;
    if (c && ["mismatch", "dead"].includes(c.lab_check)) return "";
    return specificLink((c && c.lab_url) || item.lab_url || "");
  }

  function stubProfile(p) {
    return isObj(p) && (p.stub === true || clean(p.checked || "").startsWith("2000-01-01"));
  }

  function informed(item) {
    const p = isObj(item.profile) ? item.profile : null;
    return (
      (p ? (stubProfile(p) ? 1 : 3) : 0) +
      (list(item.recent_works).length ? 1 : 0) +
      (identityLink(item) ? 1 : 0)
    );
  }

  function leadScore(item) {
    return (
      (item.origin === "directory" || item.in_directory === true ? 8 : 0) +
      (item.faculty_status === "core" ? 4 : 0) +
      (clean(item.contact_url || "") ? 2 : 0) +
      informed(item) * 0.1 +
      list(item.departments).length * 0.001
    );
  }

  function idEmail(item) {
    const p = profileOf(item);
    return clean((p && p.email) || item.contact_email || "").toLowerCase();
  }

  // An address names the person only when it carries their surname ("dinwell@", "d.dinwell@"):
  // a shared inbox ("physics@") is no identifier.
  function personalEmail(item) {
    const e = idEmail(item);
    const words = personNameKey(item.title).replace(/[^a-z ]/g, "").split(" ");
    const last = words[words.length - 1] || "";
    return last.length >= 3 && e.split("@")[0].includes(last) ? e : "";
  }

  function openalexIds(item) {
    return list(item.source_urls)
      .map((u) => /openalex\.org\/(A\d+)/i.exec(clean(u)))
      .filter(Boolean)
      .map((m) => m[1].toUpperCase());
  }

  // a copy read off OpenAlex or a roster with nothing of its own: no profile, no directory page
  function bareCopy(item) {
    return (
      !isObj(item.profile) &&
      item.origin !== "directory" &&
      item.in_directory !== true &&
      !clean(item.contact_url || "")
    );
  }

  // What ties two same-name records: "same" (an identifier names one person), "differ" (an
  // identifier says two people) or "" (nothing either way).
  function idTie(a, b) {
    const la = identityLink(a);
    const lb = identityLink(b);
    const ea = idEmail(a);
    const eb = idEmail(b);
    if ((la && lb && la !== lb) || (ea && eb && ea !== eb)) return "differ";
    if (la && la === lb) return "same";
    if (ea && ea === eb && personalEmail(a)) return "same";
    const ca = canonLink(a.contact_url);
    if (ca && ca === canonLink(b.contact_url)) return "same";
    const oa = openalexIds(a);
    const ob = openalexIds(b);
    if (oa.some((x) => ob.includes(x))) return "same";
    return "";
  }

  function nameMatch(a, b, tie) {
    const ka = personNameKey(a.title);
    const kb = personNameKey(b.title);
    if (ka === kb) return true;
    // a nickname or a shortened first name: only with the same specific lab link
    const fa = ka.split(" ")[0];
    const fb = kb.split(" ")[0];
    const restA = ka.split(" ").slice(1).join(" ");
    const restB = kb.split(" ").slice(1).join(" ");
    const prefix =
      Math.min(fa.length, fb.length) >= 3 && (fa.startsWith(fb) || fb.startsWith(fa));
    const la = identityLink(a);
    return prefix && restA === restB && tie === "same" && Boolean(la) && la === identityLink(b);
  }

  function foldCopies(all) {
    const groups = new Map();
    for (const i of all) {
      if (i.type !== "lab" || !clean(i.title)) continue;
      const words = personNameKey(i.title).split(" ");
      if (words.length < 2) continue;
      const k = words[words.length - 1];
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(i);
    }
    const gone = new Set();
    for (const members of groups.values()) {
      if (members.length < 2) continue;
      const tie = new Map();
      const tieOf = (a, b) => {
        const k = members.indexOf(a) < members.indexOf(b) ? [a, b] : [b, a];
        if (!tie.has(k[0])) tie.set(k[0], new Map());
        const row = tie.get(k[0]);
        if (!row.has(k[1])) row.set(k[1], idTie(a, b));
        return row.get(k[1]);
      };
      // a bare copy joins on its name alone only when exactly one record could be the person
      const fits = (copy) =>
        members.filter(
          (m) =>
            m !== copy &&
            !bareCopy(m) &&
            tieOf(copy, m) !== "differ" &&
            nameMatch(copy, m, tieOf(copy, m)),
        );
      const sole = new Set(members.filter((m) => bareCopy(m) && fits(m).length === 1));
      const same = (a, b) => {
        const t = tieOf(a, b);
        if (t === "differ" || !nameMatch(a, b, t)) return false;
        if (t === "same") return true;
        return (sole.has(a) && fits(a)[0] === b) || (sole.has(b) && fits(b)[0] === a);
      };
      const left = members.slice();
      while (left.length) {
        const seed = left.shift();
        const band = [seed];
        for (let n = 0; n < left.length; n++)
          if (band.every((m) => same(m, left[n]))) {
            band.push(left[n]);
            left.splice(n, 1);
            n = -1;
          }
        if (band.length < 2) continue;
        const lead = band.slice().sort((a, b) => leadScore(b) - leadScore(a))[0];
        const copies = band.filter((m) => m !== lead);
        const rated = band
          .filter((m) => isObj(m.evidence))
          .sort((a, b) => informed(b) - informed(a) || (b === lead) - (a === lead))[0];
        if (rated && rated !== lead) {
          lead.evidence = rated.evidence;
          if (own(rated, "tiebreak")) lead.tiebreak = rated.tiebreak;
        }
        for (const c of copies) {
          if (!isObj(lead.profile) || (stubProfile(lead.profile) && isObj(c.profile) && !stubProfile(c.profile)))
            if (isObj(c.profile)) lead.profile = c.profile;
          if (!isObj(lead.lab_crawl) && isObj(c.lab_crawl)) lead.lab_crawl = c.lab_crawl;
          if (!isObj(lead.contacts) && isObj(c.contacts)) lead.contacts = c.contacts;
          if (!isObj(lead.extras) && isObj(c.extras)) lead.extras = c.extras;
          if (!list(lead.recent_works).length && list(c.recent_works).length)
            lead.recent_works = c.recent_works;
          lead.departments = Array.from(
            new Set(list(lead.departments).concat(list(c.departments))),
          );
          gone.add(c);
        }
        lead.__copies = copies.map((c) => ({
          id: clean(c.id),
          where: list(c.departments).map(clean).filter(Boolean).join(", ") ||
            (c.origin === "openalex" ? "OpenAlex" : clean(c.origin || "another source")),
        }));
      }
    }
    copyOf.clear();
    copyIds.clear();
    foldedCopies.length = 0;
    foldedCopies.push(...gone);
    for (const i of all)
      if (isObj(i) && i.__copies) {
        const ids = [];
        for (const c of i.__copies) {
          copyOf.set(c.id, i);
          ids.push(c.id);
        }
        copyIds.set(clean(i.id), ids);
      }
    return gone.size ? all.filter((i) => !gone.has(i)) : all;
  }

  const copyOf = new Map(); // a folded copy's id -> the person's row
  const copyIds = new Map(); // the row's id -> its folded copies' ids (display only)
  const foldedCopies = []; // the folded records themselves (their own earlier ids still follow)
  const items = foldCopies(
    data && Array.isArray(data.items) ? data.items.filter(isObj) : [],
  );
  const coverage =
    data && Array.isArray(data.coverage) ? data.coverage.filter(isObj) : [];
  const failed = (data && Array.isArray(data.failed) && data.failed) || [];
  const warnings =
    (data && Array.isArray(data.warnings) && data.warnings) || [];
  const checks =
    (data && Array.isArray(data.needs_check) && data.needs_check) || [];
  // Feed health (e.g. "N pages need a human click"): informational, never counted as issues.
  const health = (data && Array.isArray(data.health) && data.health) || [];
  const generatedAt =
    data && data.generated_at ? new Date(data.generated_at) : null;

  const faculty = items.filter((i) => i.type === "lab");
  const programs = items.filter((i) => i.type !== "lab");
  const byId = new Map();
  items.forEach((i, n) => {
    // The opportunities data's own "verified" flag would collide with the checked-deadline
    // overlay (item.verified, applyVerified): it is kept as source_verified.
    if (own(i, "verified")) {
      i.source_verified = i.verified;
      delete i.verified;
    }
    i.__order = n; // payload order is fit order
    byId.set(clean(i.id), i);
  });
  turnRounds();
  // A lab is found by its id like any item, and answers to ``title`` as the others do.
  for (const lab of LABS) {
    Object.defineProperty(lab, "title", { value: clean(lab.short || lab.name) });
    byId.set(clean(lab.id), lab);
  }
  const isLab = (item) => Boolean(item) && Array.isArray(item.leaders);

  // ---- re-keyed items --------------------------------------------------------------------
  //
  // When the pipeline re-keys an item (a person gets a contact page, links into a directory,
  // or moves to another directory's profile URL), the item lists its earlier ids in
  // former_ids. Tracking saved under an old id moves to the current id on load, so a status,
  // date, note, follow-up or not-for-me is never orphaned by an id change.

  //
  // merged_ids are duplicate records folded into an item (a person read off a roster, joined
  // to their directory entry): their stars, notes and statuses move too, but never their
  // not-for-me, so dismissing a duplicate can never hide the real person.
  //
  // The calendar (src/atelier/marks.py) and the reminders (app/macos/Logic.swift) read the marks
  // before the page has moved them, by the same rules: docs/architecture.md, "Marks under old
  // ids". tests/fixtures/mark_cases.json is one table of cases for all three.

  const GRANT = "grant:"; // a mark on the grant of a program is a record of its own, "grant:<program id>"
  const aliases = new Map(); // old id -> current id
  const mergedAliases = new Set(); // old ids that are merged duplicates
  // a folded copy's own earlier ids follow to the copy's id, which the row reads (foldCopies)
  for (const item of items.concat(foldedCopies, LABS)) {
    const id = clean(item.id);
    for (const [ids, merged] of [
      [list(item.former_ids), false],
      [list(item.merged_ids), true],
    ]) {
      for (const f of ids) {
        if (
          typeof f !== "string" ||
          !f ||
          f.length > LIMITS.id ||
          BAD_KEYS.includes(f) ||
          byId.has(f) || // still a current item's own id: never taken from it
          aliases.has(f)
        )
          continue;
        aliases.set(f, id);
        if (merged) mergedAliases.add(f);
      }
    }
  }
  // a link to a folded copy (similar professors, collaborators) lands on the person's row
  for (const [cid, lead] of copyOf) if (!byId.has(cid)) byId.set(cid, lead);

  // Star, not doing and done of two records: where both say when, the later word counts (also one
  // that took it back), else a "yes" in either.
  function laterWord(cur, old, name) {
    const at = name + "_at";
    if (cur[at] && old[at]) return old[at] > cur[at] ? old : cur;
    return cur[name] || !old[name] ? (cur[name] || cur[at] ? cur : old) : old;
  }

  // Of a star and "not doing" the newer one counts, where both say when.
  function newerMark(rec) {
    if (rec.star && rec.nfm && rec.star_at && rec.nfm_at && rec.star_at > rec.nfm_at) {
      rec.nfm = false;
      rec.nfm_at = null;
      return true;
    }
    return false;
  }

  // Both ids have a record: keep the higher status, the later word on star, not doing and done, every
  // date (the current id's on a clash), the current id's application status, follow-up and target
  // date if set, and both notes. ``levels``: the outreach statuses, lowest first.
  function combineRecords(cur, old, levels = LEVELS) {
    const out = emptyRecord();
    out.level =
      levels.indexOf(old.level) > levels.indexOf(cur.level)
        ? old.level
        : cur.level;
    out.app = cur.app || old.app;
    for (const name of ["nfm", "star", "done"]) {
      const said = laterWord(cur, old, name);
      out[name] = said[name];
      out[name + "_at"] = said[name + "_at"];
    }
    out.note =
      cur.note && old.note && cur.note !== old.note
        ? (cur.note + "\n" + old.note).slice(0, LIMITS.note)
        : cur.note || old.note;
    out.dates = Object.assign(Object.create(null), old.dates, cur.dates);
    out.follow = cur.follow || old.follow;
    out.due = cur.due || old.due;
    const mineFrom = cur.mine_fit != null || !old.mine_at ? cur : old;
    out.mine_fit = mineFrom.mine_fit;
    out.mine_why = mineFrom.mine_why;
    out.mine_at = mineFrom.mine_at;
    // your latest word, also one that took a verdict back
    const worthFrom = String(old.worth_at || "") > String(cur.worth_at || "") ? old : cur;
    out.worth = worthFrom.worth;
    out.worth_at = worthFrom.worth_at;
    out.series = cur.series || old.series;
    out.moved_from = Array.from(
      new Set(list(cur.moved_from).concat(list(old.moved_from))),
    ).slice(0, MAX_MOVED);
    out.same = Array.from(new Set(list(cur.same).concat(list(old.same)))).slice(0, MAX_MOVED);
    newerMark(out);
    return out;
  }

  // Undo: a record that was moved from a merged id whose program or person is now listed on its own
  // again is copied back to that id (and forgets it); it stays here too, so nothing you tracked
  // after the merge is lost. Several merges in a row: each gets what the later ones say, the nearest
  // first. Returns how many records changed.
  function giveBack(state, levels) {
    const was = state.items;
    const from = (id) => list(was[id] && was[id].moved_from).filter((o) => o !== id);
    // (a folded copy of this row is still this person: nothing to give back yet)
    const away = (id) =>
      byId.has(id)
        ? from(id).filter((o) => byId.has(o) && aliases.get(o) !== id && !list(copyIds.get(id)).includes(o))
        : [];
    const givers = new Map(); // an id listed again -> the records it was moved into
    for (const id of Object.keys(was))
      for (const o of away(id)) givers.set(o, (givers.get(o) || []).concat([id]));
    const next = {};
    for (const [id, rec] of Object.entries(was))
      if (list(rec.moved_from).length > from(id).length || away(id).length)
        next[id] = Object.assign({}, rec, { moved_from: from(id).filter((o) => !away(id).includes(o)) });
    for (const o of givers.keys()) {
      const seen = new Set([o]);
      let rec = next[o] || was[o];
      for (let round = givers.get(o); round.length; ) {
        const later = [];
        for (const id of round)
          if (!seen.has(id)) {
            seen.add(id);
            const home = Object.assign({}, was[id], { moved_from: [] });
            rec = rec ? combineRecords(rec, home, levels) : home;
            later.push(...(givers.get(id) || []));
          }
        round = later;
      }
      next[o] = rec;
    }
    Object.assign(state.items, next);
    return Object.keys(next).length;
  }

  // Moves records from old ids to current ones in ``state``; returns how many moved.
  function followFormerIds(state) {
    let moved = 0;
    // its own statuses: LEVELS still has those of the state before it (a first load, an import)
    const levels = LEVEL_BASE.concat(state.statuses.out);
    for (const rec of Object.values(state.items)) if (newerMark(rec)) moved += 1;
    moved += giveBack(state, levels);
    for (const [old, id] of aliases) {
      let rec = state.items[old];
      if (!rec) continue;
      if (mergedAliases.has(old))
        rec = Object.assign({}, rec, {
          nfm: false,
          nfm_at: null,
          moved_from: list(rec.moved_from).filter((o) => o !== id).concat([old]).slice(-MAX_MOVED),
        });
      const cur = state.items[id];
      state.items[id] = cur ? combineRecords(cur, rec, levels) : rec;
      delete state.items[old];
      moved += 1;
    }
    // the marks of a program's grant go along, also those of a folded copy: it is one trip
    for (const [old, id] of aliases) {
      const rec = state.items[GRANT + old];
      if (!rec) continue;
      const cur = state.items[GRANT + id];
      state.items[GRANT + id] = cur ? combineRecords(cur, rec, levels) : rec;
      delete state.items[GRANT + old];
      moved += 1;
    }
    // a word on one date of an event is kept with the event's id, as that date will go
    for (const [id, rec] of Object.entries(state.items)) {
      const event = byId.has(id) && byId.get(id).series;
      if (!event || rec.series || !(rec.nfm || rec.worth_at)) continue;
      rec.series = event;
      moved += 1;
    }
    return moved + ORDER.follow(state.order, aliases);
  }

  // ---- saved items that match nothing ----------------------------------------------------
  //
  // After followFormerIds, a record whose id is no current item, no former or merged id of
  // one and no entry of yours is an orphan: the program was dropped, or the id changed in a
  // way the item does not list. It is never deleted silently; the Status page lists it
  // ("N saved items no longer match anything") and you forget it there, or leave it.
  // Nothing is an orphan while the data or the saved state is not trustworthy: no items (the
  // data failed to load), an unreadable state, or a server answer still to come.
  function orphanRecords() {
    if (
      store.locked ||
      !byId.size ||
      store.sync === "pending" ||
      store.sync === "error"
    )
      return [];
    const mine = new Set(store.state.manual.map((m) => m.id));
    return (
      Object.keys(store.state.items)
      // kit:<file> and grant:<program> records are the To do page's own (their done marks): never orphans
        .filter(
          (id) => !byId.has(id) && !mine.has(id) && !/^(?:kit|grant):/.test(id),
        )
        .filter((id) => !EVENTS.speaks(store.state.items[id])) // a date that is over, of an event still listed
      .sort()
        .map((id) => ({ id, rec: store.state.items[id] }))
    );
  }

  function orphanSummary(rec) {
    const bits = [];
    if (rec.level) bits.push("status: " + rec.level);
    if (rec.app) bits.push("application: " + rec.app);
    if (rec.star) bits.push("starred");
    if (rec.nfm) bits.push("not doing");
    if (rec.note) bits.push("note: " + truncate(rec.note, 60));
    const days = Object.values(rec.dates || {}).sort();
    if (days.length)
      bits.push("last change " + days[days.length - 1].slice(0, 10));
    return bits.length ? bits.join(" · ") : "an empty record";
  }

  // P11 (DESIGN.md 43): what an old saved item was, in words. The pipeline writes what it
  // last knew of each orphan into data.orphans (atelier.orphans.orphan_notes): the name and
  // kind from an earlier state file, the checked one-liner, and a move only with evidence (the
  // people dedupe folded the id into one person, or exactly one person has the same name).
  function orphanNote(id) {
    const all = data && isObj(data.orphans) ? data.orphans : null;
    const n = all && own(all, id) && isObj(all[id]) ? all[id] : {};
    const str = (v) => (typeof v === "string" ? clean(v).trim() : "");
    const to = str(n.move_to);
    return {
      name: str(n.name),
      kind: ["person", "program"].includes(n.kind) ? n.kind : "",
      line: str(n.one_liner),
      moveTo: to && to !== id && byId.has(to) ? byId.get(to) : null,
      evidence: str(n.evidence),
    };
  }

  // A record that keeps nothing of yours (an old star_at with the star off): not listed, not
  // counted, never written: it says nothing to forget.
  function savesNothing(rec) {
    return !(
      rec.level ||
      rec.app ||
      rec.star ||
      rec.nfm ||
      rec.note ||
      rec.done ||
      rec.follow ||
      rec.due ||
      rec.mine_fit != null
    );
  }

  const listedOrphans = () =>
    orphanRecords().filter((o) => !savesNothing(o.rec));

  const isoDay = (v) => {
    const d = typeof v === "string" ? new Date(v) : null;
    return d && !isNaN(d) ? fmtShort(d) : "";
  };

  // "starred", "email status ‘replied’ · set Dec 17", then the name and one-liner it had.
  function orphanWhat(rec, note) {
    const bits = [];
    if (rec.star) bits.push("starred");
    if (rec.level) {
      const word = OUT_WORDS[rec.level] || rec.level;
      const set = isoDay((rec.dates || {})[rec.level]);
      bits.push(
        (note.kind === "program" ? "status ‘" : "email status ‘") +
          word +
          "’" +
          (set ? " · set " + set : ""),
      );
    }
    if (rec.app) bits.push("application ‘" + (APP_WORDS[rec.app] || rec.app) + "’");
    if (rec.nfm) bits.push("marked not doing");
    if (rec.done) bits.push("marked done");
    if (rec.mine_fit != null) bits.push("your fit " + rec.mine_fit + " of 5");
    if (rec.follow || rec.due) bits.push("a date of yours");
    if (rec.note) bits.push("note: " + truncate(rec.note, 60));
    if (note.name) bits.push(note.name);
    if (note.line) bits.push(note.line);
    return bits.join(" · ");
  }

  // What a move carries, in the words of the offer: "the star", "the email status", "it".
  function movedWhat(rec) {
    const kinds = [
      rec.star && "the star",
      rec.level && "the email status",
      rec.app && "the application",
      rec.note && "the note",
    ].filter(Boolean);
    return kinds.length === 1 ? kinds[0] : "it";
  }

  // P11 QA: where the cursor goes when an old saved item leaves the list (moved or forgotten):
  // the next one, else the one before, else the fold's heading; never back to the page's top.
  function orphanNeighbours(id) {
    const ids = listedOrphans().map((o) => o.id);
    const at = ids.indexOf(id);
    const near = [ids[at + 1], ids[at - 1]].filter(Boolean);
    return near.map((x) => "orphan-" + x).concat(["h-orphans"]);
  }

  // Enter on an old saved item with evidence: its record joins the person's (one state PUT).
  function moveOrphan(id) {
    const o = listedOrphans().find((x) => x.id === id);
    const note = o ? orphanNote(id) : null;
    if (!o || !note.moveTo)
      return say(
        "Nothing ties this to a current row, so it stays until you forget it: d forgets it.",
      );
    const next = orphanNeighbours(id);
    const to = note.moveTo;
    const what = movedWhat(o.rec);
    pushUndo("move a saved item");
    const cur = store.state.items[to.id];
    store.state.items[to.id] = cur ? combineRecords(cur, o.rec) : o.rec;
    delete store.state.items[id];
    store.save();
    rerenderLists();
    renderToolbar();
    if (ui.tab === "status") renderStatus(true, next);
    renderStrip(); // the band counts what lost its row
    renderKeys();
    say("Moved " + what + " to " + clean(to.title) + ".");
  }

  // Forgotten records are kept in this browser (not in the shared state), so an undo is never
  // the only way back: the Status page lists them with "restore".
  const FORGOTTEN_KEY = "atelier.forgotten.v1";
  const MAX_FORGOTTEN = 50;

  function forgottenRecords() {
    try {
      const raw = JSON.parse(storage.readLocal(FORGOTTEN_KEY) || "[]");
      return (Array.isArray(raw) ? raw : []).filter(
        (f) => isObj(f) && typeof f.id === "string" && isObj(f.rec),
      );
    } catch (e) {
      return [];
    }
  }

  function writeForgotten(list_) {
    try {
      window.localStorage.setItem(
        FORGOTTEN_KEY,
        JSON.stringify(list_.slice(-MAX_FORGOTTEN)),
      );
    } catch (e) {
      // not kept: the page's own undo still works
    }
  }

  function restoreForgotten(id) {
    const kept = forgottenRecords();
    const f = kept.find((x) => x.id === id);
    if (!f) return;
    let rec = null;
    try {
      rec = validateState({
        version: STATE_VERSION,
        items: { [id]: f.rec },
        manual: [],
        statuses: serialise(store.state).statuses || {},
      }).items[id];
    } catch (e) {
      rec = null;
    }
    if (!rec) return say("That saved item could not be restored.", true);
    pushUndo("restore a saved item");
    const cur = store.state.items[id];
    store.state.items[id] = cur ? combineRecords(cur, rec) : rec;
    store.save();
    writeForgotten(kept.filter((x) => x.id !== id));
    say("Restored the saved item.");
    renderToolbar();
    // P11 QA: the cursor follows the item back into the list
    if (ui.tab === "status") renderStatus(true, ["orphan-" + id, "h-orphans"]);
    renderStrip();
    renderKeys();
  }

  function forgetOrphan(id) {
    if (!orphanRecords().some((o) => o.id === id)) return;
    const next = orphanNeighbours(id);
    pushUndo("forget a saved item");
    writeForgotten(
      forgottenRecords()
        .filter((x) => x.id !== id)
        .concat([
          { id, rec: store.state.items[id], at: new Date().toISOString() },
        ]),
    );
    delete store.state.items[id];
    store.save();
    say(
      "Forgot the saved item. It stays listed below; Enter on it restores it.",
    );
    renderToolbar();
    if (ui.tab === "status") renderStatus(true, next);
    renderStrip();
    renderKeys();
  }

  function profileOf(item) {
    return isObj(item.profile) ? item.profile : null;
  }

  function extrasOf(item) {
    return isObj(item.extras) ? item.extras : null;
  }

  function list(v) {
    return Array.isArray(v) ? v : [];
  }

  function prestigeOf(item) {
    const x = extrasOf(item);
    const p = x ? x.prestige : null;
    return typeof p === "number" && Number.isFinite(p)
      ? Math.max(0, Math.min(1, p))
      : null;
  }

  function truncate(text, max) {
    const t = clean(text);
    return t.length > max ? t.slice(0, max - 1).trimEnd() + "…" : t;
  }

  function firstLine(text) {
    return cleanNote(text).split("\n")[0];
  }

  // ---- the row's explanation -------------------------------------------------------------
  //
  // Only the pipeline's checked one-liner (profile.one_liner with its one_liner_key, written
  // by enrich/one_liner.py), else a quiet "—". No template ("Works on …") and no sentence
  // cut out of the summary: those read as filler (v7). The summary itself is in the panel.
  function cap(s) {
    return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
  }

  function profileLine(item) {
    const p = profileOf(item);
    return p && p.one_liner_key && typeof p.one_liner === "string" ? clean(p.one_liner).trim() : "";
  }

  // No profile line yet: the fit rating's own words on their AI work, when it named any and
  // did not call its evidence thin. It is the rater's text, so it is shown marked as AI.
  // DESIGN 56: only when they do such work. "No AI work described" says what somebody does not do,
  // and stood on 1,400 rows: there the line is what the rating's reason says of the work itself.
  function ratingLine(item) {
    if (ownLine(item)) return "";
    const e = evOf(item);
    if (!e || e.insufficient === true) return "";
    const ai = aiRoleOf(item) ? clean(e.ai_evidence || "").replace(MISSING, "").trim() : "";
    const does = workLine(e.why);
    return NO_WORK.test(ai) || (does && isTitle(ai)) ? does : ai || does;
  }
  // A paper's title ("Can Large Agents Learn to Trust?") names a result, not what somebody does:
  // most of its longer words are capitalized.
  function isTitle(text) {
    const words = text.split(/\s+/).filter((w) => /^[^a-z]*[a-z-]{4,}/i.test(w));
    return words.length > 2 && words.filter((w) => /^[^a-z]*[A-Z]/.test(w)).length > words.length * 0.6;
  }
  const RATING_LINE_NOTE = "From the fit rating (AI)";

  // The part of a rating's reason that says what the person works on: without the clause on what
  // is missing ("with no AI angle described"), without how close it is to you ("only a loose link
  // to …", which the panel's "Why they fit" keeps) and without a first "Studies" or "Works on".
  // "" when nothing about the work is left ("Only a department listing").
  const NO_WORK = /^(only|no|not|none|nothing|there is|too little|listed|unclear|unknown|insufficient|just)(?![-\w])/i;
  const MISSING =
    /[,;:]?\s*(?:\b(?:and|but|though|although|with|yet|has|have|shows?|while)\s+)*\b(?:no|not|without|nothing|neither|lacks?|lacking)\b(?=[^.;]*\b(?:AI|ML|comput\w*|machine|modell?\w*|described|mentioned|stated|shown|listed|mind|angle|overlap|link|connection|tie|agents?|interests?|evidence)\b)[^.;]*/gi;
  const CLOSENESS = /\b(only|loose|loosely|touch|touches|touching|links?|ties?|angle|little AI|near|one step from|brush(es)?|overlaps?)\b/i;
  const FILLER = /^(?:(?:mainly|primarily|also|currently)\s+)?(?:studies|works (?:on|in)|researches|writes (?:on|about)|investigates|examines|explores|focuses on)\s+/i;
  function workLine(why) {
    const text = clean(why || "").replace(/\s+/g, " ").trim();
    if (!text || NO_WORK.test(text)) return "";
    const parts = text.replace(MISSING, "").split(";").map((t) => t.trim());
    const kept = parts.filter((t, i) => !i || (t.split(" ").length > 1 && !CLOSENESS.test(t)));
    const line = kept.join("; ").replace(FILLER, "").replace(/^[\s,;:.]+|[\s,;:.]+$/g, "");
    return line.length < 4 || NO_WORK.test(line) ? "" : cap(line);
  }

  // The person's own line: the directory's sentence, else the profile's checked one-liner. A line
  // that is only a paper's title (a profile nobody wrote yet) gives way to the rating's words.
  function ownLine(item) {
    const said = clean(item.works_on || "").trim();
    return said || (stubProfile(profileOf(item)) ? "" : profileLine(item));
  }

  function research(item) {
    return ownLine(item) || ratingLine(item) || profileLine(item) || "—";
  }

  function areasOf(item) {
    if (item.manual) return [];
    const p = profileOf(item);
    const tags = p && list(p.tags).length ? p.tags : list(item.fields);
    return tags.map(clean).filter(Boolean);
  }

  // Only a plain address is offered to copy (no ?, &, #, %, spaces: nothing rides along with it).
  const EMAIL_RE =
    /^[A-Za-z0-9._+-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$/;

  function addressOk(email) {
    return EMAIL_RE.test(email) && email.length <= 254;
  }

  function emailOf(item) {
    const p = profileOf(item);
    const co = isObj(item.contacts) ? item.contacts : null;
    // a researched address only when no page or profile gives one
    return clean((p && p.email) || item.contact_email || (co && co.research_email) || "");
  }

  // The address came only from AI research (no page or profile gives one): shown marked.
  function emailResearched(item) {
    const p = profileOf(item);
    return !clean((p && p.email) || item.contact_email || "") && !!emailOf(item);
  }

  // ---- an address copies and never opens mail (DESIGN 62) ----------------------------------
  //
  // One button for every place an address stands: data-address is what lands on the clipboard, and
  // the word "copied" stands on it for a moment, as on the "to Docs" cell. In a cell the word takes
  // the place of the mark; in the panel it stands beside the address, which stays readable.
  const ADDRESS_SAID_MS = 1800;
  const addressSaid = { address: "", timer: 0 };

  function addressButton(address, face, found) {
    const b = el("button", "cell-link addr");
    b.type = "button";
    b.dataset.address = address;
    b.dataset.face = face || "";
    if (found) b.dataset.found = "1";
    b.setAttribute("aria-label", "Copy " + address + (found ? " (AI research, unverified)" : ""));
    return fillAddress(b);
  }

  function fillAddress(b) {
    const said = addressSaid.address === b.dataset.address;
    b.classList.toggle("is-copied", said);
    if (!b.dataset.face)
      b.replaceChildren(b.dataset.address, ...(said ? [" ", el("span", "lk-note", "copied")] : []));
    else if (said) b.replaceChildren("copied");
    else b.replaceChildren(b.dataset.face, ...(b.dataset.found ? [el("span", "lk-mark", RESEARCH_MARK)] : []));
    return b;
  }

  function refillAddresses() {
    for (const b of document.querySelectorAll("[data-address]")) fillAddress(b);
  }

  function copyAddress(address, found) {
    putPlain(address).then(
      () => {
        clearTimeout(addressSaid.timer);
        addressSaid.address = address;
        addressSaid.timer = setTimeout(() => {
          addressSaid.address = "";
          refillAddresses();
        }, ADDRESS_SAID_MS);
        refillAddresses();
        toast("Copied " + address + (found ? " (AI research, unverified)" : ""));
      },
      () => say("Could not copy (the browser refused).", true),
    );
  }

  // The address as text, in the panel: a button when it is plain, else only its words.
  function addressNode(address, found) {
    if (!addressOk(address)) return el("span", "nolink", address);
    return el("span", "link").appendChild(addressButton(address, "", found)).parentNode;
  }

  // The address of a person in their row's links: ``face`` is the mark or word that stands there.
  function addressSlot(item, face) {
    const slot = el("span", "slot slot-email");
    const address = item ? emailOf(item) : "";
    if (addressOk(address)) {
      const b = stop(addressButton(address, face, emailResearched(item)), "email", "address");
      if (face === LINK_GLYPH.email) b.classList.add("glyph");
      slot.appendChild(b);
    }
    return slot;
  }

  // The person's lab link: the one the site chose (a link printed on their own pages comes
  // before the AI profile's, which comes before one found only by a web search), else the
  // profile's. Older data has no chosen link.
  function labLink(item) {
    if (item.manual) return null;
    if (own(item, "lab_url")) return clean(item.lab_url || "") || null;
    const p = profileOf(item);
    return (p && p.lab_url) || null;
  }

  // The lab's name as its own page titles it (cleaned by the pipeline); nothing when it is not
  // known: a name is never made up from a link or a department.
  function labName(item) {
    return item.manual ? "" : clean(item.lab_name || "").trim();
  }

  const LAB_UNVERIFIED = "unverified (found by search)";
  const LAB_RESEARCHED = "from lab-site research"; // flagged until a crawl verifies it
  // a link on their page whose text is a lab's name: nothing there says the lab is theirs
  const LAB_ONLY_NAMED = "unconfirmed (named on profile page)";

  // Whether the lab link is flagged as not checked: ``item.lab_flag`` (set by the lab crawl
  // when a link looks wrong) or a link nothing confirms is theirs.
  function labUnverified(item) {
    if (item.manual) return false;
    if (clean(item.lab_flag || "")) return true;
    const url = labLink(item);
    const m = isObj(item.link_status) ? item.link_status : null;
    return Boolean(
      url && m && own(m, url) && [LAB_UNVERIFIED, LAB_RESEARCHED, LAB_ONLY_NAMED].includes(m[url]),
    );
  }

  function siteOf(item) {
    if (item.manual) return item.url ? { url: item.url, label: "link" } : null;
    const lab = labLink(item);
    if (lab) return { url: lab, label: "lab" };
    if (item.contact_url) return { url: item.contact_url, label: "faculty" };
    return null;
  }

  function searchText(item) {
    const id = clean(item.id);
    const note = store.rec(id).note;
    if (item.manual)
      return [item.title, item.url, item.kind, note]
        .map(clean)
        .join(" ")
        .toLowerCase();
    const p = profileOf(item) || {};
    const x = extrasOf(item) || {};
    return [
      item.title,
      labWords(item),
      labOnlyNamed(item),
      item.why_match,
      item.contact_name,
      item.term,
      emailOf(item),
      x.title,
      note,
      item.type === "lab" ? "" : oppTypeWord(item, true),
    ]
      .concat(
        list(item.fields),
        list(item.restrictions),
        list(item.recent_works),
        list(item.departments),
        list(p.tags),
        [p.summary, p.own_words],
      )
      .map(clean)
      .join(" ")
      .toLowerCase();
  }

  // Manual entries as row objects shaped enough like items for the renderers.
  function manualItems() {
    return store.state.manual.map((m) => ({
      id: m.id,
      manual: true,
      title: m.title,
      kind: m.kind,
      url: m.url,
      added: m.added,
      type: m.kind === "person" ? "lab" : m.kind === "other" ? "other" : m.kind,
    }));
  }

  function findItem(id) {
    return byId.get(id) || manualItems().find((m) => m.id === id) || null;
  }

  function isFacultyItem(item) {
    return item.manual ? item.kind === "person" : item.type === "lab" || isLab(item);
  }

  // ---- UI state --------------------------------------------------------------------------

  const IS_MAC = /Mac|iPhone|iPad/i.test(
    navigator.platform || navigator.userAgent || "",
  );
  const MOD = IS_MAC ? "⌘" : "Ctrl";
  const BG_HINT =
    MOD + (IS_MAC ? "⏎" : "+Enter") + " or " + MOD + "-click: background tab";
  const PAGE_PAD = 32; // #views padding-left + padding-right (style.css)

  // The cursor before a search began from an empty box, for Esc to return to (clearSearch). Up here,
  // because the page draws once before the search box is set up when its data did not load.
  let searchFrom = null;
  let searchSession = false;
  // The list's width the page was last laid out for (togglePanel, and the observer of its size).
  let viewsW = -1;
  const ui = {
    tab: "people",
    lens: "", // the newest focused lens id ("" = none): the one the topics column and panel explain
    focus: [], // focused lens ids: their matches float to the top, nothing is hidden
    narrow: false, // "only these": People and Starred list just the focused matches
    loose: false, // the "loosely related" rows of a search are listed
    pin: true, // v20: starred people first by default (p turns it off); saved in prefs; Opportunities pins its own
    panel: false, // right-hand detail panel
    sort: { people: null, deadlines: null }, // null = the default for the context
    nav: {},
    headerCol: new Map(), // header row element -> last index used there
    fit: {}, // tab -> the columns and widths it was drawn with (to re-render only when they change)
    cols: {}, // tab -> the visible column keys (to re-render only when they change)
    count: {}, // tab -> the "x of y" sentence for the strip
    talks: false, // talks matching your lenses, listed in Deadlines (t)
    firstYear: false, // Opportunities: only rows whose page says first-years can apply (y)
    funded: false, // Opportunities' Funded tab: what pays for travel, a stipend, housing or credits
    only: null, // Starred narrowed to the people behind one program: {ids, label}
    tier: "", // "" | "5" | "4" | "3": the toolbar's fit filter, that fit and up
    due: false, // People narrowed to the follow-ups that are due
    meaning: null, // search by meaning: {query, status, terms, note} (never saved)
    unprofiled: false, // the folded "not profiled yet" row is open
    outside: false, // the "not current UChicago faculty" group is open
    ndOpen: {}, // v18: tab -> its folded "Not doing" section is listed
    dlFold: {}, // Opportunities: "undated" | "next" | "passed" -> that fold is not as it starts
    sought: "", // the program a jump went to: a talk the list leaves out is there for it
    oppSee: "everything", // Opportunities and Funded: "everything" | "starred" (p), never saved
    starPast: {}, // "deadlines" | "funded" -> that tab's "starred have passed" fold is listed
    starHid: {}, // "deadlines" | "funded" -> the search under which you folded it again
    ai: "any-ai", // People area filter, AI involvement: any-ai | any | builds | studies | uses
    field: "", // People area filter, field ("" = any)
    openLabs: new Set(), // lab rows that are expanded
    rs: null, // Research: what is listed and how (AtlrResearchState, plus the Starred tab's own `see`)
    rsBack: "labs", // what "see starred" goes back to
    rsShut: new Set(), // the groups closed under this search or filter (they all open for it)
    rsFolds: new Set(), // the counted folds at the page's end that are listed
    labs: false, // People: labs first (g), one row per named lab; saved in prefs
    detailMore: false, // the details panel's "More" fold is open
    cantOpen: false,
    missedOpen: false, // Applications: the "Closed — missed" fold is listed // Email list: the "Can't email yet" fold is listed
  };
  for (const t of TABS)
    ui.nav[t] = { rowKey: null, rowIndex: 0, colKey: DEFAULT_COL[t] };

  const panel = (name) => $("panel-" + name);
  const sortKind = (tab) => (tab === "deadlines" ? "deadlines" : "people");

  function words() {
    return $("search").value.toLowerCase().split(/\s+/).filter(Boolean);
  }

  function isStarred(item) {
    return store.rec(clean(item.id)).star;
  }

  // ---- lenses ----------------------------------------------------------------------------
  //
  // A lens is a named list of topics. A person "hits" a topic when one of their own topic tags
  // equals it or contains it as whole words ("qubits" hits "superconducting qubits"). That is
  // the whole rule: no weights, no score. Lenses are part of the saved state (state.lenses):
  // they reach the local server with the same If-Match flow as your tracking, so they survive a
  // browser reset, and two tabs merge them like any other change. Absent means the defaults.
  // Lenses saved by an earlier build under their own key (LENS_KEY) are taken over once; that
  // key itself is never changed, and LENS_DONE_KEY records that a lens list has been saved
  // since, so a later state without lenses shows the defaults instead of the old key again.

  const LENS_KEY = "atelier.lenses.v1";
  const LENS_DONE_KEY = "atelier.lenses.v1.adopted"; // set once a lens list has been saved
  // Broad, generic lenses for a first visit; your own are kept in the saved state.
  const DEFAULT_LENSES = [
    {
      id: "quantum",
      name: "Quantum",
      topics: [
        "quantum computing",
        "quantum information",
        "quantum sensing",
        "quantum engineering",
        "qubits",
        "quantum materials",
        "quantum simulation",
        "quantum optics",
      ],
    },
    {
      id: "ml",
      name: "ML & AI",
      topics: [
        "machine learning",
        "artificial intelligence",
        "deep learning",
        "natural language processing",
        "language models",
        "computer vision",
        "reinforcement learning",
        "representation learning",
      ],
    },
    {
      id: "life",
      name: "Life sciences",
      topics: [
        "neuroscience",
        "biology",
        "genomics",
        "biophysics",
        "ecology",
        "immunology",
      ],
    },
    {
      id: "humanities",
      name: "Humanities",
      topics: [
        "philosophy",
        "history",
        "literature",
        "linguistics",
        "art history",
        "music",
      ],
    },
  ];

  const LENS_MAX = 30; // LENS_LIMITS["lenses"] in server.py

  function validateLenses(raw) {
    if (!Array.isArray(raw) || raw.length > LENS_MAX)
      throw new Error("smart filters must be a short list");
    const out = [];
    const ids = new Set();
    for (const l of raw) {
      if (!isObj(l)) throw new Error("a smart filter is not an object");
      onlyKeys(l, ["id", "name", "interest", "topics"], "smart filter");
      checkKey(l.id, "smart filter id");
      if (ids.has(l.id)) throw new Error("duplicate smart filter id");
      ids.add(l.id);
      const name = clean(checkStr(l.name, 40, "smart filter name")).trim();
      if (!name) throw new Error("a smart filter has no name");
      if (!Array.isArray(l.topics) || l.topics.length > 40)
        throw new Error("smart filter topics must be a short list");
      const topics = l.topics
        .map((t) =>
          clean(checkStr(t, 60, "topic"))
            .trim()
            .toLowerCase(),
        )
        .filter(Boolean);
      // a smart filter also keeps what you typed (docs/smart-filters-api.md, section 4)
      const interest = own(l, "interest")
        ? clean(checkStr(l.interest, 60, "smart filter interest")).trim()
        : "";
      const lens = { id: l.id, name };
      if (interest) lens.interest = interest;
      lens.topics = Array.from(new Set(topics));
      out.push(lens);
    }
    return out;
  }

  // ---- the You page's saved edits: fit (interests, exclusions) and the story bank ----------
  //
  // state.fit (optional) = { interests: [{ id, name, topics }], exclude: [text] } overrides
  // fit.toml's lists (data.fit) for tiers in this browser; state.stories = [{ id: "story:...",
  // title, text, added }] is the user's own writing, stored as typed and never generated.
  // Both mirror _fit and _stories in server.py.
  const FIT_EXCLUDE_MAX = 40; // YOU_LIMITS["exclude"]
  const STORIES_MAX = 200; // YOU_LIMITS["stories"]
  const STORY_TITLE_MAX = 120;
  const STORY_TEXT_MAX = 20000;
  const STORIES_TOTAL_MAX = 1500000; // YOU_LIMITS["total"]

  function validateExclusions(raw) {
    if (!Array.isArray(raw) || raw.length > FIT_EXCLUDE_MAX)
      throw new Error("exclusions must be a short list");
    const terms = raw
      .map((t) =>
        clean(checkStr(t, 60, "exclusion"))
          .trim()
          .toLowerCase(),
      )
      .filter(Boolean);
    return Array.from(new Set(terms));
  }

  function validateFit(raw) {
    if (!isObj(raw)) throw new Error("fit must be an object");
    onlyKeys(raw, ["interests", "exclude"], "fit");
    return {
      interests: validateLenses(raw.interests),
      exclude: validateExclusions(raw.exclude),
    };
  }

  function validateStories(raw) {
    if (!Array.isArray(raw) || raw.length > STORIES_MAX)
      throw new Error("stories must be a list");
    const ids = new Set();
    let total = 0;
    return raw.map((s) => {
      if (!isObj(s)) throw new Error("story is not an object");
      onlyKeys(s, ["id", "title", "text", "added"], "story");
      checkKey(s.id, "story id");
      if (!s.id.startsWith("story:") || ids.has(s.id))
        throw new Error("bad story id");
      ids.add(s.id);
      const title = clean(
        checkStr(s.title, STORY_TITLE_MAX, "story title"),
      ).trim();
      if (!title) throw new Error("story has no title");
      total += s.text.length;
      if (total > STORIES_TOTAL_MAX)
        throw new Error("the stories are too long together");
      return {
        id: s.id,
        title,
        text: cleanNote(checkStr(s.text, STORY_TEXT_MAX, "story text")),
        added: checkIso(s.added, "story date"),
      };
    });
  }

  const lenses = {
    defaults: validateLenses(DEFAULT_LENSES),
    get list() {
      return store.state.lenses || this.defaults;
    },
    set(list) {
      store.state.lenses = list;
      hitCache.clear();
      rowEpoch++;
      compiled.clear();
      store.save();
    },
  };

  // Lenses from the earlier build's own key, when ``state`` has none yet; true if taken over.
  function adoptLegacyLenses(state) {
    if (state.lenses || storage.readLocal(LENS_DONE_KEY)) return false;
    const raw = storage.readLocal(LENS_KEY);
    if (!raw) return false;
    try {
      state.lenses = validateLenses(JSON.parse(raw));
      return true;
    } catch (e) {
      say("Saved smart filters could not be read; using the defaults.", true);
      return false;
    }
  }

  function currentLens() {
    return ui.lens ? lenses.list.find((l) => l.id === ui.lens) || null : null;
  }

  // Focus (v13): the lenses you have focused. Their matches float to the top; nothing is hidden
  // unless "only these" is on. ``ui.lens`` stays the newest of them (the topics column, the
  // panel's "Matches" section), so those keep explaining one filter at a time.
  function focusLenses() {
    return ui.focus
      .map((id) => lenses.list.find((l) => l.id === id))
      .filter(Boolean);
  }

  function setFocusList(ids) {
    ui.focus = Array.from(new Set(ids));
    ui.lens = ui.focus.length ? ui.focus[ui.focus.length - 1] : "";
    if (!ui.focus.length) ui.narrow = false;
  }

  // Whether the item matches any focused lens (the union).
  function inFocus(item) {
    return focusLenses().some((l) => lensHits(item, l).length > 0);
  }

  function focusNames() {
    return focusLenses()
      .map((l) => l.name)
      .join(" + ");
  }

  // ---- fit tiers (core / maybe / off-topic) ----------------------------------------------
  //
  // atelier.fit decides them at build time from fit.toml (item.fit_tier, item.fit_why; the
  // config is data.fit). Your edits on the You page (state.fit) replace the interests and
  // exclusions, so this page re-applies the same rules to the item's search blob plus its
  // description: core = an interest and no exclusion; off-topic = an exclusion and no interest;
  // maybe = both, or neither. tierOf must give the answers of atelier.fit.tier_of (a headless
  // test compares them for every item). Tiers are "rule-based" until a later AI pass, and
  // they never hide anything unless you pick a tier in the toolbar's fit menu.

  const FIT_RAW =
    isObj(data && data.fit) && Array.isArray(data.fit.interests)
      ? data.fit
      : null;
  const FIT_DEFAULTS = FIT_RAW
    ? ((fit) => {
    try {
          return {
            interests: validateLenses(fit.interests),
            exclude: validateExclusions(
              Array.isArray(fit.exclusions) ? fit.exclusions : [],
            ),
          };
    } catch (e) {
      return null; // a config the page cannot read: tiers stay off
    }
      })(FIT_RAW)
    : null;
  const FIT = FIT_DEFAULTS ? FIT_RAW : null;
  const TIERS = ["core", "maybe", "off-topic"];
  const TIER_RANK = { core: 0, maybe: 1, "off-topic": 2 };
  const TIER_NOTE = {
    core: "a specific interest in their own topic tags, title or description, no exclusion",
    maybe:
      "only a broad topic, a passing mention, both an interest and an exclusion, or neither",
    "off-topic": "matches an exclusion and no interest",
  };

  // The normalisation and plural forms are the smart filters' (smart.js, atelier.search_index).
  const normText = (text) => SMART.normalize(clean(text));
  const termForms = (term) => SMART.variants(term);

  // The item's own words (tags, one-liner, title, department, description) and everything
  // (adding summary, lab page and paper titles), as atelier.fit._texts.
  const STRONG_SOURCES = ["tag", "one_liner", "title", "department"];
  // Tags only an OpenAlex topic search put on the item that fewer than fit.toml's
  // search_tag_support other places mention count as a passing mention (as
  // atelier.fit._unsupported_search_tags).
  const FIT_SUPPORT =
    FIT && Number.isInteger(FIT.search_tag_support)
      ? FIT.search_tag_support
      : 0;
  function weakSearchTags(item, blob) {
    if (FIT_SUPPORT <= 0 || !own(blob, "tag") || !Array.isArray(item.sources))
      return [];
    const searched = new Set(
      item.sources
        .filter((s) => typeof s === "string" && s.startsWith("OpenAlex: "))
        .map((s) => normText(s.slice("OpenAlex: ".length))),
    );
    const tags = String(blob.tag)
      .split(" | ")
      .filter((t) => searched.has(t));
    if (!tags.length) return [];
    const others = [normText(item.description)];
    for (const k of Object.keys(blob))
      if (k !== "tag") others.push(...String(blob[k]).split(" | "));
    return tags.filter(
      (t) =>
        others.filter((seg) =>
          termForms(t).some((f) => (" " + seg + " ").includes(" " + f + " ")),
        ).length < FIT_SUPPORT,
    );
  }

  function fitTexts(item) {
    const raw = isObj(item.search_blob) ? item.search_blob : {};
    const blob = Object.assign({}, raw);
    const weak = weakSearchTags(item, raw);
    if (weak.length)
      blob.tag = String(raw.tag)
        .split(" | ")
        .filter((t) => !weak.includes(t))
        .join(" | ");
    const strong = STRONG_SOURCES.filter((k) => own(blob, k)).map((k) =>
      String(blob[k]),
    );
    strong.push(normText(item.description));
    const rest = Object.keys(blob)
      .filter((k) => !STRONG_SOURCES.includes(k))
      .map((k) => String(blob[k]))
      .concat(weak.slice().sort());
    const pad = (parts) => " " + parts.filter(Boolean).join(" | ") + " ";
    return [pad(strong), pad(strong.concat(rest))];
  }

  function hitTerms(terms, text) {
    const seen = new Set();
    const out = [];
    for (const t of terms) {
      const n = normText(t);
      if (!n || seen.has(n)) continue;
      seen.add(n);
      if (termForms(t).some((f) => text.includes(" " + f + " "))) out.push(n);
    }
    return out;
  }

  function firstInterest(interests, text) {
    for (const i of interests) {
      const hit = hitTerms(i.topics, text);
      if (hit.length) return { name: i.name, term: hit[0] };
    }
    return null;
  }

  // Broad interests (fit.toml's ``broad``, matched by name) never make an item core alone.
  const BROAD = new Set(
    FIT && Array.isArray(FIT.broad)
      ? FIT.broad.map((b) => String(b).toLowerCase())
      : [],
  );

  function ruleTier(item, interests, exclude) {
    const [strong, everything] = fitTexts(item);
    const specific = interests.filter((i) => !BROAD.has(i.name.toLowerCase()));
    const main = firstInterest(specific, strong);
    const generic = main ? null : firstInterest(interests, strong);
    const passing =
      main || generic ? null : firstInterest(interests, everything);
    const interest = main || generic || passing;
    const ex = hitTerms(exclude, everything);
    if (main && !ex.length)
      return { tier: "core", why: main.name + ": " + main.term };
    if (ex.length && !interest)
      return { tier: "off-topic", why: ex[0] + ", with no interest matched" };
    if (interest && ex.length)
      return { tier: "maybe", why: interest.name + ", but also " + ex[0] };
    if (generic)
      return {
        tier: "maybe",
        why: generic.name + ": " + generic.term + ", a broad topic on its own",
      };
    if (interest)
      return {
        tier: "maybe",
        why:
          interest.name +
          ": " +
          interest.term +
          ", only in the summary or papers",
      };
    return { tier: "maybe", why: "no interest or exclusion matched" };
  }

  const tierCache = new Map();
  const fitCfg = {
    defaults: FIT_DEFAULTS || { interests: [], exclude: [] },
    get edited() {
      return Boolean(store.state.fit);
    },
    get cur() {
      return store.state.fit || this.defaults;
    },
    set(next) {
      store.state.fit = next;
      tierCache.clear();
      rowEpoch++;
      store.save();
    },
    reset() {
      store.state.fit = null;
      tierCache.clear();
      rowEpoch++;
      store.save();
    },
  };

  // {tier, why} for a person or program, or null (no fit.toml, or an entry you added).
  function tierInfo(item) {
    if (!FIT || item.manual) return null;
    if (!fitCfg.edited)
      return TIERS.includes(item.fit_tier)
        ? { tier: item.fit_tier, why: clean(item.fit_why) }
        : null;
    const id = clean(item.id);
    let t = tierCache.get(id);
    if (!t) {
      t = ruleTier(item, fitCfg.cur.interests, fitCfg.cur.exclude);
      tierCache.set(id, t);
    }
    return t;
  }

  const tierOfItem = (item) => (tierInfo(item) || {}).tier || "";
  const isOffTopic = (item) => tierOfItem(item) === "off-topic";
  // D033: one scale. The toolbar's filter speaks in the numbers the fit column shows, 1 to 5: yours,
  // else the AI's; a program's 0 to 3 rating is placed on it as the order places yours (relevance),
  // and a row nothing has rated counts as the rules place it (RULE_FIT, rounded down).
  const FIT_STEPS = [
    ["5", "5"],
    ["4", "4 and up"],
    ["3", "3 and up"],
  ];
  const fitStepWords = (v) => (FIT_STEPS.find((s) => s[0] === v) || ["", "any"])[1];
  function fitNumber(item) {
    const f = shownFit(item);
    if (f) return f.n;
    const r = isThin(item) ? null : ratingOf(item);
    if (r) return Math.round(r.score / 0.75) + 1;
    const t = tierOfItem(item);
    return t ? Math.floor(RULE_FIT[t]) : 0;
  }
  const passTier = (item) => !ui.tier || fitNumber(item) >= Number(ui.tier);

  function tierCounts(list) {
    const out = { core: 0, maybe: 0, "off-topic": 0 };
    for (const i of list) {
      const t = tierOfItem(i);
      if (t) out[t]++;
    }
    return out;
  }

  // Matching is atelier.search_index's, ported in smart.js: a term hits when it appears as
  // whole words (with simple plurals) in any part of the item's search_blob: topics, one-liner,
  // paper titles, summary, lab page, title, department. Each hit says where.
  const SMART = window.AtelierSmart;
  const compiled = new Map(); // lens id -> compiled terms
  const blobs = new WeakMap(); // item -> its checked search_blob

  // The item's search_blob, with only known keys holding text; older data has none, so a blob
  // is made from its topics, title and departments (the same normalised form).
  function blobOf(item) {
    let b = blobs.get(item);
    if (b) return b;
    b = Object.create(null);
    const raw = item.search_blob;
    if (isObj(raw)) {
      for (const k of SMART.SOURCES)
        if (own(raw, k) && typeof raw[k] === "string") b[k] = raw[k];
    } else {
      const join = (xs) => xs.map(SMART.normalize).filter(Boolean).join(" | ");
      const tag = join(areasOf(item));
      const title = join([item.type === "lab" ? "" : clean(item.title)]);
      const dept = join(list(item.departments).map(clean));
      if (tag) b.tag = tag;
      if (title) b.title = title;
      if (dept) b.department = dept;
    }
    blobs.set(item, b);
    return b;
  }

  function lensTerms(lens) {
    let c = compiled.get(lens.id);
    if (!c) {
      c = SMART.compile(lens.topics);
      compiled.set(lens.id, c);
    }
    return c;
  }

  const hitCache = new Map(); // lens id -> Map(item id -> hits [{term, where}])
  function lensHits(item, lens) {
    if (!lens || item.manual) return [];
    let m = hitCache.get(lens.id);
    if (!m) {
      m = new Map();
      hitCache.set(lens.id, m);
    }
    const id = clean(item.id);
    if (m.has(id)) return m.get(id);
    const hits = SMART.matchCompiled(lensTerms(lens), blobOf(item));
    m.set(id, hits);
    return hits;
  }

  function lensCount(lens) {
    return faculty.filter((i) => lensHits(i, lens).length).length;
  }

  // ---- search by meaning ------------------------------------------------------------------
  //
  // The search box stays instant keyword search. Cmd/Ctrl+Enter in it asks the local server
  // (POST /api/expand-search, atelier.meaning_search) for weighted related terms; people and
  // programs are then listed when any term (as whole words, simple plurals) is in their
  // name-free search blob, best score first. The terms are chips you can remove. Typing in the
  // box leaves the mode. Without the server or Claude the keyword search simply stays, with a
  // quiet note. ui.meaning = {query, status: loading | ready | note, terms: [{term, weight, off}],
  // note}; it is never saved.

  const meaningCache = new WeakMap(); // item -> {sig, result}
  const meaningWords = new Map(); // query -> the terms the server gave (this page only)

  function meaningTerms() {
    const m = ui.meaning;
    return m && m.status === "ready" ? m.terms.filter((t) => !t.off) : [];
  }

  function meaningSig() {
    const m = ui.meaning;
    return m && m.status === "ready"
      ? m.query +
          ":" +
          m.terms.map((t) => (t.off ? "-" : "") + t.term).join(",")
      : "";
  }

  // The mode is on while terms are ready, at least one is kept and the box still holds the query.
  function activeMeaning() {
    const m = ui.meaning;
    return Boolean(
      m &&
        m.status === "ready" &&
        meaningTerms().length &&
        SMART.normalize($("search").value) === m.query,
    );
  }

  // Whoever has every word you typed (any order, any field you can search, filler like
  // "people doing" dropped) is listed too, as if "your words" were one more term: by meaning
  // never finds fewer people than the keyword search does.
  const KEYWORD_BONUS = 1;

  // Each kept term with its specificity among the people on this page (see smart.js).
  let meaningCompiled = { sig: "", terms: [], words: [] };
  function meaningOf(item) {
    const sig = meaningSig();
    if (meaningCompiled.sig !== sig)
      meaningCompiled = {
        sig,
        terms: SMART.weighDocs(
          SMART.compileWeighted(meaningTerms()),
          faculty.map(blobOf),
        ),
        words: SMART.contentWords(ui.meaning ? ui.meaning.query : ""),
      };
    const hit = meaningCache.get(item);
    if (hit && hit.sig === sig) return hit.result;
    let result = { score: 0, hits: [] };
    if (!item.manual) {
      result = SMART.score(meaningCompiled.terms, blobOf(item));
      const w = meaningCompiled.words;
      if (w.length && w.every((x) => searchText(item).includes(x))) {
        result.score += KEYWORD_BONUS;
        result.hits.unshift({
          term: w.join(" "),
          weight: 1,
          where: ["words"],
          value: KEYWORD_BONUS,
          loose: false,
        });
      }
    }
    meaningCache.set(item, { sig, result });
    return result;
  }

  const whereLabel = (w) => (w === "words" ? "your words" : SMART.LABELS[w]);

  // The one test every list uses for the search box: keywords, or meaning when it is on.
  function searchPass(item) {
    if (activeMeaning())
      return meaningOf(item).score > 0 || (item.manual && keywordPass(item));
    return keywordPass(item);
  }

  function keywordPass(item) {
    return words().every((x) => searchText(item).includes(x));
  }

  function clearMeaning(say) {
    if (!ui.meaning) return;
    ui.meaning = null;
    rowEpoch++;
    renderMeaning();
    rerenderLists();
    if (say) sayBrief("Back to keyword search.");
  }

  function dropMeaningTerm(term) {
    const t = ui.meaning && ui.meaning.terms.find((x) => x.term === term);
    if (!t) return;
    t.off = !t.off;
    rowEpoch++;
    renderMeaning();
    rerenderLists();
  }

  // The meaning terms are chips in the same row as the focus chips (see focusStrip).
  function renderMeaning() {
    if (typeof renderStrip === "function" && ui.tab) renderStrip();
  }

  function meaningNodes(all) {
    const m = ui.meaning;
    if (!m) return;
    // one wrapper (display: contents) so the whole meaning part can drop to a second line
    const row = el("span", "meaning-row");
    all.push(row);
    const nodes = { push: (...n) => row.append(...n) };
    nodes.push(el("span", "strip-label meaning-label", "meaning"));
    if (m.status === "loading")
      nodes.push(el("span", "lens-topics", "asking Claude for related terms…"));
    else if (m.status === "note") nodes.push(el("span", "lens-topics", m.note));
    else {
      // the chips share one group; when they do not fit the line the whole meaning part drops
      // to a second line (see renderStrip), so no chip is ever clipped
      const group = el("span", "meaning-group");
      nodes.push(group);
      for (const t of m.terms) {
        const b = el("button", "chip tb term" + (t.off ? " off" : ""));
        b.type = "button";
        b.dataset.term = t.term;
        b.setAttribute("aria-pressed", t.off ? "false" : "true");
        b.setAttribute(
          "aria-label",
          (t.off ? "Add back " : "Remove ") + t.term,
        );
        b.append(
          el("span", null, t.term),
          el("span", "chip-n", t.off ? " +" : " ×"),
        );
        group.appendChild(b);
      }
    }
    const x = el("button", "plain tb", "clear");
    x.type = "button";
    x.dataset.act = "clear-meaning";
    nodes.push(x);
  }

  async function startMeaning() {
    const q = SMART.normalize($("search").value);
    if (!q) return;
    if (ui.meaning && ui.meaning.query === q && ui.meaning.status === "ready")
      return;
    const mine = {
      query: q,
      status: "loading",
      terms: [],
      note: "",
      source: "",
    };
    ui.meaning = mine;
    renderMeaning();
    const quiet = (note) => {
      if (ui.meaning !== mine) return;
      mine.status = "note";
      mine.note = note;
      renderMeaning();
    };
    let r;
    try {
      r = await smartApi.expandSearch(q, { alive: () => ui.meaning === mine });
    } catch (e) {
      return quiet(
        "Search by meaning is unavailable (" +
          clean(e.message) +
          "): keyword search stays.",
      );
    }
    if (ui.meaning !== mine) return;
    if (!r)
      return quiet(
        "Search by meaning " + (DEMO ? "is not in this demo" : "needs the local server (atlr serve)") + ": keyword search stays.",
      );
    if (!r.terms.length)
      return quiet(
        (r.note ? clean(r.note) : "Claude gave no related terms") +
          ": keyword search stays.",
      );
    mine.status = "ready";
    mine.terms = r.terms.map((t) => ({
      term: t.term,
      weight: t.weight,
      off: false,
    }));
    mine.source = r.source;
    rowEpoch++;
    renderMeaning();
    rerenderLists();
    sayBrief("By meaning: " + mine.terms.length + " related terms.");
  }

  // A text as nodes, with every kept meaning term in it marked.
  function markTerms(text, terms) {
    const parts = terms
      .map((t) =>
        t
          .split(" ")
          .map((w) => w.replace(/[^a-z0-9]/g, ""))
          .filter(Boolean),
      )
      .filter((w) => w.length)
      .sort((a, b) => b.join(" ").length - a.join(" ").length)
      .map((w) => w.join("[^A-Za-z0-9]+") + "(?:e?s)?");
    const frag = document.createDocumentFragment();
    if (!parts.length)
      return (frag.appendChild(document.createTextNode(text)), frag);
    const re = new RegExp(
      "(?<![A-Za-z0-9])(?:" + parts.join("|") + ")(?![A-Za-z0-9])",
      "gi",
    );
    let at = 0;
    for (const m of text.matchAll(re)) {
      if (m.index > at)
        frag.appendChild(document.createTextNode(text.slice(at, m.index)));
      frag.appendChild(el("mark", "meaning-mark", m[0]));
      at = m.index + m[0].length;
    }
    if (at < text.length)
      frag.appendChild(document.createTextNode(text.slice(at)));
    return frag;
  }

  // The detail pane's "why this matched": the kept terms found, best first, with where.
  function meaningDetail(item) {
    if (!activeMeaning()) return null;
    const m = meaningOf(item);
    if (!m.hits.length) return null;
    const box = el("div");
    box.appendChild(
      el(
        "p",
        "d-p",
        "Matches " +
          m.hits.length +
          " of " +
          meaningTerms().length +
          " related terms.",
      ),
    );
    const ul = el("ul", "d-list hits");
    for (const h of m.hits)
      ul.appendChild(
        el(
          "li",
          null,
          (h.loose ? "~ " : "✓ ") +
            h.term +
            " — " +
            h.where.map(whereLabel).join(", ") +
            (h.loose ? " (its words, not the phrase)" : ""),
        ),
      );
    box.appendChild(ul);
    return sec("Matched by meaning · " + ui.meaning.query, box);
  }

  // ---- labels ----------------------------------------------------------------------------

  // Short names for the department column (it is narrow); the title attribute and the details
  // panel carry the full name. Anything not listed is shown as the data has it.
  const DEPT_SHORT = {
    "Pritzker School of Molecular Engineering": "Molecular Eng.",
    "PME CASE members": "Molecular Eng.",
    "Committee on Computational Neuroscience": "Comp. Neuro",
    "Neuroscience Institute": "Neuroscience",
    "Kavli Institute for Cosmological Physics": "Kavli Cosmology",
    "Astronomy and Astrophysics": "Astrophysics",
    "Chicago Quantum Exchange": "Quantum Exchange",
    "Chicago Quantum Exchange (Argonne)": "CQE (Argonne)",
    "Chicago Quantum Exchange (Fermilab)": "CQE (Fermilab)",
    "Computer Science": "CS",
    Statistics: "Stats",
    "Harris School of Public Policy": "Harris",
    "Computational and Applied Mathematics": "Applied Math",
    "Geophysical Sciences": "Geosciences",
    "Public Health and Prev Medicine": "Public Health",
    "Internal Medicine / Medicine": "Internal Med.",
    "Medicine: Hematology/Oncology": "Med: Heme/Onc",
    "Medicine: Cardiology": "Med: Cardiology",
    "Medicine: Gastroenterology, Hepatology and Nutrition": "Med: GI",
    "Medicine: Endocrinology, Diabetes and Metabolism": "Med: Endocrine",
    "Medicine: Pulmonary and Critical Care": "Med: Pulmonary",
    "Medicine: Genetic Medicine": "Med: Genetics",
    "Medicine: Nephrology": "Med: Nephrology",
    "Medicine: Infectious Diseases and Global Health": "Med: Infectious",
    "Medicine: Rheumatology": "Med: Rheumatology",
    "Medicine: Biomedical Data Science": "Med: Data Sci.",
    "Microbiology / Immun / Virology": "Microbiology",
    "Radiation-Diagnostic / Oncology": "Radiology",
    "Obstetrics and Gynecology": "OB/GYN",
    "Biomedical Engineering": "Biomed. Eng.",
    Miscellaneous: "Other",
  };

  // The faculty check (atelier.faculty_check): an OpenAlex-only person who passed only the
  // affiliation test, or is kept because you track them, is not in a faculty directory.
  // Older data has no faculty_check field: nobody is marked.
  function isUnverified(item) {
    return (
      item.faculty_check === "affiliation" || item.faculty_check === "tracked"
    );
  }

  // Not current UChicago core faculty (atelier.appointments' faculty_status: appointment
  // elsewhere, adjunct or courtesy, emeritus, visiting, unverified). These people get their own
  // group at the very bottom of People, whatever the sort. Without the field, the faculty
  // check's unverified verdict alone counts; with neither, nobody is set apart.
  const STATUS_MARKS = {
    elsewhere: "appointment elsewhere",
    adjunct: "adjunct",
    emeritus: "emeritus",
    visiting: "visiting",
    unverified: "unverified",
    // v19: found only through OpenAlex with no recent UChicago work (faculty_check "moved")
    moved: "moved",
    non_tenure_line: "non-tenure line",
    // the People audit: a postdoc, associate fellow or visiting scholar is not faculty
    trainee: "trainee",
  };
  // ...and two that are listed with core faculty, marked: the faculty of a partner institute
  // and someone whose appointment starts later ("incoming Jul 2027", from status_note)
  const CURRENT_MARKS = { partner: "TTIC", incoming: "incoming" };

  function facultyMark(item) {
    if (item.manual) return "";
    const fs =
      typeof item.faculty_status === "string" ? item.faculty_status : "";
    if (fs === "incoming") {
      const note = clean(item.status_note || "").trim();
      return /^incoming\b/i.test(note) ? note : CURRENT_MARKS.incoming;
    }
    if (own(CURRENT_MARKS, fs)) return CURRENT_MARKS[fs];
    if (fs && fs !== "core") return STATUS_MARKS[fs] || "not current faculty";
    return !fs && isUnverified(item) ? "unverified" : "";
  }

  // research_active is True for nearly everyone (1,577 of 1,863 people on 2026-12-20, none False);
  // only False is worth a word, so only "inactive" is ever shown, quietly (v9).
  const INACTIVE_WORD = "inactive";
  function isInactive(item) {
    return Boolean(item) && !item.manual && item.research_active === false;
  }

  // "on leave 2026-27", from their department's page, while it lasts (DESIGN 60).
  function leaveOf(item) {
    const l = item && isObj(item.leave) ? item.leave : null;
    const until = l && parseDay(l.until);
    return until && daysFrom(until) >= 0 ? clean(l.text) : "";
  }

  function isNotCurrent(item) {
    return Boolean(facultyMark(item)) && !own(CURRENT_MARKS, item.faculty_status);
  }

  function deptLabel(item) {
    if (item.manual) return "added by you";
    // a person cross-listed in several departments (merged duplicates) lists them all
    return list(item.departments)
      .map((d) => clean(d))
      .filter(Boolean)
      .map((d) => DEPT_SHORT[d] || d)
      .join(", ");
  }

  // ALL-CAPS program titles from some pages, shown in title case (the data is unchanged).
  const SMALL_WORDS = ["in", "of", "and", "for", "the", "to", "a", "on"];
  // v20: a title that names only a role ("Volunteer", "Expression of Interest", "Chapter
  // Leader") says nothing on its own: the organization goes in front ("Org: Volunteer").
  const GENERIC_TITLE =
    /^(?:volunteers?|volunteering|expressions? of interest|eoi|general (?:application|interest)|interest form|open (?:call|application)|call for (?:applications|proposals|papers)|applications?|apply(?: now)?|join us|careers?|(?:chapter|group|club) (?:leaders?|leads?|organi[sz]ers?)|(?:research )?(?:interns?|internships?|assistants?|fellows?|fellowships?)|ambassadors?|mentors?)$/i;
  function displayTitle(item) {
    const t = titleCase(clean(item.title));
    const org = item.manual ? "" : clean(item.organisation || "");
    return org && GENERIC_TITLE.test(t) && !t.toLowerCase().startsWith(org.toLowerCase())
      ? org + ": " + t
      : t;
  }

  function titleCase(t) {
    if (t !== t.toUpperCase() || !/[A-Z]{4}/.test(t)) return t;
    return t
      .toLowerCase()
      .replace(/\b([a-z])([a-z]*)/g, (m, a, b, at) =>
        at > 0 && SMALL_WORDS.includes(m)
          ? m
          : !/[aeiouy]/.test(m)
            ? m.toUpperCase()
            : a.toUpperCase() + b,
      );
  }

  function isPastItem(item) {
    if (item.manual) return false;
    if (item.status === "dismissed") return true;
    // a page that says it is closed ("no longer accepting applications"), or a past with no
    // date behind it, is past whatever the instant; "closed" by a page-read date alone is not
    const saysClosed = isObj(item.reading) && !!item.reading.closed_quote;
    if (item.status === "past" && ((item.open_status === "closed" && saysClosed) || !parseDay(item.deadline)))
      return true;
    // the instant decides when there is one: the run's "past" is by date alone, in its own zone
    const at = dueInstant(item);
    if (at) return at < now;
    if (item.status === "past") return true;
    const d = parseDay(item.deadline);
    return item.deadline_kind !== "placeholder" && d != null && d < today;
  }

  // v20: passed, or its applications are closed (open_status "closed") whatever the date says
  // An unconfirmed date on a program the data marks as rolling or open is only a guess: the
  // program stays open (a rolling fellowship whose aggregator listed a date that has gone by).
  function isOverItem(item) {
    const rolling = ["rolling", "open"].includes(item.open_status);
    if (!item.manual && item.deadline_kind === "unconfirmed" && rolling) return false;
    // nor does a "closed" board status close it when its only date is unconfirmed (a board may
    // be out of sync with the window the page states, or only last year's cycle is closed)
    const closed =
      !item.manual && item.open_status === "closed" && item.deadline_kind !== "unconfirmed";
    return isPastItem(item) || closed;
  }

  // Where an item was read from when its live page could not be: your own saved copy (atelier
  // ingest) or a Wayback Machine snapshot. Either way its date is unconfirmed.
  function copyLabel(item) {
    return (
      (item.saved_copy
        ? "from your saved copy, "
        : "from an archived copy of ") +
      clean(item.source_snapshot) +
      " (unconfirmed)"
    );
  }

  // A restriction as shown: only the pipeline's limit tags read "only: …" ("2nd–3rd years",
  // "neuroscience majors", "US citizens"); every other tag and any listing's own words
  // (preferences, exclusions, openings, free text) read exactly as stated.
  const AS_STATED = /^(?:preferred:|not open to|open to)|not required$/i;
  const ONLY_TAG =
    /^(?:[1-4](?:st|nd|rd|th)(?:\s*(?:–|,)\s*[1-4](?:st|nd|rd|th))* years?|[a-z][a-z &]* majors(?: or minors)?|US citizens(?: or permanent residents)?)$/;
  function restrictionLabel(x) {
    const text = clean(x);
    return ONLY_TAG.test(text) ? "only: " + text : text;
  }

  // The pipeline's class-year tags: "2nd–3rd years", "1st, 3rd years", optionally after
  // "preferred: " or "not open to: ". Returns {how, years} or null.
  const YEAR_TAG =
    /^(?:(preferred|not open to):\s*)?([1-4](?:st|nd|rd|th)(?:\s*(?:–|,)\s*[1-4](?:st|nd|rd|th))*) years?$/i;
  function yearsOf(tag) {
    const m = YEAR_TAG.exec(clean(tag).trim());
    if (!m) return null;
    const nums = m[2].match(/[1-4](?=st|nd|rd|th)/g).map(Number);
    const years = new Set(nums);
    if (m[2].includes("–") && nums.length === 2)
      for (let y = nums[0]; y <= nums[1]; y++) years.add(y);
    return { how: (m[1] || "only").toLowerCase(), years };
  }

  // Who can apply, as short tags. The first-year tag comes first and is computed from the
  // listed restrictions (the pipeline's class-year tags first, then older free text); nothing
  // here ever hides a row.
  function yearTag(item) {
    const r = list(item.restrictions).map(clean);
    for (const tag of r) {
      const y = yearsOf(tag);
      if (!y) continue;
      const first = y.years.has(1);
      const out =
        y.how === "not open to"
          ? first
            ? { t: "✕ not 1st-years", c: "" }
            : { t: "✓ 1st-years eligible", c: "good" }
          : y.how === "preferred"
            ? first
              ? { t: "✓ 1st-years eligible", c: "good" }
              : null
            : first
              ? { t: "✓ 1st-years eligible", c: "good" }
              : { t: "✕ only: " + clean(tag), c: "" };
      if (out) return Object.assign(out, { src: tag });
      continue;
    }
    // untagged free text never becomes a limit: it can only say first-years are welcome (and
    // only when nothing in it negates that); it is listed as stated next to this tag
    const t = r.join(" ").toLowerCase();
    // the current first-years' class year: four years after the academic year that started
    // this summer (in December 2026 that is the class of 2030)
    const today = new Date();
    const firstYearClass = today.getFullYear() + (today.getMonth() >= 6 ? 4 : 3);
    if (t.includes("class of " + firstYearClass))
      return { t: "✓ 1st-years: separate form", c: "good" };
    if (
      /\bfirst(?:[- ]years?\b|\s*(?:,|and|or|&)\s*(?:second|third|fourth)\b)/.test(
        t,
      ) &&
      !/\bnot\b|n't\b|ineligib|exclud|\bexcept\b|\bno\b|\bnever\b|\binstead\b(?! of)|\bother than\b/.test(
        t,
      )
    )
      return { t: "✓ 1st-years eligible", c: "good" };
    if (!r.length) return null; // nothing found reads as blank (the header says so)
    if (/undergrad/.test(t)) return { t: "undergrads", c: "" };
    return null;
  }

  const SHORT_RESTRICTIONS = [
    [/citizen|permanent resident/i, "US citizen / PR"],
    [/female/i, "female-identifying"],
    [/majoring or minoring in molecular/i, "Mol. Eng. major/minor"],
    [/letter/i, "needs PI letter"],
    [
      /contact .*faculty|contribute to a faculty mentor|mentored research|actively involved/i,
      "needs a mentor",
    ],
    [/40 hours|full-time|10 weeks/i, "full-time summer"],
    [/cannot be combined/i, "not combinable"],
    [/no prior research/i, "no experience needed"],
    [
      /all four|autumn, winter, spring, and summer|entirety/i,
      "full commitment",
    ],
    [/will not run|no 2027 cycle/i, "may not run in 2027"],
    [/final deadline/i, null],
    [/high school, undergraduate/i, null],
    [/^undergraduates$/i, null],
  ];

  function whoTags(item) {
    if (item.manual) return [];
    const out = [];
    const y = yearTag(item);
    if (y) out.push(y);
    for (const raw of list(item.restrictions)) {
      const r = clean(raw);
      // the class-year tag the year tag above was read from is not repeated, nor another
      // reading of the same years or a second class-year limit beside it
      if (y && y.src === r) continue;
      if (y && y.src && sameYearReading(yearsOf(y.src), yearsOf(r))) continue;
      // a tag read as stated ("US citizenship not required") is never shortened into a limit
      const m = AS_STATED.test(r)
        ? null
        : SHORT_RESTRICTIONS.find(([re]) => re.test(r));
      if (m) {
        if (m[1] && !out.some((o) => o.t === m[1]))
          out.push({ t: m[1], c: "" });
      } else out.push({ t: r.length <= 60 ? restrictionLabel(r) : r, c: "" });
    }
    return out;
  }

  // Whether class-year tag b repeats a: the same years, or both a limit ("1st–3rd years" and
  // "1st–4th years" from two sources). Either may be null (not a class-year tag). Readings
  // that disagree about first-years never repeat each other: both are shown, so the
  // permissive one is never hidden behind a restrictive one (or the reverse).
  function sameYearReading(a, b) {
    if (!a || !b) return false;
    if (a.years.has(1) !== b.years.has(1)) return false;
    if (a.how === "only" && b.how === "only") return true;
    return (
      a.years.size === b.years.size && [...a.years].every((n) => b.years.has(n))
    );
  }

  function yearRank(item) {
    const y = yearTag(item);
    if (!y)
      return item.type !== "event" && !list(item.restrictions).length ? 1 : null;
    if (y.c === "good") return 0;
    if (y.t.startsWith("✕"))
      // another source's reading that lets first-years in keeps the row ungreyed
      return list(item.restrictions).some((r) => {
        const o = yearsOf(clean(r));
        return o && o.how !== "not open to" && o.years.has(1);
      })
        ? 2
        : 3;
    return 2;
  }

  // Program id -> people who list it as a way to fund a summer.
  const routesTo = new Map();
  for (const f of faculty) {
    const x = extrasOf(f);
    for (const pid of x ? list(x.funding_routes) : []) {
      const k = clean(pid);
      if (!routesTo.has(k)) routesTo.set(k, []);
      routesTo.get(k).push(f);
    }
  }
  function starredRoutes(item) {
    return (routesTo.get(clean(item.id)) || []).filter(isStarred);
  }

  // ---- undo / redo -----------------------------------------------------------------------
  //
  // Every page action pushes a snapshot of what it may change (saved state, lenses, search,
  // lens, sort, pin, current tab and row) before changing it. Undo restores the snapshot (and
  // pushes the present onto the redo stack).

  const history = { undo: [], redo: [] };

  // D083: ⌘Z takes back every action, the two People filters and Settings included. The display
  // preferences are kept whole, but for the folds (opening a fold is not a change).
  const prefsNow = () => JSON.stringify(Object.assign({}, prefs, { open: undefined }));
  const interestsNow = () =>
    interests.state === "ready"
      ? JSON.stringify({ areas: interests.areas, avoid: interests.avoid })
      : "";

  function snapshot() {
    return {
      state: JSON.stringify(serialise(store.state)),
      prefs: prefsNow(),
      interests: interestsNow(),
      ai: ui.ai,
      field: ui.field,
      search: $("search").value,
      searches: Array.from(searches, ([page, s]) => [page, s.text]),
      lens: ui.lens,
      focus: ui.focus.slice(),
      narrow: ui.narrow,
      pin: ui.pin,
      labs: ui.labs,
      rs: JSON.stringify(ui.rs),
      open: prefs.open.slice(),
      talks: ui.talks,
      firstYear: ui.firstYear,
      due: ui.due,
      tier: ui.tier,
      unprofiled: ui.unprofiled,
      dlFold: Object.assign({}, ui.dlFold),
      worth: WORTH.saved(),
      oppSee: ui.oppSee,
      starPast: Object.assign({}, ui.starPast),
      starHid: Object.assign({}, ui.starHid),
      followDays: prefs.followDays,
      sort: JSON.stringify(ui.sort),
      tab: ui.tab,
      funded: ui.funded, // which of Opportunities' two tabs
      rowKey: ui.nav[ui.tab].rowKey,
      colKey: ui.nav[ui.tab].colKey,
    };
  }

  function pushUndo(label) {
    history.undo.push({ label, snap: snapshot(), from: undoPlace() });
    if (history.undo.length > UNDO_LIMIT) history.undo.shift();
    history.redo = [];
  }

  function applySnapshot(s) {
    closeFloating();
    const stateChanged = s.state !== JSON.stringify(serialise(store.state));
    store.state = validateState(JSON.parse(s.state));
    hitCache.clear();
    rowEpoch++;
    compiled.clear();
    if (stateChanged) store.save();
    if (s.prefs !== prefsNow()) {
      Object.assign(prefs, JSON.parse(s.prefs));
      savePrefs();
      applyTheme();
      applyCursorStyle();
      applyDensity();
    }
    applyNames(); // the words follow the renames and your own statuses, whichever of them changed
    ui.ai = s.ai;
    ui.field = s.field;
    if (s.interests && interestsNow() && s.interests !== interestsNow()) {
      Object.assign(interests, JSON.parse(s.interests));
      saveInterests(true);
    }
    searchFor(s.tab);
    for (const [page, text] of s.searches) if (page !== searchPage) searches.set(page, { text, meaning: null });
    $("search").value = s.search;
    ui.meaning = null;
    renderMeaning();
    ui.lens = s.lens;
    ui.focus = Array.isArray(s.focus)
      ? s.focus.slice()
      : s.lens
        ? [s.lens]
        : [];
    ui.narrow = Boolean(s.narrow);
    if (s.pin !== ui.pin) {
      ui.pin = prefs.pin = s.pin;
      savePrefs();
    }
    if (typeof s.labs === "boolean" && s.labs !== ui.labs) {
      ui.labs = prefs.labs = s.labs;
      savePrefs();
    }
    if (RESEARCH && s.rs) {
      ui.rs = JSON.parse(s.rs);
      ui.ai = ui.rs.ai;
      prefs.open = s.open.slice();
      savePrefs();
    }
    ui.talks = Boolean(s.talks);
    ui.firstYear = Boolean(s.firstYear);
    ui.due = Boolean(s.due);
    ui.tier = FIT_STEPS.some((x) => x[0] === s.tier) ? s.tier : "";
    tierCache.clear();
    rowEpoch++;
    ui.unprofiled = Boolean(s.unprofiled);
    // the folds an Enter or a jump opened: view state, but undo names them, so it puts them back
    ui.dlFold = Object.assign({}, s.dlFold);
    WORTH.restore(s.worth);
    ui.oppSee = s.oppSee;
    ui.starPast = Object.assign({}, s.starPast);
    ui.starHid = Object.assign({}, s.starHid);
    if (prefs.followDays !== s.followDays) {
      prefs.followDays = s.followDays;
      savePrefs();
    }
    ui.sort = JSON.parse(s.sort);
    ui.funded = Boolean(s.funded);
    ui.nav[s.tab].rowKey = s.rowKey;
    ui.nav[s.tab].colKey = s.colKey;
    rerenderAll();
    if (comparing && s.tab === ui.tab) return restore(true); // undo in the table of labs stays there
    showTab(s.tab === "deadlines" && s.funded ? "funded" : s.tab, true);
  }

  // DESIGN 63 (D074, D083): undo gives the cursor back to where the undone action began. The snapshot
  // knows the row of the list; this is for an action that began beside it: a row of Due soon, a
  // control of the details, a control of the toolbar. Null: the list.
  function undoPlace() {
    const a = document.activeElement;
    const region = regionOf(a);
    if (region === "due") return { region, key: a.dataset.key, at: dueStops().indexOf(a) };
    if (region === "bar" && !isTextField(a) && !pickedFromList) {
      const { i, j } = headerPos(a);
      return i < 0 ? null : { region, i, j };
    }
    const inside = placeInDetail() || heldPlace;
    return inside && Object.assign({ region: "detail" }, inside);
  }

  function backToPlace(from) {
    if (!from) return;
    if (from.region === "detail") return void backInDetail(from);
    if (from.region === "bar") {
      const row = headerRows()[from.i];
      if (row && row.items[from.j]) row.items[from.j].focus();
      return;
    }
    const due = dueStops();
    const row = due.find((n) => n.dataset.key === from.key) || due[Math.min(from.at, due.length - 1)];
    (row || sideTab()).focus();
  }

  function undo(redo) {
    const from = redo ? history.redo : history.undo;
    const to = redo ? history.undo : history.redo;
    const entry = from.pop();
    if (!entry) {
      say(redo ? "Nothing to redo." : "Nothing to undo.");
      return;
    }
    to.push({ label: entry.label, snap: snapshot(), from: entry.from });
    applySnapshot(entry.snap);
    backToPlace(entry.from);
    say((redo ? "Redid: " : "Undid: ") + entry.label + ".");
  }

  // ---- UI preferences --------------------------------------------------------------------
  //
  // Display preferences (the follow-up default) live under their own localStorage key: they are
  // not tracking data, so they are never exported or sent to the local server, and a bad value
  // is simply ignored. Changing one is still undoable (it is part of the undo snapshot).

  const DENSITIES = ["compact", "normal", "roomy"];
  const ROW_H = { compact: "28px", normal: "32px", roomy: "38px" };

  const prefs = {
    followDays: FOLLOW_DEFAULT,
    theme: "auto",
    hideDone: false,
    cursor: "tint",
    density: "normal",
    ai: "any-ai",
    field: "",
    ugKey: false,
    labs: false,
    pin: true,
    names: {},
    worth: "", // Opportunities: "everything" or "worth" once you chose; "" as the rules' file says
    open: [], // P11: the folds you opened on Status and You ("suggest", "orphans", "terms:<id>")
  };

  // P11 (DESIGN.md 43): a fold is one line that names what it holds; Enter opens it and the
  // choice is kept with the display preferences.
  const MAX_OPEN = 200;
  const isOpen = (key) => prefs.open.includes(key);
  function toggleOpen(key) {
    prefs.open = isOpen(key)
      ? prefs.open.filter((k) => k !== key)
      : prefs.open.concat([key]).slice(-MAX_OPEN);
    savePrefs();
    return isOpen(key);
  }

  function loadPrefs() {
    let raw = null;
    try {
      raw = JSON.parse(storage.readLocal(UI_KEY) || "null");
    } catch (e) {
      raw = null;
    }
    if (isObj(raw) && FOLLOW_CHOICES.includes(raw.followDays))
      prefs.followDays = raw.followDays;
    if (isObj(raw) && THEMES.includes(raw.theme)) prefs.theme = raw.theme;
    if (isObj(raw) && CURSOR_STYLES.includes(raw.cursor)) prefs.cursor = raw.cursor;
    if (isObj(raw) && DENSITIES.includes(raw.density)) prefs.density = raw.density;
    if (isObj(raw) && AI_FILTERS.some((f) => f[0] === raw.ai))
      prefs.ai = raw.ai;
    if (isObj(raw) && typeof raw.field === "string")
      prefs.field = clean(raw.field).slice(0, 80);
    ui.ai = prefs.ai;
    ui.field = prefs.field;
    prefs.ugKey = isObj(raw) && raw.ugKey === true;
    ui.labs = prefs.labs = isObj(raw) && raw.labs === true;
    ui.pin = prefs.pin = !(isObj(raw) && raw.pin === false);
    if (RESEARCH) {
      // labs first and starred first are gone (labs lead, Starred is a section), and an old field
      // stands for the new ones it covered. What is listed is never saved: it opens on labs.
      const was = ui.rs;
      ui.rs = window.AtlrResearchState.load(raw, data.field_aliases);
      ui.rs.see = was ? was.see : LABS.length ? "labs" : "people";
      ui.rs.seeStarred = was ? was.seeStarred : "everything";
      ui.ai = ui.rs.ai;
      ui.field = "";
      ui.labs = prefs.labs = false;
      ui.pin = prefs.pin = true;
    }
    if (isObj(raw) && isObj(raw.names))
      for (const [k, v] of Object.entries(raw.names))
        if (typeof v === "string" && clean(v).trim())
          prefs.names[k] = clean(v).trim().slice(0, 24);
    if (isObj(raw) && ["everything", "worth"].includes(raw.worth)) prefs.worth = raw.worth;
    prefs.hideDone = isObj(raw) && raw.hideDone === true;
    prefs.open =
      isObj(raw) && Array.isArray(raw.open)
        ? raw.open
            .filter((k) => typeof k === "string" && k.length <= 120)
            .slice(-MAX_OPEN)
        : [];
  }

  function savePrefs() {
    try {
      window.localStorage.setItem(
        UI_KEY,
        JSON.stringify(
          Object.assign(
            { followDays: prefs.followDays, theme: prefs.theme },
            prefs.cursor !== "tint" ? { cursor: prefs.cursor } : {},
            prefs.density !== "normal" ? { density: prefs.density } : {},
            RESEARCH
              ? window.AtlrResearchState.save(ui.rs)
              : Object.assign(
                  prefs.ai !== "any-ai" ? { ai: prefs.ai } : {},
                  prefs.field ? { field: prefs.field } : {},
                ),
            prefs.ugKey ? { ugKey: true } : {},
            prefs.labs ? { labs: true } : {},
            prefs.pin ? {} : { pin: false },
            Object.keys(prefs.names).length ? { names: prefs.names } : {},
            prefs.hideDone ? { hideDone: true } : {},
            prefs.worth ? { worth: prefs.worth } : {},
            prefs.open.length ? { open: prefs.open } : {},
          ),
        ),
      );
    } catch (e) {
      /* preferences are a convenience; the page works without them */
    }
  }

  // v9, dark mode: "auto" leaves the page to prefers-color-scheme (macOS's setting); light or
  // dark pins it with <html data-theme>, which style.css reads. Not part of the undo snapshot:
  // it is how the page looks, not what you track, and one menu pick puts it back.
  function applyTheme() {
    const root = document.documentElement;
    if (prefs.theme === "auto") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", prefs.theme);
    tellApp(prefs.theme); // the Mac app's title bar follows the pinned theme (v12)
  }

  // The Mac app understands four words on its one handler: auto, light, dark, and "saved" (a mark or a
  // setting is with the server, so what it is to announce may have changed). In a browser there is no
  // bridge.
  function tellApp(word) {
    try {
      const bridge = window.webkit && window.webkit.messageHandlers.atlrTheme;
      if (bridge) bridge.postMessage(word);
    } catch (e) {
      /* no bridge */
    }
  }

  function setTheme(theme) {
    if (!THEMES.includes(theme)) return;
    prefs.theme = theme;
    savePrefs();
    applyTheme();
    say("Appearance: " + THEME_LABELS[theme] + ".");
  }

  // Applied as soon as the script runs, before the first render.
  loadPrefs();
  applyTheme();
  applyCursorStyle();
  applyDensity();
  // Another tab changed a preference: adopt it, so this tab's next save never writes back the
  // old value (loadPrefs validates it like any saved input).
  window.addEventListener("storage", (e) => {
    if (e.key !== UI_KEY) return;
    const days = prefs.followDays;
    loadPrefs();
    applyTheme();
    if (data && prefs.followDays !== days) rerenderAll();
  });

  // ---- follow-ups ------------------------------------------------------------------------
  //
  // A quiet nudge when a professor's status is "emailed" and has not moved on. The person's
  // own setting (record.follow: a day, or "off") wins over the default (prefs.followDays after
  // the "emailed" date; 0 = no default reminders). A record without an emailed date (e.g.
  // migrated from v1) gets no default date. Never red, never green: it is your to-do, not a
  // deadline and not good news. The status cell says "↩ follow up" once it is due; the strip
  // on People offers "↩ N follow-ups due", which lists just those people (Esc clears).

  function pad2(n) {
    return (n < 10 ? "0" : "") + n;
  }

  function addDays(d, n) {
    return new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
  }

  function dayIso(d) {
    return (
      d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate())
    );
  }

  function followInfo(id) {
    const r = store.rec(id);
    if (r.level !== "emailed") return null;
    if (r.follow === "off") return { off: true, due: null, own: true };
    if (r.follow) return { off: false, due: parseDay(r.follow), own: true };
    if (!prefs.followDays) return { off: true, due: null, own: false };
    const sent = r.dates.emailed ? localDay(r.dates.emailed) : null;
    return {
      off: false,
      due: sent ? addDays(sent, prefs.followDays) : null,
      own: false,
    };
  }

  // Never for someone marked not for me: no reminder about a person you have set aside.
  function followDue(id) {
    if (store.nfm(id)) return null;
    const f = followInfo(id);
    return f && f.due && f.due <= today ? f.due : null;
  }

  function dueFollowUps() {
    return manualItems()
      .filter((m) => m.kind === "person")
      .concat(faculty)
      .filter((i) => !isGrey(i) && followDue(clean(i.id)));
  }

  function setFollow(id, value, label) {
    if (store.rec(id).follow === value) return;
    pushUndo(label);
    store.edit(id, (r) => (r.follow = value));
  }

  function followSay(id) {
    const f = followInfo(id);
    if (!f) return "Follow-up updated.";
    if (f.off) return "No follow-up reminder for this person.";
    return f.due
      ? "Follow-up on " + fmtShort(f.due) + "."
      : "Follow-up back to the default.";
  }

  function followText(f) {
    if (f.off)
      return f.own
        ? "No follow-up reminder for this person."
        : "Follow-up reminders are off (default: never).";
    if (!f.due) return "No date: the emailed date is unknown.";
    const n = daysFrom(f.due);
    return (
      (n < 0 ? "Due since " : n === 0 ? "Due today, " : "On ") +
      fmtShort(f.due) +
      (n > 0 ? " · in " + n + "d" : "") +
      (f.own
        ? " · your date"
        : " · " + prefs.followDays + " days after emailing")
    );
  }

  // ---- columns and the grid --------------------------------------------------------------
  //
  // A column: key, label, w (px; 0 = the one flexible column, which gets min px at least), pri
  // (0 = always shown; when the table is too narrow the highest pri goes first), val (the value
  // it sorts by; null/"" = blank, always last), words (what ascending / descending mean),
  // first (the direction of the first click: 1 or -1).

  // Columns, in this order of rules:
  // 1. a column that is empty for every row on screen carries nothing: it is not shown (unless
  //    you sort by it);
  // 2. People with the details panel open below 1200px: the explanation goes (the panel shows
  //    it in full) and the name takes the flexible width, so department stays;
  // 3. too narrow: drop the highest pri first; the sorted column is never dropped, and
  //    "topics" without a lens goes early (it repeats the explanation);
  // 4. still too narrow: narrow the wide columns towards their floor.
  function narrowPanel(kind) {
    return kind === "people" && ui.panel && window.innerWidth < 1200;
  }

  const SPARSE_SHARE = 0.15;
  const UG_W = 84; // "undergrads" at 12px (72.3px) after its 8px left pad
  const UG_SORTED_W = 96; // "undergrads ↑" (86.7px)
  const LAB_STAYS = 780; // from this much table, People keeps dept / lab beside the open panel
  const RESEARCH_FLOOR = 300; // People's explanation, as with the panel open (~36 characters)
  // Re-QA (DESIGN 50): the People columns the explanation gives room for, so the names never
  // do: your email status (2), the department (2.5, lab-first) and the links (2.8). With the
  // panel open (it shows the explanation whole) it gives down to 216px (~25 characters) for
  // the status alone: at 1280 with the fit column the status (120px) left for want of 77px.
  // DESIGN 51: for your note marks (40px) it gives a little, so they stay at 1440 as before.
  const PEOPLE_GIVE_FOR = ["status", "dept", "links", "notes"];
  function researchFloor(worst) {
    if (worst.key === "notes") return 400;
    return ui.panel && worst.key === "status" ? 216 : RESEARCH_FLOOR;
  }

  // The px a line of cell text takes in the table's font (13px mono), memoised per call.
  let floorCtx = null;
  function pxMeter() {
    if (!floorCtx) floorCtx = document.createElement("canvas").getContext("2d");
    const cs = getComputedStyle(document.body);
    floorCtx.font = cs.fontWeight + " " + cs.fontSize + " " + cs.fontFamily;
    const memo = new Map();
    return (t) => {
      if (!memo.has(t)) memo.set(t, floorCtx.measureText(t).width);
      return memo.get(t);
    };
  }

  // DESIGN 50: a column whose words are known (fitText) is as wide as its widest cell, from its
  // own width up to maxW: the status words were cut at every width ("drafted t…" in 100px,
  // "Dec 22 · follow up…" in 170px, the follow-up day lost) while "what they work on" had room.
  function fitTextW(c, rows) {
    const px = pxMeter();
    let w = 0;
    for (const r of rows) {
      const t = c.fitText(r);
      if (t) w = Math.max(w, px(t));
    }
    return Math.min(c.maxW || 240, Math.max(c.w, Math.ceil(w) + 16 + 2));
  }

  // The width that keeps 9 in 10 of a column's non-empty cells whole (holdText: its words),
  // between its minW and its w.
  function holdW(c, rows, withReach) {
    const px = pxMeter();
    const ws = [];
    for (const r of rows) {
      const t = c.holdText(r, withReach);
      if (t) ws.push(px(t));
    }
    if (!ws.length) return c.minW;
    ws.sort((a, b) => a - b);
    const p90 = ws[Math.min(ws.length - 1, Math.floor(ws.length * 0.9))];
    return Math.min(c.w, Math.max(c.minW, Math.ceil(p90) + 16 + 2));
  }

  // Combined QA (DESIGN 50): P4's floor, 32 characters of the title, holds beside the length word
  // that never gives way in the item cell ("12 d"). Re-QA: the floor is the plain row's. A row
  // with a stage ("submitted") is one of yours, about 5 of 940: its stage stays whole and takes
  // the length word's place (the panel and To do say the length), and its title keeps at least
  // 24 characters. When the widest stage row set the floor, getting there left Opportunities at
  // 1440 for want of 15px, and Funded's kind went with it.
  const TITLE_FLOOR = 32;
  const STAGE_TITLE_FLOOR = 24;
  function titleFloor(rows, withStage, withLen) {
    const px = pxMeter();
    let w = 0;
    for (const r of rows) {
      const st = withStage ? stageWords(r) : "";
      let n = px(shortTitle(r).slice(0, st ? STAGE_TITLE_FLOOR : TITLE_FLOOR));
      if (st) n += px(" · " + st);
      else if (withLen) {
        const l = lengthWord(r);
        if (l && l !== "–") n += px(" · " + l);
      }
      w = Math.max(w, n);
    }
    return Math.ceil(w) + 16 + 4; // the cell's 8px each side, and the sans " · " being wider
  }

  function fitColumns(cols, avail, kind, rows) {
    const sorted = kind ? sortState(kind).key : null;
    // the column set no longer depends on a focus: the "why" column carries its reason
    const lens = null;
    let shown = cols.map((c) =>
      typeof c.min === "function"
        ? Object.assign({}, c, { min: c.min(avail) })
        : c,
    );
    if (rows && rows.length)
      shown = shown.filter(
        (c) =>
          !c.empty ||
          (c.key === sorted && !sortState(kind).auto) ||
          rows.some((r) => !c.empty(r, lens)),
      );
    // A column that says something on only a few rows (under 15%) is not worth its width: the
    // few rows carry its words in their item cell instead (Opportunities' who can apply, your x).
    if (rows && rows.length)
      shown = shown.filter(
        (c) =>
          !c.sparse ||
          (c.key === sorted && !sortState(kind).auto) ||
          rows.filter((r) => !c.empty(r, lens)).length / rows.length >= SPARSE_SHARE,
      );
    // Without a lens, "topics" mostly repeats the explanation: below 1700px its width is
    // worth more as explanation (≈ 27 more characters at 1440).
    // On wide screens the name and the department get room for most whole values (the long
    // "Medicine: …" divisions still end in "…").
    // (the audit: at 1920 "what they work on" had ~250px empty while signal and dept were cut)
    const wide = { name: 220, dept: 320, signal: 240 };
    // a width measured in Menlo (7.83px a character, 16px padding) for the same words in the font that is
    // drawn: SF Mono in the Mac app is wider, and there every hour read "10:00 …"
    const asWide = (w) => Math.ceil((w - 16) * Math.max(1, textPx("0") / 7.83)) + 16;
    // "Jan 11, 6:59 AM": a row whose page states the hour needs the wider date cell
    if (kind === "deadlines" && rows && rows.some((r) => dueInstant(r)))
      shown = shown.map((c) => (c.key === "date" ? Object.assign({}, c, { w: asWide(DATE_TIME_W) }) : c));
    // DESIGN 50: "not announced" (13 characters, 118px with the padding) whole
    else if (kind === "deadlines" && rows && rows.some((r) => dateText(r).text === WHEN.NOT_ANNOUNCED))
      shown = shown.map((c) => (c.key === "date" ? Object.assign({}, c, { w: asWide(NOT_ANNOUNCED_W) }) : c));
    // DESIGN 53: "59 minutes left" whole, only while a row counts hours
    if (kind === "deadlines" && rows && rows.some((r) => WHEN.when({ at: dueInstant(r), exact: true }).hours))
      shown = shown.map((c) => (c.key === "left" ? Object.assign({}, c, { w: asWide(LEFT_HOURS_W) }) : c));
    if (kind === "deadlines" && avail >= 1500 && !ui.funded)
      shown = shown.map((c) => (c.key === "reach" ? Object.assign({}, c, { w: REACH_PLACE_W }) : c));
    if (kind === "people" && avail >= 1500)
      shown = shown.map((c) =>
        wide[c.key] ? Object.assign({}, c, { w: wide[c.key] }) : c,
      );
    if (rows && rows.length)
      shown = shown.map((c) => (c.fitText ? Object.assign({}, c, { w: fitTextW(c, rows) }) : c));
    // Re-QA (DESIGN 50): a wide column narrows only as far as 9 in 10 of its cells stay whole
    // (Funded's covers: 240 -> 150 cut 315 of 913 cells, 280 of them with travel)
    if (rows && rows.length)
      shown = shown.map((c) =>
        c.holdText && c.minW
          ? Object.assign({}, c, { hold: holdW(c, rows, !ui.panel && avail >= FUNDED_REACH) })
          : c,
      );
    // v12: under a smart filter the cell reads "4/8 quantum information: topic" (about 250px);
    // 212 cut the longer terms. Not from 1600px up, where the designed column set (status) keeps its room.
    if (kind === "people" && lens && window.innerWidth < 1600)
      shown = shown.map((c) =>
        c.key === "matches"
          ? Object.assign({}, c, { w: LENS_HITS_W, minW: LENS_HITS_MIN })
          : c,
      );
    // with the detail panel open the why column gives up width (the panel has the whole text)
    // so that status keeps its place at 1920
    if (kind === "people" && ui.panel)
      shown = shown.map((c) =>
        c.key === "relevance" && c.w > 212
          ? Object.assign({}, c, { w: 212 })
          : c,
      );
    // "undergrads ↑" needs 95px, "undergrads" 81: the arrow's room is there only while it is
    if (kind === "people" && sorted === "ug")
      shown = shown.map((c) => (c.key === "ug" ? Object.assign({}, c, { w: UG_SORTED_W }) : c));
    // DESIGN 51: the explanation is why you scan this list, so its column is sized to hold it
    // whole (516px at the 90th percentile, plus 16px of padding) and the rest give way to it.
    // "signal" (23% of rows have one) steps out below 1500px and is said in the panel instead;
    // the department is wide enough for "Data Science Institute". The Email list keeps its set.
    if (kind === "people" && cols.some((c) => c.key === "signal")) {
      if (avail < 1500) shown = shown.filter((c) => c.key !== "signal" || c.key === sorted);
      const stage = shown.some((c) => c.key === "status");
      const roomy = avail >= 1150;
      // the open panel shows the explanation whole, so the lab's name gets 18 characters there
      // (34 + 176 + 52 + 84 + 160 and the explanation's 300 are 806; a 1440 window has 811)
      const beside = ui.panel && avail >= 806;
      const wideAll = avail >= 1500;
      const w = {
        name: wideAll ? 200 : 176,
        dept: wideAll ? 330 : roomy && !stage ? 192 : stage || !beside ? 136 : 160,
        signal: wideAll ? 264 : 130,
      };
      const min = wideAll
        ? 540
        : roomy
          ? stage ? 456 : 496
          : ui.panel
            ? Math.max(300, Math.min(440, avail - 360))
            : 360;
      shown = shown.map((c) =>
        c.key === "research"
          ? Object.assign({}, c, { min })
          : w[c.key]
            ? Object.assign({}, c, { w: w[c.key] })
            : c,
      );
    }
    const narrow = narrowPanel(kind);
    if (narrow) {
      // the flexible width goes to the topic hits under a lens, else to the department
      const flexKey =
        shown.some((c) => c.key === "matches") && lens ? "matches" : "dept";
      shown = shown
        .filter((c) => c.key !== "research")
        .map((c) =>
          c.key === flexKey
            ? Object.assign({}, c, {
                w: 0,
                min: c.key === "matches" ? LENS_HITS_MIN : c.minW || c.w,
                pri: 0,
              })
            : c.key === "dept"
              ? Object.assign({}, c, { pri: 0 })
              : c,
        );
    }
    // With the checked deadlines' "needs mentor" column, "who can apply" gives way first.
    const mentor = shown.some((c) => c.key === "mentor");
    // v7c: with the Deadlines panel open, "kind" outranks the notes and the status (the panel
    // shows them for the focused row), and "who can apply" counts at its narrowest.
    const dlPanel = kind === "deadlines" && ui.panel;
    // v12: the panel says the kind, and the name is what the row is for.
    if (dlPanel) shown = shown.filter((c) => c.key !== "kind");
    const pri = (c) =>
      c.key === sorted
        ? 0
        : c.key === "matches"
          ? lens
            ? sortState(kind).auto
              ? 0 // the lens's hits are what you asked for; they stay while relevance orders
              : 1
            : 7
          // DESIGN 51: the lab stays in the list beside the open panel; your email status, which
          // the panel's strip shows, leaves before it. Under 780px (a 1280 window) the
          // explanation needs that room, as before.
          : c.key === "dept" && kind === "people" && ui.panel && avail >= LAB_STAYS
            ? 1.9
          : c.key === "left" && dlPanel
            ? 3.4 // v12: the date is beside it and the panel says it too
          : c.key === "who" && dlPanel
            ? 3.6
          : c.key === "otype" && dlPanel
            ? 3.5 // the panel's first line says the type
          // one row's stage never takes the kind away: its words follow the title, and the panel's
          // strip has it (the "to Docs" column left too little room for both at 1920)
          : c.key === "status" && dlPanel
            ? 3.6
          // DESIGN 50: with the panel open, length goes first and getting there before kind
          : c.key === "length" && dlPanel
            ? 3.9
          : c.key === "reach" && dlPanel
            ? 3.55
          // D103, D111: what the row is and whether you can get there stay in the row. Funded at
          // 1280 says the trip in "covers" (travel, travel (part)), so there it may leave.
          : c.key === "otype" && avail >= FULL_ROW
            ? 0
          : c.key === "reach" && avail >= (ui.funded ? FUNDED_REACH : FULL_ROW)
            ? 0
            : c.key === "kind" && dlPanel
              ? 3.7
              : c.key === "who" && mentor
                ? 2.9
                : c.pri;
    // v12: with the panel open the item's name is promised 400px (it was left whatever the
    // other columns did not use); columns drop, lowest priority first, until it fits.
    const floors = new Map();
    const floor = () => {
      if (kind !== "deadlines" || !rows || !rows.length) return 0;
      const has = (k) => shown.some((c) => c.key === k);
      // as the item cell decides (TODO_CELLS.program, leftOutWords)
      const withStage = !has("status");
      const withLen = !has("length");
      const k = withStage + "," + withLen;
      if (!floors.has(k)) floors.set(k, titleFloor(rows, withStage, withLen));
      return floors.get(k);
    };
    const width = (c) =>
      dlPanel && c.key === "who"
        ? c.minW
        : dlPanel && c.key === "program"
          ? Math.max(c.min, NAME_ROOM, floor())
          : c.key === "program"
            ? Math.max(c.w || c.min, floor())
            : c.w || c.min;
    const need = () => shown.reduce((s, c) => s + width(c), 0);
    // DESIGN 57: before length, link, open, kind or the trip leaves Opportunities, two columns
    // say the same in fewer letters: getting there drops "not stated", open keeps its number.
    // (Who can apply, a note or a stage goes first: its words then follow the title.)
    const shorten = () => {
      if (kind !== "deadlines" || dlPanel) return false;
      const c = ["reach", "open"].map((k) => shown.find((x) => x.key === k)).find((x) => x && x.shortW && !x.short);
      if (!c) return false;
      shown = shown.map((x) => (x === c ? Object.assign({}, c, { w: c.shortW, short: true }) : x));
      return true;
    };
    const SAID_IN_TITLE = ["who", "mentor", "vnote", "status", "starred"];
    while (need() > avail) {
      let worst = null;
      for (const c of shown)
        if (pri(c) > 0 && (!worst || pri(c) > pri(worst))) worst = c;
      if (!(worst && SAID_IN_TITLE.includes(worst.key)) && shorten()) continue;
      if (!worst) break;
      // DESIGN 50: before a column that says what the row is (kind, open) leaves, the wide
      // columns narrow towards their floor (Funded's covers, 240 -> 150, ellipsis; the panel has
      // the whole text). On People the explanation, cut on most rows anyway, gives room for the
      // status, department and links (PEOPLE_GIVE_FOR; DESIGN 46 keeps the links at 1280).
      // Re-QA: only when the narrowing alone keeps the column. It used to narrow and then drop
      // the column anyway (Funded at 1280 lost kind and still cut 315 covers cells), and on
      // People it narrowed the names (107 of 379 cut at 1280) to keep the links.
      const gives =
        kind === "people" && PEOPLE_GIVE_FOR.includes(worst.key)
          ? shown
              .filter((c) => c.key === "research" && !c.w && c.min > researchFloor(worst))
              .map((c) => [c, "min", c.min - researchFloor(worst)])
          : pri(worst) < 2
            ? shown
                .filter((c) => c.w && c.minW && c.w > (c.hold || c.minW))
                .map((c) => [c, "w", c.w - (c.hold || c.minW)])
            : [];
      let short = need() - avail;
      if (gives.length && gives.reduce((s, g) => s + g[2], 0) >= short) {
        shown = shown.map((c) => {
          const g = gives.find((x) => x[0] === c);
          if (!g || short <= 0) return c;
          const cut = Math.min(short, g[2]);
          short -= cut;
          return Object.assign({}, c, { [g[1]]: c[g[1]] - cut });
        });
        continue;
      }
      shown = shown.filter((c) => c !== worst);
      // DESIGN 63 (D174): the days left never leave the row: their words and their red go into the date cell
      if (worst.key === "left")
        shown = shown.map((c) =>
          c.key === "date" ? Object.assign({}, c, { label: "date · left", w: dateLeftW(rows), left: true }) : c,
        );
    }
    // ...and the program name stops at about 560px; "who can apply" shrinks to its narrowest
    // (150px, ellipsis; the panel has the whole text) so names win (v12).
    if (dlPanel && shown.some((c) => c.key === "who")) {
      const fixed = shown.filter((c) => c.key !== "program" && c.key !== "who");
      const rest = avail - fixed.reduce((s, c) => s + (c.w || c.min), 0);
      const prog = Math.max(NAME_ROOM, Math.min(560, rest - 150));
      shown = shown.map((c) =>
        c.key === "program"
          ? Object.assign({}, c, { w: prog })
          : c.key === "who"
            ? Object.assign({}, c, { w: 0, min: c.minW })
            : c,
      );
    }
    // Re-QA (DESIGN 50): with nothing left to drop (Funded at 1280 with the panel open), the
    // wide columns narrow to their minW before the title goes under its floor (P4): covers kept
    // 240px whole there while 439 titles fell under 32 characters
    if (kind === "deadlines" && rows && rows.length) {
      let short =
        shown.reduce((s, c) => s + (c.key === "program" ? Math.max(c.min, floor()) : width(c)), 0) -
        avail;
      shown = shown.map((c) => {
        if (short <= 0 || !c.w || !c.minW || c.w <= c.minW) return c;
        const cut = Math.min(short, c.w - c.minW);
        short -= cut;
        return Object.assign({}, c, { w: c.w - cut });
      });
    }
    let over = need() - avail;
    if (over > 0) {
      const flex = shown.find((c) => !c.w);
      const give = flex
        ? Math.max(0, Math.min(over, flex.min - (narrow ? 140 : 200)))
        : 0;
      over -= give;
      shown = shown.map((c) => {
        if (!c.w && flex) return Object.assign({}, c, { min: c.min - give });
        if (over > 0 && c.minW && c.w > c.minW) {
          const cut = Math.min(over, c.w - c.minW);
          over -= cut;
          return Object.assign({}, c, { w: c.w - cut });
        }
        return c;
      });
    }
    return shown;
  }

  // How many characters the department cell holds (one is as wide as the font draws it), so it lists
  // whole units and counts the rest (deptWords). Set by the page that is drawn, from its columns.
  let deptChars = 0;
  function setDeptChars(cols) {
    const d = cols.find((c) => c.key === "dept");
    const rest = cols.reduce((n, c) => n + (c === d ? 0 : c.w || c.min || 0), 0);
    const w = d ? d.w || tableWidth() - rest : 0;
    deptChars = Math.max(0, Math.floor((w - 16) / textPx("0")));
  }

  function tableWidth() {
    return Math.max(320, $("views").clientWidth - PAGE_PAD);
  }

  function colsFor(tab) {
    if (tab === "deadlines") return ui.funded ? FUNDED_COLS : DEADLINE_COLS;
    return RESEARCH ? RS.COLS : PEOPLE_COLS;
  }

  function colLabel(c, lens) {
    return c.label;
  }

  function firstDir(c, lens) {
    if (typeof c.first === "function") return c.first(lens);
    return c.first || 1;
  }

  function sortState(kind) {
    if (ui.sort[kind]) return ui.sort[kind];
    if (kind === "deadlines") return { key: "date", dir: 1, auto: true };
    if (RESEARCH) {
      const key = RS.COLS.find((c) => c.saved === ui.rs.resort).key;
      return { key, dir: 1, auto: key === "relevance" };
    }
    return { key: "relevance", dir: 1, auto: true };
  }

  function sortWords(kind) {
    const over = orderOverride(kind);
    if (over) return over;
    const st = sortState(kind);
    const lens = kind === "people" ? currentLens() : null;
    const c = colsFor(kind).find((x) => x.key === st.key);
    if (!c) return "";
    if (kind === "people" && onResearch() && ORDER.isMoved(RS.lists(ui.tab))) return c.label + ", your order";
    const w = typeof c.words === "function" ? c.words(lens) : c.words;
    return (
      (c.menu || colLabel(c, lens)) +
      " " +
      (st.dir > 0 ? "↑ " + w[0] : "↓ " + w[1])
    );
  }

  function byTitle(a, b) {
    return clean(a.title).localeCompare(clean(b.title));
  }

  function comparator(kind, lens) {
    const st = sortState(kind);
    const c = colsFor(kind).find((x) => x.key === st.key) || colsFor(kind)[1];
    return (a, b) => {
      const va = c.val(a, lens);
      const vb = c.val(b, lens);
      const na = va == null || va === "";
      const nb = vb == null || vb === "";
      if (na !== nb) return na ? 1 : -1;
      if (!na) {
        const d =
          typeof va === "number"
            ? va - vb
            : String(va).localeCompare(String(vb));
        if (d) return d * st.dir;
      }
      // within a tie of another sort (a department, the same status) the better fit comes first.
      // Never the one that is easier to get into: that is a sort you choose (D042)
      if (kind === "people" && st.key !== "relevance") {
        const d = (fitRank(a) ?? 0) - (fitRank(b) ?? 0);
        if (d) return d;
      }
      // To do: equal relevance falls back to the soonest date (a deadline is still the tie-break)
      if (kind === "deadlines" && st.key === "relevance") {
        const da = dueKey(a);
        const db = dueKey(b);
        if ((da == null) !== (db == null)) return da == null ? 1 : -1;
        if (da != null && da !== db) return da - db;
      }
      // equal fit: item.tiebreak (activity and prestige, from the evidence rating), else prestige
      if (kind === "people") {
        const d = tieOf(b) - tieOf(a);
        if (d) return d;
      }
      return byTitle(a, b);
    };
  }

  function tieOf(item) {
    const t = Number.isFinite(item.tiebreak) ? item.tiebreak : prestigeOf(item);
    return t == null ? -1 : t;
  }

  // Stable partitions on top of the sort: starred first (when pinned), then the rest, then
  // past programs and "not for me" rows (greyed). Nothing is ever hidden by these.
  function arrange(rows) {
    // off-topic only sinks as a guess: once a rating (yours or the AI's) speaks, it orders the row
    const low = (i) =>
      isGrey(i) ||
      isPastItem(i) ||
      (isOffTopic(i) &&
        !isStarred(i) &&
        (relevance(i) || {}).source === "rule");
    const rest = rows.filter((i) => !low(i));
    const top = ui.pin ? rest.filter(isStarred) : [];
    const mid = ui.pin ? rest.filter((i) => !isStarred(i)) : rest;
    return top.concat(mid, rows.filter(low));
  }

  function buildGrid(label, cols, st, lens) {
    const table = el("table", "grid");
    table.setAttribute("role", "grid");
    table.setAttribute("aria-label", label);
    const colgroup = el("colgroup");
    const head = el("tr");
    head.setAttribute("role", "row");
    for (const c of cols) {
      const col = el("col", "c-" + c.key);
      if (c.w) col.width = c.w; // a presentational attribute, not a style (CSP-safe)
      colgroup.appendChild(col);
      const th = el("th", "h-" + c.key);
      th.setAttribute("role", "columnheader");
      th.dataset.col = c.key;
      const name = colLabel(c, lens);
      th.appendChild(el("span", "th-label", name));
      if (c.val && st) {
        th.classList.add("sortable");
        const on = st.key === c.key;
        const autoSet =
          st.auto &&
          ["People", "Starred", "Research"].includes(label) &&
          orderOverride("people");
        th.setAttribute(
          "aria-sort",
          on && !autoSet ? (st.dir > 0 ? "ascending" : "descending") : "none",
        );
        // focus or meaning is ordering the list: no column carries the arrow
        const auto =
          st.auto &&
          ["People", "Starred", "Research"].includes(label) &&
          orderOverride("people");
        if (on && !auto) {
          th.classList.add("sorted");
          th.appendChild(el("span", "th-arrow", st.dir > 0 ? " ↑" : " ↓"));
        }
      }
      head.appendChild(th);
    }
    const thead = el("thead");
    thead.appendChild(head);
    const tbody = el("tbody");
    table.append(colgroup, thead, tbody);
    return { table, tbody };
  }

  // Put ``nodes`` (the table's rows, in order) into ``tbody`` touching only what differs: rows
  // that are already in place are left alone, so the browser has nothing to lay out for them.
  // A row built anew that says the same as the one on the page gives way to it, so the browser lays
  // out only what changed: with 2,000 labs that is the difference between a star at once and in a second.
  function keptRow(old, row) {
    if (!old || old === row) return row;
    if (old.matches(".sel, .picked, .pin-end") || old.getAttribute("aria-selected") === "true") {
      old.classList.remove("sel", "picked", "pin-end");
      old.setAttribute("aria-selected", "false");
      for (const st of old.querySelectorAll(".stop")) {
        st.tabIndex = -1;
        if (st.hasAttribute("aria-selected")) st.setAttribute("aria-selected", "false");
      }
    }
    return old.isEqualNode(row) ? old : row;
  }

  function syncRows(tbody, built) {
    const had = new Map();
    for (const tr of tbody.rows) if (tr.dataset.key) had.set(tr.dataset.key, tr);
    const nodes = had.size ? built.map((n) => keptRow(had.get(n.dataset.key), n)) : built;
    const want = new Set(nodes);
    for (let c = tbody.firstChild; c;) {
      const next = c.nextSibling;
      if (!want.has(c)) c.remove();
      c = next;
    }
    let cur = tbody.firstChild;
    for (const n of nodes) {
      if (n === cur) cur = cur.nextSibling;
      else tbody.insertBefore(n, cur);
    }
  }

  // A long table (labs by field, everything funded) shows its first rows at once, always past the
  // cursor's; the rest follows in the next moments, and at once when a key needs it (navRows).
  const FIRST_ROWS = 160;
  const NEXT_ROWS = 240;
  const tails = new Map(); // tbody's host -> { tbody, nodes, timer }
  function dropTail(host) {
    const t = tails.get(host);
    if (t) clearTimeout(t.timer);
    tails.delete(host);
  }
  function takeTail(host, all) {
    const t = tails.get(host);
    if (!t) return;
    t.tbody.append(...t.nodes.splice(0, all ? t.nodes.length : NEXT_ROWS));
    clearTimeout(t.timer);
    if (t.nodes.length) t.timer = setTimeout(() => takeTail(host), 0);
    else tails.delete(host);
    markPicked();
  }

  // Show a freshly built table in ``host``. When the table already there has the same columns
  // and header, keep it and sync its rows; else swap the whole table in.
  function mountGrid(host, table, tbody, nodes) {
    for (const n of nodes) if (n.classList.contains("empty")) pressable(n);
    dropTail(host);
    const old = host.firstElementChild;
    // the header as text: each column's width, label, classes and sort state
    const head = (t) =>
      Array.from(t.querySelectorAll("col"), (c) => c.className + c.width)
        .concat(
          Array.from(t.querySelectorAll("th"), (h) =>
            [h.className, h.textContent, h.getAttribute("aria-sort")].join("~"),
          ),
        )
        .join("|");
    const same = (a, b) => head(a) === head(b);
    if (
      old &&
      old.tagName === "TABLE" &&
      host.childElementCount === 1 &&
      same(old, table)
    ) {
      mountRows(host, old.tBodies[0], nodes);
      fitFoot();
      return;
    }
    mountRows(host, tbody, nodes, () => host.replaceChildren(table));
    fitFoot();
  }

  // ``nodes`` as the rows of ``tbody``: the first ones now and, where many more follow, the rest as the
  // tail. Never fewer than stand there already, so a redraw keeps its rows and where you scrolled to.
  function mountRows(host, tbody, nodes, placed) {
    const nav = ui.nav[host.id.replace("panel-", "")];
    const at = nav && nav.rowKey ? nodes.findIndex((n) => n.dataset.key === nav.rowKey) : 0;
    const first = Math.max(FIRST_ROWS, at + FIRST_ROWS / 2, tbody.rows.length);
    const later = nodes.length > first + NEXT_ROWS ? nodes.splice(first) : [];
    syncRows(tbody, nodes);
    if (placed) placed();
    if (later.length) {
      const tail = { tbody, nodes: later.slice(), timer: 0 };
      tails.set(host, tail);
      tail.timer = setTimeout(() => takeTail(host), 0);
      nodes.push(...later); // the caller's list stays whole
    }
  }

  // DESIGN 51: the list's box ends where a row ends, so the footer never slices one. The few
  // pixels left under it (less than a row) go to a margin. Measured where the list stands scrolled
  // (DESIGN 63): rows have more than one height, so after a jump the edge falls elsewhere in a row.
  let footFrame = 0;
  function fitFoot(atOnce) {
    cancelAnimationFrame(footFrame);
    const fit = () => {
      const v = $("views");
      const table = panel(ui.tab).querySelector(":scope > table.grid, :scope > * > table.grid");
      const room = v.parentElement.clientHeight;
      let margin = 0;
      if (table && table.getClientRects().length && room) {
        const top = table.getBoundingClientRect().top + v.scrollTop - v.getBoundingClientRect().top;
        const rows = table.rows;
        const edge = v.scrollTop + room;
        // the last row that starts above the edge (rows are in order: halve the range)
        let lo = 0;
        let hi = rows.length - 1;
        while (lo < hi) {
          const mid = (lo + hi + 1) >> 1;
          if (top + rows[mid].offsetTop < edge) lo = mid;
          else hi = mid - 1;
        }
        const at = top + rows[lo].offsetTop;
        if (lo > 1 && at + rows[lo].offsetHeight > edge + 0.5) margin = edge - at;
      }
      const px = margin > 0 ? margin + "px" : "";
      if (v.style.marginBottom !== px) v.style.marginBottom = px;
    };
    if (atOnce) fit();
    else footFrame = requestAnimationFrame(fit);
  }

  function navRow(key, cls) {
    const tr = el("tr", cls || "");
    tr.setAttribute("role", "row");
    tr.dataset.nav = "1";
    tr.dataset.key = key;
    tr.setAttribute("aria-selected", "false");
    return tr;
  }

  function cell(cls, text) {
    const td = el("td", cls, text);
    td.setAttribute("role", "gridcell");
    return td;
  }

  function stop(node, key, action) {
    node.classList.add("stop");
    node.dataset.key = key;
    node.dataset.action = action;
    node.tabIndex = -1;
    if (node.tagName === "TD") node.setAttribute("aria-selected", "false");
    return node;
  }

  function fullRow(cls, colspan, text) {
    const tr = el("tr", cls);
    tr.setAttribute("role", "row");
    const td = cell("full", text);
    td.colSpan = colspan;
    tr.appendChild(td);
    return tr;
  }

  // A text cell the cursor can stand on: Enter opens the details, which hold
  // the full value. No hover tooltips in the lists (v7): the panel already says it all.
  function textCell(key, cls, text) {
    return stop(cell(cls, text), key, "panel");
  }

  // ---- shared cells ----------------------------------------------------------------------

  function starCell(id) {
    const r = store.rec(id);
    const td = stop(
      cell("star" + (r.star ? " on" : ""), r.star ? "x" : ""),
      "star",
      "star",
    );
    td.setAttribute("aria-label", r.star ? "Starred" : "Not starred");
    return td;
  }

  // ``words``: given on the To do page's Outreach, where a due follow-up is the row's red
  // label, so the cell keeps the stage. Every cell reads the Settings words (DESIGN 40).
  // The People email cell's words (cycleCell for a level), for its column's width.
  function levelText(id) {
    const r = store.rec(id);
    if (!r.level) return "";
    const said = OUT_WORDS[r.level] || r.level;
    if (followDue(id)) return "↩ follow up";
    const when = r.dates[r.level] ? ago(r.dates[r.level]).replace(" ago", "") : "";
    return (r.level === "replied" ? "✓ " : "") + said + (when ? " " + when : "");
  }

  function cycleCell(id, kind, words) {
    const r = store.rec(id);
    const item = kind === "app" ? findItem(id) : null;
    // a program reads the stage its panel lights (its kit's too), on every row (DESIGN 40)
    const value = kind === "level" ? r.level : item ? liveStage(item) : r.app;
    const td = stop(cell("status"), "status", kind);
    const due = kind === "level" && !words ? followDue(id) : null;
    const said = value
      ? (words || (kind === "level" ? OUT_WORDS : APP_WORDS))[value] || value
      : "";
    if (value) {
      td.classList.add("lvl-" + value.replace(/ /g, "-"));
      td.appendChild(
        value === "replied"
          ? el("span", "good", "✓ " + said)
          : due
            ? el("span", "follow-due", "↩ follow up")
            : el("span", "cycle-value", said),
      );
      const when = r.dates[value]
        ? ago(r.dates[value]).replace(" ago", "")
        : "";
      if (when && !due) td.appendChild(el("span", "cycle-when", " " + when));
    }
    td.setAttribute(
      "aria-label",
      (kind === "level" ? "Status: " : "Application: ") + (said || "none"),
    );
    return td;
  }

  function notesCell(id) {
    const note = store.rec(id).note;
    const td = stop(cell("notes"), "notes", "note");
    if (note) {
      td.appendChild(el("span", "note-mark", "✎"));
      td.setAttribute("aria-label", "Note: " + note);
    } else td.setAttribute("aria-label", "No note");
    return td;
  }

  // ---- link health -----------------------------------------------------------------------
  //
  // The pipeline's link check marks links in item.link_status ({url: status}). Only these four
  // are shown: broken (struck through), suspect and wrong_landing (marked "?"), bot_blocked (a
  // small "*": the site refuses automated checks, so it may need a real browser). Each says
  // so in words in the panel (and to screen readers); nothing is shown on hover.

  const LINK_MARKS = {
    broken: { mark: "", note: "broken (failed on two checks)" },
    suspect: {
      mark: "?",
      note: "may be broken (failed once; checked again tomorrow)",
    },
    wrong_landing: { mark: "?", note: "lands on another page (maybe moved)" },
    bot_blocked: {
      mark: "*",
      note: "may need a browser (the site blocks automated checks)",
    },
  };

  function linkStatus(item, url) {
    const m = item && isObj(item.link_status) ? item.link_status : null;
    if (!m || !url) return "";
    const raw = clean(url).trim();
    const parsed = safeUrl(raw);
    const v = own(m, raw)
      ? m[raw]
      : parsed && own(m, parsed.href)
        ? m[parsed.href]
        : "";
    return own(LINK_MARKS, v) ? v : "";
  }

  // One link slot. The anchor itself is the stop (so it can hold focus, and the browser's own
  // ⌘/Ctrl+Enter and ⌘-click open it in a background tab). Empty slots keep the alignment.
  // ``glyph``: a compact mark shown instead of the word (the People links column, where the word
  // would repeat on every row); the word stays as the accessible name, the header explains the marks.
  const LINK_GLYPH = { lab: "⌂", page: "↗", email: "@" };
  // one visible character after an email that came only from AI research (not an official
  // address); the legend under the toolbar says so, the accessible name spells it out
  const RESEARCH_MARK = "†";
  const RESEARCH_LEGEND = "† email from AI research, not an official address";

  function linkSlot(url, label, key, item, glyph) {
    const slot = el("span", "slot slot-" + key);
    const parsed = url ? safeUrl(url) : null;
    if (parsed) {
      const st = linkStatus(item, url);
      const a = el("a", "cell-link" + (glyph ? " glyph" : "") + (st ? " lk-" + st : ""), glyph || label);
      if (glyph) a.setAttribute("aria-label", label);
      a.href = parsed.href;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      stop(a, key, "link");
      if (st && LINK_MARKS[st].mark)
        a.appendChild(el("span", "lk-mark", LINK_MARKS[st].mark));
      if (st) a.setAttribute("aria-label", label + ", " + LINK_MARKS[st].note);
      slot.appendChild(a);
    } else if (addressOk(addressIn(url || "")))
      slot.appendChild(stop(addressButton(addressIn(url), glyph ? LINK_GLYPH.email : "email"), key, "address"));
    return slot;
  }

  // Not doing (v18; stored as nfm) folds a row into its page's Not doing section.
  function isGrey(item) {
    return store.nfm(clean(item.id)) || EVENTS.off(item);
  }

  // ---- people ----------------------------------------------------------------------------

  function researchText(item) {
    return item.manual
      ? firstLine(store.rec(clean(item.id)).note)
      : research(item);
  }

  // What the lab's own website says about undergraduates (the crawl in item.lab_crawl), else
  // the AI profile's reading of it. kind: "welcomes" | "has" | "no" | null.
  function crawlOf(item) {
    return isObj(item.lab_crawl) ? item.lab_crawl : null;
  }

  function ugInfo(item) {
    const c = crawlOf(item);
    const kinds = {
      welcomes: "welcomes",
      "has undergrads": "has",
      "past undergrads": "past",
      "not taking": "no",
    };
    const fromCrawl = c && kinds[c.signal]
      ? {
          kind: kinds[c.signal],
          quote: c.evidence,
          summary: c.evidence_kind === "summary",
          url: c.source_url,
          n: c.undergrads || 0,
          alumni: c.alumni_undergrads || 0,
          crawl: true,
        }
      : null;
    // an explicit sentence (welcomes / says no) outranks a list of members; the lab's own
    // site outranks the AI profile's reading of it
    if (fromCrawl && fromCrawl.kind !== "has" && fromCrawl.kind !== "past") return fromCrawl;
    const p = profileOf(item);
    const pol = p ? p.undergrad_policy : "";
    if (pol === "welcomes" || pol === "no")
      return {
        kind: pol === "no" ? "no" : "welcomes",
        quote: p.undergrad_quote,
        url: p.undergrad_quote_url,
        n: fromCrawl ? fromCrawl.n : 0,
        alumni: 0,
        crawl: false,
      };
    // last: what AI lab-site research says (item.contacts.undergrads), labelled as such; gone
    // once the crawler has read the researched link, and linked only when that link is shown
    const co = isObj(item.contacts) ? item.contacts : null;
    const rUrl = co ? clean(co.research_lab_url || "") : "";
    const readIt = c && rUrl && sameLink(c.lab_url, rUrl) && c.signal !== "unread";
    const researched =
      co && kinds[co.undergrads] && !readIt
        ? {
            kind: kinds[co.undergrads],
            quote: co.undergrad_quote || "",
            summary: "research",
            url: rUrl && sameLink(labLink(item), rUrl) ? rUrl : null,
            n: fromCrawl ? fromCrawl.n : 0,
            alumni: fromCrawl ? fromCrawl.alumni : 0,
            crawl: false,
            researched: true,
          }
        : null;
    if (researched && (researched.kind === "welcomes" || researched.kind === "no"))
      return researched;
    // a verified profile quote the gate read as a roster ("has") or as dated ("past"): used
    // where the crawl is silent, and a current roster over the crawl's "past"
    if (
      (pol === "has" || pol === "past") &&
      (!fromCrawl || (pol === "has" && fromCrawl.kind === "past"))
    )
      return {
        kind: pol,
        quote: p.undergrad_quote,
        url: p.undergrad_quote_url,
        n: fromCrawl ? fromCrawl.n : 0,
        alumni: fromCrawl ? fromCrawl.alumni : 0,
        crawl: false,
      };
    return fromCrawl || researched || { kind: null };
  }

  function sameLink(a, b) {
    const norm = (u) => clean(u || "").toLowerCase().replace(/\/+$/, "");
    return Boolean(a && b) && norm(a) === norm(b);
  }

  // 0 welcomes, 1 has undergrads listed, 2 says no; null when nothing is known.
  function ugValue(item) {
    const k = ugInfo(item).kind;
    return k === "welcomes" ? 0 : k === "has" ? 1 : k === "no" ? 2 : k === "past" ? 3 : null;
  }

  function levelValue(item) {
    const lvl = store.rec(clean(item.id)).level;
    return lvl ? LEVELS.length - LEVELS.indexOf(lvl) : null; // replied 1, emailed 2, …
  }

  function linkCount(item) {
    if (item.manual) return item.url ? 1 : 0;
    return [labLink(item), item.contact_url, addressOk(emailOf(item))].filter(
      Boolean,
    ).length;
  }

  function starValue(item) {
    const r = store.rec(clean(item.id));
    if (!r.star) return null;
    const t = r.star_at ? new Date(r.star_at).getTime() : 0;
    return -t; // ascending = most recently starred first
  }

  // The one hit worth showing in the row ("interpretability: paper title"): the one found in the most telling place (a topic
  // tag before a one-liner before a paper title...), the earlier term on a tie.
  function bestHit(hits) {
    let best = null;
    let rank = Infinity;
    for (const h of hits) {
      const r = SMART.SOURCES.indexOf(h.where[0]);
      if (r < rank) {
        best = h;
        rank = r;
      }
    }
    return best;
  }

  // The merged status column: your own status when you have one (that is the news), else what
  // the lab says about undergraduates (the access news before you have written to them).
  function statusValue(item) {
    const lvl = levelValue(item);
    if (lvl) return lvl;
    const u = ugValue(item);
    return u == null ? null : 10 + u;
  }

  // An AI rating of a person (0 to 3) from the exported data: {score, why}. It annotates and
  // sorts; it never hides a row. No rating (or one that is not 0 to 3) reads as nothing, not 0.
  function ratingOf(item) {
    const r = item && item.rating;
    if (!isObj(r) || !Number.isInteger(r.score) || r.score < 0 || r.score > 3)
      return null;
    return { score: r.score, why: clean(r.why), model: clean(r.model) };
  }

  // ---- relevance: the one order ------------------------------------------------------------
  //
  // One number orders People and To do: your own 1 to 5 rating of the row if you gave one (r,
  // placed on the 0 to 3 order as (n - 1) * 0.75), else the AI rating (0 to 3, from your
  // materials), else the rule-based fit tier (core 2, maybe 1, off-topic 0; it only orders the
  // rows nothing has rated and is never shown as a rating). The rule tier also breaks ties
  // between equal scores. Focus chips and meaning search only narrow or nudge this order: they
  // call relevance(item) and never keep a second ranking. Nothing is ever hidden.
  const RULE_SCORE = { core: 2, maybe: 1, "off-topic": 0 };
  const TIER_BONUS = { core: 0.2, maybe: 0.1, "off-topic": 0 };
  // at equal score: your rating, then the AI's, then a guess; the tier only breaks ties within a source
  const SOURCE_BONUS = { mine: 0.6, ai: 0.3, rule: 0 };

  // {score 0..3, sort (score plus the tier tie-break), source: mine | ai | rule, why, ai (the AI
  // rating it overrides, or null), tier}, or null when nothing says anything about the item.
  function relevance(item) {
    if (!item) return null;
    const id = clean(item.id);
    const rec = id ? store.rec(id) : null;
    const tier = tierOfItem(item);
    const bonus = tier ? TIER_BONUS[tier] : 0;
    const ai = ratingOf(item);
    if (rec && rec.mine_fit != null)
      return {
        score: (rec.mine_fit - 1) * 0.75,
        sort: (rec.mine_fit - 1) * 0.75 + SOURCE_BONUS.mine + bonus,
        source: "mine",
        why: clean(rec.mine_why),
        ai,
        tier,
      };
    if (ai)
      return {
        score: ai.score,
        sort: ai.score + SOURCE_BONUS.ai + bonus,
        source: "ai",
        why: ai.why,
        ai,
        tier,
      };
    if (!tier) return null;
    return {
      score: RULE_SCORE[tier],
      sort: RULE_SCORE[tier] + bonus,
      source: "rule",
      why: clean((tierInfo(item) || {}).why),
      ai: null,
      tier,
    };
  }

  // The AI's 1 to 5 fit (rating.fit, from `atelier me evidence`); null when there is none. The cell
  // shows only this number: no word for "nothing", the why is in the details panel.
  // The evidence rating (`atelier me evidence`) rides on item.evidence: {fit, why, ai_role,
  // ai_evidence, fields}. Older data carried the same keys on item.rating / the item itself.
  const evOf = (item) =>
    item && isObj(item.evidence)
      ? item.evidence
      : item && isObj(item.rating) && item.rating.fit != null
        ? item.rating
        : null;
  function fitOf(item) {
    const r = evOf(item);
    const f = isObj(r) ? r.fit : null;
    return Number.isInteger(f) && f >= 1 && f <= 5 ? f : null;
  }

  // The words of the 1 to 5 scale, the same for the AI's fit and your own rating (r): the
  // evidence rating's own definitions (atelier/me/evidence.py).
  const FIT_WORDS = ["", "off-topic", "loose link", "some overlap", "strong overlap", "core"];
  // The number the relevance cell shows and the order uses: your rating when you gave one
  // (it overrides the AI's), else the AI's 1 to 5 fit. {n, mine} or null.
  function shownFit(item) {
    const id = item ? clean(item.id) : "";
    const rec = id ? store.rec(id) : null;
    if (rec && rec.mine_fit != null) return { n: rec.mine_fit, mine: true };
    const f = fitOf(item);
    return f == null ? null : { n: f, mine: false };
  }

  const RULE_FIT = { core: 3.5, maybe: 2.5, "off-topic": 1.5 };
  const RELEVANCE_COL = {
    key: "relevance",
    label: "fit",
    w: 52,
    pri: 1,
    val: (i) => fitRank(i),
    empty: (i) => shownFit(i) == null,
    words: ["best", "worst"],
  };
  // The order of fit, smallest first, or null.
  function fitRank(i) {
      const f = shownFit(i);
      if (f != null) return -(10 + f.n); // rated rows, best first
      // unrated (or too thin to rate): the rule tier placed on the 1 to 5 scale (core 3.5,
      // between fit 4 and fit 3), never below every rated row; nothing is ever shown for it
      const t = tierOfItem(i);
      if (t) return -(10 + RULE_FIT[t]);
      const r = relevance(i);
      return r ? -r.sort : null;
  }

  // What the lab's own site says about undergraduates, taken 1:1 from the crawl verdict
  // (item.lab_crawl.signal); "unread" and no crawl say nothing. Without a crawl, the AI profile's
  // explicit "welcomes" or "no" is used; nothing is ever inferred.
  const UG_LEGEND = [
    ["open", "welcomes undergrads"],
    ["has", "has them"],
    ["had", "had them"],
    ["no", "not taking"],
    ["–", "not mentioned"],
    ["blank", "not read"],
  ];
  const ugLegendText = () =>
    "undergrads: " + UG_LEGEND.map(([c, w]) => c + " = " + w).join(" · ");
  // What the narrow undergrads column shows: [the words, the sort rank, the short code]. One
  // reader of the lab crawl (ugInfo, above) feeds this and the detail panel.
  const UG_WORDS = {
    welcomes: ["welcomes undergrads", 0, "open"],
    has: ["has undergrads", 1, "has"],
    past: ["had undergrads", 3, "had"],
    no: ["not taking", 5, "no"],
  };
  function ugShown(item) {
    const u = ugInfo(item);
    if (u.kind && own(UG_WORDS, u.kind)) {
      const w = UG_WORDS[u.kind];
      return Object.assign({}, u, { text: w[0], rank: w[1], code: w[2] });
    }
    const c = crawlOf(item);
    if (c && c.signal === "none found")
      return { kind: null, text: "doesn't mention", rank: 4, code: "–", quote: "", url: "" };
    return null;
  }

  // The "signal" column: a top award if one is verified, else the year of a recent paper when a
  // paper title carries one. Muted and short; blank when there is nothing.
  function signalOf(item) {
    const x = extrasOf(item);
    const p = profileOf(item);
    const awards = list(x && x.awards)
      .concat(list(p && p.awards))
      .filter(isObj)
      .map((g) => clean(g.text))
      // a name, not a sentence: short, and not about "I", "he" or "is a member"
      .filter(
        (t) =>
          t &&
          t.length <= 40 &&
          !/\b(I|he|she|they|his|her|their|is a|was a|has)\b/i.test(t),
      );
    if (awards.length) return { text: awards[0], rank: 2000 };
    const h = x && Number.isFinite(x.h_index) && x.h_index > 0 ? x.h_index : 0;
    if (h) return { text: "h-index " + h, rank: 1000 + h };
    const cites = x && Number.isFinite(x.citations) ? x.citations : 0;
    if (cites >= 100)
      return {
        text:
          (cites >= 10000
            ? Math.round(cites / 1000) + "k"
            : (cites / 1000).toFixed(1).replace(/\.0$/, "") + "k") +
          " citations",
        rank: 500 + Math.min(cites / 1000, 400),
      };
    return null;
  }

  // A rating's "why" cut off by the model: end at a whole word with an ellipsis.
  function tidyWhy(text) {
    const t = clean(text || "").trim();
    return !t || /[.!?”")\]…]$/.test(t) ? t : t.replace(/\s+\S*$/, "") + "…";
  }

  // Why somebody fits, as the rating wrote it. Art is an interest of its own, so an artist's reason does
  // not go on to say what they do not do ("but shows no AI angle"): that clause is left out until they
  // are rated again (DESIGN 60).
  const ARTS = ["art", "film"];
  const isArtist = (item) =>
    Boolean(item.art_profile || item.art_software) ||
    [item.field_main].concat(list(item.field_others)).some((f) => ARTS.includes(f));
  function whyFits(item, text) {
    const said = clean(text || "").trim();
    if (!isArtist(item)) return tidyWhy(said);
    const kept = said.replace(MISSING, "").replace(/[\s,;:]+(?=\.?$)/, "").trim();
    return tidyWhy(kept.length < 4 ? "" : /[.!?…]$/.test(kept) || !/[.!?]$/.test(said) ? kept : kept + ".");
  }

  // ai_role (builds | studies | uses) and fields[] from the evidence rating; null / [] when absent
  const AI_ROLES = {
    builds: "Builds AI",
    studies: "Studies AI",
    uses: "Uses AI in another field",
  };
  function aiRoleOf(item) {
    const e = evOf(item);
    const r = clean((e && e.ai_role) || (isObj(item.ai_use) && item.ai_use.role) || item.ai_role || "")
      .toLowerCase()
      .replace(/_ai$/, "");
    return own(AI_ROLES, r) ? r : null;
  }
  function fieldsOf(item) {
    const e = evOf(item);
    return list(e && list(e.fields).length ? e.fields : item.fields)
      .map((f) => clean(f))
      .filter(Boolean);
  }

  // ---- the area filter: AI involvement x field (People) -----------------------------------------
  //
  // "Any AI" (the default) is the union of the three roles and "uncertain", so a person with no
  // ai_role is not listed until you pick "Any"; the count line says how many that hides. With no ai_role in the
  // data at all (the evidence rating has not run) the filter does nothing and says so.

  const hasAiData = () => faculty.some((f) => aiRoleOf(f));
  // "uncertain" (the rater could not back a role) stays unset but passes "Any AI": never hidden
  const anyAi = (f) =>
    !!aiRoleOf(f) ||
    clean((evOf(f) || {}).ai_role || f.ai_role || "").toLowerCase() === "uncertain";
  // "Any AI" also keeps the people nothing has rated yet (AI unknown): never a silent hide
  const aiUnknown = (f) => !aiRoleOf(f) && (!evOf(f) || isThin(f));
  const passesAnyAi = (f) => anyAi(f) || aiUnknown(f);

  function passArea(item) {
    if (item.manual) return true;
    // DESIGN 50: a star pinned on top ("starred first") is never filtered out of the pin: All
    // pinned 9 stars while Starred and the Email list had 10 (the AI filter hid one)
    if (ui.pin && isStarred(item)) return true;
    if (ui.ai !== "any" && hasAiData()) {
      const role = aiRoleOf(item);
      if (ui.ai === "any-ai" ? !passesAnyAi(item) : role !== ui.ai) return false;
    }
    return !ui.field || fieldsOf(item).includes(ui.field);
  }

  function fieldCounts() {
    const n = new Map();
    for (const f of faculty)
      for (const x of new Set(fieldsOf(f))) n.set(x, (n.get(x) || 0) + 1);
    return Array.from(n).sort(
      (a, b) => b[1] - a[1] || a[0].localeCompare(b[0]),
    );
  }

  function areaWords() {
    const ai = AI_FILTERS.find((f) => f[0] === ui.ai);
    return [
      hasAiData() && ui.ai !== "any" ? ai[1].replace(/ \(.*\)$/, "") : "",
      ui.field,
    ]
      .filter(Boolean)
      .join(" · ");
  }

  function setArea(ai, field) {
    pushUndo("area filter");
    if (RESEARCH) {
      if (ai != null) ui.ai = ui.rs.ai = ai;
      if (field != null) ui.rs.fields = field ? [field] : [];
      ui.rsShut.clear();
    }
    if (ai != null) ui.ai = prefs.ai = ai;
    if (field != null) ui.field = prefs.field = field;
    savePrefs();
    ui.nav[ui.tab].rowKey = null;
    ui.nav[ui.tab].rowIndex = 0;
    rerenderLists();
    if (ui.tab === "people") restore(false);
  }

  // DESIGN 50: a menu a key opened from the table gives focus back to the table, on a pick and
  // on Esc (focus was left on the toolbar button, where the same key then "did nothing").
  function openAiMenu(fromTable) {
    openMenu(
      $("ai-role"),
      AI_FILTERS.map(([v, l]) => [
        v,
        l,
        v === "any"
          ? faculty.length
          : v === "any-ai"
            ? faculty.filter(passesAnyAi).length
            : faculty.filter((f) => aiRoleOf(f) === v).length,
      ]),
      ui.ai,
      (v) => {
        setArea(v, null);
        if (fromTable === true) restore(true);
        else $("ai-role").focus();
      },
      fromTable === true,
    );
  }

  function openFieldMenu(fromTable) {
    openMenu(
      $("field"),
      RESEARCH
        ? RS.fieldChoices(ui.rs).map(([id, name, n]) => [id, name, fmtN(n)])
        : [["", "Any", faculty.length]].concat(fieldCounts().map(([f, n]) => [f, f, n])),
      RESEARCH ? ui.rs.fields[0] || "" : ui.field,
      (v) => {
        setArea(null, v);
        if (fromTable === true) restore(true);
        else $("field").focus();
      },
      fromTable === true,
    );
  }

  // e on People and Starred: make a smart filter, edit one, or clear the one that is on.
  function openSmartFilterMenu(fromTable) {
    const options = [["new", "New smart filter…"]].concat(
      lenses.list.map((l) => [
        "edit:" + l.id,
        "Edit: " + l.name,
        ui.focus.includes(l.id) ? "on" : l.topics.length + " terms",
      ]),
    );
    if (ui.focus.length) options.push(["clear", "Clear the smart filter (0)"]);
    openMenu(
      $("sort"),
      options,
      "",
      (v) => {
        if (v === "clear") return setLens("", false);
        openLensEditor(v === "new" ? null : v.slice("edit:".length));
      },
      fromTable === true,
    );
  }

  const AZ = ["A→Z", "Z→A"];
  const PEOPLE_COLS = [
    {
      key: "star",
      label: "x",
      menu: "starred",
      w: 34,
      pri: 0,
      val: starValue,
      words: ["newest star first", "oldest star first"],
    },
    {
      key: "name",
      label: "name",
      w: 176,
      minW: 136,
      pri: 0,
      val: (i) => clean(i.title).toLowerCase(),
      words: AZ,
    },
    Object.assign({}, RELEVANCE_COL),
    {
      key: "ug",
      label: "undergrads",
      w: UG_W,
      minW: 48,
      pri: 1.5,
      val: (i) => {
        const u = ugShown(i);
        return u ? u.rank : null;
      },
      empty: (i) => !ugShown(i),
      words: ["most open first", "least open first"],
    },
    {
      key: "dept",
      label: "dept / lab",
      w: 128,
      minW: 120,
      pri: 2.5,
      val: (i) => deptLabel(i).toLowerCase(),
      empty: (i) => !deptLabel(i),
      words: AZ,
    },
    {
      key: "research",
      label: "what they work on",
      w: 0,
      // the explanation keeps at least ~61 characters on wide screens, ~51 below 1300px
      // with the panel open (it shows the explanation whole) the column may narrow to 300
      min: (avail) =>
        ui.panel && avail < 1100 ? 300 : avail < 1300 ? 360 : 400,
      pri: 0,
      val: (i) => researchText(i).toLowerCase(),
      words: AZ,
    },
    {
      key: "signal",
      label: "signal",
      w: 130,
      minW: 110,
      pri: 3,
      val: (i) => {
        const g = signalOf(i);
        return g ? -g.rank : null;
      },
      empty: (i) => !signalOf(i),
      words: ["strongest first", "weakest first"],
    },
    {
      key: "status",
      label: "your email", // beside "lab page email" a bare "email" read as the same thing
      menu: "email",
      w: 100,
      maxW: 160,
      fitText: (i) => levelText(clean(i.id)),
      pri: 2,
      val: levelValue,
      empty: (i) => levelValue(i) == null,
      words: ["furthest along first", "earliest stage first"],
    },
    {
      key: "links",
      label: "lab page email",
      menu: "links",
      w: 112,
      pri: 2.8, // kept at 1280 and 1440: they are the way out of the table (also in the details, and l)
      val: (i) => (linkCount(i) ? 3 - linkCount(i) : null),
      empty: (i) => !linkCount(i),
      words: ["most links first", "fewest first"],
    },
    {
      key: "notes",
      label: "✎",
      menu: "notes",
      w: 40,
      pri: 6,
      val: (i) => store.rec(clean(i.id)).note.toLowerCase(),
      empty: (i) => !store.rec(clean(i.id)).note,
      words: AZ,
    },
  ];

  // The email column: where your contact stands. Blank until you have contacted them.
  function personStatusCell(item, id) {
    const r = store.rec(id);
    if (r.level) return cycleCell(id, "level");
    const td = stop(cell("status"), "status", "level");
    td.setAttribute("aria-label", "Email status: none");
    return td;
  }

  // The one "why": the search-by-meaning match when that is on, else the focus match when the
  // item is in the focus, else "" (the cell then shows the rating's own reason).
  function contextWhy(item) {
    const m = activeMeaning() ? meaningOf(item) : null;
    // plain terms: the strip already says which mode is on
    if (m && m.hits.length) return m.hits.map((h) => h.term).join(", ");
    const seen = [];
    for (const l of focusLenses())
      for (const h of lensHits(item, l))
        if (!seen.includes(h.term)) seen.push(h.term);
    return seen.join(", ");
  }

  // a search or a focus is on: the why column is the answer to "why is this here"
  const contextOn = () => activeMeaning() || focusLenses().length > 0;

  // The narrow "fit" cell: the AI's 1 to 5, or nothing. Never a word for the missing case.
  // v19: a rating that found not enough public information (evidence.insufficient, fit null)
  // shows "?", never a low number: absence of evidence is not a poor fit.
  function isThin(item) {
    const r = evOf(item);
    return isObj(r) && r.insufficient === true && fitOf(item) == null;
  }

  function relevanceCell(item) {
    const f = shownFit(item);
    const thin = f == null && isThin(item);
    const td = textCell(
      "relevance",
      "relevance num" + (thin ? " dim" : ""),
      f == null ? (thin ? "?" : "") : String(f.n),
    );
    if (f && f.mine) {
      const mark = el("span", "mine-mark", "•");
      mark.setAttribute("aria-hidden", "true");
      td.appendChild(mark);
    }
    td.setAttribute(
      "aria-label",
      f == null
        ? thin
          ? "Fit: not enough public info"
          : "Fit: none"
        : "Fit " + f.n + " of 5" + (f.mine ? " (your rating)" : ""),
    );
    return td;
  }

  // The department cell's words: the lab first, then whole units only, as many as the column
  // holds, then how many more ("CS, Statistics +1"): a word cut in half says less than a count. The
  // panel and the cell's name have them all.
  function deptWords(item) {
    const mark = [facultyMark(item), isInactive(item) ? INACTIVE_WORD : "", leaveOf(item)].filter(Boolean).join(" · ");
    const full = deptLabel(item);
    // not a partner's name twice: the faculty word already says the unit
    const units = item.manual ? [full] : full.split(", ").filter((u) => u && u !== mark);
    const lab = item.manual ? "" : labShort(labWords(item));
    const room = deptChars - (mark ? mark.length + 3 : 0) - (lab ? lab.length + 3 : 0);
    let short = "";
    let n = 0;
    for (const u of units) {
      const next = (n ? short + ", " : "") + u;
      const rest = units.length - n - 1;
      if (next.length + (rest ? 2 + String(rest).length : 0) > room) break;
      short = next;
      n += 1;
    }
    // not even the first unit fits: beside a lab the lab stands for it, alone it ends in "…"
    const named = mark && full.split(", ").includes(mark); // the mark is itself a unit
    if (!n && !lab && !named && units.length) {
      short = units[0];
      // a first unit that ends in "…" says there is more; one that fits keeps its count
      n = short.length <= room ? 1 : units.length;
    }
    // a partner's name and "+1": the count stands for a unit too long to sit beside it
    const more = n || (named && !lab) ? units.length - n : 0;
    return { mark, lab, full, short, more, bare: Boolean(named && !short && !lab) };
  }

  const PERSON_CELLS = {
    relevance: (item) => relevanceCell(item),
    ug: (item) => {
      const u = ugShown(item);
      const td = textCell(
        "ug",
        "ug" + (u && u.rank <= 1 ? " good" : ""),
        u ? u.code : "",
      );
      td.setAttribute(
        "aria-label",
        "Undergrads: " + (u ? u.text : "not known"),
      );
      return td;
    },
    signal: (item) => {
      const g = signalOf(item);
      return textCell("signal", "signal", g ? g.text : "");
    },
    star: (item, id) => starCell(id),
    name: (item) => {
      // a long name with its own acronym goes by it here ("Example Human + AI (EHAL) Lab" is
      // "EHAL Lab"), never cut before the letters people know it by; the panel has it whole
      const full = clean(item.title);
      const m = full.length > 20 ? /\(([A-Z][A-Za-z0-9+&-]{1,11})\)\s*(.*)$/.exec(full) : null;
      const td = textCell("name", "name", m ? (m[1] + " " + m[2]).trim() : full);
      if (m) td.setAttribute("aria-label", full);
      return td;
    },
    dept: (item) => {
      const { mark, lab, full, short, more, bare } = deptWords(item);
      const td = textCell("dept", "dept" + (item.manual ? " mine" : ""), short);
      if (more) td.appendChild(el("span", "dept-more", (short ? " +" : "+") + more));
      if (bare) td.classList.add("mark-only"); // the name and "+1", no dot between
      if (lab) td.insertBefore(el("span", "lab-name", lab + (short ? " · " : "")), td.firstChild);
      const said = [mark, lab, full].filter(Boolean).join(" · ");
      if (said !== td.textContent) td.setAttribute("aria-label", said);
      return td;
    },
    research: (item) => {
      const td = textCell("research", "research", researchText(item));
      // D079: nothing on hover. Whose words these are stands in the panel (RATING_LINE_NOTE)
      const m = activeMeaning() ? meaningOf(item) : null;
      // the reason it is listed is in the one "why" column; here the matched terms are marked
      if (m && m.hits.length)
        td.replaceChildren(
          markTerms(
            researchText(item),
            meaningTerms().map((t) => t.term),
          ),
        );
      return td;
    },
    lab: (item) => {
      const name = labName(item);
      const td = textCell("lab", "lab dim", name);
      if (labUnverified(item)) {
        td.appendChild(
          el("span", "lab-flag", name ? " ?" : "lab link unverified"),
        );
        td.setAttribute(
          "aria-label",
          (name ? name + ", " : "") + "lab link unverified",
        );
      }
      return td;
    },
    matches: (item) => {
      // topics only: the reason a row matched a search or focus is the "why" column's job
      const td = stop(cell("matches"), "matches", "panel");
      td.appendChild(el("span", "topics", areasOf(item).join(", ")));
      return td;
    },
    status: (item, id) => personStatusCell(item, id),
    links: (item) => {
      const td = cell("links glyphs");
      if (item.manual) {
        td.append(
          linkSlot(item.url, "link", "lab", item, LINK_GLYPH.lab),
          linkSlot(null, "", "page"),
          linkSlot(null, "", "email"),
        );
        return td;
      }
      td.append(
        linkSlot(labLink(item), "lab", "lab", item, LINK_GLYPH.lab),
        linkSlot(item.contact_url, "page", "page", item, LINK_GLYPH.page),
        addressSlot(item, LINK_GLYPH.email),
      );
      return td;
    },
    notes: (item, id) => notesCell(id),
  };

  // Rows are built once and reused while nothing they show has changed: what a row shows is
  // its item (fixed), your record for it, the columns that fit, the topic filter, and the
  // fit/lens caches (rowEpoch). The signature spells those out, so a star or a note rebuilds one
  // row and a sort, a search or the panel opening rebuilds none.
  const rowCache = new Map(); // "tab|columns|id" -> { sig, item, tr }
  const ROW_CACHE_MAX = 12000;

  function rowSig(id, colsKey, lens, deptSig) {
    return (
      rowEpoch +
      "|" +
      deptSig +
      "|" +
      colsKey +
      "|" +
      (lens ? lens.id + ":" + lens.topics.join("\u0001") : "") +
      "|" +
      focusLenses()
        .map((l) => l.id + ":" + l.topics.join("\u0001"))
        .join("\u0002") +
      "|" +
      meaningSig() +
      "|" +
      JSON.stringify(store.rec(id))
    );
  }

  function cachedPersonRow(tab, item, cols, colsKey, lens) {
    const id = clean(item.id);
    const key = tab + "|" + colsKey + "|" + id;
    // the department cell's words follow its width: a row whose words do not change is kept
    const d = colsKey.split(",").includes("dept") && !item.manual ? deptWords(item) : null;
    const sig = rowSig(id, colsKey, lens, d ? d.short + "+" + d.more : "");
    const hit = rowCache.get(key);
    if (hit && hit.sig === sig && hit.item === item) {
      const tr = hit.tr;
      tr.classList.remove("pin-end", "picked", "sel");
      if (tr.getAttribute("aria-selected") === "true") {
        // it was the cursor row when it left the screen: no stale cursor, no second tab stop
        tr.setAttribute("aria-selected", "false");
        for (const st of tr.querySelectorAll(".stop")) {
          st.tabIndex = -1;
          if (st.hasAttribute("aria-selected"))
            st.setAttribute("aria-selected", "false");
        }
      }
      return tr;
    }
    const tr = personRow(item, cols, lens);
    if (item.manual) return tr; // rebuilt objects every call: never a hit
    if (rowCache.size > ROW_CACHE_MAX) rowCache.clear();
    rowCache.set(key, { sig, item, tr });
    return tr;
  }

  // ---- lab rows (People) -----------------------------------------------------------------------
  //
  // A lab with two or more professors is one row in the same column grid as a professor, in place
  // of its PIs: Enter on its name opens it downward to its professors, indented, and folds it
  // again (DESIGN 65). The lab is the one its leader has on the user's own list (contacts.lab_status), else the
  // one the lab crawl read (item.lab_crawl.lab_url); a professor with neither, a lab that a crawl
  // flagged "mismatch" or "dead", and a lab with one professor stay plain rows.
  const LAB_BY_HAND = "verified by hand";
  const labContacts = (item) => (!item.manual && isObj(item.contacts) ? item.contacts : {});
  // The user's own list says this person leads the lab their lab link goes to.
  const leadsLab = (item) => labContacts(item).lab_status === LAB_BY_HAND;

  // The name of a lab their page only names: it finds the person, and is always shown with a word
  // that says it is unconfirmed. A name from the user's own list is no candidate, whatever the
  // status of the link beside it.
  function labOnlyNamed(item) {
    const c = labContacts(item);
    if (c.lab_name_status === LAB_BY_HAND) return "";
    return c.lab_status === LAB_ONLY_NAMED ? clean(c.lab_name || "").trim() : "";
  }

  // The site of the person's own lab, or "" when the crawl did not confirm it. The list wins:
  // no crawl of it is needed, and one that disagrees changes nothing.
  function labSite(item) {
    if (leadsLab(item)) return labLink(item) || "";
    const c = item.manual ? null : crawlOf(item);
    if (!c || ["mismatch", "pi_lab", "dead"].includes(c.lab_check)) return "";
    // a link that nothing but a lab's name on their page gives needs a crawl that names them as
    // its lead; one their profile gives too is read as any other crawled link
    const p = profileOf(item);
    const alone = labOnlyNamed(item) && canonLink(p && p.lab_url) !== canonLink(c.lab_url);
    if (alone && c.lab_check !== "verified") return "";
    return clean(c.lab_url || "");
  }

  // The lab link a person's lab row is keyed by (canonical, so "https://x.org/" and
  // "x.org" are one lab).
  function labLinkKey(item) {
    return canonLink(labSite(item));
  }

  function crawlLabName(item) {
    const c = crawlOf(item);
    return clean((c && c.lab_name) || "").trim();
  }

  function labNameText(item) {
    return labName(item) || crawlLabName(item);
  }

  // The name of the person's own lab, as their row, their panel and the search box use it: a name
  // from a crawl only when the crawl did not find someone else's lab behind the link.
  function labWords(item) {
    return labLinkKey(item) ? labNameText(item) : labName(item);
  }

  // A lab name that names one group, so co-directors whose links differ are one lab ("Sedge
  // Lab"); "Smith Lab" names a surname and could be two different labs, so it never joins.
  function labNameKey(item) {
    if (!labLinkKey(item)) return "";
    // the sites' own words first: co-directors' sites agree with each other, not with the list
    const n = (crawlLabName(item) || labNameText(item))
      .toLowerCase()
      .replace(/[^a-z0-9+ ]/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    const words = n.replace(/^the /, "").split(" ");
    const surnames = personNameKey(item.title).split(" ");
    if (n.length < 6 || /^(the )?(lab|labs|laboratory|group|research|research group|home|team)$/.test(n))
      return "";
    if (words.length <= 2 && /^(lab|labs|laboratory|group)$/.test(words[words.length - 1]) &&
        (words.length === 1 || surnames.includes(words[0])))
      return "";
    return n;
  }

  // Each person's lab key: one link per lab, joined through a shared specific lab name.
  let labKeys = null;
  let labKeysFor = null;
  function labGroups() {
    if (labKeysFor === faculty) return labKeys;
    const parent = new Map();
    const find = (k) => {
      while (parent.get(k) !== k) k = parent.get(k);
      return k;
    };
    const join = (a, b) => {
      const ra = find(a);
      const rb = find(b);
      if (ra !== rb) parent.set(ra < rb ? rb : ra, ra < rb ? ra : rb);
    };
    // a shared lab name joins two links only between people of one department, so two
    // unrelated groups that picked one name stay apart
    const byName = new Map();
    for (const f of faculty) {
      const k = labLinkKey(f);
      if (!k) continue;
      if (!parent.has(k)) parent.set(k, k);
      const nk = labNameKey(f);
      if (!nk) continue;
      if (!byName.has(nk)) byName.set(nk, []);
      byName.get(nk).push(f);
    }
    for (const group of byName.values())
      for (let a = 0; a < group.length; a++)
        for (let b = a + 1; b < group.length; b++) {
          const da = new Set(list(group[a].departments).map(clean));
          if (list(group[b].departments).some((d) => da.has(clean(d))))
            join(labLinkKey(group[a]), labLinkKey(group[b]));
        }
    // a lab is named by the link of its first professor (the key rows and saved state use)
    const shown = new Map();
    labKeys = new Map();
    for (const f of faculty) {
      const k = labLinkKey(f);
      if (!k) continue;
      const root = find(k);
      if (!shown.has(root)) shown.set(root, labSite(f));
      labKeys.set(f, shown.get(root));
    }
    labKeysFor = faculty;
    return labKeys;
  }

  function labKeyOf(item) {
    if (item.manual) return "";
    return labGroups().get(item) || "";
  }

  // How many different people a lab has: two records of one person are one professor, so a
  // person read twice is never a "2 professors" lab.
  let labSizes = null;
  let labSizesFor = null;
  function labSize(key) {
    if (labSizesFor !== faculty) {
      const people = new Map();
      for (const f of faculty) {
        const k = labKeyOf(f);
        if (!k) continue;
        if (!people.has(k)) people.set(k, new Set());
        people.get(k).add(personNameKey(f.title));
      }
      labSizes = new Map(Array.from(people, ([k, v]) => [k, v.size]));
      labSizesFor = faculty;
    }
    return labSizes.get(key) || 0;
  }

  const drawnLabs = new Map(); // a lab row's key -> the professors drawn under it

  // labs first (g): every named lab is a row, even with one professor
  const namedLab = (item) => Boolean(labKeyOf(item) && labNameText(item));
  const inLab = (item) =>
    Boolean(labKeyOf(item)) &&
    (labSize(labKeyOf(item)) >= 2 || (ui.labs && namedLab(item)));

  function labNameOf(members) {
    for (const m of members.filter(leadsLab).concat(members)) {
      const n = labNameText(m);
      if (n) return n;
    }
    return clean(members[0].title) + " lab";
  }

  // The short name a lab goes by: the acronym its name gives in brackets ("LLL"), else the
  // name without the words in brackets that spell it out ("Lantern Lab (Light, ...)").
  function labShort(name) {
    const m = /\(([A-Za-z0-9+&-]{2,12})\)\s*$/.exec(name);
    return m ? m[1] : name.replace(/(\S)\s*\([^()]*\)\s*$/, "$1");
  }

  // The lab row's one-line summary: how many professors, then what the lab does in its own site's
  // words (DESIGN 56); only when its site gives none, the research line of its best-rated professor
  // with a real profile, before a higher-rated stub line from paper titles.
  function labFocus(members) {
    let focus = "";
    for (const m of members) {
      const c = isObj(m.lab_crawl) ? m.lab_crawl : null;
      focus = clean((c && (c.focus || c.about)) || "");
      if (focus) break;
    }
    if (!focus) {
      const real = (m) => (stubProfile(profileOf(m)) ? 0 : 1);
      const best = members
        .slice()
        .sort((x, y) => real(y) - real(x) || (fitOf(y) || 0) - (fitOf(x) || 0))
        .find((m) => researchText(m) && researchText(m) !== "—");
      focus = best ? researchText(best) : "";
    }
    const count = new Set(members.map((m) => personNameKey(m.title))).size;
    if (count === 1) return focus; // the name cell names the one professor
    const n = plural(count, "professor", "professors");
    return focus ? n + " · " + focus : n;
  }

  function labRow(key, members, cols, open) {
    const tr = navRow("lab:" + key, "prow labrow");
    tr.dataset.lab = key;
    tr.setAttribute("aria-expanded", open ? "true" : "false");
    const first = members[0];
    const read = members.find(crawlOf) || first;
    const solo = new Set(members.map((m) => personNameKey(m.title))).size === 1;
    const names = members.map((m) => clean(m.title));
    const fits = members.map(fitOf).filter((f) => f != null);
    const sig = members.map(signalOf).find(Boolean);
    const depts = Array.from(new Set(members.map(deptLabel).filter(Boolean)));
    const labCell = (key, cls, text) => stop(cell(cls, text), key, "lab-open");
    const labCells = {
      star: () => stop(cell("labmark", open ? "▾" : "▸"), "star", "lab-toggle"),
      // a one-professor lab (labs first) names its professor: "Lovelace Lab — Ada Lovelace"
      name: () =>
        labCell(
          "name",
          "name",
          labNameOf(members) + (solo ? " — " + clean(first.title) : ""),
        ),
      relevance: () =>
        labCell(
          "relevance",
          "relevance num",
          fits.length ? String(Math.max(...fits)) : "",
        ),
      ug: () => stop(PERSON_CELLS.ug(read), "ug", "lab-open"),
      dept: () => labCell("dept", "dept", depts.join(", ")),
      research: () => textCell("research", "research", labFocus(members)),
      signal: () => textCell("signal", "signal", sig ? sig.text : ""),
      status: () => stop(cell("status"), "status", "panel"),
      links: () => {
        const td = cell("links glyphs");
        td.append(
          linkSlot(labSite(first), "lab", "lab", first, LINK_GLYPH.lab),
          linkSlot(null, "", "page"),
          linkSlot(null, "", "email"),
        );
        return td;
      },
      notes: () => textCell("notes", "notes", ""),
    };
    for (const c of cols)
      tr.appendChild((labCells[c.key] || (() => cell(c.key)))());
    return tr;
  }

  function toggleLab(key, force) {
    const open = force == null ? !ui.openLabs.has(key) : force;
    if (open === ui.openLabs.has(key)) return;
    if (open) ui.openLabs.add(key);
    else ui.openLabs.delete(key);
    ui.nav.people.rowKey = "lab:" + key;
    renderPeople("people", false);
    restore(true);
  }

  // the lab row under the cursor, or the lab the cursor's professor belongs to
  function cursorLab() {
    const cur = current();
    if (!cur || ui.tab !== "people") return null;
    if (cur.row.dataset.lab)
      return {
        key: cur.row.dataset.lab,
        row: cur.row,
        isLab: true,
        stop: cur.stop,
      };
    const item = findItem(cur.row.dataset.key);
    const k = item ? labKeyOf(item) : "";
    return k && cur.row.classList.contains("lab-child")
      ? { key: k, row: cur.row, isLab: false, stop: cur.stop }
      : null;
  }

  // ← on a professor's first cell goes up to the lab. True when the key was used.
  function labUp() {
    const lab = cursorLab();
    if (!lab || lab.isLab) return false;
    if (stopsOf(lab.row).find((x) => !isBlankStop(x)) !== lab.stop) return false;
    const row = rowFor("people", "lab:" + lab.key);
    const st = row && stopsOf(row)[0];
    if (st) select(row, st, true);
    return Boolean(st);
  }

  // Enter on a lab's name, fit, undergrads or lead, a click on its ▸, and Esc: its people below it.
  function openLab() {
    if (onResearch()) return turnResearch(0);
    const lab = cursorLab();
    if (!lab || !lab.isLab) return false;
    toggleLab(lab.key);
    return true;
  }

  // Esc folds the opened lab the cursor is in, and leaves the cursor on the lab (DESIGN 65).
  function foldLab() {
    const cur = current();
    if (!cur) return false;
    let row = cur.row;
    while (row && row.classList.contains("lab-child")) row = row.previousElementSibling;
    // one a search opened is the search's: Esc clears that instead
    if (!row || row.getAttribute("aria-expanded") !== "true" || !ui.openLabs.has(row.dataset.lab || rowItemId(row)))
      return false;
    if (row !== cur.row) select(row, stopsOf(row).find((x) => x.dataset.key === "name"), true);
    return openLab();
  }

  // the details of a lab row: what the crawl read, its professors, the verbatim quote and source
  function labDetail(key, body) {
    const members = faculty.filter((f) => labKeyOf(f) === key);
    const first = members.find(crawlOf) || members[0];
    body.appendChild(el("h2", "d-title", labNameOf(members)));
    const c = (first && crawlOf(first)) || {};
    const u = first ? ugShown(first) : null;
    const box = el("div");
    box.appendChild(
      el(
        "p",
        "d-p" + (u && u.rank <= 1 ? " good" : " dim"),
        u ? u.text : "their pages were not read",
      ),
    );
    if (u && u.quote) box.appendChild(quote(u.quote, u.url, u.summary));
    body.appendChild(sec("Undergrads", box));
    if (clean(c.about || ""))
      body.appendChild(sec("About the lab", clean(c.about)));
    const people = el("div");
    for (const m of members) {
      const line = el("p", "d-p");
      line.appendChild(jumpButton(clean(m.id)));
      const f = fitOf(m);
      if (f != null) line.appendChild(el("span", "dim", " · fit " + f));
      people.appendChild(line);
    }
    body.appendChild(sec("Professors", people));
    const lk = first ? labSite(first) : "";
    if (lk) body.appendChild(sec("Links", lines([dLink(lk, "Lab site ↗")])));
    body.appendChild(
      el("p", "d-note", "Enter on the lab's name shows its people in the table, and hides them again"),
    );
  }

  function personRow(item, cols, lens) {
    const id = clean(item.id);
    const tr = navRow(
      id,
      "prow" +
        (isGrey(item) ? " is-grey" : "") +
        (item.manual ? " is-mine" : ""),
    );
    for (const c of cols) tr.appendChild(PERSON_CELLS[c.key](item, id, lens));
    // The faculty word leads the department cell so the name is never cut; with no department
    // column it follows the name.
    const mark = [facultyMark(item), isInactive(item) ? INACTIVE_WORD : "", leaveOf(item)]
      .filter(Boolean)
      .join(" · ");
    if (mark) {
      const at = tr.querySelector("td.dept") || tr.querySelector("td.name");
      if (at) at.dataset.mark = mark;
    }
    return tr;
  }

  // Never miss a professor: someone the profile step has not reached yet has no topics of their
  // own, so no lens can find them and their row says little. They are never filtered out: on
  // People they fold into one row, "▸ N not profiled yet · research unknown", below the others
  // (Enter lists them; a search lists them inline). Someone you track (starred, a status, a
  // note) or marked not-for-me is never folded away.
  // A rated person (item.evidence) is never folded: the rating already says what they work on.
  function isUnprofiled(item) {
    return !item.manual && !profileOf(item) && fitOf(item) == null;
  }

  function isTracked(item) {
    const r = store.rec(clean(item.id));
    return Boolean(r.star || r.level || r.app || r.note);
  }

  // "Only these" narrows People and Starred to the focused matches (and the people the profile
  // step has not reached, who no lens can find). It is off unless you turn it on.
  function narrowing(tab) {
    return (
      ui.narrow &&
      (tab === "people" || tab === "starred") &&
      !(tab === "people" && ui.due) &&
      focusLenses().length > 0
    );
  }

  // Everyone this page could list before the words in the search box are applied.
  function peopleBase(tab, ignoreNarrow) {
    const due =
      tab === "people" && ui.due
        ? new Set(dueFollowUps().map((i) => clean(i.id)))
        : null;
    const narrow = !ignoreNarrow && narrowing(tab);
    const only = tab === "starred" && ui.only ? ui.only.ids : null;
    const mine = manualItems().filter((m) => m.kind === "person");
    return mine
      .concat(faculty)
      .filter(
        (i) =>
          (tab !== "starred" || isStarred(i)) &&
          (!only || only.has(clean(i.id))) &&
          (!due || due.has(clean(i.id))) &&
          passTier(i) &&
          (tab !== "people" || passArea(i)) &&
          (!narrow || inFocus(i) || isUnprofiled(i)),
      );
  }

  // How many people "only these" is hiding in this list right now.
  function hiddenByNarrow(tab) {
    return narrowing(tab)
      ? peopleBase(tab, true).length - peopleBase(tab).length
      : 0;
  }

  // The focused matches float to the top (a stable partition on the sort), the rest follow.
  // Used on every list; only the page that has a focus calls it.
  // On the default order (no column picked) the matches are also ordered by how many focus
  // terms they hit; ties keep the relevance order.
  const focusScore = (i) =>
    focusLenses().reduce((n, l) => n + lensHits(i, l).length, 0);
  function floatFocus(rows, kind) {
    if (!focusLenses().length) return rows;
    const hit = rows.filter(inFocus);
    if (kind && !ui.sort[kind])
      hit.sort((a, b) => focusScore(b) - focusScore(a));
    return hit.concat(rows.filter((i) => !inFocus(i)));
  }

  // Sort precedence: a column you picked beats everything; else an active search by meaning
  // (best match first), then focus (floatFocus), then relevance. Stable, so ties keep relevance.
  function contextOrder(rows, kind) {
    if (ui.sort[kind] || !activeMeaning()) return rows;
    return rows.slice().sort((a, b) => meaningOf(b).score - meaningOf(a).score);
  }

  // What currently orders the list, in the words of the "sort:" button.
  function orderOverride(kind) {
    if (!sortState(kind).auto) return "";
    if (activeMeaning())
      return focusLenses().length
        ? "focus, then meaning"
        : "meaning, best first";
    if (focusLenses().length) return "focus, then relevance";
    return "";
  }

  function peopleRows(tab) {
    const lens = currentLens();
    const rows = peopleBase(tab).filter((i) => searchPass(i));
    rows.sort(comparator("people", lens));
    return floatFocus(arrange(contextOrder(rows, "people")), "people");
  }

  // A search never ends at a dead end: people who match some of the words (or the start of a
  // longer word) but not all of them, in the current sort. Nothing here is a ranking of fit.
  function looseWords(w) {
    return w.map((x) =>
      x.length > 4 ? x.slice(0, Math.max(3, x.length - 2)) : x,
    );
  }

  // Items of ``pool`` that match part of the search (some word, or the start of a longer one)
  // without being in ``strict``, in the pool's order.
  function nearMisses(pool, strict) {
    const w = words();
    if (!w.length) return [];
    const stems = looseWords(w);
    const have = new Set(strict);
    return pool.filter(
      (i) => !have.has(i) && stems.some((x) => searchText(i).includes(x)),
    );
  }

  function looseRows(tab, strict) {
    const w = words();
    if (!w.length) return [];
    const stems = looseWords(w);
    const have = new Set(strict);
    const rows = peopleBase(tab).filter(
      (i) => !have.has(i) && stems.some((x) => searchText(i).includes(x)),
    );
    rows.sort(comparator("people", currentLens()));
    return floatFocus(arrange(rows), "people");
  }

  // The people that fold into the "not profiled yet" row in this view (see isUnprofiled).
  function foldedOut(tab, rows) {
    if (tab !== "people" || words().length || ui.due) return [];
    return rows.filter(
      (i) => isUnprofiled(i) && !isGrey(i) && !isTracked(i) && !inFocus(i),
    );
  }

  // One fold line for every list (DESIGN 51): "▸" in the gutter, what it holds (.fold-label, the
  // only part the cursor fills), then what Enter does, dim.
  function foldLine(key, action, open, what, colspan, hint) {
    const tr = navRow("fold:" + key, "fold-row");
    const td = cell("fold");
    td.append(
      el("span", "fold-m", open ? "▾ " : "▸ "),
      el("span", "fold-label", what),
      el("span", "dim", " · Enter " + (open ? "folds them" : "lists them") + (hint || "")),
    );
    stop(td, "fold", action);
    td.colSpan = colspan;
    td.setAttribute("aria-expanded", open ? "true" : "false");
    tr.appendChild(td);
    return tr;
  }

  function foldRow(count, colspan) {
    const what = count + " not profiled yet · research unknown";
    return foldLine("unprofiled", "fold", ui.unprofiled, what, colspan);
  }

  // A thin rule under the pinned starred block, so the sort below it does not look broken.
  function markPinEnd(nodes, rows) {
    if (!ui.pin) return;
    let last = -1;
    rows.forEach((r, n) => {
      if (n === last + 1 && isStarred(r) && !isGrey(r) && !isPastItem(r))
        last = n;
    });
    if (last >= 0 && last < rows.length - 1)
      nodes[last].classList.add("pin-end");
  }

  // The "not current UChicago faculty" group: last of all, sorted only among themselves. On
  // People it folds into one row (Enter lists them; a search lists them); Starred lists them
  // under a caption, so a starred outsider is still in Starred.
  function outsideRow(count, colspan, open) {
    const what = "not current UChicago faculty (" + count + ")";
    return foldLine("outside", "fold-out", open, what, colspan);
  }

  function toggleOutside() {
    pushUndo(
      ui.outside ? "fold not current faculty" : "list not current faculty",
    );
    ui.outside = !ui.outside;
    ui.nav.people.rowKey = "fold:outside";
    renderPeople("people", false);
    restore(true);
  }

  const SUGGEST_MAX = 25; // rows listed under a search that matched nothing

  // The quiet rule under the focused matches: not a row you can stand on.
  function focusDivider(colspan, hits, rest) {
    const n = rest.toLocaleString("en-US");
    return fullRow(
      "focus-divider",
      colspan,
      hits
        ? "everything else · " + n
        : "nothing here matches " + focusNames() + " · everything else · " + n,
    );
  }

  function looseRow(count, colspan, open) {
    const what = "+ " + count.toLocaleString("en-US") + " more loosely related";
    return foldLine("loose", "fold-loose", open, what, colspan);
  }

  // The one wording for counts: "142 of 1,570 match", "38 of 1,570 in Quantum" or both with a
  // dot between; "by meaning" when that search is on; "hiding N" when "only these" is on.
  const fmtN = (n) => n.toLocaleString("en-US");
  function countLine(matched, total, hits, focusName, hidden) {
    const parts = [];
    if (matched != null)
      parts.push(
        fmtN(matched) +
          " of " +
          fmtN(total) +
          " match" +
          (activeMeaning() ? " by meaning" : ""),
      );
    if (focusName)
      parts.push(
        matched != null
          ? (hits ? fmtN(hits) : "none") + " in " + focusName
          : fmtN(hits) + " of " + fmtN(total) + " in " + focusName,
      );
    let line = parts.join(" · ");
    if (line && hidden) line += " · hiding " + fmtN(hidden);
    return line;
  }

  function toggleLoose() {
    ui.loose = !ui.loose;
    ui.nav[ui.tab].rowKey = "fold:loose";
    rerenderLists();
    restore(true);
  }

  // The labs drawn as lab rows among ``rows``: two or more different people, or under labs
  // first any named lab.
  function labsShown(rows) {
    const people = new Map();
    for (const r of rows) {
      const k = inLab(r) ? labKeyOf(r) : "";
      if (!k) continue;
      if (!people.has(k)) people.set(k, { names: new Set(), named: false });
      const g = people.get(k);
      g.names.add(personNameKey(r.title));
      g.named = g.named || namedLab(r);
    }
    const out = new Set();
    for (const [k, g] of people)
      if (g.names.size >= 2 || (ui.labs && g.named)) out.add(k);
    return out;
  }

  // Labs first (g): every named lab is one row, ranked by its best professor: it stands where
  // that professor would, with its other professors gathered under it. Everyone else keeps
  // their place, so a lab never outranks a better fit or a starred person. Off, the order is
  // untouched.
  function labsFirst(tab, rows) {
    if (!ui.labs || tab !== "people") return rows;
    const shown = labsShown(rows);
    const low = (i) => isGrey(i) || isPastItem(i) || (isOffTopic(i) && !isStarred(i));
    // a lab gathers its professors only within one band (starred-first, focused), so the pin's
    // rule and the focus divider still split the list where the bands meet
    const foc = focusLenses().length > 0;
    const band = (i) => (ui.pin && isStarred(i) ? "s" : "") + (foc && inFocus(i) ? "f" : "");
    const keyOf = (i) =>
      !low(i) && shown.has(labKeyOf(i)) ? labKeyOf(i) + "\u0000" + band(i) : "";
    const byLab = new Map();
    for (const i of rows) {
      const k = keyOf(i);
      if (!k) continue;
      if (!byLab.has(k)) byLab.set(k, []);
      byLab.get(k).push(i);
    }
    const out = [];
    for (const i of rows) {
      const k = keyOf(i);
      if (!k) out.push(i);
      else if (byLab.has(k)) {
        out.push(...byLab.get(k));
        byLab.delete(k);
      }
    }
    return out;
  }

  // All and Starred, drawn by research.js.
  function renderResearch(tab, focus) {
    const nav = ui.nav[tab];
    if (tab === ui.tab) ORDER.stop(false); // the rows under a drag are about to go
    rsTab = tab;
    panel(tab).classList.add("res");
    RS.draw(panel(tab), Object.assign({ tab }, ui.rs));
    ui.count[tab] =
      tab === "starred" && ui.only
        ? "starred list " + ui.only.label + " · esc clears"
        : tab === "people" && ui.due
          ? "follow-ups due · esc clears"
          : RS.line(tab);
    rsTab = "";
    ui.fit[tab] = tableWidth() + ":" + ui.panel;
    // the cursor starts on a record, not on the heading above it
    if (nav.rowKey == null && !nav.rowIndex) {
      const first = panel(tab).querySelector("tr.prow");
      nav.rowKey = first ? first.dataset.key : null;
    }
    if (ui.tab === tab) restore(focus);
  }

  function renderPeople(tab, focus) {
    if (RESEARCH) return renderResearch(tab, focus);
    const lens = currentLens();
    const listedAll = peopleRows(tab);
    // v18: not doing leaves the list for its folded section at the foot
    const nd = listedAll.filter(isGrey);
    const listed = nd.length ? listedAll.filter((i) => !isGrey(i)) : listedAll;
    const outside = listed.filter(isNotCurrent);
    const all = listed.filter((i) => !isNotCurrent(i));
    const later = foldedOut(tab, all);
    const folded = new Set(later);
    const rows = labsFirst(tab, all.filter((i) => !folded.has(i)));
    // DESIGN 50: a search never hides a name behind the AI or field filter. One found
    // nothing on People while You and ⌘K listed him (the default "Any AI" hid him): the
    // matches the filter leaves out follow, under a caption that says why
    const w = words();
    const unfiltered =
      tab === "people" && w.length && areaWords()
        ? faculty.filter((i) => !passArea(i) && passTier(i) && searchPass(i))
        : [];
    // Re-QA: the columns fit the rows the table lists, those under that caption too (with
    // none in the filter every column showed, an empty email column among them)
    const fitRows = rows.concat(unfiltered);
    const cols = fitColumns(
      PEOPLE_COLS,
      tableWidth(),
      "people",
      fitRows.length ? fitRows : listedAll.length ? listedAll : faculty,
    );
    setDeptChars(cols);
    const colsKey = cols.map((c) => c.key).join(",");
    ui.cols[tab] = colsKey;
    ui.fit[tab] = fitSig(cols);
    const total =
      tab === "starred"
        ? faculty.filter(isStarred).length
        : faculty.length +
          manualItems().filter((m) => m.kind === "person").length;
    const foc = focusLenses();
    const hits = foc.length ? all.filter(inFocus).length : 0;
    const hidden = hiddenByNarrow(tab);
    // the plain count says what the list shows and what is folded under it ("188 shown · 396
    // folded"): the audit found "590 of 3,184 people" over a list of 188 rows
    // DESIGN 50: only what is really under a ▸ counts as folded. Starred lists the not-current
    // people under a caption (it said "10 shown · 3 folded" over three visible rows), and an
    // open fold or a search lists its rows too.
    const outsideOpen = tab === "starred" || ui.outside || w.length > 0;
    const foldedN =
      (ui.unprofiled ? 0 : later.length) +
      (outsideOpen ? 0 : outside.length) +
      (notDoingShown(tab) ? 0 : nd.length);
    const shownN = rows.length + later.length + outside.length + nd.length - foldedN;
    const shownLine =
      fmtN(shownN) + " shown" + (foldedN ? " · " + fmtN(foldedN) + " folded" : "");
    // The strip counts what matches (the tab already shows totals); a focus only floats, so
    // its count says how many floated and, with "only these" on, how many are hidden.
    ui.count[tab] =
      tab === "starred" && ui.only
        ? rows.length + " starred list " + ui.only.label + " · esc clears"
        : tab === "people" && ui.due
          ? rows.length + " follow-ups due · esc clears"
          : countLine(
              w.length ? all.length + unfiltered.length : null,
              total,
              hits,
              foc.length ? focusNames() : "",
              hidden,
            ) || shownLine;
    if (ui.tier)
      ui.count[tab] =
        (ui.count[tab] ? ui.count[tab] + " · " : "") +
        "fit " +
        fitStepWords(ui.tier) +
        " (" +
        all.length +
        ")";
    if (tab === "people" && areaWords()) {
      const mine = manualItems().filter((m) => m.kind === "person").length;
      const shown = faculty.filter(passArea).length + mine;
      const all2 = faculty.length + mine;
      // the AI and field filters say how many they leave out
      ui.count[tab] =
        !ui.count[tab] || ui.count[tab] === shownLine
          ? shownLine + (all2 > shown ? " · " + fmtN(all2 - shown) + " filtered out" : "")
          : unfiltered.length
            ? // Re-QA: "0 of 3,070 match" sat over the rows listed under "left out by the filter"
              ui.count[tab] + " · " + fmtN(unfiltered.length) + " of them left out by the filter"
            : w.length && !all.length
              ? // Re-QA 2: "0 of 3,070 match · 947 of 3,070 after the filters" over no rows; the
                // filters' count is about rows the search does not list
                ui.count[tab]
              : ui.count[tab] + " · " + fmtN(shown) + " of " + fmtN(all2) + " after the filters";
    }
    const { table, tbody } = buildGrid(
      tab === "starred" ? "Starred" : "People",
      cols,
      sortState("people"),
      lens,
    );
    const nodes = [];
    // the fold row sits after everyone else and before the greyed rows
    const firstLow = rows.findIndex(
      (i) => isGrey(i) || isPastItem(i) || (isOffTopic(i) && !isStarred(i)),
    );
    const at = firstLow < 0 ? rows.length : firstLow;
    // the quiet rule between the focused matches and everything else (never when narrowing,
    // where the rest is hidden on purpose)
    const split =
      foc.length && hits && !narrowing(tab) && !ui.due
        ? rows.findIndex((i) => !inFocus(i))
        : -1;
    const personNode = (item) => {
      const tr = cachedPersonRow(tab, item, cols, colsKey, lens);
      tr.classList.remove("lab-child");
      tr.classList.toggle("is-focus", foc.length > 0 && inFocus(item));
      return tr;
    };
    const rowNodes = [];
    const labDone = new Set();
    if (tab === "people") drawnLabs.clear(); // lab rows are drawn on People only
    // a lab the filters leave with one visible professor is that professor's plain row (under
    // labs first a named lab keeps its row); copies of one person count once
    const shown = labsShown(rows);
    rows.forEach((item, n) => {
      if (n === split)
        nodes.push(focusDivider(cols.length, hits, all.length - hits));
      if (n === at && later.length)
        nodes.push(foldRow(later.length, cols.length));
      if (n === at && later.length && ui.unprofiled)
        for (const f of later)
          nodes.push(cachedPersonRow(tab, f, cols, colsKey, lens));
      const node = personNode(item);
      rowNodes.push(node);
      const lk = tab === "people" && shown.has(labKeyOf(item)) ? labKeyOf(item) : "";
      if (!lk) return nodes.push(node);
      node.classList.add("lab-child");
      // the lab stands where its first professor would; the rest follow it when it is open
      if (labDone.has(lk)) return;
      labDone.add(lk);
      const members = rows.filter((r) => labKeyOf(r) === lk);
      drawnLabs.set(lk, members);
      const open = words().length > 0 || ui.openLabs.has(lk);
      nodes.push(labRow(lk, members, cols, open));
      if (open)
        for (const m of members) nodes.push(m === item ? node : personNode(m));
    });
    if (at === rows.length && later.length) {
      nodes.push(foldRow(later.length, cols.length));
      if (ui.unprofiled)
        for (const f of later)
          nodes.push(cachedPersonRow(tab, f, cols, colsKey, lens));
    }
    markPinEnd(rowNodes, rows);
    if (outside.length) {
      // sorted like the rest, but never lifted by starred-first or mixed in
      outside.sort(comparator("people", lens));
      // off-topic only sinks as a guess: once a rating (yours or the AI's) speaks, it orders the row
    const low = (i) =>
      isGrey(i) ||
      isPastItem(i) ||
        (isOffTopic(i) &&
          !isStarred(i) &&
          (relevance(i) || {}).source === "rule");
      const group = outside.filter((i) => !low(i)).concat(outside.filter(low));
      if (tab === "starred") {
        nodes.push(
          window.AtlrDS.groupHeader(
            "Not current UChicago faculty",
            group.length,
            cols.length,
            "out-cap",
          ),
        );
      }
      const open = tab === "starred" || ui.outside || words().length > 0;
      if (tab !== "starred")
        nodes.push(outsideRow(group.length, cols.length, open));
      if (open)
        for (const f of group)
          nodes.push(cachedPersonRow(tab, f, cols, colsKey, lens));
    }
    if (unfiltered.length) {
      unfiltered.sort(comparator("people", lens));
      nodes.push(
        fullRow(
          "out-cap",
          cols.length,
          "left out by the filter “" +
            areaWords() +
            "” (" +
            unfiltered.length +
            "), they match the search · a changes the AI filter",
        ),
      );
      for (const f of unfiltered) nodes.push(cachedPersonRow(tab, f, cols, colsKey, lens));
    }
    if (nd.length) {
      nodes.push(notDoingFold(tab, nd.length, cols.length));
      if (notDoingShown(tab))
        for (const f of nd) nodes.push(cachedPersonRow(tab, f, cols, colsKey, lens));
    }
    const strictCount =
      rows.length + later.length + outside.length + nd.length + unfiltered.length;
    // search by meaning is already the loose search: no second list of near words under it
    const loose = w.length && !activeMeaning() ? looseRows(tab, listedAll) : [];
    if (loose.length && strictCount) {
      const open = ui.loose;
      nodes.push(looseRow(loose.length, cols.length, open));
      if (open) for (const f of loose) nodes.push(personNode(f));
    }
    if (!strictCount) {
      const asked = $("search").value.trim();
      const hint =
        tab === "starred" && !total
          ? "Nothing starred yet. On Research, x stars the current row."
          : w.length
            ? "Nothing matches “" +
              asked +
              "” in every word. " +
              (loose.length
                ? loose.length.toLocaleString("en-US") +
                  " people match part of it, listed below · esc clears the search."
                : "Nothing is close either; everyone is listed below · esc clears the search.")
            : tab === "people" && ui.due
              ? "No follow-ups are due. Esc shows everyone."
              : "Nothing is listed here yet.";
      nodes.push(fullRow("empty", cols.length, hint));
      if (w.length) {
        // never an empty table: the closest people, else everyone in the current sort
        const near = loose.length
          ? loose
          : floatFocus(
              arrange(peopleBase(tab).sort(comparator("people", lens))),
            );
        for (const f of near.slice(0, SUGGEST_MAX)) nodes.push(personNode(f));
        if (near.length > SUGGEST_MAX)
          nodes.push(
            fullRow(
              "focus-divider",
              cols.length,
              "and " +
                (near.length - SUGGEST_MAX).toLocaleString("en-US") +
                " more",
            ),
          );
        if (foc.length === 0 && lenses.list.length)
          nodes.push(
            fullRow(
              "focus-divider",
              cols.length,
              "or focus on a topic: " +
                lenses.list.map((l) => l.name).join(" · "),
            ),
          );
      }
    }
    mountGrid(panel(tab), table, tbody, nodes);
    if (ui.tab === tab) restore(focus);
  }

  function toggleFold() {
    pushUndo(ui.unprofiled ? "hide not profiled" : "show not profiled");
    ui.unprofiled = !ui.unprofiled;
    ui.nav.people.rowKey = "fold:unprofiled";
    renderPeople("people", false);
    restore(true);
  }

  function toggleDue(on) {
    const next = on == null ? !ui.due : on;
    if (next === ui.due) return false;
    pushUndo(next ? "follow-ups due" : "everyone");
    ui.due = next;
    if (RESEARCH && next) {
      ui.rsBack = ui.rs.see === "starred" ? ui.rsBack : ui.rs.see;
      ui.rs.see = "people"; // you follow up with a person
    } else if (RESEARCH && ui.rs.see === "people") ui.rs.see = ui.rsBack;
    ui.nav.people.rowKey = null;
    ui.nav.people.rowIndex = 0;
    renderPeople("people", false);
    renderToolbar();
    if (ui.tab !== "people") showTab("people", true);
    else restore(true);
    return true;
  }

  // ---- deadlines -------------------------------------------------------------------------

  // The day a row is due, as local midnight (days left and the date groups count whole days):
  // the local day of its exact instant when the page states one, else its deadline day.
  function dateValue(item) {
    if (item.manual || item.deadline_kind === "placeholder") return null;
    const at = dueInstant(item);
    if (at) return dayOf(at).getTime();
    const d = parseDay(item.deadline);
    return d ? d.getTime() : null;
  }

  function appValue(item) {
    const a = store.rec(clean(item.id)).app;
    return a ? APPS.length - APPS.indexOf(a) : null;
  }

  // Listed for 2nd-years and up, so not open to you as a first-year.
  function isIneligible(item) {
    return !item.manual && yearRank(item) === 3;
  }

  // Talks are matched only against your own lenses (their topics), never against the
  // pipeline's broader interest list, so an applied-maths colloquium does not show up.
  function talkHits(item) {
    if (!isTalk(item)) return [];
    const out = [];
    for (const l of lenses.list)
      for (const h of SMART.matchCompiled(lensTerms(l), blobOf(item)))
        out.push({ lens: l.name, topic: h.term });
    return out;
  }

  function talks() {
    return programs.filter((p) => isTalk(p) && talkHits(p).length);
  }

  // v20: a talk, seminar or campus event, as opposed to an event you apply to (a hackathon, a
  // conference, a school, a competition), which is a program like any other and is never hidden.
  // Told apart by what the item is (its opp_type, its speakers, the calendar it came from, a
  // seminar-like title off a calendar), never by its type alone: "event" also covers 245
  // hackathons.
  const TALK_TYPES = ["seminar", "talk", "lecture", "colloquium", "info_session", "panel"];
  const TALK_SOURCES = ["UChicago events calendar", "UChicago campus events"];
  const TALK_TITLE =
    /\b(?:talks?|seminars?|colloqui(?:um|a)|lectures?|speaker series|grand rounds|info(?:rmation)? sessions?|coffee hour)\b/i;
  const anyTalk = programs.some((i) => isTalk(i));
  function isTalk(item) {
    if (item.type !== "event") return false;
    return (
      isCampusEvent(item) ||
      TALK_TYPES.includes(item.opp_type) ||
      list(item.speakers).length > 0 ||
      list(item.sources).some((s) => TALK_SOURCES.includes(s)) ||
      (item.origin === "ai" && item.opp_type === "other") ||
      // a catalogue entry is a program someone chose ("Summer Seminars in Neuroscience")
      (item.origin !== "catalogue" && TALK_TITLE.test(clean(item.title)))
    );
  }

  // Campus and club events (campus_events.py): the pipeline already kept only the ones that
  // match your interests, so they need no topic filter. Opportunities lists the ones in the next
  // ACT_DAYS days (all of them while talks are shown, t); To do's strip, the next 7 days.
  function isCampusEvent(item) {
    return item.type === "event" && item.category === "campus_event";
  }

  function campusEventSoon(item, days) {
    const v = dateValue(item);
    if (v == null || isGrey(item) || isPastItem(item)) return false;
    const n = daysFrom(new Date(v));
    return n >= 0 && n < days;
  }

  const NAME_ROOM = 440;
  const OPEN_W = 100; // "~2 stretch" at 13px, with the "~" in the left padding
  const OPEN_SHORT_W = 54; // the scale's number alone ("~2"), as wide as the header
  const REACH_W = 190; // "no flight · not stated"
  const REACH_SHORT_W = 181; // "no flight · part-paid": "not stated" is left to the panel (D111)
  const FUNDED_REACH = 1150; // Funded: getting there beside covers from a 1440 window
  const FULL_ROW = 1000; // from this much table (a 1280 window has 1024) the row says its kind
  const DATE_TIME_W = 136; // "Dec 21" at 13px and ", 12:59 PM" at 12px, with the cell padding
  const LEFT_HOURS_W = 136; // "59 minutes left" at 13px with the cell padding
  const NOT_ANNOUNCED_W = 122; // "not announced" at 13px with the cell padding
  const REACH_PLACE_W = 320; // "flight · not stated · Huntington Beach" (38 characters) and the padding
  const LENS_HITS_W = 268;
  const LENS_HITS_MIN = 236; // at 12px type (below 1440px), enough for the longer terms
  const MENTOR_WORDS = ["yes", "no", "unknown"];
  const MENTOR_TAG = /\bmentor\b/i;

  const DEADLINE_COLS = [
    PEOPLE_COLS[0],
    {
      key: "date",
      label: "date",
      w: 96,
      pri: 0,
      val: dueKey, // P12 QA r3: by the instant its count is taken from, not its calendar day
      words: ["soonest first", "latest first"],
    },
    {
      key: "left",
      label: "left",
      w: 64,
      pri: 0,
      val: dueKey,
      words: ["soonest first", "latest first"],
    },
    // P15: the kind, "apply fellowship" (v9's type word when there is none); sorting groups the
    // rows by verb, then by noun. 160px: the longest words ("apply travel grant", "attend
    // insight day") need 157
    {
      key: "otype",
      label: "kind",
      w: 160,
      // re-QA: as wide as its longest words on screen ("attend travel grant" needs 167)
      maxW: 176,
      fitText: (i) => {
        const k = kindOf(i);
        return k ? k.verb + (k.noun ? " " + k.noun : "") : oppTypeWord(i);
      },
      pri: 1.5,
      val: (i) => {
        const k = kindOf(i);
        return k ? k.verb + " " + k.noun : "~" + oppTypeWord(i);
      },
      words: AZ,
    },
    {
      key: "program",
      label: "item",
      w: 0,
      min: 320,
      pri: 0,
      val: (i) => displayTitle(i).toLowerCase(),
      words: AZ,
    },
    // v19: how open it is to a current first-year (assessment.open_score), "5 open" … "1 no"
    {
      key: "open",
      label: "open",
      menu: "open to you",
      w: OPEN_W,
      shortW: OPEN_SHORT_W,
      pri: 1.2,
      val: (i) => {
        const o = openOf(i);
        return o ? -o.score : null;
      },
      empty: (i) => !openOf(i),
      words: ["most open first", "least open first"],
    },
    // P16: getting there ("flight · paid") and how long it runs; empty without the private
    // reachability readings (the demo build), so both columns hide there. 190px: the longest
    // ("no flight · not stated") needs 188
    // Combined QA (DESIGN 50): below kind (1.5), so kind is the last of the three to leave
    {
      key: "reach",
      label: "getting there",
      w: REACH_W,
      shortW: REACH_SHORT_W,
      pri: 1.6,
      val: reachRank,
      empty: (i) => !reachOf(i),
      words: ["easiest first", "hardest first"],
    },
    {
      key: "length",
      label: "length",
      w: 62, // the header needs 59 in Menlo and 61 in SF Mono: it was cut at 56 and at 60
      pri: 3.3,
      val: lengthDays,
      empty: (i) => !reachOf(i),
      words: ["shortest first", "longest first"],
      first: -1,
    },
    {
      key: "who",
      label: "who can apply",
      w: 360,
      minW: 150,
      // D103: the first to leave, before length, kind and getting there (its words then follow
      // the title)
      pri: 3.4,
      sparse: true,
      val: yearRank,
      empty: (i) => !whoTags(i).length,
      words: ["1st-years first", "1st-years last"],
    },
    {
      key: "mentor",
      label: "needs mentor",
      w: 112,
      pri: 2.6,
      // P4: blank on 98.7% of rows; the few that say it carry it after the title
      sparse: true,
      val: (i) => ({ yes: 0, unknown: 1, no: 2 })[mentorText(i)],
      empty: (i) => !mentorText(i),
      words: ["yes first", "no first"],
    },
    {
      key: "vnote",
      label: "notes",
      w: 320,
      minW: 200,
      pri: 2.8,
      val: (i) => (i.verified ? clean(i.verified.note).toLowerCase() : ""),
      empty: (i) => !(i.verified && i.verified.note),
      words: AZ,
    },
    {
      key: "status",
      label: "stage",
      w: 120,
      pri: 2,
      // P4: blank on 99.3% of rows; the few stages come straight after the title, whole
      sparse: true,
      val: appValue,
      empty: (i) => !stageWords(i),
      words: ["furthest along first", "earliest stage first"],
    },
    {
      key: "starred",
      label: "your x",
      w: 84,
      pri: 3,
      // P4: blank on 99% of rows; the details say "A funding route for N people (M starred)"
      sparse: true,
      val: (i) => starredRoutes(i).length || null,
      empty: (i) => !starredRoutes(i).length,
      words: ["fewest first", "most first"],
      first: -1,
    },
    {
      key: "link",
      label: "link",
      w: 54, // the mark "↗", or the word "form" where the link is the application itself (it needs 49)
      // DESIGN 57: leaves before open: l opens it from any cell, and the panel has it
      pri: 1.3,
      val: (i) => (programUrl(i) ? 0 : null),
      empty: (i) => !programUrl(i),
      words: ["with a link first", "with a link last"],
    },
    // DESIGN 61: copies the program for Google Docs ("copy 4 q"). Never dropped (pri 0): it is
    // the row's action, asked for in the table itself. 88px: "copy 15 q" needs 87
    { key: "docs", label: "to Docs", w: 88, pri: 0 },
    PEOPLE_COLS[PEOPLE_COLS.length - 1],
  ];

  // v19 Funded: the same columns plus "covers", the perk chips, after the item.
  const PERKS_COL = {
    key: "perks",
    label: "covers",
    w: 240,
    minW: 150,
    pri: 0,
    // full travel first, then partial
    val: (i) => {
      const t = perksOf(i).find((p) => p.kind === "travel");
      return t ? (t.value === "partial" ? 1 : 0) : 2;
    },
    empty: (i) => !perksOf(i).length,
    // its words, without a fare the getting-there cell says when that column is sure to stay
    holdText: (i, withReach) =>
      perksOf(i)
        .filter((p) => !(withReach && p.kind === "travel" && reachOf(i) && reachOf(i).pay))
        .map((p) => p.word)
        .join(" · "),
    words: ["travel first", "travel last"],
  };
  const FUNDED_COLS = DEADLINE_COLS.flatMap((c) => (c.key === "program" ? [c, PERKS_COL] : [c]));

  // What a program gives regardless of fit, travel first: the page reading's perks
  // (assessment.perks) without the ones its page denies ("travel is not covered"), then what the
  // catalogue entry marks for the kinds the reading does not mention (catalogueFunding):
  // [{kind, word, quote, value, by}].
  const PERK_ORDER = ["travel", "stipend", "grant", "housing", "credits", "prize", "fee_waiver", "equipment"];
  function perksOf(item) {
    const a = item && !item.manual && isObj(item.assessment) ? item.assessment : null;
    const raw = a ? list(a.perks).filter((p) => isObj(p) && PERK_ORDER.includes(p.kind)) : [];
    const said = new Set(raw.map((p) => p.kind));
    const read = raw
      .filter((p) => p.value !== "none")
      .map((p) => {
        const amount = clean(p.amount || "");
        const provider = clean(p.provider || "");
        const word =
          p.kind === "travel"
            ? "travel" + (p.value === "partial" ? " (part)" : "")
            : p.kind === "fee_waiver"
              ? "fee waived"
              : p.kind === "credits"
                ? "credits" + (provider ? " " + provider : amount ? " " + amount : "")
                : p.kind + (amount ? " " + amount : "");
        return { kind: p.kind, word, quote: clean(p.quote || ""), value: p.value || null, by: p.by };
      });
    // D105: the reading of how to get there says that travel is paid, or that a trip is paid in part
    const r = item && !item.manual && isObj(item.reach) ? item.reach : {};
    if (!said.has("travel") && (r.travel === "full" || (r.travel === "partial" && r.pay))) {
      said.add("travel");
      const word = "travel" + (r.travel === "full" ? "" : " (part)");
      read.push({ kind: "travel", word, quote: clean(r.travel_quote || ""), value: r.travel, by: "reach" });
    }
    // a grant is "stipend" money: a reading that names a stipend already says it
    const listed = catalogueFunding(item).filter(
      (k) => !said.has(k) && !(k === "grant" && said.has("stipend")),
    );
    return read
      .concat(listed.map((k) => ({ kind: k, word: k, quote: "", value: null, by: "catalogue" })))
      .sort((x, y) => PERK_ORDER.indexOf(x.kind) - PERK_ORDER.indexOf(y.kind));
  }

  // v19: what the catalogue entry itself marks as funding, for programs no page reading has
  // covered yet: travel (category "travel" or a "travel" field), usage credits (opp_type
  // "credits_tools") and a grant (paid, and a funding kind: grants, scholarships, travel
  // funds). A paid position or internship is not here: its pay is a wage, not a perk.
  function catalogueFunding(item) {
    if (!item || item.manual) return [];
    const out = [];
    const fields = list(item.fields).map((f) => clean(String(f)).toLowerCase());
    if (item.category === "travel" || fields.includes("travel")) out.push("travel");
    if (item.opp_type === "credits_tools") out.push("credits");
    if (item.paid === true && item.type === "funding") out.push("grant");
    return out;
  }

  // Programs that pay for something, whatever their fit: the page reading says so
  // (assessment.funded), or a perk stands after the reading had its say (perksOf: the
  // catalogue's travel, credits or grant, unless the page denies it). Talks never.
  function fundedItems() {
    return programs.filter(
      (i) =>
        !isCampusEvent(i) &&
        ((isObj(i.assessment) && i.assessment.funded === true) || perksOf(i).length > 0),
    );
  }

  // D105: a prize you may win is not a cost that is covered. A row with nothing but one under $1,000, or
  // of no stated size, stands behind the others of its date group on Funded; nothing leaves the list.
  const PRIZE_SMALL = 1000;
  function onlySmallPrize(item) {
    const ps = perksOf(item);
    return ps.length > 0 && ps.every((p) => p.kind === "prize" && prizeSize(p.word) < PRIZE_SMALL);
  }
  function prizeSize(text) {
    const m = /(\d[\d,]*(?:\.\d+)?)\s*(k|m)?\b/i.exec(text);
    const times = { k: 1e3, m: 1e6 }[m && m[2] ? m[2].toLowerCase() : ""] || 1;
    return m ? Number(m[1].replace(/,/g, "")) * times : 0;
  }

  function fundedCount() {
    return fundedItems().filter((i) => !isGrey(i) && !isPastItem(i)).length;
  }

  // Does applying need a faculty mentor: what the check found, else the listed rules.
  function mentorText(item) {
    if (item.manual) return "";
    if (item.verified && MENTOR_WORDS.includes(item.verified.mentor))
      return item.verified.mentor;
    return whoTags(item).some((t) => MENTOR_TAG.test(t.t)) ? "yes" : "";
  }

  function programUrl(item) {
    return item.manual
      ? item.url
      : clean(item.contact_url || list(item.source_urls)[0] || "");
  }

  const NEXT_YEAR = "next year";
  function dateText(item) {
    if (item.manual) return { text: "", cls: "" };
    const info = dateInfo(item);
    // DESIGN 50: the panel's and the Docs copy's word, the lead's date rule ("not announced"
    // when no date is posted); the list said "no date" for the same program
    // D119: closed for this cycle, expected again
    if (item.deadline_kind === "placeholder" || !info.date)
      return {
        text: isNextYear(item) ? NEXT_YEAR : isOverItem(item) ? "closed" : WHEN.NOT_ANNOUNCED,
        cls: "dim",
        label: info.label,
      };
    const at = dueInstant(item);
    return {
      // The year only when it is not within the coming twelve months; the time when the page
      // states one, in your own zone ("Jan 11, 6:59 AM"): cellDate, as To do and Applications.
      text: cellDate(at || info.date, Boolean(at)),
      cls: "",
      unc: item.deadline_kind === "unconfirmed",
      label: info.label,
    };
  }

  // P12 QA: the days left to a row's deadline, counted as To do and Applications count
  // (when.js, dayCount): a deadline before 6 AM is the evening before's, so Jan 11,
  // 5:59 AM is "19d" on every page, not "20d" here; a day with no hour is its own end. Its
  // count, its date group and the sidebar's "Closing this week" all use this one number (QA r2).
  function daysLeft(item, at, when) {
    const v = dateValue(item);
    if (v == null) return null;
    return WHEN.dayCount(at || dueInstant(item) || endOfDay(new Date(v)), when || now).n;
  }

  // P12 QA r3: what "soonest first" orders by, in ms: the instant daysLeft counts from (the
  // page's or kit's time, else the end of the day), else the end of the row's own day (a
  // follow-up or a target date). It never disagrees with the count, as a later instant is never
  // fewer days left: NIGHT (Mon 1:59 AM, "today" at Sun 10 AM) goes above a listing due Mon
  // with no hour ("1d"), where calendar day then title had it below. Title is the last tie.
  function dueKey(item) {
    const v = dateValue(item);
    if (v != null && !onYourDate(item)) return (dueInstant(item) || endOfDay(new Date(v))).getTime();
    const r = listDate(item);
    return r == null ? null : endOfDay(new Date(r)).getTime();
  }
  function bySoonest(a, b) {
    return (dueKey(a) ?? Infinity) - (dueKey(b) ?? Infinity) || shortTitle(a).localeCompare(shortTitle(b));
  }

  // DESIGN 53: what when.js needs to know of a listing. Settled: sent, done or not doing, so
  // nothing is left to do (looked up only near the date, where it decides the red).
  function itemDue(item) {
    const v = dateValue(item);
    const at = dueInstant(item);
    const day = v == null ? null : at || endOfDay(new Date(v));
    const near = day && Math.abs(day - now) < 10 * 86400000;
    return {
      at: day,
      exact: Boolean(at),
      happens: dateRole(item) === "happens",
      settled: Boolean(
        near && (isGrey(item) || isSent(liveStage(item)) || store.rec(clean(item.id)).done),
      ),
    };
  }
  const passedWord = (item) => (item.type === "event" ? "past" : "passed");

  // A listing's countdown put in `node`, in the words and the red every page uses, and kept
  // right while the page is open.
  function paintLeft(node, item, panel) {
    const w = WHEN.paint(node, itemDue(item), null, { passed: passedWord(item), panel });
    if (w.state === "passed") node.classList.add("dim");
    return w;
  }

  // The one quiet marker for an unconfirmed date (a "~"); the band says so once, the panel in words.
  function uncCell(td, text, unc) {
    if (unc && text) td.appendChild(window.AtlrDS.unconfirmed(text));
    else td.textContent = text;
    return td;
  }

  // The words of the columns left out for being nearly empty (who can apply, needs mentor; the
  // stage has its own place, straight after the title; "your x" is in the details), for the rows
  // that do have something to say: they follow the item's title.
  function leftOutWords(item, full) {
    const shown = (ui.cols.deadlines || "").split(",");
    const out = [];
    const who = whoTags(item);
    const lw = lengthWord(item);
    // the length word is a number with its noun: it never gives way (the item cell keeps it
    // whole). Re-QA (DESIGN 50): it joins whenever its column is off screen, also with getting
    // there gone (it was lost then); a stage in the cell takes its place (titleFloor)
    const staged = full || (!shown.includes("status") && stageWords(item)); // so does a grant (DESIGN 70)
    if (!shown.includes("length") && !staged && lw && lw !== "–")
      out.push(el("span", "tag dim t-len", lw));
    if (!shown.includes("who"))
      // a listing can state the mentor rule three ways ("faculty mentor needed", the page's
      // sentence, its "needs a mentor" short form): the column filters them all; without it
      // the first says it once
      who
        .filter(
          (t, n) =>
            !MENTOR_TAG.test(t.t) ||
            (!shown.includes("mentor") &&
              who.findIndex((o) => MENTOR_TAG.test(o.t)) === n),
        )
        .forEach((t) => out.push(el("span", "tag " + t.c, t.t)));
    if (!shown.includes("mentor")) {
      // the check's yes or no in words, unless a listed rule already says it; its "unknown"
      // says no more than a blank, so it stays in the details
      const m = mentorText(item);
      if (m === "yes" && !who.some((t) => MENTOR_TAG.test(t.t)))
        out.push(el("span", "tag", "needs a mentor"));
      if (m === "no") out.push(el("span", "tag", "no mentor needed"));
    }
    return out;
  }

  // The data's why line ("AI safety · first-year: unclear · funded · closes Dec 31") without
  // the phrases a column on screen already says: the date beside the date column, the
  // first-year words beside the open column (and "first-year eligible" when a ✓ tag says it),
  // "funded" and "funded travel" on Funded, where every row is and "covers" says what. The lens
  // word and the rest ("rolling") stay.
  const WHY_DATE = /^(closes|on) [A-Z][a-z]{2} \d{1,2}\??$/;
  function tailWhy(why, item) {
    if (!why) return "";
    const shown = (ui.cols.deadlines || "").split(",");
    return why
      .split(" · ")
      .filter((p) => {
        if (WHY_DATE.test(p)) return !shown.includes("date");
        if (p.startsWith("first-year"))
          return (
            !shown.includes("open") &&
            !(p === "first-year eligible" && whoTags(item).some((t) => t.c === "good"))
          );
        return !(ui.funded && /^funded( travel)?$/.test(p));
      })
      .join(" · ");
  }

  // How open a program is to a current first-year, from its page (atelier.assess): {score 1-5,
  // label, reason, quote, low} or null. "low": atlr could not find the quote on the page.
  const OPEN_WORDS = ["", "no", "stretch", "?", "likely", "open"];
  function openOf(item) {
    const a = item && !item.manual && isObj(item.assessment) ? item.assessment : null;
    const n = a ? a.open_score : null;
    if (!Number.isInteger(n) || n < 1 || n > 5) return null;
    return {
      score: n,
      word: OPEN_WORDS[n],
      label: clean(a.open_label || ""),
      reason: clean(a.open_reason || ""),
      quote: clean(a.open_quote || ""),
      low: a.confidence === "low",
      by: clean(a.provenance || ""),
      citizenship: clean(a.citizenship || ""),
      citizenshipQuote: clean(a.citizenship_quote || ""),
    };
  }

  // The narrow "open" cell: "5 open", "4 likely", "3 ?", "2 stretch", "1 no". A low-confidence
  // reading other than "?" hangs the quiet "~" of an unconfirmed date in the left padding.
  function openCell(item) {
    const o = openOf(item);
    const td = textCell("open", "open" + (o && o.score === 5 ? " good" : o && o.score === 3 ? " dim" : ""), "");
    if (!o) {
      td.setAttribute("aria-label", "Open to first-years: not read");
      return td;
    }
    // P4: 3 (the page doesn't say) is the dim "–" People's ug column uses for the same thing,
    // not "3 ?" on half the rows; the label and the details keep the word "unclear"
    if (o.score === 3) {
      td.textContent = "–";
      td.setAttribute("aria-label", "Open to first-years: 3 of 5, unclear");
      return td;
    }
    uncCell(td, String(o.score) + (ui.openShort ? "" : " " + o.word), o.low);
    td.setAttribute(
      "aria-label",
      "Open to first-years: " +
        o.score +
        " of 5, " +
        (o.label || o.word) +
        (o.low ? " (low confidence)" : ""),
    );
    return td;
  }

  // P15: the verb in ink, the noun dim, no separator ("apply fellowship")
  function kindCell(item) {
    const k = kindOf(item);
    if (!k) return textCell("otype", "otype", oppTypeWord(item));
    const td = textCell("otype", "otype", k.verb);
    if (k.noun) {
      td.appendChild(document.createTextNode(" "));
      td.appendChild(el("span", "dim", k.noun));
    }
    td.setAttribute("aria-label", "Kind: " + k.verb + (k.noun ? ", " + k.noun : ""));
    return td;
  }

  // P16: the getting-there reading (reach.py): {mode, pay, word, place, sites, km, base,
  // travel, housing, length_word, ...} or null (no reading, or the demo build).
  function reachOf(item) {
    const r = item && !item.manual && isObj(item.reach) ? item.reach : null;
    return r && typeof r.word === "string" && r.word ? r : listedPlace(item);
  }
  // DESIGN 57 (D111): a hackathon board's own "Online" or place, for a listing no page reading
  // covers: "remote", else "in person" with the place. `listed`: no trip or fare was worked out.
  const PLACE_BOARDS = ["Devpost hackathons", "MLH hackathons"];
  function listedPlace(item) {
    if (!item || item.manual || !list(item.sources).some((s) => PLACE_BOARDS.includes(s))) return null;
    const said = clean(item.description || "").split(" · ")[0].trim();
    if (!said || said === clean(item.organisation || "")) return null;
    if (/^online$/i.test(said)) return { mode: "remote", word: "remote", place: "", listed: true };
    const place = /^in[- ]person$/i.test(said) ? "" : said.replace(/[.\s]+$/, "");
    return { mode: "in person", word: "in person", place, listed: true };
  }
  // "easiest first": remote, no trip, your own city, near, then a ground trip, a flight, abroad;
  // within each, paid before part-paid, not stated and you pay. "–" sorts last both ways.
  const REACH_ORDER = ["remote", "no trip", "", "near", "no flight", "flight", "abroad"];
  const PAY_ORDER = ["paid", "part-paid", "not stated", "you pay"];
  function reachRank(item) {
    const r = reachOf(item);
    const mode = r ? clean(r.mode || "") : "–";
    if (!r || mode === "–" || mode === "in person") return null; // how far is not known
    let at = REACH_ORDER.indexOf(mode.startsWith("near ") ? "near" : mode);
    if (at < 0) at = 2; // a base's own city ("Chicago")
    return at * 10 + Math.max(0, PAY_ORDER.indexOf(clean(r.pay || "")));
  }
  function lengthWord(item) {
    const r = reachOf(item);
    return r && typeof r.length_word === "string" ? clean(r.length_word) : "";
  }
  const LENGTH_UNITS = { h: 1 / 24, d: 1, wk: 7, mo: 30.4, yr: 365 };
  function lengthDays(item) {
    const m = /^(\d+) (h|d|wk|mo|yr)$/.exec(lengthWord(item));
    return m ? Number(m[1]) * LENGTH_UNITS[m[2]] : null;
  }
  // The trip's fare is already in the getting-there words (Funded's covers drops "travel"),
  // but only while that column is on screen: at 1280, or with the panel open, it leaves, and
  // 111 Funded rows then said nothing about paid travel (combined QA, DESIGN 50).
  function fareStated(item) {
    const r = reachOf(item);
    return Boolean(r && r.pay) && (ui.cols.deadlines || "").split(",").includes("reach");
  }

  const DEADLINE_CELLS = {
    relevance: (item) => relevanceCell(item),
    open: (item) => openCell(item),
    perks: (item) => {
      const td = cell("perks");
      // P16: one fact in one place: a fare the getting-there cell states is not repeated here
      const all = perksOf(item);
      const shown = all.filter((p) => !(p.kind === "travel" && fareStated(item)));
      shown.forEach((p, n) => {
        if (n) td.appendChild(el("span", "sep", " · "));
        td.appendChild(el("span", "perk tag", p.word));
      });
      // Re-QA: a blank cell whose travel getting there states is not "nothing stated" to a
      // screen reader (110 such rows at 1920 said so)
      // ("travel (part)" reads "travel (part; getting there: …)", not two brackets in a row)
      const fare = all.find((p) => !shown.includes(p));
      const there = fare ? "getting there: " + clean(reachOf(item).word) : "";
      const part = fare ? /^(.*) \((.*)\)$/.exec(fare.word) : null;
      const said = !fare
        ? []
        : [part ? part[1] + " (" + part[2] + "; " + there + ")" : fare.word + " (" + there + ")"];
      td.setAttribute(
        "aria-label",
        "Covers: " + (shown.map((p) => p.word).concat(said).join(", ") || "nothing stated"),
      );
      return td;
    },
    star: (item, id) => starCell(id),
    date: (item) => {
      const d = dateText(item);
      const hour = /^(.*)(, \d{1,2}:\d\d [AP]M)$/.exec(d.text);
      const td = uncCell(textCell("date", "date num " + d.cls, ""), hour ? hour[1] : d.text, d.unc);
      // a date a year off, or an "on Mar 19", drops its hour here (the details keep it): it was cut with an ellipsis
      if (hour && !/, \d{4}$/.test(hour[1]) && item.date_role !== "happens") td.appendChild(el("span", "dt-hour", hour[2]));
      // P15: one word on the day the thing happens; a deadline prints bare
      if (item.date_role === "happens" && !d.cls) td.insertBefore(el("span", "dim", "on "), td.firstChild);
      return td;
    },
    left: (item) => {
      const td = textCell("left", "left num", "");
      paintLeft(td, item); // the date beside it carries the one "~" (v9)
      return td;
    },
    program: (item) => textCell("program", "program", shortTitle(item)),
    otype: (item) => kindCell(item),
    reach: (item) => {
      const r = reachOf(item);
      const word = r ? clean(r.word) : "–";
      const shown = ui.reachShort ? word.replace(/ · not stated$/, "") : word;
      const place = r ? clean(r.place || "") : "";
      const named = ui.reachPlace && word !== "–" && place && place !== clean(r.mode || "") && word.length + place.length <= 36;
      // DESIGN 70: a contest that is listed for its place says the city, not only "in person"
      const city = named ? "" : WORTH.placeOf(item);
      const td = textCell("reach", "reach" + (word === "–" && !city ? " dim" : ""), city ? "in " + city : shown);
      if (named) td.appendChild(el("span", "dim", " · " + place));
      td.setAttribute("aria-label", "Getting there: " + (r ? word + (named || city ? ", " + (city || place) : "") : city ? "in " + city : "not read"));
      return td;
    },
    length: (item) => {
      const w = lengthWord(item);
      const r = reachOf(item);
      const none = !w || w === "–";
      const td = textCell("length", "length num" + (none ? " dim" : ""), none ? (r && !r.listed && clean(r.word) !== "–" ? "–" : "") : w);
      if (none) td.setAttribute("aria-label", "Length: not stated");
      return td;
    },
    mentor: (item) => {
      const m = mentorText(item);
      return textCell("mentor", "mentor" + (m === "yes" ? "" : " dim"), m);
    },
    vnote: (item) =>
      textCell(
        "vnote",
        "vnote",
        item.verified ? clean(item.verified.note) : "",
      ),
    kind: (item) =>
      textCell(
        "kind",
        "kind",
        item.manual ? item.kind : TYPE_LABELS[item.type] || item.type,
      ),
    who: (item) => {
      const td = stop(cell("who"), "who", "panel");
      // with the mentor column showing, its tag is not repeated here
      const mentorCol = (ui.cols.deadlines || "").split(",").includes("mentor");
      whoTags(item)
        .filter((t) => !(mentorCol && MENTOR_TAG.test(t.t)))
        .forEach((t, n) => {
        if (n) td.appendChild(el("span", "sep", " · "));
        td.appendChild(el("span", "tag " + t.c, t.t));
      });
      return td;
    },
    status: (item, id) => cycleCell(id, "app"),
    starred: (item) => {
      const s = starredRoutes(item);
      const td = stop(
        cell("starred num", s.length ? "x " + s.length : ""),
        "starred",
        s.length ? "fans" : "panel",
      );
      if (s.length)
        td.setAttribute(
          "aria-label",
          s.length + " of your starred people list this as funding",
        );
      return td;
    },
    link: (item) => {
      const td = cell("links");
      td.appendChild(linkSlot(programUrl(item), "page", "page", item));
      return td;
    },
    docs: (item) => {
      const td = cell("docs");
      return item.manual ? td : fillDocs(stop(td, "docs", "docs"), item);
    },
    notes: (item, id) => notesCell(id),
  };

  function deadlineRow(item, cols) {
    const id = clean(item.id);
    const tr = navRow(
      id,
      "drow" +
        (isGrey(item) || isPastItem(item) || isIneligible(item)
          ? " is-grey"
          : "") +
        (item.manual ? " is-mine" : ""),
    );
    for (const c of cols) tr.appendChild(DEADLINE_CELLS[c.key](item, id));
    return tr;
  }

  // Rows whose listed limits say first-years can apply ("✓ 1st-years eligible"): stated on the
  // program's page or by its listing. Rows that say nothing about it are not guessed at.
  // v19: the page's own reading decides when it says something (4-5 open, 1-2 not); a "?" (3)
  // or no reading falls back to the listed limits.
  function firstYearOk(item) {
    if (item.manual) return false;
    const o = openOf(item);
    if (o && o.score !== 3) return o.score >= 4;
    return yearRank(item) === 0;
  }

  function deadlineItems() {
    const w = words();
    return programs
      .filter(
        (i) =>
          !isTalk(i) ||
          (isCampusEvent(i) && (ui.talks || campusEventSoon(i, ACT_DAYS))) ||
          (ui.talks && talkHits(i).length) ||
          // DESIGN 64: beside the line, a search and ⌘K reach every talk too
          (WORTH.on() && (w.length > 0 || clean(i.id) === ui.sought)),
      )
      .filter((i) => !ui.firstYear || firstYearOk(i))
      .concat(manualItems().filter((m) => m.kind !== "person" && !isTask(m)))
      .filter((i) => searchPass(i));
  }

  // ---- worth your time (DESIGN 64, worth.js) -------------------------------------------------

  const WORTH = window.AtlrWorth.make({
    el, clean, plural, fmtN, foldLine, pushUndo, savePrefs, prefs, findItem,
    keyAct: window.AtlrDS.keyAct,
    summary: () => (data && isObj(data.worth) ? data.worth : null),
    rec: (id) => EVENTS.withWord(findItem(clean(id)), store.rec(clean(id))),
    edit: (id, fn) => store.edit(clean(id), fn),
    oneRow: (list_) => EVENTS.oneRow(list_),
    // one for each event: its latest word, under a date that is still listed
    turned: () =>
      Object.entries(store.state.items)
        .map(([id, r]) => [byId.get(id) || EVENTS.anyDate(r.series), r])
        .filter(([item, r]) => item && r.worth && EVENTS.withWord(item, r).worth_at === r.worth_at)
        .map(([item, r]) => [clean(item.id), r]),
    hasKit: (item) => Boolean(kitIdOf(item)),
    title: shortTitle,
    dotted,
    pageLink: (url, name) => dLink(url, name),
    day: (iso) => {
      const d = parseDay(iso);
      return (Math.abs(daysFrom(d)) < 330 ? fmtShort : fmt)(d);
    },
    daysLeft: (iso) => {
      const left = el("span");
      WHEN.paint(left, { at: parseDay(iso), exact: false }, now, { panel: true });
      return left;
    },
    query: () => words().join(" "),
    takeBack: (item) => {
      WORTH.takeBack(item);
      ui.nav.settings.rowKey = null; // its row goes: the next one, or the last, is where you stand
      rerenderLists();
      renderSettings(true);
      say("Your rules decide again: " + shortTitle(item) + ".");
    },
  });

  const EVENTS = window.AtlrWorth.events({
    programs, findItem,
    on: WORTH.on,
    started: WORTH.started,
    nfm: (id) => store.nfm(clean(id)),
    records: () => store.state.items,
    saves: () => store.saves,
    today: todayIso,
  });

  // What a row adds after its title; a fact that a column on screen states is left to it.
  function worthWords(item) {
    const shown = (ui.cols.deadlines || "").split(",");
    return WORTH.rowWords(item, {
      prize: shown.includes("perks") && perksOf(item).some((p) => p.kind === "prize"),
      trip: shown.includes("reach"),
    });
  }

  // While "worth it" is on, an event that repeats is one row: "5 dates" after its title, whole, and
  // the list in the details.
  function todayIso() {
    const two = (n) => String(n).padStart(2, "0");
    return today.getFullYear() + "-" + two(today.getMonth() + 1) + "-" + two(today.getDate());
  }
  const datesAhead = (item) => (WORTH.on() ? window.AtlrWorth.datesAhead(item, todayIso()) : []);
  const eventRows = (items) => (WORTH.on() ? EVENTS.oneRow(items) : items);
  function seriesWord(item) {
    const n = datesAhead(item).length;
    return n ? wholeWord(n + " dates") : null;
  }

  // " · in Lima" after a row's title: a part that is never cut
  function wholeWord(text) {
    const pl = el("span", "pl");
    pl.append(el("span", "sep", " · "), el("span", "tag", text));
    return pl;
  }

  // Each date opens its own page; dates that share one page are plain, its link is above.
  function seriesDates(item) {
    const ahead = datesAhead(item);
    if (!ahead.length) return null;
    const shared = new Set(ahead.map((d) => d.url)).size < ahead.length;
    const days = ahead.map((d) => {
      const day = fmtShort(parseDay(d.date));
      const a = shared || !d.url ? null : link(d.url, day).querySelector("a");
      if (a) a.tabIndex = 0;
      return a || day;
    });
    return el("p", "d-p").appendChild(dotted(days)).parentNode;
  }

  function openWorthMenu() {
    const pool = ui.funded ? fundedItems() : deadlineItems().filter(passTier);
    const items = pool.filter((i) => (!ui.firstYear || firstYearOk(i)) && searchPass(i));
    openMenu($("worth"), WORTH.options(items), WORTH.on() ? "worth" : "everything", (v) => {
      if (WORTH.choose(v)) {
        rerenderLists();
        saySr("Listing " + (WORTH.on() ? "what is worth it; the rest is under one line at the end." : "everything."));
      }
      $("worth").focus();
    });
  }

  // w, and the button in the details: turn the verdict of a program round. From the details the row
  // stays under the cursor until you leave it; from the list the next row takes the cursor.
  function turnWorth(id, inside) {
    const cur = current();
    const item = findItem(id || (inside && detailItem ? clean(detailItem.id) : cur ? rowItemId(cur.row) : ""));
    if (!item || !WORTH.verdict(item))
      return sayBrief(item ? "w turns a program's verdict round; this row has none." : groupSaid("w"));
    const goes = !inside && WORTH.on() && ui.tab === "deadlines";
    if (goes && cur) keepPlace(cur);
    const show = WORTH.turn(item, inside && ui.tab === "deadlines");
    rerenderLists();
    if (!inside) restore(true);
    else {
      renderDetail();
      const again = $("detail").querySelector('.act[data-act="worth"]');
      if (again) again.focus({ preventScroll: true });
    }
    const word = show ? "Worth it" : "Not worth it";
    const where = show ? " · in the list" : " · under the line at the end of the list";
    (inside ? saySr : sayBrief)(word + (WORTH.on() && ui.tab === "deadlines" ? where : ", by your word"));
  }

  // Enter on the line, on a group under it, or on the free tools
  function toggleWorthFold(key) {
    const open = WORTH.toggle(key.slice("fold:worth:".length));
    ui.nav.deadlines.rowKey = key;
    renderDeadlines(false);
    restore(true);
    if (open) showOpened(rowFor("deadlines", key));
  }

  // What a line opened comes into view, as much of it as fits below the line itself.
  function showOpened(tr) {
    const inner = tr.classList.contains("fold-in");
    let last = tr;
    for (let r = tr.nextElementSibling; r; r = r.nextElementSibling) {
      if (r.classList.contains("fold-row") && (inner || !r.classList.contains("fold-in"))) break;
      last = r;
    }
    const views = $("views");
    const head = tr.closest("table").querySelector("th").getBoundingClientRect().bottom; // sticky, its row is not
    const over = last.getBoundingClientRect().bottom - views.getBoundingClientRect().bottom + 8;
    const room = tr.getBoundingClientRect().top - head;
    if (over > 0) views.scrollTop += Math.min(over, room);
  }

  // The nearest dated deadlines ahead (not talks, not greyed, open to you), for the lead
  // lines: [{name, date, left, days, unc, item}], soonest first, from `source` (a tab's rows,
  // P6) or every program.
  function nextDeadlines(source) {
    return (source || programs)
      .filter(
        (i) =>
          !i.manual &&
          !isTalk(i) &&
          dateValue(i) != null &&
          !isGrey(i) &&
          !isOverItem(i) &&
          !isIneligible(i) &&
          daysFrom(new Date(dateValue(i))) >= 0 &&
          !(dueInstant(i) && dueInstant(i) < now), // its row says "passed" (QA r3)
      )
      // P12 QA r3: its row's count and order, not the calendar day's ("1 day" beside "today")
      .sort(bySoonest)
      .map((i) => {
        const n = daysLeft(i);
        return {
          name: shortTitle(i),
          date: dateText(i).text,
          left: n === 0 ? "today" : n + (n === 1 ? " day" : " days"),
          days: String(n),
          unc: i.deadline_kind === "unconfirmed",
          item: i,
        };
      });
  }

  // P6 (DESIGN.md 38): the rows of the tab on screen, the same ones todoGroups lists: on
  // Funded what pays for something whatever its fit, on Opportunities the deadline rows the
  // fit menu keeps. The band never names a row the list hides.
  function bandPrograms() {
    return eventRows(ui.funded
      ? fundedItems().filter((i) => (!ui.firstYear || firstYearOk(i)) && searchPass(i))
      : deadlineItems().filter(passTier)
    ).filter((i) => !WORTH.part(i));
  }

  // The one item the band names: the soonest open item of the tab that is yours, else the
  // soonest core one, in P7's order (forYouRank), so the band and the sidebar put the same
  // thing first. Never a maybe or off-topic one: the table lists those, soonest first.
  function nextForYou(source) {
    let best = null;
    for (const n of nextDeadlines(source)) {
      if (WORTH.part(n.item)) continue;
      const rank = forYouRank(n.item);
      if (rank <= 1 && (!best || rank < best.rank)) best = { rank, n };
      if (best && best.rank === 0) break;
    }
    return best ? best.n : null;
  }

  function shortTitle(item) {
    return item.verified && item.verified.short
      ? clean(item.verified.short)
      : displayTitle(item);
  }

  // part: "undated", "next" or "passed" (OPP_FOLDS)
  function toggleDlFold(part) {
    pushUndo(todoView().open(part) ? "fold the list" : "open the list");
    ui.dlFold[part] = !ui.dlFold[part];
    ui.nav.deadlines.rowKey = "fold:" + part;
    renderDeadlines(false);
    restore(true);
  }

// ---- Email list (the starred people, by where each email stands) ---------------------------
//
// The same rows, cells and keys as People. The groups say the stage once (not emailed, sent,
// replied, meeting), so a row's status cell holds only a date: when it was sent, and the day a
// follow-up falls due (after the number of days set in Settings). s moves a person on; c copies
// their address; Enter opens the panel, whose talking points are facts copied from the data.

const EMAIL_KEYS = [
  "name",
  "relevance",
  "ug",
  "dept",
  "research",
  "status",
  "links",
  "notes",
];
const EMAIL_STAGES = ["", "emailed", "replied", "meeting"]; // "interested" (drafted) counts as ""
const EMAIL_GROUPS = [
  ["todo", "To email"],
  ["waiting", "Sent, waiting for a reply"],
  ["replied", "Replied"],
  ["meeting", "Meeting"],
];
const EMAIL_GROUP_OF = {
  "": "todo",
  interested: "todo",
  emailed: "waiting",
  replied: "replied",
  meeting: "meeting",
};

// D040: equal fits on the Email list go by who is active now, then who takes undergrads, then
// prestige; the rating's own tie-break and the name after that. Fit itself never moves (D039).
// Active: 0 active, 1 not known, 2 quiet; whoever holds no current post stands behind them all.
function activeRank(item) {
  const away = Number(item.rank_group) || 0;
  if (away) return 2 + away;
  return item.research_active === true ? 0 : item.research_active === false ? 2 : 1;
}

// What the undergrads column says: open, has, had, then silence or nothing known, then no.
function openness(item) {
  const u = ugShown(item);
  return u ? u.rank : 4;
}

// The 1 to 5 fit when the rating has one, else the rule or AI relevance (0 to 3) shifted to 1 to 4.
function fitScore(item) {
  const f = shownFit(item);
  if (f != null) return f.n;
  const rel = relevance(item);
  return rel ? rel.score + 1 : 0;
}

function prestigeScore(item) {
  const x = extrasOf(item);
  return x && typeof x.prestige === "number" ? x.prestige : 0;
}
const tieScore = (item) => (typeof item.tiebreak === "number" ? item.tiebreak : 0);

function emailStarred() {
  return faculty
    .concat(manualItems().filter((m) => m.kind === "person"))
    .filter((i) => isStarred(i) && searchPass(i))
    .sort(
      (a, b) =>
        fitScore(b) - fitScore(a) ||
        activeRank(a) - activeRank(b) ||
        openness(a) - openness(b) ||
        prestigeScore(b) - prestigeScore(a) ||
        tieScore(b) - tieScore(a) ||
        byTitle(a, b),
    );
}

function emailGroup(item) {
  return EMAIL_GROUP_OF[store.rec(clean(item.id)).level] || "todo";
}

function emailCols(rows) {
  return fitColumns(
    PEOPLE_COLS.filter((c) => EMAIL_KEYS.includes(c.key)).map((c) =>
      // the status and follow-up column is always there, even before anyone is contacted
      // shown once anyone has a status (an empty column was 170px of nothing)
      c.key === "status"
        ? Object.assign({}, c, {
            label: "status · follow-up",
            w: 170,
            maxW: 240,
            fitText: (i) => emailStatusText(clean(i.id)),
            empty: (i) => !store.rec(clean(i.id)).level,
          })
        : // P14: here the links are what the page is for (read the lab, then write), so they
          // are the last column to give way: dept, status and ug go first when the panel opens
          // or at 1280 (all three are in the panel); → then reaches ⌂ ↗ @ at every width
          c.key === "links"
          ? Object.assign({}, c, { pri: 1.4 })
          : c,
    ),
    tableWidth(),
    "people",
    rows,
  );
}

// The status cell: a date, and for a sent email the day to follow up (words only for the case
// that needs you: "follow up now").
function emailStatusBits(id) {
  const r = store.rec(id);
  const at = r.level && r.dates[r.level] ? localDay(r.dates[r.level]) : null;
  const bits = [];
  if (at) bits.push(fmtShort(at));
  if (r.level === "emailed") {
    const f = followInfo(id);
    if (followDue(id)) bits.push("follow up now");
    else if (f && f.due) bits.push("follow up " + fmtShort(f.due));
  }
  return bits;
}

function emailStatusText(id) {
  return emailStatusBits(id).join(" · ");
}

function emailStatusCell(item) {
  const id = clean(item.id);
  const td = stop(cell("status"), "status", "level"); // D150: Enter steps it, as on People
  const bits = emailStatusBits(id);
  td.textContent = bits.join(" · ");
  td.setAttribute(
    "aria-label",
    "Email status: " + (bits.join(", ") || "not emailed"),
  );
  return td;
}

// Who you cannot email yet: not current faculty (not verified), or no address to write to.
function cantEmail(item) {
  return !item.manual && (isNotCurrent(item) || !addressOk(emailOf(item)));
}

// Folded under "Can't email yet": only people still to email. Anyone you have written to keeps
// their group (Waiting, Replied, Meeting), with the can't-email note in their panel.
function cantFold(item) {
  return cantEmail(item) && emailGroup(item) === "todo";
}

function cantRow(n, ncols) {
  const open = ui.cantOpen || words().length > 0;
  const what = "Can't email yet: not verified or no address (" + n + ")";
  return foldLine("cant", "fold-cant", open, what, ncols);
}

function toggleCant() {
  ui.cantOpen = !ui.cantOpen;
  ui.nav.email.rowKey = "fold:cant";
  renderEmail(true);
}

// A person as Research draws them: what they work on stands on up to two lines (DESIGN 65).
function emailRow(item, cols) {
  const tr = personRow(item, cols, null);
  const old = tr.querySelector("td.status");
  if (old) old.replaceWith(emailStatusCell(item));
  const words = tr.querySelector("td.research");
  if (words) {
    const lines = el("div", "w2");
    lines.append(...words.childNodes);
    words.append(lines);
  }
  return tr;
}

function renderEmail(focus) {
  const starred = emailStarred();
  const nd = starred.filter(isGrey); // v18: folded into Not doing at the foot
  const live = nd.length ? starred.filter((i) => !isGrey(i)) : starred;
  const cant = live.filter(cantFold);
  const rows = cant.length ? live.filter((i) => !cantFold(i)) : live;
  const cols = emailCols(live);
  setDeptChars(cols);
  ui.fit.email = fitSig(cols);
  ui.cols.email = cols.map((c) => c.key).join(",");
  const groups = { todo: [], waiting: [], replied: [], meeting: [] };
  for (const i of rows) groups[emailGroup(i)].push(i);
  // the band already counts them ("13 to email · 0 waiting"): no second count
  ui.count.email = "";
  const { table, tbody } = buildGrid("Email list", cols, null, null);
  table.classList.add("lines");
  for (const [g, name] of EMAIL_GROUPS) {
    if (!groups[g].length) continue;
    tbody.appendChild(
      window.AtlrDS.groupHeader(
        name,
        groups[g].length,
        cols.length,
        "grp-" + g,
      ),
    );
    for (const item of groups[g]) {
      tbody.appendChild(emailRow(item, cols));
    }
  }
  if (cant.length) {
    tbody.appendChild(cantRow(cant.length, cols.length));
    if (ui.cantOpen || words().length > 0)
      for (const item of cant) {
        tbody.appendChild(emailRow(item, cols));
      }
  }
  if (nd.length) {
    tbody.appendChild(notDoingFold("email", nd.length, cols.length));
    if (notDoingShown("email"))
      for (const item of nd) {
        tbody.appendChild(emailRow(item, cols));
      }
  }
  if (!starred.length)
    tbody.appendChild(
      fullRow(
        "empty",
        cols.length,
        words().length
          ? "Nobody starred matches “" + $("search").value.trim() + "”."
          : "Nobody starred yet. On Research, x stars the current row and puts them here.",
      ),
    );
  mountGrid(panel("email"), table, tbody, Array.from(tbody.children));
  if (ui.tab === "email") restore(focus);
}

function emailBand() {
  const g = { todo: 0, waiting: 0, replied: 0, meeting: 0 };
  for (const i of emailStarred()) if (!isGrey(i) && !cantFold(i)) g[emailGroup(i)]++;
  const lead = el("span", "lead");
  lead.textContent =
    g.todo +
    " to email · " +
    g.waiting +
    " waiting · " +
    g.replied +
    " replied" +
    (g.meeting ? " · " + g.meeting + " meeting" : "");
  return [lead, el("span", "lens-topics", "")];
}

// s: not emailed → sent → replied → meeting → not emailed. The date is stamped by setStatus.
function advanceEmail(id) {
  const cur = store.rec(id).level;
  const at = EMAIL_STAGES.indexOf(cur === "interested" ? "" : cur);
  setStatus(id, "level", EMAIL_STAGES[(at + 1) % EMAIL_STAGES.length], true);
}

// c: the address of the person under the cursor, ready to paste into your own email.
function copyRowAddress() {
  const cur = current();
  const item = cur ? findItem(rowItemId(cur.row)) : null;
  if (!item) return cur ? sayBrief(groupSaid("c")) : undefined; // P9
  const addr = emailOf(item);
  if (!addressOk(addr)) return say("No address for this person.");
  copyAddress(addr, emailResearched(item));
}

// A quote is a talking point only when it invites: a first-person or lab-voice welcome, an
// opening, "undergraduates can..." (the audit: a scraped alumni roster was offered as one).
const INVITE_RE =
  /\b(welcome[sd]?|accept(s|ing)?|looking for|seeking|recruit(s|ing)?|take on|open(ings?)? (for|to)|positions? (available|open)|reach out|get in touch|encourage[sd]?|invite[sd]?|interested (undergraduates?|students?)|undergraduates? (can|may|are welcome|interested))\b/i;
const ROSTER_RE = /\b(is|are|was) (now )?(pursuing|completing|a (phd|graduate) student)\b|:\s*[A-Z][a-z]+ (is|was) /;
function invites(text) {
  const t = clean(text || "");
  return INVITE_RE.test(t) && !ROSTER_RE.test(t);
}

// Two or three facts to raise, each exactly as the data has it: the newest paper with its month and
// page, what their own page says about undergraduates, a named funded project, then a second paper.
// The line the row already shows about their work stands in only when there are fewer than two
// (D152). Nothing is written here.
function talkingPoints(item) {
  const x = extrasOf(item);
  const dated = list(x && x.recent_works_dated).filter((w) => isObj(w) && clean(w.title));
  const papers = dated.length
    ? dated.map((w) => ({ label: "paper", text: clean(w.title), when: monthOf(w.date), url: w.url }))
    : list(item.recent_works)
        .map(clean)
        .filter(Boolean)
        .map((text) => ({ label: "paper", text }));
  const pts = papers.slice(0, 1);
  const crawl = isObj(item.lab_crawl) ? item.lab_crawl : null;
  const p = profileOf(item);
  const q = crawl && crawl.evidence && invites(crawl.evidence) ? crawl : null;
  const text = q
    ? clean(q.evidence)
    : p && p.undergrad_quote && invites(p.undergrad_quote)
      ? clean(p.undergrad_quote)
      : "";
  if (text)
    pts.push({
      label: "their page on undergrads",
      text: "“" + text + "”",
      url: q ? q.source_url : p.undergrad_quote_url,
    });
  const grant = list(x && x.grants)
    .filter(isObj)
    .find((g) => clean(g.title));
  if (grant) pts.push({ label: "project", text: clean(grant.title), url: grant.url });
  pts.push(...papers.slice(1, 2));
  // never the fit rating's words: talking points are the data's own
  const line = pts.length < 2 ? ownLine(item) || profileLine(item) : "";
  if (line) pts.push({ label: "their work", text: line });
  return pts.slice(0, 3);
}

// For someone you cannot email yet: the same person's directory record, when one with an
// address exists and something names them as one person (the same address or contact page, or
// this record's OpenAlex id among its sources; a name alone is never enough), offered in one
// button that moves your whole record to it.
function directoryTwin(item) {
  if (!cantEmail(item) || item.manual) return null;
  const k = personNameKey(item.title);
  const ids = openalexIds(item);
  const mail = personalEmail(item);
  const page = canonLink(item.contact_url);
  return (
    faculty.find(
      (f) =>
        f !== item &&
        personNameKey(f.title) === k &&
        !cantEmail(f) &&
        ((mail && idEmail(f) === mail) ||
          (page && canonLink(f.contact_url) === page) ||
          (ids.length && openalexIds(f).some((x) => ids.includes(x)))),
    ) || null
  );
}

function recordSwap(item) {
  const twin = directoryTwin(item);
  const why = isNotCurrent(item) ? "not verified as current faculty" : "no address on record";
  const box = el("div");
  box.appendChild(el("p", "d-p dim", "Can't email yet: " + why + "."));
  if (twin) {
    const b = el(
      "button",
      "act stage",
      "use the directory record (" + (deptLabel(twin) || clean(twin.title)) + ")",
    );
    b.type = "button";
    b.dataset.act = "use-record";
    b.dataset.target = clean(item.id);
    b.dataset.twin = clean(twin.id);
    box.appendChild(el("p", "d-p status-ctl")).appendChild(b);
  }
  return cantEmail(item) ? sec("Email", box) : null;
}

function talkingNode(item) {
  const pts = talkingPoints(item);
  if (!pts.length) return null;
  const ul = el("ul", "d-list talking");
  for (const pt of pts) {
    const li = el("li");
    li.appendChild(el("span", "dim", pt.label + ": "));
    if (pt.when) li.appendChild(tailed(pt.text, pt.when));
    else li.appendChild(document.createTextNode(pt.text));
    if (pt.url) li.append(" ", dLink(pt.url, "source"));
    ul.appendChild(li);
  }
  return sec("Talking points", ul);
}
  // ---- Settings: how the app looks and behaves, one row per setting -----------------------------
  //
  // Same grid, same cursor, same keys: Enter or Space moves a setting to its next value, and the
  // arrow keys move between the rows and out to the sidebar. A new setting is one object here.


  function applyDensity() {
    document.documentElement.style.setProperty("--row-h", ROW_H[prefs.density]);
  }
  const CURSOR_WORDS = { tint: "cell tint", outline: "outline", "strong-tint": "stronger tint" };
  const ONOFF = { true: "on", false: "off" };

  function applyCursorStyle() {
    document.documentElement.style.setProperty("--cursor-style", prefs.cursor);
  }

  // What each status stands for; the word itself is the "now" column's, said once (D179).
  const STATUS_ROWS = [
    ["out:interested", "Email you plan to write"],
    ["out:emailed", "Email you sent"],
    ["out:replied", "Email they answered"],
    ["out:meeting", "Email that led to a meeting"],
    ["app:planning", "Application you work on"],
    ["app:applied", "Application you sent in"],
    ["app:interview", "Application at interview"],
    ["app:decision", "Application with a result"],
  ];
  const SETTINGS = [
    {
      key: "theme",
      section: "Appearance",
      label: "Light or dark",
      note: "follow the system, light or dark",
      values: THEMES,
      words: THEME_LABELS,
      get: () => prefs.theme,
      set: (v) => setTheme(v),
    },
    {
      key: "cursor",
      section: "Appearance",
      label: "Cursor",
      note: "how where you are is shown",
      values: CURSOR_STYLES,
      words: CURSOR_WORDS,
      get: () => prefs.cursor,
      set: (v) => {
        prefs.cursor = v;
        savePrefs();
        applyCursorStyle();
      },
    },
    {
      key: "density",
      section: "Appearance",
      label: "Row density",
      note: "how tall a row is",
      values: DENSITIES,
      words: { compact: "compact", normal: "normal", roomy: "roomy" },
      get: () => prefs.density,
      set: (v) => {
        prefs.density = v;
        savePrefs();
        applyDensity();
      },
    },
    {
      key: "hideDone",
      section: "Lists",
      label: "Hide done in To do",
      note: "done items leave the list (h)",
      values: [false, true],
      words: ONOFF,
      get: () => prefs.hideDone,
      set: (v) => {
        prefs.hideDone = v;
        savePrefs();
      },
    },
    {
      key: "ugKey",
      section: "Lists",
      label: "Undergrads key",
      note: "the one-line key under the toolbar for the undergrads codes (u)",
      values: [false, true],
      words: ONOFF,
      get: () => prefs.ugKey,
      set: (v) => {
        prefs.ugKey = v;
        savePrefs();
        renderUgLegend();
      },
    },
    {
      key: "followDays",
      section: "Statuses",
      label: "Follow up after",
      note: "days after “sent” before a follow-up is due (0 turns it off)",
      values: FOLLOW_CHOICES,
      words: Object.fromEntries(
        FOLLOW_CHOICES.map((n) => [n, n ? n + " days" : "never"]),
      ),
      get: () => prefs.followDays,
      set: (v) => {
        prefs.followDays = v;
        savePrefs();
      },
    },
    ...STATUS_ROWS.map(([k, label]) => ({
      key: "name-" + k,
      section: "Statuses",
      label,
      note: "", // said once, under the heading (D177)
      rename: k,
      read: () => statusWordOf(k),
    })),
  ].filter(Boolean);

  // Your own statuses and the two rows that add them (Settings > Statuses).
  const KIND_WORDS = { out: "Email", app: "Application" };
  function customStatusRows() {
    const rows = [];
    for (const kind of STATUS_KINDS) {
      for (const name of store.state.statuses[kind])
        rows.push({
          key: "status-" + kind + ":" + name,
          section: "Statuses",
          label: KIND_WORDS[kind] + ": " + name,
          note: "",
          read: () => "your own",
          custom: [kind, name],
        });
      rows.push({
        key: "status-add-" + kind,
        section: "Statuses",
        label: "Add " + (kind === "out" ? "an email" : "an application") + " status",
        note: "",
        read: () => store.state.statuses[kind].length + " of " + STATUS_MAX,
        add: kind,
      });
    }
    return rows;
  }
  // One sentence under a section's heading, instead of the same words on each of its rows (D177).
  const SECTION_NOTES = {
    Statuses:
      "Enter renames a status: only the word you read changes. Your own come after the built-in ones; d removes one.",
    "Worth it": "Programs whose verdict you turned round. Enter takes your word back, and your rules decide again.",
  };
  const settingRows = () =>
    SETTINGS.concat(customStatusRows(), WORTH.settingRows(), reminderRows(), calendarRows(), dataRows());

  // How many records use a status of yours (as the current status or in a dated step).
  function statusUses(name) {
    return Object.values(store.state.items).filter(
      (r) => r.level === name || r.app === name || own(r.dates, name),
    ).length;
  }

  function removeStatus(kind, name) {
    const n = statusUses(name);
    if (n)
      return say(
        "“" + name + "” is on " + n + (n === 1 ? " item" : " items") +
          ": set them to another status first.",
        true,
      );
    pushUndo("remove status");
    const list = store.state.statuses[kind];
    list.splice(list.indexOf(name), 1);
    syncStatuses(store.state.statuses);
    for (const k of Object.keys(prefs.names))
      if (k === kind + ":" + name) delete prefs.names[k];
    savePrefs();
    store.save();
    ui.nav.settings.rowKey = "status-add-" + kind;
    rerenderAll();
    renderSettings(true);
    say("Removed the status “" + name + "”.");
  }

  function addStatus(kind, raw) {
    const name = clean(raw).trim().toLowerCase().replace(/\s+/g, " ");
    const st = store.state.statuses;
    if (!STATUS_RE.test(name))
      return "A status is 1 to 24 characters: letters, digits, spaces, - and '.";
    if (LEVEL_BASE.concat(APP_BASE, st.out, st.app).includes(name))
      return "That status already exists.";
    if (BAD_KEYS.includes(name)) return "That word is reserved.";
    if (st[kind].length >= STATUS_MAX)
      return "At most " + STATUS_MAX + " extra statuses of this kind.";
    pushUndo("add status");
    st[kind].push(name);
    syncStatuses(st);
    store.save();
    ui.nav.settings.rowKey = "status-" + kind + ":" + name;
    return "";
  }

  // ---- Settings section 1: interest areas and weights ------------------------------------------
  //
  // Your areas and how much each counts live in local/interest-areas.json (private, never
  // committed), read and written through GET/POST /api/interest-weights (served mode only); the
  // next refresh re-rates people with it. Enter on an area steps its weight off, low, medium,
  // high; n adds, e edits, d removes. Until you save once, the list starts from your smart filters.
  const API_WEIGHTS = "/api/interest-weights";
  const WEIGHT_STEPS = [0, 0.33, 0.67, 1];
  const WEIGHT_WORDS = ["off", "low", "medium", "high"];
  const WEIGHT_NOTE = "Re-rates on the next refresh.";
  const interests = {
    state: "idle", // idle | loading | ready | damaged | static | off
    error: "", // damaged: what is wrong with the file
    areas: [],
    avoid: [],
    saved: false,
    token: "",
    chain: Promise.resolve(),
    mode: null,
    editing: null,
    returnTo: null,
  };

  function weightLevel(w) {
    let best = 0;
    WEIGHT_STEPS.forEach((v, i) => {
      if (Math.abs(v - w) < Math.abs(WEIGHT_STEPS[best] - w)) best = i;
    });
    return best;
  }

  function areaKey(a) {
    return "area:" + a.name.toLowerCase();
  }

  function seedAreas() {
    return fitCfg.cur.interests.map((l) => ({ name: l.name, description: "", weight: 0.67 }));
  }

  function loadInterests() {
    if (interests.state !== "idle") return;
    if (!serverMode) {
      interests.state = "static";
      return;
    }
    interests.state = "loading";
    // the whole names come with what You shows (wholeName)
    if (!meData.areas)
      loadMe().then(() => {
        if (ui.tab === "settings") renderSettings(panel("settings").contains(document.activeElement));
      });
    fetch(API_WEIGHTS, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error("HTTP " + r.status))))
      .then((doc) => {
        interests.token = doc.token;
        interests.avoid = doc.not_interested;
        // D059: the list is what the ratings use (areas.py reads the file once for both). With no
        // file yet it is the seed the next rating would write, else your smart filters.
        interests.saved = typeof doc.saved === "boolean" ? doc.saved : doc.updated !== null;
        interests.seeded = !interests.saved && doc.areas.length > 0;
        interests.areas = interests.saved || interests.seeded ? doc.areas : seedAreas();
        interests.error = clean(doc.error || "");
        interests.state = interests.error ? "damaged" : "ready";
      })
      .catch(() => {
        interests.state = "off";
      })
      .finally(() => {
        // the cursor sat on the first setting while this section loaded: it belongs on the new first row
        const nav = ui.nav.settings;
        if (nav.rowKey === "theme" || !nav.rowKey) {
          nav.rowKey = null;
          nav.rowIndex = 0;
        }
        if (ui.tab === "settings")
          renderSettings(panel("settings").contains(document.activeElement));
      });
  }

  // One write at a time, always the latest list; a stale token is refreshed once. ``quiet``: an
  // undo says "Undid …" itself.
  function saveInterests(quiet) {
    interests.saved = true;
    const send = (retry) =>
      fetch(API_WEIGHTS, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Atelier-Token": interests.token },
        body: JSON.stringify({ areas: interests.areas, not_interested: interests.avoid }),
      }).then(async (r) => {
        const doc = await r.json().catch(() => ({}));
        if (r.status === 403 && retry) {
          const fresh = await fetch(API_WEIGHTS, { cache: "no-store" }).then((x) => x.json());
          interests.token = fresh.token;
          return send(false);
        }
        if (!r.ok) throw new Error(doc.error || "HTTP " + r.status);
        interests.token = doc.token;
      });
    interests.chain = interests.chain
      .then(() => send(true))
      .then(() => quiet || say("Saved. " + WEIGHT_NOTE))
      .catch((e) => say("Not saved: " + e.message, true));
  }

  // What an area covers, whole in your own words where the file's limit cut it (D183).
  function wholeAbout(a) {
    const mine = list(meData.areas && meData.areas.areas).find((x) => x.name === a.name);
    return mine && mine.about && mine.description === a.description
      ? clean(mine.about)
      : cutAt(a.description, AREA_ABOUT_MAX);
  }

  // An area's name as You shows it: an older seed cut the stored one at 60 letters, and it stays as it is
  // because a new name would have everybody rated again (DESIGN 60, 63). What the file's own limit cut
  // ends in "…": a name until You's words are here, and what an area covers.
  const AREA_NAME_MAX = 60;
  const AREA_ABOUT_MAX = 200;
  const cutAt = (text, max) =>
    text.length >= max - 1 && !/[.!?…)]$/.test(text) ? text.replace(/[\s,;:]+$/, "") + "…" : text;
  function wholeName(a) {
    const mine = list(meData.areas && meData.areas.areas).find((x) => x.name === a.name);
    return mine && mine.said ? clean(mine.said) : cutAt(a.name, AREA_NAME_MAX);
  }

  function interestRows(tbody, cols) {
    tbody.appendChild(window.AtlrDS.groupHeader("Interest areas & weights", null, cols.length));
    const st = interests.state;
    const note =
      st === "ready"
        ? "How much each area counts when people are rated. " +
          WEIGHT_NOTE +
          (interests.saved
            ? ""
            : " Starting from your " +
              (interests.seeded ? "fit profile" : "smart filters") +
              "; saved when you change something.")
        : st === "damaged"
          ? "local/interest-areas.json cannot be read whole: " +
            interests.error +
            ". Nothing here can be changed until the file is repaired" +
            (interests.areas.length ? "; the ratings use only what is listed." : ".")
          : st === "static"
            ? DEMO
              ? "What fit is rated by, each with its weight. Here: " + data.demo.interests.join(", ") + "."
              : "Saving needs the local server: atlr serve."
            : st === "off"
              ? "Not available: restart atlr serve."
              : "Loading your interest areas…";
    // DESIGN 50: the explanation wraps rather than being cut at 1280 ("…saved when you…")
    tbody.appendChild(fullRow((st === "damaged" ? "error" : "dim") + " wrap", cols.length, note));
    if (st !== "ready" && st !== "damaged") return;
    for (const a of interests.areas) {
      const tr = navRow(areaKey(a), "srow");
      const word = WEIGHT_WORDS[weightLevel(a.weight)];
      const name = wholeName(a);
      tr.appendChild(cell("program", name));
      const v = stop(cell("value", word), "value", "weight");
      v.setAttribute("aria-label", name + ": " + word);
      tr.appendChild(v);
      tr.appendChild(cell("dim", wholeAbout(a)));
      tbody.appendChild(tr);
    }
    if (st === "damaged") return; // no edit is offered: a save would drop what cannot be read
    const add = navRow("area-add", "srow");
    add.appendChild(cell("program", "Add an interest area"));
    add.appendChild(stop(cell("value", "add"), "value", "area-add"));
    add.appendChild(cell("dim", "or press n"));
    tbody.appendChild(add);
    const avoid = navRow("area-avoid", "srow");
    avoid.appendChild(cell("program", "Not interested in"));
    const list = interests.avoid.map(clean).join(", ");
    // whole when it fits the column, else its count, with the topics beside it: never cut mid-word
    const short = list.length <= 24;
    const shown = stop(
      cell("value", !list ? "none" : short ? list : plural(interests.avoid.length, "topic", "topics")),
      "value",
      "area-avoid",
    );
    shown.setAttribute("aria-label", "Not interested in: " + (list || "none"));
    avoid.appendChild(shown);
    // DESIGN 50: two lists, two jobs; Settings said "none" while You › Exclusions had 9 terms
    const ex = fitCfg && fitCfg.cur ? fitCfg.cur.exclude.length : 0;
    avoid.appendChild(
      cell(
        "dim",
        (short ? "" : interests.avoid.map(clean).join(" · ") + " · ") +
          "counted against in the AI rating; Enter edits" +
          (ex
            ? // a number keeps its noun on the wrapped line (Re-QA)
              " · You › Exclusions: " + plural(ex, "term", "terms").replace(" ", "\u00a0") + " for the rule-based order"
            : ""),
      ),
    );
    tbody.appendChild(avoid);
  }

  function interestAt(key) {
    return interests.areas.findIndex((a) => areaKey(a) === key);
  }

  function cycleWeight(key) {
    if (interests.state !== "ready") return say("The areas cannot be changed until the file is repaired.");
    const i = interestAt(key);
    if (i < 0) return;
    const a = interests.areas[i];
    pushUndo("weight of " + a.name);
    a.weight = WEIGHT_STEPS[(weightLevel(a.weight) + 1) % WEIGHT_STEPS.length];
    ui.nav.settings.rowKey = key;
    renderSettings(true);
    saveInterests();
    say(a.name + ": " + WEIGHT_WORDS[weightLevel(a.weight)] + ". " + WEIGHT_NOTE);
  }

  function removeArea(key) {
    const i = interestAt(key);
    if (i < 0) return;
    pushUndo("remove " + interests.areas[i].name);
    const [gone] = interests.areas.splice(i, 1);
    const next = interests.areas[i] || interests.areas[i - 1];
    ui.nav.settings.rowKey = next ? areaKey(next) : "area-add";
    renderSettings(true);
    saveInterests();
    say("Removed " + gone.name + ".");
  }

  function openAreaDialog(mode, key) {
    closeFloating();
    const a = mode === "edit" ? interests.areas[interestAt(key)] : null;
    if (mode === "edit" && !a) return;
    interests.mode = mode;
    interests.editing = a ? key : null;
    interests.returnTo = document.activeElement;
    const avoid = mode === "avoid";
    const adding = mode === "addstatus";
    const status = mode === "status" || adding;
    if (status) interests.editing = key;
    $("area-heading").textContent = adding
      ? "Add " + (key === "out" ? "an email" : "an application") + " status"
      : status
      ? "Rename a status"
      : avoid ? "Not interested in" : a ? "Edit interest area" : "Add an interest area";
    $("area-rule").textContent = adding
      ? "A short name, lower case: letters, digits, spaces, - and ' (at most 24 characters). It is added after the built-in ones."
      : status
      ? "The word you read for this status; at most 24 characters. Leave it empty to go back to the original."
      : avoid
      ? "Topics that should count against someone. " + WEIGHT_NOTE
      : "Name an area of research; the weight is set on its row. " + WEIGHT_NOTE;
    $("area-name-field").hidden = avoid;
    $("area-desc-field").hidden = avoid || status;
    $("area-list-field").hidden = !avoid;
    $("area-delete").hidden = !a || status;
    $("area-keys").textContent = avoid ? "⌘Enter saves · Esc cancels" : "Enter saves · Esc cancels";
    pressable($("area-keys"));
    $("area-name").value = adding ? "" : status ? statusWordOf(key) : a ? a.name : "";
    $("area-desc").value = a ? a.description : "";
    $("area-list").value = interests.avoid.join("\n");
    $("area-error").textContent = "";
    $("area-dialog").hidden = false;
    (avoid ? $("area-list") : $("area-name")).focus();
  }

  function closeAreaDialog() {
    $("area-dialog").hidden = true;
    const back = interests.returnTo;
    interests.mode = null;
    if (back && back.isConnected && panel("settings").contains(back)) back.focus();
    else restore(true);
  }

  function saveAreaDialog() {
    const fail = (text) => {
      $("area-error").textContent = text;
    };
    if (interests.mode === "addstatus") {
      const why = addStatus(interests.editing, $("area-name").value);
      if (why) return fail(why);
      closeAreaDialog();
      rerenderAll();
      renderSettings(true);
      return say("Added the status. It is in the status menus and the panel.");
    }
    if (interests.mode === "status") {
      const word = clean($("area-name").value).trim();
      if (word.length > 24) return fail("A status is at most 24 characters.");
      const k = interests.editing;
      pushUndo("rename status");
      prefs.names = Object.assign({}, prefs.names);
      if (word) prefs.names[k] = word;
      else delete prefs.names[k];
      savePrefs();
      applyNames();
      ui.nav.settings.rowKey = "name-" + k;
      closeAreaDialog();
      rerenderAll();
      renderSettings(true);
      return;
    }
    if (interests.mode === "avoid") {
      const seen = new Set();
      const list = [];
      for (const line of $("area-list").value.split("\n")) {
        const t = clean(line).trim();
        if (t && !seen.has(t.toLowerCase())) {
          seen.add(t.toLowerCase());
          list.push(t);
        }
      }
      if (list.some((t) => t.length > 200)) return fail("Each topic is at most 200 characters.");
      if (list.length > 40) return fail("At most 40 topics.");
      pushUndo("not interested in");
      interests.avoid = list;
      ui.nav.settings.rowKey = "area-avoid";
    } else {
      const name = clean($("area-name").value).trim();
      const description = clean($("area-desc").value).trim();
      if (!name) return fail("Give the area a name.");
      if (name.length > 60) return fail("A name is at most 60 characters.");
      if (description.length > 200) return fail("What it covers is at most 200 characters.");
      const key = areaKey({ name });
      const at = interestAt(key);
      if (at >= 0 && key !== interests.editing) return fail("That area is already listed.");
      if (!interests.editing && interests.areas.length >= 40) return fail("At most 40 areas.");
      pushUndo((interests.editing ? "edit " : "add ") + name);
      if (interests.editing) {
        const a = interests.areas[interestAt(interests.editing)];
        a.name = name;
        a.description = description;
      } else interests.areas.push({ name, description, weight: 0.67 });
      ui.nav.settings.rowKey = key;
    }
    closeAreaDialog();
    renderSettings(true);
    saveInterests();
  }

  function onAreaDialogKey(e) {
    e.stopPropagation();
    if (e.key === "Tab") trapTab(e, $("area-dialog"));
    else if (e.key === "Escape") {
      e.preventDefault();
      closeAreaDialog();
    } else if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      saveAreaDialog();
    }
  }

  // Letter keys on the Settings page; the movement keys are handled by the caller.
  function onInterestKey(key) {
    const cur = current();
    const rowKey = cur ? cur.row.dataset.key : "";
    if (rowKey.startsWith("status-")) {
      const row = settingRows().find((x) => x.key === rowKey);
      if (key === "d" && row && row.custom) removeStatus(...row.custom);
      else return false;
      return true;
    }
    if (rowKey.startsWith("worth-turn:") && key === "d") {
      cycleSetting(rowKey); // d removes your word, as Enter does
      return true;
    }
    if (interests.state !== "ready") return false;
    if (key === "n") openAreaDialog("new");
    else if (rowKey.startsWith("area:") && (key === "e" || key === "r")) openAreaDialog("edit", rowKey);
    else if (rowKey.startsWith("area:") && key === "d") removeArea(rowKey);
    else if (rowKey === "area-avoid" && key === "e") openAreaDialog("avoid");
    else return false;
    return true;
  }

  // ---- Google Calendar, in any account (DESIGN 58) ------------------------------------------
  //
  // Nothing is connected and atlr holds no Google login: one deadline opens Google's own
  // new-event page filled in; all of them are saved as a file and Google's import page opens.
  // Only pressing one of these opens a page.

  // The deadlines still ahead that are yours to meet: To do's rows and Applications' open ones,
  // each program once, by the date and hour the page shows. [confirmed, not confirmed]
  function googleEvents() {
    const now = new Date();
    const found = new Map();
    const add = (id, e) => {
      if (!found.has(id) && e && e.at && e.at > now) found.set(id, e);
    };
    for (const src of TODO_SOURCES)
      for (const e of src())
        if (!e.done && !e.skipped) add(e.listing || e.id, googleEvent(e, now));
    for (const e of appsEntries())
      if (e.group === "progress") add(e.id, googleEvent(e, now));
    const all = [...found.values()].sort((a, b) => a.at - b.at);
    return [all.filter((e) => !e.unconfirmed), all.filter((e) => e.unconfirmed)];
  }

  // A To do or Applications row as calendar.js takes it.
  function googleEvent(e) {
    if (e && e.kind === "grant" && e.at)
      return {
        id: e.id,
        title: e.name + ": apply for " + e.grant,
        at: e.at,
        exact: false,
        whole: true,
        url: e.url,
        note: e.about,
      };
    if (!e || !e.at) return null;
    const item = e.item || findItem(e.listing || e.id);
    const program = item && !item.manual ? item : null;
    const iso = program && isObj(program.assessment) ? clean(program.assessment.deadline_at || "") : "";
    const aoe = e.exact ? WHEN.aoeWords(iso, new Date()) : "";
    return {
      id: clean(e.listing || e.id),
      title: clean(e.title),
      at: e.at,
      exact: Boolean(e.exact),
      unconfirmed: Boolean(program && program.deadline_kind === "unconfirmed"),
      happens: Boolean(program && program.date_role === "happens") || e.kind === "task",
      url: e.url || (program && programUrl(program)) || "",
      note: aoe ? "The page says " + aoe + "." : "",
    };
  }

  // The row under the cursor on To do or Applications, when it has a date ahead.
  function googleRow() {
    const cur = current();
    const e = ui.tab === "todo" ? currentTodoEntry() : cur ? appsEntryOf(cur.row.dataset.key) : null;
    const ev = googleEvent(e);
    return ev && ev.at > new Date() ? ev : null;
  }

  // The two entries of the ⋯ menu on To do and Applications.
  function googleMenu() {
    if (ui.tab !== "todo" && ui.tab !== "applications") return [];
    const one = googleRow();
    return [
      ...(one ? [["gcal-one", "Google Calendar: add “" + truncate(one.title, 28) + "”", null]] : []),
      ["gcal-all", "Google Calendar: add all deadlines", null],
    ];
  }

  function googleOne() {
    const ev = googleRow();
    if (!ev) return say("Put the cursor on a row with a date ahead first.");
    openUrl(window.AtlrCalendar.googleUrl(ev, new Date()));
    say(
      "Google Calendar opened with “" + truncate(ev.title, 40) + "” filled in: pick the account and save there." +
        (ev.unconfirmed ? " Its date is not confirmed." : ""),
    );
  }

  const GOOGLE_FILE = "atlr-deadlines.ics";
  function googleAll() {
    const [ready, unsure] = googleEvents();
    const left = unsure.length
      ? " " + plural(unsure.length, "date that is not confirmed was", "dates that are not confirmed were") + " left out."
      : "";
    if (!ready.length) return say("No confirmed deadline ahead to add." + left);
    download(window.AtlrCalendar.ics(ready, new Date()), GOOGLE_FILE, "text/calendar");
    openUrl(window.AtlrCalendar.IMPORT_URL);
    say(
      plural(ready.length, "deadline", "deadlines") +
        " saved as " +
        GOOGLE_FILE +
        ". On the Google page: select that file, choose a calendar, Import." +
        left,
    );
  }

  // What the Mac app announces (src/atelier/reminders.py) besides your own deadlines. The setting is
  // the server's (local/reminders.json): the app reads it there, so it is the same in every browser.
  const SUMMARY_WORDS = { daily: "every day", weekly: "on Mondays", off: "never" };
  const remindersSaid = () => {
    const r = statusData.data && statusData.data.reminders;
    return isObj(r) ? r : null;
  };
  // One quiet line each on Status and To do: why less may be announced than you think.
  const ALLOW = " Allow them in System Settings › Notifications › atlr.";
  const PERMISSION_WORDS = {
    denied: "atlr’s notifications are turned off, so no deadline is announced." + ALLOW,
    unanswered: "macOS still waits for your permission, so no deadline is announced." + ALLOW,
  };
  function remindNotes() {
    const now = remindersSaid();
    if (!now) return [];
    const gone = clean(now.login_gone || "");
    const start = gone && "atlr does not start with the Mac: its login job opens " + gone + ", which is not there. " +
      "Install the app again, and open it once.";
    return [PERMISSION_WORDS[now.permission], start, clean(now.notice || "")]
      .filter(Boolean)
      .map((t) => el("p", "st-note remind-note", t));
  }

  function reminderRows() {
    const now = remindersSaid();
    return [
      {
        key: "closing",
        section: "Reminders",
        label: "Closing this week",
        note: "one notification of the Mac app at 9:00 with the programs worth it that are not on your list",
        read: () => (now ? SUMMARY_WORDS[now.summary] : "needs atlr serve"),
        run: now ? () => nextReminders("summary", "Closing this week", SUMMARY_WORDS) : null,
      },
      {
        key: "login",
        section: "Reminders",
        label: "Start with the Mac",
        note: "the Mac app opens in the menu bar when you log in; closed, it announces only what it knew, for 30 days",
        read: () => (now ? ONOFF_WORDS[now.login] : "needs atlr serve"),
        run: now ? () => nextReminders("login", "Start with the Mac", ONOFF_WORDS) : null,
      },
    ].filter(() => !DEMO);
  }
  const ONOFF_WORDS = { on: "on", off: "off" };

  // The next value of a setting that the server keeps for the app.
  function nextReminders(name, label, words) {
    const keys = Object.keys(words);
    const next = keys[(keys.indexOf(remindersSaid()[name]) + 1) % keys.length];
    fetch(API_REMINDERS, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ [name]: next }),
    })
      .then((r) => {
        if (!r.ok) throw new Error("HTTP " + r.status);
        remindersSaid()[name] = next;
        renderSettings(ui.tab === "settings");
        say(label + ": " + words[next] + ".");
        tellApp("saved");
      })
      .catch((e) => say(label + ": not saved (" + e.message + ").", true));
  }

  // An open page notices within a minute that macOS lets nothing through, or again does.
  const REMIND_LOOK = 60000;
  function lookAtReminders() {
    if (document.hidden || !remindersSaid() || !["todo", "status"].includes(ui.tab)) return;
    getJson(API_STATUS).then(
      (d) => {
        const now = isObj(d) && isObj(d.reminders) ? d.reminders : null;
        if (!now || JSON.stringify(now) === JSON.stringify(remindersSaid())) return;
        statusData.data.reminders = now;
        const here = panel(ui.tab).contains(document.activeElement);
        if (ui.tab === "status") renderStatus(here);
        else renderTodo(false);
      },
      () => {}, // the server is away: the page's own notice says so
    );
  }
  if (serverMode && !DEMO) setInterval(lookAtReminders, REMIND_LOOK);

  function calendarRows() {
    const feed = calendarFeed();
    return [
      {
        key: "google",
        section: "Calendar",
        label: "Google Calendar",
        note: "any account: saves a file and opens Google’s import page. A snapshot: later date changes do not follow",
        read: () => "add all deadlines",
        run: googleAll,
      },
      // P2: the feed was only at the foot of Status's rail. Only the local server answers
      // /calendar.ics, so a static copy says so.
      {
        key: "calendar",
        section: "Calendar",
        label: "Calendar feed",
        note: "for Apple Calendar on this Mac: subscribe once and it follows every change. Google cannot read it",
        read: () => (feed ? "calendar.ics" : "needs atlr serve"),
        href: feed,
      },
    ].filter((row) => !DEMO || row.key !== "calendar");
  }

  // Data & refresh: read-only rows that open the page with the detail (Coverage has no sidebar
  // entry of its own any more).
  function dataRows() {
    const n = issueCount();
    return [
      {
        key: "refresh",
        section: "Data & refresh",
        label: "Last refresh",
        // Re-QA (DESIGN 50): "refreshed today 9:25am · next 9:00am tomorrow" made the now column
        // 371px wide, and 13 about cells were cut beside values like "on" and "7 days": the
        // now column says when, the about column what comes next
        note: () => {
          const rest = settingsRefresh().rest;
          return (rest ? rest + " · " : "") + "Enter opens the coverage report";
        },
        read: () =>
          refreshText()
            ? settingsRefresh().when
            : data && data.generated_at
              ? "data from " + fmt(parseDay(data.generated_at))
              : "not known",
        open: "coverage",
      },
      {
        key: "coverage",
        section: "Data & refresh",
        label: "Coverage",
        note: "which sources were read, and what is thin",
        read: () => (n ? issueWords() : "no issues"),
        open: "coverage",
      },
    ];
  }

  function refreshText() {
    const r = statusData.data && statusData.data.refresh;
    // "no refresh recorded yet" says less than the data's own date, which every caller falls back on
    return r && typeof r.text === "string" && r.state !== "unknown" ? oneClock(atlrWords(r.text)) : "";
  }

  // The refresh line split for Settings: ``when`` for the now column, ``rest`` for about.
  // Re-QA 2: "refreshing now (light: update deadlines)" has no " · ", so the whole line went
  // to the now column (332px, about cells wrapping at 1280); the step goes to about too, as
  // does a failed or stopped refresh's ("last refresh failed at write site").
  function settingsRefresh() {
    const [head, ...more] = refreshText().split(" · ");
    const step =
      /^(refreshing now) \((.+)\)$/.exec(head) ||
      /^(last refresh (?:failed|stopped)) ((?:at|during) .+)$/.exec(head);
    if (!step) return { when: head, rest: more.join(" · ") };
    const what = step[2].replace(/^(at|during) /, "");
    const prep = step[2].startsWith("during ") ? "during" : "at";
    return { when: step[1], rest: [prep + " the step “" + what + "”", ...more].join(" · ") };
  }

  function calendarFeed() {
    return serverMode ? "webcal://" + location.host + "/calendar.ics" : "";
  }

  function settingWord(s) {
    return s.read ? s.read() : String(s.words[String(s.get())] ?? s.get());
  }

  function renderSettings(focus) {
    // DESIGN 50: the "now" column is as wide as its widest value (200 to 400px): "refreshed
    // today 9:25am · next 9:00am tomorrow" was cut at every width in a fixed 200px
    const px = pxMeter();
    let vw = 0;
    for (const s of settingRows()) vw = Math.max(vw, px(settingWord(s)));
    const cols = [
      { key: "setting", label: "setting", w: 240 },
      { key: "value", label: "now", w: Math.min(400, Math.max(200, Math.ceil(vw) + 18)) },
      { key: "note", label: "about" },
    ];
    const { table, tbody } = buildGrid("Settings", cols, null, null);
    loadInterests();
    interestRows(tbody, cols);
    let section = "";
    for (const s of settingRows()) {
      if (s.section !== section) {
        section = s.section;
        tbody.appendChild(window.AtlrDS.groupHeader(section, null, cols.length));
        if (SECTION_NOTES[section])
          tbody.appendChild(fullRow("dim wrap", cols.length, SECTION_NOTES[section]));
      }
      const tr = navRow(s.key, "srow");
      tr.appendChild(cell("program", s.label));
      const v = stop(cell("value", s.href ? "" : settingWord(s)), "value", "setting");
      if (s.href) {
        const a = el("a", "cell-link", settingWord(s));
        a.href = s.href;
        a.tabIndex = -1;
        v.appendChild(a);
      }
      v.setAttribute("aria-label", s.label + ": " + (s.href || settingWord(s)));
      tr.appendChild(v);
      tr.appendChild(cell("dim", typeof s.note === "function" ? s.note() : s.note));
      tbody.appendChild(tr);
    }
    ui.count.settings = "";
    mountGrid(panel("settings"), table, tbody, Array.from(tbody.children));
    if (ui.tab === "settings") restore(focus && $("area-dialog").hidden);
  }

  function cycleSetting(key) {
    const s = settingRows().find((x) => x.key === key);
    if (!s) return;
    if (s.open) return showTab(s.open, true);
    if (s.href) {
      panel("settings").querySelector("a.cell-link[href^=\"webcal:\"]").click();
      return say("Calendar asks to subscribe to " + s.href + ".");
    }
    if (s.add) return openAreaDialog("addstatus", s.add);
    if (s.custom) return say("Your own status. d removes it.");
    if (s.rename) return openAreaDialog("status", s.rename);
    if (s.run) return s.run();
    if (!s.values) return say(s.label + ": " + settingWord(s) + "."); // read-only, as the feed off the server
    pushUndo(s.label.toLowerCase());
    const at = s.values.findIndex((v) => String(v) === String(s.get()));
    s.set(s.values[(at + 1) % s.values.length]);
    rerenderLists(); // the other pages (the Email list's follow-up dates) read these settings
    const nav = ui.nav.settings;
    nav.rowKey = key;
    renderSettings(true);
    renderToolbar();
    say(s.label + ": " + settingWord(s) + ".");
  }

  // ---- to do (v8) ------------------------------------------------------------------------
  //
  // Tab 2 is the To do page (DESIGN.md v8): one table split by caption rows into
  // Recommended · To do (then Done) · Applications · Outreach, with every other program under
  // the fold row last. Each item sits in exactly one section (sectionOf), so row keys stay
  // the plain item ids and every existing key keeps working. Every field the opportunities
  // data may add (rec_level, rec_why, application, stage, kit) is optional.

  // "closing soon": the kit view's "soon" level and the talks shown by default. Not red: red on
  // a deadline is when.js's (3 days or less), the same on every page (DESIGN.md 53).
  const ACT_DAYS = 14;
  // QA ruling (v8b): red on a pick only for a strong match, rec_level "red" or the fit core tier
  const REC_STRONG = ["red", "core"];
  const REC_NONE = ["none", "no", "skip", "hidden", "false"];
  const APP_CYCLE = ["", "planning", "applied", "decision"];
  const APP_WORDS = {
    "": "not started",
    planning: "working",
    applied: "submitted",
    interview: "interview",
    decision: "result",
  };
  const STAGE_SEED = {
    not_started: "",
    "not started": "",
    working: "planning",
    submitted: "applied",
    result: "decision",
    planning: "planning",
    applied: "applied",
    interview: "interview",
    decision: "decision",
  };
  const OUT_WORDS = { interested: "drafted", emailed: "sent", replied: "replied", meeting: "meeting" };
  // Renamable status words (Settings > Statuses): the keys never change, only what you read.
  const OUT_DEFAULT = Object.assign({}, OUT_WORDS);
  const APP_DEFAULT = Object.assign({}, APP_WORDS);
  // Your own statuses read as themselves; they are added to the word tables here and removed
  // again when they go (Settings > Statuses).
  function applyNames() {
    for (const t of [OUT_WORDS, APP_WORDS])
      for (const k of Object.keys(t)) delete t[k];
    Object.assign(OUT_WORDS, OUT_DEFAULT);
    Object.assign(APP_WORDS, APP_DEFAULT);
    const st = store.state.statuses;
    for (const k of st.out) OUT_WORDS[k] = k;
    for (const k of st.app) APP_WORDS[k] = k;
    for (const [k, v] of Object.entries(prefs.names)) {
      const [kind, key] = k.split(":");
      if (kind === "out" && own(OUT_WORDS, key)) OUT_WORDS[key] = v;
      if (kind === "app" && own(APP_WORDS, key)) APP_WORDS[key] = v;
    }
  }
  function syncStatuses(st) {
    const x = st || { out: [], app: [] };
    LEVELS.length = 0;
    LEVELS.push(...LEVEL_BASE, ...x.out);
    APPS.length = 0;
    APPS.push(...APP_BASE, ...x.app);
    applyNames();
  }
  const statusWordOf = (k) => {
    const [kind, key] = k.split(":");
    return (kind === "out" ? OUT_WORDS : APP_WORDS)[key];
  };
  const SECTION_CAPS = {
    rec: ["Recommended", "Claude's picks · x stars · d not doing"],
    todo: ["Chosen", "what you chose · c marks done"],
    done: ["Done", "c brings one back"],
    app: [
      "Applications",
      "not started → working → submitted → result · s next · i questions",
    ],
    out: [
      "Outreach",
      "drafted → sent → follow-up due (+7 days) → replied · you send them",
    ],
  };
  const FLAG_WORDS = {
    red: "closing soon",
    yellow: "worth a look",
    follow: "follow-up due",
  };
  let todoSec = new Map(); // item -> its section in the last render

  function appInfo(item) {
    return isObj(item.application) ? item.application : {};
  }

  function isAppData(item) {
    return !item.manual && Boolean(item.application);
  }

  function kitName(item) {
    return item.manual ? "" : clean(item.kit || appInfo(item).kit || "");
  }

  // The kit (local/applications/*.md) linked to a program, or null.
  // P12 QA: named by its data or picked out by its slug (kitNameOf), so a slug-matched kit dates
  // its listing too (one listing said "~Dec 18" on Opportunities and "Dec 19, 5:59 AM" elsewhere)
  function kitOf(item) {
    const name = item ? kitNameOf(item) : "";
    return name ? todoKits.list.find((k) => clean(k.name) === name) || null : null;
  }

  // The program a kit is linked to, or null.
  function kitProgram(k) {
    const name = clean(k.name);
    return name ? programs.find((it) => kitName(it) === name) || null : null;
  }

  // The instant a program's kit says it is due: only the kit's own exact "Due:" line (never its
  // filename's day), and only when its wall date is within a day of the program's deadline (a
  // kit for another round says nothing about this one).
  function kitInstant(item) {
    if (!item || item.manual || item.deadline_kind === "placeholder") return null;
    const k = kitOf(item);
    const due = k && k.due_exact === true && typeof k.due === "string" ? k.due : "";
    const day = parseDay(item.deadline);
    if (!INSTANT_RE.test(due)) return null;
    const at = new Date(due);
    if (isNaN(at)) return null;
    // P12: a listing with no date of its own is due when its kit says (a travel grant: To do
    // said "missed, Dec 20" while Opportunities said "no date" for the same grant)
    if (!day) return at;
    const gap = Math.abs(Math.round((parseDay(due) - day) / 86400000));
    return gap > 1 ? null : at;
  }

  function webUrl(u) {
    const s = clean(u || "").trim();
    const p = s ? safeUrl(s) : null;
    return p ? s : "";
  }

  // The real form: the data's own link, else the kit's, else the program page.
  function formUrl(item, kit) {
    if (item.manual) return item.url;
    return (
      webUrl(appInfo(item).url) ||
      webUrl(item.apply_url) ||
      webUrl(kit && kit.form_url) ||
      programUrl(item)
    );
  }

  function seedStage(item) {
    const raw = clean(item.stage || appInfo(item).stage || "").toLowerCase();
    return own(STAGE_SEED, raw) ? STAGE_SEED[raw] : "";
  }

  // Your application status, else the stage the data was seeded with.
  function appStage(item) {
    return (
      store.rec(clean(item.id)).app || (item.manual ? "" : seedStage(item))
    );
  }

  // A kit means you are on it and its To do tick means it went in; a stage you marked sent
  // wins over the kit (DESIGN 40: one stage per program, the one Applications reads).
  function kitStage(stage, kitId) {
    if (!kitId || isSent(stage)) return stage;
    return store.rec(kitId).done ? "applied" : "planning";
  }

  // The stage every page reads for a program: yours, else its kit's, else the data's.
  function liveStage(item) {
    return kitStage(appStage(item), kitIdOf(item));
  }

  // What a program reads once your stage is cleared: its kit's, else the data's.
  function clearedStage(item) {
    return kitStage(item.manual ? "" : seedStage(item), kitIdOf(item));
  }

  // A program's stages, as every panel offers them and s steps through them (DESIGN 40): not
  // started · working · submitted · interview · result, then your own. "not started" is
  // offered only where choosing it would show (``cleared`` is ""): a kit means you are on it,
  // so there it could never read. "interview" is a button, as it was in dev's Opportunities
  // panel (it stays settable), but s steps past it as To do and Applications always did.
  function stageCycle(cleared) {
    return (cleared ? APP_CYCLE.slice(1) : APP_CYCLE).concat(APPS.slice(APP_BASE.length));
  }

  function stageChoices(cleared) {
    const c = stageCycle(cleared);
    c.splice(c.indexOf("decision"), 0, "interview");
    return c;
  }

  function nextStage(cur, cleared) {
    const c = stageCycle(cleared);
    return c[(c.indexOf(cur === "interview" ? "applied" : cur) + 1) % c.length];
  }

  // The stage buttons: one row for a program on every page, the current one marked.
  function stageRow(target, cur, cleared) {
    return stageWordsRow(
      stageChoices(cleared).map((v) => [v, APP_WORDS[v] || v]),
      cur,
      { act: "set-status", kind: "app", target },
    );
  }

  // A kit's To do tick follows the stage (ticked once it is sent), so a page that reads the kit
  // shows what you chose; Opportunities and Applications write it the same way.
  function kitSync(kitId, value) {
    if (!kitId) return null;
    return () => {
      const done = isSent(value);
      if (Boolean(store.rec(kitId).done) !== done)
        store.edit(kitId, (r) => {
          r.done = done;
          r.done_at = new Date().toISOString();
        });
    };
  }

  // A program's stage, set from any page but Applications (whose entries carry their kit).
  function setProgramStage(id, value, focus) {
    const item = findItem(id);
    setStatus(id, "app", value, focus, kitSync(item ? kitIdOf(item) : "", value));
  }

  function strongPick(item) {
    return (
      REC_STRONG.includes(recLevel(item)) ||
      clean(item.fit_tier || "").toLowerCase() === "core"
    );
  }

  function recLevel(item) {
    if (item.manual) return "";
    const v = clean(item.rec_level || "").toLowerCase();
    return REC_NONE.includes(v) ? "" : v;
  }

  function isRecommended(item) {
    return Boolean(recLevel(item) || item.verified);
  }

  // The target date you set on a program or an entry, as the end of that day, or null.
  function yourDate(item) {
    const due = parseDay(store.rec(clean(item.id)).due);
    return due ? endOfDay(due) : null;
  }

  // A program that is over by its own date, while the one you set is ahead: it stands on yours.
  function onYourDate(item) {
    const v = dateValue(item);
    if (v == null || isFacultyItem(item)) return false;
    const mine = yourDate(item);
    return Boolean(mine) && mine >= now && (dueInstant(item) || endOfDay(new Date(v))) < now;
  }

  // What you are to do goes by the earlier of the two dates that is still ahead (reminders.py: the
  // app announces that one); `other` says the one it does not go by. {at, exact, other}
  function withYourDate(item, at, exact) {
    const mine = item ? yourDate(item) : null;
    if (!mine) return { at, exact, other: "" };
    if (!at) return { at: mine, exact: false, other: "" };
    const first = [at, mine].filter((d) => d >= now).sort((a, b) => a - b)[0] || at;
    if (dayStart(at).getTime() === dayStart(mine).getTime()) return { at, exact, other: "" };
    return first === mine
      ? { at: mine, exact: false, other: (at < now ? "the program closed " : "the program closes ") + fmtShort(at) }
      : { at, exact, other: "your date " + (mine < now ? "was " : "") + fmtShort(mine) };
  }

  // The date a row is ordered by: its deadline (yours once that is over), else (professors) the
  // follow-up day, else the target date you set.
  function rowDate(item) {
    const v = dateValue(item);
    if (v != null && !onYourDate(item)) return v;
    const id = clean(item.id);
    if (isFacultyItem(item)) {
      const f = followInfo(id);
      if (f && !f.off && f.due) return f.due.getTime();
    }
    const due = store.rec(id).due;
    const d = due ? parseDay(due) : null;
    return d ? d.getTime() : null;
  }

  // DESIGN 70: a program with no date of its own stands under its grant's, while "worth it" is on;
  // that day is about the grant, so To do and Applications never take it for the program's.
  const granted = (item) => WORTH.on() && Boolean(WORTH.grant(item)) && !WORTH.part(item);
  function grantDate(item) {
    const by = granted(item) ? parseDay(WORTH.grant(item).by) : null;
    return by ? by.getTime() : null;
  }
  const listDate = (item) => rowDate(item) ?? grantDate(item);

  function closesSoon(item) {
    const v = rowDate(item);
    if (v == null || isIneligible(item)) return false;
    const n = daysFrom(new Date(v));
    return n >= 0 && n <= ACT_DAYS;
  }

  function sectionOf(item) {
    const r = store.rec(clean(item.id));
    if (isFacultyItem(item)) {
      if (r.nfm) return r.level || r.star ? "nd" : "";
      if (r.level) return "out";
      return r.star ? (r.done ? "done" : "todo") : "";
    }
    if (isGrey(item)) return "nd"; // v18: the Not doing section at the foot
    if (isAppData(item) || r.app) return "app";
    if (r.star) return r.done ? "done" : "todo";
    if (isRecommended(item) && !isPastItem(item)) return "rec";
    return "fold";
  }

  // The stage column's words for a row on this page ("" for none).
  function stageWords(item) {
    const id = clean(item.id);
    const r = store.rec(id);
    const sec = todoSec.get(item);
    if (sec === "out") return OUT_WORDS[r.level] || "";
    if (sec === "done") return "done";
    if (sec === "app" || sec === "todo") {
      const stage = liveStage(item);
      // "not started" reads only on an application; a chosen row with no stage stays blank
      return stage || sec === "app" ? APP_WORDS[stage] || stage : "";
    }
    const stage = liveStage(item); // the stage the panel lights, on every row
    return stage ? APP_WORDS[stage] || stage : "";
  }

  function rowTitle(item, sec) {
    if (!isFacultyItem(item)) return shortTitle(item);
    return (
      (sec === "todo" || sec === "done" ? "email " : "") + clean(item.title)
    );
  }

  function rowWhy(item, sec) {
    if (isFacultyItem(item)) {
      const w = researchText(item);
      return w && w !== "—" ? w : "";
    }
    // only the data's own why: a checked deadline's note already has the "notes" column; a
    // program the data marks as no pick (rec_level "none") is listed by date, without that why
    if (item.rec_level && !recLevel(item)) return "";
    return clean(item.rec_why || "").replace(/`/g, "");
  }

  function rowDayText(item) {
    const v = listDate(item);
    if (v == null) return null;
    const d = new Date(v);
    return {
      grant: rowDate(item) == null,
      date: Math.abs(daysFrom(d)) < 330 ? fmtShort(d) : fmt(d),
      n: daysFrom(d),
    };
  }

  // The days left of a row that has no posted deadline (your own day, a follow-up).
  const ownDaysLeft = (t) => (!t ? "" : t.n < 0 ? -t.n + "d ago" : t.n === 0 ? "today" : t.n + "d");

  // DESIGN 63 (D174): beside the open details the "left" column has no room, so its words stand in the
  // date cell, as on Applications: "Dec 22 · today", "Dec 22 · 6 hours left". The date's own hour goes
  // to the details, which are open beside it.
  const HOUR_END = /, \d{1,2}:\d\d [AP]M$/;
  function dateWithLeft(td, item) {
    if (!ui.dateLeft) return td;
    const left = el("span", "date-left");
    if (dateValue(item) != null && !onYourDate(item)) paintLeft(left, item);
    else {
      const t = rowDayText(item);
      left.textContent = ownDaysLeft(t);
      if (t && t.n < 0) left.classList.add("dim");
    }
    if (!left.textContent) return td;
    const hour = td.querySelector(".dt-hour");
    if (hour) hour.remove();
    td.append(el("span", "dim", " · "), left);
    return td;
  }
  function dateLeftW(rows) {
    let most = 0;
    for (const item of rows) {
      const own = dateValue(item) == null || onYourDate(item);
      const t = own ? rowDayText(item) : null;
      const w = own ? null : WHEN.when(itemDue(item));
      const left = own ? ownDaysLeft(t) : w.state === "passed" ? passedWord(item) : w.left;
      const day = t ? t.date : dateText(item).text.replace(HOUR_END, "");
      const on = t && t.grant ? 6 : item.date_role === "happens" ? 3 : 0;
      most = Math.max(most, on + day.length + (left ? left.length + 3 : 0));
    }
    return Math.ceil(textPx("0") * most) + 16 + 2;
  }

  // Cells that read differently on this page: professors, target dates, stages, the form.
  const TODO_CELLS = {
    date: (item) => {
      if (
        (dateValue(item) != null && !onYourDate(item)) ||
        (!isFacultyItem(item) && !item.manual && !listDate(item))
      )
        return dateWithLeft(DEADLINE_CELLS.date(item), item);
      const t = rowDayText(item);
      const sec = todoSec.get(item);
      const text = t ? t.date : sec === "todo" ? "no date" : "";
      const td = textCell("date", "date num" + (t ? " target" : " dim"), text);
      if (t && t.grant) td.prepend(el("span", "dim", "grant ")); // whose day it is
      return dateWithLeft(td, item);
    },
    left: (item) => {
      if (dateValue(item) != null && !onYourDate(item)) return DEADLINE_CELLS.left(item);
      const t = rowDayText(item);
      return textCell("left", "left num" + (t && t.n < 0 ? " dim" : ""), ownDaysLeft(t));
    },
    program: (item) => {
      const sec = todoSec.get(item) || "";
      const td = stop(cell("program"), "program", "panel");
      // the title is the cell's own text (so a lookup by the cell's text still finds it)
      td.appendChild(document.createTextNode(rowTitle(item, sec)));
      if (isFacultyItem(item)) {
        const dept = clean(list(item.departments)[0] || "");
        if (dept) td.appendChild(el("span", "t-dept", " · " + dept));
        const why = rowWhy(item, sec);
        if (why) td.appendChild(el("span", "t-why", " · " + why));
        return td;
      }
      const worth = worthWords(item);
      const why = worth.under ? "" : tailWhy(rowWhy(item, sec), item);
      // P4: a stage left out with its column comes first after the title and is never cut
      const stage = (ui.cols.deadlines || "").split(",").includes("status")
        ? ""
        : stageWords(item);
      const all = worth.under ? [] : leftOutWords(item, worth.first.length > 0);
      // P16: the length word ("11 d") never gives way, as the stage: a number keeps its noun
      const len = all.find((n) => n.classList.contains("t-len"));
      const extra = worth.words.map((t) => el("span", "tag", t)).concat(all.filter((n) => n !== len));
      const again = seriesWord(item);
      if (!worth.first.length && !stage && !len && !extra.length && !why && !again) return td;
      // title · what it is there for (DESIGN 70) · stage · the rest: the rest gives way first (all of
      // it), then the title; what stands between them stays whole
      const wrap = el("div", "pcell");
      const pt = el("span", "pt");
      pt.append(...Array.from(td.childNodes));
      wrap.append(pt);
      for (const t of worth.first) wrap.append(wholeWord(t));
      if (stage) {
        const quiet = todoSec.get(item) === "app" && !store.rec(clean(item.id)).app;
        const ps = el("span", "ps");
        ps.append(el("span", "sep", " · "), el("span", quiet ? "dim" : "cycle-value", stage));
        wrap.append(ps);
      }
      if (len) {
        const pl = el("span", "pl");
        pl.append(el("span", "sep", " · "), len);
        wrap.append(pl);
      }
      const rest = (why ? [el("span", "t-why", why)] : []).concat(extra);
      if (again) wrap.append(again);
      if (rest.length) {
        // the tail's words sit one level in, so a tail left too narrow for a word (style.css,
        // the container query on .pw) shows nothing rather than "· …"; each " · " and its part
        // are one piece, so a tag that does not fit whole drops out rather than "× only: 2…"
        const pw = el("span", "pw");
        const words = el("span", "pwi");
        for (const n of rest) {
          const pp = el("span", n.classList.contains("t-why") && why.length > 28 ? "pp why" : "pp");
          pp.append(el("span", "sep", " · "), n);
          words.append(pp);
        }
        pw.append(words);
        wrap.append(pw);
      }
      td.replaceChildren(wrap);
      return td;
    },
    kind: (item) => {
      if (!isFacultyItem(item)) return DEADLINE_CELLS.kind(item);
      return textCell("kind", "kind", "");
    },
    who: (item) => {
      if (!isFacultyItem(item)) return DEADLINE_CELLS.who(item);
      return textCell("who", "who", "");
    },
    mentor: (item) =>
      isFacultyItem(item)
        ? textCell("mentor", "mentor", "")
        : DEADLINE_CELLS.mentor(item),
    starred: (item) =>
      isFacultyItem(item)
        ? textCell("starred", "starred num", "")
        : DEADLINE_CELLS.starred(item),
    status: (item, id) => {
      const sec = todoSec.get(item) || "";
      const r = store.rec(id);
      if (sec === "out") return cycleCell(id, "level", OUT_WORDS);
      if (sec !== "app" && sec !== "todo" && sec !== "done")
        return cycleCell(id, "app");
      const td = stop(cell("status"), "status", sec === "app" ? "app" : "done");
      const words = stageWords(item);
      if (words) {
        td.appendChild(
          el(
            "span",
            sec === "app" && !r.app && !kitIdOf(item) ? "dim" : "cycle-value",
            words,
          ),
        );
        const at = sec === "done" ? r.done_at : r.app ? r.dates[r.app] : null;
        const when = at ? ago(at).replace(" ago", "") : "";
        if (when) td.appendChild(el("span", "cycle-when", " " + when));
      }
      td.setAttribute(
        "aria-label",
        (sec === "app" ? "Stage: " : "") + (words || "to do"),
      );
      return td;
    },
    link: (item) => {
      const td = cell("links");
      const sec = todoSec.get(item);
      if (isFacultyItem(item)) {
        if (addressOk(emailOf(item))) td.appendChild(addressSlot(item, "email"));
        else
          td.appendChild(
            linkSlot(
              item.manual ? item.url : item.contact_url,
              "page",
              "page",
              item,
            ),
          );
      } else if (sec === "app")
        td.appendChild(
          linkSlot(formUrl(item, kitFor(item)), "form", "page", item),
        );
      else td.appendChild(linkSlot(programUrl(item), "page", "page", item, LINK_GLYPH.page));
      return td;
    },
  };

  function todoRow(item, cols, sec) {
    const id = clean(item.id);
    const tr = navRow(
      id,
      "drow sec-" +
        sec +
        (isGrey(item) || (isPastItem(item) && !onYourDate(item)) || isIneligible(item)
          ? " is-grey"
          : "") +
        (item.manual ? " is-mine" : "") +
        (sec === "done" ? " is-done" : ""),
    );
    for (const c of cols)
      tr.appendChild(
        (TODO_CELLS[c.key] || DEADLINE_CELLS[c.key])(item, id, sec),
      );
    return tr;
  }

  // The complete table's groups, by date. DESIGN 57 (D038): what you starred is a section of its
  // own above them (starred.js), and stands here too, in the place its date gives it. Programs
  // only: a starred person's home is People › Email list (DESIGN 33).
  const OPP_GROUPS = [
    ["week", "Closing this week"],
    ["weeks", "Next few weeks"],
    ["later", "Later"],
    ["undated", "Not announced"],
    ["next", "Next year"],
    ["passed", "Passed"],
  ];
  // What folds at the end of its group: the undated, the closed until next year and the passed,
  // each counted on a line of its own (D119, D130: one line held all three).
  const OPP_FOLDS = {
    undated: (n, more) => fmtN(n) + more + " with no date announced",
    next: (n, more) => fmtN(n) + more + " for next year, closed to you now",
    passed: (n, more) => fmtN(n) + more + " passed",
  };

  // D119: closed for this cycle and expected again (catalogue.py: the watchlist). A date still
  // ahead is the next cycle's own, so the row goes by it.
  function isNextYear(item) {
    return !item.manual && item.open_status === "next_year" && !ahead(item, rowDate(item));
  }

  // v20: a program whose status is past or closed is "Passed" whatever its date says, never
  // "Next few weeks".
  function dateGroup(item) {
    const mine = onYourDate(item);
    if (isNextYear(item) && !mine) return "next";
    if (isOverItem(item) && !mine) return "passed";
    const v = listDate(item);
    if (v == null) return "undated";
    const at = mine ? null : dueInstant(item);
    if (daysFrom(new Date(v)) < 0 || (at && at < now)) return "passed";
    // grouped by the count the row shows, so a "7d" is always closing this week (P12 QA r2)
    const n = mine || dateValue(item) == null ? daysFrom(new Date(v)) : daysLeft(item, at);
    return n <= 7 ? "week" : n <= 45 ? "weeks" : "later";
  }

  // A star that is over for this cycle, whether or not it comes back next year.
  function starPassed(item) {
    const at = dueInstant(item);
    const v = dateValue(item);
    const gone = v != null && !onYourDate(item) && (at ? at < now : daysFrom(new Date(v)) < 0);
    return dateGroup(item) === "passed" || (isNextYear(item) && gone);
  }

  // "▸ 3 starred have passed · Enter lists them": the last row of Starred (the .fold-row look)
  function starFoldRow(n, ncols, open) {
    const what = n + (n === 1 ? " starred has passed" : " starred have passed");
    return foldLine("starred", "fold-star", open, what, ncols);
  }

  // Each tab keeps its own fold. A search lists its matching passed stars until you fold them
  // under that search; the next search lists its own again, and clearing the search brings the
  // fold back as you left it.
  function starTab() {
    return ui.funded ? "funded" : "deadlines";
  }

  function starPastShown() {
    const q = words().join(" ");
    return q ? ui.starHid[starTab()] !== q : Boolean(ui.starPast[starTab()]);
  }

  function toggleStarPast() {
    const open = starPastShown();
    const q = words().join(" ");
    pushUndo(open ? "fold the passed stars" : "list the passed stars");
    if (q) ui.starHid[starTab()] = open ? q : "";
    else ui.starPast[starTab()] = !open;
    ui.nav.deadlines.rowKey = "fold:starred";
    renderDeadlines(false);
    restore(true);
  }

  function todoGroups() {
    const w = words();
    const groups = { rec: [], todo: [], done: [], app: [], out: [], dated: [], fold: [], nd: [], under: [], tools: [] };
    todoSec = new Map();
    // v19 Funded: only programs that pay for something, whatever their fit (no tier filter).
    // DESIGN 33: programs only on both tabs; a starred person's home is People › Email list.
    const source = eventRows(
      ui.funded
        ? fundedItems().filter((i) => (!ui.firstYear || firstYearOk(i)) && searchPass(i))
        : deadlineItems().filter(passTier)
    ).filter((i) => !isFacultyItem(i));
    for (const item of source) {
      const s = sectionOf(item);
      if (!s) continue;
      // DESIGN 64: "show: worth it" puts the rest under its line; what you are not doing stays there
      groups[(s !== "nd" && WORTH.part(item)) || s].push(item);
      todoSec.set(item, s);
    }
    const cmp = comparator("deadlines", null);
    for (const k of Object.keys(groups)) groups[k].sort(cmp);
    // v20: every dated program still open is in its date group, picked or not (none should
    // be missed); only the undated and the passed fold under "everything else".
    // Relevance orders and marks, it never hides; the relevance menu still narrows on purpose.
    groups.dated = groups.fold.filter(neverFolds);
    groups.fold = arrange(groups.fold.filter((i) => !neverFolds(i)));
    // a focus floats its matches up inside each part (Claude's picks keep their own order)
    for (const k of Object.keys(groups))
      if (k !== "rec") groups[k] = floatFocus(groups[k]);
    return groups;
  }

  const TODO_SECTIONS = ["rec", "todo", "done", "app", "out"];

  // `day`: its own (rowDate), or the one it stands under (listDate)
  const ahead = (item, day) =>
    day != null && (onYourDate(item) || !isOverItem(item)) && daysFrom(new Date(day)) >= 0;
  const openDated = (item) => !isNextYear(item) && ahead(item, listDate(item));
  // nor does an undated one with a grant: what has to be done for it is known (DESIGN 70)
  const neverFolds = (item) => openDated(item) || (granted(item) && dateGroup(item) === "undated");

  // DESIGN 57: a row's place in the complete table never depends on its star, so x moves nothing:
  // a starred program stands where it would without one.
  function homeSection(item, sec) {
    if (sec !== "todo" && sec !== "done") return sec;
    if (item.manual) return sec;
    return isRecommended(item) && !isPastItem(item) ? "rec" : "fold";
  }

  // What the page lists: the Starred section's rows, the table's rows, and what is folded.
  //   stars, gone   your open stars, soonest first, and the ones that have passed
  //   listed        the complete table's rows outside its folds
  //   folds         {undated, next, passed}: what folds (a search and Funded list it all)
  //   open(part)    is that fold listed
  //   visible       every row on screen once, for the column fitting
  function todoView() {
    const g = todoGroups();
    const searching = words().length > 0;
    const any = TODO_SECTIONS.some((s) => g[s].length);
    // Like the checked block before it: with Claude's picks on top the rest folds away;
    // without picks the whole list stays open. Enter on a fold row flips it either way.
    const byDefault = !g.rec.length;
    const open = (part) =>
      ui.funded || searching || !any || (ui.dlFold[part] ? !byDefault : byDefault);
    const listed = [];
    const folds = { undated: [], next: [], passed: [] };
    const stars = [];
    for (const s of TODO_SECTIONS)
      for (const item of g[s]) {
        if (isStarred(item)) stars.push(item);
        if (homeSection(item, s) !== "fold" || neverFolds(item)) listed.push(item);
        else folds[dateGroup(item)].push(item);
      }
    for (const item of g.under) if (isStarred(item)) stars.push(item); // your star outlasts your "hide this"
    listed.push(...g.dated);
    for (const item of g.fold) folds[dateGroup(item)].push(item);
    // a focus pulls its matches out of the folded part, so folding never hides them
    if (focusLenses().length)
      for (const k of Object.keys(folds))
        if (!open(k)) {
          listed.push(...folds[k].filter(inFocus));
          folds[k] = folds[k].filter((i) => !inFocus(i));
        }
    // DESIGN 33: open stars soonest first, the undated ones after them A-Z
    const cmp = comparator("deadlines", null);
    const due = (item) => dueKey(item) ?? Infinity; // the instant its count is taken from (QA r3)
    stars.sort(
      (x, y) => due(x) - due(y) || (listDate(x) == null ? byTitle(x, y) : 0) || cmp(x, y),
    );
    const alone = ui.oppSee === "starred";
    const gone = stars.filter(starPassed);
    const seen = new Set(stars.filter((i) => !starPassed(i)).concat(starPastShown() ? gone : []));
    if (!alone) {
      for (const i of listed) seen.add(i);
      for (const k of Object.keys(folds)) if (open(k)) for (const i of folds[k]) seen.add(i);
      for (const i of WORTH.listed(g)) seen.add(i);
      if (notDoingShown("deadlines")) for (const i of g.nd) seen.add(i);
    }
    return {
      g,
      searching,
      any,
      alone,
      open,
      listed,
      folds,
      stars: stars.filter((i) => !starPassed(i)),
      gone,
      visible: Array.from(seen),
    };
  }

  function renderDeadlines(focus) {
    const { g, searching, any, alone, open, listed, folds, stars, gone, visible } = todoView();
    const foc = focusLenses();
    const mark = (tr, item) => {
      if (foc.length && inFocus(item)) tr.classList.add("is-focus");
      return tr;
    };
    const cols = fitColumns(
      colsFor("deadlines"),
      tableWidth(),
      "deadlines",
      visible,
    );
    ui.cols.deadlines = cols.map((c) => c.key).join(",");
    ui.fit.deadlines = fitSig(cols);
    ui.reachPlace = cols.some((c) => c.key === "reach" && c.w === REACH_PLACE_W);
    ui.reachShort = cols.some((c) => c.key === "reach" && c.short);
    ui.openShort = cols.some((c) => c.key === "open" && c.short);
    ui.dateLeft = cols.some((c) => c.key === "date" && c.left);
    ui.count.deadlines = [
      searching ? visible.length + " match" : "",
      ui.funded && !WORTH.on() ? "regardless of fit" : "", // the two do not fit beside a name at 1280
      ui.firstYear ? "1st-years only (y)" : "",
      g.under.length && !searching && !alone ? fmtN(g.under.length) + " under the line" : "",
    ]
      .filter(Boolean)
      .join(" · ");
    const { table, tbody } = buildGrid("Opportunities", cols, sortState("deadlines"), null);
    // Grouped by when, never by a label on each row: the header says "Closing this week" once.
    const cmp = comparator("deadlines", null);
    const draw = (item) => mark(todoRow(item, cols, todoSec.get(item)), item);
    const goneOpen = starPastShown();
    const section = (items, foot) =>
      STARRED.section({ items, ncols: cols.length, draw, foot, alone });
    // the passed ones fold into the section's last line, so it never opens on a dead star
    const foot = gone.length ? starFoldRow(gone.length, cols.length, goneOpen) : null;
    const top = section(stars, foot);
    if (!stars.length && foot) top[0].querySelector(".grp-n").remove(); // nothing open: no count
    if (foot && goneOpen) {
      foot.classList.remove("starred-last");
      top.push(...section(gone, null).slice(1)); // its rows, without a second heading
    }
    tbody.append(...top);
    if (!alone)
      for (const [k, name] of OPP_GROUPS) {
        const folded = folds[k] || [];
        const isOpen = folded.length > 0 && open(k);
        const rows = listed.filter((item) => dateGroup(item) === k).concat(isOpen ? folded : []);
        // "not for me" rows sink to the bottom of their date group, under every sort
        const last = ui.funded && !ui.sort.deadlines ? (i) => Number(onlySmallPrize(i)) : () => 0;
        rows.sort((x, y) => Number(isGrey(x)) - Number(isGrey(y)) || last(x) - last(y) || cmp(x, y));
        if (rows.length)
          tbody.appendChild(
            window.AtlrDS.groupHeader(name, fmtN(rows.length), cols.length, "grp-" + k),
          );
        for (const item of rows) tbody.appendChild(draw(item));
        if (folded.length && any && !searching && !ui.funded)
          tbody.appendChild(
            foldLine(k, "fold-dl", isOpen, OPP_FOLDS[k](folded.length, rows.length && !isOpen ? " more" : ""), cols.length),
          );
      }
    if (!alone) tbody.append(...WORTH.rows(g, { ncols: cols.length, draw, order: cmp }));
    if (g.nd.length && !alone) {
      tbody.appendChild(notDoingFold("deadlines", g.nd.length, cols.length));
      if (notDoingShown("deadlines"))
        for (const item of g.nd) tbody.appendChild(mark(todoRow(item, cols, "nd"), item));
    }
    if (!visible.length && !g.nd.length && !g.under.length && !g.tools.length && !alone)
      tbody.appendChild(
        fullRow(
          "empty",
          cols.length,
          searching
            ? "No program matches “" + $("search").value.trim() + "”."
            : ui.funded
              ? "Nothing funded found yet: a program shows here when its page says it pays for travel, a stipend, housing or credits."
              : "Nothing to do yet, and no programs in the list.",
        ),
      );
    const nodes = [table];
    const d = statusData.data;
    const dl = d && d.state === "ok" && isObj(d.deadlines) ? d.deadlines : null;
    if (
      dl &&
      (dl.recommendation || dl.aside || list(statusData.unmatched).length)
    ) {
      const box = el("div", "dl-rec");
      if (dl.recommendation)
        box.appendChild(richText(el("p", "rec"), dl.recommendation));
      if (dl.aside) box.appendChild(richText(el("p", "aside"), dl.aside));
      if (statusData.unmatched.length)
        box.appendChild(
          el(
            "p",
            "aside",
            "Checked but not in this run's list: " +
              statusData.unmatched.join(", ") +
              ".",
          ),
        );
      nodes.push(box);
    }
    // a redraw while the cursor is on the page (the kits arriving) keeps it there, as renderApps
    const had = panel("deadlines").contains(document.activeElement);
    panel("deadlines").replaceChildren(...nodes);
    if (ui.tab === "deadlines") restore(focus || had);
  }

  // c on a To do row: done or back to do.
  function toggleDone() {
    const cur = current();
    if (!cur || ui.tab !== "deadlines") return;
    const id = rowItemId(cur.row);
    const item = findItem(id);
    const sec = item ? todoSec.get(item) : "";
    if (sec !== "todo" && sec !== "done") {
      say(
        sec === "app"
          ? "Applications move by stage: s moves this one on."
          : "c marks a starred row done; x stars this one first.",
      );
      return;
    }
    pushUndo("done");
    store.edit(id, (r) => {
      r.done = !r.done;
      r.done_at = new Date().toISOString();
    });
    const before = navRows().indexOf(cur.row);
    ui.nav.deadlines.rowKey = null;
    ui.nav.deadlines.rowIndex = before;
    rerenderLists();
    restore(true);
    say(store.rec(id).done ? "Done." : "Back to do.");
  }

  // The tab's number: To do rows not done, applications not yet submitted, follow-ups due.
  function openCount() {
    let n = 0;
    const people = faculty.concat(
      manualItems().filter((m) => m.kind === "person"),
    );
    for (const item of programs.concat(
      manualItems().filter((m) => m.kind !== "person"),
      people,
    )) {
      const s = sectionOf(item);
      if (s === "todo") n++;
      else if (
        s === "app" &&
        !["applied", "interview", "decision"].includes(appStage(item))
      )
        n++;
      else if (s === "out" && followDue(clean(item.id))) n++;
    }
    return n;
  }

  // f: the real form of the application under the cursor, in a background tab.
  function openForm() {
    const cur = current();
    if (!cur || ui.tab !== "deadlines") return;
    const item = findItem(rowItemId(cur.row));
    if (!item) return;
    const url = todoSec.get(item) === "app" ? formUrl(item, kitFor(item)) : "";
    const p = url ? safeUrl(url) : null;
    if (!p) return say("f opens an application's form; this row has none.");
    const a = el("a");
    a.href = p.href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    openInBackground(a);
  }

  // ---- application kits (GET /api/kit, served mode only) ---------------------------------

  const kits = new Map(); // kit name -> { state: "loading" | "ok" | "error", data, error }

  function kitFor(item) {
    const k = kits.get(kitName(item));
    return k && k.state === "ok" ? k.data : null;
  }

  function fetchKit(name) {
    if (kits.has(name)) return;
    kits.set(name, { state: "loading" });
    getJson(API_KIT + "?name=" + encodeURIComponent(name))
      .then(
      (d) => kits.set(name, { state: "ok", data: isObj(d) ? d : {} }),
        (e) =>
          kits.set(name, { state: "error", error: String(e.message || e) }),
      )
      .then(() => {
      // the row's "form" link may now be the kit's own form link
      if (ui.tab === "deadlines") renderDeadlines(false);
        else if (ui.panel && detailItem && kitName(detailItem) === name)
          renderDetail();
    });
  }

  function kitBlock(item) {
    const name = kitName(item);
    const box = el("div");
    if (!name) {
      box.appendChild(
        el("p", "d-p dim", "No kit for this one yet, so no questions to show."),
      );
      return [sec("Questions", box)];
    }
    if (!ANSWERS) {
      box.appendChild(
        el(
          "p",
          "d-p dim",
          "The questions are in local/applications/" +
            name +
            "; open the page with atlr serve to see them here.",
        ),
      );
      return [sec("Questions", box)];
    }
    fetchKit(name);
    const k = kits.get(name);
    if (k.state !== "ok") {
      box.appendChild(
        el(
          "p",
          "d-p dim",
          k.state === "loading"
            ? "Reading " + name + "…"
            : "Could not read " + name + " (" + k.error + ").",
        ),
      );
      return [sec("Questions", box)];
    }
    const kit = k.data;
    const out = [];
    const read = readQuestions(item).length > 0; // the form's own questions win over the kit's (D139)
    const qs = read ? [] : list(kit.questions).filter(isObj);
    const qbox = el("div", "kit-q");
    for (const q of qs) {
      const kind = q.kind === "head" || q.kind === "note" ? q.kind : "item";
      const p = el(
        "p",
        "kit-" +
          kind +
          " kit-l" +
          Math.min(3, Math.max(0, Number(q.level) || 0)),
      );
      p.appendChild(el("span", null, clean(q.text || "")));
      if (q.limit) p.appendChild(el("span", "kit-limit", clean(q.limit)));
      qbox.appendChild(p);
    }
    if (!qs.length)
      qbox.appendChild(el("p", "d-p dim", "The kit lists no questions."));
    out.push(read ? questionsBlock({ key: clean(item.id), item, kit: null }) : sec("Questions · from " + name, qbox));
    const policy = list(kit.policy).map(clean).filter(Boolean);
    if (policy.length)
      out.push(
        sec("AI-use policy", lines(policy.map((t) => el("p", "d-p", t)))),
      );
    const over = list(kit.overlaps).filter(isObj);
    if (over.length) {
      const ul = el("ul", "d-list");
      for (const o of over) {
        const li = el("li");
        li.appendChild(
          dotted([el("b", null, clean(o.theme || "")), el("span", "dim", clean(o.where || ""))]),
        );
        ul.appendChild(li);
      }
      out.push(sec("Overlaps with your other applications", ul));
    }
    const need = list(kit.needed).filter(isObj);
    if (need.length) {
      const ul = el("ul", "d-list kit-need");
      for (const n of need)
        ul.appendChild(
          el(
            "li",
            n.done === true ? "kit-done" : null,
            clean(n.text || "") + (n.done === true ? " (done)" : ""),
          ),
        );
      out.push(sec("Still needed", ul));
    }
    return out;
  }

  const NO_DRAFTS =
    "You write every answer yourself. This page shows the questions, limits and overlaps; it never drafts one.";

  const DUE_SHIFTS = [
    ["3", "in 3 days"],
    ["7", "in 1 week"],
    ["14", "in 2 weeks"],
    ["30", "in a month"],
  ];

  // A target date for a To do row without a real deadline (a starred professor, say), or the one you
  // set before it had one. `said`: the facts above say which day it is.
  function dueControl(id, said) {
    const due = store.rec(id).due;
    const box = el("div");
    if (!said)
      box.appendChild(
        el(
          "p",
          "d-p" + (due ? "" : " dim"),
          due
            ? "by " + fmt(parseDay(due))
            : grantDate(findItem(id)) != null
              ? "none · it stands under its grant's day"
              : "none · undated rows sit at the bottom",
        ),
      );
    box.appendChild(
      stageWordsRow(DUE_SHIFTS.concat(due ? [["", "clear"]] : []), null, { act: "due", target: id }),
    );
    return box;
  }

  function setDue(id, value) {
    pushUndo("target date");
    store.edit(id, (r) => {
      r.due = value ? dayIso(addDays(today, Number(value))) : "";
    });
    const due = store.rec(id).due;
    say(
      due ? "Target date " + fmt(parseDay(due)) + "." : "Target date cleared.",
    );
    rerenderLists();
    restore(false);
  }

  // What the panel adds on the To do page, above the item's usual details.
  function todoDetail(item) {
    const id = clean(item.id);
    const s = todoSec.get(item);
    const out = [];
    // a pick ("rec") has no block of its own: its lens is in the program's "Why it's here" (P5)
    if (s === "todo" || s === "done") {
      const r = store.rec(id);
      out.push(
        sec(
          "To do",
          el(
            "p",
            "d-p" + (r.done ? " dim" : ""),
            r.done
              ? "done" +
                  (r.done_at ? " " + fmt(localDay(r.done_at)) : "") +
                  " · c brings it back"
              : "to do · c marks it done",
          ),
        ),
      );
      const has = dateValue(item) != null;
      if (!has || r.due) out.push(sec("Target date", dueControl(id, has)));
    } else if (s === "app")
      out.push(
        ...kitBlock(item),
        el("p", "d-note no-drafts", NO_DRAFTS),
      );
    else if (s === "out") {
      const r = store.rec(id);
      const box = el("div");
      if (followDue(id)) {
        box.appendChild(el("p", "d-p", "a follow-up is due"));
      }
      out.push(sec("Outreach", box));
      // what they work on, their papers and their email are in the person's own blocks below
      // (v9: no fact twice in one panel)
    }
    return out.filter(Boolean);
  }

  // ---- what's new ------------------------------------------------------------------------

  function newItems() {
    const mine = manualItems().filter((m) => {
      const added = new Date(m.added);
      return !generatedAt || isNaN(generatedAt) || added > generatedAt;
    });
    const fresh = items.filter((i) => i.new === true);
    return mine.concat(fresh);
  }

  const NEW_COLS = [
    PEOPLE_COLS[0],
    { key: "otype", label: "kind", w: 160, pri: 0 },
    { key: "title", label: "name", w: 300, pri: 0 },
    Object.assign({}, RELEVANCE_COL, { pri: 1.5, val: null }),
    { key: "nwhy", label: "about", w: 0, min: 260, pri: 0 },
  ];

  // A record titled as a lab ("Kite Dynamics Group") is a lab, not a person (D182). A person's own
  // name never ends in one of these words.
  const LAB_TITLE = /\b(?:labs?|laborator(?:y|ies)|groups?|cent(?:er|re)|studio|institute|collective|collaborative|team)\b/i;
  const isLabTitle = (item) => !item.manual && LAB_TITLE.test(clean(item.title));

  // What the pipeline says matched, or "" when nothing did: a miss is never shown (D180).
  const matchedWords = (item) => {
    const why = clean(item.why_match || "");
    return /^(?:no match|mostly outside)/i.test(why) ? "" : why.replace(/^matches your interests:?\s*/i, "");
  };

  // The first sentence of a program's description, whole.
  function aboutLine(item) {
    const t = clean(item.description || "").trim();
    const m = /^.{20,}?[.!?](?=\s+[A-Z(])/.exec(t);
    return m ? m[0] : t;
  }

  function newAbout(item) {
    if (item.manual) return "added by you";
    if (isFacultyItem(item)) return profileLine(item) || ratingLine(item);
    return aboutLine(item) || matchedWords(item);
  }

  // The name column holds the names whole as far as the page has room: a third of it at most.
  function newCols(rows) {
    const px = pxMeter();
    let w = 300;
    for (const i of rows) w = Math.max(w, px(isFacultyItem(i) ? clean(i.title) : displayTitle(i)) + 20);
    const cap = Math.max(300, Math.round(tableWidth() * 0.36));
    return NEW_COLS.map((c) => (c.key === "title" ? Object.assign({}, c, { w: Math.min(cap, Math.ceil(w)) }) : c));
  }

  const dayFound = (item) => (item.manual ? localDay(item.added) : parseDay(item.first_seen));

  function renderNew(focus) {
    const w = words();
    const pool = newItems()
      // most relevant first (equal relevance keeps the data's order)
      .map((item, n) => ({
        item,
        n,
        k: (relevance(item) || { sort: -1 }).sort,
      }))
      .sort((a, b) => b.k - a.k || a.n - b.n)
      .map((x) => x.item);
    const strict = floatFocus(
      contextOrder(
        pool.filter((i) => searchPass(i)),
        "new",
      ),
      "new",
    );
    const near = activeMeaning() ? [] : nearMisses(pool, strict);
    // a search that matches nothing lists the closest items instead of an empty table
    let rows = strict.length || !near.length ? strict : near.slice(0, SUGGEST_MAX);
    const foc = focusLenses();
    const hits = foc.length ? rows.filter(inFocus).length : 0;
    // D177: the day a row was found is said once, over the rows of that day (newest first), and
    // not at all when it is the same for every row: the count names it then.
    const dayKey = (i) => (dayFound(i) ? dayStart(dayFound(i)).getTime() : 0);
    const days = new Set(rows.map(dayKey));
    const byDay = days.size > 1 && !foc.length && !w.length;
    if (byDay) rows = rows.slice().sort((a, b) => dayKey(b) - dayKey(a));
    const cols = fitColumns(newCols(rows), tableWidth());
    ui.cols.new = cols.map((c) => c.key).join(",");
    ui.fit.new = fitSig(cols);
    const { table, tbody } = buildGrid("What's new", cols, null, null);
    if (!strict.length && w.length)
      tbody.appendChild(
        fullRow(
          "empty",
          cols.length,
          "Nothing new matches “" +
            $("search").value.trim() +
            "” in every word." +
            (near.length
              ? " The closest are below · esc clears the search."
              : " esc clears the search."),
        ),
      );
    const learned = w.length ? null : LEARNED.newRow(cols.length);
    if (learned) tbody.appendChild(learned);
    let divided = false;
    let day = null;
    for (const item of rows) {
      const id = clean(item.id);
      if (foc.length && !divided && !inFocus(item)) {
        divided = true;
        tbody.appendChild(focusDivider(cols.length, hits, rows.length - hits));
      }
      if (byDay && dayKey(item) !== day) {
        day = dayKey(item);
        tbody.appendChild(
          window.AtlrDS.groupHeader(
            day ? "Found " + fmt(new Date(day)) : "No date",
            rows.filter((i) => dayKey(i) === day).length,
            cols.length,
          ),
        );
      }
      const tr = navRow(
        "new:" + id,
        "nrow" +
          (isGrey(item) ? " is-grey" : "") +
          (foc.length && inFocus(item) ? " is-focus" : ""),
      );
      tr.dataset.parent = id;
      const cells = {
        star: () => starCell(id),
        relevance: () => relevanceCell(item, false),
        otype: () =>
          item.manual
            ? textCell("otype", "otype", "yours")
            : isFacultyItem(item)
              ? textCell("otype", "otype", isLabTitle(item) ? "lab" : "person")
              : kindCell(item),
        title: () => {
          const t = stop(
            cell(
              "title",
              isFacultyItem(item) ? item.title : displayTitle(item),
            ),
            "title",
            "jump",
          );
          t.dataset.target = id;
          return t;
        },
        nwhy: () => textCell("nwhy", "nwhy", newAbout(item)),
      };
      for (const c of cols) tr.appendChild(cells[c.key]());
      tbody.appendChild(tr);
    }
    if (!rows.length)
      tbody.appendChild(
        fullRow("empty", cols.length, "Nothing new since the last refresh."),
      );
    $("count-new").textContent = String(newItems().length);
    const gen =
      generatedAt && !isNaN(generatedAt) ? fmt(generatedAt) : "unknown";
    ui.count.new =
      (foc.length ? hits + " in " + focusNames() + " of " : "") +
      rows.length +
      " new in the refresh of " +
      gen +
      ", plus entries you added since";
    mountGrid(panel("new"), table, tbody, Array.from(tbody.children));
    if (ui.tab === "new") restore(focus);
  }

  // ---- coverage --------------------------------------------------------------------------

  const STATUS_ORDER = { failed: 0, empty: 1, skipped: 2, ok: 3 };

  function issueCount() {
    return (
      coverage.filter((c) => c.status === "failed").length +
      failed.length +
      warnings.length
    );
  }

  // DESIGN 50: one set of words for the failures on Status, Coverage and Settings. Coverage's
  // band said "0 failed" (units only) above "Failed sources (12)", Status "12 sources failed"
  // and Settings "41 issues": now the failed units and sources, then the warnings, everywhere.
  function issueWords() {
    const bad = coverage.filter((c) => c.status === "failed").length + failed.length;
    const parts = [bad + " failed"];
    if (warnings.length) parts.push(plural(warnings.length, "warning", "warnings"));
    return parts.join(" · ");
  }

  const COVERAGE_COLS = [
    { key: "unit", label: "list", w: 420, pri: 0 },
    { key: "people", label: "found", w: 72, pri: 0 },
    { key: "note", label: "note", w: 0, min: 260, pri: 0 },
  ];

  // The groups, what needs a look first. A list's status is its group, so no row repeats it.
  const COVERAGE_GROUPS = [
    ["failed", "Failed"],
    ["empty", "Read, found nothing"],
    ["skipped", "Skipped"],
    ["ok", "Read"],
  ];

  // A line of words in Coverage (a failed source, a warning), with its link when it has one. The
  // words are the stop, so the cursor fills them and never the row (D075).
  function coverageLine(key, text, url) {
    const tr = navRow(key, "crow wrap");
    const td = cell("full");
    td.colSpan = COVERAGE_COLS.length;
    td.appendChild(coverageName(text, url));
    tr.appendChild(td);
    return tr;
  }

  function coverageName(text, url) {
    const parsed = safeUrl(url);
    if (!parsed) return stop(el("span", null, atlrWords(text)), "unit", "none");
    const a = el("a", "cell-link", atlrWords(text));
    a.href = parsed.href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return stop(a, "unit", "link");
  }

  function renderCoverage(focus) {
    // a list's name whole, up to 460px; a longer one takes a second line
    const px = pxMeter();
    let w = 240;
    for (const c of coverage) w = Math.max(w, px(clean(c.unit)) + 20);
    const cols = COVERAGE_COLS.map((c) => (c.key === "unit" ? Object.assign({}, c, { w: Math.min(460, Math.ceil(w)) }) : c));
    const { table, tbody } = buildGrid("Coverage", cols, null, null);
    const group = (name, n) =>
      tbody.appendChild(window.AtlrDS.groupHeader(name, n, cols.length));
    const lines = (name, key, values, text, url) => {
      if (!values.length) return;
      group(name, values.length);
      values.forEach((v, n) => tbody.appendChild(coverageLine(key + ":" + n, text(v), url && url(v))));
    };
    const same = (v) => v;
    for (const [status, name] of COVERAGE_GROUPS) {
      const rows = coverage
        .filter((c) => (own(STATUS_ORDER, c.status) ? c.status : "ok") === status)
        .sort((a, b) => clean(a.unit).localeCompare(clean(b.unit)));
      const sources = status === "failed" ? failed : [];
      if (rows.length + sources.length) group(name, rows.length + sources.length);
      for (const c of rows) {
        const tr = navRow("unit:" + clean(c.unit) + "|" + clean(c.url), "crow wrap");
        const unit = cell("unit");
        unit.appendChild(coverageName(c.unit, c.url));
        tr.appendChild(unit);
        const found = Number(c.people) || 0;
        tr.appendChild(stop(cell("people num", found ? fmtN(found) : ""), "people", "cov-open"));
        tr.appendChild(stop(cell("note dim", atlrWords(c.note)), "note", "cov-open"));
        tbody.appendChild(tr);
      }
      sources.forEach((v, n) => tbody.appendChild(coverageLine("failed:" + n, v)));
      if (status !== "failed") continue;
      lines("Warnings", "warning", warnings, same);
      lines("Waiting for you", "health", health, same);
      lines("Check by hand", "check", checks.filter(isObj), (v) => v.name, (v) => v.url);
    }
    if (!coverage.length)
      tbody.appendChild(fullRow("empty", cols.length, "No list was read in this run."));
    ui.count.coverage =
      (coverage.length ? plural(coverage.length, "list", "lists") + " read · " : "") + issueWords();
    mountGrid(panel("coverage"), table, tbody, Array.from(tbody.children));
    if (ui.tab === "coverage") restore(focus);
  }

  // ---- the detail panel ------------------------------------------------------------------

  function writeClipboard(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        return navigator.clipboard.writeText(text);
      } catch (e) {
        return Promise.reject(e);
      }
    }
    return Promise.reject(new Error("no clipboard"));
  }

  // The item the panel shows: its links carry their link-check marks (see linkStatus).
  let detailItem = null;

  function dLink(url, label) {
    const node = link(url, label);
    const a = node.querySelector("a");
    if (a) {
      a.tabIndex = 0;
      const st = linkStatus(detailItem, url);
      if (st) {
        a.classList.add("lk-" + st);
        node.appendChild(
          el(
            "span",
            "lk-note",
            " (" + LINK_MARKS[st].note.split(" (")[0] + ")",
          ),
        );
      }
    }
    return node;
  }

  function jumpButton(targetId, labelFn) {
    const target = findItem(clean(targetId));
    if (!target) return null;
    const b = el(
      "button",
      "jump" + (isStarred(target) ? " is-star" : ""),
      (isStarred(target) ? "x " : "") +
        (labelFn ? labelFn(target) : clean(target.title)),
    );
    b.type = "button";
    b.dataset.target = clean(target.id);
    return b;
  }

  function programLabel(p) {
    const d = parseDay(p.deadline);
    const real = d && p.deadline_kind !== "placeholder";
    return (real ? fmtShort(d) + " · " : "") + displayTitle(p);
  }

  function money(v) {
    if (typeof v === "number" && Number.isFinite(v))
      return "$" + Math.round(v).toLocaleString("en-US");
    return clean(v);
  }

  function lines(nodes) {
    const box = el("div", "d-lines");
    for (const n of nodes.filter(Boolean)) {
      const line = el("div", "d-line");
      line.appendChild(n);
      box.appendChild(line);
    }
    return box.childNodes.length ? box : null;
  }

  function quote(text, url, built) {
    // text the crawler assembled ("Listed under “Undergraduates”: Ailsa Leung", evidence_kind
    // "summary") is a summary of the page, not words found on it: no quotation marks; nor is
    // what AI research says (built "research"), nor a survey reader's line about a page (built
    // "reader", D030), which is shown as it is
    const p = el("p", "d-p quote" + (built ? " summary" : ""));
    const said = { research: "AI research says: ", reader: "" }[built] ?? "Summary: ";
    p.appendChild(el("span", null, built ? said + clean(text) : "“" + clean(text) + "”"));
    if (url) {
      p.appendChild(el("span", null, " "));
      p.appendChild(dLink(url, "source"));
    }
    return p;
  }

  function sec(label, node, cls) {
    if (node == null || node === "") return null;
    const s = el("section", "d-sec" + (cls ? " " + cls : ""));
    s.appendChild(el("h3", "d-h", label));
    s.appendChild(typeof node === "string" ? el("p", "d-p d-prose", node) : node);
    return s;
  }

  // A program's trail reads the stage its buttons light (the kit's too, its tick dating
  // "submitted") and names only the steps it took: a dated one or the current one, so a jump
  // from submitted to result never lists an interview that did not happen.
  function trackingText(id, kind) {
    const r = store.rec(id);
    const names = kind === "level" ? LEVELS : APPS;
    const words = kind === "level" ? OUT_WORDS : APP_WORDS;
    const item = kind === "app" ? findItem(id) : null;
    const cur = kind === "level" ? r.level : item ? liveStage(item) : r.app;
    const kitId = item ? kitIdOf(item) : "";
    const ticked = kitId && store.rec(kitId).done ? store.rec(kitId).done_at : "";
    const upto = names.indexOf(cur);
    const parts = [];
    names.forEach((n, i) => {
      const at = r.dates[n] || (kind === "app" && n === "applied" ? ticked : "");
      if (i <= upto && (kind === "level" || at || n === cur))
        parts.push((words[n] || n) + (at ? " " + fmt(localDay(at)) : ""));
    });
    if (r.star)
      parts.unshift(
        "starred" + (r.star_at ? " " + fmt(localDay(r.star_at)) : ""),
      );
    if (r.nfm)
      parts.push(
        "not doing" + (r.nfm_at ? " since " + fmt(localDay(r.nfm_at)) : ""),
      );
    return parts.length
      ? parts.join(" · ")
      : "nothing yet · x stars, s advances the " + (kind === "app" ? "stage" : "status");
  }

  // Your stage with a row, settable from the panel: a label, one word per stage with the current
  // one marked, and under them the dated steps you took. The one control for a program ("stage",
  // stageRow) and a person ("email"); each word is the one Settings names (DESIGN 40), never the
  // stored key. A person's blank stays last, where "none" clears it.
  function stageStrip(id, kind) {
    const dl = facts("d-stage");
    let row;
    if (kind === "app") {
      const item = findItem(id);
      row = stageRow(id, item ? liveStage(item) : store.rec(id).app, item ? clearedStage(item) : "");
    } else {
      const cur = store.rec(id).level || "";
      row = stageWordsRow(
        LEVELS.concat([""]).map((v) => [v, OUT_WORDS[v] || v || "none"]),
        cur,
        { act: "set-status", kind, target: id },
      );
    }
    const steps = trail(trackingText(id, kind).split(" · ").filter((t) => !MARK_STEP.test(t)));
    fact(dl, kind === "app" ? "stage" : "email", row, ...(steps ? [steps] : []));
    return dl;
  }

  // The dated steps of trackingText, small and dim under the control they came from: your marks'
  // under the actions, a stage's under the strip. None with a date: no line.
  const MARK_STEP = /^(starred|not doing)\b/;
  function trail(steps) {
    const dated = steps.filter((t) => /\d/.test(t));
    if (!dated.length) return null;
    const p = el("p", "d-trail dim");
    p.appendChild(dotted(dated));
    return p;
  }

  const marksTrail = (id, kind) =>
    trail(trackingText(id, kind || "level").split(" · ").filter((t) => MARK_STEP.test(t)));

  // A row of words of which one is on (.act.stage.on): the stages, the follow-up choices.
  function stageWordsRow(options, cur, data) {
    const row = el("div", "status-ctl");
    for (const [v, words] of options) {
      const on = v === cur;
      const b = el("button", "act stage" + (on ? " on" : ""), words);
      b.type = "button";
      Object.assign(b.dataset, data, { value: v });
      b.setAttribute("aria-pressed", on ? "true" : "false");
      row.appendChild(b);
    }
    return row;
  }

  const FOLLOW_SHIFTS = [
    ["3", "in 3 days"],
    ["7", "in 1 week"],
    ["14", "in 2 weeks"],
    ["30", "in a month"],
  ];

  // The follow-up, settable from the panel: a date from today, back to the default, or off;
  // the default itself (days after emailing, for everyone) is a menu.
  function followControl(id) {
    const f = followInfo(id);
    if (!f) return null;
    const box = el("div");
    box.appendChild(el("p", "d-p")).appendChild(dotted(followText(f).split(" · ")));
    const row = el("p", "d-p status-ctl");
    const button = (label, value, on, title) => {
      const b = el("button", "act stage" + (on ? " on" : ""), label);
      b.type = "button";
      b.dataset.act = "follow";
      b.dataset.value = value;
      b.dataset.target = id;
      b.setAttribute("aria-pressed", on ? "true" : "false");
      if (title) b.setAttribute("aria-label", label + ", " + title);
      row.appendChild(b);
    };
    for (const [v, label] of FOLLOW_SHIFTS)
      button(label, v, false, fmtShort(addDays(today, Number(v))));
    button("default", "default", !f.own, "Back to the default for everyone");
    button(
      "off",
      "off",
      f.own && f.off,
      "No follow-up reminder for this person",
    );
    box.appendChild(row);
    const def = el(
      "button",
      "linkish follow-default",
      "default: " +
        (prefs.followDays
          ? prefs.followDays + " days after emailing"
          : "never") +
        " ▾",
    );
    def.type = "button";
    def.dataset.act = "follow-default";
    def.setAttribute("aria-haspopup", "listbox");
    def.title =
      "When to remind you after emailing, for everyone without their own date";
    const p = el("p", "d-note");
    p.appendChild(def);
    box.appendChild(p);
    return box;
  }

  function pickFollow(id, value) {
    if (value === "off") setFollow(id, "off", "follow-up off");
    else if (value === "default") setFollow(id, "", "follow-up date");
    else setFollow(id, dayIso(addDays(today, Number(value))), "follow-up date");
    say(followSay(id));
    rerenderLists();
    restore(false);
  }

  function openFollowDefaultMenu(btn) {
    openMenu(
      btn,
      FOLLOW_CHOICES.map((n) => [
        String(n),
        n ? n + " days after emailing" : "never (no follow-up reminders)",
        null,
      ]),
      String(prefs.followDays),
      (v) => {
        const n = Number(v);
        if (n === prefs.followDays) return;
        pushUndo("follow-up default");
        prefs.followDays = n;
        savePrefs();
        rerenderLists();
        restore(false);
        say(
          n
            ? "Follow up " +
                n +
                " days after emailing (people with their own date keep it)."
            : "No default follow-up reminders.",
        );
      },
    );
  }

  function noteBlock(id) {
    const note = store.rec(id).note;
    if (!note) return el("p", "d-p dim", "none · n writes one");
    const p = el("p", "d-p note-full");
    p.textContent = cleanNote(note);
    return p;
  }

  // The prestige breakdown (extras.prestige_parts: [component, contribution, value]): the total,
  // then each part that counted, then the parts with no data in one quiet line. Prestige only
  // breaks ties between equal fits (DESIGN.md 7), and the block says so.
  function prestigeBlock(item) {
    const total = prestigeOf(item);
    const x = extrasOf(item) || {};
    const parts = list(x.prestige_parts).filter(
      (p) => Array.isArray(p) && p.length >= 3 && typeof p[1] === "number",
    );
    if (total == null && !parts.length) return null;
    const box = el("div");
    const counted = parts.filter((p) => p[1] > 0 && clean(p[2]) !== "no data");
    // a 0 made only of missing data is not a score: say what is missing instead
    if (total != null && (total > 0 || counted.length))
      box.appendChild(
        el("p", "d-p", total.toFixed(2) + " of 1 · only breaks ties between equal fits"),
      );
    if (counted.length) {
      const ul = el("ul", "d-list prestige-parts");
      for (const p of counted)
        ul.appendChild(el("li")).appendChild(
          dotted([clean(p[0]), clean(p[2]), "+" + p[1].toFixed(2)]),
        );
      box.appendChild(ul);
    }
    const none = parts.filter((p) => !counted.includes(p)).map((p) => clean(p[0]));
    if (none.length)
      box.appendChild(
        el(
          "p",
          "d-p dim",
          (counted.length ? "no data or nothing found: " : "nothing found yet for ") +
            none.join(", ") +
            (counted.length || total ? "" : " · prestige only breaks ties"),
        ),
      );
    return box;
  }

  // v9, one order for every details panel (DESIGN.md 14): who it is → why it fits → your status
  // and actions → key facts → evidence and quotes → related rows and links → how sure we are.
  // The Relevance block and a page's own blocks (To do, Email list) are put in after the
  // subtitle by renderDetail.
  function personDetail(item, body) {
    const id = clean(item.id);
    const p = profileOf(item) || {};
    const x = extrasOf(item) || {};
    const lens = currentLens();
    const add = (n) => n && body.appendChild(n);
    // 1. who: their title, their lab, their units, and a status word when they are not core
    const role = clean(x.title);
    const mark = facultyMark(item);
    // a unit the title already names ("… of Computer Science") is not said again
    const units = list(item.departments)
      .map(clean)
      .filter((d) => d && d !== mark && !role.toLowerCase().includes(d.toLowerCase()));
    const at = [labWords(item)].concat(units, [
      mark,
      isInactive(item) ? INACTIVE_WORD + " (no recent research found)" : "",
      leaveOf(item),
    ]);
    // on Research the lab is a line of its own, with their part in it (labpanel.js, person)
    const more54 = LABPANEL.person(item, RESEARCH_KIT);
    if (more54.who.length && list(item.labs).length) at.shift();
    const also = list(item.joint).map(clean).filter((o) => o && !units.includes(o));
    if (also.length) at.push("also " + also.join(", "));
    const sub = subLine(at) || (role ? el("p", "d-sub") : null);
    if (sub && role) sub.prepend(el("span", "d-role", role));
    add(sub);
    more54.who.forEach(add);
    add(departureLine(item));
    // 2. what you can do, in one block: links, star, your status, not doing (the audit: the
    // actions and links came last, three screens down)
    add(actsBlock(item, personLinks(item), "level"));
    add(sameBlock(item));
    add(sec("Follow-up", followControl(id)));
    // 3. why they fit, and a lens's hits
    add(personFit(item));
    add(meaningDetail(item));
    if (lens) add(lensBlock(item, lens));
    // 4. undergrads
    add(undergradBlock(item, p));
    add(more54.join);
    // 5. what they work on; an artist's works, shows and courses follow it
    const stub = stubProfile(p);
    const line = research(item);
    const nothing = !p.summary && line === "—";
    // a line taken from the rating's reason stands in "Why they fit" already: said once
    const inWhy = !p.summary && !nothing && !ownLine(item) && line === workLine((evOf(item) || {}).why);
    const does = [];
    if (nothing && !more54.does) does.push(el("p", "d-p dim", LABPANEL.UNCOLLECTED));
    else if (!inWhy && !more54.does) {
      const work = clean(p.summary || line);
      const para = el("p", "d-p d-prose");
      para.append(activeMeaning() ? markTerms(work, meaningTerms().map((t) => t.term)) : work);
      does.push(para);
    }
    does.push(...more54.work);
    const node = does.length > 1 ? el("div") : does[0];
    if (does.length > 1) node.append(...does);
    add(sec("What they work on", node));
    // whose words these are; an artist's own entry is from their pages
    const from = more54.does || nothing || inWhy
      ? ""
      : p.summary
        ? "Summary written by AI from their own pages."
        : ratingLine(item)
          ? RATING_LINE_NOTE + "."
          : stub
            ? "From recent paper titles (not profiled yet)."
            : "";
    if (from) add(el("p", "d-note", from));
    if (p.needs_review)
      add(el("p", "d-note", "AI research says they may have left UChicago (not confirmed); check before emailing."));
    // their topics belong to what they work on: one labelled line under it, not a heading of its own
    const tags = areasOf(item);
    if (tags.length) {
      const dl = facts();
      fact(dl, "topics", tags.join(", "));
      add(does.length ? dl : sec("What they work on", dl));
    }
    more54.art.forEach(add);
    add(worksBlock(item, x));
    add(grantsBlock(x));
    add(
      sec(
        "Upcoming talks",
        lines(list(x.talks).map((t) => jumpButton(t, programLabel))),
      ),
    );
    add(sec("Your note", noteBlock(id)));
    if (crawlOf(item) && crawlOf(item).lab_check === "pi_lab")
      add(sec("Lab link", el("p", "d-p dim", "Probably their PI's lab (not verified).")));
    const crawl = crawlOf(item);
    if (crawl && crawl.flags && crawl.flags.length) {
      const fl = el("ul", "d-list");
      for (const f of crawl.flags) fl.appendChild(el("li", null, "⚠ " + clean(f)));
      add(sec("Check the lab link", fl));
    }
    // 6. the rest, folded behind one "More" (Enter on it opens it; it stays open for the next
    // person until you close it)
    const more = [];
    const put = (n) => n && more.push(n);
    if (item.why_match) put(sec("Why listed", el("p", "d-p dim", item.why_match)));
    put(sec("Prestige", prestigeBlock(item)));
    if (p.strict_rule_quote)
      put(sec("Strict rule", quote(p.strict_rule_quote, p.strict_rule_url)));
    if (p.own_words) put(sec("In their words", quote(p.own_words, p.own_words_url)));
    const awards = list(x.awards).filter(isObj);
    if (awards.length) {
      const box = el("div");
      for (const a of awards) box.appendChild(quote(a.text, a.url));
      put(sec("Awards", box));
    }
    put(
      sec(
        "Ways to fund a summer",
        lines(fundingRoutes(item, x).map((t) => jumpButton(clean(t.id), programLabel))),
      ),
    );
    put(sec("Similar professors", lines(list(x.similar).map((t) => jumpButton(t)))));
    put(sec("Collaborators", lines(list(x.collaborators).map((t) => jumpButton(t)))));
    // how sure we are: a stub's placeholder date is not a check
    const checked = !stub && p.checked ? parseDay(p.checked) : null;
    if (checked) put(sec("Profile checked", el("p", "d-p dim", fmt(checked))));
    if (more.length) {
      const box = el("details", "d-more");
      box.open = ui.detailMore;
      // P3: "▸ More" is its own span, so the cursor fills those words, not the wrapped line
      const sum = el("summary", "d-more-h");
      sum.append(el("span", "d-more-t", "More"), " · " + more.map((n) => n.firstChild.textContent).join(", "));
      box.appendChild(sum);
      for (const n of more) box.appendChild(n);
      box.addEventListener("toggle", () => {
        ui.detailMore = box.open;
      });
      add(box);
    }
    add(marksLine(item));
  }

  // A departure claim (moved or elsewhere) is shown with its source: a link in the note, else
  // extras.departure_source, else "(no source)".
  function departureLine(item) {
    const fs = item.faculty_status;
    const note = clean(item.status_note || item.faculty_note || "").trim();
    if (!note || (fs !== "moved" && fs !== "elsewhere")) return null;
    const line = el("p", "d-p dim departure");
    const url = (/https?:\/\/\S+/.exec(note) || [])[0];
    line.appendChild(el("span", null, note.replace(url || "\u0000", "").trim() + " "));
    // only a link in the note or a source given for the departure: their own profile page is
    // not a source for leaving
    const x = extrasOf(item);
    const src = url || (x && clean(x.departure_source || "")) || "";
    if (src) line.appendChild(link(src, "source ↗"));
    else line.appendChild(el("span", "dim", "(no source)"));
    return line;
  }

  // The panel's second line: short facts, parted by dots that never hang at a line's end.
  function subLine(parts) {
    const shown = parts.filter(Boolean);
    if (!shown.length) return null;
    const p = el("p", "d-sub");
    p.appendChild(dotted(shown));
    return p;
  }

  // A sentence inside a value: the sans the list's explanation uses (.d-prose).
  function prose(text) {
    return text ? el("span", "d-prose", text) : null;
  }

  // Why they fit, in one block: the reason as prose, then the short facts as a label column and a
  // value column, so each is found by its label instead of read out of a paragraph.
  function personFit(item) {
    const box = el("div");
    const f = fitOf(item);
    const rating = evOf(item);
    const mine = shownFit(item);
    const rated = Boolean(mine && mine.mine);
    const dl = facts();
    const why = rating ? clean(rating.why || "") : "";
    if (why && (f != null || isThin(item))) box.appendChild(el("p", "d-p why", whyFits(item, why)));
    if (rated) {
      const said = clean(store.rec(clean(item.id)).mine_why || "");
      fact(dl, "your fit", dotted([mine.n + " of 5 · " + FIT_WORDS[mine.n], prose(said)]));
    }
    if (f != null) fact(dl, rated ? "AI's fit" : "fit", f + " of 5 · " + FIT_WORDS[f]);
    else if (isThin(item)) fact(dl, "fit", "? · not enough public info to rate");
    const role = aiRoleOf(item);
    if (role) {
      const ev = clean((rating || item).ai_evidence || "");
      fact(dl, "AI role", dotted([AI_ROLES[role], prose(ev)]));
    }
    // the directory's field, its name written out, over the rating's own coarse ones
    const f54 = (id) => list(data && data.fields).find((f) => f.id === id);
    const main = f54(item.field_main);
    const others = list(item.field_others).map((id) => clean((f54(id) || {}).short || "")).filter(Boolean);
    const fields = main ? [clean(main.name)] : fieldsOf(item);
    if (fields.length)
      fact(dl, "field", dotted([fields.join(", "), main && others.length ? "also " + others.join(", ") : ""]));
    const lf = item.lab_fit;
    const lfText = isObj(lf) ? clean(lf.why || lf.text || "") : clean(lf || "");
    if (lfText && lfText !== why) fact(dl, "lab fit", prose(whyFits(item, lfText)));
    // only while the table has no room for its signal column, so it is never on screen twice
    const sig = signalOf(item);
    if (sig && !(ui.cols[ui.tab] || "").split(",").includes("signal")) fact(dl, "signal", sig.text);
    if (dl.childNodes.length) box.appendChild(dl);
    if (rated)
      box.appendChild(
        el(
          "p",
          "d-note",
          "r changes it; Delete in the box clears it. Your corrections teach the next rating run.",
        ),
      );
    return box.childNodes.length ? sec("Why they fit", box) : null;
  }

  // A person's links: the lab, their page, other pages, then the address (the short links share a
  // line and the long one takes its own). ``labUrl``: in the panel of their lab, which has its own
  // link first, so theirs is left out.
  function personLinks(item, labUrl) {
    const ls = [];
    const lab = labLink(item);
    if (lab && labUrl === undefined) {
      const c = crawlOf(item);
      // a lab on the user's list with no site of its own: the link is another page of theirs
      const elsewhere = labContacts(item).lab_name_status === LAB_BY_HAND && !leadsLab(item);
      const named =
        (elsewhere ? "" : labName(item)) ||
        (c && sameLink(c.lab_url, lab) ? crawlLabName(item) : "") ||
        (labUnverified(item) ? labOnlyNamed(item) : "");
      ls.push(dLink(lab, (named ? labShort(named) : "Lab site") + " ↗"));
      if (labUnverified(item)) ls.push(el("span", "lk-note", "lab link unverified"));
    }
    if (item.contact_url) ls.push(dLink(item.contact_url, "Faculty page ↗"));
    // the pages it was read from, each once and told apart by its site or its path (D179)
    const have = new Set([item.contact_url, lab, labUrl].filter(Boolean).map(pageKey));
    ls.push(...pageLinks(list(item.source_urls).filter((u) => !have.has(pageKey(u)))));
    const email = emailOf(item);
    if (email) ls.push(addressNode(email, emailResearched(item)));
    if (email && emailResearched(item)) ls.push(el("span", "lk-note", RESEARCH_LEGEND));
    return ls;
  }

  // What you can do with a row, the same block for a person and a program (DESIGN 51): its links,
  // your marks (each with its key first, as in the footer), then the one stage strip. Applications
  // gives its own stage, which moves the kit with it.
  function actsBlock(item, links, kind) {
    const id = clean(item.id);
    const box = el("section", "d-sec d-acts");
    box.setAttribute("aria-label", "Links and actions");
    if (links.length) {
      const row = el("div", "d-p d-links");
      for (const n of links) {
        // "↗" never wraps alone onto the next line; an address may still break
        const a = n.querySelector && n.querySelector("a");
        if (a && / ↗$/.test(a.textContent) && a.textContent.length <= 32) a.classList.add("nb");
        row.appendChild(el("div", "d-line")).appendChild(n);
      }
      box.appendChild(row);
    }
    const keys = el("p", "d-p d-keys");
    const act = (key, words, on, name) => {
      const b = keyAct(key, words, on);
      b.dataset.act = name;
      b.dataset.target = id;
      keys.appendChild(b);
    };
    act("x", isStarred(item) ? "starred" : "star", isStarred(item), "star");
    // P17: copy the program for Google Docs (not an entry you added), beside the star
    if (kind === "app" && !item.manual) act("C", "copy for Docs", null, "docs-copy");
    act("d", "not doing", isGrey(item), "not-doing");
    box.appendChild(keys);
    const marked = marksTrail(id, kind);
    if (marked) box.appendChild(marked);
    box.appendChild(stageStrip(id, kind));
    return box;
  }

  function lensBlock(item, lens) {
    const hits = lensHits(item, lens);
    const box = el("div");
    box.appendChild(
      el(
        "p",
        "d-p",
        "Hits " + hits.length + " of " + lensTerms(lens).length + " " + lens.name + " terms.",
      ),
    );
    const ul = el("ul", "d-list hits");
    for (const h of hits)
      ul.appendChild(
        el("li", null, "✓ " + h.term + " — " + h.where.map((w) => SMART.LABELS[w]).join(", ")),
      );
    if (hits.length) box.appendChild(ul);
    const miss = lensTerms(lens)
      .map((t) => t.term)
      .filter((t) => !hits.some((h) => h.term === t));
    if (miss.length)
      box.appendChild(
        el(
          "p",
          "d-p dim",
          "Not hit: " +
            miss.slice(0, 12).join(", ") +
            (miss.length > 12 ? " and " + (miss.length - 12) + " more" : ""),
        ),
      );
    return sec("Matches · " + lens.name, box);
  }

  function undergradBlock(item, p) {
    const ug = ugInfo(item);
    const crawl = crawlOf(item);
    const ugBox = el("div");
    // DESIGN 56: only pages that were read can be silent; every other case says "not read yet" and why
    const none = !crawl
      ? "not read yet: " +
        (labLink(item) ? "nobody has looked for it on their lab's pages" : "no lab site of theirs is known")
      : crawl.status === "dead"
        ? "not read yet: the lab link does not open"
        : crawl.signal === "unread"
          ? "not read yet: the lab site could not be read" +
            (list(crawl.flags).length ? " (see the check below)" : "")
          : "none found after reading " + crawl.pages + " lab page" + (crawl.pages === 1 ? "" : "s");
    // the record of the lab they lead may have been read where their own row was not
    const lab = !ug.kind && !(crawl && crawl.signal === "none found") && LABPANEL.person(item, RESEARCH_KIT).under;
    if (lab) return sec("Undergrads", lab);
    ugBox.appendChild(
      ug.kind === "welcomes"
        ? el("p", "d-p good", "✓ welcomes undergraduates")
        : ug.kind === "has"
          ? el(
              "p",
              "d-p good",
              "✓ has undergraduates" +
                (ug.n ? " (" + ug.n + " listed)" : ug.alumni ? " (alumni listed)" : ""),
            )
          : ug.kind === "past"
            ? el("p", "d-p dim", "had undergraduates before (alumni or older news), nothing current found")
          : ug.kind === "no"
            ? el("p", "d-p neg", "✕ says it does not take undergraduates")
            : el("p", "d-p dim", none),
    );
    if (ug.kind && ug.quote) ugBox.appendChild(quote(ug.quote, ug.url, ug.summary));
    else if (p.undergrad_quote)
      ugBox.appendChild(quote(p.undergrad_quote, p.undergrad_quote_url));
    if (p.quote_year)
      ugBox.appendChild(el("p", "d-p dim", "quote from " + clean(String(p.quote_year))));
    if (ug.researched)
      ugBox.appendChild(
        el("p", "d-note", "From lab-site research, not yet confirmed by reading the lab site."),
      );
    if (crawl && crawl.members != null)
      ugBox.appendChild(el("p", "d-p dim", crawl.members + " current members listed on the lab site"));
    return sec("Undergrads", ugBox);
  }

  const FMT_MONTH = new Intl.DateTimeFormat("en-US", { month: "short", year: "numeric" });
  const monthOf = (iso) => {
    const d = parseDay(clean(iso || ""));
    return d ? FMT_MONTH.format(d) : "";
  };

  // Recent papers, each with its month when the data has it (extras.recent_works_dated), and
  // the month of the last paper (extras.last_work_date).
  function worksBlock(item, x) {
    // the record's own dated work first (Research), else the papers of the older data
    const own54 = list(item.recent).map((r) => ({ title: r.what, date: r.date, url: r.url }));
    const dated = own54.concat(own54.length ? [] : list(x.recent_works_dated)).filter((w) => isObj(w) && clean(w.title));
    const ul = el("ul", "d-list");
    if (dated.length)
      for (const w of dated.slice(0, 5)) {
        const m = monthOf(w.date);
        const li = el("li", null, m ? "" : clean(w.title));
        if (m) li.appendChild(tailed(clean(w.title), m));
        if (w.url) li.append(" ", dLink(w.url, "source"));
        ul.appendChild(li);
      }
    else for (const wk of list(item.recent_works).slice(0, 5)) ul.appendChild(el("li", null, wk));
    const last = monthOf(x.last_work_date);
    const n = Number.isInteger(x.works_24mo) ? x.works_24mo : null;
    const facts = [
      last ? "last paper " + last : "",
      n != null ? plural(n, "paper", "papers") + " in the last 2 years" : "",
      item.research_active === false ? "quiet: nothing in 3 years" : "",
    ].filter(Boolean);
    if (!ul.childNodes.length && !facts.length) return null;
    const box = el("div");
    if (facts.length) box.appendChild(el("p", "d-p dim", facts.join(" · ")));
    if (ul.childNodes.length) box.appendChild(ul);
    return sec(own54.length ? "Recent work" : "Recent papers", box);
  }

  function grantsBlock(x) {
    const grants = list(x.grants).filter(isObj);
    if (!grants.length) return null;
    const ul = el("ul", "d-list");
    for (const g of grants) {
      const li = el("li");
      const bits = [clean(g.title)];
      if (g.fiscal_year != null && g.fiscal_year !== "") bits.push("FY" + clean(String(g.fiscal_year)));
      if (g.amount != null && g.amount !== "") bits.push(money(g.amount));
      const end = parseDay(g.end);
      if (end) bits.push("ends " + fmt(end));
      const parts = bits.filter(Boolean);
      if (g.url) parts.push([parts.pop() || "", " ", dLink(g.url, g.source ? clean(g.source) : "grant")]);
      li.appendChild(dotted(parts));
      ul.appendChild(li);
    }
    return sec("Active grants", ul);
  }

  // Ways to fund a summer: only programs still open, with a date, that are UChicago's own or
  // match this person's field; the soonest three (the audit: the same out-of-state REUs padded
  // every panel).
  const ROUTE_NOISE = new Set(["research", "reu", "summer", "undergraduate"]);
  function fundingRoutes(item, x) {
    const mine = new Set(
      fieldsOf(item).concat(areasOf(item)).map((f) => clean(f).toLowerCase()),
    );
    const internal = (pr) =>
      [pr.url].concat(list(pr.source_urls)).some((u) => {
        const host = canonLink(u).split("/")[0];
        return /(^|\.)uchicago\.edu$/.test(host);
      }) || /uchicago|university of chicago/i.test(clean(pr.title));
    const matched = (pr) =>
      list(pr.fields).some((f) => {
        const w = clean(f).toLowerCase();
        return !ROUTE_NOISE.has(w) && mine.has(w);
      });
    return list(x.funding_routes)
      .map((t) => findItem(clean(t)))
      .filter((pr) => pr && !isPastItem(pr) && parseDay(pr.deadline) && (internal(pr) || matched(pr)))
      .sort((a, b) => parseDay(a.deadline) - parseDay(b.deadline))
      .slice(0, 3);
  }

  // What the pipeline knows about how sure this row is: never hidden, said in words.
  function marksLine(item) {
    const marks = [];
    if (isFacultyItem(item)) {
      // a rated person's row and panel say what they work on: "research unknown" was not true
      if (!profileOf(item) && research(item) === "—") marks.push("not profiled yet");
      if (item.in_directory === false) {
        // A person only NIH RePORTER lists is a funded PI, not an author found via OpenAlex.
        const via = list(item.sources).map(clean);
        const grants = via.includes("NIH RePORTER");
        if (grants)
          marks.push(
            "found via NIH RePORTER (NIH-funded PI; not on a directory read)",
          );
        if (via.some((s) => s !== "NIH RePORTER") || !grants)
          marks.push("found via publications");
      }
      if (isUnverified(item))
        marks.push("unverified (not in a UChicago faculty directory)");
      const copies = list(item.__copies);
      if (copies.length)
        marks.push(
          "also listed as " +
            plural(copies.length, "another record", "other records") +
            " (" +
            copies.map((c) => c.where).join("; ") +
            "), shown here as one person",
        );
      if (item.faculty_note && item.faculty_status !== "unverified")
        marks.push(clean(item.faculty_note));
    }
    if (item.stale) marks.push("stale (no longer listed)");
    // a program's Date block already names the saved copy
    if (item.source_snapshot && isFacultyItem(item)) marks.push(copyLabel(item));
    if (item.status && item.status !== "active") marks.push(clean(item.status));
    if (!marks.length) return null;
    const p = el("p", "d-p dim");
    p.appendChild(dotted(marks));
    return sec("Marks", p);
  }

  const MI_PER_KM = 0.621371;
  // P16: where it is and who pays, with the page's own words; unknowns are said in words.
  function reachDetail(item) {
    const r = reachOf(item);
    if (!r || r.listed) return null; // the fact line says it all
    const box = el("div", "reach-block");
    const mode = clean(r.mode || "");
    const hasSites = list(r.sites).length > 0;
    if (r.sites_all)
      box.appendChild(el("p", "d-p dim", "The program moves between its sites; the farthest counts."));
    if (r.format === "hybrid" && hasSites)
      box.appendChild(el("p", "d-p dim", "Hybrid: part can be done online."));
    if (r.format === "unknown" && hasSites)
      box.appendChild(el("p", "d-p dim", "Format not stated; counted as in person."));
    const trip = mode !== "remote" && mode !== "no trip" && !r.campus;
    if (trip) {
      box.appendChild(fundLine(r, "Travel", "travel"));
      box.appendChild(fundLine(r, "Housing", "housing"));
    }
    const lw = clean(r.length_word || "");
    if (lw && lw !== "–") {
      if (r.duration && !PLAIN_LENGTH.test(clean(r.duration)))
        box.appendChild(el("p", "d-p", "Length: " + clean(r.duration) + " (the page)"));
    }
    else if (typeof r.counted_days === "number")
      box.appendChild(
        el("p", "d-p", "Length: not stated. Counted as " + plural(r.counted_days, "day", "days") + "."),
      );
    if (r.url) {
      const page = dLink(r.url, readLabel(r.url)); // the label starts with the site: its name is said once
      page.querySelectorAll(".domain").forEach((n) => n.remove());
      const on = parseDay(r.read_on);
      const read = el("p", "d-p dim");
      read.appendChild(
        dotted([["Read: ", page], on ? fmtShort(on) : "", "quotes are the page's words"]),
      );
      box.appendChild(read);
    }
    return box.childNodes.length ? sec("Getting there", box) : null;
  }

  function readLabel(url) {
    const u = safeUrl(url);
    return u ? (u.hostname.replace(/^www\./, "") + u.pathname).replace(/\/$/, "") : clean(url);
  }

  const FUND_WORDS = { full: "paid", partial: "part-paid", no: "you pay" };
  function fundLine(r, label, key) {
    const value = clean(r[key] || "unknown");
    const quoteText = clean(r[key + "_quote"] || "");
    const said = clean(r[key + "_said"] || "");
    const what = label.toLowerCase();
    if (own(FUND_WORDS, value)) {
      const p = el("p", "d-p");
      p.appendChild(document.createTextNode(label + ": " + FUND_WORDS[value]));
      if (quoteText) p.appendChild(el("span", "quote", " “" + quoteText + "”"));
      else if (said) p.appendChild(el("span", "dim", " (the reading: " + said + ")"));
      return p;
    }
    if (r.read === "blocked")
      return el("p", "d-p dim", label + ": page not read (it blocks automated reading). Not denied, only unknown.");
    if (r[key + "_note"] === "unquoted")
      return el(
        "p",
        "d-p dim",
        label + ": the reading said funded but quoted nothing about " + what + "; treated as not stated.",
      );
    return el(
      "p",
      "d-p dim",
      label + ": the page doesn't say." + (key === "travel" ? " Counted as you pay." : ""),
    );
  }

  // The answers a row is opened for, one line each, as label and value. The label carries the
  // date's role ("apply by", "enter by", "happens"). The evidence stays in the sections below.
  function factsBlock(item) {
    const dl = facts();
    const info = dateInfo(item);
    if (item.deadline_kind === "placeholder")
      fact(dl, "when", el("span", "dim", "rolling or unlisted, no real deadline"));
    else if (!info.date)
      fact(
        dl,
        "when",
        isNextYear(item)
          ? dotted([NEXT_YEAR, el("span", "dim", "this year's round is closed")])
          : el("span", "dim", WHEN.NOT_ANNOUNCED),
      );
    else fact(dl, dateRole(item), dotted(dateParts(item, info.date)));
    const mine = info.date && item.deadline_kind !== "placeholder" ? yourDate(item) : null;
    if (mine) {
      const left = el("span");
      WHEN.paint(left, { at: mine, exact: false, settled: itemDue(item).settled }, null, { panel: true });
      fact(dl, "your day", dotted([fmtShort(mine), left]));
    }
    const r = reachOf(item);
    if (r)
      fact(
        dl,
        "where",
        clean(r.word) === "–"
          ? el("span", "dim", "not stated")
          : dotted(reachParts(r).concat(r.listed ? [el("span", "dim", "from the listing")] : [])),
      );
    const o = openOf(item);
    if (o) fact(dl, "open", el("span", o.score === 5 ? "good" : null, o.score + " of 5 · " + openAnswer(o)));
    return dl;
  }

  // P15: what the date is for. A deadline is "apply by" ("enter by" for a competition), the day
  // it takes place "happens"; without a reading, a talk "happens" and the rest are "due".
  function dateRole(item) {
    const k = kindOf(item);
    if (item.date_role === "happens" || (!k && item.type === "event")) return "happens";
    return !k ? "due" : k.verb === "compete" ? "enter by" : "apply by";
  }

  // The day, its year when it is not within the coming twelve months, and the hour with its zone
  // when the page states one: the list leaves the hour of a far date to this line (DESIGN 50).
  // DESIGN 53: an "anywhere on Earth" time is said in both clocks.
  function dateParts(item, date) {
    const at = dueInstant(item);
    const near = Math.abs(daysFrom(date)) < 330;
    const parts = [(near ? fmtShort : fmt)(date) + (at ? ", " + hmZone(at) : "")];
    const aoe = at && !dueFromKit(item) ? WHEN.aoeWords(item.assessment.deadline_at, now) : "";
    if (aoe) parts.push(el("span", "dim", aoe));
    const left = el("span");
    if (paintLeft(left, item, true).left) parts.push(left);
    if (item.date_role === "happens") parts.push(el("span", "dim", "register-by date not stated"));
    if (item.deadline_kind === "unconfirmed") parts.push(el("span", "dim", "not confirmed"));
    return parts;
  }

  // Every round of a program that has several: the day (with its hour when stated), its word, and
  // what is left of it.
  function roundsBlock(item) {
    const rounds = list(item.rounds).filter(isObj);
    if (rounds.length < 2) return null;
    const ul = el("ul", "d-list rounds");
    for (const r of rounds) {
      const due = WHEN.roundDue(r);
      const day = (Math.abs(daysFrom(due.at)) < 330 ? fmtShort : fmt)(due.at);
      const left = el("span");
      WHEN.paint(left, due, now, { panel: true });
      const li = el("li");
      li.appendChild(dotted([day + (due.exact ? ", " + hmZone(due.at) : ""), clean(r.word), left].filter(Boolean)));
      ul.appendChild(li);
    }
    return ul;
  }

  function reachParts(r) {
    const place = clean(r.place || "");
    const parts = clean(r.word).split(" · ");
    const far =
      typeof r.km === "number" && r.km > 0 && r.base
        ? fmtN(Math.round(r.km * MI_PER_KM)) + " mi from " + clean(r.base)
        : "";
    const named = place && place !== clean(r.mode || "") ? place : "";
    if (named || far) parts.push([named, far].filter(Boolean).join(", "));
    const others = list(r.sites).map(clean).filter((x) => x && x !== place);
    if (others.length) parts.push("or " + others.join(", "));
    return parts;
  }

  // "6 weeks" beside a first line that says "6 wk" is the same fact; a length with more to say
  // ("January 22-24, 2027") keeps its line.
  const PLAIN_LENGTH = /^(about )?\d+ (hour|day|week|month|year)s?$/i;

  function programDetail(item, body) {
    const id = clean(item.id);
    const add = (n) => n && body.appendChild(n);
    // 1. what it is: the verb first (P15), "apply · fellowship · 10 wk · summer 2027"
    const bits = [kindText(item)];
    const lw = lengthWord(item);
    if (lw && lw !== "–") bits.push(lw);
    if (item.term) bits.push(clean(item.term));
    if (item.paid === true) bits.push("paid");
    if (item.paid === false) bits.push("unpaid / credit");
    if (item.needs_login) bits.push("login needed");
    add(subLine(bits));
    add(factsBlock(item));
    // 2. what you can do, in one block (the person panel's order, DESIGN 15 and 37)
    add(actsBlock(item, programLinks(item), "app"));
    const days = seriesDates(item);
    if (days) add(sec(datesAhead(item).length + " dates", days));
    add(sec("rounds", roundsBlock(item)));
    add(WORTH.panel(item));
    // 3. why: the fit, then why it is here in one line, then a meaning search's hits
    const fit = relevanceDetail(item);
    if (fit) fit.classList.add("d-fit");
    add(fit);
    const why = whyHere(item);
    add(why);
    add(meaningDetail(item));
    add(reachDetail(item)); // P16: getting there, after why it is here
    add(sec("A grant for the trip", WORTH.grantPart(item))); // DESIGN 70: what could pay a part of it
    add(sec("Your note", noteBlock(id)));
    // on Applications the kit comes first, and the questions with it (appsDetail)
    if (ui.tab !== "applications") add(questionsBlock({ key: id, item, kit: null }, true));
    // 4. key facts
    const dateBox = el("div");
    // the exact hour, in your zone, and the page's own sentence with what was assumed (v19)
    const at = dueInstant(item);
    const asm = isObj(item.assessment) ? item.assessment : {};
    if (at && dueFromKit(item))
      dateBox.appendChild(el("p", "d-p dim", "The hour is your kit's (assumed)."));
    if (asm.deadline_text) dateBox.appendChild(quote(asm.deadline_text, null));
    if (asm.deadline_note)
      dateBox.appendChild(el("p", "d-p dim", cap(clean(asm.deadline_note)) + "."));
    if (item.source_snapshot)
      dateBox.appendChild(el("p", "d-p dim", cap(copyLabel(item)) + "."));
    const claims = list(item.deadline_claims).filter(isObj);
    if (claims.length > 1) {
      dateBox.appendChild(
        el(
          "p",
          "d-p claims-note",
          "Official sources disagree; the earliest date is shown as the safe one:",
        ),
      );
      const ul = el("ul", "d-list claims");
      for (const c of claims) {
        const day = parseDay(c.deadline);
        const li = el("li", "claim");
        li.appendChild(
          dotted([
            (day ? fmt(day) : clean(c.deadline)) + (c.kind === "real" ? "" : " (unconfirmed)"),
            clean(c.source),
            dLink(c.url, "source page"),
          ]),
        );
        if (c.quote)
          li.appendChild(el("span", "quote", " “" + clean(c.quote) + "”"));
        ul.appendChild(li);
      }
      dateBox.appendChild(ul);
    }
    // "When", not "Date": the lines say "Event date" and "Suggested date" (P5: no heading word
    // twice)
    if (dateBox.childNodes.length) add(sec("When", dateBox));
    const v = item.verified;
    if (v) {
      const box = el("div");
      if (v.note) box.appendChild(richText(el("p", "d-p"), v.note));
      const bits = [];
      if (v.mentor && v.mentor !== "unknown")
        bits.push(
          v.mentor === "yes" ? "needs a faculty mentor" : "no mentor needed",
        );
      if (item.listed)
        bits.push(
          "the list said " +
            (item.listed.deadline_kind === "placeholder" ||
            !parseDay(item.listed.deadline)
              ? "not posted"
              : fmt(parseDay(item.listed.deadline))),
        );
      if (bits.length)
        box.appendChild(el("p", "d-p dim", cap(bits.join(" · ")) + "."));
      add(sec("Checked by Claude", box));
    }
    const tags = whoTags(item);
    const who = el("div");
    if (tags.length) {
      const tp = el("p", "d-p");
      tp.appendChild(dotted(tags.map((t) => el("span", t.c, t.t))));
      who.appendChild(tp);
    }
    const r = list(item.restrictions);
    if (r.length) {
      const ul = el("ul", "d-list");
      for (const x of r) ul.appendChild(el("li", null, restrictionLabel(x)));
      who.appendChild(ul);
    }
    const rd = isObj(item.reading) ? item.reading : null;
    if (rd && list(rd.facts).length) {
      const ul = el("ul", "d-list claims");
      for (const f of list(rd.facts).filter(isObj)) {
        const li = el("li", "claim");
        li.appendChild(el("span", "claim-date", clean(f.tag) + ": "));
        li.appendChild(el("span", "quote", "“" + clean(f.quote) + "”"));
        if (f.by === "ai")
          li.appendChild(el("span", "dim", " (read by AI, quote checked)"));
        ul.appendChild(li);
      }
      who.appendChild(
        el(
          "p",
          "d-p dim",
          "From the program's own page, read " + clean(rd.checked) + ":",
        ),
      );
      who.appendChild(ul);
    }
    add(openDetail(item));
    add(perksDetail(item));
    add(
      sec(
        "Who can apply",
        who.childNodes.length
          ? who
          : el("p", "d-p dim", "No limits found on the program's page."),
      ),
    );
    // 5. evidence and quotes
    if (item.evidence_quote && quoteNamesProgram(item, item.evidence_quote))
      add(sec("Source text", quote(item.evidence_quote, null)));
    // 6. related rows and links
    const fans = routesTo.get(id) || [];
    if (fans.length) {
      const sorted = fans
        .slice()
        .sort(
          (a, b) =>
            Number(isStarred(b)) - Number(isStarred(a)) || byTitle(a, b),
        );
      const box = lines(sorted.slice(0, 12).map((f) => jumpButton(f.id)));
      if (fans.length > 12)
        box.appendChild(el("p", "d-note", "+ " + (fans.length - 12) + " more"));
      add(
        sec(
          "A funding route for " +
            fans.length +
            (fans.length === 1 ? " person (" : " people (") +
            starredRoutes(item).length +
            " starred)",
          box,
        ),
      );
    }
    // (the links are in the actions block at the top)
    // 7. how sure we are
    const seen = parseDay(item.first_seen);
    if (seen) add(sec("First seen", el("p", "d-p dim", fmt(seen))));
    add(marksLine(item));
  }

  // A program's links: its pages, and for one of your applications its form, first and said once
  // (the form is often the source page itself).
  function programLinks(item) {
    // the other dates of an event that repeats have their pages in the list of dates
    const others = datesAhead(item).slice(1).map((d) => d.url);
    const own = list(item.source_urls).filter((u) => !others.includes(u));
    const ls = pageLinks(own.length ? own : list(item.source_urls));
    const form =
      ui.tab === "applications"
        ? formUrl(item, kitOf(item))
        : ui.tab === "deadlines" && todoSec.get(item) === "app"
          ? formUrl(item, kitFor(item))
          : "";
    if (form && safeUrl(form)) {
      const at = ls.findIndex((n) => {
        const a = n.querySelector("a");
        return a && sameLink(a.href, form);
      });
      const node = at >= 0 ? ls.splice(at, 1)[0] : dLink(form, "form");
      node.querySelector("a").textContent = "Application form ↗";
      const dom = node.querySelector(".domain");
      if (dom) dom.textContent = " (" + safeUrl(form).hostname + ")";
      ls.unshift(node);
    }
    for (const n of ls) {
      const dom = n.querySelector(".domain");
      if (dom) dom.textContent = dom.textContent.replace("(www.", "(");
    }
    return ls;
  }

  // One page, however its address is written ("www.", a trailing slash).
  function pageKey(u) {
    const p = safeUrl(u);
    return p ? p.hostname.replace(/^www\./, "") + p.pathname.replace(/\/+$/, "") + p.search : clean(u);
  }

  // Addresses in as few words as tell them apart: the site, else the site and the last part of the
  // path, else the whole path.
  function pageNames(urls) {
    const keys = urls.map(pageKey);
    const site = (k) => k.split("/")[0];
    const last = (k) => (k.includes("/") ? site(k) + "/" + k.split("/").pop() : k);
    const alone = (k, f) => keys.filter((x) => f(x) === f(k)).length === 1;
    return keys.map((k) => (alone(k, site) ? site(k) : alone(k, last) ? last(k) : k));
  }

  // A program's pages, one link each. The same page listed twice ("www.", a trailing slash) is
  // one; pages that would read the same ("Source page ↗ (example.org)" three times, or a campus
  // page that shows no domain) say which page in the domain's place: the last part of the path
  // ("(core-course-project)", "(apply)"), the site for its front page, or the whole
  // path when the last parts are alike too. Short, so a line rarely wraps in the panel: the
  // words one site's last parts all begin with go ("summer-undergraduate-…"), each keeping one. Some
  // line names the site: with no front page among them, the first keeps its domain (P5 QA).
  function pageLinks(urls) {
    const where = (u) => {
      const p = safeUrl(u);
      if (!p || !/^https?:$/.test(p.protocol)) return null;
      let path = p.pathname.replace(/\/+$/, "");
      try {
        path = decodeURI(path);
      } catch (e) {
        // a malformed escape stays as it is
      }
      const host = p.hostname.replace(/^www\./, "");
      const last = path.split("/").pop();
      return {
        key: host + path + p.search,
        host,
        front: !last,
        last: last ? last + p.search : p.hostname,
      };
    };
    const seen = new Set();
    const pages = [];
    for (const u of urls) {
      const w = where(u);
      if (w && seen.has(w.key)) continue;
      if (w) seen.add(w.key);
      const node = dLink(u, sourceLabel(u) + " ↗");
      const a = node.querySelector("a");
      const dom = node.querySelector(".domain");
      // "www.example.org" and "example.org" read alike too
      const said = (a ? a.textContent : node.textContent) + (dom ? dom.textContent.replace("(www.", "(") : "");
      pages.push({ w, node, said });
    }
    const groups = new Map();
    for (const pg of pages)
      if (pg.w) groups.set(pg.said, (groups.get(pg.said) || []).concat([pg]));
    for (const group of groups.values()) {
      if (group.length < 2) continue;
      const lasts = group.map((pg) => pg.w.last);
      // pages of different sites are told apart by the site: "(stat.uchicago.edu)", not "(faculty)"
      const sites = new Set(group.map((pg) => pg.w.host)).size === group.length;
      const short = !sites && new Set(lasts).size === lasts.length;
      // the first keeps its domain when no line would name the site (a campus page shows none)
      const keep =
        short && group.every((pg) => !pg.w.front) && group[0].node.querySelector(".domain")
          ? group[0]
          : null;
      // the hyphenated words every slug shown for one site begins with, less one so each keeps a
      // word ("(deep-dive-guide)" beside "(deep-dive)" would leave "(dive)")
      const slugs = group.filter((pg) => !pg.w.front && pg !== keep);
      let cut = 0;
      const plain = slugs.every((pg) => !pg.w.last.includes("?")); // "show-award?AWD_ID=…" stays whole
      if (short && plain && slugs.length > 1 && new Set(slugs.map((pg) => pg.w.host)).size === 1) {
        const parts = slugs.map((pg) => pg.w.last.split("-"));
        const most = Math.min(...parts.map((x) => x.length)) - 1;
        while (cut < most && parts.every((x) => x[cut] === parts[0][cut])) cut++;
      }
      const names = pageNames(group.map((pg) => pg.w.key));
      for (const pg of group) {
        if (pg === keep) continue;
        let dom = pg.node.querySelector(".domain");
        if (!dom) {
          dom = el("span", "domain");
          const a = pg.node.querySelector("a");
          if (a) a.after(dom);
        }
        const last = pg.w.front ? pg.w.last : pg.w.last.split("-").slice(cut).join("-");
        dom.textContent = " (" + (short ? last : names[group.indexOf(pg)]) + ")";
      }
    }
    return pages.map((pg) => pg.node);
  }

  // Why a program is in the list, in one block (DESIGN 37; it was three: Why they fit, Why Claude
  // picked it, Why listed). Claude's pick gives its lens, the first part of rec_why; the rest of
  // rec_why repeats the subtitle ("funded"), Open to you ("first-year ...") and the date. Then the
  // reason: a talk's topics, else the interests it matched. Then what it is about (the field),
  // which "Fit" no longer heads on its own when there is no fit number.
  function whyHere(item) {
    const fields = fieldsOf(item).map((f) => f.toLowerCase());
    let lens = clean(item.rec_why || "").split(" · ")[0].replace(/`/g, "");
    let reason = "";
    const hits = item.type === "event" ? talkHits(item) : [];
    if (hits.length)
      reason =
        "A talk on " +
        Array.from(new Set(hits.map((h) => h.topic))).join(", ") +
        " (your " +
        Array.from(new Set(hits.map((h) => h.lens))).join(", ") +
        " smart filter)";
    else reason = matchedWords(item) ? clean(item.why_match) : ""; // D180: a miss is never shown
    // a lens the reason or the field already says ("quantum" · "... quantum"; "ML" · "machine
    // learning"; "AI safety" · Field: AI safety) would say it twice
    const matched = (/your interests: (.*)$/i.exec(reason) || ["", ""])[1]
      .split(", ")
      .map((w) => w.toLowerCase());
    const named = fields.concat(matched);
    // a field the matched interests all say already ("neuroscience" · Field: neuroscience) goes
    const context = fitContext(item, fields.every((f) => matched.includes(f)));
    const initials = (w) => w.split(/\s+/).map((x) => x[0]).join("");
    if (
      lens &&
      named.some(
        (w) => w === lens.toLowerCase() || (/^[A-Z]{2,}$/.test(lens) && initials(w) === lens.toLowerCase()),
      )
    )
      lens = "";
    if (lens && reason) reason = reason[0].toLowerCase() + reason.slice(1);
    const box = el("div");
    if (lens || reason) {
      const p = el("p", "d-p");
      if (lens) p.appendChild(el("span", null, cap(lens)));
      if (reason) p.appendChild(el("span", null, lens ? " · " + reason : cap(reason)));
      box.appendChild(p);
    }
    for (const n of context) box.appendChild(n);
    return box.childNodes.length ? sec("Why it's here", box, "d-why") : null;
  }

  // The heading says "Open to you", so its line answers it without saying "open" again (P5):
  // "4 of 5 · likely", "1 of 5 · no", "5 of 5 · yes". The table's open column keeps its words.
  const OPEN_ANSWERS = ["", "no", "long shot", "unclear", "likely", "yes"];
  function openAnswer(o) {
    const w = o.label || o.word;
    return /\bopen\b/i.test(w) ? OPEN_ANSWERS[o.score] : w;
  }

  // "Open to you": the 1-5 for a first-year with its label, the reason, the page's sentence and
  // how sure atlr is; citizenship is its own line (never folded into the score).
  function openDetail(item) {
    const o = openOf(item);
    if (!o) return null;
    const box = el("div");
    if (o.reason) box.appendChild(el("p", "d-p", cap(o.reason).replace(/\.$/, "") + "."));
    if (o.quote) box.appendChild(quote(o.quote, null));
    if (o.citizenship)
      box.appendChild(
        el("p", "d-p"),
      ).appendChild(
        dotted([
          "Citizenship: " + o.citizenship,
          o.citizenshipQuote ? el("span", "quote", "“" + o.citizenshipQuote + "”") : null,
        ]),
      );
    if (o.low)
      box.appendChild(
        el(
          "p",
          "d-p dim",
          "~ low confidence: " +
            (o.by === "catalogue"
              ? "from the catalogue entry, not the page"
              : o.quote
                ? "the quote could not be checked on the page"
                : "the page does not say whether first-years can apply"),
        ),
      );
    return box.childNodes.length ? sec("Open to you", box) : null;
  }

  // "Pays for": each perk with the page's own sentence (travel first).
  function perksDetail(item) {
    const ps = perksOf(item);
    if (!ps.length) return null;
    const ul = el("ul", "d-list claims");
    for (const p of ps) {
      const li = el("li", "claim");
      li.appendChild(el("span", "claim-date", p.word + ": "));
      if (p.quote) li.appendChild(el("span", "quote", "“" + p.quote + "”"));
      if (p.by === "ai") li.appendChild(el("span", "dim", " (read by AI, quote checked)"));
      if (p.by === "catalogue")
        li.appendChild(el("span", "dim", (p.quote ? " " : "") + "from the catalogue entry (no page reading says so yet)"));
      ul.appendChild(li);
    }
    return sec("Pays for", ul);
  }

  // A source quote is shown only when it names the program (a distinctive word of its title):
  // the audit found one course quoting another course's deadline.
  function quoteNamesProgram(item, q) {
    const said = matchTokens(q);
    const own = Array.from(matchTokens(item.title)).filter(
      (t) => t.length >= 4 && !MATCH_NOISE.has(t) && !/^\d+$/.test(t),
    );
    return !own.length || own.some((t) => said.has(t));
  }

  // An entry of yours, from the same parts as every panel (DESIGN 51, 54): what it is, its day,
  // its link and marks and stage, your note.
  function manualDetail(item, body) {
    const id = clean(item.id);
    const add = (n) => n && body.appendChild(n);
    add(subLine(["added by you " + fmt(localDay(item.added)), item.kind === "other" ? "to-do" : clean(item.kind)]));
    const due = isFacultyItem(item) ? null : parseDay(store.rec(id).due);
    if (due) {
      const dl = facts();
      const left = el("span");
      WHEN.paint(left, { at: endOfDay(due), exact: false, settled: Boolean(store.rec(id).done) }, null, { panel: true });
      fact(dl, "due", dotted([fmtShort(due), left]));
      add(dl);
    }
    const acts = actsBlock(item, item.url ? [dLink(item.url, item.url)] : [], isFacultyItem(item) ? "level" : "app");
    const keys = acts.querySelector(".d-keys");
    for (const [t, a] of [
      ["edit", "edit-manual"],
      ["delete", "delete-manual"],
    ]) {
      const b = el("button", "act key-act");
      b.type = "button";
      b.dataset.act = a;
      b.dataset.target = id;
      b.appendChild(el("span", "act-w", t));
      keys.appendChild(b);
    }
    add(acts);
    add(sec("Your note", noteBlock(id)));
  }

  // The one "Relevance" block: where the order comes from for this row. The rule-based tier
  // is shown as the input it is (a tie-break, or the guess for an unrated row).
  // The Relevance block of the details: the 1 to 5 fit with its one-sentence why, the AI's reading
  // of their role and field, and your own 1 to 5 rating if you gave one. The table shows none of
  // this text (only the number).
  function relevanceDetail(item) {
    const box = el("div");
    // a program's block is headed "Fit", so its lines don't say "fit" again (P5)
    const prog = !item.manual && !isFacultyItem(item);
    const f = fitOf(item);
    const rating = evOf(item);
    const mineFit = shownFit(item);
    if (mineFit && mineFit.mine) {
      const why = clean(store.rec(clean(item.id)).mine_why || "");
      box.appendChild(
        el(
          "p",
          "d-p",
          "Your rating: " +
            mineFit.n +
            " of 5, " +
            FIT_WORDS[mineFit.n] +
            (why ? " · " + why : ""),
        ),
      );
    }
    if (f != null) {
      box.appendChild(
        el(
          "p",
          "d-p",
          (mineFit && mineFit.mine ? (prog ? "AI's rating " : "AI's fit ") : prog ? "" : "Fit ") +
            f +
            " of 5 · " +
            FIT_WORDS[f],
        ),
      );
      if (rating && clean(rating.why))
        box.appendChild(el("p", "d-p why", tidyWhy(rating.why)));
    } else if (isThin(item)) {
      box.appendChild(
        el("p", "d-p", "? · not enough public info to rate " + (prog ? "it" : "the fit")),
      );
      if (clean(rating.why)) box.appendChild(el("p", "d-p why", tidyWhy(rating.why)));
    }
    // a program's field (and AI role) go in its "Why it's here": "Fit" heads only a number (P5)
    if (!prog) for (const n of fitContext(item)) box.appendChild(n);
    if (mineFit && mineFit.mine) {
      box.appendChild(
        el(
          "p",
          "d-note",
          "r changes it; Delete in the box clears it. Your corrections teach the next rating run.",
        ),
      );
    }
    // one heading, "Why they fit" (the audit: "Relevance" then "Relevance 5 of 5"); a program's
    // is "Fit", above its one "Why it's here" (P5)
    return box.childNodes.length ? sec(prog ? "Fit" : "Why they fit", box) : null;
  }

  // What the fit is about, not how much: the AI's role, the field and the lab's fit. A person's
  // "Why they fit" holds them; a program's "Why it's here" does (its "Fit" is only a number).
  function fitContext(item, noField) {
    const out = [];
    const rating = evOf(item);
    const role = aiRoleOf(item);
    if (role) {
      const ev = clean((rating || item).ai_evidence || "");
      out.push(el("p", "d-p", "AI: " + AI_ROLES[role] + (ev ? " · " + ev : "")));
    }
    const fields = fieldsOf(item);
    if (fields.length && !noField) out.push(el("p", "d-p", "Field: " + fields.join(", ")));
    const lf = item.lab_fit;
    const lfText = isObj(lf) ? clean(lf.why || lf.text || "") : clean(lf || "");
    if (lfText && !(rating && clean(rating.why) === lfText))
      out.push(el("p", "d-p", "Lab fit: " + tidyWhy(lfText)));
    return out;
  }

  // Your place in the details: the record, the control by what it is (its words may change under
  // you: "star", "starred") and how far the panel is scrolled. Null when you are not in them.
  const controlOf = (n) =>
    [n.tagName, n.dataset.act, n.dataset.value, n.dataset.target, n.dataset.address, n.getAttribute("href")].join("|");
  function placeInDetail() {
    if (!ui.panel || !inDetail()) return null;
    const stops = detailStops();
    const at = stops.indexOf(document.activeElement);
    const what = at < 0 ? "" : controlOf(stops[at]);
    return {
      record: detailFor,
      at,
      what,
      nth: stops.slice(0, Math.max(0, at)).filter((n) => controlOf(n) === what).length,
      top: $("detail").scrollTop,
    };
  }

  // Back to that place; false when the details show another record now, or are closed.
  function backInDetail(place) {
    if (!ui.panel || place.record !== detailFor) return false;
    const box = $("detail");
    const stops = detailStops();
    const again = stops.filter((n) => controlOf(n) === place.what)[place.nth];
    box.scrollTop = place.top;
    box.tabIndex = -1;
    (place.at < 0 ? box : again || stops[Math.min(place.at, stops.length - 1)] || box).focus({ preventScroll: true });
    return true;
  }

  // DESIGN 63 (D080): the place in the details a note, a rating or a menu was opened from. When its box
  // closes, restore() goes back there instead of to the list.
  let heldPlace = null;

  // A redraw of the panel while you are in it keeps you there, on the same control and, for
  // the same item, at the same place (a kit's load or the server's answer redrew it at the top,
  // throwing a PgDn reader back up: P5).
  function renderDetail() {
    const box = $("detail");
    if (!ui.panel) return;
    const keep = placeInDetail();
    // "More" stays as you left it for the next person
    const more = box.querySelector(".d-more");
    if (more) ui.detailMore = more.open;
    drawDetail();
    if (keep && !backInDetail(keep)) {
      box.tabIndex = -1;
      box.focus({ preventScroll: true });
    }
  }

  let detailFor = ""; // the record the details show, whichever of its rows the cursor is on

  function drawDetail() {
    const box = $("detail");
    const cur0 = current();
    detailFor = cur0 ? ui.tab + "|" + rowItemId(cur0.row) : "";
    const bar = el("div", "d-bar");
    const close = press("close");
    close.className = "d-close press";
    close.append(el("span", "act-k", "esc"), " ", el("span", "act-w", "closes"));
    bar.append(el("span", null, "details"), close);
    const body = el("div", "d-body");
    const cur = current();
    // DESIGN 51: the bar says what this is, not the word "details", and stays as you read on
    const show = () => {
      const h = body.querySelector(":scope > .d-title");
      if (h) {
        bar.classList.add("d-named");
        bar.replaceChildren(h, close);
      }
      box.replaceChildren(bar, body);
      box.scrollTop = 0;
    };
    if (cur && cur.row.dataset.lab) {
      detailItem = null;
      labDetail(cur.row.dataset.lab, body);
      return show();
    }
    const lab = cur && RESEARCH ? labRecord(rowItemId(cur.row)) : null;
    if (lab) {
      detailItem = null;
      LABPANEL.draw(lab, body, RESEARCH_KIT);
      return show();
    }
    const appE =
      cur && ui.tab === "applications" ? appsEntryOf(cur.row.dataset.key) : null;
    if (appE && !appE.item) {
      detailItem = null;
      kitOnlyDetail(appE, body);
      return show();
    }
    const item =
      cur && ui.tab !== "coverage" ? findItem(rowItemId(cur.row)) : null;
    detailItem = item;
    if (!item) {
      body.appendChild(
        el(
          "p",
          "d-p dim",
          ui.tab === "coverage"
            ? "Coverage rows have no details; Enter opens the unit's page."
            : cur && cur.row.dataset.key === "fold:unprofiled"
              ? "These people have not been profiled yet, so their research is unknown and no smart filter can match them. `atlr profile` backfills profiles. Enter lists them here."
              : "No row selected.",
        ),
      );
    } else {
      const h = el("h2", "d-title");
      h.appendChild(
        el(
          "span",
          "d-star" + (isStarred(item) ? " on" : ""),
          isStarred(item) && item.manual ? "x " : "", // the others say "x starred" below
        ),
      );
      h.appendChild(
        el("span", null, isFacultyItem(item) ? item.title : displayTitle(item)),
      );
      body.appendChild(h);
      if (item.manual) manualDetail(item, body);
      else if (isFacultyItem(item)) personDetail(item, body);
      else programDetail(item, body);
      // a person's and a program's panel place it themselves, after the actions
      const relBlock = item.manual ? relevanceDetail(item) : null;
      if (relBlock) {
        const sub = body.querySelector(":scope > .d-sub");
        body.insertBefore(relBlock, sub ? sub.nextSibling : h.nextSibling);
      }
      if (ui.tab === "email") {
        const talk = talkingNode(item);
        const sub = body.querySelector(":scope > .d-sub");
        if (talk) body.insertBefore(talk, sub ? sub.nextSibling : h.nextSibling);
        const swap = recordSwap(item);
        if (swap) body.insertBefore(swap, sub ? sub.nextSibling : h.nextSibling);
      }
      // The To do page's own blocks (the to-do, application or outreach state) follow the
      // Relevance block: why it fits, then your status (v9 order). A program's follow its
      // actions, fit and one "Why it's here" (P5), so a long kit never pushes those down.
      const own =
        isFacultyItem(item) || item.manual
          ? null
          : body.querySelector(":scope > .d-why") ||
            body.querySelector(":scope > .d-fit") ||
            body.querySelector(":scope > .d-acts");
      if (ui.tab === "deadlines") {
        const sub = body.querySelector(":scope > .d-sub");
        const at = own
          ? own.nextSibling
          : relBlock
            ? relBlock.nextSibling
            : sub
              ? sub.nextSibling
              : h.nextSibling;
        for (const n of todoDetail(item)) body.insertBefore(n, at);
      }
      if (appE) {
        // DESIGN 57: this page is for filling forms in, so the kit and the questions come before why
        const acts = body.querySelector(":scope > .d-acts");
        const at = acts ? acts.nextSibling : null;
        for (const n of appsDetail(appE)) body.insertBefore(n, at);
      }
    }
    show();
  }

  // ---- header ----------------------------------------------------------------------------

  function setToggle(btn, on, label) {
    btn.textContent = (on ? "[x] " : "[ ] ") + label;
    btn.setAttribute("aria-pressed", on ? "true" : "false");
  }

  function renderHeader() {
    const gen = data && data.generated_at ? parseDay(data.generated_at) : null;
    // v17: the foot's one quiet line ("updated Dec 20"); the year and the refresh are read out
    const made = dataMade();
    $("updated").textContent =
      "updated " + (made ? footTime(made) : gen ? fmtShort(gen) : "unknown");
    $("updated").setAttribute(
      "aria-label",
      "Data updated " + (gen ? fmt(gen) : "unknown"),
    );
    const n = issueCount();
    const issues = $("issues");
    issues.hidden = n === 0;
    issues.textContent = n + (n === 1 ? " issue" : " issues");
    renderKeys();
  }

  // The footer leads with "? all keys": when it is cut short at narrow widths, the way to every
  // key is still on screen.
  // The footer is a row of whole hints, each with a priority (0 = always). When the row is wider
  // than the window the least needed hints go, whole, until it fits: a hint is never cut mid-word.
  function todoHints() {
    if (td.open)
      return [
        ["↑↓ questions", 1],
        ["j k sections", 2],
        ["c copy it", 1],
        ["C copy kit", 1],
        ...(currentTodoEntry() && currentTodoEntry().url ? [["f open form", 2]] : []),
        ["d deadline text", 3],
        // submitted: done on Applications, not here
        ...(currentTodoEntry() && currentTodoEntry().sent ? [] : [["x done", 2]]),
        ["← Esc back", 2],
      ];
    return [
      ["↑↓ rows", 1],
      ["←→ regions", 2],
      [enterHint(), 1],
      ["x done", 1],
      ["n add", 2],
      ["d not doing", 2],
      ["f form", 2],
      ["c copy kit", 3],
      ["h hide done", 3],
      [MOD + "Z undo", 5],
    ];
  }

  function youHints() {
    return [
      ["↑↓ rows", 1],
      ["j k sections", 2],
      ["←→ regions", 2],
      ["⏎ edit or show", 2],
      ["n add", 3],
      ["d remove or dismiss", 3],
      ["a approve all", 4],
      ["c copy a story or piece", 4],
    ];
  }

  function statusHints() {
    return [
      ["↑↓ rows", 1],
      ["j k sections", 2],
      ["←→ regions", 2],
      ["⏎ act", 2],
      // P11 QA: only while old saved items are listed, the one place d does anything here
      ...(isOpen("orphans") && listedOrphans().length
        ? [["d forget an old saved item", 2]]
        : []),
      ["c copy the path or calendar link", 3], // P11: c with no path copies the calendar link
      [MOD + "C copy the row", 4],
    ];
  }

  // "1–5": the lowest and highest page number keys (Settings is "," and listed in the sheet)
  function pageKeyRange() {
    const ks = PAGES.filter((p) => /^[0-9]$/.test(p.key)).map((p) => Number(p.key));
    return Math.min(...ks) + "–" + Math.max(...ks);
  }

  function keyHints() {
    return pageOf(ui.tab).hints();
  }

  // While focus is in the details panel the footer gives the panel's own keys.
  const DETAIL_HINTS = () => [
    ["↑↓ ←→ move in the details", 1],
    ["⏎ use", 1],
    ["Esc closes", 1],
    ["j k next or previous row", 1],
    // only where the details have it: a kit with no listing has nothing to star (DESIGN 67)
    ...($("detail").querySelector('.act[data-act="star"]') ? [["x star", 2]] : []),
    ["d not doing", 2],
  ];
  const inDetail = () => {
    const a = document.activeElement;
    return Boolean(a && a !== document.body && a.closest && a.closest("#detail"));
  };

  // ---- a key that is named on the screen is also a place to click (DESIGN 65) -------------------
  //
  // data-press holds the key, as "x", "Meta+k" or "Escape". A click presses it where the cursor is, so a
  // key and its click are one thing. Esc does several things in turn, so its words say which they mean:
  // "clear" is its step for what a list is narrowed by, "close" the one that closes the details.
  const NAMED = { Esc: "Escape", "⏎": "Enter", Delete: "Delete" };
  const MOD_KEY = IS_MAC ? "Meta+" : "Control+";
  const press = (key, text) => {
    const b = el("span", "press", text);
    b.dataset.press = key;
    return b;
  };
  // "x star", "a AI · f field": each part a key does something for; "↑↓ rows" and "j k sections" are
  // ways to move, which the pointer has its own way for.
  function hintParts(text) {
    return text.split(" · ").flatMap((part, i) => {
      const m = /^(?:← )?(Esc|⏎|[a-zA-Z?/]) (?![a-z] )/.exec(part);
      const mod = part.startsWith(MOD) && /^\+?([A-Z]) /.exec(part.slice(MOD.length));
      const down = /^(?:⌥|Alt\+)↓ /.test(part);
      const key = m ? NAMED[m[1]] || m[1] : mod ? MOD_KEY + mod[1].toLowerCase() : down ? "Alt+ArrowDown" : "";
      return [i ? " · " : "", key ? press(key, part) : part];
    });
  }
  // The words that name Esc, in a line that is already drawn ("12 match · esc clears").
  const ESC_WORDS = /\besc (?:clears(?: the search)?|closes|close|cancels|shows everyone|goes (?:back )?to the (?:list|table))/gi;
  function pressable(root) {
    if (!root || !/\besc /i.test(root.textContent)) return;
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const texts = [];
    while (walk.nextNode()) if (!walk.currentNode.parentNode.closest("[data-press]")) texts.push(walk.currentNode);
    for (const t of texts) {
      const parts = [];
      let at = 0;
      for (const m of t.data.matchAll(ESC_WORDS)) {
        const narrows = /clears|everyone/i.test(m[0]) && !/chosen/.test(t.data);
        const b = press(narrows ? "clear" : "Escape", m[0]);
        b.classList.add("act-w");
        parts.push(t.data.slice(at, m.index), b);
        at = m.index + m[0].length;
      }
      if (parts.length) t.replaceWith(...parts, t.data.slice(at));
    }
  }
  function pressKey(spec) {
    if (spec === "clear") return void clearNext();
    if (spec === "close") return closeDetails();
    const parts = spec.split("+");
    const key = parts.pop();
    if (isHelpOpen() && key !== "Escape") toggleHelp(false);
    // a key acts on the row the cursor is on, also when the focus stands in the toolbar or the sidebar
    if (key !== "Escape" && !["list", "detail"].includes(regionOf(document.activeElement))) restore(true);
    const at = document.activeElement || document.body;
    if (key === "Enter" && regionOf(at) === "detail") return at.click();
    at.dispatchEvent(
      new KeyboardEvent("keydown", {
        key, bubbles: true, cancelable: true, shiftKey: /^[A-Z]$/.test(key),
        metaKey: parts.includes("Meta"), ctrlKey: parts.includes("Control"), altKey: parts.includes("Alt"),
      }),
    );
  }

  let shownHints = ""; // the entries that follow the cursor (select() redraws the footer when they change)
  const cursorHints = () => enterHint() + moveHint();

  function renderKeys() {
    shownHints = cursorHints();
    const box = $("keys");
    const page = comparing
      ? { hints: comparing.hints }
      : inDetail()
        ? { hints: DETAIL_HINTS }
        : pageOf(ui.tab);
    const hints = window.AtlrDS.hints(page, [
      ["? all keys", 0],
      [pageKeyRange() + " pages", 0],
      [MOD + "K jump", 1],
    ]).filter(([text]) => text);
    const draw = () =>
      box.replaceChildren(
        ...hints.map(([text], i) => {
          const hint = el("span", "key-hint", i ? " · " : "");
          hint.append(...hintParts(text));
          return hint;
        }),
      );
    draw();
    while (box.scrollWidth > box.clientWidth + 1) {
      const worst = Math.max(...hints.map((h) => h[1]));
      if (worst === 0) break;
      hints.splice(hints.map((h) => h[1]).lastIndexOf(worst), 1);
      draw();
    }
  }

  function hasPreviousRun() {
    return items.some((i) => i.new !== true);
  }

  // The example ("neuro imaging") is the search box's own placeholder now, so it shows the same way
  // on every page and at every width (it used to sit beside the box and vanish when the bar was
  // full). The longer explanation stays in the element the box is described by (screen readers).
  function syncSearchHint() {
    const ex = $("search-example");
    ex.hidden = $("search").value !== "";
    const mh = $("search-meaning-hint");
    mh.hidden = $("search").value.trim() === "" || serverMode !== true;
    mh.firstChild.textContent = MOD + "↵";
    const bar = $("toolbar");
    // the count on the toolbar line gives way to the hint (renderStrip moves it back down)
    const cnt = $("tb-count");
    const had = cnt.hidden;
    if (mh.parentNode !== $("search-wrap")) $("search-wrap").appendChild(mh);
    cnt.hidden = true;
    // D091, D092: never silently left out. When the toolbar has no room beside the box (People at
    // 1280 and 1440), the hint stands before the count at the end of the tab row.
    const full = !mh.hidden && bar.scrollWidth > bar.clientWidth + 1;
    cnt.hidden = had;
    if (full) cnt.before(mh);
  }

  function renderToolbar() {
    syncSearchHint();
    for (const p of PAGES)
      if (!p.countId) $("count-" + p.id).textContent = data ? p.count() : "";
    renderDue();
    // "New" means new since the previous run; on a first run everything is new, so the tab
    // only appears once there is a previous run to compare against.
    const page = pageOf(ui.tab);
    $("page-title").textContent = window.AtlrDS.title(page);
    renderSubtabs();
    // v19 QA: on To do and Applications the toolbar held only "⋯" (the tab row is the title):
    // the right-hand group moves to the tab row's end and the toolbar row folds to nothing (its
    // title stays for screen readers); everywhere else it is back at the toolbar's end.
    const slim = ui.tab === "todo" || ui.tab === "applications";
    // P6 (DESIGN.md 38): on every page with tabs the right-hand group (a notice, the count, ⋯)
    // ends the tab row, as it already did on To do: People's toolbar has no room for its count
    // at 1280, and a "not saved" note pushed ⋯ off the screen. Pages without tabs keep it at
    // the toolbar's end.
    const right = $("more").parentNode;
    const home = familyTabs(ui.tab).length > 1 ? $("subtabs") : $("toolbar");
    if (right.parentNode !== home) home.appendChild(right);
    $("toolbar").classList.toggle("slim", slim);
    const lists = Boolean(page.lists);
    $("sort").hidden = !lists;
    // Opportunities pins starred rows itself (v18), so "starred first" is only for people
    // ...and not on Starred, where every row is starred
    $("pin").hidden = RESEARCH || !lists || ui.tab === "deadlines" || ui.tab === "starred";
    $("labs").hidden = RESEARCH || ui.tab !== "people";
    renderSee();
    // talks are never funded (v19); with none in the data there is nothing to turn on
    $("talks").hidden = !page.talks || ui.funded || !anyTalk;
    $("ai-role").hidden = $("field").hidden = ui.tab !== "people";
    // below 1440px the filters take their short names, so the whole bar (and the ⋯) fits at 1280
    const tight = window.innerWidth < 1440;
    $("ai-role").textContent =
      (tight ? "AI: " : "AI involvement: ") +
      (() => {
        const f = AI_FILTERS.find((x) => x[0] === ui.ai);
        return tight && f[2] ? f[2] : f[1].replace(/ \(.*\)$/, "");
      })() +
      " ▾";
    $("field").textContent = "field: " + (RESEARCH ? fieldSaid() : ui.field || "any") + " ▾";
    if (RESEARCH) $("ai-role").textContent = $("ai-role").textContent.replace("involvement", "").replace(" :", ":").replace(": Any", ": any");
    $("tier").hidden = !lists || !FIT || !page.fit;
    $("tier").textContent =
      "fit: " + fitStepWords(ui.tier) + " ▾";
    $("worth").hidden = ui.tab !== "deadlines" || !WORTH.ready();
    $("worth").textContent = WORTH.word();
    $("help-worth").hidden = !WORTH.ready();
    setToggle($("talks"), ui.talks, "talks " + talks().length);
    if (lists) {
      renderSort();
      // v8c: the top bar has room for the whole words at every width now
      setToggle($("pin"), ui.pin, "starred first");
    }
    setToggle($("labs"), ui.labs, "labs first");
    renderStrip();
    renderUgLegend();
    syncSearchHint();
  }

  function renderSort() {
    $("sort").textContent = "sort: " + sortWords(sortKind(ui.tab)) + " ▾";
  }

  // ---- Research: what is listed and how it is grouped ------------------------------------------

  const onResearch = () => RESEARCH && (ui.tab === "people" || ui.tab === "starred");
  const seeKey = () => (ui.tab === "starred" ? "seeStarred" : "see");
  // DESIGN 65: how the list is laid out, as the toolbar and b say it; the menu keeps this order.
  // Without groups it is one list in the chosen order, "best fit first" while that is by fit.
  const GROUPINGS = ["field", "none", "org", "dept"];
  const GROUP_WORDS = { field: "by field", org: "by organization", dept: "by department" };
  const listWord = (by) => {
    const st = sortState("people");
    return GROUP_WORDS[by] || (st.key === "relevance" && st.dir > 0 ? "best fit first" : "no groups");
  };
  const groupKey = () => (ui.tab === "starred" ? "starred" : "all");
  const lastGrouping = {}; // of each tab, the grouping b goes back to
  const flipTo = () => (ui.rs.group[groupKey()] === "none" ? lastGrouping[groupKey()] || "field" : "none");

  // The list grouped another way. The cursor stays on its record: what then hides it opens.
  function setGrouping(by, fromTable) {
    const k = groupKey();
    if (by === ui.rs.group[k]) return;
    pushUndo("list");
    if (by === "none") lastGrouping[k] = ui.rs.group[k];
    ui.rs.group[k] = by;
    savePrefs();
    regroup(fromTable);
    saySr("List: " + listWord(by) + ".");
  }
  function regroup(fromTable) {
    const nav = ui.nav[ui.tab];
    const cur = current();
    const id = cur ? clean(rowItemId(cur.row)) : "";
    const stay = whereIAm();
    nav.rowKey = null;
    nav.rowIndex = 0;
    rerenderLists();
    for (let n = 0; n < 4 && findItem(id) && !stay() && RS.reveal(ui.tab, id); n++) drawList(ui.tab);
    nav.rowKey = stay() || nav.rowKey;
    if (fromTable) restore(true);
    else $("group").focus();
  }

  // "any", "AI", "Biology +1"
  function fieldSaid() {
    const f = ui.rs.fields.map((id) => data.fields.find((x) => x.id === id)).filter(Boolean);
    return !f.length ? "any" : f[0].short + (f.length > 1 ? " +" + (f.length - 1) : "");
  }

  // The words that choose what is listed, always in view after the tabs (D015, D038; starred.js),
  // and Research's group button. All, Starred and Email list have the same four words in the same
  // places (DESIGN 65): one that does not apply to a tab is quiet and leads to All. Opportunities
  // and Funded have the one word "starred", and share the choice.
  function renderSee() {
    const on = onResearch();
    const family = on || (RESEARCH && ui.tab === "email");
    $("see").hidden = !family && ui.tab !== "deadlines";
    $("group").hidden = !on;
    if (ui.tab === "deadlines")
      STARRED.seeRow($("see"), {
        choices: [["starred", "starred", todoView().stars.length]],
        current: ui.oppSee,
        onPick: () => toggleSeeStarred(false),
      });
    if (!family) return;
    const every = RS.counts("people");
    const here = on ? RS.counts(ui.tab) : { people: emailStarred().length };
    const applies = { people: SEE_WORDS, starred: ["labs", "people", "everything"], email: ["people"] }[ui.tab];
    const choices = SEE_WORDS.map((id) => {
      const is = applies.includes(id);
      const more = { quiet: is ? "" : "on All" };
      if (id !== "labs" && id !== "people") return [id, id, null, more]; // the Starred tab has its count
      more.room = every[id].toLocaleString("en-US").length;
      return [id, id, is ? here[id] : every[id], more];
    });
    STARRED.seeRow($("see"), {
      choices,
      current: on ? ui.rs[seeKey()] : "people",
      onPick: (id) => (applies.includes(id) ? on && setSee(id, true) : seeOnAll(id, true)),
    });
    if (!on) return;
    const by = listWord(ui.rs.group[groupKey()]);
    $("group").textContent = "list: " + by + " ▾";
    $("group").setAttribute("aria-label", "List: " + by + ". b: " + listWord(flipTo()));
    const other = listWord(flipTo());
    if ($("help-flip").textContent === other) return;
    $("help-flip").textContent = other;
    renderKeys(); // the footer names what b does
  }

  // Remembers the row under the cursor; called after a redraw it gives the key to stand on: the same
  // row, else the record's own row in the table, else "".
  function whereIAm() {
    const cur = current();
    const keys = cur ? [cur.row.dataset.key, rowItemId(cur.row)] : [];
    const tab = ui.tab;
    return () => keys.find((k) => rowFor(tab, k)) || "";
  }

  // List something else. The cursor stays on its record when that is still there.
  function setSee(see, kept) {
    const k = seeKey();
    const now = ui.rs[k];
    if (see === now) return;
    pushUndo("see " + see);
    if (see === "starred") ui.rsBack = now;
    ui.rs[k] = see;
    const nav = ui.nav[ui.tab];
    const stay = whereIAm();
    nav.rowKey = null;
    nav.rowIndex = 0;
    drawList(ui.tab);
    nav.rowKey = stay() || nav.rowKey;
    if (!stay()) $("views").scrollTop = 0;
    renderToolbar();
    restore(!kept);
    saySr("Listing " + see + ".");
  }

  const SEE_WORDS = ["labs", "people", "everything", "starred"];
  // A word that does not apply to this tab: All, listing that. `kept`: the word keeps the focus.
  function seeOnAll(see, kept) {
    pushUndo("see " + see);
    if (see === "starred" && ui.rs.see !== "starred") ui.rsBack = ui.rs.see;
    ui.rs.see = see;
    ui.nav.people.rowKey = null;
    ui.nav.people.rowIndex = 0;
    drawList("people");
    showTab("people", !kept);
    if (kept) $("see").querySelector("[data-see=" + see + "]").focus();
  }

  function openGroupMenu() {
    const k = groupKey();
    const by = ui.rs.group[k];
    const options = GROUPINGS.map((g) => ["group:" + g, listWord(g)]);
    // nothing is folded under "labs" or without groups, so there is nothing to choose
    const folds = k === "all" && ui.rs.see !== "labs" && by !== "none";
    if (folds)
      for (const n of window.AtlrResearchState.ROWS)
        options.push(["rows:" + n, n === "all" ? "all of each group" : n + " of each group", null, n === 3]);
    openMenu(
      $("group"),
      options,
      ["group:" + by, "rows:" + ui.rs.perGroup],
      (v) => {
        const [what, value] = v.split(":");
        if (what === "group") return setGrouping(value, false);
        pushUndo("group");
        ui.rs.perGroup = value === "all" ? "all" : Number(value);
        savePrefs();
        regroup(false);
      },
    );
  }

  // → ← and Enter on a heading or a fold, Enter on a lab. True when the key was used.
  function turnResearch(dir) {
    const cur = current();
    if (!cur) return false;
    const stopKey = cur.stop.dataset.key;
    const key = RS.turn(ui.tab, cur.row, cur.stop, dir);
    if (key == null) return false;
    if (!key) return true;
    ui.nav[ui.tab].rowKey = key;
    STARRED.keepPlace($("views"), key, () => {
      drawList(ui.tab);
      renderToolbar();
    });
    const row = rowFor(ui.tab, key);
    const st = row && stopsOf(row).find((x) => x.dataset.key === stopKey);
    if (st) select(row, st, true);
    else restore(true);
    if (row) showInside(row);
    return true;
  }

  // The people of a lab just opened come into view, as far as its own row can stay (DESIGN 63).
  function showInside(row) {
    let last = row;
    while (last.nextElementSibling && last.nextElementSibling.matches(".lab-child, .lab-empty"))
      last = last.nextElementSibling;
    if (last === row) return;
    const v = $("views").getBoundingClientRect();
    const below = last.getBoundingClientRect().bottom - v.bottom;
    const above = row.getBoundingClientRect().top - v.top - row.closest("table").tHead.offsetHeight;
    if (below > 0 && above > 0) $("views").scrollTop += Math.min(below, above);
    fitFoot(true);
  }

  // ← from the first cell of somebody in an opened lab goes up to the lab.
  function toLab() {
    const cur = current();
    if (!cur || !cur.row.classList.contains("lab-child") || stopsOf(cur.row)[0] !== cur.stop) return false;
    let row = cur.row;
    while (row && row.classList.contains("lab-child")) row = row.previousElementSibling;
    const st = row && stopsOf(row)[0];
    if (st) select(row, st, true);
    return Boolean(st);
  }

  // ⌥↓ ⌥↑: the next or previous heading, wherever you stand in a group.
  function moveHeading(dir) {
    const nodes = navRows();
    const at = current() ? nodes.indexOf(current().row) : -1;
    const isHead = (r) => r.classList.contains("grp");
    const next =
      dir > 0
        ? nodes.slice(at + 1).find(isHead)
        : nodes.slice(0, Math.max(0, at)).reverse().find(isHead);
    if (next) {
      select(next, stopsOf(next)[0], true);
      // to the top of the list, so what stands under the heading is in view, not only its name
      const v = $("views");
      const top = next.getBoundingClientRect().top - v.getBoundingClientRect().top;
      v.scrollTop += top - next.closest("table").tHead.offsetHeight;
      return fitFoot(true);
    }
    if (dir < 0 && nodes.length) moveRow(0, 0);
  }

  // A lab's mark is its own, and with it that of the leaders the same key marked (labmarks.js); a
  // person's is theirs.
  function markEdits(item, kind) {
    const id = clean(item.id);
    return isLab(item)
      ? window.AtlrLabMarks.toggle(item, LABS, kind, (x) => store.rec(x))
      : [[id, !store.rec(id)[kind]]];
  }
  function writeMarks(edits, kind) {
    const at = new Date().toISOString();
    for (const [id, on, when] of edits)
      store.edit(id, (r) => {
        r[kind] = on;
        r[kind + "_at"] = when || at; // the toggle time, either way
      });
  }

  // x on Research. The x and the Starred section are the feedback: no message (D082). The row
  // stays where it is and so does the cursor; a copy that goes hands it to the next one.
  function starResearch(cur) {
    const item = findItem(rowItemId(cur.row));
    if (!item) return sayBrief(noRecordSaid(cur.row, "x or d"));
    pushUndo("star");
    writeMarks(markEdits(item, "star"), "star");
    redrawStarred(cur.row.dataset.key, true);
    const on = isLab(item)
      ? window.AtlrLabMarks.marked(item, "star", (x) => store.rec(x))
      : isStarred(item);
    saySr((on ? "Starred " : "Unstarred ") + clean(item.title) + ".");
  }

  function notDoingRecord(item) {
    pushUndo("not doing");
    const edits = markEdits(item, "nfm");
    writeMarks(edits, "nfm");
    notDoingSaid(edits[0][1], clean(item.title));
  }

  // d on Research: a lab goes with its leaders.
  function notDoingResearch(cur) {
    const item = findItem(rowItemId(cur.row));
    if (!item) return sayBrief(noRecordSaid(cur.row, "x or d"));
    keepPlace(cur);
    notDoingRecord(item);
    rerenderLists();
    restore(true);
  }

  // A key that needs a record, on a row that is none.
  function noRecordSaid(row, keys) {
    return row.classList.contains("prow")
      ? "atlr has no record of this person, only the name on the lab's page."
      : groupSaid(keys);
  }

  // s and r are about one person: on a lab with one leader they act on that leader and say the name;
  // with several the lab opens, to choose. Returns the person, or null after saying why not.
  function personOfRow(cur, key) {
    const item = findItem(rowItemId(cur.row));
    if (!item) return void sayBrief(noRecordSaid(cur.row, key)) || null;
    if (!isLab(item)) return item;
    const one = RS.soleLeader(item);
    if (one) return one;
    const n = RS.leadersOf(item).length;
    if (!n) sayBrief(key + ": atlr knows no leader of this lab yet");
    else {
      ui.openLabs.add(clean(item.id));
      drawList(ui.tab);
      restore(true);
      sayBrief(key + " is for a person: choose one of its " + n + " leaders below");
    }
    return null;
  }

  // s on Research, and Enter on its email cell.
  function stepLevel(cur) {
    const who = personOfRow(cur, "s");
    if (!who) return;
    cycleStatus(clean(who.id), "level");
    if (!isLab(findItem(rowItemId(cur.row)))) return;
    const lvl = store.rec(clean(who.id)).level;
    say(clean(who.title) + ": " + (lvl ? OUT_WORDS[lvl] || lvl : "no status") + ".");
  }

  // Go to a lab's or a person's row on All: what hides it gives way, no more than needed. Someone
  // who stands in a lab is shown there, unless every person is listed on their own.
  function goResearch(item) {
    const id = clean(item.id);
    const lab = isLab(item);
    const home = lab ? null : RS.labsWith(id)[0];
    const s = ui.rs;
    if (s.see === "starred") s.see = lab || home ? "labs" : "people";
    if (lab && s.see === "people") s.see = "labs";
    if (!lab && !home && s.see === "labs") s.see = "people";
    const inside = !lab && home && (s.see === "labs" || home.leaders.includes(id)) && s.see !== "people";
    const target = inside ? home : item;
    ui.due = false;
    searchFor("people");
    if (!RS.passes(target)) {
      $("search").value = "";
      ui.meaning = null;
      renderMeaning();
      ui.tier = "";
      ui.narrow = false;
      ui.ai = s.ai = "any";
    }
    if (s.fields.length && !s.fields.includes(target.field_main)) s.fields = [];
    savePrefs();
    if (inside) ui.openLabs.add(clean(home.id));
    const nav = ui.nav.people;
    const key = inside ? "in:" + clean(home.id) + ":" + id : id;
    nav.rowKey = key;
    nav.colKey = DEFAULT_COL.people;
    rerenderAll();
    if (ui.tab !== "people") showTab("people", false);
    drawList("people");
    for (let n = 0; n < 4 && !rowFor("people", key); n++) {
      if (!RS.reveal("people", clean(target.id))) break;
      drawList("people");
    }
    nav.rowKey = key; // drawing without the row had moved the cursor
    renderToolbar();
    restore(true);
  }

  // What research.js reads of the page as it is now. A list may be drawn while another tab is on
  // screen (drawStaleLater), so it is asked for the tab being drawn.
  let rsTab = "";
  const tabNow = () => rsTab || ui.tab;
  function researchWorld() {
    return {
      labs: LABS,
      people: faculty.concat(manualItems().filter((m) => m.kind === "person")),
      fields: list(data.fields),
      home: clean(data.home),
      partners: list(data.partners),
      coverage: data.lab_coverage || null,
    };
  }
  function researchPage() {
    return {
      sort: sortState("people"),
      openLabs: ui.openLabs,
      shut: ui.rsShut,
      avail: tableWidth(),
      inner: window.innerWidth,
      panel: ui.panel,
      dueOnly: ui.due && tabNow() === "people",
      aside: ui.due, // a list of follow-ups holds nothing else on top
      own: ownOrder(),
    };
  }
  // Your own order is the order by fit, best first, with what you moved (order.js). Another sort, a
  // search by meaning and a smart filter that lifts its matches show themselves: null.
  function ownOrder() {
    const st = sortState("people");
    return st.key === "relevance" && st.dir > 0 && !orderOverride("people") ? store.state.order || {} : null;
  }
  // The filters on a person (the search apart); null is a lab nobody is known to lead.
  function researchPass(item) {
    const all = tabNow() === "starred";
    if (!item) return !ui.tier && !ui.due && !(all && ui.only) && (all || ["any", "any-ai"].includes(ui.ai));
    const id = clean(item.id);
    if (!passTier(item)) return false;
    if (all) return (!ui.only || ui.only.ids.has(id)) && (!ui.narrow || !focusLenses().length || inFocus(item));
    if (ui.due && !followDue(id)) return false;
    if (ui.narrow && focusLenses().length && !inFocus(item)) return false;
    return item.manual || ui.ai === "any" || !hasAiData() ||
      (ui.ai === "any-ai" ? passesAnyAi(item) : aiRoleOf(item) === ui.ai);
  }
  function researchFilters() {
    return [ui.tier && "fit", tabNow() === "people" && ui.ai !== "any" && hasAiData() && "AI"].filter(Boolean);
  }

  // Esc: the AI and field filters go, in one step.
  function clearAreas() {
    if (!RESEARCH || ui.tab !== "people" || (ui.rs.ai === "any" && !ui.rs.fields.length)) return false;
    const stay = whereIAm();
    setArea("any", "");
    ui.nav.people.rowKey = stay() || ui.nav.people.rowKey;
    restore(true);
    return true;
  }

  // The undergrads key under the toolbar: shown with u, remembered, only where the column is.
  function renderUgLegend() {
    // (the audit: no third header line for the † mark; the panel of a † row says it. P6: nor
    // on To do, the one page that kept the line, whose rows carry no link and so never a †)
    const box = $("ug-legend");
    box.hidden = !(prefs.ugKey && ["people", "starred", "email"].includes(ui.tab));
    box.textContent = box.hidden ? "" : ugLegendText();
  }
  function toggleUgKey() {
    pushUndo("undergrads key");
    prefs.ugKey = !prefs.ugKey;
    savePrefs();
    renderUgLegend();
    say(prefs.ugKey ? "Undergrads key shown (u hides it)." : "Undergrads key hidden (u shows it).");
  }

  // The pages a focus works on, what its chip counts there, and its one-line explanation.
  const FOCUS_TABS = ["people", "starred", "new"];
  const FOCUS_HINT = "focus floats matches up · nothing hidden";

  function focusCount(lens) {
    if (ui.tab === "new")
      return newItems().filter((i) => lensHits(i, lens).length).length;
    return lensCount(lens);
  }

  // The focus chips (every page that has them). On To do the "next:" line keeps the left of
  // the strip, so there the chips come after it, without the editor links and the hint.
  function focusStrip(nodes, compact) {
    if (compact) {
      // Opportunities: no focus chips, only the search-by-meaning chips
      meaningNodes(nodes);
      return nodes.push(el("span", "lens-topics", ""));
    }
    nodes.push(el("span", "strip-label", "focus"));
    const chip = (key, label, count) => {
      const on = key ? ui.focus.includes(key) : !ui.focus.length;
      const b = el("button", "chip tb" + (on ? " on" : ""));
      b.type = "button";
      b.dataset.lens = key;
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.appendChild(el("span", null, label));
      if (count != null) b.appendChild(el("span", "chip-n", " " + count));
      nodes.push(b);
    };
    chip("", "all", null);
    for (const l of lenses.list) chip(l.id, l.name, focusCount(l));
    const add = el("button", "plain tb", "+ new");
    add.type = "button";
    add.dataset.act = "new-lens";
    nodes.push(add);
    const lens = currentLens();
    if (lens) {
      const ed = el("button", "plain tb", "edit");
      ed.type = "button";
      ed.dataset.act = "edit-lens";
      nodes.push(ed);
    }
    if (ui.focus.length && (ui.tab === "people" || ui.tab === "starred")) {
      const hidden = hiddenByNarrow(ui.tab);
      const nb = el(
        "button",
        "plain tb narrow-btn" + (ui.narrow ? " on" : ""),
        (ui.narrow ? "[x] " : "[ ] ") +
          "only these" +
          (ui.narrow ? " · hiding " + hidden.toLocaleString("en-US") : ""),
      );
      nb.type = "button";
      nb.dataset.act = "narrow";
      nb.setAttribute("aria-pressed", ui.narrow ? "true" : "false");
      nodes.push(nb);
    }
    meaningNodes(nodes);
    // the focus's topic list and the hint make way for the meaning terms
    if (ui.meaning) return nodes.push(el("span", "lens-topics", ""));
    if (lens) {
      const busy = migrating.get(lens.id);
      const t = el(
        "span",
        "lens-topics",
        busy && busy.of
          ? busy.waiting
            ? window.innerWidth <= 1440
              ? "busy · next in " + busy.waiting + " s"
              : "Claude is busy: " +
                busy.done +
                " of " +
                busy.of +
                " topics, next in " +
                busy.waiting +
                " s"
            : "asking Claude: " + busy.done + " of " + busy.of + " topics"
          : lens.topics.join(" · "),
      );
      nodes.push(t);
    } else nodes.push(el("span", "lens-topics", FOCUS_HINT));
  }

  // The band's content for each page: what sits right of the title (the title itself, and the
  // count at the far right, come from the shell, site/ds.js).
  function peopleBand() {
    const nodes = [];
    // People and Starred have no focus chips (the area filter in the toolbar replaced them); the
    // search-by-meaning chips still sit here
    if (ui.tab === "new") focusStrip(nodes);
    else {
      meaningNodes(nodes);
      if (!ui.meaning) nodes.push(el("span", "lens-topics", ""));
    }
    const due = ui.tab === "people" ? dueFollowUps().length : 0;
    if (ui.tab === "people" && (due || ui.due)) {
      const b = el(
        "button",
        "plain tb due-btn" + (ui.due ? " on" : ""),
        (ui.due ? "[x] " : "") +
          "↩ " +
          due +
          (due === 1 ? " follow-up" : " follow-ups") +
          " due",
      );
      b.type = "button";
      b.dataset.act = "due";
      b.setAttribute("aria-pressed", ui.due ? "true" : "false");
      nodes.push(b);
    }
    return nodes;
  }

  // P6 (DESIGN.md 38): "next for you: <title> · Dec 27 · 6 days", one item from the tab on
  // screen (nextForYou), no "then …" tail and no group count (the date groups say those). The
  // "~" note only when a row of this tab has an unconfirmed date. Funded adds the one count its
  // table does not say: how many pay for travel.
  function deadlinesBand() {
    const nodes = [];
    const source = bandPrograms();
    const next = nextForYou(source);
    if (next) {
      const lead = el("span", "lead", "next for you: ");
      const left = el("span"); // DESIGN 53: "6 hours left" inside a day, as its row says
      if (!paintLeft(left, next.item).hours) {
        delete left.dataset.when;
        left.textContent = next.left;
      }
      lead.append(
        el("span", "lead-name", next.name),
        " · " + (next.unc ? "~" : "") + next.date + " · ",
        left,
      );
      nodes.push(lead);
    }
    focusStrip(nodes, true);
    if (source.some((i) => i.deadline_kind === "unconfirmed" && dateValue(i) != null))
      nodes.push(el("span", "dim", window.AtlrDS.UNCONFIRMED_NOTE));
    // QA: counted from the rows the list shows (the 1st-years filter too), and not while a
    // search is on: then "N match" is the one number, and two counts side by side read as one
    // phrase ("450 pay for travel   0 match")
    if (ui.funded && !words().length) {
      // open and not marked not doing, as the tab's own number (fundedCount) filters, but from
      // the rows the list shows (bandPrograms: the 1st-years filter applies), so with y on this
      // is smaller than the tab's number on purpose
      const travel = source.filter(
        (i) => !isGrey(i) && !isPastItem(i) && perksOf(i).some((p) => p.kind === "travel"),
      ).length;
      // a count, set like the strip's own (band-n: never shortened as that one is)
      if (travel) nodes.push(el("span", "strip-count band-n", fmtN(travel) + " pay for travel"));
    }
    return nodes;
  }

  function todoBand() {
    const open = todoOpenCount();
    // v18 QA: missed rows are not "to do" (they cannot be done), but "nothing left to do" above
    // a Missed group read as a contradiction; the band names them.
    const missed = tdGroups().missed.length;
    const lead = el("span", "lead");
    lead.textContent =
      (open
        ? open + (open === 1 ? " thing" : " things") + " to do"
        : missed
          ? "nothing due"
          : "nothing left to do") + (missed ? " · " + missed + " missed" : "");
    const hide = el(
      "button",
      "plain tb td-hide" + (prefs.hideDone ? " on" : ""),
    );
    hide.type = "button";
    hide.dataset.act = "td-hide";
    hide.textContent = (prefs.hideDone ? "[x] " : "[ ] ") + "hide done (h)";
    hide.setAttribute("aria-pressed", prefs.hideDone ? "true" : "false");
    hide.addEventListener("click", toggleHideDone);
    const nodes = [lead, el("span", "lens-topics", "")];
    if (tdUnconfirmedAny()) nodes.push(el("span", "dim", window.AtlrDS.UNCONFIRMED_NOTE));
    nodes.push(hide);
    return nodes;
  }

  // P11: the one next step on You, or nothing; the method sentence lives in the folded
  // rule-based section at the end of the page.
  function youBand() {
    let next = "";
    const r = meData.ratings;
    const sug = meData.suggestions;
    if (meData.state === "ready") {
      if (!meData.materials.length && !(sug && clean(sug.profile)))
        next = "add your resume or a writing sample";
      else if (meData.about && !meData.about.confirmed) next = "say whether the summary of what you want is right";
      else if (sug && clean(sug.profile) && sug.profile_approved !== true)
        next = "approve your profile so ratings can use it";
      else if (r && num(r.total) && !num(r.rated) && !r.running) next = "rate people";
    }
    return [el("span", "lead", next ? "Next: " + next : "")];
  }

  function statusBand() {
    const bits = [];
    const d = statusData.data;
    const needs = d && d.state === "ok" ? statusNeeds().now.length : 0;
    if (needs) bits.push(plural(needs, "thing needs you", "things need you"));
    const lost = listedOrphans();
    if (lost.length) {
      const n = (f) => lost.filter((o) => f(o.rec)).length;
      const stars = n((r) => r.star);
      const statuses = n((r) => r.level);
      const other = n((r) => !r.star && !r.level);
      const parts = [
        stars && plural(stars, "star", "stars"),
        statuses && plural(statuses, "email status", "email statuses"),
        other && plural(other, "other saved item", "other saved items"),
      ].filter(Boolean);
      const people = lost.every(
        (o) => orphanNote(o.id).kind === "person" || (!o.rec.app && !orphanNote(o.id).kind),
      );
      // P11 QA: "see old saved items below" ties these to the fold's name, one name for one
      // thing
      bits.push(
        parts.join(" and ") +
          (people ? " lost their person" : " lost their row") +
          " · see old saved items below",
      );
    }
    const lead = el(
      "span",
      "lead",
      bits.length
        ? bits.join(" · ") + (lost.length ? "" : " · see below")
        : "",
    );
    const when = d && d.updated ? new Date(d.updated) : null;
    return [
      lead,
      el(
        "span",
        "strip-right",
        when && !isNaN(when)
          ? "report updated " + fmtShort(when) + ", " + hm(when)
          : "",
      ),
    ];
  }

  function coverageBand() {
    return [el("span", "lens-topics", "")];
  }

  function renderStrip() {
    const strip = $("lens-strip");
    const nodes = data || ["status", "you", "settings"].includes(ui.tab) ? pageOf(ui.tab).band() : [];
    nodes.push(
      el(
        "span",
        "strip-count" + (ui.meaning ? " after-clear" : ""),
        ui.count[ui.tab] || "",
      ),
    );
    // Rebuilding the strip (a resize, a count change) must not drop keyboard focus on a chip or link.
    const was = strip.contains(document.activeElement)
      ? document.activeElement
      : null;
    const wasKey =
      was &&
      (was.dataset.lens !== undefined
        ? "lens"
        : was.dataset.act
          ? "act"
          : null);
    const wasVal =
      wasKey && (wasKey === "lens" ? was.dataset.lens : was.dataset.act);
    // A strip that holds only words (no chip, no button) goes, and its words join the
    // right-hand group beside ⋯ (the audit: two header lines for one number): People's and
    // Starred's count and, P6 (DESIGN.md 38), the Email list's words and Coverage's count, so
    // People's tabs share one header y and no page spends a line on one sentence.
    const bar = $("tb-count");
    // (a narrowing the count states, "starred list X · esc clears", keeps its own line)
    const up =
      ["people", "starred", "email", "coverage"].includes(ui.tab) &&
      !ui.only &&
      !ui.due &&
      nodes.every((n) => !n.matches("button") && !n.querySelector("button"));
    const said = up
      ? nodes
          .map((n) => n.textContent.trim())
          .filter(Boolean)
          .join(" · ")
      : "";
    strip.replaceChildren(...(up ? [] : nodes));
    strip.classList.toggle("strip-off", up);
    bar.hidden = !said;
    bar.textContent = said;
    if (said) {
      // the header never scrolls: "188 shown · 396 folded", then "188 shown", then back to
      // a line of its own
      const row = bar.closest("[data-tb-row]");
      const rowOver = () => row.scrollWidth > row.clientWidth + 1;
      bar.setAttribute("aria-label", said);
      if (rowOver()) bar.textContent = said.replace(/ · .*$/, "");
      if (rowOver()) {
        bar.hidden = true;
        bar.textContent = "";
        strip.classList.remove("strip-off");
        strip.replaceChildren(...nodes);
      }
    }
    if (wasKey) {
      const again = Array.from(strip.querySelectorAll("button")).find((b) =>
        wasKey === "lens"
          ? b.dataset.lens === wasVal
          : b.dataset.act === wasVal,
      );
      if (again) again.focus({ preventScroll: true });
    }
    // The meaning chips never clip and never break early: they use the rest of the first line
    // and, only when the whole row does not fit, the meaning part (label, chips, clear, count)
    // moves to a second line of its own. Without meaning chips the editor links, then the focus
    // chips' numbers, give way instead.
    const over = () => strip.scrollWidth > strip.clientWidth + 1;
    strip.classList.remove("wrapped");
    const meaningRow = strip.querySelector(".meaning-row");
    if (meaningRow) {
      // The count shortens before anything wraps, and "of 55" goes before the focus context:
      // "12 of 55 match by meaning · none in X", "12 of 55 · none in X", "12 · none in X", "12".
      const cnt = strip.querySelector(".strip-count:not(.band-n)");
      const full = cnt.textContent;
      cnt.setAttribute("aria-label", full);
      const m = /^([\d,]+)( of [\d,]+)?( match( by meaning)?)?(.*)$/.exec(full);
      const variants = m
        ? [full, m[1] + (m[2] || "") + m[5], m[1] + m[5], m[1]].filter(
            (v, i, a) => a.indexOf(v) === i,
          )
        : [full];
      for (const v of variants) {
        cnt.textContent = v;
        if (!over()) break;
      }
      if (over()) {
        strip.classList.add("wrapped");
        meaningRow.appendChild(cnt);
        const clear = meaningRow.querySelector('[data-act="clear-meaning"]');
        const sameLine = () =>
          !clear || Math.abs(cnt.offsetTop - clear.offsetTop) < 12;
        for (const v of variants) {
          cnt.textContent = v;
          if (sameLine()) break;
        }
      }
    } else if (over()) {
      for (const b of strip.querySelectorAll(
        '[data-act="new-lens"], [data-act="edit-lens"]',
      ))
        b.hidden = true;
      if (over())
        for (const n of strip.querySelectorAll(".chip[data-lens] .chip-n"))
          n.hidden = true;
    }
    // At narrow widths "↩ 2 follow-ups due" says "↩ 2 due", so the count keeps its place.
    const dueBtn = strip.querySelector(".due-btn");
    if (dueBtn && strip.scrollWidth > strip.clientWidth + 1)
      dueBtn.textContent = dueBtn.textContent.replace(
        / follow-ups? due$/,
        " due",
      );
    // "only these" gives way first ("only", then without its hidden count) ...
    const narrowBtn = strip.querySelector(".narrow-btn");
    if (narrowBtn && strip.scrollWidth > strip.clientWidth + 1)
      narrowBtn.textContent = narrowBtn.textContent.replace(" these", "");
    // v8c: then the count keeps only its numbers ("15 of 55"), never running off the screen.
    // DESIGN 50: also when the lens note beside it is cut ("focus f…" at 1440 on New, where the
    // note shrank to 68px and the strip as a whole did not overflow) or the count itself is
    const count = strip.querySelector(".strip-count:not(.band-n)");
    const cut = (n) => n && n.textContent && n.scrollWidth > n.clientWidth + 1;
    if (
      count &&
      (strip.scrollWidth > strip.clientWidth + 1 ||
        cut(count) ||
        Array.from(strip.querySelectorAll(".lens-topics")).some(cut))
    )
      count.textContent = count.textContent
        .replace(/^(\d+ of \d+).*$/, "$1")
        .replace(/ in the refresh of .*$/, "");
    // The program name gives way, with "…"; the date and the days left always show.
    const lead = strip.querySelector(".lead");
    const name = lead && lead.querySelector(".lead-name");
    if (name && lead.scrollWidth > lead.clientWidth) {
      const full = name.textContent;
      let lo = 1;
      let hi = full.length - 1;
      while (lo < hi) {
        const mid = Math.ceil((lo + hi) / 2);
        name.textContent = full.slice(0, mid).trimEnd() + "…";
        if (lead.scrollWidth > lead.clientWidth) hi = mid - 1;
        else lo = mid;
      }
      name.textContent = full.slice(0, lo).trimEnd() + "…";
    }
    pressable(strip);
    pressable(bar);
  }
  // ---- floating things: menu, note editor -----------------------------------------------

  const floating = { menu: null, pop: null, note: null, rate: null };

  function closeFloating() {
    closeMenu(false);
    if (floating.note) floating.note.finish(false);
    if (floating.rate) floating.rate.finish(false);
  }

  function place(node, anchor) {
    const r = anchor.getBoundingClientRect();
    node.style.left =
      Math.max(4, Math.min(r.left, window.innerWidth - node.offsetWidth - 8)) +
      "px";
    const below = r.bottom + 2;
    const top =
      below + node.offsetHeight > window.innerHeight - 4
        ? Math.max(4, r.top - node.offsetHeight - 2)
        : below;
    node.style.top = top + "px";
  }

  // A small listbox under a toolbar button. Up/Down move, Enter/Space pick, Esc/Tab close.
  function openMenu(btn, options, current, onPick, backToTable) {
    closeFloating();
    const from = placeInDetail(); // a late answer may draw the details, and their button, again meanwhile
    const menu = $("menu");
    menu.replaceChildren();
    menu.setAttribute(
      "aria-label",
      btn.getAttribute("aria-label") || btn.textContent,
    );
    // ``current``: the chosen value, or a list of them (the group menu holds two choices)
    const chosen = [].concat(current);
    for (const [value, label, extra, apart] of options) {
      const o = el("div", "opt" + (chosen.includes(value) ? " on" : "") + (apart ? " opt-apart" : ""));
      o.setAttribute("role", "option");
      o.setAttribute("aria-selected", chosen.includes(value) ? "true" : "false");
      o.tabIndex = -1;
      o.dataset.value = value;
      o.appendChild(el("span", null, label));
      if (extra != null) o.appendChild(el("span", "dim", " " + extra));
      menu.appendChild(o);
    }
    menu.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    place(menu, btn);
    floating.menu = { btn, onPick, back: Boolean(backToTable), from };
    const opts = Array.from(menu.children);
    (opts.find((o) => o.dataset.value === chosen[0]) || opts[0]).focus();
  }

  function closeMenu(refocus) {
    if (!floating.menu) return;
    const { btn, back, from } = floating.menu;
    floating.menu = null;
    if ($("menu").contains(document.activeElement))
      document.activeElement.blur();
    $("menu").hidden = true;
    btn.setAttribute("aria-expanded", "false");
    if (refocus === "esc" && back) restore(true);
    else if (refocus && (btn.isConnected || !from || !backInDetail(from))) btn.focus();
  }

  let pickedFromList = false; // a menu opened by a key of the list: its action began there, not on the button
  function pickMenu(opt) {
    const m = floating.menu;
    if (!m) return;
    closeMenu(true);
    pickedFromList = m.back;
    m.onPick(opt.dataset.value);
    pickedFromList = false;
    // The pick may re-render the button away (a menu in the panel): never leave focus on the
    // hidden option, where the menu's own key handler would swallow the next key.
    if ((!m.btn.isConnected && !inDetail()) || $("menu").contains(document.activeElement))
      restore(true);
  }

  function onMenuKey(e) {
    const opts = Array.from($("menu").children);
    const i = opts.indexOf(document.activeElement);
    const go = (j) => opts[Math.max(0, Math.min(j, opts.length - 1))].focus();
    e.stopPropagation();
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        return go(i + 1);
      case "ArrowUp":
        e.preventDefault();
        return go(i - 1);
      case "Home":
        e.preventDefault();
        return go(0);
      case "End":
        e.preventDefault();
        return go(opts.length - 1);
      case "Enter":
      case " ":
        e.preventDefault();
        if (i >= 0) pickMenu(opts[i]);
        return;
      case "Escape":
      case "Tab":
      case "ArrowLeft":
      case "ArrowRight":
        e.preventDefault();
        return closeMenu(e.key === "Escape" ? "esc" : true);
      default:
        return;
    }
  }
  // ---- sort, pin, lens -------------------------------------------------------------------

  function sortBy(key) {
    const kind = sortKind(ui.tab);
    if (ui.tab === "new" || ui.tab === "coverage" || ui.tab === "you") return;
    const lens = kind === "people" ? currentLens() : null;
    const c = colsFor(kind).find((x) => x.key === key);
    if (!c || !c.val) return;
    const cur = sortState(kind);
    const dir = cur.key === key ? -cur.dir : firstDir(c, lens);
    pushUndo("sort");
    ui.sort[kind] = { key, dir };
    if (RESEARCH && kind === "people" && c.saved && dir > 0) {
      ui.sort.people = null; // one of the four of the menu, the usual way round: it is kept
      ui.rs.resort = c.saved;
      savePrefs();
    }
    rerenderLists();
    restore(true);
  }

  function openSortMenu() {
    const kind = sortKind(ui.tab);
    const lens = kind === "people" ? currentLens() : null;
    const st = sortState(kind);
    const over = orderOverride(kind);
    const opts = [
      [
        "",
        over
          ? "focus / meaning (automatic)"
          : "default (relevance, best first)",
        over ? over : null,
      ],
    ];
    if (RESEARCH && kind === "people" && !over) opts.length = 0; // "fit" says it
    for (const c of colsFor(kind)) {
      if (!c.val || c.off) continue;
      const on = c.key === st.key && !(st.auto && over);
      opts.push([
        c.key,
        c.menu || colLabel(c, lens),
        on ? (st.dir > 0 ? "↑ (again: reverse)" : "↓ (again: reverse)") : null,
      ]);
    }
    const mine = kind === "people" && onResearch() && ORDER.isMoved(RS.lists(ui.tab));
    if (mine) opts.push(["forget-order", "forget my order", null, true]);
    openMenu($("sort"), opts, st.auto && opts[0][0] === "" ? "" : st.key, (v) => {
      if (v === "forget-order") return forgetOrder();
      if (!v) {
        if (!ui.sort[kind]) return;
        pushUndo("sort");
        ui.sort[kind] = null;
        rerenderLists();
        say("Back to the default order.");
        return;
      }
      sortBy(v);
    });
  }

  // Your own order of the list that is shown goes, and with it the word in the toolbar (DESIGN 66).
  function forgetOrder() {
    pushUndo("forget my order");
    const stay = whereIAm();
    store.state.order = ORDER.forget(store.state.order, RS.lists(ui.tab), ui.rs.group[groupKey()]);
    store.save();
    rerenderLists();
    ui.nav[ui.tab].rowKey = stay() || ui.nav[ui.tab].rowKey;
    restore(true);
    saySr("The order is by fit again.");
  }

  // What order.js needs to move a row: the lists are drawn anew only when the rows cannot just change places.
  const ORDER_KIT = {
    views: () => $("views"),
    rows: () => navRows(),
    rowOf(l, id) {
      takeTail(panel(ui.tab), true); // a heading or an open lab moves with all its rows
      return rowFor(ui.tab, l.pre + id);
    },
    standing: (row) => (onResearch() && !comparing ? RS.standing(ui.tab, row) : null),
    current: () => current(),
    lasts: (id) => isLab(findItem(id)),
    order: () => store.state.order,
    save: (order) => {
      store.state.order = order;
      store.save();
    },
    pushUndo(what, key) {
      ui.nav[ui.tab].rowKey = key; // undo leads to the row, also when it was dragged from under another
      pushUndo(what);
    },
    say: (text) => sayBrief(text),
    sr: (text) => saySr(text),
    shifted(row) {
      const st = pickStop(row, ui.nav[ui.tab].colKey, null);
      if (st) select(row, st, true);
      for (const t of LIST_TABS) if (t !== ui.tab) stale.add(t);
      drawStaleLater();
      renderSort();
    },
    redraw(key, id) {
      ui.nav[ui.tab].rowKey = key;
      rerenderLists();
      for (let n = 0; n < 4 && !rowFor(ui.tab, key) && RS.reveal(ui.tab, id); n++) drawList(ui.tab);
      ui.nav[ui.tab].rowKey = key; // a draw that hid the row had given the cursor to another
      restore(true);
    },
    scrollBy(px) {
      $("views").scrollTop += px;
      fitFoot(true);
    },
  };

  // What learned.js needs to show what was learned and to keep what you say about it.
  const LEARNED_KIT = {
    el, navRow, cell, stop, pushUndo: (what) => pushUndo(what), say: (text) => say(text),
    section: (id, title, meta) => statusSection(id, title, meta),
    row: (tag, cls, key, kind, id) => youRow(tag, cls, key, kind, id),
    learned: () => (data && data.learned) || null,
    said: () => store.state.learned,
    now: () => now.getTime(),
    day: (at) => fmtShort(at),
    // `key`: the row of You that the cursor goes to, when the one it was on is gone
    save(said, key) {
      store.state.learned = said;
      store.save();
      rerenderAll();
      if (ui.tab !== "you") return restore(true);
      renderYou(true);
      const row = key && statusRows().find((r) => r.dataset.key === key);
      if (row) row.focus({ preventScroll: true });
    },
  }; // prettier-ignore

  // Why the order is as it is may repeat what you wrote, so it is asked of the local server and is
  // never in the page's data (DESIGN 68). Without it the order still sorts, and says no reason.
  function loadLearned() {
    if (!serverMode || !data || !data.learned) return;
    getJson(API_ME + "/learned").then(
      (d) => {
        LEARNED.tell(d);
        if (ui.tab === "status") renderStatus(panel("status").contains(document.activeElement));
        renderNew(ui.tab === "new" && panel("new").contains(document.activeElement));
        refreshYou();
      },
      () => {}, // the order stands without its reasons
    );
  }

  function setTier(tier, announce) {
    const next = FIT_STEPS.some((x) => x[0] === tier) ? tier : "";
    if (next === ui.tier) return;
    pushUndo("fit filter");
    // DESIGN 50: Esc that clears the filter keeps the cursor on its row and focus in the table
    // (it went to <body> and row 1, so the next ↓ resumed from the top)
    const inList = ["list", ""].includes(regionOf(document.activeElement));
    ui.tier = next;
    if (next) {
      ui.nav[ui.tab].rowKey = null;
      ui.nav[ui.tab].rowIndex = 0;
    }
    rerenderLists();
    if (announce !== false)
      say(
        next
          ? "Showing only fit " + fitStepWords(next) + " (esc or fit: any shows everyone)."
          : "Fit filter off.",
      );
    if (ui.tab === "people" || ui.tab === "starred" || ui.tab === "deadlines")
      restore(!next && inList);
  }

  function openTierMenu() {
    const pool = ui.tab === "deadlines" ? programs : faculty;
    openMenu(
      $("tier"),
      [["", "any", pool.length]].concat(
        FIT_STEPS.map(([v, words]) => [v, words, pool.filter((i) => fitNumber(i) >= Number(v)).length]),
      ),
      ui.tier,
      (v) => {
        setTier(v);
        $("tier").focus();
      },
    );
  }

  function toggleLabs() {
    pushUndo("labs first");
    ui.labs = prefs.labs = !ui.labs;
    savePrefs();
    ui.nav.people.rowKey = null;
    ui.nav.people.rowIndex = 0;
    rerenderLists();
    restore(true);
    say(
      ui.labs
        ? "Labs first: one row per named lab, Enter on its name shows its professors."
        : "People first: a lab is a row only when it has two or more professors.",
    );
  }

  function togglePin() {
    pushUndo("starred first");
    ui.pin = prefs.pin = !ui.pin;
    savePrefs();
    rerenderLists();
    restore(true);
    say(
      ui.pin
        ? "Starred rows first, then the sort."
        : "Starred rows sorted like the rest.",
    );
  }

  // A chip click toggles that lens in the focus (several focuses are a union); "all" clears it.
  function setLens(id, keepFocus) {
    const next = !id
      ? []
      : ui.focus.includes(id)
        ? ui.focus.filter((x) => x !== id)
        : ui.focus.concat(id);
    applyFocus(next, id, keepFocus);
  }

  function applyFocus(next, chipId, keepFocus) {
    if (next.join() === ui.focus.join()) return;
    pushUndo("focus");
    setFocusList(next);
    ui.nav[ui.tab].rowKey = null;
    ui.nav[ui.tab].rowIndex = 0;
    rerenderLists();
    if (keepFocus) {
      const again = $("lens-strip").querySelector(
        '.chip[data-lens="' + CSS.escape(chipId) + '"]',
      );
      if (again) again.focus();
    } else restore(true);
    const lens = currentLens();
    if (lens) migrateLens(lens.id);
    say(
      ui.focus.length
        ? "Focus: " +
            focusNames() +
            " floats to the top; everything else stays below. Nothing is hidden."
        : "No focus: everyone, in the current sort.",
    );
  }

  function toggleNarrow() {
    if (!ui.focus.length && !ui.narrow)
      return say("Focus on a topic first; only these narrows to it.");
    pushUndo(ui.narrow ? "show everything" : "only the focus");
    ui.narrow = !ui.narrow;
    ui.nav.people.rowKey = null;
    ui.nav.people.rowIndex = 0;
    rerenderLists();
    const again = $("lens-strip").querySelector('[data-act="narrow"]');
    if (again) again.focus();
    say(
      ui.narrow
        ? "Only these: " +
            hiddenByNarrow(ui.tab === "starred" ? "starred" : "people") +
            " people hidden. Press again to show everyone."
        : "Everyone is listed again.",
    );
  }

  // [ and ] step through single focuses: each is that lens alone, then none.
  function stepLens(delta) {
    const ids = [""].concat(lenses.list.map((l) => l.id));
    const i = ui.focus.length === 1 ? ids.indexOf(ui.focus[0]) : 0;
    const id = ids[(i + delta + ids.length) % ids.length];
    applyFocus(id ? [id] : [], id, false);
  }

  // ---- lens editor -----------------------------------------------------------------------

  // Esc cancels a dialog without asking; anything typed is kept as a draft (in this page only)
  // and comes back the next time the same dialog opens. Saving drops it.
  const drafts = new Map();

  function formValues(ids) {
    return ids.map((id) => $(id).value);
  }

  function keepDraft(key, ids, opened) {
    const now = formValues(ids);
    if (JSON.stringify(now) !== opened) {
      drafts.set(key, now);
      say("Draft kept: it comes back when you open this again.");
    } else drafts.delete(key);
  }

  function restoreDraft(key, ids) {
    const d = drafts.get(key);
    if (!d) return false;
    ids.forEach((id, i) => ($(id).value = d[i]));
    say("Your draft is back.");
    return true;
  }

  const ENTRY_FIELDS = ["entry-title", "entry-url", "entry-note", "entry-due"];

  // ---- smart filters: the expansion API and the editor ------------------------------------
  //
  // docs/smart-filters-api.md. Served by `atelier serve`, GET /api/smart_filters gives a token
  // and every cached expansion; POST /api/expand asks the local Claude for terms related to an
  // interest. From file:// there is no API: the interest itself is the only suggested term.

  const API_SMART = "/api/smart_filters";
  const API_EXPAND = "/api/expand";
  const RETRY_KEY = "atelier.smart.retry"; // {lens id: [its old topics]} to expand again later
  const TERM_MAX = 39; // characters in one term (MAX_TERM_CHARS in smart_filters.py)
  const TERMS_MAX = 40;

  const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));

  // Terms from the server: normalised strings, short, each once, at most TERMS_MAX.
  function cleanTerms(raw) {
    if (!Array.isArray(raw)) return [];
    return SMART.uniqueTerms(
      raw.slice(0, 200).filter((t) => typeof t === "string" && t.length <= 200),
    )
      .filter((t) => t.length <= TERM_MAX)
      .slice(0, TERMS_MAX);
  }

  const smartApi = {
    info: undefined, // undefined: not asked yet; null: no API here; else {token, known: Map}
    async load(fresh) {
      if (!serverMode) return (this.info = null);
      if (this.info !== undefined && !fresh) return this.info;
      let r;
      try {
        r = await fetch(API_SMART, {
          cache: "no-store",
          credentials: "same-origin",
        });
      } catch (e) {
        return null; // not cached: the next ask tries again
      }
      if (r.status === 404) return (this.info = null);
      if (!r.ok) return null;
      let j;
      try {
        j = await r.json();
      } catch (e) {
        return null;
      }
      if (!isObj(j) || typeof j.token !== "string" || !isObj(j.expansions))
        return null;
      const known = new Map();
      for (const k of Object.keys(j.expansions).slice(0, 1000)) {
        const terms = cleanTerms(j.expansions[k]);
        if (terms.length) known.set(SMART.normalize(k), terms);
      }
      return (this.info = { token: j.token, known });
    },
    // {terms, source, note} for one interest; null when there is no API. A 429 is waited out
    // (hooks.wait(seconds) is told) while hooks.alive() says the answer is still wanted.
    async expand(interest, hooks) {
      const n = SMART.normalize(interest);
      let info = await this.load(false);
      if (!info || !n) return null;
      if (info.known.has(n))
        return { terms: info.known.get(n), source: "cache", note: null };
      let refreshed = false;
      for (let tries = 0; tries < 30; tries++) {
        if (!hooks.alive()) throw new Error("cancelled");
        let r;
        try {
          r = await fetch(API_EXPAND, {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Atelier-Token": info.token,
            },
            body: JSON.stringify({ interest: n }),
            credentials: "same-origin",
            cache: "no-store",
          });
        } catch (e) {
          throw new Error("the local server did not answer");
        }
        if (r.status === 429) {
          const secs = Math.min(
            120,
            Math.max(1, parseInt(r.headers.get("Retry-After"), 10) || 5),
          );
          if (hooks.wait) hooks.wait(secs);
          await sleep(secs * 1000);
          continue;
        }
        if (r.status === 403 && !refreshed) {
          refreshed = true; // the server restarted: a new token
          info = await this.load(true);
          if (!info) return null;
          continue;
        }
        if (r.status === 404) {
          this.info = null;
          return null;
        }
        if (!r.ok) throw new Error("the server answered " + r.status);
        let j;
        try {
          j = await r.json();
        } catch (e) {
          throw new Error("the server's answer was unreadable");
        }
        const terms = isObj(j) ? cleanTerms(j.terms) : [];
        if (!terms.length) throw new Error("the answer had no terms");
        const source = ["ai", "cache", "fallback"].includes(j.source)
          ? j.source
          : "fallback";
        if (source !== "fallback") info.known.set(n, terms);
        const note =
          typeof j.note === "string" ? clean(j.note).slice(0, 160) : null;
        return { terms, source, note };
      }
      throw new Error("Claude stayed busy");
    },
  };

  // Weighted terms for a search query, {terms: [{term, weight}], source, note}; null with no
  // API here. A busy or rate-limited answer (429) is an error to show, not waited out: the box
  // is waiting on it, and keyword search is already on screen.
  const API_EXPAND_SEARCH = "/api/expand-search";
  const SEARCH_TERMS_MAX = 30;
  smartApi.expandSearch = async function (query, hooks) {
    const n = SMART.normalize(query);
    if (meaningWords.has(n)) return meaningWords.get(n);
    let info = await this.load(false);
    if (!info || !n) return null;
    for (let tries = 0; tries < 2; tries++) {
      let r;
      try {
        r = await fetch(API_EXPAND_SEARCH, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Atelier-Token": info.token,
          },
          body: JSON.stringify({ query: n }),
          credentials: "same-origin",
          cache: "no-store",
        });
      } catch (e) {
        throw new Error("the local server did not answer");
      }
      if (r.status === 403 && tries === 0) {
        info = await this.load(true);
        if (!info) return null;
        continue;
      }
      if (r.status === 404) return null;
      if (r.status === 429)
        throw new Error("Claude is busy, try again in a moment");
      if (!r.ok) throw new Error("the server answered " + r.status);
      let j;
      try {
        j = await r.json();
      } catch (e) {
        throw new Error("the server's answer was unreadable");
      }
      if (!hooks.alive()) throw new Error("cancelled");
      const terms = [];
      const seen = new Set();
      for (const t of isObj(j) && Array.isArray(j.terms)
        ? j.terms.slice(0, 100)
        : []) {
        if (
          !isObj(t) ||
          typeof t.term !== "string" ||
          typeof t.weight !== "number"
        )
          continue;
        const term = SMART.normalize(t.term);
        if (
          !term ||
          term.length > TERM_MAX ||
          seen.has(term) ||
          !isFinite(t.weight)
        )
          continue;
        seen.add(term);
        terms.push({ term, weight: Math.min(1, Math.max(0.1, t.weight)) });
        if (terms.length >= SEARCH_TERMS_MAX) break;
      }
      const out = {
        terms,
        source: j.source === "cache" ? "cache" : "ai",
        note: typeof j.note === "string" ? clean(j.note).slice(0, 160) : null,
      };
      if (terms.length) meaningWords.set(n, out);
      return out;
    }
    return null;
  };

  // -- migration of saved topic filters (section 4 of the API doc) --
  //
  // A filter without an interest was saved before smart filters. The first time it is chosen
  // while served, each of its topics is expanded (one request at a time), the old topics stay
  // first, and it gets an interest. When an expansion was only the built-in fallback, the old
  // topics go into RETRY_KEY, so the filter is expanded again once Claude answers.

  const migrating = new Map(); // lens id -> {done, of}

  function readRetry() {
    try {
      const raw = JSON.parse(storage.readLocal(RETRY_KEY) || "{}");
      const out = Object.create(null);
      if (isObj(raw))
        for (const k of Object.keys(raw))
          if (Array.isArray(raw[k]))
            out[k] = raw[k]
              .filter((t) => typeof t === "string")
              .slice(0, TERMS_MAX);
      return out;
    } catch (e) {
      return Object.create(null);
    }
  }

  function writeRetry(map) {
    try {
      if (Object.keys(map).length)
        window.localStorage.setItem(RETRY_KEY, JSON.stringify(map));
      else window.localStorage.removeItem(RETRY_KEY);
    } catch (e) {
      /* without storage the filter is simply not retried */
    }
  }

  // Old topics plus new terms: every old topic stays exactly as it was (even one with no
  // letters a-z, like "神经科学"); a new term is added only when no topic already has its form.
  function withNewTerms(old, extra) {
    const have = new Set(old.map(SMART.normalize));
    const out = old.slice();
    for (const t of extra) {
      const k = SMART.normalize(t);
      if (k && !have.has(k)) {
        have.add(k);
        out.push(t);
      }
    }
    return out.slice(0, TERMS_MAX);
  }

  let migrationQueue = Promise.resolve(); // one migration at a time (the runner's budget)
  const retriedThisLoad = new Set(); // a fallback-marked filter is retried once per page load

  function migrateLens(id) {
    if (!serverMode || migrating.has(id)) return;
    const lens = lenses.list.find((l) => l.id === id);
    if (!lens) return;
    const legacy = !lens.interest;
    if (!legacy && (retriedThisLoad.has(id) || !readRetry()[id])) return;
    if (!legacy) retriedThisLoad.add(id);
    migrating.set(id, { done: 0, of: 0 }); // claimed before any wait
    migrationQueue = migrationQueue
      .then(() => runMigration(id))
      .catch(() => {});
  }

  async function runMigration(id) {
    // Stops (saving nothing) when the filter is deleted or the editor opens; it runs again
    // the next time the filter is chosen.
    const alive = () =>
      $("lens-dialog").hidden && lenses.list.some((l) => l.id === id);
    try {
      const lens = lenses.list.find((l) => l.id === id);
      if (!lens || !alive()) return;
      const base = !lens.interest ? lens.topics.slice() : readRetry()[id];
      if (!base || !base.length) return;
      if (!(await smartApi.load(false))) return; // no smart filters on this server
      const progress = migrating.get(id);
      progress.of = base.length;
      renderStrip();
      const found = [];
      let fell = false;
      for (const topic of base) {
        if (!alive()) return;
        const n = SMART.normalize(topic);
        if (n && n.length <= TERM_MAX) {
          let r;
          try {
            r = await smartApi.expand(n, {
              alive,
              wait: (secs) => {
                progress.waiting = secs;
                renderStrip();
              },
            });
            progress.waiting = 0;
          } catch (e) {
            if (!alive()) return;
            r = undefined;
            fell = true;
          }
          if (r === null) return; // the API went away: leave the filter as it is
          if (r) {
            if (r.source === "fallback") fell = true;
            found.push(...r.terms);
          }
        }
        progress.done += 1;
        renderStrip();
      }
      const now = lenses.list.find((l) => l.id === id); // it may have changed meanwhile
      if (!now || !alive()) return;
      const topics = withNewTerms(now.topics, found);
      const interest = (
        now.interest || (base.length === 1 ? base[0] : now.name)
      ).slice(0, 60);
      const next = lenses.list.map((l) =>
        l.id === id ? { id, name: l.name, interest, topics } : l,
      );
      let valid;
      try {
        valid = validateLenses(next);
      } catch (e) {
        return;
      }
      lenses.set(valid);
      const marks = readRetry();
      if (fell) marks[id] = base;
      else delete marks[id];
      writeRetry(marks);
    } finally {
      migrating.delete(id);
      rerenderLists();
    }
  }

  // -- the editor --

  const lensForm = {
    editing: null,
    returnTo: null,
    opened: "",
    terms: [], // the filter's terms as shown, the interest's own term first
    mine: new Set(), // terms typed by hand in this dialog (kept when the interest changes)
    asked: "", // the normalised interest the terms were last fetched for
    seq: 0, // bumped per request, so a late answer for an old interest is dropped
  };

  function lensValues() {
    return [
      $("lens-interest").value,
      $("lens-name").value,
      lensForm.terms.slice(),
    ];
  }

  function lensSource(text) {
    $("lens-source").textContent = text;
  }

  function lensError(text) {
    $("lens-error").textContent = text;
  }

  // Draw the terms. The interest's own term has no remove button: a filter always matches
  // its interest. The term buttons are one stop for Tab; ← → move between them.
  function renderTerms(focusAt) {
    const ul = $("lens-terms");
    const self = SMART.normalize($("lens-interest").value);
    const nodes = [];
    let first = true;
    lensForm.terms.forEach((t, i) => {
      const li = el("li", "term");
      li.dataset.term = t;
      if (SMART.normalize(t) === self) {
        li.classList.add("is-interest");
        li.appendChild(el("span", "term-text", t));
      } else {
        const b = el("button", "term-btn");
        b.type = "button";
        b.dataset.at = String(i);
        b.tabIndex = first ? 0 : -1;
        first = false;
        b.setAttribute("aria-label", "remove " + t);
        b.append(el("span", "term-text", t), el("span", "term-x", "×"));
        li.appendChild(b);
      }
      nodes.push(li);
    });
    ul.replaceChildren(...nodes);
    if (focusAt != null) focusTerm(focusAt);
  }

  function termButtons() {
    return Array.from($("lens-terms").querySelectorAll(".term-btn"));
  }

  // Focus the term button at list index ``at`` or the nearest one after it; past the end, the
  // add box.
  function focusTerm(at) {
    const bs = termButtons();
    const b = bs.find((x) => Number(x.dataset.at) >= at);
    if (b) {
      for (const x of bs) x.tabIndex = x === b ? 0 : -1;
      b.focus();
      b.scrollIntoView({ block: "nearest" });
    } else $("lens-add").focus();
  }

  function removeTerm(at) {
    const t = lensForm.terms[at];
    if (
      t == null ||
      SMART.normalize(t) === SMART.normalize($("lens-interest").value)
    )
      return;
    lensForm.terms.splice(at, 1);
    lensForm.mine.delete(t);
    renderTerms(at);
  }

  // The interest's term first, then the rest; its old term goes when the interest changes.
  function putInterestFirst(oldTerm) {
    const n = SMART.normalize($("lens-interest").value);
    const rest = lensForm.terms.filter(
      (t) =>
        SMART.normalize(t) !== n &&
        (!oldTerm || SMART.normalize(t) !== oldTerm),
    );
    lensForm.terms = n ? [n].concat(rest) : rest;
  }

  function addTerms() {
    const box = $("lens-add");
    const parts = box.value
      .split(/[,\n]/)
      .map((t) => SMART.normalize(clean(t)))
      .filter(Boolean);
    if (!parts.length) return;
    if (parts.some((t) => t.length > TERM_MAX))
      return lensError("Keep each term under 40 characters.");
    const have = new Set(lensForm.terms.map(SMART.normalize));
    const fresh = Array.from(new Set(parts)).filter((t) => !have.has(t));
    if (lensForm.terms.length + fresh.length > TERMS_MAX)
      return lensError("A smart filter holds at most " + TERMS_MAX + " terms.");
    for (const t of fresh) lensForm.mine.add(t);
    lensForm.terms = lensForm.terms.concat(fresh);
    box.value = "";
    lensError("");
    renderTerms(null);
  }

  // Ask for the terms of the typed interest (force: even when they were fetched already).
  async function expandInterest(force) {
    const n = SMART.normalize(clean($("lens-interest").value));
    if (!n || (!force && n === lensForm.asked)) return;
    if (n.length > TERM_MAX) {
      lensForm.asked = n;
      putInterestFirst(null);
      renderTerms(null);
      lensSource(
        "Claude takes interests up to 39 characters; add related terms yourself.",
      );
      return;
    }
    const old = lensForm.asked;
    lensForm.asked = n;
    const seq = ++lensForm.seq;
    putInterestFirst(old);
    renderTerms(null);
    lensError("");
    if (!serverMode) {
      lensSource(
        DEMO ? "Add related terms yourself." : "No AI when the page is opened from a file: add related terms yourself.",
      );
      return;
    }
    lensSource(
      "Asking Claude for terms related to “" + n + "”… (up to a minute)",
    );
    const alive = () => seq === lensForm.seq && !$("lens-dialog").hidden;
    let r;
    try {
      r = await smartApi.expand(n, {
        alive,
        wait: (s) =>
          alive() && lensSource("Claude is busy; asking again in " + s + " s…"),
      });
    } catch (e) {
      if (alive())
        lensSource(
          "No terms from Claude (" +
            e.message +
            "). Add terms yourself, or press Enter in interest to try again.",
        );
      return;
    }
    if (!alive()) return;
    if (!r) {
      lensSource(
        "No AI: this server runs without smart filters. Add related terms yourself.",
      );
      return;
    }
    const mine = lensForm.terms.filter((t) => lensForm.mine.has(t));
    lensForm.terms = withNewTerms([n].concat(mine), r.terms);
    renderTerms(null);
    const count = lensForm.terms.length;
    lensSource(
      r.source === "fallback"
        ? "Claude is not available" +
            (r.note ? " (" + r.note + ")" : "") +
            ", so these " +
            count +
            " are built-in synonyms. Press Enter in interest to ask again later."
        : count +
            " terms suggested by Claude" +
            (r.source === "cache" ? " (asked before)" : "") +
            ". Remove any that do not fit; add your own.",
    );
  }

  function openLensEditor(id) {
    closeFloating();
    const l = id ? lenses.list.find((x) => x.id === id) : null;
    lensForm.editing = l ? l.id : null;
    lensForm.returnTo = document.activeElement;
    lensForm.seq += 1; // drop any answer still on its way to an earlier opening
    lensForm.mine = new Set();
    $("lens-heading").textContent = l
      ? "Edit smart filter"
      : "New smart filter";
    const interest = l
      ? l.interest || (l.topics.length === 1 ? l.topics[0] : l.name)
      : "";
    $("lens-interest").value = interest.slice(0, 60);
    $("lens-name").value = l ? l.name : "";
    $("lens-add").value = "";
    lensForm.terms = l ? l.topics.slice() : [];
    lensForm.mine = new Set(lensForm.terms); // saved terms stay when Claude is asked again
    lensForm.asked = SMART.normalize(interest);
    if (l) putInterestFirst(null);
    $("lens-delete").hidden = !l;
    lensForm.opened = JSON.stringify(lensValues());
    const key = "lens:" + (lensForm.editing || "");
    const d = drafts.get(key);
    if (d) {
      $("lens-interest").value = d[0];
      $("lens-name").value = d[1];
      lensForm.terms = d[2].slice();
      lensForm.asked = SMART.normalize(d[0]);
      say("Your draft is back.");
    }
    renderTerms(null);
    lensSource(
      !l
        ? ""
        : l.interest
          ? "Saved terms. Press Enter in interest to ask Claude again."
          : "Saved before smart filters: these are its old topics. Press Enter in interest to ask Claude for more.",
    );
    lensError("");
    $("lens-dialog").hidden = false;
    $("lens-interest").focus();
  }

  function closeLensEditor() {
    const key = "lens:" + (lensForm.editing || "");
    const now = lensValues();
    if (JSON.stringify(now) !== lensForm.opened) {
      drafts.set(key, now);
      say("Draft kept: it comes back when you open this again.");
    } else drafts.delete(key);
    lensForm.seq += 1;
    $("lens-dialog").hidden = true;
    const back = lensForm.returnTo;
    lensForm.editing = null;
    if (back && back.isConnected && back.closest(".top")) back.focus();
    else restore(true);
  }

  function saveLens() {
    if ($("lens-add").value.trim()) {
      addTerms(); // a term still in the box is meant to be in the filter
      if ($("lens-add").value.trim()) return;
    }
    const interest = clean($("lens-interest").value).trim();
    const n = SMART.normalize(interest);
    if (!n) return lensError("Type an interest first.");
    const name = clean($("lens-name").value).trim() || interest.slice(0, 40);
    const topics = lensForm.terms.some((t) => SMART.normalize(t) === n)
      ? lensForm.terms.slice(0, TERMS_MAX)
      : [n].concat(lensForm.terms).slice(0, TERMS_MAX);
    const id = lensForm.editing || "lens-" + Date.now().toString(36);
    const next = lenses.list
      .filter((l) => l.id !== lensForm.editing)
      .concat([{ id, name, interest, topics }]);
    if (lensForm.editing) {
      const at = lenses.list.findIndex((l) => l.id === lensForm.editing);
      next.splice(at, 0, next.pop()); // keep its place in the strip
    }
    let valid;
    try {
      valid = validateLenses(next);
    } catch (e) {
      return lensError(e.message + ".");
    }
    pushUndo(lensForm.editing ? "edit smart filter" : "new smart filter");
    lenses.set(valid);
    setFocusList([id]);
    drafts.delete("lens:" + (lensForm.editing || ""));
    lensForm.seq += 1;
    $("lens-dialog").hidden = true;
    lensForm.editing = null;
    rerenderLists();
    showTab(ui.tab === "starred" ? "starred" : "people", true);
    say("Smart filter “" + name + "” saved.");
  }

  function deleteLens() {
    const id = lensForm.editing;
    if (!id) return;
    pushUndo("delete smart filter");
    lenses.set(lenses.list.filter((l) => l.id !== id));
    setFocusList(ui.focus.filter((x) => x !== id));
    const marks = readRetry();
    if (marks[id]) {
      delete marks[id];
      writeRetry(marks);
    }
    drafts.delete("lens:" + id);
    lensForm.seq += 1;
    $("lens-dialog").hidden = true;
    lensForm.editing = null;
    rerenderLists();
    restore(true);
    say("Smart filter deleted.");
  }

  // Tab and Shift+Tab cycle through a dialog's visible controls and never leave it.
  function trapTab(e, box) {
    const f = Array.from(
      box.querySelectorAll("input, textarea, button, [tabindex='0']"),
    ).filter((n) => visible(n) && !n.disabled && n.tabIndex >= 0);
    if (!f.length) return;
    const i = f.indexOf(document.activeElement);
    if (e.shiftKey && i <= 0) {
      e.preventDefault();
      f[f.length - 1].focus();
    } else if (!e.shiftKey && (i < 0 || i === f.length - 1)) {
      e.preventDefault();
      f[0].focus();
    }
  }

  function onLensKey(e) {
    e.stopPropagation();
    const t = e.target;
    const mod = e.metaKey || e.ctrlKey;
    if (e.key === "Tab") return trapTab(e, $("lens-dialog"));
    if (e.key === "Escape") {
      e.preventDefault();
      return closeLensEditor();
    }
    if (e.key === "Enter" && mod) {
      e.preventDefault();
      return saveLens();
    }
    if (t.classList && t.classList.contains("term-btn")) {
      const at = Number(t.dataset.at);
      const bs = termButtons();
      const i = bs.indexOf(t);
      if (["Backspace", "Delete", "Enter", " "].includes(e.key)) {
        e.preventDefault();
        removeTerm(at);
      } else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        const j = i + (e.key === "ArrowLeft" ? -1 : 1);
        if (j >= bs.length) $("lens-add").focus();
        else if (j >= 0) focusTerm(Number(bs[j].dataset.at));
      } else if (e.key === "Home" || e.key === "End") {
        e.preventDefault();
        if (bs.length)
          focusTerm(
            Number(bs[e.key === "Home" ? 0 : bs.length - 1].dataset.at),
          );
      }
      return;
    }
    if (t.id === "lens-add") {
      const empty = t.value === "";
      const atStart = t.selectionStart === 0 && t.selectionEnd === 0;
      if (e.key === "Enter") {
        e.preventDefault();
        addTerms();
      } else if (
        (e.key === "Backspace" && empty) ||
        (e.key === "ArrowLeft" && atStart)
      ) {
        const bs = termButtons();
        if (bs.length) {
          e.preventDefault();
          focusTerm(Number(bs[bs.length - 1].dataset.at));
        }
      }
      return;
    }
    if (e.key === "Enter" && t.id === "lens-interest") {
      e.preventDefault();
      expandInterest(true);
    } else if (e.key === "Enter" && t.id === "lens-name") {
      e.preventDefault();
      saveLens();
    }
  }
  // Inline note editor: Enter or Esc saves, Shift+Enter adds a line, a click elsewhere saves.
  function openNote(row, st) {
    const id = rowItemId(row);
    if (findItem(id)) noteOn(id, st);
  }

  function noteOn(id, st) {
    closeFloating();
    const old = store.rec(id).note;
    const ta = el("textarea", "note-editor");
    ta.id = "note-editor";
    ta.setAttribute(
      "aria-label",
      "Note (Enter or Esc saves, Shift+Enter new line)",
    );
    ta.maxLength = LIMITS.note;
    ta.value = old;
    document.body.appendChild(ta);
    place(ta, st);
    let done = false;
    const finish = (refocus) => {
      if (done) return;
      done = true;
      floating.note = null;
      const value = cleanNote(ta.value).replace(/\s+$/, "");
      ta.remove();
      if (value !== old) {
        pushUndo("note");
        store.edit(id, (r) => (r.note = value));
        say(value ? "Note saved." : "Note removed.");
        rerenderLists();
      }
      if (refocus) restore(true);
    };
    floating.note = { finish };
    ta.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.isComposing) return;
      if ((e.key === "Enter" && !e.shiftKey) || e.key === "Escape") {
        e.preventDefault();
        finish(true);
      }
    });
    ta.addEventListener("blur", () => finish(false));
    ta.focus();
    ta.setSelectionRange(ta.value.length, ta.value.length);
  }

  // ---- your rating (r) -------------------------------------------------------------------
  //
  // r on a row opens a small box: 1 to 5 sets your rating at once, on the same scale as the fit
  // column (it replaces the AI's fit, is saved with the rest of your state, and teaches the next
  // rating run),
  // then you may type a short reason; Enter or Esc closes it. Delete on an empty reason clears
  // your rating. The row moves to its new place when the box closes, so it does not jump
  // under your fingers while you type.
  const RATE_KEYS = ["1", "2", "3", "4", "5"];

  // ``who``: on a lab's row, its one leader (Research)
  function openRate(row, st, who) {
    closeFloating();
    const id = who || rowItemId(row);
    const item = findItem(id);
    if (!item) return;
    let pushed = false;
    let changed = false;
    const box = el("div", "rate-box");
    box.id = "rate-box";
    box.setAttribute("role", "group");
    box.setAttribute(
      "aria-label",
      "Your rating of " + clean(displayTitle(item)),
    );
    const head = el("div", "rate-head");
    const state = el("div", "rate-state");
    const input = el("input", "rate-reason");
    input.type = "text";
    input.maxLength = MINE_WHY_MAX;
    input.placeholder = "why? (optional) · Enter saves";
    input.value = store.rec(id).mine_why || "";
    input.setAttribute(
      "aria-label",
      "Why (optional). Press 1 to 5 to rate, Delete to clear, Enter to save",
    );
    const help = el("div", "rate-help");
    ["1 off-topic", "2 loose", "3 some", "4 strong", "5 core", "Delete clears", "Esc closes"].forEach((t, i) => {
      const key = t.split(" ")[0];
      help.append(i ? " · " : "", press(NAMED[key] || key, t));
    });
    box.append(head, state, input, help);
    const draw = () => {
      const f = shownFit(item);
      const ai = fitOf(item);
      head.replaceChildren(el("b", null, "Your rating" + (who ? " of " + clean(item.title) : "")));
      state.replaceChildren();
      if (f && f.mine) {
        state.append(
          document.createTextNode(f.n + " of 5 · " + FIT_WORDS[f.n]),
        );
        if (ai != null)
          state.appendChild(el("span", "dim", "  (the AI said " + ai + ")"));
      } else {
        state.appendChild(
          el(
            "span",
            "dim",
            "press 1 to 5" + (ai != null ? " · the AI said " + ai + " of 5" : ""),
          ),
        );
      }
    };
    draw();
    document.body.appendChild(box);
    place(box, st);
    const edit = (fn) => {
      if (!pushed) {
        pushUndo("your rating");
        pushed = true;
      }
      changed = true;
      store.edit(id, (r) => {
        fn(r);
        r.mine_at = new Date().toISOString();
      });
      draw();
    };
    let done = false;
    const finish = (refocus) => {
      if (done) return;
      done = true;
      floating.rate = null;
      const reason = cleanNote(input.value)
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, MINE_WHY_MAX);
      const rec = store.rec(id);
      if (rec.mine_fit != null && reason !== rec.mine_why) {
        if (!pushed) pushUndo("your rating");
        pushed = true;
        changed = true;
        store.edit(id, (r) => {
          r.mine_why = reason;
          r.mine_at = new Date().toISOString();
        });
      }
      box.remove();
      if (changed) {
        const f = shownFit(item);
        const ai = fitOf(item);
        say(
          f && f.mine
            ? "Your rating: " +
                f.n +
                " of 5" +
                (ai != null ? " (the AI said " + ai + ")" : "") +
                ". It teaches the next rating run."
            : "Your rating is cleared; " +
                (ai != null ? "the AI's fit is back." : "the row is unrated again."),
        );
        rerenderLists();
      } else {
        sayBrief("No change.");
      }
      if (refocus) restore(true);
    };
    floating.rate = { finish };
    input.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.isComposing) return;
      if (
        RATE_KEYS.includes(e.key) &&
        input.value === "" &&
        !e.metaKey &&
        !e.ctrlKey &&
        !e.altKey
      ) {
        e.preventDefault();
        return edit((r) => (r.mine_fit = Number(e.key)));
      }
      if (e.key === "Delete" && input.value === "") {
        e.preventDefault();
        return edit((r) => {
          r.mine_fit = null;
          r.mine_why = "";
        });
      }
      if (e.key === "Enter" || e.key === "Escape" || e.key === "Tab") {
        e.preventDefault();
        finish(true);
      }
    });
    input.addEventListener("blur", () => finish(false));
    input.focus();
  }

  // ---- manual entries --------------------------------------------------------------------

  const entryForm = { editing: null, returnTo: null, opened: "" };

  // DESIGN 57 (D135): an entry of yours of the kind "to-do" is a task. It lives on To do, not
  // among the programs of Opportunities. (One you never starred has no place on To do, so it
  // stays where it was.)
  function isTask(item) {
    return Boolean(item && item.manual && item.kind === "other" && isStarred(item));
  }

  // The due field: what atlr read of it, under the field as you type.
  function sayDue() {
    const typed = clean($("entry-due").value).trim();
    const day = typed ? TODO.dayTyped(typed, new Date()) : null;
    $("entry-due-said").textContent = day
      ? FMT_DOW.format(parseDay(day))
      : typed
        ? "not a date yet"
        : "";
    return { typed, day };
  }

  function openEntry(editId) {
    closeFloating();
    entryForm.editing = editId || null;
    entryForm.returnTo = document.activeElement;
    const m = editId ? store.state.manual.find((x) => x.id === editId) : null;
    const task = m ? m.kind === "other" : ui.tab === "todo";
    $("entry-heading").textContent = task
      ? m
        ? "Edit your to-do"
        : "Add a to-do"
      : m
        ? "Edit your entry"
        : "Add your own entry";
    $("entry-title").value = m ? m.title : "";
    $("entry-url").value = m ? m.url : "";
    $("entry-note").value = m ? store.rec(m.id).note : "";
    const due = m ? parseDay(store.rec(m.id).due) : null;
    $("entry-due").value = due ? cap(fmt(due)) : "";
    const kind = m ? m.kind : task ? "other" : ui.tab === "deadlines" ? "position" : "person";
    for (const r of document.querySelectorAll('input[name="entry-kind"]'))
      r.checked = r.value === kind;
    entryForm.opened = JSON.stringify(formValues(ENTRY_FIELDS));
    restoreDraft("entry:" + (entryForm.editing || ""), ENTRY_FIELDS);
    sayDue();
    $("entry-error").textContent = "";
    $("entry").hidden = false;
    $("entry-title").focus();
  }

  function closeEntry() {
    keepDraft(
      "entry:" + (entryForm.editing || ""),
      ENTRY_FIELDS,
      entryForm.opened,
    );
    $("entry").hidden = true;
    const back = entryForm.returnTo;
    entryForm.editing = null;
    if (back && back.isConnected && back.closest(".top")) back.focus();
    else restore(true);
  }

  function saveEntry() {
    const title = clean($("entry-title").value).trim();
    const url = clean($("entry-url").value).trim();
    const note = cleanNote($("entry-note").value).replace(/\s+$/, "");
    const kindInput = document.querySelector(
      'input[name="entry-kind"]:checked',
    );
    const kind =
      kindInput && KINDS.includes(kindInput.value) ? kindInput.value : "other";
    const err = (t) => ($("entry-error").textContent = t);
    if (!title) return err("Give it a name or title.");
    if (title.length > LIMITS.title) return err("The title is too long.");
    if (url && !safeUrl(url) && !addressIn(url))
      return err("Links must be web (https) or mailto: links.");
    if (url.length > LIMITS.url) return err("The link is too long.");
    if (note.length > LIMITS.note) return err("The note is too long.");
    const due = sayDue();
    if (due.typed && kind === "person") return err("A person has no due day: choose to-do, or empty it.");
    if (due.typed && !due.day) return err("The due day is not a date. Try “Jan 5” or “in 3 days”.");
    const editing = entryForm.editing;
    if (!editing && store.state.manual.length >= LIMITS.manual)
      return err("Too many entries.");
    pushUndo(editing ? "edit entry" : "add entry");
    let id = editing;
    if (editing) {
      const m = store.state.manual.find((x) => x.id === editing);
      Object.assign(m, { title, url, kind });
    } else {
      id =
        "manual:" +
        Date.now().toString(36) +
        Math.random().toString(36).slice(2, 8);
      store.state.manual.push({
        id,
        title,
        kind,
        url,
        added: new Date().toISOString(),
      });
    }
    const task = kind === "other";
    store.edit(id, (r) => {
      r.note = note;
      if (kind !== "person") r.due = due.day || "";
      // a to-do you add is yours from the start: that is what puts it on To do
      if (task && !editing && !r.star) {
        r.star = true;
        r.star_at = new Date().toISOString();
      }
    });
    drafts.delete("entry:" + (entryForm.editing || ""));
    $("entry").hidden = true;
    entryForm.editing = null;
    const tab = task && isTask(findItem(id)) ? "todo" : kind === "person" ? "people" : "deadlines";
    ui.nav[tab].rowKey = id;
    ui.nav[tab].colKey = DEFAULT_COL[tab];
    rerenderAll();
    showTab(tab, true);
    say(editing ? "Entry updated." : "Added “" + title + "”.");
  }

  function deleteEntry(id) {
    const m = store.state.manual.find((x) => x.id === id);
    if (!m) return;
    pushUndo("delete entry");
    store.state.manual = store.state.manual.filter((x) => x.id !== id);
    delete store.state.items[id];
    store.save();
    ui.nav[ui.tab].rowKey = null;
    rerenderAll();
    restore(true);
    say("Deleted “" + m.title + "”.");
  }

  // The dialog's stops, top to bottom: title, kind (the radio group is one stop), link,
  // note, save, cancel.
  function entryStops() {
    const active = document.activeElement;
    return Array.from(
      $("entry").querySelectorAll(
        "input:not([type=radio]), input[type=radio], textarea, button",
      ),
    ).filter((n) => {
      if (!visible(n)) return false;
      if (n.type !== "radio") return true;
      // one stop for the group: the focused radio, else the checked one
      return active && active.type === "radio" ? n === active : n.checked;
    });
  }

  function focusEntryStop(node, fromAbove) {
    node.focus();
    if (node.tagName === "TEXTAREA") {
      const at = fromAbove ? 0 : node.value.length;
      node.setSelectionRange(at, at);
    } else if (node.tagName === "INPUT" && node.type === "text") {
      node.setSelectionRange(node.value.length, node.value.length);
    }
  }

  // Up/Down move between the stops (in the note: only from its first or last line); Left/
  // Right choose the kind and move the caret in text; Enter saves from a field and activates
  // the focused button; Tab is trapped inside; Esc cancels.
  function onEntryKey(e) {
    e.stopPropagation();
    const t = e.target;
    if (e.key === "Escape") {
      e.preventDefault();
      closeEntry();
    } else if (e.key === "Enter" && t.tagName === "INPUT") {
      e.preventDefault();
      saveEntry();
    } else if (
      (e.key === "ArrowUp" || e.key === "ArrowDown") &&
      !e.altKey &&
      !e.metaKey
    ) {
      const down = e.key === "ArrowDown";
      if (t.tagName === "TEXTAREA") {
        const v = t.value;
        const stay = down
          ? v.indexOf("\n", t.selectionEnd) !== -1
          : v.lastIndexOf("\n", t.selectionStart - 1) !== -1;
        if (stay) return; // the caret moves between lines
      }
      e.preventDefault();
      const f = entryStops();
      const i = f.indexOf(t);
      const j = Math.max(0, Math.min(i + (down ? 1 : -1), f.length - 1));
      if (j !== i) focusEntryStop(f[j], down);
    } else if (e.key === "Tab") {
      // keep focus inside the dialog
      const f = entryStops();
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && i <= 0) {
        e.preventDefault();
        f[f.length - 1].focus();
      } else if (!e.shiftKey && i === f.length - 1) {
        e.preventDefault();
        f[0].focus();
      }
    }
  }

  // ---- export / import -------------------------------------------------------------------

  function download(text, name, type) {
    const blob = new Blob([text], { type: type || "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  function exportState() {
    const body = Object.assign(
      { format: EXPORT_FORMAT, exported_at: new Date().toISOString() },
      serialise(store.state),
    );
    delete body.order; // the file holds your marks; an import keeps the order you have
    delete body.learned; // and what was learned from them stays on this Mac
    download(
      JSON.stringify(body, null, 2) + "\n",
      "atlr-status-" + new Date().toISOString().slice(0, 10) + ".json",
    );
    say(
      "Exported " +
        Object.keys(store.state.items).length +
        " statuses and " +
        store.state.manual.length +
        " entries of your own" +
        (store.state.lenses ? ", with your smart filters." : "."),
    );
  }

  // Start fresh would overwrite the unreadable copy: only once it is safe somewhere, and in
  // server mode only once the server answered that it has no copy (never while a read is
  // pending or after it failed).
  function canStartFresh() {
    if (!store.locked || !(store.stashKey || store.exported)) return false;
    return !serverMode || store.sync === "empty";
  }

  function retrySync() {
    store.sync = "pending";
    renderRecovery();
    say("Asking the local server again…");
    syncWithServer();
  }

  function exportUnreadable() {
    const raw =
      store.unreadable != null
        ? store.unreadable
        : store.stashKey
          ? storage.readLocal(store.stashKey)
          : null;
    if (raw == null)
      return say("The unreadable copy is no longer there.", true);
    download(
      raw,
      "atlr-status-unreadable-" +
        new Date().toISOString().slice(0, 10) +
        ".json",
    );
    store.exported = true;
    renderRecovery();
    say("Exported the unreadable saved copy as it was.");
  }

  function startFresh() {
    if (!canStartFresh()) return;
    store.unlock();
    store.save();
    restore(true);
    say(
      store.stashKey
        ? "Saving again. The unreadable copy stays kept aside in this browser (export unreadable downloads it)."
        : "Saving again (you exported the unreadable copy).",
    );
  }

  // An import replaces everything: ask first (arrows + Enter), and download the current
  // state before replacing it. A file without lenses keeps the lenses you have.
  function confirmImport(state) {
    const n = Object.keys(state.items).length;
    const m = state.manual.length;
    const keep = hasData(store.state);
    if (!state.lenses) state.lenses = store.state.lenses;
    if (!state.fit) state.fit = store.state.fit;
    if (!state.stories.length) state.stories = store.state.stories;
    state.order = store.state.order;
    state.learned = store.state.learned;
    openMenu(
      $("import"),
      [
        [
          "replace",
          "Replace your tracking with this file" +
            (keep ? " (current state downloaded first)" : ""),
          n +
            (n === 1 ? " status" : " statuses") +
            " · " +
            m +
            (m === 1 ? " entry" : " entries"),
        ],
        ["cancel", "Cancel", null],
      ],
      null,
      (v) => {
        if (v !== "replace")
          return say("Import cancelled. Nothing was changed.");
        if (keep) exportState();
        pushUndo("import");
        store.state = state;
        store.unlock();
        store.save();
        rerenderAll();
        restore(false);
        say(
          "Imported statuses for " +
            n +
            " items and " +
            m +
            " entries of your own" +
            (keep
              ? " (your previous state was saved first as a download)."
              : "."),
        );
      },
    );
  }

  // Accepts this page's export (version 2) and the older version 1 export.
  function parseImport(parsed) {
    if (!isObj(parsed) || parsed.format !== EXPORT_FORMAT)
      throw new Error("not an atlr status file");
    if (parsed.version === 1) return migrateV1(parsed.statuses);
    if (parsed.version !== STATE_VERSION) throw new Error("unknown version");
    onlyKeys(
      parsed,
      [
        "format",
        "exported_at",
        "version",
        "items",
        "manual",
        "lenses",
        "fit",
        "stories",
        "statuses",
      ],
      "file",
    );
    return validateState(parsed);
  }

  function importState(file) {
    const fail = (why) =>
      say("Import failed: " + why + ". Nothing was changed.", true);
    if (!file) return;
    if (file.size > MAX_IMPORT_BYTES) return fail("file is too large");
    file.text().then(
      (text) => {
        let parsed;
        try {
          parsed = JSON.parse(text);
        } catch (e) {
          return fail("not JSON");
        }
        let state;
        try {
          state = parseImport(parsed);
        } catch (e) {
          return fail(e.message);
        }
        followFormerIds(state); // an export made before an item was re-keyed
        confirmImport(state);
      },
      () => fail("the file could not be read"),
    );
  }

  // ---- ⌘C: copy what you are on (v7) -----------------------------------------------------
  // Several chosen rows: one clean line each. A focused link or email cell: that address. Any
  // other cell: the row's name. The same answer reaches the keydown (browsers) and the copy
  // event (the Mac app's Edit > Copy sends copy: to the web view, not a keydown).

  function plainUrl(url) {
    const p = safeUrl(url);
    return p ? p.href : null;
  }

  // Name — department — email — profile link, leaving out what is missing.
  function listLine(item) {
    let parts;
    if (isLab(item))
      parts = [clean(item.title), RS.leadersOf(item).map((p) => clean(p.title)).join(", "), plainUrl(item.url)];
    else if (item.manual) parts = [clean(item.title), plainUrl(item.url)];
    else if (isFacultyItem(item)) {
      const email = emailOf(item);
      parts = [
        clean(item.title),
        clean(list(item.departments)[0] || ""),
        addressOk(email) ? email + (emailResearched(item) ? " (AI research)" : "") : "",
        plainUrl(item.contact_url),
      ];
    } else {
      const info = dateInfo(item);
      parts = [
        clean(item.title),
        info.date ? info.label + " " + fmt(info.date) : "",
        plainUrl(list(item.source_urls)[0]),
      ];
    }
    return parts.filter(Boolean).join(" — ");
  }

  function copyContext() {
    if (comparing) return comparing.copy();
    if ($("detail").contains(document.activeElement)) {
      const itself = copyOfNode(document.activeElement);
      if (itself) return itself;
    }
    if (ui.tab === "you" || ui.tab === "todo") return null;
    if (ui.tab === "status") {
      const row = statusRows().find((r) => r === document.activeElement);
      if (!row) return null;
      return {
        text: row.innerText.replace(/\s*copy$/, "").trim(),
        note: "Copied the row.",
      };
    }
    if (ui.tab === "coverage") {
      const cur = current();
      if (!cur) return null;
      const itself = copyOfNode(cur.stop);
      if (itself) return itself;
      return { text: cur.row.innerText.replace(/\s*[\t\n]\s*/g, " · ").trim(), note: "Copied the row." };
    }
    const chosen = chosenItems();
    if (chosen.length > 1)
      return {
        text: chosen.map(listLine).join("\n"),
        note: "Copied " + chosen.length + " rows.",
      };
    const cur = current();
    if (!cur) return null;
    const itself = copyOfNode(cur.stop);
    if (itself) return itself;
    const item = findItem(rowItemId(cur.row));
    return item ? { text: clean(item.title), note: "Copied the name." } : null;
  }

  let pendingCopy = null;

  // The keydown route: the async clipboard, else the synchronous copy event.
  function copyNow() {
    const ctx = copyContext();
    if (!ctx) return false;
    putPlain(ctx.text).then(
      () => sayBrief(ctx.note),
      () => say("Could not copy (the browser refused).", true),
    );
    return true;
  }

  function putPlain(text) {
    return writeClipboard(text).catch(() => {
      pendingCopy = text;
      const ok = document.execCommand && document.execCommand("copy");
      pendingCopy = null;
      if (!ok) throw new Error("refused");
    });
  }

  // What the cursor is on, when that is an address or a link: it copies itself (D084), in a row
  // and in the panel.
  function copyOfNode(node) {
    if (node.dataset.address)
      return {
        text: node.dataset.address,
        note: "Copied the address" + (node.dataset.found ? " (AI research, unverified)" : "") + ".",
      };
    const u = node.matches("a[href]") ? safeUrl(node.getAttribute("href")) : null;
    return u ? { text: u.href, note: "Copied the link." } : null;
  }

  document.addEventListener("copy", (e) => {
    if (!e.clipboardData) return;
    if (pendingCopy != null) {
      e.clipboardData.setData("text/plain", pendingCopy);
      e.preventDefault();
      return;
    }
    // Edit > Copy with nothing selected: the same answer as ⌘C.
    const sel = window.getSelection();
    if ((sel && sel.toString()) || isTextField(e.target) || openDialog())
      return;
    const ctx = copyContext();
    if (!ctx) return;
    e.clipboardData.setData("text/plain", ctx.text);
    e.preventDefault();
    sayBrief(ctx.note);
  });

  // ---- side by side (v, DESIGN 56): site/compare.js draws it, this opens, closes and marks -----

  const LABPANEL = window.AtlrLabPanel;
  const RESEARCH_KIT = {}; // filled near the end, before the first draw
  const labRecord = (id) => {
    const rec = findItem(id);
    return isLab(rec) ? rec : null;
  };
  let comparing = null; // the open table's handle (compare.js), or null

  // x or d on a record from its panel or the table of labs: a lab's mark takes its leaders along
  // (markEdits). One undo step, and nothing is said (D082).
  function markRecord(id, kind) {
    const cur = onResearch() || ui.tab === "deadlines" ? current() : null;
    pushUndo(kind === "star" ? "star" : "not doing");
    const item = findItem(id) || { id };
    const edits = markEdits(item, kind);
    writeMarks(edits, kind);
    if (kind === "star") saySr((edits[0][1] ? "Starred " : "Unstarred ") + clean(item.title || item.name || "") + ".");
    if (cur) {
      // the panel stays on its record: a copy that leaves the Starred section gives way to the
      // record's own row
      const key = cur.row.dataset.key;
      const own = STARRED.plainKey(key);
      redrawStarred(edits[0][1] || !rowFor(ui.tab, own) ? key : own, false);
    } else rerenderLists();
    if (ui.panel) renderDetail();
  }

  // The Starred tab, or "see starred" on Research (ui.rs is the page's own state, DESIGN 53).
  const onStarred = () => ui.tab === "starred" || Boolean(ui.rs && ui.rs.see === "starred");

  // What v compares: the rows you chose, else your stars on Starred, labs before people.
  function compareRecords() {
    const out = new Map();
    for (const r of chosenRows()) {
      const id = rowItemId(r);
      const rec = findItem(id);
      if (rec && !rec.manual) out.set(id, rec);
    }
    if (out.size || !onStarred()) return Array.from(out.values());
    const rec = (id) => store.rec(id);
    const fit = (r) => {
      const all = list(r.leaders).length ? r.leaders.map(findItem) : [r.leaders ? null : r];
      return Math.max(0, ...all.map((i) => (i && shownFit(i) ? shownFit(i).n : 0)));
    };
    const stars = window.AtlrLabMarks.starred(list(data && data.labs), faculty, rec).filter(
      (r) => !(r.leaders ? window.AtlrLabMarks.marked(r, "nfm", rec) : rec(r.id).nfm),
    );
    const labs = stars.filter((r) => r.leaders);
    return (labs.length > 1 ? labs : stars.filter((r) => !r.leaders)).sort((a, b) => fit(b) - fit(a));
  }

  function compareRows() {
    const recs = compareRecords();
    if (recs.length < 2)
      return sayBrief(
        onStarred() && !chosenRows().length
          ? "v compares your stars side by side: star two labs or two people first"
          : "v compares rows side by side: choose two or more with ⇧↑↓ first",
      );
    const no = window.AtlrCompare.refuse(recs);
    if (no) return sayBrief(no);
    if (ui.panel) togglePanel(false);
    clearBrief();
    const host = el("section");
    host.id = "compare";
    $("views").appendChild(host);
    document.body.classList.add("comparing");
    $("views").scrollTop = 0;
    comparing = window.AtlrCompare.open(host, recs, {
      kit: RESEARCH_KIT,
      onClose: () => {
        closeCompare();
        renderKeys();
        restore(true); // the row it was opened from
      },
    });
    renderKeys();
  }

  function closeCompare() {
    if (!comparing) return;
    comparing = null;
    $("compare").remove();
    document.body.classList.remove("comparing");
  }

  // ---- choosing several rows (v7): ⇧↑↓ and ⇧-click take a range, ⌘-click one row ----------

  const pick = { tab: "", keys: new Set(), anchor: null };

  function chosenRows() {
    if (pick.tab !== ui.tab || !pick.keys.size) return [];
    // a group's heading inside the range is no row of yours
    return navRows().filter((r) => pick.keys.has(r.dataset.key) && !r.matches(".grp, .gather"));
  }

  function chosenItems() {
    const seen = new Set();
    const out = [];
    for (const r of chosenRows()) {
      const id = rowItemId(r);
      const item = findItem(id);
      if (item && !seen.has(id)) {
        seen.add(id);
        out.push(item);
      }
    }
    return out;
  }

  function markPicked() {
    if (ui.tab === "status" || ui.tab === "you" || ui.tab === "todo") return;
    const on = pick.tab === ui.tab;
    for (const r of panel(ui.tab).querySelectorAll("tr[data-nav]")) {
      const picked = on && pick.keys.has(r.dataset.key);
      if (picked !== r.classList.contains("picked")) r.classList.toggle("picked", picked);
      const said = picked || r.classList.contains("sel") ? "true" : "false";
      if (r.getAttribute("aria-selected") !== said) r.setAttribute("aria-selected", said);
    }
  }

  function clearPick() {
    if (!pick.keys.size) return false;
    pick.keys = new Set();
    pick.anchor = null;
    markPicked();
    if (/^\d+ chosen · /.test($("msg").textContent)) say(""); // the choice is gone: so is its message
    return true;
  }

  function startPick(row) {
    if (pick.tab !== ui.tab || !pick.keys.size) {
      pick.tab = ui.tab;
      pick.keys = new Set([row.dataset.key]);
      pick.anchor = row.dataset.key;
    }
  }

  function pickRange(to) {
    const rows = navRows();
    let a = rows.findIndex((r) => r.dataset.key === pick.anchor);
    const b = rows.indexOf(to);
    if (a < 0) {
      a = b;
      pick.anchor = to.dataset.key;
    }
    const [lo, hi] = a < b ? [a, b] : [b, a];
    pick.keys = new Set(rows.slice(lo, hi + 1).map((r) => r.dataset.key));
    markPicked();
    sayPicked();
  }

  function sayPicked() {
    const n = chosenRows().length;
    sayBrief(
      n > 1
        ? n + " chosen · " + MOD + "C copies them as a list · Esc clears"
        : n === 1
          ? "1 chosen · ⇧↑↓ or ⇧-click adds more · Esc clears"
          : "Nothing chosen.",
    );
  }

  function extendPick(delta) {
    const cur = current();
    if (!cur) return moveRow(0);
    startPick(cur.row);
    moveRow(delta);
    const now = current();
    if (now) pickRange(now.row);
  }

  // A click with ⇧ or ⌘ chooses instead of acting; true when it did.
  function clickPick(e, row, st) {
    if (!e.shiftKey && !(e.metaKey || e.ctrlKey)) {
      clearPick();
      return false;
    }
    if (!e.shiftKey && e.target.closest("a")) return false; // ⌘-click on a link: background tab
    const cur = current();
    if (e.shiftKey) {
      startPick(cur ? cur.row : row);
      select(row, st, true);
      pickRange(row);
      return true;
    }
    if (pick.tab !== ui.tab || !pick.keys.size) {
      pick.tab = ui.tab;
      pick.keys = new Set(cur && cur.row !== row ? [cur.row.dataset.key] : []);
    }
    const k = row.dataset.key;
    if (pick.keys.has(k)) pick.keys.delete(k);
    else pick.keys.add(k);
    pick.anchor = k;
    select(row, st, true);
    sayPicked();
    return true;
  }

  // ---- selection and keyboard ------------------------------------------------------------

  function visible(node) {
    return node.getClientRects().length > 0;
  }

  // The rows you can stand on. ``shown``: only those on the page already (a long table's end may
  // still be on its way), enough to find the cursor's.
  function navRows(shown) {
    if (!shown) takeTail(panel(ui.tab), true);
    return Array.from(panel(ui.tab).querySelectorAll("tr[data-nav]"));
  }

  function stopsOf(row) {
    return Array.from(row.querySelectorAll(".stop"));
  }

  function current() {
    const row = panel(ui.tab).querySelector("tr.sel");
    const st = row ? row.querySelector('.stop[tabindex="0"]') : null;
    return row && st ? { row, stop: st } : null;
  }

  function centerX(node) {
    const r = node.getBoundingClientRect();
    return r.left + r.width / 2;
  }

  function select(row, st, focus) {
    const p = panel(ui.tab);
    for (const r of p.querySelectorAll("tr.sel")) {
      r.classList.remove("sel");
      r.setAttribute("aria-selected", "false");
    }
    for (const s of p.querySelectorAll('.stop[tabindex="0"]')) {
      s.tabIndex = -1;
      if (s.hasAttribute("aria-selected"))
        s.setAttribute("aria-selected", "false");
    }
    row.classList.add("sel");
    row.setAttribute("aria-selected", "true");
    st.tabIndex = 0;
    if (st.hasAttribute("aria-selected"))
      st.setAttribute("aria-selected", "true");
    const nav = ui.nav[ui.tab];
    const changed = nav.rowKey !== row.dataset.key;
    nav.rowKey = row.dataset.key;
    nav.rowIndex = navRows(true).indexOf(row);
    if (focus) st.focus({ preventScroll: true });
    const was = $("views").scrollTop;
    row.scrollIntoView({ block: "nearest" });
    const cellNode = st.closest("td") || st;
    cellNode.scrollIntoView({ block: "nearest", inline: "nearest" });
    if ($("views").scrollTop !== was) fitFoot(true);
    markPicked();
    // DESIGN 64: a row turned round from its details takes its place once the cursor leaves it
    if (ui.tab === "deadlines" && WORTH.left(rowItemId(row)))
      return STARRED.keepPlace($("views"), row.dataset.key, () => renderDeadlines(focus));
    if (ui.panel && (changed || !$("detail").childNodes.length)) renderDetail();
    if (cursorHints() !== shownHints) renderKeys(); // P9: the footer's ⏎ follows the cell
  }

  // The stop in the same column; if this row has none there (an empty link slot), the stop
  // nearest to it on screen; else the default column.
  function pickStop(row, colKey, x) {
    const st = stopsOf(row).filter((s) => s.dataset.action !== "td-done");
    if (!st.length) return null;
    const byKey = colKey ? st.find((s) => s.dataset.key === colKey) : null;
    if (byKey) return byKey;
    if (x != null) {
      let best = st[0];
      for (const s of st)
        if (Math.abs(centerX(s) - x) < Math.abs(centerX(best) - x)) best = s;
      return best;
    }
    return st.find((s) => s.dataset.key === DEFAULT_COL[ui.tab]) || st[0];
  }

  // After a re-render: the same row (by key) if still there, else the row now at its index.
  function restore(focus) {
    if (comparing) return comparing.redraw(focus); // the table is hidden under it
    fitFoot(); // the page may have changed under the same box
    if (ui.tab === "todo" && td.open) return focusTodo(focus);
    if (ui.tab === "todo" && ui.panel) togglePanel(false);
    if (ui.tab === "status" || ui.tab === "you") {
      if (ui.panel) togglePanel(false);
      const p = panel(ui.tab);
      const row =
        p.querySelector(
          '[data-row][data-key="' +
            CSS.escape(ui.nav[ui.tab].rowKey || "") +
            '"]',
        ) || p.querySelector("[data-row]");
      if (focus) (row || p).focus({ preventScroll: true });
      markRail(row);
      return;
    }
    const nav = ui.nav[ui.tab];
    let rows = navRows(true);
    if (tails.has(panel(ui.tab)) && !rows.some((r) => r.dataset.key === nav.rowKey)) rows = navRows();
    if (!rows.length) {
      if (focus) panel(ui.tab).focus({ preventScroll: true });
      if (ui.panel) renderDetail();
      return;
    }
    let row = rows.find((r) => r.dataset.key === nav.rowKey);
    if (!row) row = rows[Math.max(0, Math.min(nav.rowIndex, rows.length - 1))];
    const st = pickStop(row, nav.colKey, null);
    if (st) select(row, st, focus);
    if (ui.panel) renderDetail();
    if (focus && heldPlace) {
      const place = heldPlace;
      heldPlace = null;
      backInDetail(place);
    }
  }

  // ---- regions: sidebar, toolbar, list, details (site/ds.js has the order) --------------------
  //
  // ← and → at the edge of a list go to the neighbouring region, ↑ on the first row goes to the
  // toolbar, Esc goes up one level. Every page uses these (the grids, the kit view, Status, You).

  function toToolbar() {
    const rows = headerRows();
    if (!rows.length) return false;
    const i = rows.length - 1;
    focusHeaderItem(
      rows,
      i,
      ui.headerCol.has(rows[i].row) ? ui.headerCol.get(rows[i].row) : 0,
    );
    return true;
  }

  function toSidebar() {
    sideTab().focus();
  }

  // DESIGN 60, 63 (D080): Enter alone opens the details, and puts you in them on the first thing you can
  // use. ← from the leftmost item goes back to the row and leaves them open, so they follow ↑ ↓ in the
  // list; Enter goes in again. Esc closes them, from either side, and gives the cell back.
  function openDetails() {
    togglePanel(true);
    toDetail();
  }

  function toDetail() {
    const d = $("detail");
    if (!ui.panel || d.hidden) return;
    const [first] = detailStops();
    d.tabIndex = -1;
    (first || d).focus({ preventScroll: true });
  }

  // The panel's controls in reading order (what ↑/↓ walk through when focus is in it).
  function detailStops() {
    return Array.from(
      $("detail").querySelectorAll(
        'a[href], button:not([disabled]), select, input, textarea, summary, [tabindex="0"]',
      ),
    ).filter((n) => n.getClientRects().length && !n.closest("[hidden]"));
  }

  // The panel's screen, below its sticky bar.
  function detailView() {
    const d = $("detail");
    const bar = d.querySelector(".d-bar");
    const box = d.getBoundingClientRect();
    return { top: box.top + (bar ? bar.offsetHeight : 0), bottom: box.bottom };
  }

  // Two controls are on one line when they start at about the same height.
  const LINE_SLACK = 10;
  const topOf = (n) => n.getBoundingClientRect().top;
  const sameLine = (a, b) => Math.abs(topOf(a) - topOf(b)) < LINE_SLACK;

  // ← → inside the panel: the next or previous control of the same line. → stops at the last one; ←
  // from the leftmost goes back to the row's cell, and the panel stays open (D080).
  function stepDetailLine(dir) {
    const stops = detailStops();
    const at = stops.indexOf(document.activeElement);
    const next = at < 0 ? null : stops[at + dir];
    if (next && sameLine(next, stops[at])) return next.focus();
    const cur = dir < 0 ? current() : null;
    if (cur) select(cur.row, cur.stop, true);
  }

  // ↑ ↓ inside the panel: the next or previous line, at the control nearest below or above.
  function stepDetail(dir) {
    const stops = detailStops();
    if (!stops.length) return;
    let next;
    if (document.activeElement === $("detail")) {
      // reading by PgDn left the focus on the panel itself: ↓ takes the first control on
      // screen, ↑ the last, so you go on from where you read. None on screen: stay (P5 QA: ↓
      // after PgDn ×3 jumped 1904px back to "Source page", ↑ 1797px up to "open the real form").
      const v = detailView();
      const on = stops.map((n) => {
        const r = n.getBoundingClientRect();
        return r.top >= v.top && r.bottom <= v.bottom;
      });
      next = dir > 0 ? on.indexOf(true) : on.lastIndexOf(true);
      if (next < 0) return;
    } else {
      const at = stops.indexOf(document.activeElement);
      next = at;
      if (at < 0) next = dir > 0 ? 0 : stops.length - 1;
      else {
        let k = at + dir;
        while (stops[k] && sameLine(stops[k], stops[at])) k += dir;
        if (stops[k]) {
          const x = centerX(stops[at]);
          const line = stops.filter((n) => sameLine(n, stops[k]));
          const near = line.reduce((m, n) => (Math.abs(centerX(n) - x) < Math.abs(centerX(m) - x) ? n : m));
          next = stops.indexOf(near);
        }
      }
    }
    stops[next].focus();
    stops[next].scrollIntoView({ block: "nearest" });
  }

  // A screen of the panel at a time (less its sticky bar and two lines, so the reading place
  // stays in view); the focus follows to the first control now on screen, else to the panel
  // itself, and ↑↓ go on from the screen (stepDetail). The table cursor never moves.
  function pageDetail(dir) {
    const d = $("detail");
    const bar = d.querySelector(".d-bar");
    const step = Math.max(40, d.clientHeight - (bar ? bar.offsetHeight : 0) - 40);
    d.scrollTop += dir * step;
    const { top, bottom } = detailView();
    const a = document.activeElement;
    const r = a && a !== d ? a.getBoundingClientRect() : null;
    if (r && r.top >= top && r.bottom <= bottom) return;
    const stops = detailStops();
    const seen = (dir > 0 ? stops : stops.slice().reverse()).find((n) => {
      const b = n.getBoundingClientRect();
      return b.top >= top && b.bottom <= bottom;
    });
    if (seen) seen.focus({ preventScroll: true });
    else d.focus({ preventScroll: true }); // a control scrolled off screen is not where you are
  }

  function moveRow(delta, absolute) {
    const cur = current();
    let rows = navRows(true);
    let i = cur ? rows.indexOf(cur.row) : -1;
    if (absolute != null || i + delta >= rows.length - 1) rows = navRows();
    if (!rows.length) return;
    if (absolute != null) i = absolute < 0 ? rows.length - 1 : absolute;
    else i = i < 0 ? 0 : i + delta;
    // up from the first row: the toolbar
    if (absolute == null && delta === -1 && cur && i < 0 && toToolbar()) return;
    i = Math.max(0, Math.min(i, rows.length - 1));
    const row = rows[i];
    const x = cur ? centerX(cur.stop) : null;
    const st = pickStop(row, ui.nav[ui.tab].colKey, x);
    if (st) select(row, st, true);
  }

  function moveCol(delta) {
    const cur = current();
    if (!cur) return moveRow(0);
    const st = stopsOf(cur.row);
    // Empty cells that only open the details are skipped (nothing to stand on). Each link is
    // its own stop: ⌘⏎ only opens a background tab when the link itself has focus.
    let i = st.indexOf(cur.stop);
    for (let k = i + delta; k >= 0 && k < st.length; k += delta) {
      if (!isBlankStop(st[k])) {
        i = k;
        break;
      }
    }
    // ← from the first cell goes to the sidebar; → stops at the last one (D080, DESIGN 60)
    if (st[i] === cur.stop) return delta < 0 ? toSidebar() : undefined;
    ui.nav[ui.tab].colKey = st[i].dataset.key;
    select(cur.row, st[i], true);
  }

  function isBlankStop(node) {
    return (
      (["panel", "lab-open"].includes(node.dataset.action) && !node.textContent.trim()) ||
      node.dataset.action === "td-done" // P9: To do's check is for the mouse; x marks done
    );
  }

  function rowItemId(row) {
    return row.dataset.parent || row.dataset.key;
  }

  function renderTab(focus) {
    pageOf(ui.tab).render(focus);
  }

  // A task's one row is on To do.
  function toTask(id) {
    closeFloating();
    td.open = null;
    ui.nav.todo.rowKey = clean(id);
    showTab("todo", true);
  }

  // Go to an item's row, loosening the search and lens only as far as needed.
  // Re-QA (DESIGN 50): a row a fold still hid (To do's done Skyward, a missed star: both under
  // Opportunities' "▸ 4 starred have passed") left the cursor on the first row; jumpToRow then
  // lists that fold, or loosens the rest step by step, until the row is on the page.
  function jumpTo(id) {
    const item = findItem(id);
    if (!item) return;
    if (isTask(item)) return toTask(id);
    pushUndo("jump");
    closeFloating();
    if (RESEARCH && isFacultyItem(item)) return goResearch(item);
    const tab = isFacultyItem(item) ? "people" : "deadlines";
    searchFor(tab);
    if (!searchPass(item)) $("search").value = "";
    if (tab === "people" && narrowing("people") && !inFocus(item))
      ui.narrow = false;
    if (!passTier(item)) ui.tier = "";
    ui.nav[tab].rowKey = clean(item.id);
    ui.nav[tab].colKey = DEFAULT_COL[tab];
    rerenderAll();
    if (!rowFor(tab, clean(item.id))) return jumpToRow(id, "", true); // one jump, one undo step
    showTab(tab, true);
  }

  // Background tab from the keyboard: a synthetic click carrying the platform's "open in
  // background" modifier. Browsers may treat untrusted modified clicks as a plain new tab
  // (pop-under protection); the trusted ways are ⌘/Ctrl+Enter on the focused link and
  // ⌘/Ctrl-click or middle-click with the mouse.
  function openInBackground(a) {
    if (DEMO && window.AtlrDemo.stops(a.href)) return; // it says that the address is invented
    a.dispatchEvent(
      new MouseEvent("click", {
        bubbles: true,
        cancelable: true,
        view: window,
        button: 0,
        metaKey: IS_MAC,
        ctrlKey: !IS_MAC,
      }),
    );
    say("Opened " + a.hostname + " in a new tab (background if your browser allows; " + MOD + "+Enter always does).");
  }

  function rowLink(row, st) {
    if (st && st.matches("a.stop")) return st;
    return row.querySelector('a.stop[data-action="link"]');
  }

  // The link a row's own column would show, whether or not the column has room: a lab's site or its one
  // leader's page, a person's lab or page, a program's page.
  function ownLink(item) {
    if (!item) return null;
    if (!isLab(item) && !isFacultyItem(item) && ui.tab === "deadlines")
      return TODO_CELLS.link(item).querySelector("a");
    const one = isLab(item) ? RS.soleLeader(item) : null;
    const url = isLab(item)
      ? item.url || (one && one.contact_url)
      : item.manual
        ? item.url
        : isFacultyItem(item)
          ? labLink(item) || item.contact_url
          : programUrl(item);
    return url ? link(url).querySelector("a") : null;
  }

  // v7 swapped the keys: x stars (it was not-for-me), d is not-for-me. Said once, the first
  // time either is pressed, then remembered in this browser.
  const KEYS_NOTICE = "atelier.notice.x-stars.v1";

  // v17 moved the page keys (Starred, Email list, Applications and Done became tabs) the same way.
  const PAGES_NOTICE = "atelier.notice.keys.v2";
  const PAGES_SAID =
    "Keys changed: 4 Status · 5 You · , Settings. Starred and Email list are tabs of Research, Applications a tab of To do (Done is its last section): { } switch tabs.";

  // Research took the place of People: g and p do something else there.
  const RESEARCH_NOTICE = "atelier.notice.research.v1";
  const RESEARCH_SAID =
    "Keys changed: Research lists labs; g steps through labs, people and everything, p shows what you starred, b lists best fit first.";

  // Shown once, briefly, at load to someone who already has saved state (they learned the old
  // keys); a first-time visitor never needs it. Both changes at once say both.
  function keysNotice() {
    const said = [];
    try {
      if (!localStorage.getItem(KEYS_NOTICE)) {
        localStorage.setItem(KEYS_NOTICE, "seen");
        said.push("Keys changed: x stars now; not doing moved to d.");
      }
      if (!localStorage.getItem(PAGES_NOTICE)) {
        localStorage.setItem(PAGES_NOTICE, "seen");
        said.push(PAGES_SAID);
      }
      if (RESEARCH && !localStorage.getItem(RESEARCH_NOTICE)) {
        localStorage.setItem(RESEARCH_NOTICE, "seen");
        said.push(RESEARCH_SAID);
      }
    } catch (e) {
      return;
    }
    if (said.length && !$("msg").textContent)
      sayBrief(said.join(" ").replace(/\. Keys changed:/g, ";"), 12000);
  }

  // A lab row's professors and its words ("Sedge Lab (2 professors)") for x and d on the lab:
  // the people drawn under it (renderPeople), never a trainee, a not-current or not-doing
  // member, or anyone the filters or a fold leave out.
  // A lab that does not name itself (a shared department home page, say) may join unrelated
  // people, so x and d on its row act on nobody: each professor is starred or hidden on its own.
  const UNNAMED_LAB_SAID =
    "This lab has no name of its own: open it and use x or d on each professor.";

  function labMembers(key) {
    const members = list(drawnLabs.get(key));
    const n = new Set(members.map((m) => personNameKey(m.title))).size;
    return {
      named: members.some(namedLab),
      ids: members.map((m) => clean(m.id)),
      label: labNameOf(members) + " (" + plural(n, "professor", "professors") + ")",
    };
  }

  // x or d on a row that is a group (a fold), not one thing: say so instead of doing nothing.
  function groupSaid(keys) {
    return (
      "This row is a group, not one " +
      (ui.tab === "applications"
        ? "application"
        : ui.tab === "email"
          ? "person" // P9 QA: every row there is a person
          : "person or program") +
      ": Enter opens it, then " +
      keys +
      " works on a row."
    );
  }
  // A letter that acts on one person, pressed on a lab row: one phrasing for n, r and s (P9 QA).
  const LAB_SAID = {
    n: "n writes a note on a person",
    r: "r rates a person",
    s: "s sets a person's status",
  };
  const labSaid = (key) => sayBrief(LAB_SAID[key] + ": Enter on the lab's name shows its people.");

  // The group label a row sits under (its class, such as "grp grp-starred"), or "" for none.
  function groupOfRow(row) {
    let r = row.previousElementSibling;
    while (r && !r.classList.contains("grp")) r = r.previousElementSibling;
    return r ? r.className : "";
  }

  // ---- one person, two rows (re-QA, DESIGN 50) --------------------------------------------
  //
  // The refresh joins two records of one name only on proof (an email, a page, a paper): a
  // common name with none stays two rows (one on each of two rosters, a star
  // on one). = on such a row says they are one person: the record
  // keeps the ids of all the rows (``same``, read by the dedupe as "you said so"), and the next
  // refresh folds them into one row, the star and notes following (merged_ids).
  //
  // Re-QA 4: ``same`` is a set that holds the row's own id too, so it names the whole join by
  // itself: after a fold the record moves to the id that survived (followFormerIds) and the
  // set still says the same, whichever row = was pressed on.
  //
  // Re-QA 2 and 3: which rows may be this person, and whether the refresh would join each one
  // ({id, apart}: null, or why it would not: "different emails"), is the dedupe's own answer,
  // shipped per row as ``namesakes``. The page only adds what you said since: it promises a
  // join when every two rows of the whole group have a null ``apart``. Data written before the
  // key makes no promise.
  function namesakesOf(item) {
    const near = new Map();
    for (const n of list(item.namesakes)) {
      const o = findItem(clean(n && n.id));
      if (o && o !== item && !o.manual && isFacultyItem(o)) near.set(o, near.get(o) || clean(n.apart));
    }
    return near; // row -> "" or why it is kept apart
  }

  const rowOfId = (id) => findItem(aliases.get(id) || id);
  const saysSame = (a, b) => list(store.rec(clean(a.id)).same).some((id) => rowOfId(id) === b);

  // The rows you said are one person with this one, through each other too; this row first.
  function saidGroup(item) {
    const group = [item];
    for (const a of group) // grows while it is walked
      for (const b of namesakesOf(a).keys())
        if (!group.includes(b) && (saysSame(a, b) || saysSame(b, a))) group.push(b);
    return group;
  }

  // Why the refresh would not make these rows one ("" when it does).
  function clashIn(rows) {
    for (let i = 0; i < rows.length; i++)
      for (let j = i + 1; j < rows.length; j++) {
        const near = namesakesOf(rows[i]);
        const why = near.has(rows[j]) ? near.get(rows[j]) : "different names";
        if (why) return why;
      }
    return "";
  }

  // What = does on a row: ``said`` (its group so far), ``apart`` (row -> why it cannot join),
  // ``joins`` (the rows = adds, with what you said of them) and ``clash`` (the rows it could
  // add cannot be one person with each other, so = picks none; or the group itself clashes).
  function sameState(item) {
    const said = saidGroup(item);
    const near = namesakesOf(item);
    const apart = new Map();
    const all = new Set(said);
    for (const o of near.keys()) {
      if (said.includes(o)) continue;
      const group = Array.from(new Set(said.concat(saidGroup(o))));
      const c = clashIn(group);
      if (c) apart.set(o, near.get(o) || c + " with a row you joined");
      else if (said.length === 1) group.forEach((x) => all.add(x));
    }
    const clash = clashIn(Array.from(all));
    return { said, near, apart, clash, joins: clash ? [] : Array.from(all).filter((o) => !said.includes(o)) };
  }

  // Undo takes this row out of what you said, and nothing else: its record keeps only its own
  // ids (earlier joins already folded into it), the other rows' records lose only its ids. An
  // id that is no row now stays with the others when they name it too, or its return would
  // join them again.
  function takeOut(item, said) {
    const others = said.filter((a) => a !== item);
    const held = new Set(others.flatMap((a) => list(store.rec(clean(a.id)).same)));
    const keep = (a, id) => {
      const row = rowOfId(id);
      return a === item ? row === item || (!row && !held.has(id)) : row !== item;
    };
    for (const a of said) {
      const id = clean(a.id);
      const same = list(store.rec(id).same);
      const left = same.filter((o) => keep(a, o));
      if (left.length < same.length)
        store.edit(id, (r) => {
          r.same = left.some((o) => o !== id) ? left : []; // its own id alone says nothing
        });
    }
  }

  // The other rows of the group that stay joined to each other when = takes this one out.
  const stayJoined = (item, said) =>
    said.filter(
      (a) =>
        a !== item &&
        said.some((b) => b !== a && b !== item && (saysSame(a, b) || saysSame(b, a))),
    ).length;

  // The first of these messages that fits the line (the last one if none does): the end, what
  // the refresh does and how to undo, is never what the ellipsis takes.
  function sayFitting(texts) {
    const line = $("msg");
    for (const t of texts) {
      say(t);
      if (line.scrollWidth <= line.clientWidth) return;
    }
  }

  const sameLabel = (t) =>
    clean(t.title) + " · " + (deptLabel(t) || clean(list(t.sources)[0] || "") || "no department");

  function toggleSame() {
    const cur = current();
    if (!cur) return;
    if (cur.row.dataset.lab || isLab(findItem(rowItemId(cur.row))))
      return sayBrief("=: on a person's row; Enter on the lab's name shows its people.");
    const item = findItem(rowItemId(cur.row));
    if (!item || item.manual || !isFacultyItem(item))
      return sayBrief("= says two rows of one name are one person: put the cursor on a person.");
    const { said, near, apart, clash, joins } = sameState(item);
    const name = clean(item.title);
    const on = said.length > 1;
    if (!on && clash)
      return say(
        "= joins none: rows it could join clash (" +
          clash +
          "). i lists them; press = on the one that is " +
          name +
          ".",
      );
    if (!on && !joins.length)
      return sayBrief(
        near.size
          ? "=: the refresh keeps " + name + "'s rows apart (" + Array.from(apart.values())[0] + "), so = cannot join them."
          : Array.isArray(item.namesakes)
            ? "=: no other row has " + name + "'s name, nothing to join."
            : "=: the next refresh works out which rows may be " + name + "; press = after it.",
      );
    pushUndo(on ? "two people" : "one person");
    const stay = on ? stayJoined(item, said) : 0;
    if (on) takeOut(item, said);
    else
      store.edit(clean(item.id), (r) => {
        const ids = [item].concat(joins).map((o) => clean(o.id));
        r.same = Array.from(new Set(r.same.concat(ids))).slice(0, MAX_MOVED);
      });
    rerenderLists();
    restore(true);
    renderDetail();
    if (on)
      return say(
        name +
          ": " +
          (stay
            ? "this is its own row again; " + stay + " other rows stay joined."
            : (said.length === 2 ? "two" : said.length) + " people again; this join is gone."),
      );
    const one = joins.length === 1;
    const then =
      ": one person. The next refresh folds the " +
      (one ? "two" : joins.length + 1) +
      " rows; until then = undoes.";
    sayFitting([
      name + " and " + joins.map(sameLabel).join(" and ") + then,
      name + " and " + (one ? "the other row" : joins.length + " other rows") + " in the panel" + then,
    ]);
  }

  // The panel's block on a row the dedupe reads as maybe one person with another: which rows
  // (a jump to each), what the refresh does with each, and what = does.
  function sameBlock(item) {
    if (item.manual) return null;
    const { said, near, apart, clash, joins } = sameState(item);
    if (!near.size) return null;
    const on = said.length > 1;
    const stay = stayJoined(item, said);
    const undoes = stay ? "= takes this row out; " + stay + " other rows stay joined." : "= undoes.";
    const rows = Array.from(near.keys());
    const mixed = rows.length > 1;
    const where = (t) =>
      sameLabel(t) +
      (apart.has(t)
        ? " · kept apart: " + apart.get(t)
        : mixed && said.includes(t)
          ? " · you said one person"
          : mixed && joins.includes(t)
            ? " · = joins it"
            : "");
    const box = el("div");
    box.appendChild(lines(rows.map((o) => jumpButton(o.id, where))));
    box.appendChild(
      el(
        "p",
        "d-note",
        on
          ? clash
            ? "You said they are one person, but the refresh keeps them apart (" + clash + "). " + undoes
            : "You said they are one person: the next refresh folds " +
              (said.length === 2 ? "the two" : "the " + said.length) +
              " rows into one, your star and notes with it. " + undoes
          : clash
            ? "These cannot all be one person (" + clash + "), so = joins none from here. Go to the one that is this person, and press = there."
            : joins.length
              ? "The refresh could not prove they are one person (no shared email, page or paper). = says they are; the next refresh folds " +
                (joins.length === 1 ? "the two" : "the " + (joins.length + 1)) +
                " rows into one."
              : "The refresh keeps them apart (" + apart.values().next().value + "): = cannot join them.",
      ),
    );
    return sec(mixed ? "Other rows that may be this person" : "Another row that may be this person", box);
  }

  function toggleStar() {
    const cur = current();
    if (!cur || ui.tab === "coverage") return;
    // from the details, as their own "x star": they stay on their record, also when its copy in the
    // Starred section goes
    const shown = inDetail() && (onResearch() || ui.tab === "deadlines") ? findItem(rowItemId(cur.row)) : null;
    if (shown) return markRecord(clean(shown.id), "star");
    if (onResearch()) return starResearch(cur);
    if (cur.row.dataset.lab) return starLab(cur);
    const id = rowItemId(cur.row);
    const item = findItem(id);
    if (!item) return sayBrief(groupSaid("x or d"));
    pushUndo("star");
    store.edit(id, (r) => {
      r.star = !r.star;
      r.star_at = new Date().toISOString(); // the toggle time, starring or not
    });
    const on = store.rec(id).star;
    // P9: if the row moves (out of Starred, or into it), the cursor goes to the row that
    // followed it, so a second x stars the next row down, never the one above.
    const nav = ui.nav[ui.tab];
    const name = clean(isFacultyItem(item) ? item.title : displayTitle(item));
    // D082: the x and the Starred section say it; no line on the page, on any page
    clearBrief();
    saySr((on ? "Starred " : "Unstarred ") + name + ".");
    if (ui.tab === "deadlines") return redrawStarred(cur.row.dataset.key, true);
    const old = navRows();
    const before = old.indexOf(cur.row);
    const was = groupOfRow(cur.row);
    const key = cur.row.dataset.key;
    nav.rowKey = key;
    rerenderLists();
    const now = navRows();
    const after = now.findIndex((r) => r.dataset.key === key);
    // P9 QA: the first row starred keeps index 0 but gains a Starred label above it, so a move
    // is a new index or a new group (with the pin off it stays put in both)
    const regrouped = after >= 0 && groupOfRow(now[after]) !== was;
    if (after !== before || regrouped) {
      const keys = new Set(now.map((r) => r.dataset.key));
      const next =
        old.slice(before + 1).find((r) => keys.has(r.dataset.key)) ||
        old.slice(0, before).reverse().find((r) => keys.has(r.dataset.key));
      nav.rowKey = next ? next.dataset.key : null;
      nav.rowIndex = before;
    }
    restore(true);
  }

  // DESIGN 53, 57: draw the list after a star changed, on Opportunities and on Research. Starring
  // moves no row of the table: the section above it grows or shrinks, the list scrolls by as much,
  // and the cursor stays. A row that is gone gives it to the next one (starred.js, nextKey).
  function redrawStarred(key, focus) {
    const nav = ui.nav[ui.tab];
    const keys = () => navRows().map((r) => r.dataset.key);
    const before = keys();
    const at = Math.max(0, before.indexOf(key));
    nav.rowKey = key;
    nav.rowIndex = at;
    STARRED.keepPlace($("views"), key, () => {
      rerenderLists();
      fitFoot(true); // the box ends where a row ends before the list is scrolled in it
    });
    const after = keys();
    const left = new Set(after);
    nav.rowKey =
      STARRED.nextKey(before, key, after) ||
      before.slice(at + 1).find((k) => left.has(k)) ||
      before.slice(0, at).reverse().find((k) => left.has(k)) ||
      null;
    restore(focus);
  }

  // x on a lab row stars every professor in it (or unstars them all when all are starred):
  // one undo step and one save.
  function starLab(cur) {
    const lab = labMembers(cur.row.dataset.lab);
    if (!lab.ids.length) return;
    if (!lab.named) return sayBrief(UNNAMED_LAB_SAID);
    const on = !lab.ids.every((x) => store.rec(x).star);
    pushUndo("star");
    const at = new Date().toISOString();
    // only the professors whose star changes: one already starred keeps its star date
    for (const x of lab.ids.filter((y) => store.rec(y).star !== on))
      store.edit(x, (r) => {
        r.star = on;
        r.star_at = at;
      });
    keepPlace(cur);
    rerenderLists();
    restore(true);
    clearBrief();
    saySr((on ? "Starred " : "Unstarred ") + lab.label + ".");
  }

  // ---- v18: Not doing ---------------------------------------------------------------------
  //
  // Any row can be marked as one you are not doing: d on any row (a
  // person, a program, a to-do, an application, a Due soon row) marks it not doing. Stored as
  // `nfm` (v7's "not for me"), so saved state and exports keep working. The row leaves its group
  // for a folded "Not doing (N)" section at the foot of its page (Enter or → lists them); on To
  // do it is finished as "skipped" in the Done section; on Applications its group is "Not
  // applying". It wins over a star, leaves Due soon and the counts, and d or ⌘Z undoes it.
  // ``group``: ids that are equals (a lab's professors) are not doing unless every one already
  // is; otherwise the first id (a listing before its kit) decides.
  function setNotDoing(ids, name, group) {
    pushUndo("not doing");
    const on = group ? !ids.every((x) => store.nfm(x)) : !(store.nfm(ids[0]) || EVENTS.off(findItem(ids[0])));
    const at = new Date().toISOString(); // the toggle time, either way
    for (const x of new Set(ids.flatMap((i) => EVENTS.marked(i, !on))))
      store.edit(x, (r) => {
        r.nfm = on;
        r.nfm_at = at;
      });
    notDoingSaid(on, name);
    return on;
  }

  function notDoingSaid(on, name) {
    // no "again" or "undoes" in a message (v7b): d and ⌘Z are on the keys sheet
    const where =
      ui.tab === "todo"
        ? "Not doing · moved to Done, marked skipped"
        : ui.tab === "applications"
          ? "Not applying · moved to Not applying at the bottom"
          : "Not doing · moved to Not doing at the bottom";
    sayBrief(on ? where : "Back in its place");
    saySr((on ? "Not doing: " : "Back in its place: ") + (name || ""));
  }

  // the cursor keeps its place in the list when its row leaves it
  function keepPlace(cur) {
    const nav = ui.nav[ui.tab];
    nav.rowIndex = navRows().indexOf(cur.row);
    nav.rowKey = null;
  }

  // d on a table row (People, Starred, Email list, Opportunities)
  function toggleNfm() {
    const cur = current();
    if (!cur || ui.tab === "coverage") return;
    if (onResearch()) return notDoingResearch(cur);
    if (cur.row.dataset.lab) {
      // d on a lab: the whole lab is not doing (or back, when it already was)
      const lab = labMembers(cur.row.dataset.lab);
      if (!lab.ids.length) return;
      if (!lab.named) return sayBrief(UNNAMED_LAB_SAID);
      keepPlace(cur);
      const on = setNotDoing(lab.ids, lab.label, true);
      sayBrief(
        on
          ? "Not doing: " + lab.label + " · moved to Not doing at the bottom"
          : "Back in its place: " + lab.label,
      );
      rerenderLists();
      restore(true);
      return;
    }
    const id = rowItemId(cur.row);
    const item = findItem(id);
    if (!item) return sayBrief(groupSaid("x or d"));
    keepPlace(cur);
    setNotDoing([id], clean(item.title));
    rerenderLists();
    restore(true);
  }

  // The Not doing section is listed when you asked for it, and under a search.
  function notDoingShown(tab) {
    return Boolean(ui.ndOpen[tab]) || words().length > 0;
  }

  // The fold row of a page's Not doing section; `label` is "Not applying" on Applications.
  function notDoingFold(tab, n, ncols, label) {
    const isOpen = notDoingShown(tab);
    const what = (label || "Not doing") + " (" + n + ")";
    const tr = foldLine("notdoing", "nd-fold", isOpen, what, ncols);
    tr.classList.add("nd-fold");
    return tr;
  }

  function toggleNotDoing(want) {
    const t = ui.tab;
    const now = notDoingShown(t);
    if (want != null && want === now) return false;
    ui.ndOpen[t] = !now;
    ui.nav[t].rowKey = "fold:notdoing";
    if (t === "todo") renderTodo(true);
    else if (t === "applications") renderApps(true);
    else {
      drawList(t);
      restore(true);
    }
    return true;
  }

  // → on a folded Not doing row lists it, ← on a listed one folds it
  function notDoingKey(delta) {
    const cur = current();
    if (!cur || cur.stop.dataset.action !== "nd-fold") return false;
    toggleNotDoing(delta > 0);
    return true;
  }

  // d on a To do row (or a Done row): the to-do itself, a kit by its own record
  // D086: every open row takes d, a kit with its program (as on Applications); only what is
  // really finished refuses it (a kit used to refuse as "finished already" while it was open).
  function todoNotDoing() {
    const cur = current();
    if (!cur) return;
    const key = cur.row.dataset.key;
    const e = entryOf(key) || doneEntries().find((x) => x.key === key);
    if (!e) return sayBrief(LINE_SAID);
    if (e.group === "people" || (e.group === "apply" && (e.kind !== "kit" || (e.done && !e.skipped))))
      return sayBrief("Finished already: d works on it in Applications or Research.");
    keepPlace(cur);
    if (e.kind === "follow") {
      // the person stays: it is this reminder you are not doing
      setFollow(e.id, "off", "follow-up off");
      sayBrief("No more follow-up reminders for them");
    } else setNotDoing(entryIds(e), e.title);
    rerenderLists();
  }
  const LINE_SAID = "This row is a line, not one thing to do: Enter opens it.";

  // The records behind a to-do: a kit and its program are one thing. The one already marked not
  // doing first, as the first decides (setNotDoing), so d on such a row always brings it back.
  const pairIds = (ids) =>
    Array.from(new Set(ids.filter(Boolean))).sort((a, b) => Number(store.nfm(b)) - Number(store.nfm(a)));
  const entryIds = (e) => pairIds([e.listing, e.id]);

  // d on an Applications row: the listing and its kit together
  function appsNotDoing() {
    const cur = current();
    const e = cur ? appsEntryOf(cur.row.dataset.key) : null;
    if (!e) return;
    keepPlace(cur);
    setNotDoing(pairIds([e.id, e.kitId]), e.title);
    rerenderLists();
  }

  // D137: x on a suggestion takes it: starred, so it is yours and stands above. The focus goes to
  // the suggestion after it. What is yours already says so.
  function dueAccept(node) {
    if (!node.classList.contains("due-row")) return;
    if (node.dataset.kind !== "opp")
      return sayBrief("This one is yours already: x takes a suggestion from Closing this week.");
    const id = node.dataset.key;
    const stops = dueStops();
    const after = stops.slice(stops.indexOf(node) + 1).find((n) => n.dataset.kind === "opp");
    pushUndo("star");
    store.edit(id, (r) => {
      r.star = true;
      r.star_at = new Date().toISOString();
    });
    clearBrief();
    saySr("Starred " + node.querySelector(".due-title").textContent + ".");
    const cur = ui.tab === "deadlines" ? current() : null;
    if (cur) redrawStarred(cur.row.dataset.key, false);
    else rerenderLists();
    const again = after && dueStops().find((n) => n.dataset.key === after.dataset.key);
    if (again) again.focus();
    else if (dueStops().length && !dueStops().includes(document.activeElement)) dueStops()[0].focus();
  }

  // d on a Due soon row: the thing behind it; the focus stays in the list
  function dueNotDoing(node) {
    if (!node.classList.contains("due-row")) return;
    const key = node.dataset.key;
    let ids = [key];
    if (node.dataset.kind === "todo") {
      const e = entryOf(key);
      if (e) ids = entryIds(e);
    } else if (node.dataset.kind === "app") {
      const e = appsEntries().find((x) => x.key === key);
      if (e) ids = pairIds([e.id, e.kitId]);
    }
    const name = node.querySelector(".due-title").textContent.replace(/^↩ /, "");
    setNotDoing(ids, name);
    rerenderLists();
  }

  function act(row, st) {
    const action = st.dataset.action || "";
    const id = rowItemId(row);
    if (action === "star") toggleStar();
    else if (action === "cov-open") {
      const a = rowLink(row, st);
      if (a) openInBackground(a);
      else say("This list has no page to open.");
    } else if (action === "panel") openDetails();
    else if (action === "link") {
      if (st.matches("a")) openInBackground(st);
    } else if (action === "rs-head" || action === "rs-fold") turnResearch(0);
    else if (action === "rs-people") setSee("people");
    else if (action === "level" && onResearch()) stepLevel({ row, stop: st });
    else if (action === "level" || action === "app") cycleStatus(id, action);
    else if (action === "done") toggleDone();
    else if (action === "setting") cycleSetting(id);
    else if (action === "weight") cycleWeight(id);
    else if (action === "area-add") openAreaDialog("new");
    else if (action === "area-avoid") openAreaDialog("avoid");
    else if (action === "lab-toggle") toggleLab(row.dataset.lab);
    else if (action === "lab-open") openLab();
    else if (action === "td-done") toggleTodoDone(id);
    else if (action === "td-open") enterTodo(entryOf(id));
    else if (action === "fans") showFans(id);
    else if (action === "note") openNote(row, st);
    else if (action === "docs") copyForDocs(findItem(id), "cell");
    else if (action === "address") copyAddress(st.dataset.address, st.dataset.found);
    else if (action === "jump") jumpTo(st.dataset.target);
    else if (action === "learned-undo" || action === "learned-again") LEARNED.flip();
    else if (action === "done-open") openDone(row.dataset.key);
    else if (action === "nd-fold") toggleNotDoing();
    else if (action === "to-email") showTab("email", true);
    else if (action === "done-more") {
      td.doneAll = !td.doneAll;
      ui.nav.todo.rowKey = "fold:done";
      renderTodo(true);
    }
    else if (action === "apps-stage") advanceApp(row.dataset.key);
    else if (action === "apps-kit") openAppKit(row.dataset.key);
    else if (action === "fold") toggleFold();
    else if (action === "fold-dl") toggleDlFold(row.dataset.key.slice(5));
    else if (action === "fold-star") toggleStarPast();
    else if (action === "fold-worth") toggleWorthFold(row.dataset.key);
    else if (action === "fold-out") toggleOutside();
    else if (action === "fold-cant") toggleCant();
    else if (action === "fold-missed") {
      ui.missedOpen = !ui.missedOpen;
      ui.nav.applications.rowKey = "fold:missed";
      renderApps(true);
    }
    else if (action === "fold-loose") toggleLoose();
  }

  // ``after``: a change made in the same undo step (Applications keeps a kit's To do mark in step)
  function setStatus(id, kind, value, focus, after) {
    const names = kind === "level" ? LEVELS : APPS;
    pushUndo(kind === "level" ? "status" : "application status");
    store.edit(id, (r) => {
      r[kind] = value;
      if (value) r.dates[value] = new Date().toISOString();
      for (const n of names.slice(names.indexOf(value) + 1)) delete r.dates[n]; // no stale later dates
    });
    if (after) after();
    const word = (kind === "app" ? APP_WORDS : OUT_WORDS)[value] || value;
    say(value ? "Marked " + word + "." : "Status cleared.");
    rerenderLists();
    restore(focus);
  }

  function cycleStatus(id, kind) {
    if (ui.tab === "email" && kind === "level") return advanceEmail(id);
    // A program steps through the panel's own buttons (not started → working → submitted →
    // result), from the stage the page shows: yours, else its kit's, else the data's.
    const item = kind === "app" ? findItem(id) : null;
    if (item)
      return setProgramStage(id, nextStage(liveStage(item), clearedStage(item)), true);
    const names = kind === "level" ? LEVELS : APPS;
    const i = names.indexOf(store.rec(id)[kind]);
    setStatus(id, kind, i + 1 < names.length ? names[i + 1] : "", true);
  }

  // "your x" on a program: Starred, narrowed to the starred people who list it (Esc clears).
  function showFans(id) {
    const item = findItem(id);
    const fans = item ? starredRoutes(item) : [];
    if (!fans.length) return openDetails();
    pushUndo("show starred people");
    ui.only = {
      ids: new Set(fans.map((f) => clean(f.id))),
      label: displayTitle(item),
    };
    ui.nav.starred.rowKey = null;
    ui.nav.starred.rowIndex = 0;
    renderPeople("starred", false);
    showTab("starred", true);
  }

  function clearOnly(focus) {
    if (!ui.only) return false;
    ui.only = null;
    renderPeople("starred", false);
    renderToolbar();
    if (ui.tab === "starred") restore(focus);
    return true;
  }

  function toggleTalks() {
    pushUndo("talks");
    ui.talks = !ui.talks;
    say(
      ui.talks
        ? "Talks on your topic-filter topics and every campus event ahead are listed (t hides them)."
        : "Talks and later campus events hidden.",
    );
    renderDeadlines(false);
    renderToolbar();
    restore(true);
  }

  function toggleFirstYear() {
    pushUndo("firstYear");
    ui.firstYear = !ui.firstYear;
    say(
      ui.firstYear
        ? "Only rows that say first-years can apply (y shows all)."
        : "All rows shown.",
    );
    renderDeadlines(false);
    renderToolbar();
    restore(true);
  }

  function togglePanel(force) {
    const open = force == null ? !ui.panel : force;
    if (open === ui.panel) {
      if (open) renderDetail();
      return;
    }
    ui.panel = open;
    $("detail").hidden = !open;
    document.body.classList.toggle("with-panel", open);
    // The panel itself is CSS. relayout redraws the table only when the narrower (or wider)
    // space changes which columns fit, and then reuses every row it already built. Once: a second
    // time, a moment later, would take the list back to the cursor from where you scrolled meanwhile.
    viewsW = $("views").clientWidth;
    relayout(true);
    if (open) renderDetail();
  }

  // Re-render the list only when the space it has changes which columns fit. The panel
  // opening or closing mostly changes no column, so it is CSS alone. Pages not on screen
  // check the same thing when they are shown.
  function relayout(focus) {
    const t = ui.tab;
    if (t === "applications") renderApps(false); // its columns follow the width too
    if (LIST_TABS.includes(t) && fitKeys(t) !== ui.fit[t]) drawList(t);
    renderToolbar(); // the short labels and the strip's fit follow the width
    renderKeys(); // the footer drops or regains whole hints
    restore(focus);
  }

  // ---- v17: the tab row of a page with tabs (People: All · Starred · Email list; To do:
  // To do · Applications · Done). One quiet row above the toolbar, only on those pages; the
  // toolbar's page title steps aside there (still read out) so the row is the title. The row is
  // a header row like the toolbar: ← → between tabs, Enter opens one, { } step from anywhere.
  function buildSubtabs() {
    // the tabs' own list: the right-hand group (⋯, the count) ends the row beside it, P6, and a
    // tablist holds only tabs
    const row = $("subtab-list");
    for (const p of PAGES) {
      if (familyTabs(p.id).length < 2) continue;
      const b = el("button", "subtab tb");
      b.type = "button";
      b.id = "subtab-" + p.id;
      b.dataset.page = p.id;
      b.setAttribute("role", "tab");
      b.setAttribute("aria-controls", "panel-" + p.id);
      b.append(el("span", "subtab-name", p.tabLabel || p.label), el("span", "subtab-n"));
      b.hidden = true;
      b.addEventListener("click", () => {
        const kept = document.activeElement === b;
        showTab(p.id, !kept);
        if (kept) $("subtab-" + p.id).focus();
      });
      row.appendChild(b);
    }
  }

  function renderSubtabs() {
    if (!ui.tab) return;
    const fam = familyTabs(ui.tab);
    const on = fam.length > 1;
    $("subtabs").hidden = !on;
    $("page-title").classList.toggle("sr-only", on);
    for (const b of $("subtabs").querySelectorAll(".subtab")) {
      const id = b.dataset.page;
      b.hidden = !on || familyOf(id) !== familyOf(ui.tab);
      if (b.hidden) continue;
      const cur = id === shownTab();
      b.classList.toggle("active", cur);
      b.setAttribute("aria-selected", cur ? "true" : "false");
      // the first tab's count is already in the sidebar
      b.lastChild.textContent = id === familyOf(id) ? "" : pageOf(id).count();
    }
  }

  // p, or the word itself: only the Starred section, and back to everything.
  function toggleSeeStarred(focus) {
    pushUndo("see starred");
    const cur = current();
    const key = cur ? cur.row.dataset.key : "";
    ui.oppSee = ui.oppSee === "starred" ? "everything" : "starred";
    const nav = ui.nav.deadlines;
    // the same program: its copy in the section, or its row in the table
    nav.rowKey =
      ui.oppSee === "starred" && key && !STARRED.isCopy(key) ? STARRED.copyKey(key) : key || null;
    nav.rowIndex = 0;
    renderDeadlines(false);
    renderToolbar();
    restore(focus);
  }

  // { and }: the previous or next tab of this page; the ends stay put, like ⌘↑ ⌘↓.
  function stepSubtab(delta) {
    const fam = familyTabs(ui.tab).map((p) => p.id);
    if (fam.length < 2) return false;
    const i = fam.indexOf(shownTab());
    const t = fam[Math.max(0, Math.min(fam.length - 1, i + delta))];
    const inRow = document.activeElement && document.activeElement.closest("#subtabs");
    const inSide = document.activeElement && document.activeElement.closest("#pages");
    if (t !== shownTab()) showTab(t, !inRow && !inSide);
    if (inRow) $("subtab-" + shownTab()).focus();
    return true;
  }

  // The tab on screen: ui.tab, or "funded" for Opportunities in its funded mode.
  function shownTab() {
    return ui.tab === "deadlines" && ui.funded ? "funded" : ui.tab;
  }

  function showTab(name, focus) {
    closeCompare();
    // v18: Done is the To do page's last section; its old address scrolls there
    if (name === "done") {
      name = "todo";
      td.toDone = true;
    }
    // v19: Funded is Opportunities in its funded mode (one table, one set of keys)
    let modeChanged = false;
    if (name === "funded" || name === "deadlines") {
      const want = name === "funded";
      name = "deadlines";
      if (want !== ui.funded) {
        ui.funded = want;
        ui.nav.deadlines.rowKey = null;
        ui.nav.deadlines.rowIndex = 0;
        modeChanged = true;
      }
    }
    closeFloating();
    if (ui.panel && name !== ui.tab) {
      // the details are closed on a new page and open with Enter
      ui.panel = false;
      $("detail").hidden = true;
      document.body.classList.remove("with-panel");
    }
    if (name !== "starred" && ui.only) {
      ui.only = null;
      renderPeople("starred", false);
    }
    searchFor(name);
    ui.tab = name;
    clearBrief();
    pick.keys = new Set();
    pick.anchor = null;
    for (const t of TABS) {
      const on = t === name;
      // a tab's sidebar entry is its parent's: People stays marked on Starred; Coverage's is
      // the page it opens from, Settings (DESIGN 50)
      const side = t === familyOf(name) || t === pageOf(name).stand;
      $("tab-" + t).setAttribute("aria-selected", side ? "true" : "false");
      $("tab-" + t).classList.toggle("active", side);
      panel(t).hidden = !on;
    }
    document.body.dataset.tab = name;
    $("search-wrap").hidden = !pageOf(name).search;
    if (location.hash !== "#" + slugOf(shownTab()))
      window.history.replaceState(null, "", "#" + slugOf(shownTab()));
    renderKeys();
    renderToolbar();
    // D195: without a list there is nothing to draw and no count to give; the page keeps the
    // sentence noData put there (Status, You and Settings have their own data and still work)
    if (!data && !["status", "you", "settings"].includes(name)) return restore(focus);
    if (modeChanged) {
      renderDeadlines(false);
      if (WORTH.on()) renderStrip(); // each tab counts its own rows under the line
    }
    // P6: a list drawn just now (its first visit) has its count only now; the strip and the
    // right-hand group say it at once, not on the next redraw
    if (drawStale(name, false)) renderStrip();
    if (name === "todo") {
      renderTodo(focus);
      loadKits();
    }
    if (name === "status") {
      renderStatus(focus);
      loadStatus();
    }
    if (name === "settings") renderSettings(focus);
    if (name === "applications") {
      renderApps(focus);
      loadKits();
    }
    if (name === "you") {
      renderYou(focus);
      loadMe();
      loadWriting();
    }
    restore(focus);
    if (ui.panel) renderDetail();
  }

  let lastSearch = "";

  // DESIGN 67: each page of the sidebar keeps its own search; its tabs share one. The box holds the
  // text of ``searchPage``, the other pages' texts wait here with the terms found by meaning. A page
  // with no box has no search.
  const searches = new Map();
  let searchPage = "people";
  const searchElsewhere = (page) => searches.get(page) || { text: "", meaning: null };
  function searchFor(name) {
    const page = familyOf(name);
    if (page === searchPage) return;
    const box = $("search");
    const mine = searchElsewhere(page);
    // an answer still on its way is not waited for: the page it was asked on is left
    const meaning = ui.meaning && ui.meaning.status === "loading" ? null : ui.meaning;
    searches.set(searchPage, { text: box.value, meaning });
    if (box.value !== mine.text) for (const t of familyTabs(searchPage)) if (LIST_TABS.includes(t.id)) stale.add(t.id);
    searchPage = page;
    box.value = lastSearch = mine.text;
    searchFrom = null;
    searchSession = false;
    if (ui.meaning !== mine.meaning) {
      ui.meaning = mine.meaning;
      rowEpoch++;
      renderMeaning();
    }
    syncSearchHint();
  }
  // Whether a list that is not on screen can be drawn now: its page has the search of this one.
  function sameSearch(t) {
    const page = familyOf(t);
    return page === searchPage || (!ui.meaning && !searchElsewhere(page).meaning && searchElsewhere(page).text === $("search").value);
  }

  // The list pages draw only when they are on screen. A change marks the others stale; each
  // is drawn the next time it is shown, or earlier in an idle moment (see drawStaleLater), so
  // starring a row costs one table, not four.
  const LIST_TABS = ["people", "starred", "email", "deadlines", "new"];
  const stale = new Set(LIST_TABS);
  let idleHandle = 0;

  function drawList(t) {
    if (t === "deadlines") renderDeadlines(false);
    else if (t === "new") renderNew(false);
    else if (t === "email") renderEmail(false);
    else renderPeople(t, false);
    stale.delete(t);
    if (activeMeaning() && t === ui.tab) untintClipped(t);
  }

  // A highlighted match cut by the column's "…" would carry its tint and underline under the
  // ellipsis: the marks that reach the clipped edge are drawn plain.
  function untintClipped(t) {
    for (const td of panel(t).querySelectorAll("td.research")) {
      if (td.scrollWidth <= td.clientWidth) continue;
      const edge = td.getBoundingClientRect().right;
      for (const m of td.querySelectorAll("mark"))
        if (m.getBoundingClientRect().right >= edge - 2)
          m.classList.add("clipped");
    }
  }

  // What a table was laid out with: each column and its width. A narrower page can keep every
  // column and still change their widths, so the keys alone are not enough.
  function fitSig(cols) {
    return cols
      .map((c) => c.key + ":" + (c.w || 0) + ":" + (c.min || 0))
      .join(",");
  }

  // The columns that fit this page at the current width, in the form drawList stores.
  function fitKeys(t) {
    // Research shares its width out itself: it is drawn again when the room for it changes
    if (RESEARCH && (t === "people" || t === "starred")) return tableWidth() + ":" + ui.panel;
    const cols =
      t === "new"
        ? fitColumns(NEW_COLS, tableWidth())
        : t === "email"
          ? emailCols(emailStarred())
          : fitColumns(
            colsFor(t),
            tableWidth(),
            sortKind(t),
            t === "deadlines" ? todoView().visible : peopleRows(t),
          );
    return fitSig(cols);
  }

  function drawStale(t, focus) {
    if (!LIST_TABS.includes(t)) return false;
    if (!stale.has(t) && fitKeys(t) === ui.fit[t]) return false;
    drawList(t);
    if (ui.tab === t) restore(focus);
    return true;
  }

  function drawStaleLater() {
    if (idleHandle || !stale.size) return;
    const run = (deadline) => {
      idleHandle = 0;
      const next = LIST_TABS.find((t) => stale.has(t) && t !== ui.tab && sameSearch(t));
      if (!next) return;
      if (!deadline || deadline.didTimeout || deadline.timeRemaining() > 8)
        drawList(next);
      drawStaleLater();
    };
    idleHandle =
      typeof requestIdleCallback === "function"
        ? requestIdleCallback(run, { timeout: 2000 })
        : setTimeout(run, 50);
  }

  function rerenderLists() {
    lastSearch = $("search").value;
    // typing (or anything else that changes the box) leaves search by meaning
    if (ui.meaning && ui.meaning.query !== SMART.normalize(lastSearch)) {
      ui.meaning = null;
      rowEpoch++;
      renderMeaning();
    }
    for (const t of LIST_TABS) {
      if (t === ui.tab) drawList(t);
      else stale.add(t);
    }
    if (ui.tab === "todo") renderTodo(false);
    if (ui.tab === "applications") renderApps(false);
    if (comparing) comparing.redraw(false);
    renderToolbar();
    drawStaleLater();
  }

  // After the saved state changed under the page (undo, a merge, the server's copy): the
  // lenses may have changed too.
  function rerenderAll() {
    const had = panel(ui.tab).contains(document.activeElement);
    hitCache.clear();
    rowEpoch++;
    tierCache.clear();
    rowEpoch++;
    compiled.clear();
    setFocusList(ui.focus.filter((id) => lenses.list.some((l) => l.id === id)));
    rerenderLists();
    // the Status page lists saved items that match nothing: it follows the saved state
    if (ui.tab === "status") renderStatus(false);
    // the server's answers arrive after the first draw: a cursor already in the page stays focused
    if (had && !panel(ui.tab).contains(document.activeElement)) restore(true);
  }

  // The modal forms. Each cancels on Esc wherever focus is (the help sheet is handled
  // first in onKey, the menu and the note editor are not modal).
  function openDialog() {
    if (!$("entry").hidden)
      return { cancel: closeEntry, first: () => $("entry-title") };
    if (!$("lens-dialog").hidden)
      return { cancel: closeLensEditor, first: () => $("lens-name") };
    if (!$("area-dialog").hidden)
      return { cancel: closeAreaDialog, first: () => ($("area-list-field").hidden ? $("area-name") : $("area-list")) };
    if (!$("you-dialog").hidden)
      return { cancel: () => closeYou(false), first: () => $("you-text") };
    if (!$("jump").hidden)
      return { cancel: () => closeJump(true), first: () => $("jump-input") };
    return null;
  }

  function isHelpOpen() {
    return !$("help").hidden;
  }

  // P2 (DESIGN.md 34): the sheet is grouped by page in sidebar order and opens on the group of
  // the page you are on, its heading under the cursor; the groups above stay a scroll away.
  const HELP_GROUP = {
    people: "people",
    starred: "people",
    email: "people",
    todo: "todo",
    applications: "todo",
    done: "todo",
    deadlines: "deadlines",
    funded: "deadlines",
    status: "status",
    you: "you",
    settings: "settings",
    coverage: "settings",
  };

  // The stage words as Settings names them (renames and your own statuses included), in the
  // order s steps through them.
  function helpStageWords() {
    const app = APP_CYCLE.map((v) => APP_WORDS[v] || v);
    const out = LEVELS.map((v) => OUT_WORDS[v] || v);
    for (const node of $("help-box").querySelectorAll("[data-words]"))
      node.textContent = (node.dataset.words === "app" ? app : out).join(" → ");
  }

  function toggleHelp(force) {
    const open = force == null ? !isHelpOpen() : force;
    closeFloating();
    $("help").hidden = !open;
    if (!open) return restore(true);
    helpStageWords();
    const box = $("help-box");
    const sec = box.querySelector(
      '.help-grp[data-page="' + (HELP_GROUP[ui.tab] || "everywhere") + '"]',
    );
    const head = sec.querySelector(".help-h");
    alignHelpEnd(box);
    box.scrollTop = helpStops(box).get(head);
    head.focus({ preventScroll: true });
  }

  // Where the sheet can rest: each heading and each line, as the scrollTop that puts its top
  // edge right under the sticky title. Resting only there, no line is ever cut at the title.
  function helpStops(box) {
    const base =
      box.getBoundingClientRect().top + box.clientTop - box.scrollTop + $("help-title").offsetHeight;
    const stops = new Map();
    for (const el of box.querySelectorAll(".help-h, dl > div"))
      stops.set(el, Math.round(el.getBoundingClientRect().top - base));
    return stops;
  }

  // The end is a resting place too: the foot grows by the few pixels that put the last screen's
  // top line right under the title (none when the sheet fits the window).
  function alignHelpEnd(box) {
    box.style.paddingBottom = "";
    const max = box.scrollHeight - box.clientHeight;
    if (max <= 0) return;
    const next = [...helpStops(box).values()].filter((t) => t >= max).sort((a, b) => a - b)[0];
    if (next > max)
      box.style.paddingBottom = parseFloat(getComputedStyle(box).paddingBottom) + next - max + "px";
  }

  // ↑↓ a line, PgUp PgDn a screen, Home End the ends: the sheet scrolls, the page stays put.
  // Every move rests on a whole line under the title.
  function scrollHelp(key) {
    if (!["ArrowDown", "ArrowUp", "PageDown", "PageUp", " ", "Home", "End"].includes(key))
      return false;
    const box = $("help-box");
    const at = box.scrollTop; // before the foot is re-measured, which can clamp it for a moment
    alignHelpEnd(box);
    const max = box.scrollHeight - box.clientHeight;
    const tops = [...new Set(helpStops(box).values())].sort((a, b) => a - b);
    const screen = box.clientHeight - $("help-title").offsetHeight;
    const down = tops.filter((t) => t > at + 0.5);
    const up = tops.filter((t) => t < at - 0.5);
    let to = at;
    if (key === "Home") to = 0;
    else if (key === "End") to = max;
    else if (key === "ArrowDown") to = down[0] ?? max;
    else if (key === "ArrowUp") to = up[up.length - 1] ?? 0;
    // PgUp: the top line goes to the foot; PgDn and Space: the line cut at the foot comes to the top
    else if (key === "PageUp") to = up.find((t) => t >= at - screen) ?? up[up.length - 1] ?? 0;
    else to = down.filter((t) => t <= at + screen).pop() ?? down[0] ?? max;
    box.scrollTop = Math.min(to, max);
    return true;
  }

  // ---- the Status page (key 4) -------------------------------------------------------------
  //
  // What Claude did, what needs you, what is still weak, from local/status.json through the
  // local server (GET /api/status, read fresh each time the page is shown), plus "Add from
  // Handshake": saved pages and screenshots go to local/inbox (POST /api/inbox). The page is a
  // vertical rail of sections and one column in the same order: j ↓ next section, k ↑
  // previous, ↑↓ rows, Enter acts, c copies the path on the row. Rows are focusable elements
  // ([data-row]); focus is the cursor and the rail marks the section it is in. Every string
  // from the file is placed with textContent; paths are text with a copy button, never links.

  const API_STATUS = "/api/status";
  const API_INBOX = "/api/inbox";
  const API_KIT = "/api/kit";
  const API_REMINDERS = "/api/reminders";
  const INBOX_TYPES = [
  ".html",
  ".htm",
  ".mhtml",
  ".mht",
  ".png",
  ".jpg",
  ".jpeg",
  ".zip",
  ];
  const STATUS_SECTIONS = [
  ["s-needs", "needs you"],
  ["s-data", "data"],
  ["s-inbox", "add pages"],
  ["s-did", "what I did"],
  ["s-weak", "still weak"],
  ["s-setup", "Claude setup"],
  ["s-details", "full details"],
  ];
  const statusData = {
  data: null, // the server's view of status.json (atelier.status), null until read
  inbox: null, // GET /api/inbox: {token, screenshots, pages, max_bytes, types}
  loaded: false, // the first answer (or failure) has arrived: until then no section is drawn
  failed: "", // why the server could not be asked
  uploads: [], // this visit's upload log: {name, cls, text}
  };

  function statusNeeds() {
  const d = statusData.data;
  const all = d && Array.isArray(d.needs_you) ? d.needs_you : [];
  return {
    now: all.filter((n) => !n.later),
    later: all.filter((n) => n.later),
  };
  }

  // What the local server answers. The demo page has its few answers in its data.
  const ANSWERS = serverMode || DEMO;
  function getJson(url) {
  if (DEMO) return own(data.demo.answers, url) ? Promise.resolve(data.demo.answers[url]) : Promise.reject(new Error("not in this demo"));
  return fetch(url, { cache: "no-store" }).then((r) => {
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
  });
  }

  // "today, 1:28 PM" or "Dec 20, 1:28 PM": how old the page is, to the hour (D195)
  // When the data was made, when it says the hour (a bare day has none to show).
  function dataMade() {
    const iso = data && typeof data.generated_at === "string" ? data.generated_at : "";
    const at = iso.includes("T") ? new Date(iso) : null;
    return at && !isNaN(at) ? at : null;
  }
  const footTime = (at) =>
    dayStart(at).getTime() === dayStart(new Date()).getTime() ? "today " + hm(at) : fmtShort(at) + ", " + hm(at);

  // What the last refresh could not use, a line each: "<entry id>: <what is wrong with it>".
  function refreshProblems() {
    const r = statusData.data && statusData.data.refresh;
    return isObj(r) ? list(r.problems).filter((p) => typeof p === "string" && p).map(clean) : [];
  }

  // The quiet health line under "updated": how the daily refresh went (server's `refresh`, from
  // local/refresh-status.json). Only with the local server; Enter or a click opens Coverage.
  function renderHealth() {
  const b = $("refresh-health");
  const r = statusData.data && statusData.data.refresh;
  const ok = serverMode && isObj(r) && typeof r.text === "string" && r.text;
  b.hidden = !ok;
  $("updated").hidden = ok;
  if (!ok) return;
  // what the last refresh could not use of a file you write (opportunities.toml): said here in
  // red, and named on the first line of Status
  const wrong = refreshProblems();
  b.dataset.state = ["fresh", "stale", "failed", "running"].includes(r.state)
    ? r.state === "fresh" && wrong.length ? "problem" : r.state
    : "unknown";
  // v17: one short line in the sidebar's foot, beside "?", that never wraps; the server's whole
  // sentence is read out (aria-label) and on Coverage. Fresh says when the data is from.
  const days = /(\d+) days?/.exec(clean(r.text));
  // v19 QA: no refresh record, but the page has data: say when that data was made (the last
  // run), not "no refresh yet"
  const made = dataMade();
  const madeOk = Boolean(made);
  b.textContent = {
    // the refresh's own words and hour ("updated today 1:28 PM"), as Status and Settings say it
    fresh: refreshText().split(" · ")[0].replace(/^refreshed/, "updated"),
    problem: "updated, " + plural(wrong.length, "problem", "problems"),
    running: "refreshing…",
    stale: "not refreshed " + (days ? days[1] + "d" : ""),
    failed: /stopped/.test(clean(r.text)) ? "refresh stopped" : "refresh failed",
    unknown: madeOk ? "updated " + footTime(made) : "no refresh yet",
  }[b.dataset.state];
  b.dataset.tone = { stale: "warn", failed: "error", problem: "error" }[b.dataset.state] || "";
  const detail = typeof r.detail === "string" ? clean(r.detail) : "";
  b.setAttribute(
    "aria-label",
      "Refresh health: " +
        (refreshText() || clean(r.text)) +
        (b.dataset.state === "unknown" && madeOk
          ? "; data from the last run, " + fmt(made) + ", " + hm(made)
          : "") +
        (detail ? ". " + atlrWords(detail).replace(/\.$/, "") : "") +
        (wrong.length
          ? ". " + plural(wrong.length, "problem", "problems") + ": " + wrong.join("; ") + ". Opens Status."
          : ". Opens Coverage."),
  );
  }

  function loadStatus() {
  if (!serverMode) return Promise.resolve();
  return Promise.all([
    getJson(API_STATUS).then(
      (d) => {
        statusData.data = isObj(d) ? d : null;
        statusData.failed = "";
      },
      (e) => (statusData.failed = String(e.message || e)),
    ),
    getJson(API_INBOX).then(
      (d) => (statusData.inbox = isObj(d) ? d : null),
      () => (statusData.inbox = null),
    ),
  ]).then(() => {
    statusData.loaded = true;
    applyVerified();
    renderHealth();
    renderToolbar();
    // v18 QA: the answer lands after showTab; it must not pull the focus out of the sidebar
    // (↓ through the pages stepped into Status's rows), only keep it where it already was
    const a = document.activeElement;
    const here = !a || a === document.body || panel("status").contains(a);
    if (ui.tab === "status") renderStatus(here);
    else if (ui.tab === "deadlines") renderDeadlines(false);
    else if (ui.tab === "todo") renderTodo(false);
    else if (ui.tab === "settings") renderSettings(panel("settings").contains(a));
  });
  }

  // "GitHub: turn on `x`" -> text with the backticked parts as <code>.
  function richText(parent, text) {
  clean(text)
    .split("`")
    .forEach((part, n) => {
      if (!part) return;
      parent.appendChild(
        n % 2 ? el("code", null, part) : document.createTextNode(part),
      );
    });
  return parent;
  }

  function statusRow(tag, cls, key) {
  const node = el(tag, "st-row" + (cls ? " " + cls : ""));
  node.dataset.row = "1";
  node.dataset.key = key;
  node.tabIndex = -1;
  return node;
  }

  // P3 (DESIGN.md 35): on Status and You the deep cursor fill sits on a row's title, never across
  // the row (the row itself only whispers). The title is a path or saved item's label, else the
  // row's first bold words, else, on a plain line of text, the line itself, wrapped once in a span.
  // Marked when the row first takes focus, so every row builder stays as it is.
  function cursorTitle(row) {
  if (!row || row.classList.contains("st-h") || row.querySelector(".st-t")) return;
  let t =
    row.querySelector(".st-path-label > span:first-child, .drop-main > span:first-child") ||
    row.querySelector("b");
  if (!t) {
    const inline = Array.from(row.children).every((c) =>
      getComputedStyle(c).display.startsWith("inline"),
    );
    if (inline && row.childNodes.length) {
      t = el("span");
      t.append(...row.childNodes);
      row.appendChild(t);
    } else t = row.firstElementChild;
  }
  // a suggestion's term reads on into its qualifiers ("protein design in Computational
  // biology"): the fill takes the whole phrase, not half of it
  if (t && t.tagName === "B" && t.parentElement.classList.contains("me-sug-head")) {
    const phrase = el("span");
    t.before(phrase);
    phrase.append(t);
    let n;
    while ((n = phrase.nextElementSibling) && n.matches(".me-ext, .opt-tag")) phrase.append(n);
    t = phrase;
  }
  if (t) t.classList.add("st-t");
  }

  function statusSection(id, title, meta) {
  const sec = el("section", "st-sec");
  sec.id = id;
  sec.setAttribute("aria-labelledby", "h-" + id.slice(2));
  const h = statusRow("h2", "st-h", "h-" + id.slice(2));
  h.id = "h-" + id.slice(2);
  h.dataset.rowName = h.id;
  h.appendChild(el("span", null, title));
  if (meta) h.appendChild(el("span", "st-meta", meta));
  sec.appendChild(h);
  return sec;
  }

  // A path, breaking only after "/" (each part unbroken), with its copy button.
  function pathRow(entry, key) {
  const row = statusRow("div", "st-pathrow", key);
  row.dataset.copy = clean(entry.path);
  const dt = el("div", "st-path-label");
  dt.appendChild(el("span", null, clean(entry.label)));
  const b = el("button", "copy", "copy");
  b.type = "button";
  b.tabIndex = -1;
  b.dataset.copy = clean(entry.path);
  b.setAttribute("aria-label", "Copy the path of " + clean(entry.label));
  dt.appendChild(b);
  const code = el("code", "path");
  clean(entry.path)
    .split(/(?<=\/)/)
    .forEach((seg, n) => {
      if (n) code.appendChild(el("wbr"));
      code.appendChild(el("span", null, seg));
    });
  row.append(dt, code);
  return row;
  }

  function inboxSection() {
  const box = statusData.inbox;
  const shots = box && Array.isArray(box.screenshots) ? box.screenshots : [];
  const pages = box ? Number(box.pages) || 0 : 0;
  // P11: each number with what it counts and what it waits for; D193: none when nothing waits
  const sec = statusSection(
    "s-inbox",
    "Add saved pages or screenshots",
    [
      pages &&
        plural(pages, "saved page waits", "saved pages wait") + " for the next refresh",
      shots.length &&
        plural(shots.length, "screenshot waits", "screenshots wait") + " to be read",
    ]
      .filter(Boolean)
      .join(" · "),
  );
  const drop = statusRow("div", "drop", "inbox-drop");
  drop.id = "inbox-drop";
  drop.setAttribute("role", "button");
  drop.setAttribute(
    "aria-label",
    "Add saved pages or screenshots: Enter chooses files; you can also drop them here",
  );
  // P11: a plain rule row; the dashed outline shows only while something is dragged over.
  // P3: the cursor fills the title words only, so the key hint is a span of its own.
  const dropMain = el("span", "drop-main");
  dropMain.appendChild(el("span", "", "Drop files here"));
  dropMain.appendChild(document.createTextNode(" · Enter chooses them"));
  drop.appendChild(dropMain);
  drop.appendChild(
    el(
      "span",
      "drop-sub",
      "saved pages: .html (the _files folder is not needed), .mhtml or a .zip · screenshots: .png, .jpg",
    ),
  );
  const input = el("input");
  input.type = "file";
  input.id = "inbox-file";
  input.multiple = true;
  input.hidden = true;
  input.accept = INBOX_TYPES.join(",");
  input.addEventListener("change", () => {
    uploadFiles(Array.from(input.files || []), []);
    input.value = "";
  });
  sec.append(drop, input);
  const log = el("ul", "up-log");
  log.setAttribute("aria-live", "polite");
  statusData.uploads.forEach((u, n) => {
      const li = statusRow(
        "li",
        "up-row " + ({ bad: "error", ok: "good" }[u.cls] || u.cls),
        "up-" + n,
      );
    li.append(
      el("span", "up-name", u.name),
      el("span", "up-text", " " + u.text),
    );
    log.appendChild(li);
  });
  sec.appendChild(log);
  sec.appendChild(
    el(
      "p",
      "st-hint",
      "For what atlr cannot open itself: Handshake, or any page behind a sign-in or a bot check. In Chrome press ⌘S on the page and drop the file here. A list over several pages needs each page saved; atlr says when it got only one. Pages are read at once and show up after the next refresh. Screenshots wait until the next Claude session reads them.",
    ),
  );
  if (shots.length) {
    sec.appendChild(el("p", "st-group", "waiting for Claude to read"));
    const ul = el("ul", "st-list st-dash st-queue");
    shots.forEach((s, n) => {
      const li = statusRow("li", "", "shot-" + n);
      li.textContent = clean(s.name);
      const when = Number(s.added);
      if (when)
        li.appendChild(
          el("span", "dim", " · added " + fmtShort(new Date(when * 1000))),
        );
      ul.appendChild(li);
    });
    sec.appendChild(ul);
  }
  return sec;
  }

  const orphansShown = () =>
    listedOrphans().length > 0 || forgottenRecords().length > 0;

  // P11: a section whose heading is its fold line: "▸ what it holds · Enter …" folded, "▾ …"
  // open. Enter (or a click) on the heading flips it; the choice is kept (prefs.open).
  // P3 (DESIGN.md 35): the cursor fills the words that name the fold ("▸ 3 suggestions"), not
  // its qualifier or the key hint, so the fill stays the place you are, never a band. ``words``
  // is the name, or [name, qualifier] when the line goes on past it.
  function foldSection(id, fold, words, verb, meta) {
    const open = isOpen(fold);
    const [name, rest] = Array.isArray(words) ? words : [words, ""];
    const sec = statusSection(
      id,
      (open ? "▾ " : "▸ ") + name + rest + (open ? "" : " · Enter " + verb),
      open ? meta : "",
    );
    const h = sec.firstChild;
    const title = h.firstChild;
    title.textContent = "";
    title.append(
      el("span", "st-t", (open ? "▾ " : "▸ ") + name),
      rest + (open ? "" : " · Enter " + verb),
    );
    h.dataset.fold = fold;
    h.dataset.act = "fold";
    h.setAttribute("aria-expanded", open ? "true" : "false");
    sec.classList.toggle("folded", !open);
    return { sec, open };
  }

  function flipFold(row) {
    const fold = row && row.dataset.fold;
    if (!fold) return false;
    const open = toggleOpen(fold);
    if (ui.tab === "you") renderYou(true);
    else renderStatus(true);
    renderKeys(); // the footer names d only while old saved items are listed
    say(open ? "Opened." : "Folded.");
    return true;
  }

  // P11: old saved items fold to the end of Status, each said in words (orphanWhat), its id on a
  // dim second line; Enter moves one only when the data has evidence of where it belongs.
  function orphanSection() {
    const orphans = listedOrphans();
    const gone = forgottenRecords();
    const { sec, open } = foldSection(
      "s-orphans",
      "orphans",
      orphans.length
        ? plural(orphans.length, "old saved item", "old saved items") +
            (orphans.length === 1 ? " no longer matches" : " no longer match")
        : plural(gone.length, "forgotten saved item", "forgotten saved items"),
      "lists them",
      "kept until you forget them",
    );
    if (!open) return sec;
    sec.appendChild(
      el(
        "p",
        "st-note",
        "These stars, statuses and notes belong to an id the list no longer has: the program was dropped, merged under another id, or the page was re-keyed. Nothing was deleted. Forget one once you know it is not needed.",
      ),
    );
    for (const { id, rec } of orphans) {
      const note = orphanNote(id);
      const row = statusRow("div", "st-pathrow orphan", "orphan-" + id);
      row.dataset.orphan = id;
      const head = el("div", "st-path-label");
      head.appendChild(el("span", "orphan-what", orphanWhat(rec, note)));
      const b = el("button", "copy orphan-forget", "forget");
      b.type = "button";
      b.tabIndex = -1;
      b.dataset.id = id;
      b.setAttribute("aria-label", "Forget the saved item " + id);
      head.appendChild(b);
      row.appendChild(head);
      if (note.moveTo)
        row.appendChild(
          el(
            "span",
            "orphan-offer",
            "Enter moves " +
              movedWhat(rec) +
              " to " +
              clean(note.moveTo.title) +
              (note.evidence ? " · " + note.evidence : ""),
          ),
        );
      row.appendChild(el("code", "path", id));
      sec.appendChild(row);
    }
    if (gone.length)
      sec.appendChild(el("p", "st-group", "forgotten, restorable"));
    for (const f of gone) {
      const row = statusRow(
        "div",
        "st-pathrow orphan forgotten",
        "forgotten-" + f.id,
      );
      row.dataset.forgotten = f.id; // P11 QA: Enter restores it
      const head = el("div", "st-path-label");
      head.appendChild(
        el(
          "span",
          "orphan-what",
          orphanWhat(f.rec, orphanNote(f.id)) || "an empty record",
        ),
      );
      const b = el("button", "copy orphan-restore", "restore");
      b.type = "button";
      b.tabIndex = -1;
      b.dataset.id = f.id;
      b.setAttribute("aria-label", "Restore the saved item " + f.id);
      head.appendChild(b);
      row.append(head, el("code", "path", f.id));
      sec.appendChild(row);
    }
    return sec;
  }

  // The server writes "1:28pm"; the page says every hour one way, "1:28 PM".
  const oneClock = (text) => text.replace(/(\d)(am|pm)\b/g, (m, d, x) => d + " " + x.toUpperCase());

  // The server and older data name the command "atelier"; you type and read "atlr" (D200).
  const atlrWords = (text) =>
    clean(text).replace(/\batelier(?= (?:run|serve|ingest|unblock|me|profile|refresh|browser-login|calendar)\b)/g, "atlr");

  // D193: what the page is for, in one sentence, before anything it counts.
  const STATUS_FOR =
    "Whether atlr’s data is fresh, what could not be read, and where you hand it pages it cannot open itself.";

  // One line of the Data section: a label and what holds now, each part kept whole (a line breaks
  // only after a "·"). ``act``: what Enter does there.
  function dataRow(key, label, parts, act) {
    const row = statusRow("div", "st-fact", "data-" + key);
    if (act) row.dataset.act = act;
    row.appendChild(el("span", "st-fact-k", label));
    const v = el("span", "st-fact-v");
    parts.filter(Boolean).forEach((t, i) => {
      if (i) v.appendChild(document.createTextNode("\u00a0· "));
      v.appendChild(el("span", "st-part" + (i ? "" : " st-t"), t)); // the cursor fills the first
    });
    row.appendChild(v);
    return row;
  }

  // The last refresh in words, and what the server adds about it. The number of failed sources is
  // not taken from here: every page counts them one way (issueWords).
  function refreshParts() {
    const r = statusData.data && statusData.data.refresh;
    const text = refreshText();
    const detail = isObj(r) && typeof r.detail === "string" ? atlrWords(r.detail) : "";
    const state = isObj(r) ? r.state : "";
    if (state === "fresh" && text) {
      const click = /\d+ pages? needs? a human click/i.exec(detail);
      return { when: text.replace(/^refreshed\s+/, "").split(" · "), click: click ? click[0] : "" };
    }
    if (text) return { when: [cap(text), detail.replace(/\.$/, "")], click: "" };
    const made = data && data.generated_at ? new Date(data.generated_at) : null;
    return {
      when:
        made && !isNaN(made)
          ? ["none recorded", "the list is from " + fmtShort(made) + ", " + hm(made)]
          : ["none recorded yet"],
      click: "",
    };
  }

  // Lists of labs that could not be read, by name: to know that no lab was missed takes the
  // names, not a count (data.lab_coverage, atelier.directory).
  function labListRows() {
    const c = data && isObj(data.lab_coverage) ? data.lab_coverage : null;
    if (!c) return [];
    const missed = list(c.unread).filter(isObj);
    const on = parseDay(c.checked);
    const row = dataRow(
      "labs",
      "lab lists",
      [
        num(c.read) + " read" + (on ? " by " + fmtShort(on) : ""),
        missed.length
          ? missed.length + " could not be" + (isOpen("lablists") ? "" : ": Enter lists them")
          : "none missed",
      ],
      missed.length ? "lablists" : "",
    );
    if (!missed.length) return [row];
    row.setAttribute("aria-expanded", isOpen("lablists") ? "true" : "false");
    if (!isOpen("lablists")) return [row];
    return [row].concat(
      missed.map((m, n) => {
        const li = statusRow("div", "st-fact", "lablist-" + n);
        li.appendChild(el("span", "st-fact-k", ""));
        const v = el("span", "st-fact-v");
        v.appendChild(el("span", "st-t", clean(m.name)));
        if (m.why) v.appendChild(document.createTextNode(" · " + atlrWords(m.why)));
        li.appendChild(v);
        if (safeUrl(m.url)) li.dataset.href = safeUrl(m.url).href;
        return li;
      }),
    );
  }

  function dataSection() {
    const sec = statusSection("s-data", "Data", "");
    const { when, click } = refreshParts();
    sec.appendChild(dataRow("refresh", "refresh", when, "coverage"));
    const bad = issueCount();
    sec.appendChild(
      dataRow(
        "sources",
        "sources",
        coverage.length || bad
          ? [
              coverage.length ? plural(coverage.length, "list read", "lists read") : "",
              bad ? issueWords() : "nothing failed",
              "Enter opens Coverage",
            ]
          : ["no list read yet"],
        "coverage",
      ),
    );
    if (click) sec.appendChild(dataRow("clicks", "waiting", [click, "run atlr unblock"], ""));
    for (const r of labListRows()) sec.appendChild(r);
    const learned = LEARNED.statusParts();
    if (learned) sec.appendChild(dataRow("learned", "learned", learned, ""));
    const strangers = LEARNED.strangerParts();
    if (strangers) sec.appendChild(dataRow("liked", "liked", strangers, ""));
    return sec;
  }

  function statusColumn(d) {
  const col = el("div", "st-col");
  if (!statusData.loaded) return col; // nothing to say yet (and no flash of "nothing reported")
  // before what the page is for: a list you wrote is not wholly on the page
  for (const p of refreshProblems())
    col.appendChild(el("p", "st-note st-problem error", "problem in opportunities.toml: " + p.replace(/^opportunities\.toml: /, "")));
  col.appendChild(el("p", "st-note st-top", STATUS_FOR));
  col.append(...remindNotes());
  if (d && d.state === "invalid")
    col.appendChild(
      el(
        "p",
        "st-note error",
        clean(d.error) + " Fix the file and come back to this tab.",
      ),
    );
  if (d && list(d.problems).length) {
    const box = el("div", "st-problems");
    box.appendChild(
      el(
        "p",
        "st-group",
        "status.json: " + d.problems.length + " part(s) not shown",
      ),
    );
    const ul = el("ul", "st-list st-dash");
    for (const p of d.problems) ul.appendChild(el("li", null, clean(p)));
    box.appendChild(ul);
    col.appendChild(box);
  }
  const ok = d && d.state === "ok";
  const needs = statusNeeds();
  const sNeeds = statusSection(
    "s-needs",
    "What needs you",
    ok
      ? needs.now.length +
          " now" +
          (needs.later.length ? ", " + needs.later.length + " later" : "")
      : "",
  );
  const todo = (entries, start) => {
    const ol = el("ol", "st-list st-todo");
    entries.forEach((n, i) => {
      const li = statusRow("li", "", "needs-" + (start + i));
      li.appendChild(el("span", "n", String(start + i)));
      const body = el("div");
      body.appendChild(el("b", null, clean(n.title)));
      if (n.optional) body.appendChild(el("span", "opt-tag", " (optional)"));
      if (n.text) richText(body, ": " + n.text);
      if (n.first_step)
        body.appendChild(
          richText(el("span", "first", "First step: "), n.first_step),
        );
      li.appendChild(body);
      ol.appendChild(li);
    });
    return ol;
  };
  if (ok && !needs.now.length && !needs.later.length)
    sNeeds.appendChild(el("p", "st-empty", "Nothing needs you right now."));
  if (needs.now.length) sNeeds.appendChild(todo(needs.now, 1));
  if (needs.later.length) {
    sNeeds.appendChild(el("p", "st-group", "when you have time"));
    sNeeds.appendChild(todo(needs.later, needs.now.length + 1));
  }
  // an empty section is not drawn: with no status file only the plain line above and the inbox show
  if (ok) col.appendChild(sNeeds);
  col.append(dataSection(), inboxSection());

  const sDid = statusSection("s-did", "What I did", "log");
  (ok ? d.did : []).forEach((entry, i) => {
    const block = el("div", "st-log");
    block.appendChild(el("p", "when", clean(entry.when)));
    const ul = el("ul", "st-list st-dash");
    list(entry.items).forEach((t, k) =>
      ul.appendChild(richText(statusRow("li", "", "did-" + i + "-" + k), t)),
    );
    block.appendChild(ul);
    sDid.appendChild(block);
  });
  if (ok && d.did.length) col.appendChild(sDid);

  const sWeak = statusSection(
    "s-weak",
    "What's still weak",
    ok ? clean(d.weak.note) : "",
  );
  const weak = el("ul", "st-list st-dash");
  (ok ? list(d.weak.items) : []).forEach((t, k) =>
    weak.appendChild(richText(statusRow("li", "", "weak-" + k), t)),
  );
  sWeak.appendChild(weak);
  if (ok && list(d.weak.items).length) col.appendChild(sWeak);

  const sSetup = statusSection("s-setup", "Your Claude setup");
  (ok ? d.setup : []).forEach((p, k) =>
    sSetup.appendChild(pathRow(p, "setup-" + k)),
  );
  if (ok && list(d.setup).length) col.appendChild(sSetup);
  const sDetails = statusSection("s-details", "Where the full details live");
  (ok ? d.details : []).forEach((p, k) =>
    sDetails.appendChild(pathRow(p, "details-" + k)),
  );
  if (ok && list(d.details).length) col.appendChild(sDetails);
  if (orphansShown()) col.appendChild(orphanSection());
  return col;
  }

  // prefer: row keys to put the cursor on, first found wins (P11 QA: after a move or a forget
  // the row under the cursor is gone, so the caller names where it goes instead)
  function renderStatus(focus, prefer) {
  const p = panel("status");
  const keep =
    document.activeElement && p.contains(document.activeElement)
      ? document.activeElement.dataset.key
      : ui.nav.status.rowKey;
  if (!serverMode) {
    const col = el("div", "st-col st-alone");
    if (orphansShown()) col.appendChild(orphanSection());
    col.appendChild(
      el(
        "p",
        "st-note",
        "Status and adding pages need the local server. Open 127.0.0.1:8765 in the browser (atlr serve runs it).",
      ),
    );
    p.replaceChildren(col);
    if (focus && ui.tab === "status") p.focus({ preventScroll: true });
    return;
  }
  const d = statusData.data;
  const wrap = el("div", "st-wrap");
  const rail = el("nav", "rail");
  rail.setAttribute("aria-label", "Sections on this page");
  rail.appendChild(el("p", "rail-h", "on this page"));
  const ol = el("ol");
  const column = statusColumn(d);
  // the rail lists the sections that are drawn, none that are empty; P11: names only, each
  // count is on its section's heading with its noun
  const drawn = new Set(
    Array.from(column.querySelectorAll(".st-sec")).map((x) => x.id),
  );
  const sections = STATUS_SECTIONS.concat([
    ["s-orphans", "old saved items"],
  ]).filter(([id]) => drawn.has(id));
  for (const [id, label] of sections) {
    const li = el("li");
    const b = el("button", "rail-item");
    b.type = "button";
    b.tabIndex = -1;
    b.dataset.sec = id;
    b.appendChild(el("span", "rail-label", label));
    li.appendChild(b);
    ol.appendChild(li);
  }
  rail.appendChild(ol);
  // P11: the link says what it does; the address is its href, so nothing wraps mid-token
  const sub = el("p", "rail-keys rail-sub");
  const cal = el("a", null, "Subscribe in Calendar");
  cal.href = calendarUrl();
  // two lines in the 200px rail, so no "·" is left hanging at a line's end
  sub.append(cal, el("br"), document.createTextNode("c copies the link"));
  rail.appendChild(sub);
  if (statusData.failed)
    say(
      "Could not read the status from the local server (" +
        statusData.failed +
        ").",
      true,
    );
  wrap.append(rail, column);
  p.replaceChildren(wrap);
  const find = (k) =>
    k ? p.querySelector('[data-row][data-key="' + CSS.escape(k) + '"]') : null;
  const preferred = (prefer || []).map(find).find(Boolean);
  // a preferred key that is gone (the last old item left with its fold): the page's last row,
  // nearest to where the cursor was
  const rows = p.querySelectorAll(".st-col [data-row]");
  const target =
    preferred ||
    (prefer && prefer.length ? rows[rows.length - 1] : null) ||
    find(keep) ||
    p.querySelector("[data-row]");
  if (focus && ui.tab === "status" && target) {
    target.focus({ preventScroll: true });
    if (preferred) target.scrollIntoView({ block: "nearest" });
  }
  markRail(target);
  }

  // The Status and You pages share the rail, the rows and the j k section keys.
  const pageName = () => (ui.tab === "you" ? "you" : "status");

  function statusRows() {
  return Array.from(
    panel(pageName()).querySelectorAll(".st-col [data-row]"),
  ).filter(visible);
  }

  function statusSections() {
  return Array.from(panel(pageName()).querySelectorAll(".st-sec"));
  }

  function markRail(node) {
  const sec = node && node.closest ? node.closest(".st-sec") : null;
  for (const b of panel(pageName()).querySelectorAll(".rail-item")) {
    const on = Boolean(sec) && b.dataset.sec === sec.id;
    b.classList.toggle("on", on);
    if (on) b.setAttribute("aria-current", "location");
    else b.removeAttribute("aria-current");
  }
  for (const s of statusSections()) s.classList.toggle("is-here", s === sec);
  if (node && node.dataset && node.dataset.key)
    ui.nav[pageName()].rowKey = node.dataset.key;
  }

  function clearLanded() {
  for (const s of statusSections()) s.classList.remove("landed");
  }

  function focusStatusRow(row) {
  if (!row) return;
  row.focus({ preventScroll: true });
  row.scrollIntoView({ block: "nearest" });
  markRail(row);
  }

  function goSection(i) {
  const secs = statusSections();
  if (!secs.length) return;
  const sec = secs[Math.max(0, Math.min(i, secs.length - 1))];
  const h = sec.querySelector("[data-row]");
  clearLanded();
  void sec.offsetWidth; // restart the landing animation on a repeated jump
  sec.classList.add("landed");
  if (h) h.focus({ preventScroll: true });
    const reduce = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    // P11 QA: the first section brings the column's top with it, so Status's first line (the
    // refresh) is never left cut in half above it
    const first = sec === secs[0] && sec.parentElement;
    (first ? first.firstElementChild : sec).scrollIntoView({
      block: "start",
      behavior: reduce ? "auto" : "smooth",
    });
  markRail(h || sec);
  }

  function currentSection() {
  const secs = statusSections();
  const a = document.activeElement;
  const at = secs.findIndex((s) => s.contains(a));
  return at;
  }

  const calendarUrl = () => "webcal://" + location.host + "/calendar.ics";

  function statusAct(row) {
  if (!row) return;
  if (flipFold(row)) return;
  if (row.dataset.orphan) return moveOrphan(row.dataset.orphan);
  if (row.dataset.forgotten) return restoreForgotten(row.dataset.forgotten);
  if (row.id === "inbox-drop") return $("inbox-file").click();
  if (row.dataset.act === "coverage") return showTab("coverage", true);
  if (row.dataset.act === "lablists") {
    toggleOpen("lablists");
    return renderStatus(true);
  }
  if (row.dataset.href) return openUrl(row.dataset.href);
  if (row.dataset.copy) return copyText(row.dataset.copy, "the path");
  }

  function copyText(text, what) {
  writeClipboard(text).then(
    () => say("Copied " + what + "."),
    () => say("Could not copy (the browser refused).", true),
  );
  }

  const STATUS_IGNORED = [
  " ",
  "i",
  "l",
  "o",
  "p",
  "x",
  "d",
  "s",
  "n",
  "t",
  "[",
  "]",
  "e",
  ];

  // Keys on the Status page; true when handled (the rest fall through to the global keys).
  function onStatusKey(e) {
  const key = e.key;
  const rows = statusRows();
  const at = rows.indexOf(document.activeElement);
  const done = () => {
    e.preventDefault();
    return true;
  };
  if (key !== "j" && key !== "k" && key !== "Home" && key !== "End")
    clearLanded();
  switch (key) {
    case "j":
      goSection(currentSection() + 1);
      return done();
    case "k":
      goSection(Math.max(0, currentSection() - 1));
      return done();
    case "Home":
      goSection(0);
      return done();
    case "End":
      goSection(statusSections().length - 1);
      return done();
    case "ArrowDown":
    case "ArrowUp":
    case "PageDown":
    case "PageUp": {
      const step = {
        ArrowDown: 1,
        ArrowUp: -1,
        PageDown: PAGE_ROWS,
        PageUp: -PAGE_ROWS,
      }[key];
      if (key === "ArrowUp" && at === 0 && toToolbar()) return done();
        const i =
          at < 0 ? 0 : Math.max(0, Math.min(at + step, rows.length - 1));
      focusStatusRow(rows[i]);
      return done();
    }
    case "Enter":
      statusAct(rows[at]);
      return done();
    case "d": {
      // P11 QA: d forgets the old saved item under the cursor (You's "d remove or dismiss");
      // the forget button was the only way, and a click target is no answer to a keyboard
      const row = rows[at];
      if (row && row.dataset.orphan) forgetOrphan(row.dataset.orphan);
      return done();
    }
    case "c": {
      const row = rows[at];
      // P11: a row with a path copies it; anywhere else c copies the calendar link
      if (row && row.dataset.copy) copyText(row.dataset.copy, "the path");
      else copyText(calendarUrl(), "the calendar link");
      return done();
    }
    case "ArrowLeft":
      toSidebar();
      return done();
    case "ArrowRight":
      return done();
    default:
      if (!STATUS_IGNORED.includes(key)) return false;
      if (isLetter(key)) notHere(key); // P9: no silent keys
      return done();
  }
  }

  // Keys on the You page; true when handled. Typing happens only in the editor dialog.
  function onYouKeys(e) {
  const key = e.key;
  const rows = statusRows();
  const at = rows.indexOf(document.activeElement);
  const done = () => {
    e.preventDefault();
    return true;
  };
    if (key !== "j" && key !== "k" && key !== "Home" && key !== "End")
      clearLanded();
  switch (key) {
    case "j":
      goSection(currentSection() + 1);
      return done();
    case "k":
      goSection(Math.max(0, currentSection() - 1));
      return done();
    case "Home":
      goSection(0);
      return done();
    case "End":
      goSection(statusSections().length - 1);
      return done();
    case "ArrowDown":
    case "ArrowUp":
    case "PageDown":
    case "PageUp": {
        const step = {
          ArrowDown: 1,
          ArrowUp: -1,
          PageDown: PAGE_ROWS,
          PageUp: -PAGE_ROWS,
        }[key];
      if (key === "ArrowUp" && at === 0 && toToolbar()) return done();
        const i =
          at < 0 ? 0 : Math.max(0, Math.min(at + step, rows.length - 1));
      focusStatusRow(rows[i]);
      return done();
    }
    case "Enter":
      youAct(rows[at]);
      return done();
    case "ArrowLeft":
      toSidebar();
      return done();
    case "ArrowRight":
      return done();
    default:
      if (youKey(e)) return true;
      if (!STATUS_IGNORED.includes(key)) return false;
      if (isLetter(key)) notHere(key); // P9: no silent keys
      return done();
  }
  }

  // ⌘C on Status with nothing selected: the focused row as plain text.
  // ---- uploads (Add saved pages or screenshots) ----------------------------------------------

  // D160: a saved list that says it goes on ("1-25 of 312") is one page of several
  function pageOfPages(done) {
    const n = num(done.page);
    const all = num(done.pages);
    if (!(all > 1 && n >= 1)) return "";
    return " · page " + n + " of " + all + ": save the other " + (all > 2 ? all - 1 + " the same way" : "one too");
  }

  function logUpload(name, cls, text) {
  statusData.uploads.push({ name: clean(name), cls, text: clean(text) });
  if (ui.tab === "status") renderStatus(true);
  }

  function uploadNote(file, out) {
  const saved = list(out.saved);
  if (saved.length > 1 || /\.zip$/i.test(file.name)) {
    const pages = saved.filter((s) => s.kind === "page").length;
    const shots = saved.length - pages;
    return (
      "unpacked: " +
      pages +
      (pages === 1 ? " saved page, " : " saved pages, ") +
      shots +
      (shots === 1 ? " screenshot" : " screenshots") +
        (list(out.skipped).length
          ? " (" + out.skipped.length + " skipped)"
          : "") +
        list(isObj(out.ingest) ? out.ingest.ingested : [])
          .filter((d) => isObj(d) && pageOfPages(d))
          .map((d) => " · " + clean(d.file) + pageOfPages(d).replace(" · ", ": "))
          .join("")
    );
  }
  const s = saved[0] || {};
  if (s.kind === "screenshot") return "saved · waiting for Claude to read it";
  const ing = isObj(out.ingest) ? out.ingest : {};
  const name = clean(s.name);
  if (ing.busy) return "saved · " + atlrWords(ing.busy);
  if (ing.error) return "saved · could not be read: " + atlrWords(ing.error);
  const done = list(ing.ingested).find((x) => x.file === name);
  const skip = list(ing.skipped).find((x) => x.file === name);
  if (done) return "saved · read as " + clean(done.source) + pageOfPages(done);
  if (skip) return "saved · not used: " + atlrWords(skip.reason);
  return "saved · read";
  }

  function sendUpload(file, retried) {
  const box = statusData.inbox || {};
  return fetch(API_INBOX, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/octet-stream",
      "X-Atelier-Token": String(box.token || ""),
      "X-Atelier-Filename": encodeURIComponent(file.name),
      "X-Atelier-Modified": String(Math.round(file.lastModified || 0)),
    },
    body: file,
  }).then((r) =>
    r
      .json()
      .catch(() => ({}))
      .then((out) => {
        if (r.status === 403 && !retried)
          return getJson(API_INBOX).then((d) => {
            statusData.inbox = isObj(d) ? d : statusData.inbox;
            return sendUpload(file, true);
          });
        if (!r.ok) throw new Error(clean(out.error) || "HTTP " + r.status);
        return out;
      }),
  );
  }

  function uploadFiles(files, notes) {
  if (!serverMode) {
      say("Adding files needs the local server: open 127.0.0.1:8765.", true);
    return Promise.resolve();
  }
  if (ui.tab !== "status") showTab("status", true);
  for (const n of notes) logUpload(n.name, "info", n.text);
  const box = statusData.inbox || {};
  const max = Number(box.max_bytes) || 20000000;
  let chain = Promise.resolve();
  for (const file of files) {
    const ext = (/\.[^.]+$/.exec(file.name.toLowerCase()) || [""])[0];
    if (!INBOX_TYPES.includes(ext)) {
      logUpload(
        file.name,
        "bad",
        "refused: not a type the inbox takes (saved pages .html or .mhtml, screenshots .png or .jpg, or a .zip)",
      );
      continue;
    }
    if (file.size > max) {
      logUpload(
        file.name,
        "bad",
        "refused: larger than " + Math.round(max / 1e6) + " MB",
      );
      continue;
    }
    chain = chain.then(() =>
      sendUpload(file, false).then(
        (out) => logUpload(file.name, "ok", uploadNote(file, out)),
        (e) => logUpload(file.name, "bad", "refused: " + (e.message || e)),
      ),
    );
  }
  return chain.then(loadStatus);
  }

  // Dropped items: files, or folders walked for their files (a page's _files folder is left
  // out; ingest never needs it).
  function droppedFiles(dt) {
  const notes = [];
  const entries = Array.from(dt.items || [])
    .filter((i) => i.kind === "file")
    .map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null));
  if (!entries.length || entries.some((x) => !x))
    return Promise.resolve({ files: Array.from(dt.files || []), notes });
  const files = [];
  const walk = (entry, depth) => {
    if (entry.isFile)
      return new Promise((ok) =>
        entry.file(
          (f) => ok(files.push(f)),
          () => ok(),
        ),
      );
    if (/_files$/.test(entry.name)) {
      notes.push({
        name: entry.name + "/",
        text: "left out: the saved page itself is enough",
      });
      return Promise.resolve();
    }
    if (depth > 3) return Promise.resolve();
    const reader = entry.createReader();
    return new Promise((ok) => reader.readEntries(ok, () => ok([]))).then(
        (kids) =>
          Promise.all(kids.slice(0, 200).map((k) => walk(k, depth + 1))),
    );
  };
  return Promise.all(entries.map((x) => walk(x, 0))).then(() => ({
    files,
    notes,
  }));
  }

  function hasFiles(e) {
  return (
    Boolean(e.dataTransfer) &&
    Array.from(e.dataTransfer.types || []).includes("Files")
  );
  }

  document.addEventListener("dragover", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  document.body.classList.add("dropping");
  });
  document.addEventListener("dragleave", (e) => {
  if (!e.relatedTarget) document.body.classList.remove("dropping");
  });
  document.addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  document.body.classList.remove("dropping");
  droppedFiles(e.dataTransfer).then(({ files, notes }) =>
    uploadFiles(files, notes),
  );
  });

  // DESIGN 67: a program with several rounds shows the next one still open. The refresh sees to that
  // once a day; the page does when it opens and when a round closes while it is open.
  function turnRounds() {
    for (const p of programs) {
      const r = WHEN.nextRound(p.rounds, clean(p.deadline || ""), now);
      if (!r) continue;
      p.deadline = r.day;
      if (p.status === "past") p.status = "active";
      // the sentence and the hour that were read belong to the round that is over
      const read = isObj(p.assessment) ? p.assessment : {};
      p.assessment = Object.assign({}, read, { deadline_at: r.at, deadline_text: null, deadline_note: null });
    }
  }

  // The deadlines Claude checked (status.json "deadlines.verified"), laid over the items:
  // item.verified holds the entry (short name, mentor, note); a checked date replaces the
  // listed one (kept in item.listed for the panel), "?" when it is not confirmed. Entries
  // whose id is not in the data are listed under the table.
  // A checked date that was a round now over gives way to the next round.
  function applyVerified() {
    for (const p of programs) {
      if (p.listed) {
        p.deadline = p.listed.deadline;
        p.deadline_kind = p.listed.deadline_kind;
      }
      delete p.listed;
      delete p.verified;
    }
    turnRounds();
    statusData.unmatched = [];
    const d = statusData.data;
    const entries =
      d && d.state === "ok" && isObj(d.deadlines)
        ? list(d.deadlines.verified)
        : [];
    for (const v of entries) {
      const item = programs.find((p) => clean(p.id) === clean(v.id));
      if (!item) {
        statusData.unmatched.push(clean(v.short || v.id));
        continue;
      }
      item.verified = v;
      if (v.date && parseDay(v.date) && !WHEN.nextRound(item.rounds, v.date, now)) {
        item.listed = {
          deadline: item.deadline,
          deadline_kind: item.deadline_kind,
        };
        item.deadline = v.date;
        item.deadline_kind = v.confirmed === false ? "unconfirmed" : "real";
      }
    }
  }

  // ---- header (toolbar) navigation -------------------------------------------------------

  function headerRows() {
    return Array.from(document.querySelectorAll("[data-tb-row]"))
      .filter(visible)
      .map((row) => ({
        row,
        items: Array.from(row.querySelectorAll(".tb")).filter(visible),
      }))
      .filter((r) => r.items.length);
  }

  function headerPos(target) {
    const rows = headerRows();
    for (let i = 0; i < rows.length; i++) {
      const j = rows[i].items.indexOf(target);
      if (j >= 0) return { rows, i, j };
    }
    return { rows, i: -1, j: -1 };
  }

  function focusHeaderItem(rows, i, j) {
    const r = rows[i];
    const k = Math.max(0, Math.min(j, r.items.length - 1));
    const node = r.items[k];
    ui.headerCol.set(r.row, k);
    node.focus();
    if (node.id === "search") node.select();
  }

  // Up from the first table row goes to the toolbar; the lens strip below it is on the way
  // back down to the table.
  function moveHeader(target, di, dj) {
    const { rows, i, j } = headerPos(target);
    if (i < 0) return;
    // v8c: Left from the first control of a row reaches the current page in the sidebar.
    if (dj < 0 && j === 0) return sideTab().focus();
    if (dj) return focusHeaderItem(rows, i, j + dj);
    const ni = i + di;
    if (ni < 0) return;
    if (ni >= rows.length) return restore(true);
    const r = rows[ni];
    focusHeaderItem(
      rows,
      ni,
      ui.headerCol.has(r.row) ? ui.headerCol.get(r.row) : 0,
    );
  }

  // ---- v8c: the page sidebar, ⌘↑/⌘↓, the ⋯ menu and the ⌘K jump box -----------------------

  function shownTabs() {
    return TABS.filter((t) => !$("tab-" + t).hidden);
  }

  // The previous or next page in the sidebar; the ends stay put (no wrapping, so holding the
  // key never cycles past where you meant to stop).
  function stepPage(delta, inSidebar) {
    const order = shownTabs();
    const i = order.indexOf(familyOf(ui.tab));
    // P9 QA: New and Coverage have no entry, so step from the one standing in for them, and at
    // an end stay on the page
    const from = i < 0 ? order.indexOf(sideTab().id.slice("tab-".length)) : i;
    const j = Math.max(0, Math.min(order.length - 1, from + delta));
    const t = order[j];
    if (t !== ui.tab && (i >= 0 || j !== from)) showTab(t, !inSidebar);
    if (inSidebar) sideTab().focus();
  }

  // The Due soon rows under the pages (and its "+N more"), in order.
  function dueStops() {
    return Array.from($("due-list").querySelectorAll(".due-row, .due-more"));
  }

  function onPagesKey(e, target) {
    const key = e.key;
    const onTab = Boolean(target.closest(".tab"));
    const due = dueStops();
    const di = due.indexOf(target);
    if (/^[0-9,]$/.test(key)) {
      const t = pageForKey(key);
      if (!t) return;
      e.preventDefault();
      showTab(t, true); // P9: the page you asked for, at its cursor
      return;
    }
    if (di >= 0) {
      // v17: ↑ ↓ move along the Due soon rows; ↑ from the first goes back to your page
      if (key === "ArrowDown" || key === "j") {
        e.preventDefault();
        return due[Math.min(due.length - 1, di + 1)].focus();
      }
      if (key === "ArrowUp" || key === "k") {
        e.preventDefault();
        return di ? due[di - 1].focus() : sideTab().focus();
      }
      if (key === "Enter" || key === " ") {
        e.preventDefault();
        return openDue(target);
      }
      if (key === "d" && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        return dueNotDoing(target);
      }
      if (key === "x" && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        return dueAccept(target);
      }
    }
    switch (key) {
      case "j":
      case "ArrowDown": {
        if (!onTab) return;
        e.preventDefault();
        // ↓ past the last page reaches Due soon
        const order = shownTabs();
        if (familyOf(ui.tab) === order[order.length - 1] && due.length)
          return due[0].focus();
        return stepPage(1, true);
      }
      case "k":
      case "ArrowUp":
        if (!onTab) return;
        e.preventDefault();
        return stepPage(-1, true);
      case "Home":
      case "End":
        if (!onTab) return;
        e.preventDefault();
        return stepPage(key === "Home" ? -10 : 10, true);
      case "ArrowRight": {
        e.preventDefault();
        if (comparing) return restore(true); // no toolbar over the table of labs
        // the toolbar (search first), not the tab row above it: ↑ from there reaches the tabs
        const rows = headerRows();
        const bar = rows.findIndex((r) => r.row.id === "toolbar");
        if (rows.length) focusHeaderItem(rows, Math.max(0, bar), 0);
        return;
      }
      case "Enter":
        if (!onTab) return; // the jump and keys buttons click natively
        e.preventDefault();
        return restore(true);
      case "Escape":
        e.preventDefault();
        return restore(true);
      case "?":
        e.preventDefault();
        return toggleHelp(true);
      case "/":
        if ($("search-wrap").hidden) return;
        e.preventDefault();
        $("search").focus();
        $("search").select();
        return;
      default:
        // P9: no silent keys here either
        if (isLetter(key)) sayBrief(key + " does nothing in the sidebar · Enter goes to the page");
        return;
    }
  }

  function openMoreMenu() {
    openMenu(
      $("more"),
      [
        ["export", "export", null],
        ["import", "import…", null],
        ...THEMES.map((t) => [
          "theme-" + t,
          "appearance: " + THEME_LABELS[t],
          t === prefs.theme ? "· on" : null,
        ]),
        ["add", "+ add entry", null],
        ...googleMenu(),
      ],
      null,
      (v) => {
        if (v.startsWith("theme-")) {
          pushUndo("light or dark");
          setTheme(v.slice(6));
        } else if (v === "gcal-one") googleOne();
        else if (v === "gcal-all") googleAll();
        else $(v === "add" ? "add-entry" : v).click();
      },
    );
  }

  const PAGE_NAMES = Object.fromEntries(PAGES.map((p) => [p.id, p.label]));
  const JUMP_MAX = 60;
  const jumpState = { opts: [], i: 0, back: null, all: null };

  // Everything the jump box can reach: the pages, every named lab, every person (with your
  // own), every program. Each carries what breaks a tie (your star, then fit), an id no other
  // result shares, and its name folded for matching (``t``) with the other names it answers to
  // (``alts``) (DESIGN 42).
  function jumpCandidates() {
    const out = PAGES.filter((p) => p.jump !== false).map((p) => ({
      kind: "page",
      tab: p.id,
      id: "page:" + p.id,
      name: p.label,
      note: "page" + (p.key ? " · " + p.key : ""),
      star: false,
      fit: 0,
    }));
    const labs = jumpLabs();
    out.push(...labs, ...jumpPeople(labs));
    const progs = programs.concat(
      manualItems().filter((m) => m.kind !== "person"),
    );
    // Programs of one name say what tells them apart ("Tidepool Hacks" twice read as one listed
    // twice): who runs each when the organisers differ, else the day when the days differ (one
    // organiser's daily "Gallery Night"). Nothing that repeats on every line.
    const named = new Map();
    for (const p of progs) {
      if (p.manual) continue;
      const k = fullNameKey(displayTitle(p));
      if (!named.has(k)) named.set(k, []);
      named.get(k).push(p);
    }
    const orgOf = (p) => clean(p.organisation || "");
    const dayOf = (p) => (rowDayText(p) || { date: "" }).date;
    const differ = (ps, f) => new Set(ps.map(f)).size > 1;
    for (const p of progs) {
      const name = clean(displayTitle(p));
      const same = p.manual ? [] : named.get(fullNameKey(name));
      const tell = [];
      if (same.length > 1) {
        const byOrg = differ(same, orgOf);
        if (byOrg && orgOf(p)) tell.push(orgOf(p));
        const twins = byOrg ? same.filter((q) => orgOf(q) === orgOf(p)) : same;
        if (twins.length > 1 && differ(twins, dayOf) && dayOf(p)) tell.push(dayOf(p));
      }
      out.push({
        kind: "item",
        id: clean(p.id),
        name,
        note: [WORTH.jumpNote(p) || (isTalk(p) ? "talk" : "program")].concat(tell).join(" · "),
        under: Boolean(WORTH.part(p)),
        star: isStarred(p),
        fit: jumpFit(p),
      });
    }
    const seen = new Set();
    return out
      .filter((c) => !seen.has(c.id) && seen.add(c.id))
      .map((c) =>
        Object.assign(c, {
          t: foldText(c.name),
          k: fullNameKey(c.name),
          alts: c.alts || [],
        }),
      );
  }

  const jumpFit = (item) => (shownFit(item) || { n: 0 }).n;

  // Lower case without accents, so "Châu" is one word and "chau" finds it (as personNameKey).
  const foldText = (s) =>
    clean(s).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

  // A name as written, every word kept: "Ambrose T. Marsh" is not "Ambrose Marsh".
  const fullNameKey = (s) =>
    foldText(s)
      .replace(/[^a-z0-9]+/g, " ")
      .trim();

  // A department named as a department: a roster's label ("Computer Science affiliates and visiting
  // scholars", "Humanities Division directory") loses the roster's words.
  const ROSTER_WORDS =
    /\s+(?:faculty associates|faculty affiliates|affiliated faculty|affiliates and visiting scholars|affiliates|visiting scholars|directory|faculty)$/i;
  function jumpDepts(members) {
    const out = [];
    for (const m of members)
      for (const d of list(m.departments).map(clean).filter(Boolean)) {
        const bare = d.replace(ROSTER_WORDS, "");
        const short = DEPT_SHORT[d] || DEPT_SHORT[bare] || bare;
        if (!out.includes(short)) out.push(short);
      }
    return out;
  }

  // One result per person (DESIGN 42), one per row People shows except where People shows one
  // name more than once: records of one name as written that no identifier tells apart are one
  // result (one read three times is one), landing on the starred, then best-rated record. A middle initial
  // is part of the name, so "Ambrose T. Marsh" never joins Ambrose Marsh. Two people of one
  // name keep a result each, told apart by a department the other lacks. Your own entries never
  // merge. A person is also found by the names of the copies People folded into the row ("Nora
  // P. Quell"), by their lab's name when the lab has no result of its own ("Vale Lab"), and,
  // when no lab result holds them, by the lab their summary names ("the TIDE Lab"); the note
  // then says which lab matched. A record titled as a lab that has a result ("Lakeshore Interactive
  // + Fabrics (WEFT) Lab") is found through that result, not as a second line.
  function jumpPeople(labs) {
    const inLabs = new Set(labs.flatMap((c) => c.members));
    const shown = new Set(labs.flatMap((c) => c.members.map(labKeyOf)));
    const labByName = new Map(labs.map((l) => [fullNameKey(l.name), l]));
    const labByWord = new Map();
    for (const l of labs) for (const a of l.alts) labByWord.set(a.t, l);
    const copyTitle = new Map(
      foldedCopies.map((c) => [clean(c.id), clean(c.title)]),
    );
    const byName = new Map();
    for (const f of faculty.concat(
      manualItems().filter((m) => m.kind === "person"),
    )) {
      if (!f.manual) {
        const lab =
          labByName.get(fullNameKey(f.title)) ||
          labWordAcronyms([clean(f.title)])
            .map((x) => labByWord.get(x.a))
            .find(Boolean);
        if (lab) {
          lab.star = lab.star || isStarred(f);
          lab.alts.push({ t: foldText(f.title) }); // its full title still finds the lab
          continue;
        }
      }
      const k = (f.manual ? "manual:" : "") + (fullNameKey(f.title) || clean(f.id));
      if (!byName.has(k)) byName.set(k, []);
      byName.get(k).push(f);
    }
    const out = [];
    for (const same of byName.values()) {
      const people = [];
      for (const f of same) {
        const one = f.manual
          ? null
          : people.find((p) => p.every((g) => idTie(f, g) !== "differ"));
        if (one) one.push(f);
        else people.push([f]);
      }
      for (const p of people) {
        const lead = p
          .slice()
          .sort(
            (a, b) =>
              isStarred(b) - isStarred(a) ||
              jumpFit(b) - jumpFit(a) ||
              leadScore(b) - leadScore(a),
          )[0];
        const alts = [];
        for (const m of p) {
          for (const id of copyIds.get(clean(m.id)) || [])
            if (copyTitle.get(id)) alts.push({ t: foldText(copyTitle.get(id)) });
          const only = labLinkKey(m) && labNameText(m) ? "" : labOnlyNamed(m);
          const lab = only ? "" : jumpLabText(labNameText(m), true);
          if (lab && !shown.has(labKeyOf(m)))
            alts.push({ t: foldText(lab), lab: true, note: "person · " + lab });
          if (only)
            alts.push({
              t: foldText(only),
              lab: true,
              note: "person · " + only + ", unconfirmed",
            });
        }
        if (!p.some((m) => inLabs.has(m)))
          for (const x of labWordAcronyms(p.map((m) => summaryOf(m))))
            alts.push({ t: x.a, acronym: true, note: "person · " + x.label });
        out.push({
          kind: "item",
          id: clean(lead.id),
          name: clean(lead.title),
          note: "person" + (people.length > 1 ? " · " + tellApart(p, people) : ""),
          star: p.some(isStarred),
          fit: jumpFit(lead),
          alts,
        });
      }
    }
    return out;
  }

  // What tells one of several people of one name apart: up to two departments the others lack.
  function tellApart(p, people) {
    if (p.some((m) => m.manual)) return "added by you";
    const others = new Set(jumpDepts(people.filter((q) => q !== p).flat()));
    const own = jumpDepts(p);
    const mine = own.filter((d) => !others.has(d));
    return (mine.length ? mine : own).slice(0, 2).join(", ") || "no department listed";
  }

  // Each named lab, keyed and named as People keys and names it (labKeyOf, labNameOf), so "weft"
  // finds the WEFT lab. Its note says whose it is. A lab whose name only repeats a
  // person's name ("Fen lab", "Vale's Lab", "Dunmore's Group Home Page") is no result: the person's
  // own line finds it. The note names the leader on the user's own list first, and Enter lands on
  // them when People draws no row for the lab.
  function jumpLabs() {
    if (RESEARCH) return jumpLabRecords();
    const labs = new Map();
    for (const f of faculty) {
      const k = labKeyOf(f);
      if (!k) continue;
      if (!labs.has(k)) labs.set(k, []);
      labs.get(k).push(f);
    }
    const surnames = new Set(
      faculty.map((f) => fullNameKey(f.title).split(" ").pop()),
    );
    const out = [];
    for (const [key, members] of labs) {
      if (!members.some((m) => labNameText(m))) continue;
      const name = jumpLabText(labNameOf(members));
      if (labRepeatsName(name, members, surnames)) continue;
      const ranked = members
        .slice()
        .sort(
          (a, b) =>
            leadsLab(b) - leadsLab(a) ||
            isStarred(b) - isStarred(a) ||
            jumpFit(b) - jumpFit(a),
        );
      const whose = [];
      const seenName = new Set();
      for (const m of ranked) {
        const k = personNameKey(m.title).replace(/ .* /, " "); // "Marisol I." is "Marisol Ione"
        if (seenName.has(k)) continue;
        seenName.add(k);
        whose.push(clean(m.title));
      }
      out.push({
        kind: "lab",
        id: "lab:" + key,
        lab: key,
        to: clean(ranked[0].id),
        name,
        note:
          "lab · " +
          (whose.length <= 2
            ? whose.join(" and ")
            : whose[0] + " and " + plural(whose.length - 1, "other", "others")),
        star: members.some(isStarred),
        fit: Math.max(...members.map(jumpFit)),
        alts: labAliases(name, members).map((a) => ({ t: a, acronym: true })),
        members,
      });
    }
    return out;
  }

  // Labs as records (data.labs, research_contract.py): found by the name as the lab writes it, the
  // short name, every acronym in either ("LLL", "Lantern Language Lab") and the other names it goes
  // by. The note says its field, who leads it, outside the home organization where it is, and the
  // other name that was typed.
  function jumpLabRecords() {
    const short = new Map(list(data.fields).map((f) => [f.id, clean(f.short)]));
    return data.labs.map((l) => {
      const name = clean(l.name);
      const people = list(l.leaders).map((id) => byId.get(id)).filter(Boolean);
      const led = people.length
        ? people.map((p) => clean(p.title))
        : list(l.members)
            .filter((m) => m.role === "leader")
            .map((m) => clean(m.name));
      const acronyms = new Set(labAliases(name, people).concat(labAliases(clean(l.short), [])));
      const org = l.org && l.org !== data.home ? clean(l.org) : "";
      const note = [
        clean(l.kind || "") || (l.program ? "program" : "lab"),
        led.length > 2 ? led[0] + " and " + plural(led.length - 1, "other", "others") : led.join(" and "),
        org,
      ]
        .filter(Boolean)
        .join(" · ");
      const others = list(l.other_names).map(clean);
      return {
        kind: "lab",
        rec: l,
        id: l.id,
        to: l.id,
        name,
        field: short.has(l.field_main) ? { id: l.field_main, short: short.get(l.field_main) } : null,
        note,
        star: window.AtlrLabMarks.marked(l, "star", (id) => store.rec(id)),
        fit: Math.max(0, ...people.map(jumpFit)),
        alts: [{ t: foldText(l.short) }].concat(
          Array.from(acronyms, (a) => ({ t: a, acronym: true })),
          others.map((n) => ({ t: foldText(n), note: note + " · also called " + n })),
        ),
        members: people.concat(list(l.members).map((m) => byId.get(m.id)).filter(Boolean)),
      };
    });
  }

  // A lab's name read as a name (QA P10: notes read "rowse lab members", "Dunmore's Group Home
  // Page", and a crawl's sentence was a lab): the page or roster words a crawl ends it with go,
  // so does a sentence running on from it ("... Group is now recruiting ..."), and
  // with ``cap`` an all-lower-case name is capitalised, so one lab reads one way ("Rowse Lab").
  function jumpLabText(s, cap) {
    let t = clean(s).replace(/\s+(?:is|are|was|were|has|have|welcomes?|seeks?)\s.*$/i, "");
    for (let was = ""; was !== t; ) {
      was = t;
      t = t.replace(/[\s,:|\u2013\u2014-]+(?:home\s?page|web\s?site|site|page|members|people)$/i, "");
    }
    if (cap && t === t.toLowerCase()) t = t.replace(/(^|\s)[a-z]/g, (x) => x.toUpperCase());
    return t;
  }

  const LAB_FILLER = new Set(
    "the lab labs laboratory group research team home page homepage website site members s of and dr prof professor".split(
      " ",
    ),
  );
  // A lab name made only of a person's name and the words every lab name has.
  function labRepeatsName(name, members, surnames) {
    const own = new Set(members.flatMap((m) => fullNameKey(m.title).split(" ")));
    return fullNameKey(name)
      .split(" ")
      .filter((w) => w && !LAB_FILLER.has(w))
      .every((w) => own.has(w) || surnames.has(w));
  }

  const summaryOf = (item) => clean((profileOf(item) || {}).summary || "");

  // An acronym of three or more capitals that names a lab in so many words: "the TIDE Lab",
  // "the Lakeshore Interactive + Fabrics (WEFT) Lab", "the NLP Group" (never "the AI Lab": two letters).
  // ``a`` is the acronym to match, ``label`` the words that named it ("TIDE Lab").
  function labWordAcronyms(texts) {
    const out = new Map();
    for (const t of texts)
      for (const m of t.matchAll(
        /\b([A-Z][A-Z0-9+&]{2,9})\)?\s+(Lab|Laboratory|Group)\b/g,
      ))
        if (!out.has(m[1].toLowerCase()))
          out.set(m[1].toLowerCase(), m[1] + " " + m[2]);
    return Array.from(out, ([a, label]) => ({ a, label }));
  }

  // The acronyms a lab goes by: one that names a lab in its name or a professor's summary
  // (labWordAcronyms), or one in brackets there when it abbreviates the lab's name: its first
  // letter starts the name and its letters come in order ("(NSF)" in a summary is a funder).
  function labAliases(name, members) {
    const base = name.toLowerCase().replace(/^the\s+/, "");
    const texts = [name].concat(members.map(summaryOf));
    const out = new Set(labWordAcronyms(texts).map((x) => x.a));
    for (const t of texts)
      for (const m of t.matchAll(/\(([A-Z][A-Za-z0-9+&-]{1,11})\)/g)) {
        const a = m[1].toLowerCase();
        if (a[0] !== base[0]) continue;
        let at = 0;
        for (const ch of a.replace(/[^a-z0-9]/g, "")) {
          at = base.indexOf(ch, at);
          if (at < 0) break;
          at++;
        }
        if (at > 0) out.add(a);
      }
    return Array.from(out);
  }

  const isWordStart = (t, n) => n === 0 || !/[a-z0-9]/.test(t[n - 1]);

  // One query word against a folded name: an exact whole word ("fen" in "Orrin Fen", only with
  // ``whole``; one letter is a whole word only beside other words, as the "s" of "Sorrel S.
  // Thistlewood", so "s" alone never ranks an initial "S." first) > the start of the name's
  // first word ("Fenella") > the start of another word > inside a word > the letters in order
  // (fewer gaps and more word starts score higher). -1 = no match.
  function wordScore(q, t, whole) {
    let best = -1;
    for (let at = t.indexOf(q); at >= 0; at = t.indexOf(q, at + 1)) {
      const start = isWordStart(t, at);
      const exact = whole && start && !/[a-z0-9]/.test(t[at + q.length] || "");
      best = Math.max(best, exact ? 120 : start ? (at === 0 ? 110 : 100) : 60);
    }
    if (best >= 0) return best;
    if (t.replace(/[^a-z0-9]/g, "").includes(q)) return 90;
    let pos = -1;
    let first = -1;
    let gaps = 0;
    let starts = 0;
    for (const c of q) {
      const n = t.indexOf(c, pos + 1);
      if (n < 0) return -1;
      if (first < 0) first = n;
      else if (n !== pos + 1) gaps++;
      if (isWordStart(t, n)) starts++;
      pos = n;
    }
    return Math.max(
      1,
      40 - gaps * 6 - (pos - first + 1 - q.length) / 2 + starts * 3,
    );
  }

  // The query's words against a name; with ``via`` (a lab's name the person is also found by),
  // each word scores the better of the two, a word only the lab's name has at its word starts
  // and 15 lower, so a name of one's own comes first ("vale": Dmitri Vale, then his lab).
  function fuzzyScore(words, t, whole, via) {
    let total = 0;
    for (const q of words) {
      const w = whole && (q.length > 1 || words.length > 1);
      let s = wordScore(q, t, w);
      if (via) {
        const v = wordScore(q, via, w);
        if (v >= 100) s = Math.max(s, v - 15);
      }
      if (s < 0) return -1;
      total += s;
    }
    return total;
  }

  // The query's words, folded as names are; the punctuation around a word goes ("n." → "n").
  const jumpWords = (query) =>
    foldText(query)
      .split(/\s+/)
      .map((w) => w.replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, ""))
      .filter(Boolean);

  // A result's score: its name's, or the best of the other names it answers to (an acronym
  // counts only whole or by its start, never as letters scattered through it; a lab's name as
  // fuzzyScore's ``via``; neither for one letter, which means a page or a name's first letter),
  // with the note that says which name matched. A page whose words start the way the query's do is ``top``:
  // pages are few and a page is what one or two letters most often mean ("fund" is Funded, not
  // a wall of "... Fund"), so a page scores as it always did, with no whole-word lift.
  // ``exact``: 4 for the name as typed; a lab's names are read as the search on Research reads them ("the
  // Lantern Laboratory" is the Lantern Lab), and another name of a lab counts a little less.
  function jumpScore(words, c, query, key) {
    const page = c.kind === "page";
    let s = fuzzyScore(words, c.t, !page);
    let note = c.note;
    const letter = words.length === 1 && words[0].length === 1;
    for (const a of c.alts) {
      if (letter && (a.acronym || a.lab)) continue;
      const t = a.acronym
        ? words.length === 1 && wordScore(words[0], a.t, true) >= 100
          ? wordScore(words[0], a.t, true)
          : -1
        : a.lab
          ? fuzzyScore(words, c.t, true, a.t)
          : fuzzyScore(words, a.t, true);
      if (t > s) {
        s = t;
        note = a.note || c.note;
      }
    }
    const named = c.rec && !letter ? RS.nameAnswers(c.rec, query) : 0;
    if (named >= RS.EXACT) s = Math.max(s, 120 * words.length);
    const exact = c.k === key ? 4 : named >= RS.EXACT ? named : 0;
    const top = page && s > 0 && words.every((q) => wordScore(q, c.t, false) >= 100);
    return { s, note, exact, top, first: top && wordScore(words[0], c.t, false) === 110 };
  }

  // Pages that start the query's way first; then best score; a tie goes to the name typed
  // exactly ("Lucan Hallam-Greer" before "Lucan Pryor Hallam-Greer"), then your star, then the
  // higher fit, then the shorter name. A page leads by a later word ("list" of "Email list") only
  // when no person has the query as words of their name: "li" is someone surnamed Li, not the
  // Email list.
  function jumpMatches(query) {
    const all = jumpState.all || jumpCandidates();
    const words = jumpWords(query);
    if (!words.length) return all.filter((c) => c.kind === "page");
    const key = fullNameKey(query);
    let named = null;
    const someoneNamed = () => {
      if (named === null)
        named = all.some(
          (c) =>
            c.kind === "item" &&
            c.note.startsWith("person") &&
            fuzzyScore(words, c.t, true) === 120 * words.length,
        );
      return named;
    };
    return all
      .map((c, i) => ({ c, i, ...jumpScore(words, c, query, key) }))
      .filter((m) => m.s > 0)
      .map((m) => ({
        ...m,
        s: m.s + (m.c.kind === "page" ? 5 : 0),
        top: m.first || (m.top && key.length > 1 && !someoneNamed()),
      }))
      .sort(
        (a, b) =>
          b.top - a.top ||
          b.s - a.s ||
          b.exact - a.exact ||
          b.c.star - a.c.star ||
          b.c.fit - a.c.fit ||
          a.c.name.length - b.c.name.length ||
          a.i - b.i,
      )
      .slice(0, JUMP_MAX)
      .map((m) => (m.note === m.c.note ? m.c : { ...m.c, note: m.note }));
  }

  function renderJump() {
    const list = $("jump-list");
    const input = $("jump-input");
    jumpState.opts = jumpMatches(input.value);
    jumpState.i = Math.max(0, Math.min(jumpState.i, jumpState.opts.length - 1));
    if (!jumpState.opts.length) {
      list.replaceChildren(
        el("p", "jump-none", "No match. Letters in order are enough."),
      );
      input.removeAttribute("aria-activedescendant");
      return;
    }
    list.replaceChildren(
      ...jumpState.opts.map((c, n) => {
        const o = el("div", "jump-opt");
        o.id = "jump-opt-" + n;
        o.setAttribute("role", "option");
        o.setAttribute("aria-selected", n === jumpState.i ? "true" : "false");
        o.dataset.n = String(n);
        o.dataset.id = c.id;
        const kind = el("span", "jump-kind" + (c.under ? " jump-under" : ""));
        if (c.field) kind.append(el("span", "jump-field", c.field.short), " · ");
        kind.append(c.note);
        o.append(el("span", "jump-name", c.name), kind);
        return o;
      }),
    );
    markJump();
  }

  function markJump() {
    const list = $("jump-list");
    for (const o of list.querySelectorAll(".jump-opt"))
      o.setAttribute(
        "aria-selected",
        o.dataset.n === String(jumpState.i) ? "true" : "false",
      );
    const on = list.querySelector('.jump-opt[aria-selected="true"]');
    if (!on) return;
    $("jump-input").setAttribute("aria-activedescendant", on.id);
    on.scrollIntoView({ block: "nearest" });
  }

  function isJumpOpen() {
    return !$("jump").hidden;
  }

  function openJump() {
    closeFloating();
    if (!isJumpOpen()) jumpState.back = document.activeElement;
    $("jump").hidden = false;
    $("jump-input").value = "";
    jumpState.i = 0;
    jumpState.all = jumpCandidates(); // read once per opening, not per key
    renderJump();
    $("jump-input").focus();
  }

  function closeJump(refocus) {
    if (!isJumpOpen()) return;
    $("jump").hidden = true;
    jumpState.all = null;
    const back = jumpState.back;
    jumpState.back = null;
    if (!refocus) return;
    if (back && back.isConnected && visible(back) && back !== document.body)
      back.focus();
    else restore(true);
  }

  // The row ``id`` of a list; the end of a long table is put on the page only when the row is there.
  function rowFor(tab, id) {
    const host = panel(tab);
    const find = () => host.querySelector('tr[data-nav][data-key="' + CSS.escape(id) + '"]');
    const tail = tails.get(host);
    const row = find();
    if (row || !tail || !tail.nodes.some((n) => n.dataset.key === id)) return row;
    takeTail(host, true);
    return find();
  }

  // Go to a person's or program's row. If the search, a smart filter, the follow-up filter or a
  // fold hides it, loosen those step by step until the row is on the page. ``lab``: land on that
  // lab's row when People draws one (a lab of two or more, or any named lab under labs first),
  // else on the professor ``id``, whose dept/lab cell names the lab.
  function jumpToRow(to, lab, undone) {
    const item = EVENTS.rowOf(findItem(to)); // the date of an event stands in the event's row
    if (!item) return;
    const id = clean(item.id);
    if (isTask(item)) return toTask(id);
    const tab = isFacultyItem(item) ? "people" : "deadlines";
    if (!undone) pushUndo("jump");
    if (RESEARCH && isFacultyItem(item)) return goResearch(item);
    searchFor(tab);
    if (stale.has(tab)) drawList(tab); // an undrawn list can't say whether the row is there
    const labRowKey = lab ? "lab:" + lab : "";
    if (labRowKey && rowFor(tab, labRowKey)) return landOn(tab, labRowKey);
    if (tab === "deadlines" && !isStarred(item)) ui.oppSee = "everything";
    const at = clean(item.id);
    // a starred program whose table row is folded still stands in the Starred section
    const landing = () =>
      rowFor(tab, at) ? at : rowFor(tab, STARRED.copyKey(at)) ? STARRED.copyKey(at) : "";
    const loosen = [
      () => {
        ui.sought = id;
        WORTH.reveal(item); // DESIGN 64: under the line, its fold opens and nothing is cleared
      },
      // DESIGN 33: a passed star needs only its fold listed, never the filters cleared first
      ...(tab === "deadlines" && isStarred(item) && starPassed(item)
        ? [
            () => {
              ui.starPast[starTab()] = true;
              ui.starHid[starTab()] = "";
            },
          ]
        : []),
      () => {
        if (labKeyOf(item)) ui.openLabs.add(labKeyOf(item));
        ui.ai = "any";
        ui.field = "";
        $("search").value = "";
        setFocusList([]);
        ui.due = false;
        ui.tier = "";
        if (isTalk(item)) ui.talks = true;
      },
      () => {
        if (tab === "people") {
          ui.unprofiled = true;
          ui.outside = true;
        } else {
          ui.oppSee = "everything";
          const part = dateGroup(item);
          if (OPP_FOLDS[part] && !todoView().open(part)) ui.dlFold[part] = !ui.dlFold[part];
        }
      },
    ];
    for (let k = 0; k < loosen.length && !landing(); k++) {
      loosen[k]();
      rerenderAll();
    }
    landOn(tab, labRowKey && rowFor(tab, labRowKey) ? labRowKey : landing() || at);
  }

  function landOn(tab, rowKey) {
    ui.nav[tab].rowKey = rowKey;
    ui.nav[tab].rowIndex = 0;
    ui.nav[tab].colKey = DEFAULT_COL[tab];
    if (ui.tab === tab) restore(true);
    else showTab(tab, true);
  }

  function goJump() {
    const c = jumpState.opts[jumpState.i];
    if (!c) return;
    closeJump(false);
    if (c.kind === "page") showTab(c.tab, true);
    else if (c.kind === "lab") jumpToRow(c.to, c.lab);
    else jumpToRow(c.id);
  }

  function onJumpKey(e) {
    e.stopPropagation();
    switch (e.key) {
      case "ArrowDown":
      case "ArrowUp": {
        e.preventDefault();
        const n = jumpState.opts.length;
        if (!n) return;
        jumpState.i = Math.max(
          0,
          Math.min(n - 1, jumpState.i + (e.key === "ArrowDown" ? 1 : -1)),
        );
        return markJump();
      }
      case "Enter":
        e.preventDefault();
        return goJump();
      case "Escape":
        e.preventDefault();
        return closeJump(true);
      case "Tab":
        e.preventDefault();
        return;
      case "k":
        if (e.metaKey || e.ctrlKey) {
          e.preventDefault();
          return closeJump(true);
        }
        return;
      default:
        return;
    }
  }

  function onHeaderKey(e, target) {
    const key = e.key;
    if (target.id === "search") {
      const v = target.value;
      const s = target.selectionStart;
      const t = target.selectionEnd;
      const all = v.length === 0 || (s === 0 && t === v.length);
      // P9: Esc with text clears it and stays in the box (one undo step); Esc again, or Enter,
      // goes to the table
      if (key === "Escape" && v) {
        e.preventDefault();
        clearSearch();
        return;
      }
      if (key === "Escape" || key === "Enter") {
        e.preventDefault();
        return restore(true);
      }
      if (key === "ArrowDown") {
        e.preventDefault();
        return moveHeader(target, 1, 0);
      }
      if (key === "ArrowUp") {
        e.preventDefault();
        return moveHeader(target, -1, 0);
      }
      if (key === "ArrowLeft" && (all || (s === 0 && t === 0))) {
        e.preventDefault();
        return moveHeader(target, 0, -1);
      }
      if (key === "ArrowRight" && (all || (s === v.length && t === v.length))) {
        e.preventDefault();
        return moveHeader(target, 0, 1);
      }
      return; // typing
    }
    switch (key) {
      case "ArrowLeft":
        e.preventDefault();
        return moveHeader(target, 0, -1);
      case "ArrowRight":
        e.preventDefault();
        return moveHeader(target, 0, 1);
      case "ArrowUp":
        e.preventDefault();
        return moveHeader(target, -1, 0);
      case "ArrowDown":
        e.preventDefault();
        return moveHeader(target, 1, 0);
      case "Home":
        e.preventDefault();
        return moveHeader(target, 0, -1000);
      case "End":
        e.preventDefault();
        return moveHeader(target, 0, 1000);
      case "Escape":
        e.preventDefault();
        return restore(true);
      case "?":
        e.preventDefault();
        return toggleHelp(true);
      case "/":
        if ($("search-wrap").hidden) return;
        e.preventDefault();
        $("search").focus();
        $("search").select();
        return;
      default:
        // DESIGN 50: the toolbar's own menus answer their letters here too ("AI involvement
        // filter (a)" said "a does nothing in the toolbar")
        if (!e.metaKey && !e.ctrlKey && !e.altKey && ui.tab === "people" && (key === "a" || key === "f")) {
          e.preventDefault();
          return key === "a" ? openAiMenu() : openFieldMenu();
        }
        if (!e.metaKey && !e.ctrlKey && !e.altKey && onResearch() && ["b", "g", "G"].includes(key)) {
          e.preventDefault();
          if (key === "b") return setGrouping(flipTo(), false);
          return setSee(window.AtlrResearchState.step(ui.rs[seeKey()], key === "g" ? 1 : -1), true);
        }
        if (!e.metaKey && !e.ctrlKey && !e.altKey && key === "e" && (ui.tab === "people" || ui.tab === "starred")) {
          e.preventDefault();
          return openSmartFilterMenu();
        }
        // Enter / Space click the button natively; a letter says it does nothing here (P9)
        if (isLetter(key)) sayBrief(key + " does nothing in the toolbar · Esc goes to the table");
        return;
    }
  }

  // The search text goes, as one undo step of its own (⌘Z brings it back). Esc is one level up,
  // so the cursor goes back to the row it was on before the search, unless you moved it to
  // another result (then it stays on that one, now in its place in the whole list).
  function clearSearch() {
    const s = $("search");
    if (!s.value || $("search-wrap").hidden) return false;
    const nav = ui.nav[ui.tab];
    const rows = navRows();
    const here = nav.rowKey;
    const moved = here && rows.length && rows[0].dataset.key !== here;
    const from = searchFrom && searchFrom.tab === ui.tab ? searchFrom : null;
    pushUndo("search");
    s.value = "";
    searchSession = true; // this step is the undo step: the input below must not add another
    s.dispatchEvent(new Event("input"));
    searchSession = false;
    searchFrom = null;
    if (moved) nav.rowKey = here;
    else if (from) {
      nav.rowKey = from.rowKey;
      nav.rowIndex = from.rowIndex;
    }
    return true;
  }

  function isTextField(target) {
    return Boolean(
      target &&
      target.closest &&
      (target.closest("textarea") ||
        target.closest(
          "input:not([type=radio]):not([type=checkbox]):not([type=file])",
        )),
    );
  }

  // P9 (DESIGN 41): no silent keys. A letter that does nothing where it is pressed says so in
  // one quiet line, naming where it does work when that is one or two pages.
  const KEY_ONLY = {
    a: "Research",
    b: "Research and Starred",
    e: "Research and Starred",
    g: RESEARCH ? "Research and Starred" : "Research",
    G: "Research and Starred",
    h: "To do",
    t: "Opportunities",
    u: "Research, Starred and Email list",
    "=": "Research, Starred and Email list",
    v: "Research, Starred and Email list",
    y: "Opportunities",
    w: "Opportunities",
  };

  function notHere(key) {
    const page = PAGE_NAMES[ui.tab] || "";
    const where = own(KEY_ONLY, key) ? KEY_ONLY[key] : "";
    if (where && !where.split(/, | and /).includes(page))
      return sayBrief(key + ": " + where + " only");
    const kit = ui.tab === "todo" && td.open;
    sayBrief(key + " does nothing " + (kit ? "in a kit" : page ? "on " + page : "here"));
  }

  const isLetter = (key) => /^[a-zA-Z]$/.test(key);

  // P9: Tab and ⇧Tab move between the regions, sidebar → toolbar → table → details (when open),
  // and wrap; they never reach the page body. Arrows move inside a region. The toolbar gets its
  // last-used control back, the table its cursor cell.
  let lastBar = null;

  // Combined QA (DESIGN 50): Due soon is a region of its own, between the pages and the
  // toolbar, so Tab reaches it without opening every page on the way (↓ through the sidebar
  // switched the page at each step, and Applications was lost).
  let lastDue = null;

  function regionOf(node) {
    if (!node || node === document.body || node === document.documentElement) return "";
    if (node.closest("#due-list")) return "due";
    if (node.closest("#pages")) return "side";
    if (node.closest(".top")) return "bar";
    if (node.closest("#detail")) return "detail";
    return "list";
  }

  // True only when focus really arrived in region r (a hidden target takes no focus).
  function toRegion(r) {
    toRegionTry(r);
    return regionOf(document.activeElement) === r;
  }

  function toRegionTry(r) {
    if (r === "side") return sideTab().focus();
    if (r === "due") {
      const due = dueStops();
      if (!due.length) return;
      return (lastDue && due.includes(lastDue) ? lastDue : due[0]).focus();
    }
    if (r === "bar") {
      if (
        lastBar &&
        lastBar.isConnected &&
        headerRows().some((row) => row.items.includes(lastBar))
      ) {
        lastBar.focus();
        if (lastBar.id === "search") lastBar.select();
        return;
      }
      return toToolbar();
    }
    if (r === "detail") {
      if (!ui.panel || $("detail").hidden) return;
      return toDetail();
    }
    restore(true);
  }

  function tabRegion(dir) {
    const order = ["side", "due", "bar", "list", "detail"];
    const at = regionOf(document.activeElement);
    if (at === "due") lastDue = document.activeElement;
    // from nowhere (the body): Tab lands on the table's cursor, ⇧Tab on the toolbar
    let i = at ? order.indexOf(at) : dir > 0 ? 2 : 3;
    for (let n = 0; n < order.length; n++) {
      i = (i + dir + order.length) % order.length;
      if (toRegion(order[i])) return;
    }
  }

  // DESIGN 63 (D080): a key pressed in the details that acts on their record leaves you on the same
  // control there, also after the box of a note, a rating or a menu. When the record left the list you
  // go on in the list, at the row that took its place. The arrows, Tab, Esc and ⌘Z say themselves
  // where you go.
  function onPageKey(e) {
    const place = placeInDetail();
    heldPlace = null;
    onKey(e);
    if (!place || e.metaKey || e.ctrlKey || e.key.length > 1) return;
    const at = document.activeElement;
    if (at.closest("#note-editor, #rate-box, #menu")) heldPlace = place;
    else if (at === document.body || panel(ui.tab).contains(at)) backInDetail(place);
    else if (ui.panel && inDetail() && detailFor !== place.record && !/^[jk]$/.test(e.key)) restore(true);
  }

  function onKey(e) {
    const key = e.key;
    const target = e.target;
    if (isHelpOpen()) {
      if (key === "Escape" || key === "?") {
        e.preventDefault();
        toggleHelp(false);
      } else if (key === "Tab") e.preventDefault();
      else if (!e.metaKey && !e.ctrlKey && !e.altKey && scrollHelp(key))
        e.preventDefault();
      return;
    }
    if (
      target &&
      target.closest &&
      target.closest("#entry, #lens-dialog, #you-dialog, #area-dialog, #menu, #note-editor, #jump")
    )
      return;
    // A dialog is open but focus is outside it (a click on its text or the backdrop, or the
    // window coming back to the front): Esc still cancels it, any other key returns to it.
    const dialog = openDialog();
    if (dialog) {
      e.preventDefault();
      if (key === "Escape") return dialog.cancel();
      return dialog.first().focus();
    }
    if (key === "Tab" && !e.metaKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      return tabRegion(e.shiftKey ? -1 : 1);
    }
    // DESIGN 66: ⌥⇧ and an arrow, Home or End moves the row the cursor is on (⌘ too: to the end). In a
    // text box these keys stay the system's own; ⌃⌥ belongs to VoiceOver.
    if (
      e.altKey && e.shiftKey && onResearch() && !comparing && !(IS_MAC && e.ctrlKey) &&
      ["list", ""].includes(regionOf(target)) && !isTextField(target) && ORDER.key(e, e.metaKey || e.ctrlKey)
    )
      return e.preventDefault();
    if (e.metaKey || e.ctrlKey) {
      // ⌘K opens the jump box from anywhere, the search box included.
      if (!e.altKey && !e.shiftKey && key.toLowerCase() === "k") {
        e.preventDefault();
        return openJump();
      }
      // ⌘/Ctrl+Enter in the search box: search by meaning (the box's text, then back to the table).
      if (
        key === "Enter" &&
        !e.altKey &&
        !e.shiftKey &&
        target &&
        target.id === "search"
      ) {
        e.preventDefault();
        startMeaning();
        return restore(true);
      }
      // ⌘/Ctrl+Enter on a focused link is left to the browser: a trusted background open.
      if (e.altKey || isTextField(target)) return;
      const k = key.toLowerCase();
      if (!e.shiftKey && (key === "ArrowDown" || key === "ArrowUp")) {
        e.preventDefault();
        return stepPage(
          key === "ArrowDown" ? 1 : -1,
          Boolean(target.closest && target.closest("#pages .tab")),
        );
      }
      if (k === "z") {
        e.preventDefault();
        return undo(e.shiftKey);
      }
      if (k === "y" && e.ctrlKey) {
        e.preventDefault();
        return undo(true);
      }
      if (k === "c" && !e.shiftKey) {
        const sel = window.getSelection();
        if (sel && sel.toString()) return;
        if (copyNow()) e.preventDefault();
      }
      return;
    }
    if (
      e.altKey && !e.shiftKey && onResearch() && regionOf(target) === "list" &&
      (key === "ArrowDown" || key === "ArrowUp")
    ) {
      e.preventDefault();
      return moveHeading(key === "ArrowDown" ? 1 : -1);
    }
    if (e.altKey) return;
    // Page keys work from the toolbar too, except while typing in search.
    if (
      /^[0-9,]$/.test(key) &&
      target &&
      target.closest &&
      target.closest(".top") &&
      !isTextField(target)
    ) {
      e.preventDefault();
      const t = pageForKey(key);
      return t ? showTab(t, true) : undefined;
    }
    // v17: { } step between a page's tabs from anywhere but a text box
    if ((key === "{" || key === "}") && !(target && isTextField(target))) {
      if (stepSubtab(key === "}" ? 1 : -1)) e.preventDefault();
      return;
    }
    if (target && target.closest && target.closest(".top"))
      return onHeaderKey(e, target);
    if (target && target.closest && target.closest("#pages"))
      return onPagesKey(e, target);
    if (target && target.closest && target.closest("#detail")) {
      // Esc closes the details and gives the cell back (togglePanel puts the cursor there)
      if (key === "Escape") {
        e.preventDefault();
        return closeDetails();
      }
      if (key === "Enter" || key === " ") return; // buttons and links in the panel
      if ((key === "ArrowLeft" || key === "ArrowRight") && !e.shiftKey) {
        e.preventDefault();
        return stepDetailLine(key === "ArrowRight" ? 1 : -1);
      }
      // ↑/↓ move a roving focus through the panel's links and buttons, in reading order
      if ((key === "ArrowDown" || key === "ArrowUp") && !e.shiftKey) {
        e.preventDefault();
        return stepDetail(key === "ArrowDown" ? 1 : -1);
      }
      if (key === "Home" || key === "End") {
        e.preventDefault();
        const stops = detailStops();
        if (stops.length) stops[key === "Home" ? 0 : stops.length - 1].focus();
        return;
      }
      // PgUp/PgDn scroll the panel itself, so prose with no stops can be read by keys (P5)
      if (key === "PageDown" || key === "PageUp") {
        e.preventDefault();
        return pageDetail(key === "PageDown" ? 1 : -1);
      }
      // j/k change the table's row and keep you in the (redrawn) panel
      if ((key === "j" || key === "k") && !e.shiftKey) {
        e.preventDefault();
        moveRow(key === "j" ? 1 : -1);
        return toDetail();
      }
    }
    if (comparing && !/^[0-9,?]$/.test(key)) {
      e.preventDefault();
      if (comparing.key(e)) return;
      if (key === "ArrowLeft") return toSidebar();
      if (isLetter(key)) sayBrief(key + " does nothing while comparing · Esc goes back to the list");
      return;
    }
    if (ui.tab === "todo" && onTodoKey(e)) return;
    // Settings: only the movement keys, Enter and Space mean anything; letters do nothing here
    if (ui.tab === "settings" && /^[a-zA-Z\[\]]$/.test(key) && !e.shiftKey) {
      e.preventDefault();
      if (key === "j") moveRow(1);
      else if (key === "k") moveRow(-1);
      else if (!onInterestKey(key) && isLetter(key)) notHere(key);
      return;
    }
    // Applications: the movement keys, s (stage), f or l (the form); other letters rest
    if (
      ui.tab === "applications" &&
      /^[a-zA-Z\[\]]$/.test(key) &&
      key !== "i" &&
      !e.shiftKey
    ) {
      e.preventDefault();
      if (!e.metaKey && !e.ctrlKey && !e.altKey) onAppsKey(key);
      return;
    }
    if (ui.tab === "status" && !e.shiftKey && onStatusKey(e)) return;
    if (ui.tab === "you" && !e.shiftKey && onYouKeys(e)) return;
    const handled = () => e.preventDefault();
    if (e.shiftKey && (key === "ArrowUp" || key === "ArrowDown")) {
      handled();
      if (
        ui.tab === "coverage" ||
        ui.tab === "status" ||
        ui.tab === "you" ||
        ui.tab === "todo"
      )
        return;
      return extendPick(key === "ArrowUp" ? -1 : 1);
    }
    switch (key) {
      case "ArrowDown":
        handled();
        clearPick();
        return moveRow(1);
      case "ArrowUp":
        handled();
        clearPick();
        return moveRow(-1);
      case "ArrowRight":
        handled();
        if (onResearch() && turnResearch(1)) return;
        if (notDoingKey(1)) return;
        return moveCol(1);
      case "ArrowLeft":
        handled();
        if (onResearch() && (turnResearch(-1) || toLab())) return;
        if (labUp() || notDoingKey(-1)) return;
        return moveCol(-1);
      case "Home":
        handled();
        clearPick();
        return moveRow(0, 0);
      case "End":
        handled();
        clearPick();
        return moveRow(0, -1);
      case "PageDown":
        handled();
        clearPick();
        return moveRow(PAGE_ROWS);
      case "PageUp":
        handled();
        clearPick();
        return moveRow(-PAGE_ROWS);
      case "Enter": {
        handled();
        const cur = current();
        if (cur) act(cur.row, cur.stop);
        return;
      }
      case " ": {
        handled();
        const cur = ui.tab === "settings" ? current() : null;
        if (cur) act(cur.row, cur.stop);
        return;
      }
      case "i":
        // it opened and closed the details until DESIGN 60
        handled();
        return sayBrief("Enter opens the details, Esc closes them.");
      case "l": {
        handled();
        const cur = current();
        // DESIGN 61, 63: with the link column given way (the panel open), the row still has one
        const a = cur ? rowLink(cur.row, cur.stop) || ownLink(findItem(rowItemId(cur.row))) : null;
        if (a) openInBackground(a);
        else say("This row has no link.");
        return;
      }
      case "o": {
        handled();
        // New and Coverage keep their own order (sortBy leaves them alone): say so (P9 QA)
        if (ui.tab === "new" || ui.tab === "coverage") return notHere(key);
        const cur = current();
        if (!cur) return;
        const td = cur.stop.closest("td");
        const th = td
          ? td.closest("table").querySelectorAll("th")[td.cellIndex]
          : null;
        if (th && th.dataset.col) sortBy(th.dataset.col);
        else sayBrief("This column does not sort.");
        return;
      }
      case "u":
        handled();
        if (!["people", "starred", "email"].includes(ui.tab)) return notHere(key);
        return toggleUgKey();
      case "p":
        if (
          ui.tab === "new" ||
          ui.tab === "starred" ||
          ui.tab === "coverage" ||
          ui.tab === "status" ||
          ui.tab === "you" ||
          ui.tab === "todo"
        )
          return;
        handled();
        if (ui.tab === "deadlines") return toggleSeeStarred(true);
        if (RESEARCH && ui.tab === "email") return seeOnAll("starred", false);
        if (RESEARCH) return setSee(ui.rs.see === "starred" ? ui.rsBack : "starred");
        return togglePin();
      case "g":
      case "G":
        handled();
        if (onResearch())
          return setSee(window.AtlrResearchState.step(ui.rs[seeKey()], key === "g" ? 1 : -1));
        if (key === "G") return notHere(key);
        if (ui.tab !== "people") return notHere(key);
        return toggleLabs();
      case "b":
        handled();
        if (!onResearch()) return notHere(key);
        return setGrouping(flipTo(), true);
      case "=":
        handled();
        if (!["people", "starred", "email"].includes(ui.tab)) return notHere(key);
        return toggleSame();
      case "v":
        handled();
        if (!["people", "starred", "email"].includes(ui.tab)) return notHere(key);
        return compareRows();
      case "x":
        handled();
        if (ui.tab === "coverage") return notHere(key);
        return toggleStar();
      case "d":
        handled();
        if (ui.tab === "coverage") return notHere(key);
        return toggleNfm();
      case "r": {
        handled();
        if (ui.tab === "coverage" || ui.tab === "status" || ui.tab === "you")
          return notHere(key);
        const cur = current();
        if (!cur) return;
        if (cur.row.dataset.lab) return labSaid(key);
        if (onResearch()) {
          const who = personOfRow(cur, key);
          return who ? openRate(cur.row, cur.stop, clean(who.id)) : undefined;
        }
        if (!findItem(rowItemId(cur.row))) return sayBrief(groupSaid(key));
        return openRate(cur.row, cur.stop);
      }
      case "s": {
        handled();
        const cur = current();
        if (ui.tab === "coverage") return notHere(key);
        if (!cur) return;
        if (cur.row.dataset.lab) return labSaid(key);
        if (onResearch()) return stepLevel(cur);
        const item = findItem(rowItemId(cur.row));
        if (item)
          cycleStatus(clean(item.id), isFacultyItem(item) ? "level" : "app");
        else sayBrief(groupSaid("s"));
        return;
      }
      case "a":
        handled();
        if (ui.tab !== "people") return notHere(key);
        return openAiMenu(true);
      case "e":
        handled();
        if (ui.tab !== "people" && ui.tab !== "starred") return notHere(key);
        return openSmartFilterMenu(true);
      case "t":
        handled();
        if (ui.tab !== "deadlines") return notHere(key);
        return toggleTalks();
      case "y":
        handled();
        if (ui.tab !== "deadlines") return notHere(key);
        return toggleFirstYear();
      case "w":
        handled();
        if (!["deadlines", "applications", "new"].includes(ui.tab) || !WORTH.ready()) return notHere(key);
        return turnWorth("", inDetail());
      case "C": {
        // P17: copy the program's application for Google Docs; again within 4 s, every row shown
        if (ui.tab !== "deadlines" && ui.tab !== "starred") return;
        handled();
        const cur = current();
        return copyForDocs(cur ? findItem(rowItemId(cur.row)) : detailItem, "key");
      }
      case "c":
        handled();
        if (ui.tab === "email") return copyRowAddress();
        if (ui.tab !== "deadlines") return notHere(key);
        return toggleDone();
      case "f":
        handled();
        if (ui.tab === "people") return openFieldMenu(true);
        if (ui.tab !== "deadlines") return notHere(key);
        return openForm();
      case "n": {
        handled();
        const cur = current();
        if (ui.tab === "coverage") return notHere(key);
        if (!cur) return;
        if (cur.row.dataset.lab) return labSaid(key);
        if (!findItem(rowItemId(cur.row)))
          return sayBrief(onResearch() ? noRecordSaid(cur.row, key) : groupSaid(key));
        const n = cur.row.querySelector('.stop[data-key="notes"]') || cur.stop;
        return openNote(cur.row, n);
      }
      case "[":
      case "]":
        if (!FOCUS_TABS.includes(ui.tab)) return;
        handled();
        return stepLens(key === "]" ? 1 : -1);
      // the page keys: 1 to 5 and "," (Settings); 0 and 6 to 9 open nothing (v17)
      case "0":
      case "1":
      case "2":
      case "3":
      case "4":
      case "5":
      case "6":
      case "7":
      case "8":
      case "9":
      case ",": {
        const t = pageForKey(key);
        if (!t) return;
        handled();
        return showTab(t, true);
      }
      case "/":
        if ($("search-wrap").hidden) return;
        handled();
        $("search").focus();
        $("search").select();
        return;
      case "Escape":
        handled();
        if (floating.menu) return closeMenu(true);
        if (clearPick()) return sayBrief("Choice cleared.");
        if (ui.panel) return closeDetails();
        if (backToTodo()) return;
        if (foldLab()) return;
        if (clearNext()) return;
        // DESIGN 50: Coverage is a level under Settings › Data: Esc goes back to the Settings
        // row you opened it from (it went to Status, a page you never visited)
        if (ui.tab === "coverage") return showTab("settings", true);
        // v8c: up to the current page in the sidebar, so a digit typed next switches pages
        // (it used to land in search and type there). → reaches the toolbar from here.
        return sideTab().focus();
      case "?":
        handled();
        return toggleHelp(true);
      default:
        if (!isLetter(key)) return;
        handled();
        return notHere(key);
    }
  }

  // What narrows the list, one step at a time: Esc, and a click on "esc clears". False: nothing does.
  function clearNext() {
    const step = () => {
      if (ui.meaning) return clearMeaning(true);
      if (ui.only) return clearOnly(true);
      if (ui.due && ui.tab === "people") return toggleDue(false);
      if (ui.tier && !$("tier").hidden) return setTier("");
      if (ui.oppSee === "starred" && ui.tab === "deadlines") return toggleSeeStarred(true);
      if (RESEARCH && ui.tab === "people" && ui.rs.see === "starred") return setSee(ui.rsBack); // D182
      if (ui.narrow && (ui.tab === "people" || ui.tab === "starred")) return toggleNarrow();
      if (ui.focus.length && (ui.tab === "people" || ui.tab === "starred")) return setLens("", false);
      // P9: search text is a filter too: it goes before you leave for the sidebar
      if (clearSearch()) return restore(true);
      return clearAreas() ? undefined : false;
    };
    return step() !== false;
  }

  function onPanelClick(e) {
    const th = e.target.closest("th.sortable");
    if (th) return sortBy(th.dataset.col);
    const p = panel(ui.tab);
    const row = e.target.closest("tr[data-nav]");
    if (!row || !p.contains(row)) return;
    let st = e.target.closest(".stop");
    if (st && !row.contains(st)) st = null;
    if (!st) st = pickStop(row, null, e.clientX);
    if (!st) return;
    if (st.dataset.action === "td-done") {
      // P9: a click on To do's check marks it done; the cursor stays on the title
      ui.nav[ui.tab].colKey = "title";
      return toggleTodoDone(rowItemId(row));
    }
    ui.nav[ui.tab].colKey = st.dataset.key;
    if (clickPick(e, row, st)) return;
    select(row, st, true);
    if (e.target.closest("a")) return; // the browser follows the link itself (⌘-click: background)
    const a = st.dataset.action;
    // what Enter does on a lab's name, a click on the name or its ▸ does (DESIGN 65); its other cells
    // only take the cursor, so a row can be pointed at
    if (a === "lab-open") return st.dataset.key === "name" ? openLab() : undefined;
    if (!window.getSelection().isCollapsed) return; // you are selecting its words
    if (
      a === "star" ||
      a === "level" ||
      a === "app" ||
      a === "setting" ||
      a === "weight" ||
      a === "area-add" ||
      a === "area-avoid" ||
      a === "lab-toggle" ||
      a === "rs-head" ||
      a === "rs-fold" ||
      a === "rs-people" ||
      a === "td-done" ||
      a === "td-open" ||
      a === "note" ||
      a === "docs" ||
      a === "address" ||
      a === "jump" ||
      a === "done-open" ||
      a === "done-more" ||
      a === "nd-fold" ||
      a === "to-email" ||
      a === "apps-stage" ||
      a === "apps-kit" ||
      a === "fans" ||
      a === "fold" ||
      a === "fold-dl" ||
      a === "fold-star" ||
      a === "fold-worth" ||
      a === "fold-out" ||
      a === "fold-loose"
    )
      act(row, st);
    else if (["name", "program", "research", ["applications", "new"].includes(ui.tab) ? "title" : ""].includes(st.dataset.key))
      togglePanel(true); // a click opens the details beside the list; the cursor stays on the row
  }

  function onDetailClick(e) {
    const j = e.target.closest(".jump");
    if (j) return jumpTo(j.dataset.target);
    if (e.target.closest('[data-act="docs-copy"]')) return copyForDocs(detailItem, "panel");
    const to = e.target.closest("[data-address]");
    if (to) return copyAddress(to.dataset.address, to.dataset.found);
    const a = e.target.closest(".act");
    if (a && a.dataset.act === "edit-manual")
      return openEntry(a.dataset.target);
    if (a && a.dataset.act === "delete-manual")
      return deleteEntry(a.dataset.target);
    if (a && a.dataset.act === "open-kit") return openAppKit(a.dataset.target);
    const ask = e.target.closest('[data-act="copy-question"]');
    if (ask) return copyQuestion(ask.askedFor, ask.parentNode);
    if (a && a.dataset.act === "follow") {
      pickFollow(a.dataset.target, a.dataset.value);
      const again = $("detail").querySelector(
        '.act[data-act="follow"][data-value="' +
          CSS.escape(a.dataset.value) +
          '"]',
      );
      if (again) again.focus();
      return;
    }
    if (a && a.dataset.act === "due") {
      setDue(a.dataset.target, a.dataset.value);
      const again = $("detail").querySelector(
        '.act[data-act="due"][data-value="' +
          CSS.escape(a.dataset.value) +
          '"]',
      );
      if (again) again.focus();
      return;
    }
    if (a && a.dataset.act === "use-record") {
      // your whole record (star, stage, note, follow-up, dates) moves from the copy you cannot
      // email to the directory record; the copy keeps nothing
      pushUndo("use the directory record");
      const at = new Date().toISOString();
      const from = store.rec(a.dataset.target);
      store.edit(a.dataset.twin, (r) => {
        Object.assign(r, combineRecords(r, Object.assign({}, from, { nfm: false, nfm_at: null })));
        r.star = true;
        r.star_at = at;
      });
      store.edit(a.dataset.target, (r) => {
        Object.assign(r, emptyRecord());
      });
      ui.nav.email.rowKey = a.dataset.twin;
      rerenderLists();
      restore(true);
      sayBrief("Your marks moved to the directory record · it is under To email");
      return;
    }
    if (a && a.dataset.act === "compare") return compareRows();
    if (a && a.dataset.act === "star") {
      markRecord(a.dataset.target, "star");
      // its row left the list: you go on there, not on another record's button
      const cur = current();
      if (!cur || rowItemId(cur.row) !== a.dataset.target) return restore(true);
      const again = $("detail").querySelector('.act[data-act="star"]');
      if (again) again.focus();
      return;
    }
    if (a && a.dataset.act === "not-doing") {
      // from the panel the row stays under the cursor: its Not doing section lists
      const id = a.dataset.target;
      const app = ui.tab === "applications" ? appsEntryOf(id) : null;
      const item = findItem(id);
      const ids = app ? pairIds([id, app.kitId]) : [id];
      if (isLab(item)) notDoingRecord(item);
      else setNotDoing(ids, app ? app.title : item ? clean(item.title) : "");
      if (ui.tab !== "todo") {
        ui.ndOpen[ui.tab] = true;
        ui.nav[ui.tab].rowKey = id;
      }
      rerenderLists();
      if (ui.panel) renderDetail();
      const again = $("detail").querySelector('.act[data-act="not-doing"]');
      if (again) again.focus();
      return;
    }
    if (a && a.dataset.act === "worth") return turnWorth(a.dataset.target, true);
    const fd = e.target.closest('[data-act="follow-default"]');
    if (fd) return openFollowDefaultMenu(fd);
    if (a && a.dataset.act === "set-status") {
      if (ui.tab === "applications")
        setAppStage(appsEntryOf(a.dataset.target), a.dataset.value, false);
      else if (a.dataset.kind === "app") setProgramStage(a.dataset.target, a.dataset.value, false);
      else setStatus(a.dataset.target, a.dataset.kind, a.dataset.value, false);
      const again = $("detail").querySelector(
        '.act[data-act="set-status"][data-value="' +
          CSS.escape(a.dataset.value) +
          '"]',
      );
      if (again) again.focus();
    }
  }

  // ---- the You page (key 7) ----------------------------------------------------------------
  //
  // What you are looking for, as the rules see it: the fit tiers with counts, the core items
  // you are not tracking yet, your interests and exclusions (editable; they override fit.toml
  // in this browser and the local server's tracking file, state.fit), and the story bank: your
  // own past writing, stored exactly as typed (state.stories). Nothing here is written,
  // rewritten or rated by AI; tiers are rule-based until a later pass. Same keys as Status:
  // j k sections, ↑↓ rows, Enter acts. Every string is placed with textContent.

  // P11 (DESIGN.md 43): what you seem drawn to and your materials first, the suggestions
  // folded, then interests and exclusions, ratings, what you might be missing, the story bank,
  // and last, folded, the rule-based order the app falls back on for unrated rows.
  // D155: what you want, in your own words, comes before the files it was drawn from.
  const YOU_SECTIONS = [
  ["y-about", "what you want"],
  ["y-learned", "learned"],
  ["y-materials", "your materials"],
  ["y-suggest", "suggestions"],
  ["y-interests", "interests"],
  ["y-exclusions", "exclusions"],
  ["y-ratings", "ratings"],
  ["y-missing", "missing"],
  ["y-writing", "past writing"],
  ["y-stories", "story bank"],
  ["y-tiers", "rule-based order"],
  ];
  // ---- your materials, suggestions and ratings (GET /api/me and friends) ---------------------
  //
  // Files you give it (resume, writing samples) stay on this Mac; the local server hands their
  // text only to the claude command on your own account. From them Claude suggests interests to
  // add or drop and exclusions to add (you approve each one, or all), and rates every person
  // from 0 to 3 in the background. State below mirrors the server; every string from it is placed
  // with textContent.

  const API_ME = "/api/me";
  const API_WRITING = "/api/writing";
  const ME_TYPES = [".pdf", ".docx", ".md", ".txt"];
  const ME_MAX_BYTES = 10 * 1024 * 1024;
  const ME_MAX_FILES = 30;
  const ME_POLL_MS = 1500;
  const ME_POLL_LIMIT_MS = 15 * 60 * 1000;
  const ME_KINDS = [
  ["resume", "a resume"],
  ["writing", "a writing sample"],
  ["other", "something else"],
  ];
  const meData = {
  state: serverMode ? "loading" : "off", // off, loading, ready or failed
  failed: "",
  token: "",
  materials: [],
  suggestions: null, // the server's suggestions.json, or null
  ratings: null, // {rated, total, model, running, calibration}
  suggestRunning: false,
  jobs: {}, // {suggest: {running, error}, rate: {running, error, message}}
  suggestBase: null, // suggestions.created when a run began (a server that never says running)
  about: null, // {key, sections: [{title, points: [{lead, text}]}], confirmed}: your summary
  areas: null, // {areas, not_interested}: what the ratings use, as Settings lists it
  moved: null, // {at, count, people: [{id, was, now, why}]}: who the last rating moved
  tiers: null, // {core, maybe, off} after the last approval, counted by the server
  uploads: [], // this visit's upload log: {name, cls, text}
  kind: "writing", // what the file chooser is open for
  armed: "", // the file a first "d" is waiting to remove
  timer: null,
  pollUntil: 0,
  };

  const fileSize = (n) =>
    n < 1024
      ? n + " B"
      : n < 1048576
        ? Math.max(1, Math.round(n / 1024)) + " KB"
        : (n / 1048576).toFixed(1) + " MB";
  const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
  const meItems = () =>
    list(meData.suggestions && meData.suggestions.items).filter(isObj);
  const mePending = () => meItems().filter((x) => x.status === "pending");
  const meBusy = () =>
    meData.suggestRunning || Boolean(meData.ratings && meData.ratings.running);

  function meAdopt(d) {
  if (!isObj(d)) throw new Error("not an answer from the local server");
  meData.state = "ready";
  meData.failed = "";
  if (typeof d.token === "string") meData.token = d.token;
  meData.materials = list(d.materials).filter(isObj);
  meData.suggestions = isObj(d.suggestions) ? d.suggestions : null;
  meData.ratings = isObj(d.ratings_summary) ? d.ratings_summary : null;
  meData.about = isObj(d.about) && list(d.about.sections).length ? d.about : null;
  meData.areas = isObj(d.areas) ? d.areas : null;
  meData.moved = isObj(d.moved) ? d.moved : null;
  meData.jobs = isObj(d.jobs) ? d.jobs : {};
  const sj = meData.jobs.suggest;
    if (isObj(sj) && typeof sj.running === "boolean")
      meData.suggestRunning = sj.running;
    else if (typeof d.suggest_running === "boolean")
      meData.suggestRunning = d.suggest_running;
    else if (
      meData.suggestRunning &&
      clean(meData.suggestions && meData.suggestions.created) !==
        clean(meData.suggestBase)
    )
    meData.suggestRunning = false;
  }

  function loadMe() {
  if (!serverMode) return Promise.resolve();
  const was = meData.suggestRunning;
  return getJson(API_ME)
    .then(meAdopt)
    .catch((e) => {
      meData.state = "failed";
      meData.failed = clean(e.message || e);
    })
    .then(() => {
      if (was && !meData.suggestRunning && meData.state === "ready")
          say(
            "Suggestions are ready: " +
              plural(mePending().length, "to look at", "to look at") +
              ".",
          );
      meSchedule();
      refreshYou();
    });
  }

  function meSchedule() {
  clearTimeout(meData.timer);
  meData.timer = null;
  if (!meBusy() || Date.now() > meData.pollUntil) return;
  // Hidden tab: no polling; the visibilitychange handler asks again when it is shown.
  meData.timer = setTimeout(() => {
    meData.timer = null;
    if (!document.hidden) loadMe();
  }, ME_POLL_MS);
  }

  function meWatch() {
  meData.pollUntil = Date.now() + ME_POLL_LIMIT_MS;
  meSchedule();
  }

  // Redraw the You page after something arrived; focus stays where it was.
  function refreshYou() {
  if (ui.tab !== "you") return;
  const a = document.activeElement;
  renderYou(!a || a === document.body || panel("you").contains(a));
  renderStrip(); // the band names the next step, which the answer may have changed
  }

  // A write to /api/me: the per-process token, a type no form can send; one retry with a fresh
  // token when the server says the token is stale.
  function meFetch(method, path, body, headers, retried) {
  return fetch(path, {
    method,
    cache: "no-store",
    headers: Object.assign({ "X-Atelier-Token": meData.token }, headers),
    body,
  }).then((r) =>
    r
      .json()
      .catch(() => ({}))
      .then((out) => {
        if (r.status === 403 && !retried)
          return getJson(API_ME).then((d) => {
            meAdopt(d);
            return meFetch(method, path, body, headers, true);
          });
          if (!r.ok)
            throw new Error(
              clean(isObj(out) && out.error) || "HTTP " + r.status,
            );
        return out;
      }),
  );
  }

  const meJson = (method, path, obj) =>
    meFetch(method, path, JSON.stringify(obj), {
      "Content-Type": "application/json",
    });

  function meLog(name, cls, text) {
  meData.uploads.push({ name: clean(name), cls, text: clean(text) });
  refreshYou();
  }

  function meUpload(files, kind) {
    if (meData.state !== "ready")
      return say(
        "Adding files needs the local server: open 127.0.0.1:8765.",
        true,
      );
  let chain = Promise.resolve();
  let count = meData.materials.length;
  for (const file of files) {
    const ext = (/\.[^.]+$/.exec(file.name.toLowerCase()) || [""])[0];
    if (!ME_TYPES.includes(ext)) {
        meLog(
          file.name,
          "error",
          "refused: not a type it reads (.pdf, .docx, .md or .txt)",
        );
      continue;
    }
    if (file.size > ME_MAX_BYTES) {
        meLog(
          file.name,
          "error",
          "refused: larger than " + ME_MAX_BYTES / 1048576 + " MB",
        );
      continue;
    }
    if (count >= ME_MAX_FILES) {
        meLog(
          file.name,
          "error",
          "refused: " + ME_MAX_FILES + " files is the most (remove one first)",
        );
      continue;
    }
    count += 1;
    chain = chain.then(() =>
      meFetch("POST", API_ME + "/materials", file, {
        "Content-Type": "application/octet-stream",
        "X-Atelier-Filename": encodeURIComponent(file.name),
        "X-Atelier-Kind": kind,
      }).then(
        (out) => {
          const all = Array.isArray(out) ? out : list(out.materials);
          meData.materials = all.filter(isObj);
          const mine = meData.materials.find((m) => m.name === file.name);
            meLog(
              file.name,
              "good",
              "saved as " +
                kind +
                (mine
                  ? " · " +
                    num(mine.text_chars).toLocaleString("en-US") +
                    " characters read"
                  : ""),
            );
        },
        (e) => meLog(file.name, "error", "refused: " + (e.message || e)),
      ),
    );
  }
  return chain;
  }

  function meRemove(name) {
  if (meData.armed !== name) {
    meData.armed = name;
      return say(
        "Press d again to remove " +
          name +
          " from this Mac (a button click twice does the same).",
      );
  }
  meData.armed = "";
    return meFetch(
      "DELETE",
      API_ME + "/materials/" + encodeURIComponent(name),
    ).then(
    (out) => {
        meData.materials = (
          Array.isArray(out) ? out : list(out.materials)
        ).filter(isObj);
      say("Removed " + name + ".");
      refreshYou();
    },
    (e) => say("Could not remove " + name + ": " + (e.message || e), true),
  );
  }

  // How many rows carry your own rating (the corrections the next run learns from).
  function correctionCount() {
    return Object.values(store.state.items).filter((r) => r.mine_fit != null)
      .length;
  }

  function meSuggest(fromCorrections) {
    if (meData.state !== "ready")
      return say(
        "Suggestions need the local server: open 127.0.0.1:8765.",
        true,
      );
  if (fromCorrections) {
      if (!correctionCount())
        return say("Rate a few rows yourself first: r on a row, then 1 to 5.");
    } else if (!meData.materials.length)
      return say("Add a file first: a resume or something you wrote.");
  if (meData.suggestRunning) return say("Already reading your materials.");
    return meJson(
      "POST",
      API_ME + "/suggest",
      fromCorrections ? { from: "corrections" } : {},
    ).then(
    (out) => {
        if (isObj(out) && out.started === false)
          say("Already reading your materials.");
      meData.suggestRunning = true;
        meData.suggestBase = meData.suggestions
          ? meData.suggestions.created
          : null;
      meWatch();
      refreshYou();
      say(
        fromCorrections
          ? "Reading your corrections with Claude; suggested edits appear here, pending your approval."
          : "Reading your materials with Claude; the suggestions appear here.",
      );
    },
    (e) => say("Could not start: " + (e.message || e), true),
  );
  }

  function meApply(ids, action, allowEmpty) {
    if (!ids.length && !allowEmpty)
      return say(
        "Nothing pending to " +
          (action === "apply" ? "approve" : "dismiss") +
          ".",
      );
  return meJson("POST", API_ME + "/suggestions/apply", { ids, action }).then(
    (out) => {
        const sug = isObj(out.suggestions)
          ? out.suggestions
          : Array.isArray(out.items)
            ? out
            : null;
      if (sug) meData.suggestions = sug;
      const t = out.tiers;
        if (
          isObj(t) &&
          ["core", "maybe", "off-topic", "off"].some((k) => k in t)
        )
          meData.tiers = {
            core: num(t.core),
            maybe: num(t.maybe),
            off: num(t["off-topic"] ?? t.off),
          };
      refreshYou();
      const bad = list(out.errors).filter(isObj);
        if (bad.length)
          return say(
            "Not applied: " + bad.map((b) => clean(b.error)).join("; "),
            true,
          );
      if (out.refresh_error) return say(clean(out.refresh_error), true);
      say(
        !ids.length
          ? "Profile approved: ratings will use it."
          : action === "apply"
              ? plural(ids.length, "suggestion", "suggestions") +
                " approved; fit.toml is updated."
            : plural(ids.length, "suggestion", "suggestions") + " dismissed.",
      );
    },
      (e) =>
        say(
          "Could not " +
            (action === "apply" ? "approve" : "dismiss") +
            ": " +
            (e.message || e),
          true,
        ),
  );
  }

  // Approving the profile is an apply with no ids; ratings use the profile only once it is approved.
  function meApproveProfile() {
  return meApply([], "apply", true);
  }

  function meRate() {
    if (meData.state !== "ready")
      return say("Rating needs the local server: open 127.0.0.1:8765.", true);
    if (meData.ratings && meData.ratings.running)
      return say("Already rating people.");
  return meJson("POST", API_ME + "/rate", {}).then(
    () => {
      meData.ratings = Object.assign({}, meData.ratings, { running: true });
      meWatch();
      refreshYou();
        say(
          "Rating people in the background; the count here moves as it goes.",
        );
    },
    (e) => say("Could not start: " + (e.message || e), true),
  );
  }

  // ---- what you want (D155) ------------------------------------------------------------------
  //
  // The summary of your own words that the ratings read (atelier.me.about), with the areas and
  // weights they use, and one line on how both shape fit. It is your text, shown as it is; atlr
  // only asks whether it is right.
  function aboutSection() {
    const a = meData.about;
    const sec = statusSection("y-about", "What you want", "from your own words");
    const ul = el("ul", "st-list");
    const areas = meData.areas ? list(meData.areas.areas).filter((x) => num(x.weight) > 0) : [];
    if (areas.length) {
      const li = youRow("li", "", "about-areas", "about-areas");
      li.appendChild(el("b", null, "interest areas"));
      const words = areas.map((x) => WEIGHT_WORDS[weightLevel(num(x.weight))]);
      const same = new Set(words).size === 1; // equal weights: no weight on each
      const names = el("span", "first");
      names.appendChild(dotted(areas.map((x, n) => clean(x.said || x.name) + (same ? "" : " (" + words[n] + ")"))));
      li.appendChild(names);
      for (const t of list(meData.areas.not_interested))
        li.appendChild(el("span", "first dim", "not: " + clean(t)));
      ul.appendChild(li);
    }
    a.sections.forEach((s, n) => {
      const fold = "about:" + n;
      const all = isOpen(fold);
      const li = youRow("li", "", "about-" + n, "fold");
      const more = list(s.points).some((p) => p.text !== p.lead);
      li.appendChild(el("b", null, (more ? (all ? "▾ " : "▸ ") : "") + clean(s.title)));
      if (more) {
        li.dataset.fold = fold;
        li.setAttribute("aria-expanded", all ? "true" : "false");
      } else delete li.dataset.act;
      for (const p of list(s.points))
        li.appendChild(el("span", "first about-point", clean(all ? p.text : p.lead)));
      ul.appendChild(li);
    });
    const yes = youRow("li", a.confirmed ? "dim" : "", "about-confirm", "about-confirm");
    const at = a.confirmed ? new Date(a.confirmed) : null;
    if (at) yes.textContent = "✓ you said this is right" + (isNaN(at) ? "" : ", " + fmtShort(at));
    else {
      yes.appendChild(el("b", null, "yes, this is right"));
      yes.appendChild(el("span", "opt-tag", " · (Enter)"));
      yes.appendChild(
        el(
          "span",
          "first",
          "Something wrong or missing? Tell Claude, or change local/me/summaries/interests.md; atlr asks again after a change.",
        ),
      );
    }
    ul.appendChild(yes);
    sec.appendChild(ul);
    sec.appendChild(
      el(
        "p",
        "st-hint",
        "How it shapes fit: the rating reads these words and your areas, and gives everyone 1 to 5 for how close their current work is. Enter on a ▸ shows it in full; Enter on the areas goes to Settings, where their weights are.",
      ),
    );
    return sec;
  }

  function confirmAbout() {
    if (meData.about.confirmed) return say("You already said this is right.");
    return meJson("POST", API_ME + "/about", { key: meData.about.key }).then(
      (out) => {
        meData.about = isObj(out.about) ? out.about : meData.about;
        refreshYou();
        say("Thank you: it stays until the words change.");
      },
      (e) => say("Not saved: " + (e.message || e), true),
    );
  }

  // ---- who moved (D156) ------------------------------------------------------------------------

  const MOVED_SHOWN = 8;
  function movedRows(sec) {
    const m = meData.moved;
    const known = m ? list(m.people).filter((p) => isObj(p) && findItem(clean(p.id))) : [];
    if (!known.length) {
      sec.appendChild(
        el(
          "p",
          "st-empty",
          "Nobody’s fit has moved since atlr began to keep track. After the next rating, who moved and why is listed here.",
        ),
      );
      return;
    }
    const at = new Date(m.at);
    const n = Math.max(num(m.count), known.length);
    sec.appendChild(
      el(
        "p",
        "st-group",
        "who moved in the rating of " + (isNaN(at) ? "the last run" : fmtShort(at)) + ": " + plural(n, "person", "people"),
      ),
    );
    const open = isOpen("moved");
    const ul = el("ul", "st-list");
    for (const p of open ? known : known.slice(0, MOVED_SHOWN)) {
      const li = youRow("li", "you-item", "moved-" + clean(p.id), "item", clean(p.id));
      const fit = (v) => (Number.isInteger(v) ? String(v) : "not rated");
      li.appendChild(el("b", null, findItem(clean(p.id)).title));
      li.appendChild(el("span", "opt-tag", " · fit " + fit(p.was) + " → " + fit(p.now)));
      if (p.why) li.appendChild(el("span", "first", tidyWhy(p.why)));
      ul.appendChild(li);
    }
    if (known.length > MOVED_SHOWN) {
      const more = youRow("li", "dim", "moved-more", "fold");
      more.dataset.fold = "moved";
      more.setAttribute("aria-expanded", open ? "true" : "false");
      more.textContent = open
        ? "fewer · Enter folds them"
        : "… " + (known.length - MOVED_SHOWN) + " more moved · Enter shows them";
      ul.appendChild(more);
    }
    sec.appendChild(ul);
  }

  // ---- past writing (D157) ---------------------------------------------------------------------
  //
  // The private library under local/writing (atelier.writing), read only: Enter shows a piece's
  // text in place, c copies it, l opens the document it came from. Never drafted, never sent.
  const pastWriting = { state: "idle", pieces: [], text: Object.create(null) };

  function loadWriting() {
    if (!serverMode || pastWriting.state !== "idle") return;
    pastWriting.state = "loading";
    getJson(API_WRITING).then(
      (d) => {
        pastWriting.pieces = list(isObj(d) ? d.pieces : null).filter((p) => isObj(p) && clean(p.id));
        pastWriting.state = "ready";
        refreshYou();
      },
      () => (pastWriting.state = "off"), // no library on this Mac: the section is not drawn
    );
  }

  const pieceOf = (id) => pastWriting.pieces.find((p) => clean(p.id) === id) || null;

  function pieceRow(p) {
    const id = clean(p.id);
    const fold = "piece:" + id;
    const li = youRow("li", "piece", "piece-" + id, "piece", id);
    li.appendChild(el("b", null, p.title));
    const what = [clean(p.kind), clean(p.target)].filter(Boolean).join(" · ");
    if (what) li.appendChild(el("span", "opt-tag", " · " + what));
    const day = parseDay(p.date);
    const facts = [
      day ? fmt(day) : "no date",
      Number.isInteger(p.words) ? plural(p.words, "word", "words") : "",
      p.drafts > 0 ? plural(p.drafts + 1, "version", "versions") + " kept as one" : "",
      p.author === "uncertain" ? "may not be all yours" : "",
    ].filter(Boolean);
    li.appendChild(el("span", "first", facts.join(" · ")));
    const open = Boolean(pastWriting.open === id);
    li.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) li.appendChild(el("span", "piece-text", pastWriting.text[id] || "…"));
    return li;
  }

  function writingSection() {
    const all = pastWriting.pieces;
    const mine = all.filter((p) => p.author !== "not user");
    const others = all.filter((p) => p.author === "not user");
    const { sec, open } = foldSection(
      "y-writing",
      "writing",
      [plural(mine.length, "past piece", "past pieces"), " of your writing"],
      "lists them",
      "private, on this Mac",
    );
    if (!open) return sec;
    sec.appendChild(
      el(
        "p",
        "st-hint",
        "What you have written before, newest first, drafts of one piece kept as one. Enter shows a piece, c copies it, l opens the document. Under a program’s questions atlr names the pieces that fit them.",
      ),
    );
    const ul = el("ul", "st-list");
    for (const p of mine) ul.appendChild(pieceRow(p));
    sec.appendChild(ul);
    if (others.length) {
      const list2 = el("ul", "st-list");
      const shown = isOpen("writing-others");
      const more = youRow("li", "dim", "writing-others", "fold");
      more.dataset.fold = "writing-others";
      more.setAttribute("aria-expanded", shown ? "true" : "false");
      more.textContent =
        (shown ? "▾ " : "▸ ") + plural(others.length, "piece", "pieces") + " not written by you · Enter " + (shown ? "folds them" : "lists them");
      list2.appendChild(more);
      if (shown) for (const p of others) list2.appendChild(pieceRow(p));
      sec.appendChild(list2);
    }
    return sec;
  }

  function loadPiece(id) {
    const p = pieceOf(id);
    if (!p) return Promise.reject(new Error("it is no longer listed"));
    if (own(pastWriting.text, id)) return Promise.resolve(pastWriting.text[id]);
    if (!p.readable) return Promise.reject(new Error("its text is not saved; l opens the document"));
    return getJson(API_WRITING + "?id=" + encodeURIComponent(id)).then(
      (d) => (pastWriting.text[id] = cleanNote(String(d.text || "")) || "(empty)"),
    );
  }

  function togglePiece(id) {
    if (pastWriting.open === id) {
      pastWriting.open = "";
      return renderYou(true);
    }
    return loadPiece(id).then(
      () => {
        pastWriting.open = id;
        refreshYou();
      },
      (e) => say("Could not show it: " + (e.message || e) + "."),
    );
  }

  function openMeFiles(kind) {
  meData.kind = kind;
  $("me-file").click();
  }

  function materialsSection() {
  const files = meData.materials;
  const ready = meData.state === "ready";
    const sec = statusSection(
      "y-materials",
      "Your materials",
      ready ? plural(files.length, "file", "files") + " · n adds one" : "",
    );
  if (meData.state === "off") {
      sec.appendChild(
        el(
          "p",
          "st-note",
          "Your materials need the local server: open 127.0.0.1:8765 in the browser.",
        ),
      );
    return sec;
  }
  if (meData.state === "failed") {
      sec.appendChild(
        el(
          "p",
          "st-note error",
          "The local server could not be asked for your materials (" +
            meData.failed +
            ").",
        ),
      );
    return sec;
  }
  if (meData.state === "loading") {
    sec.appendChild(el("p", "st-empty", "Reading your materials folder…"));
    return sec;
  }
  // P11: what Claude read in your files leads the page
  const profile = meData.suggestions && clean(meData.suggestions.profile);
  if (profile) {
    // under your own summary this is what the files alone say, not who you are (D155)
    sec.appendChild(el("p", "st-group", meData.about ? "what your files alone say" : "what you seem drawn to"));
    sec.appendChild(el("p", "me-profile", profile));
    const approved = meData.suggestions.profile_approved === true;
    const pl = el("ul", "st-list");
      const row = youRow(
        "li",
        approved ? "dim" : "",
        "profile-approve",
        "profile-approve",
      );
    if (approved) row.textContent = "✓ profile approved: ratings use it";
    else {
      row.appendChild(el("b", null, "approve profile"));
        row.appendChild(
          el(
            "span",
            "opt-tag",
            " · (Enter) ratings use the profile only once you approve it",
          ),
        );
    }
    pl.appendChild(row);
    sec.appendChild(pl);
  }
  if (profile) sec.appendChild(el("p", "st-group", "your files"));
  sec.appendChild(
    el(
      "p",
      "st-hint",
      "Give it your resume and writing you like. The files stay on this Mac; only the claude command, on your own account, reads them. They change fit in three steps: it suggests edits to your interests, you approve them, and the next rating uses them; who moved is listed under Ratings. .pdf, .docx, .md or .txt, up to 10 MB each, 30 files.",
    ),
  );
  const ul = el("ul", "st-list");
  files.forEach((f) => {
      const li = youRow(
        "li",
        "me-file",
        "file-" + clean(f.name),
        "material",
        clean(f.name),
      );
    const box = el("span", "me-file-main");
    box.appendChild(el("b", null, f.name));
    box.appendChild(el("span", "opt-tag", "  " + clean(f.kind)));
    box.appendChild(
        el(
          "span",
          "first",
          fileSize(num(f.bytes)) +
            " · " +
            num(f.text_chars).toLocaleString("en-US") +
            " characters read",
        ),
    );
    const rm = el("button", "copy", "remove");
    rm.type = "button";
    rm.tabIndex = -1;
    rm.dataset.do = "remove";
      rm.setAttribute(
        "aria-label",
        "Remove " + clean(f.name) + " (press twice)",
      );
    li.append(box, rm);
    ul.appendChild(li);
  });
  const add = el("ul", "st-list");
  for (const [kind, words] of ME_KINDS) {
      add.appendChild(
        youRow("li", "dim", "add-" + kind, "add-material", kind),
      ).textContent = "+ add " + words + " (Enter)";
  }
  sec.append(ul, add);
  const input = el("input");
  input.type = "file";
  input.id = "me-file";
  input.multiple = true;
  input.hidden = true;
  input.accept = ME_TYPES.join(",");
  input.addEventListener("change", () => {
    const picked = Array.from(input.files || []);
    input.value = "";
    meUpload(picked, meData.kind);
  });
  sec.appendChild(input);
  if (meData.uploads.length) {
    const log = el("ul", "up-log");
    log.setAttribute("aria-live", "polite");
    meData.uploads.slice(-6).forEach((u, n) => {
      const li = statusRow("li", "up-row " + u.cls, "mup-" + n);
        li.append(
          el("span", "up-name", u.name),
          el("span", "up-text", " " + u.text),
        );
      log.appendChild(li);
    });
    sec.appendChild(log);
  }
  return sec;
  }

  const SUG_VERB = {
    add_interest: "add interest",
    remove_interest: "remove interest",
    add_exclusion: "add exclusion",
  };

  function suggestionRow(x) {
  const id = clean(x.id);
    const status = ["pending", "applied", "dismissed"].includes(x.status)
      ? x.status
      : "pending";
    const li = youRow(
      "li",
      "me-sug is-" + status,
      "sug-" + id,
      "suggestion",
      id,
    );
  const head = el("span", "me-sug-head");
    head.appendChild(
      el("span", "me-verb", SUG_VERB[x.action] || clean(x.action)),
    );
  head.appendChild(el("b", null, x.term));
    if (x.kind === "extension")
      head.appendChild(el("span", "me-ext", " adjacent extension"));
    if (x.group)
      head.appendChild(el("span", "opt-tag", " in " + clean(x.group)));
    if (status !== "pending")
      head.appendChild(
        el("span", "me-state" + (status === "applied" ? " good" : ""), status),
      );
  const main = el("span", "me-sug-main");
  main.appendChild(head);
  if (x.reason) main.appendChild(el("span", "first", x.reason));
  if (x.quote) {
    const q = el("span", "me-quote", "“" + clean(x.quote) + "”");
      q.appendChild(
        el("span", "me-src", " " + (x.source ? clean(x.source) : "")),
      );
    main.appendChild(q);
  }
  li.appendChild(main);
  if (status === "pending") {
    const acts = el("span", "me-acts");
      for (const [what, label] of [
        ["apply", "approve"],
        ["dismiss", "dismiss"],
      ]) {
      const b = el("button", "copy", label);
      b.type = "button";
      b.tabIndex = -1;
      b.dataset.do = what;
      b.setAttribute("aria-label", label + " " + clean(x.term));
      acts.appendChild(b);
    }
    li.appendChild(acts);
  }
  return li;
  }

  function suggestSection() {
  const items = meItems();
  const pending = mePending();
  // P11: folded by default to one line that names what it holds (the
  // feature stays on the page, and opening it is up to you)
  const words = pending.length
    ? [
        plural(pending.length, "suggestion", "suggestions"),
        " from your materials and corrections",
      ]
    : [
        "Suggestions",
        " from your materials and corrections" +
          (items.length ? " · all " + items.length + " decided" : ""),
      ];
  const { sec, open } = foldSection(
    "y-suggest",
    "suggest",
    words,
    "opens",
    pending.length ? "waiting for you to approve or dismiss" : "",
  );
  if (!open) return sec;
  if (meData.state !== "ready") {
      sec.appendChild(
        el(
          "p",
          "st-empty",
          meData.state === "loading" ? "…" : "Needs the local server.",
        ),
      );
    return sec;
  }
  const run = el("ul", "st-list");
    const li = youRow(
      "li",
      meData.materials.length || meData.suggestRunning ? "" : "dim",
      "suggest-run",
      "suggest",
    );
  if (meData.suggestRunning) {
    li.setAttribute("aria-busy", "true");
    li.classList.add("me-busy");
      li.append(
        el("b", null, "reading your materials with Claude"),
        el("span", "me-dots", "…"),
      );
  } else {
    li.appendChild(el("b", null, "suggest from my materials"));
    li.appendChild(
        el(
          "span",
          "opt-tag",
          meData.materials.length ? " · (Enter)" : " · add a file first",
        ),
    );
  }
  run.appendChild(li);
  const fixes = correctionCount();
  if (!meData.suggestRunning) {
      const lc = youRow(
        "li",
        fixes ? "" : "dim",
        "suggest-corrections",
        "suggest-corrections",
      );
    lc.appendChild(el("b", null, "suggest edits from my corrections"));
    lc.appendChild(
        el(
          "span",
          "opt-tag",
          fixes
            ? " · (Enter) " +
                plural(
                  fixes,
                  "row you rated yourself",
                  "rows you rated yourself",
                )
            : " · rate a row with r first",
        ),
    );
    run.appendChild(lc);
  }
  sec.appendChild(run);
  const sj = meData.jobs.suggest;
  if (isObj(sj) && sj.error && !meData.suggestRunning)
      sec.appendChild(
        el("p", "st-note error", "The last run failed: " + clean(sj.error)),
      );
  if (items.length) {
    const ul = el("ul", "st-list me-sugs");
    items.forEach((x) => ul.appendChild(suggestionRow(x)));
    sec.appendChild(ul);
  }
  if (pending.length > 1) {
    const all = el("ul", "st-list");
      all.appendChild(
        youRow("li", "", "suggest-all", "suggest-all"),
      ).textContent = "approve all " + pending.length + " pending (Enter or a)";
    sec.appendChild(all);
  }
  sec.appendChild(
    el(
      "p",
      "st-hint",
      items.length
        ? "Enter approves the item you are on, d dismisses it, a approves everything pending. Approved items edit fit.toml; nothing changes until you approve it."
        : "Claude reads your files and proposes interests to add or drop and exclusions to add, each with the line of yours it came from. Nothing changes until you approve it.",
    ),
  );
  return sec;
  }

  // "claude-sonnet-5-6 missed 1 of the 12 people claude-opus-5-6 rated high (40 compared), so
  // claude-sonnet-5-6 rates everyone." Only `atlr me rate --model auto` calibrates.
  // An alias reads as a name ("Sonnet"); a full id ("claude-opus-5-6") is shown as it is.
  function modelLabel(m) {
    const name = clean(m);
    return /^claude-/.test(name) ? name : cap(name);
  }

  function calibrationText(c) {
    const ref = clean(c.reference);
    const cand = clean(c.candidate);
    return (
      cand +
      " missed " +
      num(c.candidate_misses) +
      " of the " +
      num(c.reference_high) +
      " people " +
      ref +
      " rated high (" +
      num(c.n) +
      " compared" +
      (c.date ? ", " + clean(c.date) : "") +
      "), " +
      (c.chosen === c.candidate
        ? "so " + cand + " rates everyone."
        : "more than the 2 allowed, so " + ref + " rates everyone.")
    );
  }

  function ratingsSection() {
  const r = meData.ratings;
  const rated = r ? num(r.rated) : 0;
  const total = r ? num(r.total) : 0;
    // P11 QA: the count is said once, on the first row ("38 of 40 people rated by …"); the
    // heading repeated it 36px above
    const sec = statusSection("y-ratings", "Ratings");
  if (meData.state !== "ready" || !r) {
      sec.appendChild(
        el(
          "p",
          "st-empty",
          meData.state === "loading" ? "…" : "Needs the local server.",
        ),
      );
    return sec;
  }
  const ul = el("ul", "st-list");
  const sum = youRow("li", "", "rate-summary", "rate-summary");
  // DESIGN 50: the rater rates every row the site lists, people and open programs alike, so
  // "5324 of 5364 people rated" sat over a People page of 3,070; the words now say what it counts
  sum.appendChild(el("b", null, rated + " of " + total + " people and programs rated"));
    if (r.model)
      sum.appendChild(el("span", "opt-tag", "  by " + modelLabel(r.model)));
  const bar = el("span", "first me-bar");
  const prog = el("progress");
  prog.max = total;
  prog.value = rated;
  prog.setAttribute("aria-label", "People rated");
    bar.append(
      prog,
      el(
        "span",
        null,
        " " + (total ? Math.round((100 * rated) / total) : 0) + "%",
      ),
    );
  sum.appendChild(bar);
  ul.appendChild(sum);
  // D177: said only when a second model was compared; "not calibrated" told you nothing to do
  if (isObj(r.calibration)) {
    const cal = youRow("li", "", "rate-calibration", "rate-calibration");
    cal.appendChild(el("b", null, "calibration"));
    cal.appendChild(el("span", "first", calibrationText(r.calibration)));
    ul.appendChild(cal);
  }
  const go = youRow("li", r.running ? "me-busy" : "", "rate-run", "rate");
  if (r.running) {
    go.setAttribute("aria-busy", "true");
      go.append(
        el("b", null, "rating people in the background"),
        el("span", "me-dots", "…"),
      );
      go.appendChild(
        el(
          "span",
          "first",
          (clean(isObj(meData.jobs.rate) && meData.jobs.rate.message) ||
            rated + " of " + total + " so far") +
            "; workers run in parallel and it can be left alone.",
        ),
      );
  } else {
      go.appendChild(
        el("b", null, rated ? "rate people again" : "rate people"),
      );
    go.appendChild(el("span", "opt-tag", "  (Enter)"));
    go.appendChild(
        el(
          "span",
          "first",
          rated
            ? "Only people whose data, or your profile, changed are rated again."
            : "Parallel workers, about ten people each; the first run calibrates first.",
        ),
    );
  }
  ul.appendChild(go);
  sec.appendChild(ul);
  movedRows(sec);
  const rj = meData.jobs.rate;
  if (isObj(rj) && rj.error && !r.running)
      sec.appendChild(
        el(
          "p",
          "st-note error",
          "The last rating run failed: " + clean(rj.error),
        ),
      );
  if (rated) {
    const see = el("ul", "st-list");
    const sl = see.appendChild(youRow("li", "", "rate-see", "rate-see"));
    sl.appendChild(el("b", null, "see them in Research"));
    sl.appendChild(el("span", "opt-tag", "  (Enter)"));
      sl.appendChild(
        el(
          "span",
          "first",
          "Most relevant first (your rating, else the AI's, else the rules); nobody is hidden.",
        ),
      );
    sec.appendChild(see);
  }
  sec.appendChild(
    el(
      "p",
      "st-hint",
      "Fit, 5 (core) to 1 (off-topic), is the order in Research and To do; it never hides anyone. Rows nothing has rated yet show no number and follow the rated ones. Press r on any row to give your own 1 to 5 rating: it replaces the AI's at once and teaches the next run. Research picks up new ratings when the site data is rebuilt.",
    ),
  );
  return sec;
  }

  const MISSING_PEOPLE = 8;
  const MISSING_PROGRAMS = 6;

  function youRow(tag, cls, key, kind, id) {
  const r = statusRow(tag, cls, key);
  r.dataset.act = kind;
  if (id) r.dataset.id = id;
  return r;
  }

  function plural(n, one, many) {
  return n + " " + (n === 1 ? one : many);
  }

  // The closest people and open programs you have not touched (no star, status, application or note,
  // not marked "not for me"), best first: people in the pipeline's order, programs by date.
  function missingItems() {
  // D033: the fit's own 5; where nothing has rated a row yet, the rules' specific match
  const rated = (i) => Boolean(shownFit(i) || ratingOf(i));
  const open = (i) =>
    !isGrey(i) && !isTracked(i) && (rated(i) ? fitNumber(i) === 5 : tierOfItem(i) === "core");
  const people = faculty.filter((i) => open(i) && !isNotCurrent(i));
  const progs = programs
    .filter((i) => open(i) && !isPastItem(i) && i.status !== "dismissed")
    .sort(bySoonest); // ordered as their "Nd left" counts (P12 QA r3)
  // the fit filter that lists them: 5, or 3 and up while nothing is rated
  const step = (rows) => (rows.some(rated) ? "5" : "3");
  return { people, progs, stepP: step(people), stepG: step(progs) };
  }

  function youItemRow(item, key) {
  const li = youRow("li", "you-item", key, "item", clean(item.id));
  const person = isFacultyItem(item);
  li.appendChild(el("b", null, person ? item.title : displayTitle(item)));
  const info = tierInfo(item);
    const bits = [
      person ? "person" : TYPE_LABELS[item.type] || clean(item.type),
    ];
  if (!person) {
    // P11: "closes today", "closes in 3 days" (an event "happens …"), never "today left"
    const w = WHEN.when(itemDue(item));
    if (w.state === "ahead") bits.push((item.type === "event" ? "happens " : "closes ") + w.phrase);
  } else {
    const dept = deptLabel(item);
    if (dept) bits.push(dept);
  }
  if (info && info.why) bits.push(whyWords(info.why));
  li.appendChild(el("span", "first", bits.join(" · ")));
  return li;
  }

  // "AI safety: ai safety" says the interest twice: name the matched term only when it differs
  // from the interest's name (a trailing s is the same word).
  function whyWords(why) {
    const m = /^([^:]+): ([^,]+)(,.*)?$/.exec(why);
    if (!m) return why;
    const norm = (t) => t.trim().toLowerCase().replace(/s$/, "");
    return norm(m[1]) === norm(m[2]) ? m[1].trim() + (m[3] || "") : why;
  }

  // D033: the rules speak on the fit's scale too: where a row they place stands among rated ones
  // (RULE_FIT), never a second set of names beside 1 to 5.
  const RULE_WORDS = {
    core: ["a specific match", "stands between fit 4 and fit 3"],
    maybe: ["a broad or passing match", "stands between fit 3 and fit 2"],
    "off-topic": ["an excluded topic", "stands between fit 2 and fit 1"],
  };

  function tiersSection() {
  const { sec, open } = foldSection(
    "y-tiers",
    "tiers",
    "Rule-based order for unrated rows",
    "opens",
    // P11 QA: the title already says rule-based; the meta names only where the rules live
    FIT ? (fitCfg.edited ? "your edits" : "fit.toml") : "off",
  );
  if (!open) return sec;
  // P11: the method sentence that led the page's band
  sec.appendChild(
    el(
      "p",
      "st-hint",
      FIT
        ? "Rows nothing has rated yet are ordered by these rules, from " +
            (fitCfg.edited ? "your edits" : "fit.toml") +
            " (edit interests and exclusions above). Nothing is hidden; AI ratings only annotate and sort."
        : "No fit.toml: the rule-based order is off.",
    ),
  );
  if (!FIT) {
    sec.appendChild(
      el(
        "p",
        "st-hint",
        "No fit.toml was found when the data was built, so nothing has a tier. Copy fit.toml from the project folder and run atlr again.",
      ),
    );
    return sec;
  }
  const ppl = tierCounts(faculty);
  const prg = tierCounts(programs);
  const ul = el("ul", "st-list st-todo");
  for (const t of TIERS) {
    const li = youRow("li", "", "tier-" + t, "tier", t);
    li.appendChild(el("span", "n", ""));
    const box = el("span");
    box.appendChild(el("b", null, RULE_WORDS[t][0]));
    box.appendChild(
      el(
        "span",
        "opt-tag",
          "  " +
            plural(ppl[t], "person", "people") +
            " · " +
            plural(prg[t], "program", "programs"),
        ),
      );
      box.appendChild(
        el(
          "span",
          "first",
          RULE_WORDS[t][1] +
            " · " +
            TIER_NOTE[t] +
            (t === "off-topic" ? " · sinks to the bottom, never hidden" : ""),
      ),
    );
    li.appendChild(box);
    ul.appendChild(li);
  }
  if (meData.tiers) {
    const t = meData.tiers;
    const after = youRow("li", "me-after", "tiers-after", "tiers-after");
    after.appendChild(el("b", null, "after your approvals"));
    after.appendChild(
        el(
          "span",
          "first",
          "specific " +
            t.core +
            " · broad " +
            t.maybe +
            " · excluded " +
            t.off +
            " (counted by the server from fit.toml; the lists above catch up when the site is rebuilt)",
        ),
    );
    ul.appendChild(after);
  }
  sec.appendChild(ul);
  sec.appendChild(
    el(
      "p",
      "st-hint",
      "The rules read topic tags, titles, departments, descriptions, summaries and paper titles, never a name; a topic only in a summary or papers is a passing mention.",
    ),
  );
  return sec;
  }

  function missingSection() {
  const { people, progs, stepP, stepG } = FIT ? missingItems() : { people: [], progs: [] };
  const total = people.length + progs.length;
  const sec = statusSection(
    "y-missing",
    "What you might be missing",
    FIT
      ? plural(total, "of the closest matches is untouched", "of the closest matches are untouched")
      : "",
  );
  if (!total) {
    sec.appendChild(
      el(
        "p",
        "st-empty",
          FIT
            ? "Every close match has a star, status or note, or is marked not doing."
            : "Needs fit.toml.",
      ),
    );
    return sec;
  }
  const part = (label, rows, more, kind) => {
    if (!rows.length) return;
    sec.appendChild(el("p", "st-group", plural(rows.length, label[0], label[1])));
    const ul = el("ul", "st-list st-dash");
      rows
        .slice(0, more)
        .forEach((i, k) => ul.appendChild(youItemRow(i, "miss-" + kind + k)));
    sec.appendChild(ul);
    if (rows.length > more) {
      const ul2 = el("ul", "st-list");
      // P11: programs live in Opportunities; Enter opens it with the fit menu on core
      const li = youRow(
        "li",
        "dim",
        "miss-more-" + kind,
        kind === "g" ? "fit-opps" : "fit-people",
        kind === "g" ? stepG : stepP,
      );
      li.textContent =
        "+ " +
        (rows.length - more) +
        (kind === "g"
          ? " more, in Opportunities (Enter)"
          : " more, in Research with the fit filter (Enter)");
      ul2.appendChild(li);
      sec.appendChild(ul2);
    }
  };
  part(["person", "people"], people, MISSING_PEOPLE, "p");
  part(["program or event", "programs and events"], progs, MISSING_PROGRAMS, "g");
  return sec;
  }

  const TERMS_LINE = 72; // one line: the You column's text measure is 72ch (style.css)

  function firstTerms(topics) {
    const out = [];
    let used = 0; // characters so far, with the " · " after each
    for (const t of topics) {
      if (out.length && used + t.length > TERMS_LINE) break;
      out.push(t);
      used += t.length + 3;
    }
    return out;
  }

  function interestsSection() {
  const list = fitCfg.cur.interests;
  const sec = statusSection(
    "y-interests",
    "Interests",
    plural(list.length, "interest", "interests") + " · n adds one",
  );
  const ul = el("ul", "st-list st-todo");
  list.forEach((l) => {
    const li = youRow("li", "", "interest-" + l.id, "interest", l.id);
    li.appendChild(el("span", "n", ""));
    const box = el("span");
    box.appendChild(el("b", null, l.name));
    // P11: one line of terms, then a line that names the rest (Enter shows them, and folds them)
    const fold = "terms:" + l.id;
    const all = isOpen(fold);
    const first = firstTerms(l.topics);
    box.appendChild(el("span", "first", (all ? l.topics : first).join(" · ")));
    li.appendChild(box);
    ul.appendChild(li);
    if (first.length < l.topics.length) {
      const rest = l.topics.length - first.length;
      const more = youRow("li", "dim terms-more", "terms-" + l.id, "fold");
      more.dataset.fold = fold;
      more.setAttribute("aria-expanded", all ? "true" : "false");
      more.textContent = all
        ? "fewer terms · Enter folds them"
        : "… " + plural(rest, "more term", "more terms") + " · Enter shows them";
      ul.appendChild(more);
    }
  });
  sec.appendChild(ul);
  const add = el("ul", "st-list");
    add.appendChild(
      youRow("li", "dim", "interest-new", "new-interest"),
    ).textContent = "+ add an interest (Enter)";
  if (fitCfg.edited)
      add.appendChild(
        youRow("li", "dim", "fit-reset", "reset-fit"),
      ).textContent = "↺ go back to the lists in fit.toml (Enter)";
  sec.appendChild(add);
  sec.appendChild(
    el(
      "p",
      "st-hint",
      "Terms are whole words or phrases, case-insensitive (a trailing s also matches). For the rule-based order: rows no rating has reached.",
    ),
  );
  return sec;
  }

  function exclusionsSection() {
  const list = fitCfg.cur.exclude;
  // P3: like an interest, the row's title is short (the count) and the terms sit under it, so the
  // cursor fills "9 terms", never a band of terms; the key moves up to the heading like "n adds one"
  const sec = statusSection("y-exclusions", "Exclusions", "Enter edits");
  const ul = el("ul", "st-list");
  const li = youRow("li", "", "exclusions", "exclusions");
  li.appendChild(el("b", null, list.length ? plural(list.length, "term", "terms") : "no terms"));
  if (list.length) li.appendChild(el("span", "first", list.join(" · ")));
  ul.appendChild(li);
  sec.appendChild(ul);
  // the rule reads under the list, as Interests' does
  sec.appendChild(
    el(
      "p",
      "st-hint",
      "A match here and no interest: the row sinks, never hidden. A match with both stands in the middle. For the rule-based order; the AI rating's own list is Settings › Not interested in.",
    ),
  );
  return sec;
  }

  function storiesSection() {
  const list = store.state.stories;
  const sec = statusSection(
    "y-stories",
    "Story bank",
    plural(list.length, "story", "stories") + " · n adds one · c copies",
  );
  sec.appendChild(
    el(
      "p",
      "st-hint",
      "Your own past writing for applications: stored as you type it, in this browser and the local tracking file. Nothing here is generated, rewritten or sent anywhere.",
    ),
  );
  const ul = el("ul", "st-list st-todo");
  list.forEach((s) => {
    const li = youRow("li", "", "story-" + s.id, "story", s.id);
    li.appendChild(el("span", "n", ""));
    const box = el("span");
    box.appendChild(el("b", null, s.title));
    const first = s.text.split("\n").find((x) => x.trim()) || "";
    box.appendChild(
        el(
          "span",
          "first",
          plural(s.text.length, "character", "characters") +
            " · " +
            first.slice(0, 140),
        ),
    );
    li.appendChild(box);
    ul.appendChild(li);
  });
  sec.appendChild(ul);
  const add = el("ul", "st-list");
  add.appendChild(youRow("li", "dim", "story-new", "new-story")).textContent =
    "+ add a story (Enter)";
  sec.appendChild(add);
  return sec;
  }

  function youColumn() {
  const col = el("div", "st-col you-col");
  col.dataset.me = meData.state;
  col.append(
    ...(meData.state === "ready" && meData.about ? [aboutSection()] : []),
    ...[LEARNED.section()].filter(Boolean),
    materialsSection(),
    suggestSection(),
    interestsSection(),
    exclusionsSection(),
    ratingsSection(),
    missingSection(),
    ...(pastWriting.pieces.length ? [writingSection()] : []),
    storiesSection(),
    tiersSection(),
  );
  return col;
  }

  function renderYou(focus) {
  const p = panel("you");
  let keep =
    document.activeElement && p.contains(document.activeElement)
      ? document.activeElement.dataset.key
      : ui.nav.you.rowKey;
  // the page opened before the server answered: a cursor still on what was the first heading then
  // goes to the one that is first now
  if (meData.state === "ready" && !meData.landed) {
    meData.landed = true;
    if (keep === "h-materials") keep = null;
  }
  const wrap = el("div", "st-wrap");
  const rail = el("nav", "rail");
  rail.setAttribute("aria-label", "Sections on this page");
  rail.appendChild(el("p", "rail-h", "on this page"));
  const ol = el("ol");
  // P11: section names only; each count is on its heading, with its noun
  const column = youColumn();
  const drawn = new Set(Array.from(column.querySelectorAll(".st-sec"), (x) => x.id));
  for (const [id, label] of YOU_SECTIONS.filter((x) => drawn.has(x[0]))) {
    const li = el("li");
    const b = el("button", "rail-item");
    b.type = "button";
    b.tabIndex = -1;
    b.dataset.sec = id;
    b.appendChild(el("span", "rail-label", label));
    li.appendChild(b);
    ol.appendChild(li);
  }
  rail.appendChild(ol);
  wrap.append(rail, column);
  p.replaceChildren(wrap);
  const again = keep
    ? p.querySelector('[data-row][data-key="' + CSS.escape(keep) + '"]')
    : null;
  const target = again || p.querySelector("[data-row]");
    if (focus && ui.tab === "you" && target)
      target.focus({ preventScroll: true });
  markRail(target);
  }

  // Enter on a row of the page.
  function youAct(row) {
  if (!row) return;
  if (flipFold(row)) return;
  const kind = row.dataset.act;
  const id = row.dataset.id;
  if (kind === "about-areas") {
    ui.nav.settings.rowKey = meData.areas ? areaKey({ name: clean(meData.areas.areas[0].name) }) : null;
    return showTab("settings", true);
  }
  if (kind === "about-confirm") return confirmAbout();
  if (kind === "piece") return togglePiece(id);
  if (kind === "learned") return openYou("learned", id);
  if (kind === "learned-run") return LEARNED.flip();
  if (kind === "fit-opps") {
    pushUndo("fit filter");
    ui.tier = id;
    ui.nav.deadlines.rowKey = null;
    ui.nav.deadlines.rowIndex = 0;
    rerenderLists();
    showTab("deadlines", true);
    return say("Opportunities: only fit " + fitStepWords(id) + " (esc shows everything).");
  }
  if (kind === "tier") return say(cap(RULE_WORDS[id][0]) + " " + RULE_WORDS[id][1] + ".");
  if (kind === "fit-people") {
    pushUndo("fit filter");
    ui.tier = id;
    if (RESEARCH) ui.rs.see = "people"; // the count you came from is of people
    ui.nav.people.rowKey = null;
    ui.nav.people.rowIndex = 0;
    rerenderLists();
    showTab("people", true);
    return say("Research: only fit " + fitStepWords(id) + " (esc shows everyone).");
  }
  if (kind === "item") return jumpToRow(id);
  if (kind === "add-material") return openMeFiles(id);
    if (kind === "material")
      return say("d removes this file (press it twice to confirm).");
  if (kind === "suggest") return meSuggest(false);
  if (kind === "suggest-corrections") return meSuggest(true);
  if (kind === "suggestion") return meDecide(id, "apply");
  if (kind === "profile-approve")
    return meData.suggestions && meData.suggestions.profile_approved === true
      ? say("The profile is already approved.")
      : meApproveProfile();
    if (kind === "suggest-all")
      return meApply(
        mePending().map((x) => clean(x.id)),
        "apply",
      );
  if (kind === "rate") return meRate();
  if (kind === "rate-see") {
    pushUndo("sort");
    ui.sort.people = null;
    if (RESEARCH) {
      ui.rs.resort = "fit";
      ui.rs.see = "people"; // the ratings are of people
    }
    ui.nav.people.rowKey = null;
    ui.nav.people.rowIndex = 0;
    rerenderLists();
    showTab("people", true);
    return say("Research: most relevant first (the sort menu changes it).");
  }
    if (kind === "interest" || kind === "new-interest")
      return openYou("interest", id || null);
  if (kind === "exclusions") return openYou("exclusions", null);
    if (kind === "story" || kind === "new-story")
      return openYou("story", id || null);
  if (kind === "reset-fit") {
    pushUndo("reset interests");
    fitCfg.reset();
    rerenderAll();
    renderYou(true);
    return say("Interests and exclusions are back to fit.toml.");
  }
  }

  // Approve or dismiss one suggestion; one already decided says so.
  function meDecide(id, action) {
  const x = meItems().find((i) => clean(i.id) === id);
  if (!x) return;
    if (x.status !== "pending")
      return say("That one is already " + clean(x.status) + ".");
  return meApply([id], action);
  }

  // n adds in the section you are in; c copies a story's text.
  function youKey(e) {
  const key = e.key;
  const rows = statusRows();
  const row = rows.find((r) => r === document.activeElement);
  const sec = row ? row.closest(".st-sec") : null;
  const done = () => {
    e.preventDefault();
    return true;
  };
  if (key !== "d") meData.armed = "";
  if (key === "l" && row && row.dataset.act === "piece") {
    const p = pieceOf(row.dataset.id);
    if (!p || !openUrl(p.url)) say("This piece has no document to open.");
    return done();
  }
  if (key === "d") {
    const kind = row && row.dataset.act;
    if (kind === "material") meRemove(row.dataset.id);
    else if (kind === "suggestion") meDecide(row.dataset.id, "dismiss");
    else if (kind === "learned") LEARNED.set(row.dataset.id, "");
      else
        say("d removes a file or dismisses a suggestion or a learned line: move to one first.");
    return done();
  }
  if (key === "a") {
      if (sec && sec.id === "y-suggest" && !isOpen("suggest"))
        say("Open the suggestions first (Enter on their line), then a approves them.");
      else if (sec && sec.id === "y-suggest")
        meApply(
          mePending().map((x) => clean(x.id)),
          "apply",
        );
      else
        say(
          "a approves every pending suggestion: move to that section first (j k).",
        );
    return done();
  }
  if (key === "n") {
    if (sec && sec.id === "y-materials") openMeFiles("writing");
    else if (sec && sec.id === "y-interests") openYou("interest", null);
    else if (sec && sec.id === "y-stories") openYou("story", null);
      else
        say(
          "n adds a file, an interest or a story: move to one of those sections first (j k).",
        );
    return done();
  }
  if (key === "c") {
      const s =
        row && row.dataset.act === "story"
      ? store.state.stories.find((x) => x.id === row.dataset.id)
      : null;
    if (s) copyText(s.text, "the story");
    else if (row && row.dataset.act === "piece")
      loadPiece(row.dataset.id).then(
        (t) => copyText(t, "the piece"),
        (err) => say("Could not copy it: " + (err.message || err) + ".", true),
      );
    else say("c copies a story or a past piece: move to one first.");
    return done();
  }
  return false;
  }

  // ---- the editor for an interest, the exclusions or a story --------------------------------

  const youForm = { kind: null, editing: null, returnTo: null, opened: "" };
  const YOU_FIELDS = ["you-name", "you-text"];
  const YOU_COPY = {
  interest: {
    head: ["New interest", "Edit interest"],
    name: "name",
    text: "topics (one per line)",
    rows: 8,
    rule: "An item counts toward this interest when one of these appears, as whole words, in its topic tags, summary, paper titles, department or description.",
  },
  exclusions: {
    head: ["Exclusions", "Exclusions"],
    text: "excluded terms (one per line)",
    rows: 8,
    rule: "An item that matches one of these and none of your interests is off-topic: it sinks to the bottom and is labelled, never hidden.",
  },
  learned: {
    head: ["", "Edit what was learned"],
    text: "in your words",
    rows: 3,
    rule: "The next time atlr learns from your marks it takes this as true. What you delete is not learned again.",
  },
  story: {
    head: ["New story", "Edit story"],
    name: "title",
    text: "your words",
    rows: 14,
    rule: "Paste or type your own past writing. It is stored exactly as you write it; nothing is generated or rewritten.",
  },
  };

  function youDraftKey() {
  return "you:" + youForm.kind + ":" + (youForm.editing || "");
  }

  function openYou(kind, id) {
  closeFloating();
  const c = YOU_COPY[kind];
  youForm.kind = kind;
  youForm.editing = id;
  youForm.returnTo = document.activeElement;
  let name = "";
  let text = "";
  if (kind === "interest" && id) {
    const l = fitCfg.cur.interests.find((x) => x.id === id);
    if (!l) return;
    name = l.name;
    text = l.topics.join("\n");
  } else if (kind === "exclusions") text = fitCfg.cur.exclude.join("\n");
  else if (kind === "story" && id) {
    const s = store.state.stories.find((x) => x.id === id);
    if (!s) return;
    name = s.title;
    text = s.text;
  } else if (kind === "learned") {
    text = LEARNED.wordsOf(id);
    if (text === null) return;
  }
  $("you-heading").textContent = c.head[id ? 1 : 0];
  $("you-rule").textContent = c.rule;
  $("you-name-field").hidden = !c.name;
  $("you-name-label").textContent = c.name || "";
  $("you-text-label").textContent = c.text;
  $("you-text").rows = c.rows;
  $("you-name").value = name;
  $("you-text").value = text;
  $("you-delete").hidden = !id || kind === "exclusions";
  youForm.opened = JSON.stringify(formValues(YOU_FIELDS));
  restoreDraft(youDraftKey(), YOU_FIELDS);
  $("you-error").textContent = "";
  $("you-dialog").hidden = false;
  (c.name ? $("you-name") : $("you-text")).focus();
  }

  function closeYou(save) {
  if (!save) keepDraft(youDraftKey(), YOU_FIELDS, youForm.opened);
  $("you-dialog").hidden = true;
  const back = youForm.returnTo;
  youForm.kind = null;
  youForm.editing = null;
  if (back && back.isConnected && panel("you").contains(back)) back.focus();
  else restore(true);
  }

  function termLines(text) {
  return text
    .split(/[\n,]/)
    .map((t) => clean(t).trim().toLowerCase())
    .filter(Boolean);
  }

  function afterYouEdit(rowKey, message) {
  rerenderAll();
  ui.nav.you.rowKey = rowKey;
  renderYou(true);
  say(message);
  }

  function saveYou() {
  const err = (t) => ($("you-error").textContent = t);
  const kind = youForm.kind;
  const id = youForm.editing;
  const name = clean($("you-name").value).trim();
  const raw = $("you-text").value;
  if (kind === "story") {
    const text = cleanNote(raw).replace(/\s+$/, "");
    if (!name) return err("Give the story a title.");
    if (!text) return err("Write or paste the story text.");
    const cur = store.state.stories;
    const sid = id || "story:" + crypto.randomUUID();
    const rec = {
      id: sid,
      title: name,
      text,
        added: id
          ? cur.find((s) => s.id === id).added
          : new Date().toISOString(),
    };
    let next;
    try {
        next = validateStories(
          id ? cur.map((s) => (s.id === id ? rec : s)) : cur.concat([rec]),
        );
    } catch (e) {
      return err(e.message + ".");
    }
    pushUndo(id ? "edit story" : "new story");
    store.state.stories = next;
    store.save();
    drafts.delete(youDraftKey());
    closeYou(true);
    return afterYouEdit("story-" + sid, "Story “" + name + "” saved.");
  }
  if (kind === "learned") {
    const text = cleanNote(raw).replace(/\s+/g, " ").trim();
    if (!text) return err("Write it in your words, or delete it.");
    if (text.length > LEARNED.MAX.text) return err("At most " + LEARNED.MAX.text + " characters.");
    drafts.delete(youDraftKey());
    closeYou(true);
    return LEARNED.set(id, text);
  }
  const terms = termLines(raw);
  const cfg = fitCfg.cur;
  let valid;
  try {
    if (kind === "exclusions") {
      valid = validateFit({ interests: cfg.interests, exclude: terms });
    } else {
      if (!name) return err("Give the interest a name.");
      if (!terms.length) return err("List at least one topic.");
      const sid = id || "interest-" + Date.now().toString(36);
      const rec = { id: sid, name, topics: terms };
      valid = validateFit({
          interests: id
            ? cfg.interests.map((l) => (l.id === id ? rec : l))
            : cfg.interests.concat([rec]),
        exclude: cfg.exclude,
      });
    }
  } catch (e) {
    return err(e.message + ".");
  }
    pushUndo(
      kind === "exclusions"
        ? "edit exclusions"
        : id
          ? "edit interest"
          : "new interest",
    );
  fitCfg.set(valid);
  drafts.delete(youDraftKey());
    const rowKey =
      kind === "exclusions"
        ? "exclusions"
        : "interest-" + (id || valid.interests[valid.interests.length - 1].id);
  closeYou(true);
    afterYouEdit(
      rowKey,
      kind === "exclusions"
        ? "Exclusions saved."
        : "Interest “" + name + "” saved.",
    );
  }

  function deleteYou() {
  const kind = youForm.kind;
  const id = youForm.editing;
  if (!id) return;
  if (kind === "learned") {
    drafts.delete(youDraftKey());
    closeYou(true);
    return LEARNED.set(id, "");
  }
  if (kind === "story") {
    pushUndo("delete story");
    store.state.stories = store.state.stories.filter((s) => s.id !== id);
    store.save();
  } else {
    pushUndo("delete interest");
    const cfg = fitCfg.cur;
    fitCfg.set(
        validateFit({
          interests: cfg.interests.filter((l) => l.id !== id),
          exclude: cfg.exclude,
        }),
    );
  }
  drafts.delete(youDraftKey());
  closeYou(true);
    afterYouEdit(
      kind === "story" ? "story-new" : "interest-new",
      "Deleted.",
    );
  }

  function onYouDialogKey(e) {
  e.stopPropagation();
  if (e.key === "Tab") trapTab(e, $("you-dialog"));
  else if (e.key === "Escape") {
    e.preventDefault();
    closeYou(false);
  } else if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
    e.preventDefault();
    saveYou();
  } else if (e.key === "Enter" && e.target === $("you-name")) {
    e.preventDefault();
    $("you-text").focus();
  }
  }

  // ---- the To do page (key 2) ----------------------------------------------------------------
  //
  // What you must act on, apart from browsing (Opportunities, key 3). Three kinds of entry:
  //   apply   application kits from local/applications (GET /api/kits, served mode only),
  //           soonest deadline first, today and tomorrow loud, with a countdown;
  //   chosen  starred programs that have a deadline (the old To do rows of Opportunities);
  //   tasks   your own entries (quick add, + add entry): starred manual entries, dated or not.
  // Anything past its deadline and not done sits in a dimmed Missed group at the end. Done is
  // the record's own `done` flag (the same one c sets in Opportunities), so it is saved, synced
  // and undone like a star. Kit text is only displayed and copied, never written or changed.
  // EXTENSION POINT: another kind of to-do is one more function in TODO_SOURCES returning
  // entries {key, id, group, kind, title, day (a Date or null), done, url, note, tag} and, for
  // a new group, one line in TODO_GROUPS. Nothing else on the page needs to know about it.

  const API_KITS = "/api/kits";
  const KITS_AT = DEMO ? "" : " in local/applications"; // where they are, for whoever has that folder
  const todoKits = {
    state: ANSWERS ? "idle" : "static",
    list: [],
    error: "",
    sig: "",
    linked: false, // some program had a kit at the last redraw
  };
  const td = {
    open: null,
    sec: 0,
    key: null,
    idx: 0,
    scroll: 0,
    restore: null,
    from: null, // P9: where a kit was opened from ({tab, rowKey}), for Esc
  };
  const FMT_DOW = new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
  });

  function loadKits() {
    if (!ANSWERS) return Promise.resolve();
    if (todoKits.state === "idle") todoKits.state = "loading";
    return getJson(API_KITS)
      .then(
        (d) => {
          todoKits.list = isObj(d) ? list(d.kits).filter(isObj) : [];
          todoKits.state = "ok";
        },
        (e) => {
          todoKits.state = "error";
          todoKits.error = String(e.message || e);
        },
      )
      .then(() => {
        // redraw only when what the page shows changed (showing the tab asks again every time)
        const sig =
          todoKits.state + JSON.stringify(todoKits.list) + todoKits.error;
        if (sig === todoKits.sig) return;
        todoKits.sig = sig;
        // a program's kit sets the stage every page reads for it (liveStage), and its own Due
        // line times it (kitInstant): the lists were drawn before the kits came, so draw them again
        const linked = programs.some((it) => kitOf(it));
        if (linked || todoKits.linked) {
          todoKits.linked = linked;
          if (ui.tab === "applications" && !ui.nav.applications.rowIndex)
            ui.nav.applications.rowKey = null;
          if (ui.tab === "todo" && !td.open && !ui.nav.todo.rowIndex)
            ui.nav.todo.rowKey = null;
          rerenderAll();
          return;
        }
        renderToolbar();
        if (ui.tab === "todo") {
          // the same on To do: the kits come in among the listings, and a cursor that followed
          // the first listing landed on a missed row (combined QA, DESIGN 50)
          if (!td.open && !ui.nav.todo.rowIndex) ui.nav.todo.rowKey = null;
          renderTodo(false);
        }
        if (ui.tab === "applications") {
          // the kits come in at the top: a cursor still on the first row stays on the first row
          if (!ui.nav.applications.rowIndex) ui.nav.applications.rowKey = null;
          renderApps(false);
        }
      });
  }

  const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const endOfDay = (d) =>
    new Date(d.getFullYear(), d.getMonth(), d.getDate(), 23, 59);
  const FMT_SUB = new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    hour: "numeric",
    minute: "2-digit",
  });
  const FMT_TIME = new Intl.DateTimeFormat("en-US", {
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });

  // The instant a kit is due: its own "Due:" line, else the end of the day in its file's name, here
  // (the server's `due` for that is 23:59 in Chicago: the next day already in New York).
  function kitDue(k) {
    const at = k.due ? new Date(k.due) : null;
    const d = parseDay(k.deadline);
    if (at && !isNaN(at) && (k.due_exact === true || !d)) return at;
    return d ? endOfDay(d) : null;
  }

  // The instant a kit's row is due: its program's effective due when it has one (so To do and
  // Opportunities agree), else the kit's own.
  function kitRowDue(k, item) {
    const stated = item && dueInstant(item);
    if (stated) return stated;
    const day = item && dateValue(item) != null ? endOfDay(parseDay(item.deadline)) : null;
    const own = kitDue(k);
    // a day apart and neither says the hour: the earlier one
    return day && (kitMoved(k, item) || !own || day < own) ? day : own;
  }

  // The day the kit was written for, when its program has another date now (a new round, a later
  // deadline): the program's current date wins, and the row says so. Else null.
  function kitMoved(k, item) {
    if (!k || !item || item.manual || item.deadline_kind === "placeholder" || kitInstant(item)) return null;
    const now = parseDay(item.deadline);
    const was = parseDay(k.due) || parseDay(k.deadline);
    return now && was && Math.abs(Math.round((now - was) / 86400000)) > 1 ? was : null;
  }

  // The listing a kit is about: the one its data names, else the one its slug picks out.
  function kitListingOf(k) {
    const named = kitProgram(k);
    if (named) return named;
    for (const [item, kit] of kitsBySlug()) if (kit === k) return item;
    return null;
  }

  // P12: a kit's row goes by its program's name (the one Opportunities, Applications and the
  // sidebar use; the kit's own title is the Applications panel's "Your kit:" line), and is done
  // once that program is submitted, whether or not the kit was ticked (a workshop was "missed" on
  // To do while Applications said "submitted").
  function kitEntries() {
    const out = [];
    for (const k of todoKits.list) {
      const slug = clean(k.slug);
      if (!slug) continue;
      const id = "kit:" + slug;
      const item = kitListingOf(k);
      const moved = kitMoved(k, item);
      // the hour is known when the program's page or the kit's own "Due:" line states it
      const due = withYourDate(
        item,
        kitRowDue(k, item),
        Boolean(item && dueInstant(item)) || (k.due_exact === true && !moved),
      );
      out.push({
        key: id,
        id,
        group: "apply",
        kind: "kit",
        title: item ? displayTitle(item) : clean(k.title) || slug,
        listing: item ? clean(item.id) : "",
        at: due.at,
        exact: due.exact,
        moved,
        unconfirmed: Boolean(moved) && item.deadline_kind === "unconfirmed",
        aim: k.aim && !isNaN(new Date(k.aim)) ? new Date(k.aim) : null,
        dueNote: clean(k.due_note),
        // done because its program is submitted (Applications): x cannot undo that (P12 QA)
        sent: Boolean(item && isSent(appStage(item))),
        step: [due.other, kitStep(k, moved)].filter(Boolean).join(" · "),
        done: Boolean(store.rec(id).done) || Boolean(item && isSent(appStage(item))),
        skipped: store.nfm(id) || Boolean(item && isGrey(item)),
        url: webUrl(k.form_url),
        note: clean(k.deadline_note),
        kitName: clean(k.name),
      });
    }
    return out;
  }

  // D133, D135: the "next step" of a row: your kit and how much of it is ticked, what the program
  // is with the stage you gave it, or the mail a follow-up is about. "" says nothing.
  function kitStep(k, moved) {
    const [on, all] = kitTicks(k);
    return (moved ? "moved from " + fmtShort(moved) : "kit") + (all ? " · " + on + " of " + all + " ticked" : "");
  }
  function programStep(item) {
    const k = kindOf(item);
    const stage = liveStage(item);
    const what = k ? k.verb + (k.noun ? " " + k.noun : "") : oppTypeWord(item);
    return [what, stage ? APP_WORDS[stage] || stage : ""].filter(Boolean).join(" · ");
  }

  // D135: a follow-up that is due is something to do. Not a deadline, so never red or missed.
  function followEntries() {
    return dueFollowUps().map((i) => {
      const id = clean(i.id);
      const sent = store.rec(id).dates.emailed;
      return {
        key: "follow:" + id,
        id,
        group: "follow",
        kind: "follow",
        title: "Follow up with " + clean(i.title),
        at: endOfDay(today), // due now: after what closes today, before tomorrow
        exact: false,
        done: false,
        step: sent ? "emailed " + fmtShort(localDay(sent)) + ", no reply yet" : "no reply yet",
        url: "",
        note: "",
      };
    });
  }

  // The starred people nobody has written to yet and whose address is known (the Email list's
  // own "To email" group): one line on To do, the list itself stays there.
  function toEmailCount() {
    return faculty
      .concat(manualItems().filter((m) => m.kind === "person"))
      .filter((i) => isStarred(i) && !isGrey(i) && !cantFold(i) && emailGroup(i) === "todo").length;
  }

  function committedEntries() {
    const out = [];
    const kitNames = new Set(todoKits.list.map((k) => clean(k.name)));
    for (const item of programs.concat(
      manualItems().filter((m) => m.kind !== "person"),
    )) {
      const sec = sectionOf(item);
      // v18: a starred program marked not doing is a skipped to-do (in the Done section)
      const skipped = sec === "nd" && Boolean(store.rec(clean(item.id)).star);
      // a date you set makes it yours, star or not (reminders.py: it is announced)
      const dated = (sec === "fold" || sec === "rec") && Boolean(yourDate(item));
      if (sec !== "todo" && sec !== "done" && !skipped && !dated) continue;
      if (!item.manual && kitNames.has(kitNameOf(item))) continue; // already under Apply
      const v = dateValue(item) ?? rowDate(item);
      if (v == null && !item.manual) continue; // a committed program with no date has no due day
      const id = clean(item.id);
      // the page's own hour when it states one (in your zone), else the end of the day
      const its = dateValue(item) == null ? null : dueInstant(item) || endOfDay(new Date(v));
      const due = withYourDate(item, its, Boolean(its && dueInstant(item)));
      out.push({
        key: id,
        id,
        group: item.manual ? "tasks" : "chosen",
        kind: item.manual ? "task" : "deadline",
        title: item.manual ? clean(item.title) : displayTitle(item),
        at: due.at,
        exact: due.exact,
        done: sec === "done",
        skipped,
        step: item.manual ? "" : [due.other, programStep(item)].filter(Boolean).join(" · "),
        url: item.manual ? webUrl(item.url) : webUrl(formUrl(item, null)),
        note: clean(store.rec(id).note || ""),
        unconfirmed: !item.manual && item.deadline_kind === "unconfirmed",
      });
    }
    return out;
  }

  // DESIGN 70: a grant that could pay the trip to a program of yours (starred, started on or given a
  // date) is one more thing to apply for, by its own last day, also when the program itself is ticked
  // or in: most grants ask for the acceptance. The app announces the same ones (reminders.py).
  function grantEntries() {
    const out = [];
    for (const item of programs) {
      const g = WORTH.grant(item);
      const kit = kitIdOf(item);
      if (!g || g.automatic || isGrey(item) || (kit && store.nfm(kit))) continue;
      const r = store.rec(clean(item.id));
      if (!(r.star || r.app || r.due || isAppData(item) || kit)) continue;
      const id = GRANT + clean(item.id);
      out.push({
        key: id,
        id,
        program: clean(item.id), // where Enter leads; `d` and `x` are about the grant alone
        group: "chosen",
        kind: "grant",
        // the event first: it is what tells one of these rows from the next (DESIGN 70)
        title: displayTitle(item) + " · grant",
        name: displayTitle(item),
        grant: clean(g.name),
        about: WORTH.grantNote(g),
        at: g.by ? endOfDay(parseDay(g.by)) : null,
        exact: false,
        done: Boolean(store.rec(id).done),
        skipped: store.nfm(id),
        // no day while nobody knows when it starts: the words, and the last day it can be beside them
        step: g.by || g.by_why === "no date given" ? ["apply", g.amount].filter(Boolean).join(", ") : "apply " + g.by_why,
        url: webUrl(g.url),
        note: "",
      });
    }
    return out;
  }

  const TODO_SOURCES = [kitEntries, committedEntries, grantEntries, followEntries];
  // Grouped by when, never by what kind of thing: the header says "Due tomorrow" once, so no row
  // has to. (Where to act on a row is in the footer hints, not in a hint on every group.)
  const TODO_GROUPS = [
    ["today", "Due today"],
    ["tomorrow", "Due tomorrow"],
    ["week", "Closing this week"], // P12: the name Opportunities and the sidebar use
    ["weeks", "Next few weeks"],
    ["later", "Later"],
    ["undated", "No date"],
    ["missed", "Missed"],
    ["done", "Done"],
  ];
  const STEP_MIN = 120;
  const STEP_MAX = 320; // "aim Dec 24, 11:59 PM · 12 of 14 ticked" is 314px
  const TODO_COLS = [
    { key: "check", label: "", w: 44 },
    { key: "title", label: "what" },
    { key: "step", label: "next step", w: STEP_MAX }, // todoCols: as wide as its longest words
    { key: "date", label: "due", w: 152 }, // "Dec 26, 10:00 PM"
    { key: "left", label: "left", w: 136 }, // "59 minutes left"
  ];

  // The moment a row is grouped and ordered by: the earlier of its Aim and its due time.
  function tdBucket(e, now) {
    if (e.done) return "done";
    if (!e.at) return "undated";
    if (e.at < now) return "missed";
    const n = WHEN.dayCount(effective(e, now), now).n;
    return n === 0
      ? "today"
      : n === 1
        ? "tomorrow"
        : n <= 7
          ? "week"
          : n <= 30
            ? "weeks"
            : "later";
  }

  function tdGroups() {
    const now = new Date();
    const groups = {};
    for (const [g] of TODO_GROUPS) groups[g] = [];
    const byDay = (a, b) =>
      (a.at && b.at
        ? effective(a, now) - effective(b, now)
        : a.at
          ? -1
          : b.at
            ? 1
            : 0) || a.title.localeCompare(b.title);
    for (const src of TODO_SOURCES)
      for (const e of src()) {
        if (e.skipped) continue; // in the Done section, as skipped
        e.missed = !e.done && Boolean(e.at) && e.at < now;
        if (e.done && prefs.hideDone) continue;
        groups[tdBucket(e, now)].push(e);
      }
    for (const g of Object.keys(groups))
      groups[g].sort(
        g === "missed" || g === "done" ? (a, b) => byDay(b, a) : byDay,
      );
    return groups;
  }

  // The moment a row is grouped and styled by: the earlier of its Aim (when you mean to finish) and its
  // due time. An Aim already past, or later than the due time, changes nothing.
  function effective(e, now) {
    return e.aim && e.aim > now && e.aim < e.at ? e.aim : e.at;
  }

  // DESIGN 53: what when.js needs to know of a to-do or an application. An Aim is a moment you
  // set yourself, so it counts to its hour also when the deadline's own hour is assumed.
  function entryDue(e, at_now) {
    const at = e.at ? effective(e, at_now || new Date()) : null;
    return { at, exact: Boolean(e.exact) || at !== e.at, settled: Boolean(e.done) };
  }

  const levelOf = (w) => (w.red ? "urgent" : w.days <= ACT_DAYS ? "soon" : "");

  // "aim: tonight", "aim: tomorrow", "aim: Tue, Dec 22"
  function aimWords(at, b) {
    const evening = at.getHours() >= 17 || b.night;
    if (b.n === 0) return evening ? "tonight" : "today";
    if (b.n === 1) return evening ? "tomorrow night" : "tomorrow";
    return FMT_DOW.format(at);
  }

  // The words for a deadline: "due today · 5 hours left", "due tomorrow night", "in 6 days",
  // "missed · closed 3 days ago". Today, tomorrow and missed are judged on the due instant, in your
  // time zone; a kit without its own "Due:" line is due at the end of its filename day, Chicago time,
  // and never counts hours (DESIGN 53). `live` is the part when.js keeps right.
  // A deadline before 6 AM belongs to the evening before ("due tonight"). An Aim only
  // moves the grouping and colour (to the earlier moment) and adds "aim: tonight"; the words stay the
  // real deadline's.
  function whenInfo(e) {
    if (!e.at)
      return {
        date: "no date",
        time: "",
        left: e.done ? "done" : "",
        level: "",
        aim: "",
      };
    const date = FMT_DOW.format(e.at);
    const time =
      e.kind === "kit" && !e.moved
        ? FMT_TIME.format(e.at) + (e.exact ? "" : " (assumed)")
        : e.exact
          ? FMT_TIME.format(e.at)
          : "";
    if (e.done) return { date, time, left: "done", level: "done", aim: "" };
    const now = new Date();
    if (e.at < now) {
      const days = Math.round((dayStart(now) - dayStart(e.at)) / 86400000);
      const hours = Math.max(1, Math.floor((now - e.at) / 3600000));
      return {
        date,
        time,
        left:
          "missed · closed " +
          (days === 0 ? hours + "h" : days + (days === 1 ? " day" : " days")) +
          " ago",
        level: "missed",
        aim: "",
      };
    }
    const due = WHEN.dayCount(e.at, now);
    const eff = effective(e, now);
    const own = { at: e.at, exact: e.exact };
    if (eff === e.at) {
      const w = WHEN.when(own, now);
      const day = due.night ? ["tonight", "tomorrow night"] : ["today", "tomorrow"];
      const left = due.n <= 1 ? "due " + day[due.n] : "in " + due.n + " days";
      return { date, time, left, live: w.hours ? own : null, level: levelOf(w), aim: "" };
    }
    // An active Aim leads ("aim tonight · 5 hours left"); the real deadline sits muted underneath.
    const aim = { at: eff, exact: true };
    const w = WHEN.when(aim, now);
    return {
      date,
      time,
      left: "aim " + aimWords(eff, WHEN.dayCount(eff, now)),
      live: w.hours ? aim : null,
      level: levelOf(w),
      aim: "due " + FMT_SUB.format(e.at),
    };
  }

  function todoOpenCount() {
    const g = tdGroups();
    return ["today", "tomorrow", "week", "weeks", "later", "undated"].reduce(
      (n, k) => n + g[k].length,
      0,
    );
  }

  // The kit view's own done box (the list uses the shared check cell instead).
  function tdCheck(e) {
    const b = el(
      "button",
      "td-check" + (e.done ? " on" : ""),
      e.done ? "✓" : "",
    );
    b.type = "button";
    b.tabIndex = -1;
    b.dataset.act = "td-done";
    b.dataset.id = e.id;
    b.setAttribute("role", "checkbox");
    b.setAttribute("aria-checked", e.done ? "true" : "false");
    b.setAttribute(
      "aria-label",
      (e.sent ? "Done, submitted: " : e.done ? "Done, undo: " : "Mark done: ") + e.title,
    );
    return b;
  }

  // The "left" cell: the one countdown (when.js), "6 hours left", "today", "5d", "2d ago". It is the
  // deadline's own, also when an Aim moved the row up: the Aim is the note beside it.
  function tdLeft(td, e, group) {
    if (group === "done" || group === "undated" || !e.at) return;
    if (e.kind === "follow") return void td.append("now");
    const words = el("span");
    WHEN.paint(words, { at: e.at, exact: e.exact, settled: e.done });
    td.appendChild(words);
  }

  // A to-do's name. A grant is told by its event, whose name gives way before the word "grant" does.
  function todoName(e) {
    if (e.kind !== "grant") return document.createTextNode(e.title);
    const wrap = el("div", "pcell");
    wrap.append(el("span", "pt", e.name), wholeWord("grant"));
    return wrap;
  }

  // One row of the To do list: the same row, cursor and stops as every other list. Stops: the
  // check (Enter marks it done) and the title (Enter opens the kit, or shows the deadline).
  function todoGridRow(e, group) {
    const tr = navRow(
      e.key,
      "drow todo-row" +
        (e.done ? " is-done" : "") +
        (group === "missed" ? " is-grey" : ""),
    );
    const chk = stop(
      cell("check num" + (e.done ? " on" : ""), e.done ? "✓" : ""),
      "check",
      "td-done",
    );
    chk.setAttribute(
      "aria-label",
      (e.done ? "Done, undo: " : "Mark done: ") + e.title,
    );
    const title = stop(cell("program"), "title", "td-open");
    title.appendChild(todoName(e));
    if (e.note && e.kind !== "kit")
      title.appendChild(el("span", "t-why", " · " + e.note));
    const w = whenInfo(e);
    // the one quiet marker for a date that is not confirmed (the band explains it once)
    const dateCell = cell("date num");
    const dateText = e.at && e.kind !== "follow" ? cellDate(e.at, e.exact) : "";
    if (tdUnconfirmed(e))
      dateCell.appendChild(window.AtlrDS.unconfirmed(dateText));
    else dateCell.textContent = dateText;
    const left = cell("left num");
    tdLeft(left, e, group);
    // an active Aim moved the row up: it leads the next step (the due day is the date cell's)
    const aim = w.aim && group !== "done" ? "aim " + cellDate(effective(e, new Date()), true) : "";
    const step = cell("step");
    step.appendChild(dotted(stepParts(e, aim)));
    tr.append(chk, title, step, dateCell, left);
    return tr;
  }

  // The next step's words: your aim leads, and takes the word "kit" with it.
  function stepParts(e, aim) {
    return [aim, aim ? clean(e.step).replace(/^kit · /, "") : e.step];
  }

  // The columns for these rows: the next step as wide as its longest words, so what is to be done
  // keeps the rest.
  function todoCols(groups) {
    let w = 0;
    for (const [g, rows] of Object.entries(groups))
      for (const e of rows) {
        const aim = whenInfo(e).aim && g !== "done" ? "aim " + cellDate(effective(e, new Date()), true) : "";
        w = Math.max(w, textPx(stepParts(e, aim).filter(Boolean).join(" · ")));
      }
    w = Math.min(STEP_MAX, Math.max(STEP_MIN, Math.ceil(w) + 18));
    return TODO_COLS.map((c) => (c.key === "step" ? { ...c, w } : c));
  }

  function tdUnconfirmedAny() {
    const g = tdGroups();
    return Object.values(g).some((rows) => rows.some(tdUnconfirmed));
  }

  function tdUnconfirmed(e) {
    return Boolean(e.at) && (e.unconfirmed || (e.kind === "kit" && !e.exact && !e.moved));
  }

  function todoEmpty(g) {
    if (g === "apply") {
      if (todoKits.state === "static")
        return "Your application kits show here when the page is opened with atlr serve (they live in local/applications).";
      if (todoKits.state === "error")
        return "Could not read your kits (" + todoKits.error + ").";
      if (todoKits.state === "ok")
        return "No application kits" + KITS_AT + ".";
      return "Reading your kits…";
    }
    return "";
  }

  // "▸ 10 people to email · Enter opens the Email list": one line, after what has a date.
  function toEmailRow(n) {
    const tr = foldLine("emails", "to-email", false, n + (n === 1 ? " person" : " people") + " to email", TODO_COLS.length);
    tr.querySelector(".dim").textContent = " · Enter opens the Email list";
    tr.firstChild.removeAttribute("aria-expanded"); // it goes there, it folds nothing
    return tr;
  }

  function todoList() {
    const groups = tdGroups();
    const emails = toEmailCount();
    const { table, tbody } = buildGrid("To do", todoCols(groups), null, null);
    let n = 0;
    for (const [g, name] of TODO_GROUPS) {
      if (g === "done") continue; // the Done section below holds them, with everything finished
      if (g === "missed" && emails) tbody.appendChild(toEmailRow(emails));
      const rows = groups[g];
      if (!rows.length) continue;
      tbody.appendChild(
        window.AtlrDS.groupHeader(
          name,
          rows.length,
          TODO_COLS.length,
          "grp-" + g,
        ),
      );
      for (const e of rows) tbody.appendChild(todoGridRow(e, g));
      n += rows.length;
    }
    const finished = doneSection(tbody, groups.done);
    if (!n && !finished && !emails) {
      const kitsNote = todoEmpty("apply");
      const text =
        todoKits.state === "ok" || todoKits.state === "static"
          ? "Nothing to do. " + kitsNote
          : kitsNote || "Nothing to do.";
      tbody.appendChild(fullRow("empty", TODO_COLS.length, text));
    }
    return table;
  }

  // ---- v18: the Done section at the foot of To do -------------------------------------------
  //
  // To do and Done are one page, two sections: everything finished (doneEntries:
  // ticked to-dos, submitted applications, people who replied), newest first, under one "Done"
  // header in the same table, each row: ✓, what, its status word, the day it finished. A
  // ticked to-do's ✓ is a stop (Enter or x unticks it). The newest DONE_SHOWN show; a fold row lists the rest. h hides
  // the section.
  const DONE_SHOWN = 5;

  function doneSection(tbody, ticked) {
    if (prefs.hideDone) return 0;
    const all = doneEntries();
    if (!all.length) return 0;
    const own = new Map(ticked.map((e) => [e.key, e]));
    // The table's header says "due" and "left"; a finished row holds its status word and the day
    // it finished there, so the section's header row names its own columns (v18 QA).
    const head = window.AtlrDS.groupHeader("Done", all.length, 2, "grp-done");
    head.append(el("td", "grp-col step", "status"), el("td", "grp-col date"), el("td", "grp-col left", "finished"));
    for (const c of head.querySelectorAll(".grp-col")) c.setAttribute("role", "gridcell");
    tbody.appendChild(head);
    const shown = td.doneAll ? all : all.slice(0, DONE_SHOWN);
    for (const e of shown) {
      // one shape for every finished thing: ✓ · what · its status word · the day it finished
      const mine = own.get(e.key);
      const tr = navRow(e.key, "drow todo-row done-row is-done" + (e.skipped ? " is-skipped" : ""));
      const chk = cell("check num" + (e.skipped ? "" : " on"), e.skipped ? "–" : "✓");
      if (mine) {
        stop(chk, "check", "td-done");
        chk.setAttribute("aria-label", "Done, undo: " + e.title);
      }
      tr.append(
        chk,
        stop(cell("program"), "title", mine ? "td-open" : "done-open"),
        cell("step", e.word),
        cell("date"),
        cell("left num", e.at ? cellDate(e.at, false) : ""),
      );
      tr.querySelector("td.program").appendChild(todoName(e));
      tbody.appendChild(tr);
    }
    if (all.length > DONE_SHOWN) {
      const what = (td.doneAll ? "the " : "") + (all.length - DONE_SHOWN) + " older";
      tbody.appendChild(foldLine("done", "done-more", td.doneAll, what, TODO_COLS.length));
    }
    return all.length;
  }

  // ---- Done: everything you have finished ----------------------------------------------------
  //
  // Newest first: applications you submitted or got a result for, to-dos you completed, and
  // Email-list people who replied or met you. The date is the one stamped when you moved the
  // status or ticked the box; blank when the data seeded it. Shown as To do's Done section.
  const dayOrNull = (iso) => (iso ? localDay(iso) : null);

  function doneEntries() {
    const out = [];
    const seen = new Set();
    const add = (e) => {
      if (seen.has(e.id)) return;
      seen.add(e.id);
      out.push(e);
    };
    const opps = programs.concat(manualItems().filter((m) => m.kind !== "person"));
    for (const item of opps) {
      const id = clean(item.id);
      const stage = appStage(item);
      if (store.nfm(id) || !isSent(stage)) continue;
      const r = store.rec(id);
      add({
        key: id,
        id,
        group: "apply",
        title: item.manual ? clean(item.title) : displayTitle(item),
        word: APP_WORDS[stage],
        at: dayOrNull(r.dates[stage] || (stage === "decision" ? r.dates.applied : "")),
      });
    }
    for (const e of kitEntries().concat(committedEntries(), grantEntries())) {
      if (!e.done && !e.skipped) continue;
      if (e.listing && seen.has(e.listing)) continue; // its submitted program is the row (P12)
      const r = store.rec(e.id);
      add({
        key: e.key,
        id: e.id,
        group: "todo",
        title: e.title,
        kind: e.kind,
        name: e.name,
        word: e.skipped ? "skipped" : "done",
        skipped: e.skipped,
        at: dayOrNull(e.skipped ? r.nfm_at : r.done_at),
      });
    }
    const people = faculty.concat(manualItems().filter((m) => m.kind === "person"));
    for (const item of people) {
      const id = clean(item.id);
      const r = store.rec(id);
      if (r.nfm || (r.level !== "replied" && r.level !== "meeting")) continue;
      add({
        key: id,
        id,
        group: "people",
        title: clean(item.title),
        word: OUT_WORDS[r.level],
        at: dayOrNull(r.dates[r.level]),
      });
    }
    return out.sort(
      (a, b) =>
        (a.at && b.at ? b.at - a.at : a.at ? -1 : b.at ? 1 : 0) ||
        a.title.localeCompare(b.title),
    );
  }

  // Enter on a row: the thing itself (a kit opens on To do). Re-QA (DESIGN 50): a submitted
  // program with a kit is the Done row for both (P12), and Enter opens the kit as on every
  // other To do row with one (Skyward went to Opportunities, Northlight opened its kit); Esc comes
  // back to this row.
  function openDone(key) {
    if (key.startsWith(GRANT)) return enterTodo(entryOf(key));
    const item = key.startsWith("kit:") ? null : findItem(key);
    const kit = key.startsWith("kit:") ? key : item ? kitIdOf(item) : "";
    if (!kit) return jumpTo(key);
    if (ui.tab !== "todo") showTab("todo", false);
    openKit(kit.slice(4), { tab: "todo", rowKey: key });
  }

  // ---- Applications: every program you are applying to or have applied to ------------------
  //
  // Its own page, apart from To do (what needs doing) and Done (what is finished): one row per
  // application, from the stage you set (s here or in Opportunities, or the panel) and from your
  // kits in local/applications. A kit and its listing are one row, keyed by the listing; a kit
  // alone keeps its stage on its own record ("kit:<slug>", the one that holds its To do mark).
  // Having a kit means you are working on it, a kit ticked done in To do reads as submitted, and
  // moving the stage here ticks or unticks it, so the two pages never disagree. atlr never writes
  // or sends an application: the materials column only counts the checklist in your own kit.
  const APPS_GROUPS = [
    ["progress", "In progress"],
    ["waiting", "Submitted · waiting"],
    ["result", "Results"],
  ];
  // "since": the day the row reached its stage (working, submitted or its result); the panel
  // has the submitted and result days both. Narrow (the details open at 1280px), link and since
  // give way first so the program keeps room: f and the panel still reach the form.
  const APPS_COLS = [
    { key: "title", label: "program" },
    // P12: "Dec 19, 10:00 PM · 3d ago" whole (the hour is in the cell now, as on To do). At most
    // 216px; appsCols narrows it to the widest date the page draws (dueColW), to 184 at least
    { key: "due", label: "deadline", w: 216 },
    { key: "stage", label: "stage", w: 108 },
    { key: "kit", label: "materials", w: 156 },
    { key: "since", label: "since", w: 80 },
    { key: "link", label: "link", w: 56 },
  ];
  const APPS_PROGRAM_MIN = 240;
  const APPS_DUE_MIN = 184;
  const APPS_DUE_MAX = 216;

  let measureCtx = null;
  // the px a line of cell text takes in the table's font (13px mono)
  function textPx(text) {
    if (!measureCtx) measureCtx = document.createElement("canvas").getContext("2d");
    // the parts, not the "font" shorthand, which reads "" when the style sets it with var()
    const cs = getComputedStyle(document.body);
    measureCtx.font = cs.fontWeight + " " + cs.fontSize + " " + cs.fontFamily;
    return measureCtx.measureText(text).width;
  }

  // P12 merge: the deadline column is as wide as the widest date it draws (with the cell's 8px
  // each side), never under the 184 it had or over APPS_DUE_MAX, so the program keeps the 32px the
  // long form ("Dec 19, 10:00 PM · 3d ago") takes when no row has one.
  function dueColW(rows, short) {
    const now = new Date();
    let w = 0;
    for (const e of rows) w = Math.max(w, textPx(appsDueText(e, now, short)));
    return Math.min(APPS_DUE_MAX, Math.max(short ? 96 : APPS_DUE_MIN, Math.ceil(w) + 16 + 2));
  }

  // Combined QA (DESIGN 50): link and since give way while a program name that would fit
  // without them is cut (with the panel open at 1440, four of eight names were cut while
  // "since", empty on seven rows, kept its 80px), and a since that is empty on most rows goes
  // before link. The program never needs more than its widest name.
  function appsCols(rows) {
    let cols = APPS_COLS.map((c) => (c.key === "due" && rows ? { ...c, w: dueColW(rows) } : c));
    const all = list(rows);
    const sparse = all.filter((e) => e.since).length * 2 < all.length;
    let widest = 0;
    for (const e of all) widest = Math.max(widest, textPx(e.title));
    const want = Math.max(APPS_PROGRAM_MIN, Math.ceil(widest) + 16 + 4);
    for (const k of sparse ? ["since", "link"] : ["link", "since"]) {
      const fixed = cols.reduce((n, c) => n + (c.w || 0), 0);
      if (tableWidth() - fixed >= want) break;
      cols = cols.filter((c) => c.key !== k);
    }
    // DESIGN 57: still short (the panel open at 1280): the hour goes to the panel and "ticked" to
    // its kit block, so the names are read whole
    ui.appsShort = false;
    if (rows && ui.panel && tableWidth() - cols.reduce((n, c) => n + (c.w || 0), 0) < want) {
      ui.appsShort = true;
      cols = cols.map((c) =>
        c.key === "due" ? { ...c, w: dueColW(rows, true) } : c.key === "kit" ? { ...c, w: 104 } : c,
      );
    }
    return cols;
  }

  // past "working": submitted, interview, a result, or one of your own later statuses
  const isSent = (stage) => stage !== "" && stage !== "planning";

  function appsGroup(stage) {
    if (!isSent(stage)) return "progress";
    return stage === "decision" ? "result" : "waiting";
  }

  // The kit's own checklist ("- [ ]" and "- [x]" lines): [ticked, all].
  function kitTicks(k) {
    let on = 0;
    let all = 0;
    for (const s of k ? kitSections(k) : [])
      for (const b of list(s.blocks))
        if (isObj(b) && typeof b.checked === "boolean") {
          all++;
          if (b.checked) on++;
        }
    return [on, all];
  }

  function appsEntry(item, k) {
    const kitId = k ? "kit:" + clean(k.slug) : "";
    const kr = kitId ? store.rec(kitId) : null;
    const id = item ? clean(item.id) : kitId;
    const r = store.rec(id);
    let stage = item ? appStage(item) : r.app || "";
    stage = kitStage(stage, kitId); // a kit means you are on it; its To do tick means it went in
    const ticked = kr && kr.done ? kr.done_at : ""; // a kit's To do tick stands for submitting
    const sent = isSent(stage) ? r.dates.applied || ticked : "";
    // the program's own instant when its page states one (as on To do), else the day's end; yours when
    // that comes first
    const its = item && !item.manual ? dateValue(item) : null;
    const due = withYourDate(
      item,
      k ? kitRowDue(k, item) : its == null ? null : dueInstant(item) || endOfDay(new Date(its)),
      Boolean(item && dueInstant(item)) || Boolean(k && k.due_exact === true && !kitMoved(k, item)),
    );
    return {
      key: id,
      id,
      item,
      kit: k,
      kitId,
      title: item
        ? item.manual
          ? clean(item.title)
          : displayTitle(item)
        : clean(k.title) || clean(k.slug),
      stage,
      group: appsGroup(stage),
      at: due.at,
      exact: due.exact,
      moved: kitMoved(k, item),
      // as Opportunities says it of a program, and To do of a kit with no program and no stated hour
      unconfirmed: item ? item.deadline_kind === "unconfirmed" : k.due_exact !== true,
      sent: dayOrNull(sent),
      result: stage === "decision" ? dayOrNull(r.dates.decision) : null,
      since: dayOrNull(
        (stage && r.dates[stage]) || (stage === "applied" ? ticked : ""),
      ),
      url: item ? webUrl(formUrl(item, k)) : webUrl(k.form_url),
    };
  }

  // Words for matching a kit to its listing: lower-case tokens, accents dropped, and each pair
  // of neighbours joined too ("x lab" -> "xlab").
  const MATCH_NOISE = new Set([
    "the", "of", "and", "for", "a", "an", "in", "on", "to", "at", "course", "program",
    "programme", "application", "apply",
  ]);
  function matchTokens(text) {
    const w = clean(text || "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .split(/[^a-z0-9]+/)
      .filter(Boolean);
    const out = new Set(w);
    for (let n = 0; n + 1 < w.length; n++) out.add(w[n] + w[n + 1]);
    return out;
  }

  // The words of a kit's slug, without its date and without noise or numbers.
  function kitSlugWords(k) {
    return clean(k.slug)
      .replace(/^\d{4}-\d{2}-\d{2}-/, "")
      .split("-")
      .filter((t) => t.length > 1 && !MATCH_NOISE.has(t) && !/^\d+$/.test(t));
  }

  // The listing a kit is about when nothing names it: every word of the kit's slug is in the
  // listing's title or its page's host, and only one listing qualifies (an audit found two
  // programs listed twice, once as the kit and once as the listing).
  // A slug made only of these words ("summer-fellowship") names no one program.
  const KIT_GENERIC = new Set([
    "research", "summer", "winter", "spring", "fall", "autumn", "fellowship", "fellowships",
    "fellow", "fellows", "program", "programs", "grant", "grants", "award", "awards",
    "scholarship", "scholarships", "scholar", "scholars", "internship", "internships", "intern",
    "school", "institute", "undergraduate", "undergrad", "student", "students", "college",
    "university", "project", "projects", "funding", "prize", "camp", "workshop", "lab",
  ]);
  const kitDistinct = (t) => t.length >= 4 && !KIT_GENERIC.has(t);

  function kitListing(k, taken) {
    const want = kitSlugWords(k);
    // at least one word that picks out a program, not only "research", "summer", "grant"
    if (want.length < 2 || !want.some(kitDistinct)) return null;
    const hostWords = (i) => {
      const words = new Set();
      for (const u of [i.url, i.apply_url].concat(list(i.source_urls)))
        for (const t of matchTokens(canonLink(u).split("/")[0])) words.add(t);
      return words;
    };
    const hits = programs.filter((i) => {
      if (taken.has(i)) return false;
      const words = matchTokens(i.title);
      for (const t of hostWords(i)) words.add(t);
      return want.every((t) => words.has(t));
    });
    // two rounds of one program (London and NYC): the one due on the kit's own date
    const day = /^(\d{4}-\d{2}-\d{2})-/.exec(clean(k.slug));
    // P12: no listing has every word ("skyward-intensive-workshop" against "Skyward
    // workshop for student newsletter editors"): the one listing that has all of a
    // three-or-more-word slug but one, a distinctive one among them, and is due on the kit's own
    // day or lives on the site the kit's Link line names. Never when some listing has every word
    // (two programs of one organiser can share a day). The site, because a listing's date can go:
    // a listing that became "(future cohorts)" had no date, and its kit came back as
    // a missed row beside the submitted listing (combined QA, DESIGN 50).
    const kitHost = canonLink(k.form_url).split("/")[0];
    const sameSite = (i) =>
      Boolean(kitHost) &&
      [i.url, i.apply_url]
        .concat(list(i.source_urls))
        .some((u) => u && canonLink(u).split("/")[0] === kitHost);
    if (!hits.length && want.length >= 3) {
      const near = programs.filter((i) => {
        if (taken.has(i)) return false;
        if (!(day && clean(i.deadline).startsWith(day[1])) && !sameSite(i)) return false;
        const words = matchTokens(i.title);
        for (const t of hostWords(i)) words.add(t);
        const got = want.filter((t) => words.has(t));
        return got.length === want.length - 1 && got.some(kitDistinct);
      });
      return near.length === 1 ? near[0] : null;
    }
    const dated = day ? hits.filter((i) => clean(i.deadline).startsWith(day[1])) : [];
    if (hits.length > 1 && dated.length === 1) return dated[0];
    // else the one whose own site carries a distinctive word of the slug
    const hosted = hits.filter((i) => want.some((t) => kitDistinct(t) && hostWords(i).has(t)));
    if (hits.length > 1 && hosted.length === 1) return hosted[0];
    return hits.length === 1 ? hits[0] : null;
  }

  // listing -> the kit nothing names but whose slug picks it out; kept until the kits change
  let kitMatch = { list: null, map: new Map() };
  function kitsBySlug() {
    if (kitMatch.list === todoKits.list) return kitMatch.map;
    const named = new Set(programs.map(kitName).filter(Boolean));
    const taken = new Set(programs.filter((i) => kitName(i)));
    const map = new Map();
    for (const k of todoKits.list) {
      if (!clean(k.slug) || named.has(clean(k.name))) continue;
      const i = kitListing(k, taken);
      if (i) {
        map.set(i, k);
        taken.add(i);
      }
    }
    kitMatch = { list: todoKits.list, map };
    return map;
  }

  // The kit a listing is about: the one its data names, else the one its slug picks out.
  function kitNameOf(item) {
    if (item.manual) return "";
    const k = kitsBySlug().get(item);
    return k ? clean(k.name) : kitName(item);
  }

  // "kit:<slug>" for a listing's kit (named by its data or picked out by its slug), else "".
  function kitIdOf(item) {
    const name = kitNameOf(item);
    const k = name ? todoKits.list.find((x) => clean(x.name) === name) : null;
    return k && clean(k.slug) ? "kit:" + clean(k.slug) : "";
  }

  function appsEntries() {
    const kitByName = new Map();
    for (const k of todoKits.list)
      if (clean(k.slug)) kitByName.set(clean(k.name), k);
    const kitOf = kitsBySlug();
    const used = new Set();
    const out = [];
    for (const item of programs.concat(
      manualItems().filter((m) => m.kind !== "person"),
    )) {
      const name = kitName(item);
      const k = name ? kitByName.get(name) || null : kitOf.get(item) || null;
      if (!appStage(item) && !isAppData(item) && !k) continue;
      if (k) used.add(k);
      out.push(appsEntry(item, k));
    }
    for (const k of kitByName.values())
      if (!used.has(k)) out.push(appsEntry(null, k));
    // v18: marked not doing (the listing or its kit): the folded Not applying group
    const now = new Date();
    for (const e of out)
      if (store.nfm(e.id) || (e.kitId && store.nfm(e.kitId))) e.group = "skip";
      // still yours to do but its deadline passed: the folded "Closed — missed" group
      else if (e.group === "progress" && e.at && e.at < now) e.group = "missed";
    // upcoming soonest first, then undated, then missed (latest first)
    const rank = (e) => (!e.at ? 1 : e.at < now ? 2 : 0);
    const byDue = (a, b) =>
      rank(a) - rank(b) ||
      (rank(a) === 0 ? a.at - b.at : rank(a) === 2 ? b.at - a.at : 0);
    const newest = (f) => (a, b) =>
      a[f] && b[f] ? b[f] - a[f] : a[f] ? -1 : b[f] ? 1 : 0;
    const order = {
      progress: byDue,
      waiting: newest("sent"),
      result: newest("result"),
      skip: byDue,
      missed: byDue,
    };
    const gi = (e) => APPS_GROUPS.findIndex((g) => g[0] === e.group);
    return out.sort(
      (a, b) =>
        gi(a) - gi(b) ||
        order[a.group](a, b) ||
        a.title.localeCompare(b.title),
    );
  }

  function appsEntryOf(key) {
    return appsEntries().find((e) => e.key === key) || null;
  }

  // "Dec 21, 5:00 PM · 2d" while it is yours to do (red at 3 days or less, as everywhere), the
  // bare date after. The same date form and countdown as To do's cells.
  // a program's posted date: "not announced" (as Opportunities and the panel say); a kit of
  // your own with no listing and no date: "no date"
  const undatedWord = (e) => (e.item ? WHEN.NOT_ANNOUNCED : "no date");

  // the due cell's words: "not announced", "Dec 19", or "Dec 19, 10:00 PM · 3d ago" and
  // "Dec 19 · 6 hours left" while open
  function appsDueText(e, now, short) {
    const open = e.group === "progress" || e.group === "missed";
    if (!e.at) return open ? undatedWord(e) : "";
    if (!open) return cellDate(e.at, e.exact && !short);
    // DESIGN 53: while hours are counted the date leaves its own hour to the panel, so the column
    // stays as wide as it was and the program's name keeps its room
    const w = WHEN.when(e, now);
    return cellDate(e.at, e.exact && !w.hours && !short) + " · " + w.left;
  }

  function appsDueCell(e) {
    const td = cell("due num");
    const open = e.group === "progress" || e.group === "missed";
    if (!e.at) {
      td.textContent = open ? undatedWord(e) : "";
      td.classList.add("dim");
      return td;
    }
    const day = (exact) => {
      const text = cellDate(e.at, exact);
      return e.unconfirmed ? window.AtlrDS.unconfirmed(text) : text; // D129: the same "~" as the other pages
    };
    if (!open) {
      td.append(day(e.exact && !ui.appsShort));
      td.classList.add("dim");
      return td;
    }
    const left = el("span");
    const w = WHEN.paint(left, e);
    if (!w.red) left.classList.add("dim");
    td.append(day(e.exact && !w.hours && !ui.appsShort), el("span", "dim", " · "), left);
    return td;
  }

  function appsRow(e, cols) {
    const missed = e.group === "progress" && e.at && e.at < new Date();
    const tr = navRow(e.key, "drow apps-row" + (missed ? " is-grey" : ""));
    const words = APP_WORDS[e.stage] || e.stage || APP_WORDS[""];
    const stage = stop(cell("stage"), "stage", "apps-stage");
    stage.appendChild(el("span", "cycle-value", words));
    stage.setAttribute("aria-label", "Stage: " + words + " (s moves it on)");
    let kit;
    if (e.kit) {
      const [on, all] = kitTicks(e.kit);
      kit = stop(
        // P12 QA: once submitted, no count ("0/3 ticked" read as unfinished; To do says done)
        cell("kit", "kit" + (all && !isSent(e.stage) ? " · " + on + "/" + all + (ui.appsShort ? "" : " ticked") : "")),
        "kit",
        "apps-kit",
      );
      kit.setAttribute("aria-label", "Your kit: Enter opens it in To do");
    } else kit = cell("kit dim", "");
    const link = cell("links");
    link.appendChild(linkSlot(e.url, "form", "link", e.item));
    const cells = {
      title: () => stop(cell("program", e.title), "title", "panel"),
      due: () => appsDueCell(e),
      stage: () => stage,
      kit: () => kit,
      since: () => cell("since num", e.since ? fmtShort(e.since) : ""),
      link: () => link,
    };
    for (const c of cols) tr.appendChild(cells[c.key]());
    return tr;
  }

  function renderApps(focus) {
    const rows = appsEntries();
    const cols = appsCols(rows);
    const { table, tbody } = buildGrid("Applications", cols, null, null);
    for (const [g, name] of APPS_GROUPS) {
      const part = rows.filter((e) => e.group === g);
      if (!part.length) continue;
      tbody.appendChild(
        window.AtlrDS.groupHeader(name, part.length, cols.length, "grp-" + g),
      );
      for (const e of part) tbody.appendChild(appsRow(e, cols));
    }
    const missed = rows.filter((e) => e.group === "missed");
    if (missed.length) {
      const listed = ui.missedOpen;
      const what = "Closed — missed (" + missed.length + ")";
      tbody.appendChild(foldLine("missed", "fold-missed", listed, what, cols.length));
      if (listed) for (const e of missed) tbody.appendChild(appsRow(e, cols));
    }
    const skip = rows.filter((e) => e.group === "skip");
    if (skip.length) {
      tbody.appendChild(notDoingFold("applications", skip.length, cols.length, "Not applying"));
      if (notDoingShown("applications"))
        for (const e of skip) tbody.appendChild(appsRow(e, cols));
    }
    if (!rows.length)
      tbody.appendChild(
        fullRow(
          "empty",
          cols.length,
          "No applications yet. s in Opportunities marks one working; a kit" + KITS_AT + " adds one" +
            (todoKits.state === "static"
              ? " (kits show when the page is opened with atlr serve)."
              : "."),
        ),
      );
    ui.count.applications = "";
    // a redraw while the cursor is on the page (the kits arriving) keeps it there
    const had = panel("applications").contains(document.activeElement);
    mountGrid(panel("applications"), table, tbody, Array.from(tbody.children));
    if (ui.tab === "applications") restore(focus || had);
  }

  function appsBand() {
    const rows = appsEntries();
    const n = (g) => rows.filter((e) => e.group === g).length;
    const r = n("result");
    const lead = el(
      "span",
      "lead",
      rows.length
        ? n("progress") +
            " in progress · " +
            n("waiting") +
            " waiting · " +
            r +
            (r === 1 ? " result" : " results") +
            " · you write and send each one yourself"
        : "no applications yet",
    );
    const nodes = [lead, el("span", "lens-topics", "")];
    if (rows.some((e) => e.at && e.unconfirmed)) nodes.push(el("span", "dim", window.AtlrDS.UNCONFIRMED_NOTE));
    return nodes;
  }

  // s, Enter on the stage, or the panel's buttons: the stage moves the way it does in
  // Opportunities (not started → working → submitted → result), and a kit's To do tick follows.
  function setAppStage(e, value, focus) {
    if (e) setStatus(e.id, "app", value, focus, kitSync(e.kitId, value));
  }

  // What an entry reads once its stage is cleared (a kit alone: working).
  function entryCleared(e) {
    return e.item ? clearedStage(e.item) : kitStage("", e.kitId);
  }

  function advanceApp(key) {
    const e = appsEntryOf(key);
    if (e) setAppStage(e, nextStage(e.stage, entryCleared(e)), true);
  }

  // Enter on the materials cell: your kit, open on To do.
  function openAppKit(key) {
    const e = appsEntryOf(key);
    if (!e || !e.kit) return openDetails();
    const scroll = $("views").scrollTop;
    showTab("todo", false);
    $("views").scrollTop = scroll;
    openKit(clean(e.kit.slug), { tab: "applications", rowKey: key });
  }

  function onAppsKey(key) {
    if (key === "j") return moveRow(1);
    if (key === "k") return moveRow(-1);
    const cur = current();
    if (!cur) return;
    if ((key === "s" || key === "d") && !appsEntryOf(cur.row.dataset.key))
      return sayBrief(groupSaid(key)); // the "Closed — missed" fold (P9 QA)
    if (key === "s") return advanceApp(cur.row.dataset.key);
    if (key === "d") return appsNotDoing();
    // the details offer "x star", so x does there what a click on it does; the list has no x column
    const star = key === "x" && inDetail() && $("detail").querySelector('.act[data-act="star"]');
    if (star) return star.click();
    if (key === "f" || key === "l") {
      const e = appsEntryOf(cur.row.dataset.key);
      const a = rowLink(cur.row, cur.stop) || (e && e.url ? link(e.url).querySelector("a") : null);
      if (a) openInBackground(a);
      else say("This application has no form link.");
      return;
    }
    if (isLetter(key)) notHere(key); // P9: x, n, o and the rest say so
  }

  // What the panel adds on this page (DESIGN 57, from the kit's parts): after the listing's own
  // facts, links and stage, your kit and what the form asks.
  function appsDetail(e) {
    const m = el("div");
    if (e.kit) {
      const [on, all] = kitTicks(e.kit);
      const own = clean(e.kit.title); // its own title only when it is another name
      const p = el("p", "d-p");
      p.appendChild(dotted([own === e.title ? "" : own, all ? on + " of " + all + " ticked" : ""]));
      if (p.textContent) m.appendChild(p);
      // the kit's own due time, when the listing's facts above say another (or none)
      const stated = e.item && dueInstant(e.item);
      if (e.moved)
        m.appendChild(el("p", "d-p dim", "The date changed: your kit was written for " + fmtShort(e.moved)));
      else if (e.item && e.at && !(stated && stated.getTime() === e.at.getTime()))
        m.appendChild(el("p", "d-p dim", "Due " + FMT_DOW.format(e.at) + ", " + hmZone(e.at) + ", by your kit"));
      const open = el("button", "act key-act");
      open.type = "button";
      open.dataset.act = "open-kit";
      open.dataset.target = e.key;
      open.appendChild(el("span", "act-w", "open your kit"));
      const keys = el("p", "d-p d-keys");
      keys.appendChild(open);
      m.appendChild(keys);
    } else
      m.appendChild(
        el(
          "p",
          "d-p dim",
          todoKits.state === "static"
            ? "Kits show when the page is opened with atlr serve."
            : "No kit" + KITS_AT + " for this one.",
        ),
      );
    return [sec("Your kit", m), questionsBlock(e), el("p", "d-note no-drafts", NO_DRAFTS)];
  }

  // A kit with no listing: the same parts, from what the kit knows.
  function kitOnlyDetail(e, body) {
    body.append(el("h2", "d-title", e.title), subLine(["your kit", "no listing in atlr"]));
    const dl = facts();
    if (e.at) {
      const left = el("span");
      WHEN.paint(left, e, null, { panel: true });
      const unsure = e.unconfirmed ? el("span", "dim", "not confirmed") : null;
      fact(dl, "due", dotted([cellDate(e.at, false) + (e.exact ? ", " + hmZone(e.at) : ""), left, unsure]));
    } else fact(dl, "due", el("span", "dim", "no date"));
    body.appendChild(dl);
    const box = el("section", "d-sec d-acts");
    box.setAttribute("aria-label", "Links and actions");
    if (e.url) {
      const row = el("div", "d-p d-links");
      row.appendChild(el("div", "d-line")).appendChild(dLink(e.url, "Application form ↗"));
      box.appendChild(row);
    }
    const keys = el("p", "d-p d-keys");
    const b = keyAct("d", "not doing", store.nfm(e.id));
    b.dataset.act = "not-doing";
    b.dataset.target = e.id;
    keys.appendChild(b);
    box.appendChild(keys);
    const strip = facts("d-stage");
    const steps = trail([
      e.sent ? "submitted " + fmt(e.sent) : "",
      e.result ? "result " + fmt(e.result) : "",
    ]);
    fact(strip, "stage", stageRow(e.key, e.stage, entryCleared(e)), ...(steps ? [steps] : []));
    box.appendChild(strip);
    body.append(box, ...appsDetail(e));
  }

  // ---- To do: events this week -----------------------------------------------------------------
  //
  // One muted line above the list, only when there are events: the week's campus and club events
  // (no group below holds them). What is due in the next 7 days is the list's own groups (P12).
  const WEEK_DAYS = 7;
  const WEEK_EVENTS_SHOWN = 6;

  // Campus and club events in the next 7 days, soonest first: the "Events this week" line (they
  // are not to-dos, so the list below never shows them).
  function weekEvents() {
    return programs
      .filter((i) => isCampusEvent(i) && campusEventSoon(i, WEEK_DAYS))
      .sort(bySoonest);
  }

  // P12 (DESIGN.md 44): the strip's items line went. It named what the groups right below it
  // name (one course was on To do three times: the sidebar, the strip and its group), as v19 QA's
  // missed line had. What stays is the one thing no group holds: this week's events, a line
  // only when there are any (null otherwise).
  function weekStrip() {
    const events = weekEvents();
    if (!events.length) return null;
    const box = el("div", "td-week");
    const ev = el("p", "wk-line wk-events");
    ev.appendChild(el("span", "wk-label", "Events this week"));
    const ei = el("span", "wk-items");
    const shown = events.slice(0, WEEK_EVENTS_SHOWN);
    for (const e of shown) {
      const n = daysFrom(new Date(dateValue(e)));
      const item = el("span", "wk-item");
      item.appendChild(document.createTextNode(shortTitle(e)));
      item.appendChild(el("span", "dim", " " + (n === 0 ? "today" : n + "d")));
      ei.appendChild(item);
    }
    if (events.length > shown.length)
      ei.appendChild(el("span", "wk-item dim", "and " + (events.length - shown.length) + " more"));
    ev.appendChild(ei);
    box.appendChild(ev);
    return box;
  }

  // ---- v17: Due soon, under the sidebar's pages ------------------------------------------------
  //
  // What needs you this week, on every page, in the space the sidebar used to leave blank: the
  // To do list's next 7 days (tdGroups, the very groups the list reads), follow-ups
  // due (dueFollowUps, the Email list's own rule) and applications in progress due within the
  // week that To do does not already hold. One line each, soonest first; as many as fit the
  // height (never a scrollbar, never a cut row), then "+N more" to To do.
  const DUE_MAX = 12;

  // v20: one row per program in the sidebar, however it was listed twice: the same words in its
  // organization and title ("Northlight Impact: Kite Safety course" and "Northlight
  // Kite Safety course" by Northlight Impact), or the same page with the same distinctive words. A
  // shared page alone is not enough: a department's listing page names many programs. Never at
  // the cost of a real deadline (DESIGN.md 30-31): another deadline is another row, as are other
  // cycles ("Fall 2026", "Summer 2027") and two organizations. An item with no organization is
  // not a wildcard: the same title merges only with the same organization or the same page.
  const SIG_FILLER = new Set(["a", "an", "the", "of", "and", "for", "in", "at", "to", "on", "with", "program", "programme"]);
  const SIG_WHEN =
    /^(?:(?:19|20)\d\d|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|spring|summer|fall|autumn|winter)$/;
  function programSig(key, title) {
    const item = findItem(key);
    const words = (s) => Array.from(new Set(clean(s).toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)));
    const own = words(title);
    const org = item && !item.manual ? words(item.organisation || "") : [];
    const url = item ? programUrl(item).replace(/^https?:\/\/(?:www\.)?/i, "").replace(/[/#?]+$/, "") : "";
    const both = Array.from(new Set(own.concat(org)));
    return {
      key,
      title: title.toLowerCase(),
      org: org.slice().sort().join(" "),
      all: both.slice().sort().join(" "),
      // the words that tell programs apart: no years, months, seasons or filler
      core: both.filter((w) => !SIG_FILLER.has(w) && !SIG_WHEN.test(w)),
      when: own.filter((w) => SIG_WHEN.test(w)),
      day: item ? dateValue(item) : null,
      url: url.toLowerCase(),
    };
  }

  function sameProgram(a, b) {
    if (a.key === b.key) return true;
    if (a.day != null && b.day != null && a.day !== b.day) return false;
    // "Summer" and "Summer 2027" may be one cycle; "Fall 2026" and "Summer 2027" are two
    const within = (x, y) => x.when.every((w) => y.when.includes(w));
    if (!within(a, b) && !within(b, a)) return false;
    if (a.org && b.org && a.org !== b.org) return false;
    if (a.all === b.all) return true;
    const page = Boolean(a.url) && a.url === b.url;
    if (a.title === b.title && (a.org === b.org || page)) return true;
    if (!page) return false;
    // same page: the distinctive words must match (Jaccard >= 0.8), not merely half of them
    const shared = a.core.filter((w) => b.core.includes(w)).length;
    const union = a.core.length + b.core.length - shared;
    return union > 0 && shared >= 0.8 * union;
  }

  const listedIn = (sigs, sig) => sigs.some((s) => sameProgram(s, sig));
  // a listing's kit ("kit:<slug>") already a row: the listing is that row, whatever its title
  const kitListed = (sigs, kitId) => Boolean(kitId) && sigs.some((s) => s.key === kitId);

  // Your own items (To do's next 7 days: stars, kits, manual tasks) are each kept, never merged
  // with one another; an application or a closing program already among them is dropped.
  // A follow-up is about a person, a grant about money: neither stands in for the program of that name.
  const namesProgram = (d) => d.kind !== "follow" && !d.key.startsWith(GRANT);

  function dueSoon() {
    const now = new Date();
    const out = [];
    const sigs = [];
    const g = tdGroups();
    for (const e of g.today.concat(g.tomorrow, g.week))
      if (e.kind !== "follow") // below, in the sidebar's own words
        out.push({
          kind: "todo",
          key: e.key,
          title: e.kind === "grant" ? "Grant for " + e.name : e.title,
          step: e.step,
          ...entryDue(e, now),
        });
    for (const d of out) if (namesProgram(d)) sigs.push(programSig(d.key, d.title));
    for (const e of appsEntries()) {
      if (e.group !== "progress" || !e.at || e.at < now) continue;
      if (WHEN.dayCount(e.at, now).n > WEEK_DAYS) continue;
      // a listing whose kit is already here is the same thing (one row, not two)
      if (kitListed(sigs, e.kitId)) continue;
      const sig = programSig(e.key, e.title);
      if (listedIn(sigs, sig)) continue;
      sigs.push(sig);
      const step = e.kit ? kitStep(e.kit) : programStep(e.item);
      out.push({ kind: "app", key: e.key, title: e.title, step, at: e.at, exact: e.exact });
    }
    for (const i of dueFollowUps()) {
      const id = clean(i.id);
      out.push({ kind: "follow", key: id, title: "↩ " + clean(i.title), step: "follow up", at: endOfDay(today) });
    }
    return out.sort((a, b) => a.at - b.at || a.title.localeCompare(b.title));
  }

  // P7 (DESIGN.md 39): the one "for you first" order, by the fixed rule tier (never the page's
  // fit menu, so the sidebar is the same on every page). 0 yours (starred, a kit, an
  // application, a note), 1 core, 2 maybe or untiered, 3 off-topic. The sidebar's Closing this
  // week and the lead line's "next for you" (P6) both sort by it, so they name the same item.
  function forYouRank(item) {
    if (isTracked(item) || kitIdOf(item)) return 0;
    const tier = tierOfItem(item);
    return tier === "core" ? 1 : tier === "off-topic" ? 3 : 2;
  }

  // v18 QA: "Closing this week" under Due soon, in the room it would otherwise leave blank: the
  // programs closing within the week that you have not starred (starring makes them yours, so
  // they are already above), with the lead line's own rule (nextDeadlines: not talks, not
  // marked not doing, not passed, open to you). Never searched or fit-filtered: the sidebar is
  // the same on every page. They only take whole rows left over after Due soon.
  // P7 (DESIGN.md 39): core before maybe, each soonest first (forYouRank), so a core program
  // six days out is not pushed under a week of hackathons. DESIGN 57 (D191): that order only
  // chooses which rows fit; renderDue shows the chosen ones soonest first (`soon`). Off-topic
  // programs are not rows,
  // but they are counted in "+N more" (DESIGN.md 30: nothing dated hides), as `off`.
  function closingSoon(sigs) {
    const rank = new Map();
    const rankOf = (i) => {
      if (!rank.has(i)) rank.set(i, forYouRank(i));
      return rank.get(i);
    };
    const rows = programs
      .filter((i) => {
        const v = dateValue(i);
        if (v == null) return false;
        return (
          daysFrom(new Date(v)) >= 0 &&
          daysLeft(i) <= WEEK_DAYS && // Opportunities' own count (P12 QA r2)
          !isTalk(i) &&
          !isGrey(i) &&
          !isStarred(i) &&
          !isOverItem(i) &&
          !isIneligible(i) &&
          !kitListed(sigs, kitIdOf(i)) // its kit is already a to-do above
        );
      })
      // P12 QA r3: within each rank, in the order its count says (a "today" was under the "1d"
      // of its calendar day when the title came first, and the rows are cut to fit)
      .sort((a, b) => rankOf(a) - rankOf(b) || bySoonest(a, b))
      .filter((i) => {
        const sig = programSig(clean(i.id), shortTitle(i));
        if (listedIn(sigs, sig)) return false;
        sigs.push(sig);
        return true;
      })
      .map((i) => ({
        kind: "opp",
        key: clean(i.id),
        title: shortTitle(i),
        why: whyShort(i),
        at: new Date(dateValue(i)),
        soon: dueKey(i),
        item: i,
        unc: i.deadline_kind === "unconfirmed",
        off: rankOf(i) === 3 || Boolean(WORTH.part(i)), // DESIGN 64: under the line it is counted too
      }));
    return { rows: rows.filter((d) => !d.off), off: rows.filter((d) => d.off).length };
  }

  // D137: why a suggestion is one, in a few words: the area it matched and what the page says for
  // it ("AI safety · funded"), else the fit it was given. Never the date or an "unclear".
  function whyShort(item) {
    const said = clean(item.rec_why || "")
      .replace(/`/g, "")
      .split(" · ")
      .filter((p) => p && !WHY_DATE.test(p) && !/^(first-year: |closes\b|rolling$|your application$)/.test(p));
    // whole parts only: the line holds about 21 characters
    if (said.length > 1 && (said[0] + said[1]).length <= WHY_CHARS - 3) return said[0] + " · " + said[1];
    if (said.length) return said[0];
    const f = fitOf(item);
    if (f != null) return "fit " + f + " of 5";
    const area = clean(item.fit_why || "").split(": ")[0];
    return /^no interest/.test(area) || !area ? "outside your areas" : area;
  }
  const WHY_CHARS = 21;

  // D133: the one thing to do next: what closes within 3 days, before a mail to follow up on;
  // else the first of what is due this week; else the soonest open item that is yours or core
  // (nextForYou, the band's own rule); else null.
  function nextUp(due) {
    const at = new Date();
    const red = due.find((d) => d.kind !== "follow" && WHEN.dayCount(d.at, at).n <= WHEN.RED_DAYS);
    if (due.length) return red || due[0];
    const n = nextForYou();
    if (!n) return null;
    const i = n.item;
    const mine = isTracked(i) || kitIdOf(i);
    return {
      kind: mine ? "mine" : "opp",
      key: clean(i.id),
      title: n.name,
      at: new Date(dateValue(i)),
      item: i,
      unc: n.unc,
      step: mine ? programStep(i) : "",
      why: mine ? "" : whyShort(i),
    };
  }

  // "now" (a follow-up already due), else when.js: "6 hours left", "today", "1d" … "7d", red at 3
  // days or less, as everywhere (DESIGN 53; a program you have not starred too).
  // P7: an unconfirmed date is the tables' "~" hung in the row's left padding (`unc`, set on
  // the when by renderDue), never a "?" after it, so every title starts on one edge.
  // `long` is the row's name for a screen reader.
  function dueWhen(node, d) {
    if (d.kind === "follow") {
      node.textContent = "now";
      node.classList.add("urgent");
      return "follow up now";
    }
    const w = WHEN.paint(node, d.item ? itemDue(d.item) : d);
    if (d.unc) node.classList.add("unc");
    if (d.item) return "closes " + w.phrase + (d.unc ? ", unconfirmed" : "");
    return "due " + (w.left === "1d" ? "tomorrow" : w.phrase);
  }

  function renderDue() {
    const box = $("due-list");
    if (!box || !ui.tab) return;
    const all = dueSoon();
    const had = Array.from(box.querySelectorAll(".due-row, .due-more")).indexOf(
      document.activeElement,
    );
    // v19: rows are one or two lines (a long title wraps once before its ellipsis), so the fill
    // is measured: rows go in while the whole row fits, and a "+N more" row takes the last slot.
    box.replaceChildren();
    const limit = $("due").getBoundingClientRect().bottom + 0.5;
    const shown = $("due").offsetParent !== null;
    const fits = () => !shown || !box.lastElementChild || box.lastElementChild.getBoundingClientRect().bottom <= limit;
    const nodes = [];
    const push = (node) => {
      box.appendChild(node);
      if (fits()) return nodes.push(node), true;
      node.remove();
      return false;
    };
    const next = nextUp(all);
    // D133: the first row is the next thing to do, whatever page you are on, with its next step
    $("due-label").textContent = next ? "Next for you" : "Due soon";
    if (!next) push(el("p", "due-empty", "nothing due this week"));
    const row = (d) => {
      const when = el("span", "due-when");
      const long = dueWhen(when, d);
      const b = el("button", "due-row");
      b.type = "button";
      b.tabIndex = -1;
      b.setAttribute("role", "listitem");
      b.dataset.kind = d.kind;
      b.dataset.key = d.key;
      const why = d.why || (d === next ? d.step : "");
      b.setAttribute("aria-label", d.title + ", " + long + (why ? ", " + why : ""));
      const what = el("span", "due-what");
      what.appendChild(el("span", "due-title", d.title));
      if (why) what.appendChild(el("span", "due-why", why));
      b.append(when, what);
      return b;
    };
    const subLabel = (text) => {
      const label = el("p", "side-label due-sub", text);
      label.setAttribute("aria-hidden", "true");
      return label;
    };
    // P7: "+N more →", where it goes in its aria-label (the full "→ Opportunities" was wider
    // than the column); it ellipsises rather than clip if a column is ever narrower still
    const moreRow = (left, to, says) => {
      const more = el("button", "due-more");
      more.type = "button";
      more.tabIndex = -1;
      more.setAttribute("role", "listitem");
      more.setAttribute("aria-label", says(left));
      more.dataset.to = to;
      more.textContent = "+" + left + " more →";
      return more;
    };
    // add rows while they fit; when one does not, take rows back until "+N more" fits.
    // `hidden` counts what is never a row here (Closing this week's off-topic programs).
    const fill = (rows, to, says, hidden = 0) => {
      const start = nodes.length;
      let n = 0;
      while (n < rows.length && n < DUE_MAX && push(row(rows[n]))) n++;
      if (n === rows.length && !hidden) return n;
      for (;;) {
        if (push(moreRow(rows.length - n + hidden, to, says))) return n;
        if (nodes.length <= start) return 0;
        nodes.pop().remove();
        n--;
      }
    };
    if (next) push(row(next));
    const later = all.filter((d) => d !== next);
    let n = 0;
    if (later.length && push(subLabel("Due soon"))) {
      const before = nodes.length;
      n = fill(later, "todo", (k) => k + " more due soon, in To do");
      if (nodes.length === before) nodes.pop().remove();
    }
    // v18 QA: the whole rows left over hold "Closing this week" (a label, then rows; the last
    // row says how many more when they do not all fit), so the column is never left blank
    // while something is about to close.
    // what is about a person or a grant hides no closing row
    const sigs = all
      .concat(next && !all.length ? [next] : [])
      .filter(namesProgram)
      .map((d) => programSig(d.key, d.title));
    const close = n === later.length ? closingSoon(sigs) : { rows: [], off: 0 };
    if ((close.rows.length || close.off) && push(subLabel("Closing this week"))) {
      const before = nodes.length;
      const shownRows = fill(
        close.rows,
        "deadlines",
        (k) => k + " more closing this week, in Opportunities",
        close.off,
      );
      // a label with no row under it says nothing: take it back
      if (nodes.length === before) nodes.pop().remove();
      // D191: the core ones got the room; what is shown reads soonest first
      const drawn = nodes.slice(before, before + shownRows);
      const foot = drawn.length ? drawn[drawn.length - 1].nextSibling : null;
      const soon = new Map(close.rows.map((d) => [d.key, d.soon]));
      drawn
        .sort((a, b) => soon.get(a.dataset.key) - soon.get(b.dataset.key))
        .forEach((node) => box.insertBefore(node, foot));
    }
    if (had >= 0) {
      const stops = box.querySelectorAll(".due-row, .due-more");
      if (stops.length) stops[Math.min(had, stops.length - 1)].focus();
      else sideTab().focus();
    }
  }

  // Enter on a Due soon row: the item with its details. A kit opens on To do (a kit is its own
  // details there); an application on Applications with the panel; a starred program, your
  // own to-do or a follow-up at its row in Opportunities or People with the panel.
  function openDue(node) {
    if (node.classList.contains("due-more")) return showTab(node.dataset.to || "todo", true);
    const key = node.dataset.key;
    if (key.startsWith("kit:")) {
      ui.nav.todo.rowKey = key;
      showTab("todo", false);
      return openKit(key.slice(4));
    }
    if (key.startsWith(GRANT)) return toGrant(entryOf(key).program);
    if (node.dataset.kind === "app") {
      ui.nav.applications.rowKey = key;
      showTab("applications", true);
    } else jumpTo(key);
    openDetails();
  }

  // ---- a kit: sections you can copy into Google Docs --------------------------------------

  function runNodes(runs, parent) {
    for (const r of list(runs)) {
      if (!isObj(r)) continue;
      const text = clean(r.t);
      if (!text) continue;
      let node = document.createTextNode(text);
      const url = r.href ? safeUrl(r.href) : null;
      if (url && (url.protocol === "https:" || url.protocol === "http:")) {
        const a = el("a");
        a.href = url.href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.appendChild(node);
        node = a;
      }
      for (const [flag, tag] of [
        ["code", "code"],
        ["i", "i"],
        ["b", "b"],
      ]) {
        if (!r[flag]) continue;
        const w = el(tag);
        w.appendChild(node);
        node = w;
      }
      parent.appendChild(node);
    }
  }

  // Blocks to DOM: paragraphs, headings and properly nested lists (what pastes as real bullets).
  // ``numbered``: each list item says which block it is (the kit view only, never what is copied).
  function blocksNode(blocks, headTag, numbered) {
    const root = el("div");
    let stack = [];
    let lastLi = null;
    for (const [n, b] of list(blocks).entries()) {
      if (!isObj(b)) continue;
      if (b.kind !== "li") {
        stack = [];
        lastLi = null;
        const node = el(
          b.kind === "h" ? headTag : b.kind === "pre" ? "pre" : "p",
        );
        runNodes(b.runs, node);
        root.appendChild(node);
        continue;
      }
      const level = Math.max(0, Math.min(3, Number(b.level) || 0));
      const tag = b.ordered ? "ol" : "ul";
      while (stack.length && stack[stack.length - 1].level > level) stack.pop();
      const top = stack[stack.length - 1];
      if (top && top.level === level && top.tag !== tag) stack.pop();
      if (!stack.length || stack[stack.length - 1].level < level) {
        const ul = el(tag);
        (stack.length && lastLi ? lastLi : root).appendChild(ul);
        stack.push({ level, tag, node: ul });
      }
      const li = el("li");
      if (numbered) li.dataset.block = String(n);
      if (typeof b.checked === "boolean")
        li.appendChild(document.createTextNode(b.checked ? "☑ " : "☐ "));
      runNodes(b.runs, li);
      stack[stack.length - 1].node.appendChild(li);
      lastLi = li;
    }
    return root;
  }

  function blocksText(blocks) {
    const lines = [];
    const count = [0, 0, 0, 0];
    for (const b of list(blocks)) {
      if (!isObj(b)) continue;
      const text = list(b.runs)
        .map((r) => (isObj(r) ? clean(r.t) : ""))
        .join("");
      if (b.kind !== "li") {
        count.fill(0);
        lines.push(b.kind === "pre" ? "    " + text : text);
        continue;
      }
      const level = Math.max(0, Math.min(3, Number(b.level) || 0));
      count.fill(0, level + 1);
      const mark = b.ordered ? ++count[level] + ". " : "- ";
      const box =
        typeof b.checked === "boolean" ? (b.checked ? "[x] " : "[ ] ") : "";
      lines.push("  ".repeat(level) + mark + box + text);
    }
    return lines.join("\n");
  }

  function kitBySlug(slug) {
    return todoKits.list.find((k) => clean(k.slug) === slug) || null;
  }

  // A kit's sections as they are shown, ticked and copied. A section that only guesses at the
  // questions ("typical questions, unverified") gives way to the real ones once atlr has read them
  // (D139, D143), and so does the kit's line that still asks you for them.
  const ASKS_FOR_THEM = /\b(?:real|actual) (?:form |application )?questions\b/i;
  function kitSections(kit) {
    const all = list(kit.sections).filter(isObj);
    const read = all.some(TODO.guessed) ? readQuestions(kitListingOf(kit)) : [];
    if (!read.length) return all;
    const waits = (b) => isObj(b) && typeof b.checked === "boolean" && ASKS_FOR_THEM.test(blocksText([b]));
    return all.map((s) =>
      Object.assign({}, s, {
        blocks: TODO.guessed(s) ? TODO.askedBlocks(read) : list(s.blocks).filter((b) => !waits(b)),
      }),
    );
  }

  function kitEntry(kit) {
    return kitEntries().find((e) => e.key === "kit:" + clean(kit.slug));
  }

  function kitView(kit) {
    loadApply();
    const e = kitEntry(kit);
    const w = whenInfo(e);
    const wrap = el("div", "kit-view");
    const head = el("header", "kit-head");
    const from = td.from && td.from.tab !== "todo" ? PAGE_NAMES[td.from.tab] : "To do";
    const back = el("button", "td-back", "← " + from + " (Esc)");
    back.type = "button";
    back.tabIndex = -1;
    back.dataset.act = "td-back";
    const top = el("div", "kit-top");
    top.append(
      tdCheck(e),
      el("h2", "kit-title" + (e.done ? " is-done" : ""), e.title),
    );
    const meta = el("p", "kit-meta");
    const when = el("span", "td-date", w.date);
    if (w.time) when.appendChild(el("span", "td-time", w.time));
    const left = el("span", "td-left lv-" + w.level);
    left.appendChild(el("span", "td-count", w.left));
    if (w.live) {
      const hours = el("span");
      WHEN.paint(hours, w.live);
      left.lastChild.append(" · ", hours);
    }
    if (w.aim) left.appendChild(el("span", "td-aim", w.aim));
    meta.append(when, left);
    if (e.moved)
      meta.appendChild(el("span", "kit-duenote", "the date changed: your kit was written for " + fmtShort(e.moved)));
    else if (e.dueNote) meta.appendChild(el("span", "dim kit-duenote", e.dueNote));
    if (e.note) {
      const note = el("button", "kit-note", "Deadline: " + e.note);
      note.type = "button";
      note.tabIndex = -1;
      note.dataset.act = "td-note";
      note.setAttribute("aria-expanded", "false");
      meta.appendChild(note);
    }
    head.append(back, top, meta);
    const rule = aiRuleNode(kitListingOf(kit));
    if (rule) head.appendChild(rule);
    wrap.appendChild(head);
    const secs = el("div", "kit-secs");
    const asked = TODO.questions({ sections: kitSections(kit) });
    const over = overlapsOf(appsEntries().find((a) => a.kit === kit), asked);
    kitSections(kit).forEach((s, n) => {
      const sec = el("section", "kit-sec");
      sec.dataset.row = "1";
      sec.dataset.key = "s" + n;
      sec.tabIndex = -1;
      sec.setAttribute("aria-label", clean(s.title));
      const h = el("div", "kit-sh");
      h.appendChild(el("h3", null, clean(s.title)));
      const b = el("button", "kit-copy", "copy");
      b.type = "button";
      b.tabIndex = -1;
      b.dataset.act = "td-copy";
      b.dataset.n = String(n);
      h.appendChild(b);
      const body = blocksNode(s.blocks, "h4", true);
      body.className = "kit-body";
      // DESIGN 57 (D139): each question is a stop of its own with its own copy
      for (const q of asked.filter((x) => x.sec === n)) {
        const also = overlapNode(over.find((o) => o.text === q.text));
        const li = q.block < 0 ? null : body.querySelector('li[data-block="' + q.block + '"]');
        if (!li) {
          if (also) body.appendChild(also); // the section's own title is the question
          continue;
        }
        li.classList.add("kit-ask");
        li.dataset.row = "1";
        li.dataset.key = "s" + n + "q" + q.block;
        li.tabIndex = -1;
        if (also) li.appendChild(also);
        li.appendChild(copyQuestionButton(q));
      }
      sec.append(h, body);
      secs.appendChild(sec);
    });
    if (!secs.children.length)
      secs.appendChild(el("p", "td-empty dim", "This kit has no sections."));
    wrap.appendChild(secs);
    return wrap;
  }

  // ---- copying: rich text for Google Docs, plain text as the fallback -------------------------
  //
  // The copy event is given clean semantic HTML (h2, ul, b, a) built from the blocks, not a copy of
  // the page's styled nodes: Chrome copies computed colours, and a dark-theme page would paste pale
  // text onto a white Doc. A selection of the visible section is still made so the browser fires
  // the event; the handler then replaces what it would have copied.

  let pendingRich = null;

  // The copy itself, inside the key press or click that asked for it: true when it was made.
  function putRich(node, html, text) {
    pendingRich = { html, text };
    let ok = false;
    const sel = window.getSelection();
    try {
      const r = document.createRange();
      r.selectNodeContents(node);
      sel.removeAllRanges();
      sel.addRange(r);
      ok = document.execCommand("copy");
    } catch (err) {
      ok = false;
    }
    sel.removeAllRanges();
    pendingRich = null;
    return ok;
  }

  function copyRich(node, html, text, label, okText) {
    if (putRich(node, html, text)) return toast(okText || "Copied " + label + " · paste into Google Docs");
    writeClipboard(text).then(
      () => toast("Copied " + label + " as plain text"),
      () => say("Could not copy (the browser refused).", true),
    );
  }

  document.addEventListener(
    "copy",
    (e) => {
      if (!pendingRich || !e.clipboardData) return;
      e.clipboardData.setData("text/html", pendingRich.html);
      e.clipboardData.setData("text/plain", pendingRich.text);
      e.preventDefault();
    },
    true,
  );

  let toastTimer = 0;

  function toast(text) {
    let t = $("td-toast");
    if (!t) {
      t = el("div", "td-toast");
      t.id = "td-toast";
      t.setAttribute("role", "status");
      document.body.appendChild(t);
    }
    t.textContent = clean(text);
    t.classList.add("on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove("on"), 2200);
  }

  // Takes a toast back when what it promised will not happen (a later toast stays).
  function untoast(text) {
    const t = $("td-toast");
    if (t && t.textContent === clean(text)) t.classList.remove("on");
  }

  // The element's children as markup, built by the serializer (the page never uses HTML-string APIs).
  function serialize(parent) {
    const x = new XMLSerializer();
    return Array.from(parent.childNodes)
      .map((n) =>
        x
          .serializeToString(n)
          .replace(
            /^(<[a-z0-9]+) xmlns="http:\/\/www\.w3\.org\/1999\/xhtml"/,
            "$1",
          ),
      )
      .join("");
  }

  // ---- questions: copied one by one, and where two applications ask nearly the same ------------

  function copyQuestionButton(q) {
    const b = el("button", "kit-copy ask-copy", "copy");
    b.type = "button";
    b.tabIndex = -1;
    b.dataset.act = "copy-question";
    b.setAttribute("aria-label", "Copy this question for Google Docs");
    b.askedFor = q;
    return b;
  }

  function copyQuestion(q, node) {
    if (!q) return;
    const doc = TODO.questionDoc(q);
    copyRich(node, serialize(doc.node), doc.text, "the question");
  }

  // The questions atlr read from a program's own form or pages: what its copy for Docs has.
  function readQuestions(item) {
    const a = item ? applyOf(item) : null;
    return list(a && a.prompts)
      .filter((p) => isObj(p) && clean(p.text).trim())
      .map((p) => ({
        text: clean(p.question || p.text).trim(),
        limit: /\d/.test(clean(p.limit || "")) ? clean(p.limit) : "",
        past: list(p.pieces).filter((x) => isObj(x) && clean(x.title)),
      }));
  }

  // What an application asks: the form's own questions wherever atlr has read them (D139, D143), so
  // the panel, the kit and the copy for Docs say the same; else its kit's, which are never a guess.
  function questionsOf(e) {
    const read = readQuestions(e.item);
    return read.length || !e.kit ? read : TODO.questions(e.kit);
  }

  // D157: the pieces you wrote before that come near a question, titles and links only: atlr never
  // drafts an answer. The site is not named after each: they are all your own documents.
  function pastNode(past) {
    if (!past || !past.length) return null;
    const row = el("span", "d-past", "you wrote before: ");
    past.forEach((x, n) => {
      if (n) row.append(" · ");
      const node = safeUrl(x.url) ? dLink(x.url, clean(x.title)) : null;
      if (node) for (const d of node.querySelectorAll(".domain")) d.remove();
      row.append(node || clean(x.title));
    });
    return row;
  }

  // D141: the questions of this application that another one due in the next weeks asks too,
  // worked out from the questions themselves (todo.js). atlr points at them; you write. `shown`: the
  // application's own questions as its kit words them.
  const OVERLAP_DAYS = 45; // Opportunities' "next few weeks"
  function overlapsOf(entry, shown) {
    if (!entry) return [];
    const at = new Date();
    const apps = appsEntries()
      .filter(
        (e) =>
          e.key === entry.key ||
          (e.group === "progress" && e.at && e.at > at && WHEN.dayCount(e.at, at).n <= OVERLAP_DAYS),
      )
      .map((e) => ({ key: e.key, name: e.title, questions: (e.key === entry.key && shown) || questionsOf(e) }));
    return TODO.overlaps(entry.key, apps);
  }

  // "Harbor Research Summer asks this too (your background): “…”", a line for each other application
  function overlapNode(o) {
    if (!o) return null;
    const box = el("div", "kit-over");
    for (const x of o.others) {
      const p = el("p");
      // a kit's line often has the form's own quotation marks: no second pair round them
      const said = firstWords(x.text, 160);
      p.append(x.name + " asks this too (" + o.theme + "): ", el("span", "quote", /["“”]/.test(said) ? said : "“" + said + "”"));
      box.appendChild(p);
    }
    return box;
  }
  const firstWords = (t, n) => (t.length <= n ? t : t.slice(0, n).replace(/\s+\S*$/, "") + "…");

  // What the program says about answers written with AI, in its own words, beside its questions and in
  // the copy for Docs. A reader's paraphrase is not set as a quotation.
  const aiRule = (item) => {
    const a = item ? applyOf(item) : null;
    return a && isObj(a.ai_rule) && clean(a.ai_rule.text) ? a.ai_rule : null;
  };
  const aiRuleWords = (r) => (r.paraphrase ? clean(r.text) + " (in atlr's words)" : "“" + clean(r.text) + "”");
  function aiRuleNode(item) {
    const r = aiRule(item);
    if (!r) return null;
    const p = el("p", "d-p d-ai-rule");
    p.append(el("span", "dim", "On AI: "), el("span", "d-prose", aiRuleWords(r)));
    if (r.url) p.append(" ", dLink(r.url, "source"));
    return p;
  }

  // What a program's panel lists, word for word: the questions to write, each with its copy, then
  // how many plain form fields there are besides. ``quiet``: a program that is not one of your
  // applications says nothing while its questions are not known.
  function questionsBlock(e, quiet) {
    loadApply();
    const all = questionsOf(e);
    const rule = aiRuleNode(e.item);
    if (!all.length && quiet) return rule ? sec("Questions", rule) : null;
    if (!all.length) {
      const waiting = ANSWERS && e.item && !e.kit && applyData.state === "loading";
      const none = el("p", "d-p dim", waiting ? "Reading the questions…" : "Not known: the form may show them only once you open it.");
      const both = el("div");
      if (rule) both.append(rule, none);
      return sec("Questions", rule ? both : none);
    }
    const over = overlapsOf(e);
    const write = all.filter((q) => !TODO.formOnly(q.text));
    const ul = el("ul", "d-list d-asks");
    for (const q of write) {
      const li = el("li");
      li.append(el("span", null, q.text));
      if (q.limit && !q.text.includes(q.limit)) li.appendChild(el("span", "dim", " (" + q.limit + ")"));
      const past = pastNode(q.past);
      if (past) li.appendChild(past);
      const also = overlapNode(over.find((o) => o.text === q.text));
      if (also) li.appendChild(also);
      li.appendChild(copyQuestionButton(q));
      ul.appendChild(li);
    }
    const box = el("div");
    if (rule) box.appendChild(rule);
    if (write.length) box.appendChild(ul);
    const rest = all.length - write.length;
    if (rest)
      box.appendChild(
        el("p", "d-note", (write.length ? "and " : "") + plural(rest, "form field", "form fields") + " (name, email and the like)"),
      );
    return sec("Questions", box);
  }

  // c in a kit: the question or the section the cursor is on.
  function copyHere() {
    const row = todoRows()[td.sec];
    const m = row && /^s(\d+)(?:q(\d+))?$/.exec(row.dataset.key);
    if (!m) return;
    if (m[2] == null) return copySection(Number(m[1]));
    copyQuestion(row.querySelector(".ask-copy").askedFor, row);
  }

  function copySection(n) {
    const kit = td.open && kitBySlug(td.open);
    const s = kit && kitSections(kit)[n];
    const node = panel("todo").querySelector(
      '.kit-sec[data-key="s' + n + '"] .kit-body',
    );
    if (!s || !node) return;
    const html = el("div");
    html.append(el("h2", null, clean(s.title)), blocksNode(s.blocks, "h3"));
    copyRich(
      node,
      serialize(html),
      clean(s.title) + "\n" + blocksText(s.blocks),
      "“" + clean(s.title) + "”",
    );
  }

  function copyKit(kit, node) {
    if (!kit || !node) return;
    const html = el("div");
    const plain = [clean(kit.title)];
    html.appendChild(el("h1", null, clean(kit.title)));
    for (const s of kitSections(kit)) {
      html.append(el("h2", null, clean(s.title)), blocksNode(s.blocks, "h3"));
      plain.push("", clean(s.title), blocksText(s.blocks));
    }
    copyRich(node, serialize(html), plain.join("\n"), "the whole kit");
  }

  // ---- P17, DESIGN 61: copy an application into Google Docs -----------------------------------
  //
  // One program is a document to write in (docsDoc): Enter or a click on its "copy" cell, C on
  // its row or the panel's button. C again within 4 s copies one table of every program row
  // shown now (docsList). What the application asks for (materials, prompts, your past pieces as
  // linked titles) comes from GET /api/apply (served mode only; preloaded at idle so the copy
  // runs inside the key press; copyLate waits for it). The table carries only borders and padding
  // inline: no colour, background, font or class, so a dark page never pastes pale text.

  const API_APPLY = "/api/apply";
  const DOCS_AGAIN_MS = 4000;
  const DOCS_LIST_CAP = 300;
  const DOCS_TABLE_STYLE = "border-collapse:collapse";
  const DOCS_CELL_STYLE = "border:1px solid #999; padding:4pt; vertical-align:top";
  // state: idle, loading, ok, none (this Mac has no application details: 404), error (asked again
  // at the next copy); wait: settles when the answer is in
  const applyData = { state: "idle", map: Object.create(null), wait: Promise.resolve() };
  const docsAgain = { at: 0, tab: "" };

  function loadApply() {
    if (!ANSWERS || !["idle", "error"].includes(applyData.state)) return applyData.wait;
    applyData.state = "loading";
    applyData.wait = getJson(API_APPLY).then(
      (d) => {
        const m = isObj(d) && isObj(d.apply) ? d.apply : {};
        for (const k of Object.keys(m)) if (isObj(m[k]) && !BAD_KEYS.includes(k)) applyData.map[k] = m[k];
        applyData.state = "ok";
        applyArrived();
        refillDocs();
      },
      (err) => {
        applyData.state = err.message === "HTTP 404" ? "none" : "error";
        refillDocs();
      },
    );
    return applyData.wait;
  }

  // The questions came in: the panel and the kit on screen say what they share.
  function applyArrived() {
    if (ui.panel) renderDetail(); // the questions of the program on show arrive with it
    // a kit that only guessed at them has them now, and one thing less to tick
    const guess = todoKits.list.some((k) => list(k.sections).some(TODO.guessed));
    if (ui.tab === "todo" && (td.open || guess)) renderTodo(false);
    if (ui.tab === "applications" && guess) renderApps(false);
    if (guess) renderDue();
  }

  function applyOf(item) {
    const id = clean(item.id);
    return own(applyData.map, id) ? applyData.map[id] : null;
  }

  // "Jan 11, 2027, 5:59 AM CT (Jan 10, 11:59 PM AoE)": your zone first, then Anywhere on Earth
  const FMT_DOCS_LOCAL = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "shortGeneric",
  });
  const FMT_DOCS_AOE = new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "Etc/GMT+12",
  });
  function docsDeadline(item) {
    const info = dateInfo(item);
    if (item.deadline_kind === "placeholder" || !info.date) return "Not announced";
    const at = dueInstant(item);
    const unc = item.deadline_kind === "unconfirmed";
    const tidy = (t) => t.replace(/\u202f/g, " ");
    const day = at ? tidy(FMT_DOCS_LOCAL.format(at)) + " (" + tidy(FMT_DOCS_AOE.format(at)) + " AoE)" : fmt(info.date);
    const happens = item.date_role === "happens" ? "happens " : "";
    return (unc ? "~" : "") + happens + day + (unc ? " (not confirmed)" : at ? "" : " (no time stated)");
  }

  // Combined QA (DESIGN 50): the copy leads with the list's own reading (the open column and
  // the panel: "~4 likely", "unclear" for the list's "–", "1 no"), so the table you paste says
  // what the page said. It disagreed on about 100 of 300 rows: the copy read the application
  // page's reading or the listing's word instead. Another source that disagrees follows, named.
  function docsFirstYears(item, a) {
    const o = openOf(item);
    if (!o) return docsFirstYearsRead(item, a);
    const lead =
      o.score === 3
        ? "unclear"
        : (o.low ? "~" : "") + o.score + " " + o.word + (o.low ? " (low confidence)" : "");
    const band = (w) => {
      const v = clean(w).toLowerCase();
      return v === "yes" ? "open" : v === "no" ? "closed" : v ? "unclear" : "";
    };
    const mine = o.score >= 4 ? "open" : o.score <= 2 ? "closed" : "unclear";
    const others = [];
    if (a && band(a.first_year_ok) && band(a.first_year_ok) !== mine)
      others.push("the application page: " + clean(a.first_year_ok));
    const listed = a ? clean(a.first_year_listed || "") : clean(item.first_year || "");
    if (band(listed) && band(listed) !== mine && listed !== "unclear")
      others.push("the listing: " + listed);
    return [lead].concat(others).join(" · ");
  }

  function docsFirstYearsRead(item, a) {
    if (a && a.first_year_listed)
      return clean(a.first_year_ok) + " (the application page) · " + clean(a.first_year_listed) + " (the listing)";
    if (a) return clean(a.first_year_ok || "unclear");
    return ["yes", "no", "unclear"].includes(item.first_year) ? item.first_year : "unclear";
  }

  function docsReach(item) {
    const r = reachOf(item);
    if (!r) return "";
    const place = clean(r.place || "");
    const lw = lengthWord(item);
    return (
      clean(r.word) +
      (place && place !== clean(r.mode || "") ? " · " + place : "") +
      (lw && lw !== "–" ? ". Length: " + lw : "")
    );
  }

  function docsLink(url, text) {
    const u = safeUrl(url);
    if (!u || !/^https?:$/.test(u.protocol)) return document.createTextNode(text);
    const a = el("a", null, text);
    a.setAttribute("href", u.href);
    return a;
  }

  function docsCell(tag, content) {
    const c = el(tag);
    c.setAttribute("style", DOCS_CELL_STYLE);
    for (const n of [].concat(content)) c.append(typeof n === "string" ? document.createTextNode(n) : n);
    return c;
  }

  function docsTable() {
    const t = el("table");
    t.setAttribute("style", DOCS_TABLE_STYLE);
    return t;
  }

  const oneLine = (v) => clean(String(v == null ? "" : v)).replace(/[\t\r\n]+/g, " ");

  // A question's limit in a few words, from the reading's free text: "Maximum 2,500 characters
  // (approx. 410 words)" is "2,500 characters", "<510 words, as a file" is "under 510 words", "part
  // of the 5-6 page fake plan" is "5–6 pages in all". "" when none is stated. Only numbers the text
  // gives, and never the note itself: words it does not know read as no limit. A number is read
  // whole or not at all: "1.5" is no 5, and "0,5", "1 1/2", "10 000", "twenty-five" and the 11 of
  // "8.5 x 11" are none.
  const LIMIT_WORDS = { a: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10 };
  const LIMIT_TENS = "(?:twen|thir|for|fif|six|seven|eigh|nine)ty|hundred|thousand";
  const LIMIT_START =
    "(?<![\\w.,/-]|\\b\\d{1,3} (?=\\d{3}\\b)|\\b(?:8\\.5|11) ?(?:x|×|by) ?|\\b(?:" + LIMIT_TENS + ")(?: and)? )";
  const LIMIT_NUM =
    "(?:(?:\\d{1,3}(?:,\\d{3})+|\\d+(?:\\.\\d{1,2})?)(?!\\d|[.,/]\\d)|(?:one|two|three|four|five|six|seven|eight|nine|ten)\\b)";
  const LIMIT_RE = new RegExp(
    "(\\bhalf an?|" + LIMIT_START + LIMIT_NUM + ")(?:\\s*(?:-|–|\\bto\\b|\\bor\\b)\\s*(" + LIMIT_NUM + "))?[\\s-]*" +
      "(?:(?:A\\d|(?:US )?letter)(?:[- ]sized?)?\\s+)?" +
      "(?:(?:single|double)[- ]spaced\\s+)?" +
      "(word|char(?:acter)?|page|sentence|paragraph|line|bullet|minute|second)s?\\b",
    "gi",
  );
  const LIMIT_NONE =
    /\b(?:none|unknown)\b|\bnot (?:\w+ ){0,2}?(?:stated|published|shown|given|specified|visible|listed)\b|\bno (?!more\b|longer\b|less\b|fewer\b)(?:[\w/-]+ ){0,2}(?:limit|requirement)/i;
  const LIMIT_CAP = /\b(?:up to|max(?:imum)?|no more than|not to exceed)\b/i;

  function limitParts(text) {
    const out = [];
    for (const clause of text.split(";")) {
      if (LIMIT_NONE.test(clause)) break;
      const found = Array.from(clause.matchAll(LIMIT_RE));
      found.forEach((m, n) => {
        const prev = found[n - 1];
        const before = clause.slice(prev ? prev.index + prev[0].length : 0, m.index);
        const after = clause.slice(m.index + m[0].length, found[n + 1] ? found[n + 1].index : undefined);
        if (/^\s*of references/i.test(after)) return;
        const num = (w) => (w ? LIMIT_WORDS[w.toLowerCase()] || Number(w.replace(/,/g, "")) || 0 : 0);
        const half = /^half/i.test(m[1]);
        const per = /\b(each|per \w+(?: \w+)?)\b/i.exec(after);
        const least = /(?:at least|no (?:less|fewer) than|min(?:imum)?\.?(?: of)?)\s*$/i.test(before) || /^\s*(?:min(?:imum)?\b|or more\b)/i.test(after);
        out.push({
          half,
          lo: half ? 0 : num(m[1]),
          hi: num(m[2]),
          unit: m[3].toLowerCase().replace(/^char$/, "character"),
          lead: least
            ? "at least "
            : /(?:<|\b(?:under|less than|fewer than))\s*$/i.test(before)
              ? "under "
              : /(?:~|\b(?:about|around|approx\.?|approximately))\s*$/i.test(before)
                ? "about "
                : "",
          // the limit covers several answers, or the whole document this one is a part of
          all:
            /\b(?:shared|part of|within|together|whole|answered in)\b/i.test(before) ||
            /\b(?:total|in all|whole|covering all)\b/i.test(after),
          per: per ? per[1] : "",
          or: /\bor\b/i.test(before),
          cap: LIMIT_CAP.test(before) || /^\s*max/i.test(after),
        });
      });
    }
    return out;
  }

  function docsLimit(raw) {
    const t = docsWords(raw)
      .replace(/\ba (word|sentence|paragraph|line|page) or two\b/gi, "1-2 $1s")
      // "500 (words)" and "five hundred (500) words"
      .replace(/(\d) ?\((words?|char(?:acter)?s?|pages?)\)/gi, "$1 $2")
      .replace(/\b(?:[a-z]+[ -]){1,5}\((\d[\d,]*)\)(?= (?:word|char|page))/gi, (all, n) =>
        new RegExp("\\b(?:" + LIMIT_TENS + ")\\b", "i").test(all) ? n : all,
      );
    // "1100 (likely characters)": the number is stated, its unit is a guess, and says so
    const likely = /^(\d[\d,]*) \([^)]*\blikely (words|characters)\b/i.exec(t);
    if (likely) return fmtN(Number(likely[1].replace(/,/g, ""))) + ", likely " + likely[2].toLowerCase();
    const inside = [];
    const plain = t.replace(/\(([^)]*)\)/g, (all, x) => {
      inside.push(x);
      return /\b(?:whole|total)\b/i.test(x) && !/\d/.test(x) ? " " + x + " " : " ";
    });
    let parts = limitParts(plain);
    const none = plain.split(";").some((c) => LIMIT_NONE.test(c));
    if (!parts.length && none) return "";
    if (!parts.length) parts = limitParts(inside.join(";"));
    if (!parts.length) {
      const said = /\b(few|short|brief) (words|sentences|paragraphs?|lines)\b/i.exec(t);
      return said ? (/few/i.test(said[1]) ? "a " : "") + said[0].toLowerCase() : "";
    }
    const [a] = parts;
    // "3 pages, or up to 4 pages if …" is 3–4 pages
    const more = parts.find((p) => p !== a && p.unit === a.unit && p.or && !a.hi && p.lo > a.lo);
    if (more) a.hi = more.hi || more.lo;
    const b = parts.find((p) => p.unit !== a.unit);
    const words = (p) =>
      p.lead +
      (p.half ? "half a" : fmtN(p.lo) + (p.hi ? "–" + fmtN(p.hi) : "")) +
      " " +
      p.unit +
      (p.half || (p.lo === 1 && !p.hi) ? "" : "s") +
      (p.all ? " in all" : "") +
      (p.per ? (p.all ? ", " : " ") + p.per : "");
    const spaced = a.unit === "page" ? /\b(double|1\.5)[- ]spaced/i.exec(t) : null;
    return (
      words(a) +
      (b ? ", " + (b.cap && !b.lead ? "up to " : "") + words(b) : "") +
      (spaced ? ", " + spaced[1].toLowerCase() + "-spaced" : "")
    );
  }

  // Text on one line: a line break becomes a space (clean alone would join the two words)
  const docsWords = (v) => clean(String(v == null ? "" : v).replace(/\s+/g, " ")).trim();

  function docsQuestions(a) {
    return (a ? list(a.prompts) : []).filter((p) => isObj(p) && docsWords(p.text));
  }

  // One program as a document to write in (todo.js, docPage). Bold is the name, the questions and
  // "Past pieces".
  const DOC_UNKNOWN = "Questions: not visible without opening the form";

  function docsDoc(item) {
    const a = applyOf(item);
    const doc = TODO.docPage((to) => docsLink(to, ""));
    const { line, room } = doc;
    line([docsWords(displayTitle(item)), "bold"]);
    line(["Deadline: " + docsDeadline(item)]);
    const form = docsWords((a && a.url) || item.apply_url || "");
    const url = form || docsWords(programUrl(item));
    if (url) line([form ? "Application link: " : "Program page: "], [url, "link", url]);
    // "not listed on page" is not known; "Not mandatory" and "not required" are answers
    const known = (v) =>
      docsWords(v) &&
      !/^(?:unknown\b|unclear\b|none (?:listed|mentioned|stated)\b|not (?:\w+ ){0,2}?(?:stated|listed|mentioned|verified|shown|given|specified|published|visible|known|found|announced|posted|clear)\b)/i.test(
        docsWords(v),
      );
    const mats = a ? list(a.materials).filter(known).map(docsWords) : [];
    if (mats.length) line(["Materials: " + mats.join("; ")]);
    if (a && known(a.recommenders)) line(["Letters: " + docsWords(a.recommenders)]);
    const rule = aiRule(item);
    if (rule) line(["On AI: " + aiRuleWords(rule)]);
    const qs = docsQuestions(a);
    const past = [];
    qs.forEach((q, n) => {
      // the reader's own note ("[Paraphrase from the program page]") is out of question and is said
      // after it instead (apply_details.as_asked decides both)
      doc.ask(docsWords(q.question) || docsWords(q.text), docsLimit(q.limit), q.paraphrase ? " (not the form's exact words)" : "");
      const pieces = list(q.pieces).filter((pc) => isObj(pc) && docsWords(pc.title)).slice(0, 3);
      if (!pieces.length) return;
      const runs = [["Question " + (n + 1) + ": "]];
      pieces.forEach((pc, k) => {
        if (k) runs.push(["; "]);
        const title = docsWords(pc.title);
        runs.push(pc.url ? [title, "link", pc.url] : [title]);
        if (pc.uncertain) runs.push([" (authorship uncertain)"]);
      });
      past.push(runs);
    });
    if (!qs.length) {
      line([DOC_UNKNOWN]);
      room();
    }
    if (past.length) {
      line(["Past pieces", "bold"]);
      for (const runs of past) line(...runs);
    }
    return { html: serialize(doc.node), text: doc.text(), n: qs.length };
  }

  const DOCS_HEAD = ["Opportunity", "Kind", "Deadline", "First-years", "Materials", "Prompts", "Getting there"];
  function docsPrompts(a) {
    const ps = a ? list(a.prompts).filter(isObj) : [];
    if (!ps.length) return a ? "none" : "";
    const limits = Array.from(new Set(ps.map((p) => clean(p.limit || "")).filter(Boolean)));
    return ps.length + (limits.length === 1 ? " · " + limits[0] + (ps.length > 1 ? " each" : "") : limits.length ? " · " + limits.join("; ") : "");
  }

  function docsList(items) {
    const t = docsTable();
    const head = el("tr");
    for (const h of DOCS_HEAD) head.appendChild(docsCell("th", [h]));
    t.appendChild(head);
    const plain = [DOCS_HEAD.join("\t")];
    for (const item of items) {
      const a = applyOf(item);
      const url = (a && a.url) || item.apply_url || programUrl(item);
      const title = displayTitle(item);
      const mats = a ? list(a.materials).map(clean).filter(Boolean).join("; ") : "";
      const cells = [
        [docsLink(url, title), title],
        [kindText(item)],
        [docsDeadline(item)],
        [docsFirstYears(item, a)],
        [mats || (a ? "none listed" : "not read yet")],
        [docsPrompts(a) || "not read yet"],
        // "–": the page doesn't say (no reading), as on the page
        [docsReach(item) || "–"],
      ];
      const tr = el("tr");
      for (const c of cells) tr.appendChild(docsCell("td", [c[0]]));
      t.appendChild(tr);
      plain.push(cells.map((c) => oneLine(typeof c[0] === "string" ? c[0] : c[1])).join("\t"));
    }
    const box = el("div");
    box.appendChild(t);
    return { html: serialize(box), text: plain.join("\n") };
  }

  // The program rows on screen now, in the page's order (folded rows are not rendered).
  function shownPrograms() {
    const p = panel(ui.tab);
    const seen = new Set();
    const out = [];
    for (const tr of p ? p.querySelectorAll("tr[data-nav]") : []) {
      const item = findItem(rowItemId(tr));
      if (!item || item.manual || isFacultyItem(item) || seen.has(item.id)) continue;
      seen.add(item.id);
      out.push(item);
    }
    return out;
  }

  // The "copy" cell: "copy 4 q" (its questions are known), "copy –" (they are not), "copy" alone
  // until the details are in, and "copied" for a moment after a copy by any of the three ways.
  const DOCS_SAID_MS = 1800;
  const docsSaid = { id: "", timer: 0 };

  function fillDocs(td, item) {
    const n = docsQuestions(applyOf(item)).length;
    const open = ANSWERS && ["idle", "loading", "error"].includes(applyData.state);
    if (docsSaid.id === clean(item.id)) td.replaceChildren("copied");
    else
      td.replaceChildren(
        el("span", "cell-link", "copy"),
        ...(open ? [] : [el("span", "dim", n ? " " + n + " q" : " –")]),
      );
    td.setAttribute(
      "aria-label",
      "Copy for Google Docs, " +
        (open ? "questions not loaded yet" : n ? plural(n, "question", "questions") : "questions not known"),
    );
    return td;
  }

  function refillDocs() {
    for (const td of panel("deadlines").querySelectorAll("td.docs.stop")) {
      const item = findItem(rowItemId(td.closest("tr")));
      if (item) fillDocs(td, item);
    }
  }

  // A program's name in a message: whole words up to 64 characters, so the message is one line
  function docsName(item) {
    const t = shortTitle(item);
    return t.length <= 64 ? t : t.slice(0, 64).replace(/\s+\S*$/, "") + "…";
  }

  function docsCopied(item, how, n) {
    clearTimeout(docsSaid.timer);
    docsSaid.id = clean(item.id);
    docsSaid.timer = setTimeout(() => {
      docsSaid.id = "";
      refillDocs();
    }, DOCS_SAID_MS);
    refillDocs();
    let again = "";
    if (how === "key") {
      docsAgain.at = Date.now();
      docsAgain.tab = ui.tab;
      again = " · C again: all " + fmtN(shownPrograms().length) + " shown";
    }
    toast(
      "Copied " +
        docsName(item) +
        " · " +
        (n
          ? plural(n, "question", "questions")
          : "0 questions, " + (ANSWERS ? "none known" : "they need atlr serve")) +
        " · paste into Google Docs" +
        again,
    );
  }

  // Asked for before the details are in: the clipboard is given a promise inside the key press
  // (a browser may refuse a copy that starts later), and the copy lands when they arrive.
  function copyLate(item, how, node) {
    const promise = "Loading the questions for " + docsName(item) + " · it copies when they are in";
    toast(promise);
    const ready = loadApply().then(() => {
      if (applyData.state === "error") throw new Error("not loaded");
      return docsDoc(item);
    });
    const part = (type, key) => {
      const blob = ready.then((c) => new Blob([c[key]], { type }));
      blob.catch(() => {}); // the refusal below says it, once
      return blob;
    };
    const cb = navigator.clipboard;
    const wrote =
      cb && cb.write && typeof ClipboardItem === "function"
        ? cb.write([new ClipboardItem({ "text/html": part("text/html", "html"), "text/plain": part("text/plain", "text") })])
        : ready.then((c) => {
            if (!putRich(node.isConnected ? node : $("views"), c.html, c.text)) throw new Error("refused");
          });
    // both settled: a refusal can come before the details do
    Promise.allSettled([ready, wrote]).then(([c, w]) => {
      if (w.status === "fulfilled") return docsCopied(item, how, c.value.n);
      untoast(promise);
      docsFailed(
        c.status === "rejected"
          ? "Nothing copied: the questions did not load. Copy it again to retry."
          : "Nothing copied: the browser refused a copy this late. The questions are in now, so copy it again.",
      );
    });
  }

  // An error stays until the next message, and a copy that worked says so in the toast: so the
  // next try takes its own old error away, and "Nothing copied" never stands beside "Copied".
  let docsError = "";
  function docsFailed(text) {
    say(text, true);
    docsError = $("msg").textContent;
  }

  // how: "cell" (Enter or a click on it), "panel" (its button) or "key" (C; only C twice copies
  // the whole list, so Enter twice on a cell is the same program twice)
  function copyForDocs(item, how) {
    if (docsError && $("msg").textContent === docsError) say("");
    docsError = "";
    const node = document.activeElement && document.activeElement !== document.body ? document.activeElement : $("views");
    if (how === "key" && Date.now() - docsAgain.at < DOCS_AGAIN_MS && docsAgain.tab === ui.tab) {
      docsAgain.at = 0;
      const all = shownPrograms();
      const some = all.slice(0, DOCS_LIST_CAP);
      const c = docsList(some);
      const what =
        all.length > DOCS_LIST_CAP
          ? "the first " + DOCS_LIST_CAP + " of " + fmtN(all.length) + " opportunities"
          : plural(some.length, "opportunity", "opportunities");
      const staticNote = ANSWERS ? "" : " (materials and prompts need atlr serve)";
      return copyRich(node, c.html, c.text, what, "Copied " + what + " as one table · paste into Google Docs" + staticNote);
    }
    if (!item || item.manual || isFacultyItem(item))
      return sayBrief("C copies a program's application for Google Docs: put the cursor on a program.");
    if (ANSWERS && !["ok", "none"].includes(applyData.state)) return copyLate(item, how, node);
    const c = docsDoc(item);
    if (putRich(node, c.html, c.text)) return docsCopied(item, how, c.n);
    writeClipboard(c.text).then(
      () => toast("Copied " + docsName(item) + " as plain text"),
      () => docsFailed("Could not copy (the browser refused)."),
    );
  }

  // ---- the page: render, focus, keys -------------------------------------------------------

  function renderTodo(focus) {
    const p = panel("todo");
    const kit = td.open ? kitBySlug(td.open) : null;
    if (!kit) td.open = null;
    // a redraw that lands while the cursor is on the page (the kits arriving) keeps it there
    const had = p.contains(document.activeElement);
    if (kit) p.replaceChildren(kitView(kit));
    else p.replaceChildren(...[...remindNotes(), weekStrip(), todoList()].filter(Boolean));
    if (!kit && td.toDone) {
      // #done (an old link, the Mac menu): the cursor on the newest finished row
      td.toDone = false;
      const head = p.querySelector("tr.grp-done");
      const first = head && head.nextElementSibling;
      if (first && first.dataset.key) ui.nav.todo.rowKey = first.dataset.key;
    }
    if (kit) syncHead();
    if (ui.tab === "todo") {
      renderKeys(); // the footer hints differ between the list and a kit
      restore(focus || had);
    }
  }

  function todoRows() {
    return Array.from(panel("todo").querySelectorAll("[data-row]"));
  }

  // The kit view's cursor: its sections, ↑↓ between them. (The list is the shared grid.)
  function focusTodo(focus) {
    if (ui.panel) togglePanel(false);
    const rows = todoRows();
    const row = rows[Math.max(0, Math.min(td.sec, rows.length - 1))];
    if (!row) {
      if (focus) panel("todo").focus({ preventScroll: true });
      return;
    }
    if (focus) row.focus({ preventScroll: true });
    row.scrollIntoView({ block: row.classList.contains("kit-ask") ? "nearest" : "start" });
  }

  function moveTodo(delta, absolute) {
    const rows = todoRows();
    if (!rows.length) return;
    const at = rows.indexOf(document.activeElement);
    let i =
      absolute != null
        ? absolute < 0
          ? rows.length - 1
          : absolute
        : at < 0
          ? 0
          : at + delta;
    td.sec = Math.max(0, Math.min(rows.length - 1, i));
    focusTodo(true);
  }

  // j k: the next section of a kit, over its questions.
  function moveKitSection(dir) {
    const rows = todoRows();
    let i = Math.max(0, Math.min(td.sec, rows.length - 1)) + dir;
    while (rows[i] && !rows[i].classList.contains("kit-sec")) i += dir;
    if (!rows[i]) return;
    td.sec = i;
    focusTodo(true);
  }

  function entryOf(key) {
    for (const src of TODO_SOURCES) {
      const e = src().find((x) => x.key === key);
      if (e) return e;
    }
    return null;
  }

  // x on a follow-up: you wrote again, so the next reminder moves on by your usual days.
  function followedUp(e) {
    const cur = current();
    if (cur) keepPlace(cur);
    const day = addDays(today, prefs.followDays || FOLLOW_DEFAULT);
    setFollow(e.id, dayIso(day), "follow-up done");
    rerenderLists();
    sayBrief("Followed up · the next reminder is " + fmtShort(day));
  }

  function toggleTodoDone(id) {
    // P12 QA (P9's "no silent changes"): a kit done because its program is submitted stays done
    // whatever its tick says, so x says why and writes nothing. ``id`` is the row's key, the same
    // as its record's id but for a follow-up ("follow:<id>")
    const was = entryOf(id);
    if (was && was.kind === "kit" && was.sent) {
      sayBrief("Done because it is submitted: change its stage on Applications to reopen it.");
      return;
    }
    if (was && was.kind === "follow") return followedUp(was);
    pushUndo("done");
    // the row moves (done sinks, undone rises): the cursor keeps its place in the list instead
    if (!td.open) {
      const nav = ui.nav.todo;
      const cur = current();
      nav.rowIndex = cur ? navRows().indexOf(cur.row) : nav.rowIndex;
      nav.rowKey = null;
    }
    store.edit(id, (r) => {
      r.done = !r.done;
      r.done_at = new Date().toISOString();
    });
    rerenderLists();
    renderTodo(true);
    const e = entryOf(id);
    const on = Boolean(store.rec(id).done);
    // P9: never a silent change; the row moves, so the line says where it went
    sayBrief(on ? "Done · moved to Done" : "Back in To do");
    saySr((on ? "Done: " : "Back to do: ") + (e ? e.title : ""));
  }

  function toggleHideDone() {
    pushUndo("hide done");
    prefs.hideDone = !prefs.hideDone;
    savePrefs();
    renderToolbar();
    renderTodo(true);
    sayBrief(prefs.hideDone ? "Done items hidden." : "Done items shown.");
  }

  function openUrl(url) {
    const p = url ? safeUrl(url) : null;
    if (!p || (p.protocol !== "https:" && p.protocol !== "http:")) return false;
    if (!DEMO || !window.AtlrDemo.stops(p.href)) window.open(p.href, "_blank", "noopener,noreferrer");
    return true;
  }

  // d (or a click) on the deadline line: its whole text, then back to one line.
  function toggleNote() {
    const n = panel("todo").querySelector(".kit-note");
    if (!n) return;
    const open = !n.classList.contains("open");
    n.classList.toggle("open", open);
    n.setAttribute("aria-expanded", open ? "true" : "false");
    syncHead();
    focusTodo(false); // the header's height changed: keep the focused section below it
  }

  // The sticky header's height, so a focused section scrolls to just below it, never under it.
  function syncHead() {
    const h = panel("todo").querySelector(".kit-head");
    if (h)
      panel("todo").style.setProperty("--kit-head-h", h.offsetHeight + "px");
  }

  // ``from``: the page and row it was opened from (P9: Applications), where Esc goes back to;
  // none means To do's own row.
  function openKit(slug, from) {
    td.scroll = $("views").scrollTop; // the list comes back to this place on Esc
    td.from = from || null;
    td.open = slug;
    td.sec = 0;
    $("views").scrollTop = 0;
    renderTodo(true);
  }

  function closeKit() {
    const from = td.from;
    td.from = null;
    ui.nav.todo.rowKey = from && from.tab === "todo" ? from.rowKey : "kit:" + td.open;
    td.open = null;
    if (from && from.tab !== "todo") {
      renderTodo(false);
      ui.nav[from.tab].rowKey = from.rowKey;
      showTab(from.tab, true);
      $("views").scrollTop = td.scroll;
      restore(true);
      return;
    }
    renderTodo(true);
    fitFoot(true); // the kit's box was taller: the place to go back to is the list's own
    $("views").scrollTop = td.scroll;
  }

  function currentTodoEntry() {
    if (td.open)
      return kitEntries().find((e) => e.key === "kit:" + td.open) || null;
    const cur = current();
    return cur ? entryOf(cur.row.dataset.key) : null;
  }

  // A person to follow up with: their Email list row when they are on it, else on People.
  function toFollow(id) {
    const item = findItem(id);
    if (!item || !isStarred(item)) return jumpTo(id);
    ui.nav.email.rowKey = clean(id);
    showTab("email", true);
    openDetails();
  }

  // A grant: the program it is for, with the details open at what they say about the grant.
  function toGrant(id) {
    jumpTo(id);
    openDetails();
    const part = $("detail").querySelector(".d-grant");
    if (!part) return;
    part.querySelector("a").focus({ preventScroll: true });
    part.parentNode.scrollIntoView({ block: "center" });
  }

  function enterTodo(entry) {
    if (!entry) return;
    if (entry.kind === "kit") return openKit(clean(entry.key.slice(4)));
    if (entry.kind === "task") return openEntry(entry.id); // its details are the form you wrote
    if (entry.kind === "follow") toFollow(entry.id);
    else if (entry.kind === "grant") toGrant(entry.program);
    else jumpTo(entry.id);
    cameFrom = ui.tab === "todo" ? null : { tab: ui.tab, row: ui.nav[ui.tab].rowKey, todo: entry.key };
  }

  // A to-do that leads to a row of another page: Esc there closes the details, if any, and goes back to
  // the to-do, as Esc on Coverage goes back to its row in Settings (DESIGN 50). Only while the cursor is
  // still on that row: once you moved on, Esc means what it means on that page.
  let cameFrom = null; // {tab, row, todo: the key of its row on To do}
  function backToTodo() {
    const c = cameFrom;
    if (!c || ui.tab !== c.tab || ui.nav[c.tab].rowKey !== c.row) return false;
    cameFrom = null;
    ui.nav.todo.rowKey = c.todo;
    ui.nav.todo.colKey = DEFAULT_COL.todo;
    showTab("todo", true);
    return true;
  }
  function closeDetails() {
    togglePanel(false);
    backToTodo();
  }

  // Keys on the To do page; true when handled (the rest fall through to the global keys).
  function onTodoKey(e) {
    if (e.metaKey || e.ctrlKey || e.altKey) return false;
    const key = e.key;
    const inControl = e.target.closest && e.target.closest("button, a");
    const done = () => {
      e.preventDefault();
      return true;
    };
    if (td.open) {
      switch (key) {
        case "ArrowDown":
          moveTodo(1);
          return done();
        case "ArrowUp":
          if (td.sec === 0 && toToolbar()) return done();
          moveTodo(-1);
          return done();
        case "j":
        case "k":
          moveKitSection(key === "j" ? 1 : -1); // as on Status and You
          return done();
        case "Home":
          moveTodo(0, 0);
          return done();
        case "End":
          moveTodo(0, -1);
          return done();
        case "c":
          copyHere();
          return done();
        case "C":
          copyKit(kitBySlug(td.open), panel("todo").querySelector(".kit-secs"));
          return done();
        case "d":
          toggleNote();
          return done();
        case "o":
        case "f":
          if (!openUrl(currentTodoEntry() && currentTodoEntry().url))
            sayBrief("This kit has no form link.");
          return done();
        case "x": {
          const cur = currentTodoEntry();
          if (cur) toggleTodoDone(cur.id);
          return done();
        }
        case "Escape":
        case "ArrowLeft":
          closeKit();
          return done();
        case "ArrowRight":
          return done();
        default:
          if (!isLetter(key)) return false;
          notHere(key); // P9: no silent keys in a kit either
          return done();
      }
    }
    switch (key) {
      case "j":
        moveRow(1);
        return done();
      case "k":
        moveRow(-1);
        return done();
      case "Enter": {
        if (inControl) return false;
        const cur = current();
        if (cur) act(cur.row, cur.stop);
        return done();
      }
      case "x": {
        const cur = currentTodoEntry();
        if (cur) toggleTodoDone(cur.key);
        else if (current()) sayBrief(LINE_SAID);
        return done();
      }
      case "n":
        openEntry(null);
        return done();
      case "o":
      case "f": {
        const cur = currentTodoEntry();
        if (cur && !openUrl(cur.url)) sayBrief("No form link for this one.");
        return done();
      }
      case "c": {
        const cur = currentTodoEntry();
        const row = current();
        if (cur && cur.kind === "kit" && row)
          copyKit(kitBySlug(clean(cur.key.slice(4))), row.row);
        else
          sayBrief(
            "c copies a whole kit: put the cursor on one (open it to copy one section).",
          );
        return done();
      }
      case "h":
        toggleHideDone();
        return done();
      case "d":
        todoNotDoing();
        return done();
      default:
        // keys of the table pages that mean nothing here must not act on a hidden table; a
        // letter says so (P9)
        if (!/^[ilprsmeyt\[\]]$/.test(key)) return false;
        if (isLetter(key)) notHere(key);
        return done();
    }
  }

  function onTodoClick(e) {
    const b = e.target.closest("[data-act]");
    if (b && b.dataset.act === "td-done") {
      e.stopPropagation();
      return toggleTodoDone(b.dataset.id);
    }
    if (b && b.dataset.act === "td-back") return closeKit();
    if (b && b.dataset.act === "td-note") return toggleNote();
    if (b && b.dataset.act === "td-copy")
      return copySection(Number(b.dataset.n));
    if (b && b.dataset.act === "copy-question") return copyQuestion(b.askedFor, b.parentNode);
  }

  // ---- boot ------------------------------------------------------------------------------

  for (const t of TABS) {
    // A click from the keyboard (Enter on the tab, detail 0) keeps focus in the toolbar.
    $("tab-" + t).addEventListener("click", (e) => showTab(t, e.detail !== 0));
    panel(t).addEventListener("click", onPanelClick);
    // ⇧-click chooses rows; without this the browser would also select their text.
    panel(t).addEventListener("mousedown", (e) => {
      if (e.shiftKey && e.target.closest("tr[data-nav]")) e.preventDefault();
    });
    if (RESEARCH) panel(t).addEventListener("mousedown", ORDER.grab);
    panel(t).tabIndex = -1;
  }
  $("detail").addEventListener("click", onDetailClick);
  // the footer follows focus into and out of the panel
  $("detail").addEventListener("focusin", () => renderKeys());
  $("detail").addEventListener("focusout", (e) => {
    const to = e.relatedTarget;
    if (!(to && to.closest && to.closest("#detail"))) renderKeys(); // focus is leaving
  });
  panel("status").addEventListener("click", (e) => {
    const r = e.target.closest(".rail-item");
    if (r) {
      clearLanded();
      return goSection(
        statusSections().findIndex((s) => s.id === r.dataset.sec),
      );
    }
    const f = e.target.closest(".orphan-forget[data-id]");
    if (f) return forgetOrphan(f.dataset.id);
    const fold = e.target.closest("[data-row][data-fold]");
    if (fold) {
      fold.focus({ preventScroll: true });
      return flipFold(fold);
    }
    const r2 = e.target.closest(".orphan-restore[data-id]");
    if (r2) return restoreForgotten(r2.dataset.id);
    const c = e.target.closest(".copy[data-copy]");
    if (c) return copyText(c.dataset.copy, "the path");
    if (e.target.closest("#inbox-drop")) return $("inbox-file").click();
    const fact = e.target.closest(".st-fact[data-act], .st-fact[data-href]");
    if (fact) {
      fact.focus({ preventScroll: true });
      return statusAct(fact);
    }
  });
  panel("status").addEventListener("focusin", (e) => {
    if (e.target.closest("[data-row]")) {
      cursorTitle(e.target.closest("[data-row]"));
      markRail(e.target.closest("[data-row]"));
    }
  });
  panel("status").addEventListener("animationend", (e) => {
    if (e.target.classList) e.target.classList.remove("landed");
  });
  // "#item=<id>" opens that row (the Mac app's deadline notifications link to it), and
  // "#item=grant:<id>" the program at its grant; a notice may be older than the id a program has now.
  // One that is not known leaves the page as it is.
  function itemFromHash() {
    const m = /^#item=(.+)$/.exec(location.hash);
    if (!m) return null;
    try {
      const [, grant, id] = /^(grant:)?(.*)$/s.exec(decodeURIComponent(m[1]));
      const now = aliases.get(id) || id;
      return findItem(now) ? (grant || "") + now : null;
    } catch {
      return null;
    }
  }
  const openLinked = (id) => (id.startsWith(GRANT) ? toGrant(id.slice(GRANT.length)) : jumpTo(id));

  // "#people" and "?view=people" say what they want to see (the older app and saved links).
  function seePeople() {
    if (!RESEARCH || ui.rs.see === "people") return;
    ui.rs.see = "people";
    ui.nav.people.rowKey = null;
    ui.nav.people.rowIndex = 0;
    stale.add("people");
  }

  window.addEventListener("hashchange", () => {
    const itemId = itemFromHash();
    if (itemId) return openLinked(itemId);
    const name = tabOfSlug(location.hash.slice(1));
    if (location.hash === "#people") seePeople();
    if (name && name !== shownTab()) showTab(name, true);
    else if (name === "people" && location.hash === "#people" && data) {
      drawList("people");
      showTab("people", true);
    }
  });
  // The cursor's cell only whispers while the keys go somewhere else: the sidebar, the toolbar, the
  // details, a menu or a form (style.css, body.away). A class and not body:has(…:focus-within), which had
  // the browser look at every row again after each small change.
  const AWAY = "#pages, .top, #detail, #menu, .overlay, #note-editor";
  function markAway() {
    const at = document.activeElement;
    document.body.classList.toggle("away", Boolean(at && at.closest(AWAY)));
  }
  document.addEventListener("focusin", markAway);
  document.addEventListener("focusout", () => queueMicrotask(markAway));
  document.addEventListener("keydown", onPageKey);
  document.addEventListener("pointerdown", () => (heldPlace = null), true); // the pointer says where you go
  document.addEventListener("mousedown", (e) => {
    if (
      floating.menu &&
      !e.target.closest("#menu") &&
      e.target !== floating.menu.btn
    )
      closeMenu(false);
  });
  // the words that name a key: a press on them never takes the focus, so the cursor stays where it is
  document.addEventListener(
    "mousedown",
    (e) => {
      if (e.target.closest("[data-press]")) e.preventDefault();
    },
    true,
  );
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-press]");
    if (b) pressKey(b.dataset.press);
  });
  for (const id of ["jump", "entry", "lens-dialog", "area-dialog", "you-dialog", "help-title"]) pressable($(id));
  // the ? sheet: a key of one letter, or ⌘ and one, is pressed by a click on it
  for (const k of $("help-box").querySelectorAll("dd.k")) {
    const words = k.textContent.split(" ");
    if (!words.some((w) => /^(?:⌘?[A-Z]|[a-z=/?[\]])$/.test(w))) continue;
    k.replaceChildren(
      ...words.flatMap((w, i) => [
        i ? " " : "",
        /^[a-zA-Z=/?[\]]$/.test(w) ? press(w, w) : /^⌘[A-Z]$/.test(w) ? press(MOD_KEY + w[1].toLowerCase(), w) : w,
      ]),
    );
  }
  $("menu").addEventListener("keydown", onMenuKey);
  $("menu").addEventListener("click", (e) => {
    const o = e.target.closest(".opt");
    if (o) pickMenu(o);
  });
  $("help-open").addEventListener("click", () => toggleHelp(true));
  $("jump-open").addEventListener("click", openJump);
  $("more").addEventListener("click", openMoreMenu);
  $("jump").addEventListener("keydown", onJumpKey);
  $("jump-input").addEventListener("input", () => {
    jumpState.i = 0;
    renderJump();
  });
  $("jump").addEventListener("mousedown", (e) => {
    if (e.target === $("jump")) {
      e.preventDefault();
      return closeJump(true);
    }
    if (!e.target.closest("input")) e.preventDefault(); // focus stays in the box
  });
  $("jump-list").addEventListener("click", (e) => {
    const o = e.target.closest(".jump-opt");
    if (!o) return;
    jumpState.i = Number(o.dataset.n);
    goJump();
  });
  $("help").addEventListener("click", (e) => {
    if (e.target === $("help")) toggleHelp(false);
  });
  $("entry").addEventListener("keydown", onEntryKey);
  $("entry-form").addEventListener("submit", (e) => {
    e.preventDefault();
    saveEntry();
  });
  $("entry-cancel").addEventListener("click", closeEntry);
  $("entry-due").addEventListener("input", sayDue);
  $("lens-dialog").addEventListener("keydown", onLensKey);
  $("lens-form").addEventListener("submit", (e) => {
    e.preventDefault();
    saveLens();
  });
  $("lens-cancel").addEventListener("click", closeLensEditor);
  $("area-dialog").addEventListener("keydown", onAreaDialogKey);
  $("area-form").addEventListener("submit", (e) => {
    e.preventDefault();
    saveAreaDialog();
  });
  $("area-cancel").addEventListener("click", closeAreaDialog);
  $("area-delete").addEventListener("click", () => {
    const key = interests.editing;
    closeAreaDialog();
    removeArea(key);
  });
  $("you-dialog").addEventListener("keydown", onYouDialogKey);
  $("you-form").addEventListener("submit", (e) => {
    e.preventDefault();
    saveYou();
  });
  $("you-cancel").addEventListener("click", () => closeYou(false));
  $("you-delete").addEventListener("click", deleteYou);
  panel("you").addEventListener("click", (e) => {
    const r = e.target.closest(".rail-item");
    if (r) {
      clearLanded();
      return goSection(
        statusSections().findIndex((x) => x.id === r.dataset.sec),
      );
    }
    const row = e.target.closest("[data-row][data-act]");
    const btn = e.target.closest("button[data-do]");
    if (row && btn) {
      focusStatusRow(row);
      if (btn.dataset.do === "remove") return meRemove(row.dataset.id);
      return meDecide(row.dataset.id, btn.dataset.do);
    }
    if (row) {
      focusStatusRow(row);
      youAct(row);
    }
  });
  panel("you").addEventListener("focusin", (e) => {
    if (e.target.closest("[data-row]")) {
      cursorTitle(e.target.closest("[data-row]"));
      markRail(e.target.closest("[data-row]"));
    }
  });
  panel("you").addEventListener("animationend", (e) => {
    if (e.target.classList) e.target.classList.remove("landed");
  });
  // A click on a dialog's text or its backdrop keeps focus where it was, so the keys (Esc
  // above all) keep working.
  for (const id of ["entry", "lens-dialog", "you-dialog", "area-dialog"])
    $(id).addEventListener("mousedown", (e) => {
      if (!e.target.closest("input, textarea, button, label, select"))
        e.preventDefault();
    });
  $("lens-delete").addEventListener("click", deleteLens);
  $("lens-terms").addEventListener("click", (e) => {
    const b = e.target.closest(".term-btn");
    if (b) removeTerm(Number(b.dataset.at));
  });
  // leaving the interest box asks for its terms (Enter asks again)
  // (not on the way to cancel or delete, and not when the window loses focus)
  $("lens-interest").addEventListener("blur", (e) => {
    const to = e.relatedTarget;
    if (
      $("lens-dialog").hidden ||
      !to ||
      to.id === "lens-cancel" ||
      to.id === "lens-delete"
    )
      return;
    expandInterest(false);
  });

  if (!data) {
    noData();
    return;
  }

  // D195: "could not load" is not "empty". A list that is there but did not arrive (the server was
  // busy) used to read as "0 people"; now the page counts nothing, says which of the two it is and
  // offers the way out. The server is asked once; from a file the page cannot tell, and says both.
  function noData() {
    const show = (foot, text, again) => {
      $("updated").textContent = foot;
      for (const t of TABS) {
        const p = el("p", "empty-page", text);
        if (again) {
          const b = el("button", "act", "try again");
          b.type = "button";
          b.addEventListener("click", () => location.reload());
          p.append(" ", b);
        }
        panel(t).replaceChildren(p);
      }
      const b = panel(ui.tab).querySelector("button");
      if (b) b.focus({ preventScroll: true });
    };
    const none = "No list yet: atlr has not collected anything. Run atlr refresh, then reload.";
    const lost =
      "atlr could not load its list. Your stars, notes and statuses are safe: they are kept apart from it.";
    document.body.classList.add("no-list"); // no list, so none of its sorts and filters
    showTab("people", false);
    if (!serverMode) return show("list not loaded", lost + " If this is a first run, run atlr refresh.", true);
    show("loading…", "Loading the list again…", false);
    fetch("data.js", { method: "HEAD", cache: "no-store" }).then(
      (r) => (r.status === 404 ? show("no list yet", none, true) : show("list not loaded", lost, true)),
      () => show("list not loaded", lost, true),
    );
  }

  store.loadLocal();
  // Server mode: the remembered revision, else (first visit, or a failed first read) what this
  // copy holds now, so an older browser copy never overrides newer server records wholesale.
  if (!serverMode || !storage.recall()) storage.base = serialise(store.state);
  // In server mode the moved records (and lenses taken over from the old key) are only shown
  // until the server answers: its copy (migrated the same way then) is the one saved, so a
  // stale browser copy is never pushed over it.
  if (!store.locked) {
    const moved = followFormerIds(store.state);
    const adopted = adoptLegacyLenses(store.state);
    if ((moved || adopted) && !serverMode) store.save();
  }
  window.addEventListener("storage", onStorage);
  if (serverMode) {
    syncWithServer();
    window.addEventListener("pagehide", () => {
      if (storage.pending != null) storage.flush(true);
    });
    document.addEventListener("visibilitychange", () => {
      if (
        document.visibilityState === "visible" &&
        store.sync !== "pending" &&
        storage.pending == null
      )
        pullServer(false);
    });
  }

  $("search").addEventListener("focus", () => {
    searchSession = false;
    if (!$("search").value.trim()) searchFrom = null; // a new visit to an empty box starts over
  });
  $("search").addEventListener("input", () => {
    syncSearchHint();
    // P9 QA: emptying the box and typing again keeps the row from before the first letter
    const fresh = !searchFrom || searchFrom.tab !== ui.tab;
    if (fresh && !lastSearch.trim() && $("search").value.trim() && ui.nav[ui.tab])
      searchFrom = {
        tab: ui.tab,
        rowKey: ui.nav[ui.tab].rowKey,
        rowIndex: ui.nav[ui.tab].rowIndex,
      };
    if (!searchSession) {
      // one undo step per visit to the search box (restoring the text before it)
      const snap = snapshot();
      snap.search = lastSearch;
      history.undo.push({ label: "search", snap });
      history.redo = [];
      searchSession = true;
    }
    ui.rsShut.clear();
    for (const t of ["people", "starred", "deadlines", "new"]) {
      if (familyOf(t) !== searchPage) continue;
      ui.nav[t].rowKey = null;
      ui.nav[t].rowIndex = 0;
    }
    rerenderLists();
  });
  $("sort").addEventListener("click", openSortMenu);
  $("tier").addEventListener("click", openTierMenu);
  $("ai-role").addEventListener("click", openAiMenu);
  $("field").addEventListener("click", openFieldMenu);
  $("pin").addEventListener("click", togglePin);
  $("labs").addEventListener("click", toggleLabs);
  $("group").addEventListener("click", openGroupMenu);
  $("worth").addEventListener("click", openWorthMenu);
  $("talks").addEventListener("click", toggleTalks);
  $("lens-strip").addEventListener("click", (e) => {
    const term = e.target.closest("[data-term]");
    if (term) return dropMeaningTerm(term.dataset.term);
    if (e.target.closest("[data-act='clear-meaning']"))
      return clearMeaning(true);
    const chip = e.target.closest(".chip");
    if (chip) return setLens(chip.dataset.lens, true);
    const b = e.target.closest("[data-act]");
    if (b && b.dataset.act === "new-lens") openLensEditor(null);
    if (b && b.dataset.act === "edit-lens") openLensEditor(ui.lens);
    if (b && b.dataset.act === "due") toggleDue();
    if (b && b.dataset.act === "narrow") toggleNarrow();
  });
  $("export").addEventListener("click", exportState);
  $("import").addEventListener("click", () => $("import-file").click());
  $("import-file").addEventListener("change", (e) => {
    importState(e.target.files && e.target.files[0]);
    e.target.value = "";
  });
  $("add-entry").addEventListener("click", () => openEntry(null));
  $("unreadable-export").addEventListener("click", exportUnreadable);
  $("retry-sync").addEventListener("click", retrySync);
  $("start-fresh").addEventListener("click", startFresh);

  let resizeTimer = null;
  new ResizeObserver(() => {
    // only the width decides what fits; fitFoot trims the height, which must not redraw the panel
    const w = $("views").clientWidth;
    if (w === viewsW) return;
    viewsW = w;
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      const inTable =
        document.activeElement &&
        document.activeElement.closest &&
        document.activeElement.closest("#views");
      relayout(Boolean(inTable));
    }, 60);
  }).observe($("views"));
  new ResizeObserver(fitFoot).observe($("views").parentElement);

  // The focus ring is for keyboard focus: not for the cell the page focuses on load, not after a click.
  document.addEventListener(
    "keydown",
    () => (document.documentElement.dataset.input = "kbd"),
    true,
  );
  document.addEventListener(
    "pointerdown",
    () => delete document.documentElement.dataset.input,
    true,
  );

  const params = new URLSearchParams(location.search);
  const hashTab = location.hash.slice(1);
  const startItem = itemFromHash(); // read before showTab rewrites the address
  const asked = tabOfSlug(hashTab) ? hashTab : params.get("view") || "";
  const askedTab = tabOfSlug(asked) || "people";
  if (asked === "people") seePeople();
  // #done is the To do page's Done section now (showTab scrolls there)
  const startTab =
    askedTab === "done" ? "todo" : askedTab === "funded" ? "deadlines" : askedTab;
  if (askedTab === "funded") ui.funded = true;
  if (askedTab === "done") td.toDone = true;
  if (
    params.get("lens") &&
    lenses.list.some((l) => l.id === params.get("lens"))
  )
    setFocusList([params.get("lens")]);

  panel("todo").tabIndex = -1;
  panel("todo").addEventListener("click", onTodoClick);
  panel("todo").addEventListener("focusin", (e) => {
    const r = e.target.closest && e.target.closest("[data-row]");
    if (r && td.open) td.sec = todoRows().indexOf(r);
  });
  document.querySelector(".top").addEventListener("focusin", (e) => {
    if (e.target.closest && e.target.closest(".tb")) lastBar = e.target;
  });
  $("refresh-health").tabIndex = -1; // P9: a status line, not a Tab stop (a click still works)
  $("refresh-health").addEventListener("click", () =>
    showTab(refreshProblems().length ? "status" : "coverage", true),
  );
  buildSubtabs();
  $("due-list").addEventListener("click", (e) => {
    const b = e.target.closest(".due-row, .due-more");
    if (b) openDue(b);
  });
  new ResizeObserver(() => renderDue()).observe($("due"));
  renderHeader();
  renderCoverage(false);
  applyNames();
  // DESIGN 53: what research.js, labpanel.js and compare.js take from here, so no part of a row, a
  // fold or a panel is written twice. Frozen names: add, never rename.
  // Filled before the first draw: the panels use it too (DESIGN 56).
  Object.assign(RESEARCH_KIT, {
    // text and rows
    clean, list, plural, fmtN, navRow, cell, stop, textCell, starCell, linkSlot, LINK_GLYPH,
    buildGrid, mountGrid, fitColumns, setDeptChars, textPx, foldLine, personRow,
    // what is known of a person
    relevance, relevanceCell, fitOf, shownFit, fitRank, tieOf, levelValue, isNotCurrent, searchText, ugShown, signalOf, researchText, deptLabel, deptWords,
    facultyMark, leaveOf, isInactive, isGrey, isStarred, passesAnyAi, fieldsOf, searchPass, comparator,
    // the panel's parts (redesign kit, DESIGN 51)
    subLine, sec, quote, noteBlock, stageStrip, actsBlock, personLinks, undergradBlock, personFit,
    // state
    rec: (id) => store.rec(id), findItem, pushUndo, restore, say, isOpen, toggleOpen,
    // the Research page (DESIGN 55)
    words, looseWords, asked: () => $("search").value.trim(), byMeaning: activeMeaning,
    personStatusCell, levelText, notesCell, linksCell: (item) => PERSON_CELLS.links(item),
    linksOf: (item) => [labLink(item), item.contact_url, addressOk(emailOf(item)) ? emailOf(item) : ""],
    marked: (text) => (activeMeaning() ? markTerms(text, meaningTerms().map((t) => t.term)) : text),
    dayWords: (iso) => MONTH_YEAR.format(parseDay(iso)),
    hostOf: (url) => (safeUrl(url) ? safeUrl(url).hostname.replace(/^www\./, "") : ""),
    world: () => researchWorld(), page: () => researchPage(),
    learned: () => LEARNED.current(data && data.learned, store.state.learned),
    isFocus: (people) => focusLenses().length > 0 && people.some(inFocus),
    lift: (people) =>
      (activeMeaning() ? Math.max(0, ...people.map((p) => meaningOf(p).score)) : 0) +
      (people.some(inFocus) ? 1000 + Math.max(...people.map(focusScore)) : 0),
    focusLine: (n) => (focusLenses().length ? fmtN(n) + " in " + focusNames() : ""),
    tierPass: (r) => (isLab(r) ? !ui.tier || RS.leadersOf(r).some(passTier) : passTier(r)),
    filterPass: researchPass, filterOn: () => researchFilters().length > 0 || ui.due || ui.narrow,
    filterWords: researchFilters,
    foldOpen: (id) => (id === "notdoing" ? notDoingShown(tabNow()) : ui.rsFolds.has(id)),
    setFold: (id, on) => {
      if (id === "notdoing") ui.ndOpen[ui.tab] = on;
      else if (on) ui.rsFolds.add(id);
      else ui.rsFolds.delete(id);
    },
    notDoingFold: (n, ncols) => notDoingFold(tabNow(), n, ncols),
    // what labpanel.js and compare.js need besides (DESIGN 56)
    lab: labRecord, fields: () => list(data && data.fields), home: () => clean((data && data.home) || ""),
    FIT_WORDS, dLink, marksTrail, openInBackground, sayBrief, wide: () => window.innerWidth,
    ownLinks: (item, labUrl) => personLinks(item, labUrl || ""), pageKey, pageNames,
    address: (item) => (addressOk(emailOf(item)) ? addressNode(emailOf(item), emailResearched(item)) : null),
    fitWhy: (item, mine) =>
      (mine && clean(store.rec(clean(item.id)).mine_why || "")) || whyFits(item, (evOf(item) || {}).why),
    aiRole: (item) => (aiRoleOf(item) ? [AI_ROLES[aiRoleOf(item)], clean((evOf(item) || item).ai_evidence || "")] : null),
    emailWords: (id) => {
      const r = store.rec(id);
      const at = r.level && r.dates[r.level];
      return r.level ? (OUT_WORDS[r.level] || r.level) + (at ? " " + fmtShort(localDay(at)) : "") : "";
    },
    day: (iso) => (parseDay(iso) ? fmt(parseDay(iso)) : ""), month: monthOf, today: () => today,
    mark: markRecord, note: noteOn,
  });
  RS.use(Object.freeze(RESEARCH_KIT));
  ORDER.use(ORDER_KIT);
  LEARNED.use(LEARNED_KIT);
  ui.tab = startTab; // draw the first screen first; the other pages follow when idle
  rerenderAll();
  showTab(askedTab === "funded" ? "funded" : startTab, true);
  if (startTab !== "status") loadStatus();
  if (startTab !== "todo") loadKits();
  loadLearned();
  // P17: what each application asks for, at idle, so C copies inside the key press
  if (typeof requestIdleCallback === "function") requestIdleCallback(loadApply, { timeout: 3000 });
  else setTimeout(loadApply, 200);
  if (startItem) openLinked(startItem);
  // DESIGN 53: the countdowns stay right while the page is open. When one passes or a day begins,
  // the lists are drawn again; not under your hands, so it waits for a form, a menu or a text box.
  function onTurn() {
    const at = document.activeElement;
    if (openDialog() || !$("menu").hidden || (at && at.matches("input, textarea, select")))
      return setTimeout(onTurn, 15000);
    const place = placeInDetail();
    readClock();
    applyVerified();
    rerenderAll();
    if (place) backInDetail(place);
  }
  WHEN.start(onTurn);
  if (Object.keys(store.state.items).length) keysNotice();
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && serverMode) {
      loadStatus();
      if (ui.tab === "you" || meBusy()) loadMe();
    }
  });
})();
