from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.otel import build_document, load_and_validate, validate, write_otel
from flowwright.runner import FlowRunner

from .test_cli import invoke


def make_flow():
    return {
        "schema": "flowwright.flow/v1",
        "id": "otel.flow",
        "run": {"provider": "fake"},
        "steps": [
            {"call": "fake.echo", "args": {"value": 3}, "bind": "x",
             "assert": {"value": "${x}", "eq": 3}},
            {"call": "fake.list", "args": {"items": [1, 2]}, "bind": "items"},
        ],
    }


class OtelExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.flow = make_flow()
        self.result = FlowRunner(
            FakeActionRegistry(), {"fake": FakeProvider()}, {self.flow["id"]: self.flow}
        ).run(self.flow)

    def test_export_is_valid_and_has_a_flow_root(self):
        document = build_document(self.result.trace, flow_id=self.flow["id"])
        self.assertEqual(validate(document), [])
        spans = document["resourceSpans"][0]["scopeSpans"][0]["spans"]
        roots = [span for span in spans if "parentSpanId" not in span]
        self.assertTrue(any(span["name"] == "flow otel.flow" for span in roots))
        steps = [span for span in spans if span["name"].startswith("step ")]
        self.assertTrue(steps)
        for step in steps:
            self.assertIn("parentSpanId", step)
        actions = [span for span in spans if span["name"] == "action fake.echo"]
        self.assertEqual(len(actions), 1)
        self.assertIn("parentSpanId", actions[0])

    def test_finally_pointer_exports_as_a_step_span(self):
        flow = make_flow()
        flow["finally"] = [{"call": "fake.echo", "args": {"value": "cleanup"}}]
        result = FlowRunner(
            FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}
        ).run(flow)
        document = build_document(result.trace, flow_id=flow["id"])
        self.assertEqual(validate(document), [])
        spans = document["resourceSpans"][0]["scopeSpans"][0]["spans"]
        step = next(span for span in spans if span["name"] == "step /finally/0")
        self.assertIn("parentSpanId", step)
        self.assertTrue(any(
            span.get("parentSpanId") == step["spanId"]
            and span["name"] == "action fake.echo"
            for span in spans
        ))

    def test_timeout_and_lifecycle_events_export_as_events_on_error_spans(self):
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "otel.timeout",
            "run": {"provider": "fake", "timeout_s": 0.05},
            "steps": [{"call": "fake.sleep", "args": {"seconds": 0.5}, "timeout_s": 0.02}],
        }
        result = FlowRunner(
            FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}
        ).run(flow)
        document = build_document(result.trace, flow_id=flow["id"])
        self.assertEqual(validate(document), [])
        spans = document["resourceSpans"][0]["scopeSpans"][0]["spans"]
        events = {
            event["name"]: event
            for span in spans
            for event in span.get("events", [])
        }
        for kind in ("timeout", "provider.abort", "provider.capture_failure"):
            self.assertIn(kind, events)
        attributes = {
            attribute["key"]: attribute["value"]
            for attribute in events["timeout"]["attributes"]
        }
        self.assertIn("flow.reason", attributes)
        step = next(span for span in spans if span["name"] == "step /steps/0")
        flow_span = next(span for span in spans if span["name"] == "flow otel.timeout")
        self.assertEqual(step["status"]["code"], 2)
        self.assertEqual(flow_span["status"]["code"], 2)

    def test_write_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "trace.otel.json"
            write_otel(path, self.result.trace, flow_id=self.flow["id"])
            document, problems = load_and_validate(path)
        self.assertEqual(problems, [])
        self.assertIsInstance(document, dict)

    def test_write_otel_redacts_secret_attributes(self):
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "otel.redact",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.echo", "args": {"value": "password=hunter2"}}],
        }
        result = FlowRunner(
            FakeActionRegistry(), {"fake": FakeProvider()}, {flow["id"]: flow}
        ).run(flow)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "trace.otel.json"
            write_otel(path, result.trace, flow_id=flow["id"])
            text = path.read_text(encoding="utf-8")
            document, problems = load_and_validate(path)
        self.assertEqual(problems, [])
        self.assertIsInstance(document, dict)
        self.assertNotIn("hunter2", text)
        self.assertIn("[REDACTED]", text)

    def test_validator_rejects_broken_documents(self):
        base = build_document(self.result.trace, flow_id=self.flow["id"])

        def broken(mutator):
            document = copy.deepcopy(base)
            mutator(document)
            return validate(document)

        spans = lambda document: document["resourceSpans"][0]["scopeSpans"][0]["spans"]
        duplicate = broken(lambda document: spans(document).append(copy.deepcopy(spans(document)[0])))
        self.assertTrue(any("duplicated" in problem for problem in duplicate))

        def missing_parent(document):
            spans(document)[1]["parentSpanId"] = "0" * 16

        self.assertTrue(any("not present" in problem for problem in broken(missing_parent)))
        self.assertTrue(
            any(
                "ends before" in problem
                for problem in broken(
                    lambda document: spans(document)[0].__setitem__("endTimeUnixNano", "1")
                )
            )
        )
        self.assertTrue(
            any(
                "traceId" in problem
                for problem in broken(lambda document: spans(document)[0].__setitem__("traceId", "x"))
            )
        )
        self.assertTrue(
            any(
                "status.code" in problem
                for problem in broken(
                    lambda document: spans(document)[0].__setitem__("status", {"code": 9})
                )
            )
        )
        self.assertTrue(
            any(
                "resourceSpans" in problem
                for problem in broken(lambda document: document.__setitem__("resourceSpans", []))
            )
        )


class OtelCliTests(unittest.TestCase):
    def test_run_writes_a_checkable_otel_file(self):
        fixtures = Path(__file__).parent / "fixtures"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            otel = root / "trace.otel.json"
            code, out, err = invoke([
                "run", str(fixtures / "run" / "fake.flow.json"),
                "--artifacts", str(root / "artifacts"), "--otel", str(otel),
            ])
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["otel"], str(otel))
            code, _out, err = invoke(["otel-check", str(otel)])
        self.assertEqual(code, 0, err)
        self.assertIn("span(s), structure OK", _out)


if __name__ == "__main__":
    unittest.main()
