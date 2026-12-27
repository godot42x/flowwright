from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from flowwright import i18n, schema
from flowwright.actions import ActionRegistry
from flowwright.catalog import build_graph
from flowwright.errors import ConfigurationError
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.workspace import ActionCatalog

LOCALIZED = {"zh-CN": "打开启动地图", "en": "Open the startup map"}


def write_flow(document: dict) -> Path:
    directory = tempfile.mkdtemp()
    path = Path(directory) / "flow.flow.json"
    path.write_text(format_text(json.dumps(document)), encoding="utf-8")
    return path


class LocalizedTextHelperTests(unittest.TestCase):
    def test_resolve_text_language_fallbacks(self):
        self.assertEqual(i18n.resolve_text("plain"), "plain")
        self.assertEqual(i18n.resolve_text(LOCALIZED, "zh"), "打开启动地图")
        self.assertEqual(i18n.resolve_text(LOCALIZED, "zh-CN"), "打开启动地图")
        self.assertEqual(i18n.resolve_text(LOCALIZED, "en"), "Open the startup map")
        self.assertEqual(i18n.resolve_text(LOCALIZED, "en-US"), "Open the startup map")
        self.assertEqual(i18n.resolve_text(LOCALIZED), "打开启动地图")
        self.assertEqual(
            i18n.resolve_text({"zh-TW": "繁體", "default": "Default"}), "繁體"
        )
        self.assertEqual(
            i18n.resolve_text({"fr": "Bonjour", "default": "Default"}, "de"), "Default"
        )
        self.assertEqual(
            i18n.resolve_text({"fr": "Bonjour", "en": "Hello"}, "de"), "Bonjour"
        )
        self.assertEqual(i18n.resolve_text({"en": "  "}, "en"), "")
        self.assertEqual(i18n.resolve_text(None), "")
        self.assertEqual(i18n.resolve_text(3, "en"), "")

    def test_has_text_and_normalization(self):
        self.assertTrue(i18n.has_text(" x "))
        self.assertTrue(i18n.has_text(LOCALIZED))
        self.assertFalse(i18n.has_text("   "))
        self.assertFalse(i18n.has_text({}))
        self.assertFalse(i18n.has_text({"zh-CN": " ", "en": ""}))
        self.assertFalse(i18n.has_text(123))
        self.assertEqual(i18n.normalize_text("  hi  "), "hi")
        self.assertEqual(
            i18n.normalize_text({" zh-CN ": " 中文 ", "en": " ", "fr": "Français"}),
            {"zh-CN": "中文", "fr": "Français"},
        )
        with self.assertRaises(ValueError):
            i18n.normalize_text({"": "x"})
        with self.assertRaises(ValueError):
            i18n.normalize_text({"en": 1})
        with self.assertRaises(ValueError):
            i18n.normalize_text(123)


