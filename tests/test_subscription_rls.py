import unittest
from contextlib import closing

from opsrove_fixture import fixture
from psycopg import errors

from backend.app.core.db import RUNTIME, migrate, root

ROLLBACK = root / "docs/stage_05_rollback.sql"


def tenant(db, org):
    db.execute("select set_config('opsrove.subscription_tenant', %s, true)", (org,))


def operator_scope(db, mode, target=""):
    db.execute(
        """select set_config('opsrove.subscription_operator', %s, true),
                  set_config('opsrove.subscription_target', %s, true)""",
        (mode, target),
    )


def subscriptions(db):
    return db.execute(
        "select org, module, active from subscriptions order by org,module"
    ).fetchall()


def entitlement_orgs(db):
    return [
        row["org"] for row in db.execute("select org from entitlements order by org")
    ]


class SubscriptionRls(unittest.TestCase):
    def setUp(self):
        self.admin, self.runtime, _ = self.enterContext(fixture())
        self.admin.execute("insert into orgs(id) values ('Empty')")
        self.admin.execute("insert into modules(id) values ('fixture')")
        self.admin.execute("insert into plans values ('fixture','free',0)")
        self.admin.execute(
            """insert into subscriptions(org,module,plan)
               values ('Cedar','knowledge','free'),('Delta','knowledge','free'),
                      ('Delta','fixture','free')"""
        )
        self.admin.execute(
            """insert into entitlements(org,module)
               values ('Cedar','knowledge'),('Delta','knowledge')"""
        )
        # Populate all four content tables so a failing policy can expose a row.
        for org in ("Cedar", "Delta"):
            doc = self.admin.execute(
                "insert into documents(org,name,body) values (%s,'policy.md','Fixture') returning id",
                (org,),
            ).fetchone()["id"]
            passage = self.admin.execute(
                "insert into passages(org,doc,quote) values (%s,%s,'Fixture') returning id",
                (org, doc),
            ).fetchone()["id"]
            citation = self.admin.execute(
                "insert into citations(org,passage) values (%s,%s) returning id",
                (org, passage),
            ).fetchone()["id"]
            self.admin.execute(
                "insert into actions(org,title,citation) values (%s,'Fixture',%s)",
                (org, citation),
            )
        self.admin.commit()

    def assert_hidden(self, db):
        self.assertEqual(subscriptions(db), [])
        self.assertEqual(entitlement_orgs(db), [])

    def assert_knowledge_hidden(self, db):
        for table in ("documents", "passages", "citations", "actions"):
            with self.subTest(table=table):
                # Table names are fixed fixture constants.
                self.assertEqual(
                    db.execute(f"select count(*) n from {table}").fetchone()["n"], 0
                )

    def test_tenant_reads_and_invalid_context(self):
        with self.runtime() as db:
            self.assertEqual(
                db.execute("select current_user as role").fetchone()["role"], RUNTIME
            )
            self.assert_hidden(db)
            db.execute("select set_config('opsrove.tenant_id', 'Cedar', true)")
            self.assert_hidden(db)
            for context in ("", "Cedar,Delta", "Cedar ", "Unknown"):
                with self.subTest(context=context):
                    tenant(db, context)
                    self.assert_hidden(db)
        for org in ("Cedar", "Delta"):
            with self.runtime() as db:
                tenant(db, org)
                self.assertEqual({row["org"] for row in subscriptions(db)}, {org})
                self.assertEqual(entitlement_orgs(db), [org])
                self.assert_knowledge_hidden(db)

    def test_insert_and_modify_boundaries(self):
        with self.runtime() as db:
            with (
                self.assertRaisesRegex(
                    errors.InsufficientPrivilege, "row-level security"
                ),
                db.transaction(),
            ):
                db.execute(
                    "insert into subscriptions(org,module,plan) values ('Empty','knowledge','free')"
                )
            tenant(db, "Cedar")
            for statement in (
                "insert into subscriptions(org,module,plan) values ('Delta','knowledge','free') on conflict do nothing",
                "insert into entitlements(org,module) values ('Delta','knowledge') on conflict do nothing",
                "insert into subscriptions(org,module,plan) values ('Cedar','fixture','free')",
            ):
                with (
                    self.subTest(statement=statement),
                    self.assertRaisesRegex(
                        errors.InsufficientPrivilege, "row-level security"
                    ),
                    db.transaction(),
                ):
                    db.execute(statement)
            self.assertEqual(
                db.execute("update subscriptions set active=false").rowcount, 0
            )
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("update subscriptions set org='Empty' where org='Cedar'")
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("update entitlements set org='Delta' where org='Cedar'")
            tenant(db, "Empty")
            with self.assertRaises(errors.ForeignKeyViolation), db.transaction():
                db.execute(
                    "insert into entitlements(org,module) values ('Empty','knowledge')"
                )

    def test_operator_scopes_and_content_boundaries(self):
        with self.runtime() as db:
            for mode, target in (
                ("target", ""),
                ("target", "Unknown"),
                ("invalid", "Cedar"),
                ("overview", "Cedar"),
            ):
                operator_scope(db, mode, target)
                self.assert_hidden(db)
            operator_scope(db, "overview")
            self.assertEqual(
                [(row["org"], row["module"]) for row in subscriptions(db)],
                [("Cedar", "knowledge"), ("Delta", "knowledge")],
            )
            self.assertEqual(entitlement_orgs(db), [])
            self.assert_knowledge_hidden(db)
            self.assertEqual(
                db.execute("update subscriptions set active=false").rowcount, 0
            )
            operator_scope(db, "target", "Delta")
            self.assertEqual(
                [(r["org"], r["module"]) for r in subscriptions(db)],
                [("Delta", "knowledge")],
            )
            self.assertEqual(entitlement_orgs(db), [])
            self.assert_knowledge_hidden(db)
            self.assertEqual(
                db.execute("update subscriptions set active=false").rowcount, 1
            )
            with (
                self.assertRaisesRegex(
                    errors.InsufficientPrivilege, "row-level security"
                ),
                db.transaction(),
            ):
                db.execute(
                    "insert into subscriptions(org,module,plan) values ('Empty','knowledge','free')"
                )
            with (
                self.assertRaisesRegex(
                    errors.InsufficientPrivilege, "row-level security"
                ),
                db.transaction(),
            ):
                db.execute(
                    "insert into entitlements(org,module) values ('Delta','knowledge') on conflict do nothing"
                )
            tenant(db, "Cedar")
            self.assert_hidden(db)
        self.assertEqual(
            [(r["org"], r["module"], r["active"]) for r in subscriptions(self.admin)],
            [
                ("Cedar", "knowledge", True),
                ("Delta", "fixture", True),
                ("Delta", "knowledge", False),
            ],
        )

    def test_operator_with_check_rejects_ownership_move(self):
        # Fixture-only grant isolates the policy check from the normal column privilege denial.
        self.admin.execute("grant update (org) on subscriptions to opsrove_runtime")
        self.admin.commit()
        with self.runtime() as db:
            operator_scope(db, "target", "Cedar")
            with (
                self.assertRaisesRegex(
                    errors.InsufficientPrivilege, "row-level security"
                ),
                db.transaction(),
            ):
                db.execute("update subscriptions set org='Empty' where org='Cedar'")

    def test_transaction_end_clears_tenant_and_operator_context(self):
        with closing(self.runtime()) as db:
            db.commit()
            with db.transaction():
                tenant(db, "Cedar")
                self.assertEqual(entitlement_orgs(db), ["Cedar"])
            with db.transaction():
                self.assert_hidden(db)
                operator_scope(db, "overview")
                self.assertEqual(len(subscriptions(db)), 2)
            with db.transaction(force_rollback=True):
                self.assert_hidden(db)
                operator_scope(db, "target", "Delta")
                self.assertEqual(
                    db.execute("update subscriptions set active=false").rowcount, 1
                )
            with self.assertRaises(errors.DivisionByZero), db.transaction():
                self.assert_hidden(db)
                tenant(db, "Delta")
                self.assertEqual(entitlement_orgs(db), ["Delta"])
                db.execute("select 1/0")
            with self.assertRaises(errors.DivisionByZero), db.transaction():
                self.assert_hidden(db)
                operator_scope(db, "target", "Cedar")
                self.assertEqual(len(subscriptions(db)), 1)
                db.execute("select 1/0")
            with db.transaction():
                self.assert_hidden(db)
                operator_scope(db, "overview")
                self.assertTrue(all(r["active"] for r in subscriptions(db)))

    def test_populated_rollback_and_replay(self):
        def snapshot():
            return (
                self.admin.execute(
                    "select * from subscriptions order by org,module"
                ).fetchall(),
                self.admin.execute(
                    "select * from entitlements order by org,module"
                ).fetchall(),
            )

        before = snapshot()
        self.admin.execute(ROLLBACK.read_text(encoding="utf-8-sig"))
        self.admin.commit()
        with self.runtime() as db:
            self.assertEqual(len(subscriptions(db)), 3)
            self.assertEqual(entitlement_orgs(db), ["Cedar", "Delta"])
            self.assert_knowledge_hidden(db)
        migrate(self.admin)
        self.admin.commit()
        migrate(self.admin)
        self.assertEqual(snapshot(), before)
        self.assertEqual(
            self.admin.execute(
                "select count(*) n from migrations where id='005_subscription_rls.sql'"
            ).fetchone()["n"],
            1,
        )
        self.admin.commit()
        with self.runtime() as db:
            self.assert_hidden(db)
