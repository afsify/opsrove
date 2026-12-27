"""Run the focused Stage 13 browser smoke in the existing disposable fixture."""

import secrets
import socket
import subprocess
import threading
import time

import uvicorn
from opsrove_fixture import fixture
from stage_12_walkthrough import auth, db, main, prepare


def smoke(scenario="tests/smoke_recovery.mjs"):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8765))
    password = secrets.token_urlsafe(24)
    with db.bootstrap_connection(), fixture() as (admin, runtime, _):
        with runtime() as connection:
            assert connection.execute(
                "select current_user as role, current_database() as db"
            ).fetchone() == {"role": db.RUNTIME, "db": db.TEST_DB}
        auth.provision(admin, "Control", password)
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
                ["node", scenario],
                cwd=db.root,
                input=password.encode(),
                check=True,
                timeout=160,
            )
        finally:
            server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("Loopback server failed to stop")


if __name__ == "__main__":
    smoke()
