from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import flowwright_extensions
from flowwright.actions import ActionContext
from flowwright.descriptor import ProviderDescriptor
from flowwright.errors import (
    ActionError,
    ActionTimeout,
    AssertionFailure,
    ExecutionError,
)
from flowwright.redaction import Redactor
from flowwright.sdk import ProviderConformanceMixin
from flowwright.trace import TraceWriter
from flowwright_extensions.cua import cua_driver
from flowwright_extensions.cua.cua_actions import (
    REGISTRY_VERSION,
    create_registry,
)
from flowwright_extensions.cua.cua_driver import CuaSession
from flowwright_extensions.cua.cua_provider import CuaProvider, create_provider

from .helpers import png_rgb

CONTRIB = Path(flowwright_extensions.__file__).resolve().parent / "cua"

FAKE_CUA = r"""
import base64
import json
import os
import signal
import subprocess
import sys
import time

state_path, log_path = sys.argv[1], sys.argv[2]
argv = sys.argv[3:]


def read_state():
    try:
        with open(state_path, encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return {}


def socket_value(args):
    for index, item in enumerate(args):
        if item == "--socket" and index + 1 < len(args):
            return args[index + 1]
    return None


def marker_path(args):
    sock = socket_value(args)
    if sock and os.name == "nt" and sock.startswith("\\\\.\\pipe\\"):
        name = sock.rsplit("\\", 1)[-1]
        return os.path.join(os.path.dirname(state_path), name + ".running")
    return (sock + ".running") if sock else (state_path + ".default.running")


def record(entry, state=None):
    state = state or read_state()
    entry.setdefault("pid", os.getpid())
    probe = state.get("env_probe")
    if isinstance(probe, list):
        entry["env"] = {
            name: os.environ.get(name) for name in probe if isinstance(name, str)
        }
    data = (json.dumps(entry, ensure_ascii=True) + "\n").encode("utf-8")
    with open(log_path + ".lock", "a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            deadline = time.monotonic() + 5.0
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.01)
            try:
                append_log(data)
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                append_log(data)
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def append_log(data):
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    descriptor = os.open(log_path, flags, 0o644)
    try:
        remaining = memoryview(data)
        while remaining:
            remaining = remaining[os.write(descriptor, remaining):]
    finally:
        os.close(descriptor)


def pick(state, key):
    if key == "initialize":
        spec = state.get("initialize")
        if spec is None:
            return {}
    else:
        spec = state.get("responses", {}).get(key)
        if spec is None:
            spec = state.get("default")
        if spec is None:
            return {"structured": {}}
    if isinstance(spec, list):
        counter = state_path + ".counter." + key
        try:
            with open(counter, encoding="utf-8") as handle:
                index = int(handle.read())
        except Exception:
            index = 0
        with open(counter, "w", encoding="utf-8") as handle:
            handle.write(str(index + 1))
        spec = spec[min(index, len(spec) - 1)] if spec else {}
    return spec if isinstance(spec, dict) else {"structured": spec}


def maybe_sleep(spec):
    delay = spec.get("sleep", 0)
    if delay:
        time.sleep(float(delay))


def write_png_if_needed(state, spec, tool, args):
    if tool not in ("get_window_state", "get_desktop_state"):
        return
    target = args.get("screenshot_out_file")
    if not isinstance(target, str) or not target:
        return
    if spec.get("skip_screenshot") or not state.get("write_screenshot", True):
        return
    encoded = spec.get("screenshot_png_b64", state.get("screenshot_png_b64"))
    if not isinstance(encoded, str) or not encoded:
        return
    data = base64.b64decode(encoded)
    parent = os.path.dirname(target)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(target, "wb") as handle:
        handle.write(data)


def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=True) + "\n")
    sys.stdout.flush()


subcommand = argv[0] if argv else ""

if subcommand in ("status", "stop", "serve", "call"):
    state = read_state()
    entry = {"kind": "cli", "argv": argv}
    if subcommand == "status":
        record(entry, state)
        if os.path.exists(marker_path(argv)):
            sys.stdout.write("Cua Driver daemon is running\n")
            sys.exit(0)
        sys.stderr.write("Cua Driver daemon is not running\n")
        sys.exit(1)
    if subcommand == "stop":
        record(entry, state)
        try:
            os.remove(marker_path(argv))
        except OSError:
            pass
        sys.exit(0)
    if subcommand == "call":
        record(entry, state)
        sys.stdout.write("unexpected CLI call\n")
        sys.exit(1)
    record(entry, state)
    behavior = state.get("serve_behavior", "normal")
    if behavior == "exit":
        sys.stderr.write(str(state.get("serve_stderr", "fake daemon exited")))
        sys.stderr.flush()
        sys.exit(int(state.get("serve_exit", 2)))
    if behavior == "hang":
        time.sleep(60)
        sys.exit(0)
    marker = marker_path(argv)
    parent = os.path.dirname(marker)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(marker, "w", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))

    def cleanup(*_args):
        try:
            os.remove(marker)
        except OSError:
            pass
        os._exit(0)

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, cleanup)
        except Exception:
            pass
    try:
        while os.path.exists(marker):
            time.sleep(0.05)
    finally:
        try:
            os.remove(marker)
        except OSError:
            pass
    sys.exit(0)

if subcommand == "mcp":
    initial_state = read_state()
    record({"kind": "mcp", "argv": argv}, initial_state)
    for raw_line in sys.stdin:
        if not raw_line.strip():
            continue
        try:
            message = json.loads(raw_line)
        except Exception:
            send({
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "parse error"},
            })
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method == "notifications/initialized":
            continue
        if request_id is None and method != "tools/call":
            continue
        state = read_state()
        if method == "initialize":
            spec = pick(state, "initialize")
            record({
                "kind": "mcp",
                "argv": argv,
                "rpc_method": "initialize",
                "params": message.get("params", {}),
            }, state)
            maybe_sleep(spec)
            if "raw" in spec:
                sys.stdout.write(str(spec["raw"]) + "\n")
                sys.stdout.flush()
                continue
            if spec.get("crash"):
                sys.stderr.write(str(spec.get("stderr", "mcp crashed")))
                sys.stderr.flush()
                os._exit(int(spec.get("exit", 5)))
            if "rpc_error" in spec:
                send({
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": spec["rpc_error"],
                })
                continue
            result = spec.get("result") or {"capabilities": {"tools": {}}}
            send({"jsonrpc": "2.0", "id": request_id, "result": result})
            continue
        if method == "tools/call":
            params = message.get("params", {})
            tool = params.get("name")
            arguments = params.get("arguments") or {}
            spec = pick(state, tool)
            entry = {
                "kind": "mcp",
                "argv": argv,
                "rpc_method": "tools/call",
                "tool": tool,
                "arguments": arguments,
            }
            if spec.get("spawn_child"):
                child = subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(60)"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                entry["child_pid"] = child.pid
            record(entry, state)
            maybe_sleep(spec)
            if "raw" in spec:
                sys.stdout.write(str(spec["raw"]) + "\n")
                sys.stdout.flush()
                continue
            if spec.get("crash"):
                sys.stderr.write(str(spec.get("stderr", "mcp crashed")))
                sys.stderr.flush()
                os._exit(int(spec.get("exit", 5)))
            if "rpc_error" in spec:
                send({
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": spec["rpc_error"],
                })
                continue
            write_png_if_needed(state, spec, tool, arguments)
            result = {}
            if "no_structured" not in spec:
                structured = spec.get("structured", {})
                result["structuredContent"] = structured
            else:
                structured = None
            content = spec.get("content")
            if content is None:
                text = spec.get("text")
                if text is None:
                    if isinstance(structured, dict) and structured:
                        text = json.dumps(structured, ensure_ascii=True)
                    elif spec.get("is_error"):
                        text = "fake tool error"
                    else:
                        text = "ok"
                content = [{"type": "text", "text": str(text)}]
            result["content"] = content
            if spec.get("is_error"):
                result["isError"] = True
            send({"jsonrpc": "2.0", "id": request_id, "result": result})
            continue
        if request_id is not None:
            send({
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": "unknown method"},
            })
    sys.exit(0)

record({"kind": "cli", "argv": argv}, read_state())
sys.exit(1)
"""

