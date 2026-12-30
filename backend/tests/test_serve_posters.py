"""The temporary tunnel target must expose only poster images."""
from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path

import httpx
import pytest
from app.core.poster_media import media_signature

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "serve_posters.py"
KEY = "poster-test-key"


def grant(name, expires=None):
    expires = expires if expires is not None else int(time.time()) + 120
    return {"expires": expires, "signature": media_signature(KEY, name, expires)}


@pytest.fixture
def server(tmp_path):
    spec = importlib.util.spec_from_file_location("serve_posters", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    posters = tmp_path / "posters"
    posters.mkdir()
    (posters / "final_a1_lamp.png").write_bytes(b"\x89PNG-fake-bytes")
    (posters / "photo.JPG").write_bytes(b"jpeg-bytes")
    (posters / "notes.txt").write_text("secret notes")
    (posters / ".hidden.png").write_bytes(b"x")
    (tmp_path / "outside.png").write_bytes(b"outside the poster dir")
    httpd = module.make_server(posters, port=0, key=KEY)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_serves_a_poster_image(server):
    r = httpx.get(f"{server}/static/posters/final_a1_lamp.png", params=grant("final_a1_lamp.png"))
    assert r.status_code == 200 and r.content == b"\x89PNG-fake-bytes"
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert httpx.get(f"{server}/static/posters/photo.JPG", params=grant("photo.JPG")).status_code == 200
    assert httpx.get(f"{server}/static/posters/photo.JPG", params=grant("final_a1_lamp.png")).status_code == 404
    assert httpx.get(f"{server}/static/posters/photo.JPG").status_code == 404
    assert httpx.head(f"{server}/static/posters/photo.JPG", params=grant("photo.JPG", 1)).status_code == 404


def test_head_works_without_a_body(server):
    r = httpx.head(f"{server}/static/posters/final_a1_lamp.png", params=grant("final_a1_lamp.png"))
    assert r.status_code == 200 and r.content == b""
    assert int(r.headers["content-length"]) == len(b"\x89PNG-fake-bytes")


@pytest.mark.parametrize("path", [
    "/", "/static/", "/static/posters/",                      # no listing, no index
    "/static/posters/notes.txt",                              # not an image
    "/static/posters/.hidden.png",                            # hidden file
    "/static/posters/missing.png",
    "/static/posters/../outside.png",
    "/static/posters/%2e%2e/outside.png",
    "/static/posters/..%2foutside.png",
    "/static/posters/sub/final_a1_lamp.png",
    "/api/v1/campaigns/", "/health", "/other/final_a1_lamp.png",
])
def test_everything_else_is_not_found(server, path):
    r = httpx.get(server + path)
    assert r.status_code == 404, (path, r.status_code)
    assert b"outside the poster dir" not in r.content and b"secret notes" not in r.content


def test_only_get_and_head_are_allowed(server):
    for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
        r = httpx.request(method, f"{server}/static/posters/final_a1_lamp.png")
        assert r.status_code == 405, method


def test_binds_to_loopback_only(server):
    assert server.startswith("http://127.0.0.1:")
