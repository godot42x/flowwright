"""Evaluate the CEL subset Flowwright uses in `${...}` interpolations.

This is intentionally small: comparisons, boolean operators, membership, arithmetic,
member/index access and a few total functions (`size`, `contains`, string basics). It is
not a general CEL implementation and it never calls `eval`.
"""

from __future__ import annotations

import dataclasses
import json
import re
from typing import Any

from . import expr
from .errors import EvaluationError

NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
PUNCTUATION = frozenset("()[]{}.,")
SINGLE_OPERATORS = frozenset("<>!+-*/%")
DOUBLE_OPERATORS = ("==", "!=", "<=", ">=", "&&", "||")


@dataclasses.dataclass(frozen=True)
class _Token:
    kind: str
    value: Any
    position: int


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            start = index
            index += 1
            value: list[str] = []
            while index < len(text):
                current = text[index]
                if current == "\\":
                    index += 1
                    if index >= len(text):
                        raise EvaluationError(f"unterminated string at {start}")
                    escaped = text[index]
                    value.append({"n": "\n", "t": "\t", "r": "\r"}.get(escaped, escaped))
                    index += 1
                elif current == quote:
                    index += 1
                    break
                else:
                    value.append(current)
                    index += 1
            else:
                raise EvaluationError(f"unterminated string at {start}")
            tokens.append(_Token("string", "".join(value), start))
            continue
        number = NUMBER.match(text, index)
        if number:
            raw = number.group(0)
            value: Any = float(raw) if any(mark in raw for mark in ".eE") else int(raw)
            tokens.append(_Token("number", value, index))
            index = number.end()
            continue
        if char.isalpha() or char == "_":
            start = index
            index += 1
            while index < len(text) and (text[index].isalnum() or text[index] == "_"):
                index += 1
            word = text[start:index]
            if word in ("true", "false", "null"):
                tokens.append(_Token(word, word, start))
            elif word in ("in", "and", "or", "not"):
                tokens.append(_Token(word, word, start))
            else:
                tokens.append(_Token("ident", word, start))
            continue
        pair = text[index:index + 2]
        if pair in DOUBLE_OPERATORS:
            tokens.append(_Token("op", pair, index))
            index += 2
            continue
        if char in SINGLE_OPERATORS:
            tokens.append(_Token("op", char, index))
            index += 1
            continue
        if char in PUNCTUATION:
            tokens.append(_Token("punct", char, index))
            index += 1
            continue
        raise EvaluationError(f"unexpected character {char!r} at {index}")
    tokens.append(_Token("eof", None, len(text)))
    return tokens


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self.tokens = tokens
        self.index = 0

    def _peek(self) -> _Token:
        return self.tokens[self.index]

    def _advance(self) -> _Token:
        token = self.tokens[self.index]
        self.index += 1
        return token

    def _accept(self, kind: str, value: Any = None) -> bool:
        token = self._peek()
        if token.kind == kind and (value is None or token.value == value):
            self.index += 1
            return True
        return False

    def _expect(self, kind: str, value: Any = None) -> _Token:
        token = self._peek()
        if token.kind == kind and (value is None or token.value == value):
            return self._advance()
        expected = value if value is not None else kind
        raise EvaluationError(f"expected {expected!r} at {token.position}, got {token.value!r}")

    def parse(self) -> Any:
        node = self._parse_or()
        if self._peek().kind != "eof":
            token = self._peek()
            raise EvaluationError(f"unexpected token {token.value!r} at {token.position}")
        return node

    def _parse_or(self) -> Any:
        node = self._parse_and()
        while self._peek().kind == "or" or self._peek().value == "||":
            self._advance()
            node = ("binary", "or", node, self._parse_and())
        return node

    def _parse_and(self) -> Any:
        node = self._parse_equality()
        while self._peek().kind == "and" or self._peek().value == "&&":
            self._advance()
            node = ("binary", "and", node, self._parse_equality())
        return node

    def _parse_equality(self) -> Any:
        node = self._parse_comparison()
        while self._peek().value in ("==", "!="):
            operator = self._advance().value
            node = ("binary", operator, node, self._parse_comparison())
        return node

    def _parse_comparison(self) -> Any:
        node = self._parse_additive()
        while self._peek().value in ("<", "<=", ">", ">=") or self._peek().kind == "in":
            operator = self._advance().value
            node = ("binary", operator, node, self._parse_additive())
        return node

    def _parse_additive(self) -> Any:
        node = self._parse_multiplicative()
        while self._peek().value in ("+", "-"):
            operator = self._advance().value
            node = ("binary", operator, node, self._parse_multiplicative())
        return node

    def _parse_multiplicative(self) -> Any:
        node = self._parse_unary()
        while self._peek().value in ("*", "/", "%"):
            operator = self._advance().value
            node = ("binary", operator, node, self._parse_unary())
        return node

    def _parse_unary(self) -> Any:
        if self._peek().kind == "not" or self._peek().value == "!":
            self._advance()
            return ("unary", "not", self._parse_unary())
        if self._peek().value == "-":
            self._advance()
            return ("unary", "neg", self._parse_unary())
        return self._parse_postfix()

    def _parse_postfix(self) -> Any:
        node = self._parse_primary()
        while True:
            if self._peek().value == ".":
                self._advance()
                name = self._expect("ident").value
                node = ("member", node, name)
            elif self._peek().value == "[":
                self._advance()
                index = self._parse_or()
                self._expect("punct", "]")
                node = ("index", node, index)
            elif self._peek().value == "(":
                self._advance()
                arguments = []
                if not self._accept("punct", ")"):
                    arguments.append(self._parse_or())
                    while self._accept("punct", ","):
                        arguments.append(self._parse_or())
                    self._expect("punct", ")")
                node = ("call", node, arguments)
            else:
                return node

    def _parse_primary(self) -> Any:
        token = self._peek()
        if token.kind == "number" or token.kind == "string":
            self._advance()
            return ("literal", token.value)
        if token.kind == "true":
            self._advance()
            return ("literal", True)
        if token.kind == "false":
            self._advance()
            return ("literal", False)
        if token.kind == "null":
            self._advance()
            return ("literal", None)
        if token.kind == "ident":
            self._advance()
            return ("var", token.value)
        if token.value == "(":
            self._advance()
            node = self._parse_or()
            self._expect("punct", ")")
            return node
        raise EvaluationError(f"expected expression at {token.position}, got {token.value!r}")


