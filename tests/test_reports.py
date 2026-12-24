from __future__ import annotations

import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

from flowwright.reports import (
    from_evidence_directory,
    from_matrix_summary,
    from_result,
    from_suite_summary,
    load_report_source,
    render_annotations,
    render_html,
    render_junit,
    render_markdown,
    trace_duration_s,
    write_report_bundle,
)

from .test_cli import invoke


def simple_result(**overrides):
    values = {
        "flow_id": "report.flow",
        "status": "failed",
        "exit_code": 1,
        "error": "boom & <tag>",
        "error_category": "assertion",
        "cleanup_error": None,
        "cleanup_category": None,
        "failure_capture": None,
        "soft_failures": (),
        "trace": (),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class ReportDocumentTests(unittest.TestCase):
    def test_run_document_and_renderers_cover_failure_details(self):
        document = from_result(
            simple_result(
                error="boom & <tag>",
                cleanup_error="cleanup failed",
                soft_failures=("soft one",),
                failure_capture={"screenshot": "failure.png"},
            ),
            artifacts="/tmp/evidence/run-1",
            inputs={"mode": "fast"},
            provider="fake",
        )
        self.assertEqual(document["schema"], "flowwright.report/v1")
        self.assertEqual(document["kind"], "run")
        self.assertEqual(document["totals"]["failed"], 1)
        self.assertEqual(document["cases"][0]["attempts"], 1)

        junit = render_junit(document)
        root = ET.fromstring(junit)
        self.assertEqual(root.tag, "testsuites")
        self.assertEqual(root.attrib["tests"], "1")
        self.assertEqual(root.attrib["failures"], "1")
        case_node = root.find(".//testcase")
        self.assertIsNotNone(case_node)
        self.assertEqual(case_node.attrib["name"], "report.flow")
        failure = case_node.find("failure")
        self.assertIsNotNone(failure)
        self.assertIn("boom", failure.attrib["message"])
        self.assertIn("cleanup failed", failure.text)
        self.assertIn("soft one", failure.text)

        markdown = render_markdown(document)
        self.assertIn("# Flowwright run report: report.flow", markdown)
        self.assertIn("**Status:** failed", markdown)
        self.assertIn("boom & <tag>", markdown)
        self.assertIn("cleanup failed", markdown)
        self.assertIn("/tmp/evidence/run-1", markdown)

        html_text = render_html(document)
        self.assertIn("<!doctype html>", html_text)
        self.assertIn("boom &amp; &lt;tag&gt;", html_text)
        self.assertNotIn("<tag>", html_text)
        self.assertIn("<style>", html_text)

    def test_matrix_summary_reports_inputs_and_flaky_attempts(self):
        summary = {
            "schema": "flowwright.matrix-summary/v1",
            "matrix_id": "abc123",
            "cells": [
                {
                    "id": "flow.a#0",
                    "flow_id": "flow.a",
                    "inputs": {"mode": "fast"},
                    "status": "passed",
                    "exit_code": 0,
                    "flaky": True,
                    "attempts": [{"attempt": 1}, {"attempt": 2}],
                    "duration_s": 1.25,
                    "artifacts": "/tmp/a",
                },
                {
                    "id": "flow.b#1",
                    "flow_id": "flow.b",
                    "inputs": {"mode": "slow"},
                    "status": "error",
                    "exit_code": 2,
                    "error": "infra down",
                    "error_category": "infrastructure",
                    "flaky": False,
                    "attempts": [],
                    "artifacts": None,
                },
            ],
            "exit_code": 2,
        }
        document = from_matrix_summary(summary)
        self.assertEqual(document["kind"], "matrix")
        self.assertEqual(document["name"], "abc123")
        self.assertEqual(document["totals"], {
            "cases": 2, "passed": 1, "failed": 0, "error": 1, "skipped": 0, "flaky": 1,
        })
        markdown = render_markdown(document)
        self.assertIn('"mode": "fast"', markdown)
        self.assertIn("flaky (2 attempts)", markdown)
        self.assertIn("infra down", markdown)
        annotations = render_annotations(document)
        self.assertEqual(len(annotations), 2)
        self.assertTrue(annotations[0].startswith("::warning title="))
        self.assertTrue(annotations[1].startswith("::error title="))

    def test_suite_summary_maps_expected_outcomes_to_junit_skipped(self):
        summary = {
            "schema": "flowwright.suite-summary/v1",
            "suite": {"id": "smoke"},
            "entries": [
                {"id": "a", "role": "flow", "status": "passed", "exit_code": 0},
                {
                    "id": "b", "role": "flow", "status": "xfailed", "exit_code": 0,
                    "modifier": "xfail", "reason": "expected failure",
                },
                {
                    "id": "c", "role": "flow", "status": "quarantined", "exit_code": 0,
                    "modifier": "quarantine", "reason": "quarantined failure",
                },
                {
                    "id": "d", "role": "flow", "status": "failed", "exit_code": 1,
                    "error": "assert broke", "error_category": "assertion",
                    "soft_failures": ["soft detail"],
                },
                {
                    "id": "e", "role": "flow", "status": "error", "exit_code": 2,
                    "error": "env broke", "error_category": "environment",
                },
            ],
            "exit_code": 2,
        }
        document = from_suite_summary(summary)
        self.assertEqual(document["kind"], "suite")
        self.assertEqual(document["totals"], {
            "cases": 5, "passed": 1, "failed": 1, "error": 1, "skipped": 2, "flaky": 0,
        })
        root = ET.fromstring(render_junit(document))
        self.assertEqual(root.attrib["tests"], "5")
        self.assertEqual(root.attrib["failures"], "1")
        self.assertEqual(root.attrib["errors"], "1")
        self.assertEqual(root.attrib["skipped"], "2")
        case_nodes = {node.attrib["name"]: node for node in root.findall(".//testcase")}
        self.assertIsNotNone(case_nodes["b"].find("skipped"))
        self.assertIsNotNone(case_nodes["c"].find("skipped"))
        self.assertIn("soft detail", case_nodes["d"].find("failure").text)
        self.assertIsNotNone(case_nodes["e"].find("error"))
        self.assertEqual(render_annotations(document), [
            "::error title=Flowwright suite d::[assertion] assert broke soft: soft detail",
            "::error title=Flowwright suite e::[environment] env broke",
        ])

    def test_suite_summary_reports_flaky_attempts(self):
        document = from_suite_summary({
            "schema": "flowwright.suite-summary/v1",
            "suite": {"id": "flaky"},
            "entries": [{
                "id": "a",
                "role": "flow",
                "status": "passed",
                "exit_code": 0,
                "flaky": True,
                "attempts": [{"attempt": 1}, {"attempt": 2}],
            }],
            "exit_code": 0,
        })
        case = document["cases"][0]
        self.assertTrue(case["flaky"])
        self.assertEqual(case["attempts"], 2)
        self.assertEqual(document["totals"]["flaky"], 1)
        self.assertIn("flaky (2 attempts)", render_markdown(document))

    def test_annotations_escape_github_command_data(self):
        document = from_result(simple_result(
            flow_id="bad:name,with comma",
            error="first line\n100% second: line",
        ))
        lines = render_annotations(document)
        self.assertEqual(len(lines), 1)
        self.assertIn("title=Flowwright run bad%3Aname%2Cwith comma::", lines[0])
        self.assertTrue(lines[0].endswith("first line%0A100%25 second: line"))
        self.assertNotIn("\n", lines[0])

    def test_trace_duration_uses_event_timestamps(self):
        trace = [{"time_unix_nano": 1_000_000_000}, {"time_unix_nano": 2_500_000_000}]
        self.assertEqual(trace_duration_s(trace), 1.5)
        self.assertIsNone(trace_duration_s([{"time_unix_nano": 7}]))

    def test_evidence_directory_loader_redacts_and_detects_replay(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "run-1"
            directory.mkdir()
            (directory / "manifest.json").write_text(json.dumps({
                "schema": "flowwright.manifest/v1",
                "flow_id": "evidence.replay",
                "provider": "replay",
            }), encoding="utf-8")
            (directory / "outcome.json").write_text(json.dumps({
                "schema": "flowwright.outcome/v1",
                "flow_id": "evidence.replay",
                "status": "failed",
                "exit_code": 1,
                "error": "password=hunter2",
                "soft_failures": [],
            }), encoding="utf-8")
            (directory / "trace.jsonl").write_text(
                '{"time_unix_nano": 1000000000}\n{"time_unix_nano": 1500000000}\n',
                encoding="utf-8",
            )
            document = from_evidence_directory(directory)
            loaded = load_report_source(directory)
        self.assertEqual(document["kind"], "replay")
        self.assertEqual(document["cases"][0]["duration_s"], 0.5)
        self.assertEqual(loaded["cases"][0]["error"], "password=[REDACTED]")
        self.assertIn("[REDACTED]", render_markdown(loaded))

    def test_suite_and_matrix_summary_files_can_be_loaded(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "summary.json"
            path.write_text(json.dumps({
                "schema": "flowwright.suite-summary/v1",
                "suite": {"id": "smoke"},
                "entries": [{"id": "a", "role": "flow", "status": "passed", "exit_code": 0}],
                "exit_code": 0,
            }), encoding="utf-8")
            document = load_report_source(path)
        self.assertEqual(document["kind"], "suite")
        self.assertEqual(document["totals"]["passed"], 1)


class ReportCliTests(unittest.TestCase):
    def test_run_report_dir_and_report_command(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            flow = root / "fail.flow.json"
            flow.write_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "report.cli",
                "run": {"provider": "fake"},
                "steps": [{
                    "call": "fake.fail",
                    "args": {"category": "assertion", "message": "token=abc123"},
                }],
            }), encoding="utf-8")
            reports = root / "reports"
            code, out, err = invoke([
                "run", str(flow), "--artifacts", str(root / "evidence"),
                "--report-dir", str(reports),
            ])
            self.assertEqual(code, 1, err)
            payload = json.loads(out)
            self.assertEqual(payload["reports"], str(reports))
            for name in ("junit.xml", "summary.md", "summary.html", "annotations.txt"):
                self.assertTrue((reports / name).is_file(), name)
            junit = (reports / "junit.xml").read_text(encoding="utf-8")
            ET.fromstring(junit)
            summary = (reports / "summary.md").read_text(encoding="utf-8")
            annotations = (reports / "annotations.txt").read_text(encoding="utf-8")
            self.assertNotIn("abc123", summary)
            self.assertNotIn("abc123", annotations)
            self.assertIn("[REDACTED]", summary)
            self.assertIn("::error title=Flowwright run report.cli::", annotations)

            code, out, err = invoke(["report", payload["artifacts"], "--annotations", "github"])
            self.assertEqual(code, 1, err)
            self.assertIn("::error title=Flowwright run report.cli::", out)
            self.assertNotIn("abc123", out)
            code, out, err = invoke([
                "report", payload["artifacts"],
                "--junit", str(root / "junit.xml"),
                "--markdown", str(root / "summary.md"),
                "--html", str(root / "summary.html"),
            ])
            self.assertEqual(code, 1, err)
            self.assertTrue((root / "junit.xml").is_file())
            self.assertTrue((root / "summary.md").is_file())
            self.assertTrue((root / "summary.html").is_file())
            code, out, err = invoke(["report", payload["artifacts"]])
            self.assertEqual(code, 1, err)
            self.assertIn("# Flowwright run report: report.cli", out)

    def test_matrix_and_suite_commands_write_report_dirs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "flows").mkdir()
            (root / "flows" / "pass.flow.json").write_text(json.dumps({
                "schema": "flowwright.flow/v1",
                "id": "report.matrix",
                "run": {"provider": "fake"},
                "steps": [{"call": "fake.echo", "args": {"value": 1}}],
            }), encoding="utf-8")
            (root / "actions.json").write_text(json.dumps({
                "schema": "flowwright.actions/v1",
                "registry_version": "fake-1",
                "actions": [],
            }), encoding="utf-8")
            workspace = root / "workspace.json"
            workspace.write_text(json.dumps({
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "actions": [{"manifest": "actions.json"}],
                "artifact_root": "artifacts",
            }), encoding="utf-8")
            matrix = root / "smoke.matrix.json"
            matrix.write_text(json.dumps({
                "schema": "flowwright.matrix/v1",
                "flows": ["report.matrix"],
            }), encoding="utf-8")
            matrix_reports = root / "matrix-reports"
            code, out, err = invoke([
                "matrix", "--workspace", str(workspace), "--matrix", str(matrix),
                "--report-dir", str(matrix_reports),
            ])
            self.assertEqual(code, 0, err)
            self.assertTrue((matrix_reports / "junit.xml").is_file())
            self.assertIn("Flowwright matrix report", (matrix_reports / "summary.md").read_text(encoding="utf-8"))

            suite = root / "smoke.suite.json"
            suite.write_text(json.dumps({
                "schema": "flowwright.suite/v1",
                "id": "smoke",
                "flows": ["report.matrix"],
            }), encoding="utf-8")
            suite_reports = root / "suite-reports"
            code, out, err = invoke([
                "suite", str(suite), "--workspace", str(workspace),
                "--report-dir", str(suite_reports),
            ])
            self.assertEqual(code, 0, err)
            self.assertIn("Flowwright suite report: smoke", (suite_reports / "summary.md").read_text(encoding="utf-8"))
            self.assertTrue((suite_reports / "junit.xml").is_file())

    def test_report_bundle_helper_writes_all_files(self):
        document = from_result(simple_result(status="passed", exit_code=0, error=None))
        with tempfile.TemporaryDirectory() as temporary:
            target = write_report_bundle(Path(temporary) / "bundle", document)
            files = sorted(path.name for path in target.iterdir())
        self.assertEqual(files, ["annotations.txt", "junit.xml", "summary.html", "summary.md"])


if __name__ == "__main__":
    unittest.main()
