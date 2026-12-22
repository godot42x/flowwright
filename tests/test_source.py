from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright import source
from flowwright.evidence import flow_hash


class SourceDiscoveryTests(unittest.TestCase):
    def test_flow_files_cover_json_yaml_and_yml(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            nested = root / "nested"
            nested.mkdir()
            (root / "a.flow.json").write_text("{}", encoding="utf-8")
            (root / "b.flow.yaml").write_text("steps: []\n", encoding="utf-8")
            (nested / "c.flow.yml").write_text("steps: []\n", encoding="utf-8")
            (root / "notes.yaml").write_text("steps: []\n", encoding="utf-8")
            (root / "flow.json").write_text("{}", encoding="utf-8")
            found = source.flow_files(root)
        self.assertEqual([path.name for path in found], ["a.flow.json", "b.flow.yaml", "c.flow.yml"])
        self.assertEqual(source.flow_format(Path("x.flow.json")), "json")
        self.assertEqual(source.flow_format(Path("x.flow.yaml")), "yaml")
        self.assertEqual(source.flow_format(Path("x.flow.yml")), "yaml")
        self.assertEqual(source.flow_id_from_path(Path("sample.ui.a.flow.yaml")), "sample.ui.a")
        self.assertEqual(source.flow_id_from_path(Path("x.flow.json")), "x")

    def test_file_dispatch_uses_the_extension(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            yaml_only = "id: yaml.only\nschema: flowwright.flow/v1\nsteps: []\n"
            json_path = root / "a.flow.json"
            yaml_path = root / "a.flow.yaml"
            json_path.write_text(yaml_only, encoding="utf-8")
            yaml_path.write_text(yaml_only, encoding="utf-8")
            with self.assertRaises(source.FlowSourceError) as caught:
                source.parse_flow_file(json_path)
            self.assertIn("invalid JSON", caught.exception.message)
            self.assertEqual(source.parse_flow_file(yaml_path), {
                "id": "yaml.only",
                "schema": "flowwright.flow/v1",
                "steps": [],
            })


class SourceYamlTests(unittest.TestCase):
    def test_json_and_yaml_decode_to_equal_documents(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "source.equivalence",
            "title": "true",
            "run": {"provider": "fake"},
            "steps": [{
                "call": "fake.echo",
                "args": {
                    "value": True,
                    "count": 3,
                    "ratio": 0.5,
                    "nothing": None,
                    "labels": ["yes", "no", "on", "off"],
                    "date": "2024-01-02",
                },
            }],
        }
        yaml_text = """\
schema: flowwright.flow/v1
id: source.equivalence
title: "true"
run:
  provider: fake
steps:
  - call: fake.echo
    args:
      value: true
      count: 3
      ratio: 0.5
      nothing: null
      labels: [yes, no, on, off]
      date: 2024-01-02
"""
        json_document = source.parse_flow_text(json.dumps(document), "json")
        yaml_document = source.parse_flow_text(yaml_text, "yaml")
        self.assertEqual(yaml_document, json_document)
        self.assertEqual(flow_hash(yaml_document, {}, "v1"), flow_hash(json_document, {}, "v1"))

    def test_yaml_core_scalars_and_types(self):
        parsed = source.parse_flow_text(
            """\
truthy: [true, True, TRUE]
falsy: [false, False, FALSE]
strings: [yes, no, on, off, Y, N, "true", 'null']
dates: [2020-01-01, 2024-12-31T10:00:00Z]
nulls: [null, Null, NULL, ~, ]
empty:
ints: [0, 42, -7, 012, 0o17, 0x1f]
floats: [1.5, .5, 1., 1e3, -2.0e-2]
""",
            "yaml",
        )
        self.assertEqual(parsed["truthy"], [True, True, True])
        self.assertEqual(parsed["falsy"], [False, False, False])
        self.assertEqual(
            parsed["strings"],
            ["yes", "no", "on", "off", "Y", "N", "true", "null"],
        )
        self.assertEqual(parsed["dates"], ["2020-01-01", "2024-12-31T10:00:00Z"])
        self.assertEqual(parsed["nulls"], [None, None, None, None])
        self.assertIsNone(parsed["empty"])
        self.assertEqual(parsed["ints"], [0, 42, -7, 12, 15, 31])
        self.assertEqual(parsed["floats"], [1.5, 0.5, 1.0, 1000.0, -0.02])

    def test_yaml_aliases_decode_to_json_values(self):
        parsed = source.parse_flow_text(
            "base: &base {value: 1}\ncopy: *base\n", "yaml"
        )
        self.assertEqual(parsed, {"base": {"value": 1}, "copy": {"value": 1}})

    def test_duplicate_keys_are_rejected_with_location(self):
        with self.assertRaises(source.FlowSourceError) as caught:
            source.parse_flow_text("steps: []\nsteps: []\n", "yaml")
        self.assertIn("duplicate mapping key 'steps'", caught.exception.message)
        self.assertEqual((caught.exception.line, caught.exception.column), (2, 1))

    def test_non_string_keys_are_rejected(self):
        for text in ("true: 1\n", "1: value\n", "? [a, b]\n: 1\n"):
            with self.subTest(text=text):
                with self.assertRaises(source.FlowSourceError) as caught:
                    source.parse_flow_text(text, "yaml")
                self.assertIn("mapping keys must be strings", caught.exception.message)

    def test_non_json_yaml_values_are_rejected(self):
        cases = {
            "!!timestamp 2020-01-01": "unsupported YAML tag 'timestamp'",
            "!!binary aGk=": "unsupported YAML tag 'binary'",
            ".inf": "non-finite numbers are not supported",
            ".NaN": "non-finite numbers are not supported",
            "-.INF": "non-finite numbers are not supported",
            "!!bool maybe": "invalid YAML boolean",
            "!!int 1_000": "invalid YAML integer",
        }
        for scalar, expected in cases.items():
            with self.subTest(scalar=scalar):
                with self.assertRaises(source.FlowSourceError) as caught:
                    source.parse_flow_text(f"value: {scalar}\n", "yaml")
                self.assertIn(expected, caught.exception.message)

    def test_recursive_alias_is_rejected(self):
        with self.assertRaises(source.FlowSourceError) as caught:
            source.parse_flow_text("value: &loop [*loop]\n", "yaml")
        self.assertIn("recursive YAML alias", caught.exception.message)

    def test_syntax_errors_report_format_and_location(self):
        with self.assertRaises(source.FlowSourceError) as caught:
            source.parse_flow_text("value: [1, 2\n", "yaml")
        self.assertTrue(caught.exception.message.startswith("invalid YAML:"))
        self.assertIsNotNone(caught.exception.line)
        self.assertIsNotNone(caught.exception.column)

        with self.assertRaises(source.FlowSourceError) as caught:
            source.parse_flow_text('{"value": }', "json")
        self.assertTrue(caught.exception.message.startswith("invalid JSON:"))
        self.assertIsNotNone(caught.exception.line)
        self.assertIsNotNone(caught.exception.column)

    def test_multiple_yaml_documents_are_rejected(self):
        with self.assertRaises(source.FlowSourceError) as caught:
            source.parse_flow_text("a: 1\n---\nb: 2\n", "yaml")
        self.assertIn("invalid YAML", caught.exception.message)


if __name__ == "__main__":
    unittest.main()
