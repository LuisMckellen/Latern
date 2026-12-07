"""The command fetcher runs one exact argv from the owner's config, with no shell, no stdin and a minimal environment."""
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from lantern.fetchers.base import NoData
from lantern.fetchers.local import MAX_OUTPUT_BYTES, run_command

PY = sys.executable


def run(argv: list[str], allowed: list[list[str]] | None = None, timeout: float = 10.0) -> str:
    return run_command(argv, [argv] if allowed is None else allowed, timeout=timeout)


def code(argv: list[str], allowed: list[list[str]] | None = None, timeout: float = 10.0) -> str:
    with pytest.raises(NoData) as e:
        run(argv, allowed, timeout)
    return e.value.code


def test_an_allowlisted_command_gives_its_output() -> None:
    assert run([PY, "-c", "print('alpha'); print('beta')"]) == "alpha\nbeta\n"


def test_a_command_that_is_not_on_the_list_never_runs(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    argv = [PY, "-c", f"open({str(marker)!r}, 'w').write('x')"]
    assert code(argv, allowed=[[PY, "-c", "print(1)"]]) == "command_not_allowed"
    assert code(argv, allowed=[]) == "command_not_allowed"
    assert not marker.exists()


def test_one_changed_argument_is_a_different_command(tmp_path: Path) -> None:
    assert code([PY, "-c", "print(2)"], allowed=[[PY, "-c", "print(1)"]]) == "command_not_allowed"
    assert code([PY, "-c", "print(1)", "extra"], allowed=[[PY, "-c", "print(1)"]]) == "command_not_allowed"


def test_argv0_must_be_absolute() -> None:
    assert code(["python3", "-c", "print(1)"]) == "command_not_allowed"
    assert code(["./tool"]) == "command_not_allowed"
    assert code([]) == "command_not_allowed"


def test_there_is_no_shell_so_a_semicolon_is_a_literal_argument(tmp_path: Path) -> None:
    marker = tmp_path / "pwned"
    arg = f"hello; touch {marker}"
    out = run([PY, "-c", "import sys; print(sys.argv[1])", arg])
    assert out == arg + "\n"
    assert not marker.exists()


def test_stdin_is_closed() -> None:
    assert run([PY, "-c", "import sys; print(repr(sys.stdin.read()))"]) == "''\n"


def test_the_environment_is_minimal_and_secrets_do_not_reach_the_child(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-abcdef123456")
    monkeypatch.setenv("MY_TOKEN", "tok-1234567890")
    monkeypatch.setenv("LANTERN_HOME", "/should/not/leak")
    out = run([PY, "-c", "import os; print(sorted(os.environ))"])
    assert "OPENAI_API_KEY" not in out and "MY_TOKEN" not in out and "LANTERN_HOME" not in out
    assert "sk-test" not in out


def test_a_non_zero_exit_is_no_data_even_with_output() -> None:
    assert code([PY, "-c", "print('partial'); raise SystemExit(3)"]) == "command_failed"


def test_a_missing_binary_is_no_data() -> None:
    assert code(["/nonexistent/bin/tool"]) == "command_missing"


def test_a_file_that_is_not_executable_is_no_data(tmp_path: Path) -> None:
    f = tmp_path / "plain.txt"
    f.write_text("hi")
    assert code([str(f)]) in {"command_missing", "command_failed"}


def test_the_timeout_kills_the_whole_process_group(tmp_path: Path) -> None:
    pidfile = tmp_path / "grandchild.pid"
    script = (
        "import os, subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
        "time.sleep(60)\n"
    )
    start = time.monotonic()
    assert code([PY, "-c", script], timeout=1.5) == "command_timeout"
    assert time.monotonic() - start < 10
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        os.kill(pid, signal.SIGKILL)
        pytest.fail("the grandchild survived the timeout")


def test_output_cap_limit_minus_one_limit_plus_one() -> None:
    for size, ok in ((MAX_OUTPUT_BYTES - 1, True), (MAX_OUTPUT_BYTES, True), (MAX_OUTPUT_BYTES + 1, False)):
        argv = [PY, "-c", f"import sys; sys.stdout.write('a' * {size})"]
        if ok:
            assert len(run(argv)) == size
        else:
            assert code(argv) == "command_output"


def test_an_endless_output_is_cut_and_the_process_killed() -> None:
    argv = [PY, "-c", "import sys\nwhile True: sys.stdout.write('x' * 65536); sys.stdout.flush()"]
    start = time.monotonic()
    assert code(argv) == "command_output"
    assert time.monotonic() - start < 10


def test_output_that_is_not_text_is_no_data() -> None:
    assert code([PY, "-c", "import sys; sys.stdout.buffer.write(b'ab\\x00cd')"]) == "command_not_text"
    assert code([PY, "-c", "import sys; sys.stdout.buffer.write(b'\\xff\\xfe')"]) == "command_not_text"


def test_no_output_is_empty_text() -> None:
    assert run([PY, "-c", "pass"]) == ""
