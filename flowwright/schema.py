"""Load Flowwright schemas and validate them against a strict JSON Schema subset.

The schemas are standard draft 2020-12 documents. This module implements the keyword
set those documents use so the static tools stay self-contained in an offline checkout;
it is deliberately not a general-purpose JSON Schema engine. Unsupported keywords are
not silently treated as assertions -- the schemas only use the set below, and tests pin
that boundary.
"""

from __future__ import annotations

import functools
import json
import re
from importlib import resources
from typing import Any

from .errors import Diagnostic

SCHEMA_NAMES = ("flow", "actions", "workspace", "recording", "matrix", "suite", "provider", "extension")
_TYPES = frozenset({"object", "array", "string", "number", "integer", "boolean", "null"})
_SCHEMA_KEYWORDS = frozenset({
    "$schema", "$id", "title", "description", "$defs", "$ref",
    "type", "const", "enum", "required", "properties", "additionalProperties",
    "items", "minItems", "maxItems", "uniqueItems", "minLength", "maxLength",
    "pattern", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
    "allOf", "anyOf", "oneOf", "not", "if", "then", "else",
})


def _schema_text(name: str) -> str:
    if name not in SCHEMA_NAMES:
        raise ValueError(f"unknown Flowwright schema {name!r}")
    return resources.files("flowwright").joinpath("schemas", f"{name}.schema.json").read_text(encoding="utf-8")


@functools.lru_cache(maxsize=None)
def load_schema(name: str) -> Any:
    return json.loads(_schema_text(name))


def _resolve(root: Any, reference: str) -> Any:
    if not reference.startswith("#"):
        raise KeyError(reference)
    node = root
    for part in reference[1:].split("/"):
        if not part:
            continue
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def _pointer(parts: tuple[str, ...]) -> str:
    if not parts:
        return ""
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def _equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    return left == right


def _is_type(value: Any, name: str) -> bool:
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "string":
        return isinstance(value, str)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "null":
        return value is None
    return False


def _fail(errors: list[tuple[tuple[str, ...], str]], path: tuple[str, ...], message: str) -> None:
    errors.append((path, message))


