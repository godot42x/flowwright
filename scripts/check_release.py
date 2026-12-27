#!/usr/bin/env python3
"""Release preflight: boundary/portability gates, tests and optional wheel checks."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTENSIONS = ROOT / "extensions"


def _run(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> None:
    completed = subprocess.run(command, cwd=cwd, env=env, check=False)
    if completed.returncode != 0:
        raise SystemExit(
            f"release check failed ({completed.returncode}): {' '.join(command)}"
        )


def _build_frontend() -> None:
    web = ROOT / "web"
    npm = shutil.which("npm")
    if not npm:
        raise SystemExit("npm is required to build the console frontend in web/")
    if not (web / "node_modules").is_dir():
        _run([npm, "ci"], cwd=web)
    _run([npm, "run", "build"], cwd=web)


def _extension_environment() -> dict[str, str]:
    environment = dict(os.environ)
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    return environment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dist",
        help="directory containing both flowwright and flowwright_extensions wheels to install-check",
    )
    args = parser.parse_args(argv)
    python = sys.executable

    _build_frontend()
    for script, *arguments in (
        ("scripts/check_boundary.py", "--self-test"),
        ("scripts/check_boundary.py",),
        ("scripts/check_portability.py", "--self-test"),
        ("scripts/check_portability.py",),
    ):
        _run([python, script, *arguments], cwd=ROOT)
    _run([python, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=ROOT)
    _run(
        [python, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
        cwd=EXTENSIONS,
        env=_extension_environment(),
    )
    if args.dist:
        dist = Path(args.dist).resolve()
        _run([python, "scripts/check_wheel.py", str(dist)], cwd=ROOT)
        _run([python, "extensions/scripts/check_wheel.py", str(dist)], cwd=ROOT)
        _run([python, "scripts/check_external_project.py", str(dist)], cwd=ROOT)
    else:
        print("release-check: source gates and tests passed; pass --dist DIR to verify wheels")
    print("release-check: passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
