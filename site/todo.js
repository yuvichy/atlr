// atlr To do: the parts with no app state (DESIGN 57): a typed date read, a kit's questions told
// apart from its notes, a question as a Google Docs paragraph, and which questions of two
// applications ask nearly the same. Nothing here writes or suggests an answer.
"use strict";

(function () {
  const list = (v) => (Array.isArray(v) ? v : []);
  const words = (v) => String(v == null ? "" : v).replace(/\s+/g, " ").trim();

  // ---- a date as you type it --------------------------------------------------------------------

  const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
  const DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
  const pad = (n) => String(n).padStart(2, "0");
  const iso = (d) => d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());

  // A real day (Feb 30 is none), or null.
  function day(y, m, d) {
    const at = new Date(y, m, d);
    return at.getMonth() === m && at.getDate() === d ? at : null;
  }

  // "Jan 5", "5 jan 2027", "1/5", "2027-01-05", "today", "tomorrow", "fri", "in 3 days", "+3" as
  // "YYYY-MM-DD"; null for anything else. A day with no year is the next one to come.
  function dayTyped(text, now) {
    const t = words(text).toLowerCase().replace(/[,.]/g, "").replace(/(\d)(?:st|nd|rd|th)\b/, "$1");
    const add = (n) => iso(new Date(now.getFullYear(), now.getMonth(), now.getDate() + n));
    if (t === "today") return add(0);
    if (t === "tomorrow") return add(1);
    let m = /^(?:\+|in )(\d{1,3})(?: ?(d|days?|w|weeks?))?$/.exec(t);
    if (m) return add(Number(m[1]) * (m[2] && m[2][0] === "w" ? 7 : 1));
    m = /^(?:next )?(sun|mon|tue|wed|thu|fri|sat)[a-z]*$/.exec(t);
    if (m) return add((DAYS.indexOf(m[1]) - now.getDay() + 7) % 7 || 7);
    m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(t);
    if (m) return done(day(Number(m[1]), m[2] - 1, Number(m[3])));
    let mo = -1;
    let d = 0;
    let y = "";
    if ((m = /^(\d{1,2})\/(\d{1,2})(?:\/(\d{4}))?$/.exec(t))) [mo, d, y] = [m[1] - 1, Number(m[2]), m[3]];
    else if ((m = /^([a-z]{3,9}) (\d{1,2})(?: (\d{4}))?$/.exec(t)))
      [mo, d, y] = [month(m[1]), Number(m[2]), m[3]];
    else if ((m = /^(\d{1,2}) ([a-z]{3,9})(?: (\d{4}))?$/.exec(t)))
      [mo, d, y] = [month(m[2]), Number(m[1]), m[3]];
    if (mo < 0 || mo > 11) return null;
    if (y) return done(day(Number(y), mo, d));
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const here = day(now.getFullYear(), mo, d);
    return done(here && here >= today ? here : day(now.getFullYear() + 1, mo, d));
  }
  const done = (at) => (at ? iso(at) : null);
  const FULL = ["january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december"];
  const month = (w) => {
    const n = MONTHS.indexOf(w.slice(0, 3));
    return n >= 0 && (FULL[n].startsWith(w) || w === "sept") ? n : -1;
  };

  // ---- a kit's questions ------------------------------------------------------------------------

  const ASKED = /\bthey ask\b|\bquestions?\b|\bprompts?\b/i;
  const LIMIT =
    /(?:max(?:imum)?|up to|at most|under)?\s*\d[\d,]*(?:\s*(?:[–-]|to)\s*\d[\d,]*)?\s*(?:words?|characters?|sentences?|pages?)\b/i;
  const textOf = (b) => words(list(b.runs).map((r) => (r && r.t) || "").join(""));

  // A section of questions whose own words say that they are a guess ("The form isn't publicly
  // readable. Typical questions, unverified"). What it lists is never offered as a question.
  const GUESS = /\btypical\b|\bunverified\b|(?:\bnot|n['’]t) (?:be )?(?:publicly )?readable\b/i;
  const guessed = (s) =>
    Boolean(s) && ASKED.test(words(s.title)) && list(s.blocks).some((b) => b && b.kind !== "li" && GUESS.test(textOf(b)));

  // The questions atlr read from the form itself, as the blocks of such a section: [{text, limit}].
  const askedBlocks = (read) =>
    read.map((q) => ({
      kind: "li",
      level: 0,
      ordered: true,
      asked: q,
      runs: [{ t: q.text + (q.limit && !q.text.includes(q.limit) ? " (" + q.limit + ")" : "") }],
    }));

  // The questions of a kit: [{sec, block, text, limit}] in file order. A section whose own title
  // asks ("How did you hear about this?") is one, block -1; in a section of questions every
  // top-level list item is one, its nested items read with it.
  function questions(kit) {
    const out = [];
    list(kit && kit.sections).forEach((s, sec) => {
      const title = words(s && s.title);
      const blocks = list(s && s.blocks);
      if (/\?$/.test(title)) out.push(asked(sec, -1, title));
      else if (ASKED.test(title) && !guessed(s))
        blocks.forEach((b, block) => {
          if (!b || b.kind !== "li" || b.level) return;
          if (b.asked) return out.push(Object.assign({}, b.asked, { sec, block }));
          let text = textOf(b);
          for (let k = block + 1; blocks[k] && blocks[k].kind === "li" && blocks[k].level; k++)
            text += "; " + textOf(blocks[k]);
          if (text) out.push(asked(sec, block, text));
        });
    });
    return out;
  }
  function asked(sec, block, text) {
    const m = LIMIT.exec(text);
    return { sec, block, text, limit: m ? words(m[0]) : "" };
  }

  // ---- a page for Google Docs --------------------------------------------------------------------
  //
  // The format the user chose (D142, D172; DESIGN 61), for one question of a kit and for a whole
  // program alike: every paragraph is Times New Roman 11, set on the paragraph and on each piece of
  // text (as Google Docs writes its own clipboard), so the empty lines you type in have it too. Bold is
  // a name or a question, its limit follows in parentheses, then three empty lines to write in. Styles
  // go through .style: the page's CSP refuses a style attribute. A link is black: without a colour it
  // would paste in the browser's blue. `linkTo(url)` gives an <a>, or something else when it refuses it.
  const DOC_FONT = "font-family:'Times New Roman',serif;font-size:11pt";
  const DOC_LINES = 3;

  function docPage(linkTo) {
    const node = document.createElement("div");
    const plain = [];
    // a run: [text], [text, "bold"] or [text, "link", url]; none: an empty line
    const line = (...runs) => {
      const p = document.createElement("p");
      p.style.cssText = "margin:0;" + DOC_FONT;
      for (const [text, kind, to] of runs.length ? runs : [[""]]) {
        const span = document.createElement("span");
        span.textContent = text;
        const link = kind === "link" && linkTo ? linkTo(to) : null;
        const linked = Boolean(link) && link.nodeType === Node.ELEMENT_NODE;
        span.style.cssText = DOC_FONT + ";font-weight:" + (kind === "bold" ? 700 : 400) +
          (linked ? ";color:#000000;text-decoration:underline" : "");
        if (!runs.length) span.appendChild(document.createElement("br"));
        if (linked) link.replaceChildren(span);
        p.appendChild(linked ? link : span);
      }
      node.appendChild(p);
      plain.push(runs.map((r) => r[0]).join(""));
    };
    const room = () => {
      for (let n = 0; n < DOC_LINES; n++) line();
    };
    // a question, its limit in parentheses (unless the question itself has it so) and room to answer
    const ask = (text, limit, more) => {
      const said = (limit && text.includes("(" + limit + ")") ? "" : " (" + (limit || "no limit given") + ")") + (more || "");
      line([text, "bold"], ...(said ? [[said]] : []));
      room();
    };
    return { node, line, room, ask, text: () => plain.join("\n") };
  }

  // One question of a kit, alone.
  function questionDoc(q) {
    const doc = docPage();
    doc.ask(q.text, q.limit);
    return { node: doc.node, text: doc.text() };
  }

  // ---- questions that overlap (D141) --------------------------------------------------------------
  //
  // Worked out from the questions themselves, never by AI. Two questions overlap when they are on
  // one theme (THEMES, in this order: the first that fits) or share most of their telling words.
  // What a form asks of everybody (name, visa, how you heard) is no question to write.
  const FORM_ONLY =
    /\b(?:how (?:did|you) (?:you )?hear|heard about|(?:first|last|full|legal) name|name, email|phone|pronouns?|gender|race|ethnicity|minority|date of birth|old are you|address|citizen|visa|residence|time ?zone|location|transcript|upload|resume|cv|linkedin|gpa|check ?box|dropdown|email|eligib|(?:enrolled|a student)\b|current (?:role|career status)|(?:education|employment) (?:level|status|start)|level of education|full[- ]time (?:work|employment)|languages besides|year you began|degree currently|field of study|affiliation|professional category|(?:university|college)\/|or university|availab|hours per week|other commitments|program dates|start dates?|i(?:'ve| have) reviewed|i (?:declare|verify|confirm)|previous \w+ fellow)/i;
  const THEMES = [
    ["why this program", /\bwhy (?:do|are|would|did) you (?:want|interested|apply|appl)|\bwhy (?:you|this|our|technical|the)\b|\binterest(?:ed)? in (?:this|the|our|participating|attending|joining)|\bmotivat|\bwhat (?:draws|attracts|excites|interests)\b|\bhope to (?:gain|get|learn|achieve)|\bwhat will you do with\b|\brelevan(?:ce|t) to your (?:research|career)/i],
    ["your goals", /\bcareer (?:goals?|interests?|plans?|aspirations?)|\blong[- ]term\b|\bfuture (?:goals?|plans?|career)|\bacademic (?:and|or) (?:career|professional) goals?|\byour goals?\b/i],
    ["a project you did", /\b(?:tell us about|describe|share)\b[^.?]*\b(?:project|product|something you(?:'ve| have)? (?:built|made))|\bproud of\b|\bpiece of work\b|\baccomplishment/i],
    ["your background", /\b(?:prior|previous|past|relevant|technical|research|your) (?:\w+ )?(?:experience|background|engagement|coursework|skills?)\b|\bengaged with the field\b|\bsummary of who you are\b/i],
    ["a view you hold", /\b(?:make a claim|disagree|risks?[^.?]*\bconcerned|your (?:view|opinion|perspective))\b/i],
    ["a setback", /\b(?:challenge|obstacle|failure|failed|setback|turned out to be wrong|overc[oa]me)/i],
    ["your community", /\b(?:community|leadership|led a|diversity|underrepresented)\b/i],
  ];
  const STOP = new Set(
    ("about above after again against all also and any anything are because been before being below " +
      "between both briefly but can could describe did does doing each every few for from give given has " +
      "have how include into its just least like list many max may more most much must not one only " +
      "other our out over please provide required optional same sentence sentences short should some " +
      "such tell than that the their them then there these they think this those three through time " +
      "two under use used using very want was what when where which while who why will with word words " +
      "would you your yours yourself characters limit paragraph page pages program programs").split(" "),
  );
  const stem = (w) => w.replace(/(?:ies)$/, "y").replace(/(?:ing|ed|es|s)$/, "");
  const telling = (text) =>
    new Set(
      text.toLowerCase().split(/[^a-z]+/).filter((w) => w.length > 3 && !STOP.has(w)).map(stem),
    );

  function theme(text) {
    const t = words(text);
    const hit = THEMES.find(([, re]) => re.test(t));
    if (hit) return hit[0];
    return "";
  }
  const isFormOnly = (text) => FORM_ONLY.test(text) && !theme(text);

  // Do two question texts ask nearly the same? The theme they share, "similar wording", or "".
  const ALIKE = 0.6; // the share of the shorter question's telling words the other has too
  const ALIKE_WORDS = 3;
  function alike(a, b) {
    if (isFormOnly(a) || isFormOnly(b)) return "";
    const ta = theme(a);
    const tb = theme(b);
    if (ta && ta === tb) return ta;
    if (ta && tb) return ""; // two known themes are two questions, whatever words they share
    const wa = telling(a);
    const wb = telling(b);
    const both = Array.from(wa).filter((w) => wb.has(w)).length;
    return both >= ALIKE_WORDS && both / Math.min(wa.size, wb.size) >= ALIKE ? "similar wording" : "";
  }

  // For one application, what its questions share with the others': apps is
  // [{key, name, questions: [{text}]}]. Returns [{text, theme, others: [{key, name, text}]}], one
  // entry a question that overlaps, at most one question of each other application (the first).
  function overlaps(key, apps) {
    const own = apps.find((a) => a.key === key);
    const out = [];
    for (const q of list(own && own.questions)) {
      let said = "";
      const others = [];
      for (const a of apps) {
        if (a === own) continue;
        for (const o of a.questions) {
          const t = alike(q.text, o.text);
          if (!t) continue;
          said = said || t;
          others.push({ key: a.key, name: a.name, text: o.text });
          break;
        }
      }
      if (others.length) out.push({ text: q.text, theme: said, others });
    }
    return out;
  }

  window.AtlrTodo = Object.freeze({
    dayTyped,
    questions,
    guessed,
    askedBlocks,
    docPage,
    questionDoc,
    theme,
    alike,
    overlaps,
    formOnly: isFormOnly,
  });
})();
