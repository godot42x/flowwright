from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from flowwright.catalog import build_inventory
from flowwright.coverage import CoveragePolicy, CoverageWaiver
from flowwright.errors import ConfigurationError
from flowwright.workspace import load_workspace

from .test_cli import invoke


def workspace_files(root: Path, coverage: dict | None = None) -> Path:
    (root / "flows").mkdir()
    (root / "actions.json").write_text(json.dumps({
        "schema": "flowwright.actions/v1",
        "registry_version": "cov-1",
        "actions": [
            {"name": "cov.required", "required": True},
            {"name": "cov.optional", "required": False},
        ],
    }), encoding="utf-8")
    (root / "flows" / "pass.flow.json").write_text(json.dumps({
        "schema": "flowwright.flow/v1",
        "id": "cov.pass",
        "run": {"provider": "fake"},
        "steps": [{"call": "cov.required", "args": {}}],
    }), encoding="utf-8")
    document = {
        "schema": "flowwright.workspace/v1",
        "roots": ["flows"],
        "actions": [{"manifest": "actions.json"}],
        "artifact_root": "artifacts",
    }
    if coverage is not None:
        document["coverage"] = coverage
    path = root / "workspace.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


class CoveragePolicyTests(unittest.TestCase):
    def test_required_patterns_waivers_and_expiry(self):
        actions = {"ns.alpha": {}, "ns.beta": {}, "other": {}}
        policy = CoveragePolicy(
            required=("ns.*",),
            waivers=(
                CoverageWaiver("ns.alpha", "known gap", "team", dt.date(2999, 1, 1)),
                CoverageWaiver("ns.beta", "expired", "team", dt.date(2000, 1, 1)),
            ),
        )
        result = policy.evaluate(actions, {"other": ["flow"]}, today=dt.date(2026, 1, 1))
        self.assertEqual(result["required"], ["ns.alpha", "ns.beta"])
        self.assertEqual(result["required_uncovered"], ["ns.beta"])
        self.assertEqual([item["action"] for item in result["waived"]], ["ns.alpha"])
        self.assertEqual(result["expired_waivers"][0]["action"], "ns.beta")
        self.assertEqual(result["unmatched_required"], [])

    def test_unmatched_required_pattern_is_reported(self):
        policy = CoveragePolicy(required=("missing.*",))
        result = policy.evaluate({"ns.alpha": {}}, {}, today=dt.date(2026, 1, 1))
        self.assertEqual(result["unmatched_required"], ["missing.*"])
        self.assertEqual(result["required_uncovered"], [])

    def test_config_validation_rejects_bad_shapes_and_dates(self):
        for config in (
            {"required": "x"},
            {"required": [""]},
            {"waivers": [{"action": "a", "reason": "r", "owner": "o"}]},
            {"waivers": [{"action": "a", "reason": "r", "owner": "o", "expires": "2026-13-40"}]},
            {"waivers": [{"action": "a", "reason": "", "owner": "o", "expires": "2026-01-01"}]},
            {"unknown": True},
        ):
            with self.assertRaises(ValueError, msg=repr(config)):
                CoveragePolicy.from_config(config)


class CoverageWorkspaceTests(unittest.TestCase):
    def test_inventory_and_coverage_check_use_workspace_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = workspace_files(root, {
                "required": ["cov.*"],
                "waivers": [{
                    "action": "cov.optional",
                    "reason": "covered elsewhere",
                    "owner": "qa",
                    "expires": "2999-01-01",
                }],
            })
            inventory = build_inventory(load_workspace(workspace))
            self.assertEqual(inventory["coverage"]["required"], ["cov.optional", "cov.required"])
            self.assertEqual(inventory["coverage"]["required_uncovered"], [])
            self.assertEqual(
                [item["action"] for item in inventory["coverage"]["waived"]], ["cov.optional"]
            )
            self.assertEqual(inventory["coverage"]["unmatched_required"], [])
            code, out, err = invoke(["catalog", "--workspace", str(workspace), "--coverage", "--check"])
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["required_uncovered"], [])

    def test_expired_waiver_and_unmatched_pattern_fail_check(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = workspace_files(root, {
                "required": ["cov.optional", "ghost.*"],
                "waivers": [{
                    "action": "cov.optional",
                    "reason": "expired",
                    "owner": "qa",
                    "expires": "2000-01-01",
                }],
            })
            code, out, _err = invoke(["catalog", "--workspace", str(workspace), "--coverage", "--check"])
            self.assertEqual(code, 1)
            payload = json.loads(out)
            self.assertEqual(payload["required_uncovered"], ["cov.optional"])
            self.assertEqual(payload["expired_waivers"][0]["action"], "cov.optional")
            self.assertEqual(payload["unmatched_required"], ["ghost.*"])

    def test_invalid_coverage_policy_fails_workspace_load(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = workspace_files(root, {
                "waivers": [{
                    "action": "cov.optional",
                    "reason": "bad date",
                    "owner": "qa",
                    "expires": "2026-02-30",
                }],
            })
            with self.assertRaises(ConfigurationError):
                load_workspace(workspace)


if __name__ == "__main__":
    unittest.main()
