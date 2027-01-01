"""Fictional, database-free explicit acknowledgement record controls."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from fastapi import HTTPException

from backend.app.modules.knowledge import service

FIELD = "room handover required acknowledgement"
QUESTION = f"What is the {FIELD}?"
QUOTE = f"The {FIELD} is a handover log entry."


def passage(quote=QUOTE, section="Current", doc=1):
    return dict(quote=quote, section=section, doc=doc, passage=14, first_line=2, last_line=2)


def suggest(rows):
    access = Mock(o="Fictional Cedar")
    access.c.execute.side_effect = [
        SimpleNamespace(fetchone=lambda: {"body": "# Current\n" + QUOTE}),
        SimpleNamespace(fetchall=lambda: rows),
    ]
    return service.suggestions(access, 1)


class RequiredAcknowledgement(unittest.TestCase):
    def test_exact_positive_records_and_suggestions(self):
        row = passage()
        self.assertIs(service.supported_passage(service.question_field(QUESTION), [row]), row)
        self.assertEqual(suggest([row]), [QUESTION])
        self.assertEqual(suggest([passage(doc=2)]), [])
        for record in ("a shift log entry", "an inventory checklist entry", "a delivery checklist entry"):
            self.assertIsNotNone(service.supported_passage(FIELD, [
                passage(f"The {FIELD} is {record}.")]))

    def test_ask_is_scoped_verbatim_and_read_permission_first(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.side_effect = [[passage()], SimpleNamespace(fetchone=lambda: {"id": 25})]
        self.assertEqual(service.knowledge(access, "ask", SimpleNamespace(question=QUESTION)),
                         {"answer": QUOTE + " [25]", "citation": 25})
        self.assertEqual([call.args for call in access.require.call_args_list], [("qa", 2), ("docs", 1)])
        lookup, insert = access.c.execute.call_args_list
        self.assertIn("where p.org=%s", lookup.args[0])
        self.assertEqual(lookup.args[1], (access.o,))
        self.assertEqual(insert.args[1], (access.o, 14))

    def test_malformed_qualified_multiple_or_unknown_records_abstain(self):
        for value in ("not a handover log entry", "a handover log entry if requested",
                      "a handover log entry or a shift log entry", "a signed handover log entry",
                      "a shift log entry and an inventory checklist entry", "a handover log entry by a supervisor",
                      "a delivery checklist entry. Already acknowledged", "an email reply", "FORM-123",
                      "a signed approval", "a handover log", "a handover receipt entry",
                      "a handover log entry for all",
                      "a handover  log entry", "a handover log entrée"):
            with self.subTest(value=value):
                self.assertIsNone(service.supported_passage(FIELD, [passage(f"The {FIELD} is {value}.")]))
        for value in ("a handover log entry", "15 minutes"):
            self.assertIsNone(service.supported_passage(FIELD, [passage(f"{FIELD}: {value}")]))

    def test_sensitive_sections_labels_conflicts_and_noncanonical_abstain(self):
        for label in ("security", "legal", "medical", "approval", "employee", "customer", "signature", "payment"):
            field = f"{label} {FIELD}"
            self.assertIsNone(service.supported_passage(field, [passage(f"The {field} is a handover log entry.")]))
        for section in ("Draft", "Exceptions", "Access", "Approval", "Emergency", "Customer", "Signature"):
            self.assertIsNone(service.supported_passage(FIELD, [passage(section=section)]))
        for other in (QUOTE, QUOTE.replace("handover log entry", "shift log entry"),
                      f"The {FIELD} is not a handover log entry."):
            rows = [passage(), passage(other, doc=2)]
            self.assertIsNone(service.supported_passage(FIELD, rows))
            self.assertEqual(suggest(rows), [])
        for question, reads in ((QUESTION, 1), ("Has room handover been acknowledged?", 0)):
            access = Mock(o="Fictional Cedar")
            access.c.execute.return_value = []
            self.assertIsNone(service.knowledge(access, "ask", SimpleNamespace(question=question))["answer"])
            self.assertEqual(access.c.execute.call_count, reads)

    def test_qa_or_docs_denial_precedes_read(self):
        for denied_at in (1, 2):
            access = Mock(o="Fictional Cedar")
            access.require.side_effect = [None] * (denied_at - 1) + [HTTPException(403)]
            with self.assertRaises(HTTPException):
                service.knowledge(access, "ask", SimpleNamespace(question=QUESTION))
            access.c.execute.assert_not_called()
