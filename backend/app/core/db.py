import os
import secrets
import socket
import subprocess
import sys
from pathlib import Path

import psycopg
from fastapi import HTTPException
from psycopg import sql
from psycopg.rows import dict_row

root = Path(__file__).resolve().parents[3]
data = root / ".cluster"
secret = root / ".password"
operator = os.getenv("OPS_OPERATOR", "Control")
ADMIN = "opsrove_schema_admin"
RUNTIME = "opsrove_runtime"
APP_DB = "postgres"
APP_SCHEMA = "opsrove_app"
TEST_DB = "opsrove_verify"
ROLE_FILES = {
    ADMIN: root / ".password.schema_admin",
    RUNTIME: root / ".password.runtime",
}


def check(ok, status=403, message="Access denied"):
    if not ok:
        raise HTTPException(status, message)


def _open(role, password_file, database):
    try:
        c = psycopg.connect(
            host="127.0.0.1",
            port=55489,
            user=role,
            dbname=database,
            password=password_file.read_text(encoding="ascii").strip(),
            sslmode="disable",
            row_factory=dict_row,
            connect_timeout=4,
        )
    except (OSError, psycopg.OperationalError):
        raise RuntimeError(
            f"Connect to the local cluster as {role} failed. Check the cluster and role credential file."
        ) from None
    if not c.pgconn.used_password:
        c.close()
        raise RuntimeError("Expected password authentication")
    return c


def _role_connection(
    role, database=APP_DB, schema=APP_SCHEMA, *, connection_factory=None
):
    """Prepare the role connection before handing it to the caller.

    An injected factory supplies a fresh runtime connection with dictionary rows.
    The caller still owns the connection context.
    """
    if connection_factory is None:
        c = _open(role, ROLE_FILES[role], database)
    else:
        if role != RUNTIME:
            raise ValueError("An injected connection requires the runtime role")
        c = connection_factory()
    try:
        if connection_factory is not None:
            if c.autocommit:
                raise RuntimeError("Expected a connection with autocommit disabled")
            if not c.pgconn.used_password:
                raise RuntimeError("Expected password authentication")
        c.execute(
            sql.SQL("set search_path to {}, pg_temp").format(sql.Identifier(schema))
        )
        verified = c.execute(
            """select 1 from pg_namespace where nspname=current_schema()
            and nspowner=(select oid from pg_roles where rolname=%s)""",
            (ADMIN,),
        ).fetchone()
        if not verified:
            raise RuntimeError("Expected an OpsRove schema owned by the migration role")
        return c
    except BaseException:
        c.close()
        raise


def connect():
    """FastAPI always authenticates as the restricted role."""
    return _role_connection(RUNTIME)


def connect_admin():
    return _role_connection(ADMIN)


def bootstrap_connection():
    c = _open("opsrove", secret, APP_DB)
    try:
        settings = c.execute(
            "select current_setting('data_directory') path, current_setting('listen_addresses') listener"
        ).fetchone()
        if (
            Path(settings["path"]).resolve() != data.resolve()
            or settings["listener"] != "127.0.0.1"
        ):
            raise RuntimeError("Unexpected PostgreSQL cluster or listener")
        return c
    except BaseException:
        c.close()
        raise


def migrate(c):
    c.execute("create table if not exists migrations(id text primary key)")
    for path in sorted((root / "backend/migrations").glob("*.sql")):
        if c.execute(
            "insert into migrations values(%s) on conflict do nothing returning id",
            (path.name,),
        ).fetchone():
            c.execute(path.read_text(encoding="utf-8-sig"))
    if c.execute("select 1 from staff where person=%s", (operator,)).fetchone():
        raise ValueError("Operator must be separate")
    c.execute("insert into users(id) values(%s) on conflict do nothing", (operator,))


def run(name, *args):
    subprocess.run([root / "pgsql/bin" / (name + ".exe"), *args], check=True, cwd=root)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "init":
        with secret.open("x") as f:
            f.write(secrets.token_urlsafe(32))
        run(
            "initdb",
            "-D",
            data,
            "-U",
            "opsrove",
            "-A",
            "scram-sha-256",
            "--pwfile=" + str(secret),
            "--encoding=UTF8",
            "--locale=C",
            "--no-sync",
        )
        with (data / "postgresql.conf").open("a") as f:
            f.write(
                "\nlisten_addresses='127.0.0.1'\nport=55489\nshared_buffers='16MB'\nmax_connections=15\n"
            )
    elif cmd == "start":
        with socket.socket() as s:
            s.bind(("127.0.0.1", 55489))
        run("pg_ctl", "-D", data, "-l", root / "postgres.log", "-w", "start")
    elif cmd == "stop":
        run("pg_ctl", "-D", data, "-w", "stop")
    elif cmd == "migrate":
        with connect_admin() as c:
            migrate(c)
