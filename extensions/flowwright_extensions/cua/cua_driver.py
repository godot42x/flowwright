"""Optional external cua-driver computer-use driver.

The driver talks to a per-session `cua-driver mcp` child over newline-delimited
JSON-RPC and can start and stop a private cua-driver daemon for that session.
Every MCP call is serialized, so parallel Flow branches cannot race snapshots or
input state; Action deadlines, cancellation and Provider abort terminate the MCP
process tree (including any in-flight tool call).
"""

from __future__ import annotations

import base64
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

from flowwright.actions import ActionContext
from flowwright.artifacts import truncate_text
from flowwright.errors import ActionError, ActionTimeout, AssertionFailure
from flowwright.process_control import new_process_group_kwargs, terminate_process_tree
from flowwright.redaction import Redactor

DEFAULT_TIMEOUT_S = 30.0
DEFAULT_STARTUP_TIMEOUT_S = 15.0
KILL_GRACE_S = 2.0
_POLL_S = 0.05
_CAPTURE_TIMEOUT_S = 5.0
_CAPTURE_MAX_ELEMENTS = 400
_CAPTURE_ERROR_LIMIT = 500
_STOP_TIMEOUT_S = 5.0
_END_SESSION_TIMEOUT_S = 5.0
_MCP_SHUTDOWN_GRACE_S = 0.5
_MCP_PROTOCOL_VERSION = "2024-11-05"
_MCP_CLIENT_INFO = {"name": "flowwright", "version": "0.1"}

# Tools whose input schema accepts the `session` label.
SESSION_TOOLS = frozenset({
    "click",
    "clipboard_read",
    "clipboard_write",
    "double_click",
    "drag",
    "get_desktop_state",
    "get_screen_size",
    "get_window_state",
    "hotkey",
    "invoke_menu",
    "move_cursor",
    "press_key",
    "right_click",
    "scroll",
    "set_value",
    "set_window_frame",
    "type_text",
    "verify_state",
})

_SCREENSHOT_OUT_TOOLS = frozenset({"get_window_state", "get_desktop_state"})
_ASSERTION_CODE_PARTS = ("not_found", "stale", "mismatch", "unsatisfied")
_INFRASTRUCTURE_CODE_PREFIXES = ("invalid_",)
_INFRASTRUCTURE_CODES = frozenset({
    "missing_field",
    "unknown_field",
    "unknown_tool",
    "unknown_tool_name",
})


class CuaUnavailable(RuntimeError):
    """The external cua-driver executable is unavailable."""


