from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.artifacts import EvidencePolicy
from flowwright.evidence import flow_hash, registry_hash, run_directory, write_evidence
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.redaction import Redactor
from flowwright.runner import FlowRunner
from flowwright.workspace import ActionCatalog


def sample_flow() -> dict:
    return {
        "schema": "flowwright.flow/v1",
        "id": "evidence.flow",
        "run": {"provider": "fake"},
        "steps": [
            {
                "call": "fake.echo",
                "args": {"value": 1},
                "bind": "x",
                "assert": {"value": "${x}", "eq": 1},
            }
        ],
    }


class EvidenceTests(unittest.TestCase):
    def test_writes_manifest_trace_and_outcome(self):
        flow = sample_flow()
        result = FlowRunner(FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}).run(flow)
        catalog = ActionCatalog()
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_evidence(result, flow, {flow["id"]: flow}, catalog, Path(temporary), "fake")
            manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
            outcome = json.loads(paths.outcome.read_text(encoding="utf-8"))
            trace_lines = paths.trace.read_text(encoding="utf-8").splitlines()
        self.assertEqual(manifest["schema"], "flowwright.manifest/v1")
        self.assertEqual(manifest["flow_hash"], flow_hash(flow, {flow["id"]: flow}, ""))
        self.assertEqual(manifest["registry_hash"], registry_hash(catalog))
        self.assertEqual(outcome["status"], "passed")
        self.assertEqual(outcome["exit_code"], 0)
        self.assertIsNone(outcome["cleanup_error"])
        self.assertIsNone(outcome["cleanup_category"])
        self.assertIsNone(outcome["failure_capture"])
        self.assertGreater(len(trace_lines), 0)
        self.assertEqual(json.loads(trace_lines[0])["kind"], "flow.start")

    def test_writes_timeout_outcome(self):
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "evidence.timeout",
            "run": {"provider": "fake", "timeout_s": 0.02},
            "steps": [{"call": "fake.sleep", "args": {"seconds": 0.5}, "timeout_s": 0.02}],
        }
        result = FlowRunner(FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}).run(flow)
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_evidence(
                result, flow, {flow["id"]: flow}, ActionCatalog(), Path(temporary), "fake"
            )
            outcome = json.loads(paths.outcome.read_text(encoding="utf-8"))
            trace_lines = [json.loads(line) for line in paths.trace.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(result.error_category, "timeout")
        self.assertEqual(outcome["status"], "error")
        self.assertEqual(outcome["exit_code"], 2)
        self.assertEqual(outcome["error_category"], "timeout")
        self.assertIn("timeout", [line["kind"] for line in trace_lines])

    def test_writes_soft_failure_outcome(self):
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "evidence.soft",
            "run": {"provider": "fake"},
            "steps": [{
                "call": "fake.echo",
                "args": {"value": 1},
                "bind": "value",
                "assert": {
                    "value": "${value}", "eq": 2,
                    "message": "soft failed", "soft": True,
                },
            }],
        }
        result = FlowRunner(FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}).run(flow)
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_evidence(
                result, flow, {flow["id"]: flow}, ActionCatalog(), Path(temporary), "fake"
            )
            outcome = json.loads(paths.outcome.read_text(encoding="utf-8"))
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(outcome["exit_code"], 1)
        self.assertEqual(outcome["soft_failures"], ["soft failed"])
        self.assertIn("soft failed", outcome["error"])

    def test_failure_evidence_is_redacted_and_has_a_bundle(self):
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "evidence.secret",
            "run": {"provider": "fake"},
            "steps": [{
                "call": "fake.fail",
                "args": {"category": "assertion", "message": "token=abc123"},
                "bind": "x",
            }],
        }
        result = FlowRunner(
            FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}
        ).run(flow)
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_evidence(
                result, flow, {flow["id"]: flow}, ActionCatalog(), Path(temporary), "fake"
            )
            outcome = json.loads(paths.outcome.read_text(encoding="utf-8"))
            manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
            trace_text = paths.trace.read_text(encoding="utf-8")
            bundle = json.loads(paths.failure_bundle.read_text(encoding="utf-8"))
            files = {row["path"] for row in bundle["files"]}
        self.assertEqual(outcome["error"], "token=[REDACTED]")
        self.assertNotIn("abc123", trace_text)
        self.assertIn("[REDACTED]", trace_text)
        self.assertEqual(manifest["artifacts"]["failure_bundle"], "failure-bundle.json")
        self.assertEqual(bundle["schema"], "flowwright.failure-bundle/v1")
        self.assertEqual(bundle["error"], "token=[REDACTED]")
        self.assertTrue({"manifest.json", "outcome.json", "trace.jsonl"} <= files)

    def test_successful_run_has_no_failure_bundle(self):
        flow = sample_flow()
        result = FlowRunner(
            FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}
        ).run(flow)
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_evidence(
                result, flow, {flow["id"]: flow}, ActionCatalog(), Path(temporary), "fake"
            )
            manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
            exists = (Path(temporary) / "failure-bundle.json").exists()
        self.assertIsNone(paths.failure_bundle)
        self.assertFalse(exists)
        self.assertNotIn("failure_bundle", manifest["artifacts"])

    def test_trace_truncation_keeps_head_tail_and_manifest_metadata(self):
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "evidence.long",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.echo", "args": {"value": index}} for index in range(6)],
        }
        result = FlowRunner(
            FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}
        ).run(flow)
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_evidence(
                result,
                flow,
                {flow["id"]: flow},
                ActionCatalog(),
                Path(temporary),
                "fake",
                policy=EvidencePolicy(max_trace_events=3),
            )
            lines = [json.loads(line) for line in paths.trace.read_text(encoding="utf-8").splitlines()]
            manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["kind"], "flow.start")
        self.assertEqual(lines[1]["kind"], "trace.truncated")
        self.assertEqual(lines[2]["kind"], "flow.end")
        self.assertEqual(manifest["trace_truncated"]["written"], 3)
        self.assertEqual(manifest["trace_truncated"]["total"], len(result.trace))
        self.assertEqual(
            manifest["trace_truncated"]["omitted"],
            len(result.trace) - 3,
        )

    def test_run_directory_retention_prunes_old_matching_directories(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "unrelated").mkdir()
            first = run_directory(root, "evidence.flow", keep=2)
            first.mkdir()
            second = run_directory(root, "evidence.flow", keep=2)
            second.mkdir()
            third = run_directory(root, "evidence.flow", keep=2)
            third.mkdir()
            self.assertFalse(first.exists())
            self.assertTrue(second.exists())
            self.assertTrue(third.exists())
            self.assertTrue((root / "unrelated").exists())

    def test_writes_cleanup_failure_outcome(self):
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "evidence.cleanup",
            "run": {"provider": "fake"},
            "steps": [],
            "finally": [{"call": "fake.fail", "args": {"message": "cleanup failed"}}],
        }
        result = FlowRunner(FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}).run(flow)
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_evidence(
                result, flow, {flow["id"]: flow}, ActionCatalog(), Path(temporary), "fake"
            )
            outcome = json.loads(paths.outcome.read_text(encoding="utf-8"))
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(outcome["exit_code"], 1)
        self.assertEqual(outcome["error_category"], "assertion")
        self.assertEqual(outcome["cleanup_category"], "assertion")
        self.assertIn("cleanup failed", outcome["cleanup_error"])

    def test_hash_is_independent_of_key_order(self):
        flow = sample_flow()
        reordered = {
            "steps": flow["steps"],
            "run": flow["run"],
            "id": flow["id"],
            "schema": flow["schema"],
        }
        self.assertEqual(flow_hash(flow, {}, "v1"), flow_hash(reordered, {}, "v1"))

    def test_hash_changes_with_referenced_flow_and_registry_version(self):
        child = {
            "schema": "flowwright.flow/v1",
            "id": "child",
            "steps": [{"call": "fake.echo", "args": {"value": 1}}],
        }
        parent = {
            "schema": "flowwright.flow/v1",
            "id": "parent",
            "run": {"provider": "fake"},
            "steps": [{"call_flow": "child"}],
        }
        changed = {
            **child,
            "steps": [{"call": "fake.echo", "args": {"value": 2}}],
        }
        base = flow_hash(parent, {"child": child}, "v1")
        self.assertEqual(base, flow_hash(parent, {"child": child}, "v1"))
        self.assertNotEqual(base, flow_hash(parent, {"child": changed}, "v1"))
        self.assertNotEqual(base, flow_hash(parent, {"child": child}, "v2"))
        self.assertNotEqual(base, flow_hash(parent, {}, "v1"))


if __name__ == "__main__":
    unittest.main()
