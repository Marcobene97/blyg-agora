# Grove

A reader for [Blygger](https://blygger.org/) that shows the shape of your thinking. Point Grove at your
blyg (and, if you like, your notes folder and Goodreads list) and it grows everything into a 3D tree of
themes, in layers:

- **L0 · You**, at the core
- **L1 · Themes**: the handful of big subjects you keep coming back to
- **L2 · Threads**: the narrower lines of thought inside each theme
- **L3 · Notes & books**: every item as a point of light, every book as a crystal

Arcs over the tree are **bridges**, where your writing connects two themes. On the outer ring sit the
**other blygs you quote**, tied to the themes where you quote them: your corner of the Blygger network.

Built for the [Blygger Hackathon 2026](https://protocol-institute.org/events/blygger-hackathon-2026/).

## Install (Linux)

```bash
git clone https://github.com/Marcobene97/blyg-agora.git
cd blyg-agora
./install.sh
```

The installer downloads the 3D library (checked against a pinned hash), looks for a model on your
computer, and adds **Grove** to your applications menu. After that you never need the terminal: open
Grove from the menu like any other app.

You need Python 3.10 or newer, which most Linux systems already have.

## Using it

1. **Your writing.** Enter your blyg's address. Grove reads it over the protocol: `blyg.json`, the
   archive index, then every item, including the transclusions that quote other blygs. You can also
   drop a folder of markdown notes (Obsidian, Logseq or plain `.md`).
2. **Your reading** (optional). Your Goodreads export: My Books → Import and export → Export library.
3. **Who sorts it.**
   - A model on this computer (Ollama, LM Studio, llama.cpp). Private: nothing leaves the machine.
   - OpenAI or Anthropic, if you give a key and agree to send titles and short excerpts.
   - No model: a rough grouping by your own tags, folders or recurring words.
4. Press **Grow**.

Not ready to add your own? **Explore a sample grove** shows the same view with invented notes.

## Reading the tree

| What you see | What it means |
|---|---|
| Size of a theme | how much you have written on it |
| Brightness | how recently you wrote on it; faded themes have gone quiet |
| Solid / hollow crystals | books you have read / books on your to-read shelf |
| Arcs between themes | items that link the two themes, or sit in both |
| Violet crystals on the outer ring | other blygs your writing quotes or answers |

Along the bottom, Grove lists a few plain observations, each one a count you can check: where most of
your writing sits, what you are focused on now, what has gone quiet, which blygs you quote most, where you
read more than you write, and which book from your own to-read shelf fits where your thinking is heading.
It never invents recommendations or summaries.

Click anything to focus it. Drag to orbit, scroll to zoom, switch layers on and off on the left.

## Back to your blyg

Every theme has **Copy as blyg post**: a draft that names the theme and its threads and quotes your own
items with the protocol's `![[id]]` transclusion directive. Paste it into your blyg client and publish;
the client bakes the quotes in.

## Privacy

Grove runs a small server on `127.0.0.1` only and keeps its data in `~/.local/share/grove`. It reads your
files and your blyg, never changes them. With a local model or no model, nothing leaves your computer.
Settings → Delete all Grove data removes everything it stored.

## Uninstall

```bash
./install.sh --uninstall
```

## How it is built

```
install.sh        one-time setup
grove.sh          what the menu entry runs: starts the server, opens the window
grove/            Python standard library only
  library.py      reads blygs, markdown notes and Goodreads exports
  brain.py        talks to a local or cloud model
  grow.py         builds the theme tree, places every item, measures the signals
  server.py       local web server and JSON API
web/              the app: three.js scene and interface
examples/         the sample grove (invented notes and books)
tests/            python3 -m unittest
```

Re-growing keeps your themes and only asks the model about new or changed items, so the tree stays stable
from one day to the next. Settings → Rethink my themes starts it over.

## License

MIT
