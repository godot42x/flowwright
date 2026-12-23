#!/usr/bin/env python3
"""Wheel-only external project gate: install wheels and run the adapter starter path."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> str:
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


def find_wheel(dist: Path, pattern: str, label: str) -> Path:
    wheels = sorted(dist.glob(pattern))
    if len(wheels) != 1:
        raise SystemExit(f"expected one {label} wheel in {dist}, found {len(wheels)}")
    return wheels[0].resolve()


def venv_python(environment: Path) -> Path:
    if os.name == "nt":
        return environment / "Scripts" / "python.exe"
    return environment / "bin" / "python"


def copy_yaml_dependency(python: Path, venv_site: Path) -> None:
    try:
        import yaml
    except ImportError as error:
        raise SystemExit(
            "external project gate needs PyYAML in the gate runner environment"
        ) from error
    package_dir = Path(yaml.__file__).resolve().parent
    shutil.copytree(
        package_dir,
        venv_site / "yaml",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    sibling = package_dir.parent / "_yaml"
    if sibling.is_dir():
        shutil.copytree(
            sibling,
            venv_site / "_yaml",
            ignore=shutil.ignore_patterns("__pycache__"),
        )


def clean_env() -> dict[str, str]:
    environment = dict(os.environ)
    for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    return environment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", nargs="?", default="dist", help="directory with both wheels")
    args = parser.parse_args(argv)
    dist = Path(args.dist).resolve()
    if not dist.is_dir():
        raise SystemExit(f"wheel directory not found: {dist}")
    core_wheel = find_wheel(dist, "flowwright-*.whl", "core")
    extension_wheel = find_wheel(dist, "flowwright_extensions-*.whl", "extension")

    base = "/tmp" if os.name != "nt" and Path("/tmp").is_dir() else None
    with tempfile.TemporaryDirectory(prefix="flowwright-external-", dir=base) as temporary:
        root = Path(temporary)
        environment_dir = root / "venv"
        venv.EnvBuilder(with_pip=False, symlinks=(os.name != "nt")).create(environment_dir)
        python = venv_python(environment_dir)
        run([str(python), "-m", "ensurepip", "--upgrade", "--default-pip"])
        run([
            str(python),
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            str(core_wheel),
            str(extension_wheel),
        ])
        site_output = run([
            str(python),
            "-c",
            "import site; print(site.getsitepackages()[0])",
        ]).strip()
        venv_site = Path(site_output.splitlines()[0])
        copy_yaml_dependency(python, venv_site)

        env = clean_env()
        probe = """
import json
import tempfile
from pathlib import Path

import flowwright
import flowwright_extensions
from flowwright import API_VERSION
from flowwright.workspace import load_workspace

core_path = Path(flowwright.__file__).resolve()
extension_path = Path(flowwright_extensions.__file__).resolve()
assert "site-packages" in str(core_path), core_path
assert "site-packages" in str(extension_path), extension_path
with tempfile.TemporaryDirectory() as temporary:
    workspace_root = Path(temporary)
    (workspace_root / "flows").mkdir()
    workspace_path = workspace_root / "workspace.json"
    workspace_path.write_text(json.dumps({
        "schema": "flowwright.workspace/v1",
        "roots": ["flows"],
        "extensions": {},
    }), encoding="utf-8")
    loaded = load_workspace(workspace_path)
assert {"browser", "cua"} <= set(loaded.provider_descriptors)
assert {"browser.extension.json", "cua.extension.json"} <= {
    path.name for path in loaded.extension_files
}
assert API_VERSION
print(core_path)
print(extension_path)
print(API_VERSION)
"""
        probe_output = run([str(python), "-c", probe], cwd=root, env=env).splitlines()
        if len(probe_output) != 3 or str(ROOT) in "\n".join(probe_output):
            raise SystemExit(f"wheels imported outside an isolated site-packages:\n{probe_output}")

        script = environment_dir / ("Scripts" if os.name == "nt" else "bin") / (
            "flowwright.exe" if os.name == "nt" else "flowwright"
        )
        project = root / "external-project"
        project.mkdir()
        run(
            [str(script), "adapter-template", "adapter", "--id", "wheel-demo"],
            cwd=project,
            env=env,
        )
        adapter = project / "adapter"
        run([str(script), "lint", "flows", "--workspace", "workspace.json"], cwd=adapter, env=env)
        run(
            [
                str(script),
                "snapshot",
                "--workspace",
                "workspace.json",
                "--out",
                "actions.json",
                "--check",
            ],
            cwd=adapter,
            env=env,
        )
        run_output = run(
            [
                str(script),
                "run",
                "flows/wheel_demo.smoke.flow.json",
                "--workspace",
                "workspace.json",
                "--input",
                "value=hello",
                "--artifacts",
                "artifacts",
            ],
            cwd=adapter,
            env=env,
        )
        if json.loads(run_output).get("status") != "passed":
            raise SystemExit("external project run did not pass")
        suite_output = run(
            [
                str(script),
                "suite",
                "suites/smoke.suite.json",
                "--workspace",
                "workspace.json",
                "--artifacts",
                "artifacts",
                "--report-dir",
                "artifacts/reports",
            ],
            cwd=adapter,
            env=env,
        )
        summary = json.loads(suite_output)
        if summary.get("totals", {}).get("passed") != 2:
            raise SystemExit("external project suite did not pass both axis cells")
        if [entry.get("axis_values") for entry in summary.get("entries", [])] != [
            {"value": "hello"},
            {"value": "world"},
        ]:
            raise SystemExit("external project suite lost axis values")
        report_files = ("junit.xml", "summary.md", "summary.html", "annotations.txt")
        for name in report_files:
            if not (adapter / "artifacts" / "reports" / name).is_file():
                raise SystemExit(f"suite report missing {name}")
        summary_paths = sorted(adapter.glob("artifacts/suite-*/summary.json"))
        if len(summary_paths) != 1:
            raise SystemExit(f"expected one suite summary, found {summary_paths}")
        run(
            [
                str(script),
                "report",
                str(summary_paths[0]),
                "--report-dir",
                "artifacts/report-check",
            ],
            cwd=adapter,
            env=env,
        )
        for name in report_files:
            if not (adapter / "artifacts" / "report-check" / name).is_file():
                raise SystemExit(f"report command missing {name}")
        for root_dir, dirs, files in os.walk(adapter):
            dirs[:] = [name for name in dirs if name != "__pycache__"]
            for name in files:
                if name.endswith((".pyc",)):
                    raise SystemExit(f"unexpected bytecode in external project: {name}")
        assert not (adapter / ".git").exists()
    print(f"external project gate passed: {core_wheel.name}, {extension_wheel.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