class _Interrupted(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _ensure_executable(argv: list[str]) -> list[str]:
    executable = shutil.which(argv[0])
    if executable is None:
        raise CuaUnavailable(
            f"cua-driver command {argv[0]!r} was not found; install cua-driver or set "
            "run.target.command / FLOWWRIGHT_CUA_COMMAND"
        )
    return [executable, *argv[1:]]


def resolve_command(target_command: Any = None) -> list[str]:
    """Resolve the cua-driver CLI prefix.

    Explicit `run.target.command` wins, then `FLOWWRIGHT_CUA_COMMAND`, then
    `cua-driver` on PATH and finally `~/.local/bin/cua-driver` when present.
    """
    if target_command is not None:
        if isinstance(target_command, str) and target_command:
            return _ensure_executable([target_command])
        if (
            isinstance(target_command, list)
            and target_command
            and all(isinstance(item, str) and item for item in target_command)
        ):
            return _ensure_executable(list(target_command))
        raise CuaUnavailable(
            "run.target.command must be a non-empty string or string list"
        )
    override = os.environ.get("FLOWWRIGHT_CUA_COMMAND")
    if override:
        return _ensure_executable([override])
    found = shutil.which("cua-driver")
    if found:
        return [found]
    local = Path.home() / ".local" / "bin" / (
        "cua-driver.exe" if os.name == "nt" else "cua-driver"
    )
    if local.is_file() and (os.name == "nt" or os.access(local, os.X_OK)):
        return [str(local)]
    raise CuaUnavailable(
        "cua-driver was not found on PATH or at ~/.local/bin/cua-driver; install it "
        "or set run.target.command / FLOWWRIGHT_CUA_COMMAND"
    )


def _private_socket(temp_dir: Path) -> str:
    if os.name == "nt":
        return rf"\\.\pipe\flowwright-cua-{uuid.uuid4().hex[:12]}"
    return str((temp_dir / "cua.sock").resolve())


def _content_texts(result: Mapping[str, Any]) -> list[str]:
    content = result.get("content")
    if not isinstance(content, list):
        return []
    texts: list[str] = []
    for block in content:
        if (
            isinstance(block, Mapping)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ):
            texts.append(block["text"])
    return texts


def _error_payload(result: Mapping[str, Any]) -> dict[str, Any]:
    structured = result.get("structuredContent")
    text = "\n".join(_content_texts(result)).strip()
    payload: dict[str, Any] = {}
    if isinstance(structured, Mapping):
        refusal = structured.get("refusal")
        if isinstance(refusal, Mapping) and (
            refusal.get("code") or refusal.get("message")
        ):
            payload["code"] = (
                refusal.get("code") or structured.get("code") or "refused"
            )
            for key in ("message", "detail", "suggestion"):
                value = refusal.get(key) or structured.get(key)
                if value:
                    payload[key] = value
        elif isinstance(structured.get("error"), Mapping):
            error = structured["error"]
            payload["code"] = error.get("code") or "tool_error"
            for key in ("message", "detail", "suggestion"):
                value = error.get(key) or structured.get(key)
                if value:
                    payload[key] = value
        elif isinstance(structured.get("code"), str):
            payload = dict(structured)
        else:
            payload = dict(structured)
    elif isinstance(structured, str):
        payload["message"] = structured
    if not payload.get("code"):
        payload["code"] = "tool_error"
    if (
        not any(payload.get(key) for key in ("message", "detail", "suggestion"))
        and text
    ):
        payload["message"] = text
    return payload


def _tool_error(
    action: str, payload: Mapping[str, Any], redactor: Redactor | None
) -> ActionError:
    code = str(payload.get("code") or "unknown")
    parts: list[str] = []
    for key in ("message", "detail", "suggestion"):
        value = payload.get(key)
        if value:
            parts.append(str(value))
    if not parts:
        parts.append(json.dumps(dict(payload), ensure_ascii=False)[:300])
    detail = "; ".join(parts)
    if redactor is not None:
        detail = redactor.redact_text(detail)
    message = f"cua.{action} failed [{code}]: {detail}"
    lowered = code.lower()
    if lowered in _INFRASTRUCTURE_CODES or any(
        lowered.startswith(prefix) for prefix in _INFRASTRUCTURE_CODE_PREFIXES
    ):
        return ActionError("infrastructure", message)
    if any(part in lowered for part in _ASSERTION_CODE_PARTS):
        return AssertionFailure(message)
    return ActionError("environment", message)


def _write_image_from_result(
    action: str, result: Mapping[str, Any], path: Path
) -> bool:
    raw: bytes | None = None
    structured = result.get("structuredContent")
    if isinstance(structured, Mapping):
        encoded = structured.get("screenshot_png_b64")
        if isinstance(encoded, str) and encoded:
            try:
                raw = base64.b64decode(encoded, validate=True)
            except Exception as error:
                raise ActionError(
                    "infrastructure",
                    f"cua.{action}: invalid screenshot_png_b64 payload: {error}",
                ) from error
    if raw is None:
        content = result.get("content")
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, Mapping) or block.get("type") != "image":
                    continue
                encoded = block.get("data")
                if not isinstance(encoded, str) or not encoded:
                    continue
                try:
                    raw = base64.b64decode(encoded, validate=True)
                except Exception as error:
                    raise ActionError(
                        "infrastructure",
                        f"cua.{action}: invalid MCP image payload: {error}",
                    ) from error
                break
    if raw is None:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    except OSError as error:
        raise ActionError(
            "environment", f"cua.{action}: cannot write screenshot {path}: {error}"
        ) from error
    return True


