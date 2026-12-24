from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright import source
from flowwright.fmt import format_path, format_text, serialize_document

FIXTURES = Path(__file__).parent / "fixtures"


class FormatTests(unittest.TestCase):
    def test_sweep_fixture_is_canonical(self):
        path = FIXTURES / "flows" / "sweep.flow.json"
        text = path.read_text(encoding="utf-8")
        self.assertEqual(format_text(text), text)

    def test_format_is_idempotent(self):
        text = (FIXTURES / "flows" / "sweep.flow.json").read_text(encoding="utf-8")
        once = format_text(text)
        self.assertEqual(format_text(once), once)

    def test_yaml_fixture_is_canonical(self):
        text = (FIXTURES / "run" / "fake.flow.yaml").read_text(encoding="utf-8")
        self.assertEqual(format_text(text, "yaml"), text)

    def test_orders_top_level_and_step_keys(self):
        document = {
            "steps": [{
                "retry": {"attempts": 1},
                "description": "Wait one frame",
                "call": "demo.wait.frames",
                "args": {},
            }],
            "id": "format.order",
            "schema": "flowwright.flow/v1",
        }
        formatted = format_text(json.dumps(document))
        self.assertTrue(formatted.startswith('{\n  "schema"'))
        self.assertIn('"call": "demo.wait.frames"', formatted)
        self.assertIn('"description": "Wait one frame"', formatted)
        self.assertLess(formatted.index('"description"'), formatted.index('"call"'))
        self.assertLess(formatted.index('"call"'), formatted.index('"args"'))
        self.assertLess(formatted.index('"args"'), formatted.index('"retry"'))

    def test_orders_finally_after_steps(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "format.finally",
            "run": {"provider": "fake"},
            "steps": [{"call": "demo.wait.frames", "args": {"frames": 1}}],
            "finally": [{"call": "demo.wait.frames", "args": {"frames": 1}}],
        }
        formatted = format_text(json.dumps(document))
        self.assertLess(formatted.index('"steps"'), formatted.index('"finally"'))
        self.assertEqual(format_text(formatted), formatted)
        self.assertIn('"description"', format_text(json.dumps({
            **document,
            "finally": [{"description": "close", "call": "demo.wait.frames", "args": {}}],
        })))

    def test_orders_suite_and_tags_before_run(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "format.tags",
            "run": {"provider": "fake"},
            "tags": ["ui", "smoke"],
            "suite": "engine",
            "steps": [],
        }
        formatted = format_text(json.dumps(document))
        self.assertLess(formatted.index('"suite"'), formatted.index('"tags"'))
        self.assertLess(formatted.index('"tags"'), formatted.index('"run"'))
        self.assertEqual(format_text(formatted), formatted)

    def test_orders_soft_assertion_and_retry_predicates(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "format.predicates",
            "steps": [{
                "call": "fake.echo",
                "args": {},
                "assert": {
                    "soft": True,
                    "message": "soft failure",
                    "eq": 1,
                    "value": "${1}",
                },
                "retry": {
                    "when": "${error.category == 'assertion'}",
                    "on": ["assertion"],
                    "backoff_ms": 5,
                    "timeout_s": 2,
                    "attempts": 3,
                },
            }],
        }
        formatted = format_text(json.dumps(document))
        self.assertLess(formatted.index('"assert"'), formatted.index('"retry"'))
        self.assertLess(formatted.index('"message"'), formatted.index('"soft"'))
        self.assertLess(formatted.index('"eq"'), formatted.index('"message"'))
        self.assertLess(formatted.index('"attempts"'), formatted.index('"timeout_s"'))
        self.assertLess(formatted.index('"timeout_s"'), formatted.index('"backoff_ms"'))
        self.assertLess(formatted.index('"backoff_ms"'), formatted.index('"on"'))
        self.assertLess(formatted.index('"on"'), formatted.index('"when"'))

    def test_orders_timeout_fields(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "format.timeout",
            "run": {
                "covers": ["demo.wait"],
                "timeout_s": 30,
                "target": {"b": 1, "a": 2},
                "provider": "fake",
            },
            "steps": [{
                "retry": {"attempts": 2},
                "timeout_s": 5,
                "call": "fake.echo",
                "description": "Echo once within a step budget",
                "args": {},
            }],
        }
        formatted = format_text(json.dumps(document))
        self.assertLess(formatted.index('"provider"'), formatted.index('"target"'))
        self.assertLess(formatted.index('"target"'), formatted.index('"timeout_s": 30'))
        self.assertLess(formatted.index('"timeout_s": 30'), formatted.index('"covers"'))
        self.assertLess(formatted.index('"description"'), formatted.index('"kind": "call"'))
        self.assertLess(formatted.index('"kind": "call"'), formatted.index('"timeout_s": 5'))
        self.assertLess(formatted.index('"timeout_s": 5'), formatted.index('"call":'))
        self.assertLess(formatted.index('"call":'), formatted.index('"args"'))
        self.assertLess(formatted.index('"args"'), formatted.index('"retry"'))

    def test_free_form_keys_are_sorted(self):
        document = {"schema": "flowwright.flow/v1", "id": "format.free", "steps": [],
                    "run": {"provider": "demo", "target": {"z": 1, "a": 2}}}
        formatted = format_text(json.dumps(document))
        self.assertLess(formatted.index('"a"'), formatted.index('"z"'))

    def test_check_then_write(self):
        with tempfile.TemporaryDirectory() as temporary:
            original = FIXTURES / "flows" / "not_canonical.flow.json"
            target = Path(temporary) / "flow.flow.json"
            target.write_text(original.read_text(encoding="utf-8"), encoding="utf-8")
            self.assertTrue(format_path(target, check=True))
            self.assertTrue(format_path(target, check=False))
            self.assertFalse(format_path(target, check=True))

    def test_yaml_format_is_idempotent_and_uses_canonical_order(self):
        document = {
            "steps": [{"retry": {"attempts": 1}, "call": "demo.wait.frames", "args": {"z": 1, "a": 2}}],
            "id": "format.yaml",
            "schema": "flowwright.flow/v1",
        }
        formatted = format_text(
            "steps: []\nid: format.yaml\nschema: flowwright.flow/v1\n", "yaml"
        )
        self.assertTrue(formatted.startswith("schema: flowwright.flow/v1\nid: format.yaml\n"))
        self.assertNotIn("{}", formatted)
        parsed = source.parse_flow_text(formatted, "yaml")
        self.assertEqual(parsed, {
            "schema": "flowwright.flow/v1",
            "id": "format.yaml",
            "steps": [],
        })
        self.assertEqual(format_text(formatted, "yaml"), formatted)

        ordered = serialize_document(document, "yaml")
        self.assertLess(ordered.index("schema:"), ordered.index("id:"))
        self.assertLess(ordered.index("- kind: call"), ordered.index("call:"))
        self.assertLess(ordered.index("call:"), ordered.index("    args:"))
        self.assertLess(ordered.index("      a: 2"), ordered.index("      z: 1"))
        expected = {
            **document,
            "steps": [{**document["steps"][0], "kind": "call"}],
        }
        self.assertEqual(source.parse_flow_text(ordered, "yaml"), expected)
        self.assertEqual(format_text(ordered, "yaml"), ordered)

    def test_yaml_format_quotes_ambiguous_strings_and_roundtrips(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "format.scalars",
            "strings": [
                "yes", "no", "on", "off", "true", "null", "2020-01-01",
                "1.5", "0", "", "a: b", " leading", "trail ", "a # b",
            ],
            "scalars": {"bool": True, "none": None, "int": 1, "float": 1.0},
        }
        formatted = serialize_document(document, "yaml")
        self.assertIn("'yes'", formatted)
        self.assertIn("'2020-01-01'", formatted)
        self.assertIn("none: null", formatted)
        self.assertEqual(source.parse_flow_text(formatted, "yaml"), document)
        self.assertEqual(format_text(formatted, "yaml"), formatted)

    def test_yaml_format_uses_literal_blocks_for_multiline_strings(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "format.multiline",
            "description": "line one\nline two\n",
            "steps": [],
        }
        formatted = serialize_document(document, "yaml")
        self.assertIn("description: |\n  line one\n  line two\n", formatted)
        self.assertEqual(source.parse_flow_text(formatted, "yaml"), document)
        self.assertEqual(format_text(formatted, "yaml"), formatted)

    def test_yaml_format_path_and_comments(self):
        text = "# old comment\nid: format.comments\nschema: flowwright.flow/v1\nsteps: []\n"
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "flow.flow.yaml"
            target.write_text(text, encoding="utf-8")
            self.assertTrue(format_path(target, check=True))
            self.assertTrue(format_path(target))
            self.assertFalse(format_path(target, check=True))
            formatted = target.read_text(encoding="utf-8")
        self.assertNotIn("# old comment", formatted)
        self.assertTrue(formatted.startswith("schema: flowwright.flow/v1\n"))
        self.assertEqual(source.parse_flow_text(formatted, "yaml"), {
            "schema": "flowwright.flow/v1",
            "id": "format.comments",
            "steps": [],
        })


if __name__ == "__main__":
    unittest.main()
