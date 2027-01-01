"""Fictional escalation-window cases for reviewed GitHub Actions."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from backend.app.modules.knowledge import service

FIELD = "room handover escalation window"
QUESTION = f"What is the {FIELD}?"
QUOTE = "The room handover escalation window is 15 minutes."


def row(quote=QUOTE, section="Current", doc=1):
    return dict(quote=quote, section=section, doc=doc, passage=14, first_line=2, last_line=2)


def suggest(rows):
    access = Mock(o="Fictional Cedar")
    access.c.execute.side_effect = [
        SimpleNamespace(fetchone=lambda: {"body": "# Current\n" + QUOTE}),
        SimpleNamespace(fetchall=lambda: rows),
    ]
    return service.suggestions(access, 1)


class EscalationWindow(unittest.TestCase):
    def test_exact_field_and_document_specific_suggestion(self):
        window = row()
        rows = [window, row("The room handover escalation role is Duty Manager.", doc=2),
                row("The room handover deadline is 17:00.", doc=3)]
        self.assertIs(service.supported_passage(service.question_field(QUESTION), rows), window)
        self.assertEqual(suggest(rows), [QUESTION])
        self.assertEqual(suggest([row(doc=2)]), [])
        self.assertIsNone(service.supported_passage("room handover duration", rows))

    def test_duration_grammar_and_qualifiers(self):
        for value in ("1 minute", "2 hours", "3 days"):
            self.assertIsNotNone(service.supported_passage(FIELD, [row(f"The {FIELD} is {value}.")]))
        for value in ("0 minutes", "015 minutes", "1 minutes", "2 hour", "2 weeks", "1.5 hours",
                      "１５ minutes", "not 15 minutes", "15 minutes if approved", "17:00", "15 or 20 minutes"):
            self.assertIsNone(service.supported_passage(FIELD, [row(f"The {FIELD} is {value}.")]))
        for section in ("Draft", "Past exceptions", "Emergency", "Access"):
            self.assertEqual(suggest([row(section=section)]), [])

    def test_duplicate_and_conflicting_mentions_abstain(self):
        for other in (QUOTE, QUOTE.replace("15", "20"), QUOTE[:-1] + " unless reassigned."):
            rows = [row(), row(other, doc=2)]
            self.assertIsNone(service.supported_passage(FIELD, rows))
            self.assertEqual(suggest(rows), [])

    def test_ask_cites_original_evidence_under_existing_tenant_scope(self):
        access = Mock(o="Fictional Cedar")
        evidence = row()
        access.c.execute.side_effect = [[evidence], SimpleNamespace(fetchone=lambda: {"id": 25})]
        self.assertEqual(service.knowledge(access, "ask", SimpleNamespace(question=QUESTION)),
                         {"answer": QUOTE + " [25]", "citation": 25})
        self.assertEqual([call.args for call in access.require.call_args_list], [("qa", 2), ("docs", 1)])
        lookup, insert = access.c.execute.call_args_list
        self.assertIn("where p.org=%s", lookup.args[0])
        self.assertEqual(lookup.args[1], (access.o,))
        self.assertEqual(insert.args[1], (access.o, 14))
        self.assertEqual((evidence["first_line"], evidence["last_line"]), (2, 2))

    def test_no_tenant_evidence_or_inferred_question_creates_no_citation(self):
        for question, reads in ((QUESTION, 1), ("When should I escalate the room handover?", 0)):
            access = Mock(o="Fictional Delta")
            access.c.execute.return_value = []
            self.assertIsNone(service.knowledge(access, "ask", SimpleNamespace(question=question))["answer"])
            self.assertEqual(access.c.execute.call_count, reads)