CUA_ACTIONS = (
    "cua.accessibility_tree",
    "cua.bring_to_front",
    "cua.check_permissions",
    "cua.click",
    "cua.clipboard_read",
    "cua.clipboard_write",
    "cua.desktop_state",
    "cua.double_click",
    "cua.drag",
    "cua.health_report",
    "cua.hotkey",
    "cua.invoke_menu",
    "cua.kill_app",
    "cua.launch_app",
    "cua.list_apps",
    "cua.list_windows",
    "cua.move_cursor",
    "cua.press_key",
    "cua.right_click",
    "cua.screen_size",
    "cua.scroll",
    "cua.set_value",
    "cua.set_window_frame",
    "cua.state",
    "cua.type_text",
    "cua.wait",
)

PNG = png_rgb(3, 2, lambda _x, _y: (10, 20, 30))
PNG_B64 = base64.b64encode(PNG).decode("ascii")


def context(
    artifacts: Path | None = None,
    *,
    session=None,
    cancel=None,
    deadline=None,
    pointer="/steps/0",
):
    values = {
        "session": session,
        "flow_id": "cua.test",
        "pointer": pointer,
        "trace": TraceWriter(),
        "artifacts": artifacts,
        "deadline": deadline,
    }
    if cancel is not None:
        values["cancel"] = cancel
    return ActionContext(**values)


