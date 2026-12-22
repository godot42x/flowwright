from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.workspace import load_workspace

FIXTURES = Path(__file__).parent / "fixtures"
WORKSPACE = FIXTURES / "workspace.json"


def codes(findings) -> set[str]:
    return {finding.code for finding in findings}


class LintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace = load_workspace(WORKSPACE)

    def lint(self, name: str, **kwargs):
        path = FIXTURES / "flows" / f"{name}.flow.json"
        return lint_files([path], roots=self.workspace.roots, catalog=self.workspace.catalog, **kwargs)

    def lint_document(self, document, suffix: str = "json", **kwargs):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / f"flow.flow.{suffix}"
            path.write_text(format_text(json.dumps(document), suffix), encoding="utf-8")
            return lint_files(
                [path], roots=[Path(temporary)], catalog=self.workspace.catalog, **kwargs
            )

    def test_valid_sweep(self):
        findings = lint_files(
            [FIXTURES / "flows" / "sweep.flow.json"],
            roots=self.workspace.roots,
            catalog=self.workspace.catalog,
        )
        self.assertEqual(findings, [])

    def test_unknown_action(self):
        self.assertIn("FLOW-020", codes(self.lint("bad_unknown_action")))

    def test_unbound_variable(self):
        self.assertIn("FLOW-021", codes(self.lint("bad_binding")))

    def test_unknown_field(self):
        self.assertIn("FLOW-010", codes(self.lint("bad_unknown_field")))

    def test_step_shape(self):
        self.assertIn("FLOW-012", codes(self.lint("bad_step_shape")))

    def test_call_flow_missing_target(self):
        self.assertIn("FLOW-022", codes(self.lint("call_bad_target")))

    def test_call_flow_target_with_run(self):
        self.assertIn("FLOW-011", codes(self.lint("call_run_target")))

    def test_duplicate_binding(self):
        self.assertIn("FLOW-023", codes(self.lint("duplicate_bind")))

    def test_assert_requires_value(self):
        self.assertIn("FLOW-010", codes(self.lint("bad_assert")))

    def test_call_flow_cycle(self):
        self.assertIn("FLOW-022", codes(self.lint("cycle_a")))

    def test_format_check(self):
        self.assertIn("FLOW-002", codes(self.lint("not_canonical")))
        self.assertNotIn("FLOW-002", codes(self.lint("not_canonical", check_format=False)))

    def test_unknown_cover(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cover.flow.json"
            document = {
                "schema": "flowwright.flow/v1",
                "id": "bad.cover",
                "run": {"provider": "demo", "covers": ["demo.nope"]},
                "steps": [],
            }
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            findings = lint_files([path], roots=[Path(temporary)], catalog=self.workspace.catalog)
            self.assertIn("FLOW-024", codes(findings))

    def test_action_argument_shape(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "args.flow.json"
            document = {
                "schema": "flowwright.flow/v1",
                "id": "bad.args",
                "steps": [{"call": "demo.ui.dump", "args": {}}],
            }
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            findings = lint_files([path], roots=[Path(temporary)], catalog=self.workspace.catalog)
            self.assertIn("FLOW-030", codes(findings))

    def test_action_literal_arg_type(self):
        findings = self.lint_document({
            "schema": "flowwright.flow/v1",
            "id": "bad.literal_type",
            "steps": [{"call": "demo.wait.frames", "args": {"frames": "one"}}],
        })
        self.assertIn("FLOW-034", codes(findings))

    def test_action_expression_arg_type(self):
        findings = self.lint_document({
            "schema": "flowwright.flow/v1",
            "id": "bad.expression_type",
            "steps": [
                {"call": "demo.scene.get_active", "bind": "scene"},
                {"call": "demo.wait.frames", "args": {"frames": "${scene}"}},
            ],
        })
        self.assertIn("FLOW-034", codes(findings))

    def test_if_condition_type(self):
        findings = self.lint_document({
            "schema": "flowwright.flow/v1",
            "id": "bad.if_type",
            "steps": [
                {"call": "demo.scene.get_active", "bind": "scene"},
                {"if": "${scene}", "then": []},
            ],
        })
        self.assertIn("FLOW-034", codes(findings))

    def test_select_from_type(self):
        findings = self.lint_document({
            "schema": "flowwright.flow/v1",
            "id": "bad.select_type",
            "steps": [
                {"call": "demo.scene.get_active", "bind": "scene"},
                {"select": {"from": "${scene}"}},
            ],
        })
        self.assertIn("FLOW-034", codes(findings))

    def test_parallel_mutation_conflict(self):
        findings = self.lint_document({
            "schema": "flowwright.flow/v1",
            "id": "bad.parallel_mutation",
            "steps": [{
                "parallel": {"branches": [
                    [{"call": "demo.scene.load", "args": {"path": "a"}}],
                    [{"call": "demo.scene.load", "args": {"path": "b"}}],
                ]},
            }],
        })
        self.assertIn("FLOW-031", codes(findings))

    def test_parallel_reads_are_allowed(self):
        findings = self.lint_document({
            "schema": "flowwright.flow/v1",
            "id": "good.parallel_read",
            "steps": [{
                "parallel": {"branches": [
                    [{"call": "demo.wait.frames", "args": {"frames": 1}}],
                    [{"call": "demo.wait.frames", "args": {"frames": 1}}],
                ]},
            }],
        })
        self.assertNotIn("FLOW-031", codes(findings))

    def test_yaml_flow_lints_clean(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "yaml.clean",
            "steps": [{"call": "demo.wait.frames", "args": {"frames": 1}}],
        }
        findings = self.lint_document(document, suffix="yaml")
        self.assertEqual(findings, [])

    def test_step_descriptions_are_opt_in_and_report_nested_pointers(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "desc.missing",
            "steps": [
                {"call": "demo.wait.frames", "args": {"frames": 1}},
                {
                    "description": "Run a conditional branch",
                    "if": "${true}",
                    "then": [{"call": "demo.wait.frames", "args": {"frames": 1}}],
                    "else": [{"description": "  ", "call": "demo.wait.frames", "args": {"frames": 1}}],
                },
                {
                    "description": "Run a bounded loop",
                    "foreach": "${items}",
                    "as": "item",
                    "max_iterations": 2,
                    "steps": [{"call": "demo.wait.frames", "args": {"frames": 1}}],
                },
                {
                    "description": "Run two branches concurrently",
                    "parallel": {
                        "branches": [
                            [{"call": "demo.wait.frames", "args": {"frames": 1}}],
                            [{"description": "Wait one frame", "call": "demo.wait.frames", "args": {"frames": 1}}],
                        ],
                        "max_concurrency": 2,
                    },
                },
            ],
        }
        self.assertNotIn("FLOW-035", codes(self.lint_document(document)))
        findings = self.lint_document(document, require_step_descriptions=True)
        missing = [finding for finding in findings if finding.code == "FLOW-035"]
        self.assertEqual(
            [finding.pointer for finding in missing],
            [
                "/steps/0",
                "/steps/1/then/0",
                "/steps/1/else/0",
                "/steps/2/steps/0",
                "/steps/3/parallel/branches/0/0",
            ],
        )

    def test_finally_steps_are_linted_and_require_descriptions(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "desc.finally",
            "run": {"provider": "fake"},
            "steps": [{
                "description": "Wait one frame in the main sequence",
                "call": "demo.wait.frames",
                "args": {"frames": 1},
                "bind": "one",
            }],
            "finally": [{"call": "demo.wait.frames", "args": {"frames": 1}}],
        }
        findings = self.lint_document(document, require_step_descriptions=True)
        missing = [finding for finding in findings if finding.code == "FLOW-035"]
        self.assertEqual([finding.pointer for finding in missing], ["/finally/0"])
        findings = self.lint_document({
            **document,
            "finally": [{
                "description": "Wait one frame during cleanup",
                "call": "demo.wait.frames",
                "args": {"frames": 1},
            }],
        }, require_step_descriptions=True)
        self.assertEqual(findings, [])

    def test_soft_assertions_and_retry_predicates_are_type_checked(self):
        base = {
            "schema": "flowwright.flow/v1",
            "id": "assert.retry",
            "steps": [{
                "call": "demo.wait.frames",
                "args": {"frames": 1},
                "bind": "n",
                "assert": {"value": "${1}", "eq": 1, "soft": True},
                "retry": {
                    "attempts": 3,
                    "on": ["environment"],
                    "when": "${error.category == 'environment' && attempt < 3}",
                },
            }],
        }
        self.assertEqual(self.lint_document(base), [])

        bad_soft = json.loads(json.dumps(base))
        bad_soft["steps"][0]["assert"]["soft"] = "yes"
        self.assertIn("FLOW-010", codes(self.lint_document(bad_soft)))

        regex_number = json.loads(json.dumps(base))
        regex_number["steps"][0]["assert"] = {"value": "${1}", "regex": "x"}
        findings = self.lint_document(regex_number)
        self.assertIn("FLOW-034", codes(findings))
        self.assertIn("/steps/0/assert/value", [finding.pointer for finding in findings])

        range_string = json.loads(json.dumps(base))
        range_string["steps"][0]["assert"] = {
            "value": "${'x'}", "in_range": [1, 2],
        }
        self.assertIn("FLOW-034", codes(self.lint_document(range_string)))

        ordering_boolean = json.loads(json.dumps(base))
        ordering_boolean["steps"][0]["assert"] = {"value": "${true}", "gt": 1}
        self.assertIn("FLOW-034", codes(self.lint_document(ordering_boolean)))

        unbound_when = json.loads(json.dumps(base))
        unbound_when["steps"][0]["retry"]["when"] = "${missing == 1}"
        findings = self.lint_document(unbound_when)
        self.assertIn("FLOW-021", codes(findings))
        self.assertIn("/steps/0/retry/when", [finding.pointer for finding in findings])

        non_boolean_when = json.loads(json.dumps(base))
        non_boolean_when["steps"][0]["retry"]["when"] = "${error.category}"
        findings = self.lint_document(non_boolean_when)
        self.assertIn("FLOW-034", codes(findings))
        self.assertIn("/steps/0/retry/when", [finding.pointer for finding in findings])

        bad_on = json.loads(json.dumps(base))
        bad_on["steps"][0]["retry"]["on"] = ["timeout"]
        self.assertIn("FLOW-010", codes(self.lint_document(bad_on)))

    def test_requirements_are_checked_against_provider_capabilities(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "requirements.check",
            "run": {
                "provider": "demo",
                "requirements": ["desktop", "gpu"],
            },
            "steps": [],
        }
        findings = self.lint_document(
            document, provider_capabilities={"demo": ("desktop",)}
        )
        missing = [finding for finding in findings if finding.code == "FLOW-037"]
        self.assertEqual([finding.pointer for finding in missing], ["/run/requirements/1"])
        self.assertEqual(
            self.lint_document(
                document, provider_capabilities={"demo": ("desktop", "gpu")}
            ),
            [],
        )
        self.assertEqual(
            self.lint_document(document, provider_capabilities={}),
            [],
        )
        invalid = {
            **document,
            "run": {"provider": "demo", "requirements": ["Not Valid"]},
        }
        self.assertIn("FLOW-010", codes(self.lint_document(invalid)))

    def test_timeout_fields_validate_and_accept_step_timeout(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "timeout.valid",
            "run": {"provider": "demo", "timeout_s": 30},
            "steps": [{
                "description": "Wait one frame within a step budget",
                "call": "demo.wait.frames",
                "args": {"frames": 1},
                "timeout_s": 2,
            }],
        }
        self.assertEqual(self.lint_document(document), [])
        self.assertIn(
            "FLOW-010",
            codes(self.lint_document({
                **document,
                "run": {"provider": "demo", "timeout_s": 0},
            })),
        )
        self.assertIn(
            "FLOW-010",
            codes(self.lint_document({
                **document,
                "steps": [{**document["steps"][0], "timeout_s": -1}],
            })),
        )

    def test_reusable_flow_cannot_declare_finally(self):
        findings = self.lint_document({
            "schema": "flowwright.flow/v1",
            "id": "finally.reusable",
            "steps": [],
            "finally": [{
                "description": "Cleanup is only valid on runnable Flows",
                "call": "demo.wait.frames",
                "args": {"frames": 1},
            }],
        })
        self.assertIn("FLOW-036", codes(findings))
        self.assertIn("/finally", [finding.pointer for finding in findings if finding.code == "FLOW-036"])

    def test_step_description_lint_uses_supplied_text(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "desc.staged",
            "steps": [{"call": "demo.wait.frames", "args": {"frames": 1}}],
        }
        described = {
            "schema": "flowwright.flow/v1",
            "id": "desc.staged",
            "steps": [{
                "description": "Wait one frame using the staged editor",
                "call": "demo.wait.frames",
                "args": {"frames": 1},
            }],
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "desc.flow.json"
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            findings = lint_files(
                [path],
                roots=[root],
                catalog=self.workspace.catalog,
                require_step_descriptions=True,
                texts={path: format_text(json.dumps(described))},
            )
            self.assertEqual(findings, [])
            findings = lint_files(
                [path],
                roots=[root],
                catalog=self.workspace.catalog,
                require_step_descriptions=True,
                texts={path: format_text(json.dumps(document))},
            )
            self.assertEqual(codes(findings), {"FLOW-035"})

    def test_yaml_format_check_and_parse_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = root / "raw.flow.yaml"
            raw.write_text("steps: []\nid: yaml.raw\nschema: flowwright.flow/v1\n", encoding="utf-8")
            findings = lint_files([raw], roots=[root], catalog=self.workspace.catalog)
            self.assertIn("FLOW-002", codes(findings))
            findings = lint_files(
                [raw], roots=[root], catalog=self.workspace.catalog, check_format=False
            )
            self.assertNotIn("FLOW-002", codes(findings))

            broken = root / "broken.flow.yaml"
            broken.write_text("schema: flowwright.flow/v1\nsteps: [\n", encoding="utf-8")
            findings = lint_files([broken], roots=[root], catalog=self.workspace.catalog)
            self.assertEqual(codes(findings), {"FLOW-001"})
            self.assertIsNotNone(findings[0].line)

            duplicate = root / "duplicate.flow.yaml"
            duplicate.write_text(
                "schema: flowwright.flow/v1\nid: yaml.dup\nid: yaml.dup\nsteps: []\n",
                encoding="utf-8",
            )
            findings = lint_files([duplicate], roots=[root], catalog=self.workspace.catalog)
            self.assertEqual(codes(findings), {"FLOW-001"})
            self.assertIn("duplicate mapping key", findings[0].message)

    def test_call_flow_indexes_yaml_and_json_together(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "parent.flow.json").write_text(format_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "mixed.parent",
                "steps": [{"call_flow": "mixed.child"}],
            })), encoding="utf-8")
            (root / "child.flow.yaml").write_text(format_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "mixed.child",
                "steps": [],
            }), "yaml"), encoding="utf-8")
            findings = lint_files(
                [root / "parent.flow.json"], roots=[root], catalog=self.workspace.catalog
            )
        self.assertNotIn("FLOW-022", codes(findings))

    def test_duplicate_flow_id_across_source_formats(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            document = {
                "schema": "flowwright.flow/v1",
                "id": "yaml.duplicate_id",
                "steps": [],
            }
            json_path = root / "one.flow.json"
            json_path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            (root / "two.flow.yaml").write_text(
                format_text(json.dumps(document), "yaml"), encoding="utf-8"
            )
            findings = lint_files([json_path], roots=[root], catalog=self.workspace.catalog)
        self.assertIn("FLOW-022", codes(findings))

    def test_parallel_bindings_do_not_leak(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "parallel.flow.json"
            document = {
                "schema": "flowwright.flow/v1",
                "id": "bad.parallel_scope",
                "steps": [
                    {
                        "parallel": {
                            "branches": [
                                [{"call": "demo.scene.get_active", "bind": "branch_value"}]
                            ]
                        }
                    },
                    {"call": "demo.wait.frames", "args": {"frames": "${branch_value}"}},
                ],
            }
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            findings = lint_files([path], roots=[Path(temporary)], catalog=self.workspace.catalog)
            self.assertIn("FLOW-021", codes(findings))


if __name__ == "__main__":
    unittest.main()
