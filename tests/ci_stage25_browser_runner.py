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


def seed_action_list_evidence(admin):
    # Disposable CI fixture only. Seed one fictional citation without issuing
    # an ask or relying on the previous phase's intentionally deleted source.
    quote = "Fictional handover tray awaiting review."
    document = admin.execute(
        "insert into documents(org,name,body) values (%s,%s,%s) returning id",
        ("Cedar", "Fictional Action List Source.md", f"# Current\n{quote}\n"),
    ).fetchone()["id"]
    passage = admin.execute(
        "insert into passages(org,doc,section,first_line,last_line,quote) "
        "values (%s,%s,%s,%s,%s,%s) returning id",
        ("Cedar", document, "Current", 2, 2, quote),
    ).fetchone()["id"]
    return admin.execute(
        "insert into citations(org,passage) values (%s,%s) returning id", ("Cedar", passage),
    ).fetchone()["id"]


def action_list_counters(admin):
    return admin.execute("""
        select (select count(*) from actions) as actions,
               (select coalesce(sum(total), 0) from usage where operation='save') as saves,
               (select count(*) from audit where operation='save') as save_audits
    """).fetchone()


def run(target):
    if not isinstance(target, IsolatedTarget):
        raise TypeError("An explicit isolated target is required")
    print("Browser CI: source and build verification", flush=True)
    here = Path(__file__).resolve().parent
    expected_sources = {
        "frontend/src/features/knowledge/EvidencePanel.tsx": "f76b8ad8c935b46c37d44bdd562c2adb76d17c8b071a2872e083a20e3920c354",
        "frontend/src/features/platform/Workspace.tsx": "e28eef82265cad28825f56b410f9525e70d22219e8b9168bd1c77ab0f3404c46",
        "frontend/src/features/knowledge/Knowledge.tsx": "ba9a17a1d9980e9098c0bdafa4b717f7a93721fa1e434f78915627d3c89fb8f8",
        "frontend/src/features/knowledge/actionExport.ts": "94105d83298a17a4f3413c340a39b769db0fcfc0b6ee9a28f020846b5c9477c2",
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
            action_list_before = action_list_counters(admin)
            citation = seed_action_list_evidence(admin)
            admin.commit()
            print("Browser CI: action list and explicit status transition", flush=True)
            subprocess.run(
                ["node", str(here / "smoke_stage25_candidate.mjs"), "--stage33-action-list", str(citation)],
                cwd=db.root, input=password.encode(), check=True, timeout=100,
            )
            action_list_after = action_list_counters(admin)
            assert {key: action_list_after[key] - action_list_before[key] for key in action_list_before} == {
                "actions": 3, "saves": 4, "save_audits": 4,
            }
            list_evidence = counters(admin)
            assert list_evidence["asks"] == drafts_after["asks"]
            assert list_evidence["ask_audits"] == drafts_after["ask_audits"]
            assert list_evidence["citations"] == drafts_after["citations"] + 1
            assert admin.execute(
                "select status,citation from actions where org=%s and title=%s",
                ("Cedar", "Fictional tray follow-up"),
            ).fetchone() == {"status": "doing", "citation": citation}
            admin.commit()
            print("Browser CI: authorized filtered CSV downloads", flush=True)
            subprocess.run(
                ["node", str(here / "smoke_stage25_candidate.mjs"), "--stage34-action-export"],
                cwd=db.root, input=password.encode(), check=True, timeout=100,
            )
            export_after = action_list_counters(admin)
            # Only two seed actions and the deliberate snapshot change use Save.
            assert {key: export_after[key] - action_list_after[key] for key in action_list_after} == {
                "actions": 2, "saves": 3, "save_audits": 3,
            }
            assert counters(admin) == list_evidence
            # This isolated fixture workspace has membership but no subscription.
            admin.execute("insert into orgs(id) values (%s)", ("Walkthrough Inactive",))
            admin.execute(
                "insert into staff(org,person,role) values (%s,%s,%s)",
                ("Walkthrough Inactive", "Tara", "viewer"),
            )
            write_audit = """
                select count(*) n from audit
                where operation not in ('state', 'documents', 'actions', 'people', 'suggestions')
            """
            before_walkthrough_writes = admin.execute(write_audit).fetchone()
            admin.commit()
            print("Browser CI: permission-aware reviewer walkthrough", flush=True)
            subprocess.run(
                ["node", str(here / "smoke_stage25_candidate.mjs"), "--stage35-reviewer-walkthrough"],
                cwd=db.root, input=password.encode(), check=True, timeout=100,
            )
            assert counters(admin) == list_evidence
            assert action_list_counters(admin) == export_after
            assert admin.execute(write_audit).fetchone() == before_walkthrough_writes
            assert not admin.execute(
                "select 1 from subscriptions where org=%s", ("Walkthrough Inactive",)
            ).fetchone()
        finally:
            server.should_exit = True
            thread.join(10)
            if thread.is_alive():
                raise RuntimeError("Loopback server did not shut down")
