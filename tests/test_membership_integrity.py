"""Synthetic existing-membership integrity checks; no account provisioning."""

import unittest
from unittest.mock import Mock

from fastapi import HTTPException

from backend.app.platform.access import Access, Input


def access_with(*responses):
    access = object.__new__(Access)
    access.c = Mock()
    access.c.execute.side_effect = list(responses)
    access.o, access.u, access.role = "Fictional Cedar", "Mira", "owner"
    access.require = Mock()
    return access


def target():
    return Mock(fetchone=Mock(return_value={"role": "admin"}))


class MembershipIntegrity(unittest.TestCase):
    def test_existing_explicit_grant_update_requires_one_row(self):
        for count in (0, 2):
            with self.subTest(count=count):
                access = access_with(target(), Mock(rowcount=count))
                with self.assertRaises(HTTPException) as failure:
                    access.platform("grant", Input(target="Sam", area="docs", level=0))
                self.assertEqual(failure.exception.status_code, 409)
                access.require.assert_called_once_with("docs", 3)
                self.assertEqual(access.c.execute.call_count, 2)
                sql, params = access.c.execute.call_args.args
                self.assertIn("update permissions", sql)
                self.assertEqual(params, (0, access.o, "Sam", "docs"))
        access = access_with(target(), Mock(rowcount=1))
        self.assertIs(access.platform("grant", Input(target="Sam", area="docs", level=0)), True)

    def test_enabling_incomplete_permission_matrix_fails_before_membership_write(self):
        for areas in ([], ["module", "docs", "qa"], ["module", "docs", "qa", "qa"],
                      ["module", "docs", "qa", "actions", "actions"]):
            with self.subTest(areas=areas):
                access = access_with(target(), Mock(fetchall=Mock(return_value=[{"area": a} for a in areas])))
                with self.assertRaises(HTTPException) as failure:
                    access.platform("membership", Input(target="Sam", role="admin", active=True))
                self.assertEqual(failure.exception.status_code, 409)
                access.require.assert_called_once_with("module", 3)
                self.assertEqual(access.c.execute.call_count, 2)
                sql, params = access.c.execute.call_args.args
                self.assertTrue(sql.startswith("select area from permissions"))
                self.assertEqual(params, (access.o, "Sam"))

    def test_complete_matrix_keeps_existing_role_caps_and_never_inserts(self):
        areas = ["actions", "docs", "module", "qa"]
        access = access_with(target(), Mock(fetchall=Mock(return_value=[{"area": a} for a in areas])),
                             Mock(rowcount=1), Mock(rowcount=4))
        self.assertIs(access.platform("membership", Input(target="Sam", role="viewer", active=True)), True)
        writes = access.c.execute.call_args_list[2:]
        self.assertEqual(writes[0].args[1], (True, "viewer", access.o, "Sam"))
        self.assertEqual(writes[1].args[1], (1, access.o, "Sam"))
        self.assertTrue(all(call.args[0].startswith("update ") for call in writes))

    def test_disabling_remains_possible_without_complete_permission_matrix(self):
        access = access_with(target(), Mock(rowcount=1), Mock(rowcount=3))
        self.assertIs(access.platform("membership", Input(target="Sam", role="admin", active=False)), True)
        self.assertEqual(access.c.execute.call_count, 3)
        self.assertEqual(access.c.execute.call_args_list[1].args[1], (False, "admin", access.o, "Sam"))
        self.assertEqual(access.c.execute.call_args_list[2].args[1], (3, access.o, "Sam"))

    def test_missing_membership_update_fails_before_permission_cap_write(self):
        access = access_with(target(), Mock(rowcount=0))
        with self.assertRaises(HTTPException) as failure:
            access.platform("membership", Input(target="Sam", role="admin", active=False))
        self.assertEqual(failure.exception.status_code, 409)
        self.assertEqual(access.c.execute.call_count, 2)
