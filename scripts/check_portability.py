#!/usr/bin/env python3
"""Gate: raw process-group APIs stay inside flowwright/process_control.py."""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "flowwright"
EXTENSION_PACKAGE = ROOT / "extensions" / "flowwright_extensions"


def violations(path: Path):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError) as error:
        yield 0, f"cannot parse {path}: {error}"
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg in ("start_new_session", "creationflags"):
                    yield node.lineno, f"spawn option {keyword.arg!r}"
            if isinstance(node.func, ast.Attribute) and node.func.attr == "killpg":
                yield node.lineno, "os.killpg()"
        if isinstance(node, ast.Attribute) and node.attr == "CREATE_NEW_PROCESS_GROUP":
            yield node.lineno, "CREATE_NEW_PROCESS_GROUP"
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and "taskkill" in node.value
        ):
            yield node.lineno, "taskkill invocation"


def _roots() -> list[Path]:
    roots = [CORE]
    if EXTENSION_PACKAGE.is_dir():
        roots.append(EXTENSION_PACKAGE)
    return roots


_WRITE_METHODS = frozenset({"write_bytes", "write_text"})
_ABSOLUTE_PATH = re.compile(r"^(?:/|[A-Za-z]:[\\/])")


def _is_absolute_path_literal(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and bool(_ABSOLUTE_PATH.match(node.value))
    )


def _is_risky_path(node: ast.AST, tainted: set[str]) -> bool:
    """True for a path expression that escapes a temp/artifacts directory."""
    for child in ast.walk(node):
        if isinstance(child, ast.Attribute) and child.attr in ("parent", "parents"):
            return True
        if isinstance(child, ast.Name) and child.id in tainted:
            return True
        if _is_absolute_path_literal(child):
            return True
    return False


def _assignment_taints(node: ast.AST, tainted: set[str]) -> None:
    if isinstance(node, ast.Assign):
        value = node.value
        targets = node.targets
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
        value = node.value
        targets = [node.target]
    else:
        return
    if not _is_risky_path(value, tainted):
        return
    for target in targets:
        if isinstance(target, ast.Name):
            tainted.add(target.id)


def _write_call_target(node: ast.Call) -> ast.AST | None:
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr in _WRITE_METHODS:
        return func.value
    if isinstance(func, ast.Name) and func.id == "open" and node.args:
        mode = node.args[1] if len(node.args) > 1 else None
        if mode is None:
            for keyword in node.keywords:
                if keyword.arg == "mode":
                    mode = keyword.value
        if (
            isinstance(mode, ast.Constant)
            and isinstance(mode.value, str)
            and any(flag in mode.value for flag in "wax+")
        ):
            return node.args[0]
    return None


def test_violations(path: Path):
    """Flag tests that actually write outside a temporary/artifacts directory.

    A negative test can make a provider return an outside path, but writing there makes
    the test depend on OS permissions (POSIX root is not writable). Track parent-traversed
    or absolute path expressions through simple local assignments and reject writes to them.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError) as error:
        yield 0, f"cannot parse {path}: {error}"
        return

    def local_nodes(statement: ast.AST):
        stack = [statement]
        while stack:
            node = stack.pop()
            if isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
            ):
                continue
            yield node
            stack.extend(ast.iter_child_nodes(node))

    def scan(nodes: list[ast.stmt], tainted: set[str]):
        for statement in nodes:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = statement.body
                yield from scan(body, set())
                continue
            local = list(local_nodes(statement))
            for child in local:
                _assignment_taints(child, tainted)
            for child in local:
                if isinstance(child, ast.Call):
                    target = _write_call_target(child)
                    if target is not None and _is_risky_path(target, tainted):
                        yield child.lineno, "write to a path outside the temporary directory"

    yield from scan(tree.body, set())


def _test_roots() -> list[Path]:
    roots = []
    for candidate in (ROOT / "tests", ROOT / "extensions" / "tests"):
        if candidate.is_dir():
            roots.append(candidate)
    return roots


def check_tests() -> list[str]:
    found = []
    for root in _test_roots():
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            for line, description in test_violations(path):
                found.append(
                    f"{path.relative_to(ROOT)}:{line}: {description}; "
                    "return the escaped path without writing it"
                )
    return found


def check() -> list[str]:
    found = []
    for root in _roots():
        for path in sorted(root.rglob("*.py")):
            if "__pycache__" in path.parts or path.name == "process_control.py":
                continue
            for line, description in violations(path):
                found.append(
                    f"{path.relative_to(ROOT)}:{line}: raw {description} outside process_control.py"
                )
    found.extend(check_tests())
    return found


def self_test() -> int:
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        bad = root / "bad.py"
        bad.write_text(
            "import os, subprocess\n"
            "os.killpg(1, 15)\n"
            "subprocess.Popen(['x'], start_new_session=True)\n"
            "subprocess.run(['taskkill', '/T'])\n",
            encoding="utf-8",
        )
        if len(list(violations(bad))) < 3:
            print("flowwright-portability: platform mutation was not caught", file=sys.stderr)
            return 1
        clean = root / "clean.py"
        clean.write_text(
            "from flowwright.process_control import new_process_group_kwargs\n",
            encoding="utf-8",
        )
        if list(violations(clean)):
            print("flowwright-portability: clean helper was flagged", file=sys.stderr)
            return 1
        risky_write = root / "risky_write.py"
        risky_write.write_text(
            "from pathlib import Path\n"
            "def test_bad(request):\n"
            "    target = request.path.parent.parent.parent / 'outside.png'\n"
            "    target.write_bytes(b'out')\n"
            "def test_open_bad():\n"
            "    open('/outside.png', 'wb')\n",
            encoding="utf-8",
        )
        caught = list(test_violations(risky_write))
        if len(caught) < 2:
            print("flowwright-portability: outside-temp test write was not caught", file=sys.stderr)
            return 1
        safe_write = root / "safe_write.py"
        safe_write.write_text(
            "from pathlib import Path\n"
            "def test_ok(root: Path):\n"
            "    target = root / 'shots' / 'frame.png'\n"
            "    target.write_bytes(b'png')\n",
            encoding="utf-8",
        )
        if list(test_violations(safe_write)):
            print("flowwright-portability: safe test write was flagged", file=sys.stderr)
            return 1
    print(
        "flowwright-portability: self-test caught raw process-group APIs and outside-temp test writes"
    )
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
            print(f"flowwright-portability: {violation}", file=sys.stderr)
        print(
            "flowwright-portability: use flowwright.process_control for process groups, "
            "signals and tree termination",
            file=sys.stderr,
        )
        return 1
    print("flowwright-portability: process-group APIs are centralized")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
