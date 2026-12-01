"""Loopback-only static server for the Headline Avenue development frontend."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
import os

ROOT = Path(__file__).resolve().parent
PUBLIC_FILES = frozenset("""
404.html app.html index.html contact.html data-deletion.html privacy.html terms.html
app.css styles.css editorial-intelligence.css app.js app-core.js auth.js
runtime-config.js script.js real-stories.js real-sources.js session-persistence.js
story-intelligence.js editorial-intelligence.js editorial-gating.js editorial-restore.js
story-pack-sync.js publish-bridge.js publish-recovery-v2.js publish-pipeline.js
publish-accounts.js assets/headline-avenue-logo.png
tiktokIKeDCGnNoBwEWlnxCDTT5CJUfsQJNkie.txt
""".split())


class PublicFrontendHandler(SimpleHTTPRequestHandler):
    public_root = ROOT

    def send_head(self):
        # Reject foreign Host values (including DNS-rebinding hostnames).
        if self.headers.get("Host", "").lower() not in {
            "localhost:5500", "127.0.0.1:5500"
        }:
            self.send_error(403)
            return None
        try:
            path = unquote(urlsplit(self.path).path, errors="strict")
        except (ValueError, UnicodeError):
            self.send_error(400)
            return None
        name = "index.html" if path == "/" else path.removeprefix("/")
        if not path.startswith("/") or name not in PUBLIC_FILES:
            self.send_error(404)
            return None

        root = self.public_root.resolve()
        candidate = root / name
        try:
            # Do not follow links to private data or serve any directory.
            if candidate.resolve() != candidate or not candidate.is_file():
                self.send_error(404)
                return None
            file = candidate.open("rb")
        except (OSError, RuntimeError):
            self.send_error(404)
            return None

        try:
            self.send_response(200)
            self.send_header("Content-Type", self.guess_type(str(candidate)))
            self.send_header("Content-Length", str(os.fstat(file.fileno()).st_size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return file
        except BaseException:
            file.close()
            raise


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 5500), PublicFrontendHandler) as server:
        print("Headline Avenue frontend: http://localhost:5500/app.html", flush=True)
        server.serve_forever()
