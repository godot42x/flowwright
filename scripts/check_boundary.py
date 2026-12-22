#!/usr/bin/env python3
"""Gate: Flowwright core imports only the standard library, PyYAML and itself."""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "flowwright"
ALLOWED_ROOTS = frozenset(sys.stdlib_module_names) | frozenset({"yaml", "flowwright"})


def violations(path: Path):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError) as error:
        yield 0, f"cannot parse {path}: {error}"
        return
    for node in ast.walk(tree):
        imported: list[str] = []
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                imported.append(node.module)
        elif isinstance(node, ast.Call):
            name = ""
            if isinstance(node.func, ast.Attribute):
                name = node.func.attr
            elif isinstance(node.func, ast.Name):
                name = node.func.id
            if name in ("import_module", "__import__") and node.args:
                argument = node.args[0]
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    imported.append(argument.value)
        for module in imported:
            root_name = module.split(".", 1)[0]
            if root_name and root_name not in ALLOWED_ROOTS:
                yield node.lineno, module


def check(core: Path = CORE) -> list[str]:
    found = []
    for path in sorted(core.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        for line, module in violations(path):
            found.append(f"{path.relative_to(core.parent)}:{line}: imports non-owned package {module!r}")
    return found


def self_test() -> int:
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        bad = root / "bad.py"
        bad.write_text("from project_tooling import control\n", encoding="utf-8")
        if not list(violations(bad)):
            print("flowwright-boundary: project import mutation was not caught", file=sys.stderr)
            return 1
        extension = root / "extension.py"
        extension.write_text("from flowwright_extensions.browser import x\n", encoding="utf-8")
        if not list(violations(extension)):
            print("flowwright-boundary: extension import mutation was not caught", file=sys.stderr)
            return 1
        dynamic = root / "dynamic.py"
        dynamic.write_text("import importlib\nimportlib.import_module('external_tool.x')\n", encoding="utf-8")
        if not list(violations(dynamic)):
            print("flowwright-boundary: dynamic import mutation was not caught", file=sys.stderr)
            return 1
        clean = root / "clean.py"
        clean.write_text(
            "from __future__ import annotations\n"
            "import yaml\n"
            "from flowwright import schema\n"
            "from . import errors\n",
            encoding="utf-8",
        )
        if list(violations(clean)):
            print("flowwright-boundary: owned import was flagged", file=sys.stderr)
            return 1
    print("flowwright-boundary: self-test caught project, extension and dynamic imports")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    found = check()
    if found:
        for violation in found:
            print(f"flowwright-boundary: {violation}", file=sys.stderr)
        return 1
    print("flowwright-boundary: core imports stdlib, PyYAML and itself only")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
