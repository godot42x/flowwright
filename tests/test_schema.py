from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright import schema
from flowwright.actions import ActionRegistry
from flowwright.errors import ConfigurationError
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.runner import FlowRunner
from flowwright.workspace import load_action_manifest


class SchemaSubsetTests(unittest.TestCase):
    def test_shipped_schemas_use_only_the_supported_subset(self):
        for name in schema.SCHEMA_NAMES:
            with self.subTest(schema=name):
                self.assertIsNone(schema.validate_subschema(schema.load_schema(name)))

    def test_valid_schema_with_local_refs_and_combinators(self):
        document = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "https://flowwright.dev/test",
            "title": "Example",
            "description": "Supported subset",
            "$defs": {"name": {"type": "string", "pattern": "^[a-z]+$"}},
            "type": "object",
            "required": ["name", "kind"],
            "properties": {
                "name": {"$ref": "#/$defs/name"},
                "kind": {"enum": ["a", "b"]},
                "count": {"type": "integer", "minimum": 0, "maximum": 10},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 3,
                    "uniqueItems": True,
                },
            },
            "additionalProperties": False,
            "allOf": [{"not": {"required": ["forbidden"]}}],
            "if": {"properties": {"kind": {"const": "a"}}},
            "then": {"required": ["count"]},
            "else": {"required": ["tags"]},
        }
        self.assertIsNone(schema.validate_subschema(document))
        self.assertEqual(
            schema.validate_instance(document, {"name": "ok", "kind": "a", "count": 2}),
            [],
        )
        problems = schema.validate_instance(document, {"name": "BAD", "kind": "b"})
        self.assertTrue(any("does not match pattern" in message for message in problems))
        self.assertTrue(any("'tags' is a required property" in message for message in problems))

    def test_unsupported_and_malformed_keywords_are_rejected(self):
        cases = {
            "patternProperties": {"type": "object", "patternProperties": {"^x": {"type": "string"}}},
            "format": {"type": "string", "format": "uri"},
            "prefixItems": {"type": "array", "prefixItems": [{"type": "string"}]},
            "contains": {"type": "array", "contains": {"type": "string"}},
            "minProperties": {"type": "object", "minProperties": 1},
            "dependentRequired": {"type": "object", "dependentRequired": {"a": ["b"]}},
            "unevaluatedProperties": {"type": "object", "unevaluatedProperties": False},
            "nested format": {
                "type": "object",
                "properties": {"x": {"type": "string", "format": "email"}},
            },
            "external ref": {"$ref": "https://example.com/schema.json"},
            "unresolved ref": {"$ref": "#/$defs/missing"},
        }
        for label, document in cases.items():
            with self.subTest(case=label):
                self.assertIsNotNone(schema.validate_subschema(document))

        malformed = {
            "empty type": {"type": []},
            "bad type": {"type": "timestamp"},
            "duplicate type": {"type": ["string", "string"]},
            "bad title": {"title": 1},
            "empty enum": {"enum": []},
            "bad minItems": {"minItems": -1},
            "bool minLength": {"minLength": True},
            "bad uniqueItems": {"uniqueItems": "yes"},
            "bad minimum": {"minimum": "1"},
            "bad pattern type": {"pattern": 1},
            "bad pattern regex": {"pattern": "("},
            "items array": {"items": [{"type": "string"}]},
            "duplicate required": {"required": ["x", "x"]},
            "bad required": {"required": [1]},
            "not integer": {"not": 1},
            "bad allOf": {"allOf": {}},
        }
        for label, document in malformed.items():
            with self.subTest(case=label):
                self.assertIsNotNone(schema.validate_subschema(document))

    def test_boolean_schemas_and_ref_siblings(self):
        self.assertIsNone(schema.validate_subschema(True))
        document = {
            "$defs": {"base": {"type": "object"}},
            "$ref": "#/$defs/base",
            "required": ["x"],
        }
        self.assertIsNone(schema.validate_subschema(document))
        self.assertEqual(schema.validate_instance(document, {"x": 1}), [])
        self.assertIn(
            "'x' is a required property",
            schema.validate_instance(document, {})[0],
        )


class ActionAuthorSchemaTests(unittest.TestCase):
    def test_registry_rejects_invalid_arg_and_result_schemas_at_registration(self):
        registry = ActionRegistry()
        with self.assertRaises(ConfigurationError) as caught:
            registry.register(
                "bad.args",
                lambda _context, _args: {},
                args_schema={"type": "object", "format": "custom"},
            )
        self.assertIn("unsupported JSON Schema keyword", str(caught.exception))
        self.assertFalse(registry.has("bad.args"))

        with self.assertRaises(ConfigurationError) as caught:
            registry.register(
                "bad.result",
                lambda _context, _args: {},
                result_schema={"type": "object", "properties": {"x": {"pattern": "("}}},
            )
        self.assertIn("invalid regular expression", str(caught.exception))
        self.assertFalse(registry.has("bad.result"))

    def test_manifest_loading_rejects_unsupported_action_schema(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "actions.json"
            path.write_text(json.dumps({
                "schema": "flowwright.actions/v1",
                "registry_version": "v1",
                "actions": [{
                    "name": "bad.action",
                    "args": {"type": "object", "properties": {"x": {"format": "date"}}},
                }],
            }), encoding="utf-8")
            with self.assertRaises(ConfigurationError) as caught:
                load_action_manifest(path)
            self.assertIn("unsupported JSON Schema keyword", str(caught.exception))

    def test_runner_rejects_unsupported_flow_input_output_schemas(self):
        actions = FakeActionRegistry()
        for key in ("inputs", "outputs"):
            with self.subTest(key=key):
                flow = {
                    "schema": "flowwright.flow/v1",
                    "id": f"schema.bad.{key}",
                    "run": {"provider": "fake"},
                    "steps": [],
                    key: {"type": "object", "format": "custom"},
                }
                result = FlowRunner(actions, {"fake": FakeProvider()}).run(flow)
                self.assertEqual(result.status, "error")
                self.assertIn(f"{key} schema", result.error)
                self.assertIn("unsupported JSON Schema keyword", result.error)

    def test_runner_rejects_unsupported_called_flow_schema(self):
        actions = FakeActionRegistry()
        reusable = {
            "schema": "flowwright.flow/v1",
            "id": "schema.bad.reusable",
            "inputs": {"type": "object", "format": "custom"},
            "steps": [],
        }
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "schema.caller",
            "run": {"provider": "fake"},
            "steps": [{"call_flow": "schema.bad.reusable"}],
        }
        result = FlowRunner(
            actions, {"fake": FakeProvider()}, flows={"schema.bad.reusable": reusable}
        ).run(flow)
        self.assertEqual(result.status, "error")
        self.assertIn("inputs schema", result.error)
        self.assertIn("unsupported JSON Schema keyword", result.error)


if __name__ == "__main__":
    unittest.main()
