"""Serve signed poster delivery URLs through a temporary public tunnel.

    python scripts/serve_posters.py [--port 8099] [--dir <POSTER_UPLOAD_DIR>]

Put a tunnel in front of this port (for example `cloudflared tunnel --url http://127.0.0.1:8099`) and set
    PUBLIC_MEDIA_BASE_URL=https://<tunnel-host>/static
so the provider can fetch the URL issued by the publishing service.

Why a separate server and not the API: the tunnel then exposes nothing but the poster files. It answers
GET/HEAD for /static/posters/<image> only with a valid delivery grant. Run it
with the backend's APP_API_KEY. It binds to 127.0.0.1 for the local tunnel.
"""
from __future__ import annotations

import argparse
import mimetypes
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.poster_media import poster_file, valid_media_grant

PREFIX = "/static/posters/"


def make_handler(directory: Path, key: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "poster-server"
        sys_version = ""

        def _target(self) -> Path | None:
            url = urlparse(self.path)
            path = unquote(url.path)
            if not path.startswith(PREFIX):
                return None
            name = path[len(PREFIX):]
            query = parse_qs(url.query)
            if not valid_media_grant(key, name, query.get("expires", [""])[0], query.get("signature", [""])[0]):
                return None
            return poster_file(directory, name)

        def _send(self, head_only: bool) -> None:
            target = self._target()
            if target is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mimetypes.guess_type(target.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, no-store")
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

        def log_request(self, code="-", size="-") -> None:
            sys.stderr.write(f"poster-server {self.command} {code}\n")

    return Handler


def make_server(directory: Path, port: int = 8099, host: str = "127.0.0.1", *, key: str) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(directory, key))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--dir", default=None, help="poster directory (default: POSTER_UPLOAD_DIR from settings)")
    args = parser.parse_args()
    from app.core.config import settings

    directory = Path(args.dir or settings.POSTER_UPLOAD_DIR)
    if not settings.APP_API_KEY:
        raise SystemExit("APP_API_KEY is required for signed poster delivery")
    if not directory.is_dir():
        raise SystemExit(f"poster directory not found: {directory}")
    server = make_server(directory, args.port, key=settings.APP_API_KEY)
    print(f"serving {directory} at http://127.0.0.1:{args.port}{PREFIX}<file>  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
