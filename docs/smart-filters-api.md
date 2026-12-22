# Smart filters: data field, matcher spec and API

The contract between the Python index and the site's JavaScript port of smart filters: the `search_blob` data field, the matcher both sides implement, the expansion API, and how saved lenses migrate.

- Reference code: `src/atelier/search_index.py` (index and matcher) and `src/atelier/smart_filters.py` (expansion).
- Shared test vectors: `tests/fixtures/smart_filter_vectors.json`. The JS port must pass every vector.

## 1. `item.search_blob` (in `data.json` and `data.js`)

Every item the pipeline writes now carries `search_blob`, an object. Its keys are a subset of the source list below, in this order (the order is also the order of `where` in a hit):

| key          | contents                                                                                                                                                                    |
| ------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tag`        | profile tags, then `fields` (OpenAlex/directory topics). Both are used: the old lens read tags only when there were any.                                                    |
| `one_liner`  | `profile.one_liner`                                                                                                                                                         |
| `paper`      | the first 8 `recent_works` titles                                                                                                                                           |
| `summary`    | `profile.summary`, at most 1200 characters                                                                                                                                  |
| `lab_page`   | `profile.own_words` (lab-page text), at most 600 characters                                                                                                                 |
| `title`      | the academic title for a person (`profile.title.text`, else `extras.title`); the item title (the name of the program) for anything else. A person's name is never included. |
| `department` | `departments`                                                                                                                                                               |

How the values are built:

- Each value is normalised text, as `normalize` defines in section 2.
- Separate entries in a value (tags, paper titles, departments) are joined by `|`, a space, a pipe and a space.
- A key with no text is left out, so `{}` is possible.
- An entry that already appears under an earlier key, or earlier under the same key, is dropped. For example, a paper titled "Machine learning" is dropped when that phrase is already a tag.
- Long text is cut at a word boundary. Each entry is capped at 200 characters, and paper titles at 300.

Example:

```json
"search_blob": {
  "tag": "example topic | sample methods | machine learning",
  "one_liner": "invented one-liner about sample methods for an example field",
  "paper": "an invented paper title about sample methods | a second invented title on example data",
  "summary": "the quill group uses sample methods to study an example question ...",
  "department": "example studies"
}
```

Size, measured on a real local snapshot with `scripts/measure_smart_filters.py` internals:

- `data.js` grows from 4,542,158 to 5,413,124 bytes (+19.2%).
- `data.json` grows from 6,376,713 to 7,316,181 bytes (+14.7%).
- The mean blob is about 486 characters.

All the text in the blob is already elsewhere in the item. The duplication buys one definition of what is searched, shared by Python and JS.

## 2. Matcher spec (port this exactly)

### `normalize(text)`

1. `text.normalize("NFKD")`
2. Remove combining marks U+0300 to U+036F: `.replace(/[\u0300-\u036f]/g, "")`.
3. `.toLowerCase()`
4. Replace each run of characters outside `a-z0-9` with one space: `.replace(/[^a-z0-9]+/g, " ")`.
5. `.trim()`

For example, "Schrödinger's cat" becomes `schrodinger s cat`, "Deep-Learning/NLP" becomes `deep learning nlp`, and "Straße" becomes `stra e`.

### `variants(term)`

Let `n = normalize(term)`. If `n` is empty, return `[]`.

Split `n` at its last space into `prefix` (possibly empty) and `w` (the last word). The forms start as `{w}`. If `w` matches `/^[a-z]{3,}$/`, add:

- `w + "s"` and `w + "es"`
- `w[:-1] + "ies"`, if `w` ends in `y` and the letter before it is not a vowel (`aeiou`)
- `w[:-3] + "y"`, if `w` ends in `ies` and `len(w) > 4`
- `w[:-2]`, if `w` ends in `es` and `len(w) > 3`
- `w[:-1]`, if `w` ends in `s`, not `ss`, and `len(w) > 3`

Return `prefix + form` for each form, sorted by plain code-unit comparison and with no duplicates. Some forms are junk, such as `processs`. They are harmless because they never occur in text.

### `match(terms, blob)`

1. Build the terms list: `normalize` each term, drop empty ones, and keep the first of any repeats, in order.
2. For each term, compute `needles = variants(term).map(f => " " + f + " ")`.
3. For each key in the source order (`tag`, `one_liner`, `paper`, `summary`, `lab_page`, `title`, `department`) that is present in the blob, let `padded = " " + blob[key] + " "`. The key hits when `padded.includes(needle)` for any needle.
4. Emit `{term, where: [keys that hit]}`. Skip a term with no hits.
5. Ignore keys outside the source list.

A row matches the filter when `match(...)` is non-empty. Because `|` never survives `normalize`, a phrase can never span two tags or two titles. Plain `includes` on padded strings gives whole-word matching without regexes, so Python and JS agree byte for byte.

What the UI should say: for each hit, show the term and its first source, for example "interpretability: paper title". Suggested labels:

| key          | label       |
| ------------ | ----------- |
| `tag`        | topic       |
| `one_liner`  | one-liner   |
| `paper`      | paper title |
| `summary`    | summary     |
| `lab_page`   | lab page    |
| `title`      | title       |
| `department` | department  |

## 3. API (only when the page is served by `atelier serve`)

### `GET /api/smart_filters`

The response is `200` with this body:

```json
{
  "token": "<per-process secret>",
  "expansions": { "ai": ["ai", "artificial intelligence", "..."] },
  "limits": { "interest": 39, "terms": 40, "term": 39 }
}
```

- Readable same-origin only: no CORS headers, and the Host is checked.
- `expansions` holds every cached expansion. Use it to fill a lens's list without a POST.
- The response is `404` when the server runs without smart filters, as in tests. It is `403` for a foreign Host.

### `POST /api/expand`

The request has these headers and body:

- Headers:
  - `Origin`: the page's own origin, required.
  - `Content-Type: application/json`
  - `X-Atelier-Token`: the token from the GET.
  - `Sec-Fetch-Site`: the browser sends it, and when present it must be `same-origin`.
- Body: exactly `{"interest": "<text>"}`, at most 1024 bytes, strict JSON (no duplicate keys, no NaN).

The interest must have 1 to 39 characters once normalised, and at most 200 before.

The `200` response looks like this:

```json
{
  "interest": "ai",
  "terms": ["ai", "..."],
  "cached": false,
  "source": "ai",
  "note": null
}
```

`terms` is normalised. The interest itself is always first. There are at most 40 terms, each 2 to 39 characters and at most 5 words.

`source` is one of:

- `"ai"`: freshly asked of the local `claude` runner, then cached in `local/smart_filters.json` (mode 600). When the interest is in the built-in table, built-in synonyms the model left out are added after its own terms.
- `"cache"`: served from the cache. `cached` is `true`.
- `"fallback"`: the runner is off, failed, timed out or gave an unusable answer. The terms are the interest plus the built-in synonyms for common interests, or just `[interest]`. `note` says why. This is not cached, so ask again later for a real expansion.

Errors always have a JSON body `{"error": "..."}`, except 411:

| status | when                                                                                                                                     |
| ------ | ---------------------------------------------------------------------------------------------------------------------------------------- |
| 400    | bad JSON, bad shape, bad interest, or the body arrived incomplete (10 s deadline)                                                        |
| 403    | foreign Host, missing or foreign Origin, cross-site Sec-Fetch-Site, or missing or stale token (reload the token)                         |
| 404    | the server runs without smart filters                                                                                                    |
| 411    | no usable Content-Length (plain-text body)                                                                                               |
| 413    | body over 1024 bytes                                                                                                                     |
| 415    | not `application/json`                                                                                                                   |
| 429    | an expansion is already running (`Retry-After: 5`), or more than 6 runner calls in 60 s (`Retry-After` is the number of seconds to wait) |

Bounds:

- One runner call runs at a time. A second miss gets a 429 at once and never queues.
- Cache hits are never limited.
- Each runner call has a hard 90 s timeout; the process group is killed after that.
- After two runner failures in a row, the runner is skipped (fallback) for 10 minutes.

Page opened from `file://`: there is no API. Use the literal topics, or the expansion already stored in the lens.

