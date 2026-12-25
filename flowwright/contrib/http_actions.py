from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from flowwright.actions import ActionContext, ActionRegistry
from flowwright.errors import ActionError, AssertionFailure

from ._common import RESULT_OBJECT

_ARGS = {
    "type": "object",
    "additionalProperties": False,
    "required": ["url"],
    "properties": {
        "url": {"type": "string", "minLength": 1},
        "method": {"type": "string", "minLength": 1},
        "headers": {"type": "object", "additionalProperties": {"type": "string"}},
        "body": {"type": "string"},
        "json": {},
        "timeout_s": {"type": "number", "exclusiveMinimum": 0},
    },
}


def _perform(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    context.check_active()
    if "body" in args and "json" in args:
        raise ActionError("environment", "http Action accepts body or json, not both")
    headers = {str(key): str(value) for key, value in (args.get("headers") or {}).items()}
    data: bytes | None = None
    if "body" in args:
        data = str(args["body"]).encode("utf-8")
    elif "json" in args:
        data = json.dumps(args["json"], ensure_ascii=False).encode("utf-8")
        if not any(key.lower() == "content-type" for key in headers):
            headers["Content-Type"] = "application/json"
    timeout = float(args.get("timeout_s", 30.0))
    remaining = context.remaining_s
    if remaining is not None:
        timeout = min(timeout, max(0.001, remaining))
    request = urllib.request.Request(
        str(args["url"]),
        data=data,
        headers=headers,
        method=str(args.get("method", "GET")).upper(),
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(response.status)
            response_headers = {
                str(key).lower(): str(value) for key, value in response.headers.items()
            }
            raw = response.read()
    except urllib.error.HTTPError as error:
        try:
            raw = error.read()
        finally:
            error.close()
        status = int(error.code)
        response_headers = {
            str(key).lower(): str(value) for key, value in error.headers.items()
        }
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise ActionError("environment", f"http {args.get('method', 'GET')} {args['url']}: {error}") from error
    context.check_active()
    body = raw.decode("utf-8", errors="replace")
    parsed: Any = None
    if body:
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = None
    return {"status": status, "headers": response_headers, "body": body, "json": parsed}


def request(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    return _perform(context, args)


def assert_status(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    result = _perform(context, args)
    expected = args["status"]
    allowed = expected if isinstance(expected, list) else [expected]
    if result["status"] not in allowed:
        snippet = result["body"][:300].replace("\n", " ")
        raise AssertionFailure(
            f"http {args.get('method', 'GET')} {args['url']} returned {result['status']}, "
            f"expected {allowed}; body: {snippet}"
        )
    return {**result, "expected": allowed}


def register(registry: ActionRegistry) -> None:
    registry.register(
        "http.request",
        request,
        description='Send an HTTP request and return status, headers and body.',
        args_schema=_ARGS,
        result_schema=RESULT_OBJECT,
        effects=("read", "external"),
    )
    status_args = {
        **_ARGS,
        "required": ["url", "status"],
        "properties": {
            **_ARGS["properties"],
            "status": {
                "oneOf": [
                    {"type": "integer"},
                    {"type": "array", "minItems": 1, "items": {"type": "integer"}},
                ]
            },
        },
    }
    registry.register(
        "http.assert_status",
        assert_status,
        description='Send an HTTP request and assert its status code is in the expected set.',
        args_schema=status_args,
        result_schema=RESULT_OBJECT,
        effects=("read", "external"),
    )
