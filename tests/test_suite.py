from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from flowwright.cli import execute_suite
from flowwright.errors import ConfigurationError, InputError, UsageError
from flowwright.suite import (
    effective_flow,
    expand,
    load_suite,
    merge_inputs,
    modifier_for,
    resolve_suite,
    select_flows,
    suite_environment,
)

from .test_cli import invoke


def write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


class SuiteModelTests(unittest.TestCase):
    def suite(self, document: dict, name: str = "suite.json"):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / name
        write_json(path, document)
        return load_suite(path)

    def test_schema_and_io_errors_are_reported(self):
        with self.assertRaises(InputError):
            load_suite(Path(tempfile.gettempdir()) / "flowwright-missing-suite.json")
        with self.assertRaises(ConfigurationError):
            self.suite({"schema": "flowwright.suite/v1"})
        with self.assertRaises(ConfigurationError):
            self.suite({
                "schema": "flowwright.suite/v1",
                "flows": ["a"],
                "unknown": True,
            })
        with self.assertRaises(ConfigurationError):
            self.suite({
                "schema": "flowwright.suite/v1",
                "flows": ["a"],
                "environment": {"PORT": 12},
            })

    def test_selection_filters_patterns_metadata_and_tags(self):
        flows = {
            "a.helper": {"id": "a.helper", "steps": []},
            "a.one": {
                "id": "a.one", "suite": "engine", "tags": ["smoke", "ui"],
                "run": {"provider": "fake"}, "steps": [],
            },
            "a.two": {
                "id": "a.two", "suite": "engine", "tags": ["slow"],
                "run": {"provider": "fake"}, "steps": [],
            },
            "b.three": {
                "id": "b.three", "suite": "web", "tags": ["smoke"],
                "run": {"provider": "fake"}, "steps": [],
            },
        }
        suite = self.suite({
            "schema": "flowwright.suite/v1",
            "flows": ["a.*"],
            "exclude": ["*.two"],
            "flow_tags": ["smoke"],
        })
        self.assertEqual(select_flows(suite, flows), ["a.one"])

        suite = self.suite({
            "schema": "flowwright.suite/v1",
            "flows": ["a.*"],
            "flow_suite": "engine",
        })
        self.assertEqual(select_flows(suite, flows), ["a.one", "a.two"])

        plan = resolve_suite(self.suite({
            "schema": "flowwright.suite/v1",
            "flows": ["a.one"],
            "setup": ["a.two"],
            "teardown": ["a.two"],
        }), flows)
        self.assertEqual(plan.flows, ("a.one",))
        self.assertEqual(plan.setup, ("a.two",))
        self.assertEqual(plan.teardown, ("a.two",))

    def test_selection_errors_cover_empty_missing_and_reusable_flows(self):
        flows = {
            "a.one": {"id": "a.one", "run": {"provider": "fake"}, "steps": []},
            "a.helper": {"id": "a.helper", "steps": []},
        }
        with self.assertRaises(ConfigurationError):
            resolve_suite(self.suite({
                "schema": "flowwright.suite/v1", "flows": ["missing.*"],
            }), flows)
        with self.assertRaises(ConfigurationError):
            resolve_suite(self.suite({
                "schema": "flowwright.suite/v1", "flows": ["a.*"], "exclude": ["a.*"],
            }), flows)
        with self.assertRaises(ConfigurationError):
            resolve_suite(self.suite({
                "schema": "flowwright.suite/v1", "flows": ["a.helper"],
            }), flows)
        with self.assertRaises(ConfigurationError):
            resolve_suite(self.suite({
                "schema": "flowwright.suite/v1", "flows": ["a.one"], "setup": ["nope"],
            }), flows)

    def test_defaults_merge_target_and_fill_missing_run_fields(self):
        suite = self.suite({
            "schema": "flowwright.suite/v1",
            "flows": ["a"],
            "defaults": {
                "provider": "log",
                "target": {"project": "base", "mode": "editor"},
                "timeout_s": 5,
            },
        })
        effective = effective_flow(suite, {
            "schema": "flowwright.flow/v1",
            "id": "a",
            "run": {"target": {"project": "flow", "mode": "headless"}, "timeout_s": 2},
            "steps": [],
        }, "a")
        self.assertEqual(effective["run"]["provider"], "log")
        self.assertEqual(effective["run"]["timeout_s"], 2)
        self.assertEqual(
            effective["run"]["target"],
            {"project": "flow", "mode": "headless"},
        )
        effective = effective_flow(suite, {
            "schema": "flowwright.flow/v1",
            "id": "a",
            "run": {},
            "steps": [],
        }, "a")
        self.assertEqual(effective["run"]["timeout_s"], 5)
        self.assertEqual(
            effective["run"]["target"],
            {"project": "base", "mode": "editor"},
        )
        with self.assertRaises(ConfigurationError):
            effective_flow(self.suite({
                "schema": "flowwright.suite/v1", "flows": ["a"],
            }), {"schema": "flowwright.flow/v1", "id": "a", "run": {}, "steps": []}, "a")
        reusable = effective_flow(
            suite,
            {"schema": "flowwright.flow/v1", "id": "a", "steps": []},
            "a",
        )
        self.assertEqual(reusable["run"], {
            "provider": "log",
            "timeout_s": 5,
            "target": {"project": "base", "mode": "editor"},
        })
        with self.assertRaises(ConfigurationError):
            effective_flow(
                self.suite({"schema": "flowwright.suite/v1", "flows": ["a"]}),
                {"schema": "flowwright.flow/v1", "id": "a", "steps": []},
                "a",
            )

    def test_axes_schema_expansion_order_and_modifiers_by_cell(self):
        flows = {
            "a": {"id": "a", "run": {"provider": "fake"}, "steps": []},
            "b": {"id": "b", "run": {"provider": "fake"}, "steps": []},
        }
        suite = self.suite({
            "schema": "flowwright.suite/v1",
            "flows": ["a", "b"],
            "axes": [
                {"name": "lang", "values": ["py", "cpp"]},
                {"name": "mode", "values": ["fast"]},
            ],
            "skip": ["a#1", "b#2"],
        })
        self.assertEqual(suite.axes, (
            {"name": "lang", "values": ["py", "cpp"]},
            {"name": "mode", "values": ["fast"]},
        ))
        cases = expand(suite, flows)
        self.assertEqual(
            [(case.id, case.index, case.flow_id, case.axis_values) for case in cases],
            [
                ("a#0", 0, "a", {"lang": "py", "mode": "fast"}),
                ("a#1", 1, "a", {"lang": "cpp", "mode": "fast"}),
                ("b#2", 2, "b", {"lang": "py", "mode": "fast"}),
                ("b#3", 3, "b", {"lang": "cpp", "mode": "fast"}),
            ],
        )
        filtered = expand(suite, flows, flow_ids=["b"])
        self.assertEqual([case.id for case in filtered], ["b#0", "b#1"])
        self.assertEqual(modifier_for(suite, "a"), None)
        self.assertEqual(modifier_for(suite, "a#0"), None)
        self.assertEqual(modifier_for(suite, "a", "a#1"), "skip")
        self.assertEqual(modifier_for(suite, "b", "b#2"), "skip")

        plain = self.suite({
            "schema": "flowwright.suite/v1",
            "flows": ["a", "b"],
        })
        self.assertEqual(
            [(case.id, case.axis_values) for case in expand(plain, flows)],
            [("a", {}), ("b", {})],
        )
        with self.assertRaises(ConfigurationError):
            self.suite({
                "schema": "flowwright.suite/v1",
                "flows": ["a"],
                "axes": [
                    {"name": "lang", "values": ["py"]},
                    {"name": "lang", "values": ["cpp"]},
                ],
            })
        with self.assertRaises(ConfigurationError):
            self.suite({
                "schema": "flowwright.suite/v1",
                "flows": ["a"],
                "axes": [{"name": "lang", "values": []}],
            })

    def test_inputs_modifiers_and_environment_restore(self):
        suite = self.suite({
            "schema": "flowwright.suite/v1",
            "flows": ["a"],
            "variables": {"shared": 1, "override": "suite"},
            "environment": {"FLOWWRIGHT_SUITE_ENV_TEST": "on"},
            "skip": ["a.skip"],
            "xfail": ["a.xfail"],
            "quarantine": ["a.flaky"],
        })
        self.assertEqual(
            merge_inputs(suite, {"override": "cli", "extra": True}),
            {"shared": 1, "override": "cli", "extra": True},
        )
        self.assertEqual(modifier_for(suite, "a.skip"), "skip")
        self.assertEqual(modifier_for(suite, "a.xfail"), "xfail")
        self.assertEqual(modifier_for(suite, "a.flaky"), "quarantine")
        self.assertIsNone(modifier_for(suite, "a.pass"))

        before = os.environ.get("FLOWWRIGHT_SUITE_ENV_TEST")
        with suite_environment(suite.environment):
            self.assertEqual(os.environ["FLOWWRIGHT_SUITE_ENV_TEST"], "on")
        self.assertEqual(os.environ.get("FLOWWRIGHT_SUITE_ENV_TEST"), before)


class SuiteExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for name in ("suite_test_actions", "suite_test_provider"):
            sys.modules.pop(name, None)
        project = self.root / "project"
        project.mkdir()
        (project / "suite_test_actions.py").write_text(
            "import json\n"
            "import os\n"
            "from flowwright.actions import ActionRegistry\n"
            "from flowwright.errors import ActionError\n"
            "def create_registry(options=None):\n"
            "    registry = ActionRegistry('suite-test-1')\n"
            "    def noop(context, args):\n"
            "        value = args.get('value')\n"
            "        path = os.environ.get('SUITE_ACTION_LOG')\n"
            "        if path:\n"
            "            with open(path, 'a', encoding='utf-8') as stream:\n"
            "                stream.write(json.dumps({\n"
            "                    'flow': context.flow_id, 'value': value,\n"
            "                    'env': os.environ.get('SUITE_TEST_ENV'),\n"
            "                }) + '\\n')\n"
            "        return value\n"
            "    registry.register('project.noop', noop)\n"
            "    def flaky(context, args):\n"
            "        path = os.environ.get('SUITE_FLAKY_FILE')\n"
            "        count = 0\n"
            "        if path and os.path.exists(path):\n"
            "            with open(path, encoding='utf-8') as stream:\n"
            "                count = int(stream.read().strip() or '0')\n"
            "        count += 1\n"
            "        if path:\n"
            "            with open(path, 'w', encoding='utf-8') as stream:\n"
            "                stream.write(str(count))\n"
            "        if count < int(args.get('pass_on', 2)):\n"
            "            raise ActionError('assertion', args.get('message', 'flaky failure'))\n"
            "        return args.get('value')\n"
            "    registry.register('project.flaky', flaky)\n"
            "    return registry\n",
            encoding="utf-8",
        )
        (project / "suite_test_provider.py").write_text(
            "import json\n"
            "import os\n"
            "from flowwright.provider import BaseProvider, CloseOutcome\n"
            "def _log(row):\n"
            "    path = os.environ.get('SUITE_PROVIDER_LOG')\n"
            "    if path:\n"
            "        with open(path, 'a', encoding='utf-8') as stream:\n"
            "            stream.write(json.dumps(row, sort_keys=True) + '\\n')\n"
            "class LoggingProvider(BaseProvider):\n"
            "    def open(self, run):\n"
            "        _log({'event': 'open', 'run': dict(run)})\n"
            "        return {'opened': True}\n"
            "    def close(self, session):\n"
            "        _log({'event': 'close'})\n"
            "        return CloseOutcome(True)\n"
            "def create_provider(options=None):\n"
            "    return LoggingProvider()\n",
            encoding="utf-8",
        )
        write_json(self.root / "actions.json", {
            "schema": "flowwright.actions/v1",
            "registry_version": "suite-test-1",
            "actions": [{
                "name": "project.noop",
                "args": {"type": "object"},
                "effects": [],
                "danger": "none",
            }, {
                "name": "project.flaky",
                "args": {"type": "object"},
                "effects": [],
                "danger": "none",
            }],
        })
        write_json(self.root / "workspace.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{
                "manifest": "actions.json",
                "path": "project",
                "module": "suite_test_actions",
                "factory": "create_registry",
            }],
            "providers": [{
                "id": "log",
                "path": "project",
                "module": "suite_test_provider",
                "factory": "create_provider",
            }],
            "artifact_root": "evidence",
        })
        self.workspace = str(self.root / "workspace.json")
        self.write_flow("suite.setup", "project.noop", "setup")
        self.write_flow(
            "suite.pass", "project.noop", "${inputs.marker}",
            expected="shared", message="shared variables reach the Flow",
            tags=["smoke", "fast"], suite="engine",
        )
        self.write_flow(
            "suite.xfail", "project.noop", "x",
            expected="expected", message="known failure",
        )
        self.write_flow(
            "suite.quarantine", "project.noop", "q",
            expected="expected", message="quarantined failure",
            tags=["slow"], suite="app",
        )
        self.write_flow("suite.skip", "project.noop", "skip")
        self.write_flow("suite.teardown", "project.noop", "teardown")
        self.write_flow("suite.xpass", "project.noop", "pass", expected="pass")
        self.write_flow(
            "suite.setup.fail", "project.noop", "setup-fail",
            expected="never", message="setup failed",
        )
        self.write_flow(
            "suite.default", "project.noop", "default",
            expected="default", run={"target": {"project": "flow-project"}},
        )
        self.write_flow(
            "suite.input", "project.noop", "${inputs.extra}",
            expected="cli", extra=True,
        )

    def write_flow(self, flow_id, action, value, *, expected=None, message="assertion failed",
                   run=None, tags=None, suite=None, extra=False) -> None:
        step = {"call": action, "args": {"value": value}, "bind": "value"}
        if expected is not None:
            step["assert"] = {
                "value": "${value}", "eq": expected, "message": message,
            }
        document = {
            "schema": "flowwright.flow/v1",
            "id": flow_id,
            "run": run if run is not None else {"provider": "log"},
            "steps": [step],
        }
        if tags is not None:
            document["tags"] = tags
        if suite is not None:
            document["suite"] = suite
        write_json(self.root / "flows" / f"{flow_id}.flow.json", document)

    def write_suite(self, name: str, **fields):
        document = {
            "schema": "flowwright.suite/v1",
            "id": name,
            "environment": {
                "SUITE_PROVIDER_LOG": str(self.root / f"{name}-provider.jsonl"),
                "SUITE_ACTION_LOG": str(self.root / f"{name}-action.jsonl"),
            },
        }
        document.update(fields)
        path = self.root / f"{name}.suite.json"
        write_json(path, document)
        return path

    def provider_log(self, name: str) -> list[dict]:
        return read_jsonl(self.root / f"{name}-provider.jsonl")

    def action_log(self, name: str) -> list[dict]:
        return read_jsonl(self.root / f"{name}-action.jsonl")

    def test_suite_runs_lifecycle_modifiers_and_shared_values(self):
        suite = self.write_suite(
            "main",
            title="Main suite",
            tags=["smoke", "local"],
            flows=["suite.*"],
            exclude=[
                "suite.setup", "suite.teardown", "suite.setup.fail",
                "suite.xpass", "suite.default", "suite.input",
            ],
            defaults={"target": {"project": "base", "mode": "headless"}, "timeout_s": 12},
            variables={"marker": "shared"},
            setup=["suite.setup"],
            teardown=["suite.teardown"],
            skip=["suite.skip"],
            xfail=["suite.xfail"],
            quarantine=["suite.quarantine"],
        )
        before_provider = os.environ.get("SUITE_PROVIDER_LOG")
        before_action = os.environ.get("SUITE_ACTION_LOG")
        summary = execute_suite(self.workspace, suite, artifacts=self.root / "main-artifacts")
        self.assertEqual(os.environ.get("SUITE_PROVIDER_LOG"), before_provider)
        self.assertEqual(os.environ.get("SUITE_ACTION_LOG"), before_action)

        self.assertEqual(summary["schema"], "flowwright.suite-summary/v1")
        self.assertEqual(summary["suite"], {
            "id": "main", "title": "Main suite", "tags": ["smoke", "local"],
        })
        self.assertEqual(
            summary["flows"],
            ["suite.pass", "suite.quarantine", "suite.skip", "suite.xfail"],
        )
        self.assertEqual(summary["setup"], ["suite.setup"])
        self.assertEqual(summary["teardown"], ["suite.teardown"])
        entries = summary["entries"]
        self.assertEqual([entry["role"] for entry in entries], [
            "setup", "flow", "flow", "flow", "flow", "teardown",
        ])
        self.assertEqual([entry["id"] for entry in entries], [
            "suite.setup", "suite.pass", "suite.quarantine",
            "suite.skip", "suite.xfail", "suite.teardown",
        ])
        self.assertEqual([entry["status"] for entry in entries], [
            "passed", "passed", "quarantined", "skipped", "xfailed", "passed",
        ])
        self.assertEqual([entry["exit_code"] for entry in entries], [0, 0, 0, 0, 0, 0])
        self.assertEqual([entry["modifier"] for entry in entries], [
            None, None, "quarantine", "skip", "xfail", None,
        ])
        self.assertEqual(entries[3]["flow_status"], "skipped")
        self.assertIsNone(entries[3]["artifacts"])
        self.assertEqual(entries[2]["flow_status"], "failed")
        self.assertEqual(entries[2]["flow_exit_code"], 1)
        self.assertEqual(entries[2]["reason"], "quarantined failure")
        self.assertEqual(entries[4]["flow_status"], "failed")
        self.assertEqual(entries[4]["flow_exit_code"], 1)
        self.assertEqual(entries[4]["reason"], "expected failure")
        self.assertEqual(summary["totals"], {
            "entries": 6,
            "passed": 3,
            "failed": 0,
            "error": 0,
            "skipped": 1,
            "xfailed": 1,
            "xpassed": 0,
            "quarantined": 1,
            "flaky": 0,
        })
        self.assertEqual(summary["exit_code"], 0)

        suite_dir = Path(summary["artifacts"])
        written = json.loads((suite_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(written, summary)
        artifacts = [
            Path(entry["artifacts"]) for entry in entries if entry["artifacts"] is not None
        ]
        self.assertEqual(len(set(artifacts)), 5)
        for directory in artifacts:
            for name in ("manifest.json", "trace.jsonl", "outcome.json"):
                self.assertTrue((directory / name).is_file(), directory / name)
        for entry, expected_role in ((entries[0], "setup"), (entries[1], "flow")):
            manifest = json.loads(
                (Path(entry["artifacts"]) / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["suite"], {"id": "main", "role": expected_role})

        provider = self.provider_log("main")
        opens = [row for row in provider if row["event"] == "open"]
        closes = [row for row in provider if row["event"] == "close"]
        self.assertEqual(len(opens), 5)
        self.assertEqual(len(closes), 5)
        pass_run = opens[1]["run"]
        self.assertEqual(pass_run["provider"], "log")
        self.assertEqual(pass_run["target"], {"project": "base", "mode": "headless"})
        self.assertEqual(pass_run["timeout_s"], 12)
        actions = self.action_log("main")
        self.assertEqual(
            [(row["flow"], row["value"]) for row in actions],
            [
                ("suite.setup", "setup"),
                ("suite.pass", "shared"),
                ("suite.quarantine", "q"),
                ("suite.xfail", "x"),
                ("suite.teardown", "teardown"),
            ],
        )

    def test_xpass_is_a_failure(self):
        suite = self.write_suite("xpass", flows=["suite.xpass"], xfail=["suite.xpass"])
        summary = execute_suite(self.workspace, suite, artifacts=self.root / "xpass-artifacts")
        self.assertEqual(summary["exit_code"], 1)
        entry = summary["entries"][0]
        self.assertEqual(entry["status"], "xpassed")
        self.assertEqual(entry["exit_code"], 1)
        self.assertEqual(entry["flow_status"], "passed")
        self.assertEqual(entry["modifier"], "xfail")
        self.assertIn("unexpected pass", entry["error"])
        self.assertEqual(summary["totals"]["xpassed"], 1)

    def test_setup_failure_skips_selected_flows_but_runs_teardown(self):
        suite = self.write_suite(
            "setup-fail",
            flows=["suite.pass"],
            variables={"marker": "shared"},
            setup=["suite.setup.fail"],
            teardown=["suite.teardown"],
        )
        summary = execute_suite(
            self.workspace, suite, artifacts=self.root / "setup-fail-artifacts"
        )
        self.assertEqual(summary["exit_code"], 1)
        entries = summary["entries"]
        self.assertEqual([entry["role"] for entry in entries], ["setup", "flow", "teardown"])
        self.assertEqual([entry["status"] for entry in entries], ["failed", "skipped", "passed"])
        self.assertEqual(entries[1]["reason"], "setup failed")
        self.assertIsNone(entries[1]["artifacts"])
        self.assertEqual(summary["totals"]["failed"], 1)
        self.assertEqual(summary["totals"]["skipped"], 1)
        self.assertEqual(summary["totals"]["passed"], 1)
        provider = self.provider_log("setup-fail")
        self.assertEqual(len([row for row in provider if row["event"] == "open"]), 2)
        actions = self.action_log("setup-fail")
        self.assertEqual([row["flow"] for row in actions], ["suite.setup.fail", "suite.teardown"])

    def test_defaults_fill_missing_provider_and_merge_target(self):
        suite = self.write_suite(
            "defaults",
            flows=["suite.default"],
            defaults={
                "provider": "log",
                "target": {"project": "base", "mode": "headless"},
                "timeout_s": 12,
            },
        )
        summary = execute_suite(
            self.workspace, suite, artifacts=self.root / "defaults-artifacts"
        )
        self.assertEqual(summary["exit_code"], 0, summary)
        opens = [
            row for row in self.provider_log("defaults") if row["event"] == "open"
        ]
        self.assertEqual(len(opens), 1)
        run = opens[0]["run"]
        self.assertEqual(run["provider"], "log")
        self.assertEqual(run["target"], {"project": "flow-project", "mode": "headless"})
        self.assertEqual(run["timeout_s"], 12)

    def test_suite_axes_expand_cases_with_lifecycle_defaults_and_variables(self):
        self.write_flow("suite.axis", "project.noop", "${inputs.lang}-${inputs.marker}")
        suite = self.write_suite(
            "axes",
            flows=["suite.axis"],
            axes=[
                {"name": "lang", "values": ["py", "cpp"]},
                {"name": "mode", "values": ["fast"]},
            ],
            variables={"marker": "vars"},
            environment={
                "SUITE_PROVIDER_LOG": str(self.root / "axes-provider.jsonl"),
                "SUITE_ACTION_LOG": str(self.root / "axes-action.jsonl"),
                "SUITE_TEST_ENV": "axes-env",
            },
            defaults={
                "target": {"project": "base", "mode": "headless"},
                "timeout_s": 12,
            },
            setup=["suite.setup"],
            teardown=["suite.teardown"],
        )
        summary = execute_suite(self.workspace, suite, artifacts=self.root / "axes-artifacts")
        self.assertEqual(summary["exit_code"], 0, summary)
        self.assertEqual(summary["axes"], [
            {"name": "lang", "values": ["py", "cpp"]},
            {"name": "mode", "values": ["fast"]},
        ])
        self.assertEqual(summary["flows"], ["suite.axis"])
        entries = summary["entries"]
        self.assertEqual([entry["role"] for entry in entries], [
            "setup", "flow", "flow", "teardown",
        ])
        self.assertEqual([entry["status"] for entry in entries], ["passed"] * 4)
        self.assertEqual([entry["id"] for entry in entries], [
            "suite.setup", "suite.axis#0", "suite.axis#1", "suite.teardown",
        ])
        self.assertNotIn("axis_values", entries[0])
        self.assertEqual(entries[1]["flow_id"], "suite.axis")
        self.assertEqual(entries[1]["index"], 0)
        self.assertEqual(entries[1]["axis_values"], {"lang": "py", "mode": "fast"})
        self.assertEqual(entries[2]["id"], "suite.axis#1")
        self.assertEqual(entries[2]["index"], 1)
        self.assertEqual(entries[2]["axis_values"], {"lang": "cpp", "mode": "fast"})
        self.assertEqual(summary["totals"], {
            "entries": 4,
            "passed": 4,
            "failed": 0,
            "error": 0,
            "skipped": 0,
            "xfailed": 0,
            "xpassed": 0,
            "quarantined": 0,
            "flaky": 0,
        })
        actions = self.action_log("axes")
        self.assertEqual(
            [(row["flow"], row["value"], row["env"]) for row in actions],
            [
                ("suite.setup", "setup", "axes-env"),
                ("suite.axis", "py-vars", "axes-env"),
                ("suite.axis", "cpp-vars", "axes-env"),
                ("suite.teardown", "teardown", "axes-env"),
            ],
        )
        opens = [row for row in self.provider_log("axes") if row["event"] == "open"]
        self.assertEqual(len(opens), 4)
        for row in opens[1:3]:
            self.assertEqual(row["run"]["target"], {"project": "base", "mode": "headless"})
            self.assertEqual(row["run"]["timeout_s"], 12)
        manifest = json.loads(
            (Path(entries[1]["artifacts"]) / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            manifest["suite"],
            {
                "id": "axes",
                "role": "flow",
                "cell": "suite.axis#0",
                "axis_values": {"lang": "py", "mode": "fast"},
            },
        )

    def test_suite_axes_modifiers_setup_failure_and_failure_exit_code(self):
        self.write_flow(
            "suite.axis.fail", "project.noop", "${inputs.lang}", expected="py",
        )
        suite = self.write_suite(
            "axismod",
            flows=["suite.axis.fail"],
            axes=[{"name": "lang", "values": ["py", "cpp"]}],
            skip=["suite.axis.fail#1"],
        )
        summary = execute_suite(
            self.workspace, suite, artifacts=self.root / "axismod-artifacts"
        )
        entries = summary["entries"]
        self.assertEqual([entry["id"] for entry in entries], [
            "suite.axis.fail#0", "suite.axis.fail#1",
        ])
        self.assertEqual([entry["status"] for entry in entries], ["passed", "skipped"])
        self.assertEqual([entry["exit_code"] for entry in entries], [0, 0])
        self.assertEqual(entries[1]["modifier"], "skip")
        self.assertEqual(entries[1]["axis_values"], {"lang": "cpp"})
        self.assertEqual(summary["exit_code"], 0)

        failing = self.write_suite(
            "axisfail",
            flows=["suite.axis.fail"],
            axes=[{"name": "lang", "values": ["py", "cpp"]}],
        )
        summary = execute_suite(
            self.workspace, failing, artifacts=self.root / "axisfail-artifacts"
        )
        entries = summary["entries"]
        self.assertEqual([entry["status"] for entry in entries], ["passed", "failed"])
        self.assertEqual([entry["exit_code"] for entry in entries], [0, 1])
        self.assertEqual(entries[1]["axis_values"], {"lang": "cpp"})
        self.assertEqual(summary["exit_code"], 1)
        self.assertEqual(summary["totals"]["failed"], 1)

        setup_fail = self.write_suite(
            "axissetupfail",
            flows=["suite.axis.fail"],
            axes=[{"name": "lang", "values": ["py", "cpp"]}],
            setup=["suite.setup.fail"],
            teardown=["suite.teardown"],
        )
        summary = execute_suite(
            self.workspace, setup_fail, artifacts=self.root / "axissetupfail-artifacts"
        )
        entries = summary["entries"]
        self.assertEqual([entry["role"] for entry in entries], [
            "setup", "flow", "flow", "teardown",
        ])
        self.assertEqual([entry["status"] for entry in entries], [
            "failed", "skipped", "skipped", "passed",
        ])
        self.assertEqual(entries[1]["reason"], "setup failed")
        self.assertEqual(entries[2]["id"], "suite.axis.fail#1")
        self.assertEqual(entries[2]["axis_values"], {"lang": "cpp"})
        self.assertIsNone(entries[2]["artifacts"])
        self.assertEqual(summary["exit_code"], 1)

    def test_suite_axes_cli_filters_before_expansion_and_reports(self):
        self.write_flow("suite.axis", "project.noop", "${inputs.lang}", tags=["smoke"])
        self.write_flow("suite.axis.other", "project.noop", "${inputs.lang}", tags=["other"])
        suite = self.write_suite(
            "axisreport",
            flows=["suite.axis*"],
            axes=[{"name": "lang", "values": ["py", "cpp"]}],
        )
        reports = self.root / "axis-reports"
        code, out, err = invoke([
            "suite", str(suite), "--workspace", self.workspace,
            "--artifacts", str(self.root / "axis-filter-artifacts"),
            "--flow", "suite.axis*", "--tag", "smoke",
            "--report-dir", str(reports),
        ])
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        self.assertEqual(summary["flows"], ["suite.axis"])
        self.assertEqual([entry["id"] for entry in summary["entries"]], [
            "suite.axis#0", "suite.axis#1",
        ])
        self.assertEqual(
            [entry["axis_values"] for entry in summary["entries"]],
            [{"lang": "py"}, {"lang": "cpp"}],
        )
        action_rows = self.action_log("axisreport")
        self.assertEqual(
            [(row["flow"], row["value"]) for row in action_rows],
            [("suite.axis", "py"), ("suite.axis", "cpp")],
        )
        from flowwright.reports import from_suite_summary, render_html, render_junit, render_markdown

        document = from_suite_summary(summary)
        self.assertEqual(document["cases"][0]["name"], "suite.axis#0")
        self.assertEqual(document["cases"][0]["axis_values"], {"lang": "py"})
        junit = render_junit(document)
        markdown = render_markdown(document)
        html_text = render_html(document)
        for text in (junit, markdown, html_text):
            self.assertIn("suite.axis#0", text)
            self.assertIn("axis_values:", text)
        self.assertIn('"lang": "py"', junit)
        self.assertIn('"lang": "py"', markdown)
        self.assertIn("&quot;lang&quot;: &quot;py&quot;", html_text)
        self.assertIn("suite.axis#1", (reports / "junit.xml").read_text(encoding="utf-8"))
        self.assertIn("axis_values:", (reports / "summary.md").read_text(encoding="utf-8"))
        self.assertIn("axis_values:", (reports / "summary.html").read_text(encoding="utf-8"))

    def test_cli_flow_filters_narrow_selected_flows(self):
        suite = self.write_suite(
            "filters",
            flows=["suite.pass", "suite.xfail", "suite.quarantine"],
            variables={"marker": "shared"},
            quarantine=["suite.quarantine"],
        )
        code, out, err = invoke([
            "suite", str(suite), "--workspace", self.workspace,
            "--artifacts", str(self.root / "filter-artifacts"),
            "--flow", "suite.pass", "--tag", "smoke",
        ])
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        self.assertEqual(summary["flows"], ["suite.pass"])
        self.assertEqual([entry["id"] for entry in summary["entries"]], ["suite.pass"])

        code, out, err = invoke([
            "suite", str(suite), "--workspace", self.workspace,
            "--artifacts", str(self.root / "filter-suite-artifacts"),
            "--flow-suite", "app",
        ])
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        self.assertEqual(summary["flows"], ["suite.quarantine"])
        self.assertEqual(summary["entries"][0]["status"], "quarantined")

        code, _out, err = invoke([
            "suite", str(suite), "--workspace", self.workspace,
            "--artifacts", str(self.root / "empty-filter-artifacts"),
            "--tag", "missing-tag",
        ])
        self.assertEqual(code, 2)
        self.assertIn("filters select no Flows", err)

    def test_cli_suite_outputs_summary_and_accepts_inputs(self):
        suite = self.write_suite("cli", flows=["suite.input"])
        artifacts = self.root / "cli-artifacts"
        code, out, err = invoke([
            "suite", str(suite), "--workspace", self.workspace,
            "--artifacts", str(artifacts), "--input", "extra=cli",
        ])
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        self.assertEqual(summary["schema"], "flowwright.suite-summary/v1")
        self.assertEqual(summary["entries"][0]["status"], "passed")
        self.assertTrue((Path(summary["artifacts"]) / "summary.json").is_file())
        self.assertEqual(self.action_log("cli")[0]["value"], "cli")

    def test_suite_repeat_marks_flaky_and_flake_budget_controls_exit_code(self):
        self.write_flow("suite.flaky", "project.flaky", "ok", expected="ok")
        counter = self.root / "flaky-count.txt"
        suite = self.write_suite(
            "flaky",
            flows=["suite.flaky"],
            environment={"SUITE_FLAKY_FILE": str(counter)},
        )
        summary = execute_suite(
            self.workspace,
            suite,
            artifacts=self.root / "flaky-artifacts",
            repeat=2,
        )
        entry = summary["entries"][0]
        self.assertEqual(entry["status"], "passed")
        self.assertTrue(entry["flaky"])
        self.assertEqual(len(entry["attempts"]), 2)
        self.assertEqual(
            [attempt["status"] for attempt in entry["attempts"]],
            ["failed", "passed"],
        )
        self.assertEqual(summary["repeat"], 2)
        self.assertEqual(summary["flake_budget"], 0.0)
        self.assertEqual(summary["flake_rate"], 1.0)
        self.assertEqual(summary["totals"]["flaky"], 1)
        self.assertEqual(summary["exit_code"], 1)

        counter.unlink()
        allowed = execute_suite(
            self.workspace,
            suite,
            artifacts=self.root / "flaky-allowed-artifacts",
            repeat=2,
            flake_budget=1.0,
        )
        self.assertEqual(allowed["flake_rate"], 1.0)
        self.assertEqual(allowed["exit_code"], 0)

        counter.unlink()
        code, out, err = invoke([
            "suite", str(suite), "--workspace", self.workspace,
            "--artifacts", str(self.root / "flaky-cli-artifacts"),
            "--repeat", "2", "--flake-budget", "0.5",
        ])
        self.assertEqual(code, 1, err)
        payload = json.loads(out)
        self.assertEqual(payload["flake_rate"], 1.0)
        self.assertEqual(payload["exit_code"], 1)
        self.assertTrue(payload["entries"][0]["flaky"])

        with self.assertRaises(UsageError):
            execute_suite(self.workspace, suite, artifacts=self.root / "bad", repeat=0)
        with self.assertRaises(UsageError):
            execute_suite(
                self.workspace, suite, artifacts=self.root / "bad", flake_budget=1.5
            )

    def test_reusable_flow_runs_via_suite_defaults_and_call_flow(self):
        write_json(self.root / "flows" / "suite.reusable.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "suite.reusable",
            "inputs": {
                "type": "object",
                "properties": {"marker": {"type": "string"}},
                "required": ["marker"],
            },
            "outputs": {
                "type": "object",
                "properties": {"seen": {"type": "string"}},
            },
            "steps": [{
                "call": "project.noop",
                "args": {"value": "${inputs.marker}"},
                "bind": "seen",
                "assert": {"value": "${seen}", "eq": "${inputs.marker}"},
            }],
        })
        write_json(self.root / "flows" / "suite.reusable.parent.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "suite.reusable.parent",
            "run": {"provider": "log"},
            "steps": [{
                "description": "Call the reusable child Flow with an explicit input",
                "call_flow": "suite.reusable",
                "inputs": {"marker": "from-parent"},
                "outputs": {"seen": "child_seen"},
                "assert": {"value": "${child_seen}", "eq": "from-parent"},
            }],
        })
        suite = self.write_suite(
            "reusable",
            flows=["suite.reusable", "suite.reusable.parent"],
            defaults={"provider": "log"},
            variables={"marker": "from-suite"},
        )
        summary = execute_suite(
            self.workspace, suite, artifacts=self.root / "reusable-artifacts"
        )
        self.assertEqual(summary["exit_code"], 0, summary)
        self.assertEqual(
            [entry["status"] for entry in summary["entries"]],
            ["passed", "passed"],
        )
        opens = [
            row for row in self.provider_log("reusable") if row["event"] == "open"
        ]
        self.assertEqual([row["run"]["provider"] for row in opens], ["log", "log"])
        self.assertEqual(
            [row["value"] for row in self.action_log("reusable")],
            ["from-suite", "from-parent"],
        )

        missing_defaults = self.write_suite("nodefault", flows=["suite.reusable"])
        with self.assertRaises(ConfigurationError):
            execute_suite(
                self.workspace,
                missing_defaults,
                artifacts=self.root / "nodefault-artifacts",
            )


if __name__ == "__main__":
    unittest.main()
