"""Headless/headed Chrome transport shared by web providers and Actions.

The browser is driven over the Chrome DevTools protocol with the standard library only.
Screenshots are decoded by the core PNG reader in `flowwright.image`.
"""

from __future__ import annotations

import base64
import itertools
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from . import image as image_diff
from .process_control import new_process_group_kwargs, terminate_process_tree

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
FATAL_TEXT = re.compile(
    r"\[abort\]|The engine failed to start"
    r"|The engine stopped while this interactive page"
    r"|The browser lost the WebGL context"
)
CONSOLE_ERROR_TEXT = re.compile(
    r"startup failed|Failed to load module|\[abort\]|engine exited with code [1-9]|The engine"
)
JAVASCRIPT_TIMEOUT_S = 20.0


class WebDriverError(RuntimeError):
    pass


def find_chrome(explicit: str | os.PathLike[str] | None = None) -> Path:
    if explicit:
        candidate = Path(explicit)
        if candidate.is_file():
            return candidate
        raise WebDriverError(f"chrome binary does not exist: {explicit}")
    from_env = os.environ.get("FLOWWRIGHT_CHROME")
    if from_env:
        candidate = Path(from_env)
        if candidate.is_file():
            return candidate
        raise WebDriverError(f"FLOWWRIGHT_CHROME does not exist: {from_env}")
    candidates = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
    ]
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        root = os.environ.get(variable)
        if root:
            candidates.extend([
                Path(root) / "Google/Chrome/Application/chrome.exe",
                Path(root) / "Chromium/Application/chrome.exe",
            ])
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise WebDriverError("no Chrome/Chromium found; pass a chrome path or set FLOWWRIGHT_CHROME")