class LocalizedSchemaAndLintTests(unittest.TestCase):
    def test_flow_schema_accepts_localized_title_description_and_steps(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.i18n",
            "title": {"zh-CN": "本地化流程", "en": "Localized flow"},
            "description": LOCALIZED,
            "steps": [
                {
                    "description": {"zh-CN": "读取数据", "en": "Read data"},
                    "call": "fake.echo",
                    "args": {"value": 1},
                },
                {
                    "description": {"zh-CN": "分支", "en": "Branch"},
                    "if": "${true}",
                    "then": [
                        {
                            "description": {"zh-CN": "断言", "en": "Expect"},
                            "expect": {"value": "${true}", "eq": True},
                        },
                    ],
                },
            ],
        }
        self.assertEqual(schema.validate(document, "flow"), [])
        invalid = dict(document)
        invalid["steps"] = [{
            "description": {"zh-CN": 1},
            "call": "fake.echo",
            "args": {},
        }]
        self.assertTrue(schema.validate(invalid, "flow"))

    def test_suite_and_action_schemas_accept_localized_text(self):
        suite = {
            "schema": "flowwright.suite/v1",
            "id": "localized.suite",
            "title": {"zh-CN": "套件", "en": "Suite"},
            "description": LOCALIZED,
            "flows": ["test.i18n"],
        }
        self.assertEqual(schema.validate(suite, "suite"), [])
        action = {
            "schema": "flowwright.actions/v1",
            "actions": [{
                "name": "demo.read",
                "description": LOCALIZED,
                "args": {"type": "object"},
                "effects": [],
                "danger": "none",
            }],
        }
        self.assertEqual(schema.validate(action, "actions"), [])
        action["actions"][0]["description"] = {"zh-CN": 1}
        self.assertTrue(schema.validate(action, "actions"))

    def test_lint_accepts_localized_step_and_action_descriptions(self):
        catalog = ActionCatalog.from_snapshot({
            "schema": "flowwright.actions/v1",
            "registry_version": "i18n-1",
            "actions": [{
                "name": "demo.read",
                "description": LOCALIZED,
                "args": {"type": "object"},
                "effects": [],
                "danger": "none",
            }],
        })
        path = write_flow({
            "schema": "flowwright.flow/v1",
            "id": "test.i18n",
            "steps": [{
                "description": {"zh-CN": "读取数据", "en": "Read data"},
                "call": "demo.read",
                "args": {},
            }],
        })
        findings = lint_files(
            [path], roots=[path.parent], catalog=catalog,
            require_step_descriptions=True,
        )
        self.assertEqual(findings, [])

    def test_lint_rejects_blank_localized_descriptions(self):
        catalog = ActionCatalog.from_snapshot({
            "schema": "flowwright.actions/v1",
            "registry_version": "i18n-1",
            "actions": [{
                "name": "demo.read",
                "description": {"zh-CN": "  ", "en": ""},
                "args": {"type": "object"},
                "effects": [],
                "danger": "none",
            }],
        })
        path = write_flow({
            "schema": "flowwright.flow/v1",
            "id": "test.i18n",
            "steps": [{
                "description": {"zh-CN": " ", "en": ""},
                "call": "demo.read",
                "args": {},
            }],
        })
        findings = lint_files(
            [path], roots=[path.parent], catalog=catalog,
            require_step_descriptions=True,
        )
        codes = {finding.code for finding in findings}
        self.assertIn("FLOW-035", codes)
        self.assertIn("FLOW-046", codes)

    def test_graph_and_fmt_keep_localized_descriptions(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "test.i18n",
            "title": {"en": "Flow", "zh-CN": "流程"},
            "description": {"en": "Desc", "zh-CN": "描述"},
            "steps": [{
                "description": {"en": "Read data", "zh-CN": "读取数据"},
                "call": "fake.echo",
                "args": {"value": 1},
            }],
        }
        graph = build_graph(document)
        node = next(row for row in graph["nodes"] if row["id"] == "/steps/0")
        self.assertEqual(node["description"], {"en": "Read data", "zh-CN": "读取数据"})
        formatted = json.loads(format_text(json.dumps(document)))
        self.assertEqual(list(formatted["title"].keys()), ["en", "zh-CN"])
        self.assertEqual(list(formatted["description"].keys()), ["en", "zh-CN"])
        self.assertEqual(list(formatted["steps"][0]["description"].keys()), ["en", "zh-CN"])


class LocalizedActionRegistryTests(unittest.TestCase):
    def test_registry_snapshot_roundtrips_localized_description(self):
        registry = ActionRegistry("i18n-1")
        registry.register(
            "demo.read",
            lambda _context, _args: None,
            description={"zh-CN": " 读取演示数据 ", "en": " Read demo data ", "fr": "  "},
        )
        snapshot = registry.snapshot()
        description = snapshot["actions"][0]["description"]
        self.assertEqual(description, {"zh-CN": "读取演示数据", "en": "Read demo data"})
        self.assertIsNot(description, registry.snapshot()["actions"][0]["description"])

    def test_registry_rejects_invalid_localized_description(self):
        registry = ActionRegistry("i18n-1")
        with self.assertRaises(ConfigurationError):
            registry.register("demo.bad", lambda _c, _a: None, description={"en": 1})
        with self.assertRaises(ConfigurationError):
            registry.register("demo.empty-key", lambda _c, _a: None, description={"": "x"})
        registry.register(
            "demo.blank", lambda _c, _a: None, description={"zh-CN": " ", "en": ""}
        )
        self.assertNotIn("description", registry.snapshot()["actions"][0])


class ConsoleI18nCoverageTests(unittest.TestCase):
    """Keep React console literal translations from drifting from the ZH dictionary."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.web_src = Path(__file__).resolve().parent.parent / "web" / "src"
        cls.zh_source = (cls.web_src / "i18n" / "zh.ts").read_text(encoding="utf-8")
        cls.zh_keys = set(
            re.findall(
                r'^\s*"((?:\\.|[^"\\])*)":',
                cls.zh_source,
                flags=re.MULTILINE,
            )
        )

    def test_every_literal_console_translation_has_a_chinese_entry(self):
        literals: set[str] = set()
        for path in sorted(self.web_src.rglob("*")):
            if path.suffix not in (".ts", ".tsx"):
                continue
            source = path.read_text(encoding="utf-8")
            literals.update(
                re.findall(
                    r'(?<![\w.])t\(\s*"((?:\\.|[^"\\])*)"',
                    source,
                )
            )
            literals.update(
                re.findall(
                    r"(?<![\w.])t\(\s*'((?:[^'\\]|\\.)*)'",
                    source,
                )
            )
        missing = sorted(literals - self.zh_keys)
        self.assertEqual([], missing)

    def test_react_console_index_mounts_react_root(self):
        index = (Path(__file__).resolve().parent.parent / "web" / "index.html").read_text(
            encoding="utf-8"
        )
        self.assertIn('id="root"', index)
        self.assertIn("/src/main.tsx", index)


if __name__ == "__main__":
    unittest.main()
