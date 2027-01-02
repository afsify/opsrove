"""Fictional narrative-duration acceptance cases for GitHub Actions."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from backend.app.modules.knowledge import service


FIELD = "equipment inspection interval"
QUESTION = f"What is the {FIELD}?"
QUOTE = "The equipment inspection interval is 7 days."


def passage(quote=QUOTE, *, section="Current", doc=1, line=2):
    return dict(quote=quote, section=section, doc=doc, first_line=line, last_line=line, passage=14)


def suggestion_access(rows, body="# Current\n" + QUOTE):
    access = Mock(o="Synthetic Workshop")
    access.c.execute.side_effect = [
        SimpleNamespace(fetchone=lambda: {"body": body}),
        SimpleNamespace(fetchall=lambda: rows),
    ]
    return access


class NarrativeDuration(unittest.TestCase):
    def test_returns_original_evidence_for_literal_duration_labels(self):
        for field, value in ((FIELD, "7 days"), ("records retention period", "30 days"),
                             (FIELD, "2 hours"), (FIELD, "1 minute")):
            with self.subTest(field=field, value=value):
                quote = f"The {field} is {value}."
                row = passage(quote)
                question = service.question_field(f"What is the {field}?")
                self.assertIs(service.supported_passage(question, [row]), row)
                self.assertEqual((row["quote"], row["first_line"], row["last_line"]), (quote, 2, 2))

    def test_ask_uses_literal_quote_and_org_qualified_citation(self):
        access = Mock(o="Synthetic Workshop")
        access.c.execute.side_effect = [[passage()], SimpleNamespace(fetchone=lambda: {"id": 25})]
        response = service.knowledge(access, "ask", SimpleNamespace(question=QUESTION))
        self.assertEqual(response, {"answer": QUOTE + " [25]", "citation": 25})
        lookup, citation = access.c.execute.call_args_list
        self.assertIn("where p.org=%s", lookup.args[0])
        self.assertEqual(lookup.args[1], (access.o,))
        self.assertEqual(citation.args[1], (access.o, 14))
        self.assertEqual([call.args for call in access.require.call_args_list], [("qa", 2), ("docs", 1)])

    def test_document_suggestions_use_the_shared_resolver_and_exact_source(self):
        access = suggestion_access([passage()])
        self.assertEqual(service.suggestions(access, 1), [QUESTION])
        self.assertEqual([call.args for call in access.require.call_args_list], [("qa", 2), ("docs", 1)])
        document, corpus = access.c.execute.call_args_list
        self.assertEqual(document.args[1], (access.o, 1))
        self.assertEqual(corpus.args[1], (access.o, service.SUGGESTION_PASSAGE_LIMIT + 1))
        for rows, body in (([passage(line=1)], "# Current\n" + QUOTE), ([passage(doc=2)], QUOTE)):
            self.assertEqual(service.suggestions(suggestion_access(rows, body), 1), [])

    def test_rejects_nonliteral_labels_and_unsupported_question_variants(self):
        for quote in (
            "The backup equipment inspection interval is 7 days.",
            "The equipment inspection interval for night shifts is 7 days.",
            "The equipment inspection interval is not 7 days.",
            "The equipment inspection interval is 7 days unless otherwise directed.",
            "The equipment inspection interval is 7 days if approved: ask the supervisor.",
            "The equipment inspection interval is 7 days or 2 hours.",
            "The equipment inspection interval was 7 days.",
            "The equipment inspection interval is 7 days. Exceptions apply.",
        ):
            with self.subTest(quote=quote):
                self.assertIsNone(service.supported_passage(FIELD, [passage(quote)]))
        for prefix in ("temporary", "old", "draft", "exception", "no"):
            field = f"{prefix} {FIELD}"
            row = passage(f"The {field} is 7 days.")
            self.assertIsNone(service.supported_passage(field, [row]))
        for text in ("How long is the equipment inspection interval?", "What is the equipment inspection interval if approved?"):
            question = service.question_field(text)
            self.assertTrue(question is None or service.supported_passage(question, [passage()]) is None)

    def test_rejects_invalid_narrative_durations_and_obsolete_sections(self):
        for value in ("0 days", "01 day", "-2 days", "1.5 hours", "７ days", "2 weeks",
                      "1 days", "2 hour", "about 7 days", "7 days and 1 hour"):
            with self.subTest(value=value):
                self.assertIsNone(service.supported_passage(FIELD, [passage(f"The {FIELD} is {value}.")]))
        for section in ("Draft", "Old", "Obsolete", "Exceptions", "Superseded"):
            row = passage(section=section)
            self.assertIsNone(service.supported_passage(FIELD, [row]))
            self.assertEqual(service.suggestions(suggestion_access([row]), 1), [])

    def test_duplicate_and_conflicting_rows_block_answer_and_suggestion(self):
        for other in (QUOTE, f"The {FIELD} is 8 days.", "Equipment inspection interval: 8 days",
                      f"The {FIELD} is 8 days if approved."):
            with self.subTest(other=other):
                rows = [passage(), passage(other, doc=2)]
                self.assertIsNone(service.supported_passage(FIELD, rows))
                self.assertEqual(service.suggestions(suggestion_access(rows), 1), [])

    def test_existing_structured_duration_and_clock_evidence_still_match(self):
        for field, quote in ((FIELD, "Equipment inspection interval: 7 days"),
                             (FIELD, "1. **Equipment inspection interval**: 7 days"),
                             ("linen pickup deadline", "The linen pickup deadline is 17:00.")):
            row = passage(quote)
            self.assertIs(service.supported_passage(field, [row]), row)


    def test_natural_inspection_frequency_uses_exact_positive_duration(self):
        cases = (
            ("How often should the parcel label shelf be inspected?", "parcel label shelf",
             "The parcel label shelf inspection interval is 2 days."),
            ("HOW OFTEN SHOULD THE PAPER-TRAY BE INSPECTED?", "paper-tray",
             "**Paper-tray inspection interval:** 1 hour"),
        )
        for question, subject, quote in cases:
            with self.subTest(question=question):
                field = subject + " inspection interval"
                row = passage(quote)
                self.assertEqual(service.question_field(question), field)
                self.assertIs(service.supported_passage(field, [row], inspection_interval=True), row)
                access = Mock(o="Fictional Cedar")
                access.c.execute.side_effect = [[row], SimpleNamespace(fetchone=lambda: {"id": 31})]
                self.assertEqual(service.knowledge(access, "ask", SimpleNamespace(question=question)),
                                 {"answer": quote + " [31]", "citation": 31})
                self.assertEqual([c.args for c in access.require.call_args_list], [("qa", 2), ("docs", 1)])
                self.assertEqual(access.c.execute.call_args_list[0].args[1], (access.o,))

    def test_natural_inspection_frequency_rejects_unsupported_subject_and_wording(self):
        for question in (
            "How frequently should the parcel label shelves be examined?",
            "How long should the parcel label shelf be retained?",
            "How often should the parcel label shelf or paper-tray be inspected?",
            "How often should the fire exit be inspected?",
            "How often should the medical container be inspected?",
            "How often should the parcel label shelf be inspected if approved?",
            "How often should the parcel label shelf be inspected",
            "How often should the " + "a" * 42 + " be inspected?",
        ):
            with self.subTest(question=question):
                access = Mock(o="Fictional Cedar")
                result = service.knowledge(access, "ask", SimpleNamespace(question=question))
                self.assertEqual(result, {"answer": None, "reason": "No single explicit fact supports this question."})
                access.c.execute.assert_not_called()

    def test_natural_inspection_frequency_rejects_wrong_value_negation_context_and_conflict(self):
        field = service.question_field("How often should the parcel label shelf be inspected?")
        quote = "The parcel label shelf inspection interval is 2 days."
        for rows in (
            [passage(quote.replace("inspection interval", "retention period"))],
            [passage(quote.replace("is", "is not"))],
            [passage(quote[:-1] + " if approved.")],
            [passage(quote, section="Exceptions")],
            [passage(field + ": 07:30")],
            [passage(field + ": 0 days")],
            [passage(field + ": 1 days")],
            [passage(field + ": 2 weeks")],
            [passage(field + ": 1 hour", section="Safety")],
            [passage(field + ": 2 days or 3 days")],
            [passage(quote), passage(quote.replace("2 days", "3 days"), doc=2)],
        ):
            with self.subTest(rows=rows):
                self.assertIsNone(service.supported_passage(field, rows, inspection_interval=True))
                access = Mock(o="Fictional Cedar")
                access.c.execute.return_value = rows
                result = service.knowledge(access, "ask", SimpleNamespace(question="How often should the parcel label shelf be inspected?"))
                self.assertIsNone(result["answer"])
                self.assertEqual(access.c.execute.call_count, 1)

    def test_existing_canonical_duration_and_clock_contract_stays_unchanged(self):
        field = "parcel label shelf inspection interval"
        duration = passage(field + ": 2 days")
        clock = passage(field + ": 07:30")
        self.assertIs(service.supported_passage(field, [duration]), duration)
        self.assertIs(service.supported_passage(field, [clock]), clock)
        self.assertIsNone(service.supported_passage(field, [clock], inspection_interval=True))