### Untrusted input

Before the interest reaches the prompt, it is normalised to lower-case ASCII words and single spaces, at most 39 characters, so it cannot carry quotes, markers, line breaks or code. It is also wrapped in a nonce-delimited untrusted block.

The model's answer must be the bare object `{"terms": [...]}`; one surrounding code fence is tolerated. Every term is normalised the same way, so markup or links in an answer turn into plain words, for example `script alert 1 script`.

Worst case: a hostile or confused answer gives irrelevant terms, which widen the filter. The user sees and edits the list.

## 4. Storing a smart filter, and migrating old lenses

A lens may now carry an optional `interest`: what the user typed, a text of at most 60 characters. The server's `validate_state` accepts it. **The site's `validateLenses` must accept it too**, because it currently refuses unknown keys.

- **Smart lens**: `{id, name, interest, topics}`. `topics` holds the expanded, user-edited terms: at most 40, each under 40 characters, so they fit the existing `topics` limits of 40 entries and 60 characters. Matching uses `topics`, and the interest is always among them.
- **Legacy lens**: no `interest`, for example `{"name": "AI", "topics": ["ai"]}` and the four defaults. Migrate it on first use, meaning the first time the lens is selected while served by `atelier serve`:
  1. For each topic, take its terms from `GET /api/smart_filters` `expansions`, or else `POST /api/expand`. Post one at a time, sequentially; a 429 means wait `Retry-After` and continue.
  2. `topics = unique([...old topics, ...each topic's terms])`, truncated to 40 entries. The old topics come first, so nothing the user chose is lost.
  3. Set `interest = name`, or the single topic when there is only one, cut to 60 characters. Save through the normal `/api/state` PUT.
  4. If any expansion came back as `"fallback"`, still save, but keep a page-side marker such as a localStorage set of lens ids, so that the lens is expanded again once the AI is available. The saved state has no field for this on purpose.
  5. From `file://`, do not migrate. Match legacy topics with the new matcher, which already searches the whole blob.
- Until a lens is migrated, the new matcher with its literal topics already searches every source, not just tags.
