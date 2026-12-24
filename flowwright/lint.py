"""Static Flow lint: schema, shape, bindings, Action references and call graph."""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import eval as flow_eval
from . import expr, schema, source
from .contexts import parse_run_contexts
from .errors import Diagnostic, ExecutionError, InputError
from .fmt import format_text
from .workspace import ActionCatalog

NODE_KEYS = ("call", "select", "if", "foreach", "parallel", "call_flow", "wait")
STEP_ALLOWED = {
    "call": frozenset({"description", "timeout_s", "call", "context", "args", "bind", "assert", "retry"}),
    "select": frozenset({"description", "timeout_s", "select", "bind", "assert", "retry"}),
    "if": frozenset({"description", "timeout_s", "if", "then", "else"}),
    "foreach": frozenset({"description", "timeout_s", "foreach", "as", "max_iterations", "steps"}),
    "parallel": frozenset({"description", "timeout_s", "parallel"}),
    "call_flow": frozenset({"description", "timeout_s", "call_flow", "inputs", "outputs", "assert"}),
    "wait": frozenset({"description", "timeout_s", "context", "wait"}),
}
RESERVED_BINDS = frozenset({"inputs", "item", "true", "false", "null", "in", "and", "or", "not"})
BIND_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclasses.dataclass
class LoadedFlow:
    path: Path
    document: dict[str, Any]
    flow_id: str
    has_run: bool
    calls: tuple[str, ...] = ()

    @property
    def inputs_properties(self) -> set[str]:
        return _properties(self.document.get("inputs"))

    @property
    def outputs_properties(self) -> set[str]:
        return set(_property_schemas(self.document.get("outputs")))

    @property
    def inputs_schemas(self) -> dict[str, Any]:
        return _property_schemas(self.document.get("inputs"))

    @property
    def outputs_schemas(self) -> dict[str, Any]:
        return _property_schemas(self.document.get("outputs"))


def _properties(schema_document: Any) -> set[str]:
    return set(_property_schemas(schema_document))


def _property_schemas(schema_document: Any) -> dict[str, Any]:
    if not isinstance(schema_document, dict):
        return {}
    properties = schema_document.get("properties")
    return dict(properties) if isinstance(properties, dict) else {}


def _schema_types(schema_document: Any) -> set[str] | None:
    if not isinstance(schema_document, dict):
        return None
    declared = schema_document.get("type")
    if isinstance(declared, str):
        return {declared}
    if isinstance(declared, list) and all(isinstance(item, str) for item in declared):
        return set(declared)
    return None


