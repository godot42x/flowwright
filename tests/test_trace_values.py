from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from flowwright.artifacts import EvidencePolicy
from flowwright.evidence import write_evidence
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.runner import FlowRunner
from flowwright.workspace import ActionCatalog


class TraceValueBudgetTests(unittest.TestCase):
    def test_large_args_and_results_spill_and_bindings_stay_intact(self):
        actions = FakeActionRegistry()
        big_args: dict[str, object] = {}
        big_result: dict[str, object] = {}

        def produce(_context, args):
            big_args.update(args)
            value = {"text": "y" * 3000, "count": 7}
            big_result.update(value)
            return value

        actions.register("test.big", produce)
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "trace.budget",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "call": "test.big",
                    "args": {"blob": "x" * 2000, "token": "abc123"},
                    "bind": "result",
                    "assert": {"value": "${size(result.text)}", "eq": 3000},
                },
                {
                    "call": "test.big",
                    "args": {"blob": "x" * 2000, "token": "abc123"},
                    "bind": "again",
                    "assert": {"value": "${again.count}", "eq": 7},
                },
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
                result,
                flow,
                {flow["id"]: flow},
                ActionCatalog(),
                directory,
                "fake",
                policy=EvidencePolicy(max_value_bytes=512),
            )
            raw_lines = paths.trace.read_text(encoding="utf-8").splitlines()
            manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
            spilled = {
                entry["path"]: (directory / entry["path"]).read_bytes()
                for entry in manifest["trace_values"]
            }
            trace_text = "\n".join(raw_lines)
        self.assertNotIn("abc123", trace_text)
        self.assertNotIn("y" * 300, trace_text)
        self.assertLess(max(len(line.encode("utf-8")) for line in raw_lines), 1500)

        events = [json.loads(line) for line in raw_lines]
        actions_events = [e for e in events if e["kind"] == "action"]
        result_events = [e for e in events if e["kind"] == "action.result"]
        self.assertEqual(len(actions_events), 2)
        self.assertIn("$artifact", actions_events[0]["detail"]["args"])
        self.assertIn("$artifact", result_events[0]["detail"]["result"])
        self.assertEqual(
            actions_events[0]["detail"]["args"]["$artifact"],
            actions_events[1]["detail"]["args"]["$artifact"],
        )
        self.assertEqual(
            result_events[0]["detail"]["result"]["$artifact"],
            result_events[1]["detail"]["result"]["$artifact"],
        )

        entries = manifest["trace_values"]
        self.assertEqual(len(entries), 2)
        self.assertEqual(sorted(entry["references"] for entry in entries), [2, 2])
        for entry in entries:
            content = spilled[entry["path"]]
            self.assertEqual(entry["size"], len(content))
            self.assertEqual(entry["sha256"], hashlib.sha256(content).hexdigest())
        spilled_values = [
            json.loads(content.decode("utf-8")) for content in spilled.values()
        ]
        self.assertIn({"blob": "x" * 2000, "token": "[REDACTED]"}, spilled_values)
        self.assertIn({"text": "y" * 3000, "count": 7}, spilled_values)
        self.assertEqual(big_args["token"], "abc123")
        self.assertEqual(big_result["count"], 7)
        self.assertEqual(len(big_result["text"]), 3000)

    def test_values_within_budget_stay_inline_and_no_spill_files_are_written(self):
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "trace.budget.inline",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.echo", "args": {"value": {"ok": True}}}],
        }
        result = FlowRunner(
            FakeActionRegistry(),
            {"fake": FakeProvider()},
            {flow["id"]: flow},
        ).run(flow)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            paths = write_evidence(
                result,
                flow,
                {flow["id"]: flow},
                ActionCatalog(),
                directory,
                "fake",
                policy=EvidencePolicy(max_value_bytes=1024),
            )
            manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
            events = [
                json.loads(line)
                for line in paths.trace.read_text(encoding="utf-8").splitlines()
            ]
            spill_dir_exists = (directory / "trace-values").exists()
        self.assertEqual(manifest["trace_values"], [])
        self.assertFalse(spill_dir_exists)
        action_event = next(event for event in events if event["kind"] == "action")
        self.assertEqual(action_event["detail"]["args"], {"value": {"ok": True}})

    def test_evidence_policy_validates_max_value_bytes(self):
        policy = EvidencePolicy.from_config({"max_value_bytes": 128})
        self.assertEqual(policy.max_value_bytes, 128)
        for value in (0, -1, True, "128"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    EvidencePolicy.from_config({"max_value_bytes": value})
        with self.assertRaises(ValueError):
            EvidencePolicy.from_config({"unknown": 1})


if __name__ == "__main__":
    unittest.main()