def _equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    return left == right


def _call(name: str, arguments: list[Any]) -> Any:
    if name == "size":
        if len(arguments) != 1:
            raise EvaluationError("size() takes exactly one argument")
        try:
            return len(arguments[0])
        except TypeError as error:
            raise EvaluationError(f"size() cannot measure {type(arguments[0]).__name__}") from error
    if name == "contains":
        if len(arguments) != 2:
            raise EvaluationError("contains() takes exactly two arguments")
        haystack, needle = arguments
        try:
            return needle in haystack
        except TypeError as error:
            raise EvaluationError("contains() needs a string, list or map") from error
    if name in ("startsWith", "endsWith"):
        if len(arguments) != 2:
            raise EvaluationError(f"{name}() takes exactly two arguments")
        haystack, needle = arguments
        if not isinstance(haystack, str) or not isinstance(needle, str):
            raise EvaluationError(f"{name}() needs strings")
        return haystack.startswith(needle) if name == "startsWith" else haystack.endswith(needle)
    if name in ("lower", "upper"):
        if len(arguments) != 1 or not isinstance(arguments[0], str):
            raise EvaluationError(f"{name}() takes exactly one string")
        return arguments[0].lower() if name == "lower" else arguments[0].upper()
    if name == "matches":
        if len(arguments) != 2 or not all(isinstance(item, str) for item in arguments):
            raise EvaluationError("matches() takes exactly two strings")
        try:
            return re.search(arguments[1], arguments[0]) is not None
        except re.error as error:
            raise EvaluationError(f"invalid regular expression: {error}") from error
    raise EvaluationError(f"unknown function {name!r}")


