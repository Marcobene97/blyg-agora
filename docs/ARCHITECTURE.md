# blyg-agora — Architecture

*How everything ties together. The visual version is [architecture.html](../architecture.html).*

## 1. What it is

blyg-agora ("The Grove") is a **semantic layer for a personal corpus**: it ingests the soils you already
write in (blygs, Logseq, blog posts, your Goodreads export), asks an LLM of your choice to place every
document and book on a small theme tree, derives four **lenses** from (tree, docs, books), renders them
as an offline iPhone-ready PWA, and publishes a **grove-report thread** as a static, spec-compliant Blygger
blyg. That published blyg is itself a soil the tool can re-ingest — the loop closes.

The hackathon fit: scoring is commits on one public repo, so the winning artifact is a **live,
self-demonstrating loop**, not a slide deck. Every run of the tool produces publishable evidence.

## 2. The pipeline

```
 SOILS                          INGEST                 SEMANTIC LAYER                STATE
 ─────                          ──────                 ──────────────                ─────
 blyg origins ─┐                                       ┌─ taxonomy bootstrap ─┐
 Logseq graph ─┤→ grove/ingest/*  →  list[Doc]  ──────→ │  (LLM or --tree-file)│
 blog dirs    ─┤   grove/blyg_client      list[Book]    ├─ classify docs ──────┤→ state/state.json
 Goodreads CSV ┘                        (CSV)           │  (validated batches) │   {version, tree,
                                                        └─ graft books ────────┘    docs[], books[],
                                                                                     updated, warnings}
                                                                     │
                                        ┌────────────────────────────┼────────────────────────────┐
                                        ▼                            ▼                            ▼
                                  grove/lenses.py             grove/webbuild.py            grove/publish/
                                  gaps · oracle · reading     site/index.html + data.js    publisher.py
                                  (+ tree.web_json)           offline PWA (file://)        blyg-out/ (spec 0.3)
                                                                     │                            │
                                                                     ▼                            ▼
                                                              iPhone "Add to Home Screen"   grove-report thread
                                                                                            (+ pins, feed, index)
                                                                                                   │
                                                                                                   └──→ re-ingest as soil
```

Data flow in one sentence: **soils → docs → paths on a tree → lens payloads → two renderers (PWA, blyg) →
one of the renderers feeds back into soils.**

## 3. Module map

