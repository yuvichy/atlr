// Research: what is chosen, how it is saved in atelier.ui.v1, and what the old choices become
// (DESIGN 53). Plain data only, so every rule here is tested without the page.
"use strict";

(function () {
  const SEE = ["labs", "people", "everything"]; // g steps through these; p sees "starred"
  const GROUPS = ["field", "org", "dept", "none"];
  const SORTS = ["fit", "name", "undergrads", "recent"];
  const ROWS = [3, 5, 10, "all"];
  const AI = ["any", "any-ai", "builds", "studies", "uses"];

  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const oneOf = (all, v, otherwise) => (all.includes(v) ? v : otherwise);

  // `see` is never saved: the page opens on labs, every time.
  function fresh() {
    return {
      see: "labs",
      ai: "any",
      fields: [],
      group: { all: "field", starred: "none" },
      resort: "fit",
      perGroup: 5,
    };
  }

  // The state for what atelier.ui.v1 holds, written by this version or an older one.
  // `aliases` is the payload's field_aliases: an old field name -> the new ids it stands for.
  //   labs, pin      dropped: labs always come first, and Starred is a section of its own
  //   ai             kept; absent now means any (it meant any-ai)
  //   field          the matching new ids; "Other" and a name nobody knows: no filter
  function load(raw, aliases) {
    const s = fresh();
    if (!isObj(raw)) return s;
    s.ai = oneOf(AI, raw.ai, s.ai);
    const known = isObj(aliases) ? aliases : {};
    const ids = new Set(Object.values(known).flat());
    if (Array.isArray(raw.fields)) s.fields = raw.fields.filter((f) => ids.has(f));
    else if (Object.hasOwn(known, raw.field)) s.fields = known[raw.field].slice();
    const group = isObj(raw.group) ? raw.group : {};
    s.group.all = oneOf(GROUPS, group.all, s.group.all);
    s.group.starred = oneOf(GROUPS, group.starred, s.group.starred);
    s.resort = oneOf(SORTS, raw.resort, s.resort);
    s.perGroup = oneOf(ROWS, raw.perGroup, s.perGroup);
    return s;
  }

  // The keys to write back, only those that differ from a fresh page. The page's own savePrefs
  // spreads them in, and writes labs, pin and field no more.
  function save(s) {
    const d = fresh();
    const out = {};
    if (s.ai !== d.ai) out.ai = s.ai;
    if (s.fields.length) out.fields = s.fields;
    if (s.group.all !== d.group.all || s.group.starred !== d.group.starred) out.group = s.group;
    if (s.resort !== d.resort) out.resort = s.resort;
    if (s.perGroup !== d.perGroup) out.perGroup = s.perGroup;
    return out;
  }

  // g and G: the next or previous of the three; from "starred", the first or last of them.
  function step(see, dir) {
    const at = SEE.indexOf(see);
    if (at < 0) return dir > 0 ? SEE[0] : SEE[SEE.length - 1];
    return SEE[(at + dir + SEE.length) % SEE.length];
  }

  // Groups you opened or closed against the default live in prefs.open under these keys.
  const openKey = (group, id) => "rs+:" + group + ":" + id;
  const closedKey = (group, id) => "rs-:" + group + ":" + id;

  window.AtlrResearchState = Object.freeze({
    SEE,
    GROUPS,
    SORTS,
    ROWS,
    fresh,
    load,
    save,
    step,
    openKey,
    closedKey,
  });
})();
