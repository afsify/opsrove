"""Fictional responsibility lookup acceptance cases for GitHub Actions."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from backend.app.modules.knowledge import service

FIELD = "nightly inventory responsible role"
QUESTION = f"What is the {FIELD}?"
QUOTE = "The nightly inventory responsible role is the inventory clerk."


def passage(quote=QUOTE, section="Current", doc=1):
    return dict(quote=quote, section=section, doc=doc, first_line=2, last_line=2, passage=14)


def suggest(rows):
    access = Mock(o="Fictional Cedar")
    access.c.execute.side_effect = [
        SimpleNamespace(fetchone=lambda: {"body": "# Current\n" + QUOTE}),
        SimpleNamespace(fetchall=lambda: rows),
    ]
    return service.suggestions(access, 1), access


class NarrativeRole(unittest.TestCase):
    def test_exact_role_and_document_suggestion(self):
        row = passage()
        self.assertIs(service.supported_passage(service.question_field(QUESTION), [row]), row)
        self.assertEqual((row["quote"], row["first_line"], row["last_line"]), (QUOTE, 2, 2))
        questions, access = suggest([row])
        self.assertEqual(questions, [QUESTION])
        self.assertEqual(access.c.execute.call_args_list[0].args[1], (access.o, 1))
        self.assertEqual(access.c.execute.call_args_list[1].args[1], (access.o, service.SUGGESTION_PASSAGE_LIMIT + 1))
        self.assertEqual(suggest([passage(doc=2)])[0], [])

    def test_ask_uses_authorized_scope_and_exact_citation(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.side_effect = [[passage()], SimpleNamespace(fetchone=lambda: {"id": 25})]
        result = service.knowledge(access, "ask", SimpleNamespace(question=QUESTION))
        self.assertEqual(result, {"answer": QUOTE + " [25]", "citation": 25})
        self.assertEqual([call.args for call in access.require.call_args_list], [("qa", 2), ("docs", 1)])
        lookup, insert = access.c.execute.call_args_list
        self.assertIn("where p.org=%s", lookup.args[0])
        self.assertEqual(lookup.args[1], (access.o,))
        self.assertEqual(insert.args[1], (access.o, 14))

    def test_duplicate_or_conflicting_mentions_block_answer_and_suggestion(self):
        for rival in (QUOTE, QUOTE.replace("inventory clerk", "shift manager"),
                      QUOTE[:-1] + " if available."):
            with self.subTest(rival=rival):
                rows = [passage(), passage(rival, doc=2)]
                self.assertIsNone(service.supported_passage(FIELD, rows))
                self.assertEqual(suggest(rows)[0], [])

    def test_roles_are_single_occupations_from_the_allowlist(self):
        for value in ("Casey", "training@example.invalid", "floor captain",
                      "inventory clerk or team lead", "backup inventory clerk"):
            with self.subTest(value=value):
                self.assertIsNone(service.supported_passage(FIELD, [passage(f"The {FIELD} is the {value}.")]))
        for quote in (QUOTE[:-1] + " unless reassigned.", QUOTE.replace("is the", "is not the"),
                      "Nightly inventory responsible role: inventory clerk."):
            self.assertIsNone(service.supported_passage(FIELD, [passage(quote)]))

    def test_qualified_labels_and_sections_are_excluded(self):
        for prefix in ("backup", "secondary", "hazard", "medical", "emergency", "old"):
            label = f"{prefix} {FIELD}"
            self.assertIsNone(service.supported_passage(label, [passage(f"The {label} is the inventory clerk.")]))
        for section in ("Prior draft", "Superseded", "Exceptions", "Emergency", "Relief"):
            self.assertIsNone(service.supported_passage(FIELD, [passage(section=section)]))

    def test_unavailable_or_unsupported_query_does_not_create_citation(self):
        for question, expected_reads in ((QUESTION, 1), ("Who is responsible for nightly inventory?", 0)):
            access = Mock(o="Fictional Delta")
            access.c.execute.return_value = []
            result = service.knowledge(access, "ask", SimpleNamespace(question=question))
            self.assertIsNone(result["answer"])
            self.assertEqual(access.c.execute.call_count, expected_reads)


    def test_role_specific_natural_questions_map_exact_literal_subject(self):
        cases = (
            ("Which role is responsible for the sample tray check?", "sample tray check", "team lead"),
            ("WHICH ROLE IS RESPONSIBLE FOR THE LABEL-SHELF REVIEW?", "label-shelf review", "operations coordinator"),
        )
        for question, subject, role in cases:
            with self.subTest(question=question):
                field = subject + " responsible role"
                self.assertEqual(service.question_field(question), field)
                quote = f"The {field} is the {role}."
                row = passage(quote)
                self.assertIs(service.supported_passage(field, [row]), row)
                access = Mock(o="Fictional Cedar")
                access.c.execute.side_effect = [[row], SimpleNamespace(fetchone=lambda: {"id": 25})]
                self.assertEqual(service.knowledge(access, "ask", SimpleNamespace(question=question)),
                                 {"answer": quote + " [25]", "citation": 25})
                self.assertEqual([c.args for c in access.require.call_args_list], [("qa", 2), ("docs", 1)])
                self.assertEqual(access.c.execute.call_args_list[0].args[1], (access.o,))

    def test_role_paraphrase_near_misses_abstain_before_reads(self):
        for question in (
            "Who is responsible for the sample tray check?",
            "Which person is responsible for the sample tray check?",
            "Which role is responsible for the sample tray check or shelf review?",
            "Which role is responsible for the emergency exit?",
            "Which role is responsible for the password reset?",
            "Which role is responsible for the sample tray check if approved?",
            "Which role is responsible for the sample tray check",
            "Which role is responsible for the " + "a" * 45 + "?",
        ):
            with self.subTest(question=question):
                access = Mock(o="Fictional Cedar")
                result = service.knowledge(access, "ask", SimpleNamespace(question=question))
                self.assertEqual(result, {"answer": None, "reason": "No single explicit fact supports this question."})
                access.c.execute.assert_not_called()

    def test_natural_role_rejects_non_role_value_negation_context_and_conflict(self):
        field = service.question_field("Which role is responsible for the sample tray check?")
        quote = "The sample tray check responsible role is the team lead."
        for unsupported in (
            [passage(quote.replace("is the", "is not the"))],
            [passage(quote[:-1] + " if assigned.")],
            [passage(quote.replace("team lead", "Alex"))],
            [passage(quote, section="Draft")],
            [passage(quote), passage(quote.replace("team lead", "shift manager"), doc=2)],
            [passage(field + ": 06:30")],
            [passage(field + ": 4 hours")],
        ):
            with self.subTest(unsupported=unsupported):
                self.assertIsNone(service.supported_passage(field, unsupported))
                access = Mock(o="Fictional Cedar")
                access.c.execute.return_value = unsupported
                result = service.knowledge(access, "ask", SimpleNamespace(question="Which role is responsible for the sample tray check?"))
                self.assertIsNone(result["answer"])
                self.assertEqual(access.c.execute.call_count, 1)
