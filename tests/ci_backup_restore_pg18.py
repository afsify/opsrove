"""Disposable PostgreSQL logical backup/restore of fictional operational data.

No application database is copied. New CI-owned databases contain no
credentials or sessions, no external artifact is produced, and no provider
backup or production disaster-recovery claim is made.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import subprocess
import tempfile

import psycopg
from psycopg import sql
from psycopg.errors import InsufficientPrivilege
from psycopg.rows import dict_row
from fastapi import HTTPException

from backend.app.core import db
from backend.app.platform.access import Access, Input
from backend.app.modules.knowledge.service import knowledge, upload

SOURCE = "opsrove_backup_source"
RESTORED = "opsrove_backup_restored"
SCHEMA = "opsrove_app"
TABLES = {
    "migrations": "id",
    "users": "id",
    "orgs": "id",
    "staff": "org,person",
    "modules": "id",
    "plans": "module,id",
    "subscriptions": "org,module",
    "entitlements": "org,module",
    "permissions": "org,person,module,area",
    "documents": "org,id",
    "passages": "org,id",
    "citations": "org,id",
    "actions": "org,id",
    "usage": "org,operation",
    "audit": "at,actor,org,operation",
    "login_window": "singleton",
}
QUESTION = "What is the relay pickup deadline?"
FIXTURES = {
    "Cedar": ("Mira", "Fictional Backup Cedar.md", "The relay pickup deadline is 07:35."),
    "Delta": ("Nila", "Fictional Backup Delta.md", "The relay pickup deadline is 16:20."),
}


def check_backup_restore(bootstrap, attest, bin_dir, port, ca, passwords):
    assert os.getenv("GITHUB_ACTIONS") == "true" and os.getuid() != 0
    assert SOURCE != db.TEST_DB and RESTORED != db.TEST_DB
    assert SOURCE != RESTORED
    created = []

    @contextmanager
    def connect(database, role):
        assert database in (SOURCE, RESTORED) and role in (db.ADMIN, db.RUNTIME)
        with psycopg.connect(
            host="127.0.0.1", hostaddr="127.0.0.1", port=port, dbname=database,
            user=role, password=passwords[role], sslmode="verify-full",
            sslrootcert=str(ca), sslcertmode="disable", gssencmode="disable",
            require_auth="scram-sha-256", connect_timeout=4, row_factory=dict_row,
            options="-c search_path=opsrove_app,pg_temp -c statement_timeout=10000",
        ) as conn:
            identity = conn.execute(
                "select current_database() as db,current_user as role,current_schema() as schema,"
                "host(inet_server_addr()) as host,inet_server_port() as port,"
                "(select pg_get_userbyid(datdba) from pg_database where datname=current_database()) as owner"
            ).fetchone()
            assert identity == {"db": database, "role": role, "schema": SCHEMA,
                                "host": "127.0.0.1", "port": port, "owner": db.ADMIN}
            assert conn.pgconn.ssl_in_use and conn.pgconn.used_password
            yield conn

    def create_database(name):
        assert name in (SOURCE, RESTORED)
        with bootstrap("postgres") as c:
            attest(c, "postgres", "opsrove")
            assert c.execute("select 1 from pg_database where datname=%s", (name,)).fetchone() is None
            c.execute(sql.SQL("create database {} owner {} template template0").format(
                sql.Identifier(name), sql.Identifier(db.ADMIN)))
            created.append(name)
            c.execute(sql.SQL("revoke all on database {} from public").format(sql.Identifier(name)))
            c.execute(sql.SQL("grant connect on database {} to {}").format(
                sql.Identifier(name), sql.Identifier(db.RUNTIME)))
        with bootstrap(name) as c:
            attest(c, name, db.ADMIN)
            c.execute("revoke all on schema public from public")
            if name == SOURCE:
                c.execute("create schema opsrove_app authorization opsrove_schema_admin")
                c.execute("revoke all on schema opsrove_app from public")
                c.execute("grant usage on schema opsrove_app to opsrove_runtime")

    def snapshot(database):
        with connect(database, db.ADMIN) as c:
            assert c.execute("select count(*) n from credentials").fetchone()["n"] == 0
            assert c.execute("select count(*) n from sessions").fetchone()["n"] == 0
            rows = {table: c.execute(sql.SQL("select * from {} order by ").format(sql.Identifier(table))
                        + sql.SQL(",").join(sql.Identifier(key) for key in keys.split(","))).fetchall()
                    for table, keys in TABLES.items()}
            policies = c.execute(
                "select tablename,policyname,permissive,roles,cmd,qual,with_check "
                "from pg_policies where schemaname=%s order by tablename,policyname", (SCHEMA,)
            ).fetchall()
            assert policies
            return rows, policies

    def account_fixture(c, org, actor, operation):
        c.execute(
            "insert into usage(org,operation) values(%s,%s) on conflict(org,operation) do update set total=usage.total+1",
            (org, operation),
        )
        c.execute("insert into audit(actor,org,operation) values(%s,%s,%s)", (actor, org, operation))

    def populate():
        ids = {}
        with connect(SOURCE, db.ADMIN) as admin:
            db.migrate(admin)
        for org, (actor, name, quote) in FIXTURES.items():
            with connect(SOURCE, db.RUNTIME) as c:
                access = Access(c, actor, org)
                assert access.role == "owner" and not access.live
                assert access.platform("activate", Input(consent=True)) is True
                account_fixture(c, org, actor, "activate")
            with connect(SOURCE, db.RUNTIME) as c:
                access = Access(c, actor, org)
                assert access.live
                access.bind_knowledge_tenant()
                document = upload(access, name, ("# Current\n" + quote + "\n").encode())["id"]
                answer = knowledge(access, "ask", Input(question=QUESTION))
                citation = answer["citation"]
                assert answer["answer"] == f"{quote} [{citation}]"
                action = knowledge(access, "save", Input(
                    title="Fictional recovery action", description="Review the fictional relay procedure",
                    assignee=actor, citation=citation, status="open",
                ))["id"]
                for op in ("upload", "ask", "save"):
                    account_fixture(c, org, actor, op)
                ids[org] = (document, citation, action)
        return ids

    def run_archive(directory):
        archive = directory / "fictional-opsrove.dump"
        passfile = directory / "fictional-db.pgpass"
        # Existing ephemeral CI credentials are confined to the tool process's
        # private temporary passfile; never command args, output or archive.
        secret = passwords[db.ADMIN]
        assert not any(ch in secret for ch in ":\\\r\n")
        passfile.write_text(
            "".join(f"127.0.0.1:{port}:{name}:{db.ADMIN}:{secret}\n" for name in (SOURCE, RESTORED)),
            encoding="ascii",
        )
        passfile.chmod(0o600)
        env = {
            "PATH": os.environ["PATH"], "LC_ALL": "C",
            "PGPASSFILE": str(passfile), "PGSSLMODE": "verify-full", "PGSSLROOTCERT": str(ca),
            "PGGSSENCMODE": "disable", "PGSSLCERTMODE": "disable", "PGREQUIREAUTH": "scram-sha-256",
            "PGCONNECT_TIMEOUT": "4", "PGHOSTADDR": "127.0.0.1",
        }
        base = ["--host=127.0.0.1", f"--port={port}", f"--username={db.ADMIN}", "--no-password"]

        def invoke(program, args):
            binary = bin_dir / program
            version = subprocess.run([binary, "--version"], check=True, capture_output=True, text=True, timeout=5)
            assert version.stdout.strip().endswith(" 18.3")
            subprocess.run([binary, *base, *args], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=45)

        try:
            invoke("pg_dump", [f"--dbname={SOURCE}", "--format=custom", f"--schema={SCHEMA}",
                               "--no-owner", f"--file={archive}"])
            assert archive.is_file() and archive.stat().st_size > 0
            assert stat.S_IMODE(archive.stat().st_mode) & 0o077 == 0
            invoke("pg_restore", [f"--dbname={RESTORED}", "--exit-on-error", "--single-transaction",
                                  "--no-owner", str(archive)])
        finally:
            passfile.unlink(missing_ok=True)
            archive.unlink(missing_ok=True)

    def verify_runtime(ids, frozen):
        # Actual restored runtime role retains RLS and column-level denial.
        with connect(RESTORED, db.RUNTIME) as c:
            for table in ("documents", "passages", "citations", "actions"):
                assert c.execute(sql.SQL("select count(*) n from {}").format(sql.Identifier(table))).fetchone()["n"] == 0
            assert c.execute(
                "select has_table_privilege(current_user,'credentials','INSERT') as credential_insert,"
                "has_column_privilege(current_user,'sessions','expires','UPDATE') as expiry_update"
            ).fetchone() == {"credential_insert": False, "expiry_update": False}

        for org, (actor, name, quote) in FIXTURES.items():
            foreign = "Delta" if org == "Cedar" else "Cedar"
            document, citation, action = ids[org]
            with connect(RESTORED, db.RUNTIME) as c:
                access = Access(c, actor, org)
                assert access.role == "owner" and access.live
                access.bind_knowledge_tenant()
                row = knowledge(access, "document", Input(id=document))
                assert (row["id"], row["org"], row["name"], row["body"], row["version"]) == (
                    document, org, name, "# Current\n" + quote + "\n", 1)
                result = knowledge(access, "ask", Input(question=QUESTION))
                assert result == {"answer": f"{quote} [{citation}]", "citation": citation}
                evidence = knowledge(access, "citation", Input(id=citation, include_context=True))
                assert (evidence["doc"], evidence["name"], evidence["quote"], evidence["first_line"],
                        evidence["last_line"]) == (document, name, quote, 2, 2)
                assert {"line": 2, "text": quote} in evidence["context"]
                saved = knowledge(access, "action", Input(id=action))
                assert (saved["id"], saved["org"], saved["citation"], saved["assignee"],
                        saved["status"]) == (action, org, citation, actor, "open")
                for op, foreign_id in zip(("document", "citation", "action"), ids[foreign]):
                    try:
                        knowledge(access, op, Input(id=foreign_id))
                    except HTTPException as error:
                        assert error.status_code == 404
                    else:
                        raise AssertionError("Foreign restored record was readable")
                # A runtime tenant cannot update another tenant action.
                assert c.execute("update actions set status=status where org=%s and id=%s",
                                 (foreign, ids[foreign][2])).rowcount == 0
            try:
                with connect(RESTORED, db.RUNTIME) as c:
                    access = Access(c, actor, org)
                    access.bind_knowledge_tenant()
                    c.execute("insert into documents(org,name,body) values(%s,%s,%s)",
                              (foreign, "Fictional denied restore write.md", "Fictional"))
            except InsufficientPrivilege:
                pass
            else:
                raise AssertionError("Foreign restored document write was accepted")

        # Restored identity sequences must allocate fresh IDs, not collide
        # with restored objects. Delete only the new synthetic probe.
        with connect(RESTORED, db.RUNTIME) as c:
            access = Access(c, "Mira", "Cedar")
            access.bind_knowledge_tenant()
            fresh = upload(access, "Fictional Backup Sequence.md", b"Fictional sequence control.")["id"]
            assert fresh > max(value[0] for value in ids.values())
            assert knowledge(access, "remove", Input(id=fresh)) == {"id": fresh}
        assert snapshot(RESTORED) == frozen, "Restored fixture changed after read/sequence checks"

    try:
        create_database(SOURCE)
        create_database(RESTORED)
        ids = populate()
        frozen = snapshot(SOURCE)
        print("Stage 55 checkpoint: fictional source populated credential-free", flush=True)
        with tempfile.TemporaryDirectory(prefix="opsrove-fictional-backup-", dir=os.environ["RUNNER_TEMP"]) as directory:
            path = Path(directory)
            run_archive(path)
            assert not list(path.iterdir())
        print("Stage 55 checkpoint: archive restored and temporary files removed", flush=True)
        restored = snapshot(RESTORED)
        assert restored == frozen, "Logical restore changed fixture/policy content"
        print("Stage 55 checkpoint: exact restored rows and policies match", flush=True)
        verify_runtime(ids, frozen)
        assert snapshot(SOURCE) == frozen, "Backup altered the source fixture"
        print("Stage 55 CI: disposable PostgreSQL logical backup/restore exact rows and RLS, no credential/session data, restored tenant answers/citations/actions and identity sequence passed", flush=True)
    finally:
        # Only databases created and attested by this function in the exact
        # disposable CI cluster are removed. No existing database is touched.
        for name in reversed(created):
            with bootstrap(name) as c:
                attest(c, name, db.ADMIN)
            with bootstrap("postgres") as c:
                attest(c, "postgres", "opsrove")
                c.execute(sql.SQL("drop database {}").format(sql.Identifier(name)))
