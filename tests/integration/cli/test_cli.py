"""The `lantern` command end to end on a stub world: no network, no real port, LANTERN_HOME is a temp folder."""
from pathlib import Path

import pytest
from kit.cli_kit import cli, env_for, write_recipe
from kit.sched_kit import BLOG, set_feed, utc, world  # noqa: F401

from lantern import cli as cli_module
from lantern.cli import main
from lantern.config import db_path, home
from lantern.store import Store

pytestmark = pytest.mark.usefixtures("utc")  # every CLI test runs with the local time zone pinned to UTC


def alerts() -> list[dict]:
    s = Store(db_path())
    try:
        return s.list_alerts(None, None, 100)
    finally:
        s.close()


def test_run_with_nothing_set_up_is_fine(tmp_path: Path) -> None:
    w = world(tmp_path)
    code, out, _ = cli(w, "run")
    assert code == 0 and "alerts: 0 queued" in out


def test_run_fetches_what_is_due_then_alerts_on_the_second_pass(tmp_path: Path) -> None:
    w = world(tmp_path)
    write_recipe("blog")
    set_feed(w, ("Old post",))
    assert cli(w, "run")[0] == 0  # baseline
    set_feed(w, ("Old post", "Brand new post"))
    w.clock.sleep(2 * 3600)
    code, out, _ = cli(w, "run")
    assert code == 0 and "blog: new" in out and "1 queued" in out
    assert [a["status"] for a in alerts()] == ["new"]


def test_a_recipe_that_is_not_due_is_skipped_unless_named(tmp_path: Path) -> None:
    w = world(tmp_path)
    write_recipe("blog", every="1d")
    set_feed(w, ("Old post",))
    cli(w, "run")
    code, out, _ = cli(w, "run")
    assert code == 0 and "blog:" not in out
    code, out, _ = cli(w, "run", "blog")
    assert code == 0 and "blog:" in out


def test_an_unknown_name_exits_2_and_runs_nothing(tmp_path: Path) -> None:
    w = world(tmp_path)
    write_recipe("blog")
    set_feed(w, ("Old post",))
    code, out, err = cli(w, "run", "blog", "nope")
    assert code == 2 and "no such recipe: nope" in err and out == ""
    assert not w.transport.seen


def test_a_bad_recipe_file_is_named_skipped_and_exit_is_1(tmp_path: Path) -> None:
    w = world(tmp_path)
    write_recipe("blog")
    set_feed(w, ("Old post",))
    bad = home() / "recipes" / "broken.yaml"
    bad.write_text("name: broken\nsource: {type: webpage}\nevery: 1d\nwhen: changed\n")
    code, out, err = cli(w, "run")
    assert code == 1 and "broken.yaml skipped" in err and "blog: baseline" in out


def test_a_broken_config_exits_1_with_the_reason(tmp_path: Path) -> None:
    w = world(tmp_path)
    home().mkdir(parents=True, exist_ok=True)
    (home() / "config.yaml").write_text("nonsense_key: 1\n")
    code, out, err = cli(w, "run")
    assert code == 1 and "unknown key" in err and out == ""


def test_a_recipe_that_crashes_is_reported_and_exit_is_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world(tmp_path)
    write_recipe("blog")

    def boom(*a, **k):
        raise RuntimeError("secret detail")
    monkeypatch.setattr("lantern.scheduler.run_recipe", boom)
    code, out, err = cli(w, "run")
    assert code == 1 and "blog: RuntimeError" in err and "secret detail" not in err + out


def test_brief_writes_the_file_and_prints_its_path(tmp_path: Path) -> None:
    w = world(tmp_path)
    code, out, _ = cli(w, "brief")
    path = Path(out.strip())
    assert code == 0 and path.parent == home() / "briefs" and path.name == "2031-01-02.md" and path.exists()


def test_brief_with_a_date_ends_at_the_end_of_that_day(tmp_path: Path) -> None:
    w = world(tmp_path)
    code, out, _ = cli(w, "brief", "--date", "2030-05-06")
    assert code == 0 and Path(out.strip()).name == "2030-05-06.md"
    assert "2030-05-06T23:59:59" in Path(out.strip()).read_text()


@pytest.mark.parametrize("bad", ["2030-13-01", "yesterday", "2030-5-6", "../x", ""])
def test_brief_with_a_bad_date_exits_2_and_writes_nothing(tmp_path: Path, bad: str) -> None:
    w = world(tmp_path)
    code, out, err = cli(w, "brief", "--date", bad)
    assert code == 2 and "--date" in err and out == ""
    assert not (home() / "briefs").exists()


def test_serve_hands_the_app_and_port_to_the_server_and_makes_the_store(tmp_path: Path) -> None:
    w = world(tmp_path)
    got = {}
    code, _, _ = cli(w, "serve", "--port", "9123", serve=lambda app, port: got.update(app=app, port=port))
    assert code == 0 and got["port"] == 9123 and callable(got["app"]) and db_path().exists()


def test_serve_defaults_to_8500(tmp_path: Path) -> None:
    w = world(tmp_path)
    got = {}
    cli(w, "serve", serve=lambda app, port: got.update(port=port))
    assert got["port"] == 8500


