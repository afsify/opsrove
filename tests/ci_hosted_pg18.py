"""Candidate for a fresh Ubuntu CI checkout of the reviewed fixture bundle.

Run only on a disposable non-root runner, with the verified PG 18.3 build's bin
directory as the sole argument. The CI job must verify the source archive hash
d95663fbbf3a80f81a9d98d895266bdcb74ba274bcc04ef6d76630a72dee016f
before building with OpenSSL. Install requirements.lock wheel-only on 3.15.2.
No local cluster, secret store, or CI artifact upload is needed.
"""

import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from backend.app.core import db


def qualify(bin_dir):
    if sys.platform != "linux" or os.getuid() == 0 or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Expected an unprivileged Linux CI job")
    admission_gate = os.getenv("OPS_CI_STAGE73_ADMISSION_BOUNDARY") == "1"
    if admission_gate and not all(os.getenv(flag) == "1" for flag in (
        "OPS_CI_STAGE70_FIXTURE_INVITATION", "OPS_CI_STAGE72_SEALED_REDEMPTION",
    )):
        raise RuntimeError("Application admission probe requires the sealed fixture")
    os.umask(0o077)
    for key in tuple(os.environ):
        if key.startswith("PG"):
            del os.environ[key]
    openssl = Path(shutil.which("openssl") or "").resolve(strict=True)
    if not openssl.is_file():
        raise RuntimeError("OpenSSL is required")

    def run(program, *args):
        result = subprocess.run(
            [program, *args], check=True, capture_output=True, text=True, timeout=40
        )
        return result.stdout

    def pg(program, *args):
        return run(bin_dir / program, *args)

    for command in ("initdb", "postgres", "pg_ctl", "pg_controldata"):
        if not pg(command, "--version").strip().endswith(" 18.3"):
            raise RuntimeError("Expected PostgreSQL 18.3 tools")
    port = 45489
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", port))
    passwords = {role: secrets.token_urlsafe(48) for role in ("opsrove", db.ADMIN, db.RUNTIME)}
    with tempfile.TemporaryDirectory(
        dir=db.root, prefix=".opsrove-ci-"
    ) as scratch:
        # IsolatedTarget requires this exact layout. The temporary parent still
        # owns cleanup if any step below fails.
        original = Path(scratch)
        target_dir = db.root / (".opsrove-qualification-" + secrets.token_hex(8))
        target_dir.mkdir(mode=0o700)
        data = target_dir / "data"
        started = False
        try:
            pwfile = target_dir / "bootstrap-input"
            try:
                pwfile.write_text(passwords["opsrove"] + "\n", encoding="ascii")
                pg("initdb", "-D", data, "-U", "opsrove", "--auth=scram-sha-256",
                   "--locale=C", "--encoding=UTF8", "--pwfile", pwfile)
            finally:
                pwfile.unlink(missing_ok=True)
            control = pg("pg_controldata", data)
            identifier = int(next(line.split(":")[1] for line in control.splitlines()
                                  if line.startswith("Database system identifier:")))
            ca = target_dir / "ca.crt"
            ca_key = original / "ca.key"
            leaf = data / "server.crt"
            key = data / "server.key"
            request = original / "server.csr"
            extensions = original / "server.ext"
            extensions.write_text(
                "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
                "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1,DNS:db.opsrove.test\n"
            )
            run(openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN=OpsRove ephemeral CI CA", "-keyout", ca_key, "-out", ca,
                "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                "-addext", "keyUsage=critical,keyCertSign")
            run(openssl, "req", "-new", "-newkey", "rsa:2048", "-nodes",
                "-subj", "/CN=OpsRove ephemeral CI", "-keyout", key, "-out", request)
            run(openssl, "x509", "-req", "-in", request, "-days", "1", "-CA", ca,
                "-CAkey", ca_key, "-CAcreateserial", "-extfile", extensions, "-out", leaf)
            ca_key.unlink()
            run(openssl, "verify", "-CAfile", ca, "-verify_ip", "127.0.0.1", leaf)
            (data / "pg_hba.conf").write_text("hostssl all all 127.0.0.1/32 scram-sha-256\n")
            started = True
            pg("pg_ctl", "-D", data, "-l", os.devnull, "-w", "-t", "15", "-o",
               f"-h 127.0.0.1 -p {port} -c ssl=on -c shared_buffers=16MB "
               "-c log_statement=none -c log_min_error_statement=panic", "start")

            def bootstrap(database):
                return psycopg.connect(
                    host="127.0.0.1", hostaddr="127.0.0.1", port=port, dbname=database,
                    user="opsrove", password=passwords["opsrove"], sslmode="verify-full",
                    sslrootcert=str(ca), sslcertmode="disable", gssencmode="disable",
                    require_auth="scram-sha-256", connect_timeout=4, row_factory=dict_row,
                    autocommit=True, options="-c search_path=pg_catalog -c statement_timeout=10000",
                )

            def attest(conn, database, owner):
                row = conn.execute("""
                    select current_database() as name, current_user as role,
                      pg_get_userbyid(datdba) as owner, host(inet_server_addr()) as host,
                      inet_server_port() as port, current_setting('data_directory') as path,
                      system_identifier from pg_database cross join pg_control_system()
                      where datname=current_database()
                """).fetchone()
                expected = dict(name=database, role="opsrove", owner=owner, host="127.0.0.1",
                                port=port, path=str(data), system_identifier=identifier)
                if row != expected or not conn.pgconn.ssl_in_use or not conn.pgconn.used_password:
                    raise RuntimeError("Unexpected CI cluster identity")

            with bootstrap("postgres") as conn:
                attest(conn, "postgres", "opsrove")
                for role in (db.ADMIN, db.RUNTIME):
                    verifier = conn.pgconn.encrypt_password(
                        passwords[role].encode(), role.encode(), b"scram-sha-256"
                    ).decode()
                    conn.execute(sql.SQL(
                        "create role {} login noinherit nosuperuser nocreaterole "
                        "nocreatedb noreplication nobypassrls password {}"
                    ).format(sql.Identifier(role), sql.Literal(verifier)))
                conn.execute("create database opsrove_verify owner opsrove_schema_admin")
                conn.execute("revoke all on database opsrove_verify from public")
                conn.execute("grant connect on database opsrove_verify to opsrove_runtime")
            with bootstrap(db.TEST_DB) as conn, conn.transaction():
                attest(conn, db.TEST_DB, db.ADMIN)
                conn.execute("revoke all on schema public from public")
                conn.execute("create schema opsrove_app authorization opsrove_schema_admin")
                conn.execute("revoke all on schema opsrove_app from public")
                conn.execute("grant usage on schema opsrove_app to opsrove_runtime")
            with psycopg.connect(
                host="127.0.0.1", hostaddr="127.0.0.1", port=port, dbname=db.TEST_DB,
                user=db.ADMIN, password=passwords[db.ADMIN], sslmode="verify-full",
                sslrootcert=str(ca), sslcertmode="disable", gssencmode="disable",
                require_auth="scram-sha-256", connect_timeout=4, row_factory=dict_row,
            ) as admin:
                admin.execute("set search_path to opsrove_app, pg_temp")
                db.migrate(admin)
                admin.commit()
                wrong_ca = original / "wrong-ca.crt"
                run(openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=Unrelated synthetic CA", "-keyout", original / "wrong-ca.key",
                    "-out", wrong_ca)
                (original / "wrong-ca.key").unlink()
                from ci_hosted_checks import check_hosted
                admission_probe = check_hosted(admin, port, ca, wrong_ca, passwords[db.RUNTIME])
            from ci_provisioner_pg18 import check_provisioning
            check_provisioning(bootstrap, attest, port, ca, wrong_ca, passwords)
            if os.getenv("OPS_CI_STAGE55_BACKUP_RESTORE") == "1":
                from ci_backup_restore_pg18 import check_backup_restore
                check_backup_restore(bootstrap, attest, bin_dir, port, ca, passwords)
            if os.getenv("OPS_CI_STAGE70_FIXTURE_INVITATION") == "1":
                from ci_fixture_invitation_pg18 import check_fixture_pg_invitation
                fixture_observation = check_fixture_pg_invitation(bootstrap, attest, port, ca)
            if admission_gate:
                if not callable(admission_probe) or fixture_observation is None:
                    raise RuntimeError("Missing authenticated session or committed fixture observation")
                admission_probe(fixture_observation)
            return True
        finally:
            if target_dir.resolve() != target_dir or target_dir.parent != db.root:
                raise RuntimeError("Unexpected CI target path during cleanup")
            if started and (data / "postmaster.pid").exists():
                lines = (data / "postmaster.pid").read_text().splitlines()
                if Path(lines[1]) != data or int(lines[3]) != port:
                    raise RuntimeError("Unexpected CI PID record")
                pg("pg_ctl", "-D", data, "-m", "fast", "-w", "-t", "15", "stop")
            if (data / "postmaster.pid").exists():
                raise RuntimeError("CI server shutdown not confirmed")
            shutil.rmtree(target_dir)


if __name__ == "__main__":
    try:
        passed = qualify(Path(sys.argv[1]).resolve(strict=True))
    except Exception as error:
        print(f"CI qualification failed: {type(error).__name__}")
        raise SystemExit(1) from None
    raise SystemExit(0 if passed else 1)
