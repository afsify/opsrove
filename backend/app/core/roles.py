"""Provision roles and transfer only the known OpsRove application objects."""

import csv
import secrets
import subprocess

from psycopg import sql

from .db import (
    ADMIN,
    APP_DB,
    APP_SCHEMA,
    ROLE_FILES,
    RUNTIME,
    TEST_DB,
    _open,
    bootstrap_connection,
)

TABLES = (
    "actions",
    "audit",
    "citations",
    "credentials",
    "documents",
    "entitlements",
    "login_window",
    "migrations",
    "modules",
    "orgs",
    "passages",
    "permissions",
    "plans",
    "sessions",
    "staff",
    "subscriptions",
    "usage",
    "users",
)
ROLE_FLAGS = (
    "rolsuper",
    "rolinherit",
    "rolcreaterole",
    "rolcreatedb",
    "rolreplication",
    "rolbypassrls",
)


def protect_password_file(path):
    # Inherit no workspace read grants for these generated Windows secrets.
    identity = subprocess.check_output(
        ["whoami.exe", "/user", "/fo", "csv", "/nh"], text=True
    )
    sid = next(csv.reader(identity.splitlines()))[1]
    subprocess.run(
        ["icacls.exe", str(path), "/inheritance:r", "/grant:r", f"*{sid}:(F)"],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def provision_role(c, role, existing):
    if existing:
        if (
            any(existing[flag] for flag in ROLE_FLAGS)
            or not existing["rolcanlogin"]
            or c.execute(
                "select 1 from pg_auth_members where member=%s or roleid=%s",
                (existing["oid"], existing["oid"]),
            ).fetchone()
        ):
            raise RuntimeError(f"Unexpected privileges for {role}")
    else:
        c.execute(
            sql.SQL(
                "create role {} login noinherit nosuperuser nocreaterole nocreatedb noreplication nobypassrls"
            ).format(sql.Identifier(role))
        )
    path = ROLE_FILES[role]
    if not path.exists():
        path.touch(exist_ok=False)
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Expected a local credential file for {role}")
    protect_password_file(path)
    if path.stat().st_size == 0:
        path.write_text(secrets.token_urlsafe(32), encoding="ascii")
    password = path.read_text(encoding="ascii").strip()
    if len(password) < 32:
        raise RuntimeError(f"Invalid credential file for {role}")
    # Send a SCRAM verifier, never a raw password in SQL.
    verifier = c.pgconn.encrypt_password(
        password.encode(), role.encode(), b"scram-sha-256"
    )
    c.execute(
        sql.SQL("alter role {} password {}").format(
            sql.Identifier(role), sql.Literal(verifier.decode())
        )
    )


def prepare(c):
    c.execute("select pg_advisory_xact_lock(584550489)")
    owners = {
        row["datname"]: row["owner"]
        for row in c.execute(
            "select datname, pg_get_userbyid(datdba) owner from pg_database"
        )
    }
    if (
        set(owners) - {APP_DB, TEST_DB, "template0", "template1"}
        or owners.get(APP_DB) != "opsrove"
    ):
        raise RuntimeError("Cluster is not the dedicated OpsRove cluster")
    if TEST_DB in owners and owners[TEST_DB] != ADMIN:
        raise RuntimeError("Unexpected owner of the verification database")
    roles = {
        row["rolname"]: row
        for row in c.execute("select * from pg_roles where rolname !~ '^pg_'")
    }
    if set(roles) - {"opsrove", ADMIN, RUNTIME}:
        raise RuntimeError("Unexpected local PostgreSQL roles")
    for role in (ADMIN, RUNTIME):
        provision_role(c, role, roles.get(role))

    schema, admin, runtime = map(sql.Identifier, (APP_SCHEMA, ADMIN, RUNTIME))
    existing = c.execute(
        "select pg_get_userbyid(nspowner) owner from pg_namespace where nspname=%s",
        (APP_SCHEMA,),
    ).fetchone()
    if existing and existing["owner"] != ADMIN:
        raise RuntimeError("Unexpected owner of the application schema")
    tables = {
        row["relname"]
        for row in c.execute(
            "select relname from pg_class where relnamespace='public'::regnamespace and relkind='r'"
        )
    }
    if tables and (existing or tables != set(TABLES)):
        raise RuntimeError("Unexpected tables in public. Refusing to move them")
    c.execute(
        sql.SQL("create schema if not exists {} authorization {}").format(schema, admin)
    )
    c.execute(sql.SQL("revoke all on schema {} from public").format(schema))
    c.execute(sql.SQL("grant usage on schema {} to {}").format(schema, runtime))
    if tables:
        for name in TABLES:
            table = sql.Identifier(name)
            c.execute(
                sql.SQL("alter table public.{} set schema {}").format(table, schema)
            )
            c.execute(
                sql.SQL("alter table {}.{} owner to {}").format(schema, table, admin)
            )
        c.execute(
            sql.SQL("alter function public.revoke_disabled() set schema {}").format(
                schema
            )
        )
        c.execute(
            sql.SQL("alter function {}.revoke_disabled() owner to {}").format(
                schema, admin
            )
        )
    return TEST_DB in owners


def configure():
    # Role and application ownership changes commit together.
    with bootstrap_connection() as c:
        c.execute("set local log_statement='none'")
        c.execute("set local log_min_error_statement='panic'")
        test_exists = prepare(c)
    if not test_exists:
        # CREATE DATABASE requires autocommit. A retry can resume at this step.
        with bootstrap_connection() as c:
            c.commit()
            c.autocommit = True
            c.execute(
                sql.SQL("create database {} owner {}").format(
                    sql.Identifier(TEST_DB), sql.Identifier(ADMIN)
                )
            )

    with _open(ADMIN, ROLE_FILES[ADMIN], TEST_DB) as c:
        database, runtime = map(sql.Identifier, (TEST_DB, RUNTIME))
        c.execute(sql.SQL("revoke all on database {} from public").format(database))
        c.execute(
            sql.SQL("grant connect on database {} to {}").format(database, runtime)
        )
        c.execute("revoke all on schema public from public")


if __name__ == "__main__":
    configure()
