"use strict";
(function () {
  const AT = { star: "star_at", nfm: "nfm_at" };
  function marked(lab, kind, rec) {
    const own = rec(lab.id);
    if (own[kind] || own[AT[kind]]) return Boolean(own[kind]);
    const of = (id) => Boolean(rec(id)[kind]);
    if (!lab.leaders.length) return false;
    return kind === "star" ? lab.leaders.some(of) : lab.leaders.every(of);
  }
  function toggle(lab, labs, kind, rec) {
    const on = !marked(lab, kind, rec);
    const out = [[lab.id, on]];
    const change = lab.leaders.filter((id) => Boolean(rec(id)[kind]) !== on);
    if (on) return out.concat(change.map((id) => [id, on]));
    const holders = (id) =>
      labs.filter((l) => l.id !== lab.id && l.leaders.includes(id)).map((l) => rec(l.id)).filter((r) => r[kind]);
    if (kind !== "star") return out.concat(change.filter((id) => !holders(id).length).map((id) => [id, on]));
    const own = rec(lab.id);
    const time = (r) => (r.star_at ? new Date(r.star_at).getTime() : 0);
    for (const id of change) {
      const at = rec(id).star_at;
      if (!own.star || own.star_at !== at) continue;
      const later = holders(id).filter((r) => time(r) >= time(own)).sort((x, y) => time(x) - time(y));
      if (!later.length) out.push([id, on]);
      else if (later[0].star_at !== at) out.push([id, true, later[0].star_at]);
    }
    return out;
  }
  function starred(labs, people, rec) {
    const rows = labs.filter((l) => rec(l.id).star);
    const withLab = new Set(
      rows.flatMap((l) => l.leaders.filter((id) => rec(id).star_at === rec(l.id).star_at)),
    );
    return rows.concat(people.filter((p) => rec(p.id).star && !withLab.has(p.id)));
  }
  function eachOnce(people, of) {
    const same = (x, y) => {
      const [[a, m], [b, n]] = [of(x), of(y)];
      return a.toLowerCase() === b.toLowerCase() && (!m || !n || m.toLowerCase() === n.toLowerCase());
    };
    return people.filter((x, i) => people.findIndex((y) => same(x, y)) === i);
  }
  window.AtlrLabMarks = Object.freeze({ marked, toggle, starred, eachOnce });
})();