class CuaSession:
    """One serialized cua-driver session with optional managed daemon."""

    cua_session = True

    def __init__(
        self,
        command: list[str],
        *,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.command = list(command)
        self._extra_env = dict(env) if env else None
        self._state_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._active_process: subprocess.Popen[Any] | None = None
        self._daemon_process: subprocess.Popen[Any] | None = None
        self._daemon_owned = False
        self._daemon_log: Path | None = None
        self._temp_dir: Path | None = None
        self._socket: str | None = None
        self._closed = False
        self._closed_clean = False
        self._close_reason = ""
        self._close_notes = ""
        self._aborted = False
        self._abort_reason = ""
        self._started = False
        self._default_timeout_s = DEFAULT_TIMEOUT_S
        self._startup_timeout_s = DEFAULT_STARTUP_TIMEOUT_S
        self._default_target: dict[str, Any] = {}
        self._last_target: dict[str, Any] = {}
        self._session_id = ""
        self._snapshots: dict[tuple[int, int], str] = {}
        self._mcp_process: subprocess.Popen[Any] | None = None
        self._mcp_stdin: Any = None
        self._mcp_queue: queue.Queue[tuple[str, Any]] | None = None
        self._mcp_reader: threading.Thread | None = None
        self._mcp_ready = False
        self._mcp_log: Path | None = None
        self._request_id = 0

    @property
    def default_target(self) -> dict[str, Any]:
        return dict(self._default_target)

    @property
    def session_id(self) -> str:
        return self._session_id

    def remember_snapshot(self, pid: int, window_id: int, snapshot_id: str) -> None:
        with self._state_lock:
            self._snapshots[(int(pid), int(window_id))] = str(snapshot_id)

    def forget_snapshot(self, pid: int, window_id: int) -> None:
        with self._state_lock:
            self._snapshots.pop((int(pid), int(window_id)), None)

    def snapshot_for(self, pid: int, window_id: int) -> str | None:
        with self._state_lock:
            return self._snapshots.get((int(pid), int(window_id)))

    def note_target(self, target: Mapping[str, Any]) -> None:
        if target.get("desktop"):
            return
        with self._state_lock:
            merged = dict(self._last_target or self._default_target)
            for key in ("pid", "window_id"):
                if key in target:
                    merged[key] = target[key]
            self._last_target = merged

    def _driver_env(self) -> dict[str, str] | None:
        if not self._extra_env:
            return None
        env = dict(os.environ)
        env.update(self._extra_env)
        return env

    def _socket_flags(self) -> list[str]:
        return ["--socket", self._socket] if self._socket else []

    def start(self, target: Mapping[str, Any]) -> None:
        self._default_timeout_s = float(target.get("timeout_s", DEFAULT_TIMEOUT_S))
        self._startup_timeout_s = float(
            target.get("startup_timeout_s", DEFAULT_STARTUP_TIMEOUT_S)
        )
        self._session_id = str(
            target.get("session") or f"flowwright-{uuid.uuid4().hex[:12]}"
        )
        defaults = dict(target)
        defaults["timeout_s"] = self._default_timeout_s
        defaults["session"] = self._session_id
        self._default_target = defaults
        self._last_target = dict(defaults)
        socket = target.get("socket")
        self._socket = str(socket) if isinstance(socket, str) and socket else None
        self._temp_dir = Path(tempfile.mkdtemp(prefix="flowwright-cua-")).resolve()
        start_daemon = bool(target.get("start_daemon", True))
        if self._socket is None and start_daemon:
            self._socket = _private_socket(self._temp_dir)
        try:
            if not self._daemon_running(
                timeout_s=min(self._startup_timeout_s, 5.0)
            ):
                if not start_daemon:
                    raise ActionError(
                        "environment",
                        "cua-driver daemon is not running; start `cua-driver serve` "
                        "or enable run.target.start_daemon",
                    )
                self._start_daemon(
                    permissions_gate=bool(target.get("permissions_gate", False))
                )
            self._raw_call(
                "start_session",
                "start_session",
                {"session": self._session_id},
                timeout_s=self._startup_timeout_s,
            )
        except BaseException:
            self._cleanup_failed_start()
            raise
        self._started = True

    def _cleanup_failed_start(self) -> None:
        self._kill_mcp()
        with self._state_lock:
            daemon = self._daemon_process if self._daemon_owned else None
            self._daemon_process = None
            self._daemon_owned = False
        if daemon is not None and daemon.poll() is None:
            try:
                terminate_process_tree(daemon, KILL_GRACE_S)
            except Exception:
                pass
        self._remove_temp_dir()

    def _remove_temp_dir(self) -> None:
        temp_dir = self._temp_dir
        self._temp_dir = None
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def _daemon_running(self, timeout_s: float = 5.0) -> bool:
        argv = [*self.command, "status", *self._socket_flags()]
        try:
            returncode, _stdout, _stderr = self._exec_process(
                argv,
                label="cua-driver status",
                stdin_bytes=None,
                deadline=time.monotonic() + max(0.1, timeout_s),
                cancel=None,
                env=self._driver_env(),
            )
        except ActionTimeout:
            return False
        return returncode == 0

    def _daemon_log_tail(self, limit: int = 2000) -> str:
        if self._daemon_log is None:
            return ""
        try:
            text = self._daemon_log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return text[-limit:].strip()

    def _start_daemon(self, *, permissions_gate: bool) -> None:
        temp_dir = self._temp_dir
        if temp_dir is None:
            raise ActionError("environment", "cua-driver temp directory is missing")
        log_path = temp_dir / "daemon.log"
        argv = [*self.command, "serve", *self._socket_flags()]
        if not permissions_gate:
            argv.append("--no-permissions-gate")
        try:
            log_stream = log_path.open("ab")
        except OSError as error:
            raise ActionError(
                "environment", f"cannot open cua-driver daemon log: {error}"
            ) from error
        try:
            try:
                process = subprocess.Popen(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=log_stream,
                    stderr=subprocess.STDOUT,
                    env=self._driver_env(),
                    **new_process_group_kwargs(),
                )
            except OSError as error:
                raise ActionError(
                    "environment", f"cannot start cua-driver daemon: {error}"
                ) from error
        finally:
            log_stream.close()
        with self._state_lock:
            self._daemon_process = process
            self._daemon_owned = True
            self._daemon_log = log_path
        deadline = time.monotonic() + self._startup_timeout_s
        while time.monotonic() < deadline:
            if process.poll() is not None:
                tail = self._daemon_log_tail()
                raise ActionError(
                    "environment",
                    f"cua-driver daemon exited with code {process.returncode}"
                    + (f": {tail}" if tail else ""),
                )
            remaining = max(0.1, deadline - time.monotonic())
            if self._daemon_running(timeout_s=min(3.0, remaining)):
                return
            if process.poll() is not None:
                tail = self._daemon_log_tail()
                raise ActionError(
                    "environment",
                    f"cua-driver daemon exited with code {process.returncode}"
                    + (f": {tail}" if tail else ""),
                )
            time.sleep(min(_POLL_S, max(0.0, deadline - time.monotonic())))
        try:
            terminate_process_tree(process, KILL_GRACE_S)
        except Exception:
            pass
        tail = self._daemon_log_tail()
        raise ActionError(
            "environment",
            f"cua-driver daemon did not become ready within "
            f"{self._startup_timeout_s:g}s" + (f": {tail}" if tail else ""),
        )

    def _stop_owned_daemon(self) -> tuple[bool, str]:
        with self._state_lock:
            process = self._daemon_process
            owned = self._daemon_owned
        if not owned or process is None:
            return True, ""
        notes: list[str] = []
        if process.poll() is None:
            argv = [*self.command, "stop", *self._socket_flags()]
            try:
                self._exec_process(
                    argv,
                    label="cua-driver stop",
                    stdin_bytes=None,
                    deadline=time.monotonic() + _STOP_TIMEOUT_S,
                    cancel=None,
                    env=self._driver_env(),
                    allow_aborted=True,
                )
            except Exception as error:
                notes.append(f"stop command failed: {error}")
            deadline = time.monotonic() + KILL_GRACE_S
            while process.poll() is None and time.monotonic() < deadline:
                time.sleep(_POLL_S)
            if process.poll() is None:
                try:
                    terminate_process_tree(process, KILL_GRACE_S)
                except Exception as error:
                    notes.append(f"terminate failed: {error}")
        if process.poll() is None:
            notes.append("daemon did not exit")
            return False, "; ".join(notes)
        notes.append(f"stopped daemon (exit {process.returncode})")
        return True, "; ".join(notes)

    def _exec_process(
        self,
        argv: list[str],
        *,
        label: str,
        stdin_bytes: bytes | None,
        deadline: float,
        cancel: threading.Event | None,
        env: Mapping[str, str] | None,
        allow_aborted: bool = False,
    ) -> tuple[int | None, bytes, bytes]:
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=dict(env) if env is not None else None,
                **new_process_group_kwargs(),
            )
        except OSError as error:
            raise ActionError(
                "environment", f"{label}: cannot start {argv[0]!r}: {error}"
            ) from error
        with self._state_lock:
            if self._closed and not allow_aborted:
                closed_after_spawn = True
                aborted_after_spawn = False
            elif self._aborted and not allow_aborted:
                closed_after_spawn = False
                aborted_after_spawn = True
            else:
                closed_after_spawn = False
                aborted_after_spawn = False
                self._active_process = process
        if closed_after_spawn or aborted_after_spawn:
            self._terminate_process(process)
            if closed_after_spawn:
                raise ActionError("environment", f"{label}: session is closed")
            raise ActionTimeout(f"{label}: session was aborted")
        first = True
        stdout_bytes = b""
        stderr_bytes = b""
        try:
            while True:
                if cancel is not None and cancel.is_set():
                    raise _Interrupted("cancelled")
                if time.monotonic() >= deadline:
                    raise _Interrupted("timeout")
                remaining = max(0.001, deadline - time.monotonic())
                try:
                    stdout_bytes, stderr_bytes = process.communicate(
                        input=stdin_bytes if first else None,
                        timeout=min(_POLL_S, remaining),
                    )
                    break
                except subprocess.TimeoutExpired:
                    first = False
        except _Interrupted as stopped:
            self._terminate_process(process)
            if stopped.reason == "cancelled":
                raise ActionTimeout(f"{label}: run was cancelled") from None
            raise ActionTimeout(f"{label} timed out") from None
        finally:
            with self._state_lock:
                if self._active_process is process:
                    self._active_process = None
        return process.returncode, stdout_bytes, stderr_bytes

    def _terminate_process(self, process: subprocess.Popen[Any]) -> None:
        try:
            terminate_process_tree(process, KILL_GRACE_S)
        except Exception:
            pass
        try:
            process.communicate(timeout=0.2)
        except Exception:
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass

    def _next_request_id(self) -> int:
        with self._state_lock:
            self._request_id += 1
            return self._request_id

    def _mcp_log_tail(self, limit: int = 2000) -> str:
        log_path = self._mcp_log
        if log_path is None:
            return ""
        try:
            text = log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return text[-limit:].strip()

    def _mcp_read_loop(
        self, process: subprocess.Popen[Any], messages: queue.Queue[tuple[str, Any]]
    ) -> None:
        try:
            stream = process.stdout
            if stream is None:
                messages.put(("eof", None))
                return
            while True:
                line = stream.readline()
                if not line:
                    messages.put(("eof", None))
                    return
                if not line.strip():
                    continue
                try:
                    message = json.loads(line.decode("utf-8", errors="replace"))
                except json.JSONDecodeError as error:
                    messages.put((
                        "bad",
                        line[:300].decode("utf-8", errors="replace").strip()
                        or str(error),
                    ))
                    continue
                messages.put(("message", message))
        except Exception as error:
            messages.put(("read_error", str(error)))

    def _send_json(self, stdin: Any, payload: Mapping[str, Any], action: str) -> None:
        try:
            data = (json.dumps(dict(payload), ensure_ascii=False) + "\n").encode("utf-8")
            stdin.write(data)
            stdin.flush()
        except (OSError, ValueError) as error:
            raise ActionError(
                "environment",
                f"cua.{action}: cua-driver MCP connection closed: {error}",
            ) from error

    def _respond_server_request(
        self, stdin: Any, message: Mapping[str, Any], action: str
    ) -> None:
        method = message.get("method")
        response: dict[str, Any] = {"jsonrpc": "2.0", "id": message.get("id")}
        if method == "ping":
            response["result"] = {}
        else:
            response["error"] = {
                "code": -32601,
                "message": f"method not supported by flowwright: {method!r}",
            }
        try:
            self._send_json(stdin, response, action)
        except ActionError:
            pass

    def _rpc_raw(
        self,
        action: str,
        method: str,
        params: Mapping[str, Any],
        *,
        deadline: float,
        cancel: threading.Event | None,
        allow_aborted: bool,
        process: subprocess.Popen[Any],
        messages: queue.Queue[tuple[str, Any]],
        stdin: Any,
    ) -> dict[str, Any]:
        request_id = self._next_request_id()
        request: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": dict(params),
        }
        self._send_json(stdin, request, action)
        while True:
            with self._state_lock:
                closed = self._closed
                aborted = self._aborted
            if closed and not allow_aborted:
                raise ActionError("environment", f"cua.{action}: session is closed")
            if aborted and not allow_aborted:
                raise ActionTimeout(f"cua.{action}: session was aborted")
            if cancel is not None and cancel.is_set():
                raise ActionTimeout(f"cua.{action}: run was cancelled")
            now = time.monotonic()
            if now >= deadline:
                raise ActionTimeout(f"cua.{action} timed out")
            try:
                kind, value = messages.get(timeout=min(_POLL_S, deadline - now))
            except queue.Empty:
                if process.poll() is not None and messages.empty():
                    tail = self._mcp_log_tail()
                    raise ActionError(
                        "environment",
                        f"cua.{action}: cua-driver MCP exited with code "
                        f"{process.returncode}" + (f": {tail}" if tail else ""),
                    )
                continue
            if kind == "bad":
                raise ActionError(
                    "infrastructure",
                    f"cua.{action}: cua-driver MCP returned invalid JSON: {value}",
                )
            if kind == "read_error":
                raise ActionError(
                    "environment",
                    f"cua.{action}: cua-driver MCP read failed: {value}",
                )
            if kind == "eof":
                with self._state_lock:
                    closed = self._closed
                    aborted = self._aborted
                if closed and not allow_aborted:
                    raise ActionError("environment", f"cua.{action}: session is closed")
                if aborted and not allow_aborted:
                    raise ActionTimeout(f"cua.{action}: session was aborted")
                tail = self._mcp_log_tail()
                code = process.poll()
                raise ActionError(
                    "environment",
                    f"cua.{action}: cua-driver MCP closed"
                    + (f" (exit {code})" if code is not None else "")
                    + (f": {tail}" if tail else ""),
                )
            if not isinstance(value, Mapping):
                raise ActionError(
                    "infrastructure",
                    f"cua.{action}: cua-driver MCP returned a non-object message",
                )
            if "method" in value:
                if "id" in value:
                    self._respond_server_request(stdin, value, action)
                continue
            if value.get("id") == request_id:
                return dict(value)

    def _start_mcp(
        self,
        action: str,
        deadline: float,
        allow_aborted: bool,
    ) -> tuple[subprocess.Popen[Any], queue.Queue[tuple[str, Any]], Any, Path]:
        temp_dir = self._temp_dir
        if temp_dir is None:
            raise ActionError("environment", "cua-driver temp directory is missing")
        log_path = temp_dir / f"mcp-{uuid.uuid4().hex[:8]}.log"
        argv = [*self.command, "mcp", *self._socket_flags()]
        try:
            log_stream = log_path.open("ab")
        except OSError as error:
            raise ActionError(
                "environment", f"cannot open cua-driver MCP log: {error}"
            ) from error
        try:
            try:
                process = subprocess.Popen(
                    argv,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=log_stream,
                    env=self._driver_env(),
                    **new_process_group_kwargs(),
                )
            except OSError as error:
                raise ActionError(
                    "environment", f"cannot start cua-driver MCP: {error}"
                ) from error
        finally:
            log_stream.close()
        messages: queue.Queue[tuple[str, Any]] = queue.Queue()
        reader = threading.Thread(
            target=self._mcp_read_loop, args=(process, messages), daemon=True
        )
        reader.start()
        with self._state_lock:
            if (self._closed or self._aborted) and not allow_aborted:
                flags = (self._closed, self._aborted)
            else:
                flags = (False, False)
            if not any(flags):
                self._mcp_process = process
                self._mcp_stdin = process.stdin
                self._mcp_queue = messages
                self._mcp_reader = reader
                self._mcp_ready = False
                self._mcp_log = log_path
        if any(flags):
            self._terminate_process(process)
            if flags[0]:
                raise ActionError("environment", f"cua.{action}: session is closed")
            raise ActionTimeout(f"cua.{action}: session was aborted")
        handshake_deadline = min(
            deadline, time.monotonic() + self._startup_timeout_s
        )
        try:
            response = self._rpc_raw(
                action,
                "initialize",
                {
                    "protocolVersion": _MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": dict(_MCP_CLIENT_INFO),
                },
                deadline=handshake_deadline,
                cancel=None,
                allow_aborted=allow_aborted,
                process=process,
                messages=messages,
                stdin=process.stdin,
            )
            error = response.get("error")
            if error is not None:
                detail = (
                    error.get("message")
                    if isinstance(error, Mapping)
                    else str(error)
                )
                raise ActionError(
                    "environment",
                    f"cua.{action}: cua-driver MCP initialize failed: {detail}",
                )
            self._send_json(
                process.stdin,
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                action,
            )
            with self._state_lock:
                if self._mcp_process is process:
                    self._mcp_ready = True
        except BaseException:
            self._kill_mcp(process)
            raise
        return process, messages, process.stdin, log_path

    def _ensure_mcp(
        self, action: str, deadline: float, allow_aborted: bool
    ) -> tuple[subprocess.Popen[Any], queue.Queue[tuple[str, Any]], Any, Path]:
        with self._state_lock:
            if self._closed and not allow_aborted:
                raise ActionError("environment", f"cua.{action}: session is closed")
            if self._aborted and not allow_aborted:
                raise ActionTimeout(f"cua.{action}: session was aborted")
            process = self._mcp_process
            ready = self._mcp_ready
            messages = self._mcp_queue
            stdin = self._mcp_stdin
            log_path = self._mcp_log
        if (
            process is not None
            and ready
            and process.poll() is None
            and messages is not None
            and stdin is not None
            and log_path is not None
        ):
            return process, messages, stdin, log_path
        if process is not None:
            tail = self._mcp_log_tail()
            code = process.poll()
            self._kill_mcp()
            if self._started and not allow_aborted:
                raise ActionError(
                    "environment",
                    f"cua.{action}: cua-driver MCP process is not connected"
                    + (f" (exit {code})" if code is not None else "")
                    + (f": {tail}" if tail else ""),
                )
        elif self._started and not allow_aborted:
            raise ActionError(
                "environment",
                f"cua.{action}: cua-driver MCP session is unavailable",
            )
        return self._start_mcp(action, deadline, allow_aborted)

    def _kill_mcp(self, process: subprocess.Popen[Any] | None = None) -> None:
        with self._state_lock:
            target = self._mcp_process
            if target is None or (process is not None and target is not process):
                return
            self._mcp_process = None
            self._mcp_stdin = None
            self._mcp_queue = None
            self._mcp_reader = None
            self._mcp_ready = False
        try:
            terminate_process_tree(target, KILL_GRACE_S)
        except Exception:
            pass
        for stream in (target.stdin, target.stdout):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def _shutdown_mcp(self) -> tuple[bool, str]:
        with self._state_lock:
            process = self._mcp_process
            stdin = self._mcp_stdin
            reader = self._mcp_reader
            self._mcp_process = None
            self._mcp_stdin = None
            self._mcp_queue = None
            self._mcp_reader = None
            self._mcp_ready = False
        if process is None:
            return True, ""
        if stdin is not None:
            try:
                stdin.close()
            except Exception:
                pass
        if process.poll() is None:
            try:
                process.wait(timeout=_MCP_SHUTDOWN_GRACE_S)
            except subprocess.TimeoutExpired:
                try:
                    terminate_process_tree(process, KILL_GRACE_S)
                except Exception as error:
                    return False, f"terminate MCP failed: {error}"
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=0.5)
        if process.poll() is None:
            return False, "MCP process did not exit"
        return True, f"closed MCP (exit {process.returncode})"

    def _parse_tool_result(
        self,
        action: str,
        tool: str,
        result: Mapping[str, Any],
        redactor: Redactor | None,
    ) -> dict[str, Any]:
        if result.get("isError"):
            raise _tool_error(action, _error_payload(result), redactor)
        structured = result.get("structuredContent")
        if isinstance(structured, Mapping):
            return dict(structured)
        if structured is not None:
            return {"value": structured}
        texts = _content_texts(result)
        if texts:
            combined = "\n".join(texts).strip()
            try:
                parsed = json.loads(combined)
            except json.JSONDecodeError:
                return {"text": combined}
            if isinstance(parsed, Mapping):
                return dict(parsed)
            return {"value": parsed}
        return {}

    def _invoke_call(
        self,
        action: str,
        tool: str,
        tool_args: Mapping[str, Any],
        *,
        deadline: float,
        cancel: threading.Event | None,
        redactor: Redactor | None,
        screenshot_out_file: Path | None,
        allow_aborted: bool,
    ) -> dict[str, Any]:
        args = dict(tool_args)
        if screenshot_out_file is not None and tool in _SCREENSHOT_OUT_TOOLS:
            args["screenshot_out_file"] = str(Path(screenshot_out_file).resolve())
        process, messages, stdin, _log_path = self._ensure_mcp(
            action, deadline, allow_aborted
        )
        try:
            response = self._rpc_raw(
                action,
                "tools/call",
                {"name": tool, "arguments": args},
                deadline=deadline,
                cancel=cancel,
                allow_aborted=allow_aborted,
                process=process,
                messages=messages,
                stdin=stdin,
            )
        except ActionTimeout:
            self._kill_mcp(process)
            raise
        except ActionError:
            self._kill_mcp(process)
            raise
        error = response.get("error")
        if error is not None:
            code = error.get("code") if isinstance(error, Mapping) else None
            detail = (
                error.get("message")
                if isinstance(error, Mapping)
                else str(error)
            )
            if redactor is not None and detail is not None:
                detail = redactor.redact_text(str(detail))
            raise ActionError(
                "infrastructure",
                f"cua.{action} ({tool}) JSON-RPC error"
                + (f" [{code}]" if code is not None else "")
                + f": {detail}",
            )
        result = response.get("result")
        if not isinstance(result, Mapping):
            raise ActionError(
                "infrastructure",
                f"cua.{action} ({tool}) returned an invalid MCP result",
            )
        if (
            screenshot_out_file is not None
            and tool not in _SCREENSHOT_OUT_TOOLS
        ):
            _write_image_from_result(action, result, Path(screenshot_out_file))
        return self._parse_tool_result(action, tool, result, redactor)

    def _with_session(self, tool: str, tool_args: Mapping[str, Any]) -> dict[str, Any]:
        args = dict(tool_args)
        if tool in SESSION_TOOLS:
            args.setdefault("session", self._session_id)
        return args

    def _acquire_run_lock(
        self,
        action: str,
        deadline: float,
        cancel: threading.Event | None,
        allow_aborted: bool,
    ) -> None:
        while True:
            with self._state_lock:
                if self._closed and not allow_aborted:
                    raise ActionError(
                        "environment", f"cua.{action}: session is closed"
                    )
                if self._aborted and not allow_aborted:
                    raise ActionTimeout(f"cua.{action}: session was aborted")
            if cancel is not None and cancel.is_set():
                raise ActionTimeout(f"cua.{action}: run was cancelled")
            if time.monotonic() >= deadline:
                raise ActionTimeout(f"cua.{action} timed out")
            if self._run_lock.acquire(timeout=_POLL_S):
                return

    def call(
        self,
        context: ActionContext,
        action: str,
        tool: str,
        tool_args: Mapping[str, Any],
        *,
        timeout_s: float | None = None,
        grace_s: float = 0.0,
        screenshot_out_file: Path | None = None,
    ) -> dict[str, Any]:
        effective = (
            self._default_timeout_s if timeout_s is None else float(timeout_s)
        )
        if effective <= 0:
            raise ActionError(
                "infrastructure", f"cua.{action}: timeout_s must be positive"
            )
        deadline = time.monotonic() + effective + max(0.0, float(grace_s))
        context.check_active()
        if context.deadline is not None:
            deadline = min(deadline, context.deadline)
        args = self._with_session(tool, tool_args)
        self._acquire_run_lock(action, deadline, context.cancel, False)
        try:
            return self._invoke_call(
                action,
                tool,
                args,
                deadline=deadline,
                cancel=context.cancel,
                redactor=context.redactor,
                screenshot_out_file=screenshot_out_file,
                allow_aborted=False,
            )
        finally:
            self._run_lock.release()

    def _raw_call(
        self,
        action: str,
        tool: str,
        tool_args: Mapping[str, Any],
        *,
        timeout_s: float,
        allow_aborted: bool = False,
        redactor: Redactor | None = None,
        screenshot_out_file: Path | None = None,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.001, float(timeout_s))
        args = self._with_session(tool, tool_args)
        self._acquire_run_lock(action, deadline, None, allow_aborted)
        try:
            return self._invoke_call(
                action,
                tool,
                args,
                deadline=deadline,
                cancel=None,
                redactor=redactor,
                screenshot_out_file=screenshot_out_file,
                allow_aborted=allow_aborted,
            )
        finally:
            self._run_lock.release()

    def abort(self, reason: str) -> None:
        with self._state_lock:
            self._aborted = True
            self._abort_reason = str(reason)
            active = self._active_process
        self._kill_mcp()
        if active is not None:
            try:
                terminate_process_tree(active, KILL_GRACE_S)
            except Exception:
                pass

    def close(self) -> tuple[bool, str, str]:
        with self._state_lock:
            if self._closed:
                return self._closed_clean, self._close_reason, self._close_notes
            self._closed = True
        clean = True
        notes: list[str] = []
        acquired = self._run_lock.acquire(timeout=0.2)
        if not acquired:
            self._kill_mcp()
            acquired = self._run_lock.acquire(timeout=2.0)
        if acquired:
            try:
                self._invoke_call(
                    "end_session",
                    "end_session",
                    {"session": self._session_id},
                    deadline=time.monotonic() + _END_SESSION_TIMEOUT_S,
                    cancel=None,
                    redactor=None,
                    screenshot_out_file=None,
                    allow_aborted=True,
                )
            except Exception as error:
                notes.append(f"end_session failed: {error}")
            finally:
                self._run_lock.release()
        elif self._session_id:
            notes.append("skipped end_session (session busy)")
        closed_mcp, mcp_notes = self._shutdown_mcp()
        if not closed_mcp:
            clean = False
        if mcp_notes:
            notes.append(mcp_notes)
        stopped, stop_notes = self._stop_owned_daemon()
        if not stopped:
            clean = False
        if stop_notes:
            notes.append(stop_notes)
        self._remove_temp_dir()
        self._closed_clean = clean
        self._close_reason = (
            "cua session closed" if clean else "cua session did not close cleanly"
        )
        self._close_notes = "; ".join(notes)
        return self._closed_clean, self._close_reason, self._close_notes

    def _trim_state_for_failure(self, state: Any) -> Any:
        if not isinstance(state, Mapping):
            return state
        trimmed = dict(state)
        for key in ("elements", "tree_markdown", "screenshot_png_b64"):
            trimmed.pop(key, None)
        trimmed["trimmed"] = True
        return trimmed

    def capture_failure(self, failure: Any) -> dict[str, Any]:
        redactor = getattr(failure, "redactor", None) or Redactor()
        artifacts = getattr(failure, "artifacts", None)
        max_bytes = getattr(failure, "max_log_bytes", None)
        metadata: dict[str, Any] = {"provider": "cua"}
        with self._state_lock:
            if self._closed:
                return metadata
        target = dict(self._last_target or self._default_target)
        pid = target.get("pid")
        window_id = target.get("window_id")
        session_id = target.get("session") or self._session_id
        payload: dict[str, Any] = {
            "provider": "cua",
            "pid": pid,
            "window_id": window_id,
            "session": session_id,
        }
        metadata.update({"pid": pid, "window_id": window_id})
        if artifacts is not None:
            try:
                Path(artifacts).mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
        state: dict[str, Any] | None = None
        state_error: str | None = None
        screenshot_path = (
            Path(artifacts) / "failure.png" if artifacts is not None else None
        )
        if isinstance(pid, int) and isinstance(window_id, int):
            try:
                state = self._raw_call(
                    "capture_failure",
                    "get_window_state",
                    {
                        "pid": pid,
                        "window_id": window_id,
                        "include_screenshot": False,
                        "max_elements": _CAPTURE_MAX_ELEMENTS,
                    },
                    timeout_s=_CAPTURE_TIMEOUT_S,
                    allow_aborted=True,
                    redactor=redactor,
                    screenshot_out_file=screenshot_path,
                )
            except Exception as error:
                state_error = redactor.redact_text(str(error))[:_CAPTURE_ERROR_LIMIT]
        else:
            try:
                tree = self._raw_call(
                    "capture_failure",
                    "get_accessibility_tree",
                    {},
                    timeout_s=_CAPTURE_TIMEOUT_S,
                    allow_aborted=True,
                    redactor=redactor,
                )
                payload["accessibility_tree"] = tree
            except Exception as error:
                state_error = redactor.redact_text(str(error))[:_CAPTURE_ERROR_LIMIT]
        if state is not None:
            state_payload = dict(state)
            state_payload.pop("screenshot_png_b64", None)
            payload["state"] = state_payload
            metadata.update({
                "element_count": state.get("element_count"),
                "degraded": state.get("degraded"),
            })
            reason = state.get("degraded_reason")
            if reason:
                metadata["degraded_reason"] = redactor.redact_text(str(reason))
            if screenshot_path is not None and screenshot_path.is_file():
                metadata["screenshot"] = "failure.png"
        elif state_error:
            metadata["state_error"] = state_error
            payload["state_error"] = state_error
        if artifacts is not None:
            root = Path(artifacts)
            try:
                root.mkdir(parents=True, exist_ok=True)
                redacted = redactor.redact(payload)
                text = json.dumps(redacted, indent=2, ensure_ascii=False) + "\n"
                if max_bytes is not None and len(text.encode("utf-8")) > max_bytes:
                    if "state" in payload:
                        payload["state"] = self._trim_state_for_failure(
                            payload["state"]
                        )
                    payload["truncated"] = True
                    redacted_payload = redactor.redact(payload)
                    text = (
                        json.dumps(redacted_payload, indent=2, ensure_ascii=False)
                        + "\n"
                    )
                    if len(text.encode("utf-8")) > max_bytes:
                        text = (
                            json.dumps(
                                redacted_payload,
                                ensure_ascii=False,
                                separators=(",", ":"),
                            )
                            + "\n"
                        )
                    if len(text.encode("utf-8")) > max_bytes:
                        text = truncate_text(text, max_bytes, keep="head")
                (root / "failure.json").write_text(text, encoding="utf-8")
                metadata["details"] = "failure.json"
            except OSError:
                pass
        return {key: value for key, value in metadata.items() if value is not None}
