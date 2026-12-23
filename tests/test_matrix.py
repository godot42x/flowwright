from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from flowwright.matrix import (
    execute_matrix,
    expand,
    load_matrix,
    matrix_id,
    merge_summaries,
    parse_shard,
    select_shard,
    summary_document,
)
from flowwright.errors import ConfigurationError, UsageError

from .test_cli import invoke


def write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


class MatrixExpansionTests(unittest.TestCase):
    def document(self):
        return {
            "schema": "flowwright.matrix/v1",
            "flows": ["a", "b"],
            "axes": [
                {"name": "lang", "values": ["py", "cpp"]},
                {"name": "mode", "values": ["fast", "slow"]},
            ],
        }

    def test_cartesian_order_is_stable(self):
        cells = expand(self.document())
        self.assertEqual(len(cells), 8)
        self.assertEqual(cells[0].flow_id, "a")
        self.assertEqual(cells[0].inputs, {"lang": "py", "mode": "fast"})
        self.assertEqual(cells[3].inputs, {"lang": "cpp", "mode": "slow"})
        self.assertEqual(cells[4].flow_id, "b")
        self.assertEqual([cell.index for cell in cells], list(range(8)))

    def test_sharding_covers_every_cell_once(self):
        cells = expand(self.document())
        for count in (1, 2, 3, 5):
            covered = [
                cell.index
                for index in range(1, count + 1)
                for cell in select_shard(cells, index, count)
            ]
            self.assertEqual(sorted(covered), list(range(8)), count)

    def test_shard_parser(self):
        self.assertEqual(parse_shard("2/3"), (2, 3))
        for value in ("2", "0/2", "3/2", "x/2"):
            with self.assertRaises(UsageError, msg=value):
                parse_shard(value)

    def test_duplicate_axis_names_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "matrix.json"
            document = self.document()
            document["axes"][1]["name"] = "lang"
            write_json(path, document)
            with self.assertRaises(ConfigurationError):
                load_matrix(path)


class MatrixSummaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.document = {
            "schema": "flowwright.matrix/v1",
            "flows": ["a"],
            "axes": [{"name": "x", "values": [1, 2]}],
        }

    def cell(self, index, status="passed", code=0, flaky=False):
        return {
            "id": f"a#{index}",
            "index": index,
            "flow_id": "a",
            "inputs": {"x": index + 1},
            "status": status,
            "exit_code": code,
            "flaky": flaky,
            "attempts": [],
            "artifacts": None,
            "error": None,
        }

    def test_summary_and_merge(self):
        left = summary_document(self.document, [self.cell(0)], shard=(1, 2), flake_budget=0.0)
        right = summary_document(self.document, [self.cell(1)], shard=(2, 2), flake_budget=0.0)
        merged = merge_summaries([left, right])
        self.assertEqual(merged["matrix_id"], matrix_id(self.document))
        self.assertEqual([cell["id"] for cell in merged["cells"]], ["a#0", "a#1"])
        self.assertEqual(merged["totals"]["passed"], 2)
        self.assertEqual(merged["exit_code"], 0)
        self.assertEqual(len(merged["shards"]), 2)
        with self.assertRaises(ConfigurationError):
            merge_summaries([left, left])
        other = summary_document(
            {**self.document, "flows": ["b"]}, [self.cell(0)], shard=(1, 2), flake_budget=0.0
        )
        with self.assertRaises(ConfigurationError):
            merge_summaries([left, other])

    def test_merge_preserves_lifecycle_and_its_failure(self):
        left = summary_document(self.document, [self.cell(0)], shard=(1, 2), flake_budget=0.0)
        left["lifecycle"] = {
            "setup": [{"id": "setup", "status": "failed", "exit_code": 1}],
            "teardown": [{"id": "teardown", "status": "passed", "exit_code": 0}],
        }
        right = summary_document(self.document, [self.cell(1)], shard=(2, 2), flake_budget=0.0)
        merged = merge_summaries([left, right])
        self.assertEqual(len(merged["lifecycle"]["setup"]), 1)
        self.assertEqual(len(merged["lifecycle"]["teardown"]), 1)
        self.assertEqual(merged["exit_code"], 1)

    def test_suite_modifier_statuses_are_counted_without_changing_legacy_totals(self):
        cells = [
            self.cell(0),
            {**self.cell(1), "status": "skipped", "exit_code": 0},
            {**self.cell(2), "status": "xfailed", "exit_code": 0},
            {**self.cell(3), "status": "quarantined", "exit_code": 0},
        ]
        summary = summary_document(
            {"schema": "flowwright.matrix/v1", "flows": ["a"], "axes": [{"name": "x", "values": [1]}]},
            cells,
            shard=None,
            flake_budget=0.0,
        )
        self.assertEqual(summary["totals"]["passed"], 1)
        self.assertEqual(summary["totals"]["skipped"], 1)
        self.assertEqual(summary["totals"]["xfailed"], 1)
        self.assertEqual(summary["totals"]["quarantined"], 1)
        self.assertEqual(summary["exit_code"], 0)

    def test_flake_budget_changes_the_exit_code(self):
        flaky = summary_document(
            self.document, [self.cell(0, flaky=True), self.cell(1)], shard=None, flake_budget=0.0
        )
        self.assertEqual(flaky["exit_code"], 1)
        allowed = summary_document(
            self.document, [self.cell(0, flaky=True), self.cell(1)], shard=None, flake_budget=0.5
        )
        self.assertEqual(allowed["exit_code"], 0)

    def test_hard_failures_win_over_the_flake_budget(self):
        failed = summary_document(
            self.document,
            [self.cell(0, status="failed", code=1), self.cell(1, flaky=True)],
            shard=None,
            flake_budget=1.0,
        )
        self.assertEqual(failed["exit_code"], 1)


class MatrixCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for flow_id in ("matrix.alpha", "matrix.beta"):
            write_json(self.root / "flows" / f"{flow_id}.flow.json", {
                "schema": "flowwright.flow/v1",
                "id": flow_id,
                "run": {"provider": "fake"},
                "inputs": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"lang": {"type": "string"}},
                    "required": ["lang"],
                },
                "steps": [],
            })
        write_json(self.root / "workspace.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "artifact_root": "evidence",
        })
        self.workspace = str(self.root / "workspace.json")
        self.matrix = self.root / "matrix.json"
        write_json(self.matrix, {
            "schema": "flowwright.matrix/v1",
            "flows": ["matrix.alpha", "matrix.beta"],
            "axes": [{"name": "lang", "values": ["py", "cpp"]}],
        })

    def run_matrix(self, *extra: str):
        code, out, err = invoke([
            "matrix", "--workspace", self.workspace, "--matrix", str(self.matrix),
            "--artifacts", str(self.root / "evidence"), *extra,
        ])
        return code, json.loads(out) if out.strip() else None, err

    def test_full_matrix_writes_one_evidence_directory_per_cell(self):
        code, summary, err = self.run_matrix()
        self.assertEqual(code, 0, err)
        self.assertEqual(summary["schema"], "flowwright.matrix-summary/v1")
        self.assertEqual(summary["totals"], {
            "cells": 4, "passed": 4, "failed": 0, "error": 0, "flaky": 0,
        })
        for cell in summary["cells"]:
            outcome = Path(cell["artifacts"]) / "outcome.json"
            self.assertTrue(outcome.is_file(), cell["artifacts"])
        summary_file = self.root / "evidence"
        self.assertTrue(any(summary_file.rglob("summary.json")))

    def test_execute_matrix_api_reports_each_cell_start_and_end(self):
        events = []

        def on_cell(event, cell, row):
            events.append((event, cell.flow_id, cell.index,
                           None if row is None else row["status"]))

        summary = execute_matrix(
            self.workspace, self.matrix, artifacts=self.root / "hook-evidence", on_cell=on_cell,
        )
        self.assertEqual(summary["exit_code"], 0)
        self.assertEqual(summary["totals"]["passed"], 4)
        self.assertEqual([item[0] for item in events], ["start", "end"] * 4)
        ends = [item for item in events if item[0] == "end"]
        self.assertEqual([item[3] for item in ends], ["passed"] * 4)
        self.assertEqual([item[2] for item in ends], [0, 1, 2, 3])

    def test_cells_report_timeout_and_cleanup_outcomes(self):
        write_json(self.root / "flows" / "matrix.timeout.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "matrix.timeout",
            "run": {"provider": "fake", "timeout_s": 0.05},
            "steps": [{"call": "fake.sleep", "args": {"seconds": 0.5}, "timeout_s": 0.02}],
            "finally": [{"call": "fake.record", "args": {"value": "cleanup"}}],
        })
        write_json(self.root / "flows" / "matrix.cleanup.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "matrix.cleanup",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.echo", "args": {"value": 1}, "bind": "x"}],
            "finally": [{
                "call": "fake.fail",
                "args": {"category": "assertion", "message": "cleanup failed"},
            }],
        })
        matrix = self.root / "outcomes.matrix.json"
        write_json(matrix, {
            "schema": "flowwright.matrix/v1",
            "flows": ["matrix.timeout", "matrix.cleanup"],
        })
        code, out, err = invoke([
            "matrix", "--workspace", self.workspace, "--matrix", str(matrix),
            "--artifacts", str(self.root / "outcome-evidence"),
        ])
        self.assertEqual(code, 2, err)
        summary = json.loads(out)
        timeout_cell, cleanup_cell = summary["cells"]
        self.assertEqual(timeout_cell["status"], "error")
        self.assertEqual(timeout_cell["error_category"], "timeout")
        self.assertEqual(timeout_cell["attempts"][0]["error_category"], "timeout")
        self.assertIsNone(timeout_cell["cleanup_error"])
        timeout_outcome = json.loads(
            (Path(timeout_cell["artifacts"]) / "outcome.json").read_text(encoding="utf-8")
        )
        self.assertEqual(timeout_outcome["error_category"], "timeout")
        timeout_trace = [
            json.loads(line)
            for line in (Path(timeout_cell["artifacts"]) / "trace.jsonl")
            .read_text(encoding="utf-8").splitlines()
        ]
        self.assertIn("timeout", [event["kind"] for event in timeout_trace])

        self.assertEqual(cleanup_cell["status"], "failed")
        self.assertEqual(cleanup_cell["exit_code"], 1)
        self.assertEqual(cleanup_cell["error_category"], "assertion")
        self.assertEqual(cleanup_cell["cleanup_category"], "assertion")
        self.assertIn("cleanup failed", cleanup_cell["cleanup_error"])
        self.assertEqual(
            cleanup_cell["attempts"][0]["cleanup_category"], "assertion"
        )

    def test_suite_filters_matrix_flows_and_applies_variables_and_environment(self):
        write_json(self.root / "flows" / "matrix.greeting.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "matrix.greeting",
            "run": {"provider": "fake"},
            "steps": [{
                "call": "fake.echo",
                "args": {"value": "${inputs.greeting}"},
                "bind": "value",
                "assert": {"value": "${value}", "eq": "hello", "message": "suite variables feed matrix cells"},
            }],
        })
        write_json(self.root / "flows" / "matrix.env.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "matrix.env",
            "run": {"provider": "fake"},
            "steps": [{
                "call": "fake.env",
                "args": {"name": "FLOWWRIGHT_MATRIX_ENV"},
                "bind": "value",
                "assert": {"value": "${value}", "eq": "yes", "message": "suite environment feeds matrix cells"},
            }],
        })
        write_json(self.root / "matrix.suite.json", {
            "schema": "flowwright.suite/v1",
            "id": "matrix-suite",
            "flows": ["matrix.greeting", "matrix.env"],
            "variables": {"greeting": "hello"},
            "environment": {"FLOWWRIGHT_MATRIX_ENV": "yes"},
        })
        matrix = self.root / "filter.matrix.json"
        write_json(matrix, {
            "schema": "flowwright.matrix/v1",
            "flows": ["matrix.alpha", "matrix.beta", "matrix.greeting", "matrix.env"],
            "axes": [{"name": "lang", "values": ["py", "cpp"]}],
            "suite": "matrix.suite.json",
        })
        before = os.environ.get("FLOWWRIGHT_MATRIX_ENV")
        code, out, err = invoke([
            "matrix", "--workspace", self.workspace, "--matrix", str(matrix),
            "--artifacts", str(self.root / "suite-evidence"),
        ])
        self.assertEqual(code, 0, err)
        self.assertEqual(os.environ.get("FLOWWRIGHT_MATRIX_ENV"), before)
        summary = json.loads(out)
        self.assertEqual(summary["suite"], {"id": "matrix-suite"})
        self.assertEqual(summary["matrix"]["flows"], ["matrix.greeting", "matrix.env"])
        self.assertEqual(
            [cell["flow_id"] for cell in summary["cells"]],
            ["matrix.greeting", "matrix.greeting", "matrix.env", "matrix.env"],
        )
        self.assertEqual(summary["totals"]["passed"], 4)

    def test_matrix_suite_defaults_apply_and_empty_intersection_is_an_error(self):
        write_json(self.root / "flows" / "matrix.slow.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "matrix.slow",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.sleep", "args": {"seconds": 0.5}}],
        })
        suite = self.root / "slow.suite.json"
        write_json(suite, {
            "schema": "flowwright.suite/v1",
            "id": "slow-suite",
            "flows": ["matrix.slow"],
            "defaults": {"timeout_s": 0.02},
        })
        matrix = self.root / "slow.matrix.json"
        write_json(matrix, {
            "schema": "flowwright.matrix/v1",
            "flows": ["matrix.alpha", "matrix.slow"],
        })
        code, out, err = invoke([
            "matrix", "--workspace", self.workspace, "--matrix", str(matrix),
            "--suite", str(suite), "--artifacts", str(self.root / "slow-evidence"),
        ])
        self.assertEqual(code, 2, err)
        summary = json.loads(out)
        self.assertEqual(len(summary["cells"]), 1)
        cell = summary["cells"][0]
        self.assertEqual(cell["flow_id"], "matrix.slow")
        self.assertEqual(cell["error_category"], "timeout")
        self.assertEqual(summary["suite"], {"id": "slow-suite"})

        empty = self.root / "empty.matrix.json"
        write_json(empty, {
            "schema": "flowwright.matrix/v1",
            "flows": ["matrix.alpha"],
        })
        code, _out, err = invoke([
            "matrix", "--workspace", self.workspace, "--matrix", str(empty),
            "--suite", str(suite), "--artifacts", str(self.root / "empty-evidence"),
        ])
        self.assertEqual(code, 2)
        self.assertIn("has no Flow selected by suite", err)

    def test_matrix_referencing_suite_runs_lifecycle_axes_and_modifiers(self):
        write_json(self.root / "flows" / "matrix.xfail.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "matrix.xfail",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.fail", "args": {"message": "expected failure"}}],
        })
        write_json(self.root / "flows" / "matrix.quarantine.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "matrix.quarantine",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.fail", "args": {"message": "known broken"}}],
        })
        for flow_id in ("matrix.setup", "matrix.teardown"):
            write_json(self.root / "flows" / f"{flow_id}.flow.json", {
                "schema": "flowwright.flow/v1",
                "id": flow_id,
                "run": {"provider": "fake"},
                "steps": [],
            })
        write_json(self.root / "lifecycle.suite.json", {
            "schema": "flowwright.suite/v1",
            "id": "lifecycle-suite",
            "flows": [
                "matrix.alpha", "matrix.beta", "matrix.xfail",
                "matrix.quarantine", "matrix.setup", "matrix.teardown",
            ],
            "axes": [{"name": "lang", "values": ["py", "cpp"]}],
            "setup": ["matrix.setup"],
            "teardown": ["matrix.teardown"],
            "skip": ["matrix.beta#3"],
            "xfail": ["matrix.xfail"],
            "quarantine": ["matrix.quarantine"],
        })
        matrix = self.root / "lifecycle.matrix.json"
        write_json(matrix, {
            "schema": "flowwright.matrix/v1",
            "flows": ["matrix.alpha", "matrix.beta", "matrix.xfail", "matrix.quarantine"],
            "suite": "lifecycle.suite.json",
        })
        code, out, err = invoke([
            "matrix", "--workspace", self.workspace, "--matrix", str(matrix),
            "--artifacts", str(self.root / "lifecycle-evidence"),
        ])
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        self.assertEqual(summary["suite"], {"id": "lifecycle-suite"})
        self.assertEqual(
            summary["matrix"]["axes"], [{"name": "lang", "values": ["py", "cpp"]}]
        )
        self.assertEqual(
            [cell["status"] for cell in summary["cells"]],
            ["passed", "passed", "passed", "skipped", "xfailed", "xfailed",
             "quarantined", "quarantined"],
        )
        self.assertEqual(
            [cell["inputs"] for cell in summary["cells"]],
            [{"lang": "py"}, {"lang": "cpp"}] * 4,
        )
        self.assertEqual(summary["cells"][3]["modifier"], "skip")
        self.assertEqual(summary["lifecycle"]["setup"][0]["status"], "passed")
        self.assertEqual(summary["lifecycle"]["teardown"][0]["status"], "passed")
        self.assertEqual(summary["totals"]["passed"], 3)
        self.assertEqual(summary["totals"]["skipped"], 1)
        self.assertEqual(summary["totals"]["xfailed"], 2)
        self.assertEqual(summary["totals"]["quarantined"], 2)
        self.assertEqual(summary["exit_code"], 0)

    def test_cli_flow_filters_narrow_matrix_flows(self):
        for flow_id, suite, tags in (
            ("matrix.engine", "engine", ["smoke", "fast"]),
            ("matrix.app", "app", ["smoke"]),
        ):
            write_json(self.root / "flows" / f"{flow_id}.flow.json", {
                "schema": "flowwright.flow/v1",
                "id": flow_id,
                "suite": suite,
                "tags": tags,
                "run": {"provider": "fake"},
                "steps": [],
            })
        matrix = self.root / "filter.matrix.json"
        write_json(matrix, {
            "schema": "flowwright.matrix/v1",
            "flows": ["matrix.engine", "matrix.app"],
        })
        code, out, err = invoke([
            "matrix", "--workspace", self.workspace, "--matrix", str(matrix),
            "--tag", "smoke", "--flow-suite", "engine",
            "--artifacts", str(self.root / "cli-filter-evidence"),
        ])
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        self.assertEqual(summary["matrix"]["flows"], ["matrix.engine"])
        self.assertEqual([cell["flow_id"] for cell in summary["cells"]], ["matrix.engine"])

        code, _out, err = invoke([
            "matrix", "--workspace", self.workspace, "--matrix", str(matrix),
            "--flow", "missing.*",
            "--artifacts", str(self.root / "cli-empty-evidence"),
        ])
        self.assertEqual(code, 2)
        self.assertIn("CLI filters", err)

    def test_shards_merge_back_into_the_full_matrix(self):
        code, left, err = self.run_matrix("--shard", "1/2")
        self.assertEqual(code, 0, err)
        code, right, err = self.run_matrix("--shard", "2/2")
        self.assertEqual(code, 0, err)
        self.assertEqual(left["totals"]["cells"] + right["totals"]["cells"], 4)
        left_path = self.root / "left.json"
        right_path = self.root / "right.json"
        write_json(left_path, left)
        write_json(right_path, right)
        merged_path = self.root / "merged.json"
        code, out, err = invoke([
            "matrix", "--merge", str(left_path), str(right_path), "--out", str(merged_path),
        ])
        self.assertEqual(code, 0, err)
        merged = json.loads(out)
        self.assertEqual(merged["totals"]["cells"], 4)
        self.assertEqual(len(merged["shards"]), 2)
        self.assertEqual(json.loads(merged_path.read_text(encoding="utf-8"))["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