| File | Responsibility |
|---|---|
| `grove.py` | Shim → `grove.cli.main`. |
| `grove/cli.py` | All commands (`init gather classify gaps oracle read tree-export tree-import build-web publish all demo`), doc/book state round-trips (`DOC_FIELDS`/`BOOK_FIELDS`), demo corpus. |
| `grove/config.py` | Typed config (`Config.load`), env overrides (`AGORA_CONFIG`, `AGORA_LLM_BASE_URL/MODEL/PROVIDER`), path resolution: `paths.*` resolve relative to the config file's parent; ingest sources resolve relative to CWD. |
| `grove/model.py` | `Doc(key, source, title, text, at, url, origin, blyg_id, version, path)`, `Book(title, author, rating, shelves, date_read, path)`, `shelf_list()`. |
| `grove/ids.py` | Blygger ids: 26-char **Crockford base32** (no `i/l/o/u`), 128 random bits; `content_hash` = `sha256:<hex>`. |
| `grove/llm.py` | **Any-LLM client**, stdlib `urllib` only. One `LLMConfig` → OpenAI-compatible (`/chat/completions`, bearer key), Anthropic (`/v1/messages`, `x-api-key`), Mistral (OpenAI shape, no native JSON mode → JSON-only system suffix). Provider inferred from `base_url` or set explicitly. 3 retries, backoff, loose JSON parsing (fenced/prose-tolerant). |
| `grove/blyg_client.py` | Reads any blyg origin: `blyg.json` → `feed.xml` (GUID `blyg:{id}:v{n}`) → `items/{id}.json`; skips `withdrawn`; supports `file://` so the tool can ingest its own `blyg-out/`. |
| `grove/ingest/logseq.py` | `pages/` + `journals/*.md`, strips `key::` props, journal dates from filenames. |
| `grove/ingest/blog.py` | `.md/.markdown/.txt/.html`, YAML front matter, first-`#` title fallback, HTML text extraction. |
| `grove/ingest/goodreads.py` | Goodreads CSV export → `Book` list. |
| `grove/ingest/__init__.py` | `gather_docs(cfg)` — every soil optional, failures become warnings. |
| `grove/tree.py` | `Tree`/`TreeNode`: payload (de)serialization, safe-name validation (lowercase, ≤3 levels), `all_paths/find/add_path/remove_path/rename`, `web_json(docs, books)` (per-node stats + doc/book payloads for the PWA). |
| `grove/classify.py` | The semantic layer. `TAXONOMY_SYSTEM` (bootstrap from a 60-doc sample), `CLASSIFY_SYSTEM` (12 docs/batch, `{"assignments":[{key,path}]}`), book grafting (15/batch). **Every assignment is validated against existing paths**; unknown → `unsorted` + warning. Persists `state/state.json`. LLM-less mode reuses the saved tree + previous paths. |
| `grove/lenses.py` | Pure functions over `(tree, docs, books)`: `gaps` (quoted-never-written, dangling refs, thin branches, stale docs), `oracle` (cross-branch rare-term bridges, no LLM), `reading` (books per branch, shelf coverage, suggest-next), `report_payload` (one JSON for both renderers). |
| `grove/webbuild.py` | Single-file PWA template → `site/index.html` + `site/data.js` (`window.GROVE_DATA`; no `fetch`, so `file://` works on iPhone). Four tabs, node select panel, doc search, KPI chips. |
| `grove/publish/publisher.py` | Static Blygger-0.3 publisher (see §5): transclusion baking, `[TK]` resolution, grove-report generator, manifest/feed/index/items/pins/pages, ledger-backed id stability. |
| `tests/test_units.py` | stdlib unittest: ids, tree, classify (LLM-less), lenses, publisher round-trip + spec shapes + transclusion baking, webbuild, demo pipeline, Goodreads parsing. |
| `verify.sh` | One-shot verification: compile → tests → demo in a temp dir → spec spot-checks on the emitted files. |

## 4. State files (all git-ignored, all rebuildable)

| File | Written by | Holds |
|---|---|---|
| `state/state.json` | `classify` | The tree, every doc with its `path`, every book with its `path`, warnings. **The single source of truth for the lenses.** |
| `state/ledger.json` | `publish` | `grove-report` → `{id, created, version, last_hash}`. Keeps the item id + version stable across runs; unchanged content republishes without a version bump. |
| `state/derived/tree.json` | `tree-export` | The editable tree (`tree-import` validates + adopts). |

## 5. The publisher, layer by layer (Blygger protocol v0.3)

Input to one `publish()` round is `report_payload(tree, docs, books)`.

1. **Render** `render_grove_report` → markdown: header + counts, densest branches, quoted-never-written
   (each with a `[TK]draft stub for quoted item {id}[/TK]` request), thin branches, oracle bridges,
   ungrafted books.
2. **Resolve `[TK]`** (`resolve_tk`): if `publish.autofill_tk` and an LLM is configured, each instruction is
   fulfilled (≤3 sentences, first person), recorded in `generated[]` as `{sources, model, at}`, and the
   fill text is wrapped in `<span class="blyg-tk-gen">` in the HTML. Otherwise instructions are stripped —
   **the instruction never publishes** (§5.7).
3. **Bake transclusions** (`render_thread`): `![[id]]` resolves local-then-imported docs; own-origin targets
   bake `blockquote.blyg-transclusion[data-blyg-id][data-blyg-version]`, remote targets add
   `data-blyg-origin`; partials (directive + attached blockquote) check the selection is a substring of the
   target text and bake `blyg-partial` + `selector.exact`; `[[id]]` becomes a silent absolute link;
   `![[id@vN]]` raises (spec-reserved). Unresolvable directives render inert + warn (documented deviation).