class CdpConnection:
    """Minimal RFC 6455 client for Chrome's DevTools WebSocket endpoint."""

    def __init__(self, url: str, timeout_s: float = 15.0) -> None:
        parsed = urlsplit(url)
        if parsed.scheme != "ws" or not parsed.hostname or parsed.port is None:
            raise WebDriverError(f"invalid DevTools websocket URL: {url!r}")
        try:
            self._sock = socket.create_connection((parsed.hostname, parsed.port), timeout=timeout_s)
        except OSError as error:
            raise WebDriverError(f"cannot connect to Chrome DevTools at {url}: {error}") from error
        self._sock.settimeout(timeout_s)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {parsed.hostname}:{parsed.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        try:
            self._sock.sendall(request.encode("ascii"))
            head = bytearray()
            while b"\r\n\r\n" not in head:
                chunk = self._sock.recv(4096)
                if not chunk:
                    raise WebDriverError("Chrome closed the connection during the DevTools handshake")
                head.extend(chunk)
                if len(head) > 65536:
                    raise WebDriverError("Chrome sent an oversized DevTools handshake")
        except OSError as error:
            raise WebDriverError(f"Chrome DevTools handshake failed: {error}") from error
        raw_head, _, rest = bytes(head).partition(b"\r\n\r\n")
        status_line = raw_head.split(b"\r\n", 1)[0]
        if b" 101 " not in status_line:
            raise WebDriverError(f"Chrome refused the DevTools websocket upgrade: {status_line!r}")
        self._socket_buffer = bytearray(rest)
        self._sock.settimeout(None)
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, dict[str, Any]] = {}
        self._next_id = itertools.count(1)
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, name="flowwright-cdp", daemon=True)
        self._reader.start()

    @classmethod
    def connect(cls, url: str, timeout_s: float = 15.0) -> "CdpConnection":
        return cls(url, timeout_s)

    def on_event(self, listener: Callable[[dict[str, Any]], None]) -> None:
        self._listeners.append(listener)

    def send(self, method: str, params: dict[str, Any] | None = None,
             session_id: str | None = None, timeout_s: float = 30.0) -> Any:
        if self._closed:
            raise WebDriverError(f"CDP {method}: connection is closed")
        request_id = next(self._next_id)
        event = threading.Event()
        slot: dict[str, Any] = {"event": event, "result": None, "error": None}
        with self._pending_lock:
            self._pending[request_id] = slot
        message: dict[str, Any] = {"id": request_id, "method": method, "params": params or {}}
        if session_id:
            message["sessionId"] = session_id
        try:
            self._send_text(json.dumps(message))
        except Exception:
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise
        if not event.wait(timeout_s):
            with self._pending_lock:
                self._pending.pop(request_id, None)
            raise WebDriverError(f"CDP {method}: no answer within {timeout_s:g}s")
        if slot["error"] is not None:
            raise WebDriverError(f"CDP {method}: {slot['error']}")
        return slot["result"]

    def close(self) -> None:
        if self._closed:
            return
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass
        self._fail_pending("CDP connection closed")
        self._reader.join(timeout=1.0)

    def _fail_pending(self, message: str) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for slot in pending:
            slot["error"] = message
            slot["event"].set()

    def _recv_exact(self, count: int) -> bytes:
        while len(self._socket_buffer) < count:
            if self._closed:
                raise WebDriverError("CDP connection closed")
            try:
                chunk = self._sock.recv(max(4096, count - len(self._socket_buffer)))
            except OSError as error:
                raise WebDriverError(f"CDP socket read failed: {error}") from error
            if not chunk:
                raise WebDriverError("CDP connection closed by Chrome")
            self._socket_buffer.extend(chunk)
        result = bytes(self._socket_buffer[:count])
        del self._socket_buffer[:count]
        return result

    def _read_frame(self) -> tuple[bool, int, bytes]:
        first, second = self._recv_exact(2)
        fin = bool(first & 0x80)
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        if length == 126:
            length = int.from_bytes(self._recv_exact(2), "big")
        elif length == 127:
            length = int.from_bytes(self._recv_exact(8), "big")
        mask = self._recv_exact(4) if masked else b""
        payload = bytearray(self._recv_exact(length))
        if masked:
            for index in range(length):
                payload[index] ^= mask[index % 4]
        return fin, opcode, bytes(payload)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._closed:
            raise WebDriverError("CDP connection is closed")
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(length.to_bytes(2, "big"))
        else:
            header.append(0x80 | 127)
            header.extend(length.to_bytes(8, "big"))
        header.extend(mask)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        with self._write_lock:
            self._sock.sendall(bytes(header) + masked)

    def _send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def _read_loop(self) -> None:
        fragments: list[bytes] = []
        try:
            while not self._closed:
                fin, opcode, payload = self._read_frame()
                if opcode == 0x8:
                    break
                if opcode == 0x9:
                    self._send_frame(0xA, payload)
                    continue
                if opcode == 0xA:
                    continue
                if opcode in (0x1, 0x2):
                    fragments = [payload]
                    if not fin:
                        continue
                elif opcode == 0x0:
                    fragments.append(payload)
                    if not fin:
                        continue
                else:
                    continue
                data = b"".join(fragments)
                fragments = []
                if opcode == 0x2:
                    continue
                self._deliver(json.loads(data.decode("utf-8", errors="replace")))
        except (OSError, WebDriverError, ValueError):
            pass
        finally:
            self._closed = True
            self._fail_pending("CDP connection closed by Chrome")

    def _deliver(self, message: dict[str, Any]) -> None:
        request_id = message.get("id")
        if request_id is not None:
            with self._pending_lock:
                slot = self._pending.pop(request_id, None)
            if slot is None:
                return
            error = message.get("error")
            if isinstance(error, dict):
                slot["error"] = f"{error.get('message', 'error')} ({error.get('code', '?')})"
            else:
                slot["result"] = message.get("result")
            slot["event"].set()
            return
        for listener in list(self._listeners):
            try:
                listener(message)
            except Exception:
                pass


def _describe_argument(argument: Any) -> str:
    if not isinstance(argument, dict):
        return str(argument)
    if "value" in argument:
        return str(argument["value"])
    if argument.get("description") is not None:
        return str(argument["description"])
    preview = argument.get("preview")
    if isinstance(preview, dict) and preview.get("description"):
        return str(preview["description"])
    return json.dumps(argument, ensure_ascii=False)


