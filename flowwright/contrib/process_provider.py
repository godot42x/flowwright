"""Generic local-process Provider with stdout/stderr log capture."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Mapping

from flowwright.artifacts import truncate_text
from flowwright.errors import ActionError
from flowwright.process_control import (
    new_process_group_kwargs,
    signal_process_tree,
    terminate_process_tree,
)
from flowwright.provider import BaseProvider, CloseOutcome
from flowwright.redaction import Redactor

DEFAULT_STOP_GRACE_S = 5.0
_TARGET_KEYS = {"command", "args", "cwd", "env", "stop_grace_s"}


class ProcessSession:
    def __init__(
        self,
        *,
        argv: list[str],
        process: subprocess.Popen[Any],
        cwd: Path | None,
        log_path: Path,
        temp_dir: Path,
        stop_grace_s: float,
    ) -> None:
        self.argv = list(argv)
        self.process = process
        self.cwd = cwd
        self.log_path = log_path
        self.temp_dir = temp_dir
        self.stop_grace_s = stop_grace_s

    @property
    def pid(self) -> int:
        return self.process.pid

    @property
    def returncode(self) -> int | None:
        return self.process.poll()

    def poll(self) -> int | None:
        return self.process.poll()

    def wait(self, timeout: float | None = None) -> int | None:
        try:
            return self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

    def log_text(self, lines: int | None = None) -> str:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        if lines is None or lines <= 0:
            return text
        return "\n".join(text.splitlines()[-lines:])

    def send_signal(self, sig: int) -> None:
        signal_process_tree(self.process, sig)

    def signal(self, sig: int) -> None:
        self.send_signal(sig)


def _signal_name(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        name = value.strip().upper()
        if not name.startswith("SIG"):
            name = "SIG" + name
        member = getattr(signal, name, None)
        if isinstance(member, int):
            return int(member)
    raise ValueError(f"unknown signal {value!r}")


class ProcessProvider(BaseProvider):
    capabilities = frozenset({"process", "filesystem"})

    def __init__(self, options: Mapping[str, Any] | None = None) -> None:
        self.options = dict(options or {})

    def build(self, run: Mapping[str, Any]) -> None:
        self._target(run)

    def setup(self, run: Mapping[str, Any]) -> None:
        self._target(run)

    def open(self, run: Mapping[str, Any]) -> ProcessSession:
        target = self._target(run)
        argv: list[str] = list(target["argv"])
        cwd_value = target.get("cwd")
        cwd = Path(str(cwd_value)).expanduser() if cwd_value is not None else None
        env = None
        extra_env = target.get("env")
        if isinstance(extra_env, Mapping):
            env = dict(os.environ)
            env.update({str(key): str(value) for key, value in extra_env.items()})
        temp_dir = Path(tempfile.mkdtemp(prefix="flowwright-process-"))
        log_path = temp_dir / "process.log"
        try:
            with log_path.open("wb") as log_stream:
                process = subprocess.Popen(
                    argv,
                    cwd=None if cwd is None else str(cwd),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log_stream,
                    stderr=subprocess.STDOUT,
                    **new_process_group_kwargs(),
                )
        except OSError as error:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise ActionError(
                "environment", f"cannot start process {argv[0]!r}: {error}"
            ) from error
        return ProcessSession(
            argv=argv,
            process=process,
            cwd=cwd,
            log_path=log_path,
            temp_dir=temp_dir,
            stop_grace_s=float(target.get("stop_grace_s", DEFAULT_STOP_GRACE_S)),
        )

    def close(self, session: ProcessSession) -> CloseOutcome:
        was_running = session.poll() is None
        try:
            code = terminate_process_tree(session.process, session.stop_grace_s)
            clean = code is not None or session.poll() is not None
            if was_running:
                reason = f"stopped process pid {session.pid} (exit {code})"
            else:
                reason = f"process exited {code}"
            notes = ""
            return CloseOutcome(clean, reason, notes)
        finally:
            shutil.rmtree(session.temp_dir, ignore_errors=True)

    def abort(self, session: Any, reason: str) -> None:
        process = getattr(session, "process", None)
        if process is not None:
            terminate_process_tree(
                process, float(getattr(session, "stop_grace_s", DEFAULT_STOP_GRACE_S))
            )

    def capture_failure(self, session: Any, failure: Any) -> dict[str, Any]:
        captured: dict[str, Any] = {
            "provider": "process",
            "pid": getattr(session, "pid", None),
            "returncode": getattr(session, "returncode", None),
        }
        log_path = getattr(session, "log_path", None)
        artifacts = getattr(failure, "artifacts", None)
        if log_path is not None and artifacts is not None:
            try:
                text = Path(log_path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            excerpt = "\n".join(text.splitlines()[-200:])
            redactor = getattr(failure, "redactor", None) or Redactor()
            excerpt = redactor.redact_text(excerpt)
            max_bytes = getattr(failure, "max_log_bytes", None)
            if max_bytes is not None:
                excerpt = truncate_text(excerpt, max_bytes, keep="tail").rstrip("\n")
            target = Path(artifacts) / "failure.log"
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(excerpt + ("\n" if excerpt else ""), encoding="utf-8")
                captured["log"] = "failure.log"
            except OSError:
                pass
        return {key: value for key, value in captured.items() if value is not None}

    @staticmethod
    def _target(run: Mapping[str, Any]) -> dict[str, Any]:
        target = run.get("target", {})
        if not isinstance(target, Mapping):
            raise ActionError("infrastructure", "run.target must be an object for provider 'process'")
        unknown = set(target) - _TARGET_KEYS
        if unknown:
            raise ActionError(
                "infrastructure", f"run.target has unknown key(s) {sorted(unknown)!r}"
            )
        raw_command = target.get("command")
        if isinstance(raw_command, str) and raw_command:
            argv = [raw_command]
        elif (
            isinstance(raw_command, list)
            and raw_command
            and all(isinstance(item, str) and item for item in raw_command)
        ):
            argv = list(raw_command)
        else:
            raise ActionError(
                "infrastructure", "run.target.command must be a non-empty string or string list"
            )
        args = target.get("args", [])
        if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
            raise ActionError("infrastructure", "run.target.args must be a list of strings")
        argv.extend(args)
        cwd = target.get("cwd")
        if cwd is not None and (not isinstance(cwd, str) or not cwd):
            raise ActionError("infrastructure", "run.target.cwd must be a non-empty string")
        env = target.get("env")
        if env is not None and (
            not isinstance(env, Mapping)
            or not all(isinstance(key, str) and isinstance(value, str) for key, value in env.items())
        ):
            raise ActionError("infrastructure", "run.target.env must map strings to strings")
        grace = target.get("stop_grace_s", DEFAULT_STOP_GRACE_S)
        if isinstance(grace, bool) or not isinstance(grace, (int, float)) or grace < 0:
            raise ActionError("infrastructure", "run.target.stop_grace_s must be >= 0")
        return {
            "argv": argv,
            "cwd": cwd,
            "env": env,
            "stop_grace_s": float(grace),
        }


def create_provider(options: Mapping[str, Any] | None = None) -> ProcessProvider:
    return ProcessProvider(options)
