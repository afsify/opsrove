"""Run Stage 12 scenarios on the existing app using disposable synthetic fixtures."""

import os
import secrets
import socket
import subprocess
import threading
import time

import uvicorn
from fastapi.testclient import TestClient
from opsrove_fixture import fixture

os.environ["OPS_LOCAL_HTTP"] = "1"

from backend.app import main  # noqa: E402
from backend.app.core import auth, db  # noqa: E402


def prepare(admin, runtime, password):
    for account in ("Mira", "Nila", "Tara"):
        auth.provision(admin, account, password)
    admin.commit()
    main.connect = runtime
    with TestClient(main.app, base_url=auth.ORIGIN) as client:
        for org, account, sample in (
            ("Cedar", "Mira", "Cedar.md"),
            ("Delta", "Nila", "Delta.txt"),
        ):
            origin = {"Origin": auth.ORIGIN}
            client.post(
                "/api/login",
                headers=origin,
                json={"username": account, "password": password},
            ).raise_for_status()
            session = client.get("/api/session")
            session.raise_for_status()
            headers = {**origin, "X-CSRF-Token": session.json()["csrf"]}
            client.post(
                f"/api/{org}/activate", headers=headers, json={"consent": True}
            ).raise_for_status()
            docs = [db.root / "samples" / sample]
            docs.extend(
                sorted(
                    (db.root / "data/evaluation/knowledge" / org.lower()).glob("*.md")
                )
            )
            for doc in docs:
                client.post(
                    f"/api/{org}/upload",
                    params={"name": doc.name},
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=doc.read_bytes(),
                ).raise_for_status()


def walkthrough():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8765))
    password = secrets.token_urlsafe(24)
    with db.bootstrap_connection(), fixture() as (admin, runtime, _):
        with runtime() as connection:
            actual = connection.execute(
                "select current_user as role, current_database() as database"
            ).fetchone()
            assert actual == {"role": db.RUNTIME, "database": db.TEST_DB}, actual
        prepare(admin, runtime, password)
        server = uvicorn.Server(
            uvicorn.Config(
                main.app,
                host="127.0.0.1",
                port=8765,
                access_log=False,
                proxy_headers=False,
            )
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            if not server.started:
                raise RuntimeError("Loopback server failed to start")
            subprocess.run(
                ["node", "docs/stage_12_walkthrough.mjs"],
                cwd=db.root,
                input=password.encode(),
                check=True,
                timeout=110,
            )
        finally:
            server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("Loopback server failed to stop")


if __name__ == "__main__":
    walkthrough()
