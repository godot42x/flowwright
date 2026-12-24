from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.actions import ActionContext
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.redaction import Redactor
from flowwright.runner import FlowRunner


def flow(steps, **extra):
    document = {
        "schema": "flowwright.flow/v1",
        "id": "test.evidence",
        "run": {"provider": "fake"},
        "steps": steps,
    }
    document.update(extra)
    return document


class EvidenceAnnotationTests(unittest.TestCase):
    def run_flow(self, document, *, provider=None, redactor=None, artifacts=None):
        actions = FakeActionRegistry()

        def write_artifact(context: ActionContext, args):
            target = Path(context.artifacts) / f"{args.get('name', 'shot')}.txt"
            target.write_text("captured", encoding="utf-8")
            context.record_artifact("shot", target, role="screenshot", label="shot")
            return {"path": target.name}

        actions.register("test.shot", write_artifact)
        provider = provider or FakeProvider()
        directory = artifacts or tempfile.mkdtemp()
        runner = FlowRunner(
            actions,
            {"fake": provider},
            {},
            artifacts=Path(directory),
            redactor=redactor,
        )
        return runner.run(document), actions, provider, Path(directory)

    def test_step_evidence_writes_state_and_indexes_artifact(self):
        document = flow([
            {
                "kind": "call", "id": "arm", "call": "fake.echo",
                "args": {"value": 5}, "bind": "score",
                "evidence": {
                    "name": "arm-state",
                    "label": "Armed frame",
                    "role": "stage-evidence",
                    "state": {"score": "${score}", "fixed": True},
                },
            },
        ])
        result, _actions, _provider, directory = self.run_flow(document)
        self.assertTrue(result.passed, result.error)
        state_path = directory / "arm-state.flowwright-state.json"
        self.assertTrue(state_path.is_file())
        document_state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(document_state["schema"], "flowwright.evidence/v1")
        self.assertEqual(document_state["state"], {"score": 5, "fixed": True})
        self.assertEqual(document_state["step_id"], "arm")
        artifacts = [event.detail for event in result.trace if event.kind == "artifact"]
        indexed = [entry for entry in artifacts if entry.get("name") == "arm-state.flowwright-state"]
        self.assertEqual(len(indexed), 1)
        self.assertEqual(indexed[0]["name"], "arm-state.flowwright-state")
        self.assertEqual(indexed[0]["step_id"], "arm")
        self.assertEqual(indexed[0]["role"], "stage-evidence")
        self.assertEqual(indexed[0]["path"], "arm-state.flowwright-state.json")

    def test_step_evidence_when_failure_only_on_failure(self):
        ok = flow([
            {
                "kind": "call", "call": "fake.echo", "args": {"value": 1},
                "evidence": {"name": "on-fail", "when": "failure", "state": {"v": 1}},
            },
        ])
        result, _actions, _provider, directory = self.run_flow(ok)
        self.assertTrue(result.passed, result.error)
        self.assertFalse((directory / "on-fail.flowwright-state.json").exists())

        failing = flow([
            {
                "kind": "call", "id": "boom", "call": "fake.fail",
                "args": {"message": "exploded"},
                "evidence": {"name": "on-fail", "when": "failure", "state": {"v": 2}},
            },
        ])
        result, _actions, _provider, directory = self.run_flow(failing)
        self.assertEqual(result.status, "failed")
        self.assertIn("exploded", result.error)
        state = json.loads((directory / "on-fail.flowwright-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "failure")
        self.assertEqual(state["state"], {"v": 2})

    def test_flow_level_evidence_runs_on_success_and_failure(self):
        succeeded = flow(
            [{"kind": "call", "call": "fake.echo", "args": {"value": 1}, "bind": "x"}],
            evidence={"name": "flow-end", "when": "always", "state": {"x": "${x}"}},
        )
        result, _actions, _provider, directory = self.run_flow(succeeded)
        self.assertTrue(result.passed, result.error)
        state = json.loads((directory / "flow-end.flowwright-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "success")
        self.assertEqual(state["state"], {"x": 1})

        failed = flow(
            [{"kind": "call", "call": "fake.fail", "args": {"message": "bad"}}],
            evidence=[{"name": "flow-end", "when": "always"}],
        )
        result, _actions, _provider, directory = self.run_flow(failed)
        self.assertEqual(result.status, "failed")
        state = json.loads((directory / "flow-end.flowwright-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "failure")

    def test_evidence_capture_action_runs_and_records_artifacts(self):
        document = flow([
            {
                "kind": "call", "call": "fake.echo", "args": {"value": 3}, "bind": "n",
                "evidence": {
                    "name": "frame",
                    "capture": {"call": "test.shot", "args": {"name": "frame"}},
                },
            },
        ])
        result, actions, _provider, directory = self.run_flow(document)
        self.assertTrue(result.passed, result.error)
        self.assertEqual(actions.records, [])
        self.assertTrue((directory / "frame.txt").is_file())
        artifact_names = {
            event.detail.get("name")
            for event in result.trace
            if event.kind == "artifact" and event.detail
        }
        self.assertIn("shot", artifact_names)
        self.assertIn("frame.flowwright-state", artifact_names)

    def test_provider_evidence_hook_is_optional_and_opt_in(self):
        spec = {
            "kind": "call", "call": "fake.echo", "args": {"value": 1},
            "evidence": {"name": "provider-frame", "provider": True},
        }
        result, _actions, _provider, _directory = self.run_flow(flow([spec]))
        self.assertEqual(result.status, "error")
        self.assertIn("does not support evidence capture", result.error)

        provider = FakeProvider(supports_evidence=True)
        result, _actions, provider, directory = self.run_flow(
            flow([spec]), provider=provider
        )
        self.assertTrue(result.passed, result.error)
        self.assertEqual(len(provider.evidence_requests), 1)
        request = provider.evidence_requests[0]
        self.assertEqual(request.name, "provider-frame")
        self.assertEqual(request.flow_id, "test.evidence")
        state = json.loads(
            (directory / "provider-frame.flowwright-state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["provider"], {"fake_provider": "provider-frame"})

    def test_evidence_state_is_redacted(self):
        document = flow([
            {
                "kind": "call", "call": "fake.echo", "args": {"value": 1},
                "evidence": {"name": "secret-state",
                             "state": {"token": "top-secret", "visible": "ok"}},
            },
        ])
        result, _actions, _provider, directory = self.run_flow(
            document, redactor=Redactor(keys=("token",))
        )
        self.assertTrue(result.passed, result.error)
        state = json.loads(
            (directory / "secret-state.flowwright-state.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["state"]["token"], "[REDACTED]")
        self.assertEqual(state["state"]["visible"], "ok")

    def test_evidence_bind_binds_capture_result_or_state_document(self):
        actions = FakeActionRegistry()
        actions.register(
            "test.answer",
            lambda _context, args: {"value": args.get("value"), "ok": True},
            args_schema={"type": "object", "properties": {"value": {"type": "integer"}}},
        )
        provider = FakeProvider()
        with tempfile.TemporaryDirectory() as temporary:
            runner = FlowRunner(
                actions, {"fake": provider}, {}, artifacts=Path(temporary)
            )
            result = runner.run(flow([
                {
                    "kind": "call",
                    "call": "fake.echo",
                    "args": {"value": 1},
                    "evidence": {
                        "name": "with-capture",
                        "bind": "answer",
                        "capture": {"call": "test.answer", "args": {"value": 7}},
                    },
                },
                {
                    "kind": "call",
                    "call": "fake.echo",
                    "args": {"value": 2},
                    "evidence": {"name": "state-only", "bind": "evidenceDoc"},
                },
                {"kind": "expect", "expect": {"checks": [
                    {"value": "${answer.value}", "eq": 7},
                    {"value": "${answer.ok}", "eq": True},
                    {"value": "${evidenceDoc.name}", "eq": "state-only"},
                    {"value": "${evidenceDoc.status}", "eq": "success"},
                ]}},
            ]))
        self.assertTrue(result.passed, result.error)

    def test_evidence_requires_artifacts_directory(self):
        actions = FakeActionRegistry()
        runner = FlowRunner(actions, {"fake": FakeProvider()}, {}, artifacts=None)
        result = runner.run(flow([
            {
                "kind": "call", "call": "fake.echo", "args": {"value": 1},
                "evidence": {"name": "no-dir"},
            },
        ]))
        self.assertEqual(result.status, "error")
        self.assertIn("artifacts directory", result.error)


class EvidenceLintTests(unittest.TestCase):
    def lint(self, document, catalog=None):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flow.flow.json"
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            return lint_files([path], roots=[Path(temporary)], catalog=catalog)

    def test_lint_checks_evidence_state_expressions_capture_and_name(self):
        document = flow([
            {
                "kind": "call", "call": "fake.echo",
                "evidence": {
                    "name": "bad name!",
                    "state": {"missing": "${nope}"},
                    "capture": {"call": "unknown.action", "args": {}},
                },
            },
        ])
        findings = self.lint(document)
        codes = {finding.code for finding in findings}
        messages = "\n".join(finding.message for finding in findings)
        self.assertIn("FLOW-041", codes)
        self.assertIn("unbound variable 'nope'", messages)

    def test_lint_evidence_capture_unknown_action_with_catalog(self):
        from flowwright.workspace import load_workspace

        fixtures = Path(__file__).parent / "fixtures"
        workspace = load_workspace(fixtures / "workspace.json")
        document = flow([
            {
                "kind": "call", "call": "demo.wait.frames", "args": {"frames": 1},
                "evidence": {
                    "name": "frame",
                    "capture": {"call": "no.such.action", "args": {}},
                },
            },
        ])
        findings = self.lint(document, catalog=workspace.catalog)
        self.assertTrue(any("no.such.action" in finding.message for finding in findings))


if __name__ == "__main__":
    unittest.main()
