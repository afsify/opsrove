"""Run against a transient, rolled-back schema on our dedicated cluster."""

import sys
import os
import secrets
import socket
import subprocess
import threading
import time

import uvicorn

os.environ["OPS_LOCAL_HTTP"] = "1"
from backend.app import main
from backend.app.core.auth import provision
from backend.app.core.db import root

sys.path.insert(0, str(root / "tests"))
from opsrove_fixture import fixture

password = secrets.token_urlsafe(24)
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 8765))
with fixture() as (db, runtime, _):
    provision(db, "Mira", password)
    db.commit()
    main.connect = runtime
    server = uvicorn.Server(
        uvicorn.Config(main.app, host="127.0.0.1", port=8765, access_log=False)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.1)
        if not server.started:
            raise RuntimeError("Startup failed")
        subprocess.run(
            ["node", "smoke.mjs"],
            cwd=root / "frontend",
            input=password.encode(),
            check=True,
            timeout=100,
        )
    finally:
        server.should_exit = True
        thread.join(10)
