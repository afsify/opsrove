"""Fictional, database-free required-form checks for CI."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from backend.app.modules.knowledge import service

FIELD = "room handover required form"
QUESTION = f"What is the {FIELD}?"
QUOTE = "The room handover required form is FORM-123."


def passage(quote=QUOTE, section="Current", doc=1):
    return dict(quote=quote, section=section, doc=doc, passage=14, first_line=2, last_line=2)


def suggest(rows):
    access = Mock(o="Fictional Cedar")
    access.c.execute.side_effect = [
        SimpleNamespace(fetchone=lambda: {"body": "# Current\n" + QUOTE}),
        SimpleNamespace(fetchall=lambda: rows),
    ]
    return service.suggestions(access, 1)


class RequiredForm(unittest.TestCase):
    def test_literal_identifier_quote_line_and_suggestion(self):
        row = passage()
        self.assertIs(service.supported_passage(service.question_field(QUESTION), [row]), row)
        self.assertEqual((row["quote"], row["first_line"], row["last_line"]), (QUOTE, 2, 2))
        self.assertEqual(suggest([row]), [QUESTION])
        self.assertEqual(suggest([passage(doc=2)]), [])
        self.assertIsNotNone(service.supported_passage(FIELD, [passage(QUOTE.replace("123", "123456"))]))

    def test_ask_uses_authorized_scope_and_verbatim_citation(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.side_effect = [[passage()], SimpleNamespace(fetchone=lambda: {"id": 25})]
        self.assertEqual(service.knowledge(access, "ask", SimpleNamespace(question=QUESTION)),
                         {"answer": QUOTE + " [25]", "citation": 25})
        self.assertEqual([call.args for call in access.require.call_args_list], [("qa", 2), ("docs", 1)])
        lookup, insert = access.c.execute.call_args_list
        self.assertIn("where p.org=%s", lookup.args[0])
        self.assertEqual(lookup.args[1], (access.o,))
        self.assertEqual(insert.args[1], (access.o, 14))

    def test_malformed_qualified_and_multiple_identifiers_abstain(self):
        for value in ("FORM-12", "FORM-1234567", "FORM-１２３", "Form-123", "https://example.invalid",
                      "FORM-123 or FORM-456", "FORM-123 if approved", "not FORM-123",
                      "FORM-123. Submit it by hand"):
            with self.subTest(value=value):
                self.assertIsNone(service.supported_passage(FIELD, [passage(f"The {FIELD} is {value}.")]))
        self.assertIsNone(service.supported_passage(FIELD, [passage("Room handover required form: FORM-123")]))

    def test_excluded_labels_sections_and_conflicts_abstain(self):
        for prefix in ("security", "medical", "legal", "backup", "credential", "hazard"):
            field = f"{prefix} {FIELD}"
            self.assertIsNone(service.supported_passage(field, [passage(f"The {field} is FORM-123.")]))
        for section in ("Draft", "Obsolete", "Legal", "Exceptions", "Access"):
            self.assertEqual(suggest([passage(section=section)]), [])
        for other in (QUOTE, QUOTE.replace("123", "456"), QUOTE[:-1] + " if approved."):
            rows = [passage(), passage(other, doc=2)]
            self.assertIsNone(service.supported_passage(FIELD, rows))
            self.assertEqual(suggest(rows), [])

    def test_no_scope_evidence_or_noncanonical_question_creates_no_citation(self):
        for question, reads in ((QUESTION, 1), ("Which form should I use for room handover?", 0)):
            access = Mock(o="Fictional Delta")
            access.c.execute.return_value = []
            self.assertIsNone(service.knowledge(access, "ask", SimpleNamespace(question=question))["answer"])
            self.assertEqual(access.c.execute.call_count, reads)
