from __future__ import annotations

import re
import tomllib
import unittest
from importlib import resources
from pathlib import Path

import flowwright
from flowwright import schema


PACKAGE_ROOT = Path(__file__).resolve().parents[1]


class PackagingTests(unittest.TestCase):
    def test_pyproject_matches_runtime_version_and_console_entrypoint(self):
        document = tomllib.loads((PACKAGE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        project = document["project"]
        self.assertEqual(project["name"], "flowwright")
        self.assertNotIn("dynamic", project)
        self.assertEqual(project["version"], flowwright.__version__)
        self.assertEqual(project["scripts"], {"flowwright": "flowwright.cli:main"})
        self.assertEqual(document["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"], ["flowwright"])
        self.assertRegex(flowwright.__version__, r"^\d+\.\d+\.\d+$")
        self.assertIn(">=3.12", project["requires-python"])
        self.assertIn("pyyaml", project["dependencies"][0].lower())
        self.assertNotIn("playwright", project.get("optional-dependencies", {}))

    def test_ci_workflow_installs_runtime_dependencies_and_local_extension_extra(self):
        workflow = (PACKAGE_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("python -m pip install -e .", workflow)
        self.assertIn('python -m pip install . "./extensions[playwright]"', workflow)
        self.assertNotIn('python -m pip install . "extensions[playwright]"', workflow)

    def test_package_data_resources_are_loadable_from_the_package(self):
        root = resources.files("flowwright")
        for name in schema.SCHEMA_NAMES:
            self.assertTrue(root.joinpath("schemas", f"{name}.schema.json").is_file(), name)
            self.assertIsInstance(schema.load_schema(name), dict)
        for asset in ("editor.html", "editor.js", "editor.css"):
            self.assertTrue(root.joinpath("console_assets", asset).is_file(), asset)
        self.assertTrue(root.joinpath("contrib", "process.provider.json").is_file())
        self.assertFalse(root.joinpath("contrib", "browser.provider.json").exists())
        self.assertFalse(root.joinpath("contrib", "cua.provider.json").exists())
        self.assertTrue(re.search(r"main", (PACKAGE_ROOT / "flowwright" / "__main__.py").read_text()))

    def test_agent_docs_links_resolve_and_have_no_host_absolute_paths(self):
        import re

        for relative in (
            "AGENTS.md",
            "docs/agent-quickstart.md",
            "docs/invariants.md",
            "docs/i18n-coverage.md",
            "docs/release-notes-0.2.0.md",
            "docs/release-notes-0.3.0.md",
            "docs/release-notes-0.4.0.md",
            "docs/release-notes-0.4.1.md",
            "docs/release-notes-0.4.2.md",
            "docs/api-version-policy.md",
            "docs/ghosttown-handoff.md",
            "README.md",
            "README.zh-CN.md",
            "docs/reference/workspace.md",
            "docs/reference/workspace.zh-CN.md",
            "docs/reference/extensions.md",
            "docs/reference/extensions.zh-CN.md",
            "docs/reference/flows-runtime.md",
            "docs/reference/flows-runtime.zh-CN.md",
            "docs/reference/hosting.md",
            "docs/reference/hosting.zh-CN.md",
            "docs/reference/suites-reports.md",
            "docs/reference/suites-reports.zh-CN.md",
            "docs/reference/console.md",
            "docs/reference/console.zh-CN.md",
            "docs/reference/api-packaging.md",
            "docs/reference/api-packaging.zh-CN.md",
        ):
            path = PACKAGE_ROOT / relative
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"/Users/[^\s/]+")
            self.assertNotRegex(text, r"[A-Z]:/Users/")
            for match in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", text):
                target = match.group(1).split("#", 1)[0]
                if not target or "://" in target or target.startswith("mailto:"):
                    continue
                self.assertTrue(
                    (path.parent / target).exists(),
                    f"{relative}: broken link {match.group(1)}",
                )


if __name__ == "__main__":
    unittest.main()
