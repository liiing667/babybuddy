# -*- coding: utf-8 -*-
from django.test import SimpleTestCase

from core.tag_expressions import parse_tag_expression


class TagExpressionParserTestCase(SimpleTestCase):
    def assertParses(self, expression, expected_groups):
        parsed = parse_tag_expression(expression)
        self.assertTrue(parsed.is_valid, parsed.errors)
        self.assertEqual(parsed.groups, expected_groups)

    def assertInvalidAt(self, expression, positions):
        parsed = parse_tag_expression(expression)
        self.assertFalse(parsed.is_valid)
        self.assertEqual(
            [error["position"] for error in parsed.errors], positions
        )

    def test_single_bare_tag(self):
        self.assertParses("nap", [[(False, "nap")]])

    def test_tag_name_with_comma_keeps_one_identity(self):
        # The regression: a comma inside a quoted tag must not be split into
        # two non-existent tags.
        self.assertParses('"night, shift"', [[(False, "night, shift")]])

    def test_comma_in_bare_name_is_part_of_the_name(self):
        self.assertParses("a,b", [[(False, "a,b")]])
        self.assertEqual(parse_tag_expression("a,b").tag_names, ["a,b"])

    def test_or_groups(self):
        self.assertParses(
            'nap OR "night, shift"',
            [[(False, "nap")], [(False, "night, shift")]],
        )

    def test_implicit_and_explicit_and(self):
        self.assertParses(
            "nap feed", [[(False, "nap"), (False, "feed")]]
        )
        self.assertParses(
            "nap AND feed", [[(False, "nap"), (False, "feed")]]
        )

    def test_negation_forms(self):
        self.assertParses("-nap", [[(True, "nap")]])
        self.assertParses("NOT nap", [[(True, "nap")]])
        self.assertParses('NOT "a, b"', [[(True, "a, b")]])
        self.assertParses('nap -"no sleep"', [[(False, "nap"), (True, "no sleep")]])

    def test_combined_precedence(self):
        self.assertParses(
            "a AND b OR c",
            [[(False, "a"), (False, "b")], [(False, "c")]],
        )

    def test_quoted_logical_words_remain_names(self):
        self.assertParses('"OR"', [[(False, "OR")]])
        self.assertParses('"AND"', [[(False, "AND")]])

    def test_empty_and_none(self):
        self.assertEqual(parse_tag_expression(None).groups, [])
        self.assertEqual(parse_tag_expression("   ").groups, [])
        self.assertTrue(parse_tag_expression("").is_valid)

    def test_unterminated_quote_reports_position(self):
        self.assertInvalidAt('"abc', [0])

    def test_dangling_or_reports_position(self):
        self.assertInvalidAt("a OR", [4])
        self.assertInvalidAt("OR a", [3])
        self.assertInvalidAt("a OR OR b", [8])

    def test_dangling_not_reports_position(self):
        self.assertInvalidAt("NOT", [3])
        self.assertInvalidAt("-", [1])

    def test_empty_quoted_name_reports_position(self):
        self.assertInvalidAt('""', [1])

    def test_text_after_closing_quote_reports_position(self):
        self.assertInvalidAt('"x"y', [3])

    def test_error_positions_are_correctable_offsets(self):
        parsed = parse_tag_expression('nap OR "bad')
        self.assertFalse(parsed.is_valid)
        error = parsed.errors[0]
        # Position points at the opening quote of the bad term.
        self.assertEqual(error["position"], len("nap OR "))
        self.assertTrue(error["message"])

    def test_tag_names_collected_in_order(self):
        parsed = parse_tag_expression('a OR b -a OR "c,d"')
        self.assertEqual(parsed.tag_names, ["a", "b", "c,d"])

    def test_logical_words_inside_names_are_not_keywords(self):
        # Regression: \b-boundary matching must not split ordinary names that
        # happen to contain "or"/"and"/"not" as letters.
        for name in ("under_score", "order", "color", "word_OR_word", "aORb"):
            with self.subTest(name=name):
                self.assertParses(name, [[(False, name)]])
        for name in ("band", "ANDY", "notable", "NOTARY", "sandwich"):
            with self.subTest(name=name):
                self.assertParses(name, [[(False, name)]])

    def test_quoted_or_stays_a_single_name(self):
        self.assertParses('"nap OR feed"', [[(False, "nap OR feed")]])
