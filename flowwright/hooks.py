"""Commit-time hooks distributed with the core package.

The staged-Flow description hook is project agnostic: it reads the git index of the
checkout, discovers the workspace file, and lints only added or modified Flow blobs
under the workspace roots.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from . import source
from .errors import ConfigurationError, Diagnostic, ExecutionError, InputError
from .lint import lint_files
from .workspace import load_workspace

DEFAULT_WORKSPACE_NAME = "flowwright.workspace.json"


def _git_env(root: Path) -> dict[str, str] | None:
    if Path.cwd().resolve() == root.resolve():
        return None
    return {
        key: value for key, value in os.environ.items()
        if not key.startswith("GIT_")
    }


def _git(root: Path, *arguments: str) -> bytes:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=root,
        capture_output=True,
        check=False,
        env=_git_env(root),
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", "replace").strip()
        raise ExecutionError(f"git {' '.join(arguments)} failed: {detail}")
    return completed.stdout


def repository_root(start: Path | None = None) -> Path:
    cwd = (Path(start) if start is not None else Path.cwd()).resolve()
    completed = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=cwd,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", "replace").strip()
        raise InputError(f"cannot find the git repository root from {cwd}: {detail}")
    text = completed.stdout.decode("utf-8", "replace").rstrip("\r\n")
    if not text:
        raise InputError(f"git rev-parse --show-toplevel returned no path for {cwd}")
    return Path(text).resolve()


def staged_flow_paths(root: Path | None = None) -> list[str]:
    root = (root or repository_root()).resolve()
    raw = _git(root, "diff", "--cached", "--name-status", "-z", "-M", "--diff-filter=ACMRT")
    fields = raw.decode("utf-8", "surrogateescape").split("\0")
    paths: list[str] = []
    index = 0
    while index < len(fields):
        status = fields[index]
        index += 1
        if not status:
            continue
        if status[0] in ("R", "C"):
            if index + 1 >= len(fields):
                break
            destination = fields[index + 1]
            index += 2
            if status.startswith("R") and status[1:] in ("", "100"):
                continue
            path = destination
        else:
            if index >= len(fields):
                break
            path = fields[index]
            index += 1
        if path and source.is_flow_file(Path(path)):
            paths.append(path)
    return sorted(set(paths))


def _staged_text(root: Path, relative: str) -> str:
    data = _git(root, "show", f":{relative}")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ConfigurationError(
            f"{relative}: staged Flow is not UTF-8 ({error})"
        ) from error


def check_staged_flow_descriptions(
    *,
    root: Path | None = None,
    workspace: Path | None = None,
) -> tuple[int, list[Diagnostic]]:
    """Lint staged added/modified Flows under workspace roots with FLOW-035 enabled."""
    root = (Path(root) if root is not None else repository_root()).resolve()
    workspace_path = Path(workspace) if workspace is not None else root / DEFAULT_WORKSPACE_NAME
    if not workspace_path.is_absolute():
        workspace_path = root / workspace_path
    workspace_path = workspace_path.resolve()
    if not workspace_path.is_file():
        raise InputError(
            f"workspace file not found: {workspace_path} "
            "(pass --workspace or place flowwright.workspace.json at the repository root)"
        )
    loaded = load_workspace(workspace_path)
    staged = staged_flow_paths(root)
    relative_paths = [
        relative for relative in staged
        if any(
            (root / relative).resolve().is_relative_to(workspace_root)
            for workspace_root in loaded.roots
        )
    ]
    if not relative_paths:
        return 0, []
    absolute = [root / relative for relative in relative_paths]
    texts = {
        path.resolve(): _staged_text(root, relative)
        for path, relative in zip(absolute, relative_paths)
    }
    provider_targets = {
        provider_id: descriptor.target_schema
        for provider_id, descriptor in loaded.provider_descriptors.items()
    }
    findings = lint_files(
        absolute,
        roots=loaded.roots,
        catalog=loaded.catalog,
        require_step_descriptions=True,
        texts=texts,
        provider_capabilities=loaded.provider_capabilities or None,
        provider_targets=provider_targets or None,
        localization_policy=loaded.localization_policy,
    )
    return len(relative_paths), findings
