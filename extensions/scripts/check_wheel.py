#!/usr/bin/env python3
"""Build/install check for the optional Flowwright extensions wheel."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import venv
import zipfile
from pathlib import Path

EXPECTED_VERSION = "0.4.0"
PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str], *, cwd: Path | None = None) -> str:
    completed = subprocess.run(
        command,
        cwd=cwd,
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


def find_core_wheel(wheel: Path) -> Path:
    wheels = sorted(wheel.parent.glob("flowwright-*.whl"))
    if len(wheels) != 1:
        raise SystemExit(
            f"expected one flowwright-*.whl beside {wheel.name}, found {len(wheels)}; "
            "build the core wheel into the same directory or pass --core-wheel"
        )
    return wheels[0].resolve()


def find_wheel(value: str | None) -> Path:
    target = Path(value) if value else Path("dist")
    if target.is_file():
        return target.resolve()
    if not target.exists():
        raise SystemExit(f"wheel or dist directory not found: {target}")
    wheels = sorted(target.glob("flowwright_extensions-*.whl"))
    if len(wheels) != 1:
        raise SystemExit(
            f"expected one flowwright_extensions-*.whl in {target}, found {len(wheels)}"
        )
    return wheels[0].resolve()


def inspect_wheel(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        metadata_name = next(
            (name for name in names if name.endswith(".dist-info/METADATA")), None
        )
        if metadata_name is None:
            raise SystemExit(f"{wheel}: METADATA is missing")
        metadata = archive.read(metadata_name).decode("utf-8")
        fields = {}
        for line in metadata.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                fields.setdefault(key.strip(), []).append(value.strip())
        if fields.get("Name") != ["flowwright-extensions"]:
            raise SystemExit(f"{wheel}: unexpected package name {fields.get('Name')!r}")
        version = (fields.get("Version") or [""])[0]
        if version != EXPECTED_VERSION:
            raise SystemExit(f"{wheel}: unexpected version {version!r}")
        if not any("flowwright" in item.lower() for item in fields.get("Requires-Dist", [])):
            raise SystemExit(f"{wheel}: missing flowwright dependency")
        if "playwright" not in fields.get("Provides-Extra", []):
            raise SystemExit(f"{wheel}: missing playwright extra")
        required = (
            "flowwright_extensions/__init__.py",
            "flowwright_extensions/_common.py",
            "flowwright_extensions/browser/browser.extension.json",
            "flowwright_extensions/browser/browser.provider.json",
            "flowwright_extensions/browser/browser.actions.json",
            "flowwright_extensions/browser/browser_provider.py",
            "flowwright_extensions/browser/browser_actions.py",
            "flowwright_extensions/browser/playwright_driver.py",
            "flowwright_extensions/cua/cua.extension.json",
            "flowwright_extensions/cua/cua.provider.json",
            "flowwright_extensions/cua/cua.actions.json",
            "flowwright_extensions/cua/cua_provider.py",
            "flowwright_extensions/cua/cua_actions.py",
            "flowwright_extensions/cua/cua_driver.py",
        )
        for name in required:
            if name not in names:
                raise SystemExit(f"{wheel}: missing package data {name}")
        for name in names:
            if name.startswith("flowwright/"):
                raise SystemExit(f"{wheel}: extensions wheel must not ship core {name}")
    return version


def venv_python(environment: Path) -> Path:
    if os.name == "nt":
        return environment / "Scripts" / "python.exe"
    return environment / "bin" / "python"


def dependency_site() -> str | None:
    try:
        import yaml
    except ImportError:
        return None
    package = Path(yaml.__file__).resolve()
    return str(package.parent.parent)


def install_and_run(wheel: Path, core_wheel: Path) -> None:
    base = "/tmp" if os.name != "nt" and Path("/tmp").is_dir() else None
    with tempfile.TemporaryDirectory(prefix="flowwright-ext-wheel-", dir=base) as temporary:
        root = Path(temporary)
        environment = root / "venv"
        venv.EnvBuilder(with_pip=False, symlinks=(os.name != "nt")).create(environment)
        python = venv_python(environment)
        run([str(python), "-m", "ensurepip", "--upgrade", "--default-pip"])
        run([
            str(python), "-m", "pip", "install", "--no-index", "--no-deps",
            str(core_wheel), str(wheel),
        ])
        site_output = run([
            str(python),
            "-c",
            "import site; print(site.getsitepackages()[0])",
        ]).strip()
        venv_site = Path(site_output.splitlines()[0])
        deps = dependency_site()
        if deps:
            (venv_site / "_flowwright_extensions_check_deps.pth").write_text(
                deps + "\n", encoding="utf-8"
            )
        probe = """
