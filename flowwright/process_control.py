"""Cross-platform child process groups and tree termination."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from typing import Any


def _is_windows() -> bool:
    return os.name == "nt"


def new_process_group_kwargs() -> dict[str, Any]:
    if _is_windows():
        flag = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        return {"creationflags": flag} if flag else {}
    return {"start_new_session": True}


def _taskkill(pid: int, *, force: bool) -> int:
    arguments = ["taskkill", "/PID", str(pid), "/T"]
    if force:
        arguments.append("/F")
    try:
        completed = subprocess.run(
            arguments,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return 1
    return completed.returncode


def signal_process_tree(process: subprocess.Popen[Any], sig: int) -> None:
    if process.poll() is not None:
        return
    if not _is_windows():
        try:
            os.killpg(process.pid, sig)
            return
        except ProcessLookupError:
            return
        except OSError:
            pass
    try:
        process.send_signal(sig)
    except (OSError, ValueError):
        pass


def terminate_process_tree(process: subprocess.Popen[Any], timeout_s: float = 5.0) -> int | None:
    if process.poll() is not None:
        return process.returncode
    if _is_windows():
        graceful = _taskkill(process.pid, force=False)
        if graceful != 0:
            _taskkill(process.pid, force=True)
        try:
            return process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            pass
        _taskkill(process.pid, force=True)
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        try:
            return process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return process.poll()
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return process.poll()
    except OSError:
        try:
            process.terminate()
        except OSError:
            pass
    try:
        return process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return process.poll()
    except OSError:
        try:
            process.kill()
        except OSError:
            pass
    try:
        return process.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return process.poll()


def terminate_process_id(pid: int, timeout_s: float = 5.0) -> bool:
    """Stop a process launched with `new_process_group_kwargs` by its pid.

    Used when the process was started by another CLI process, so there is no
    `subprocess.Popen` handle to wait on. POSIX signals the process group `pid`;
    Windows uses `taskkill /T`. Returns whether the process is believed gone.
    """
    if pid <= 0:
        return False
    if _is_windows():
        if _taskkill(pid, force=True) == 0:
            return True
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return True
        return False
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        except OSError:
            return False
    if _wait_process_group_gone(pid, timeout_s):
        return True
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    except OSError:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return _wait_process_group_gone(pid, timeout_s)


def _wait_process_group_gone(pid: int, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
