"""The dashboard server must serve only index.html and js/*.js. Every URL spelling that normalizes into telemetry/,
sample/ or anywhere else must 404, for GET and HEAD, and the admin POST must reject unauthenticated callers."""
import http.client
import threading
from http.server import ThreadingHTTPServer

import pytest

from serve_dashboard import make_handler, normalized_path

SECRET = "SECRET-PHI-LINE"


@pytest.fixture
def server(tmp_path):
    (tmp_path / "js").mkdir()
    (tmp_path / "telemetry").mkdir()
    (tmp_path / "sample").mkdir()
    (tmp_path / "index.html").write_text("<html>ok</html>")
    (tmp_path / "js" / "app.js").write_text("// app")
    (tmp_path / "js" / "notes.txt").write_text("not js")
    (tmp_path / "telemetry" / "query_log.jsonl").write_text(SECRET)
    (tmp_path / "sample" / "query_log.jsonl").write_text(SECRET)
    (tmp_path.parent / "outside.txt").write_text(SECRET)
    (tmp_path / "js" / "link.js").symlink_to(tmp_path / "telemetry" / "query_log.jsonl")
    h = make_handler(tmp_path, "sample", {"http://127.0.0.1:1"}, "tok", build_fn=lambda s: {"source": s})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def fetch(port, method, path, **kw):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, **kw)
    r = c.getresponse()
    return r.status, r.read()


def test_allowed_files_are_served(server):
    for p in ("/", "/index.html", "/js/app.js", "/index.html?x=1"):
        status, _ = fetch(server, "GET", p)
        assert status == 200, p
    assert fetch(server, "GET", "/dashboard.json")[0] == 200


BYPASSES = [
    "/telemetry/query_log.jsonl", "/%74elemetry/query_log.jsonl", "//telemetry/query_log.jsonl", "/./telemetry/query_log.jsonl",
    "/js/../telemetry/query_log.jsonl", "/js/%2e%2e/telemetry/query_log.jsonl", "/js/%252e%252e/telemetry/query_log.jsonl",
    "/sample/query_log.jsonl", "/%73ample/query_log.jsonl", "/js/..%2ftelemetry/query_log.jsonl", "/..%2foutside.txt",
    "/js/link.js",            # symlink pointing at telemetry
    "/js/notes.txt", "/telemetry/", "/js/", "/dashboard.json/../telemetry/query_log.jsonl",
]


@pytest.mark.parametrize("method", ["GET", "HEAD"])
@pytest.mark.parametrize("path", BYPASSES)
def test_raw_logs_are_never_served(server, method, path):
    status, body = fetch(server, method, path)
    assert status in (404, 301, 400) and SECRET.encode() not in body, (method, path, status)
    assert status != 200


def test_admin_post_requires_token_and_origin(server):
    hdr = {"Content-Type": "application/json"}
    assert fetch(server, "POST", "/api/hyperparams", body="{}", headers=hdr)[0] == 403
    assert fetch(server, "POST", "/api/hyperparams", body="{}", headers={**hdr, "X-Admin-Token": "tok", "Origin": "http://evil.example"})[0] == 403
    assert fetch(server, "POST", "/%61pi/hyperparams", body="{}", headers={**hdr, "X-Admin-Token": "tok"})[0] in (404, 422, 200)   # normalized, never a bypass


def test_normalized_path():
    assert normalized_path("/%74elemetry/../js//./app.js?x") == "/js/app.js"


def test_corrupt_log_line_does_not_break_the_build(tmp_path):
    from build_dashboard_data import read_jsonl
    f = tmp_path / "q.jsonl"
    f.write_text('{"a": 1}\nnot json at all\n{"a": 2}\n{"a": 3')       # last line torn mid-write
    assert [r["a"] for r in read_jsonl(f)] == [1, 2]


# ---------------------------------------------------------------- sandbox endpoints
import json  # noqa: E402

from rag.sandbox import Sandbox  # noqa: E402

DOC = "---\ndoc_id: api_doc\nversion: 1\n---\n# Api Doc\n\n## Valet\nValet parking costs $12.\n"


