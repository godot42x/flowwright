from __future__ import annotations

import unittest

from flowwright import expr


class InterpolationTests(unittest.TestCase):
    def test_finds_each_interpolation(self):
        parts = expr.interpolations("before ${a} middle ${b.c} after")
        self.assertEqual([part.body for part in parts], ["a", "b.c"])

    def test_respects_quoted_braces(self):
        parts = expr.interpolations("${format('}', value)}")
        self.assertEqual(parts[0].body, "format('}', value)")

    def test_rejects_unterminated(self):
        with self.assertRaises(expr.ExpressionSyntaxError):
            expr.interpolations("${a")

    def test_expression_body_requires_one_whole_interpolation(self):
        self.assertIsNone(expr.expression_body("x ${a}"))
        self.assertIsNone(expr.expression_body("${a} ${b}"))
        self.assertEqual(expr.expression_body("  ${a}  "), "a")


class IdentifierTests(unittest.TestCase):
    def test_member_access_has_one_root(self):
        self.assertEqual(expr.identifiers("ui.entries[0].id"), {"ui"})

    def test_function_names_are_not_roots(self):
        self.assertEqual(expr.identifiers("size(items) > 0"), {"items"})

    def test_keywords_and_literals_are_skipped(self):
        self.assertEqual(expr.identifiers("true && item.visible"), {"item"})

    def test_unbalanced_parentheses_are_rejected(self):
        with self.assertRaises(expr.ExpressionSyntaxError):
            expr.identifiers("size(items")

    def test_walk_strings_reports_json_pointers(self):
        value = {"a": ["x", {"b": "${y}"}]}
        self.assertEqual(
            list(expr.walk_strings(value)),
            [("/a/0", "x"), ("/a/1/b", "${y}")],
        )


if __name__ == "__main__":
    unittest.main()
