from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from flowwright.actions import ActionContext, ActionRegistry
from flowwright.errors import ActionError
from flowwright.cli import main
from flowwright.fmt import format_text
from flowwright.lint import lint_files
from flowwright.provider import BaseProvider, CloseOutcome
from flowwright.suite import effective_flow, load_suite


def invoke(argv):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class RecordingProvider(BaseProvider):
    def __init__(self, name: str) -> None:
        self.name = name
        self.events: list[tuple] = []
        self.targets: list[dict] = []
        self.sessions: list[dict] = []

    def build(self, run):
        self.events.append(("build", run.get("target")))

    def setup(self, run):
        self.events.append(("setup", run.get("target")))

    def open(self, run):
        target = dict(run.get("target") or {})
        self.targets.append(target)
        session = {"provider": self.name, "target": target, "closed": False}
        self.sessions.append(session)
        self.events.append(("open", target))
        return session

    def close(self, session):
        session["closed"] = True
        self.events.append(("close", dict(session["target"])))
        return CloseOutcome(True)


class ContextsRunnerTests(unittest.TestCase):
    def setUp(self):
        self.actions = ActionRegistry()
        self.seen: list[tuple] = []

        def record(context: ActionContext, args):
            self.seen.append((context.context, context.session, args))
            return args.get("value")

        for name, providers in (
            ("ue.echo", ("ue",)),
            ("web.echo", ("web",)),
            ("shared.echo", ()),
        ):
            self.actions.register(
                name,
                record,
                providers=providers,
            )

    def run_flow(self, flow, providers):
        from flowwright.runner import FlowRunner

        return FlowRunner(self.actions, providers).run(flow)

    def flow(self, contexts=None, steps=None, default_context=None):
        run = (
            {"contexts": contexts}
            if contexts is not None
            else {"provider": "ue"}
        )
        if default_context is not None:
            run["default_context"] = default_context
        return {
            "schema": "flowwright.flow/v1",
            "id": "contexts.flow",
            "run": run,
            "steps": steps or [],
        }

    def test_named_contexts_route_actions_open_and_close_in_order(self):
        ue = RecordingProvider("ue")
        web = RecordingProvider("web")
        flow = self.flow(
            contexts={
                "ue": {"provider": "ue", "target": {"mode": "editor"}},
                "web": {"provider": "web", "target": {"url": "http://local"}},
            },
            steps=[
                {"call": "ue.echo", "context": "ue", "args": {"value": "a"}},
                {"call": "web.echo", "context": "web", "args": {"value": "b"}},
                {"call": "shared.echo", "context": "web", "args": {"value": "c"}},
            ],
        )
        result = self.run_flow(flow, {"ue": ue, "web": web})
        self.assertTrue(result.passed, result.error)
        self.assertEqual(self.seen[0][0], "ue")
        self.assertEqual(self.seen[0][1]["provider"], "ue")
        self.assertEqual(self.seen[1][0], "web")
        self.assertEqual(self.seen[1][1]["provider"], "web")
        self.assertEqual(self.seen[2][1]["provider"], "web")
        self.assertEqual(
            ue.events,
            [
                ("build", {"mode": "editor"}),
                ("setup", {"mode": "editor"}),
                ("open", {"mode": "editor"}),
                ("close", {"mode": "editor"}),
            ],
        )
        self.assertEqual(
            web.events,
            [
                ("build", {"url": "http://local"}),
                ("setup", {"url": "http://local"}),
                ("open", {"url": "http://local"}),
                ("close", {"url": "http://local"}),
            ],
        )
        closes = [event.kind for event in result.trace if event.kind == "provider.close"]
        self.assertEqual(len(closes), 2)
        close_contexts = [
            event.detail.get("context")
            for event in result.trace
            if event.kind == "provider.close"
        ]
        self.assertEqual(close_contexts, ["web", "ue"])
        action_contexts = [
            event.detail.get("context")
            for event in result.trace
            if event.kind == "action"
        ]
        self.assertEqual(action_contexts, ["ue", "web", "web"])
        self.assertEqual([item.name for item in result.contexts], ["ue", "web"])
        self.assertEqual(result.close.clean, True)
        self.assertTrue(all(session["closed"] for session in ue.sessions + web.sessions))

    def test_same_provider_opens_independent_sessions_for_each_context(self):
        web = RecordingProvider("web")
        flow = self.flow(
            contexts={
                "first": {"provider": "web", "target": {"sheet": 1}},
                "second": {"provider": "web", "target": {"sheet": 2}},
            },
            steps=[
                {"call": "web.echo", "context": "first", "args": {"value": 1}},
                {"call": "web.echo", "context": "second", "args": {"value": 2}},
            ],
        )
        result = self.run_flow(flow, {"web": web})
        self.assertTrue(result.passed, result.error)
        first_session = self.seen[0][1]
        second_session = self.seen[1][1]
        self.assertIsNot(first_session, second_session)
        self.assertTrue(first_session["closed"])
        self.assertTrue(second_session["closed"])
        self.assertEqual([item.name for item in result.contexts], ["first", "second"])

    def test_default_context_and_reusable_flow_resolution(self):
        ue = RecordingProvider("ue")
        web = RecordingProvider("web")
        reusable = {
            "schema": "flowwright.flow/v1",
            "id": "reusable.click",
            "steps": [{"call": "web.echo", "context": "web", "args": {"value": "child"}}],
        }
        flow = self.flow(
            contexts={
                "ue": {"provider": "ue", "target": {}},
                "web": {"provider": "web", "target": {}},
            },
            default_context="ue",
            steps=[
                {"call": "ue.echo", "args": {"value": "default"}},
                {"call_flow": "reusable.click"},
            ],
        )
        from flowwright.runner import FlowRunner

        result = FlowRunner(
            self.actions,
            {"ue": ue, "web": web},
            flows={"reusable.click": reusable},
        ).run(flow)
        self.assertTrue(result.passed, result.error)
        self.assertEqual([row[0] for row in self.seen], ["ue", "web"])
        self.assertEqual(self.seen[0][1]["provider"], "ue")
        self.assertEqual(self.seen[1][1]["provider"], "web")

    def test_legacy_flow_does_not_enforce_action_providers_metadata(self):
        actions = ActionRegistry()
        seen = []

        def record(context, args):
            seen.append(context.context)
            return args.get("value")

        actions.register("rpg.echo", record, providers=("rpg",))
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "contexts.legacy.providers",
            "run": {"provider": "ya"},
            "steps": [{"call": "rpg.echo", "args": {"value": 1}}],
        }
        from flowwright.runner import FlowRunner

        result = FlowRunner(
            actions,
            {"ya": RecordingProvider("ya")},
        ).run(flow)
        self.assertTrue(result.passed, result.error)
        self.assertEqual(seen, ["default"])

    def test_unknown_context_and_provider_mismatch_are_errors(self):
        ue = RecordingProvider("ue")
        flow = self.flow(
            contexts={"ue": {"provider": "ue", "target": {}}},
            steps=[{"call": "ue.echo", "context": "missing"}],
        )
        result = self.run_flow(flow, {"ue": ue})
        self.assertEqual(result.status, "error")
        self.assertIn("context 'missing' is not open", result.error)

        flow = self.flow(
            contexts={"ue": {"provider": "ue", "target": {}}},
            steps=[{"call": "web.echo", "context": "ue"}],
        )
        result = self.run_flow(flow, {"ue": ue})
        self.assertEqual(result.status, "error")
        self.assertIn("not available for context 'ue'", result.error)

        flow = self.flow(
            contexts={"ue": {"provider": "ue", "target": {}}},
            default_context="missing",
            steps=[],
        )
        result = self.run_flow(flow, {"ue": ue})
        self.assertEqual(result.status, "error")
        self.assertIn("does not name a declared context", result.error)

        flow = self.flow(
            contexts={"ue": {"provider": "missing", "target": {}}},
            steps=[],
        )
        result = self.run_flow(flow, {})
        self.assertEqual(result.status, "error")
        self.assertIn("unknown provider 'missing'", result.error)

    def test_legacy_flow_still_uses_default_context_and_old_trace_shape(self):
        ue = RecordingProvider("ue")
        flow = self.flow(
            steps=[{"call": "ue.echo", "args": {"value": "legacy"}}],
        )
        result = self.run_flow(flow, {"ue": ue})
        self.assertTrue(result.passed, result.error)
        self.assertEqual(self.seen[0][0], "default")
        action = next(event for event in result.trace if event.kind == "action")
        self.assertNotIn("context", action.detail)
        self.assertEqual([item.name for item in result.contexts], ["default"])

    def test_suite_defaults_apply_timeout_but_not_provider_to_named_contexts(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "suite.json"
            path.write_text(
                json.dumps({
                    "schema": "flowwright.suite/v1",
                    "id": "contexts",
                    "flows": ["a"],
                    "defaults": {
                        "provider": "ignored",
                        "target": {"project": "ignored"},
                        "timeout_s": 9,
                    },
                }),
                encoding="utf-8",
            )
            suite = load_suite(path)
        effective = effective_flow(
            suite,
            {
                "schema": "flowwright.flow/v1",
                "id": "a",
                "run": {
                    "contexts": {"ue": {"provider": "ue", "target": {"project": "own"}}},
                },
                "steps": [],
            },
            "a",
        )
        self.assertEqual(
            effective["run"],
            {
                "contexts": {"ue": {"provider": "ue", "target": {"project": "own"}}},
                "timeout_s": 9,
            },
        )


class ContextsSchemaFormatTests(unittest.TestCase):
    def test_contexts_format_keeps_declaration_order_and_rejects_mixed_forms(self):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "contexts.format",
            "run": {
                "contexts": {
                    "web": {"provider": "browser", "target": {"base_url": "http://x"}},
                    "ue": {"provider": "ue", "target": {}},
                },
                "default_context": "ue",
            },
            "steps": [
                {
                    "description": "Route a click to the browser context",
                    "call": "browser.click",
                    "context": "web",
                }
            ],
        }
        text = format_text(json.dumps(document))
        formatted = json.loads(text)
        self.assertEqual(list(formatted["run"]["contexts"]), ["web", "ue"])
        self.assertEqual(formatted["run"]["default_context"], "ue")
        self.assertEqual(formatted["steps"][0]["context"], "web")
        self.assertEqual(format_text(text), text)

        from flowwright import schema

        findings = schema.validate(
            {
                "schema": "flowwright.flow/v1",
                "id": "bad.contexts",
                "run": {
                    "provider": "ue",
                    "contexts": {"ue": {"provider": "ue"}},
                },
                "steps": [],
            },
            "flow",
        )
        self.assertTrue(findings)
        findings = schema.validate(
            {
                "schema": "flowwright.flow/v1",
                "id": "bad.contexts",
                "run": {"default_context": "ue"},
                "steps": [],
            },
            "flow",
        )
        self.assertTrue(findings)