def pid_alive(pid: int) -> bool:
    if os.name != "posix":
        return False
    probe = subprocess.run(
        ["ps", "-o", "pid=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0 and str(pid) in probe.stdout


def wait_pid_gone(testcase: unittest.TestCase, pid: int, timeout: float = 3.0) -> None:
    if os.name != "posix":
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return
        time.sleep(0.05)
    subprocess.run(
        ["kill", "-9", str(pid)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    testcase.fail(f"child process {pid} was left alive")


class CuaProviderConformance(ProviderConformanceMixin, unittest.TestCase):
    provider_factory = staticmethod(create_provider)
    provider_descriptor_path = CONTRIB / "cua.provider.json"
    sample_target = {"pid": 7, "window_id": 42, "timeout_s": 5}


class CuaCommandResolutionTests(unittest.TestCase):
    def test_resolution_precedence_and_local_fallback(self):
        available = {"xcua": "/bin/xcua", "other": "/bin/other", "cua-driver": "/bin/cua-driver"}

        def which(name):
            return available.get(name)

        with mock.patch.object(cua_driver.shutil, "which", side_effect=which):
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(cua_driver.resolve_command("xcua"), ["/bin/xcua"])
                self.assertEqual(
                    cua_driver.resolve_command(["xcua", "--flag"]),
                    ["/bin/xcua", "--flag"],
                )
                self.assertEqual(
                    cua_driver.resolve_command(), ["/bin/cua-driver"]
                )
            with mock.patch.dict(
                os.environ, {"FLOWWRIGHT_CUA_COMMAND": "other"}, clear=True
            ):
                self.assertEqual(cua_driver.resolve_command(), ["/bin/other"])
                self.assertEqual(
                    cua_driver.resolve_command("xcua"), ["/bin/xcua"]
                )
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            local_name = "cua-driver.exe" if os.name == "nt" else "cua-driver"
            local = home / ".local" / "bin" / local_name
            local.parent.mkdir(parents=True)
            local.write_text("#!/bin/sh\n", encoding="utf-8")
            local.chmod(0o755)
            with mock.patch.object(cua_driver.shutil, "which", return_value=None):
                with mock.patch.dict(os.environ, {}, clear=True):
                    with mock.patch.object(
                        cua_driver.Path, "home", return_value=home
                    ):
                        self.assertEqual(cua_driver.resolve_command(), [str(local)])
        with mock.patch.object(cua_driver.shutil, "which", return_value=None):
            with mock.patch.dict(os.environ, {}, clear=True):
                with mock.patch.object(
                    cua_driver.Path, "home", return_value=Path("/nonexistent-home")
                ):
                    with self.assertRaises(cua_driver.CuaUnavailable):
                        cua_driver.resolve_command()
        for bad in ("", [], ["ok", 1], [""], 3):
            with self.subTest(command=bad):
                with self.assertRaises(cua_driver.CuaUnavailable):
                    cua_driver.resolve_command(bad)

    def test_private_socket_is_isolated(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory).resolve()
            socket_path = cua_driver._private_socket(temp)
            if os.name == "nt":
                self.assertTrue(socket_path.startswith(r"\\.\pipe\flowwright-cua-"))
            else:
                self.assertEqual(socket_path, str(temp / "cua.sock"))


class CuaTestCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.artifacts = self.root / "run"
        self.artifacts.mkdir()
        self.state_file = self.root / "state.json"
        self.log_file = self.root / "log.jsonl"
        self.script = self.root / "fake_cua.py"
        self.script.write_text(FAKE_CUA, encoding="utf-8")
        self.provider = CuaProvider()
        self.registry = create_registry()
        self.set_state()

    def command(self) -> list[str]:
        return [
            sys.executable,
            str(self.script),
            str(self.state_file),
            str(self.log_file),
        ]

    def target(self, **overrides) -> dict:
        target = {
            "command": self.command(),
            "session": "sess-1",
            "timeout_s": 5.0,
        }
        for key, value in overrides.items():
            if value is None:
                target.pop(key, None)
            else:
                target[key] = value
        return target

    def run_target(self, **overrides) -> dict:
        return {"provider": "cua", "target": self.target(**overrides)}

    def set_state(self, responses=None, default=None, **extra) -> None:
        payload = {
            "responses": dict(responses or {}),
            "screenshot_png_b64": PNG_B64,
        }
        if default is not None:
            payload["default"] = default
        payload.update(extra)
        self.state_file.write_text(json.dumps(payload), encoding="utf-8")
        for counter in self.root.glob(self.state_file.name + ".counter.*"):
            counter.unlink()

    def set_default(self, spec: dict) -> None:
        self.state_file.write_text(
            json.dumps({
                "responses": {},
                "default": spec,
                "screenshot_png_b64": PNG_B64,
            }),
            encoding="utf-8",
        )

    def invocations(self) -> list[dict]:
        if not self.log_file.is_file():
            return []
        entries = []
        for line in self.log_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as error:
                raise AssertionError(
                    f"invalid JSONL line {line!r} in {self.log_file}"
                ) from error
        return entries

    def cli_calls(self) -> list[dict]:
        return [item for item in self.invocations() if item.get("kind") == "cli"]

    def mcp_entries(self) -> list[dict]:
        return [item for item in self.invocations() if item.get("kind") == "mcp"]

    def tool_calls(self, tool: str | None = None) -> list[dict]:
        calls = [
            item
            for item in self.mcp_entries()
            if item.get("rpc_method") == "tools/call"
        ]
        if tool is not None:
            calls = [item for item in calls if item.get("tool") == tool]
        return calls

    def clear_log(self) -> None:
        if self.log_file.exists():
            self.log_file.unlink()

    def open_session(self, **overrides):
        run = self.run_target(**overrides)
        self.provider.setup(run)
        session = self.provider.open(run)
        self.addCleanup(lambda: self.provider.close(session))
        return session

    def invoke(self, name: str, args: dict, session, *, ctx=None):
        return self.registry.invoke(
            ctx or context(self.artifacts, session=session), name, args
        )

    @staticmethod
    def state_result(**overrides) -> dict:
        result = {
            "snapshot_id": "s00000001",
            "element_count": 2,
            "degraded": False,
            "elements": [
                {
                    "element_index": 0,
                    "element_token": "s00000001:0",
                    "role": "button",
                    "label": "Save",
                },
                {
                    "element_index": 2,
                    "element_token": "s00000001:2",
                    "role": "button",
                    "label": "Run",
                },
            ],
            "tree_markdown": "button Save\nbutton Run",
        }
        result.update(overrides)
        return result


class CuaProviderTests(CuaTestCase):
    def test_target_validation_rejects_bad_shapes(self):
        bad_targets = [
            {"unknown": True},
            {"command": ""},
            {"command": []},
            {"command": ["ok", 1]},
            {"env": {"A": 1}},
            {"socket": ""},
            {"session": None},
            {"start_daemon": "yes"},
            {"permissions_gate": 1},
            {"pid": 0},
            {"pid": True},
            {"window_id": -1},
            {"window_id": True},
            {"timeout_s": 0},
            {"startup_timeout_s": -1},
            {"timeout_s": True},
        ]
        for target in bad_targets:
            with self.subTest(target=target):
                with self.assertRaises(ActionError) as caught:
                    self.provider.build({"target": target})
                self.assertEqual(caught.exception.category, "infrastructure")

    def test_descriptor_target_schema(self):
        descriptor = ProviderDescriptor.load(CONTRIB / "cua.provider.json")
        self.assertEqual(
            descriptor.validate_target(
                {
                    "socket": "/tmp/cua.sock",
                    "start_daemon": True,
                    "permissions_gate": False,
                    "pid": 7,
                    "window_id": 42,
                    "timeout_s": 5,
                }
            ),
            [],
        )
        for bad in (
            {"unknown": True},
            {"pid": 0},
            {"window_id": -1},
            {"command": []},
            {"socket": ""},
            {"timeout_s": 0},
        ):
            with self.subTest(bad=bad):
                self.assertTrue(descriptor.validate_target(bad))

    def test_missing_command_is_an_environment_error(self):
        with mock.patch.object(
            cua_driver,
            "resolve_command",
            side_effect=cua_driver.CuaUnavailable("missing cua command"),
        ):
            with self.assertRaises(ActionError) as caught:
                self.provider.setup({"target": {}})
        self.assertEqual(caught.exception.category, "environment")
        self.assertIn("missing cua command", str(caught.exception))

    def test_managed_private_daemon_and_mcp_lifecycle(self):
        session = self.open_session()
        private_socket = session._socket
        self.assertTrue(private_socket)
        temp_dir = session._temp_dir
        self.assertIsNotNone(temp_dir)
        self.assertTrue(str(temp_dir) in private_socket or os.name == "nt")
        cli = self.cli_calls()
        self.assertEqual(cli[0]["argv"][0], "status")
        self.assertEqual(
            cli[0]["argv"][1:], ["--socket", private_socket]
        )
        serve = [item for item in cli if item["argv"][0] == "serve"]
        self.assertEqual(len(serve), 1)
        self.assertEqual(
            serve[0]["argv"],
            [
                "serve",
                "--socket",
                private_socket,
                "--no-permissions-gate",
            ],
        )
        mcp_entries = self.mcp_entries()
        self.assertTrue(mcp_entries)
        self.assertEqual(
            mcp_entries[0]["argv"],
            ["mcp", "--socket", private_socket],
        )
        self.assertEqual(
            [item["arguments"] for item in self.tool_calls("start_session")],
            [{"session": "sess-1"}],
        )
        daemon = session._daemon_process
        self.assertIsNotNone(daemon)
        session.close()
        outcome = self.provider.close(session)
        self.assertTrue(outcome.clean, outcome.notes)
        self.assertIn("stopped daemon", outcome.notes)
        self.assertEqual(
            [item["arguments"] for item in self.tool_calls("end_session")],
            [{"session": "sess-1"}],
        )
        stop = [item for item in self.cli_calls() if item["argv"][0] == "stop"]
        self.assertEqual(len(stop), 1)
        self.assertEqual(stop[0]["argv"], ["stop", "--socket", private_socket])
        self.assertIsNotNone(daemon.poll())
        self.assertIsNone(session._mcp_process)
        self.assertFalse(temp_dir.exists())
        self.assertFalse(any(item["argv"][0] == "call" for item in self.cli_calls()))

    def test_explicit_socket_and_attached_daemon(self):
        socket_path = self.root / "explicit.sock"
        session = self.open_session(
            socket=str(socket_path), session="attach-1"
        )
        self.assertEqual(session._socket, str(socket_path))
        serve = [
            item
            for item in self.cli_calls()
            if item["argv"][0] == "serve"
        ]
        self.assertEqual(
            serve[0]["argv"],
            ["serve", "--socket", str(socket_path), "--no-permissions-gate"],
        )
        self.assertEqual(
            self.mcp_entries()[0]["argv"],
            ["mcp", "--socket", str(socket_path)],
        )
        session.close()
        self.assertTrue(self.provider.close(session).clean)
        self.assertIn("stop", [item["argv"][0] for item in self.cli_calls()])

        self.clear_log()
        Path(str(socket_path) + ".running").write_text("1", encoding="utf-8")
        attached = self.open_session(
            socket=str(socket_path),
            start_daemon=False,
            session="attach-2",
        )
        self.assertFalse(
            any(item["argv"][0] == "serve" for item in self.cli_calls())
        )
        self.assertEqual(
            self.mcp_entries()[0]["argv"],
            ["mcp", "--socket", str(socket_path)],
        )
        attached.close()
        outcome = self.provider.close(attached)
        self.assertTrue(outcome.clean, outcome.notes)
        self.assertFalse(
            any(item["argv"][0] == "stop" for item in self.cli_calls())
        )
        self.assertTrue(Path(str(socket_path) + ".running").exists())

    def test_attach_mode_requires_running_daemon(self):
        socket_path = self.root / "absent.sock"
        run = self.run_target(
            socket=str(socket_path), start_daemon=False
        )
        self.provider.setup(run)
        with self.assertRaises(ActionError) as caught:
            self.provider.open(run)
        self.assertEqual(caught.exception.category, "environment")
        self.assertIn("daemon is not running", str(caught.exception))
        self.assertFalse(
            any(item["argv"][0] == "serve" for item in self.cli_calls())
        )
        self.assertFalse(self.mcp_entries())

    def test_permissions_gate_and_env_are_forwarded(self):
        self.set_state(env_probe=["FLOWWRIGHT_CUA_TEST_ENV"])
        session = self.open_session(
            permissions_gate=True,
            env={"FLOWWRIGHT_CUA_TEST_ENV": "forwarded"},
        )
        serve = [
            item
            for item in self.cli_calls()
            if item["argv"][0] == "serve"
        ][0]
        self.assertNotIn("--no-permissions-gate", serve["argv"])
        self.assertEqual(serve["env"]["FLOWWRIGHT_CUA_TEST_ENV"], "forwarded")
        mcp_init = [
            item
            for item in self.mcp_entries()
            if item.get("rpc_method") == "initialize"
        ][0]
        self.assertEqual(mcp_init["env"]["FLOWWRIGHT_CUA_TEST_ENV"], "forwarded")
        session.close()
        self.assertTrue(self.provider.close(session).clean)

    def test_daemon_startup_failures_clean_up(self):
        self.set_state(
            serve_behavior="exit",
            serve_exit=4,
            serve_stderr="serve exploded",
        )
        run = self.run_target(startup_timeout_s=2.0)
        self.provider.setup(run)
        with self.assertRaises(ActionError) as caught:
            self.provider.open(run)
        self.assertEqual(caught.exception.category, "environment")
        self.assertIn("serve exploded", str(caught.exception))
        self.assertFalse(self.mcp_entries())

        self.clear_log()
        self.set_state(serve_behavior="hang")
        run = self.run_target(startup_timeout_s=0.4)
        started = time.monotonic()
        with self.assertRaises(ActionError) as caught:
            self.provider.open(run)
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertIn("did not become ready", str(caught.exception))
        serve = [
            item
            for item in self.cli_calls()
            if item["argv"][0] == "serve"
        ][0]
        wait_pid_gone(self, serve["pid"])

    def test_mcp_initialize_failure_cleans_up_daemon(self):
        self.set_state(
            initialize={
                "rpc_error": {"code": -32000, "message": "init boom"}
            }
        )
        run = self.run_target()
        self.provider.setup(run)
        with self.assertRaises(ActionError) as caught:
            self.provider.open(run)
        self.assertEqual(caught.exception.category, "environment")
        self.assertIn("init boom", str(caught.exception))
        mcp_init = [
            item
            for item in self.mcp_entries()
            if item.get("rpc_method") == "initialize"
        ]
        self.assertEqual(len(mcp_init), 1)
        wait_pid_gone(self, mcp_init[0]["pid"])
        serve = [
            item
            for item in self.cli_calls()
            if item["argv"][0] == "serve"
        ][0]
        wait_pid_gone(self, serve["pid"])

    def test_session_label_is_generated_and_only_sent_to_session_tools(self):
        self.set_state(
            responses={
                "get_window_state": {"structured": self.state_result()},
            }
        )
        session = self.open_session(session=None, pid=7, window_id=42)
        generated = session.session_id
        self.assertTrue(generated.startswith("flowwright-"))
        self.assertNotEqual(generated, "sess-1")
        self.assertEqual(
            self.tool_calls("start_session")[-1]["arguments"],
            {"session": generated},
        )
        self.invoke("cua.state", {}, session)
        self.invoke("cua.list_apps", {}, session)
        self.invoke("cua.health_report", {}, session)
        self.invoke("cua.clipboard_read", {}, session)
        calls = self.tool_calls()
        by_tool = {}
        for item in calls:
            by_tool.setdefault(item["tool"], []).append(item["arguments"])
        state_args = by_tool["get_window_state"][-1]
        self.assertEqual(state_args["pid"], 7)
        self.assertEqual(state_args["window_id"], 42)
        self.assertEqual(state_args["session"], generated)
        self.assertNotIn("session", by_tool["list_apps"][-1])
        self.assertNotIn("session", by_tool["health_report"][-1])
        self.assertEqual(by_tool["clipboard_read"][-1]["session"], generated)
        session.close()
        self.assertTrue(self.provider.close(session).clean)
        self.assertEqual(
            self.tool_calls("end_session")[-1]["arguments"],
            {"session": generated},
        )

    def test_parallel_actions_share_one_mcp_process_and_serialize(self):
        self.set_default({
            "sleep": 0.15,
            "structured": {"snapshot_id": "s00000001"},
        })
        session = self.open_session(pid=7, window_id=42)
        results: list[object] = []
        errors: list[BaseException] = []

        def worker():
            try:
                results.append(self.invoke("cua.state", {}, session))
            except BaseException as error:
                errors.append(error)

        started = time.monotonic()
        threads = [threading.Thread(target=worker, daemon=True) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5.0)
        elapsed = time.monotonic() - started
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertGreaterEqual(elapsed, 0.25)
        self.assertEqual(
            len([
                item
                for item in self.mcp_entries()
                if item.get("rpc_method") == "initialize"
            ]),
            1,
        )
        self.assertEqual(len(self.tool_calls("get_window_state")), 2)


class CuaActionTests(CuaTestCase):
    def test_registry_exposes_all_cua_actions(self):
        self.assertEqual(REGISTRY_VERSION, "flowwright-extensions-cua-1")
        self.assertEqual(self.registry.registry_version, REGISTRY_VERSION)
        for name in CUA_ACTIONS:
            with self.subTest(name=name):
                spec = self.registry.get(name)
                self.assertIsNotNone(spec)
                self.assertIn("cua", spec.providers)
        self.assertEqual(
            self.registry.get("cua.kill_app").danger, "destructive"
        )
        for name in CUA_ACTIONS:
            if name != "cua.kill_app":
                self.assertEqual(self.registry.get(name).danger, "none")
        self.assertEqual(
            self.registry.get("cua.health_report").effects, ("read",)
        )
        self.assertEqual(
            self.registry.get("cua.click").effects, ("external",)
        )

    def test_read_metadata_and_window_actions_map_tools(self):
        self.set_default({"structured": {}})
        session = self.open_session(pid=7, window_id=42)
        self.clear_log()
        self.invoke("cua.health_report", {"include": ["tcc"], "skip": ["ax"]}, session)
        self.invoke(
            "cua.check_permissions",
            {"prompt": False, "probe_direct_capture": True},
            session,
        )
        self.invoke("cua.list_apps", {}, session)
        self.invoke("cua.list_windows", {}, session)
        self.invoke("cua.list_windows", {"pid": 9, "on_screen_only": True}, session)
        self.invoke("cua.accessibility_tree", {}, session)
        self.invoke("cua.screen_size", {}, session)
        self.invoke(
            "cua.launch_app",
            {
                "bundle_id": "com.demo.app",
                "urls": ["https://example.test/a"],
                "additional_arguments": ["--new"],
                "creates_new_application_instance": True,
                "webkit_inspector_port": 9222,
            },
            session,
        )
        self.invoke("cua.kill_app", {"pid": 9}, session)
        self.invoke("cua.bring_to_front", {"pid": 9, "window_id": 5}, session)
        self.invoke(
            "cua.set_window_frame",
            {"window_id": 5, "x": 1, "y": 2, "width": 300, "height": 200},
            session,
        )
        self.invoke("cua.invoke_menu", {"path": ["File", "Save"]}, session)
        self.invoke("cua.clipboard_read", {"include_text": False}, session)
        self.invoke("cua.clipboard_write", {"text": "hello"}, session)
        self.invoke("cua.clipboard_write", {"image_path": "shot.png"}, session)
        self.invoke("cua.clipboard_write", {"file_path": "doc.txt"}, session)
        self.invoke(
            "cua.move_cursor",
            {"x": 10, "y": 20, "scope": "desktop", "cursor_id": "arrow"},
            session,
        )
        self.invoke(
            "cua.launch_app", {"name": "Demo", "urls": []}, session
        )
        with self.assertRaises(ActionError) as caught:
            self.invoke("cua.launch_app", {}, session)
        self.assertEqual(caught.exception.category, "infrastructure")
        with self.assertRaises(ExecutionError):
            self.invoke(
                "cua.clipboard_write",
                {"text": "a", "image_path": "b.png"},
                session,
            )
        calls = [
            (item["tool"], item["arguments"]) for item in self.tool_calls()
        ]
        expected = [
            ("health_report", {"include": ["tcc"], "skip": ["ax"]}),
            (
                "check_permissions",
                {"prompt": False, "probe_direct_capture": True},
            ),
            ("list_apps", {}),
            ("list_windows", {"pid": 7}),
            ("list_windows", {"pid": 9, "on_screen_only": True}),
            ("get_accessibility_tree", {}),
            ("get_screen_size", {"session": "sess-1"}),
            (
                "launch_app",
                {
                    "bundle_id": "com.demo.app",
                    "urls": ["https://example.test/a"],
                    "additional_arguments": ["--new"],
                    "creates_new_application_instance": True,
                    "webkit_inspector_port": 9222,
                },
            ),
            ("kill_app", {"pid": 9}),
            ("bring_to_front", {"pid": 9, "window_id": 5}),
            (
                "set_window_frame",
                {
                    "pid": 7,
                    "window_id": 5,
                    "x": 1,
                    "y": 2,
                    "width": 300,
                    "height": 200,
                    "session": "sess-1",
                },
            ),
            (
                "invoke_menu",
                {
                    "pid": 7,
                    "window_id": 42,
                    "path": ["File", "Save"],
                    "session": "sess-1",
                },
            ),
            (
                "clipboard_read",
                {"include_text": False, "session": "sess-1"},
            ),
            ("clipboard_write", {"text": "hello", "session": "sess-1"}),
            ("clipboard_write", {"image_path": "shot.png", "session": "sess-1"}),
            ("clipboard_write", {"file_path": "doc.txt", "session": "sess-1"}),
            (
                "move_cursor",
                {
                    "x": 10,
                    "y": 20,
                    "scope": "desktop",
                    "cursor_id": "arrow",
                    "session": "sess-1",
                },
            ),
            ("launch_app", {"name": "Demo", "urls": []}),
        ]
        self.assertEqual(calls, expected)

    def test_state_screenshots_and_snapshot_cache(self):
        self.set_state(
            responses={
                "get_window_state": [
                    {
                        "structured": {
                            **self.state_result(),
                            "screenshot_png_b64": "ignored-by-file-output",
                        }
                    },
                    {
                        "structured": self.state_result(
                            snapshot_id="s00000002"
                        )
                    },
                    {
                        "is_error": True,
                        "structured": {"code": "window_id_not_found"},
                    },
                ],
                "click": {"structured": {}},
            }
        )
        session = self.open_session(pid=7, window_id=42)
        result = self.invoke(
            "cua.state",
            {
                "query": "Save",
                "max_elements": 10,
                "max_depth": 3,
                "screenshot": True,
                "path": "shots/state.png",
            },
            session,
        )
        saved = self.artifacts / "shots" / "state.png"
        self.assertEqual(result["screenshot"]["path"], str(saved))
        self.assertEqual(result["screenshot"]["width"], 3)
        self.assertEqual(result["screenshot"]["height"], 2)
        self.assertNotIn("screenshot_png_b64", result)
        self.assertEqual(result["artifact"]["name"], "state")
        self.assertEqual(result["artifact"]["path"], "shots/state.png")
        self.assertEqual(result["artifact"]["role"], "screenshot")
        self.assertEqual(saved.read_bytes(), PNG)
        first = self.tool_calls("get_window_state")[-1]["arguments"]
        self.assertEqual(first["pid"], 7)
        self.assertEqual(first["window_id"], 42)
        self.assertEqual(first["session"], "sess-1")
        self.assertEqual(first["query"], "Save")
        self.assertEqual(first["max_elements"], 10)
        self.assertEqual(first["max_depth"], 3)
        self.assertIs(first["include_screenshot"], True)
        self.assertEqual(
            Path(first["screenshot_out_file"]).resolve(), saved.resolve()
        )

        self.invoke("cua.click", {"element_index": 2}, session)
        click_args = self.tool_calls("click")[-1]["arguments"]
        self.assertEqual(click_args["element_index"], 2)
        self.assertEqual(click_args["snapshot_id"], "s00000001")
        self.assertEqual(click_args["window_id"], 42)

        self.invoke("cua.state", {"window_id": 43}, session)
        second = self.tool_calls("get_window_state")[-1]["arguments"]
        self.assertEqual(second["include_screenshot"], False)
        self.assertNotIn("screenshot_out_file", second)
        self.invoke("cua.click", {"window_id": 43, "element_index": 0}, session)
        self.assertEqual(
            self.tool_calls("click")[-1]["arguments"]["snapshot_id"],
            "s00000002",
        )
        self.invoke(
            "cua.click",
            {"element_index": 0, "snapshot_id": "s-explicit"},
            session,
        )
        self.assertEqual(
            self.tool_calls("click")[-1]["arguments"]["snapshot_id"],
            "s-explicit",
        )
        self.invoke(
            "cua.click",
            {"window_id": 43, "element_token": "s00000002:0"},
            session,
        )
        token_args = self.tool_calls("click")[-1]["arguments"]
        self.assertEqual(token_args["element_token"], "s00000002:0")
        self.assertNotIn("snapshot_id", token_args)

        with self.assertRaises(AssertionFailure) as caught:
            self.invoke("cua.state", {"window_id": 43}, session)
        self.assertEqual(caught.exception.category, "assertion")
        self.assertIn("window_id_not_found", str(caught.exception))
        with self.assertRaises(ActionError) as missing:
            self.invoke("cua.click", {"window_id": 43, "element_index": 0}, session)
        self.assertEqual(missing.exception.category, "infrastructure")
        self.assertIn("snapshot_id", str(missing.exception))

        for args in (
            {"element_index": 0, "element_token": "tok"},
            {"element_index": 0, "x": 1, "y": 2},
            {"snapshot_id": "s00000001"},
            {"x": 1},
            {"scope": "desktop"},
            {"scope": "desktop", "pid": 7, "x": 1, "y": 2},
            {},
        ):
            with self.subTest(args=args):
                with self.assertRaises(ActionError) as invalid:
                    self.invoke("cua.click", args, session)
                self.assertEqual(invalid.exception.category, "infrastructure")

        self.set_state(responses={
            "get_window_state": {"structured": self.state_result()},
        })
        other = self.invoke(
            "cua.state",
            {"screenshot": True},
            session,
            ctx=context(self.artifacts, session=session, pointer="/steps/9"),
        )
        self.assertEqual(
            other["screenshot"]["path"], str(self.artifacts / "cua-steps-9.png")
        )

        self.set_state(responses={
            "get_window_state": {
                "skip_screenshot": True,
                "structured": self.state_result(),
            }
        })
        with self.assertRaises(ActionError) as no_file:
            self.invoke(
                "cua.state",
                {"screenshot": True, "path": "missing.png"},
                session,
            )
        self.assertEqual(no_file.exception.category, "environment")
        self.assertIn("did not write screenshot", str(no_file.exception))

        self.set_state(
            responses={"get_window_state": {"structured": self.state_result()}},
            screenshot_png_b64=base64.b64encode(b"not png").decode("ascii"),
        )
        with self.assertRaises(ActionError) as bad_png:
            self.invoke(
                "cua.state",
                {"screenshot": True, "path": "bad.png"},
                session,
            )
        self.assertEqual(bad_png.exception.category, "environment")
        self.assertIn("unreadable PNG", str(bad_png.exception))

        with self.assertRaises(ActionError) as no_artifacts:
            self.invoke(
                "cua.state",
                {"screenshot": True},
                session,
                ctx=context(None, session=session),
            )
        self.assertEqual(no_artifacts.exception.category, "environment")
        with self.assertRaises(ActionError) as path_without_flag:
            self.invoke("cua.state", {"path": "x.png"}, session)
        self.assertEqual(path_without_flag.exception.category, "infrastructure")

    def test_desktop_state_screenshot(self):
        self.set_default({"structured": {"width": 100, "height": 50}})
        session = self.open_session()
        result = self.invoke(
            "cua.desktop_state", {"path": "shots/desk.png"}, session
        )
        saved = self.artifacts / "shots" / "desk.png"
        self.assertEqual(result["screenshot"]["path"], str(saved))
        self.assertEqual(result["screenshot"]["width"], 3)
        self.assertEqual(result["screenshot"]["height"], 2)
        self.assertEqual(saved.read_bytes(), PNG)
        args = self.tool_calls("get_desktop_state")[-1]["arguments"]
        self.assertEqual(args["session"], "sess-1")
        self.assertEqual(
            Path(args["screenshot_out_file"]).resolve(), saved.resolve()
        )
        default_path = self.artifacts / "cua-steps-0.png"
        result = self.invoke("cua.desktop_state", {}, session)
        self.assertEqual(result["screenshot"]["path"], str(default_path))
        with self.assertRaises(ActionError) as no_artifacts:
            self.invoke(
                "cua.desktop_state",
                {},
                session,
                ctx=context(None, session=session),
            )
        self.assertEqual(no_artifacts.exception.category, "environment")

    def test_input_actions_map_arguments_and_scopes(self):
        self.set_default({"structured": {}})
        session = self.open_session(pid=7, window_id=42)
        self.clear_log()
        self.invoke(
            "cua.click",
            {
                "element_token": "s00000001:2",
                "button": "right",
                "count": 2,
                "modifier": ["cmd", "shift"],
                "action": "press",
                "delivery_mode": "foreground",
                "from_zoom": True,
            },
            session,
        )
        self.invoke("cua.click", {"x": 15.5, "y": 25}, session)
        self.invoke(
            "cua.click", {"scope": "desktop", "x": 3, "y": 4}, session
        )
        self.invoke(
            "cua.double_click", {"element_token": "tok:1", "delivery_mode": "background"}, session
        )
        self.invoke(
            "cua.right_click",
            {"element_token": "tok:1", "modifier": ["cmd"], "delivery_mode": "background"},
            session,
        )
        self.invoke(
            "cua.drag",
            {
                "from_x": 1,
                "from_y": 2,
                "to_x": 3,
                "to_y": 4,
                "button": "left",
                "duration_ms": 100,
                "steps": 4,
                "modifier": ["shift"],
                "delivery_mode": "foreground",
                "from_zoom": True,
            },
            session,
        )
        self.invoke(
            "cua.drag",
            {
                "scope": "desktop",
                "from_x": 5,
                "from_y": 6,
                "to_x": 7,
                "to_y": 8,
            },
            session,
        )
        self.invoke(
            "cua.type_text",
            {
                "text": "hello",
                "element_token": "tok:2",
                "delay_ms": 10,
                "delivery_mode": "background",
            },
            session,
        )
        self.invoke(
            "cua.type_text",
            {"text": "desktop text", "scope": "desktop"},
            session,
        )
        self.invoke(
            "cua.press_key",
            {
                "key": "Return",
                "modifiers": ["cmd"],
                "element_token": "tok:3",
                "delivery_mode": "foreground",
            },
            session,
        )
        self.invoke("cua.press_key", {"key": "Escape", "scope": "desktop"}, session)
        self.invoke(
            "cua.hotkey",
            {"keys": ["cmd", "a"], "element_token": "tok:4", "delivery_mode": "background"},
            session,
        )
        self.invoke("cua.hotkey", {"keys": ["cmd", "c"], "scope": "desktop"}, session)
        self.invoke(
            "cua.set_value",
            {"value": "secret", "element_token": "tok:5"},
            session,
        )
        self.invoke(
            "cua.scroll",
            {
                "direction": "down",
                "by": "page",
                "amount": 3,
                "element_token": "tok:6",
                "delivery_mode": "foreground",
            },
            session,
        )
        self.invoke(
            "cua.scroll",
            {
                "direction": "up",
                "scope": "desktop",
                "x": 10,
                "y": 20,
            },
            session,
        )
        calls = [
            (item["tool"], item["arguments"]) for item in self.tool_calls()
        ]
        self.assertEqual(
            calls[0],
            (
                "click",
                {
                    "pid": 7,
                    "window_id": 42,
                    "element_token": "s00000001:2",
                    "button": "right",
                    "count": 2,
                    "modifier": ["cmd", "shift"],
                    "action": "press",
                    "delivery_mode": "foreground",
                    "from_zoom": True,
                    "session": "sess-1",
                },
            ),
        )
        self.assertEqual(
            calls[1][1],
            {
                "pid": 7,
                "window_id": 42,
                "x": 15.5,
                "y": 25,
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[2][1],
            {"scope": "desktop", "x": 3, "y": 4, "session": "sess-1"},
        )
        self.assertEqual(
            calls[3][1],
            {
                "pid": 7,
                "window_id": 42,
                "element_token": "tok:1",
                "delivery_mode": "background",
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[4][1],
            {
                "pid": 7,
                "window_id": 42,
                "element_token": "tok:1",
                "modifier": ["cmd"],
                "delivery_mode": "background",
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[5][1],
            {
                "pid": 7,
                "window_id": 42,
                "from_x": 1,
                "from_y": 2,
                "to_x": 3,
                "to_y": 4,
                "button": "left",
                "duration_ms": 100,
                "steps": 4,
                "modifier": ["shift"],
                "delivery_mode": "foreground",
                "from_zoom": True,
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[6][1],
            {
                "scope": "desktop",
                "from_x": 5,
                "from_y": 6,
                "to_x": 7,
                "to_y": 8,
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[7][1],
            {
                "pid": 7,
                "window_id": 42,
                "text": "hello",
                "element_token": "tok:2",
                "delay_ms": 10,
                "delivery_mode": "background",
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[8][1],
            {"scope": "desktop", "text": "desktop text", "session": "sess-1"},
        )
        self.assertEqual(
            calls[9][1],
            {
                "pid": 7,
                "window_id": 42,
                "key": "Return",
                "modifiers": ["cmd"],
                "element_token": "tok:3",
                "delivery_mode": "foreground",
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[10][1],
            {"scope": "desktop", "key": "Escape", "session": "sess-1"},
        )
        self.assertEqual(
            calls[11][1],
            {
                "pid": 7,
                "window_id": 42,
                "keys": ["cmd", "a"],
                "element_token": "tok:4",
                "delivery_mode": "background",
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[12][1],
            {"scope": "desktop", "keys": ["cmd", "c"], "session": "sess-1"},
        )
        self.assertEqual(
            calls[13][1],
            {
                "pid": 7,
                "window_id": 42,
                "value": "secret",
                "element_token": "tok:5",
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[14][1],
            {
                "pid": 7,
                "window_id": 42,
                "direction": "down",
                "by": "page",
                "amount": 3,
                "element_token": "tok:6",
                "delivery_mode": "foreground",
                "session": "sess-1",
            },
        )
        self.assertEqual(
            calls[15][1],
            {
                "scope": "desktop",
                "direction": "up",
                "x": 10,
                "y": 20,
                "session": "sess-1",
            },
        )
        with self.assertRaises(ActionError) as desktop_scroll:
            self.invoke(
                "cua.scroll", {"direction": "up", "scope": "desktop"}, session
            )
        self.assertEqual(desktop_scroll.exception.category, "infrastructure")
        for name, args in (
            ("cua.hotkey", {"keys": ["cmd"]}),
            ("cua.scroll", {"direction": "up", "amount": 51}),
            ("cua.drag", {"from_x": 1, "from_y": 2, "to_x": 3}),
            ("cua.type_text", {}),
            ("cua.press_key", {}),
            ("cua.set_window_frame", {"x": 0, "y": 0, "width": 0, "height": 10}),
            ("cua.invoke_menu", {"path": []}),
        ):
            with self.subTest(name=name, args=args):
                with self.assertRaises(ExecutionError):
                    self.invoke(name, args, session)

    def test_wait_action_modes_and_screenshot_evidence(self):
        self.set_state(
            responses={
                "verify_state": [
                    {
                        "sleep": 0.25,
                        "structured": {
                            "status": "satisfied",
                            "predicates": [
                                {"index": 0, "status": "satisfied"}
                            ],
                            "stable": True,
                        },
                    },
                    {
                        "structured": {
                            "status": "unsatisfied",
                            "predicates": [
                                {
                                    "index": 0,
                                    "status": "unknown",
                                    "unknown_reason": "ax_absent",
                                }
                            ],
                            "stable": False,
                        }
                    },
                    {
                        "content": [
                            {"type": "text", "text": "satisfied"},
                            {
                                "type": "image",
                                "mimeType": "image/png",
                                "data": PNG_B64,
                            },
                        ],
                        "structured": {
                            "status": "satisfied",
                            "predicates": [
                                {"index": 0, "status": "satisfied"}
                            ],
                        },
                    },
                ]
            }
        )
        session = self.open_session(pid=7, window_id=42)
        self.clear_log()
        result = self.invoke(
            "cua.wait",
            {
                "expect": [{"window": {"exists": True}}],
                "timeout_ms": 1500,
                "stable_samples": 3,
                "timeout_s": 0.1,
            },
            session,
        )
        self.assertEqual(result["status"], "satisfied")
        args = self.tool_calls("verify_state")[-1]["arguments"]
        self.assertEqual(args["pid"], 7)
        self.assertEqual(args["window_id"], 42)
        self.assertEqual(args["expect"], [{"window": {"exists": True}}])
        self.assertEqual(args["timeout_ms"], 1500)
        self.assertEqual(args["stable_samples"], 3)
        self.assertEqual(args["session"], "sess-1")
        self.assertNotIn("include_screenshot", args)

        with self.assertRaises(AssertionFailure) as caught:
            self.invoke(
                "cua.wait", {"expect": [{"window": {"exists": True}}]}, session
            )
        self.assertIn("status=unsatisfied", str(caught.exception))
        self.assertIn("#0=unknown", str(caught.exception))
        self.assertIn("ax_absent", str(caught.exception))

        result = self.invoke(
            "cua.wait",
            {
                "expect": [{"window": {"exists": True}}],
                "screenshot": True,
                "path": "shots/wait.png",
            },
            session,
        )
        saved = self.artifacts / "shots" / "wait.png"
        self.assertEqual(result["screenshot"]["path"], str(saved))
        self.assertEqual(result["screenshot"]["width"], 3)
        self.assertEqual(result["screenshot"]["height"], 2)
        self.assertEqual(saved.read_bytes(), PNG)
        args = self.tool_calls("verify_state")[-1]["arguments"]
        self.assertIs(args["include_screenshot"], True)
        self.assertNotIn("screenshot_out_file", args)

        for bad in (
            {"expect": []},
            {"expect": [{"window": {"exists": True}}] * 9},
            {"expect": [{"window": {"exists": True}}], "timeout_ms": 10001},
            {"expect": [{"window": {"exists": True}}], "stable_samples": 6},
            {"expect": [{"window": {"exists": True}}], "expect_extra": True},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ExecutionError):
                    self.invoke("cua.wait", bad, session)

    def test_tool_errors_json_rpc_errors_and_transport_failures(self):
        self.set_state(
            responses={
                "list_windows": [
                    {
                        "is_error": True,
                        "structured": {"code": "window_id_not_found"},
                        "content": [{"type": "text", "text": "window gone"}],
                    },
                    {
                        "is_error": True,
                        "structured": {"code": "stale_snapshot"},
                    },
                    {
                        "is_error": True,
                        "structured": {
                            "status": "refused",
                            "refusal": {
                                "code": "protected_resource_scope_invalid",
                                "message": "not allowed",
                            },
                        },
                    },
                    {
                        "is_error": True,
                        "structured": {"code": "invalid_params"},
                    },
                    {
                        "is_error": True,
                        "structured": {"code": "unknown_field"},
                    },
                    {
                        "is_error": True,
                        "structured": {"code": "mystery_code"},
                    },
                    {
                        "is_error": True,
                        "text": "plain text failure",
                        "no_structured": True,
                    },
                    {
                        "is_error": True,
                        "structured": {
                            "code": "app_busy",
                            "message": "busy now",
                        },
                    },
                    {
                        "rpc_error": {
                            "code": -32602,
                            "message": "bad rpc params",
                        }
                    },
                    {"raw": "not json"},
                ]
            }
        )
        session = self.open_session()
        expected = [
            (AssertionFailure, "assertion", "window_id_not_found"),
            (AssertionFailure, "assertion", "stale_snapshot"),
            (ActionError, "environment", "protected_resource_scope_invalid"),
            (ActionError, "infrastructure", "invalid_params"),
            (ActionError, "infrastructure", "unknown_field"),
            (ActionError, "environment", "mystery_code"),
            (ActionError, "environment", "plain text failure"),
            (ActionError, "environment", "busy now"),
            (ActionError, "infrastructure", "bad rpc params"),
            (ActionError, "infrastructure", "invalid JSON"),
        ]
        self.clear_log()
        for index, (error_type, category, text) in enumerate(expected):
            with self.subTest(index=index, text=text):
                with self.assertRaises(error_type) as caught:
                    self.invoke("cua.list_windows", {}, session)
                self.assertEqual(caught.exception.category, category)
                self.assertIn(text, str(caught.exception))
        with self.assertRaises(ActionError) as unavailable:
            self.invoke("cua.list_windows", {}, session)
        self.assertEqual(unavailable.exception.category, "environment")
        session.close()
        self.assertTrue(self.provider.close(session).clean)

        self.clear_log()
        self.set_state(
            responses={
                "list_windows": {
                    "crash": True,
                    "exit": 7,
                    "stderr": "mcp exploded",
                }
            }
        )
        second = self.open_session(session="crash-session")
        with self.assertRaises(ActionError) as crashed:
            self.invoke("cua.list_windows", {}, second)
        self.assertEqual(crashed.exception.category, "environment")
        self.assertIn("mcp exploded", str(crashed.exception))
        with self.assertRaises(ActionError) as after_crash:
            self.invoke("cua.list_windows", {}, second)
        self.assertEqual(after_crash.exception.category, "environment")
        second.close()
        self.assertTrue(self.provider.close(second).clean)


class CuaFailureAndCancellationTests(CuaTestCase):
    def test_timeout_cancel_and_abort_terminate_mcp_tree(self):
        self.set_state(
            responses={
                "click": {
                    "sleep": 30,
                    "spawn_child": True,
                    "structured": {},
                }
            }
        )
        session = self.open_session(pid=7, window_id=42)
        self.clear_log()
        started = time.monotonic()
        with self.assertRaises(ActionTimeout) as caught:
            self.invoke(
                "cua.click",
                {"element_token": "tok:1", "timeout_s": 0.25},
                session,
            )
        self.assertEqual(caught.exception.category, "timeout")
        self.assertLess(time.monotonic() - started, 5.0)
        entry = self.tool_calls("click")[-1]
        wait_pid_gone(self, entry["child_pid"])
        with self.assertRaises(ActionError) as after_timeout:
            self.invoke("cua.list_windows", {}, session)
        self.assertEqual(after_timeout.exception.category, "environment")
        session.close()
        self.assertTrue(self.provider.close(session).clean)

    def test_cancel_before_and_during_call(self):
        self.set_state(
            responses={
                "click": {"sleep": 30, "spawn_child": True, "structured": {}}
            }
        )
        session = self.open_session(pid=7, window_id=42)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(ActionTimeout) as cancelled:
            self.invoke(
                "cua.click",
                {"element_token": "tok:1"},
                session,
                ctx=context(self.artifacts, session=session, cancel=cancel),
            )
        self.assertIn("cancelled", str(cancelled.exception))

        self.clear_log()
        cancel = threading.Event()
        timer = threading.Timer(0.15, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        with self.assertRaises(ActionTimeout) as cancelled_during:
            self.invoke(
                "cua.click",
                {"element_token": "tok:1", "timeout_s": 20},
                session,
                ctx=context(self.artifacts, session=session, cancel=cancel),
            )
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertIn("cancelled", str(cancelled_during.exception))
        entry = self.tool_calls("click")[-1]
        wait_pid_gone(self, entry["child_pid"])
        session.close()
        self.assertTrue(self.provider.close(session).clean)

    def test_abort_restarts_mcp_for_capture_failure(self):
        self.set_state(
            responses={
                "click": {"sleep": 30, "spawn_child": True, "structured": {}},
                "get_window_state": {
                    "structured": {
                        "snapshot_id": "s-after",
                        "element_count": 2,
                        "degraded": False,
                        "elements": [
                            {"role": "text", "label": "password=hunter2"},
                            {"role": "button", "label": "Retry"},
                        ],
                        "tree_markdown": "password=hunter2\nbutton Retry",
                    }
                },
            }
        )
        session = self.open_session(pid=7, window_id=42)
        self.clear_log()
        box: dict = {}

        def worker():
            try:
                self.invoke(
                    "cua.click",
                    {"element_token": "tok:1", "timeout_s": 20},
                    session,
                )
            except BaseException as error:
                box["error"] = error

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        deadline = time.monotonic() + 3.0
        while not self.tool_calls("click") and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(self.tool_calls("click"))
        self.provider.abort(session, "test abort")
        thread.join(3.0)
        self.assertFalse(thread.is_alive())
        self.assertIsInstance(box.get("error"), ActionTimeout)
        child_pid = self.tool_calls("click")[-1]["child_pid"]
        wait_pid_gone(self, child_pid)

        captured = self.provider.capture_failure(
            session,
            SimpleNamespace(
                artifacts=self.artifacts,
                redactor=Redactor(),
                max_log_bytes=4096,
            ),
        )
        self.assertEqual(captured["provider"], "cua")
        self.assertEqual(captured["pid"], 7)
        self.assertEqual(captured["window_id"], 42)
        self.assertEqual(captured["element_count"], 2)
        self.assertEqual(captured["screenshot"], "failure.png")
        self.assertEqual(captured["details"], "failure.json")
        self.assertEqual((self.artifacts / "failure.png").read_bytes(), PNG)
        details = (self.artifacts / "failure.json").read_text(encoding="utf-8")
        self.assertIn("Retry", details)
        self.assertIn("[REDACTED]", details)
        self.assertNotIn("hunter2", details)
        mcp_inits = [
            item
            for item in self.mcp_entries()
            if item.get("rpc_method") == "initialize"
        ]
        self.assertEqual(len(mcp_inits), 1)
        with self.assertRaises(ActionTimeout):
            self.invoke("cua.click", {"element_token": "tok:1"}, session)
        outcome = self.provider.close(session)
        self.assertTrue(outcome.clean, outcome.notes)
        self.assertEqual(
            self.provider.capture_failure(
                session,
                SimpleNamespace(
                    artifacts=self.artifacts,
                    redactor=Redactor(),
                    max_log_bytes=1024,
                ),
            ),
            {"provider": "cua"},
        )

    def test_capture_failure_truncates_and_falls_back_to_tree(self):
        self.set_state(
            responses={
                "get_window_state": {
                    "structured": {
                        "snapshot_id": "s00000001",
                        "element_count": 1,
                        "degraded": True,
                        "degraded_reason": "ax_window_unresolved",
                        "elements": [{"role": "button", "label": "Save"}],
                        "tree_markdown": "button Save\n" + ("x" * 2000),
                    }
                },
                "get_accessibility_tree": {
                    "structured": {"tree": {"nodes": [{"role": "button", "label": "Retry"}]}}
                },
            }
        )
        session = self.open_session(pid=7, window_id=42)
        captured = self.provider.capture_failure(
            session,
            SimpleNamespace(
                artifacts=self.artifacts,
                redactor=Redactor(),
                max_log_bytes=512,
            ),
        )
        self.assertEqual(captured["screenshot"], "failure.png")
        self.assertEqual(captured["details"], "failure.json")
        self.assertEqual(captured["degraded"], True)
        self.assertEqual(captured["degraded_reason"], "ax_window_unresolved")
        raw = (self.artifacts / "failure.json").read_text(encoding="utf-8")
        self.assertLessEqual(len(raw.encode("utf-8")), 512)
        parsed = json.loads(raw)
        self.assertTrue(parsed["truncated"])
        self.assertTrue(parsed["state"]["trimmed"])
        self.assertNotIn("elements", parsed["state"])
        self.assertNotIn("tree_markdown", parsed["state"])
        session.close()
        self.assertTrue(self.provider.close(session).clean)

        self.clear_log()
        self.set_state(
            responses={
                "get_accessibility_tree": {
                    "structured": {"tree": {"nodes": [{"role": "button", "label": "Retry"}]}}
                }
            }
        )
        fallback_artifacts = self.root / "fallback"
        session2 = self.open_session(session="fallback-session")
        captured = self.provider.capture_failure(
            session2,
            SimpleNamespace(
                artifacts=fallback_artifacts,
                redactor=Redactor(),
                max_log_bytes=4096,
            ),
        )
        self.assertEqual(captured["provider"], "cua")
        self.assertEqual(captured["details"], "failure.json")
        parsed = json.loads(
            (fallback_artifacts / "failure.json").read_text(encoding="utf-8")
        )
        self.assertEqual(parsed["accessibility_tree"]["tree"]["nodes"][0]["label"], "Retry")
        args = self.tool_calls("get_accessibility_tree")[-1]["arguments"]
        self.assertEqual(args, {})
        session2.close()
        self.assertTrue(self.provider.close(session2).clean)


class CuaFlowRunnerTests(CuaTestCase):
    def flow(self, steps: list[dict], **target_overrides) -> dict:
        target = self.target(
            pid=7,
            window_id=42,
            session="flow-sess",
            timeout_s=2.0,
        )
        target.update(target_overrides)
        return {
            "schema": "flowwright.flow/v1",
            "id": "cua.flow",
            "run": {"provider": "cua", "target": target},
            "steps": steps,
        }

    def test_flow_runner_step_screenshot_uses_provider_hook(self):
        self.set_state(
            responses={
                "start_session": {"structured": {}},
                "get_screen_size": {"structured": {"width": 1920, "height": 1080}},
                "get_desktop_state": {"structured": {}},
            }
        )
        from flowwright.runner import FlowRunner

        result = FlowRunner(
            self.registry, {"cua": self.provider}, artifacts=self.artifacts
        ).run(
            self.flow(
                [
                    {
                        "id": "measure",
                        "call": "cua.screen_size",
                        "args": {},
                        "description": "Read the desktop screen size",
                        "screenshot": {"name": "desktop", "label": "Desktop after size"},
                    },
                ]
            )
        )
        self.assertTrue(result.passed, result.error)
        shot_path = self.artifacts / "desktop.png"
        self.assertTrue(shot_path.is_file())
        self.assertEqual(shot_path.read_bytes(), PNG)
        artifacts = [event.detail for event in result.trace if event.kind == "artifact"]
        self.assertEqual(len(artifacts), 1)
        self.assertEqual(artifacts[0]["name"], "desktop")
        self.assertEqual(artifacts[0]["path"], "desktop.png")
        self.assertEqual(artifacts[0]["pointer"], "/steps/0/screenshot")
        self.assertEqual(artifacts[0]["step_id"], "measure")
        shots = [event.detail for event in result.trace if event.kind == "screenshot"]
        self.assertEqual(len(shots), 1)
        self.assertEqual(shots[0]["outcome"], "success")
        self.assertEqual(shots[0]["width"], 3)
        self.assertEqual(shots[0]["height"], 2)
        desktop_calls = self.tool_calls("get_desktop_state")
        self.assertEqual(len(desktop_calls), 1)

    def test_flow_runner_runs_cua_actions_across_targets(self):
        self.set_state(
            responses={
                "start_session": {"structured": {}},
                "get_window_state": {
                    "structured": self.state_result(
                        snapshot_id="s-flow",
                        tree_markdown="button Save\nbutton Run",
                    )
                },
                "click": {"structured": {}},
                "verify_state": {
                    "structured": {
                        "status": "satisfied",
                        "predicates": [{"index": 0, "status": "satisfied"}],
                    }
                },
            }
        )
        from flowwright.runner import FlowRunner

        result = FlowRunner(
            self.registry, {"cua": self.provider}, artifacts=self.artifacts
        ).run(
            self.flow(
                [
                    {
                        "call": "cua.state",
                        "args": {"query": "Save"},
                        "bind": "state",
                        "description": "Read the main window accessibility state",
                        "assert": {
                            "value": "${state.tree_markdown}",
                            "contains": "button Save",
                            "message": "state contains the save button",
                        },
                    },
                    {
                        "call": "cua.click",
                        "args": {"element_index": 2},
                        "description": "Click the cached snapshot index",
                    },
                    {
                        "call": "cua.click",
                        "args": {
                            "pid": 9,
                            "window_id": 5,
                            "element_token": "s5:1",
                        },
                        "description": "Target another process and window",
                    },
                    {
                        "call": "cua.wait",
                        "args": {
                            "expect": [{"window": {"exists": True}}],
                            "timeout_ms": 1000,
                        },
                        "bind": "found",
                        "description": "Wait for the window predicate",
                        "assert": {
                            "value": "${found.status}",
                            "eq": "satisfied",
                            "message": "verify_state reported satisfied",
                        },
                    },
                ]
            )
        )
        self.assertTrue(result.passed, result.error)
        state_call = self.tool_calls("get_window_state")[-1]["arguments"]
        self.assertEqual(state_call["session"], "flow-sess")
        click_calls = self.tool_calls("click")
        self.assertEqual(len(click_calls), 2)
        self.assertEqual(click_calls[0]["arguments"]["snapshot_id"], "s-flow")
        self.assertEqual(
            click_calls[0]["arguments"]["window_id"], 42
        )
        self.assertEqual(click_calls[1]["arguments"]["pid"], 9)
        self.assertEqual(click_calls[1]["arguments"]["window_id"], 5)
        verify = self.tool_calls("verify_state")[-1]["arguments"]
        self.assertEqual(verify["expect"], [{"window": {"exists": True}}])
        self.assertEqual(verify["session"], "flow-sess")

    def test_flow_runner_captures_failure_evidence(self):
        self.set_state(
            responses={
                "get_window_state": {
                    "structured": self.state_result(
                        snapshot_id="s-fail",
                        degraded=True,
                        degraded_reason="ax_window_unresolved",
                    )
                },
                "verify_state": {
                    "structured": {
                        "status": "unsatisfied",
                        "predicates": [
                            {
                                "index": 0,
                                "status": "unknown",
                                "unknown_reason": "ax_absent",
                            }
                        ],
                    }
                },
            }
        )
        from flowwright.runner import FlowRunner

        result = FlowRunner(
            self.registry, {"cua": self.provider}, artifacts=self.artifacts
        ).run(
            self.flow(
                [
                    {
                        "call": "cua.wait",
                        "args": {
                            "expect": [{"window": {"exists": True}}],
                            "timeout_ms": 500,
                        },
                        "description": "Wait for a predicate that stays unknown",
                    }
                ]
            )
        )
        self.assertFalse(result.passed)
        self.assertEqual(result.error_category, "assertion")
        self.assertIsNotNone(result.failure_capture)
        self.assertEqual(result.failure_capture["provider"], "cua")
        self.assertEqual(result.failure_capture["screenshot"], "failure.png")
        self.assertEqual(result.failure_capture["details"], "failure.json")
        self.assertTrue((self.artifacts / "failure.png").is_file())
        self.assertTrue((self.artifacts / "failure.json").is_file())

    def test_flow_runner_timeout_aborts_and_captures_state(self):
        self.set_state(
            responses={
                "click": {"sleep": 30, "spawn_child": True, "structured": {}},
                "get_window_state": {
                    "structured": self.state_result(snapshot_id="s-timeout")
                },
            }
        )
        from flowwright.runner import FlowRunner

        flow = self.flow(
            [
                {
                    "call": "cua.click",
                    "args": {"element_token": "tok:1"},
                    "description": "Click a button whose driver call hangs",
                }
            ]
        )
        flow["run"]["timeout_s"] = 0.4
        started = time.monotonic()
        result = FlowRunner(
            self.registry, {"cua": self.provider}, artifacts=self.artifacts
        ).run(flow)
        self.assertLess(time.monotonic() - started, 5.0)
        self.assertFalse(result.passed)
        self.assertEqual(result.error_category, "timeout")
        self.assertIsNotNone(result.failure_capture)
        self.assertEqual(result.failure_capture["provider"], "cua")
        self.assertEqual(result.failure_capture["screenshot"], "failure.png")
        self.assertEqual(result.failure_capture["details"], "failure.json")
        self.assertTrue((self.artifacts / "failure.png").is_file())
        self.assertTrue((self.artifacts / "failure.json").is_file())


@unittest.skipUnless(
    os.environ.get("FLOWWRIGHT_CUA_LIVE") == "1",
    "set FLOWWRIGHT_CUA_LIVE=1 to exercise a live cua-driver",
)
class CuaLiveTests(unittest.TestCase):
    def test_live_read_only_session_with_private_daemon(self):
        provider = CuaProvider()
        run = {
            "provider": "cua",
            "target": {"timeout_s": 30.0, "startup_timeout_s": 20.0},
        }
        provider.setup(run)
        session = provider.open(run)
        try:
            registry = create_registry()
            with tempfile.TemporaryDirectory() as temporary:
                ctx = context(Path(temporary), session=session)
                permissions = registry.invoke(
                    ctx, "cua.check_permissions", {"prompt": False}
                )
                self.assertIsInstance(permissions, dict)
                apps = registry.invoke(ctx, "cua.list_apps", {})
                self.assertIsInstance(apps.get("apps"), list)
                windows = registry.invoke(ctx, "cua.list_windows", {})
                self.assertIsInstance(windows.get("windows"), list)
                size = registry.invoke(ctx, "cua.screen_size", {})
                self.assertIsInstance(size, dict)
        finally:
            outcome = provider.close(session)
        self.assertTrue(outcome.clean, outcome.notes)


if __name__ == "__main__":
    unittest.main()
