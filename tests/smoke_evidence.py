"""Run the source evidence UI over loopback against a disposable PostgreSQL fixture."""

import os
import secrets
import socket
import subprocess
import threading
import time

import uvicorn
from opsrove_fixture import fixture

os.environ["OPS_LOCAL_HTTP"] = "1"

from backend.app import main  # noqa: E402
from backend.app.core.auth import provision  # noqa: E402
from backend.app.core.db import bootstrap_connection, root  # noqa: E402


def smoke():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8765))
    password = secrets.token_urlsafe(24)
    with bootstrap_connection(), fixture() as (admin, runtime, _):
        provision(admin, "Sam", password)
        admin.execute(
            "insert into subscriptions(org,module,plan) select id,'knowledge','free' from orgs"
        )
        admin.execute(
            "insert into entitlements(org,module) select id,'knowledge' from orgs"
        )
        doc = admin.execute(
            "insert into documents(org,name,body) values('Delta','Delta.md','Delta window: 7 hours.') returning id"
        ).fetchone()["id"]
        admin.execute(
            "insert into passages(org,doc,section,first_line,last_line,quote) values('Delta',%s,'Main',1,1,'Delta window: 7 hours.')",
            (doc,),
        )
        admin.commit()
        main.connect = runtime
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
                raise RuntimeError("Loopback smoke server failed to start")
            subprocess.run(
                ["node", "smoke-evidence.mjs"],
                cwd=root / "frontend",
                input=password.encode(),
                check=True,
                timeout=90,
            )
        finally:
            server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("Loopback smoke server failed to stop")


if __name__ == "__main__":
    smoke()
