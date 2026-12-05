"""Serve the admin dashboard on 127.0.0.1.
GET  /dashboard.json     rebuilt from telemetry + config + METRICS.md on every request (that is the sync)
POST /api/hyperparams    validated edit of tunables -> config.override.yaml + audit log
POST /api/kb/*, /api/chat  demo knowledge base (sample files + validated uploads) and chat; see rag/sandbox.py
Static files are an ALLOWLIST (index.html and js/*.js only), resolved after URL-decoding and normalization, so
telemetry/, sample/ and anything else under dashboard/ can't be reached by encoded, doubled-slash or ../ paths, for GET or HEAD.
The POST needs the per-run admin token that only same-origin GET /dashboard.json returns, and rejects foreign Origins.
Usage: serve_dashboard.py [--source auto|live|sample] [--port 8000]"""
import argparse
import hmac
import json
import posixpath
import secrets
import sys
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_dashboard_data import DASH, build  # noqa: E402
from rag import tunables  # noqa: E402
from rag.sandbox import Sandbox, UploadRejected  # noqa: E402

BODY_LIMITS = {"/api/hyperparams": 10_000, "/api/kb/upload": 450_000, "/api/kb/list": 1_000, "/api/kb/remove": 1_000,
               "/api/kb/reset": 1_000, "/api/kb/rebuild": 1_000, "/api/chat": 4_000}


def normalized_path(raw_path: str) -> str:
    """URL-decode once, then collapse //, /./ and /../ so every spelling of a path compares equal."""
    p = urllib.parse.unquote(urllib.parse.urlsplit(raw_path).path)
    return posixpath.normpath("/" + p.lstrip("/"))


def make_handler(dash: Path, source: str, allowed_origins: set, token: str, build_fn=build, sandbox=None):
    dash = dash.resolve()
    js_root = (dash / "js").resolve()

    def static_target(route: str) -> Path | None:
        if route in ("/", "/index.html"):
            t = dash / "index.html"
        elif route.startswith("/js/") and route.endswith(".js"):
            t = dash / route.lstrip("/")
        else:
            return None
        t = t.resolve()                       # follows symlinks; must still land in the allowed area
        ok = t.is_file() and (t == (dash / "index.html").resolve() or t.is_relative_to(js_root))
        return t if ok else None

    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(dash), **k)

        def _json(self, code: int, obj) -> None:
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _serve(self, head: bool):
            route = normalized_path(self.path)
            if route == "/dashboard.json" and not head:
                return self._json(200, {**build_fn(source), "admin_token": token})
            target = static_target(route)
            if target is None:
                return self.send_error(404)
            self.path = "/" + urllib.parse.quote(target.relative_to(dash).as_posix())   # clean, already-vetted path
            return super().do_HEAD() if head else super().do_GET()

        def do_GET(self):
            self._serve(head=False)

        def do_HEAD(self):
            self._serve(head=True)

        def _read_json(self, limit: int):
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > limit:
                self._json(413, {"ok": False, "errors": {"_": "bad body size"}})
                return None
            try:
                p = json.loads(self.rfile.read(n))
                if not isinstance(p, dict):
                    raise ValueError
                return p
            except ValueError:
                self._json(400, {"ok": False, "errors": {"_": "malformed JSON"}})
                return None

        def do_POST(self):
            route = normalized_path(self.path)
            if route not in BODY_LIMITS:
                return self.send_error(404)
            origin = self.headers.get("Origin")
            if origin is not None and origin not in allowed_origins:
                return self._json(403, {"ok": False, "errors": {"_": "origin not allowed"}})
            if not hmac.compare_digest(self.headers.get("X-Admin-Token", ""), token):
                return self._json(403, {"ok": False, "errors": {"_": "missing or invalid admin token; reload the page"}})
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self._json(415, {"ok": False, "errors": {"_": "expected application/json"}})
            p = self._read_json(BODY_LIMITS[route])
            if p is None:
                return
            if route == "/api/hyperparams":
                changes = p.get("changes", {})
                if not isinstance(changes, dict) or not isinstance(p.get("note", ""), str):
                    return self._json(400, {"ok": False, "errors": {"_": "malformed JSON"}})
                res = tunables.apply_changes(changes, p.get("note", ""), str(p.get("actor", "admin")), bool(p.get("reset")))
                return self._json(200 if res["ok"] else 422, res)
            if sandbox is None:
                return self._json(503, {"ok": False, "errors": {"_": "sandbox not enabled"}})
            try:
                if route == "/api/kb/list":
                    return self._json(200, {"ok": True, "docs": sandbox.documents(), "stack": sandbox.stack_info()})
                if route == "/api/kb/upload":
                    r = sandbox.add_upload(str(p.get("name", "")), p.get("text"))
                    return self._json(200, {"ok": True, **r, "docs": sandbox.documents(), "stack": sandbox.stack_info()})
                if route == "/api/kb/remove":
                    ok = sandbox.remove(str(p.get("name", "")))
                    return self._json(200 if ok else 404, {"ok": ok, "docs": sandbox.documents(), "stack": sandbox.stack_info()})
                if route == "/api/kb/reset":
                    sandbox.reset()
                    return self._json(200, {"ok": True, "docs": sandbox.documents(), "stack": sandbox.stack_info()})
                if route == "/api/kb/rebuild":
                    r = sandbox.rebuild()
                    return self._json(200, {"ok": True, **r, "docs": sandbox.documents(), "stack": sandbox.stack_info()})
                if route == "/api/chat":
                    return self._json(200, {"ok": True, **sandbox.ask(str(p.get("question", "")), str(p.get("role", "support_agent")))})
            except UploadRejected as e:
                return self._json(422, {"ok": False, "errors": {"_": str(e)}})
            except PermissionError as e:
                return self._json(429, {"ok": False, "errors": {"_": str(e)}})
            except ValueError as e:
                return self._json(400, {"ok": False, "errors": {"_": str(e)}})

        def log_message(self, *a):  # quiet
            pass

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="auto", choices=["auto", "live", "sample"])
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    origins = {f"http://127.0.0.1:{args.port}", f"http://localhost:{args.port}"}
    handler = make_handler(DASH, args.source, origins, secrets.token_urlsafe(24), sandbox=Sandbox())
    print(f"Dashboard: http://127.0.0.1:{args.port}  (source={args.source})")
    ThreadingHTTPServer(("127.0.0.1", args.port), handler).serve_forever()


if __name__ == "__main__":
    main()