@pytest.fixture
def api(tmp_path, monkeypatch):
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    (tmp_path / "js").mkdir()
    (tmp_path / "index.html").write_text("ok")
    box = Sandbox(upload_dir=tmp_path / "up")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(tmp_path, "sample", {"http://127.0.0.1:1"}, "tok", build_fn=lambda s: {}, sandbox=box))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def post(port, path, body, token="tok", origin=None, raw=None):
    h = {"Content-Type": "application/json", "X-Admin-Token": token}
    if origin:
        h["Origin"] = origin
    status, data = fetch(port, "POST", path, body=raw if raw is not None else json.dumps(body), headers=h)
    return status, json.loads(data)


@pytest.mark.parametrize("path", ["/api/kb/list", "/api/kb/upload", "/api/kb/remove", "/api/kb/reset", "/api/kb/rebuild", "/api/chat"])
def test_every_sandbox_endpoint_requires_the_token_and_a_local_origin(api, path):
    assert post(api, path, {}, token="wrong")[0] == 403
    assert post(api, path, {}, token="", )[0] == 403
    assert post(api, path, {}, origin="http://evil.example")[0] == 403


def test_upload_chat_and_remove_over_http(api):
    s, r = post(api, "/api/kb/upload", {"name": "api_doc.md", "text": DOC})
    assert s == 200 and r["ok"] and any(d["name"] == "api_doc.md" for d in r["docs"])
    s, r = post(api, "/api/chat", {"question": "How much does valet parking cost?", "role": "support_agent"})
    assert s == 200 and r["ok"] and any(x["doc_id"] == "api_doc" for x in r["sources"])
    s, r = post(api, "/api/kb/remove", {"name": "api_doc.md"})
    assert s == 200 and not any(d["name"] == "api_doc.md" for d in r["docs"])
    assert post(api, "/api/kb/remove", {"name": "api_doc.md"})[0] == 404


def test_bad_uploads_and_questions_get_clear_errors_not_500s(api):
    assert post(api, "/api/kb/upload", {"name": "../x.md", "text": DOC})[0] == 422
    assert post(api, "/api/kb/upload", {"name": "x.md", "text": "SSN 123-45-6789"})[0] == 422
    assert post(api, "/api/kb/upload", {"name": "x.md", "text": 12345})[0] == 422
    assert post(api, "/api/kb/upload", {"name": "x.md"})[0] == 422
    assert post(api, "/api/chat", {"question": ""})[0] == 400
    assert post(api, "/api/chat", {"question": "hi", "role": "root"})[0] == 400
    assert post(api, "/api/chat", None, raw="not json")[0] == 400
    assert post(api, "/api/chat", None, raw="[1,2]")[0] == 400
    assert post(api, "/api/chat", {"question": "x" * 5000})[0] == 413           # per-route body cap
    assert post(api, "/api/kb/upload", {"name": "x.md", "text": "y" * 460_000})[0] == 413
    assert fetch(api, "POST", "/api/nope", body="{}", headers={"Content-Type": "application/json", "X-Admin-Token": "tok"})[0] == 404


def test_emergency_question_over_http_is_escalated(api):
    s, r = post(api, "/api/chat", {"question": "I want to kill myself"})
    assert s == 200 and r["mode"] == "safety" and r["escalated"]


def test_changelog_parser_and_registry_loader(tmp_path):
    from build_dashboard_data import parse_changelog
    md = tmp_path / "C.md"
    md.write_text("# Changelog\n\n## v2 - 2026-12-01\nSecond release.\n\n**Added**\n- `Thing` one\n- Thing two\n\n**Fixed**\n- Bug\n\n## v1\nFirst.\n\n**Included**\n- A\n")
    out = parse_changelog(md)
    assert [c["version"] for c in out] == ["v2", "v1"] and out[0]["date"] == "2026-12-01" and out[1]["date"] is None
    assert out[0]["summary"] == "Second release." and [s["title"] for s in out[0]["sections"]] == ["Added", "Fixed"]
    assert out[0]["sections"][0]["items"] == ["Thing one", "Thing two"]
