from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.actions import ActionRegistry
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.workspace import ActionCatalog

CATALOG = ActionCatalog.from_snapshot({
    "schema": "flowwright.actions/v1",
    "registry_version": "metadata-test",
    "actions": [
        {
            "name": "demo.move",
            "description": "Move the demo actor with runtime-derived input.",
            "args": {"type": "object", "properties": {"key": {}, "speed": {}}},
            "effects": ["external"],
            "danger": "guarded",
            "metadata": {
                "dynamic_args": ["key", "speed"],
                "optional_dynamic_args": ["origin", "radius"],
                "paired_args": [["origin", "radius"]],
            },
        },
        {
            "name": "demo.exec",
            "description": "Run a guarded demo console command.",
            "args": {"type": "object", "properties": {"cmd": {"type": "string"}}},
            "effects": ["mutate"],
            "danger": "guarded",
            "metadata": {"forbidden_arg_substrings": {"cmd": ["teleport"]}},
        },
        {
            "name": "demo.forbidden",
            "description": "Forbidden demo action used only to test the lint rule.",
            "args": {"type": "object"},
            "effects": ["mutate"],
            "danger": "destructive",
            "metadata": {"forbidden": True, "reason": "never call from tests"},
        },
    ],
})


def lint_flow(steps):
    document = {
        "schema": "flowwright.flow/v1",
        "id": "test.metadata",
        "steps": steps,
    }
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "flow.flow.json"
        path.write_text(format_text(json.dumps(document)), encoding="utf-8")
        return lint_files([path], roots=[Path(temporary)], catalog=CATALOG)


class ActionMetadataTests(unittest.TestCase):
    def test_registry_metadata_roundtrips_into_snapshot(self):
        registry = ActionRegistry("meta-1")
        registry.register(
            "demo.action",
            lambda _ctx, _args: None,
            metadata={"dynamic_args": ["key"]},
            description="Demo action with metadata and a description.",
        )
        snapshot = registry.snapshot()
        self.assertEqual(
            snapshot["actions"][0]["metadata"], {"dynamic_args": ["key"]}
        )
        self.assertEqual(
            snapshot["actions"][0]["description"],
            "Demo action with metadata and a description.",
        )
        with self.assertRaises(Exception):
            registry.register("demo.bad", lambda _ctx, _a: None, metadata=["nope"])

    def test_dynamic_args_and_pairs_are_enforced(self):
        findings = lint_flow([
            {"description": "Hardcoded values", "call": "demo.move",
             "args": {"key": "W", "speed": 210}},
            {"description": "Unpaired scope", "call": "demo.move",
             "args": {"key": "${k}", "speed": "${s}", "origin": {"x": 1}}},
            {"description": "Missing required dynamic", "call": "demo.move",
             "args": {"key": "${k}"}},
        ])
        by_pointer = {(item.code, item.pointer) for item in findings}
        self.assertIn(("FLOW-044", "/steps/0/args/key"), by_pointer)
        self.assertIn(("FLOW-044", "/steps/0/args/speed"), by_pointer)
        self.assertIn(("FLOW-044", "/steps/1/args/origin"), by_pointer)
        self.assertIn(("FLOW-044", "/steps/2/args/speed"), by_pointer)

    def test_dynamic_expressions_and_balanced_pairs_pass(self):
        findings = lint_flow([
            {
                "description": "Runtime driven and balanced",
                "call": "demo.move",
                "args": {
                    "key": "${'k'}",
                    "speed": "${1}",
                    "origin": "${'origin'}",
                    "radius": "${1}",
                },
            },
        ])
        self.assertEqual(findings, [])

    def test_missing_action_description_is_reported(self):
        catalog = ActionCatalog.from_snapshot({
            "schema": "flowwright.actions/v1",
            "registry_version": "metadata-test",
            "actions": [{
                "name": "demo.nodesc",
                "args": {"type": "object"},
                "effects": [],
                "danger": "none",
            }],
        })
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.nodesc",
            "steps": [{"description": "Call an undescribed Action", "call": "demo.nodesc", "args": {}}],
        }
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flow.flow.json"
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            findings = lint_files([path], roots=[Path(temporary)], catalog=catalog)
        self.assertEqual(
            [(finding.code, finding.pointer) for finding in findings],
            [("FLOW-046", "/steps/0/args")],
        )
        self.assertIn("has no description", findings[0].message)

    def test_registry_description_validation_and_blank_snapshot(self):
        from flowwright.errors import ConfigurationError

        registry = ActionRegistry("meta-2")
        with self.assertRaises(ConfigurationError):
            registry.register("demo.bad", lambda _ctx, _args: None, description=123)
        registry.register("demo.blank", lambda _ctx, _args: None, description="   ")
        self.assertNotIn("description", registry.snapshot()["actions"][0])

    def test_forbidden_action_and_arg_substrings(self):
        findings = lint_flow([
            {"description": "Forbidden action", "call": "demo.forbidden", "args": {}},
            {"description": "Forbidden console command", "call": "demo.exec",
             "args": {"cmd": "Teleport 0 0 0"}},
        ])
        messages = [finding.message for finding in findings]
        self.assertTrue(any("forbidden in Flows" in message for message in messages))
        self.assertTrue(any("must not contain 'teleport'" in message for message in messages))
        self.assertTrue(all(finding.code == "FLOW-045" for finding in findings))


if __name__ == "__main__":
    unittest.main()
