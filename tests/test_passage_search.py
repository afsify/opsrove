"""Database-free fictional passage discovery checks for GitHub Actions."""

import unittest
from unittest.mock import Mock

from fastapi import HTTPException

from backend.app.modules.knowledge import service
from backend.app.platform.access import Input


def search(access, target):
    return service.knowledge(access, "passage-search", Input(target=target))


class PassageSearch(unittest.TestCase):
    def test_document_permission_is_required_before_read(self):
        access = Mock(o="Fictional Cedar")
        access.require.side_effect = HTTPException(403)
        with self.assertRaises(HTTPException) as failure:
            search(access, "training tray")
        self.assertEqual(failure.exception.status_code, 403)
        access.require.assert_called_once_with("docs", 1)
        access.c.execute.assert_not_called()

    def test_invalid_input_never_reads(self):
        for value in ("", "   ", "\nneedle", "needle\t", "needle\x00", "x" * 121):
            with self.subTest(value=value):
                access = Mock(o="Fictional Cedar")
                with self.assertRaises(HTTPException) as failure:
                    service.passage_search(access, value)
                self.assertEqual(failure.exception.status_code, 422)
                access.c.execute.assert_not_called()

    def test_literal_case_insensitive_sql_and_exact_stored_evidence(self):
        access = Mock(o="Fictional Cedar")
        source = dict(passage=14, doc=7, name="Fictional Tray.md", version=2,
                      quote="  Check MIXED_50% [tray].", section="Current", first_line=4, last_line=4)
        access.c.execute.return_value.fetchall.return_value = [source]
        self.assertEqual(search(access, " mixed_50% [TRAY]. "), {"matches": [source], "truncated": False})
        sql, params = access.c.execute.call_args.args
        self.assertIn("where p.org=%s and strpos(lower(p.quote), lower(%s::text)) > 0", sql)
        self.assertIn("(d.org,d.id)=(p.org,p.doc)", sql)
        self.assertNotIn("mixed_50%", sql)
        self.assertTrue(sql.startswith("select "))
        self.assertEqual(params, (access.o, "mixed_50% [TRAY].", 21))
        access.c.execute.assert_called_once()

    def test_deterministic_cap_and_truncation(self):
        for length in (0, 20, 21):
            with self.subTest(length=length):
                access = Mock(o="Fictional Delta")
                rows = [{"doc": 7, "passage": n} for n in range(1, length + 1)]
                access.c.execute.return_value.fetchall.return_value = rows
                self.assertEqual(search(access, "fictional"), {"matches": rows[:20], "truncated": length == 21})
                sql, params = access.c.execute.call_args.args
                self.assertTrue(sql.endswith("order by p.doc, p.first_line, p.id limit %s"))
                self.assertEqual(params, ("Fictional Delta", "fictional", 21))
                access.c.execute.assert_called_once()

    def test_explicit_document_scope_requires_current_tenant_document_and_caps_inside_scope(self):
        access = Mock(o="Fictional Cedar")
        rows = [{"doc": 7, "passage": n} for n in range(1, 22)]
        access.c.execute.return_value.fetchone.return_value = {"id": 7}
        access.c.execute.return_value.fetchall.return_value = rows
        payload = Input(target="TrAy", id=7)
        self.assertEqual(service.knowledge(access, "passage-search", payload),
                         {"matches": rows[:20], "truncated": True})
        access.require.assert_called_once_with("docs", 1)
        check_doc, search_doc = access.c.execute.call_args_list
        self.assertEqual(check_doc.args, ("select id from documents where org=%s and id=%s", (access.o, 7)))
        sql, params = search_doc.args
        self.assertIn("and p.doc=%s order by p.doc, p.first_line, p.id limit %s", sql)
        self.assertEqual(params, (access.o, "TrAy", 7, 21))

    def test_missing_or_foreign_document_does_not_search_other_documents(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.return_value.fetchone.return_value = None
        with self.assertRaises(HTTPException) as failure:
            service.knowledge(access, "passage-search", Input(target="tray", id=7))
        self.assertEqual(failure.exception.status_code, 404)
        access.c.execute.assert_called_once_with("select id from documents where org=%s and id=%s", (access.o, 7))

    def test_explicit_zero_is_invalid_not_all_documents(self):
        access = Mock(o="Fictional Cedar")
        with self.assertRaises(HTTPException) as failure:
            service.knowledge(access, "passage-search", Input(target="tray", id=0))
        self.assertEqual(failure.exception.status_code, 422)
        access.c.execute.assert_not_called()


    def test_two_literal_phrases_are_parameterized_and_intersect_before_scope_cap(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.return_value.fetchone.return_value = {"id": 7}
        stored = {"passage": 9, "doc": 7, "quote": "Check FICTIONAL_50% blue tray."}
        access.c.execute.return_value.fetchall.return_value = [stored]
        payload = Input(target=" blue tray ", target_also=" FICTIONAL_50% ", id=7)
        self.assertEqual(service.knowledge(access, "passage-search", payload),
                         {"matches": [stored], "truncated": False})
        check_doc, search_doc = access.c.execute.call_args_list
        self.assertEqual(check_doc.args, ("select id from documents where org=%s and id=%s", (access.o, 7)))
        sql, params = search_doc.args
        self.assertEqual(sql.count("strpos(lower(p.quote), lower(%s::text)) > 0"), 2)
        self.assertIn("and p.doc=%s order by p.doc, p.first_line, p.id limit %s", sql)
        self.assertNotIn("FICTIONAL_50%", sql)
        self.assertEqual(params, (access.o, "blue tray", "FICTIONAL_50%", 7, 21))

    def test_explicit_invalid_additional_phrase_never_reads(self):
        for value in ("", "   ", "\nneedle", "needle\t", "needle\x00", "x" * 121):
            with self.subTest(value=value):
                access = Mock(o="Fictional Cedar")
                with self.assertRaises(HTTPException) as failure:
                    service.passage_search(access, "tray", target_also=value)
                self.assertEqual(failure.exception.status_code, 422)
                access.c.execute.assert_not_called()

    def test_two_phrase_search_still_requires_docs_before_read(self):
        access = Mock(o="Fictional Delta")
        access.require.side_effect = HTTPException(403)
        with self.assertRaises(HTTPException) as failure:
            service.knowledge(access, "passage-search", Input(target="tray", target_also="blue"))
        self.assertEqual(failure.exception.status_code, 403)
        access.require.assert_called_once_with("docs", 1)
        access.c.execute.assert_not_called()


    def test_explicit_alternatives_keep_tenant_and_scope_outside_or_predicates(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.return_value.fetchone.return_value = {"id": 7}
        rows = [{"passage": 8}, {"passage": 9}]
        access.c.execute.return_value.fetchall.return_value = rows
        payload = Input(target=" FICTIONAL_50% ", target_also="Blue tray", match_any=True, id=7)
        self.assertEqual(service.knowledge(access, "passage-search", payload),
                         {"matches": rows, "truncated": False})
        check_doc, search_doc = access.c.execute.call_args_list
        self.assertEqual(check_doc.args, ("select id from documents where org=%s and id=%s", (access.o, 7)))
        sql, params = search_doc.args
        self.assertIn("where p.org=%s and (strpos(lower(p.quote), lower(%s::text)) > 0 "
                      "or strpos(lower(p.quote), lower(%s::text)) > 0) and p.doc=%s ", sql)
        self.assertEqual(params, (access.o, "FICTIONAL_50%", "Blue tray", 7, 21))
        self.assertNotIn("FICTIONAL_50%", sql)

    def test_alternatives_without_two_valid_phrases_do_not_read(self):
        for also in (None, "", "   ", "needle\t", "x" * 121):
            with self.subTest(also=also):
                access = Mock(o="Fictional Cedar")
                with self.assertRaises(HTTPException) as failure:
                    service.passage_search(access, "tray", target_also=also, match_any=True)
                self.assertEqual(failure.exception.status_code, 422)
                access.c.execute.assert_not_called()