def _evaluate(node: Any, environment: dict[str, Any]) -> Any:
    kind = node[0]
    if kind == "literal":
        return node[1]
    if kind == "var":
        name = node[1]
        if name not in environment:
            raise EvaluationError(f"unknown variable {name!r}")
        return environment[name]
    if kind == "member":
        value = _evaluate(node[1], environment)
        name = node[2]
        if isinstance(value, dict):
            if name not in value:
                raise EvaluationError(f"missing field {name!r}")
            return value[name]
        if hasattr(value, name) and not name.startswith("_"):
            return getattr(value, name)
        raise EvaluationError(f"{type(value).__name__} has no field {name!r}")
    if kind == "index":
        value = _evaluate(node[1], environment)
        index = _evaluate(node[2], environment)
        try:
            return value[index]
        except (KeyError, IndexError, TypeError) as error:
            raise EvaluationError(f"cannot index {type(value).__name__} with {index!r}") from error
    if kind == "call":
        target, argument_nodes = node[1], node[2]
        arguments = [_evaluate(item, environment) for item in argument_nodes]
        if target[0] == "var":
            return _call(target[1], arguments)
        if target[0] == "member":
            receiver = _evaluate(target[1], environment)
            return _call(target[2], [receiver, *arguments])
        raise EvaluationError("only named functions can be called")
    if kind == "unary":
        operator, value = node[1], _evaluate(node[2], environment)
        if operator == "not":
            return not bool(value)
        if operator == "neg":
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise EvaluationError("unary '-' needs a number")
            return -value
        raise EvaluationError(f"unknown unary operator {operator!r}")
    if kind == "binary":
        operator = node[1]
        if operator in ("and", "&&"):
            return bool(_evaluate(node[2], environment)) and bool(_evaluate(node[3], environment))
        if operator in ("or", "||"):
            return bool(_evaluate(node[2], environment)) or bool(_evaluate(node[3], environment))
        left = _evaluate(node[2], environment)
        right = _evaluate(node[3], environment)
        if operator == "==":
            return _equal(left, right)
        if operator == "!=":
            return not _equal(left, right)
        if operator == "in":
            try:
                return left in right
            except TypeError as error:
                raise EvaluationError("'in' needs a string, list or map") from error
        try:
            if operator == "<":
                return left < right
            if operator == "<=":
                return left <= right
            if operator == ">":
                return left > right
            if operator == ">=":
                return left >= right
            if operator == "+":
                return left + right
            if operator == "-":
                return left - right
            if operator == "*":
                return left * right
            if operator == "/":
                return left / right
            if operator == "%":
                return left % right
        except TypeError as error:
            raise EvaluationError(f"operator {operator!r} cannot combine {type(left).__name__} and {type(right).__name__}") from error
        except ZeroDivisionError as error:
            raise EvaluationError("division by zero") from error
        raise EvaluationError(f"unknown operator {operator!r}")
    raise EvaluationError(f"unknown expression node {kind!r}")


def _literal_schema(value: Any) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, list):
        return {"type": "array"}
    if isinstance(value, dict):
        return {"type": "object"}
    return {}


def _infer_schema(node: Any, types: dict[str, Any]) -> dict[str, Any] | None:
    kind = node[0]
    if kind == "literal":
        return _literal_schema(node[1])
    if kind == "var":
        return types.get(node[1])
    if kind == "member":
        base = _infer_schema(node[1], types)
        if isinstance(base, dict):
            properties = base.get("properties")
            if isinstance(properties, dict):
                return properties.get(node[2])
        return None
    if kind == "index":
        base = _infer_schema(node[1], types)
        if isinstance(base, dict):
            if base.get("type") == "array" and isinstance(base.get("items"), dict):
                return base["items"]
            additional = base.get("additionalProperties")
            if isinstance(additional, dict):
                return additional
        return None
    if kind == "call":
        target = node[1]
        if target[0] == "var":
            name = target[1]
        elif target[0] == "member":
            name = target[2]
        else:
            return None
        if name == "size":
            return {"type": "integer"}
        if name in ("contains", "startsWith", "endsWith", "matches"):
            return {"type": "boolean"}
        if name in ("lower", "upper"):
            return {"type": "string"}
        return None
    if kind == "unary":
        return {"type": "boolean"} if node[1] == "not" else {"type": "number"}
    if kind == "binary":
        operator = node[1]
        if operator in ("and", "&&", "or", "||", "==", "!=", "<", "<=", ">", ">=", "in"):
            return {"type": "boolean"}
        if operator == "+":
            left = _infer_schema(node[2], types)
            right = _infer_schema(node[3], types)
            if isinstance(left, dict) and isinstance(right, dict) and left.get("type") == right.get("type"):
                return left
            return None
        if operator in ("-", "*", "/", "%"):
            return {"type": "number"}
    return None


