"""Serve a route with or without its trailing slash, without redirecting.

Starlette's default `redirect_slashes` answers `/campaigns` with a 307 whose
`Location` is an absolute URL built from the Host the backend saw. Behind the
frontend's `/api/backend` proxy that is the backend's own address, so the
browser follows it straight to the backend: it bypasses the proxy (and the
session check and key injection), and cross-origin POSTs break.

This middleware instead rewrites the path internally when the exact path matches
no route but the same path with / without the trailing slash does. Use it with
`FastAPI(redirect_slashes=False)`.
"""
from __future__ import annotations

from starlette.routing import Match
from starlette.types import ASGIApp, Receive, Scope, Send


def _matches(routes, scope: Scope, path: str) -> bool:
    probe = {**scope, "path": path}
    for route in routes:
        match, _ = route.matches(probe)
        if match is not Match.NONE:  # FULL, or PARTIAL (path ok, wrong method)
            return True
    return False


class TrailingSlashMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path: str = scope["path"]
            app = scope.get("app")
            if app is not None and path != "/" and not _matches(app.routes, scope, path):
                alternate = path[:-1] if path.endswith("/") else path + "/"
                if _matches(app.routes, scope, alternate):
                    scope = {**scope, "path": alternate, "raw_path": alternate.encode()}
        await self.app(scope, receive, send)
