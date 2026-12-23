from __future__ import annotations

import importlib
import inspect
import unittest

import flowwright
from flowwright import api, cli, matrix

EXPECTED_API_VERSION = "3"
EXPECTED_PUBLIC_MODULES = {
    "flowwright",
    "flowwright.actions",
    "flowwright.api",
    "flowwright.artifacts",
    "flowwright.cli",
    "flowwright.coverage",
    "flowwright.errors",
    "flowwright.fake",
    "flowwright.fmt",
    "flowwright.hooks",
    "flowwright.hosting",
    "flowwright.image",
    "flowwright.lint",
    "flowwright.matrix",
    "flowwright.process_control",
    "flowwright.provider",
    "flowwright.redaction",
    "flowwright.runner",
    "flowwright.schema",
    "flowwright.sdk",
    "flowwright.source",
    "flowwright.suite",
    "flowwright.trace",
    "flowwright.web_driver",
    "flowwright.workspace",
}


class PublicApiContractTests(unittest.TestCase):
    def test_api_version_and_module_manifest_are_frozen(self):
        self.assertEqual(api.API_VERSION, EXPECTED_API_VERSION)
        self.assertEqual(flowwright.API_VERSION, api.API_VERSION)
        self.assertEqual(flowwright.PUBLIC_MODULES, api.PUBLIC_MODULES)
        self.assertEqual(flowwright.PUBLIC_SYMBOLS, api.PUBLIC_SYMBOLS)
        self.assertEqual(set(api.PUBLIC_MODULES), EXPECTED_PUBLIC_MODULES)
        self.assertEqual(len(api.PUBLIC_MODULES), len(set(api.PUBLIC_MODULES)))

    def test_every_declared_module_and_symbol_is_importable(self):
        self.assertLessEqual(set(api.PUBLIC_SYMBOLS), set(api.PUBLIC_MODULES))
        for module_name in api.PUBLIC_MODULES:
            module = importlib.import_module(module_name)
            for symbol in api.PUBLIC_SYMBOLS.get(module_name, ()):
                self.assertTrue(
                    hasattr(module, symbol),
                    f"{module_name} is missing declared public symbol {symbol}",
                )

    def test_execute_matrix_has_one_implementation_and_a_cli_alias(self):
        self.assertIs(cli.execute_matrix, matrix.execute_matrix)
        self.assertEqual(matrix.execute_matrix.__module__, "flowwright.matrix")
        parameters = inspect.signature(matrix.execute_matrix).parameters
        self.assertEqual(list(parameters), [
            "workspace_path", "matrix_path", "artifacts", "shard", "repeat",
            "flake_budget", "allow_danger", "suite_path", "flow_patterns",
            "suite_patterns", "tags", "on_cell",
        ])
        for name, parameter in parameters.items():
            expected = (
                inspect.Parameter.POSITIONAL_OR_KEYWORD
                if name in ("workspace_path", "matrix_path")
                else inspect.Parameter.KEYWORD_ONLY
            )
            self.assertEqual(parameter.kind, expected, name)

    def test_cli_keeps_suite_execution_and_main_entrypoints(self):
        self.assertIs(cli.main, importlib.import_module("flowwright.cli").main)
        self.assertTrue(callable(cli.execute_suite))
        self.assertTrue(callable(cli.main))


if __name__ == "__main__":
    unittest.main()