def _schemas_compatible(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    expected_types = _schema_types(expected)
    actual_types = _schema_types(actual)
    if expected_types is None or actual_types is None:
        return True
    for actual_type in actual_types:
        if actual_type in expected_types:
            return True
        if actual_type == "integer" and "number" in expected_types:
            return True
    return False


def _is_array_schema(schema_document: Any) -> bool:
    types = _schema_types(schema_document)
    return types is None or "array" in types


def _type_label(schema_document: Any) -> str:
    types = _schema_types(schema_document)
    return "/".join(sorted(types)) if types else "unknown"


def _contains_expression(value: Any) -> bool:
    if isinstance(value, str):
        return "${" in value
    if isinstance(value, dict):
        return any(_contains_expression(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_expression(item) for item in value)
    return False


def _walk_calls(value: Any) -> Iterable[str]:
    if isinstance(value, dict):
        target = value.get("call_flow")
        if isinstance(target, str):
            yield target
        for item in value.values():
            yield from _walk_calls(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_calls(item)


class FlowIndex:
    """All Flows under the lint roots, keyed by their declared id."""

    def __init__(self) -> None:
        self.flows: dict[str, LoadedFlow] = {}
        self.duplicates: set[str] = set()
        self.cycle_members: set[str] = set()
        self.called_ids: set[str] = set()

    @classmethod
    def build(
        cls,
        roots: Iterable[Path],
        seed_files: Iterable[Path] = (),
        texts: Mapping[Path, str] | None = None,
    ) -> "FlowIndex":
        index = cls()
        overrides = {Path(path).resolve(): text for path, text in (texts or {}).items()}
        files = {path.resolve() for path in seed_files}
        for root in roots:
            if root.is_file():
                files.add(root.resolve())
            elif root.is_dir():
                files.update(path.resolve() for path in source.flow_files(root))
        for path in sorted(files):
            index._add(path, overrides.get(path))
        index._find_cycles()
        return index

    def _add(self, path: Path, text: str | None = None) -> None:
        try:
            if text is None:
                document = source.parse_flow_file(path)
            else:
                document = source.parse_flow_text(text, source.flow_format(path))
        except (OSError, source.FlowSourceError):
            return
        if not isinstance(document, dict):
            return
        flow_id = document.get("id")
        if not isinstance(flow_id, str):
            return
        if flow_id in self.flows:
            self.duplicates.add(flow_id)
            return
        loaded = LoadedFlow(
            path=path,
            document=document,
            flow_id=flow_id,
            has_run="run" in document,
            calls=tuple(_walk_calls(document.get("steps", []))) + tuple(_walk_calls(document.get("finally", []))),
        )
        self.flows[flow_id] = loaded
        self.called_ids.update(loaded.calls)

    def _find_cycles(self) -> None:
        visiting: list[str] = []
        done: set[str] = set()

        def visit(flow_id: str) -> None:
            if flow_id in done or flow_id not in self.flows:
                return
            if flow_id in visiting:
                start = visiting.index(flow_id)
                self.cycle_members.update(visiting[start:])
                return
            visiting.append(flow_id)
            for target in self.flows[flow_id].calls:
                visit(target)
            visiting.pop()
            done.add(flow_id)

        for flow_id in sorted(self.flows):
            visit(flow_id)

    def get(self, flow_id: str) -> LoadedFlow | None:
        return self.flows.get(flow_id)


@dataclasses.dataclass
class Scope:
    bindings: set[str] = dataclasses.field(default_factory=set)
    inputs_declared: bool = False
    loop_vars: set[str] = dataclasses.field(default_factory=set)
    types: dict[str, Any] = dataclasses.field(default_factory=dict)

    def child(self) -> "Scope":
        return Scope(set(self.bindings), self.inputs_declared, set(self.loop_vars), dict(self.types))

    def allowed(self) -> set[str]:
        allowed = set(self.bindings) | set(self.loop_vars)
        if self.inputs_declared:
            allowed.add("inputs")
        return allowed


class Linter:
    def __init__(
        self,
        catalog: ActionCatalog | None = None,
        index: FlowIndex | None = None,
        check_format: bool = True,
        require_step_descriptions: bool = False,
        provider_capabilities: Mapping[str, Iterable[str]] | None = None,
        provider_targets: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> None:
        self.catalog = catalog
        self.index = index or FlowIndex()
        self.check_format = check_format
        self.require_step_descriptions = require_step_descriptions
        self.provider_capabilities = provider_capabilities
        self.provider_targets = provider_targets
        self.path = Path("<flow>")
        self._flow_contexts: dict[str, str] | None = None
        self._default_context: str | None = None
        self._named_contexts: bool = False
        self._findings: list[Diagnostic] = []

    def _diag(self, code: str, message: str, pointer: str = "") -> None:
        self._findings.append(Diagnostic(code=code, message=message, path=str(self.path), pointer=pointer))

    def lint_path(self, path: Path) -> list[Diagnostic]:
        self.path = path
        self._findings = []
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            raise InputError(f"cannot read {path}: {error}") from error
        return self.lint_text(path, text)

    def lint_text(self, path: Path, text: str) -> list[Diagnostic]:
        self.path = path
        self._findings = []
        source_format = source.flow_format(path)
        try:
            document = source.parse_flow_text(text, source_format)
        except source.FlowSourceError as error:
            self._findings.append(
                Diagnostic(
                    code="FLOW-001",
                    message=error.message,
                    path=str(path),
                    line=error.line,
                    column=error.column,
                )
            )
            return self._findings
        if self.check_format:
            formatted = format_text(text, source_format)
            if text != formatted:
                self._diag("FLOW-002", "file is not in canonical format; run `flowwright fmt`")
        for finding in schema.validate(document, "flow"):
            self._findings.append(
                Diagnostic(
                    code=finding.code,
                    message=finding.message,
                    path=str(path),
                    pointer=finding.pointer,
                )
            )
        if isinstance(document, dict):
            self._lint_flow(document)
            if self.require_step_descriptions:
                self._lint_step_descriptions(document.get("steps"), "/steps")
                self._lint_step_descriptions(document.get("finally"), "/finally")
        return self._findings

    def _lint_step_descriptions(self, steps: Any, pointer: str) -> None:
        if not isinstance(steps, list):
            return
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            step_pointer = f"{pointer}/{index}"
            description = step.get("description")
            if not isinstance(description, str) or not description.strip():
                self._diag(
                    "FLOW-035",
                    "step is missing description; state what it does, why it exists, and what it expects",
                    step_pointer,
                )
            for key in ("then", "else", "steps"):
                self._lint_step_descriptions(step.get(key), f"{step_pointer}/{key}")
            parallel = step.get("parallel")
            if isinstance(parallel, dict) and isinstance(parallel.get("branches"), list):
                for branch_index, branch in enumerate(parallel["branches"]):
                    self._lint_step_descriptions(
                        branch, f"{step_pointer}/parallel/branches/{branch_index}"
                    )

    def _lint_flow(self, flow: dict[str, Any]) -> None:
        flow_id = flow.get("id")
        if isinstance(flow_id, str):
            if flow_id in self.index.duplicates:
                self._diag("FLOW-022", f"duplicate Flow id {flow_id!r} under the lint roots")
            if flow_id in self.index.cycle_members:
                self._diag("FLOW-022", f"call_flow cycle includes {flow_id!r}")
            loaded = self.index.get(flow_id)
            if loaded is not None and loaded.has_run and flow_id in self.index.called_ids:
                self._diag("FLOW-011", f"Flow {flow_id!r} has run and is also called by call_flow")

        for key in ("inputs", "outputs"):
            if key in flow:
                reason = schema.validate_subschema(flow[key])
                if reason:
                    self._diag("FLOW-014", f"{key} is not a valid JSON Schema: {reason}", f"/{key}")

        scope = Scope(
            inputs_declared="inputs" in flow,
            types={"inputs": flow["inputs"]} if isinstance(flow.get("inputs"), dict) else {},
        )
        run = flow.get("run")
        self._flow_contexts = None
        self._default_context = None
        self._named_contexts = False
        if isinstance(run, dict):
            covers = run.get("covers", [])
            if "contexts" in run:
                try:
                    context_specs = parse_run_contexts(run)
                except ExecutionError as error:
                    self._diag("FLOW-039", str(error), "/run")
                else:
                    self._named_contexts = True
                    self._flow_contexts = {
                        context.name: context.provider
                        for context in context_specs.contexts
                    }
                    self._default_context = context_specs.default
                    raw_contexts = run.get("contexts")
                    raw_contexts = raw_contexts if isinstance(raw_contexts, Mapping) else {}
                    for context in context_specs.contexts:
                        raw_context = raw_contexts.get(context.name)
                        explicit_requirements = (
                            isinstance(raw_context, Mapping)
                            and "requirements" in raw_context
                        )
                        if self.provider_targets is not None:
                            target_schema = self.provider_targets.get(context.provider)
                            if isinstance(target_schema, Mapping):
                                reported: set[str] = set()
                                for message in schema.validate_instance(
                                    target_schema, dict(context.target)
                                ):
                                    if message in reported:
                                        continue
                                    reported.add(message)
                                    self._diag(
                                        "FLOW-038",
                                        f"run.contexts.{context.name}.target for provider "
                                        f"{context.provider!r}: {message}",
                                        f"/run/contexts/{context.name}/target",
                                    )
                        if self.provider_capabilities is not None:
                            declared = self.provider_capabilities.get(context.provider)
                            if declared is not None:
                                capabilities = set(declared)
                                for index, requirement in enumerate(context.requirements):
                                    if requirement in capabilities:
                                        continue
                                    pointer = (
                                        f"/run/contexts/{context.name}/requirements/{index}"
                                        if explicit_requirements
                                        else f"/run/requirements/{index}"
                                    )
                                    self._diag(
                                        "FLOW-037",
                                        f"requirement {requirement!r} is not declared in "
                                        f"provider {context.provider!r} capabilities",
                                        pointer,
                                    )
            if self.catalog is not None and isinstance(covers, list):
                for action in covers:
                    if isinstance(action, str) and not self.catalog.has(action):
                        self._diag("FLOW-024", f"covers references unknown Action {action!r}", "/run/covers")
            requirements = run.get("requirements", [])
            provider = run.get("provider")
            if isinstance(provider, str):
                self._flow_contexts = {"default": provider}
                self._default_context = "default"
            if (
                self.provider_capabilities is not None
                and isinstance(requirements, list)
                and isinstance(provider, str)
            ):
                declared = self.provider_capabilities.get(provider)
                if declared is not None:
                    capabilities = set(declared)
                    for index, requirement in enumerate(requirements):
                        if isinstance(requirement, str) and requirement not in capabilities:
                            self._diag(
                                "FLOW-037",
                                f"requirement {requirement!r} is not declared in provider "
                                f"{provider!r} capabilities",
                                f"/run/requirements/{index}",
                            )
            if self.provider_targets is not None and isinstance(provider, str):
                target_schema = self.provider_targets.get(provider)
                if isinstance(target_schema, Mapping):
                    target = run.get("target")
                    if target is None:
                        target = {}
                    if not isinstance(target, Mapping):
                        self._diag(
                            "FLOW-038",
                            f"run.target for provider {provider!r} must be an object",
                            "/run/target",
                        )
                    else:
                        reported: set[str] = set()
                        for message in schema.validate_instance(target_schema, dict(target)):
                            if message in reported:
                                continue
                            reported.add(message)
                            self._diag(
                                "FLOW-038",
                                f"run.target for provider {provider!r}: {message}",
                                "/run/target",
                            )

        steps = flow.get("steps", [])
        if isinstance(steps, list):
            self._lint_sequence(steps, scope, "/steps")
        cleanup = flow.get("finally")
        if cleanup is not None:
            if "run" not in flow:
                self._diag(
                    "FLOW-036",
                    "reusable Flow cannot declare finally; cleanup belongs to the runnable Flow or provider",
                    "/finally",
                )
            if isinstance(cleanup, list):
                self._lint_sequence(cleanup, scope, "/finally")

    def _lint_sequence(self, steps: list[Any], scope: Scope, pointer: str) -> None:
        for index, step in enumerate(steps):
            if isinstance(step, dict):
                self._lint_step(step, scope, f"{pointer}/{index}")

    def _lint_step(self, step: dict[str, Any], scope: Scope, pointer: str) -> None:
        kinds = [key for key in NODE_KEYS if key in step]
        if len(kinds) != 1:
            self._diag(
                "FLOW-012",
                f"step must have exactly one node kind ({', '.join(NODE_KEYS)}), found {kinds or 'none'}",
                pointer,
            )
            return
        kind = kinds[0]
        allowed = STEP_ALLOWED[kind]
        for key in step:
            if key not in allowed:
                self._diag("FLOW-013", f"{kind!r} step does not allow field {key!r}", f"{pointer}/{key}")
        if "retry" in step:
            self._lint_retry(step, scope, pointer)

        if kind == "call":
            self._lint_call(step, scope, pointer)
        elif kind == "select":
            self._lint_select(step, scope, pointer)
        elif kind == "if":
            self._lint_if(step, scope, pointer)
        elif kind == "foreach":
            self._lint_foreach(step, scope, pointer)
        elif kind == "parallel":
            self._lint_parallel(step, scope, pointer)
        elif kind == "call_flow":
            self._lint_call_flow(step, scope, pointer)
        elif kind == "wait":
            self._lint_wait(step, scope, pointer)

    def _lint_call(self, step: dict[str, Any], scope: Scope, pointer: str) -> None:
        action_name = step.get("call")
        action = None
        if isinstance(action_name, str):
            if self.catalog is not None and not self.catalog.has(action_name):
                self._diag("FLOW-020", f"unknown Action {action_name!r}", f"{pointer}/call")
            elif self.catalog is not None:
                action = self.catalog.get(action_name)
        self._lint_action_provider(action_name, action, step.get("context"), pointer)
        args = step.get("args")
        if isinstance(args, dict):
            self._check_value(args, scope, f"{pointer}/args")
            if action is not None:
                self._check_args_against_action(args, action, f"{pointer}/args", scope)
        bind = step.get("bind")
        if isinstance(bind, str):
            self._add_bind(bind, scope, f"{pointer}/bind")
            if action is not None and isinstance(action.get("result"), dict):
                scope.types[bind] = action["result"]
        self._lint_assert(step.get("assert"), scope, step, pointer)

    def _lint_select(self, step: dict[str, Any], scope: Scope, pointer: str) -> None:
        selection = step.get("select")
        if not isinstance(selection, dict):
            return
        source_type = None
        source = selection.get("from")
        if isinstance(source, str):
            self._check_whole_expression(source, scope, f"{pointer}/select/from", "select.from")
            source_type = self._expression_schema(source, scope)
            if source_type is not None and not _is_array_schema(source_type):
                self._diag("FLOW-034", "select.from must produce an array", f"{pointer}/select/from")
        expand = selection.get("expand")
        if isinstance(expand, str) and ("${" in expand or not BIND_PATTERN.match(expand)):
            self._diag("FLOW-025", "select.expand must be a plain field name", f"{pointer}/select/expand")
        items_schema = source_type.get("items") if isinstance(source_type, dict) and isinstance(source_type.get("items"), dict) else None
        where = selection.get("where")
        if isinstance(where, str):
            inner = scope.child()
            inner.loop_vars.add("item")
            if items_schema is not None:
                inner.types["item"] = items_schema
            self._check_whole_expression(where, inner, f"{pointer}/select/where", "select.where")
            self._check_expression_type(where, inner, f"{pointer}/select/where", "select.where", {"type": "boolean"})
        bind = step.get("bind")
        if isinstance(bind, str):
            self._add_bind(bind, scope, f"{pointer}/bind")
            scope.types[bind] = {"type": "array", "items": items_schema} if items_schema else {"type": "array"}
        self._lint_assert(step.get("assert"), scope, step, pointer)

    def _lint_if(self, step: dict[str, Any], scope: Scope, pointer: str) -> None:
        condition = step.get("if")
        if isinstance(condition, str):
            self._check_whole_expression(condition, scope, f"{pointer}/if", "if")
            self._check_expression_type(condition, scope, f"{pointer}/if", "if", {"type": "boolean"})
        then = step.get("then")
        if isinstance(then, list):
            self._lint_sequence(then, scope.child(), f"{pointer}/then")
        otherwise = step.get("else")
        if isinstance(otherwise, list):
            self._lint_sequence(otherwise, scope.child(), f"{pointer}/else")

    def _lint_foreach(self, step: dict[str, Any], scope: Scope, pointer: str) -> None:
        items = step.get("foreach")
        items_type = None
        if isinstance(items, str):
            self._check_whole_expression(items, scope, f"{pointer}/foreach", "foreach")
            items_type = self._expression_schema(items, scope)
            if items_type is not None and not _is_array_schema(items_type):
                self._diag("FLOW-034", "foreach must iterate an array", f"{pointer}/foreach")
        loop_name = step.get("as")
        inner = scope.child()
        if isinstance(loop_name, str):
            if not BIND_PATTERN.match(loop_name) or (loop_name in RESERVED_BINDS and loop_name != "item"):
                self._diag("FLOW-023", f"invalid loop variable {loop_name!r}", f"{pointer}/as")
            elif loop_name in inner.bindings:
                self._diag("FLOW-023", f"loop variable {loop_name!r} shadows a binding", f"{pointer}/as")
            else:
                inner.loop_vars.add(loop_name)
                if isinstance(items_type, dict) and isinstance(items_type.get("items"), dict):
                    inner.types[loop_name] = items_type["items"]
        body = step.get("steps")
        if isinstance(body, list):
            self._lint_sequence(body, inner, f"{pointer}/steps")

    def _lint_parallel(self, step: dict[str, Any], scope: Scope, pointer: str) -> None:
        parallel = step.get("parallel")
        if not isinstance(parallel, dict):
            return
        branches = parallel.get("branches")
        if isinstance(branches, list):
            for index, branch in enumerate(branches):
                if isinstance(branch, list):
                    self._lint_sequence(branch, scope.child(), f"{pointer}/parallel/branches/{index}")
            if self.catalog is not None:
                mutating = []
                for index, branch in enumerate(branches):
                    if isinstance(branch, list):
                        actions = self._mutating_actions(branch)
                        if actions:
                            mutating.append((index, sorted(actions)))
                if len(mutating) > 1:
                    detail = "; ".join(f"branch {index}: {', '.join(actions)}" for index, actions in mutating)
                    self._diag("FLOW-031", f"parallel branches mutate concurrently ({detail})", pointer)

    def _lint_call_flow(self, step: dict[str, Any], scope: Scope, pointer: str) -> None:
        target_id = step.get("call_flow")
        target = self.index.get(target_id) if isinstance(target_id, str) else None
        if target is None:
            self._diag("FLOW-022", f"call_flow target {target_id!r} not found", f"{pointer}/call_flow")
        elif target.has_run:
            self._diag("FLOW-011", f"call_flow target {target_id!r} has run; only reusable Flows can be called", f"{pointer}/call_flow")
        inputs = step.get("inputs")
        if isinstance(inputs, dict):
            self._check_value(inputs, scope, f"{pointer}/inputs")
            if target is not None:
                self._check_names(inputs, target.inputs_properties, f"{pointer}/inputs", "input")
                for name, value in inputs.items():
                    expected = target.inputs_schemas.get(name)
                    if isinstance(expected, dict):
                        self._check_value_type(value, expected, scope, f"{pointer}/inputs/{name}", f"Flow input {name!r}")
        outputs = step.get("outputs")
        if isinstance(outputs, dict):
            if target is not None:
                self._check_names(outputs, target.outputs_properties, f"{pointer}/outputs", "output")
            for name, local in outputs.items():
                if isinstance(local, str):
                    self._add_bind(local, scope, f"{pointer}/outputs/{name}")
                    if target is not None and isinstance(target.outputs_schemas.get(name), dict):
                        scope.types[local] = target.outputs_schemas[name]
        self._lint_assert(step.get("assert"), scope, step, pointer)

    def _lint_retry(self, step: dict[str, Any], scope: Scope, pointer: str) -> None:
        retry = step.get("retry")
        if not isinstance(retry, dict):
            return
        action_name = step.get("call")
        if isinstance(action_name, str) and self.catalog is not None:
            self._lint_repeat_safety(
                action_name,
                self.catalog.get(action_name),
                f"{pointer}/retry",
                "retry",
            )
        when = retry.get("when")
        if not isinstance(when, str):
            return
        inner = scope.child()
        inner.bindings.update({"error", "attempt"})
        inner.types["error"] = {
            "type": "object",
            "properties": {
                "category": {"type": "string"},
                "message": {"type": "string"},
            },
        }
        inner.types["attempt"] = {"type": "integer"}
        self._check_whole_expression(when, inner, f"{pointer}/retry/when", "retry.when")
        self._check_expression_type(
            when, inner, f"{pointer}/retry/when", "retry.when", {"type": "boolean"}
        )

    def _lint_action_provider(
        self,
        action_name: str,
        action: dict[str, Any] | None,
        context_value: Any,
        pointer: str,
    ) -> None:
        provider_metadata_known = (
            self._named_contexts
            and (self.provider_capabilities is not None or self.provider_targets is not None)
        )
        if isinstance(context_value, str) and self._flow_contexts is not None:
            if context_value not in self._flow_contexts:
                self._diag(
                    "FLOW-039",
                    f"unknown context {context_value!r}",
                    f"{pointer}/context",
                )
            elif action is not None and provider_metadata_known:
                provider_id = self._flow_contexts[context_value]
                providers = action.get("providers")
                if (
                    isinstance(providers, list)
                    and providers
                    and provider_id not in providers
                ):
                    self._diag(
                        "FLOW-039",
                        f"Action {action_name!r} is not available for context "
                        f"{context_value!r} (provider {provider_id!r})",
                        f"{pointer}/context",
                    )
        elif (
            action is not None
            and self._flow_contexts is not None
            and provider_metadata_known
            and self._default_context in self._flow_contexts
        ):
            provider_id = self._flow_contexts[self._default_context]
            providers = action.get("providers")
            if isinstance(providers, list) and providers and provider_id not in providers:
                self._diag(
                    "FLOW-039",
                    f"Action {action_name!r} is not available for context "
                    f"{self._default_context!r} (provider {provider_id!r})",
                    pointer,
                )

    def _lint_repeat_safety(
        self,
        action_name: str,
        action: dict[str, Any] | None,
        pointer: str,
        operation: str,
    ) -> None:
        if action is None:
            return
        effects = action.get("effects")
        if not isinstance(effects, list):
            return
        if (
            any(effect in ("mutate", "destructive") for effect in effects)
            and action.get("idempotent") is not True
        ):
            self._diag(
                "FLOW-040",
                f"{operation} repeats Action {action_name!r} which declares side effects; "
                "mark it idempotent or use a read-only Action",
                pointer,
            )

    def _lint_wait(self, step: dict[str, Any], scope: Scope, pointer: str) -> None:
        wait = step.get("wait")
        if not isinstance(wait, dict):
            return
        action_name = wait.get("call")
        action = None
        if isinstance(action_name, str):
            if self.catalog is not None and not self.catalog.has(action_name):
                self._diag("FLOW-020", f"unknown Action {action_name!r}", f"{pointer}/wait/call")
            elif self.catalog is not None:
                action = self.catalog.get(action_name)
        self._lint_action_provider(action_name, action, step.get("context"), pointer)
        args = wait.get("args")
        if isinstance(args, dict):
            self._check_value(args, scope, f"{pointer}/wait/args")
            if action is not None:
                self._check_args_against_action(
                    args, action, f"{pointer}/wait/args", scope
                )
        bind = wait.get("bind")
        if isinstance(bind, str):
            self._add_bind(bind, scope, f"{pointer}/wait/bind")
            if action is not None and isinstance(action.get("result"), dict):
                scope.types[bind] = action["result"]
        until = wait.get("until")
        if isinstance(until, str):
            self._check_whole_expression(
                until, scope, f"{pointer}/wait/until", "wait.until"
            )
            self._check_expression_type(
                until,
                scope,
                f"{pointer}/wait/until",
                "wait.until",
                {"type": "boolean"},
            )
        poll_ms = wait.get("poll_ms")
        max_backoff_ms = wait.get("max_backoff_ms")
        if (
            isinstance(poll_ms, int)
            and not isinstance(poll_ms, bool)
            and isinstance(max_backoff_ms, int)
            and not isinstance(max_backoff_ms, bool)
            and max_backoff_ms < poll_ms
        ):
            self._diag(
                "FLOW-010",
                "wait.max_backoff_ms must be greater than or equal to wait.poll_ms",
                f"{pointer}/wait/max_backoff_ms",
            )
        self._lint_repeat_safety(
            action_name if isinstance(action_name, str) else "",
            action,
            f"{pointer}/wait",
            "wait",
        )

    def _lint_assert(self, assertion: Any, scope: Scope, step: dict[str, Any], pointer: str) -> None:
        if not isinstance(assertion, dict):
            return
        value = assertion.get("value")
        value_type: dict[str, Any] | None = None
        if isinstance(value, str):
            self._check_whole_expression(value, scope, f"{pointer}/assert/value", "assert.value")
            if expr.expression_body(value) is not None:
                value_type = self._expression_schema(value, scope)
            else:
                value_type = {"type": "string"}
        for key, expected in assertion.items():
            if key in ("value", "message", "soft"):
                continue
            self._check_value(expected, scope, f"{pointer}/assert/{key}")
        if value_type is not None:
            if "regex" in assertion:
                self._check_assert_value_type("regex", value_type, {"type": "string"}, pointer)
            elif "in_range" in assertion:
                self._check_assert_value_type("in_range", value_type, {"type": "number"}, pointer)
            elif any(name in assertion for name in ("lt", "le", "gt", "ge")):
                predicate = next(name for name in ("lt", "le", "gt", "ge") if name in assertion)
                self._check_assert_value_type(
                    predicate, value_type, {"type": ["number", "string"]}, pointer
                )
            elif "contains" in assertion:
                self._check_assert_value_type(
                    "contains", value_type, {"type": ["string", "array", "object"]}, pointer
                )

    def _check_assert_value_type(
        self,
        predicate: str,
        actual: dict[str, Any],
        expected: dict[str, Any],
        pointer: str,
    ) -> None:
        if not _schemas_compatible(expected, actual):
            self._diag(
                "FLOW-034",
                f"assert.value for {predicate}: expected {_type_label(expected)}, "
                f"expression yields {_type_label(actual)}",
                f"{pointer}/assert/value",
            )

    def _add_bind(self, name: str, scope: Scope, pointer: str) -> None:
        if not BIND_PATTERN.match(name) or name in RESERVED_BINDS:
            self._diag("FLOW-023", f"invalid binding name {name!r}", pointer)
            return
        if name in scope.bindings:
            self._diag("FLOW-023", f"duplicate binding {name!r}", pointer)
            return
        scope.bindings.add(name)

    def _check_value(self, value: Any, scope: Scope, pointer: str) -> None:
        for child_pointer, text in expr.walk_strings(value, pointer):
            try:
                parts = expr.interpolations(text)
            except expr.ExpressionSyntaxError as error:
                self._diag("FLOW-027", str(error), child_pointer)
                continue
            for part in parts:
                self._check_expression_body(part.body, scope, child_pointer)

    def _check_whole_expression(self, text: str, scope: Scope, pointer: str, field: str) -> None:
        body = expr.expression_body(text)
        if body is None:
            self._diag("FLOW-026", f"{field} must be a single ${{...}} expression", pointer)
            return
        self._check_expression_body(body, scope, pointer)

    def _check_expression_body(self, body: str, scope: Scope, pointer: str) -> None:
        try:
            roots = expr.identifiers(body)
        except expr.ExpressionSyntaxError as error:
            self._diag("FLOW-027", str(error), pointer)
            return
        allowed = scope.allowed()
        for root in sorted(roots - allowed):
            self._diag("FLOW-021", f"unbound variable {root!r} in expression", pointer)

    def _expression_schema(self, text: str, scope: Scope) -> dict[str, Any] | None:
        body = expr.expression_body(text)
        if body is None:
            return None
        return flow_eval.infer_schema(body, scope.types)

    def _check_expression_type(
        self,
        text: str,
        scope: Scope,
        pointer: str,
        field: str,
        expected: dict[str, Any],
    ) -> None:
        actual = self._expression_schema(text, scope)
        if actual is None:
            return
        if not _schemas_compatible(expected, actual):
            self._diag(
                "FLOW-034",
                f"{field}: expected {_type_label(expected)}, expression yields {_type_label(actual)}",
                pointer,
            )

    def _check_value_type(
        self,
        value: Any,
        expected: dict[str, Any],
        scope: Scope,
        pointer: str,
        label: str,
    ) -> None:
        if _contains_expression(value):
            if isinstance(value, str):
                body = expr.expression_body(value)
                if body is not None:
                    actual = flow_eval.infer_schema(body, scope.types)
                    if actual is not None and not _schemas_compatible(expected, actual):
                        self._diag(
                            "FLOW-034",
                            f"{label}: expected {_type_label(expected)}, expression yields {_type_label(actual)}",
                            pointer,
                        )
                elif not _schemas_compatible(expected, {"type": "string"}):
                    self._diag(
                        "FLOW-034",
                        f"{label}: expected {_type_label(expected)}, interpolation yields string",
                        pointer,
                    )
            return
        findings = schema.validate_instance(expected, value)
        if findings:
            self._diag("FLOW-034", f"{label}: {findings[0]}", pointer)

    def _mutating_actions(self, steps: Any, visiting: set[str] | None = None) -> set[str]:
        if not isinstance(steps, list):
            return set()
        visiting = set(visiting or ())
        found: set[str] = set()
        for step in steps:
            if not isinstance(step, dict):
                continue
            name = step.get("call")
            if isinstance(name, str) and self.catalog is not None:
                spec = self.catalog.get(name)
                effects = spec.get("effects", []) if spec is not None else []
                if any(effect in ("mutate", "destructive") for effect in effects):
                    found.add(name)
            for key in ("then", "else", "steps"):
                found.update(self._mutating_actions(step.get(key), visiting))
            parallel = step.get("parallel")
            if isinstance(parallel, dict) and isinstance(parallel.get("branches"), list):
                for branch in parallel["branches"]:
                    found.update(self._mutating_actions(branch, visiting))
            target = step.get("call_flow")
            if isinstance(target, str) and target not in visiting:
                loaded = self.index.get(target)
                if loaded is not None:
                    found.update(self._mutating_actions(loaded.document.get("steps", []), visiting | {target}))
        return found

    def _check_args_against_action(
        self, args: dict[str, Any], action: dict[str, Any], pointer: str, scope: Scope
    ) -> None:
        args_schema = action.get("args")
        if not isinstance(args_schema, dict):
            return
        properties = args_schema.get("properties")
        required = args_schema.get("required", [])
        if isinstance(required, list):
            for name in required:
                if name not in args:
                    self._diag("FLOW-030", f"missing required Action arg {name!r}", pointer)
        if args_schema.get("additionalProperties") is False and isinstance(properties, dict):
            for name in args:
                if name not in properties:
                    self._diag("FLOW-030", f"unknown Action arg {name!r}", f"{pointer}/{name}")
        if isinstance(properties, dict):
            for name, value in args.items():
                expected = properties.get(name)
                if isinstance(expected, dict):
                    self._check_value_type(value, expected, scope, f"{pointer}/{name}", f"Action arg {name!r}")

    def _check_names(
        self,
        values: dict[str, Any],
        declared: set[str],
        pointer: str,
        kind: str,
    ) -> None:
        if not declared:
            return
        for name in values:
            if name not in declared:
                self._diag("FLOW-022", f"unknown Flow {kind} {name!r}", f"{pointer}/{name}")


def lint_files(
    paths: Iterable[Path],
    roots: Iterable[Path] = (),
    catalog: ActionCatalog | None = None,
    check_format: bool = True,
    require_step_descriptions: bool = False,
    texts: Mapping[Path, str] | None = None,
    provider_capabilities: Mapping[str, Iterable[str]] | None = None,
    provider_targets: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[Diagnostic]:
    files = [Path(path).resolve() for path in paths]
    root_list = [Path(root).resolve() for root in roots]
    if not root_list:
        root_list = sorted({path.parent for path in files})
    overrides = {Path(path).resolve(): text for path, text in (texts or {}).items()}
    index = FlowIndex.build(root_list, files, texts=overrides)
    linter = Linter(
        catalog=catalog,
        index=index,
        check_format=check_format,
        require_step_descriptions=require_step_descriptions,
        provider_capabilities=provider_capabilities,
        provider_targets=provider_targets,
    )
    findings: list[Diagnostic] = []
    for path in files:
        if path in overrides:
            findings.extend(linter.lint_text(path, overrides[path]))
        else:
            findings.extend(linter.lint_path(path))
    return findings
