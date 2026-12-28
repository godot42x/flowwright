#!/usr/bin/env python3
"""Build/install check for the Flowwright wheel and its package data files."""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
import venv
import zipfile
from pathlib import Path


def run(command: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    completed = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise SystemExit(
            f"command failed ({completed.returncode}): {' '.join(command)}\n"
            f"{completed.stdout}\n{completed.stderr}"
        )
    return completed.stdout


def find_wheel(value: str | None) -> Path:
    target = Path(value) if value else Path("dist")
    if target.is_file():
        return target.resolve()
    if not target.exists():
        raise SystemExit(f"wheel or dist directory not found: {target}")
    wheels = sorted(target.glob("flowwright-*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"expected one flowwright-*.whl in {target}, found {len(wheels)}")
    return wheels[0].resolve()


def inspect_wheel(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        metadata_name = next(
            (name for name in names if name.endswith(".dist-info/METADATA")), None
        )
        entry_points_name = next(
            (name for name in names if name.endswith(".dist-info/entry_points.txt")), None
        )
        if metadata_name is None or entry_points_name is None:
            raise SystemExit(f"{wheel}: METADATA or entry_points.txt is missing")
        metadata = archive.read(metadata_name).decode("utf-8")
        version = next(
            (line.split(":", 1)[1].strip() for line in metadata.splitlines()
             if line.startswith("Version:")),
            "",
        )
        if not version:
            raise SystemExit(f"{wheel}: METADATA has no Version")
        entry_points = archive.read(entry_points_name).decode("utf-8")
        if "flowwright = flowwright.cli:main" not in entry_points:
            raise SystemExit(f"{wheel}: missing console script flowwright = flowwright.cli:main")
        required = (
            "flowwright/api.py",
            "flowwright/console_assets/editor.html",
            "flowwright/console_assets/editor.js",
            "flowwright/console_assets/editor.css",
            "flowwright/contrib/process.provider.json",
        )
        for name in required:
            if name not in names:
                raise SystemExit(f"{wheel}: missing package data {name}")
        for name in (
            "flowwright/contrib/browser.provider.json",
            "flowwright/contrib/cua.provider.json",
            "flowwright/schemas/matrix.schema.json",
        ):
            if name in names:
                raise SystemExit(f"{wheel}: core wheel must not ship {name}")
        for schema_name in (
            "flow", "actions", "workspace", "recording", "suite", "provider", "extension",
        ):
            name = f"flowwright/schemas/{schema_name}.schema.json"
            if name not in names:
                raise SystemExit(f"{wheel}: missing schema {name}")
    return version


def dependency_site() -> str | None:
    try:
        import yaml
    except ImportError:
        return None
    package = Path(yaml.__file__).resolve()
    return str(package.parent.parent)


def venv_python(environment: Path) -> Path:
    if os.name == "nt":
        return environment / "Scripts" / "python.exe"
    return environment / "bin" / "python"


def install_and_run(wheel: Path, expected_version: str) -> None:
    base = "/tmp" if os.name != "nt" and Path("/tmp").is_dir() else None
    with tempfile.TemporaryDirectory(prefix="flowwright-wheel-", dir=base) as temporary:
        root = Path(temporary)
        environment = root / "venv"
        venv.EnvBuilder(with_pip=False, symlinks=(os.name != "nt")).create(environment)
        python = venv_python(environment)
        run([str(python), "-m", "ensurepip", "--upgrade", "--default-pip"])
        run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)])

        site_output = run([
            str(python), "-c",
            "import site; print(site.getsitepackages()[0])",
        ]).strip()
        venv_site = Path(site_output.splitlines()[0])
        deps = dependency_site()
        if deps:
            (venv_site / "_flowwright_check_deps.pth").write_text(deps + "\n", encoding="utf-8")

        script = (
            environment / ("Scripts" if os.name == "nt" else "bin")
            / ("flowwright.exe" if os.name == "nt" else "flowwright")
        )
        cli_version = run([str(script), "--version"], cwd=root).strip()
        if cli_version != f"flowwright {expected_version}":
            raise SystemExit(f"unexpected console script version: {cli_version!r}")
        module_version = run([str(python), "-m", "flowwright", "--version"], cwd=root).strip()
        if module_version != f"flowwright {expected_version}":
            raise SystemExit(f"unexpected module version: {module_version!r}")

        probe = """
import importlib.resources as resources
import flowwright
from flowwright import API_VERSION, PUBLIC_MODULES, schema
from flowwright.contrib import registry
from flowwright.contrib.process_provider import ProcessProvider

root = resources.files("flowwright")
for name in schema.SCHEMA_NAMES:
    schema.load_schema(name)
assert root.joinpath("console_assets/editor.js").is_file()
assert root.joinpath("console_assets/editor.html").is_file()
assert not root.joinpath("console_assets/app.js").exists()
assert not root.joinpath("console_assets/index.html").exists()
assert root.joinpath("contrib/process.provider.json").is_file()
assert not root.joinpath("contrib/browser.provider.json").exists()
assert not root.joinpath("contrib/cua.provider.json").exists()
assert registry.create_registry().names()
assert ProcessProvider().capabilities
assert API_VERSION == "6"
assert "flowwright.matrix" not in PUBLIC_MODULES
print(flowwright.__file__)
print(flowwright.__version__)
"""
        output = run([str(python), "-c", probe], cwd=root).splitlines()
        if output[-1] != expected_version:
            raise SystemExit(f"installed version mismatch: {output[-1]!r}")
        if "site-packages" not in output[0]:
            raise SystemExit(f"flowwright was not imported from the installed wheel: {output[0]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", nargs="?", help="Wheel file or a directory containing one")
    args = parser.parse_args(argv)
    wheel = find_wheel(args.wheel)
    version = inspect_wheel(wheel)
    install_and_run(wheel, version)
    print(f"wheel check passed: {wheel.name} (flowwright {version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
