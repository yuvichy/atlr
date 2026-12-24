"use strict";
(function () {
  const SEE = ["labs", "people", "everything"];
  const GROUPS = ["field", "org", "dept", "none"];
  const SORTS = ["fit", "name", "undergrads", "recent"];
  const ROWS = [3, 5, 10, "all"];
  const AI = ["any", "any-ai", "builds", "studies", "uses"];
  const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const oneOf = (all, v, otherwise) => (all.includes(v) ? v : otherwise);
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
  function step(see, dir) {
    const at = SEE.indexOf(see);
    if (at < 0) return dir > 0 ? SEE[0] : SEE[SEE.length - 1];
    return SEE[(at + dir + SEE.length) % SEE.length];
  }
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
