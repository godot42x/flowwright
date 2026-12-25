"""Adapter SDK helpers: provider contract checks, conformance tests and a starter template.

The core package never imports project code. Adapters depend on this module to prove their
provider matches its descriptor and to scaffold a workspace-ready adapter directory.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .descriptor import ProviderDescriptor, SCHEMA as PROVIDER_SCHEMA
from .errors import ConfigurationError, UsageError
from .api import API_VERSION
from .fmt import serialize_document

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def check_provider_contract(
    provider: Any,
    descriptor: ProviderDescriptor,
    *,
    sample_target: Any = None,
) -> list[str]:
    """Return contract violations between a provider instance and its descriptor."""
    failures: list[str] = []
    for method in ("build", "setup", "open", "close"):
        if not callable(getattr(provider, method, None)):
            failures.append(f"provider {descriptor.id!r} has no callable {method} method")
    capabilities = getattr(provider, "capabilities", None)
    if capabilities is None:
        failures.append(f"provider {descriptor.id!r} exposes no capabilities set")
    else:
        missing = set(descriptor.capabilities) - set(capabilities)
        if missing:
            failures.append(
                f"provider {descriptor.id!r} is missing descriptor capabilities {sorted(missing)!r}"
            )
    if sample_target is not None:
        failures.extend(
            f"sample target rejected: {message}"
            for message in descriptor.validate_target(sample_target)
        )
    return failures


class ProviderConformanceMixin:
    """Reusable mixin for one adapter provider + descriptor pair.

    Combine with `unittest.TestCase` in the adapter test module.
    """

    provider_factory: Callable[[], Any]
    provider_descriptor_path: Path
    sample_target: Any = None

    def _descriptor(self) -> ProviderDescriptor:
        return ProviderDescriptor.load(self.provider_descriptor_path)

    def test_descriptor_is_valid_and_matches_the_provider(self):
        descriptor = self._descriptor()
        provider = self.provider_factory()
        failures = check_provider_contract(provider, descriptor, sample_target=self.sample_target)
        self.assertEqual(failures, [])

    def test_descriptor_rejects_wrong_provider_id(self):
        descriptor = self._descriptor()
        with self.assertRaises(ConfigurationError):
            ProviderDescriptor.load(self.provider_descriptor_path, expected_id="not-" + descriptor.id)

    def test_descriptor_api_declaration_is_compatible(self):
        from flowwright.api import check_api_compatibility

        descriptor = self._descriptor()
        self.assertIsNone(
            check_api_compatibility(descriptor.api_version, descriptor.min_api_version)
        )


def _template_files(adapter_id: str) -> dict[str, str]:
    if not _ID_PATTERN.fullmatch(adapter_id):
        raise UsageError(
            f"adapter id {adapter_id!r} must match {_ID_PATTERN.pattern}"
        )
    token = re.sub(r"[^a-z0-9]+", "_", adapter_id)
    descriptor = {
        "$schema": "https://flowwright.dev/schema/provider/v1",
        "schema": PROVIDER_SCHEMA,
        "id": adapter_id,
        "title": f"{adapter_id} adapter",
        "description": "Generated Flowwright adapter template; describe this provider and edit the target schema.",
        "api_version": API_VERSION,
        "capabilities": [token],
        "target": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "endpoint": {"type": "string", "minLength": 1},
            },
        },
    }
    action_name = token + ".echo"
    flow_id = token + ".smoke"
    value_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["value"],
        "properties": {"value": {"type": "string"}},
    }
    actions_snapshot = {
        "schema": "flowwright.actions/v1",
        "registry_version": adapter_id + "-1",
        "actions": [{
            "name": action_name,
            "args": value_schema,
            "effects": [],
            "danger": "none",
            "result": value_schema,
            "description": "Echo args.value back to the Flow as a starter Action.",
        }],
    }
    workspace = {
        "schema": "flowwright.workspace/v1",
        "roots": ["flows"],
        "actions": [{
            "manifest": "actions.json",
            "path": ".",
            "module": "actions",
            "factory": "create_registry",
        }],
        "providers": [{
            "id": adapter_id,
            "descriptor": f"{adapter_id}.provider.json",
            "path": ".",
            "module": "provider",
            "factory": "create_provider",
        }],
        "suites": ["suites/*.suite.json"],
        "artifact_root": "artifacts",
    }
    flow = {
        "schema": "flowwright.flow/v1",
        "id": flow_id,
        "title": f"{adapter_id} smoke flow",
        "run": {
            "provider": adapter_id,
            "target": {"endpoint": "local"},
            "requirements": [token],
        },
        "inputs": value_schema,
        "steps": [{
            "call": action_name,
            "args": {"value": "${inputs.value}"},
            "bind": "result",
            "assert": {
                "value": "${result.value}",
                "eq": "${inputs.value}",
                "message": "generated adapter echo returns the input",
            },
        }],
    }
    suite = {
        "schema": "flowwright.suite/v1",
        "id": f"{adapter_id}.smoke",
        "title": f"{adapter_id} generated smoke test plan",
        "tags": ["smoke"],
        "flows": [flow_id],
        "axes": [{"name": "value", "values": ["hello", "world"]}],
        "defaults": {"timeout_s": 30},
        "variables": {"value": "fallback"},
        "environment": {"FLOWWRIGHT_ADAPTER_TEMPLATE": adapter_id},
    }
    readme = f"""# {adapter_id} Flowwright adapter

