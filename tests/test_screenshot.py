from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.actions import ActionRegistry
from flowwright.evidence import write_evidence
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.fmt import format_text
from flowwright.image import read_png_bytes
from flowwright.lint import lint_files
from flowwright.runner import FlowRunner
from flowwright.schema import validate
from flowwright.workspace import ActionCatalog


def flow(steps, **extra):
    document = {
        "schema": "flowwright.flow/v1",
        "id": "test.screenshot",
        "run": {"provider": "fake"},
        "steps": steps,
    }
    document.update(extra)
    return document


class ScreenshotTests(unittest.TestCase):
    def run_flow(self, document, *, provider=None, artifacts=None):
        actions = FakeActionRegistry()
        provider = provider or FakeProvider(supports_screenshots=True)
        directory = Path(artifacts or tempfile.mkdtemp())
        runner = FlowRunner(
            actions,
            {"fake": provider},
            {document["id"]: document},
            artifacts=directory,
        )
        result = runner.run(document)
        return result, provider, directory

    def test_step_screenshot_captures_and_indexes_artifact(self):
        document = flow([
            {
                "id": "arm",
                "description": "Arm the fake target",
                "call": "fake.echo",
                "args": {"value": "armed"},
                "screenshot": {
                    "name": "armed-frame",
                    "label": "Armed frame",
                    "role": "stage-screenshot",
                },
            },
        ])
        result, provider, directory = self.run_flow(document)
        self.assertTrue(result.passed, result.error)
        self.assertEqual(len(provider.screenshot_requests), 1)
        request = provider.screenshot_requests[0]
        self.assertEqual(request.name, "armed-frame")
        self.assertEqual(request.label, "Armed frame")
        self.assertEqual(request.role, "stage-screenshot")
        self.assertEqual(request.when, "success")
        self.assertEqual(request.step_id, "arm")
        self.assertEqual(request.pointer, "/steps/0/screenshot")
        self.assertEqual(request.path, directory.resolve() / "armed-frame.png")
        image = read_png_bytes(request.path.read_bytes())
        self.assertEqual((image.width, image.height), (2, 2))

        artifacts = [event for event in result.trace if event.kind == "artifact"]
        self.assertEqual(len(artifacts), 1)
        entry = artifacts[0].detail
        self.assertEqual(entry["name"], "armed-frame")
        self.assertEqual(entry["path"], "armed-frame.png")
        self.assertEqual(entry["media_type"], "image/png")
        self.assertEqual(entry["role"], "stage-screenshot")
        self.assertEqual(entry["label"], "Armed frame")
        self.assertEqual(entry["pointer"], "/steps/0/screenshot")
        self.assertEqual(entry["context"], "default")
        self.assertEqual(entry["step_id"], "arm")
        self.assertEqual(entry["size"], request.path.stat().st_size)
        self.assertEqual(len(entry["sha256"]), 64)

        shots = [event for event in result.trace if event.kind == "screenshot"]
        self.assertEqual(len(shots), 1)
        self.assertEqual(shots[0].detail["outcome"], "success")
        self.assertEqual(shots[0].detail["path"], "armed-frame.png")
        self.assertEqual(shots[0].detail["width"], 2)
        self.assertEqual(shots[0].detail["height"], 2)

        paths = write_evidence(
            result, document, {document["id"]: document}, ActionCatalog(),
            directory, "fake",
        )
        manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
        indexed = [row for row in manifest["artifact_index"] if row["path"] == "armed-frame.png"]
        self.assertEqual(len(indexed), 1)
        self.assertEqual(indexed[0]["pointer"], "/steps/0/screenshot")
        self.assertEqual(indexed[0]["step_id"], "arm")

    def test_screenshot_auto_name_and_list_form(self):
        document = flow([
            {
                "id": "check",
                "call": "fake.echo",
                "args": {"value": 1},
                "screenshot": [
                    {"label": "First"},
                    {"name": "second", "when": "success"},
                ],
            },
            {"call": "fake.echo", "args": {"value": 2}, "screenshot": {}},
        ])
        result, provider, directory = self.run_flow(document)
        self.assertTrue(result.passed, result.error)
        names = [request.name for request in provider.screenshot_requests]
        self.assertEqual(names, ["check", "second", "steps-1"])
        self.assertTrue((directory / "check.png").is_file())
        self.assertTrue((directory / "second.png").is_file())
        self.assertTrue((directory / "steps-1.png").is_file())
        for request in provider.screenshot_requests:
            self.assertEqual(request.role, "screenshot")

    def test_screenshot_when_failure_and_always(self):
        document = flow([
            {
                "id": "boom",
                "call": "fake.fail",
                "args": {"message": "exploded"},
                "screenshot": [
                    {"name": "on-failure", "when": "failure"},
                    {"name": "on-success", "when": "success"},
                    {"name": "always", "when": "always"},
                ],
            },
        ])
        result, provider, directory = self.run_flow(document)
        self.assertEqual(result.status, "failed")
        self.assertIn("exploded", result.error)
        self.assertEqual(
            [request.name for request in provider.screenshot_requests],
            ["on-failure", "always"],
        )
        self.assertTrue((directory / "on-failure.png").is_file())
        self.assertTrue((directory / "always.png").is_file())
        self.assertFalse((directory / "on-success.png").exists())
        for request in provider.screenshot_requests:
            self.assertEqual(request.when, "failure")

    def test_default_when_is_always(self):
        passed = flow([
            {"call": "fake.echo", "args": {"value": 1}, "screenshot": {"name": "shot"}},
        ])
        result, provider, _directory = self.run_flow(passed)
        self.assertTrue(result.passed, result.error)
        self.assertEqual(len(provider.screenshot_requests), 1)
        self.assertEqual(provider.screenshot_requests[0].when, "success")

        failed = flow([
            {"call": "fake.fail", "args": {"message": "bad"}, "screenshot": {"name": "shot"}},
        ])
        result, provider, _directory = self.run_flow(failed)
        self.assertEqual(result.status, "failed")
        self.assertEqual(len(provider.screenshot_requests), 1)
        self.assertEqual(provider.screenshot_requests[0].when, "failure")

    def test_unsupported_provider_fails_the_step(self):
        document = flow([
            {"call": "fake.echo", "args": {"value": 1}, "screenshot": {"name": "shot"}},
        ])
        result, _provider, _directory = self.run_flow(document, provider=FakeProvider())
        self.assertEqual(result.status, "error")
        self.assertIn("does not support screenshots", result.error)

    def test_unsupported_provider_on_failure_is_logged_without_masking(self):
        document = flow([
            {
                "call": "fake.fail",
                "args": {"message": "exploded"},
                "screenshot": {"name": "shot", "when": "failure"},
            },
        ])
        result, _provider, _directory = self.run_flow(document, provider=FakeProvider())
        self.assertEqual(result.status, "failed")
        self.assertIn("exploded", result.error)
        errors = [event for event in result.trace if event.kind == "screenshot.error"]
        self.assertEqual(len(errors), 1)
        self.assertIn("does not support screenshots", errors[0].detail["error"])

    def test_screenshot_requires_artifacts_directory(self):
        actions = FakeActionRegistry()
        provider = FakeProvider(supports_screenshots=True)
        document = flow([
            {"call": "fake.echo", "args": {"value": 1}, "screenshot": {"name": "shot"}},
        ])
        result = FlowRunner(actions, {"fake": provider}, {}).run(document)
        self.assertEqual(result.status, "error")
        self.assertIn("artifacts directory", result.error)

    def test_provider_cannot_escape_artifacts_directory(self):
        class EscapeProvider(FakeProvider):
            def capture_screenshot(self, session, request):
                # Return an absolute path outside the artifacts directory without writing it:
                # the runner must reject the escape on every platform before indexing it.
                target = request.path.parent.parent.parent / "outside.png"
                return {"path": str(target)}

        document = flow([
            {"call": "fake.echo", "args": {"value": 1}, "screenshot": {"name": "shot"}},
        ])
        result, _provider, _directory = self.run_flow(document, provider=EscapeProvider(supports_screenshots=True))
        self.assertEqual(result.status, "error")
        self.assertIn("must stay inside artifacts directory", result.error)

    def test_bytes_result_is_written_to_target(self):
        class BytesProvider(FakeProvider):
            def capture_screenshot(self, session, request):
                return b"\x89PNG\r\n\x1a\nbytes"

        document = flow([
            {"call": "fake.echo", "args": {"value": 1}, "screenshot": {"name": "shot"}},
        ])
        result, _provider, directory = self.run_flow(document, provider=BytesProvider(supports_screenshots=True))
        self.assertTrue(result.passed, result.error)
        self.assertEqual((directory / "shot.png").read_bytes(), b"\x89PNG\r\n\x1a\nbytes")

    def test_flow_schema_accepts_screenshot_modifier(self):
        document = flow([
            {
                "id": "step",
                "call": "fake.echo",
                "screenshot": [{
                    "name": "shot",
                    "label": "Label",
                    "role": "screenshot",
                    "when": "always",
                    "full_page": True,
                }],
            },
        ])
        self.assertEqual(validate(document, "flow"), [])
        invalid = flow([
            {"call": "fake.echo", "screenshot": {"when": "never", "unknown": 1}},
        ])
        self.assertTrue(validate(invalid, "flow"))

    def test_lint_reports_invalid_screenshot_specs(self):
        document = flow([
            {
                "call": "fake.echo",
                "screenshot": [
                    {"name": "bad name", "label": 3, "role": "", "when": "never", "full_page": "yes"},
                ],
            },
        ])
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "bad.flow.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            findings = lint_files([path], roots=[Path(temporary)])
        pointers = {(finding.code, finding.pointer) for finding in findings}
        for pointer in (
            "/steps/0/screenshot/0/name",
            "/steps/0/screenshot/0/label",
            "/steps/0/screenshot/0/role",
            "/steps/0/screenshot/0/when",
            "/steps/0/screenshot/0/full_page",
        ):
            self.assertIn(("FLOW-041", pointer), pointers)

    def test_fmt_canonicalizes_screenshot_keys(self):
        document = flow([
            {
                "call": "fake.echo",
                "continue_on_failure": True,
                "screenshot": {"full_page": True, "when": "failure", "role": "r", "label": "L", "name": "s"},
            },
        ])
        formatted = format_text(json.dumps(document))
        parsed = json.loads(formatted)
        step = parsed["steps"][0]
        self.assertEqual(
            list(step.keys()),
            ["kind", "call", "screenshot", "continue_on_failure"],
        )
        self.assertEqual(
            list(step["screenshot"].keys()),
            ["name", "label", "role", "when", "full_page"],
        )
        self.assertEqual(format_text(formatted), formatted)


if __name__ == "__main__":
    unittest.main()
