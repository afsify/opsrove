"""Call run(target) only on a qualified synthetic checkout whose build is fresh."""

import hashlib
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import patch

import uvicorn
from opsrove_fixture import fixture
from opsrove_isolation import IsolatedTarget
from stage_12_walkthrough import auth, db, main, prepare


def counters(admin):
    return admin.execute("""
        select (select count(*) from citations) as citations,
               (select coalesce(sum(total), 0) from usage where operation='ask') as asks,
               (select count(*) from audit where operation='ask') as ask_audits
    """).fetchone()


def run(target):
    if not isinstance(target, IsolatedTarget):
        raise TypeError("An explicit isolated target is required")
    here = Path(__file__).resolve().parent
    expected_sources = {'backend/app/modules/knowledge/service.py': 'd0421766843485787c03e1f455465f2c2b52b3829aad6be4ebeac305603df5ab', 'frontend/src/features/knowledge/SuggestedQuestions.tsx': 'c7c486205d780bddea043cca475423b358beba9e9c4a5292e143d9e66cf43dbd', 'frontend/src/features/knowledge/selectionPolicy.ts': 'b9d6218a72490b7042be68c84bbaef7239989558dab35324b8b6c1747917dd32'}
    sources = []
    for name, expected in expected_sources.items():
        path = db.root / name
        assert hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == expected
        sources.append(path)
    built = db.root / "frontend/dist/index.html"
    assert built.stat().st_mtime_ns >= max(path.stat().st_mtime_ns for path in sources)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8765))
    password = secrets.token_urlsafe(24)
    with fixture(isolated=target) as (admin, runtime, _), patch.object(main, "connect", runtime):
        prepare(admin, runtime, password)
        before = counters(admin)
        admin.commit()
        server = uvicorn.Server(uvicorn.Config(
            main.app, host="127.0.0.1", port=8765, access_log=False, proxy_headers=False
        ))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            if not server.started:
                raise RuntimeError("Loopback server did not start")
            subprocess.run(
                ["node", str(here / "smoke_stage25_candidate.mjs")], cwd=db.root,
                input=password.encode(), check=True, timeout=100,
            )
            after = counters(admin)
            assert all(after[key] - before[key] == 1 for key in before)
        finally:
            server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("Loopback server did not shut down")
