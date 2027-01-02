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


    def test_explicit_due_clock_question_maps_exact_subject(self):
        cases = (
            ("By what time is the packing slip review due?", "packing slip review",
             "The packing slip review deadline is 14:20."),
            ("BY WHAT TIME IS THE LABEL-SHELF CHECK DUE?", "label-shelf check",
             "**Label-shelf check deadline:** 4:35 pm"),
        )
        for question, subject, quote in cases:
            with self.subTest(question=question):
                field = subject + " deadline"
                row = passage(quote)
                row["passage"] = 34
                self.assertEqual(service.question_field(question), field)
                self.assertIs(service.supported_passage(field, [row], clock_due=True), row)
                access = Mock(o="Fictional Cedar")
                access.c.execute.side_effect = [[row], SimpleNamespace(fetchone=lambda: {"id": 31})]
                self.assertEqual(service.knowledge(access, "ask", SimpleNamespace(question=question)),
                                 {"answer": quote + " [31]", "citation": 31})
                self.assertEqual([c.args for c in access.require.call_args_list], [("qa", 2), ("docs", 1)])
                self.assertEqual(access.c.execute.call_args_list[0].args[1], (access.o,))

    def test_due_clock_question_does_not_guess_subject_date_or_relative_time(self):
        for question in (
            "When is the packing slip review due?",
            "On what date is the packing slip review due?",
            "By what time should the packing slips be reviewed?",
            "By what time is the packing slip review or shelf count due?",
            "By what time is the packing slip review due if approved?",
            "By what time is the emergency access due?",
            "By what time is the packing slip review due",
            "By what time is the " + "a" * 52 + " due?",
        ):
            with self.subTest(question=question):
                access = Mock(o="Fictional Cedar")
                result = service.knowledge(access, "ask", SimpleNamespace(question=question))
                self.assertEqual(result, {"answer": None, "reason": "No single explicit fact supports this question."})
                access.c.execute.assert_not_called()

    def test_due_clock_question_abstains_wrong_value_qualifier_and_conflict(self):
        field = service.question_field("By what time is the packing slip review due?")
        quote = "The packing slip review deadline is 14:20."
        for rows in (
            [passage(quote.replace("is", "is not"))],
            [passage(quote[:-1] + " if assigned.")],
            [passage(quote.replace("14:20", "25:20"))],
            [passage(quote, section="Exceptions")],
            [passage(field + ": 4 hours")],
            [passage(field + ": 2030-07-01")],
            [passage(field + ": 13:00", section="Draft")],
            [passage(quote), passage(quote.replace("14:20", "15:20"), doc=2)],
        ):
            with self.subTest(rows=rows):
                self.assertIsNone(service.supported_passage(field, rows, clock_due=True))
                access = Mock(o="Fictional Cedar")
                access.c.execute.return_value = rows
                result = service.knowledge(access, "ask", SimpleNamespace(question="By what time is the packing slip review due?"))
                self.assertIsNone(result["answer"])
                self.assertEqual(access.c.execute.call_count, 1)

    def test_generic_canonical_relative_deadline_keeps_existing_contract(self):
        field = "packing slip review deadline"
        row = passage(field + ": 4 hours")
        self.assertIs(service.supported_passage(field, [row]), row)
        self.assertIsNone(service.supported_passage(field, [row], clock_due=True))
