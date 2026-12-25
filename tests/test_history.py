from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from flowwright.history import history_report, prune_history, scan_history
from tests.test_cli import invoke


def write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def set_age(path: Path, days: float, *, now: float | None = None) -> None:
    timestamp = (now or time.time()) - days * 86400.0
    for target in [path, *path.rglob("*")]:
        os.utime(target, (timestamp, timestamp))


class HistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "artifacts"
        self.root.mkdir()
        self.now = time.time()

        write_json(self.root / "flow-old" / "outcome.json", {
            "schema": "flowwright.outcome/v1", "flow_id": "flow.a", "status": "passed",
        })
        (self.root / "flow-old" / "shot.png").write_bytes(b"x" * 100)
        set_age(self.root / "flow-old", 30, now=self.now)

        write_json(self.root / "flow-new" / "outcome.json", {
            "schema": "flowwright.outcome/v1", "flow_id": "flow.a", "status": "failed",
        })
        (self.root / "flow-new" / "shot.png").write_bytes(b"y" * 50)
        set_age(self.root / "flow-new", 2, now=self.now)

        write_json(self.root / "suite-old" / "summary.json", {
            "schema": "flowwright.suite-summary/v1", "id": "smoke", "status": "passed",
        })
        set_age(self.root / "suite-old", 20, now=self.now)

        write_json(self.root / "suite-new" / "summary.json", {
            "schema": "flowwright.suite-summary/v1", "id": "smoke", "status": "passed",
        })
        set_age(self.root / "suite-new", 1, now=self.now)

        write_json(self.root / "matrix-old" / "summary.json", {
            "schema": "flowwright.matrix-summary/v1", "matrix_id": "m1", "status": "passed",
        })
        set_age(self.root / "matrix-old", 40, now=self.now)

        (self.root / "unrelated").mkdir()
        (self.root / "unrelated" / "keep.txt").write_text("keep", encoding="utf-8")
        (self.root / "loose.txt").write_text("keep", encoding="utf-8")

    def test_scan_classifies_only_result_directories(self):
        rows = scan_history(self.root, now=self.now)
        self.assertEqual(
            [row["name"] for row in rows],
            ["suite-new", "flow-new", "suite-old", "flow-old", "matrix-old"],
        )
        by_name = {row["name"]: row for row in rows}
        self.assertEqual(by_name["flow-old"]["kind"], "run")
        outcome_size = (self.root / "flow-old" / "outcome.json").stat().st_size
        self.assertEqual(by_name["flow-old"]["bytes"], outcome_size + 100)
        self.assertEqual(by_name["flow-old"]["files"], 2)
        self.assertEqual(by_name["flow-old"]["flow_id"], "flow.a")
        self.assertEqual(by_name["suite-old"]["kind"], "suite")
        self.assertEqual(by_name["matrix-old"]["kind"], "matrix")
        self.assertNotIn("unrelated", by_name)
        self.assertNotIn("loose.txt", by_name)

    def test_history_report_totals(self):
        report = history_report(self.root, now=self.now)
        self.assertEqual(report["schema"], "flowwright.history/v1")
        self.assertEqual(report["total"], 5)
        rows = scan_history(self.root, now=self.now)
        total = sum(row["bytes"] for row in rows)
        self.assertEqual(report["total_bytes"], total)
        self.assertEqual(
            report["by_kind"]["run"],
            {"count": 2, "bytes": sum(row["bytes"] for row in rows if row["kind"] == "run")},
        )
        self.assertEqual(report["by_kind"]["suite"]["count"], 2)
        self.assertEqual(report["by_kind"]["matrix"]["count"], 1)

    def test_prune_requires_a_selector(self):
        with self.assertRaises(ValueError):
            prune_history(self.root)
        with self.assertRaises(ValueError):
            prune_history(self.root, keep=-1)
        with self.assertRaises(ValueError):
            prune_history(self.root, older_than_days=0)
        with self.assertRaises(ValueError):
            prune_history(self.root, keep=1, kinds=["bogus"])

    def test_prune_dry_run_reports_without_deleting(self):
        report = prune_history(self.root, older_than_days=10, dry_run=True, now=self.now)
        self.assertTrue(report["dry_run"])
        self.assertEqual(
            sorted(row["name"] for row in report["candidates"]),
            ["flow-old", "matrix-old", "suite-old"],
        )
        self.assertEqual(report["bytes_freed"], 0)
        self.assertTrue((self.root / "flow-old").is_dir())
        self.assertTrue((self.root / "matrix-old").is_dir())

    def test_prune_keep_is_per_kind_and_keeps_unrelated(self):
        report = prune_history(self.root, keep=1, now=self.now)
        self.assertEqual(report["deleted_count"], 2)
        self.assertEqual(
            sorted(row["name"] for row in report["deleted"]),
            ["flow-old", "suite-old"],
        )
        self.assertTrue((self.root / "matrix-old").is_dir())
        self.assertTrue((self.root / "flow-new").is_dir())
        self.assertTrue((self.root / "suite-new").is_dir())
        self.assertTrue((self.root / "unrelated" / "keep.txt").is_file())
        self.assertTrue((self.root / "loose.txt").is_file())
        self.assertFalse((self.root / "flow-old").exists())

    def test_prune_older_than_and_keep_combine(self):
        report = prune_history(
            self.root, older_than_days=10, keep=1, dry_run=True, now=self.now
        )
        self.assertEqual(
            sorted(row["name"] for row in report["candidates"]),
            ["flow-old", "suite-old"],
        )
        self.assertEqual(report["bytes_freed"], 0)

    def test_prune_kind_filter(self):
        report = prune_history(
            self.root, keep=0, kinds=["suite", "matrix"], dry_run=True, now=self.now
        )
        self.assertEqual(
            sorted(row["name"] for row in report["candidates"]),
            ["matrix-old", "suite-new", "suite-old"],
        )

    def test_prune_keep_zero_removes_all_recognized_directories(self):
        total = sum(row["bytes"] for row in scan_history(self.root, now=self.now))
        report = prune_history(self.root, keep=0, now=self.now)
        self.assertEqual(report["deleted_count"], 5)
        self.assertEqual(report["bytes_freed"], total)
        self.assertTrue((self.root / "unrelated").is_dir())
        self.assertTrue((self.root / "loose.txt").is_file())
        self.assertEqual(scan_history(self.root, now=self.now), [])

    def test_missing_root_is_an_error(self):
        with self.assertRaises(ValueError):
            prune_history(self.root / "missing", keep=1)

    def test_cli_prune_dry_run_and_delete(self):
        code, out, err = invoke([
            "prune", "--artifacts", str(self.root), "--keep", "1", "--dry-run",
        ])
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["candidate_count"], 2)
        self.assertTrue((self.root / "flow-old").is_dir())

        code, out, err = invoke(["prune", "--artifacts", str(self.root), "--keep", "1"])
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual(report["deleted_count"], 2)
        self.assertFalse((self.root / "flow-old").exists())

        code, _out, err = invoke([
            "prune", "--artifacts", str(self.root), "--older-than-days", "1",
            "--keep", "0", "--kind", "run",
        ])
        self.assertEqual(code, 0, err)

    def test_cli_prune_uses_workspace_artifact_root(self):
        workspace = Path(self.temporary.name) / "workspace.json"
        write_json(workspace, {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "artifact_root": str(self.root),
        })
        code, out, err = invoke(["prune", "--workspace", str(workspace), "--keep", "0", "--dry-run"])
        self.assertEqual(code, 0, err)
        self.assertEqual(
            json.loads(out)["candidate_count"],
            len(scan_history(self.root, now=time.time())),
        )


if __name__ == "__main__":
    unittest.main()
