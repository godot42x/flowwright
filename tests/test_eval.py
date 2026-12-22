from __future__ import annotations

import unittest

from flowwright.errors import EvaluationError
from flowwright.eval import evaluate_expression, evaluate_value, infer_schema


class ExpressionTests(unittest.TestCase):
    def evaluate(self, text, **environment):
        return evaluate_expression(text, environment)

    def test_literals_and_arithmetic(self):
        self.assertEqual(self.evaluate("1 + 2 * 3"), 7)
        self.assertEqual(self.evaluate("(1 + 2) * 3"), 9)
        self.assertEqual(self.evaluate("-4 + 1"), -3)
        self.assertEqual(self.evaluate("7 % 4"), 3)

    def test_comparison_and_boolean(self):
        self.assertTrue(self.evaluate("1 < 2 && 2 <= 2"))
        self.assertFalse(self.evaluate("1 > 2 || false"))
        self.assertTrue(self.evaluate("not false"))

    def test_short_circuit_does_not_touch_missing_value(self):
        self.assertFalse(self.evaluate("false && missing"))
        self.assertTrue(self.evaluate("true || missing"))

    def test_member_and_index(self):
        environment = {"ui": {"entries": [{"id": "a"}, {"id": "b"}]}}
        self.assertEqual(evaluate_expression("ui.entries[1].id", environment), "b")
        self.assertEqual(evaluate_expression("size(ui.entries)", environment), 2)

    def test_membership(self):
        self.assertTrue(evaluate_expression("'a' in items", {"items": ["a", "b"]}))
        self.assertTrue(self.evaluate("'user' in inputs", inputs={"user": "x"}))
        self.assertFalse(self.evaluate("'z' in 'abc'"))

    def test_string_functions(self):
        self.assertTrue(self.evaluate("contains('button', 'utt')"))
        self.assertTrue(self.evaluate("'button'.startsWith('but')"))
        self.assertTrue(self.evaluate("'button'.endsWith('ton')"))
        self.assertEqual(self.evaluate("'AbC'.lower()"), "abc")
        self.assertTrue(self.evaluate("matches('abc123', '[0-9]+')"))

    def test_unknown_variable(self):
        with self.assertRaises(EvaluationError):
            self.evaluate("missing")

    def test_syntax_error(self):
        with self.assertRaises(EvaluationError):
            self.evaluate("size(items")

    def test_unknown_function(self):
        with self.assertRaises(EvaluationError):
            self.evaluate("mystery(1)")


class ValueTests(unittest.TestCase):
    def test_whole_interpolation_keeps_type(self):
        environment = {"items": [1, 2, 3]}
        self.assertEqual(evaluate_value("${items}", environment), [1, 2, 3])

    def test_mixed_interpolation_renders_text(self):
        environment = {"name": "hud", "count": 2}
        self.assertEqual(evaluate_value("entry-${name}-${count}", environment), "entry-hud-2")
        self.assertEqual(evaluate_value("${name}", environment), "hud")

    def test_plain_string_and_nested_values(self):
        environment = {"x": 4}
        self.assertEqual(evaluate_value("plain", environment), "plain")
        self.assertEqual(evaluate_value({"a": ["${x}"]}, environment), {"a": [4]})

    def test_null_renders_as_null(self):
        self.assertEqual(evaluate_value("v=${value}", {"value": None}), "v=null")


class InferenceTests(unittest.TestCase):
    def test_member_access_uses_the_input_schema(self):
        types = {
            "inputs": {
                "type": "object",
                "properties": {"user": {"type": "string"}, "count": {"type": "integer"}},
            }
        }
        self.assertEqual(infer_schema("inputs.user", types), {"type": "string"})
        self.assertEqual(infer_schema("inputs.count", types), {"type": "integer"})

    def test_operators_and_functions(self):
        types = {"name": {"type": "string"}, "items": {"type": "array"}}
        self.assertEqual(infer_schema("size(items)", types), {"type": "integer"})
        self.assertEqual(infer_schema("name == 'x'", types), {"type": "boolean"})
        self.assertEqual(infer_schema("name + 'x'", types), {"type": "string"})

    def test_unknown_value_stays_unknown(self):
        self.assertIsNone(infer_schema("missing", {}))


if __name__ == "__main__":
    unittest.main()
