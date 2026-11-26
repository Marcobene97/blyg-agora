"""Grove's local server: the app in web/, a small JSON API, nothing else.

Listens on 127.0.0.1 only. Your data lives in ~/.local/share/grove (or $GROVE_DATA).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import threading
import time
from datetime import date as Date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import library
from .brain import CLOUD, Model, ModelError, detect_local
from .grow import grow

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
EXAMPLES = ROOT / "examples"
DATA = Path(os.environ.get("GROVE_DATA") or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "grove")
IDLE_MINUTES = float(os.environ.get("GROVE_IDLE_MINUTES", "15"))
MAX_BODY = 64 * 1024 * 1024
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".json": "application/json", ".png": "image/png", ".woff2": "font/woff2"}


class Store:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o700)

    def load(self, name: str, default):
        try:
            return json.loads((self.root / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def save(self, name: str, data) -> None:
        tmp = self.root / f".{name}.json.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.root / f"{name}.json")

    def clear(self) -> None:
        for p in self.root.glob("*.json"):
            p.unlink()


class App:
    def __init__(self, data_dir: Path = DATA):
        self.store = Store(data_dir)
        self.job = {"running": False, "stage": "", "done": 0, "total": 0, "error": ""}
        self.lock = threading.Lock()
        self.last_seen = time.time()

    # ---- model settings; keys are kept apart from everything else
    def model(self) -> Model:
        settings = self.store.load("settings", {})
        provider = settings.get("provider", "none")
        key = self.store.load("secrets", {}).get(provider) or os.environ.get(f"{provider.upper()}_API_KEY", "")
        return Model(settings, key)

    def models(self) -> dict:
        settings = self.store.load("settings", {})
        secrets = self.store.load("secrets", {})
        return {"local": detect_local(), "settings": settings,
                "keys": {p: bool(secrets.get(p) or os.environ.get(f"{p.upper()}_API_KEY")) for p in CLOUD}}

    def save_settings(self, body: dict) -> dict:
        provider = body.get("provider") if body.get("provider") in ("local", "openai", "anthropic", "none") else "none"
        settings = {"provider": provider, "base_url": str(body.get("base_url", ""))[:200],
                    "model": str(body.get("model", ""))[:120], "allow_cloud": bool(body.get("allow_cloud"))}
        self.store.save("settings", settings)
        if body.get("api_key"):
            secrets = self.store.load("secrets", {})
            secrets[provider] = str(body["api_key"]).strip()
            self.store.save("secrets", secrets)
        if not body.get("test"):
            return {"ok": True}
        model = self.model()
        if not model.available:
            return {"ok": provider == "none", "error": "" if provider == "none" else "This model is not usable yet."}
        try:
            model.chat_json("You check connections.", 'Reply with {"ok": true}.')
            return {"ok": True}
        except ModelError as e:
            return {"ok": False, "error": str(e)}

    # ---- the library
    def library(self) -> dict:
        return self.store.load("library", {"notes": [], "books": []})

    def import_files(self, body: dict) -> dict:
        lib = self.library()
        if lib.get("sample"):
            lib = {"notes": [], "books": []}
        files = body.get("files") or []
        if files:
            notes = library.parse_notes(files)
            roots = {str(f.get("path", "")).split("/")[0] for f in files}
            lib["notes"] = [n for n in lib["notes"] if n.get("root") not in roots]
            for n in notes:
                n["root"] = n["path"].split("/")[0]
            lib["notes"] += notes
        if body.get("goodreads"):
            lib["books"] = library.parse_goodreads(str(body["goodreads"]))
        self.store.save("library", lib)
        return self.summary(lib)

    def import_blyg(self, url: str) -> dict:
        notes = library.fetch_blyg(url)
        if not notes:
            raise ValueError("No readable items at that address.")
        lib = self.library()
        if lib.get("sample"):
            lib = {"notes": [], "books": []}
        root = f"blyg:{url.strip().rstrip('/')}"
        for n in notes:
            n["root"] = root
        lib["notes"] = [n for n in lib["notes"] if n.get("root") != root] + notes
        self.store.save("library", lib)
        return self.summary(lib)

    def load_sample(self) -> dict:
        files = [{"path": "sample/" + p.relative_to(EXAMPLES / "notes").as_posix(), "text": p.read_text(encoding="utf-8")}
                 for p in sorted((EXAMPLES / "notes").rglob("*.md"))]
        notes = library.parse_notes(files)
        books = library.parse_goodreads((EXAMPLES / "goodreads.csv").read_text(encoding="utf-8"))
        # shift the sample's dates so its newest note is today and momentum reads naturally
        newest = max(n["date"] for n in notes if n["date"])
        shift = Date.fromisoformat(library.today()) - Date.fromisoformat(newest)
        for x in notes + books:
            if x["date"]:
                x["date"] = (Date.fromisoformat(x["date"]) + shift).isoformat()
        lib = {"notes": notes, "books": books, "sample": True,
               "sample_themes": json.loads((EXAMPLES / "themes.json").read_text(encoding="utf-8"))}
        self.store.save("library", lib)
        return self.summary(lib)

    @staticmethod
    def summary(lib: dict) -> dict:
        roots = sorted({n.get("root", "") for n in lib.get("notes", [])} - {""})
        return {"notes": len(lib.get("notes", [])), "books": len(lib.get("books", [])),
                "sources": roots, "sample": bool(lib.get("sample"))}

    # ---- growing runs in the background; the page polls /api/progress
    def start_grow(self, rethink: bool) -> bool:
        with self.lock:
            if self.job["running"]:
                return False
            self.job = {"running": True, "stage": "Starting", "done": 0, "total": 0, "error": ""}
        threading.Thread(target=self._grow, args=(rethink,), daemon=True).start()
        return True

    def _grow(self, rethink: bool) -> None:
        def progress(stage, done=0, total=0):
            self.job.update(stage=stage, done=done, total=total)
        try:
            grow(self.library(), self.model(), self.store, library.today(), rethink=rethink, progress=progress)
            self.job.update(stage="Done")
        except (ModelError, ValueError) as e:
            self.job.update(error=str(e))
        except Exception as e:  # keep the server alive and tell the page what happened
            self.job.update(error=f"Something went wrong while growing: {e}")
        finally:
            self.job["running"] = False

    def state(self) -> dict:
        grove_data = self.store.load("grove", None)
        return {"library": self.summary(self.library()), "has_grove": grove_data is not None,
                "model": self.store.load("settings", {"provider": "none"}).get("provider", "none")}


def _importmap_hash() -> str:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    m = re.search(r'<script type="importmap">(.*?)</script>', html, re.S)
    return "'sha256-" + base64.b64encode(hashlib.sha256(m.group(1).encode()).digest()).decode() + "'" if m else ""


def make_handler(app: App, port: int):
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    csp = ("default-src 'self'; script-src 'self' " + _importmap_hash() + "; style-src 'self' 'unsafe-inline'; "
           "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")

    class Handler(BaseHTTPRequestHandler):
        server_version = "grove"

        def log_message(self, format, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data, code: int = 200):
            self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json")

        def _guard(self, post: bool) -> bool:
            app.last_seen = time.time()
            if self.headers.get("Host") not in allowed_hosts:
                self._json({"error": "forbidden"}, 403)
                return False
            if post:
                origin = self.headers.get("Origin")
                if self.headers.get("X-Grove") != "1" or (origin and origin.split("//", 1)[-1] not in allowed_hosts):
                    self._json({"error": "forbidden"}, 403)
                    return False
            return True

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValueError("That upload is too large.")
            data = json.loads(self.rfile.read(length) or b"{}")
            return data if isinstance(data, dict) else {}

        def do_GET(self):
            if not self._guard(post=False):
                return
            path = self.path.split("?", 1)[0]
            routes = {"/api/state": app.state, "/api/models": app.models, "/api/progress": lambda: app.job,
                      "/api/grove": lambda: app.store.load("grove", None), "/api/ping": lambda: {"ok": True}}
            if path in routes:
                return self._json(routes[path]())
            target = (WEB / ("index.html" if path in ("/", "") else path.lstrip("/"))).resolve()
            if not target.is_file() or WEB.resolve() not in target.parents:
                return self._send(404, b"not found", "text/plain")
            extra = {"Content-Security-Policy": csp} if target.suffix == ".html" else {}
            self._send(200, target.read_bytes(), TYPES.get(target.suffix, "application/octet-stream"), extra)

        def do_POST(self):
            if not self._guard(post=True):
                return
            path = self.path.split("?", 1)[0]
            try:
                body = self._body()
                if path == "/api/import":
                    return self._json(app.import_files(body))
                if path == "/api/blyg":
                    return self._json(app.import_blyg(str(body.get("url", ""))))
                if path == "/api/sample":
                    return self._json(app.load_sample())
                if path == "/api/settings":
                    return self._json(app.save_settings(body))
                if path == "/api/grow":
                    started = app.start_grow(bool(body.get("rethink")))
                    return self._json({"started": started}, 202 if started else 409)
                if path == "/api/reset":
                    app.store.clear()
                    return self._json({"ok": True})
                self._json({"error": "not found"}, 404)
            except (ValueError, OSError) as e:
                self._json({"error": str(e)}, 400)

    return Handler


def serve(port: int = 0) -> None:
    app = App()
    start = port or int(os.environ.get("GROVE_PORT", "7878"))
    for candidate in range(start, start + 20):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", candidate), make_handler(app, candidate))
            break
        except OSError:
            continue
    else:
        sys.exit("grove: no free port near %d" % start)
    port = httpd.server_address[1]
    app.store.save("server", {"port": port, "pid": os.getpid()})

    def watchdog():
        while IDLE_MINUTES > 0:
            time.sleep(30)
            if not app.job["running"] and time.time() - app.last_seen > IDLE_MINUTES * 60:
                httpd.shutdown()
                return
    threading.Thread(target=watchdog, daemon=True).start()
    print(f"Grove is running at http://127.0.0.1:{port}/", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        (app.store.root / "server.json").unlink(missing_ok=True)
