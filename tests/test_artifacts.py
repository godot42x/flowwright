from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Mapping

from flowwright.actions import ActionContext
from flowwright.errors import ActionError
from flowwright.evidence import write_evidence
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.provider import FailureContext
from flowwright.runner import FlowRunner
from flowwright.trace import TraceWriter
from flowwright.workspace import ActionCatalog


def _context(artifacts: Path | None) -> ActionContext:
    return ActionContext(
        session=object(),
        flow_id="artifact.test",
        pointer="/steps/0",
        trace=TraceWriter(),
        context="default",
        artifacts=artifacts,
    )


class RecordArtifactTests(unittest.TestCase):
    def test_record_artifact_hashes_and_indexes_the_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "shots" / "frame.png"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"png-bytes")
            context = _context(root)
            entry = context.record_artifact(
                "frame",
                "shots/frame.png",
                role="screenshot",
                label="after pickup",
            )
            self.assertEqual(entry["name"], "frame")
            self.assertEqual(entry["path"], "shots/frame.png")
            self.assertEqual(entry["media_type"], "image/png")
            self.assertEqual(entry["role"], "screenshot")
            self.assertEqual(entry["label"], "after pickup")
            self.assertEqual(entry["context"], "default")
            self.assertEqual(entry["pointer"], "/steps/0")
            self.assertEqual(entry["size"], len(b"png-bytes"))
            self.assertEqual(len(entry["sha256"]), 64)
            events = context.trace.snapshot()
            self.assertEqual([event.kind for event in events], ["artifact"])
            self.assertEqual(events[0].detail["path"], "shots/frame.png")

    def test_record_artifact_rejects_escape_missing_file_and_no_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "artifacts"
            root.mkdir()
            outside = Path(temporary) / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            (root / "empty.txt").write_text("", encoding="utf-8")
            context = _context(root)
            with self.assertRaises(ActionError) as escaped:
                context.record_artifact("escape", outside)
            self.assertEqual(escaped.exception.category, "environment")
            with self.assertRaises(ActionError) as missing:
                context.record_artifact("missing", "nope.txt")
            self.assertEqual(missing.exception.category, "environment")
            with self.assertRaises(ActionError) as required:
                _context(None).record_artifact("none", "empty.txt")
            self.assertEqual(required.exception.category, "environment")
            self.assertEqual(context.trace.snapshot(), ())

    def test_record_artifact_dedupes_in_manifest_by_context_and_path(self):
        actions = FakeActionRegistry()

        def capture(context, _args):
            path = Path(context.artifacts) / "log.txt"
            path.write_text("hello", encoding="utf-8")
            first = context.record_artifact("first", "log.txt", role="log", label="one")
            second = context.record_artifact("second", "log.txt", role="log", label="two")
            return {"first": first, "second": second}

        actions.register("test.capture", capture)
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "artifact.flow",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "call": "test.capture",
                    "bind": "captured",
                    "assert": {"value": "${captured.second.name}", "eq": "second"},
                }
            ],
        }
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            result = FlowRunner(
                actions,
                {"fake": FakeProvider()},
                {flow["id"]: flow},
                artifacts=directory,
            ).run(flow)
            self.assertTrue(result.passed, result.error)
            paths = write_evidence(
                result, flow, {flow["id"]: flow}, ActionCatalog(), directory, "fake"
            )
            manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
            trace = [
                json.loads(line)
                for line in paths.trace.read_text(encoding="utf-8").splitlines()
            ]
        self.assertEqual([event["kind"] for event in trace].count("artifact"), 2)
        index = manifest["artifact_index"]
        self.assertEqual(len(index), 1)
        self.assertEqual(index[0]["name"], "second")
        self.assertEqual(index[0]["label"], "two")
        self.assertEqual(index[0]["pointer"], "/steps/0")
        self.assertEqual(index[0]["size"], 5)
        self.assertEqual(index[0]["media_type"], "text/plain")

    def test_manifest_index_is_redacted_and_empty_without_artifacts(self):
        actions = FakeActionRegistry()

        def capture(context, _args):
            path = Path(context.artifacts) / "token.log"
            path.write_text("token=abc123", encoding="utf-8")
            return context.record_artifact(
                "token-log",
                "token.log",
                label="token=abc123",
            )

        actions.register("test.capture", capture)
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "artifact.redact",
            "run": {"provider": "fake"},
            "steps": [{"call": "test.capture"}],
        }
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            result = FlowRunner(
                actions,
                {"fake": FakeProvider()},
                {flow["id"]: flow},
                artifacts=directory,
            ).run(flow)
            paths = write_evidence(
                result, flow, {flow["id"]: flow}, ActionCatalog(), directory, "fake"
            )
            manifest_text = paths.manifest.read_text(encoding="utf-8")
            manifest = json.loads(manifest_text)
        self.assertNotIn("abc123", manifest_text)
        self.assertEqual(manifest["artifact_index"][0]["label"], "token=[REDACTED]")

        plain = {
            "schema": "flowwright.flow/v1",
            "id": "artifact.plain",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.echo", "args": {"value": 1}}],
        }
        result = FlowRunner(
            FakeActionRegistry(),
            {"fake": FakeProvider()},
            {plain["id"]: plain},
        ).run(plain)
        with tempfile.TemporaryDirectory() as temporary:
            paths = write_evidence(
                result,
                plain,
                {plain["id"]: plain},
                ActionCatalog(),
                Path(temporary),
                "fake",
            )
            manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
        self.assertEqual(manifest["artifact_index"], [])


