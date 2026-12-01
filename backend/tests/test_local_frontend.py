"""Exercise the real local frontend HTTP handler without using real secrets."""
import importlib.util
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

module_path = Path(__file__).resolve().parents[2] / "local_frontend.py"
spec = importlib.util.spec_from_file_location("local_frontend", module_path)
frontend = importlib.util.module_from_spec(spec)
spec.loader.exec_module(frontend)


@pytest.fixture
def frontend_server(tmp_path):
    (tmp_path / "backend" / "data" / "uploads").mkdir(parents=True)
    (tmp_path / ".git").mkdir()
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("public index", encoding="utf-8")
    (tmp_path / "app.html").write_text("public app", encoding="utf-8")
    (tmp_path / "app.js").write_text("public js", encoding="utf-8")
    (tmp_path / "assets" / "headline-avenue-logo.png").write_bytes(b"public image")
    for name in (".env", "backend/.env", "backend/local.db",
                 "backend/data/uploads/private.mp4", ".git/config", "assets/.env"):
        (tmp_path / name).write_text("fake secret", encoding="utf-8")

    class Handler(frontend.PublicFrontendHandler):
        public_root = tmp_path.resolve()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def request(path, method="GET", host="localhost:5500"):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        try:
            conn.request(method, path, headers={"Host": host})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    try:
        yield request
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_public_pages_and_assets(frontend_server):
    for path, body in (("/", b"public index"), ("/app.html", b"public app"),
                       ("/app.js?v=123", b"public js"),
                       ("/assets/headline-avenue-logo.png", b"public image")):
        assert frontend_server(path) == (200, body)


@pytest.mark.parametrize("path", [
    "/backend/.env", "/.env", "/backend/local.db",
    "/backend/data/uploads/private.mp4", "/.git/config", "/assets/.env",
    "/backend/", "/assets/", "/%62ackend/%2eenv",
    "/assets/../backend/.env", "/assets/%2e%2e%2fbackend%2f.env",
    "/backend%5c.env", "/app.html:secret", "/BACKEND/.env",
    "/local_frontend.py", "/start-headline-avenue.ps1",
])
def test_private_paths_blocked(frontend_server, path):
    for method in ("GET", "HEAD"):
        status, body = frontend_server(path, method=method)
        assert status == 404
        assert b"fake secret" not in body


def test_untrusted_host_blocked(frontend_server):
    assert frontend_server("/app.html", host="example.org")[0] == 403