def infer_schema(text: str, types: dict[str, Any]) -> dict[str, Any] | None:
    """Best-effort static schema for one expression; None means "not known"."""
    try:
        node = _Parser(_tokenize(text)).parse()
    except EvaluationError:
        return None
    return _infer_schema(node, types)


def _member_problems(node: Any, types: dict[str, Any], problems: list[str]) -> None:
    kind = node[0]
    if kind in ("literal", "var"):
        return
    if kind == "member":
        base = _infer_schema(node[1], types)
        name = node[2]
        if isinstance(base, dict):
            properties = base.get("properties")
            if isinstance(properties, dict) and name not in properties:
                additional = base.get("additionalProperties")
                if additional is False:
                    problems.append(f"unknown field {name!r} for declared object schema")
            elif properties is None:
                declared_type = base.get("type")
                scalar_types = {"string", "number", "integer", "boolean", "array", "null"}
                if isinstance(declared_type, str) and declared_type in scalar_types:
                    problems.append(
                        f"cannot access field {name!r} on declared {declared_type} schema"
                    )
        _member_problems(node[1], types, problems)
        return
    if kind == "index":
        _member_problems(node[1], types, problems)
        _member_problems(node[2], types, problems)
        return
    if kind == "call":
        _member_problems(node[1], types, problems)
        for argument in node[2]:
            _member_problems(argument, types, problems)
        return
    if kind == "unary":
        _member_problems(node[2], types, problems)
        return
    if kind == "binary":
        _member_problems(node[2], types, problems)
        _member_problems(node[3], types, problems)


def member_access_problems(text: str, types: dict[str, Any]) -> list[str]:
    """Report member accesses to fields absent from a closed declared schema."""
    try:
        node = _Parser(_tokenize(text)).parse()
    except EvaluationError:
        return []
    problems: list[str] = []
    _member_problems(node, types, problems)
    return problems


def evaluate_expression(text: str, environment: dict[str, Any]) -> Any:
    """Evaluate one CEL-subset expression (the body inside `${...}`)."""
    try:
        return _evaluate(_Parser(_tokenize(text)).parse(), environment)
    except EvaluationError:
        raise
    except Exception as error:
        raise EvaluationError(f"cannot evaluate {text!r}: {error}") from error


def _text(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def evaluate_value(value: Any, environment: dict[str, Any]) -> Any:
    """Evaluate a JSON value: whole-string expressions keep their type; mixed strings interpolate."""
    if isinstance(value, dict):
        return {key: evaluate_value(item, environment) for key, item in value.items()}
    if isinstance(value, list):
        return [evaluate_value(item, environment) for item in value]
    if not isinstance(value, str) or "${" not in value:
        return value
    try:
        parts = expr.interpolations(value)
    except expr.ExpressionSyntaxError as error:
        raise EvaluationError(str(error)) from error
    if not parts:
        return value
    if len(parts) == 1 and parts[0].start == 0 and parts[0].end == len(value):
        return evaluate_expression(parts[0].body, environment)
    rendered: list[str] = []
    cursor = 0
    for part in parts:
        rendered.append(value[cursor:part.start])
        rendered.append(_text(evaluate_expression(part.body, environment)))
        cursor = part.end
    rendered.append(value[cursor:])
    return "".join(rendered)
