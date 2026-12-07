"""The read-only API: shapes, bad input, no nonce, no page body, no write verbs, a refused Host."""
import sqlite3
from pathlib import Path

import pytest
from kit.sched_kit import rss_recipe
from starlette.testclient import TestClient

from lantern.api import ALLOWED_HOSTS, DEFAULT_LIMIT, HOST, MAX_LIMIT, create_app
from lantern.store import Store

NONCE = "NONCE-SECRET-VALUE-123"
BODY = "PAGE-BODY-SHOULD-NEVER-LEAVE"


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "l.db"
    s = Store(path)
    s.sync_recipes([rss_recipe("a")])
    fetch = s.add_page_evidence("a", "https://blog.example.org/f", BODY, "excerpt")
    e = s.add_evidence("a", "https://blog.example.org/p", "A title", "text")
    s.add_alert("a", e, nonce=NONCE, status="new", time="2031-01-02T10:00:00.000000Z")
    s.add_alert("a", e, nonce=NONCE, status="more", time="2031-01-02T11:00:00.000000Z")
    assert fetch
    s.close()
    return path


@pytest.fixture
def client(db: Path) -> TestClient:
    return TestClient(create_app(db), base_url="http://127.0.0.1:8500")


def test_alerts_come_newest_first_without_the_nonce(client: TestClient) -> None:
    r = client.get("/alerts")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    got = r.json()["alerts"]
    assert [a["status"] for a in got] == ["more", "new"]
    assert set(got[0]) == {"id", "recipe", "evidence_id", "item_id", "created", "status"}
    assert NONCE not in r.text and "nonce" not in r.text


def test_alerts_filters(client: TestClient) -> None:
    assert [a["status"] for a in client.get("/alerts?status=new").json()["alerts"]] == ["new"]
    assert len(client.get("/alerts?limit=1").json()["alerts"]) == 1
    assert len(client.get("/alerts?since=2031-01-02T10:30:00.000000Z").json()["alerts"]) == 1


@pytest.mark.parametrize("query", ["limit=0", "limit=-1", f"limit={MAX_LIMIT + 1}", "limit=abc", "limit=", "limit=1.5", "limit=%EF%BC%91", "limit=99999999999999999999999",
                                   "status=loud", "status=new'%20or%20'1'='1", "since=yesterday", "since=2031-01-02", "since=%00"])
def test_bad_query_is_400_with_a_short_message(client: TestClient, query: str) -> None:
    r = client.get("/alerts?" + query)
    assert r.status_code == 400 and list(r.json()) == ["error"]


def test_the_default_limit_applies(db: Path) -> None:
    s = Store(db)
    e = s.add_evidence("a", "u", "x")
    for _ in range(DEFAULT_LIMIT + 5):
        s.add_alert("a", e)
    s.close()
    c = TestClient(create_app(db), base_url="http://127.0.0.1")
    assert len(c.get("/alerts").json()["alerts"]) == DEFAULT_LIMIT
    assert len(c.get(f"/alerts?limit={MAX_LIMIT}").json()["alerts"]) == DEFAULT_LIMIT + 7


def test_one_evidence_row_without_page_body(client: TestClient) -> None:
    r = client.get("/evidence/2")
    assert r.status_code == 200
    assert r.json() == {"id": 2, "recipe": "a", "time": r.json()["time"], "url": "https://blog.example.org/p", "value": "A title", "excerpt": "text",
                        "hash": r.json()["hash"]}
    page = client.get("/evidence/1")
    assert page.status_code == 200 and BODY not in page.text and "body" not in page.json()


@pytest.mark.parametrize("path", ["/evidence/999", "/evidence/0", "/evidence/-1", "/evidence/abc", "/evidence/1.5", "/evidence/",
                                  "/evidence/99999999999999999999999999", f"/evidence/{2**63}", "/evidence/1%2F..", "/nothing", "/"])
def test_a_bad_or_unknown_evidence_id_is_404(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
@pytest.mark.parametrize("path", ["/alerts", "/evidence/1", "/status"])
def test_nothing_but_get_is_allowed(client: TestClient, method: str, path: str) -> None:
    r = getattr(client, method)(path)
    assert r.status_code == 405


def test_status_reports_counts_and_last_runs_but_no_path(client: TestClient, db: Path) -> None:
    r = client.get("/status")
    body = r.json()
    assert r.status_code == 200 and body["recipes"] == ["a"] and body["evidence"] == 2 and body["alerts"] == 2 and "a" in body["last_runs"]
    assert str(db) not in r.text and NONCE not in r.text


def test_a_foreign_host_header_is_refused(db: Path) -> None:
    app = create_app(db)
    assert TestClient(app, base_url="http://evil.example.net").get("/alerts").status_code == 400
    assert TestClient(app, base_url="http://localhost:8500").get("/alerts").status_code == 200
    assert TestClient(app, base_url="http://127.0.0.1:8500").get("/status").status_code == 200


def test_the_allowed_hosts_can_be_widened_by_the_caller(db: Path) -> None:
    app = create_app(db, allowed_hosts=(*ALLOWED_HOSTS, "phone.tail1234.ts.net"))
    assert TestClient(app, base_url="http://phone.tail1234.ts.net").get("/status").status_code == 200


def test_responses_are_not_cached_and_not_sniffed(client: TestClient) -> None:
    r = client.get("/alerts")
    assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"


def test_the_server_address_is_loopback_and_cannot_be_changed() -> None:
    import inspect

    from lantern import api
    assert HOST == "127.0.0.1" and "host" not in inspect.signature(api.make_server).parameters and "host" not in inspect.signature(api.create_app).parameters


def test_the_api_never_writes(db: Path) -> None:
    before = sqlite3.connect(db).execute("select (select count(*) from evidence), (select count(*) from alerts), (select count(*) from reactions)").fetchone()
    c = TestClient(create_app(db), base_url="http://127.0.0.1")
    for p in ("/alerts", "/evidence/1", "/evidence/2", "/status", "/evidence/77"):
        c.get(p)
    after = sqlite3.connect(db).execute("select (select count(*) from evidence), (select count(*) from alerts), (select count(*) from reactions)").fetchone()
    assert before == after


def test_a_broken_store_is_a_503_not_a_traceback(tmp_path: Path) -> None:
    bad = tmp_path / "notadb.db"
    bad.write_bytes(b"this is not a sqlite file" * 100)
    r = TestClient(create_app(bad), base_url="http://127.0.0.1").get("/status")
    assert r.status_code == 503 and r.json() == {"error": "the store is not available"} and "Traceback" not in r.text


def test_an_unexpected_error_is_a_500_without_details(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self):
        raise RuntimeError("secret internals /home/x")
    monkeypatch.setattr(Store, "recipe_names", boom)
    r = TestClient(create_app(db), base_url="http://127.0.0.1", raise_server_exceptions=False).get("/status")
    assert r.status_code == 500 and "secret internals" not in r.text and r.json() == {"error": "internal error"}


def test_a_limit_with_thousands_of_digits_is_a_400_not_a_500(client: TestClient) -> None:
    assert client.get("/alerts?limit=" + "9" * 5000).status_code == 400
