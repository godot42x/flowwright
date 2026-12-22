"""Flow source files: JSON and YAML decode into one JSON-compatible document."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import yaml
from yaml.constructor import ConstructorError, SafeConstructor
from yaml.nodes import MappingNode

FLOW_SUFFIXES = (".flow.json", ".flow.yaml", ".flow.yml")
_YAML_SUFFIXES = frozenset({".yaml", ".yml"})
_TAGS = {
    "null": "tag:yaml.org,2002:null",
    "bool": "tag:yaml.org,2002:bool",
    "int": "tag:yaml.org,2002:int",
    "float": "tag:yaml.org,2002:float",
}
_INT_RE = re.compile(r"^[+-]?(?:[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+)$")
_FLOAT_IMPLICIT_RE = re.compile(
    r"^[-+]?(?:(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
    r"|[0-9]+[eE][-+]?[0-9]+|\.(?:inf|Inf|INF|nan|NaN|NAN))$"
)
_FLOAT_EXPLICIT_RE = re.compile(
    r"^[-+]?(?:(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
    r"|[0-9]+[eE][-+]?[0-9]+|[0-9]+|\.(?:inf|Inf|INF|nan|NaN|NAN))$"
)
_NULL_VALUES = frozenset({"", "~", "null", "Null", "NULL"})
_TRUE_VALUES = frozenset({"true", "True", "TRUE"})
_FALSE_VALUES = frozenset({"false", "False", "FALSE"})


class FlowSourceError(ValueError):
    """A Flow source cannot be decoded into a JSON-compatible document."""

    def __init__(self, message: str, line: int | None = None, column: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.column = column

    def __str__(self) -> str:
        if self.line is None:
            return self.message
        if self.column is None:
            return f"{self.message} at line {self.line}"
        return f"{self.message} at line {self.line}, column {self.column}"


def is_flow_file(path: Path) -> bool:
    return any(path.name.endswith(suffix) for suffix in FLOW_SUFFIXES)


def flow_files(root: Path) -> list[Path]:
    found = {path for suffix in FLOW_SUFFIXES for path in root.rglob(f"*{suffix}")}
    return sorted(path for path in found if path.is_file())


def flow_format(path: Path) -> str:
    return "yaml" if path.suffix.lower() in _YAML_SUFFIXES else "json"


def flow_id_from_path(path: Path) -> str:
    for suffix in FLOW_SUFFIXES:
        if path.name.endswith(suffix):
            return path.name[: -len(suffix)]
    return path.stem


def _location(node: Any) -> tuple[int, int]:
    return node.start_mark.line + 1, node.start_mark.column + 1


def _construct_null(loader: SafeConstructor, node: Any) -> None:
    value = loader.construct_scalar(node)
    if value not in _NULL_VALUES:
        line, column = _location(node)
        raise FlowSourceError(f"invalid YAML null {value!r}", line, column)
    return None


def _construct_bool(loader: SafeConstructor, node: Any) -> bool:
    value = loader.construct_scalar(node)
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    line, column = _location(node)
    raise FlowSourceError(f"invalid YAML boolean {value!r}", line, column)


def _construct_int(loader: SafeConstructor, node: Any) -> int:
    value = loader.construct_scalar(node)
    if not _INT_RE.match(value):
        line, column = _location(node)
        raise FlowSourceError(f"invalid YAML integer {value!r}", line, column)
    sign = -1 if value.startswith("-") else 1
    body = value.lstrip("+-")
    if body.startswith("0o"):
        return sign * int(body[2:], 8)
    if body.startswith("0x"):
        return sign * int(body[2:], 16)
    return sign * int(body, 10)


def _construct_float(loader: SafeConstructor, node: Any) -> float:
    value = loader.construct_scalar(node)
    line, column = _location(node)
    if not _FLOAT_EXPLICIT_RE.match(value):
        raise FlowSourceError(f"invalid YAML float {value!r}", line, column)
    if value.lstrip("+-").lower() in (".inf", ".nan"):
        raise FlowSourceError("non-finite numbers are not supported", line, column)
    return float(value)


def _construct_unsupported(loader: SafeConstructor, node: Any) -> Any:
    line, column = _location(node)
    tag = node.tag.rsplit(":", 1)[-1]
    raise FlowSourceError(f"unsupported YAML tag {tag!r}", line, column)


class _FlowLoader(yaml.SafeLoader):
    yaml_implicit_resolvers: dict[Any, list[Any]] = {}

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[str, Any]:
        if not isinstance(node, MappingNode):
            raise ConstructorError(None, None, "expected a mapping node", node.start_mark)
        mapping: dict[str, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            line, column = _location(key_node)
            if not isinstance(key, str):
                raise FlowSourceError(
                    f"mapping keys must be strings, got {type(key).__name__}", line, column
                )
            if key in mapping:
                raise FlowSourceError(f"duplicate mapping key {key!r}", line, column)
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


_FlowLoader.add_implicit_resolver(
    _TAGS["null"], re.compile(r"^(?:~|null|Null|NULL|)$"), ["~", "n", "N", ""]
)
_FlowLoader.add_implicit_resolver(
    _TAGS["bool"], re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), ["t", "T", "f", "F"]
)
_FlowLoader.add_implicit_resolver(
    _TAGS["int"],
    _INT_RE,
    list("-+0123456789"),
)
_FlowLoader.add_implicit_resolver(
    _TAGS["float"],
    _FLOAT_IMPLICIT_RE,
    list("-+.0123456789"),
)
_FlowLoader.yaml_constructors = dict(yaml.SafeLoader.yaml_constructors)
_FlowLoader.add_constructor(_TAGS["null"], _construct_null)
_FlowLoader.add_constructor(_TAGS["bool"], _construct_bool)
_FlowLoader.add_constructor(_TAGS["int"], _construct_int)
_FlowLoader.add_constructor(_TAGS["float"], _construct_float)
for _unsupported in ("timestamp", "binary", "set", "omap", "pairs"):
    _FlowLoader.add_constructor(f"tag:yaml.org,2002:{_unsupported}", _construct_unsupported)


def _validate_json_value(value: Any, path: str, active: set[int]) -> None:
    if value is None or isinstance(value, (bool, int, str)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise FlowSourceError(f"non-finite numbers are not supported at {path}")
        return
    if isinstance(value, (list, dict)):
        marker = id(value)
        if marker in active:
            raise FlowSourceError(f"recursive YAML alias at {path}")
        active.add(marker)
        try:
            if isinstance(value, list):
                for index, item in enumerate(value):
                    _validate_json_value(item, f"{path}[{index}]", active)
            else:
                for key, item in value.items():
                    if not isinstance(key, str):
                        raise FlowSourceError(
                            f"mapping keys must be strings at {path}, got {type(key).__name__}"
                        )
                    _validate_json_value(item, f"{path}.{key}", active)
        finally:
            active.remove(marker)
        return
    raise FlowSourceError(f"unsupported YAML value {type(value).__name__} at {path}")


def _parse_yaml(text: str) -> Any:
    try:
        document = yaml.load(text, Loader=_FlowLoader)
    except FlowSourceError:
        raise
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        message = getattr(error, "problem", None) or str(error).splitlines()[0]
        line = mark.line + 1 if mark is not None else None
        column = mark.column + 1 if mark is not None else None
        raise FlowSourceError(f"invalid YAML: {message}", line, column) from error
    _validate_json_value(document, "$", set())
    return document


def parse_flow_text(text: str, source_format: str = "json") -> Any:
    if source_format == "json":
        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            raise FlowSourceError(
                f"invalid JSON: {error.msg}", error.lineno, error.colno
            ) from error
    if source_format == "yaml":
        return _parse_yaml(text)
    raise ValueError(f"unknown Flow source format {source_format!r}")


def parse_flow_file(path: Path) -> Any:
    return parse_flow_text(path.read_text(encoding="utf-8"), flow_format(path))
