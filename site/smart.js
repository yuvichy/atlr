// Smart-filter matcher: the site's port of atelier.search_index (docs/smart-filters-api.md,
// section 2). It must agree with the Python reference byte for byte; both pass
// tests/fixtures/smart_filter_vectors.json. Pure functions over strings: no DOM, no state.
"use strict";

(function () {
  // Source keys of item.search_blob, in order; a hit's "where" lists them in this order.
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
    // plain code-unit order, like Python's sorted() on ASCII text
    return Array.from(forms, (f) => prefix + f).sort((a, b) =>
      a < b ? -1 : a > b ? 1 : 0,
    );
  }

  // The normalised terms, empty ones dropped, the first of any repeat kept, in order.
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

  // Each term with its padded needles, built once per filter (a filter is matched against
  // every row, so this saves recomputing the plural forms 1,700 times).
  function compile(terms) {
    return uniqueTerms(terms).map((term) => {
      const forms = variants(term);
      return {
        term,
        needles: forms.map((f) => " " + f + " "),
        // the words each needle needs: a cheap test before the substring search
        words: forms.map((f) => f.split(" ")),
      };
    });
  }

  // The padded texts of a blob and the set of its words, built once per blob object (a blob is
  // matched against every term of every lens). Blobs are not changed after they are built.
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

  // A needle can only be in a text if each of its words is a word of the blob, so most needles
  // are ruled out by set lookups; the ones left get the same substring test as always.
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

  // ---- search by meaning (atelier.meaning_search): weighted terms, scored --------------------
  //
  // Not part of the shared vectors: ranking, not matching. Each term has a weight from the
  // server (0.1-1); a hit in a source counts the source's own weight (a topic tag says more about
  // what someone works on than a department does); a term counts once, at its best source.
  const SOURCE_WEIGHT = Object.freeze({
    tag: 1,
    one_liner: 0.9,
    paper: 0.8,
    summary: 0.6,
    lab_page: 0.5,
    title: 0.5,
    department: 0.4,
  });

  // [{term, weight}] -> compiled terms, each with its weight (the first of a repeat is kept).
  function compileWeighted(entries) {
    const weights = new Map();
    for (const e of entries) {
      const n = normalize(e.term);
      if (n && !weights.has(n)) weights.set(n, Number(e.weight) > 0 ? Number(e.weight) : 0.1);
    }
    return compile(Array.from(weights.keys())).map((c) => ({ ...c, weight: weights.get(c.term) }));
  }

  // {score, hits: [{term, weight, where, value}]} with the best hits first; score 0, no hits
  // when nothing matches.
  function score(compiledWeighted, blob) {
    const hits = matchCompiled(compiledWeighted, blob);
    const weightOf = new Map(compiledWeighted.map((c) => [c.term, c.weight]));
    let total = 0;
    const out = hits.map((h) => {
      const weight = weightOf.get(h.term);
      const value = weight * Math.max(...h.where.map((w) => SOURCE_WEIGHT[w] || 0.3));
      total += value;
      return { term: h.term, weight, where: h.where, value };
    });
    out.sort((a, b) => b.value - a.value);
    return { score: total, hits: out };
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
    score,
  });
})();
