from __future__ import annotations

import json
import tempfile
import tomllib
import types
import unittest
from pathlib import Path
from unittest import mock

import flowwright_extensions
from flowwright import schema, workspace as workspace_module
from flowwright.errors import ConfigurationError
from flowwright.workspace import (
    DEFAULT_EXTENSION_ROOT,
    load_action_registry,
    load_action_sources,
    load_workspace,
    load_provider,
)

EXTENSIONS_ROOT = Path(flowwright_extensions.__file__).resolve().parent.parent


def write_json(path: Path, document) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")


def workspace_file(root: Path, **extra) -> Path:
    (root / "flows").mkdir(parents=True, exist_ok=True)
    document = {
        "schema": "flowwright.workspace/v1",
        "roots": ["flows"],
    }
    document.update(extra)
    path = root / "workspace.json"
    write_json(path, document)
    return path


class ExtensionWorkspaceTests(unittest.TestCase):
    def test_default_extension_root_collects_both_bridges(self):
        self.assertEqual(DEFAULT_EXTENSION_ROOT.resolve(), EXTENSIONS_ROOT.resolve())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = workspace_file(root, extensions={})
            workspace = load_workspace(path)
            sources = load_action_sources(path)
        self.assertEqual(
            {path.name for path in workspace.extension_files},
            {"browser.extension.json", "cua.extension.json"},
        )
        self.assertEqual(
            set(workspace.provider_descriptors), {"browser", "cua"}
        )
        self.assertIn("browser.goto", workspace.catalog.actions)
        self.assertIn("cua.click", workspace.catalog.actions)
        self.assertNotIn("process.wait", workspace.catalog.actions)
        providers = {entry["id"]: entry for entry in workspace.providers}
        self.assertEqual(
            providers["browser"]["module"],
            "flowwright_extensions.browser.browser_provider",
        )
        self.assertEqual(
            providers["cua"]["module"],
            "flowwright_extensions.cua.cua_provider",
        )
        self.assertEqual(
            load_provider(providers["browser"], workspace.root).capabilities,
            frozenset({"browser", "playwright"}),
        )
        self.assertEqual(
            load_provider(providers["cua"], workspace.root).capabilities,
            frozenset({"cua", "desktop", "accessibility"}),
        )
        self.assertEqual(
            {source["module"] for source in sources},
            {
                "flowwright_extensions.browser.browser_actions",
                "flowwright_extensions.cua.cua_actions",
            },
        )
        registry = load_action_registry(workspace.action_sources, workspace.root)
        names = set(registry.names())
        self.assertIn("browser.goto", names)
        self.assertIn("cua.click", names)

    def test_installed_core_falls_back_to_extension_package_directory(self):
        package_dir = EXTENSIONS_ROOT / "flowwright_extensions"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            installed_package = root / "site-packages" / "flowwright"
            installed_package.mkdir(parents=True)
            installed_workspace = installed_package / "workspace.py"
            installed_workspace.write_text("", encoding="utf-8")
            spec = types.SimpleNamespace(origin=str(package_dir / "__init__.py"))
            with mock.patch.object(
                workspace_module, "__file__", str(installed_workspace)
            ), mock.patch.object(
                workspace_module.importlib.util, "find_spec", return_value=spec
            ):
                resolved = workspace_module._default_extension_root()
            self.assertEqual(resolved, package_dir.resolve())
            with mock.patch.object(
                workspace_module, "DEFAULT_EXTENSION_ROOT", resolved
            ):
                workspace = load_workspace(workspace_file(root, extensions={}))
        self.assertEqual(
            {path.name for path in workspace.extension_files},
            {"browser.extension.json", "cua.extension.json"},
        )
        self.assertEqual(set(workspace.provider_descriptors), {"browser", "cua"})
        self.assertIn("browser.goto", workspace.catalog.actions)
        self.assertIn("cua.click", workspace.catalog.actions)

    def test_workspace_extension_paths_include_and_exclude_rules(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            included = load_workspace(
                workspace_file(
                    root,
                    extensions={
                        "paths": [str(DEFAULT_EXTENSION_ROOT)],
                        "include": [
                            "flowwright_extensions/browser/*.extension.json"
                        ],
                    },
                )
            )
            self.assertEqual(
                {path.name for path in included.extension_files},
                {"browser.extension.json"},
            )
            self.assertEqual(set(included.provider_descriptors), {"browser"})
            self.assertIn("browser.goto", included.catalog.actions)
            self.assertNotIn("cua.click", included.catalog.actions)

            excluded = load_workspace(
                workspace_file(
                    root,
                    extensions={
                        "paths": [str(DEFAULT_EXTENSION_ROOT)],
                        "include": [
                            "flowwright_extensions/**/*.extension.json"
                        ],
                        "exclude": ["flowwright_extensions/cua/*"],
                    },
                )
            )
            self.assertEqual(
                {path.name for path in excluded.extension_files},
                {"browser.extension.json"},
            )

            browser_manifest = (
                DEFAULT_EXTENSION_ROOT
                / "flowwright_extensions"
                / "browser"
                / "browser.extension.json"
            )
            single = load_workspace(
                workspace_file(
                    root,
                    extensions={"paths": [str(browser_manifest)]},
                )
            )
            self.assertEqual(
                {path.name for path in single.extension_files},
                {"browser.extension.json"},
            )

            disabled = load_workspace(
                workspace_file(root, extensions={"paths": []})
            )
            self.assertEqual(disabled.extension_files, ())
            self.assertEqual(dict(disabled.provider_descriptors), {})
            self.assertNotIn("cua.click", disabled.catalog.actions)

    def test_extension_collection_errors_validate_paths_manifests_and_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(ConfigurationError) as missing:
                load_workspace(
                    workspace_file(
                        root,
                        extensions={"paths": [str(root / "missing")]},
                    )
                )
            self.assertIn("does not exist", str(missing.exception))

            empty = root / "empty"
            empty.mkdir()
            with self.assertRaises(ConfigurationError) as no_match:
                load_workspace(
                    workspace_file(root, extensions={"paths": [str(empty)]})
                )
            self.assertIn("matched no extension descriptors", str(no_match.exception))

            bad = root / "bad"
            write_json(
                bad / "bad.extension.json",
                {
                    "schema": "flowwright.extension/v1",
                    "id": "bad",
                    "unknown": True,
                },
            )
            with self.assertRaises(ConfigurationError) as invalid:
                load_workspace(
                    workspace_file(root, extensions={"paths": [str(bad)]})
                )
            self.assertIn("unknown", str(invalid.exception))

            duplicate = root / "duplicate"
            for name in ("a", "b"):
                write_json(
                    duplicate / f"{name}.extension.json",
                    {
                        "schema": "flowwright.extension/v1",
                        "id": "same-id",
                    },
                )
            with self.assertRaises(ConfigurationError) as duplicate_error:
                load_workspace(
                    workspace_file(
                        root,
                        extensions={"paths": [str(duplicate)]},
                    )
                )
            self.assertIn("duplicate extension id", str(duplicate_error.exception))

            duplicate_provider = load_workspace(
                workspace_file(root, extensions={})
            )
            self.assertIn("browser", duplicate_provider.provider_descriptors)
            with self.assertRaises(ConfigurationError) as provider_error:
                load_workspace(
                    workspace_file(
                        root,
                        providers=[{"id": "browser"}],
                        extensions={},
                    )
                )
            self.assertIn("duplicate provider id", str(provider_error.exception))

    def test_extension_manifest_api_version_declarations_are_checked(self):
        from flowwright.api import API_VERSION

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            good = root / "good"
            write_json(good / "good.extension.json", {
                "schema": "flowwright.extension/v1",
                "id": "good",
                "api_version": API_VERSION,
                "min_api_version": "1",
            })
            loaded = load_workspace(workspace_file(root / "good-ws", extensions={
                "paths": [str(good)],
            }))
            self.assertEqual(len(loaded.extension_files), 1)
            legacy = root / "legacy"
            write_json(legacy / "legacy.extension.json", {
                "schema": "flowwright.extension/v1",
                "id": "legacy",
            })
            self.assertEqual(
                len(load_workspace(workspace_file(root / "legacy-ws", extensions={
                    "paths": [str(legacy)],
                })).extension_files),
                1,
            )
            future = root / "future"
            write_json(future / "future.extension.json", {
                "schema": "flowwright.extension/v1",
                "id": "future",
                "api_version": str(int(API_VERSION) + 1),
            })
            with self.assertRaises(ConfigurationError) as rejected:
                load_workspace(workspace_file(root / "future-ws", extensions={
                    "paths": [str(future)],
                }))
            self.assertIn("extension 'future'", str(rejected.exception))
            self.assertIn("requires Flowwright API", str(rejected.exception))
            minimum = root / "minimum"
            write_json(minimum / "minimum.extension.json", {
                "schema": "flowwright.extension/v1",
                "id": "minimum",
                "min_api_version": "99",
            })
            with self.assertRaises(ConfigurationError) as too_new:
                load_workspace(workspace_file(root / "minimum-ws", extensions={
                    "paths": [str(minimum)],
                }))
            self.assertIn("requires Flowwright API >= 99", str(too_new.exception))

    def test_extension_manifests_and_schemas_stay_current(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = load_workspace(workspace_file(Path(temporary), extensions={}))
        extension_docs = []
        for path in workspace.extension_files:
            document = json.loads(path.read_text(encoding="utf-8"))
            extension_docs.append(document)
            self.assertEqual(schema.validate(document, "extension"), [])
            self.assertEqual(document["schema"], "flowwright.extension/v1")
        self.assertEqual({doc["id"] for doc in extension_docs}, {"browser", "cua"})
        for source in workspace.action_sources:
            module = source["module"]
            registry = load_action_registry([source], workspace.root)
            snapshot = json.loads(
                Path(source["manifest"]).read_text(encoding="utf-8")
            )
            self.assertEqual(
                registry.snapshot(),
                snapshot,
                f"{module} snapshot is stale; run its registry.snapshot()",
            )
            self.assertEqual(schema.validate(snapshot, "actions"), [])
        self.assertEqual(schema.validate(
            {"schema": "flowwright.extension/v1", "id": "minimal"},
            "extension",
        ), [])
        self.assertTrue(schema.validate(
            {"schema": "flowwright.extension/v1", "id": "x", "unknown": 1},
            "extension",
        ))

    def test_extension_package_metadata(self):
        document = tomllib.loads(
            (EXTENSIONS_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        )
        project = document["project"]
        self.assertEqual(project["name"], "flowwright-extensions")
        self.assertEqual(project["version"], flowwright_extensions.__version__)
        self.assertEqual(
            document["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"],
            ["flowwright_extensions"],
        )
        self.assertIn("playwright", project["optional-dependencies"])
        self.assertIn(
            "flowwright",
            " ".join(project["dependencies"]).lower(),
        )
        for relative in (
            "flowwright_extensions/browser/browser.extension.json",
            "flowwright_extensions/browser/browser.provider.json",
            "flowwright_extensions/browser/browser.actions.json",
            "flowwright_extensions/cua/cua.extension.json",
            "flowwright_extensions/cua/cua.provider.json",
            "flowwright_extensions/cua/cua.actions.json",
        ):
            self.assertTrue((EXTENSIONS_ROOT / relative).is_file(), relative)


if __name__ == "__main__":
    unittest.main()
