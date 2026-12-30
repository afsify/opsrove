"""Call run(target) only on a qualified synthetic checkout whose build is fresh."""

import hashlib
import os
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
from fastapi.testclient import TestClient

# Local HTTP is confined to the existing loopback-only app and this job.
os.environ["OPS_LOCAL_HTTP"] = "1"
from backend.app import main
from backend.app.core import auth, db


def prepare(admin, password):
    """Seed only the fictional accounts and one Delta document the smoke uses."""
    if auth.ORIGIN != "http://127.0.0.1:8765":
        raise RuntimeError("Unexpected synthetic browser origin")
    for name in ("Mira", "Nila", "Tara"):
        auth.provision(admin, name, password)
    admin.commit()
    for org, owner in (("Cedar", "Mira"), ("Delta", "Nila")):
        with TestClient(main.app, base_url=auth.ORIGIN) as client:
            origin = {"Origin": auth.ORIGIN}
            response = client.post(
                "/api/login", headers=origin, json={"username": owner, "password": password}
            )
            if response.status_code != 200:
                raise RuntimeError("Synthetic fixture login failed")
            session = client.get("/api/session")
            if session.status_code != 200:
                raise RuntimeError("Synthetic fixture session lookup failed")
            headers = {**origin, "X-CSRF-Token": session.json()["csrf"]}
            activation = client.post(
                f"/api/{org}/activate", headers=headers, json={"consent": True}
            )
            if activation.status_code != 200:
                raise RuntimeError("Synthetic fixture activation failed")
            if org == "Delta":
                document = client.post(
                    "/api/Delta/upload",
                    params={"name": "Delta.txt"},
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=b"# Fictional Delta procedure\nDispatch deadline: 09:00.\n",
                )
                if document.status_code != 200:
                    raise RuntimeError("Synthetic Delta document upload failed")


def counters(admin):
    return admin.execute("""
        select (select count(*) from citations) as citations,
               (select coalesce(sum(total), 0) from usage where operation='ask') as asks,
               (select count(*) from audit where operation='ask') as ask_audits
    """).fetchone()


def run(target):
    if not isinstance(target, IsolatedTarget):
        raise TypeError("An explicit isolated target is required")
    print("Browser CI: source and build verification", flush=True)
    here = Path(__file__).resolve().parent
    expected_sources = {
        "frontend/src/features/knowledge/EvidencePanel.tsx": "f76b8ad8c935b46c37d44bdd562c2adb76d17c8b071a2872e083a20e3920c354",
        "frontend/src/features/platform/Workspace.tsx": "e16419512144e1153e4c316e5e1224f0f04900127a83db55715a04e479002df2",
        "frontend/src/features/knowledge/Knowledge.tsx": "bf965a70006e1b6d7e644d1c8242ed63fa4e08f0f94e5a0db8c162410c4f6dde",
        "frontend/src/main.tsx": "80cb398cddc4736f90fa6944806a2c5ff6515a9679130bab84929ccf74a0399b",
        "backend/app/modules/knowledge/service.py": "409a1f69de6a6038a0a2da386004a23901114effcc464a1bae60fb1737204aea",
        "frontend/src/features/knowledge/SuggestedQuestions.tsx": "c7c486205d780bddea043cca475423b358beba9e9c4a5292e143d9e66cf43dbd",
        "frontend/src/features/knowledge/selectionPolicy.ts": "b9d6218a72490b7042be68c84bbaef7239989558dab35324b8b6c1747917dd32",
    }
    sources = []
    for name, expected in expected_sources.items():
        path = db.root / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError(f"Browser source hash mismatch: {name}")
        sources.append(path)
    built = db.root / "frontend/dist/index.html"
    if not built.is_file() or built.stat().st_mtime_ns < max(path.stat().st_mtime_ns for path in sources):
        raise RuntimeError("Browser build missing or stale")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8765))
    password = secrets.token_urlsafe(24)
    with fixture(isolated=target) as (admin, runtime, _), patch.object(main, "connect", runtime):
        print("Browser CI: synthetic fixture preparation", flush=True)
        prepare(admin, password)
        before = counters(admin)
        admin.commit()
        server = uvicorn.Server(uvicorn.Config(
            main.app, host="127.0.0.1", port=8765, access_log=False, proxy_headers=False
        ))
        thread = threading.Thread(target=server.run, daemon=True)
        print("Browser CI: loopback server startup", flush=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            if not server.started:
                raise RuntimeError("Loopback server did not start")
            print("Browser CI: Chromium acceptance", flush=True)
            subprocess.run(
                ["node", str(here / "smoke_stage25_candidate.mjs")], cwd=db.root,
                input=password.encode(), check=True, timeout=100,
            )
            print("Browser CI: citation and ask accounting", flush=True)
            after = counters(admin)
            assert all(after[key] - before[key] == 1 for key in before)
            actions_before = admin.execute("select count(*) n from actions").fetchone()["n"]
            admin.commit()
            print("Browser CI: evidence-action draft acceptance", flush=True)
            subprocess.run(
                ["node", str(here / "smoke_stage25_candidate.mjs"), "--stage32-action-draft"],
                cwd=db.root, input=password.encode(), check=True, timeout=100,
            )
            drafts_after = counters(admin)
            assert drafts_after["asks"] - after["asks"] == 6
            assert drafts_after["ask_audits"] - after["ask_audits"] == 6
            assert admin.execute("select count(*) n from actions").fetchone()["n"] - actions_before == 1
        finally:
            server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("Loopback server did not shut down")
