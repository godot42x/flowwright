#!/usr/bin/env python3
"""Gate: raw process-group APIs stay inside flowwright/process_control.py."""

from __future__ import annotations

import argparse
import ast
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
    print("flowwright-portability: self-test caught raw process-group APIs")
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