Generated by `flowwright adapter-template`. The directory is a minimal runnable Flowwright
workspace: edit these files in place for an adapter starter, or copy them into a project
and merge `workspace.fragment.json` into the project's existing workspace.

## Files

- `{adapter_id}.provider.json` — provider descriptor (`flowwright.provider/v1`): target
  schema, capabilities, factory options and `api_version` compatibility declaration
  (add `min_api_version` when supporting an older API range; omit both only for legacy
  adapters that do not depend on a specific Flowwright API version).
- `provider.py` — `BaseProvider` lifecycle hooks (`setup`/`open`/`close`).
- `actions.py` — project `ActionRegistry`; keep args/result schemas aligned with lint.
- `actions.json` — committed Action manifest snapshot for the generated `{action_name}`
  Action. Regenerate with `flowwright snapshot` after changing Actions.
- `workspace.json` — standalone workspace used by the quickstart commands below.
- `workspace.fragment.json` — providers/actions entries to merge into an existing workspace.
- `flows/{flow_id}.flow.json` — minimal Flow using the generated provider and Action.
- `suites/smoke.suite.json` — test plan with a `value` input axis and shared variables.
- `test_conformance.py` — `ProviderConformanceMixin` unit coverage for the descriptor.

## Verification path

Run from this directory after installing Flowwright:

```sh
flowwright lint flows --workspace workspace.json
flowwright snapshot --workspace workspace.json --out actions.json --check
flowwright run flows/{flow_id}.flow.json --workspace workspace.json \\
  --input value=hello --artifacts artifacts
flowwright suite suites/smoke.suite.json --workspace workspace.json \\
  --artifacts artifacts --report-dir artifacts/reports
flowwright report artifacts/suite-{adapter_id}.smoke-*/summary.json \\
  --report-dir artifacts/report-check
python -m unittest test_conformance.py
```

The suite expands `{flow_id}` over the `value` axis (`hello`, `world`); suite variables
feed defaults and axis values override them. The `report` command reads the suite
summary emitted by the previous run; pass its exact path when multiple `artifacts/suite-*`
directories exist. Replace the echo Action and provider lifecycle with real project
capabilities, update the descriptor target schema, then rerun
`flowwright snapshot --workspace workspace.json --out actions.json`.

If the adapter is generated inside a larger project, do not overwrite the project's
workspace: merge `workspace.fragment.json` into it and keep `workspace.json` only as a
local smoke harness.

## Host ownership and single-instance conflicts

If the provider drives a long-lived single-instance resource (for example a host process,
daemon or application instance), coordinate access through `flowwright.hosting` instead of
starting or stopping it ad hoc:

- Implement `HostDriver` (`start`, `probe`, `stop`, `attach`, optional `discover`/`detach`)
  and create a `HostManager` with `HostManager.for_scope(...)` or
  `host_registry_directory(...)`. Choose `project` scope for workspace-local isolation or
  `machine` scope for a user-wide registry, and derive keys from canonical resource
  identity so separate checkouts cannot collide or duplicate a host.
- `HostRecord.ownership` is `owned` when this Flowwright manager started the host and
  `external` when an existing host was discovered/adopted. On `HostDriver.discover`,
  return `HostDiscovery(pid, data, adoptable=True)` to attach to an existing compatible
  instance; return `adoptable=False` when the occupied instance cannot be shared so
  `HostManager` raises `HostConflictError` (`key`/`pid`/`reason`) before any new process
  starts. Never bypass that error by killing the occupant.
- Disposing a lease (`release(keep_alive=False)`, `stop`, idle/expired `sweep`, or
  replacement) calls `driver.detach(record)` for `external` records and `driver.stop` only
  for `owned` records. An external instance stays alive and unmodified unless its own
  owner stops it. Configure lease/idle TTLs in `acquire(...)` and keep business reset
  inside Flow steps.
