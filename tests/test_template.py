from __future__ import annotations

import unittest

from blazon.template import (
    TemplateSyntaxError,
    UnresolvedPath,
    parse_template,
    render_template,
)


class TemplateTests(unittest.TestCase):
    def test_named_paths_indices_and_escaped_braces(self) -> None:
        template = parse_template(
            "{{{focus.label}}} {items[1].value} {focus.value.display}"
        )
        rendered = render_template(
            template,
            {
                "focus": {
                    "label": "Might",
                    "value": {"display": "value {not reparsed}"},
                },
                "items": [{"value": "zero"}, {"value": "one"}],
            },
        )
        self.assertEqual(
            rendered,
            "{Might} one value {not reparsed}",
        )

    def test_unresolved_path_aborts_instead_of_returning_partial_text(self) -> None:
        template = parse_template("{focus.label}: {focus.description}")
        with self.assertRaises(UnresolvedPath) as raised:
            render_template(template, {"focus": {"label": "Might"}})
        self.assertEqual(raised.exception.path, "focus.description")

    def test_error_reports_line_column_and_offending_token(self) -> None:
        with self.assertRaises(TemplateSyntaxError) as raised:
            parse_template("first line\n{focus..label}")
        message = str(raised.exception)
        self.assertIn("line 2", message)
        self.assertIn("column 8", message)
        self.assertIn("offending token '.'", message)

    def test_unclosed_hole_reports_end_of_template(self) -> None:
        with self.assertRaises(TemplateSyntaxError) as raised:
            parse_template("{focus.label")
        self.assertIn("end of template", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