class ChromeBrowser:
    """One headless (or headed) Chrome process attached to a single page target."""

    def __init__(self, process: subprocess.Popen[Any], profile_dir: Path,
                 cdp: CdpConnection, session_id: str, log_path: Path) -> None:
        self.process = process
        self.profile_dir = profile_dir
        self.cdp = cdp
        self.session_id = session_id
        self.log_path = log_path
        self.started_at = time.monotonic()
        self.console: list[dict[str, Any]] = []
        self.page_error: str | None = None
        self.fatal: str | None = None
        self.clean_close = True
        self._console_lock = threading.Lock()
        self.cdp.on_event(self._on_event)

    @classmethod
    def launch(cls, chrome: Path, *, width: int, height: int, headed: bool,
               log_path: Path, startup_timeout_s: float = 20.0) -> "ChromeBrowser":
        profile_dir = Path(tempfile.mkdtemp(prefix="flowwright-chrome-"))
        args = [
            str(chrome),
            *([] if headed else ["--headless=new"]),
            "--remote-debugging-port=0",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-sync",
            "--mute-audio",
            "--hide-scrollbars",
            "--disable-dev-shm-usage",
            "--enable-unsafe-swiftshader",
            f"--window-size={width},{height}",
            "about:blank",
        ]
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_stream = log_path.open("w", encoding="utf-8")
        spawn_options = new_process_group_kwargs()
        try:
            process = subprocess.Popen(
                args, env=dict(os.environ),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log_stream,
                **spawn_options,
            )
        except OSError as error:
            log_stream.close()
            shutil.rmtree(profile_dir, ignore_errors=True)
            raise WebDriverError(f"cannot start Chrome ({chrome}): {error}") from error
        finally:
            log_stream.close()

        deadline = time.monotonic() + startup_timeout_s
        devtools_file = profile_dir / "DevToolsActivePort"
        port = path = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                tail = _tail_file(log_path)
                shutil.rmtree(profile_dir, ignore_errors=True)
                raise WebDriverError(f"Chrome exited {process.returncode} before DevTools was ready\n{tail}")
            try:
                lines = devtools_file.read_text(encoding="utf-8").splitlines()
                if len(lines) >= 2 and lines[0].strip().isdigit() and lines[1].strip():
                    port, path = int(lines[0].strip()), lines[1].strip()
                    break
            except OSError:
                pass
            time.sleep(0.05)
        if port is None or path is None:
            terminate_process_tree(process)
            tail = _tail_file(log_path)
            shutil.rmtree(profile_dir, ignore_errors=True)
            raise WebDriverError(f"Chrome did not publish DevToolsActivePort within {startup_timeout_s:g}s\n{tail}")

        ws_url = f"ws://127.0.0.1:{port}{path}"
        last_error: Exception | None = None
        cdp: CdpConnection | None = None
        for attempt in range(10):
            try:
                cdp = CdpConnection.connect(ws_url, timeout_s=15.0)
                created = cdp.send("Target.createTarget", {"url": "about:blank"})
                attached = cdp.send("Target.attachToTarget", {"targetId": created["targetId"], "flatten": True})
                session_id = attached["sessionId"]
                browser = cls(process, profile_dir, cdp, session_id, log_path)
                cdp.send("Runtime.enable", {}, session_id)
                cdp.send("Log.enable", {}, session_id)
                cdp.send("Page.enable", {}, session_id)
                cdp.send("Emulation.setDeviceMetricsOverride", {
                    "width": width, "height": height, "deviceScaleFactor": 1, "mobile": False,
                }, session_id)
                return browser
            except (OSError, WebDriverError, KeyError) as error:
                last_error = error
                if cdp is not None:
                    cdp.close()
                if attempt < 9:
                    time.sleep(0.4)
        terminate_process_tree(process)
        tail = _tail_file(log_path)
        shutil.rmtree(profile_dir, ignore_errors=True)
        raise WebDriverError(f"Chrome DevTools connection failed: {last_error}\n{tail}")

    def navigate(self, url: str) -> None:
        try:
            self.cdp.send("Page.navigate", {"url": url}, self.session_id)
        except WebDriverError as error:
            raise WebDriverError(f"cannot open {url}: {error}") from error

    def _on_event(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        params = message.get("params") or {}
        if method == "Runtime.consoleAPICalled":
            text = " ".join(_describe_argument(arg) for arg in params.get("args", []))
            kind = str(params.get("type") or "log")
            self._record("page", kind, text)
            if kind == "error" and CONSOLE_ERROR_TEXT.search(text):
                self.page_error = self.page_error or text
        elif method == "Log.entryAdded":
            entry = params.get("entry") or {}
            source = str(entry.get("source") or "browser")
            self._record("cdp", str(entry.get("level") or "info"),
                         f"{source}: {entry.get('text', '')}")
        elif method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            exception = details.get("exception") or {}
            text = str(exception.get("description") or details.get("text") or "exception")
            self._record("cdp", "exception", text)
            self.page_error = self.page_error or text
        elif method == "Inspector.targetCrashed":
            self._record("cdp", "exception", "page target crashed")
            self.page_error = self.page_error or "page target crashed"

    def _record(self, source: str, kind: str, text: str) -> None:
        clean = ANSI_ESCAPE.sub("", str(text))
        entry = {
            "t": int((time.monotonic() - self.started_at) * 1000),
            "source": source,
            "type": kind,
            "text": clean,
        }
        with self._console_lock:
            self.console.append(entry)
        if kind == "exception":
            self.page_error = self.page_error or clean
        fatal = FATAL_TEXT.search(clean)
        if fatal:
            self.fatal = self.fatal or clean

    def console_entries(self) -> list[dict[str, Any]]:
        with self._console_lock:
            return [dict(entry) for entry in self.console]

    def evaluate(self, expression: str, timeout_s: float = JAVASCRIPT_TIMEOUT_S) -> Any:
        try:
            result = self.cdp.send("Runtime.evaluate", {
                "expression": expression, "returnByValue": True, "awaitPromise": True,
            }, self.session_id, timeout_s)
        except WebDriverError as error:
            raise WebDriverError(f"page evaluation failed: {error}") from error
        if result.get("exceptionDetails"):
            details = result["exceptionDetails"]
            text = details.get("text") or "evaluation exception"
            raise WebDriverError(f"page evaluation failed: {text}")
        return result.get("result", {}).get("value")

    def page_info(self) -> dict[str, Any]:
        value = self.evaluate("""(() => {
            const canvas = document.getElementById('canvas');
            const rect = canvas ? canvas.getBoundingClientRect() : null;
            const status = document.getElementById('status');
            return {
                x: rect ? rect.x : 0,
                y: rect ? rect.y : 0,
                w: rect ? rect.width : 0,
                h: rect ? rect.height : 0,
                vw: window.innerWidth,
                vh: window.innerHeight,
                dpr: window.devicePixelRatio,
                title: document.title,
                statusHidden: status ? status.hidden : null,
                statusText: status ? status.innerText : null,
                exited: window.__yaExited === true,
                exitCode: window.__yaExitCode ?? null,
            };
        })()""")
        if not isinstance(value, dict):
            raise WebDriverError(f"page info returned {type(value).__name__}, not an object")
        return value

    def capture_png(self, timeout_s: float = 20.0) -> bytes:
        try:
            reply = self.cdp.send(
                "Page.captureScreenshot",
                {"format": "png", "captureBeyondViewport": False},
                self.session_id,
                timeout_s,
            )
        except WebDriverError as error:
            raise WebDriverError(f"page screenshot failed: {error}") from error
        try:
            return base64.b64decode(reply["data"])
        except (KeyError, TypeError, ValueError) as error:
            raise WebDriverError(f"page screenshot returned no PNG data: {error}") from error

    def click_canvas(self, relative_x: float, relative_y: float) -> dict[str, Any]:
        info = self.page_info()
        if info["w"] <= 0 or info["h"] <= 0:
            raise WebDriverError(f"canvas has no clickable rect: {info}")
        x = info["x"] + info["w"] * relative_x
        y = info["y"] + info["h"] * relative_y
        base = {"x": x, "y": y, "button": "left"}
        self.cdp.send("Input.dispatchMouseEvent", {
            "type": "mouseMoved", "x": x, "y": y, "button": "none", "buttons": 0,
        }, self.session_id)
        self.cdp.send("Input.dispatchMouseEvent", {
            "type": "mousePressed", "x": x, "y": y, **base, "buttons": 1, "clickCount": 1,
        }, self.session_id)
        self.cdp.send("Input.dispatchMouseEvent", {
            "type": "mouseReleased", "x": x, "y": y, **base, "buttons": 0, "clickCount": 1,
        }, self.session_id)
        return {"x": round(x, 3), "y": round(y, 3), "canvas": info}

    def press_key(self, key: str) -> dict[str, Any]:
        spec = _key_spec(key)
        down = {"key": spec["key"], "code": spec["code"],
                "windowsVirtualKeyCode": spec["vk"], "nativeVirtualKeyCode": spec["vk"]}
        if spec.get("text") is not None:
            down["text"] = spec["text"]
        self.cdp.send("Input.dispatchKeyEvent", {"type": "keyDown", **down}, self.session_id)
        up = {name: down[name] for name in ("key", "code", "windowsVirtualKeyCode",
                                            "nativeVirtualKeyCode")}
        self.cdp.send("Input.dispatchKeyEvent", {"type": "keyUp", **up}, self.session_id)
        return {"key": key, "code": spec["code"], "virtualKey": spec["vk"]}

    def close(self) -> list[str]:
        notes: list[str] = []
        was_running = self.process.poll() is None
        asked_close = False
        if was_running:
            try:
                self.cdp.send("Browser.close", timeout_s=3.0)
                asked_close = True
                notes.append("asked Chrome to close")
            except (WebDriverError, OSError) as error:
                notes.append(f"Chrome close request failed: {error}")
        else:
            notes.append(f"Chrome had already exited {self.process.poll()}")
        self.cdp.close()
        if self.process.poll() is None:
            try:
                self.process.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                notes.append("Chrome did not exit after Browser.close; terminating")
                terminate_process_tree(self.process)
        code = self.process.poll()
        self.clean_close = asked_close and code == 0
        notes.append(f"Chrome exited {code}")
        shutil.rmtree(self.profile_dir, ignore_errors=True)
        return notes


def _key_spec(key: str) -> dict[str, Any]:
    special = {
        "space": {"key": " ", "code": "Space", "vk": 32, "text": " "},
        "enter": {"key": "Enter", "code": "Enter", "vk": 13, "text": "\r"},
        "escape": {"key": "Escape", "code": "Escape", "vk": 27},
        "tab": {"key": "Tab", "code": "Tab", "vk": 9},
        "backspace": {"key": "Backspace", "code": "Backspace", "vk": 8},
        "arrowup": {"key": "ArrowUp", "code": "ArrowUp", "vk": 38},
        "arrowdown": {"key": "ArrowDown", "code": "ArrowDown", "vk": 40},
        "arrowleft": {"key": "ArrowLeft", "code": "ArrowLeft", "vk": 37},
        "arrowright": {"key": "ArrowRight", "code": "ArrowRight", "vk": 39},
    }
    normalized = key.lower()
    if normalized in special:
        return special[normalized]
    if len(key) == 1:
        upper = key.upper()
        if "A" <= upper <= "Z":
            return {"key": key, "code": f"Key{upper}", "vk": ord(upper), "text": key}
        if "0" <= key <= "9":
            return {"key": key, "code": f"Digit{key}", "vk": ord(key), "text": key}
    raise WebDriverError(f"unsupported key name: {key!r}")


def _tail_file(path: Path, lines: int = 40) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def screenshot_metrics(png: bytes, info: dict[str, Any]) -> tuple[image_diff.Image, dict[str, Any]]:
    image = image_diff.read_png_bytes(png, "browser screenshot")
    if image.channels < 3:
        raise WebDriverError(f"screenshot is not RGB/RGBA (channels={image.channels})")
    viewport_w = float(info.get("vw") or 0)
    viewport_h = float(info.get("vh") or 0)
    scale_x = image.width / viewport_w if viewport_w > 0 else 1.0
    scale_y = image.height / viewport_h if viewport_h > 0 else 1.0
    x0 = max(0, int(info.get("x", 0) * scale_x))
    y0 = max(0, int(info.get("y", 0) * scale_y))
    x1 = min(image.width, int(-(-((info.get("x", 0) + info.get("w", 0)) * scale_x) // 1)))
    y1 = min(image.height, int(-(-((info.get("y", 0) + info.get("h", 0)) * scale_y) // 1)))
    channels = image.channels
    pixels = image.pixels
    samples = body = green = yellow = 0
    for y in range(y0, y1, 2):
        row = y * image.width
        for x in range(x0, x1, 2):
            index = (row + x) * channels
            r, g, b = pixels[index], pixels[index + 1], pixels[index + 2]
            samples += 1
            if abs(r - 16) <= 4 and abs(g - 16) <= 4 and abs(b - 20) <= 4:
                body += 1
            if g > r + 15 and g > b + 15 and g > 80:
                green += 1
            if r >= 150 and g >= 120 and b <= 150 and r - b >= 30:
                yellow += 1
    if samples == 0:
        raise WebDriverError(f"canvas rect does not intersect the screenshot: {info}")
    return image, {
        "samples": samples,
        "bodyRatio": body / samples,
        "greenRatio": green / samples,
        "yellowRatio": yellow / samples,
    }


def image_diff_ratio(left: image_diff.Image, right: image_diff.Image,
                     threshold: int = 8) -> float:
    if (left.width, left.height) != (right.width, right.height):
        return 1.0
    channels = left.channels
    left_pixels = left.pixels
    right_pixels = right.pixels
    changed = samples = 0
    for y in range(0, left.height, 2):
        row = y * left.width
        for x in range(0, left.width, 2):
            index = (row + x) * channels
            samples += 1
            if (abs(left_pixels[index] - right_pixels[index]) > threshold
                    or abs(left_pixels[index + 1] - right_pixels[index + 1]) > threshold
                    or abs(left_pixels[index + 2] - right_pixels[index + 2]) > threshold):
                changed += 1
    return changed / samples if samples else 0.0
