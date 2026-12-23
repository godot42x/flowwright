from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from flowwright.fake import FakeActionRegistry
from flowwright.faults import FaultRule, parse_fault
from flowwright.errors import UsageError
from flowwright.provider import CloseOutcome
from flowwright.recording import ReplayProvider

from .test_cli import invoke


def write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


class RecordingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        write_json(self.root / "actions.json", FakeActionRegistry().snapshot())
        write_json(self.root / "workspace.json", {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{"manifest": "actions.json"}],
            "artifact_root": "evidence",
        })
        write_json(self.root / "flows" / "pass.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "replay.pass",
            "run": {"provider": "fake"},
            "steps": [
                {"call": "fake.echo", "args": {"value": 5}, "bind": "x",
                 "assert": {"value": "${x}", "eq": 5}},
                {"call": "fake.list", "args": {"items": ["a", "b"]}, "bind": "items",
                 "assert": {"value": "${items}", "contains": "b"}},
            ],
        })
        write_json(self.root / "flows" / "fail.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "replay.fail",
            "run": {"provider": "fake"},
            "steps": [
                {"call": "fake.fail", "args": {"category": "assertion", "message": "recorded failure"}},
            ],
        })
        write_json(self.root / "flows" / "retry.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "replay.retry",
            "run": {"provider": "fake"},
            "steps": [
                {"call": "fake.flaky", "args": {"key": "f", "failures": 0},
                 "retry": {"attempts": 2}},
            ],
        })
        self.workspace = str(self.root / "workspace.json")

    def run_flow(self, flow: str, name: str, *extra: str):
        artifacts = self.root / name
        code, out, err = invoke([
            "run", flow, "--workspace", self.workspace, "--artifacts", str(artifacts), *extra,
        ])
        return code, json.loads(out) if out.strip() else None, err

    def replay(self, recording: Path, name: str, *extra: str):
        artifacts = self.root / name
        code, out, err = invoke([
            "replay", str(recording), "--workspace", self.workspace,
            "--artifacts", str(artifacts), *extra,
        ])
        return code, json.loads(out) if out.strip() else None, err

    def test_record_then_replay_without_project_code(self):
        recording = self.root / "pass.recording.json"
        code, payload, err = self.run_flow("replay.pass", "run-1", "--record", str(recording))
        self.assertEqual(code, 0, err)
        document = json.loads(recording.read_text(encoding="utf-8"))
        self.assertEqual(document["schema"], "flowwright.recording/v1")
        self.assertEqual(document["flow_id"], "replay.pass")
        self.assertEqual([action["action"] for action in document["actions"]],
                         ["fake.echo", "fake.list"])
        self.assertEqual(document["outcome"]["status"], "passed")

        code, replayed, err = self.replay(recording, "run-2")
        self.assertEqual(code, 0, err)
        self.assertEqual(replayed["schema"], "flowwright.replay/v1")
        self.assertEqual(replayed["status"], "passed")
        run_dir = Path(replayed["artifacts"])
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["provider"], "replay")
        self.assertEqual(manifest["replay"]["flow_hash"], document["flow_hash"])

    def test_recorded_failure_replays_as_the_same_failure(self):
        recording = self.root / "fail.recording.json"
        code, _payload, _err = self.run_flow("replay.fail", "run-fail", "--record", str(recording))
        self.assertEqual(code, 1)
        code, replayed, err = self.replay(recording, "replay-fail")
        self.assertEqual(code, 1, err)
        self.assertEqual(replayed["status"], "failed")
        self.assertIn("recorded failure", replayed["error"])

    def test_recording_and_replay_include_finally(self):
        write_json(self.root / "flows" / "finally.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "replay.finally",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.echo", "args": {"value": 1}, "bind": "x"}],
            "finally": [{"call": "fake.record", "args": {"value": "cleanup"}}],
        })
        recording = self.root / "finally.recording.json"
        code, _payload, err = self.run_flow("replay.finally", "run-finally", "--record", str(recording))
        self.assertEqual(code, 0, err)
        document = json.loads(recording.read_text(encoding="utf-8"))
        self.assertIn("/finally/0", [action["pointer"] for action in document["actions"]])
        code, replayed, err = self.replay(recording, "replay-finally")
        self.assertEqual(code, 0, err)
        self.assertEqual(replayed["status"], "passed")

    def test_stale_flow_hash_is_refused(self):
        recording = self.root / "stale.recording.json"
        self.run_flow("replay.pass", "run-stale", "--record", str(recording))
        document = json.loads(recording.read_text(encoding="utf-8"))
        document["flow_hash"] = "0" * 64
        write_json(recording, document)
        code, payload, err = self.replay(recording, "replay-stale")
        self.assertEqual(code, 2)
        self.assertIn("has changed", err)

    def test_changed_result_fails_the_outcome_check(self):
        recording = self.root / "changed.recording.json"
        self.run_flow("replay.pass", "run-changed", "--record", str(recording))
        document = json.loads(recording.read_text(encoding="utf-8"))
        document["actions"][0]["result"] = 6
        write_json(recording, document)
        code, replayed, _err = self.replay(recording, "replay-changed")
        self.assertEqual(code, 2)
        self.assertIn("does not match the recording", replayed["error"])

    def test_short_recording_is_refused(self):
        recording = self.root / "short.recording.json"
        self.run_flow("replay.pass", "run-short", "--record", str(recording))
        document = json.loads(recording.read_text(encoding="utf-8"))
        document["actions"] = document["actions"][:1]
        write_json(recording, document)
        code, replayed, _err = self.replay(recording, "replay-short")
        self.assertEqual(code, 2)
        self.assertIn("no recorded action left", replayed["error"])

    def test_extra_recording_action_is_refused(self):
        recording = self.root / "extra.recording.json"
        self.run_flow("replay.pass", "run-extra", "--record", str(recording))
        document = json.loads(recording.read_text(encoding="utf-8"))
        document["actions"].append({
            "pointer": "/steps/9", "action": "fake.echo", "args": {"value": 1},
            "status": "ok", "result": 1,
        })
        write_json(recording, document)
        code, replayed, _err = self.replay(recording, "replay-extra")
        self.assertEqual(code, 2)
        self.assertIn("unconsumed", replayed["error"])

    def test_recorded_soft_failure_replays_with_collected_failures(self):
        write_json(self.root / "flows" / "soft.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "replay.soft",
            "run": {"provider": "fake"},
            "steps": [
                {"call": "fake.echo", "args": {"value": 1}, "bind": "a",
                 "assert": {"value": "${a}", "eq": 2, "message": "soft one", "soft": True}},
                {"call": "fake.echo", "args": {"value": 2}, "bind": "b",
                 "assert": {"value": "${b}", "eq": 3, "message": "soft two", "soft": True}},
            ],
        })
        recording = self.root / "soft.recording.json"
        code, _payload, err = self.run_flow(
            "replay.soft", "run-soft", "--record", str(recording)
        )
        self.assertEqual(code, 1, err)
        document = json.loads(recording.read_text(encoding="utf-8"))
        self.assertEqual(document["outcome"]["soft_failures"], ["soft one", "soft two"])
        self.assertIn("soft one", document["outcome"]["error"])

        code, replayed, err = self.replay(recording, "replay-soft")
        self.assertEqual(code, 1, err)
        outcome = json.loads(
            (Path(replayed["artifacts"]) / "outcome.json").read_text(encoding="utf-8")
        )
        self.assertEqual(outcome["soft_failures"], ["soft one", "soft two"])
        self.assertIn("soft two", outcome["error"])

    def test_recorded_timeout_replays_with_timeout_verdict(self):
        write_json(self.root / "flows" / "timeout.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "replay.timeout",
            "run": {"provider": "fake", "timeout_s": 0.05},
            "steps": [{"call": "fake.sleep", "args": {"seconds": 0.5}, "timeout_s": 0.02}],
            "finally": [{"call": "fake.record", "args": {"value": "cleanup"}}],
        })
        recording = self.root / "timeout.recording.json"
        code, _payload, err = self.run_flow(
            "replay.timeout", "run-timeout", "--record", str(recording)
        )
        self.assertEqual(code, 2, err)
        document = json.loads(recording.read_text(encoding="utf-8"))
        self.assertEqual(document["outcome"]["error_category"], "timeout")
        self.assertEqual(document["actions"][0]["category"], "timeout")
        self.assertEqual(
            [action["pointer"] for action in document["actions"]],
            ["/steps/0", "/finally/0"],
        )

        code, replayed, err = self.replay(recording, "replay-timeout")
        self.assertEqual(code, 2, err)
        self.assertEqual(replayed["status"], "error")
        run_dir = Path(replayed["artifacts"])
        outcome = json.loads((run_dir / "outcome.json").read_text(encoding="utf-8"))
        self.assertEqual(outcome["error_category"], "timeout")
        trace = [
            json.loads(line)
            for line in (run_dir / "trace.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        kinds = [event["kind"] for event in trace]
        self.assertIn("timeout", kinds)
        self.assertIn("provider.abort", kinds)
        self.assertIn("/finally/0", [event["pointer"] for event in trace if event["kind"] == "step.start"])

    def test_recorded_cleanup_failure_replays_with_same_cleanup_outcome(self):
        write_json(self.root / "flows" / "cleanup.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "replay.cleanup",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.echo", "args": {"value": 1}, "bind": "x"}],
            "finally": [{
                "call": "fake.fail",
                "args": {"category": "assertion", "message": "cleanup failed"},
            }],
        })
        recording = self.root / "cleanup.recording.json"
        code, _payload, err = self.run_flow(
            "replay.cleanup", "run-cleanup", "--record", str(recording)
        )
        self.assertEqual(code, 1, err)
        document = json.loads(recording.read_text(encoding="utf-8"))
        self.assertEqual(document["outcome"]["cleanup_category"], "assertion")
        self.assertIn("cleanup failed", document["outcome"]["cleanup_error"])

        code, replayed, err = self.replay(recording, "replay-cleanup")
        self.assertEqual(code, 1, err)
        outcome = json.loads(
            (Path(replayed["artifacts"]) / "outcome.json").read_text(encoding="utf-8")
        )
        self.assertEqual(outcome["cleanup_category"], "assertion")
        self.assertIn("cleanup failed", outcome["cleanup_error"])

    def test_recorded_secret_args_are_redacted_and_still_replay(self):
        write_json(self.root / "flows" / "secret.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "replay.secret",
            "run": {"provider": "fake"},
            "steps": [{
                "call": "fake.echo",
                "args": {"value": "visible", "token": "aaa111bbb222"},
                "bind": "x",
                "assert": {"value": "${x}", "eq": "visible"},
            }],
        })
        recording = self.root / "secret.recording.json"
        code, payload, err = self.run_flow(
            "replay.secret", "run-secret", "--record", str(recording)
        )
        self.assertEqual(code, 0, err)
        text = recording.read_text(encoding="utf-8")
        self.assertNotIn("aaa111bbb222", text)
        self.assertIn("[REDACTED]", text)
        trace = (Path(payload["artifacts"]) / "trace.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("aaa111bbb222", trace)

        code, replayed, err = self.replay(recording, "replay-secret-2")
        self.assertEqual(code, 0, err)
        self.assertEqual(replayed["status"], "passed")

    def test_replayed_failure_capture_matches_recording(self):
        recording = self.root / "capture.recording.json"
        code, _payload, err = self.run_flow(
            "replay.fail", "run-capture", "--record", str(recording)
        )
        self.assertEqual(code, 1, err)
        document = json.loads(recording.read_text(encoding="utf-8"))
        document["outcome"]["failure_capture"] = {"screenshot": "captured.png"}
        write_json(recording, document)

        code, replayed, err = self.replay(recording, "replay-capture")
        self.assertEqual(code, 1, err)
        outcome = json.loads(
            (Path(replayed["artifacts"]) / "outcome.json").read_text(encoding="utf-8")
        )
        self.assertEqual(outcome["failure_capture"], {"screenshot": "captured.png"})

    def test_replay_provider_selects_outcome_by_context(self):
        recording = {
            "provider": "fake",
            "close": {"clean": True, "reason": "legacy", "notes": ""},
            "outcome": {"failure_capture": {"legacy": True}},
            "contexts": [
                {
                    "name": "ue",
                    "provider": "fake",
                    "close": {"clean": False, "reason": "ue refused", "notes": ""},
                    "failure_capture": {"screenshot": "ue.png"},
                },
                {
                    "name": "web",
                    "provider": "fake",
                    "close": {"clean": True, "reason": "web ok", "notes": ""},
                    "failure_capture": {"screenshot": "web.png"},
                },
            ],
        }
        provider = ReplayProvider(recording)
        ue_session = provider.open({"context": "ue"})
        web_session = provider.open({"context": "web"})
        self.assertEqual(
            provider.close(ue_session), CloseOutcome(False, "ue refused", "")
        )
        self.assertEqual(
            provider.close(web_session), CloseOutcome(True, "web ok", "")
        )
        self.assertEqual(
            provider.capture_failure(ue_session, None), {"screenshot": "ue.png"}
        )
        self.assertEqual(
            provider.capture_failure(web_session, None), {"screenshot": "web.png"}
        )

    def test_replay_provider_reproduces_recorded_close_and_capture(self):
        recording = {
            "outcome": {"failure_capture": {"screenshot": "failure.png"}},
            "close": {"clean": False, "reason": "exit 9", "notes": "killed"},
        }
        provider = ReplayProvider(recording)
        self.assertEqual(
            provider.capture_failure(object(), None), {"screenshot": "failure.png"}
        )
        self.assertEqual(
            provider.close(object()), CloseOutcome(False, "exit 9", "killed")
        )

    def test_fault_can_be_absorbed_by_retry(self):
        code, payload, err = self.run_flow(
            "replay.retry", "run-retry", "--fault", "fake.flaky=environment@1"
        )
        self.assertEqual(code, 0, err)
        trace = (Path(payload["artifacts"]) / "trace.jsonl").read_text(encoding="utf-8")
        self.assertIn("retry.failure", trace)
        self.assertIn("injected environment fault", trace)

    def test_fault_sets_the_exit_category(self):
        code, payload, _err = self.run_flow(
            "replay.pass", "run-fault-assertion", "--fault", "fake.echo=assertion@1"
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["status"], "failed")
        code, payload, _err = self.run_flow(
            "replay.pass", "run-fault-environment", "--fault", "fake.echo=environment@1"
        )
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "error")


class FaultParseTests(unittest.TestCase):
    def test_parse_attempt_and_default(self):
        self.assertEqual(parse_fault("a.b=environment"), FaultRule("a.b", "environment", 1))
        self.assertEqual(parse_fault("a.b=assertion@3"), FaultRule("a.b", "assertion", 3))

    def test_bad_faults_are_usage_errors(self):
        for text in ("a.b", "a.b=nope", "a.b=assertion@0", "a.b=assertion@x", "=assertion"):
            with self.assertRaises(UsageError, msg=text):
                parse_fault(text)


if __name__ == "__main__":
    unittest.main()
