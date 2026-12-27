import unittest
from secrets import token_urlsafe

from opsrove_fixture import fixture
from psycopg import errors, sql

from backend.app.core.auth import provision
from backend.app.core.db import ADMIN, APP_SCHEMA, RUNTIME, connect, migrate


class Privileges(unittest.TestCase):
    def test_runtime_role_and_live_catalog(self):
        with connect() as db:
            row = db.execute(
                """select current_user as role, current_schema() as schema,
                pg_get_userbyid(datdba) as database_owner, rolsuper, rolinherit,
                rolcreaterole, rolcreatedb, rolreplication, rolbypassrls,
                has_schema_privilege(current_schema(), 'CREATE') as schema_create,
                has_database_privilege(current_database(), 'CREATE') as database_create,
                has_schema_privilege('public', 'CREATE') as public_create,
                pg_has_role(%s, 'MEMBER') as admin_member
                from pg_roles, pg_database where rolname=current_user and datname=current_database()""",
                (ADMIN,),
            ).fetchone()
            self.assertEqual(
                (row.pop("role"), row.pop("schema")), (RUNTIME, APP_SCHEMA)
            )
            self.assertNotEqual(row.pop("database_owner"), RUNTIME)
            self.assertFalse(any(row.values()))
            self.assertEqual(
                db.execute(
                    "select distinct pg_get_userbyid(relowner) owner from pg_class where relnamespace=current_schema()::regnamespace"
                ).fetchall(),
                [{"owner": ADMIN}],
            )
            self.assertFalse(
                db.execute(
                    "select has_table_privilege('audit','UPDATE,DELETE,TRUNCATE') or has_table_privilege('audit','SELECT WITH GRANT OPTION') bad"
                ).fetchone()["bad"]
            )

    def test_forbidden_statements_on_disposable_fixtures(self):
        with fixture() as (_, runtime, name):
            forbidden = [
                sql.SQL("create table {}.blocked (id integer)").format(
                    sql.Identifier(name)
                ),
                "alter table documents add column blocked text",
                "drop table documents cascade",
                "create schema opsrove_blocked",
                "set role opsrove_schema_admin",
                "set session authorization opsrove_schema_admin",
                "update audit set operation='blocked'",
                "delete from audit",
                "truncate audit",
                "insert into credentials(person,salt,verifier) select 'Mira',salt,verifier from credentials",
                "insert into migrations values ('blocked')",
            ]
            with runtime() as db:
                for statement in forbidden:
                    with (
                        self.subTest(statement=str(statement)),
                        self.assertRaises(errors.InsufficientPrivilege),
                        db.transaction(),
                    ):
                        db.execute(statement)
                # PostgreSQL can warn instead of throwing if the grantor lacks grant option.
                db.execute("grant select on audit to public")
                self.assertFalse(
                    db.execute(
                        """select exists(select 1 from pg_class c,
                    lateral aclexplode(c.relacl) a where c.oid='audit'::regclass
                    and a.grantee=0 and a.privilege_type='SELECT') granted"""
                    ).fetchone()["granted"]
                )

    def test_schema_admin_can_replay_migrations(self):
        with fixture() as (db, runtime, _):
            expected = [
                {"id": n}
                for n in (
                    "001.sql",
                    "002_credentials.sql",
                    "003_runtime_grants.sql",
                    "004_knowledge_rls.sql",
                    "005_subscription_rls.sql",
                )
            ]
            self.assertEqual(
                db.execute("select current_user as name").fetchone()["name"], ADMIN
            )
            db.execute(
                "insert into subscriptions(org,module,plan) values ('Cedar','knowledge','free')"
            )
            db.execute(
                "insert into entitlements(org,module) values ('Cedar','knowledge')"
            )
            db.execute(
                "insert into documents(org,name,body) values ('Cedar','fixture.txt','Synthetic data')"
            )
            db.execute(
                "insert into passages(org,doc,quote) select org,id,body from documents"
            )
            db.execute("insert into citations(org,passage) select org,id from passages")
            db.execute(
                "insert into actions(org,title,citation) select org,'Fixture',id from citations"
            )
            provision(db, "Mira", token_urlsafe(24))
            tables = (
                "users",
                "orgs",
                "staff",
                "credentials",
                "subscriptions",
                "entitlements",
                "documents",
                "passages",
                "citations",
                "actions",
            )

            def snapshot():
                return [
                    db.execute(
                        sql.SQL("select * from {} order by 1,2").format(
                            sql.Identifier(t)
                        )
                    ).fetchall()
                    for t in tables
                ]

            before = snapshot()
            migrate(db)
            self.assertTrue(
                snapshot() == before, "Migration replay changed fixture data"
            )
            self.assertEqual(
                db.execute("select id from migrations order by id").fetchall(), expected
            )
            db.execute("create table future_private(id integer)")
            db.commit()
            with runtime() as connection:
                self.assertFalse(
                    connection.execute(
                        "select has_table_privilege('future_private','SELECT,INSERT,UPDATE,DELETE') allowed"
                    ).fetchone()["allowed"]
                )