def _validate(instance: Any, schema: Any, root: Any, path: tuple[str, ...],
              errors: list[tuple[tuple[str, ...], str]]) -> None:
    if schema is True:
        return
    if schema is False:
        _fail(errors, path, "no value is allowed here")
        return
    if not isinstance(schema, dict):
        return

    if "$ref" in schema:
        try:
            target = _resolve(root, schema["$ref"])
        except (KeyError, TypeError):
            _fail(errors, path, f"cannot resolve schema reference {schema['$ref']!r}")
            return
        _validate(instance, target, root, path, errors)

    if "type" in schema:
        allowed = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is_type(instance, name) for name in allowed):
            _fail(errors, path, f"{instance!r} is not of type {schema['type']!r}")
            return

    if "const" in schema and not _equal(instance, schema["const"]):
        _fail(errors, path, f"{instance!r} is not the required value {schema['const']!r}")
    if "enum" in schema and not any(_equal(instance, item) for item in schema["enum"]):
        _fail(errors, path, f"{instance!r} is not one of {schema['enum']!r}")

    for sub in schema.get("allOf", []):
        _validate(instance, sub, root, path, errors)

    if "anyOf" in schema:
        branches = schema["anyOf"]
        if not any(not _probe(instance, sub, root, path) for sub in branches):
            _fail(errors, path, f"{instance!r} does not match any allowed shape")

    if "oneOf" in schema:
        matched = sum(1 for sub in schema["oneOf"] if not _probe(instance, sub, root, path))
        if matched != 1:
            _fail(errors, path, f"{instance!r} must match exactly one allowed shape (matched {matched})")

    if "not" in schema and not _probe(instance, schema["not"], root, path):
        _fail(errors, path, f"{instance!r} matches a forbidden shape")

    condition = schema.get("if")
    if condition is not None:
        if not _probe(instance, condition, root, path):
            if "then" in schema:
                _validate(instance, schema["then"], root, path, errors)
        elif "else" in schema:
            _validate(instance, schema["else"], root, path, errors)

    if isinstance(instance, dict):
        required = schema.get("required")
        if isinstance(required, list):
            for key in required:
                if key not in instance:
                    _fail(errors, path + (str(key),), f"{key!r} is a required property")
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for key, sub in properties.items():
                if key in instance:
                    _validate(instance[key], sub, root, path + (str(key),), errors)
        additional = schema.get("additionalProperties", True)
        if additional is False:
            for key in instance:
                if not (isinstance(properties, dict) and key in properties):
                    _fail(errors, path + (str(key),), f"additional property {key!r} is not allowed")
        elif isinstance(additional, dict):
            for key, value in instance.items():
                if not (isinstance(properties, dict) and key in properties):
                    _validate(value, additional, root, path + (str(key),), errors)

    if isinstance(instance, list):
        items = schema.get("items")
        if isinstance(items, (dict, bool)):
            for index, value in enumerate(instance):
                _validate(value, items, root, path + (str(index),), errors)
        if "minItems" in schema and len(instance) < schema["minItems"]:
            _fail(errors, path, f"array has {len(instance)} item(s), fewer than {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            _fail(errors, path, f"array has {len(instance)} item(s), more than {schema['maxItems']}")
        if schema.get("uniqueItems"):
            for index, value in enumerate(instance):
                for other in instance[index + 1:]:
                    if _equal(value, other):
                        _fail(errors, path, "array items are not unique")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            _fail(errors, path, f"string is shorter than {schema['minLength']}")
        if "maxLength" in schema and len(instance) > schema["maxLength"]:
            _fail(errors, path, f"string is longer than {schema['maxLength']}")
        if "pattern" in schema:
            try:
                if re.search(schema["pattern"], instance) is None:
                    _fail(errors, path, f"string does not match pattern {schema['pattern']!r}")
            except re.error:
                _fail(errors, path, f"invalid pattern {schema['pattern']!r}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            _fail(errors, path, f"{instance!r} is less than the minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            _fail(errors, path, f"{instance!r} is greater than the maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            _fail(errors, path, f"{instance!r} is not greater than {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and instance >= schema["exclusiveMaximum"]:
            _fail(errors, path, f"{instance!r} is not less than {schema['exclusiveMaximum']}")


def _probe(instance: Any, schema: Any, root: Any, path: tuple[str, ...]) -> list[tuple[tuple[str, ...], str]]:
    errors: list[tuple[tuple[str, ...], str]] = []
    _validate(instance, schema, root, path, errors)
    return errors


def validate(instance: Any, name: str) -> list[Diagnostic]:
    """Validate one document, returning findings in document order."""
    root = load_schema(name)
    errors: list[tuple[tuple[str, ...], str]] = []
    _validate(instance, root, root, (), errors)
    seen: set[tuple[tuple[str, ...], str]] = set()
    findings: list[Diagnostic] = []
    for path, message in sorted(errors, key=lambda item: item[0]):
        key = (path, message)
        if key in seen:
            continue
        seen.add(key)
        findings.append(Diagnostic(code="FLOW-010", message=message, pointer=_pointer(path)))
    return findings


def validate_instance(schema_document: Any, instance: Any) -> list[str]:
    """Validate a value against an inline schema (used by Action and call_flow args)."""
    errors: list[tuple[tuple[str, ...], str]] = []
    _validate(instance, schema_document, schema_document, (), errors)
    return [message for _path, message in errors]


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_nonneg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _check_schema(schema: Any, pointer: str, root: Any = None) -> str | None:
    if isinstance(schema, bool):
        return None
    if not isinstance(schema, dict):
        return f"{pointer or '/'}: a JSON Schema must be an object or boolean"
    if root is None:
        root = schema
    unknown = set(schema) - _SCHEMA_KEYWORDS
    if unknown:
        return f"{pointer or '/'}: unsupported JSON Schema keyword(s) {sorted(unknown)!r}"
    kind = schema.get("type")
    if kind is not None:
        kinds = kind if isinstance(kind, list) else [kind]
        if (
            not kinds
            or not all(isinstance(item, str) and item in _TYPES for item in kinds)
            or len(set(kinds)) != len(kinds)
        ):
            return f"{pointer}/type: invalid JSON Schema type {kind!r}"
    for key in ("$schema", "$id", "title", "description"):
        if key in schema and not isinstance(schema[key], str):
            return f"{pointer}/{key}: must be a string"
    reference = schema.get("$ref")
    if reference is not None:
        if not isinstance(reference, str) or not reference.startswith("#"):
            return f"{pointer}/$ref: only local JSON Pointer references are supported, got {reference!r}"
        try:
            _resolve(root, reference)
        except (KeyError, TypeError):
            return f"{pointer}/$ref: cannot resolve {reference!r}"
    for key in ("enum",):
        value = schema.get(key)
        if value is not None and (not isinstance(value, list) or not value):
            return f"{pointer}/{key}: must be a non-empty array"
    for key in ("minItems", "maxItems", "minLength", "maxLength"):
        if key in schema and not _is_nonneg_int(schema[key]):
            return f"{pointer}/{key}: must be a non-negative integer"
    if "uniqueItems" in schema and not isinstance(schema["uniqueItems"], bool):
        return f"{pointer}/uniqueItems: must be a boolean"
    for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        if key in schema and not _is_number(schema[key]):
            return f"{pointer}/{key}: must be a number"
    if "pattern" in schema:
        if not isinstance(schema["pattern"], str):
            return f"{pointer}/pattern: must be a string"
        try:
            re.compile(schema["pattern"])
        except re.error as error:
            return f"{pointer}/pattern: invalid regular expression: {error}"
    for key in ("properties", "$defs"):
        value = schema.get(key)
        if value is not None:
            if not isinstance(value, dict):
                return f"{pointer}/{key}: must be an object"
            for name, sub in value.items():
                reason = _check_schema(sub, f"{pointer}/{key}/{name}", root)
                if reason:
                    return reason
    items = schema.get("items")
    if items is not None:
        reason = _check_schema(items, f"{pointer}/items", root)
        if reason:
            return reason
    for key in ("allOf", "anyOf", "oneOf"):
        value = schema.get(key)
        if value is not None:
            if not isinstance(value, list):
                return f"{pointer}/{key}: must be an array"
            for index, sub in enumerate(value):
                reason = _check_schema(sub, f"{pointer}/{key}/{index}", root)
                if reason:
                    return reason
    for key in ("not", "if", "then", "else", "additionalProperties"):
        value = schema.get(key)
        if value is not None:
            reason = _check_schema(value, f"{pointer}/{key}", root)
            if reason:
                return reason
    required = schema.get("required")
    if required is not None and (
        not isinstance(required, list)
        or not all(isinstance(item, str) for item in required)
        or len(set(required)) != len(required)
    ):
        return f"{pointer}/required: must be an array of unique names"
    return None


def validate_subschema(schema: Any) -> str | None:
    """Return why a Flow's inputs/outputs is not a usable JSON Schema, or None."""
    return _check_schema(schema, "")
