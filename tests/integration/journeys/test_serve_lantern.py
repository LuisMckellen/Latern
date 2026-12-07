"""The journey stack (tests/kit/serve_lantern.py): its fixture picker stays inside the fixture folder, every shipped fixture answers, a stack serves the real API
on a free loopback port, a pass on it gives the alert the journey reads, and the fake Eule either answers or keeps silent."""
import json
import socket
import urllib.request

import pytest
from kit.serve_lantern import FEEDS, FIX, UPDATES, FakeEule, Stack, fixture_text


@pytest.fixture
def stack(tmp_path, monkeypatch):
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))  # the stack sets it itself; this puts the old value back afterwards
    s = Stack()
    yield s
    s.close()


def get(stack: Stack, path: str) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{stack.port}{path}", timeout=5) as r:
        return json.loads(r.read())


# ---- the fixture picker
@pytest.mark.parametrize("recipe", sorted(FEEDS))
@pytest.mark.parametrize("version", [1, 2])
def test_every_feed_recipe_has_both_versions_as_a_real_file(recipe: str, version: int) -> None:
    text, ctype = fixture_text(recipe, version, None)
    assert text.strip() and "/" in ctype


@pytest.mark.parametrize("recipe", sorted(UPDATES))
def test_an_update_recipe_names_its_own_repo_and_tags_in_both_versions(recipe: str) -> None:
    repo, old, new = UPDATES[recipe]
    v1, v2 = fixture_text(recipe, 1, None)[0], fixture_text(recipe, 2, None)[0]
    assert not any(mark in v for v in (v1, v2) for mark in ("{repo}", "{tag_old}", "{tag_new}"))  # every placeholder is filled
    assert json.loads(v1) and json.loads(v2)  # the GitHub API answers JSON
    assert (repo in v2 or recipe == "update-python") and new in v2 and old in v2  # a tags answer names no repo, as GitHub's does not and new not in v1 and v1 != v2


def test_a_file_name_with_a_path_in_it_is_read_from_the_fixture_folder_only(tmp_path) -> None:
    outside = FIX.parent / "outside-secret.txt"
    assert not outside.exists()
    with pytest.raises(FileNotFoundError):
        fixture_text("anthropic", 1, "../outside-secret.txt")
    with pytest.raises(FileNotFoundError):
        fixture_text("anthropic", 1, "/etc/hostname-not-here/../../../etc/passwd")


def test_a_version_that_does_not_exist_is_an_error_not_an_empty_answer() -> None:
    with pytest.raises((IndexError, FileNotFoundError)):
        fixture_text("anthropic", 9, None)


# ---- the stack
def test_the_stack_listens_on_loopback_and_answers_status_with_the_recipes_that_ship(stack: Stack) -> None:
    assert stack.server.servers[0].sockets[0].getsockname()[0] == "127.0.0.1"
    body = get(stack, "/status")
    assert {"anthropic", "deepmind", "paper-radar", "update-rust"} <= set(body["recipes"]) | {p.stem for p in (stack.home / "recipes").glob("*.yaml")}
    assert body["failing"] == [] and body["alerts"] == 0


def test_a_second_pass_with_a_new_post_gives_one_alert_and_one_push(stack: Stack) -> None:
    assert stack.serve({"recipe": "anthropic", "version": "1"})["served"] == "anthropic"
    assert "anthropic: baseline" in stack.run({"names": "anthropic"})["out"]
    stack.advance({"seconds": "3600"})
    stack.serve({"recipe": "anthropic", "version": "2"})
    assert stack.run({"names": "anthropic"})["code"] == 0
    alerts = get(stack, "/alerts")["alerts"]
    assert [a["recipe"] for a in alerts] == ["anthropic"] and len(stack.pushed) == 1
    assert get(stack, f"/evidence/{alerts[0]['evidence_id']}")["value"]


def test_serving_a_recipe_that_does_not_ship_says_so_and_serves_nothing(stack: Stack) -> None:
    assert "no recipe" in stack.serve({"recipe": "nope", "version": "1"})["error"]
    assert stack.w.transport.requests == []


def test_a_recipe_aimed_at_a_name_that_resolves_to_loopback_stores_a_reason_and_never_connects(stack: Stack) -> None:
    stack.resolve({"host": "sneaky.example.org", "ip": "127.0.0.1"})
    stack.recipe({"name": "sneaky", "url": "https://sneaky.example.org/feed.xml", "allow": ["sneaky.example.org"]})
    stack.run({"names": "sneaky"})
    failing = get(stack, "/status")["failing"]
    assert [f["recipe"] for f in failing] == ["sneaky"] and "private_address" in failing[0]["reason"]
    assert [q for q in stack.w.transport.requests if q.host == "sneaky.example.org"] == []


def test_a_literal_loopback_address_in_a_recipe_is_refused_when_the_recipe_loads(stack: Stack) -> None:
    stack.recipe({"name": "literal", "url": "http://127.0.0.1:8100/feed.xml", "allow": ["127.0.0.1"]})
    out = stack.run({"names": "literal"})
    assert out["code"] == 2 and stack.w.transport.requests == []


def test_a_stack_closes_and_frees_its_port(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LANTERN_HOME", str(tmp_path))
    s = Stack()
    port, tmp = s.port, s.tmp
    s.close()
    assert not tmp.exists()
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
        pass


# ---- the fake Eule
def ask(port: int, timeout: float) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as c:
        c.sendall(b"GET /notes HTTP/1.0\r\n\r\n")
        c.settimeout(timeout)
        return c.recv(4096)


def test_the_fake_eule_answers_a_note_and_the_silent_one_says_nothing_at_all() -> None:
    talking = FakeEule(silent=False)
    try:
        assert b"Notes on label models" in ask(talking.port, 2)
    finally:
        talking.stop()
    quiet = FakeEule(silent=True)
    try:
        with pytest.raises(TimeoutError):
            ask(quiet.port, 0.3)
    finally:
        quiet.stop()
