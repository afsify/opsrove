import unittest
from contextlib import closing

from opsrove_fixture import fixture
from psycopg import errors, sql

from backend.app.core.db import RUNTIME, migrate, root

TABLES = ("documents", "passages", "citations", "actions")


def set_tenant(db, org):
    db.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))


def visible_orgs(db, table):
    return [
        row["org"]
        for row in db.execute(
            sql.SQL("select org from {} order by org, id").format(sql.Identifier(table))
        )
    ]


class KnowledgeRls(unittest.TestCase):
    def setUp(self):
        self.admin, self.runtime, _ = self.enterContext(fixture())
        self.ids = {}
        for org, person in (("Cedar", "Mira"), ("Delta", "Nila")):
            document = self.admin.execute(
                "insert into documents(org,name,body) values(%s,'policy.md',%s) returning id",
                (org, f"Synthetic policy for {org}"),
            ).fetchone()["id"]
            passage = self.admin.execute(
                "insert into passages(org,doc,quote) values(%s,%s,'Dispatch deadline: 15:30 IST.') returning id",
                (org, document),
            ).fetchone()["id"]
            citation = self.admin.execute(
                "insert into citations(org,passage) values(%s,%s) returning id",
                (org, passage),
            ).fetchone()["id"]
            action = self.admin.execute(
                "insert into actions(org,title,assignee,citation) values(%s,'Practice',%s,%s) returning id",
                (org, person, citation),
            ).fetchone()["id"]
            self.ids[org] = document, passage, citation, action
        self.admin.commit()

    def assert_visible(self, db, orgs):
        for table in TABLES:
            with self.subTest(table=table):
                self.assertEqual(visible_orgs(db, table), orgs)

    def test_reads_and_invalid_context(self):
        with self.runtime() as db:
            self.assertEqual(
                db.execute("select current_user as name").fetchone()["name"], RUNTIME
            )
            self.assert_visible(db, [])
            for malformed in ("", "Cedar ", "Cedar,Delta", "Unknown"):
                with self.subTest(context=malformed):
                    set_tenant(db, malformed)
                    self.assert_visible(db, [])
        for org in ("Cedar", "Delta"):
            with self.runtime() as db:
                set_tenant(db, org)
                self.assert_visible(db, [org])
        self.assert_visible(self.admin, ["Cedar", "Delta"])

    def test_cross_tenant_inserts_and_ownership_changes(self):
        document, passage, citation, _ = self.ids["Delta"]
        inserts = (
            ("insert into documents(org,name) values ('Delta','Denied')", ()),
            ("insert into passages(org,doc) values ('Delta',%s)", (document,)),
            (
                "insert into citations(org,passage) values ('Delta',%s) on conflict (org,passage) do nothing",
                (passage,),
            ),
            ("insert into actions(org,citation) values ('Delta',%s)", (citation,)),
        )
        with self.runtime() as db:
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute(
                    "insert into documents(org,name) values ('Cedar','No context')"
                )
            set_tenant(db, "Cedar")
            for statement, params in inserts:
                with (
                    self.subTest(statement=statement),
                    self.assertRaisesRegex(
                        errors.InsufficientPrivilege, "row-level security"
                    ),
                    db.transaction(),
                ):
                    db.execute(statement, params)
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute("update actions set org='Delta',assignee=null,citation=null")

        # Temporarily allow this column only in the isolated fixture to exercise WITH CHECK itself.
        self.admin.execute("grant update (org) on actions to opsrove_runtime")
        self.admin.commit()
        with self.runtime() as db:
            set_tenant(db, "Cedar")
            with (
                self.assertRaisesRegex(
                    errors.InsufficientPrivilege, "row-level security"
                ),
                db.transaction(),
            ):
                db.execute("update actions set org='Delta',assignee=null,citation=null")

    def test_cross_tenant_updates_and_deletes_are_invisible(self):
        with self.runtime() as db:
            set_tenant(db, "Cedar")
            for statement in (
                "update actions set title='Denied' where org='Delta'",
                "update citations set passage=passage where org='Delta'",
                "delete from documents where org='Delta'",
                "delete from actions where org='Delta'",
            ):
                with self.subTest(statement=statement):
                    self.assertEqual(db.execute(statement).rowcount, 0)
        self.assert_visible(self.admin, ["Cedar", "Delta"])

    def test_relationships_require_matching_tenants(self):
        document, passage, citation, _ = self.ids["Delta"]
        with self.runtime() as db:
            set_tenant(db, "Cedar")
            for statement, params in (
                ("insert into passages(org,doc) values ('Cedar',%s)", (document,)),
                ("insert into citations(org,passage) values ('Cedar',%s)", (passage,)),
                ("insert into actions(org,citation) values ('Cedar',%s)", (citation,)),
                ("update actions set citation=%s where org='Cedar'", (citation,)),
                ("insert into actions(org,assignee) values ('Cedar','Nila')", ()),
            ):
                with (
                    self.subTest(statement=statement),
                    self.assertRaises(errors.ForeignKeyViolation),
                    db.transaction(),
                ):
                    db.execute(statement, params)

    def test_commit_rollback_and_exception_clear_reused_connection(self):
        with closing(self.runtime()) as db:
            db.commit()  # Finish the connection setup transaction before testing reuse.
            with db.transaction():
                set_tenant(db, "Cedar")
                self.assert_visible(db, ["Cedar"])
            with db.transaction():
                self.assert_visible(db, [])
            with db.transaction(force_rollback=True):
                set_tenant(db, "Delta")
                self.assert_visible(db, ["Delta"])
            with db.transaction():
                self.assert_visible(db, [])
            with self.assertRaises(errors.DivisionByZero), db.transaction():
                set_tenant(db, "Cedar")
                db.execute("select 1/0")
            with db.transaction():
                self.assert_visible(db, [])
                set_tenant(db, "Delta")
                self.assert_visible(db, ["Delta"])

    def test_runtime_cannot_change_or_bypass_policies(self):
        with self.runtime() as db:
            for statement in (
                "alter table documents disable row level security",
                "drop policy knowledge_tenant on documents",
                "set role opsrove_schema_admin",
            ):
                with (
                    self.subTest(statement=statement),
                    self.assertRaises(errors.InsufficientPrivilege),
                    db.transaction(),
                ):
                    db.execute(statement)
            set_tenant(db, "Cedar")
            db.execute("set local row_security = off")
            with (
                self.assertRaisesRegex(
                    errors.InsufficientPrivilege, "row-level security"
                ),
                db.transaction(),
            ):
                db.execute("select * from documents")

    def test_populated_rollback_and_reapply_preserve_content(self):
        def snapshot():
            return [
                self.admin.execute(
                    sql.SQL("select * from {} order by org, id").format(
                        sql.Identifier(table)
                    )
                ).fetchall()
                for table in TABLES
            ]

        expected = snapshot()
        self.admin.execute(
            (root / "docs/stage_05_rollback.sql").read_text(encoding="utf-8-sig")
        )
        self.admin.execute(
            (root / "docs/stage_04_rollback.sql").read_text(encoding="utf-8-sig")
        )
        self.admin.commit()
        with self.runtime() as db:
            self.assert_visible(db, ["Cedar", "Delta"])
        migrate(self.admin)
        self.admin.commit()
        migrate(self.admin)
        self.assertEqual(snapshot(), expected)
        self.assertEqual(
            self.admin.execute(
                "select count(*) as count from migrations where id='004_knowledge_rls.sql'"
            ).fetchone()["count"],
            1,
        )
        self.admin.commit()
        with self.runtime() as db:
            self.assert_visible(db, [])
            set_tenant(db, "Delta")
            self.assert_visible(db, ["Delta"])
