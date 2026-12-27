"""Run the first-time Knowledge walkthrough against an unactivated disposable Cedar."""

import ctypes
import hashlib
import json
import secrets
import socket
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

import uvicorn
from opsrove_fixture import fixture
from psycopg import sql

from backend.app import main
from backend.app.core import auth, db


class Memory(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD),
        ("load", wintypes.DWORD),
        *[
            (name, ctypes.c_ulonglong)
            for name in (
                "total",
                "available",
                "page_total",
                "page_available",
                "virtual_total",
                "virtual_available",
                "extended",
            )
        ],
    ]


def snapshot():
    with db.bootstrap_connection() as conn:
        owners = {
            r["datname"]: r["owner"]
            for r in conn.execute(
                "select datname, pg_get_userbyid(datdba) owner from pg_database"
            )
        }
        assert set(owners) == {"postgres", "opsrove_verify", "template0", "template1"}
        assert owners[db.TEST_DB] == db.ADMIN and owners["postgres"] == "opsrove"
        identity = conn.execute(
            "select version(), inet_server_addr(), inet_server_port()"
        ).fetchone()
        print(identity, flush=True)
    with db.connect_admin() as conn:
        tables = [
            r["tablename"]
            for r in conn.execute(
                "select tablename from pg_tables where schemaname=current_schema() order by tablename"
            )
        ]
        digest = {}
        for name in tables:
            table = sql.Identifier(name)
            rows = conn.execute(
                sql.SQL("select * from {} order by to_jsonb({})").format(table, table)
            ).fetchall()
            digest[name] = [len(rows), hashlib.sha256(repr(rows).encode()).hexdigest()]
    with db._open(db.ADMIN, db.ROLE_FILES[db.ADMIN], db.TEST_DB) as conn:
        fixtures = conn.execute(
            "select nspname from pg_namespace where nspname like 'opsrove_check_%' order by 1"
        ).fetchall()
    assert not fixtures
    protected_roots = ["data/evaluation", "backend", "frontend/src", "frontend/dist"]
    paths = sorted(
        p
        for root in protected_roots
        for p in Path(root).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    )
    hashes = {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    return {
        "owners": owners,
        "tables": digest,
        "fixtures": fixtures,
        "file_hashes": hashes,
    }


def walkthrough():
    with socket.socket() as port:
        port.bind(("127.0.0.1", 8765))
    password = secrets.token_urlsafe(24)
    with fixture() as (admin, runtime, _):
        owner = admin.execute(
            "select role, active from staff where org='Cedar' and person='Mira'"
        ).fetchone()
        assert owner == {"role": "owner", "active": True}
        assert not admin.execute(
            "select 1 from subscriptions where org='Cedar'"
        ).fetchone()
        assert not admin.execute("select 1 from documents").fetchone()
        auth.provision(admin, "Mira", password)
        admin.commit()
        with runtime() as conn:
            assert conn.execute(
                "select current_user as role, current_database() as database"
            ).fetchone() == {"role": db.RUNTIME, "database": db.TEST_DB}
        with patch.object(main, "connect", runtime):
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
                    raise RuntimeError("Loopback startup failed")
                subprocess.run(
                    ["node", "tests/qualify_first_time_knowledge.mjs"],
                    input=password.encode(),
                    check=True,
                    cwd=db.root,
                    timeout=110,
                )
            finally:
                server.should_exit = True
                thread.join(10)
                if thread.is_alive():
                    raise RuntimeError("Loopback shutdown failed")


if __name__ == "__main__":
    memory = Memory()
    memory.length = ctypes.sizeof(memory)
    assert ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory))
    print("Available physical memory:", memory.available, "bytes", flush=True)
    assert memory.available > 260_000_000
    before = snapshot()
    try:
        walkthrough()
    finally:
        after = snapshot()
        with Path("docs/stage_19_preservation.json").open(
            "x", encoding="utf-8"
        ) as output:
            json.dump(
                {"before": before, "after": after, "match": before == after},
                output,
                indent=2,
            )
            output.write("\n")
        assert before == after
        print(
            f"PASS {len(before['tables'])} demo fingerprints, protected files and zero fixture schemas",
            flush=True,
        )
