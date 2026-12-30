"""GitHub-only checks after the ephemeral database identity gate has passed."""

import os
import subprocess
import sys
from contextlib import closing
from unittest.mock import patch

import psycopg
from fastapi.testclient import TestClient


def check_boot_modes(env):
    local = {key: value for key, value in env.items() if not key.startswith("OPS_")}
    local_code = (
        "from backend.app import main; from backend.app.core import db;"
        "assert main.connect is db.connect;"
        "assert main.app_origin == 'https://127.0.0.1:8765';"
        "assert main.allowed_hosts == ['127.0.0.1'] and main.secure_cookie"
    )
    subprocess.run([sys.executable, "-B", "-c", local_code], env=local, check=True, timeout=10)
    rejected = (
        local | {"OPS_MODE": "invalid"},
        local | {"OPS_MODE": "hosted"},
        env | {"OPS_COOKIE_SECURE": "0"},
        env | {"OPS_LOCAL_HTTP": "1"},
    )
    for invalid in rejected:
        result = subprocess.run(
            [sys.executable, "-B", "-c",
             "from unittest.mock import patch;"
             "p=patch('psycopg.connect',side_effect=AssertionError('unexpected connection'));"
             "p.start(); from backend.app import main"],
            env=invalid, capture_output=True, timeout=10,
        )
        assert result.returncode != 0 and b"ValueError:" in result.stderr
        assert b"unexpected connection" not in result.stderr


def check_hosted(admin, port, ca, wrong_ca, password):
    from backend.app.core import db

    origin = "https://preview.opsrove.test"
    env = {
        "OPS_MODE": "hosted",
        "OPS_APP_HOST": "preview.opsrove.test",
        "OPS_APP_ORIGIN": origin,
        "OPS_COOKIE_SECURE": "1",
        "OPS_DB_HOST": "db.opsrove.test",
        "OPS_DB_PORT": str(port),
        "OPS_DB_NAME": db.TEST_DB,
        "OPS_DB_USER": db.RUNTIME,
        "OPS_DB_PASSWORD": password,
        "OPS_DB_SSLMODE": "verify-full",
        "OPS_DB_SSLROOTCERT": str(ca),
    }
    stage = "startup defaults and fail-closed validation"
    print(stage, flush=True)
    check_boot_modes(os.environ | env)
    with patch.dict(os.environ, env):
        from backend.app import main
        from backend.app.core import auth

        stage = "live TLS peer verification"
        print(stage, flush=True)
        for host, root_cert, error in (
            ("wrong.opsrove.test", ca, "does not match"),
            ("db.opsrove.test", wrong_ca, "certificate verify failed"),
        ):
            try:
                with psycopg.connect(
                    host=host, hostaddr="127.0.0.1", port=port, dbname=db.TEST_DB,
                    user=db.RUNTIME, password=password, sslmode="verify-full",
                    sslrootcert=str(root_cert), require_auth="scram-sha-256",
                    gssencmode="disable", sslcertmode="disable", connect_timeout=4,
                ):
                    raise AssertionError("Unexpected TLS acceptance")
            except psycopg.OperationalError as exc:
                assert error in str(exc).lower()
        with closing(main.connect()) as runtime:
            tls = runtime.execute(
                "select ssl from pg_stat_ssl where pid=pg_backend_pid()"
            ).fetchone()
            assert tls == {"ssl": True} and runtime.pgconn.used_password

        stage = "HTTPS ASGI session, CSRF and tenant checks"
        print(stage, flush=True)
        from secrets import token_urlsafe
        synthetic = token_urlsafe(24)
        auth.provision(admin, "Mira", synthetic)
        admin.commit()
        with TestClient(main.app, base_url=origin) as client:
            caller = {"Origin": origin}
            login = client.post("/api/login", headers=caller, json={
                "username": "Mira", "password": synthetic,
            })
            assert login.status_code == 200
            cookie = login.headers["set-cookie"].lower()
            assert all(flag in cookie for flag in ("; secure", "httponly", "samesite=strict"))
            session = client.get("/api/session")
            assert session.status_code == 200
            headers = caller | {"X-CSRF-Token": session.json()["csrf"]}
            assert client.get("/api/limits", headers={"Host": "wrong.opsrove.test"}).status_code in (400, 403)
            assert client.post("/api/Cedar/state", headers={"Origin": "https://wrong.opsrove.test"}, json={}).status_code == 403
            assert client.post("/api/Cedar/state", headers=caller, json={}).status_code == 403
            assert client.post("/api/Delta/state", headers=headers, json={}).status_code == 403
            assert client.post("/api/Cedar/activate", headers=headers, json={"consent": True}).status_code == 200
            upload = client.post(
                "/api/Cedar/upload", params={"name": "Synthetic.md"},
                headers=headers | {"Content-Type": "application/octet-stream"},
                content=b"# Current\n1. **Room inspection deadline**: 17:00\n",
            )
            assert upload.status_code == 200
            answer = client.post("/api/Cedar/ask", headers=headers, json={
                "question": "What is the room inspection deadline?",
            })
            assert answer.status_code == 200
            number = answer.json()["citation"]
            assert answer.json()["answer"] == f"1. **Room inspection deadline**: 17:00 [{number}]"
            evidence = client.post("/api/Cedar/citation", headers=headers, json={"id": number})
            assert evidence.status_code == 200
            assert evidence.json()["quote"] == "1. **Room inspection deadline**: 17:00"
            assert evidence.json()["first_line"] == evidence.json()["last_line"] == 2
        with main.connect() as runtime:
            assert runtime.execute("select count(*) n from documents").fetchone() == {"n": 0}
    print("Hosted startup, real PostgreSQL TLS and HTTPS ASGI checks passed", flush=True)
