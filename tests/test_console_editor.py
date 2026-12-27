from __future__ import annotations

import json
import re
import tempfile
import unittest
import urllib.request
from pathlib import Path

from flowwright.console import create_server
from flowwright.fmt import format_text

from .test_console import get_json, post_json, running


def write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


class ConsoleEditorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        write_json(self.root / "actions.json", {
            "schema": "flowwright.actions/v1",
            "registry_version": "editor-1",
            "actions": [{
                "name": "test.read",
                "description": "Read a fixture marker for the console editor.",
                "args": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "path": {"type": "string"},
                        "limit": {"type": "integer"},
                        "mode": {"enum": ["fast", "slow"]},
                    },
                    "required": ["path"],
                },
                "result": {"type": "object"},
                "effects": ["read"],
                "danger": "none",
                "providers": ["fake"],
            }],
        })
        write_json(self.root / "flows" / "root.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "editor.root",
            "title": "Editor root",
            "run": {"provider": "fake"},
            "steps": [
                {
                    "description": "Read a marker",
                    "call": "test.read",
                    "args": {"path": "a"},
                    "bind": "out",
                },
            ],
        })
        (self.root / "flows" / "yaml.flow.yaml").write_text(
            "schema: flowwright.flow/v1\nid: editor.yaml\nsteps: []\n", encoding="utf-8"
        )
        write_json(self.root / "workspace.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{"manifest": "actions.json"}],
            "artifact_root": "evidence",
        })

    def test_editor_page_schema_and_assets(self):
        with running(self.root / "workspace.json") as base:
            with urllib.request.urlopen(base + "/editor", timeout=5) as response:
                page = response.read().decode("utf-8")
            self.assertIn("Flow editor", page)
            with urllib.request.urlopen(base + "/", timeout=5) as index_response:
                index = index_response.read().decode("utf-8")
            self.assertIn('id="root"', index)
            asset = re.search(r'src="(/assets/[^"]+\.js)"', index)
            self.assertIsNotNone(asset)
            with urllib.request.urlopen(base + asset.group(1), timeout=5) as bundle_response:
                bundle = bundle_response.read().decode("utf-8")
            self.assertIn("/editor", bundle)
            with urllib.request.urlopen(base + "/editor.js", timeout=5) as script_response:
                script = script_response.read().decode("utf-8")
            self.assertIn("/api/editor/schema", script)
            self.assertIn("defaultStep", script)
            schema_payload = get_json(base + "/api/editor/schema")
            self.assertEqual(schema_payload["schema"], "flowwright.console.editor/v1")
            self.assertIn("call", schema_payload["kinds"])
            self.assertIn("let", schema_payload["kinds"])
            self.assertIn("expect", schema_payload["kinds"])
            self.assertIn("await", schema_payload["kinds"])
            self.assertIn("properties", schema_payload["step"])
            action = next(
                item for item in schema_payload["actions"] if item["name"] == "test.read"
            )
            self.assertEqual(action["args"]["properties"]["path"]["type"], "string")

    def test_get_document_and_save_roundtrip_with_canonical_format(self):
        with running(self.root / "workspace.json") as base:
            document_payload = get_json(base + "/api/flows/editor.root/document")
            self.assertEqual(document_payload["schema"], "flowwright.console.flow-document/v1")
            self.assertEqual(document_payload["format"], "json")
            self.assertTrue(document_payload["editable"])
            document = document_payload["document"]

            document["steps"].append({
                "description": "Compute a derived value",
                "let": "derived",
                "value": "${2 + 3}",
            })
            document["steps"].append({
                "description": "Assert the derived value",
                "expect": {"checks": [{"value": "${derived}", "eq": 5, "message": "derived is 5"}]},
            })
            status, saved = post_json(
                base + "/api/flows/editor.root/document", {"document": document}
            )
            self.assertEqual(status, 200, saved)
            self.assertTrue(saved["ok"])
            self.assertEqual(saved["diagnostics"], [])
            self.assertEqual(
                [step["kind"] for step in saved["document"]["steps"]],
                ["call", "let", "expect"],
            )
            on_disk = (self.root / "flows" / "root.flow.json").read_text(encoding="utf-8")
            self.assertEqual(on_disk, format_text(json.dumps(saved["document"])))
            reloaded = get_json(base + "/api/flows/editor.root/document")
            self.assertEqual(reloaded["document"], saved["document"])
            graph = reloaded["graph"]
            self.assertEqual(len(graph["nodes"]), 4)

    def test_save_rejects_lint_findings_without_writing(self):
        original = (self.root / "flows" / "root.flow.json").read_text(encoding="utf-8")
        with running(self.root / "workspace.json") as base:
            document = get_json(base + "/api/flows/editor.root/document")["document"]
            document["steps"][0]["call"] = "missing.action"
            status, rejected = post_json(
                base + "/api/flows/editor.root/document", {"document": document}
            )
            self.assertEqual(status, 422)
            self.assertFalse(rejected["ok"])
            codes = {item["code"] for item in rejected["diagnostics"]}
            self.assertIn("FLOW-020", codes)
            self.assertEqual(
                (self.root / "flows" / "root.flow.json").read_text(encoding="utf-8"),
                original,
            )

    def test_save_rejects_id_change_yaml_and_wrong_content_type(self):
        original = (self.root / "flows" / "root.flow.json").read_text(encoding="utf-8")
        with running(self.root / "workspace.json") as base:
            document = get_json(base + "/api/flows/editor.root/document")["document"]
            document["id"] = "other.flow"
            status, body = post_json(
                base + "/api/flows/editor.root/document", {"document": document}
            )
            self.assertEqual(status, 400)
            self.assertIn("Flow id", body["error"])
            status, body = post_json(
                base + "/api/flows/editor.yaml/document", {"document": {"id": "editor.yaml"}}
            )
            self.assertEqual(status, 400)
            self.assertIn("*.flow.json", body["error"])
            status, body = post_json(
                base + "/api/flows/editor.root/document",
                {"document": {}},
                content_type="text/plain",
            )
            self.assertEqual(status, 415)
            self.assertEqual(
                (self.root / "flows" / "root.flow.json").read_text(encoding="utf-8"),
                original,
            )


if __name__ == "__main__":
    unittest.main()