class CaptureProvider(FakeProvider):
    def __init__(self) -> None:
        super().__init__()
        self.failures: list[FailureContext] = []

    def capture_failure(
        self, session: Any, failure: FailureContext
    ) -> Mapping[str, Any] | None:
        self.failures.append(failure)
        return {"pointer": failure.pointer, "action": failure.action}


class FailureContextTests(unittest.TestCase):
    def test_failure_context_identifies_assert_failure_step_action_and_result(self):
        provider = CaptureProvider()
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "failure.assert",
            "run": {"provider": "fake"},
            "steps": [
                {"call": "fake.echo", "args": {"value": "first"}, "bind": "first"},
                {
                    "call": "fake.echo",
                    "args": {"value": {"count": 7}},
                    "bind": "second",
                    "assert": {"value": "${second.count}", "eq": 99, "message": "wrong count"},
                },
            ],
        }
        result = FlowRunner(
            FakeActionRegistry(),
            {"fake": provider},
            {flow["id"]: flow},
        ).run(flow)
        self.assertEqual(result.status, "failed")
        self.assertIn("wrong count", result.error)
        self.assertEqual(len(provider.failures), 1)
        failure = provider.failures[0]
        self.assertEqual(failure.pointer, "/steps/1")
        self.assertEqual(failure.context, "default")
        self.assertEqual(failure.action, "fake.echo")
        self.assertEqual(failure.args, {"value": {"count": 7}})
        self.assertEqual(failure.last_result, {"count": 7})
        self.assertIn("wrong count", failure.error)

    def test_failure_context_reports_failed_action_without_result(self):
        provider = CaptureProvider()
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "failure.action",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "call": "fake.fail",
                    "args": {"category": "environment", "message": "bridge down"},
                }
            ],
        }
        result = FlowRunner(
            FakeActionRegistry(),
            {"fake": provider},
            {flow["id"]: flow},
        ).run(flow)
        self.assertEqual(result.status, "error")
        failure = provider.failures[0]
        self.assertEqual(failure.pointer, "/steps/0")
        self.assertEqual(failure.action, "fake.fail")
        self.assertEqual(failure.args["message"], "bridge down")
        self.assertIsNone(failure.last_result)
        self.assertEqual(failure.error_category, "environment")

    def test_failure_context_redacts_and_bounds_args_and_result(self):
        provider = CaptureProvider()
        payload = {"token": "abc123", "blob": "x" * 4096}
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "failure.bounded",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "call": "fake.echo",
                    "args": {"value": payload},
                    "bind": "value",
                    "assert": {"value": "${value}", "eq": None},
                }
            ],
        }
        result = FlowRunner(
            FakeActionRegistry(),
            {"fake": provider},
            {flow["id"]: flow},
            max_value_bytes=256,
        ).run(flow)
        self.assertEqual(result.status, "failed")
        failure = provider.failures[0]
        rendered_args = json.dumps(failure.args, ensure_ascii=False)
        rendered_result = json.dumps(failure.last_result, ensure_ascii=False)
        self.assertNotIn("abc123", rendered_args)
        self.assertNotIn("abc123", rendered_result)
        self.assertIn("[REDACTED]", rendered_args)
        self.assertTrue(failure.args["$truncated"])
        self.assertGreater(failure.args["bytes"], 256)
        self.assertTrue(failure.last_result["$truncated"])
        self.assertIn("preview", failure.last_result)
        self.assertLessEqual(len(failure.last_result["preview"].encode("utf-8")), 256)

    def test_failure_context_names_unknown_action_attempt(self):
        provider = CaptureProvider()
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "failure.schema",
            "run": {"provider": "fake"},
            "steps": [{"call": "missing.action"}],
        }
        result = FlowRunner(
            FakeActionRegistry(),
            {"fake": provider},
            {flow["id"]: flow},
        ).run(flow)
        self.assertEqual(result.status, "error")
        failure = provider.failures[0]
        self.assertEqual(failure.pointer, "/steps/0")
        self.assertEqual(failure.action, "missing.action")
        self.assertEqual(failure.args, {})
        self.assertIsNone(failure.last_result)


