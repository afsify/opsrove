"""Fictional narrative time acceptance cases for GitHub Actions."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from backend.app.modules.knowledge import service

FIELD = "linen pickup deadline"
QUESTION = f"What is the {FIELD}?"
QUOTE = "The linen pickup deadline is 17:00."


def passage(quote=QUOTE, *, section="Current", doc=1):
    return dict(quote=quote, section=section, doc=doc, first_line=2, last_line=2)


class NarrativeDeadline(unittest.TestCase):
    def test_selects_verbatim_source_and_suggests_the_existing_question_form(self):
        row = passage()
        self.assertIs(service.supported_passage(service.question_field(QUESTION), [row]), row)
        self.assertEqual((row["quote"], row["first_line"], row["last_line"]), (QUOTE, 2, 2))
        access = Mock(o="FictionalTenant")
        access.c.execute.side_effect = [
            SimpleNamespace(fetchone=lambda: {"body": "# Current\n" + QUOTE}),
            SimpleNamespace(fetchall=lambda: [row]),
        ]
        self.assertEqual(service.suggestions(access, 1), [QUESTION])
        self.assertEqual([call.args for call in access.require.call_args_list], [("qa", 2), ("docs", 1)])

    def test_conditional_qualified_invalid_and_draft_evidence_abstain(self):
        for row in (
            passage("The linen pickup deadline is 17:00 unless a supervisor approves."),
            passage("The linen pickup deadline is 17:00 or 18:00."),
            passage("The backup linen pickup deadline is 17:00."),
            passage("The linen pickup deadline is 25:00."),
            passage("The linen pickup deadline may be 17:00."),
            passage(section="Draft"),
        ):
            with self.subTest(row=row):
                self.assertIsNone(service.supported_passage(FIELD, [row]))

    def test_duplicate_or_conflicting_evidence_abstains(self):
        for other in (QUOTE, "Linen pickup deadline: 18:00"):
            self.assertIsNone(
                service.supported_passage(FIELD, [passage(), passage(other, doc=2)])
            )

    def test_structured_forms_still_match_independently(self):
        for quote in (
            "Linen pickup deadline: 17:00",
            "**Linen pickup deadline:** 17:00",
            "**Linen pickup deadline**: 17:00",
            "1. **Linen pickup deadline**: 17:00",
        ):
            row = passage(quote)
            self.assertIs(service.supported_passage(FIELD, [row]), row)

    def test_start_time_sentence_uses_existing_exact_question_form(self):
        field = "linen pickup start time"
        question = f"What is the {field}?"
        quote = "The linen pickup start time is 06:30."
        row = passage(quote)
        self.assertIs(service.supported_passage(service.question_field(question), [row]), row)
        self.assertEqual((row["quote"], row["first_line"], row["last_line"]), (quote, 2, 2))
        access = Mock(o="FictionalTenant")
        access.c.execute.side_effect = [
            SimpleNamespace(fetchone=lambda: {"body": "# Current\n" + quote}),
            SimpleNamespace(fetchall=lambda: [row]),
        ]
        self.assertEqual(service.suggestions(access, 1), [question])
        for other in (
            passage(quote, doc=2),
            passage("Linen pickup start time: 07:00", doc=2),
        ):
            self.assertIsNone(service.supported_passage(field, [row, other]))
        self.assertIsNone(service.supported_passage(
            field, [passage("The linen pickup start time is 06:30 if approved.")]
        ))
