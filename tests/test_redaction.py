from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.artifacts import EvidencePolicy, truncate_text
from flowwright.errors import ConfigurationError
from flowwright.redaction import Redactor
from flowwright.workspace import load_workspace


class RedactorTests(unittest.TestCase):
    def test_default_policy_redacts_keys_and_text_patterns(self):
        redactor = Redactor()
        document = redactor.redact({
            "password": "hunter2",
            "auth_token": "abc",
            "nested": {"Authorization": "Bearer abc", "safe": "visible"},
            "message": "password=hunter2 and Bearer abc",
            "url": "https://user:pw@example.com/path",
        })
        self.assertEqual(document["password"], "[REDACTED]")
        self.assertEqual(document["auth_token"], "[REDACTED]")
        self.assertEqual(document["nested"]["Authorization"], "[REDACTED]")
        self.assertEqual(document["nested"]["safe"], "visible")
        self.assertEqual(document["message"], "password=[REDACTED] and Bearer [REDACTED]")
        self.assertEqual(document["url"], "https://user:[REDACTED]@example.com/path")

    def test_redaction_is_idempotent(self):
        redactor = Redactor()
        values = [
            "Authorization: Bearer abc",
            "token=secret",
            {"token": "secret", "text": "password=x"},
        ]
        for value in values:
            once = redactor.redact(value)
            self.assertEqual(redactor.redact(once), once)

    def test_custom_policy_replacement_and_disable(self):
        redactor = Redactor.from_config({
            "keys": ["custom"],
            "patterns": [r"secret-(?P<secret>\d+)"],
            "replacement": "***",
        })
        self.assertEqual(redactor.redact({"custom": "x", "password": "keep"}), {
            "custom": "***",
            "password": "keep",
        })
        self.assertEqual(redactor.redact_text("value secret-42"), "value secret-***")
        self.assertEqual(redactor.redact_text("Bearer abc"), "Bearer abc")
        disabled = redactor.disabled()
        self.assertEqual(disabled.redact_text("secret-42"), "secret-42")
        self.assertEqual(disabled.redact({"custom": "x"}), {"custom": "x"})

    def test_invalid_configuration_is_rejected(self):
        with self.assertRaises(ValueError):
            Redactor.from_config({"patterns": ["("]})
        with self.assertRaises(ValueError):
            Redactor.from_config({"replacement": ""})
        with self.assertRaises(ValueError):
            Redactor.from_config({"keys": "password"})
        with self.assertRaises(ValueError):
            Redactor.from_config({"unknown": True})


class TruncateTests(unittest.TestCase):
    def test_tail_keeps_the_end_and_stays_within_limit(self):
        text = "".join(f"line {index}\n" for index in range(100))
        result = truncate_text(text, 120, keep="tail")
        self.assertIn("[truncated ", result)
        self.assertIn("line 99", result)
        self.assertNotIn("line 0\n", result)
        self.assertLessEqual(len(result.encode("utf-8")), 120)

    def test_head_keeps_the_start_and_short_text_is_unchanged(self):
        self.assertEqual(truncate_text("short", 120), "short")
        result = truncate_text("alpha\nbeta\ngamma\n" * 20, 100, keep="head")
        self.assertTrue(result.startswith("alpha"))
        self.assertIn("[truncated ", result)
        self.assertLessEqual(len(result.encode("utf-8")), 100)

    def test_utf8_boundary_is_not_split(self):
        text = "密钥" * 100
        result = truncate_text(text, 40, keep="tail")
        self.assertLessEqual(len(result.encode("utf-8")), 40)
        result.encode("utf-8")


class WorkspacePolicyTests(unittest.TestCase):
    def test_workspace_loads_redaction_and_evidence_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "flows").mkdir()
            (root / "actions.json").write_text(json.dumps({
                "schema": "flowwright.actions/v1",
                "registry_version": "v1",
                "actions": [],
            }), encoding="utf-8")
            (root / "workspace.json").write_text(json.dumps({
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "actions": [{"manifest": "actions.json"}],
                "redaction": {
                    "keys": ["custom"],
                    "patterns": [],
                    "replacement": "***",
                },
                "evidence": {
                    "keep_runs": 3,
                    "max_trace_events": 50,
                    "max_log_bytes": 2048,
                },
            }), encoding="utf-8")
            workspace = load_workspace(root / "workspace.json")
        self.assertEqual(workspace.redactor.redact({"custom": "x"}), {"custom": "***"})
        self.assertEqual(workspace.evidence_policy, EvidencePolicy(3, 50, 2048))

    def test_workspace_rejects_bad_policy_values(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "flows").mkdir()
            (root / "actions.json").write_text(json.dumps({
                "schema": "flowwright.actions/v1",
                "registry_version": "v1",
                "actions": [],
            }), encoding="utf-8")
            path = root / "workspace.json"
            base = {
                "schema": "flowwright.workspace/v1",
                "roots": ["flows"],
                "actions": [{"manifest": "actions.json"}],
            }
            path.write_text(json.dumps({**base, "redaction": {"patterns": ["("]}}), encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                load_workspace(path)
            path.write_text(json.dumps({**base, "evidence": {"keep_runs": 0}}), encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                load_workspace(path)


if __name__ == "__main__":
    unittest.main()
