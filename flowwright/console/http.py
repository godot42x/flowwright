"""HTTP server bootstrap for the local console."""

from __future__ import annotations

import ipaddress
import webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from ..workspace import Workspace, load_workspace
from .common import _MAX_BODY_BYTES, ConsoleError, Response, _error_response
from .router import respond_get, respond_post
from .state import ConsoleState


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "FlowwrightConsole/1.2"

    def _send(self, response: Response) -> None:
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if response.body:
            self.wfile.write(response.body)

    def _handle(self, action) -> None:
        try:
            response = action()
        except ConsoleError as error:
            response = _error_response(error)
        except Exception as error:  # a console bug must answer, not kill the connection
            print(f"flowwright console: {type(error).__name__}: {error}", flush=True)
            response = _error_response(ConsoleError(500, "internal console error"))
        self._send(response)

    def _loopback_client(self) -> bool:
        try:
            address = ipaddress.ip_address(str(self.client_address[0]).split("%", 1)[0])
            mapped = getattr(address, "ipv4_mapped", None)
            if mapped is not None:
                address = mapped
            return address.is_loopback
        except ValueError:
            return False

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        self._handle(
            lambda: respond_get(self.server.state, parsed.path, parsed.query)  # type: ignore[attr-defined]
        )

    def do_POST(self) -> None:
        parsed = urlsplit(self.path)

        def process() -> Response:
            if not self._loopback_client():
                raise ConsoleError(403, "console writes are loopback-only")
            raw_length = self.headers.get("Content-Length")
            try:
                length = int(raw_length) if raw_length is not None else 0
            except ValueError as error:
                raise ConsoleError(400, "invalid Content-Length") from error
            if length < 0:
                raise ConsoleError(400, "invalid Content-Length")
            if length > _MAX_BODY_BYTES:
                raise ConsoleError(413, "request body is too large")
            body = self.rfile.read(length) if length else b""
            return respond_post(  # type: ignore[attr-defined]
                self.server.state, parsed.path, body, self.headers.get("Content-Type", "")
            )

        self._handle(process)

    def log_message(self, _format: str, *args: Any) -> None:
        pass


class ConsoleHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], state: ConsoleState) -> None:
        super().__init__(address, ConsoleHandler)
        self.state = state

    def server_close(self) -> None:
        state = getattr(self, "state", None)
        if state is not None:
            state.close()
        super().server_close()




def create_server(
    workspace: Workspace | Path, host: str = "127.0.0.1", port: int = 0
) -> ConsoleHTTPServer:
    if not isinstance(workspace, Workspace):
        workspace = load_workspace(Path(workspace))
    return ConsoleHTTPServer((host, port), ConsoleState(workspace))


def serve(workspace: Path, host: str = "127.0.0.1", port: int = 0, open_browser: bool = False) -> int:
    server = create_server(workspace, host, port)
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown}:{server.server_address[1]}/"
    print(f"flowwright console: {url}")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
