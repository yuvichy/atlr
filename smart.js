"use strict";
(function () {
  const SOURCES = Object.freeze([
    "tag",
    "one_liner",
    "paper",
    "summary",
    "lab_page",
    "title",
    "department",
  ]);
  const LABELS = Object.freeze({
    tag: "topic",
    one_liner: "one-liner",
    paper: "paper title",
    summary: "summary",
    lab_page: "lab page",
    title: "title",
    department: "department",
  });
  function normalize(text) {
    return String(text)
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, " ")
      .trim();
  }
  function variants(term) {
    const n = normalize(term);
    if (!n) return [];
    const cut = n.lastIndexOf(" ");
    const prefix = cut < 0 ? "" : n.slice(0, cut + 1);
    const w = cut < 0 ? n : n.slice(cut + 1);
    const forms = new Set([w]);
    if (/^[a-z]{3,}$/.test(w)) {
      forms.add(w + "s");
      forms.add(w + "es");
      if (w.endsWith("y") && !"aeiou".includes(w[w.length - 2]))
        forms.add(w.slice(0, -1) + "ies");
      if (w.endsWith("ies") && w.length > 4) forms.add(w.slice(0, -3) + "y");
      if (w.endsWith("es") && w.length > 3) forms.add(w.slice(0, -2));
      if (w.endsWith("s") && !w.endsWith("ss") && w.length > 3)
        forms.add(w.slice(0, -1));
    }
    return Array.from(forms, (f) => prefix + f).sort((a, b) =>
      a < b ? -1 : a > b ? 1 : 0,
    );
  }
  function uniqueTerms(terms) {
    const out = [];
    const seen = new Set();
    for (const t of terms) {
      const n = normalize(t);
      if (n && !seen.has(n)) {
        seen.add(n);
        out.push(n);
      }
    }
    return out;
  }
  function compile(terms) {
    return uniqueTerms(terms).map((term) => {
      const forms = variants(term);
      return {
        term,
        needles: forms.map((f) => " " + f + " "),
        words: forms.map((f) => f.split(" ")),
      };
    });
  }
  const paddedOf = new WeakMap();
  function padded(blob) {
    if (!blob || typeof blob !== "object") return { texts: [], words: new Set() };
    let p = paddedOf.get(blob);
    if (!p) {
      p = { texts: [], words: new Set() };
      for (const key of SOURCES)
        if (Object.prototype.hasOwnProperty.call(blob, key)) {
          const text = " " + blob[key] + " ";
          p.texts.push([key, text]);
          for (const w of text.split(" ")) p.words.add(w);
        }
      paddedOf.set(blob, p);
    }
    return p;
  }
  function matchCompiled(compiledTerms, blob) {
    const { texts, words } = padded(blob);
    const hits = [];
    for (const { term, needles, words: need } of compiledTerms) {
      const live = [];
      for (let i = 0; i < needles.length; i++)
        if (need[i].every((w) => words.has(w))) live.push(needles[i]);
      if (!live.length) continue;
      const where = texts
        .filter(([, text]) => live.some((n) => text.includes(n)))
        .map(([key]) => key);
      if (where.length) hits.push({ term, where });
    }
    return hits;
  }
  function match(terms, blob) {
    return matchCompiled(compile(terms), blob);
  }
  const SOURCE_WEIGHT = Object.freeze({
    tag: 1,
    one_liner: 0.9,
    paper: 0.8,
    summary: 0.6,
    lab_page: 0.5,
    title: 0.5,
    department: 0.4,
  });
  const LOOSE = 0.4;
  const FILLER = new Set(
    "a an and as at by for from in into of on or the to via with using people person who whom whose doing work works working study studies studying research researchers professor professors faculty that are is about".split(
      " ",
    ),
  );
  function contentWords(text) {
    return normalize(text)
      .split(" ")
      .filter((w) => w && !FILLER.has(w));
  }
  function compileWeighted(entries) {
    const weights = new Map();
    for (const e of entries) {
      const n = normalize(e.term);
      if (n && !weights.has(n)) weights.set(n, Number(e.weight) > 0 ? Number(e.weight) : 0.1);
    }
    return compile(Array.from(weights.keys())).map((c) => {
      const words = contentWords(c.term);
      return {
        ...c,
        weight: weights.get(c.term),
        factor: 1,
        loose: words.length >= 2 ? words.map((w) => variants(w)) : null,
      };
    });
  }
  const sourceSets = new WeakMap();
  function sets(blob) {
    let s = sourceSets.get(blob);
    if (!s) {
      s = [];
      for (const key of SOURCES)
        if (blob && Object.prototype.hasOwnProperty.call(blob, key))
          s.push([key, new Set(String(blob[key]).replace(/ \| /g, " ").split(" "))]);
      sourceSets.set(blob, s);
    }
    return s;
  }
  function termHit(c, blob) {
    const exact = matchCompiled([c], blob);
    if (exact.length) return { where: exact[0].where, loose: false };
    if (!c.loose || !blob || typeof blob !== "object") return null;
    const where = sets(blob)
      .filter(([, words]) => c.loose.every((forms) => forms.some((f) => words.has(f))))
      .map(([key]) => key);
    return where.length ? { where, loose: true } : null;
  }
  function weighDocs(compiledWeighted, blobs) {
    const n = Math.max(1, blobs.length);
    return compiledWeighted.map((c) => {
      let df = 0;
      for (const b of blobs) if (termHit(c, b)) df++;
      const factor = Math.max(0.15, Math.min(1, Math.log((n + 1) / (df + 1)) / Math.log(n + 1) / 0.8));
      return { ...c, factor };
    });
  }
  function score(compiledWeighted, blob) {
    let total = 0;
    const hits = [];
    for (const c of compiledWeighted) {
      const h = termHit(c, blob);
      if (!h) continue;
      const best = Math.max(...h.where.map((w) => SOURCE_WEIGHT[w] || 0.3));
      const value = c.weight * c.factor * best * (h.loose ? LOOSE : 1);
      total += value;
      hits.push({ term: c.term, weight: c.weight, where: h.where, value, loose: h.loose });
    }
    hits.sort((a, b) => b.value - a.value);
    return { score: total, hits };
  }
  window.AtelierSmart = Object.freeze({
    SOURCES,
    LABELS,
    normalize,
    variants,
    uniqueTerms,
    compile,
    matchCompiled,
    match,
    SOURCE_WEIGHT,
    compileWeighted,
    weighDocs,
    contentWords,
    score,
  });
})();