class DeclaredFailureArtifactTests(unittest.TestCase):
    def test_failure_capture_artifacts_are_indexed_in_manifest_and_bundle(self):
        class ArtifactProvider(FakeProvider):
            def capture_failure(self, session, failure):
                root = Path(failure.artifacts)
                root.mkdir(parents=True, exist_ok=True)
                (root / "failure.png").write_bytes(b"png-failure")
                return {
                    "ok": True,
                    "role": "failure-evidence",
                    "label": "flow failure",
                    "context": failure.context or "default",
                    "pointer": failure.pointer,
                    "artifacts": [
                        {
                            "name": "failure-screenshot",
                            "path": "failure.png",
                            "media_type": "image/png",
                            "role": "failure-screenshot",
                            "label": "flow failure screenshot",
                            "context": failure.context or "default",
                            "pointer": failure.pointer,
                        },
                        {
                            "name": "escaped",
                            "path": "../outside.png",
                            "role": "failure-screenshot",
                        },
                    ],
                }

        flow = {
            "schema": "flowwright.flow/v1",
            "id": "failure.artifacts",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "call": "fake.fail",
                    "args": {"category": "assertion", "message": "boom"},
                }
            ],
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "artifacts"
            directory.mkdir()
            (root / "outside.png").write_bytes(b"must-not-index")
            result = FlowRunner(
                FakeActionRegistry(),
                {"fake": ArtifactProvider()},
                {flow["id"]: flow},
                artifacts=directory,
            ).run(flow)
            paths = write_evidence(
                result,
                flow,
                {flow["id"]: flow},
                ActionCatalog(),
                directory,
                "fake",
            )
            manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
            bundle = json.loads(paths.failure_bundle.read_text(encoding="utf-8"))
        entries = manifest["artifact_index"]
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        self.assertEqual(entry["name"], "failure-screenshot")
        self.assertEqual(entry["path"], "failure.png")
        self.assertEqual(entry["context"], "default")
        self.assertEqual(entry["role"], "failure-screenshot")
        self.assertEqual(entry["label"], "flow failure screenshot")
        self.assertEqual(entry["pointer"], "/steps/0")
        self.assertEqual(entry["size"], len(b"png-failure"))
        self.assertEqual(len(entry["sha256"]), 64)
        self.assertEqual(bundle["artifact_index"], entries)


if __name__ == "__main__":
    unittest.main()
