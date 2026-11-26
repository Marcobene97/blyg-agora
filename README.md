# blyg-agora — “The Grove”

A **tree-shaped semantic layer over your own corpus** (blygs + Logseq + blogs + Goodreads), built for the
[Blygger Hackathon 2026](https://protocol-institute.org/events/blygger-hackathon-2026/).

One pipeline, four lenses, one published blyg:

| Lens | Question it answers |
|---|---|
| **Map** | What is the grand scheme of things? — the whole corpus as a theme tree with counts. |
| **Gaps** | What is my mind telling me I’m not writing down? — quoted-never-written ids, dangling `[[refs]]`, thin branches, stale docs, cross-branch bridges (oracle). |
| **Reading** | What should I read next? — your Goodreads list grafted onto the branches that match your notes. |
| **Layer** | Where is the semantic layer? — the editable tree itself: export → edit JSON → import → reclassify. |

Zero runtime dependencies: **Python 3.10+ stdlib only**, vanilla-JS PWA, static files.
**Bring your own LLM** — ChatGPT, Claude, Mistral, or a local model — anything speaking the OpenAI or
Anthropic wire format. Without any LLM the pipeline still runs (`demo`, saved state, hand-edited trees).

## Quickstart (60 seconds, no keys)

```bash
bash verify.sh                   # tests + demo + spec spot-checks
python3 grove.py demo            # LLM-less end-to-end run on a generated sample corpus
open demo/site/index.html        # the PWA (works from file:// on iPhone)
```

## Connect it to your own corpus + your own LLM

```bash
python3 grove.py init            # writes config.json from config.example.json
# edit config.json:
#   llm      -> pick ONE of the examples below (or any OpenAI-compatible server)
#   sources  -> blyg origins, Logseq dir, blog dirs, Goodreads CSV
#   blyg     -> your origin/title/handle
python3 grove.py gather          # ingest everything; failures are warnings, not crashes
python3 grove.py classify        # your LLM builds the taxonomy + assigns every doc/book
python3 grove.py build-web       # site/index.html + data.js (offline PWA)
python3 grove.py publish         # static spec-compliant blyg in blyg-out/
python3 grove.py all             # or all four at once
```

### LLM examples (all config-only — no code changes)

| Provider | `llm` block |
|---|---|
| **ChatGPT / OpenAI** | `{"provider":"openai","model":"gpt-4o-mini","api_key_env":"OPENAI_API_KEY","temperature":0.2}` (`base_url` optional) |
| **Claude / Anthropic** | `{"provider":"anthropic","model":"claude-sonnet-4-5","api_key_env":"ANTHROPIC_API_KEY","temperature":0.2}` |
| **Mistral** | `{"provider":"mistral","model":"mistral-large-latest","api_key_env":"MISTRAL_API_KEY","temperature":0.2}` |
| **Local: Ollama / LM Studio / llama.cpp / vLLM** | `{"provider":"","base_url":"http://localhost:11434/v1","model":"llama3.2","api_key_env":"","temperature":0.2}` |

API keys are read from your environment (`api_key_env`), never stored in config or state.
Every LLM output is validated against the tree — unknown paths fall back to `unsorted` with a warning,
so a hallucinating model can never corrupt the semantic layer. No LLM configured? `classify` reuses the
saved tree and previous assignments, and `--tree-file` / `tree-import` give you the fully manual path.

## CLI

| Command | What it does |
|---|---|
| `init` | Create `config.json` from the template. |
| `gather` | Ingest configured soils (blyg origins, Logseq, blog dirs). Keeps prior assignments. |
| `classify [--refresh] [--tree-file T]` | Taxonomy bootstrap + doc/book assignment. `--tree-file` adopts a hand-edited tree (manual Layer workflow). Without a live LLM it reuses the saved tree and previous assignments. |
| `gaps` `oracle` `read` | Print the lenses in the terminal. |
| `tree-export` / `tree-import FILE` | Edit the tree by hand: export `state/derived/tree.json`, edit, import, reclassify. |
| `build-web` | Build the single-page PWA (`site/index.html` + `site/data.js`; no fetch, so `file://` works on iPhone). |
| `publish [--no-pin]` | Publish the **grove report** thread as a static Blygger-0.3 blyg (`blyg-out/`): `blyg.json`, `feed.xml`, `items/index.json`, `items/{id}.json`, per-version pins, page HTML. Ledger keeps ids stable; unchanged content republishes without a version bump. |
| `all` | gather → classify → build-web → publish. |
| `demo` | Generated sample corpus + hand-made tree, full run, no LLM, no network. |
| `verify.sh` | Tests + demo + spec spot-checks in one command. |

## Spec compliance (Blygger protocol v0.3, level 2)

Implements [blygger/blygger-spec](https://github.com/blygger/blygger-spec) `docs/protocol-v0.3.md`:

- `blyg.json` manifest: `"blyg": "0.3"`, `level: 2`, `generator`, `generator_url`, `feed`, `items`, `author`, `updated`.
- `feed.xml`: RSS 2.0 + `blyg:` namespace, `<blyg:level>`, `<blyg:manifest>` upgrade hook, per-version GUIDs
  `blyg:{id}:v{n}`, derived `<title>` (`note — excerpt`), `<blyg:id/kind/version/created/item>`, `<dc:creator>`.
- `items/index.json`: the lossless archive index — one object per item ever published, `updated` descending.
- Item docs: Crockford-base32 26-char ids (no `i/l/o/u`), `created`/`updated`, `content_hash` = `sha256:` of
  `content_md`, `media: []`, `changelog`, threads always carry `transclusions[]`.
- Transclusions `![[id]]` (whole + partial with blockquote selection + substring check) bake
  `blockquote.blyg-transclusion[data-blyg-id][data-blyg-version]` (`data-blyg-origin` only for remote
  targets, `blyg-partial` + `selector.exact` for partials); `[[id]]` renders as a silent link; `![[id@vN]]`
  is rejected per spec.
- `[TK]instruction[/TK]`: the instruction never publishes — stripped, or LLM-autofilled with the text
  wrapped in `blyg-tk-gen` spans and disclosed via `generated[]` (`sources`, `model`, `at`).
- Pins are reduced, irrevocable version documents at `items/{id}/v{n}.json` — no changelog, no page, `pinned: true`.
- Documented deviation: the spec makes an unresolvable directive a *publish error*; blyg-agora instead
  renders it inert (`<code>`), warns on stdout, and publishes — first runs of a fresh clone never hard-fail.

## iPhone

`site/index.html` loads everything from `data.js` (no `fetch`), so you can open it straight from Files,
AirDrop the `site/` folder, or serve it:

```bash
python3 -m http.server -d demo/site 8001
```

Add to Home Screen for a fullscreen PWA. The published blyg serves the same way from `blyg-out/`.

## How it ties together

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (and the visual [architecture.html](architecture.html)) —
soils → ingest → classify → state.json → lenses → PWA + publisher → a published blyg that re-ingests as a soil.

## Layout

```
grove.py            entry point (shim)
grove/
  cli.py            commands
  config.py         config + env overrides
  model.py ids.py   Doc/Book, Crockford ids, sha256 hashes
  llm.py            OpenAI + Anthropic + Mistral + local, stdlib urllib only
  blyg_client.py    reads any blyg origin (file:// or http)
  ingest/           logseq, blog dirs, goodreads CSV
  tree.py classify.py  theme tree + LLM semantic layer (validated)
  lenses.py         map / gaps / oracle / reading payloads
  webbuild.py       single-file PWA builder
  publish/          static Blygger-0.3 publisher + grove-report generator
tests/ verify.sh    stdlib unittest + one-shot verification
architecture.html docs/ARCHITECTURE.md
```

## Self-demonstrating loop

Every `publish` writes a grove-report **thread** generated from your own corpus — densest branches,
quoted-not-written stub requests (`[TK]`), thin branches, cross-branch bridges, ungrafted books.
The repo’s blyg is itself the demo of the tool the repo builds — and `blyg-out/` can be listed as a
`blyg_origins` soil of its own config, closing the loop.
