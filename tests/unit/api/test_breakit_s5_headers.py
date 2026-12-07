"""Break-it S5 (nit): the contract says the no-store and nosniff headers are on every response; the router-made 405 (and 404) lacks them."""
from pathlib import Path

from kit.s5_kit import seed
from starlette.testclient import TestClient

from lantern.api import create_app


def test_wrong_method_405_carries_safety_headers(tmp_path: Path):
    db, s, _ev = seed(tmp_path)
    s.close()
    c = TestClient(create_app(db), base_url="http://127.0.0.1")
    r = c.get("/reactions")
    assert r.status_code == 405
    assert r.headers.get("cache-control") == "no-store"
    assert r.headers.get("x-content-type-options") == "nosniff"


def test_unknown_path_404_and_bad_host_carry_safety_headers(tmp_path: Path):
    db, s, _ev = seed(tmp_path)
    s.close()
    c = TestClient(create_app(db), base_url="http://127.0.0.1")
    r = c.get("/nope")
    assert r.status_code == 404 and r.headers.get("cache-control") == "no-store" and r.headers.get("x-content-type-options") == "nosniff"
    bad = c.get("/status", headers={"host": "evil.example"})
    assert bad.status_code == 400 and bad.headers.get("cache-control") == "no-store"
