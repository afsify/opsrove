"""Fictional literal-count acceptance cases for GitHub Actions."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from backend.app.modules.knowledge import service


FIELD = "visitor badge limit"
QUOTE = "The visitor badge limit is 12 badges."
QUESTION = f"What is the {FIELD}?"


def passage(quote=QUOTE, *, section="Current", doc=1):
    return dict(quote=quote, section=section, doc=doc, first_line=2, last_line=2, passage=14)


def suggest(rows, body="# Current\n" + QUOTE):
    access = Mock(o="Fictional Reception")
    access.c.execute.side_effect = [
        SimpleNamespace(fetchone=lambda: {"body": body}),
        SimpleNamespace(fetchall=lambda: rows),
    ]
    return service.suggestions(access, 1), access


class NarrativeCount(unittest.TestCase):
    def test_literal_count_limits_and_capacity_preserve_the_evidence(self):
        for field, value in (
            (FIELD, "12 badges"), ("dispatch batch limit", "20 packages"),
            ("sample tote capacity", "1 item"), ("dispatch shelf capacity", "2 boxes"),
            ("reception tour limit", "8 visitors"),
        ):
            with self.subTest(field=field, value=value):
                quote = f"The {field} is {value}."
                row = passage(quote)
                exact = service.question_field(f"What is the {field}?")
                self.assertIs(service.supported_passage(exact, [row]), row)
                self.assertEqual((row["quote"], row["first_line"], row["last_line"]), (quote, 2, 2))

    def test_explicit_ask_keeps_original_quote_and_org_qualified_citation(self):
        access = Mock(o="Fictional Reception")
        access.c.execute.side_effect = [[passage()], SimpleNamespace(fetchone=lambda: {"id": 25})]
        self.assertEqual(
            service.knowledge(access, "ask", SimpleNamespace(question=QUESTION)),
            {"answer": QUOTE + " [25]", "citation": 25},
        )
        lookup, insert = access.c.execute.call_args_list
        self.assertIn("where p.org=%s", lookup.args[0])
        self.assertEqual(lookup.args[1], (access.o,))
        self.assertEqual(insert.args[1], (access.o, 14))

    def test_document_suggestions_require_the_original_line_and_document(self):
        questions, access = suggest([passage()])
        self.assertEqual(questions, [QUESTION])
        document, corpus = access.c.execute.call_args_list
        self.assertEqual(document.args[1], (access.o, 1))
        self.assertEqual(corpus.args[1], (access.o, service.SUGGESTION_PASSAGE_LIMIT + 1))
        self.assertEqual([call.args for call in access.require.call_args_list], [("qa", 2), ("docs", 1)])
        self.assertEqual(suggest([passage()], body="# Current\nOther text")[0], [])
        self.assertEqual(suggest([passage(doc=2)])[0], [])

    def test_noncanonical_counts_and_unsupported_units_are_rejected(self):
        for value in (
            "0 badges", "-2 badges", "+2 badges", "02 badges", "1.5 badges", "\uff17 badges",
            "1 badges", "2 badge", "1 boxes", "2 box", "2 crates", "12", "1,200 badges",
            "about 12 badges", "12 or 13 badges", "12 badges or 13 items",
        ):
            with self.subTest(value=value):
                row = passage(f"The {FIELD} is {value}.")
                self.assertIsNone(service.supported_passage(FIELD, [row]))

    def test_conditions_negation_and_unsafe_labels_are_rejected(self):
        for quote in (
            f"The {FIELD} is not 12 badges.",
            f"The {FIELD} is 12 badges unless otherwise directed.",
            f"The {FIELD} is 12 badges if approved.",
            f"The {FIELD} is 12 badges. Exceptions apply.",
            "The temporary visitor badge limit is 12 badges.",
            "The visitor badge limits are 12 badges.",
        ):
            self.assertIsNone(service.supported_passage(FIELD, [passage(quote)]))
        for field in (
            "temporary visitor badge limit", "visitor and contractor badge limit",
            "approximate visitor badge limit", "fire evacuation capacity",
            "medication dose limit", "capacity",
        ):
            with self.subTest(field=field):
                self.assertIsNone(service.supported_passage(field, [passage(f"The {field} is 12 items.")]))
        for section in ("Draft", "Obsolete", "Exceptions", "Safety"):
            row = passage(section=section)
            self.assertIsNone(service.supported_passage(FIELD, [row]))
            self.assertEqual(suggest([row])[0], [])

    def test_duplicate_conflicting_and_qualified_mentions_block_resolution(self):
        for other in (
            QUOTE, "The visitor badge limit is 14 badges.",
            "Visitor badge limit: 14 badges", "The visitor badge limit is 14 badges if approved.",
        ):
            with self.subTest(other=other):
                rows = [passage(), passage(other, doc=2)]
                self.assertIsNone(service.supported_passage(FIELD, rows))
                self.assertEqual(suggest(rows)[0], [])

    def test_structured_count_stays_unsupported_and_older_time_forms_still_work(self):
        for quote in ("Visitor badge limit: 12 badges", "**Visitor badge limit:** 12 badges"):
            self.assertIsNone(service.supported_passage(FIELD, [passage(quote)]))
        for field, quote in (
            ("equipment inspection interval", "The equipment inspection interval is 7 days."),
            ("linen pickup deadline", "The linen pickup deadline is 17:00."),
            ("linen pickup deadline", "1. **Linen pickup deadline**: 17:00"),
        ):
            row = passage(quote)
            self.assertIs(service.supported_passage(field, [row]), row)


    def test_natural_capacity_question_matches_exact_subject_and_count_unit(self):
        cases = (
            ("How many boxes can the parcel shelf hold?", "parcel shelf", "boxes", "12 boxes"),
            ("HOW MANY PACKAGES CAN THE LABEL-BIN HOLD?", "label-bin", "packages", "1 package"),
        )
        for question, subject, unit, value in cases:
            with self.subTest(question=question):
                field = subject + " capacity"
                self.assertEqual(service.question_field(question), field)
                self.assertEqual(service.explicit_capacity_question(question), (field, unit))
                quote = f"The {field} is {value}."
                row = passage(quote)
                self.assertIs(service.supported_passage(field, [row], capacity_unit=unit), row)
                access = Mock(o="Fictional Cedar")
                access.c.execute.side_effect = [[row], SimpleNamespace(fetchone=lambda: {"id": 31})]
                self.assertEqual(service.knowledge(access, "ask", SimpleNamespace(question=question)),
                                 {"answer": quote + " [31]", "citation": 31})
                self.assertEqual([c.args for c in access.require.call_args_list], [("qa", 2), ("docs", 1)])
                self.assertEqual(access.c.execute.call_args_list[0].args[1], (access.o,))

    def test_natural_capacity_near_misses_do_not_guess_subject_or_safety(self):
        for question in (
            "How many boxes can we put on the parcel shelf?",
            "How many visitors can the reception hold?",
            "How many crates can the parcel shelf hold?",
            "How many boxes can the parcel shelf or label-bin hold?",
            "How many items can the fire evacuation area hold?",
            "How many boxes can the parcel shelf hold if approved?",
            "How many boxes can the parcel shelf hold",
            "How many boxes can the " + "a" * 52 + " hold?",
        ):
            with self.subTest(question=question):
                access = Mock(o="Fictional Cedar")
                result = service.knowledge(access, "ask", SimpleNamespace(question=question))
                self.assertEqual(result, {"answer": None, "reason": "No single explicit fact supports this question."})
                access.c.execute.assert_not_called()

    def test_natural_capacity_rejects_wrong_unit_type_limit_qualifier_and_conflict(self):
        field = service.question_field("How many boxes can the parcel shelf hold?")
        quote = "The parcel shelf capacity is 12 boxes."
        for rows in (
            [passage(quote.replace("boxes", "items"))],
            [passage(quote.replace("capacity", "limit"))],
            [passage(quote.replace("is", "is not"))],
            [passage(quote[:-1] + " if approved.")],
            [passage(quote.replace("12 boxes", "0 boxes"))],
            [passage(quote, section="Exceptions")],
            [passage(field + ": 4 hours")],
            [passage(field + ": 12 boxes")],
            [passage(quote), passage(quote.replace("12 boxes", "13 boxes"), doc=2)],
        ):
            with self.subTest(rows=rows):
                self.assertIsNone(service.supported_passage(field, rows, capacity_unit="boxes"))
                access = Mock(o="Fictional Cedar")
                access.c.execute.return_value = rows
                result = service.knowledge(access, "ask", SimpleNamespace(question="How many boxes can the parcel shelf hold?"))
                self.assertIsNone(result["answer"])
                self.assertEqual(access.c.execute.call_count, 1)

    def test_existing_canonical_count_does_not_require_natural_unit(self):
        field = "parcel shelf capacity"
        row = passage("The parcel shelf capacity is 12 items.")
        self.assertIs(service.supported_passage(field, [row]), row)
        self.assertIsNone(service.supported_passage(field, [row], capacity_unit="boxes"))
