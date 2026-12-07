"""Local sources: a text file inside the owner's allowed roots, or one exact command from the owner's config. Both are read-only views of the owner's own machine;
anything else is a no-data verdict with a code, never a guess."""
import os
import select
import signal
import stat
import subprocess
import time
from collections.abc import Sequence

from .base import NoData

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_PATH_CHARS = 4096
DEFAULT_TIMEOUT = 20.0
_CHILD_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}  # nothing of the owner's environment (keys, tokens, LANTERN_HOME)


def _decode(data: bytes, code: str, what: str) -> str:
    if b"\x00" in data:
        raise NoData(code, f"{what} has a NUL byte, so it is not text")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise NoData(code, f"{what} is not UTF-8 text") from None


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def read_file(path: str, roots: Sequence[object]) -> str:
    if not isinstance(path, str) or not path or "\x00" in path or len(path) > MAX_PATH_CHARS:
        raise NoData("file_path_bad", "the path is empty, too long or has a NUL")
    expanded = os.path.expanduser(path)
    if not os.path.isabs(expanded):
        raise NoData("file_outside", "the path must be absolute (or start with ~)")
    try:
        resolved = os.path.realpath(expanded)  # symlinks and .. are resolved before the root check
        real_roots = [os.path.realpath(os.path.expanduser(str(r))) for r in roots]
    except (OSError, ValueError):
        raise NoData("file_path_bad", "the path cannot be resolved") from None
    if not any(_inside(resolved, r) for r in real_roots):
        raise NoData("file_outside", "the file is not inside one of the allowed folders (file_roots in the config)")
    try:
        st = os.lstat(resolved)
    except FileNotFoundError:
        raise NoData("file_missing", "no such file") from None
    except OSError as e:
        raise NoData("file_missing", f"cannot look at the file ({type(e).__name__})") from None
    if not stat.S_ISREG(st.st_mode):
        raise NoData("file_not_regular", "not a plain file")  # a fifo or device is never opened, so it cannot hang the run
    if st.st_size > MAX_FILE_BYTES:
        raise NoData("file_too_large", f"over {MAX_FILE_BYTES} bytes")
    try:
        fd = os.open(resolved, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as e:
        raise NoData("file_missing", f"cannot open the file ({type(e).__name__})") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NoData("file_not_regular", "not a plain file")
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(MAX_FILE_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > MAX_FILE_BYTES:
        raise NoData("file_too_large", f"over {MAX_FILE_BYTES} bytes")
    return _decode(data, "file_not_text", "the file")


def _kill_group(proc: "subprocess.Popen[bytes]") -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run_command(argv: Sequence[str], allowed: Sequence[Sequence[str]], timeout: float = DEFAULT_TIMEOUT) -> str:
    ok = (isinstance(argv, (list, tuple)) and len(argv) > 0 and all(isinstance(a, str) for a in argv)
          and os.path.isabs(argv[0]) and any(list(argv) == list(a) for a in allowed))
    if not ok:
        raise NoData("command_not_allowed", "this exact command is not listed under commands in the config")
    deadline = time.monotonic() + timeout
    try:
        proc = subprocess.Popen(list(argv), shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=dict(_CHILD_ENV), cwd="/", start_new_session=True, close_fds=True)
    except (FileNotFoundError, PermissionError, NotADirectoryError):
        raise NoData("command_missing", "the program does not exist or cannot be run") from None
    except (OSError, ValueError) as e:
        raise NoData("command_failed", f"could not start ({type(e).__name__})") from None
    out = bytearray()
    try:
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                _kill_group(proc)
                raise NoData("command_timeout", f"no result within {timeout:g} s; the command and its children were stopped")
            ready, _, _ = select.select([fd], [], [], min(left, 0.5))
            if not ready:
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            out += chunk
            if len(out) > MAX_OUTPUT_BYTES:
                _kill_group(proc)
                raise NoData("command_output", f"more than {MAX_OUTPUT_BYTES} bytes of output; the command was stopped")
        try:
            rc = proc.wait(timeout=max(deadline - time.monotonic(), 0.1))
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            raise NoData("command_timeout", f"did not exit within {timeout:g} s; stopped") from None
    finally:
        _kill_group(proc)  # nothing the command started may outlive the run
        if proc.stdout is not None:
            proc.stdout.close()
        proc.wait()
    if rc != 0:
        raise NoData("command_failed", f"exit status {rc}")
    return _decode(bytes(out), "command_not_text", "the output")
