"""Synthetic, database-free verification of the bounded prerequisite relation."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from fastapi import HTTPException

from backend.app.modules.knowledge import service

FIELD = "room handover prerequisite"
QUESTION = f"What is the {FIELD}?"
QUOTE = "The room handover prerequisite is completion of the inventory check."


def passage(quote=QUOTE, section="Current", doc=1):
    return dict(quote=quote, section=section, doc=doc, passage=14, first_line=2, last_line=2)


def suggest(rows):
    access = Mock(o="Fictional Cedar")
    access.c.execute.side_effect = [
        SimpleNamespace(fetchone=lambda: {"body": "# Current\n" + QUOTE}),
        SimpleNamespace(fetchall=lambda: rows),
    ]
    return service.suggestions(access, 1)


class NarrativePrerequisite(unittest.TestCase):
    def test_exact_quote_line_and_suggestion(self):
        row = passage()
        self.assertIs(service.supported_passage(service.question_field(QUESTION), [row]), row)
        self.assertEqual(suggest([row]), [QUESTION])
        self.assertEqual(suggest([passage(doc=2)]), [])
        for task in ("inventory count", "shift log review", "packing check"):
            line = f"The {FIELD} is completion of the {task}."
            self.assertIsNotNone(service.supported_passage(FIELD, [passage(line)]))

    def test_ask_authorized_scope_verbatim_and_citation(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.side_effect = [[passage()], SimpleNamespace(fetchone=lambda: {"id": 25})]
        result = service.knowledge(access, "ask", SimpleNamespace(question=QUESTION))
        self.assertEqual(result, {"answer": QUOTE + " [25]", "citation": 25})
        self.assertEqual([call.args for call in access.require.call_args_list], [("qa", 2), ("docs", 1)])
        lookup, insert = access.c.execute.call_args_list
        self.assertIn("where p.org=%s", lookup.args[0])
        self.assertEqual(lookup.args[1], (access.o,))
        self.assertEqual(insert.args[1], (access.o, 14))

    def test_negation_qualification_and_unsupported_tasks_abstain(self):
        for value in ("not completion of the inventory check", "completion of the inventory check if needed",
                      "completion of the inventory check or store count", "completion of the optional inventory review",
                      "completion of the incomplete inventory check", "completion of the safety check",
                      "completion of the payment review", "completion of the clearance review",
                      "completion of the inventory check and log review", "completion of the inventory audit",
                      "completion of the inventory check. Then proceed", "completion of the inventory  check",
                      "completion of the invéntory check", "a completed inventory check"):
            with self.subTest(value=value):
                self.assertIsNone(service.supported_passage(FIELD, [passage(f"The {FIELD} is {value}.")]))
        self.assertIsNone(service.supported_passage(FIELD, [passage(f"{FIELD}: inventory check")]))
        self.assertIsNone(service.supported_passage(FIELD, [passage(f"{FIELD}: 15 minutes")]))

    def test_conflicting_duplicate_excluded_and_noncanonical_abstain(self):
        for label in ("security", "medical", "legal", "hazard", "payment", "waived", "conditional"):
            field = f"{label} {FIELD}"
            self.assertIsNone(service.supported_passage(field, [passage(f"The {field} is completion of the inventory check.")]))
        for section in ("Draft", "Exceptions", "Access", "Approval", "Emergency", "Pending"):
            self.assertIsNone(service.supported_passage(FIELD, [passage(section=section)]))
        for other in (QUOTE, QUOTE.replace("inventory check", "stock count"),
                      f"The {FIELD} is not completion of the inventory check."):
            rows = [passage(), passage(other, doc=2)]
            self.assertIsNone(service.supported_passage(FIELD, rows))
            self.assertEqual(suggest(rows), [])
        for question, reads in ((QUESTION, 1), ("What should I finish before room handover?", 0)):
            access = Mock(o="Fictional Cedar")
            access.c.execute.return_value = []
            self.assertIsNone(service.knowledge(access, "ask", SimpleNamespace(question=question))["answer"])
            self.assertEqual(access.c.execute.call_count, reads)

    def test_qa_and_document_permissions_precede_every_read(self):
        for denied_at in (1, 2):
            access = Mock(o="Fictional Cedar")
            access.require.side_effect = [None] * (denied_at - 1) + [HTTPException(403)]
            with self.assertRaises(HTTPException):
                service.knowledge(access, "ask", SimpleNamespace(question=QUESTION))
            access.c.execute.assert_not_called()
