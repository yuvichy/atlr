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
    return uniqueTerms(terms).map((term) => ({
      term,
      needles: variants(term).map((f) => " " + f + " "),
    }));
  }

  function matchCompiled(compiledTerms, blob) {
    const padded = [];
    for (const key of SOURCES)
      if (blob && Object.prototype.hasOwnProperty.call(blob, key))
        padded.push([key, " " + blob[key] + " "]);
    const hits = [];
    for (const { term, needles } of compiledTerms) {
      const where = padded
        .filter(([, text]) => needles.some((n) => text.includes(n)))
        .map(([key]) => key);
      if (where.length) hits.push({ term, where });
    }
    return hits;
  }

  function match(terms, blob) {
    return matchCompiled(compile(terms), blob);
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
  });
})();
