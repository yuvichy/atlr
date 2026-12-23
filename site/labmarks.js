// Your marks on a lab (DESIGN 53): a star, not doing. They are ordinary records under the lab's id,
// so the saved state needs no new format. `rec(id)` is the page's store.rec. Plain data only.
"use strict";

(function () {
  const AT = { star: "star_at", nfm: "nfm_at" };

  // Is the lab marked? Its own mark decides once you gave it one (the time stays when a mark is
  // taken off). Before that a lab shows the star of any of its leaders, so the stars you had on
  // professors carry over; it is "not doing" only when every leader is.
  function marked(lab, kind, rec) {
    const own = rec(lab.id);
    if (own[kind] || own[AT[kind]]) return Boolean(own[kind]);
    const of = (id) => Boolean(rec(id)[kind]);
    if (!lab.leaders.length) return false;
    return kind === "star" ? lab.leaders.some(of) : lab.leaders.every(of);
  }

  // What x or d on a lab writes: [[id, on, at?], …], the lab first, then the leaders that change (`at`:
  // the time the mark gets, when it is not now). Members are never touched. A leader keeps the mark while
  // another marked lab of theirs has it. A star you gave a leader yourself is theirs (DESIGN 60): with the
  // lab's star go only those the same x set, which have its time.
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
      // the lab starred next takes the leader over, with its own time: they go when its star goes
      const later = holders(id).filter((r) => time(r) >= time(own)).sort((x, y) => time(x) - time(y));
      if (!later.length) out.push([id, on]);
      else if (later[0].star_at !== at) out.push([id, true, later[0].star_at]);
    }
    return out;
  }

  // The records of the Starred section, labs first. A star on a lab shows the lab, a star on a person
  // that person (DESIGN 60): a lab that only shows its leader's star is not listed for it. x on a lab
  // stars its leaders in the same moment; they stand in its row until you star them yourself.
  function starred(labs, people, rec) {
    const rows = labs.filter((l) => rec(l.id).star);
    const withLab = new Set(
      rows.flatMap((l) => l.leaders.filter((id) => rec(id).star_at === rec(l.id).star_at)),
    );
    return rows.concat(people.filter((p) => rec(p.id).star && !withLab.has(p.id)));
  }

  // Two lists can each hold a record of one person: the same name, and the same address or only one
  // address between them. Such a person is said once. `of(x)` gives [name, address].
  function eachOnce(people, of) {
    const same = (x, y) => {
      const [[a, m], [b, n]] = [of(x), of(y)];
      return a.toLowerCase() === b.toLowerCase() && (!m || !n || m.toLowerCase() === n.toLowerCase());
    };
    return people.filter((x, i) => people.findIndex((y) => same(x, y)) === i);
  }

  window.AtlrLabMarks = Object.freeze({ marked, toggle, starred, eachOnce });
})();