- Document the adapter's host key, target/spec fingerprint, ownership expectation and
  conflict behavior in the project README so operators know whether Flowwright owns the
  instance or merely attaches to it.
"""
    return {
        f"{adapter_id}.provider.json": json.dumps(descriptor, indent=2, ensure_ascii=False) + "\n",
        "actions.json": json.dumps(actions_snapshot, indent=2, ensure_ascii=False) + "\n",
        "workspace.json": json.dumps(workspace, indent=2, ensure_ascii=False) + "\n",
        f"flows/{flow_id}.flow.json": serialize_document(flow, "json"),
        "suites/smoke.suite.json": json.dumps(suite, indent=2, ensure_ascii=False) + "\n",
        "provider.py": (
            '"""Adapter provider generated by `flowwright adapter-template`."""\n\n'
            "from __future__ import annotations\n\n"
            "from typing import Any, Mapping\n\n"
            "from flowwright.provider import BaseProvider, CloseOutcome\n\n\n"
            "class AdapterProvider(BaseProvider):\n"
            f"    capabilities = frozenset({{{token!r}}})\n\n"
            "    def __init__(self, options: Mapping[str, Any] | None = None) -> None:\n"
            "        self.options = dict(options or {})\n\n"
            "    def setup(self, run: Mapping[str, Any]) -> None:\n"
            "        target = dict(run.get('target', {}))\n"
            "        # Validate or prepare resources needed by the target before open().\n"
            "        endpoint = target.get('endpoint')\n"
            "        self.endpoint = endpoint if isinstance(endpoint, str) else ''\n\n"
            "    def open(self, run: Mapping[str, Any]) -> Any:\n"
            "        return {'endpoint': getattr(self, 'endpoint', None)}\n\n"
            "    def close(self, session: Any) -> CloseOutcome:\n"
            "        return CloseOutcome(True)\n\n\n"
            "def create_provider(options: Mapping[str, Any] | None = None) -> AdapterProvider:\n"
            "    return AdapterProvider(options)\n"
        ),
        "actions.py": (
            '"""Adapter Actions generated by `flowwright adapter-template`."""\n\n'
            "from __future__ import annotations\n\n"
            "from typing import Any\n\n"
            "from flowwright.actions import ActionContext, ActionRegistry\n\n\n"
            "def echo(context: ActionContext, args: dict[str, Any]) -> dict[str, Any]:\n"
            "    return {'value': args.get('value')}\n\n\n"
            "def create_registry(options: Any = None) -> ActionRegistry:\n"
            f"    registry = ActionRegistry({adapter_id + '-1'!r})\n"
            f"    registry.register({token + '.echo'!r}, echo,\n"
            "        description='Echo args.value back to the Flow as a starter Action.',\n"
            "        args_schema={\n"
            "            'type': 'object', 'additionalProperties': False,\n"
            "            'required': ['value'],\n"
            "            'properties': {'value': {'type': 'string'}},\n"
            "        },\n"
            "        result_schema={\n"
            "            'type': 'object', 'additionalProperties': False,\n"
            "            'required': ['value'],\n"
            "            'properties': {'value': {'type': 'string'}},\n"
            "        },\n"
            "    )\n"
            "    return registry\n"
        ),
        "test_conformance.py": (
            '"""Run with the project\'s test runner; proves the provider matches its descriptor."""\n\n'
            "from __future__ import annotations\n\n"
            "import unittest\n"
            "from pathlib import Path\n\n"
            "from flowwright.sdk import ProviderConformanceMixin\n"
            "from provider import create_provider\n\n\n"
            "class AdapterConformance(ProviderConformanceMixin, unittest.TestCase):\n"
            "    provider_factory = staticmethod(create_provider)\n"
            "    provider_descriptor_path = Path(__file__).with_name("
            f"{adapter_id + '.provider.json'!r})\n"
            "    sample_target = {'endpoint': 'local'}\n"
        ),
        "workspace.fragment.json": json.dumps({
            "providers": [{
                "id": adapter_id,
                "descriptor": f"{adapter_id}.provider.json",
                "path": ".",
                "module": "provider",
                "factory": "create_provider",
            }],
            "actions": [{
                "manifest": "actions.json",
                "path": ".",
                "module": "actions",
                "factory": "create_registry",
            }],
        }, indent=2, ensure_ascii=False) + "\n",
        "README.md": readme,
    }


def write_adapter_template(destination: Path, adapter_id: str) -> list[Path]:
    destination = Path(destination)
    files = _template_files(adapter_id)
    if destination.exists() and destination.is_dir() and any(destination.iterdir()):
        raise UsageError(f"destination {destination} is not empty")
    destination.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for relative, content in files.items():
        path = destination / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append(path)
    return written