@pytest.mark.parametrize("port", ["0", "65536", "-1", "abc"])
def test_serve_refuses_a_bad_port(tmp_path: Path, port: str) -> None:
    w = world(tmp_path)
    called = []
    code, _, _ = cli(w, "serve", "--port", port, serve=lambda *a: called.append(a))
    assert code == 2 and not called


@pytest.mark.parametrize("flag", ["--host", "--bind", "--listen"])
def test_serve_has_no_host_option(tmp_path: Path, flag: str) -> None:
    w = world(tmp_path)
    called = []
    code, _, _ = cli(w, "serve", flag, "0.0.0.0", serve=lambda *a: called.append(a))
    assert code == 2 and not called


def test_the_real_serve_uses_the_loopback_server(monkeypatch: pytest.MonkeyPatch) -> None:
    made = {}

    class Fake:
        def run(self) -> None:
            made["ran"] = True

    def make(app, port):
        made["port"] = port
        return Fake()
    monkeypatch.setattr(cli_module.api, "make_server", make)
    cli_module._real_serve(object(), 8123)
    assert made == {"port": 8123, "ran": True}


def test_no_command_and_an_unknown_command_exit_2(tmp_path: Path) -> None:
    w = world(tmp_path)
    assert cli(w)[0] == 2 and cli(w, "explode")[0] == 2


def test_help_exits_0(tmp_path: Path) -> None:
    w = world(tmp_path)
    assert cli(w, "--help")[0] == 0


def test_watch_runs_a_pass_per_step_until_stopped(tmp_path: Path) -> None:
    w = world(tmp_path)
    write_recipe("blog", every="1h")
    set_feed(w, ("Old post",))
    stops = iter([False, False, False, False, True])  # watch asks twice a round: two rounds
    env, out, _ = env_for(w, should_stop=lambda: next(stops))
    assert main(["watch"], env) == 0
    assert out.getvalue().count("alerts: 0 queued") == 1  # the second pass: not due yet, so it says nothing
    assert out.getvalue().count("blog: baseline") == 1


def test_watch_survives_a_bad_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = world(tmp_path)
    stops = iter([False, False, False, False, True])  # watch asks twice a round: two rounds
    env, _, _ = env_for(w, should_stop=lambda: next(stops))
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk")
        return 0, None
    monkeypatch.setattr(cli_module, "_pass", flaky)
    assert main(["watch"], env) == 0 and len(calls) == 2


def test_the_default_env_uses_the_real_transport_and_resolver() -> None:
    from lantern.mowe.net import http_transport, system_resolver
    s = Store(db_path())
    try:
        m = cli_module._real_mowe(s)
        assert m._transport is http_transport and m._resolver is system_resolver
    finally:
        s.close()


@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM"])
def test_watch_stops_cleanly_on_a_signal_and_puts_the_old_handlers_back(tmp_path: Path, sig: str) -> None:
    import os
    import signal
    w = world(tmp_path)
    before = (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
    sent = []

    def sleep(seconds: float) -> None:
        sent.append(seconds)
        os.kill(os.getpid(), getattr(signal, sig))

    env, out, _ = env_for(w)
    env.sleep = sleep
    assert main(["watch"], env) == 0
    assert sent == [60.0] and out.getvalue() == ""  # one pass (nothing due, so silent), then the signal during the wait, then it stops
    assert (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)) == before


def test_the_console_entry_exits_with_the_command_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["lantern", "brief", "--date", "nope"])
    with pytest.raises(SystemExit) as e:
        cli_module.entry()
    assert e.value.code == 2
    monkeypatch.setattr("sys.argv", ["lantern", "brief"])
    with pytest.raises(SystemExit) as e:
        cli_module.entry()
    assert e.value.code == 0 and list((home() / "briefs").iterdir())


def test_watch_builds_one_mowe_for_all_its_passes(tmp_path: Path) -> None:
    w = world(tmp_path)
    built = []
    env, _, _ = env_for(w, should_stop=iter([False, False, False, False, True]).__next__)
    inner = env.mowe
    env.mowe = lambda store: (built.append(1), inner(store))[1]
    assert main(["watch"], env) == 0 and built == [1]


def test_watch_names_a_bad_recipe_file_once_not_every_minute(tmp_path: Path) -> None:
    w = world(tmp_path)
    write_recipe("blog")
    set_feed(w, ("Old post",))
    (home() / "recipes" / "broken.yaml").write_text("name: broken\nsource: {type: webpage}\nevery: 1d\nwhen: changed\n")
    env, out, err = env_for(w, should_stop=iter([False, False, False, False, False, False, True]).__next__)
    assert main(["watch"], env) == 0
    assert err.getvalue().count("broken.yaml skipped") == 1
    assert out.getvalue().count("alerts:") == 1  # the passes where nothing ran say nothing


def test_a_signal_wakes_the_wait_at_once(tmp_path: Path) -> None:
    import os
    import signal
    import threading
    import time
    w = world(tmp_path)
    env, _, _ = env_for(w)
    env.sleep = None  # the real wait
    threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGTERM)).start()
    t0 = time.monotonic()
    assert main(["watch"], env) == 0
    assert time.monotonic() - t0 < 10  # not the 60 s a plain sleep would take