import json
import tempfile
from pathlib import Path
import flowwright
from flowwright.workspace import (
    DEFAULT_EXTENSION_ROOT,
    load_action_sources,
    load_workspace,
)
import flowwright_extensions
from flowwright_extensions.browser import browser_actions, browser_provider
from flowwright_extensions.cua import cua_actions, cua_driver, cua_provider

root = Path(flowwright_extensions.__file__).resolve().parent
assert "site-packages" in str(root), root
assert DEFAULT_EXTENSION_ROOT.resolve() == root, (DEFAULT_EXTENSION_ROOT, root)
with tempfile.TemporaryDirectory() as temporary:
    workspace_root = Path(temporary)
    (workspace_root / "flows").mkdir()
    workspace_path = workspace_root / "workspace.json"
    workspace_path.write_text(json.dumps({
        "schema": "flowwright.workspace/v1",
        "roots": ["flows"],
        "extensions": {},
    }), encoding="utf-8")
    workspace = load_workspace(workspace_path)
    sources = load_action_sources(workspace_path)
assert {path.name for path in workspace.extension_files} == {
    "browser.extension.json", "cua.extension.json",
}, workspace.extension_files
assert set(workspace.provider_descriptors) == {"browser", "cua"}
assert "browser.goto" in workspace.catalog.actions
assert "cua.click" in workspace.catalog.actions
assert {source["module"] for source in sources} == {
    "flowwright_extensions.browser.browser_actions",
    "flowwright_extensions.cua.cua_actions",
}
for relative in (
    "browser/browser.extension.json",
    "browser/browser.provider.json",
    "browser/browser.actions.json",
    "cua/cua.extension.json",
    "cua/cua.provider.json",
    "cua/cua.actions.json",
):
    assert (root / relative).is_file(), relative
browser_registry = browser_actions.create_registry()
assert browser_registry.registry_version == "flowwright-extensions-browser-1"
assert len(browser_registry.names()) == 14
cua_registry = cua_actions.create_registry()
assert cua_registry.registry_version == "flowwright-extensions-cua-1"
assert len(cua_registry.names()) == 26
assert browser_provider.BrowserProvider().capabilities
assert cua_provider.CuaProvider().capabilities
assert cua_driver.CuaSession
print(flowwright_extensions.__version__)
print(root)
"""
        output = run([str(python), "-c", probe], cwd=root).splitlines()
        if output[0] != EXPECTED_VERSION:
            raise SystemExit(f"installed version mismatch: {output[0]!r}")
        if "site-packages" not in output[1]:
            raise SystemExit(f"flowwright_extensions was not loaded from the wheel: {output[1]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", nargs="?", help="Wheel file or a directory containing one")
    parser.add_argument("--core-wheel", help="Flowwright core wheel (defaults to a sibling)")
    args = parser.parse_args(argv)
    wheel = find_wheel(args.wheel)
    core_wheel = (
        Path(args.core_wheel).resolve() if args.core_wheel else find_core_wheel(wheel)
    )
    if not core_wheel.is_file():
        raise SystemExit(f"core wheel not found: {core_wheel}")
    version = inspect_wheel(wheel)
    install_and_run(wheel, core_wheel)
    print(f"extension wheel check passed: {wheel.name} (flowwright-extensions {version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
