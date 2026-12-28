from __future__ import annotations

import unittest
from pathlib import Path

from flowwright.api import API_VERSION, check_api_compatibility

DOCS = Path(__file__).parent.parent / "docs"


class ApiPolicyTests(unittest.TestCase):
    def test_policy_document_is_shipped(self):
        text = (DOCS / "api-version-policy.md").read_text(encoding="utf-8")
        self.assertIn("Additive changes keep the current API version", text)
        self.assertIn("API_VERSION", text)
        self.assertIn("configuration surface", text.lower())

    def test_compatibility_range_semantics(self):
        self.assertIsNone(check_api_compatibility(API_VERSION, API_VERSION))
        self.assertIsNone(check_api_compatibility(min_api_version=API_VERSION))
        self.assertIsNone(check_api_compatibility(api_version=API_VERSION))
        self.assertIsNotNone(check_api_compatibility(api_version=str(int(API_VERSION) + 1)))
        self.assertIsNone(check_api_compatibility(API_VERSION))
        self.assertIsNotNone(check_api_compatibility("4"))
        self.assertIsNotNone(check_api_compatibility("4", "4"))
        self.assertIsNone(check_api_compatibility("6", "5", current="5"))
        self.assertIsNone(check_api_compatibility("5", "4", current="4"))
        self.assertIsNotNone(check_api_compatibility("4", "5"))
        self.assertIsNotNone(check_api_compatibility("4", "4", current="5"))

    def test_invalid_versions_are_reported(self):
        for value in ("", "v5", "5.x", "5.0-beta"):
            self.assertIsNotNone(check_api_compatibility(value))


if __name__ == "__main__":
    unittest.main()
