"""Provisioning regressions inside the existing disposable, attested CI cluster."""

import os
import secrets
import subprocess
import sys
from contextlib import closing, contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from backend.app import reviewer_provisioner as preview


ROOT = Path(__file__).resolve().parents[1]
HOST = "db.opsrove.test"
ORIGIN = "https://preview.opsrove.test"
PREFIX = "OPS_PREVIEW_PROVISION_"
REFUSED = "Preview provisioning refused. "
FAILED = "Preview provisioning did not complete. Verify the dedicated database before retrying."


def invoke(module, env, label):
    result = subprocess.run(
        [sys.executable, "-B", "-m", module], env=env, cwd=ROOT, timeout=95,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    print(f"Stage 28 provisioner CI: {label}", flush=True)
    return result


@contextmanager
def control(bootstrap, attest, database, owner):
    with bootstrap(database) as connection:
        attest(connection, database, owner)
        yield connection


def check_provisioning(bootstrap, attest, port, ca, wrong_ca, passwords):
    if not __debug__ or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Expected a GitHub Actions qualification with assertions enabled")
    # First attest the already-owned cluster, then create a separate database.
    with control(bootstrap, attest, "postgres", "opsrove") as connection:
        connection.execute("create database opsrove_review_preview owner opsrove_schema_admin template template0")
        connection.execute("revoke all on database opsrove_review_preview from public")
        connection.execute("grant connect on database opsrove_review_preview to opsrove_runtime")
    with control(bootstrap, attest, preview.DATABASE, preview.ADMIN) as connection:
        connection.execute("revoke all on schema public from public")
        connection.execute("comment on database opsrove_review_preview is 'opsrove fictional reviewer preview v1'")

    mira, nila = secrets.token_urlsafe(48), secrets.token_urlsafe(48)
    options = {
        "ENABLE": "fictional-only", "DB_NAME": preview.DATABASE, "DB_USER": preview.ADMIN,
        "DB_HOST": HOST, "DB_PORT": str(port), "DB_TLS": "verify-full", "DB_CA": str(ca),
        "DB_PASSWORD": passwords[preview.ADMIN], "MIRA_PASSWORD": mira, "NILA_PASSWORD": nila,
    }
    env = {"PATH": os.environ["PATH"], "RUNNER_TEMP": os.environ["RUNNER_TEMP"],
           "GITHUB_ACTIONS": "true", "PYTHONPATH": str(ROOT), "LC_ALL": "C"}

    def cli(label, **overrides):
        settings = {PREFIX + name: value for name, value in (options | overrides).items()}
        return invoke("backend.app.reviewer_provisioner", env | settings, label)

    def deny(label, message, **overrides):
        result = cli(label, **overrides)
        assert (result.returncode, result.stdout, result.stderr.strip()) == (1, "", message), label

    def accept(label, expected):
        result = cli(label)
        assert (result.returncode, result.stdout.strip(), result.stderr) == (
            0, f"Fictional preview fixture verified. Credentials created: {expected}.", "",
        ), label

    def target():
        return control(bootstrap, attest, preview.DATABASE, preview.ADMIN)

    def empty_schema():
        with target() as connection:
            return connection.execute(
                "select to_regnamespace('opsrove_app') is null as empty"
            ).fetchone()["empty"]

    deny("wrong database selection", REFUSED + "Dedicated database and schema admin required", DB_NAME="opsrove_verify")
    deny("wrong role selection", REFUSED + "Dedicated database and schema admin required", DB_USER=preview.RUNTIME)
    deny("TLS downgrade", REFUSED + "Verify-full TLS and an absolute CA file are required", DB_TLS="disable")
    deny("wrong trust root", FAILED, DB_CA=str(wrong_ca))
    deny("wrong certificate DNS name", FAILED, DB_HOST="wrong.opsrove.test")
    with target() as connection:
        connection.execute("comment on database opsrove_review_preview is null")
    deny("missing database classification", REFUSED + "Unexpected database identity, purpose, version or TLS session")
    with target() as connection:
        connection.execute("comment on database opsrove_review_preview is 'opsrove fictional reviewer preview v1'")
    with target() as connection:
        connection.execute("grant connect on database opsrove_review_preview to public")
    deny("unexpected PUBLIC grant", REFUSED + "Unexpected database grants")
    with target() as connection:
        connection.execute("revoke connect on database opsrove_review_preview from public")
        connection.execute("grant pg_read_all_data to opsrove_runtime")
    deny("unexpected runtime membership", REFUSED + "Unexpected role capabilities")
    with target() as connection:
        connection.execute("revoke pg_read_all_data from opsrove_runtime")
        connection.execute("create schema opsrove_app authorization opsrove_schema_admin")
    deny("unmarked pre-existing schema", REFUSED + "Existing schema is outside the provisioned fixture contract")
    with target() as connection:
        assert connection.execute("select to_regclass('opsrove_app.migrations') is null as empty").fetchone()["empty"]
        connection.execute("drop schema opsrove_app")
    assert empty_schema()

    # A failure during the second derivation occurs after the first INSERT.
    # The rollback must remove that INSERT, the schema, and all migrations.
    from backend.app.core.auth import derive

    attempts = 0

    def fail_second(password, salt):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise RuntimeError("Synthetic derivation failure")
        return derive(password, salt)

    try:
        with psycopg.connect(
            host=HOST, hostaddr="127.0.0.1", port=port, dbname=preview.DATABASE,
            user=preview.ADMIN, password=passwords[preview.ADMIN], sslmode="verify-full",
            sslrootcert=str(ca), require_auth="scram-sha-256", sslcertmode="disable",
            gssencmode="disable", connect_timeout=4, row_factory=dict_row,
            options="-csearch_path=pg_catalog,pg_temp -clock_timeout=4000 -cstatement_timeout=10000",
        ) as admin:
            preview.provision(admin, preview.migration_sources(ROOT / "backend/migrations"),
                              (mira, nila), fail_second)
    except RuntimeError as error:
        assert str(error) == "Synthetic derivation failure" and attempts == 2
    else:
        raise AssertionError("Expected rollback probe to fail")
    assert empty_schema()
    print("Stage 28 provisioner CI: transactional rollback after first INSERT", flush=True)

    def snapshot():
        with target() as connection:
            return connection.execute("""
                select (select count(*) from opsrove_app.migrations) as migrations,
                       (select count(*) from opsrove_app.sessions) as sessions,
                       (select jsonb_agg(jsonb_build_array(person, encode(salt, 'hex'), encode(verifier, 'hex'))
                                  order by person) from opsrove_app.credentials) as credentials
            """).fetchone()

    accept("first setup", 2)
    original = snapshot()
    assert original["migrations"] == len(preview.MIGRATIONS) and original["sessions"] == 0
    assert [row[0] for row in original["credentials"]] == ["Mira", "Nila"]
    accept("idempotent retry", 0)
    assert snapshot() == original
    deny("credential mismatch", REFUSED + "Existing fictional credential does not match",
         NILA_PASSWORD=secrets.token_urlsafe(48))
    assert snapshot() == original
    with target() as connection:
        connection.execute("set search_path to opsrove_app, pg_catalog, pg_temp")
        connection.execute("update opsrove_app.users set active=false where id='Sam'")
    deny("fixture roster drift", REFUSED + "Unexpected fixture roster, permissions or migration ledger")
    assert snapshot() == original
    with target() as connection:
        connection.execute("set search_path to opsrove_app, pg_catalog, pg_temp")
        connection.execute("update opsrove_app.users set active=true where id='Sam'")

    http_env = env | {
        "OPS_MODE": "hosted", "OPS_APP_HOST": "preview.opsrove.test", "OPS_APP_ORIGIN": ORIGIN,
        "OPS_COOKIE_SECURE": "1", "OPS_DB_HOST": HOST, "OPS_DB_PORT": str(port),
        "OPS_DB_NAME": preview.DATABASE, "OPS_DB_USER": preview.RUNTIME,
        "OPS_DB_PASSWORD": passwords[preview.RUNTIME], "OPS_DB_SSLMODE": "verify-full",
        "OPS_DB_SSLROOTCERT": str(ca), "CI_MIRA_PASSWORD": mira, "CI_NILA_PASSWORD": nila,
    }
    print("Stage 28 provisioner CI: checking real hosted reviewer scopes", flush=True)
    result = subprocess.run(
        [sys.executable, "-B", __file__], env=http_env, cwd=ROOT, timeout=95,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    assert result.returncode == 0 and result.stdout.rstrip().endswith("Stage 28 reviewer scope passed")
    print("Stage 28 provisioner CI: runtime TLS, both owner scopes and direct HTTPS reviewer/RLS", flush=True)


def check_http():
    from fastapi.testclient import TestClient

    from backend.app import main
    from ci_reviewer_gateway_checks import check_direct_tls

    with closing(main.connect()) as runtime:
        identity = runtime.execute("""
            select current_database() as db, current_user as role,
                   (select ssl from pg_stat_ssl where pid=pg_backend_pid()) as tls
        """).fetchone()
        assert identity == dict(db=preview.DATABASE, role=preview.RUNTIME, tls=True)
        assert runtime.pgconn.used_password
    for name, home, foreign in (("Mira", "Cedar", "Delta"), ("Nila", "Delta", "Cedar")):
        with TestClient(main.app, base_url=ORIGIN) as client:
            origin = {"Origin": ORIGIN}
            assert client.post("/api/login", headers=origin, json={
                "username": name, "password": os.environ[f"CI_{name.upper()}_PASSWORD"],
            }).status_code == 200
            session = client.get("/api/session")
            assert session.status_code == 200
            authorized = origin | {"X-CSRF-Token": session.json()["csrf"]}
            assert client.post(f"/api/{foreign}/state", headers=authorized, json={}).status_code == 403
            assert client.post(f"/api/{home}/activate", headers=authorized, json={"consent": True}).status_code == 200
    gateway_env = {key: value for key, value in os.environ.items() if key.startswith("OPS_")}
    check_direct_tls(gateway_env, os.environ["CI_MIRA_PASSWORD"])
    print("Stage 28 reviewer scope passed", flush=True)


if __name__ == "__main__":
    if not __debug__ or os.getenv("GITHUB_ACTIONS") != "true":
        raise SystemExit(1)
    check_http()
