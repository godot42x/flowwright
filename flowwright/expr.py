"""The small expression surface Flowwright owns.

Step 1 does not evaluate CEL. It finds ``${...}`` interpolations, checks that the
brackets and quotes close, and extracts the root identifiers a lint pass can resolve
against the current binding scope. Full CEL typing arrives with the executor.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Any, Iterator

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
KEYWORDS = frozenset({"true", "false", "null", "in", "and", "or", "not"})


class ExpressionSyntaxError(ValueError):
    """The interpolation or its expression cannot be tokenized."""


@dataclasses.dataclass(frozen=True)
class Interpolation:
    raw: str
    body: str
    start: int
    end: int


def interpolations(text: str) -> list[Interpolation]:
    """Every ``${...}`` in *text*, with balanced braces and quoted strings respected."""
    found: list[Interpolation] = []
    cursor = 0
    while True:
        start = text.find("${", cursor)
        if start < 0:
            return found
        body_start = start + 2
        index = body_start
        depth = 1
        quote: str | None = None
        escaped = False
        while index < len(text):
            char = text[index]
            if quote is not None:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
            elif char in ("'", '"'):
                quote = char
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        if index >= len(text) or depth != 0:
            raise ExpressionSyntaxError(f"unterminated interpolation at offset {start}")
        found.append(Interpolation(raw=text[start:index + 1], body=text[body_start:index], start=start, end=index + 1))
        cursor = index + 1


def expression_body(text: str) -> str | None:
    """Return the body when *text* is exactly one interpolation, otherwise None."""
    stripped = text.strip()
    parts = interpolations(stripped)
    if len(parts) != 1:
        return None
    part = parts[0]
    if part.start != 0 or part.end != len(stripped):
        return None
    return part.body


def identifiers(body: str) -> set[str]:
    """Root identifiers in one CEL-subset expression.

    Property names after ``.`` and function names before ``(`` are not roots: in
    ``ui.entries`` the only root is ``ui``; in ``size(items)`` the only root is
    ``items``.
    """
    roots: set[str] = set()
    index = 0
    previous = "other"
    parens = 0
    brackets = 0
    while index < len(body):
        char = body[index]
        if char.isspace():
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            index += 1
            escaped = False
            while index < len(body):
                current = body[index]
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == quote:
                    break
                index += 1
            if index >= len(body):
                raise ExpressionSyntaxError("unterminated string literal")
            index += 1
            previous = "literal"
            continue
        number = NUMBER.match(body, index)
        if number:
            index = number.end()
            previous = "literal"
            continue
        name = IDENTIFIER.match(body, index)
        if name:
            word = name.group(0)
            index = name.end()
            lookahead = index
            while lookahead < len(body) and body[lookahead].isspace():
                lookahead += 1
            is_call = lookahead < len(body) and body[lookahead] == "("
            if previous != "dot" and not is_call and word not in KEYWORDS:
                roots.add(word)
            previous = "identifier"
            continue
        if char == ".":
            previous = "dot"
            index += 1
            continue
        if char == "(":
            parens += 1
        elif char == ")":
            parens -= 1
            if parens < 0:
                raise ExpressionSyntaxError("unbalanced ')'")
        elif char == "[":
            brackets += 1
        elif char == "]":
            brackets -= 1
            if brackets < 0:
                raise ExpressionSyntaxError("unbalanced ']'")
        previous = "other"
        index += 1
    if parens:
        raise ExpressionSyntaxError("unbalanced '('")
    if brackets:
        raise ExpressionSyntaxError("unbalanced '['")
    return roots


def walk_strings(value: Any, pointer: str = "") -> Iterator[tuple[str, str]]:
    """Yield ``(json-pointer, string)`` for every string inside an argument value."""
    if isinstance(value, str):
        yield pointer, value
    elif isinstance(value, dict):
        for key, item in value.items():
            escaped = str(key).replace("~", "~0").replace("/", "~1")
            yield from walk_strings(item, f"{pointer}/{escaped}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from walk_strings(item, f"{pointer}/{index}")
