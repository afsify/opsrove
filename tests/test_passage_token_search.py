"""Fictional controls for the explicit token API; PostgreSQL ranking is a CI gate."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import HTTPException

from backend.app.modules.knowledge import service


def search(access, target, **kwargs):
    request = SimpleNamespace(target=target, id=kwargs.get("id"), model_fields_set={"target", *kwargs})
    return service.knowledge(access, "passage-token-search", request)


class PassageTokenSearch(unittest.TestCase):
    def test_document_grant_precedes_queries(self):
        access = Mock(o="Fictional Cedar")
        access.require.side_effect = HTTPException(403)
        with self.assertRaises(HTTPException) as failure:
            search(access, "packing tray")
        self.assertEqual(failure.exception.status_code, 403)
        access.require.assert_called_once_with("docs", 1)
        access.c.execute.assert_not_called()

    def test_invalid_negated_and_mixed_modes_never_read(self):
        for term in ("", "  ", "tray -label", "tray OR label", "not tray", "tray\nlabel",
                     "café tray", "tray_01", "a", "x" * 97, "aa bb cc dd ee ff gg"):
            access = Mock()
            with self.subTest(term=term), self.assertRaises(HTTPException) as failure:
                search(access, term)
            self.assertEqual(failure.exception.status_code, 422)
            access.c.execute.assert_not_called()
        for options in ({"target_also": "label"}, {"match_any": False}):
            access = Mock()
            with self.assertRaises(HTTPException) as failure:
                search(access, "packing tray", **options)
            self.assertEqual(failure.exception.status_code, 422)
            access.c.execute.assert_not_called()

    def test_scoped_parameterized_ranking_and_verbatim_output(self):
        access = Mock(o="Fictional Cedar")
        excerpt = dict(passage=8, doc=7, first_line=4, last_line=4, quote="  Tray, PACKING!",
                       section="Current", version=2, name="Fictional.md")
        access.c.execute.return_value.fetchall.return_value = [
            dict(excerpt, scope_size=2, coverage=2),
        ]
        self.assertEqual(search(access, "  PACKING tray packing "), {"matches": [excerpt], "truncated": False})
        sql, params = access.c.execute.call_args.args
        self.assertIn("where p.org=%s", sql.split("scope_count", 1)[0])
        self.assertIn("(d.org,d.id)=(p.org,p.doc)", sql)
        self.assertIn("order by hits.coverage desc, doc, first_line, passage", sql)
        self.assertEqual(params, ("Fictional Cedar", 4097, ["packing", "tray"], 4096, 21))
        access.c.execute.assert_called_once()

    def test_explicit_document_scope_rejects_foreign_or_unknown_before_ranking(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.return_value.fetchone.return_value = None
        with self.assertRaises(HTTPException) as failure:
            search(access, "packing", id=7)
        self.assertEqual(failure.exception.status_code, 404)
        access.c.execute.assert_called_once_with(
            "select id from documents where org=%s and id=%s", ("Fictional Cedar", 7),
        )

    def test_valid_document_scope_applies_before_ranking(self):
        access = Mock(o="Fictional Cedar")
        access.c.execute.side_effect = [
            Mock(fetchone=Mock(return_value={"id": 7})),
            Mock(fetchall=Mock(return_value=[dict(scope_size=0, passage=None)])),
        ]
        self.assertEqual(search(access, "packing", id=7), {"matches": [], "truncated": False})
        sql, params = access.c.execute.call_args.args
        self.assertIn("where p.org=%s and p.doc=%s limit %s", sql.split("scope_count", 1)[0])
        self.assertEqual(params, ("Fictional Cedar", 7, 4097, ["packing"], 4096, 21))

    def test_no_matches_truncation_and_oversized_scope(self):
        access = Mock(o="Fictional Cedar")
        for returned in ([], list(range(1, 22))):
            ranked = [dict(scope_size=30, passage=n, coverage=1) for n in returned]
            access.c.execute.return_value.fetchall.return_value = ranked or [dict(scope_size=30, passage=None)]
            self.assertEqual(search(access, "packing"), {
                "matches": [{"passage": n} for n in returned[:20]], "truncated": len(returned) > 20,
            })
        access.c.execute.return_value.fetchall.return_value = [dict(scope_size=4097, passage=None)]
        with self.assertRaises(HTTPException) as failure:
            search(access, "packing")
        self.assertEqual(failure.exception.status_code, 422)
