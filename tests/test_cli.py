from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from flowwright.cli import main
from flowwright.fmt import format_text

FIXTURES = Path(__file__).parent / "fixtures"
WORKSPACE = FIXTURES / "workspace.json"


def invoke(argv, cwd=None):
    stdout = io.StringIO()
    stderr = io.StringIO()
    previous = os.getcwd()
    if cwd is not None:
        os.chdir(cwd)
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(argv)
    finally:
        os.chdir(previous)
    return code, stdout.getvalue(), stderr.getvalue()


class CliTests(unittest.TestCase):
    def test_fmt_check_detects_non_canonical(self):
        code, _out, _err = invoke(["fmt", "--check", str(FIXTURES / "flows" / "not_canonical.flow.json")])
        self.assertEqual(code, 1)

    def test_fmt_writes_and_then_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "flow.flow.json"
            target.write_text(
                (FIXTURES / "flows" / "not_canonical.flow.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            self.assertEqual(invoke(["fmt", str(target)])[0], 0)
            self.assertEqual(invoke(["fmt", "--check", str(target)])[0], 0)

    def test_lint_valid_flow(self):
        code, _out, err = invoke([
            "lint", str(FIXTURES / "flows" / "sweep.flow.json"), "--workspace", str(WORKSPACE),
        ])
        self.assertEqual(code, 0, err)

    def test_lint_json_diagnostics(self):
        code, out, _err = invoke([
            "lint", str(FIXTURES / "flows" / "bad_binding.flow.json"),
            "--workspace", str(WORKSPACE), "--json",
        ])
        self.assertEqual(code, 1)
        diagnostics = json.loads(out)
        self.assertEqual(diagnostics[0]["code"], "FLOW-021")
        self.assertNotIn("FLOW-035", {item["code"] for item in diagnostics})

        code, out, _err = invoke([
            "lint", str(FIXTURES / "flows" / "bad_binding.flow.json"),
            "--workspace", str(WORKSPACE), "--json", "--require-step-descriptions",
        ])
        self.assertEqual(code, 1)
        self.assertIn("FLOW-035", {item["code"] for item in json.loads(out)})

    def test_catalog_actions(self):
        code, out, _err = invoke(["catalog", "--workspace", str(WORKSPACE), "--actions"])
        self.assertEqual(code, 0)
        snapshot = json.loads(out)
        self.assertEqual(snapshot["schema"], "flowwright.actions/v1")
        self.assertIn("demo.ui.dump", {action["name"] for action in snapshot["actions"]})

    def test_catalog_and_coverage(self):
        code, out, err = invoke(["catalog", "--workspace", str(WORKSPACE)])
        self.assertEqual(code, 0, err)
        inventory = json.loads(out)
        self.assertEqual(inventory["schema"], "flowwright.inventory/v1")
        self.assertIn("demo.ui.sweep", {flow["id"] for flow in inventory["flows"]})

        code, out, err = invoke(["catalog", "--workspace", str(WORKSPACE), "--coverage"])
        self.assertEqual(code, 0, err)
        coverage = json.loads(out)
        self.assertEqual(coverage["schema"], "flowwright.coverage/v1")
        self.assertIn("used", coverage)

    def test_catalog_and_coverage_support_flow_suite_tag_filters(self):
        code, out, err = invoke([
            "catalog", "--workspace", str(WORKSPACE),
            "--flow", "demo.ui.sweep", "--suite", "demo/control",
        ])
        self.assertEqual(code, 0, err)
        inventory = json.loads(out)
        self.assertEqual([flow["id"] for flow in inventory["flows"]], ["demo.ui.sweep"])

        code, out, err = invoke([
            "catalog", "--workspace", str(WORKSPACE), "--coverage", "--flow", "missing.*",
        ])
        self.assertEqual(code, 0, err)
        coverage = json.loads(out)
        self.assertEqual(coverage["used"].get("demo.ui.dump"), [])

    def test_lint_reports_requirements_against_workspace_capabilities(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "flows").mkdir()
            flow = root / "flows" / "requirements.flow.json"
            flow.write_text(format_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "requirements.cli",
                "run": {"provider": "demo", "requirements": ["gpu"]},
                "steps": [],
            })), encoding="utf-8")
            workspace = root / "workspace.json"
            workspace.write_text(json.dumps({
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "providers": [{"id": "demo", "capabilities": ["desktop"]}],
            }), encoding="utf-8")
            code, out, err = invoke([
                "lint", str(flow), "--workspace", str(workspace), "--json",
            ])
            self.assertEqual(code, 1, err)
            self.assertIn("FLOW-037", {item["code"] for item in json.loads(out)})

    def test_graph(self):
        code, out, err = invoke([
            "catalog", "--graph", "demo.ui.sweep", "--workspace", str(WORKSPACE),
        ])
        self.assertEqual(code, 0, err)
        graph = json.loads(out)
        self.assertEqual(graph["schema"], "flowwright.graph/v1")
        self.assertIn("$", {node["id"] for node in graph["nodes"]})
        self.assertIn("login", graph["called_flows"])

    def test_run_writes_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = Path(temporary) / "artifacts"
            flow = FIXTURES / "run" / "fake.flow.json"
            code, out, err = invoke(["run", str(flow), "--artifacts", str(artifacts)])
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["schema"], "flowwright.run/v1")
            self.assertEqual(payload["status"], "passed")
            run_dir = Path(payload["artifacts"])
            for name in ("manifest.json", "trace.jsonl", "outcome.json"):
                self.assertTrue((run_dir / name).is_file(), name)

    def test_run_streams_redacted_progress_lines(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            flow = root / "stream.flow.json"
            flow.write_text(format_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "stream.progress",
                "run": {"provider": "fake"},
                "steps": [{
                    "description": "Echo one redacted value",
                    "call": "fake.echo",
                    "args": {"value": "password=hunter2"},
                }],
            })), encoding="utf-8")
            progress = root / "progress.jsonl"
            code, _out, err = invoke([
                "run", str(flow),
                "--artifacts", str(root / "artifacts"),
                "--progress", str(progress),
            ])
            self.assertEqual(code, 0, err)
            lines = progress.read_text(encoding="utf-8").splitlines()
            events = [json.loads(line) for line in lines]
            kinds = [event["kind"] for event in events]
            for expected in ("flow.start", "provider.open", "step.start", "action", "step.end", "flow.end"):
                self.assertIn(expected, kinds, kinds)
            self.assertEqual(kinds[-1], "flow.end")
            step = next(event for event in events if event["kind"] == "step.start")
            self.assertEqual(step["pointer"], "/steps/0")
            action = next(event for event in events if event["kind"] == "action")
            self.assertEqual(action["action"], "fake.echo")
            text = progress.read_text(encoding="utf-8")
            self.assertNotIn("hunter2", text)
            self.assertIn("[REDACTED]", text)

    def test_run_applies_workspace_evidence_and_redaction_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "flows").mkdir()
            (root / "flows" / "fail.flow.json").write_text(format_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "policy.fail",
                "run": {"provider": "fake"},
                "steps": [{
                    "call": "fake.fail",
                    "args": {"category": "assertion", "message": "password=hunter2"},
                }],
            })), encoding="utf-8")
            workspace = root / "workspace.json"
            workspace.write_text(json.dumps({
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "artifact_root": "artifacts",
                "redaction": {"replacement": "***"},
                "evidence": {"keep_runs": 2},
            }), encoding="utf-8")
            payloads = []
            for _ in range(3):
                code, out, err = invoke([
                    "run", "policy.fail", "--workspace", str(workspace),
                ])
                self.assertEqual(code, 1, err)
                payloads.append(json.loads(out))
            artifact_root = root / "artifacts"
            directories = [path for path in artifact_root.iterdir() if path.is_dir()]
            self.assertEqual(len(directories), 2)
            latest = Path(payloads[-1]["artifacts"])
            outcome = json.loads((latest / "outcome.json").read_text(encoding="utf-8"))
            bundle = json.loads((latest / "failure-bundle.json").read_text(encoding="utf-8"))
            trace = (latest / "trace.jsonl").read_text(encoding="utf-8")
        self.assertEqual(outcome["error"], "password=***")
        self.assertEqual(bundle["schema"], "flowwright.failure-bundle/v1")
        self.assertEqual(bundle["error"], "password=***")
        self.assertNotIn("hunter2", trace)
        self.assertIn("***", trace)

    def test_yaml_flow_formats_lints_and_runs(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "yaml.fake",
            "run": {"provider": "fake"},
            "steps": [{
                "call": "fake.echo",
                "args": {"value": 1},
                "bind": "x",
                "assert": {"value": "${x}", "eq": 1},
            }],
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            flow = root / "flow.flow.yaml"
            flow.write_text(format_text(json.dumps(document), "yaml"), encoding="utf-8")
            self.assertEqual(invoke(["fmt", "--check", str(root)])[0], 0)
            code, out, err = invoke(["lint", str(root)])
            self.assertEqual(code, 0, err)
            self.assertIn("no Action manifest", err)
            code, out, err = invoke(["fmt", "--stdout", str(flow)])
            self.assertEqual(code, 0, err)
            self.assertTrue(out.startswith("schema: flowwright.flow/v1\n"))

            artifacts = root / "artifacts"
            code, out, err = invoke(["run", str(flow), "--artifacts", str(artifacts)])
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "passed")

    def test_yaml_fixture_is_canonical_lints_and_runs(self):
        flow = FIXTURES / "run" / "fake.flow.yaml"
        original = flow.read_text(encoding="utf-8")
        self.assertEqual(invoke(["fmt", "--check", str(flow)])[0], 0)
        code, out, err = invoke(["fmt", "--stdout", str(flow)])
        self.assertEqual(code, 0, err)
        self.assertEqual(out, original)
        code, out, err = invoke(["lint", str(flow)])
        self.assertEqual(code, 0, err)
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = Path(temporary) / "artifacts"
            code, out, err = invoke(["run", str(flow), "--artifacts", str(artifacts)])
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
        self.assertEqual(payload["flow_id"], "fake.yaml.run")
        self.assertEqual(payload["status"], "passed")

    def test_json_and_yaml_runs_produce_the_same_flow_hash(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "source.same_hash",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.echo", "args": {"value": 2}, "bind": "x"}],
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            json_flow = root / "same.flow.json"
            yaml_flow = root / "same.flow.yaml"
            json_flow.write_text(format_text(json.dumps(document), "json"), encoding="utf-8")
            yaml_flow.write_text(format_text(json.dumps(document), "yaml"), encoding="utf-8")
            hashes = []
            for flow, name in ((json_flow, "json"), (yaml_flow, "yaml")):
                artifacts = root / name
                code, out, err = invoke(["run", str(flow), "--artifacts", str(artifacts)])
                self.assertEqual(code, 0, err)
                run_dir = Path(json.loads(out)["artifacts"])
                manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
                hashes.append(manifest["flow_hash"])
        self.assertEqual(hashes[0], hashes[1])

    def test_yaml_parse_errors_are_reported_by_fmt(self):
        with tempfile.TemporaryDirectory() as temporary:
            flow = Path(temporary) / "broken.flow.yaml"
            flow.write_text("schema: flowwright.flow/v1\nsteps: [\n", encoding="utf-8")
            code, _out, err = invoke(["fmt", str(flow)])
        self.assertEqual(code, 1)
        self.assertIn("invalid YAML", err)
        self.assertIn("broken.flow.yaml:", err)

    def test_lint_and_run_check_provider_descriptor_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "flows").mkdir()
            descriptor = root / "fake.provider.json"
            descriptor.write_text(json.dumps({
                "schema": "flowwright.provider/v1",
                "id": "fake",
                "capabilities": ["fake"],
                "target": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["endpoint"],
                    "properties": {"endpoint": {"type": "string", "minLength": 1}},
                },
            }), encoding="utf-8")
            workspace = root / "workspace.json"
            workspace.write_text(json.dumps({
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "providers": [{"id": "fake", "descriptor": "fake.provider.json"}],
            }), encoding="utf-8")
            flow = root / "flows" / "target.flow.json"
            flow.write_text(format_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "target.descriptor",
                "run": {"provider": "fake", "target": {}},
                "steps": [],
            })), encoding="utf-8")
            code, out, err = invoke([
                "lint", str(flow), "--workspace", str(workspace), "--json",
            ])
            self.assertEqual(code, 1, err)
            self.assertIn("FLOW-038", {item["code"] for item in json.loads(out)})
            code, out, err = invoke([
                "run", str(flow), "--workspace", str(workspace),
                "--artifacts", str(root / "artifacts"),
            ])
            self.assertEqual(code, 2)
            self.assertIn("run.target for provider 'fake'", err)

            flow.write_text(format_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "target.descriptor",
                "run": {"provider": "fake", "target": {"endpoint": "local"}},
                "steps": [],
            })), encoding="utf-8")
            self.assertEqual(invoke([
                "lint", str(flow), "--workspace", str(workspace),
            ])[0], 0)
            code, out, err = invoke([
                "run", str(flow), "--workspace", str(workspace),
                "--artifacts", str(root / "artifacts"),
            ])
            self.assertEqual(code, 0, err)

    def test_adapter_template_command_writes_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "adapter"
            code, out, err = invoke(["adapter-template", str(target), "--id", "demo-adapter"])
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["schema"], "flowwright.adapter-template/v1")
            self.assertIn("demo-adapter.provider.json", payload["files"])
            self.assertTrue((target / "provider.py").is_file())
            self.assertTrue((target / "test_conformance.py").is_file())

    def test_real_provider_needs_a_workspace(self):
        with tempfile.TemporaryDirectory() as temporary:
            flow = Path(temporary) / "demo.flow.json"
            flow.write_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "demo.run",
                "run": {"provider": "demo"},
                "steps": [],
            }), encoding="utf-8")
            code, _out, err = invoke(["run", str(flow), "--artifacts", temporary])
        self.assertEqual(code, 2)
        self.assertIn("needs a workspace", err)

    def test_snapshot_source_loads_a_project_module_from_its_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            actions_dir = root / "project"
            actions_dir.mkdir()
            (actions_dir / "project_actions.py").write_text(
                "from flowwright.actions import ActionRegistry\n"
                "def create_registry(options=None):\n"
                "    registry = ActionRegistry('project-1')\n"
                "    registry.register('project.noop', lambda context, args: {})\n"
                "    return registry\n",
                encoding="utf-8",
            )
            workspace = root / "workspace.json"
            workspace.write_text(json.dumps({
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "actions": [{
                    "manifest": "project/actions.json",
                    "path": "project",
                    "module": "project_actions",
                    "factory": "create_registry",
                }],
            }), encoding="utf-8")
            out = root / "actions.json"
            code, _stdout, err = invoke([
                "snapshot", "--workspace", str(workspace),
                "--source", "project_actions", "--out", str(out),
            ])
            self.assertEqual(code, 0, err)
            snapshot = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["registry_version"], "project-1")
            self.assertIn("project.noop", {item["name"] for item in snapshot["actions"]})
            self.assertEqual(invoke([
                "snapshot", "--workspace", str(workspace),
                "--source", "project_actions", "--out", str(out), "--check",
            ])[0], 0)

    def test_snapshot_requires_source_for_a_multi_source_workspace(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            actions_dir = root / "project"
            actions_dir.mkdir()
            for name, version, action in (
                ("first_actions", "first-1", "first.noop"),
                ("second_actions", "second-1", "second.noop"),
            ):
                (actions_dir / f"{name}.py").write_text(
                    "from flowwright.actions import ActionRegistry\n"
                    "def create_registry(options=None):\n"
                    f"    registry = ActionRegistry({version!r})\n"
                    f"    registry.register({action!r}, lambda context, args: {{}})\n"
                    "    return registry\n",
                    encoding="utf-8",
                )
            workspace = root / "workspace.json"
            workspace.write_text(json.dumps({
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "actions": [
                    {
                        "manifest": "project/first.json",
                        "path": "project",
                        "module": "first_actions",
                        "factory": "create_registry",
                    },
                    {
                        "manifest": "project/second.json",
                        "path": "project",
                        "module": "second_actions",
                        "factory": "create_registry",
                    },
                ],
            }), encoding="utf-8")
            out = root / "actions.json"
            code, _stdout, err = invoke([
                "snapshot", "--workspace", str(workspace), "--out", str(out),
            ])
            self.assertEqual(code, 2)
            self.assertIn("--source MODULE", err)
            self.assertFalse(out.exists())
            code, _stdout, err = invoke([
                "snapshot", "--workspace", str(workspace),
                "--source", "second_actions", "--out", str(out),
            ])
            self.assertEqual(code, 0, err)
            snapshot = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["registry_version"], "second-1")
            self.assertEqual([item["name"] for item in snapshot["actions"]], ["second.noop"])


if __name__ == "__main__":
    unittest.main()
