"""Pure-function tests for `core.jira.adf`. No Django dependencies needed,
but we use TestCase for consistency with the rest of the suite."""
from django.test import TestCase

from core.jira.adf import (
    extract_ac_from_custom_field,
    extract_ac_from_description,
    extract_text_from_adf,
    text_to_adf,
)


class TestExtractTextFromAdf(TestCase):
    def test_none_returns_empty(self):
        self.assertEqual(extract_text_from_adf(None), "")

    def test_non_dict_returns_empty(self):
        self.assertEqual(extract_text_from_adf("oops"), "")
        self.assertEqual(extract_text_from_adf([]), "")

    def test_simple_paragraph(self):
        adf = {
            "type": "doc", "version": 1,
            "content": [
                {"type": "paragraph", "content": [
                    {"type": "text", "text": "hello world"},
                ]},
            ],
        }
        self.assertIn("hello world", extract_text_from_adf(adf))

    def test_heading_adds_hash_prefix(self):
        adf = {
            "type": "heading", "attrs": {"level": 2},
            "content": [{"type": "text", "text": "Title"}],
        }
        self.assertEqual(extract_text_from_adf(adf).strip(), "## Title")

    def test_mention_uses_attrs_text(self):
        adf = {"type": "mention", "attrs": {"text": "@alice"}}
        self.assertEqual(extract_text_from_adf(adf), "@alice")

    def test_block_elements_add_newlines(self):
        adf = {
            "type": "doc", "version": 1,
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "a"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "b"}]},
            ],
        }
        self.assertIn("a\n", extract_text_from_adf(adf))
        self.assertIn("b\n", extract_text_from_adf(adf))


class TestTextToAdf(TestCase):
    def test_multi_line_becomes_multiple_paragraphs(self):
        result = text_to_adf("line one\nline two")
        self.assertEqual(result["type"], "doc")
        self.assertEqual(len(result["content"]), 2)
        self.assertEqual(result["content"][0]["content"][0]["text"], "line one")

    def test_empty_line_produces_empty_paragraph(self):
        result = text_to_adf("a\n\nb")
        # Three paragraphs: 'a', empty, 'b'
        self.assertEqual(len(result["content"]), 3)
        self.assertEqual(result["content"][1]["content"], [])


class TestExtractAcFromCustomField(TestCase):
    def test_returns_empty_when_unset(self):
        self.assertEqual(extract_ac_from_custom_field({}, "customfield_1"), "")
        self.assertEqual(
            extract_ac_from_custom_field({"customfield_1": None}, "customfield_1"),
            "",
        )

    def test_unwraps_adf(self):
        fields = {
            "customfield_1": {
                "type": "doc", "version": 1,
                "content": [
                    {"type": "paragraph", "content": [
                        {"type": "text", "text": "1. Thing happens"},
                    ]},
                ],
            },
        }
        self.assertIn("Thing happens", extract_ac_from_custom_field(fields, "customfield_1"))

    def test_accepts_raw_string(self):
        fields = {"customfield_1": "raw string AC"}
        self.assertEqual(
            extract_ac_from_custom_field(fields, "customfield_1"),
            "raw string AC",
        )


class TestExtractAcFromDescription(TestCase):
    def test_heading_pattern_wins(self):
        fields = {"description": "# Acceptance Criteria\n- [ ] thing\n- [ ] other"}
        result = extract_ac_from_description(fields)
        self.assertIn("thing", result)

    def test_multi_line_gwt(self):
        fields = {
            "description": "Given a user\nWhen they click\nThen they see the thing",
        }
        result = extract_ac_from_description(fields)
        self.assertIn("Given a user", result)
        self.assertIn("Then they see the thing", result)

    def test_inline_gwt_single_line(self):
        # Three verbs on one line — extractor should still return useful text.
        fields = {"description": "Given a user When they click Then they see it"}
        result = extract_ac_from_description(fields)
        self.assertIn("Given a user", result)

    def test_single_verb_prose_returns_empty(self):
        fields = {"description": "We might use Given an empty board as an example."}
        self.assertEqual(extract_ac_from_description(fields), "")

    def test_missing_description(self):
        self.assertEqual(extract_ac_from_description({}), "")
        self.assertEqual(extract_ac_from_description({"description": None}), "")
