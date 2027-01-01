"""Fictional escalation-role controls for reviewed GitHub CI."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from backend.app.modules.knowledge import service

FIELD = "room handover escalation role"
QUESTION = f"What is the {FIELD}?"
QUOTE = "The room handover escalation role is Duty Manager."


def row(quote=QUOTE, section="Current", doc=1):
    return dict(quote=quote, section=section, doc=doc, passage=14, first_line=2, last_line=2)


def suggest(rows):
    access = Mock(o="Fictional Cedar")
    access.c.execute.side_effect = [
        SimpleNamespace(fetchone=lambda: {"body": "# Current\n" + QUOTE}),
        SimpleNamespace(fetchall=lambda: rows),
    ]
    return service.suggestions(access, 1)


class EscalationRole(unittest.TestCase):
    def test_escalation_is_distinct_from_responsibility(self):
        escalation = row()
        responsible = row("The room handover responsible role is the inventory clerk.", doc=2)
        self.assertIs(service.supported_passage(service.question_field(QUESTION), [escalation, responsible]), escalation)
        self.assertIs(service.supported_passage("room handover responsible role", [escalation, responsible]), responsible)
        self.assertEqual(suggest([escalation, responsible]), [QUESTION])
        self.assertEqual(suggest([row(doc=2)]), [])

    def test_verbatim_answer_and_org_scoped_citation(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.side_effect = [[row()], SimpleNamespace(fetchone=lambda: {"id": 25})]
        self.assertEqual(service.knowledge(access, "ask", SimpleNamespace(question=QUESTION)),
                         {"answer": QUOTE + " [25]", "citation": 25})
        lookup, insert = access.c.execute.call_args_list
        self.assertIn("where p.org=%s", lookup.args[0])
        self.assertEqual(lookup.args[1], (access.o,))
        self.assertEqual(insert.args[1], (access.o, 14))
        self.assertEqual((row()["first_line"], row()["last_line"]), (2, 2))

    def test_invalid_contacts_qualifiers_and_sections_abstain(self):
        for value in ("Casey", "training@example.invalid", "555-0100", "not Duty Manager",
                      "Duty Manager if available", "Duty Manager or Team Lead", "backup Duty Manager"):
            self.assertIsNone(service.supported_passage(FIELD, [row(f"The {FIELD} is {value}.")]))
        for section in ("Draft", "Obsolete", "Emergency", "Security", "Exceptions"):
            self.assertEqual(suggest([row(section=section)]), [])
        self.assertIsNone(service.supported_passage(
            "backup " + FIELD, [row("The backup room handover escalation role is Duty Manager.")]
        ))

    def test_duplicate_and_conflicting_mentions_abstain(self):
        for other in (QUOTE, QUOTE.replace("Duty Manager", "Shift Manager"), QUOTE[:-1] + " if available."):
            rows = [row(), row(other, doc=2)]
            self.assertIsNone(service.supported_passage(FIELD, rows))
            self.assertEqual(suggest(rows), [])

    def test_missing_tenant_evidence_does_not_create_citation(self):
        access = Mock(o="Fictional Delta")
        access.c.execute.return_value = []
        self.assertIsNone(service.knowledge(access, "ask", SimpleNamespace(question=QUESTION))["answer"])
        self.assertEqual(access.c.execute.call_count, 1)
        self.assertEqual(access.c.execute.call_args.args[1], (access.o,))