class ContextsLintTests(unittest.TestCase):
    def test_lint_validates_contexts_targets_capabilities_and_actions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "flows").mkdir()
            path = root / "flows" / "contexts.flow.json"
            actions = {
                "schema": "flowwright.actions/v1",
                "registry_version": "ctx-1",
                "actions": [
                    {
                        "name": "ue.echo",
                        "description": "Echo through the UE context fixture.",
                        "args": {"type": "object"},
                        "providers": ["ue"],
                    },
                    {
                        "name": "web.echo",
                        "description": "Echo through the web context fixture.",
                        "args": {"type": "object"},
                        "providers": ["web"],
                    },
                    {
                        "name": "file.write",
                        "description": "Write a file in the default context fixture.",
                        "args": {"type": "object"},
                    },
                ],
            }
            (root / "actions.json").write_text(json.dumps(actions), encoding="utf-8")
            document = {
                "schema": "flowwright.flow/v1",
                "id": "contexts.lint",
                "run": {
                    "contexts": {
                        "ue": {"provider": "ue", "target": {"mode": "editor"}},
                        "web": {"provider": "web", "target": {"url": "http://x"}},
                    },
                    "default_context": "ue",
                },
                "steps": [
                    {"call": "ue.echo"},
                    {"call": "web.echo", "context": "web"},
                    {"call": "file.write"},
                ],
            }
            path.write_text(format_text(json.dumps(document)), encoding="utf-8")
            from flowwright.workspace import ActionCatalog

            catalog = ActionCatalog.from_snapshot(actions)
            targets = {
                "ue": {"type": "object", "properties": {"mode": {"type": "string"}}},
                "web": {"type": "object", "required": ["url"], "properties": {"url": {"type": "string"}}},
            }
            capabilities = {"ue": ("ue",), "web": ("web",)}
            self.assertEqual(
                lint_files(
                    [path],
                    roots=[root],
                    catalog=catalog,
                    provider_targets=targets,
                    provider_capabilities=capabilities,
                ),
                [],
            )

            bad = json.loads(json.dumps(document))
            bad["steps"].append({"call": "web.echo", "context": "missing"})
            bad["steps"].append({"call": "web.echo", "context": "ue"})
            bad["run"]["contexts"]["web"]["target"] = {}
            bad["run"]["contexts"]["ue"]["requirements"] = ["gpu"]
            path.write_text(format_text(json.dumps(bad)), encoding="utf-8")
            findings = lint_files(
                [path],
                roots=[root],
                catalog=catalog,
                provider_targets=targets,
                provider_capabilities=capabilities,
            )
            by_code = {}
            for finding in findings:
                by_code.setdefault(finding.code, []).append(finding.pointer)
            self.assertIn("/steps/3/context", by_code.get("FLOW-039", []))
            self.assertIn("/steps/4/context", by_code.get("FLOW-039", []))
            self.assertIn("/run/contexts/web/target", by_code.get("FLOW-038", []))
            self.assertIn("/run/contexts/ue/requirements/0", by_code.get("FLOW-037", []))

            bad_default = json.loads(json.dumps(document))
            bad_default["run"]["default_context"] = "missing"
            path.write_text(format_text(json.dumps(bad_default)), encoding="utf-8")
            findings = lint_files([path], roots=[root], catalog=catalog)
            self.assertIn("FLOW-039", {finding.code for finding in findings})

    def test_legacy_flow_lint_allows_action_providers_labels(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "legacy.flow.json"
            path.write_text(
                format_text(
                    json.dumps({
                        "schema": "flowwright.flow/v1",
                        "id": "legacy.providers",
                        "run": {"provider": "ya", "target": {}},
                        "steps": [{"call": "rpg.echo"}],
                    })
                ),
                encoding="utf-8",
            )
            actions = {
                "schema": "flowwright.actions/v1",
                "actions": [{
                    "name": "rpg.echo",
                    "description": "Echo through a legacy provider-labelled Action.",
                    "args": {"type": "object"},
                    "providers": ["rpg"],
                }],
            }
            from flowwright.workspace import ActionCatalog

            findings = lint_files(
                [path],
                roots=[root],
                catalog=ActionCatalog.from_snapshot(actions),
                provider_targets={"ya": {"type": "object"}},
                provider_capabilities={"ya": ("engine",)},
            )
        self.assertEqual(findings, [])

    def test_reusable_flow_context_reference_is_resolved_at_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "child.flow.json"
            path.write_text(
                format_text(
                    json.dumps({
                        "schema": "flowwright.flow/v1",
                        "id": "child",
                        "steps": [{"call": "ue.echo", "context": "ue"}],
                    })
                ),
                encoding="utf-8",
            )
            actions = {
                "schema": "flowwright.actions/v1",
                "actions": [{
                    "name": "ue.echo",
                    "description": "Echo through a reusable Flow UE context.",
                    "args": {"type": "object"},
                    "providers": ["ue"],
                }],
            }
            from flowwright.workspace import ActionCatalog

            findings = lint_files(
                [path],
                roots=[root],
                catalog=ActionCatalog.from_snapshot(actions),
                provider_capabilities={"ue": ("ue",)},
            )
        self.assertEqual(findings, [])


class ContextsCliTests(unittest.TestCase):
    def test_cli_runs_two_contexts_with_separate_providers(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            project.mkdir()
            for name in ("ctx_cli_actions", "ctx_cli_providers"):
                sys.modules.pop(name, None)
            (project / "ctx_cli_actions.py").write_text(
                "import json\n"
                "import os\n"
                "from flowwright.actions import ActionRegistry\n"
                "def create_registry(options=None):\n"
                "    registry = ActionRegistry('ctx-cli-1')\n"
                "    def record(context, args):\n"
                "        path = os.environ.get('CONTEXT_CLI_LOG')\n"
                "        if path:\n"
                "            with open(path, 'a', encoding='utf-8') as stream:\n"
                "                stream.write(json.dumps({\n"
                "                    'context': context.context,\n"
                "                    'session': context.session,\n"
                "                    'value': args.get('value'),\n"
                "                }, sort_keys=True) + '\\n')\n"
                "        return args.get('value')\n"
                "    registry.register('project.ue', record, providers=('ue',))\n"
                "    registry.register('project.web', record, providers=('web',))\n"
                "    return registry\n",
                encoding="utf-8",
            )
            (project / "ctx_cli_providers.py").write_text(
                "import json\n"
                "import os\n"
                "from flowwright.provider import BaseProvider, CloseOutcome\n"
                "def _log(row):\n"
                "    path = os.environ.get('CONTEXT_PROVIDER_LOG')\n"
                "    if path:\n"
                "        with open(path, 'a', encoding='utf-8') as stream:\n"
                "            stream.write(json.dumps(row, sort_keys=True) + '\\n')\n"
                "class Provider(BaseProvider):\n"
                "    def __init__(self, name):\n"
                "        self.name = name\n"
                "    def build(self, run):\n"
                "        _log({'event': 'build', 'provider': self.name})\n"
                "    def setup(self, run):\n"
                "        _log({'event': 'setup', 'provider': self.name})\n"
                "    def open(self, run):\n"
                "        _log({'event': 'open', 'provider': self.name, 'target': run.get('target')})\n"
                "        return {'provider': self.name, 'target': run.get('target')}\n"
                "    def close(self, session):\n"
                "        _log({'event': 'close', 'provider': session['provider']})\n"
                "        return CloseOutcome(True)\n"
                "def create_ue(options=None):\n"
                "    return Provider('ue')\n"
                "def create_web(options=None):\n"
                "    return Provider('web')\n",
                encoding="utf-8",
            )
            (root / "actions.json").write_text(
                json.dumps({
                    "schema": "flowwright.actions/v1",
                    "registry_version": "ctx-cli-1",
                    "actions": [
                        {"name": "project.ue", "args": {"type": "object"}, "providers": ["ue"]},
                        {"name": "project.web", "args": {"type": "object"}, "providers": ["web"]},
                    ],
                }),
                encoding="utf-8",
            )
            (root / "workspace.json").write_text(
                json.dumps({
                    "schema": "flowwright.workspace/v1",
                    "roots": ["flows"],
                    "actions": [{
                        "manifest": "actions.json",
                        "path": "project",
                        "module": "ctx_cli_actions",
                        "factory": "create_registry",
                    }],
                    "providers": [
                        {
                            "id": "ue",
                            "path": "project",
                            "module": "ctx_cli_providers",
                            "factory": "create_ue",
                        },
                        {
                            "id": "web",
                            "path": "project",
                            "module": "ctx_cli_providers",
                            "factory": "create_web",
                        },
                    ],
                    "artifact_root": "evidence",
                }),
                encoding="utf-8",
            )
            (root / "flows").mkdir()
            (root / "flows" / "cli.contexts.flow.json").write_text(
                format_text(
                    json.dumps({
                        "schema": "flowwright.flow/v1",
                        "id": "cli.contexts",
                        "run": {
                            "contexts": {
                                "ue": {"provider": "ue", "target": {"mode": "editor"}},
                                "web": {"provider": "web", "target": {"url": "http://x"}},
                            }
                        },
                        "steps": [
                            {"call": "project.ue", "args": {"value": "a"}},
                            {"call": "project.web", "context": "web", "args": {"value": "b"}},
                        ],
                    })
                ),
                encoding="utf-8",
            )
            log = root / "actions.jsonl"
            provider_log = root / "providers.jsonl"
            import os

            old_actions = os.environ.get("CONTEXT_CLI_LOG")
            old_provider = os.environ.get("CONTEXT_PROVIDER_LOG")
            os.environ["CONTEXT_CLI_LOG"] = str(log)
            os.environ["CONTEXT_PROVIDER_LOG"] = str(provider_log)
            try:
                code, out, err = invoke([
                    "run", "cli.contexts", "--workspace", str(root / "workspace.json"),
                    "--artifacts", str(root / "artifacts"),
                ])
            finally:
                if old_actions is None:
                    os.environ.pop("CONTEXT_CLI_LOG", None)
                else:
                    os.environ["CONTEXT_CLI_LOG"] = old_actions
                if old_provider is None:
                    os.environ.pop("CONTEXT_PROVIDER_LOG", None)
                else:
                    os.environ["CONTEXT_PROVIDER_LOG"] = old_provider
            self.assertEqual(code, 0, err)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "passed")
            action_rows = [
                json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual([row["context"] for row in action_rows], ["ue", "web"])
            self.assertEqual(action_rows[0]["session"]["provider"], "ue")
            self.assertEqual(action_rows[1]["session"]["provider"], "web")
            events = [
                json.loads(line) for line in provider_log.read_text(encoding="utf-8").splitlines()
            ]
            opens = [row for row in events if row["event"] == "open"]
            self.assertEqual([row["provider"] for row in opens], ["ue", "web"])
            closes = [row["provider"] for row in events if row["event"] == "close"]
            self.assertEqual(closes, ["web", "ue"])
            trace = [
                json.loads(line)
                for line in (Path(payload["artifacts"]) / "trace.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            action_events = [row for row in trace if row["kind"] == "action"]
            self.assertEqual([row["detail"].get("context") for row in action_events], ["ue", "web"])


if __name__ == "__main__":
    unittest.main()


class ContextFailureProvider(RecordingProvider):
    def __init__(self, name: str, *, capture_error: bool = False,
                 open_error: str | None = None, close_error: str | None = None) -> None:
        super().__init__(name)
        self.capture_error = capture_error
        self.open_error = open_error
        self.close_error = close_error
        self.aborted: list[str] = []
        self.capture_paths: list[Path] = []
        self.capture_results: list[dict] = []

    def open(self, run):
        if self.open_error is not None:
            raise Exception(self.open_error)
        return super().open(run)

    def abort(self, session, reason):
        self.aborted.append(reason)
        self.events.append(("abort", reason))

    def capture_failure(self, session, failure):
        import json
        from pathlib import Path

        self.events.append(("capture", failure.error))
        path = Path(failure.artifacts) / "failure.png"
        self.capture_paths.append(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if self.capture_error:
            raise RuntimeError("capture broke")
        path.write_bytes(b"png")
        result = {"screenshot": "failure.png", "context": self.name}
        self.capture_results.append(result)
        return result

    def close(self, session):
        if self.close_error is not None:
            session["closed"] = True
            self.events.append(("close", dict(session["target"])))
            return CloseOutcome(False, self.close_error)
        return super().close(session)


class ContextsFailureTests(unittest.TestCase):
    def setUp(self):
        self.actions = ActionRegistry()
        self.seen = []

        def record(context, args):
            self.seen.append((context.context, dict(context.session)))
            return args.get("value")

        def fail(_context, _args):
            raise ActionError("assertion", "main boom")

        def slow(_context, _args):
            import time

            time.sleep(0.4)
            return "done"

        self.actions.register("test.record", record)
        self.actions.register("test.fail", fail)
        self.actions.register("test.slow", slow)

    def flow(self, contexts, steps, finally_steps=None):
        document = {
            "schema": "flowwright.flow/v1",
            "id": "contexts.failure",
            "run": {"contexts": contexts},
            "steps": steps,
        }
        if finally_steps is not None:
            document["finally"] = finally_steps
        return document

    def run_flow(self, flow, providers, artifacts=None):
        from flowwright.runner import FlowRunner

        return FlowRunner(
            self.actions, providers, artifacts=artifacts
        ).run(flow)

    def test_failure_capture_covers_all_contexts_before_finally_and_close(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        artifacts = Path(temporary.name)
        ue = ContextFailureProvider("ue")
        web = ContextFailureProvider("web", capture_error=True)
        flow = self.flow(
            {
                "ue": {"provider": "ue", "target": {}},
                "web": {"provider": "web", "target": {}},
            },
            steps=[
                {"call": "test.record", "args": {"value": "a"}},
                {"call": "test.fail"},
            ],
            finally_steps=[
                {"call": "test.record", "context": "web", "args": {"value": "cleanup"}}
            ],
        )
        result = self.run_flow(flow, {"ue": ue, "web": web}, artifacts=artifacts)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_category, "assertion")
        self.assertIn("main boom", result.error)
        captures = [
            event for event in result.trace if event.kind == "provider.capture_failure"
        ]
        self.assertEqual([event.detail.get("context") for event in captures], ["ue", "web"])
        self.assertEqual(captures[1].status, "error")
        self.assertIn("capture broke", captures[1].detail["error"])
        finally_index = next(
            index for index, event in enumerate(result.trace)
            if event.kind == "step.start" and event.pointer == "/finally/0"
        )
        capture_indexes = [
            index for index, event in enumerate(result.trace)
            if event.kind == "provider.capture_failure"
        ]
        self.assertTrue(all(index < finally_index for index in capture_indexes))
        close_indexes = [
            index for index, event in enumerate(result.trace)
            if event.kind == "provider.close"
        ]
        self.assertTrue(all(finally_index < index for index in close_indexes))
        self.assertEqual(
            [event.detail.get("context") for event in result.trace if event.kind == "provider.close"],
            ["web", "ue"],
        )
        self.assertEqual(ue.capture_paths[0], artifacts / "contexts" / "ue" / "failure.png")
        self.assertEqual(web.capture_paths[0], artifacts / "contexts" / "web" / "failure.png")
        self.assertTrue((artifacts / "contexts" / "ue" / "failure.png").is_file())
        self.assertFalse((artifacts / "contexts" / "web" / "failure.png").exists())
        outcomes = {item.name: item for item in result.contexts}
        self.assertEqual(outcomes["ue"].failure_capture["screenshot"], "failure.png")
        self.assertIsNone(outcomes["web"].failure_capture)
        self.assertEqual(result.failure_capture, outcomes["ue"].failure_capture)
        # finally could read the web context session, which stayed open until after it ran
        self.assertFalse(self.seen[-1][1]["closed"])

    def test_timeout_aborts_all_contexts_and_closes_in_reverse_order(self):
        ue = ContextFailureProvider("ue")
        web = ContextFailureProvider("web")
        flow = self.flow(
            {
                "ue": {"provider": "ue", "target": {}},
                "web": {"provider": "web", "target": {}},
            },
            steps=[{"call": "test.slow", "context": "web", "timeout_s": 0.02}],
        )
        result = self.run_flow(flow, {"ue": ue, "web": web})
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "timeout")
        self.assertEqual(len(ue.aborted), 1)
        self.assertEqual(len(web.aborted), 1)
        self.assertIn("timed out", web.aborted[0])
        aborts = [event for event in result.trace if event.kind == "provider.abort"]
        self.assertEqual([event.detail.get("context") for event in aborts], ["ue", "web"])
        closes = [event for event in result.trace if event.kind == "provider.close"]
        self.assertEqual([event.detail.get("context") for event in closes], ["web", "ue"])
        self.assertTrue(all(session["closed"] for session in ue.sessions + web.sessions))

    def test_close_failure_does_not_prevent_closing_or_mask_main_failure(self):
        ue = ContextFailureProvider("ue")
        web = ContextFailureProvider("web", close_error="web refused to close")
        flow = self.flow(
            {
                "ue": {"provider": "ue", "target": {}},
                "web": {"provider": "web", "target": {}},
            },
            steps=[{"call": "test.fail"}],
        )
        result = self.run_flow(flow, {"ue": ue, "web": web})
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.error_category, "assertion")
        self.assertIn("main boom", result.error)
        self.assertTrue(all(session["closed"] for session in ue.sessions + web.sessions))
        outcomes = {item.name: item for item in result.contexts}
        self.assertFalse(outcomes["web"].close.clean)
        self.assertTrue(outcomes["ue"].close.clean)

        passing = self.flow(
            {
                "ue": {"provider": "ue", "target": {}},
                "web": {"provider": "web", "target": {}},
            },
            steps=[],
        )
        result = self.run_flow(
            passing,
            {
                "ue": ContextFailureProvider("ue"),
                "web": ContextFailureProvider("web", close_error="web refused to close"),
            },
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.error_category, "environment")
        self.assertIn("web refused to close", result.error)

    def test_partial_open_failure_closes_previous_contexts_and_captures_them(self):
        ue = ContextFailureProvider("ue")
        web = ContextFailureProvider("web", open_error="web cannot open")
        flow = self.flow(
            {
                "ue": {"provider": "ue", "target": {}},
                "web": {"provider": "web", "target": {}},
            },
            steps=[{"call": "test.record"}],
        )
        result = self.run_flow(flow, {"ue": ue, "web": web})
        self.assertEqual(result.status, "error")
        self.assertIn("web cannot open", result.error)
        self.assertTrue(ue.sessions[0]["closed"])
        self.assertTrue(any(event.kind == "provider.capture_failure" for event in result.trace))
        closes = [event for event in result.trace if event.kind == "provider.close"]
        self.assertEqual([event.detail.get("context") for event in closes], ["ue"])
        self.assertEqual([item.name for item in result.contexts], ["ue"])
        self.assertEqual(self.seen, [])

    def test_finally_referencing_unopened_context_is_a_clear_cleanup_error(self):
        ue = ContextFailureProvider("ue")
        flow = self.flow(
            {"ue": {"provider": "ue", "target": {}}},
            steps=[],
            finally_steps=[{"call": "test.record", "context": "web"}],
        )
        result = self.run_flow(flow, {"ue": ue})
        self.assertEqual(result.status, "error")
        self.assertIn("context 'web' is not open", result.error)
        self.assertIn("context 'web' is not open", result.cleanup_error)
        self.assertTrue(ue.sessions[0]["closed"])


class ContextsObservationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write_json(self, path: Path, document) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2), encoding="utf-8")

    def write_fake_workspace(self) -> Path:
        from flowwright.fake import FakeActionRegistry

        workspace = self.root / "workspace.json"
        self.write_json(self.root / "actions.json", FakeActionRegistry().snapshot())
        self.write_json(workspace, {
            "schema": "flowwright.workspace/v1",
            "roots": ["flows"],
            "actions": [{"manifest": "actions.json"}],
            "artifact_root": "evidence",
        })
        self.write_json(self.root / "flows" / "contexts.record.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "contexts.record",
            "run": {
                "contexts": {
                    "ue": {"provider": "fake", "target": {"mode": "editor"}},
                    "web": {"provider": "fake", "target": {"url": "http://local"}},
                }
            },
            "steps": [
                {"call": "fake.echo", "args": {"value": 1}},
                {"call": "fake.echo", "context": "web", "args": {"value": 2}},
            ],
        })
        return workspace

    def test_evidence_otel_and_report_keep_context_outcomes_and_artifacts(self):
        from flowwright.evidence import write_evidence
        from flowwright.otel import build_document
        from flowwright.reports import (
            from_result,
            render_html,
            render_junit,
            render_markdown,
        )
        from flowwright.workspace import ActionCatalog

        actions = ActionRegistry()

        def fail(_context, _args):
            raise ActionError("assertion", "main boom")

        actions.register("test.fail", fail)
        flow = {
            "schema": "flowwright.flow/v1",
            "id": "contexts.observability",
            "run": {
                "contexts": {
                    "ue": {"provider": "ue", "target": {}},
                    "web": {"provider": "web", "target": {}},
                }
            },
            "steps": [{"call": "test.fail"}],
        }
        from flowwright.runner import FlowRunner

        artifacts = self.root / "run"
        result = FlowRunner(
            actions,
            {
                "ue": ContextFailureProvider("ue"),
                "web": ContextFailureProvider("web"),
            },
            artifacts=artifacts,
        ).run(flow)
        self.assertEqual(result.status, "failed")
        paths = write_evidence(
            result,
            flow,
            {flow["id"]: flow},
            ActionCatalog.from_snapshot(actions.snapshot()),
            artifacts,
            "ue",
        )
        manifest = json.loads(paths.manifest.read_text(encoding="utf-8"))
        outcome = json.loads(paths.outcome.read_text(encoding="utf-8"))
        bundle = json.loads(paths.failure_bundle.read_text(encoding="utf-8"))
        for payload in (manifest, outcome, bundle):
            contexts = {row["name"]: row for row in payload["contexts"]}
            self.assertEqual(list(contexts), ["ue", "web"])
            self.assertEqual(contexts["ue"]["provider"], "ue")
            self.assertEqual(contexts["ue"]["artifacts"], "contexts/ue")
            self.assertTrue(contexts["ue"]["close"]["clean"])
            self.assertEqual(contexts["web"]["artifacts"], "contexts/web")
            self.assertEqual(contexts["web"]["failure_capture"]["context"], "web")
        self.assertEqual(outcome["failure_capture"]["context"], "ue")

        otel = build_document(result.trace, flow_id=result.flow_id)
        values = []
        for resource in otel.get("resourceSpans", []):
            for scope in resource.get("scopeSpans", []):
                for span in scope.get("spans", []):
                    for attribute in span.get("attributes", []):
                        values.append((attribute["key"], next(iter(attribute["value"].values()))))
                    for event in span.get("events", []):
                        for attribute in event.get("attributes", []):
                            values.append((attribute["key"], next(iter(attribute["value"].values()))))
        contexts_seen = {value for key, value in values if key == "flow.context"}
        self.assertEqual(contexts_seen, {"ue", "web"})
        self.assertIn(("flow.close.clean", True), values)
        self.assertTrue(any(key == "flow.failure_capture" for key, _ in values))

        report = from_result(result, artifacts=paths.directory, provider="ue")
        contexts = report["cases"][0]["contexts"]
        self.assertEqual([row["name"] for row in contexts], ["ue", "web"])
        self.assertEqual(contexts[0]["artifacts"], "contexts/ue")
        junit = render_junit(report)
        markdown = render_markdown(report)
        html_text = render_html(report)
        for text in (junit, markdown, html_text):
            self.assertIn("context ue [ue]", text)
            self.assertIn("artifacts=contexts/web", text)
        self.assertIn("failure_capture=", junit)
        self.assertIn("failure_capture=", html_text)

    def test_recording_and_replay_multiple_contexts_and_mismatch(self):
        workspace = self.write_fake_workspace()
        recording_path = self.root / "contexts.recording.json"
        code, out, err = invoke([
            "run", "contexts.record", "--workspace", str(workspace),
            "--artifacts", str(self.root / "run"), "--record", str(recording_path),
        ])
        self.assertEqual(code, 0, err)
        recording = json.loads(recording_path.read_text(encoding="utf-8"))
        self.assertEqual([row["context"] for row in recording["actions"]], ["ue", "web"])
        contexts = {row["name"]: row for row in recording["contexts"]}
        self.assertEqual(list(contexts), ["ue", "web"])
        self.assertEqual(contexts["ue"]["artifacts"], "contexts/ue")
        self.assertTrue(contexts["web"]["close"]["clean"])

        code, out, err = invoke([
            "replay", str(recording_path), "--workspace", str(workspace),
            "--artifacts", str(self.root / "replayed"),
        ])
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        replayed_dir = Path(payload["artifacts"])
        replay_manifest = json.loads((replayed_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual([row["name"] for row in replay_manifest["contexts"]], ["ue", "web"])
        replay_trace = [
            json.loads(line)
            for line in (replayed_dir / "trace.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        closes = [
            row["detail"].get("context")
            for row in replay_trace if row["kind"] == "provider.close"
        ]
        self.assertEqual(closes, ["web", "ue"])

        mismatch = json.loads(json.dumps(recording))
        mismatch["actions"][0]["context"] = "web"
        mismatch_path = self.root / "mismatch.recording.json"
        self.write_json(mismatch_path, mismatch)
        code, out, err = invoke([
            "replay", str(mismatch_path), "--workspace", str(workspace),
            "--artifacts", str(self.root / "mismatch"),
        ])
        self.assertNotEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "error")
        self.assertIn("replay context mismatch", payload["error"])

        changed_outcome = json.loads(json.dumps(recording))
        changed_outcome["contexts"][1]["provider"] = "other"
        changed_path = self.root / "outcome.recording.json"
        self.write_json(changed_path, changed_outcome)
        code, out, err = invoke([
            "replay", str(changed_path), "--workspace", str(workspace),
            "--artifacts", str(self.root / "outcome-mismatch"),
        ])
        self.assertNotEqual(code, 0)
        self.assertIn("replay contexts", json.loads(out)["error"])

        legacy_recording = self.root / "contexts.legacy.recording.json"
        self.write_json(self.root / "flows" / "contexts.legacy.flow.json", {
            "schema": "flowwright.flow/v1",
            "id": "contexts.legacy",
            "run": {"provider": "fake"},
            "steps": [{"call": "fake.echo", "args": {"value": 1}}],
        })
        code, out, err = invoke([
            "run", "contexts.legacy", "--workspace", str(workspace),
            "--artifacts", str(self.root / "legacy"), "--record", str(legacy_recording),
        ])
        self.assertEqual(code, 0, err)
        legacy = json.loads(legacy_recording.read_text(encoding="utf-8"))
        self.assertNotIn("contexts", legacy)
        self.assertNotIn("context", legacy["actions"][0])

    def test_suite_and_matrix_summaries_and_reports_keep_contexts(self):
        workspace = self.write_fake_workspace()
        suite_path = self.root / "smoke.suite.json"
        self.write_json(suite_path, {
            "schema": "flowwright.suite/v1",
            "id": "contexts.suite",
            "flows": ["contexts.record"],
        })
        suite_reports = self.root / "suite-reports"
        code, out, err = invoke([
            "suite", str(suite_path), "--workspace", str(workspace),
            "--artifacts", str(self.root / "suite-artifacts"),
            "--report-dir", str(suite_reports),
        ])
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        entry = summary["entries"][0]
        self.assertEqual([row["name"] for row in entry["contexts"]], ["ue", "web"])
        self.assertEqual(entry["contexts"][1]["artifacts"], "contexts/web")
        suite_dir = Path(summary["artifacts"])
        self.assertEqual(
            json.loads((suite_dir / "summary.json").read_text(encoding="utf-8")), summary
        )
        self.assertIn("context ue [fake]", (suite_reports / "junit.xml").read_text(encoding="utf-8"))
        self.assertIn("artifacts=contexts/web", (suite_reports / "summary.md").read_text(encoding="utf-8"))
        self.assertIn("context web [fake]", (suite_reports / "summary.html").read_text(encoding="utf-8"))

        matrix_path = self.root / "smoke.matrix.json"
        self.write_json(matrix_path, {
            "schema": "flowwright.matrix/v1",
            "flows": ["contexts.record"],
        })
        matrix_reports = self.root / "matrix-reports"
        code, out, err = invoke([
            "matrix", "--workspace", str(workspace), "--matrix", str(matrix_path),
            "--artifacts", str(self.root / "matrix-artifacts"),
            "--report-dir", str(matrix_reports),
        ])
        self.assertEqual(code, 0, err)
        matrix_summary = json.loads(out)
        cell = matrix_summary["cells"][0]
        self.assertEqual([row["name"] for row in cell["contexts"]], ["ue", "web"])
        self.assertEqual(cell["contexts"][0]["artifacts"], "contexts/ue")
        self.assertEqual([row["name"] for row in cell["attempts"][0]["contexts"]], ["ue", "web"])
        self.assertIn("context ue [fake]", (matrix_reports / "summary.md").read_text(encoding="utf-8"))
        self.assertIn("artifacts=contexts/ue", (matrix_reports / "summary.html").read_text(encoding="utf-8"))
