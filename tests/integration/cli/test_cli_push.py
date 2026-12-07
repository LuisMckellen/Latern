"""The push step of `lantern run`, `watch` and `serve` on the stub world: the hub is a function the test hands in, never a socket, never port 8100."""
import os
import stat
from pathlib import Path

import pytest
from kit.cli_kit import cli, env_for, write_recipe
from kit.sched_kit import set_feed, utc, world  # noqa: F401
from starlette.testclient import TestClient

from lantern import cli as cli_module
from lantern.cli import Env, main
from lantern.config import db_path, home
from lantern.push import PushError
from lantern.store import Store
from lantern.tokens import key_path, load_or_create_key, make_token

pytestmark = pytest.mark.usefixtures("utc")


def status_of_alerts() -> list[str]:
    s = Store(db_path())
    try:
        return [a["status"] for a in s.list_alerts(None, None, 100)]
    finally:
        s.close()


def first_alert_nonce() -> str | None:
    s = Store(db_path())
    try:
        return s.get_nonce(1)
    finally:
        s.close()


def one_new_post(w, tmp_path: Path) -> None:
    write_recipe("blog")
    set_feed(w, ("Old post",))
    assert cli(w, "run")[0] == 0  # baseline, nothing to push
    set_feed(w, ("Old post", "Brand new post"))
    w.clock.sleep(2 * 3600)


def test_a_new_alert_is_pushed_with_a_token_that_verifies(tmp_path: Path) -> None:
    w = world(tmp_path)
    one_new_post(w, tmp_path)
    sent: list[dict] = []
    code, out, _ = cli(w, "run", pusher=lambda: sent.append)
    assert code == 0 and "push: 1 sent, 0 muted" in out
    assert [p["title"] for p in sent] == ["Brand new post"] and sent[0]["agent"] == "lantern"
    assert status_of_alerts() == ["pushed"]
    key = load_or_create_key(home())
    nonce = first_alert_nonce()
    assert nonce is not None and sent[0]["token"] == make_token(key, sent[0]["alert_id"], nonce)
    assert stat.S_IMODE(os.stat(key_path(home())).st_mode) == 0o600


def test_a_hub_that_is_down_is_not_an_error_and_the_next_pass_resends_the_same_token(tmp_path: Path) -> None:
    w = world(tmp_path)
    one_new_post(w, tmp_path)

    def down(payload: dict) -> None:
        raise PushError("hub push failed: ConnectionRefusedError")
    code, out, err = cli(w, "run", pusher=lambda: down)
    assert code == 0 and "kept for the next pass" in out and "Traceback" not in err
    assert status_of_alerts() == ["new"]
    sent: list[dict] = []
    code, out, _ = cli(w, "run", pusher=lambda: sent.append)
    assert code == 0 and "push: 1 sent" in out and status_of_alerts() == ["pushed"]
    key = load_or_create_key(home())
    nonce = first_alert_nonce()
    assert nonce is not None and sent[0]["token"] == make_token(key, sent[0]["alert_id"], nonce)


def test_a_key_file_others_can_read_stops_the_command_before_any_fetch(tmp_path: Path) -> None:
    w = world(tmp_path)
    write_recipe("blog")
    set_feed(w, ("Old post",))
    load_or_create_key(home())
    os.chmod(key_path(home()), 0o644)
    code, out, err = cli(w, "run", pusher=lambda: (lambda payload: None))
    assert code == 1 and "lantern:" in err and "hmac.key" in err and out == ""
    assert not w.transport.seen
    assert stat.S_IMODE(os.stat(key_path(home())).st_mode) == 0o644  # never rewritten


def test_without_a_pusher_nothing_is_pushed_and_no_key_is_made(tmp_path: Path) -> None:
    w = world(tmp_path)
    one_new_post(w, tmp_path)
    code, out, _ = cli(w, "run")
    assert code == 0 and "push:" not in out and status_of_alerts() == ["new"]
    assert not key_path(home()).exists()
    assert Env().pusher is None  # the default of the tests; only the real command wires the hub


def test_watch_pushes_after_its_pass(tmp_path: Path) -> None:
    w = world(tmp_path)
    one_new_post(w, tmp_path)
    sent: list[dict] = []
    stops = iter([False, True])
    env, out, _ = env_for(w, should_stop=lambda: next(stops), pusher=lambda: sent.append)
    assert main(["watch"], env) == 0
    assert len(sent) == 1 and "push: 1 sent" in out.getvalue()


def test_serve_gives_the_api_the_key_so_a_pushed_token_counts_once(tmp_path: Path) -> None:
    w = world(tmp_path)
    one_new_post(w, tmp_path)
    sent: list[dict] = []
    assert cli(w, "run", pusher=lambda: sent.append)[0] == 0
    apps = []
    env, _, _ = env_for(w, serve=lambda app, port: apps.append((app, port)))
    assert main(["serve", "--port", "8511"], env) == 0 and apps[0][1] == 8511
    client = TestClient(apps[0][0], base_url="http://127.0.0.1:8511")
    body = {"alert_id": sent[0]["alert_id"], "action": "useful", "token": sent[0]["token"]}
    assert client.post("/reactions", json=body).status_code == 200
    assert client.post("/reactions", json=body).status_code == 401  # a replay


def test_serve_with_a_bad_key_file_does_not_start(tmp_path: Path) -> None:
    w = world(tmp_path)
    home().mkdir(parents=True, exist_ok=True)
    key_path(home()).write_text("not a key\n")
    os.chmod(key_path(home()), 0o600)
    apps = []
    env, _, err = env_for(w, serve=lambda app, port: apps.append(app))
    assert main(["serve"], env) == 1 and apps == [] and "hmac.key" in err.getvalue()
    assert key_path(home()).read_text() == "not a key\n"


def test_the_real_command_wires_the_hub_pusher(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []
    monkeypatch.setattr(cli_module, "_pass", lambda env, *a, **k: seen.append(env.pusher) or (0, None))
    assert main(["run"]) == 0
    from lantern.push import HubPusher
    assert seen == [HubPusher]
