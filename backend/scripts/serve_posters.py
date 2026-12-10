"""Serve ONLY the poster images, for a temporary public tunnel (Instagram / Facebook download images themselves).

    python scripts/serve_posters.py [--port 8099] [--dir <POSTER_UPLOAD_DIR>]

Put a tunnel in front of this port (for example `cloudflared tunnel --url http://127.0.0.1:8099`) and set
    PUBLIC_MEDIA_BASE_URL=https://<tunnel-host>/static
so a poster is fetched from  https://<tunnel-host>/static/posters/<file>.

Why a separate server and not the API: the tunnel then exposes nothing but the poster files. It answers
GET/HEAD for  /static/posters/<name>.(png|jpg|jpeg|webp)  only, with no directory listing, no path traversal
and no other route; it binds to 127.0.0.1 so only the tunnel process can reach it.
"""
from __future__ import annotations

import argparse
import mimetypes
import re
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ALLOWED = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.(png|jpe?g|webp)$", re.IGNORECASE)
PREFIX = "/static/posters/"


def make_handler(directory: Path):
    root = directory.resolve()

    class Handler(BaseHTTPRequestHandler):
        server_version = "poster-server"
        sys_version = ""

        def _target(self) -> Path | None:
            path = unquote(urlparse(self.path).path)
            if not path.startswith(PREFIX):
                return None
            name = path[len(PREFIX):]
            if not ALLOWED.match(name):          # also rejects '/', '..', backslashes and hidden files
                return None
            candidate = (root / name).resolve()
            if candidate.parent != root or not candidate.is_file():
                return None
            return candidate

        def _send(self, head_only: bool) -> None:
            target = self._target()
            if target is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mimetypes.guess_type(target.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=300")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if not head_only:
                self.wfile.write(data)

        def do_GET(self) -> None:                # noqa: N802
            self._send(head_only=False)

        def do_HEAD(self) -> None:               # noqa: N802
            self._send(head_only=True)

        def _refuse(self) -> None:
            self.send_error(HTTPStatus.METHOD_NOT_ALLOWED)

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse   # noqa: N815

        def log_message(self, fmt: str, *args) -> None:
            sys.stderr.write("poster-server %s %s\n" % (self.address_string(), fmt % args))

    return Handler


def make_server(directory: Path, port: int = 8099, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(directory))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--dir", default=None, help="poster directory (default: POSTER_UPLOAD_DIR from settings)")
    args = parser.parse_args()
    if args.dir:
        directory = Path(args.dir)
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from app.core.config import settings

        directory = Path(settings.POSTER_UPLOAD_DIR)
    if not directory.is_dir():
        raise SystemExit(f"poster directory not found: {directory}")
    server = make_server(directory, args.port)
    print(f"serving {directory} at http://127.0.0.1:{args.port}{PREFIX}<file>  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