4. **Assemble the item** (`build_item`): full §5 document — `blyg:"0.3"`, ids, `created/updated`,
   `content_md/html/hash`, `media:[]`, `changelog`, `transclusions[]` (threads always), `generated[]` when present.
5. **Write the surfaces**: `items/{id}.json` (200-forever doc), `items/{id}/v{n}/v{n}.json` (reduced §8 pin,
   `pinned:true`, no changelog/page), `items/{id}/index.html` (permalink page + `<link rel=alternate>`),
   `items/index.json` (§6.2 object archive index), `blyg.json` (§6.1 manifest), `feed.xml` (§7 with
   `blyg:level`, `blyg:manifest`, per-version GUIDs, derived titles, `blyg:*` elements, `dc:creator`).

## 6. The four questions → the four lenses

| Your question | Lens | Mechanism |
|---|---|---|
| What is the grand scheme of things? | **Map** | `tree.web_json` — theme tree with doc/book counts per branch. |
| What is my mind telling me I can't fathom / am not writing? | **Gaps + Oracle** | Quoted-never-written ids (stub requests), dangling `[[refs]]`, thin branches, stale docs; rare-term bridges between branches (heuristic, no LLM). |
| What should I read based on my Goodreads list? | **Reading** | Books grafted onto branches; high-rated clusters suggest next reads; shelf coverage. |
| Where is my semantic layer? | **Layer** | The tree is data, not code: `tree-export` → edit → `tree-import` → `classify --refresh`. |

## 7. Generalisability (fresh clone → running in minutes)

1. `bash verify.sh` — proves the pipeline without any account, key, or data.
2. `python3 grove.py init` + edit `config.json` — point `sources` at *your* soils; pick *your* LLM
   (OpenAI / Anthropic / Mistral / local OpenAI-compatible).
3. `python3 grove.py all` — gather → classify → build-web → publish.
4. Serve `site/` and `blyg-out/` with any static server; open on the phone.

Failure posture: missing soil → warning; LLM down → previous assignments; unknown LLM path → `unsorted` +
warning; unresolvable directive → inert + warning. The tool degrades, it never dead-ends.

## 8. Review steps (how to check a change)

1. `bash verify.sh` must be green (compile + 17 tests + demo + spec spot-checks).
2. Run `python3 grove.py demo` and open `demo/site/index.html` — the four tabs must render.
3. `cat demo/blyg-out/blyg.json` — `"blyg":"0.3"`, `level:2`; `feed.xml` contains `<blyg:manifest>`.
4. Diff-review rule: anything touching `publisher.py` must keep the wire tokens verbatim
   (`blyg-transclusion`, `blyg-partial`, `blyg-tk-gen`, `blyg:{id}:v{n}`) — they are permanent spec surface.
5. Ownership review: `git log --author` should show only the repo owner; nothing is pushed to main without review
   without the owner's go.

## 9. Position vs the example repos

| Example repo | What it does | blyg-agora's difference |
|---|---|---|
| `philippnagel/blygs` (Explorer) | Read-only crawler + verifier across the network | We are **read+write**: a personal semantic layer that also *publishes* a spec blyg. |
| `florianlohse/blyg-obsidian` | Publishing pipe from one editor | We ingest **four soils** (incl. Logseq + Goodreads) and add the lens layer. |
| `mtravers/goddinpotty` | Logseq → static garden/blyg export | Export is one soil of a semantic layer, not the product. |
| `chrisbodhi/hugo-blyg` | Hugo adapter w/ ledger | Same ledger idea, independent implementation, plus lenses. |
| `blygger/blygger-studio` | Reference client | We target the same spec (0.3) with zero dependencies and the LLM layer on top. |

Unique kernel: **the tree is the user's, the classification is validated, the gaps feed the next blyg
post** — a writing tool that tells you what to write next, in the medium it writes into.
