"""Real loopback HTTPS qualification within the existing synthetic CI database."""

import base64
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from http.cookies import SimpleCookie
from html.parser import HTMLParser
from pathlib import Path
from secrets import token_urlsafe

HOST = "preview.opsrove.test"
ORIGIN = f"https://{HOST}"
ROOT = Path(__file__).resolve().parents[1]
FILE = "Fictional Dock.md"
QUOTE = "The dock inventory deadline is 18:40."


class VerifiedLoopback(http.client.HTTPSConnection):
    """Connect only to IPv4 loopback and authenticate the configured DNS name."""

    def __init__(self, port, context, dns_name):
        super().__init__(dns_name, port=port, context=context, timeout=4)

    def connect(self):
        raw = socket.create_connection(("127.0.0.1", self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def request(port, context, method, path, headers=None, body=None, *, dns_name=HOST):
    client = VerifiedLoopback(port, context, dns_name)
    try:
        client.request(method, path, body=body, headers={"Host": HOST, **(headers or {})})
        response = client.getresponse()
        return response.status, response.headers, response.read()
    finally:
        client.close()


def assert_denied(result, expected):
    status, headers, body = result
    assert status == expected and not body and headers.get("Cache-Control") == "no-store"


def certificates(directory, tool_env):
    ca, ca_key = directory / "ca.crt", directory / "ca.key"
    leaf, key = directory / "server.crt", directory / "server.key"
    csr, ext = directory / "server.csr", directory / "server.ext"
    openssl = shutil.which("openssl", path=tool_env["PATH"])
    if not openssl:
        raise RuntimeError("Synthetic HTTPS OpenSSL prerequisite missing")

    def run(*args):
        subprocess.run(
            [openssl, *args], env=tool_env, cwd=directory, timeout=20, check=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    ext.write_text(
        f"basicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:{HOST}\n",
        encoding="ascii",
    )
    run("req", "-new", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=OpsRove fictional reviewer CI CA", "-keyout", ca_key, "-out", ca,
        "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
        "-addext", "keyUsage=critical,keyCertSign")
    run("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", f"/CN={HOST}",
        "-keyout", key, "-out", csr)
    run("x509", "-req", "-in", csr, "-CA", ca, "-CAkey", ca_key, "-CAcreateserial",
        "-days", "1", "-extfile", ext, "-out", leaf)
    ca_key.unlink()
    key.chmod(0o600)
    run("verify", "-CAfile", ca, "-verify_hostname", HOST, leaf)
    return ca, leaf, key


def check_narrative_duration(send, post, authorized):
    """Exercise Stage 29 through the verified loopback gateway as fictional Mira."""
    name = "Fictional Calibration.md"
    quote = "The gauge calibration inspection interval is 7 days."
    question = "What is the gauge calibration inspection interval?"

    def upload(filename, line):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={filename.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            f"# Current\n{line}\n".encode(),
        )
        assert status == 200, "Duration fixture upload failed"
        return json.loads(body)["id"]

    def invoke(org, op, payload):
        return post(f"/api/{org}/{op}", payload, authorized)

    doc = upload(name, quote)
    status, _, body = invoke("Cedar", "suggestions", {"id": doc})
    assert status == 200 and json.loads(body) == [question], "Duration suggestion missing"
    status, _, body = invoke("Cedar", "ask", {"question": question})
    assert status == 200, "Duration ask failed"
    answer = json.loads(body)
    citation = answer["citation"]
    assert answer["answer"] == f"{quote} [{citation}]", "Duration answer changed the quote"
    status, _, body = invoke("Cedar", "citation", {"id": citation, "include_context": True})
    assert status == 200, "Duration citation lookup failed"
    evidence = json.loads(body)
    assert (evidence["name"], evidence["quote"], evidence["first_line"], evidence["last_line"]) == (
        name, quote, 2, 2,
    ), "Duration evidence did not match the original line"
    assert {"line": 2, "text": quote} in evidence["context"], "Duration citation context mismatch"

    for op, payload in (
        ("suggestions", {"id": doc}), ("ask", {"question": question}), ("citation", {"id": citation}),
    ):
        assert invoke("Delta", op, payload)[0] == 403, "Foreign duration operation was accepted"

    for filename, other in (
        ("Fictional Calibration Copy.md", quote),
        ("Fictional Calibration Conflict.md", quote.replace("7 days", "8 days")),
    ):
        competitor = upload(filename, other)
        status, _, body = invoke("Cedar", "suggestions", {"id": doc})
        assert status == 200 and json.loads(body) == [], "Nonunique duration was suggested"
        status, _, body = invoke("Cedar", "ask", {"question": question})
        assert status == 200 and json.loads(body) == {
            "answer": None, "reason": "No single explicit fact supports this question.",
        }, "Nonunique duration was answered"
        assert invoke("Cedar", "remove", {"id": competitor})[0] == 200, "Duration fixture cleanup failed"
    print("Stage 29 CI: duration suggestion, citation, tenant denial and abstention passed", flush=True)


def check_narrative_count(send, post, authorized):
    """Check count evidence via the existing authenticated synthetic gateway."""
    name = "Fictional Dispatch Tray.md"
    quote = "The courier tray capacity is 12 boxes."
    question = "What is the courier tray capacity?"

    def upload(filename, line):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={filename.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            f"# Current\n{line}\n".encode(),
        )
        assert status == 200, "Count fixture upload failed"
        return json.loads(body)["id"]

    def invoke(org, op, payload):
        return post(f"/api/{org}/{op}", payload, authorized)

    def abstain(document):
        status, _, body = invoke("Cedar", "suggestions", {"id": document})
        assert status == 200 and json.loads(body) == [], "Unsupported count was suggested"
        status, _, body = invoke("Cedar", "ask", {"question": question})
        assert status == 200 and json.loads(body) == {
            "answer": None, "reason": "No single explicit fact supports this question.",
        }, "Unsupported count was answered"

    doc = upload(name, quote)
    status, _, body = invoke("Cedar", "suggestions", {"id": doc})
    assert status == 200 and json.loads(body) == [question], "Count suggestion missing"
    status, _, body = invoke("Cedar", "ask", {"question": question})
    assert status == 200, "Count ask failed"
    answer = json.loads(body)
    citation = answer["citation"]
    assert answer["answer"] == f"{quote} [{citation}]", "Count answer changed the quote"
    status, _, body = invoke("Cedar", "citation", {"id": citation, "include_context": True})
    assert status == 200, "Count citation lookup failed"
    evidence = json.loads(body)
    assert (evidence["name"], evidence["quote"], evidence["first_line"], evidence["last_line"]) == (
        name, quote, 2, 2,
    ), "Count evidence did not match the original line"
    assert {"line": 2, "text": quote} in evidence["context"], "Count citation context mismatch"

    for op, payload in (
        ("suggestions", {"id": doc}), ("ask", {"question": question}), ("citation", {"id": citation}),
    ):
        assert invoke("Delta", op, payload)[0] == 403, "Foreign count operation was accepted"

    for filename, other in (
        ("Fictional Dispatch Tray Copy.md", quote),
        ("Fictional Dispatch Tray Conflict.md", quote.replace("12 boxes", "13 boxes")),
    ):
        competitor = upload(filename, other)
        abstain(doc)
        assert invoke("Cedar", "remove", {"id": competitor})[0] == 200, "Count fixture cleanup failed"

    assert invoke("Cedar", "remove", {"id": doc})[0] == 200, "Original count fixture cleanup failed"
    qualified = upload("Fictional Dispatch Tray Exception.md", quote[:-1] + " if approved.")
    abstain(qualified)
    assert invoke("Cedar", "remove", {"id": qualified})[0] == 200, "Qualified count fixture cleanup failed"
    print("Stage 30 CI: count suggestion, citation, tenant denial and abstention passed", flush=True)


def check_narrative_role(send, post, authorized, main):
    """Qualify explicitly stated occupational responsibility against the real HTTPS reviewer."""
    name = "Fictional Inventory Role.md"
    quote = "The nightly inventory responsible role is the inventory clerk."
    question = "What is the nightly inventory responsible role?"

    def upload(filename, line, section="Current"):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={filename.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            f"# {section}\n{line}\n".encode(),
        )
        assert status == 200, "Role fixture upload failed"
        return json.loads(body)["id"]

    def invoke(org, op, payload):
        return post(f"/api/{org}/{op}", payload, authorized)

    def citations():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            return runtime.execute("select count(*) n from citations").fetchone()["n"]

    def abstain(document):
        before = citations()
        status, _, body = invoke("Cedar", "suggestions", {"id": document})
        assert status == 200 and json.loads(body) == [], "Unsupported role was suggested"
        status, _, body = invoke("Cedar", "ask", {"question": question})
        assert status == 200 and json.loads(body) == {
            "answer": None, "reason": "No single explicit fact supports this question.",
        }, "Unsupported role was answered"
        assert citations() == before, "Abstention created a citation"

    doc = upload(name, quote)
    status, _, body = invoke("Cedar", "suggestions", {"id": doc})
    assert status == 200 and json.loads(body) == [question]
    status, _, body = invoke("Cedar", "ask", {"question": question})
    assert status == 200
    answer = json.loads(body)
    citation = answer["citation"]
    assert answer["answer"] == f"{quote} [{citation}]"
    status, _, body = invoke("Cedar", "citation", {"id": citation, "include_context": True})
    assert status == 200
    evidence = json.loads(body)
    assert (evidence["name"], evidence["quote"], evidence["first_line"], evidence["last_line"]) == (
        name, quote, 2, 2,
    )
    assert {"line": 2, "text": quote} in evidence["context"]
    for op, payload in (
        ("suggestions", {"id": doc}), ("ask", {"question": question}), ("citation", {"id": citation}),
    ):
        assert invoke("Delta", op, payload)[0] == 403, "Foreign role operation was accepted"
    for filename, other in (
        ("Fictional Inventory Role Copy.md", quote),
        ("Fictional Inventory Role Conflict.md", quote.replace("inventory clerk", "shift manager")),
    ):
        competitor = upload(filename, other)
        abstain(doc)
        assert invoke("Cedar", "remove", {"id": competitor})[0] == 200
    assert invoke("Cedar", "remove", {"id": doc})[0] == 200
    for filename, line, section in (
        ("Fictional Inventory Role Draft.md", quote, "Draft"),
        ("Fictional Inventory Role Condition.md", quote[:-1] + " if approved.", "Current"),
        ("Fictional Inventory Role Person.md", quote.replace("inventory clerk", "Casey"), "Current"),
    ):
        unsupported = upload(filename, line, section)
        abstain(unsupported)
        assert invoke("Cedar", "remove", {"id": unsupported})[0] == 200
    print("Stage 38 CI: role suggestion, exact citation, tenant denial and citation-free abstention passed", flush=True)


def check_role_question_phrase(send, post, authorized, main):
    """Independent fictional natural role questions, not Stage49 corpus tuning."""
    docs = []
    foreign_doc = None
    calls = {"ask": 0, "citation": 0}
    filename = "Fictional Indigo Parcel Role59.md"
    first = "The parcel sorting bench responsible role is the team lead."
    second = "The label-shelf count responsible role is the inventory clerk."
    q1 = "Which role is responsible for the parcel sorting bench?"
    q2 = "Which role is responsible for the label-shelf count?"
    q3 = "Which role is responsible for the fictional violet display?"
    no = {"answer": None, "reason": "No single explicit fact supports this question."}

    def scope(runtime, org):
        runtime.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))

    def snapshot():
        with main.connect() as runtime:
            scope(runtime, "Cedar")
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            operations = ["ask", "citation"]
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", operations)).fetchall()}
            audit = {r["operation"]: r["n"] for r in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", operations)).fetchall()}
            return counts, usage, audit

    def upload(name, lines, section="Current"):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={name.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            (f"# {section}\n" + "\n".join(lines) + "\n").encode(),
        )
        assert status == 200
        doc = json.loads(body)["id"]
        docs.append(doc)
        return doc

    def remove(doc):
        assert post("/api/Cedar/remove", {"id": doc}, authorized)[0] == 200
        docs.remove(doc)

    def invoke(op, payload):
        status, _, body = post(f"/api/Cedar/{op}", payload, authorized)
        assert status == 200
        calls[op] += 1
        return json.loads(body)

    def answer(question, doc, quote, line):
        value = invoke("ask", {"question": question})
        citation = value["citation"]
        assert type(citation) is int and citation > 0
        assert value == {"answer": f"{quote} [{citation}]", "citation": citation}
        evidence = invoke("citation", {"id": citation, "include_context": True})
        assert (evidence["doc"], evidence["version"], evidence["name"], evidence["quote"],
                evidence["first_line"], evidence["last_line"]) == (doc, 1, filename, quote, line, line)
        assert {"line": line, "text": quote} in evidence["context"]
        assert post("/api/Delta/citation", {"id": citation}, authorized)[0] == 403
        return citation

    def abstain(question):
        before = snapshot()[0]
        assert invoke("ask", {"question": question}) == no
        assert snapshot()[0] == before

    before = snapshot()
    try:
        primary = upload(filename, [first, second,
            "The fictional wax label responsible role is not the team lead.",
            "The fictional card shelf responsible role is the operations coordinator if approved.",
            "Fictional sample pouch responsible role: 06:30",
            "Fictional teal pouch responsible role: 4 hours",
            "The fictional paper coil responsible role is the training coordinator.",
        ])
        # A foreign conflicting role and foreign-only fact are not visible to Cedar.
        with main.connect() as runtime:
            scope(runtime, "Delta")
            foreign_lines = (first.replace("team lead", "shift manager"),
                "The fictional violet display responsible role is the inventory clerk.")
            foreign_doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Delta", "Fictional Foreign Role59.md", "# Current\n" + "\n".join(foreign_lines) + "\n"),
            ).fetchone()["id"]
            for number, quote in enumerate(foreign_lines, 2):
                runtime.execute(
                    "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                    ("Delta", foreign_doc, "Current", number, number, quote))
        cid1 = answer(q1, primary, first, 2)
        cid2 = answer(q2, primary, second, 3)
        assert cid1 != cid2
        assert invoke("ask", {"question": "What is the parcel sorting bench responsible role?"}) == {
            "answer": f"{first} [{cid1}]", "citation": cid1}
        assert post("/api/Delta/ask", {"question": q1}, authorized)[0] == 403
        no_csrf = {k: v for k, v in authorized.items() if k.lower() != "x-csrf-token"}
        assert post("/api/Cedar/ask", {"question": q1}, no_csrf)[0] == 403
        # Preserve the disposable owner's exact preexisting grants. The new
        # natural wording cannot bypass either Q&A or document authorization.
        key = ("Cedar", "Mira")
        sql = "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s"
        with main.connect() as runtime:
            grants = {r["area"]: r["level"] for r in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge' and area in ('docs','qa')", key).fetchall()}
        assert grants == {"docs": 3, "qa": 3}
        try:
            for area in ("docs", "qa"):
                with main.connect() as runtime:
                    assert runtime.execute(sql, (0, *key, area)).rowcount == 1
                assert post("/api/Cedar/ask", {"question": q1}, authorized)[0] == 403
                with main.connect() as runtime:
                    assert runtime.execute(sql, (grants[area], *key, area)).rowcount == 1
        finally:
            with main.connect() as runtime:
                for area, level in grants.items():
                    assert runtime.execute(sql, (level, *key, area)).rowcount == 1
        for question in (
            q3,
            "Who is responsible for the parcel sorting bench?",
            "Which person is responsible for the parcel sorting bench?",
            "Which role is responsible for the parcel sorting bench or label-shelf count?",
            "Which role is responsible for the fictional wax label?",
            "Which role is responsible for the fictional card shelf?",
            "Which role is responsible for the fictional sample pouch?",
            "Which role is responsible for the fictional teal pouch?",
            "Which role is responsible for the fictional paper coil?",
            "Which role is responsible for the unknown blue shelf?",
        ):
            abstain(question)
        draft = upload("Fictional Draft Role59.md",
            ["The fictional copper label responsible role is the shift manager."], "Draft")
        abstain("Which role is responsible for the fictional copper label?")
        remove(draft)
        for name, quote in (
            ("Fictional Duplicate Role59.md", first),
            ("Fictional Conflict Role59.md", first.replace("team lead", "shift manager")),
        ):
            competitor = upload(name, [quote])
            abstain(q1)
            remove(competitor)
        after = snapshot()
        assert after[0] == (before[0][0] + 2, before[0][1])
        for op, count in calls.items():
            assert after[1].get(op, 0) - before[1].get(op, 0) == count
            assert after[2].get(op, 0) - before[2].get(op, 0) == count
    finally:
        for doc in reversed(docs[:]):
            remove(doc)
        if foreign_doc is not None:
            with main.connect() as runtime:
                scope(runtime, "Delta")
                assert runtime.execute("delete from documents where org=%s and id=%s",
                                       ("Delta", foreign_doc)).rowcount == 1
    print("Stage 59 CI: two novel explicit natural role questions, same canonical exact citation, person/near-miss/negated/wrong-type/conflict abstention, foreign/grant/CSRF denial and accounting passed", flush=True)


def check_deadline_due_question(send, post, authorized, main):
    """Independent fictional clock-due questions; frozen Stage49 stays unchanged."""
    docs = []
    foreign_doc = None
    calls = {"ask": 0, "citation": 0}
    filename = "Fictional Copper Shelf Deadline60.md"
    first = "The carton tag review deadline is 15:25."
    second = "**Parcel-shelf count deadline:** 4:15 pm"
    q1 = "By what time is the carton tag review due?"
    q2 = "By what time is the parcel-shelf count due?"
    no = {"answer": None, "reason": "No single explicit fact supports this question."}

    def scope(runtime, org):
        runtime.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))

    def snapshot():
        with main.connect() as runtime:
            scope(runtime, "Cedar")
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            operations = ["ask", "citation"]
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", operations)).fetchall()}
            audit = {r["operation"]: r["n"] for r in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", operations)).fetchall()}
            return counts, usage, audit

    def upload(name, lines, section="Current"):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={name.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            (f"# {section}\n" + "\n".join(lines) + "\n").encode(),
        )
        assert status == 200
        doc = json.loads(body)["id"]
        docs.append(doc)
        return doc

    def remove(doc):
        assert post("/api/Cedar/remove", {"id": doc}, authorized)[0] == 200
        docs.remove(doc)

    def invoke(op, payload):
        status, _, body = post(f"/api/Cedar/{op}", payload, authorized)
        assert status == 200
        calls[op] += 1
        return json.loads(body)

    def answer(question, doc, quote, line):
        value = invoke("ask", {"question": question})
        citation = value["citation"]
        assert type(citation) is int and citation > 0
        assert value == {"answer": f"{quote} [{citation}]", "citation": citation}
        evidence = invoke("citation", {"id": citation, "include_context": True})
        assert (evidence["doc"], evidence["version"], evidence["name"], evidence["quote"],
                evidence["first_line"], evidence["last_line"]) == (doc, 1, filename, quote, line, line)
        assert {"line": line, "text": quote} in evidence["context"]
        assert post("/api/Delta/citation", {"id": citation}, authorized)[0] == 403
        return citation

    def abstain(question):
        before = snapshot()[0]
        assert invoke("ask", {"question": question}) == no
        assert snapshot()[0] == before

    before = snapshot()
    try:
        primary = upload(filename, [first, second,
            "The fictional wax label deadline is not 13:25.",
            "The fictional card shelf deadline is 15:40 if approved.",
            "Fictional sample pouch deadline: 3 hours",
            "Fictional teal pouch deadline: 2030-07-01",
            "The fictional paper coil deadline is 25:20.",
        ])
        with main.connect() as runtime:
            scope(runtime, "Delta")
            foreign_lines = (first.replace("15:25", "16:25"),
                             "The fictional violet display deadline is 10:25.")
            foreign_doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Delta", "Fictional Foreign Deadline60.md", "# Current\n" + "\n".join(foreign_lines) + "\n"),
            ).fetchone()["id"]
            for number, quote in enumerate(foreign_lines, 2):
                runtime.execute(
                    "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                    ("Delta", foreign_doc, "Current", number, number, quote))
        cid1 = answer(q1, primary, first, 2)
        cid2 = answer(q2, primary, second, 3)
        assert cid1 != cid2
        assert invoke("ask", {"question": "What is the carton tag review deadline?"}) == {
            "answer": f"{first} [{cid1}]", "citation": cid1}
        assert post("/api/Delta/ask", {"question": q1}, authorized)[0] == 403
        no_csrf = {k: v for k, v in authorized.items() if k.lower() != "x-csrf-token"}
        assert post("/api/Cedar/ask", {"question": q1}, no_csrf)[0] == 403
        key = ("Cedar", "Mira")
        sql = "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s"
        with main.connect() as runtime:
            grants = {r["area"]: r["level"] for r in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge' and area in ('docs','qa')", key).fetchall()}
        assert grants == {"docs": 3, "qa": 3}
        try:
            for area in ("docs", "qa"):
                with main.connect() as runtime:
                    assert runtime.execute(sql, (0, *key, area)).rowcount == 1
                assert post("/api/Cedar/ask", {"question": q1}, authorized)[0] == 403
                with main.connect() as runtime:
                    assert runtime.execute(sql, (grants[area], *key, area)).rowcount == 1
        finally:
            with main.connect() as runtime:
                for area, level in grants.items():
                    assert runtime.execute(sql, (level, *key, area)).rowcount == 1
        for question in (
            "By what time is the fictional violet display due?",
            "When is the carton tag review due?",
            "On what date is the carton tag review due?",
            "By what time should the carton tags be reviewed?",
            "By what time is the carton tag review or parcel-shelf count due?",
            "By what time is the fictional wax label due?",
            "By what time is the fictional card shelf due?",
            "By what time is the fictional sample pouch due?",
            "By what time is the fictional teal pouch due?",
            "By what time is the fictional paper coil due?",
            "By what time is the unknown blue shelf due?",
        ):
            abstain(question)
        conditional = upload("Fictional Exceptions Deadline60.md",
            ["The fictional copper label deadline is 18:35."], "Exceptions")
        abstain("By what time is the fictional copper label due?")
        remove(conditional)
        for name, quote in (
            ("Fictional Duplicate Deadline60.md", first),
            ("Fictional Conflict Deadline60.md", first.replace("15:25", "16:25")),
        ):
            competitor = upload(name, [quote])
            abstain(q1)
            remove(competitor)
        after = snapshot()
        assert after[0] == (before[0][0] + 2, before[0][1])
        for op, count in calls.items():
            assert after[1].get(op, 0) - before[1].get(op, 0) == count
            assert after[2].get(op, 0) - before[2].get(op, 0) == count
    finally:
        for doc in reversed(docs[:]):
            remove(doc)
        if foreign_doc is not None:
            with main.connect() as runtime:
                scope(runtime, "Delta")
                assert runtime.execute("delete from documents where org=%s and id=%s",
                                       ("Delta", foreign_doc)).rowcount == 1
    print("Stage 60 CI: two novel clock-due questions, exact narrative and structured citation, near-miss/date/duration/invalid/negation/conflict abstention, foreign/grant/CSRF denial and accounting passed", flush=True)


def check_capacity_hold_question(send, post, authorized, main):
    """Independent fictional physical capacity questions with explicit count units."""
    docs = []
    foreign_doc = None
    calls = {"ask": 0, "citation": 0}
    filename = "Fictional Ochre Tray Capacity61.md"
    first = "The ochre parcel shelf capacity is 12 boxes."
    second = "The violet label-bin capacity is 1 package."
    q1 = "How many boxes can the ochre parcel shelf hold?"
    q2 = "How many packages can the violet label-bin hold?"
    no = {"answer": None, "reason": "No single explicit fact supports this question."}

    def scope(runtime, org):
        runtime.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))

    def snapshot():
        with main.connect() as runtime:
            scope(runtime, "Cedar")
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            operations = ["ask", "citation"]
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", operations)).fetchall()}
            audit = {r["operation"]: r["n"] for r in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", operations)).fetchall()}
            return counts, usage, audit

    def upload(name, lines, section="Current"):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={name.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            (f"# {section}\n" + "\n".join(lines) + "\n").encode(),
        )
        assert status == 200
        doc = json.loads(body)["id"]
        docs.append(doc)
        return doc

    def remove(doc):
        assert post("/api/Cedar/remove", {"id": doc}, authorized)[0] == 200
        docs.remove(doc)

    def invoke(op, payload):
        status, _, body = post(f"/api/Cedar/{op}", payload, authorized)
        assert status == 200
        calls[op] += 1
        return json.loads(body)

    def answer(question, doc, quote, line):
        value = invoke("ask", {"question": question})
        citation = value["citation"]
        assert type(citation) is int and citation > 0
        assert value == {"answer": f"{quote} [{citation}]", "citation": citation}
        evidence = invoke("citation", {"id": citation, "include_context": True})
        assert (evidence["doc"], evidence["version"], evidence["name"], evidence["quote"],
                evidence["first_line"], evidence["last_line"]) == (doc, 1, filename, quote, line, line)
        assert {"line": line, "text": quote} in evidence["context"]
        assert post("/api/Delta/citation", {"id": citation}, authorized)[0] == 403
        return citation

    def abstain(question):
        before = snapshot()[0]
        assert invoke("ask", {"question": question}) == no
        assert snapshot()[0] == before

    before = snapshot()
    try:
        primary = upload(filename, [first, second,
            "The fictional wax tray capacity is not 13 boxes.",
            "The fictional card shelf capacity is 5 boxes if approved.",
            "Fictional sample pouch capacity: 3 hours",
            "Fictional teal pouch capacity: 12 boxes",
            "The fictional paper coil capacity is 0 boxes.",
            "The fictional indigo rack limit is 5 boxes.",
        ])
        with main.connect() as runtime:
            scope(runtime, "Delta")
            foreign_lines = (first.replace("12 boxes", "13 boxes"),
                             "The fictional green display capacity is 10 boxes.")
            foreign_doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Delta", "Fictional Foreign Capacity61.md", "# Current\n" + "\n".join(foreign_lines) + "\n"),
            ).fetchone()["id"]
            for number, quote in enumerate(foreign_lines, 2):
                runtime.execute(
                    "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                    ("Delta", foreign_doc, "Current", number, number, quote))
        cid1 = answer(q1, primary, first, 2)
        cid2 = answer(q2, primary, second, 3)
        assert cid1 != cid2
        assert invoke("ask", {"question": "What is the ochre parcel shelf capacity?"}) == {
            "answer": f"{first} [{cid1}]", "citation": cid1}
        assert post("/api/Delta/ask", {"question": q1}, authorized)[0] == 403
        no_csrf = {k: v for k, v in authorized.items() if k.lower() != "x-csrf-token"}
        assert post("/api/Cedar/ask", {"question": q1}, no_csrf)[0] == 403
        key = ("Cedar", "Mira")
        sql = "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s"
        with main.connect() as runtime:
            grants = {r["area"]: r["level"] for r in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge' and area in ('docs','qa')", key).fetchall()}
        assert grants == {"docs": 3, "qa": 3}
        try:
            for area in ("docs", "qa"):
                with main.connect() as runtime:
                    assert runtime.execute(sql, (0, *key, area)).rowcount == 1
                assert post("/api/Cedar/ask", {"question": q1}, authorized)[0] == 403
                with main.connect() as runtime:
                    assert runtime.execute(sql, (grants[area], *key, area)).rowcount == 1
        finally:
            with main.connect() as runtime:
                for area, level in grants.items():
                    assert runtime.execute(sql, (level, *key, area)).rowcount == 1
        for question in (
            "How many boxes can the fictional green display hold?",
            "How many items can the ochre parcel shelf hold?",
            "How many boxes can we put on the ochre parcel shelf?",
            "How many visitors can the ochre parcel shelf hold?",
            "How many boxes can the ochre parcel shelf or violet label-bin hold?",
            "How many boxes can the fictional wax tray hold?",
            "How many boxes can the fictional card shelf hold?",
            "How many boxes can the fictional sample pouch hold?",
            "How many boxes can the fictional teal pouch hold?",
            "How many boxes can the fictional paper coil hold?",
            "How many boxes can the fictional indigo rack hold?",
            "How many boxes can the unknown blue shelf hold?",
        ):
            abstain(question)
        conditional = upload("Fictional Exceptions Capacity61.md",
            ["The fictional copper rack capacity is 8 boxes."], "Exceptions")
        abstain("How many boxes can the fictional copper rack hold?")
        remove(conditional)
        for name, quote in (
            ("Fictional Duplicate Capacity61.md", first),
            ("Fictional Conflict Capacity61.md", first.replace("12 boxes", "13 boxes")),
        ):
            competitor = upload(name, [quote])
            abstain(q1)
            remove(competitor)
        after = snapshot()
        assert after[0] == (before[0][0] + 2, before[0][1])
        for op, count in calls.items():
            assert after[1].get(op, 0) - before[1].get(op, 0) == count
            assert after[2].get(op, 0) - before[2].get(op, 0) == count
    finally:
        for doc in reversed(docs[:]):
            remove(doc)
        if foreign_doc is not None:
            with main.connect() as runtime:
                scope(runtime, "Delta")
                assert runtime.execute("delete from documents where org=%s and id=%s",
                                       ("Delta", foreign_doc)).rowcount == 1
    print("Stage 61 CI: two novel physical capacity count questions, exact unit/singular/plural and canonical citation, unsupported unit/limit/negation/near-miss/conflict abstention, foreign/grant/CSRF and accounting passed", flush=True)


def check_inspection_frequency_question(send, post, authorized, main):
    """Independent fictional interval-frequency questions with exact duration evidence."""
    docs = []
    foreign_doc = None
    calls = {"ask": 0, "citation": 0}
    filename = "Fictional Lilac Shelf Interval62.md"
    first = "The lilac brochure shelf inspection interval is 3 days."
    second = "**Amber paper-tray inspection interval:** 1 hour"
    q1 = "How often should the lilac brochure shelf be inspected?"
    q2 = "How often should the amber paper-tray be inspected?"
    no = {"answer": None, "reason": "No single explicit fact supports this question."}

    def scope(runtime, org):
        runtime.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))

    def snapshot():
        with main.connect() as runtime:
            scope(runtime, "Cedar")
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            operations = ["ask", "citation"]
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", operations)).fetchall()}
            audit = {r["operation"]: r["n"] for r in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", operations)).fetchall()}
            return counts, usage, audit

    def upload(name, lines, section="Current"):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={name.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            (f"# {section}\n" + "\n".join(lines) + "\n").encode(),
        )
        assert status == 200
        doc = json.loads(body)["id"]
        docs.append(doc)
        return doc

    def remove(doc):
        assert post("/api/Cedar/remove", {"id": doc}, authorized)[0] == 200
        docs.remove(doc)

    def invoke(op, payload):
        status, _, body = post(f"/api/Cedar/{op}", payload, authorized)
        assert status == 200
        calls[op] += 1
        return json.loads(body)

    def answer(question, doc, quote, line):
        value = invoke("ask", {"question": question})
        citation = value["citation"]
        assert type(citation) is int and citation > 0
        assert value == {"answer": f"{quote} [{citation}]", "citation": citation}
        evidence = invoke("citation", {"id": citation, "include_context": True})
        assert (evidence["doc"], evidence["version"], evidence["name"], evidence["quote"],
                evidence["first_line"], evidence["last_line"]) == (doc, 1, filename, quote, line, line)
        assert {"line": line, "text": quote} in evidence["context"]
        assert post("/api/Delta/citation", {"id": citation}, authorized)[0] == 403
        return citation

    def abstain(question):
        before = snapshot()[0]
        assert invoke("ask", {"question": question}) == no
        assert snapshot()[0] == before

    before = snapshot()
    try:
        primary = upload(filename, [first, second,
            "The fictional wax tray inspection interval is not 3 days.",
            "The fictional card shelf inspection interval is 2 hours if approved.",
            "Fictional sample pouch inspection interval: 07:30",
            "Fictional teal pouch inspection interval: 2 weeks",
            "The fictional paper coil inspection interval is 0 days.",
            "The fictional indigo rack retention period is 5 days.",
            "Fictional ivory pouch inspection interval: 1 days",
        ])
        with main.connect() as runtime:
            scope(runtime, "Delta")
            foreign_lines = (first.replace("3 days", "4 days"),
                             "The fictional green display inspection interval is 4 hours.")
            foreign_doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Delta", "Fictional Foreign Interval62.md", "# Current\n" + "\n".join(foreign_lines) + "\n"),
            ).fetchone()["id"]
            for number, quote in enumerate(foreign_lines, 2):
                runtime.execute(
                    "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                    ("Delta", foreign_doc, "Current", number, number, quote))
        cid1 = answer(q1, primary, first, 2)
        cid2 = answer(q2, primary, second, 3)
        assert cid1 != cid2
        assert invoke("ask", {"question": "What is the lilac brochure shelf inspection interval?"}) == {
            "answer": f"{first} [{cid1}]", "citation": cid1}
        assert post("/api/Delta/ask", {"question": q1}, authorized)[0] == 403
        no_csrf = {k: v for k, v in authorized.items() if k.lower() != "x-csrf-token"}
        assert post("/api/Cedar/ask", {"question": q1}, no_csrf)[0] == 403
        key = ("Cedar", "Mira")
        sql = "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s"
        with main.connect() as runtime:
            grants = {r["area"]: r["level"] for r in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge' and area in ('docs','qa')", key).fetchall()}
        assert grants == {"docs": 3, "qa": 3}
        try:
            for area in ("docs", "qa"):
                with main.connect() as runtime:
                    assert runtime.execute(sql, (0, *key, area)).rowcount == 1
                assert post("/api/Cedar/ask", {"question": q1}, authorized)[0] == 403
                with main.connect() as runtime:
                    assert runtime.execute(sql, (grants[area], *key, area)).rowcount == 1
        finally:
            with main.connect() as runtime:
                for area, level in grants.items():
                    assert runtime.execute(sql, (level, *key, area)).rowcount == 1
        for question in (
            "How often should the fictional green display be inspected?",
            "How frequently should the lilac brochure shelves be examined?",
            "How long should the lilac brochure shelf be retained?",
            "How often should the lilac brochure shelf or amber paper-tray be inspected?",
            "How often should the fictional wax tray be inspected?",
            "How often should the fictional card shelf be inspected?",
            "How often should the fictional sample pouch be inspected?",
            "How often should the fictional teal pouch be inspected?",
            "How often should the fictional paper coil be inspected?",
            "How often should the fictional indigo rack be inspected?",
            "How often should the fictional ivory pouch be inspected?",
            "How often should the unknown blue shelf be inspected?",
        ):
            abstain(question)
        conditional = upload("Fictional Exceptions Interval62.md",
            ["Fictional copper rack inspection interval: 2 hours"], "Exceptions")
        abstain("How often should the fictional copper rack be inspected?")
        remove(conditional)
        for name, quote in (
            ("Fictional Duplicate Interval62.md", first),
            ("Fictional Conflict Interval62.md", first.replace("3 days", "4 days")),
        ):
            competitor = upload(name, [quote])
            abstain(q1)
            remove(competitor)
        after = snapshot()
        assert after[0] == (before[0][0] + 2, before[0][1])
        for op, count in calls.items():
            assert after[1].get(op, 0) - before[1].get(op, 0) == count
            assert after[2].get(op, 0) - before[2].get(op, 0) == count
    finally:
        for doc in reversed(docs[:]):
            remove(doc)
        if foreign_doc is not None:
            with main.connect() as runtime:
                scope(runtime, "Delta")
                assert runtime.execute("delete from documents where org=%s and id=%s",
                                       ("Delta", foreign_doc)).rowcount == 1
    print("Stage 62 CI: two novel inspection-frequency duration questions, exact narrative/structured units and canonical citation, wrong type/unit/retention/negation/near-miss/conflict abstention, foreign/grant/CSRF and accounting passed", flush=True)


def check_required_form(send, post, authorized, main):
    """Qualify explicit required form identifier against the real HTTPS reviewer."""
    name = "Fictional Room Form.md"
    quote = "The room handover required form is FORM-123."
    question = "What is the room handover required form?"

    def upload(filename, line, section="Current"):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={filename.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            f"# {section}\n{line}\n".encode(),
        )
        assert status == 200, "Form fixture upload failed"
        return json.loads(body)["id"]

    def invoke(org, op, payload):
        return post(f"/api/{org}/{op}", payload, authorized)

    def citations():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            return runtime.execute("select count(*) n from citations").fetchone()["n"]

    def abstain(document):
        before = citations()
        status, _, body = invoke("Cedar", "suggestions", {"id": document})
        assert status == 200 and json.loads(body) == [], "Unsupported form was suggested"
        status, _, body = invoke("Cedar", "ask", {"question": question})
        assert status == 200 and json.loads(body) == {
            "answer": None, "reason": "No single explicit fact supports this question.",
        }, "Unsupported form was answered"
        assert citations() == before, "Abstention created a citation"

    doc = upload(name, quote)
    status, _, body = invoke("Cedar", "suggestions", {"id": doc})
    assert status == 200 and json.loads(body) == [question]
    status, _, body = invoke("Cedar", "ask", {"question": question})
    assert status == 200
    answer = json.loads(body)
    citation = answer["citation"]
    assert answer["answer"] == f"{quote} [{citation}]"
    status, _, body = invoke("Cedar", "citation", {"id": citation, "include_context": True})
    assert status == 200
    evidence = json.loads(body)
    assert (evidence["name"], evidence["quote"], evidence["first_line"], evidence["last_line"]) == (
        name, quote, 2, 2,
    )
    assert {"line": 2, "text": quote} in evidence["context"]
    for op, payload in (
        ("suggestions", {"id": doc}), ("ask", {"question": question}), ("citation", {"id": citation}),
    ):
        assert invoke("Delta", op, payload)[0] == 403, "Foreign form operation was accepted"
    for filename, other in (
        ("Fictional Room Form Copy.md", quote),
        ("Fictional Room Form Conflict.md", quote.replace("FORM-123", "FORM-456")),
    ):
        competitor = upload(filename, other)
        abstain(doc)
        assert invoke("Cedar", "remove", {"id": competitor})[0] == 200
    assert invoke("Cedar", "remove", {"id": doc})[0] == 200
    for filename, line, section in (
        ("Fictional Room Form Draft.md", quote, "Draft"),
        ("Fictional Room Form Condition.md", quote[:-1] + " if approved.", "Current"),
        ("Fictional Room Form Access.md", quote, "Access"),
        ("Fictional Room Form Invalid.md", quote.replace("FORM-123", "FORM-12"), "Current"),
    ):
        unsupported = upload(filename, line, section)
        abstain(unsupported)
        assert invoke("Cedar", "remove", {"id": unsupported})[0] == 200
    print("Stage 39 CI: form suggestion, exact citation, tenant denial and citation-free abstention passed", flush=True)


def check_escalation_fields(send, post, authorized, main):
    """Qualify both explicit escalation fields against the real HTTPS reviewer."""
    cases = (
        ("Room Escalation Role", "The room handover escalation role is Duty Manager.",
         "What is the room handover escalation role?",
         "The room handover escalation role is Shift Manager.",
         "The room handover escalation role is Casey."),
        ("Room Escalation Window", "The room handover escalation window is 15 minutes.",
         "What is the room handover escalation window?",
         "The room handover escalation window is 20 minutes.",
         "The room handover escalation window is 0 minutes."),
    )
    for label, quote, question, conflict, invalid in cases:
        name = f"Fictional {label}.md"
        def upload(filename, line, section="Current"):
            status, _, body = send(
                "POST", f"/api/Cedar/upload?name={filename.replace(' ', '%20')}",
                authorized | {"Content-Type": "application/octet-stream"},
                f"# {section}\n{line}\n".encode(),
            )
            assert status == 200, "Escalation fixture upload failed"
            return json.loads(body)["id"]

        def invoke(org, op, payload):
            return post(f"/api/{org}/{op}", payload, authorized)

        def citations():
            with main.connect() as runtime:
                runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
                return runtime.execute("select count(*) n from citations").fetchone()["n"]

        def abstain(document):
            before = citations()
            status, _, body = invoke("Cedar", "suggestions", {"id": document})
            assert status == 200 and json.loads(body) == [], "Unsupported escalation field was suggested"
            status, _, body = invoke("Cedar", "ask", {"question": question})
            assert status == 200 and json.loads(body) == {
                "answer": None, "reason": "No single explicit fact supports this question.",
            }, "Unsupported escalation field was answered"
            assert citations() == before, "Abstention created a citation"

        doc = upload(name, quote)
        status, _, body = invoke("Cedar", "suggestions", {"id": doc})
        assert status == 200 and json.loads(body) == [question]
        status, _, body = invoke("Cedar", "ask", {"question": question})
        assert status == 200
        answer = json.loads(body)
        citation = answer["citation"]
        assert answer["answer"] == f"{quote} [{citation}]"
        status, _, body = invoke("Cedar", "citation", {"id": citation, "include_context": True})
        assert status == 200
        evidence = json.loads(body)
        assert (evidence["name"], evidence["quote"], evidence["first_line"], evidence["last_line"]) == (
            name, quote, 2, 2,
        )
        assert {"line": 2, "text": quote} in evidence["context"]
        for op, payload in (
            ("suggestions", {"id": doc}), ("ask", {"question": question}), ("citation", {"id": citation}),
        ):
            assert invoke("Delta", op, payload)[0] == 403, "Foreign escalation field operation was accepted"
        for filename, other in (
            (f"Fictional {label} Copy.md", quote),
            (f"Fictional {label} Conflict.md", conflict),
        ):
            competitor = upload(filename, other)
            abstain(doc)
            assert invoke("Cedar", "remove", {"id": competitor})[0] == 200
        assert invoke("Cedar", "remove", {"id": doc})[0] == 200
        for filename, line, section in (
            (f"Fictional {label} Draft.md", quote, "Draft"),
            (f"Fictional {label} Condition.md", quote[:-1] + " if approved.", "Current"),
            (f"Fictional {label} Access.md", quote, "Access"),
            (f"Fictional {label} Invalid.md", invalid, "Current"),
        ):
            unsupported = upload(filename, line, section)
            abstain(unsupported)
            assert invoke("Cedar", "remove", {"id": unsupported})[0] == 200
    print("Stage 40–41 CI: escalation role and window suggestion, exact citation, tenant denial and citation-free abstention passed", flush=True)


def check_narrative_prerequisite(send, post, authorized, main):
    name = "Fictional Room Handover Prerequisite.md"
    field = "room handover prerequisite"
    question = f"What is the {field}?"
    quote = f"The {field} is completion of the inventory check."
    conflict = f"The {field} is completion of the stock count."
    docs = []
    foreign = None
    key = ("Cedar", "Mira")
    calls = {"ask": 0, "citation": 0}

    def upload(filename, text, section="Current"):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={filename.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            f"# {section}\n{text}\n".encode(),
        )
        assert status == 200
        doc = json.loads(body)["id"]
        docs.append(doc)
        return doc

    def invoke(op, payload):
        status, _, body = post(f"/api/Cedar/{op}", payload, authorized)
        assert status == 200
        if op in calls:
            calls[op] += 1
        return json.loads(body)

    def remove(doc):
        assert post("/api/Cedar/remove", {"id": doc}, authorized)[0] == 200
        docs.remove(doc)

    def snapshot():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            operations = ["ask", "citation", "suggestions"]
            usage = {row["operation"]: row["total"] for row in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", operations),
            ).fetchall()}
            audit = {row["operation"]: row["n"] for row in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", operations),
            ).fetchall()}
            return counts, usage, audit

    def abstain(doc=None, requested=question):
        before = snapshot()[0]
        if doc is not None:
            assert invoke("suggestions", {"id": doc}) == []
        assert invoke("ask", {"question": requested}) == {
            "answer": None, "reason": "No single explicit fact supports this question.",
        }
        assert snapshot()[0] == before

    def grant(area, level):
        with main.connect() as runtime:
            assert runtime.execute(
                "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s",
                (level, *key, area),
            ).rowcount == 1

    before = snapshot()
    original_grants = None
    try:
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Delta",))
            foreign = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Delta", "Fictional Foreign Prerequisite.md", "# Current\n" + conflict + "\n"),
            ).fetchone()["id"]
            runtime.execute(
                "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                ("Delta", foreign, "Current", 2, 2, conflict),
            )
        abstain()
        doc = upload(name, quote)
        assert invoke("suggestions", {"id": doc}) == [question]
        answer = invoke("ask", {"question": question})
        citation = answer["citation"]
        assert answer["answer"] == f"{quote} [{citation}]"
        evidence = invoke("citation", {"id": citation, "include_context": True})
        assert (evidence["doc"], evidence["name"], evidence["quote"], evidence["first_line"],
                evidence["last_line"], evidence["version"]) == (doc, name, quote, 2, 2, 1)
        assert {"line": 2, "text": quote} in evidence["context"]
        assert snapshot()[0] == (before[0][0] + 1, before[0][1])
        assert post("/api/Cedar/suggestions", {"id": foreign}, authorized)[0] == 404
        for op, payload in (
            ("ask", {"question": question}), ("suggestions", {"id": doc}),
            ("citation", {"id": citation}),
        ):
            assert post(f"/api/Delta/{op}", payload, authorized)[0] == 403
            no_csrf = {k: v for k, v in authorized.items() if k.lower() != "x-csrf-token"}
            assert post(f"/api/Cedar/{op}", payload, no_csrf)[0] == 403

        with main.connect() as runtime:
            original_grants = dict((row["area"], row["level"]) for row in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge' and area in ('qa','docs')", key,
            ).fetchall())
        assert original_grants == {"qa": 3, "docs": 3}
        for area in ("qa", "docs"):
            grant(area, 0)
            for op, payload in (("ask", {"question": question}), ("suggestions", {"id": doc})):
                assert post(f"/api/Cedar/{op}", payload, authorized)[0] == 403
            grant(area, original_grants[area])

        for number, other in enumerate((quote, conflict, f"The {field} is not completion of the inventory check."), 1):
            competitor = upload(f"Fictional Prerequisite Conflict {number}.md", other)
            abstain(doc)
            remove(competitor)
        abstain(requested="What should I finish before room handover?")
        remove(doc)
        for number, (line, section) in enumerate((
            (quote, "Draft"), (quote, "Exceptions"), (quote, "Security"),
            (f"The {field} is completion of the inventory check if needed.", "Current"),
            (f"The {field} is completion of the payment review.", "Current"),
            (f"The {field} is completion of the inventory check or stock count.", "Current"),
            (f"{field}: inventory check", "Current"),
        ), 1):
            unsupported = upload(f"Fictional Unsupported Prerequisite {number}.md", line, section)
            abstain(unsupported)
            remove(unsupported)
        after = snapshot()
        assert after[0] == before[0], "Prerequisite qualification left citation/action rows"
        for op in ("ask", "citation", "suggestions"):
            expected = calls.get(op, 0)
            assert after[1].get(op, 0) == before[1].get(op, 0) + expected
            assert after[2].get(op, 0) == before[2].get(op, 0) + expected
    finally:
        if original_grants is not None:
            for area, level in original_grants.items():
                grant(area, level)
        for doc in reversed(docs[:]):
            remove(doc)
        if foreign is not None:
            with main.connect() as runtime:
                runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Delta",))
                assert runtime.execute("delete from documents where org=%s and id=%s",
                                       ("Delta", foreign)).rowcount == 1
    print("Stage 47 CI: explicit completed routine prerequisite, exact source and citation, tenant/role/CSRF denial, conflict/negation abstention and audit passed", flush=True)


def check_required_acknowledgement(send, post, authorized, main):
    name = "Fictional Room Handover Acknowledgement.md"
    field = "room handover required acknowledgement"
    question = f"What is the {field}?"
    quote = f"The {field} is a handover log entry."
    conflict = f"The {field} is a shift log entry."
    docs = []
    foreign = None
    key = ("Cedar", "Mira")
    calls = {"ask": 0, "citation": 0}

    def upload(filename, text, section="Current"):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={filename.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            f"# {section}\n{text}\n".encode(),
        )
        assert status == 200
        doc = json.loads(body)["id"]
        docs.append(doc)
        return doc

    def invoke(op, payload):
        status, _, body = post(f"/api/Cedar/{op}", payload, authorized)
        assert status == 200
        if op in calls:
            calls[op] += 1
        return json.loads(body)

    def remove(doc):
        assert post("/api/Cedar/remove", {"id": doc}, authorized)[0] == 200
        docs.remove(doc)

    def snapshot():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            operations = ["ask", "citation", "suggestions"]
            usage = {row["operation"]: row["total"] for row in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", operations),
            ).fetchall()}
            audit = {row["operation"]: row["n"] for row in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", operations),
            ).fetchall()}
            return counts, usage, audit

    def abstain(doc=None, requested=question):
        before = snapshot()[0]
        if doc is not None:
            assert invoke("suggestions", {"id": doc}) == []
        assert invoke("ask", {"question": requested}) == {
            "answer": None, "reason": "No single explicit fact supports this question.",
        }
        assert snapshot()[0] == before

    def grant(area, level):
        with main.connect() as runtime:
            assert runtime.execute(
                "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s",
                (level, *key, area),
            ).rowcount == 1

    before = snapshot()
    original_grants = None
    try:
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Delta",))
            foreign = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Delta", "Fictional Foreign Acknowledgement.md", "# Current\n" + conflict + "\n"),
            ).fetchone()["id"]
            runtime.execute(
                "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                ("Delta", foreign, "Current", 2, 2, conflict),
            )
        abstain()
        doc = upload(name, quote)
        assert invoke("suggestions", {"id": doc}) == [question]
        answer = invoke("ask", {"question": question})
        citation = answer["citation"]
        assert answer["answer"] == f"{quote} [{citation}]"
        evidence = invoke("citation", {"id": citation, "include_context": True})
        assert (evidence["doc"], evidence["name"], evidence["quote"], evidence["first_line"],
                evidence["last_line"], evidence["version"]) == (doc, name, quote, 2, 2, 1)
        assert {"line": 2, "text": quote} in evidence["context"]
        assert snapshot()[0] == (before[0][0] + 1, before[0][1])
        assert post("/api/Cedar/suggestions", {"id": foreign}, authorized)[0] == 404
        for op, payload in (
            ("ask", {"question": question}), ("suggestions", {"id": doc}),
            ("citation", {"id": citation}),
        ):
            assert post(f"/api/Delta/{op}", payload, authorized)[0] == 403
            no_csrf = {k: v for k, v in authorized.items() if k.lower() != "x-csrf-token"}
            assert post(f"/api/Cedar/{op}", payload, no_csrf)[0] == 403

        with main.connect() as runtime:
            original_grants = dict((row["area"], row["level"]) for row in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge' and area in ('qa','docs')", key,
            ).fetchall())
        assert original_grants == {"qa": 3, "docs": 3}
        for area in ("qa", "docs"):
            grant(area, 0)
            for op, payload in (("ask", {"question": question}), ("suggestions", {"id": doc})):
                assert post(f"/api/Cedar/{op}", payload, authorized)[0] == 403
            grant(area, original_grants[area])

        for number, other in enumerate((quote, conflict, f"The {field} is not a handover log entry."), 1):
            competitor = upload(f"Fictional Acknowledgement Conflict {number}.md", other)
            abstain(doc)
            remove(competitor)
        abstain(requested="Has room handover been acknowledged?")
        remove(doc)
        for number, (line, section) in enumerate((
            (quote, "Draft"), (quote, "Exceptions"), (quote, "Security"),
            (f"The {field} is a handover log entry if needed.", "Current"),
            (f"The {field} is a signed approval.", "Current"),
            (f"The {field} is a handover log entry or a shift log entry.", "Current"),
            (f"{field}: a handover log entry", "Current"),
        ), 1):
            unsupported = upload(f"Fictional Unsupported Acknowledgement {number}.md", line, section)
            abstain(unsupported)
            remove(unsupported)
        after = snapshot()
        assert after[0] == before[0], "Acknowledgement qualification left citation/action rows"
        for op in ("ask", "citation", "suggestions"):
            expected = calls.get(op, 0)
            assert after[1].get(op, 0) == before[1].get(op, 0) + expected
            assert after[2].get(op, 0) == before[2].get(op, 0) + expected
    finally:
        if original_grants is not None:
            for area, level in original_grants.items():
                grant(area, level)
        for doc in reversed(docs[:]):
            remove(doc)
        if foreign is not None:
            with main.connect() as runtime:
                runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Delta",))
                assert runtime.execute("delete from documents where org=%s and id=%s",
                                       ("Delta", foreign)).rowcount == 1
    print("Stage 48 CI: explicit required acknowledgement record, exact source and citation, tenant/role/CSRF denial, conflict/negation abstention and audit passed", flush=True)


def check_passage_search(send, post, authorized, main):
    """Exercise the separate literal discovery API over real HTTPS and PostgreSQL."""
    op = "passage-search"
    path = f"/api/Cedar/{op}"
    name = "Fictional Tray Search.md"
    literal = "  Check MIXED_50% [tray]."
    near = "Check MIXEDx50a [tray]."
    marker = "Fictional stage42 cap marker"
    docs = []
    foreign = None

    def upload(filename, lines):
        status, _, body = send(
            "POST", f"/api/Cedar/upload?name={filename.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"},
            ("# Current\n" + "\n".join(lines) + "\n").encode(),
        )
        assert status == 200, "Discovery fixture upload failed"
        doc = json.loads(body)["id"]
        docs.append(doc)
        return doc

    def remove(doc):
        assert post("/api/Cedar/remove", {"id": doc}, authorized)[0] == 200
        docs.remove(doc)

    def snapshot():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            citations = runtime.execute("select count(*) n from citations").fetchone()["n"]
            actions = runtime.execute("select count(*) n from actions").fetchone()["n"]
            metered = runtime.execute(
                "select coalesce(sum(total),0) n from usage where org=%s and operation=%s",
                ("Cedar", op),
            ).fetchone()["n"]
            audited = runtime.execute(
                "select count(*) n from audit where org=%s and actor=%s and operation=%s",
                ("Cedar", "Mira", op),
            ).fetchone()["n"]
            return citations, actions, metered, audited

    calls = 0

    def search(term, doc=None, also=None, any_phrase=False):
        nonlocal calls
        payload = {"target": term} if doc is None else {"target": term, "id": doc}
        if also is not None:
            payload["target_also"] = also
        if any_phrase:
            payload["match_any"] = True
        status, _, body = post(path, payload, authorized)
        assert status == 200, "Literal passage discovery failed"
        calls += 1
        response = json.loads(body)
        assert set(response) == {"matches", "truncated"}
        assert type(response["truncated"]) is bool and isinstance(response["matches"], list)
        return response

    def evidence(row, doc, filename, line, quote):
        assert set(row) == {"passage", "doc", "quote", "first_line", "last_line",
                            "section", "version", "name"}
        assert type(row["passage"]) is int and row["passage"] > 0
        assert (row["doc"], row["name"], row["version"], row["section"],
                row["first_line"], row["last_line"], row["quote"]) == (
            doc, filename, 1, "Current", line, line, quote,
        )

    try:
        primary = upload(name, [literal, near])
        # Insert one fictional control directly through the restricted tenant-bound
        # runtime. No Delta login or credentials are needed for this isolation probe.
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Delta",))
            foreign_quote = "Check MIXED_50% [tray]. Foreign-only Stage42 needle."
            foreign = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Delta", "Fictional Foreign Search.md", "# Current\n" + foreign_quote + "\n"),
            ).fetchone()["id"]
            runtime.execute(
                "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                ("Delta", foreign, "Current", 2, 2, foreign_quote),
            )
        before = snapshot()
        result = search(" mixed_50% [TRAY]. ")
        assert result["truncated"] is False and len(result["matches"]) == 1
        evidence(result["matches"][0], primary, name, 2, literal)
        assert search("MIXED_50% [tray].", primary) == result
        assert search("[tray].", primary, " mixed_50% ") == result
        assert search("[tray].", also="MIXED_50%") == result
        assert search("MIXED_50%", primary, "MIXEDx50a") == {"matches": [], "truncated": False}
        assert search("[tray].", also="Foreign-only Stage42 needle") == {"matches": [], "truncated": False}
        alternatives = search("MIXED_50%", primary, "MIXEDx50a", any_phrase=True)
        assert alternatives["truncated"] is False and len(alternatives["matches"]) == 2
        evidence(alternatives["matches"][0], primary, name, 2, literal)
        evidence(alternatives["matches"][1], primary, name, 3, near)
        # The OR is contained inside both the current tenant and scope.
        assert search("MIXED_50%", also="Foreign-only Stage42 needle", any_phrase=True) == result
        assert search("Foreign-only Stage42 needle", primary, "not found", any_phrase=True) == {"matches": [], "truncated": False}
        assert post(path, {"target": "MIXED_50%", "match_any": True}, authorized)[0] == 422
        for invalid_mode in ("true", 1, None, ["any"]):
            assert post(path, {"target": "MIXED_50%", "target_also": "MIXEDx50a", "match_any": invalid_mode}, authorized)[0] == 422
        for invalid_also in ("", "   ", "\nneedle", "needle\t", "x" * 121, None, 7, True, ["tray"]):
            assert post(path, {"target": "[tray].", "target_also": invalid_also}, authorized)[0] == 422
        for invalid in (0, -1, True, 1.5, "7", 2**53, None):
            assert post(path, {"target": "MIXED_50%", "id": invalid}, authorized)[0] == 422
        foreign_status, _, foreign_body = post(path, {"target": "MIXED_50%", "id": foreign}, authorized)
        absent_status, _, absent_body = post(path, {"target": "MIXED_50%", "id": 2**53 - 1}, authorized)
        assert foreign_status == absent_status == 404 and json.loads(foreign_body) == json.loads(absent_body)
        assert search("Foreign-only Stage42 needle") == {"matches": [], "truncated": False}
        assert search("No matching fictional passage phrase") == {"matches": [], "truncated": False}
        for target in ("", "   ", "\nneedle", "needle\t", "x" * 121):
            assert post(path, {"target": target}, authorized)[0] == 422
        assert post("/api/Delta/passage-search", {"target": "MIXED_50%"}, authorized)[0] == 403
        no_csrf = {key: value for key, value in authorized.items() if key.lower() != "x-csrf-token"}
        assert post(path, {"target": "MIXED_50%"}, no_csrf)[0] == 403
        assert post(path, {"target": "[tray].", "target_also": "MIXED_50%"}, no_csrf)[0] == 403
        assert post("/api/Delta/passage-search", {"target": "[tray].", "target_also": "MIXED_50%"}, authorized)[0] == 403
        assert post(path, {"target": "[tray].", "target_also": "MIXED_50%", "id": foreign}, authorized)[0] == 404
        any_payload = {"target": "MIXED_50%", "target_also": "MIXEDx50a", "match_any": True}
        assert post(path, any_payload, no_csrf)[0] == 403
        assert post("/api/Delta/passage-search", any_payload, authorized)[0] == 403
        assert post(path, any_payload | {"id": foreign}, authorized)[0] == 404

        # Revoke the synthetic owner's document grant inside this disposable
        # database only, and restore the original value even on assertion failure.
        key = ("Cedar", "Mira")
        sql = "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s"

        def set_grants(**levels):
            with main.connect() as runtime:
                for area, level in levels.items():
                    assert runtime.execute(sql, (level, *key, area)).rowcount == 1

        with main.connect() as runtime:
            grants = dict((row["area"], row["level"]) for row in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge' and area in ('docs','qa','module')",
                key,
            ).fetchall())
            assert grants == {"docs": 3, "qa": 3, "module": 3}
        try:
            set_grants(docs=0)
            assert post(path, {"target": "MIXED_50%"}, authorized)[0] == 403
            assert post(path, {"target": "MIXED_50%", "id": primary}, authorized)[0] == 403
            assert post(path, {"target": "[tray].", "target_also": "MIXED_50%"}, authorized)[0] == 403
            assert post(path, any_payload, authorized)[0] == 403
            set_grants(docs=1, qa=0)
            assert search("MIXED_50% [tray].") == result
            assert search("MIXED_50% [tray].", primary) == result
            assert search("[tray].", primary, "MIXED_50%") == result
            assert search("MIXED_50%", primary, "MIXEDx50a", any_phrase=True) == alternatives
            set_grants(module=0)
            assert post(path, {"target": "MIXED_50%"}, authorized)[0] == 403
        finally:
            set_grants(**grants)
        assert search("MIXED_50% [tray].") == result

        lines = [f"{marker} {number:02d}." for number in range(1, 21)]
        capped_name = "Fictional Cap Search.md"
        capped = upload(capped_name, lines)
        twenty = search(marker)
        assert twenty["truncated"] is False and len(twenty["matches"]) == 20
        for number, (row, quote) in enumerate(zip(twenty["matches"], lines), 2):
            evidence(row, capped, capped_name, number, quote)
        extra = upload("Fictional Extra Search.md", [marker + " 21."])
        assert search(marker) == {"matches": twenty["matches"], "truncated": True}
        narrowed = search(marker, also="21.")
        assert narrowed["truncated"] is False and len(narrowed["matches"]) == 1
        evidence(narrowed["matches"][0], extra, "Fictional Extra Search.md", 2, marker + " 21.")
        assert search(marker, capped, "21.") == {"matches": [], "truncated": False}
        union = search(marker + " 20.", also=marker + " 21.", any_phrase=True)
        assert union["truncated"] is False and len(union["matches"]) == 2
        evidence(union["matches"][0], capped, capped_name, 21, marker + " 20.")
        evidence(union["matches"][1], extra, "Fictional Extra Search.md", 2, marker + " 21.")
        assert search(marker + " 20.", capped, marker + " 21.", any_phrase=True) == {"matches": union["matches"][:1], "truncated": False}
        assert search(marker, capped) == twenty
        assert search(marker, primary) == {"matches": [], "truncated": False}
        scoped_extra = search(marker, extra)
        assert scoped_extra["truncated"] is False and len(scoped_extra["matches"]) == 1
        evidence(scoped_extra["matches"][0], extra, "Fictional Extra Search.md", 2, marker + " 21.")
        remove(extra)
        assert post(path, {"target": marker, "id": extra}, authorized)[0] == 404
        assert search(marker) == twenty
        remove(primary)
        assert search("MIXED_50% [tray].") == {"matches": [], "truncated": False}
        status, _, body = post("/api/Cedar/ask",
                               {"question": "What is the fictional stage42 cap marker?"}, authorized)
        assert status == 200 and json.loads(body) == {
            "answer": None, "reason": "No single explicit fact supports this question.",
        }
        after = snapshot()
        assert after[:2] == before[:2], "Discovery or abstention created citation/action rows"
        assert after[2:] == (before[2] + calls, before[3] + calls), "Discovery metering or audit mismatch"
    finally:
        for doc in reversed(docs[:]):
            remove(doc)
        if foreign is not None:
            with main.connect() as runtime:
                runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Delta",))
                assert runtime.execute(
                    "delete from documents where org=%s and id=%s", ("Delta", foreign)
                ).rowcount == 1
    print("Stage 42 CI: literal matches, exact lines, cap, tenant and grant denial, metering, audit and abstention passed",
          flush=True)
    print("Stage 46 CI: explicit document scope, exact metadata, scope-specific cap, foreign/deleted denial, strict input and audit passed", flush=True)
    print("Stage 57 CI: two independent literal phrases intersect in the same stored passage before scope/cap; exact metadata, foreign/CSRF/grant/invalid denial and accounting passed", flush=True)
    print("Stage 58 CI: explicitly chosen literal alternatives union before cap, strict parenthesized tenant/scope, exact quotes, invalid/foreign/grant/CSRF denial and accounting passed", flush=True)


def check_passage_token_search(send, post, authorized, main):
    """Explicit ASCII-token discovery on genuine HTTPS and tenant-bound PostgreSQL."""
    op = "passage-token-search"
    path = f"/api/Cedar/{op}"
    docs = []
    foreign = None
    calls = 0
    name_a = "Fictional Amber Token64.md"
    name_b = "Fictional Violet Token64.md"
    lines_a = ("  Amber64, TRAY64! ", "Tray64 tray64 tray64.",
               "amber64x tray640.", "amber64.", "Amber64 / tray64.")
    lines_b = ("Tray64, amber64.", "amber64 tray640.", "tray64ish amber640.")

    def scope(runtime, org):
        runtime.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))

    def upload(name, lines):
        body = "# Current\n" + "\n".join(lines) + "\n"
        payload = body.encode()
        assert len(payload) <= 65536
        status, _, response = send(
            "POST", f"/api/Cedar/upload?name={name.replace(' ', '%20')}",
            authorized | {"Content-Type": "application/octet-stream"}, payload)
        assert status == 200, "Token search fixture upload failed"
        identifier = json.loads(response)["id"]
        docs.append(identifier)
        return identifier

    def remove(doc):
        assert post("/api/Cedar/remove", {"id": doc}, authorized)[0] == 200
        docs.remove(doc)

    def snapshot():
        with main.connect() as runtime:
            scope(runtime, "Cedar")
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            usage = runtime.execute(
                "select coalesce(sum(total),0) n from usage where org=%s and operation=%s",
                ("Cedar", op)).fetchone()["n"]
            audit = runtime.execute(
                "select count(*) n from audit where org=%s and actor=%s and operation=%s",
                ("Cedar", "Mira", op)).fetchone()["n"]
            return counts, usage, audit

    def search(target, doc=None):
        nonlocal calls
        payload = {"target": target} if doc is None else {"target": target, "id": doc}
        status, _, body = post(path, payload, authorized)
        assert status == 200, "Explicit token search failed"
        calls += 1
        result = json.loads(body)
        assert set(result) == {"matches", "truncated"}
        assert type(result["truncated"]) is bool and isinstance(result["matches"], list)
        assert len(result["matches"]) <= 20
        assert len({row["passage"] for row in result["matches"]}) == len(result["matches"])
        return result

    def evidence(row, doc, filename, line, quote, section="Current"):
        assert set(row) == {"passage", "doc", "name", "version", "section", "first_line", "last_line", "quote"}
        assert type(row["passage"]) is int and row["passage"] > 0
        assert (row["doc"], row["name"], row["version"], row["section"], row["first_line"],
                row["last_line"], row["quote"]) == (doc, filename, 1, section, line, line, quote)

    def seed_large_scope(name, lines):
        # Only synthetic rows in the existing disposable runtime; a single
        # batch statement prevents unrelated HTTP bulk-upload timing from
        # determining the token-search qualification.
        body = "\n".join(lines) + "\n"
        assert len(body.encode()) <= 65536
        with main.connect() as runtime:
            scope(runtime, "Cedar")
            doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Cedar", name, body)).fetchone()["id"]
            assert runtime.execute(
                "insert into passages(org,doc,section,first_line,last_line,quote) "
                "select %s,%s,%s,ordinal::int,ordinal::int,quote "
                "from unnest(%s::text[]) with ordinality as fixture(quote,ordinal)",
                ("Cedar", doc, "Main", lines)).rowcount == len(lines)
        docs.append(doc)
        return doc

    def passage_count(doc):
        with main.connect() as runtime:
            scope(runtime, "Cedar")
            return runtime.execute("select count(*) n from passages where org=%s and doc=%s",
                                   ("Cedar", doc)).fetchone()["n"]

    try:
        primary = upload(name_a, lines_a)
        secondary = upload(name_b, lines_b)
        with main.connect() as runtime:
            scope(runtime, "Delta")
            foreign_quote = "Amber64 tray64 foreignneedle64."
            foreign = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Delta", "Fictional Foreign Token64.md", "# Current\n" + foreign_quote + "\n"),
            ).fetchone()["id"]
            runtime.execute(
                "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                ("Delta", foreign, "Current", 2, 2, foreign_quote))
        before = snapshot()
        ranked = search("AMBER64 tray64")
        assert not ranked["truncated"] and len(ranked["matches"]) == 6
        expected = (
            (primary, name_a, 2, lines_a[0]), (primary, name_a, 6, lines_a[4]),
            (secondary, name_b, 2, lines_b[0]), (primary, name_a, 3, lines_a[1]),
            (primary, name_a, 5, lines_a[3]), (secondary, name_b, 3, lines_b[1]),
        )
        for row, args in zip(ranked["matches"], expected):
            evidence(row, *args)
        # Both duplicate query terms and repeated source words leave distinct
        # coverage unchanged. Ordering ties use document, line and passage ID.
        assert search("  tray64 AMBER64 amber64 ") == ranked
        scoped = search("amber64 tray64", primary)
        assert scoped == {"matches": [row for row in ranked["matches"] if row["doc"] == primary], "truncated": False}
        assert search("foreignneedle64") == {"matches": [], "truncated": False}
        assert search("absenttoken64") == {"matches": [], "truncated": False}
        near = search("amber64x", primary)
        assert not near["truncated"] and len(near["matches"]) == 1
        evidence(near["matches"][0], primary, name_a, 4, lines_a[2])
        max_query = " ".join(("amber64", "b" * 16, "c" * 17, "d" * 17, "e" * 17, "f" * 17))
        assert len(max_query) == 96 and search(max_query) == search("amber64")
        assert post(path, {"target": max_query + "f"}, authorized)[0] == 422
        foreign_status, _, foreign_body = post(path, {"target": "amber64", "id": foreign}, authorized)
        absent_status, _, absent_body = post(path, {"target": "amber64", "id": 2**53 - 1}, authorized)
        assert foreign_status == absent_status == 404 and json.loads(foreign_body) == json.loads(absent_body)
        for invalid in (0, -1, True, 1.5, "7", 2**53, None):
            assert post(path, {"target": "amber64", "id": invalid}, authorized)[0] == 422
        for invalid in ("", "   ", "a", "x" * 25, "aa bb cc dd ee ff gg", "x" * 97,
                        "amber64-tray64", "amber64_tray64", "amber64\ttray64", "amber64\ntray64",
                        "café", "amber64 OR tray64", "not amber64", "never tray64",
                        "no amber64", "without amber64", "except amber64", "but amber64",
                        "exclude amber64", "excluding amber64", "amber64 and tray64"):
            assert post(path, {"target": invalid}, authorized)[0] == 422
        for options in ({"target_also": ""}, {"target_also": "tray64"}, {"match_any": False}, {"match_any": True}):
            assert post(path, {"target": "amber64"} | options, authorized)[0] == 422
        assert post("/api/Delta/passage-token-search", {"target": "amber64"}, authorized)[0] == 403
        no_csrf = {key: value for key, value in authorized.items() if key.lower() != "x-csrf-token"}
        assert post(path, {"target": "amber64"}, no_csrf)[0] == 403

        key = ("Cedar", "Mira")
        sql = "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s"
        with main.connect() as runtime:
            grants = {r["area"]: r["level"] for r in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge' and area in ('docs','qa','module')", key).fetchall()}
        assert grants == {"docs": 3, "qa": 3, "module": 3}

        def set_grants(**levels):
            with main.connect() as runtime:
                for area, level in levels.items():
                    assert runtime.execute(sql, (level, *key, area)).rowcount == 1

        try:
            set_grants(docs=0)
            assert post(path, {"target": "amber64"}, authorized)[0] == 403
            assert post(path, {"target": "amber64", "id": primary}, authorized)[0] == 403
            set_grants(docs=1, qa=0)
            assert search("amber64 tray64") == ranked
            assert search("amber64 tray64", primary) == scoped
            set_grants(module=0)
            assert post(path, {"target": "amber64"}, authorized)[0] == 403
        finally:
            set_grants(**grants)

        cap_lines = tuple(f"capmarker64 {number:02d}." for number in range(1, 21))
        cap_name = "Fictional Token Cap64.md"
        capped = upload(cap_name, cap_lines)
        twenty = search("capmarker64")
        assert not twenty["truncated"] and len(twenty["matches"]) == 20
        for number, (row, quote) in enumerate(zip(twenty["matches"], cap_lines), 2):
            evidence(row, capped, cap_name, number, quote)
        extra_name = "Fictional Token Extra64.md"
        extra = upload(extra_name, ["capmarker64 21."])
        assert search("capmarker64") == {"matches": twenty["matches"], "truncated": True}
        assert search("capmarker64", capped) == twenty
        extra_result = search("capmarker64", extra)
        assert not extra_result["truncated"] and len(extra_result["matches"]) == 1
        evidence(extra_result["matches"][0], extra, extra_name, 2, "capmarker64 21.")
        remove(extra)
        assert post(path, {"target": "capmarker64", "id": extra}, authorized)[0] == 404
        assert search("capmarker64") == twenty

        # Synthetic bulk fixture, no schema or privilege change. Actual API
        # queries on exactly 4096 vs 4097 stored passages exercise the
        # bounded complete-scope fail-closed behavior.
        bound_name = "Fictional Token Scope64.md"
        bound_lines = ["boundary64"] + [f"pad64 {n:04d}" for n in range(1, 4096)]
        boundary = seed_large_scope(bound_name, bound_lines)
        assert passage_count(boundary) == 4096
        at_limit = search("boundary64", boundary)
        assert not at_limit["truncated"] and len(at_limit["matches"]) == 1
        evidence(at_limit["matches"][0], boundary, bound_name, 1, "boundary64", section="Main")
        # All-documents scope exceeds the bound even though the query itself
        # is selective; it may not silently rank a partial authorized corpus.
        assert post(path, {"target": "amber64"}, authorized)[0] == 422
        too_large = seed_large_scope("Fictional Token Scope Overflow64.md", bound_lines + ["boundary64 extra"])
        assert passage_count(too_large) == 4097
        assert post(path, {"target": "boundary64", "id": too_large}, authorized)[0] == 422
        assert search("boundary64", boundary) == at_limit
        remove(too_large)
        remove(boundary)
        assert search("amber64 tray64") == ranked

        # The separate existing literal mode still performs exact contiguous
        # matching and AND/OR filters, not token ranking; Q&A still abstains
        # on this unanswerable search target and creates no evidence.
        literal_path = "/api/Cedar/passage-search"
        status, _, body = post(literal_path, {"target": "AMBER64, TRAY64!", "id": primary}, authorized)
        assert status == 200
        literal = json.loads(body)
        assert not literal["truncated"] and len(literal["matches"]) == 1
        evidence(literal["matches"][0], primary, name_a, 2, lines_a[0])
        payload = {"target": "amber64", "target_also": "tray64", "id": primary}
        status, _, body = post(literal_path, payload, authorized)
        assert status == 200 and len(json.loads(body)["matches"]) == 3
        status, _, body = post(literal_path, payload | {"match_any": True}, authorized)
        assert status == 200 and len(json.loads(body)["matches"]) == 5
        status, _, body = post("/api/Cedar/ask", {"question": "What is the amber64 tray64?"}, authorized)
        assert status == 200 and json.loads(body) == {"answer": None, "reason": "No single explicit fact supports this question."}
        after = snapshot()
        assert after[0] == before[0], "Token discovery or abstention created answer/action content"
        assert after[1:] == (before[1] + calls, before[2] + calls), "Token discovery accounting mismatch"
    finally:
        for doc in reversed(docs[:]):
            remove(doc)
        if foreign is not None:
            with main.connect() as runtime:
                scope(runtime, "Delta")
                assert runtime.execute("delete from documents where org=%s and id=%s",
                                       ("Delta", foreign)).rowcount == 1
    print("Stage 64 CI: distinct ASCII token coverage, punctuation and exact quotes, stable rank, result and complete-scope bounds, tenant/grant/CSRF/invalid denial, unchanged literal and Q&A, no side effects and exact accounting passed", flush=True)


def check_passage_source_validation(send, post, authorized, main):
    """Qualify the pure validator against genuine authenticated document responses."""
    name = "Fictional Source44.md"
    target = "Source44 tray"
    first_quote = "  Verify Source44 tray. "
    replacement_quote = "  Verify Source44 tray differently. "
    docs = []

    def upload(quote):
        content = "# Current\r\n" + quote + "\r\n"
        status, _, body = send(
            "POST", "/api/Cedar/upload?name=Fictional%20Source44.md",
            authorized | {"Content-Type": "application/octet-stream"},
            content.encode(),
        )
        assert status == 200, "Source44 fixture upload failed"
        document = json.loads(body)["id"]
        docs.append(document)
        return document

    def invoke(op, payload):
        return post(f"/api/Cedar/{op}", payload, authorized)

    def remove(document):
        assert invoke("remove", {"id": document})[0] == 200
        docs.remove(document)

    def match(document, quote):
        status, _, body = invoke("passage-search", {"target": target})
        assert status == 200
        result = json.loads(body)
        assert result["truncated"] is False and len(result["matches"]) == 1
        row = result["matches"][0]
        assert (row["doc"], row["name"], row["version"], row["first_line"],
                row["last_line"], row["quote"]) == (document, name, 1, 2, 2, quote)
        return row

    def read_document(document, quote):
        status, _, body = invoke("document", {"id": document})
        assert status == 200
        result = json.loads(body)
        assert (result["org"], result["id"], result["name"], result["version"],
                result["body"]) == ("Cedar", document, name, 1, "# Current\r\n" + quote + "\r\n")
        return result

    def counts():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            return tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                         for table in ("citations", "actions"))

    before = counts()
    try:
        first = upload(first_quote)
        initial_match = match(first, first_quote)
        initial_document = read_document(first, first_quote)
        assert post("/api/Delta/document", {"id": first}, authorized)[0] == 403
        remove(first)
        assert invoke("document", {"id": first})[0] == 404
        status, _, body = invoke("passage-search", {"target": target})
        assert status == 200 and json.loads(body) == {"matches": [], "truncated": False}

        replacement = upload(replacement_quote)
        assert replacement != first
        new_match = match(replacement, replacement_quote)
        new_document = read_document(replacement, replacement_quote)
        # Pass only fictional response objects from this disposable CI fixture
        # to the same standalone TypeScript validator, with no credentials or
        # live context. The validator itself does not fetch or navigate.
        script = """
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { validatePassageSource } from "./frontend/src/features/knowledge/validatePassageSource.ts";
const { initialMatch, initialDocument, newMatch, newDocument } = JSON.parse(readFileSync(0, "utf8"));
assert.deepEqual(validatePassageSource(initialMatch, initialDocument, "Cedar"),
  { firstLine: 2, lastLine: 2, quote: "  Verify Source44 tray. " });
assert.equal(validatePassageSource(initialMatch, null, "Cedar"), null);
assert.equal(validatePassageSource(initialMatch, newDocument, "Cedar"), null);
assert.equal(validatePassageSource(initialMatch, initialDocument, "Delta"), null);
assert.deepEqual(validatePassageSource(newMatch, newDocument, "Cedar"),
  { firstLine: 2, lastLine: 2, quote: "  Verify Source44 tray differently. " });
"""
        subprocess.run(
            ["node", "--input-type=module", "-e", script],
            cwd=ROOT, env={"PATH": os.environ["PATH"], "LC_ALL": "C"}, timeout=15,
            input=json.dumps(dict(initialMatch=initial_match, initialDocument=initial_document,
                                  newMatch=new_match, newDocument=new_document)).encode(),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
        )
        assert counts() == before, "Source validation or reads created citation/action rows"
    finally:
        for document in reversed(docs[:]):
            remove(document)
    print("Stage 44 CI: actual document response, exact CRLF source, deletion/replacement and standalone validator passed",
          flush=True)


def check_built_frontend(port, trust, credentials, assertion):
    """Require the exact locked build to pass through the real reviewer gate."""
    class BuildLinks(HTMLParser):
        def __init__(self):
            super().__init__()
            self.entries = set()

        def handle_starttag(self, tag, attributes):
            values = dict(attributes)
            if tag == "script" and values.get("type") == "module":
                self.entries.add((values.get("src"), "js"))
            if tag == "link" and values.get("rel") == "stylesheet":
                self.entries.add((values.get("href"), "css"))

    dist = ROOT / "frontend" / "dist"
    index = (dist / "index.html").read_bytes()
    links = BuildLinks()
    links.feed(index.decode("utf-8"))
    assert {kind for _, kind in links.entries} == {"js", "css"}

    def check(path, expected, media):
        assert_denied(request(port, trust, "GET", path), 401)
        assert_denied(request(port, trust, "GET", path, {"Authorization": "Basic d3Jvbmc="}), 401)
        for bypass in (
            {"X-OpsRove-Edge-Assertion": assertion},
            credentials | {"X-OpsRove-Edge-Assertion": assertion},
            credentials | {"Host": "wrong.opsrove.test"},
        ):
            assert_denied(request(port, trust, "GET", path, bypass), 404)
        status, headers, body = request(port, trust, "GET", path, credentials)
        assert status == 200 and body == expected
        assert headers.get("Cache-Control") == "no-store"
        assert headers.get_content_type() in media

    check("/", index, {"text/html"})
    for path, kind in links.entries:
        assert path and re.fullmatch(rf"/assets/[A-Za-z0-9_-]+\.{kind}", path)
        asset = dist / path.lstrip("/")
        assert asset.is_file() and not asset.is_symlink()
        content_type = {"text/javascript", "application/javascript"} if kind == "js" else {"text/css"}
        check(path, asset.read_bytes(), content_type)

    plain = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        plain.request("GET", "/", headers={"Host": HOST})
        response = plain.getresponse()
    except (ConnectionResetError, BrokenPipeError, http.client.RemoteDisconnected):
        pass
    else:
        assert response.status in (400, 403, 404) and response.read() != index
    finally:
        plain.close()
    print("Stage 36 CI: exact built HTML, JavaScript and CSS behind verified reviewer HTTPS", flush=True)


def check_trusted_browser(port, ca, reviewer, password, citation, passage_mode=None, member_password=None, keyword_fixture=None):
    assert os.getenv("GITHUB_ACTIONS") == "true"
    with tempfile.TemporaryDirectory(prefix="opsrove-browser-home-", dir=os.environ["RUNNER_TEMP"]) as home:
        browser_env = {
            "PATH": os.environ["PATH"], "HOME": home, "XDG_CONFIG_HOME": home, "XDG_CACHE_HOME": home,
            "XDG_DATA_HOME": str(Path(home) / ".local" / "share"), "LC_ALL": "C",
            "PLAYWRIGHT_BROWSERS_PATH": os.environ["PLAYWRIGHT_BROWSERS_PATH"],
        }
        try:
            subprocess.run(
                ["node", "tests/ci_trusted_reviewer_browser.mjs"], cwd=ROOT, env=browser_env, timeout=100,
                input=json.dumps(dict(port=port, ca=str(ca), reviewer=reviewer, password=password,
                                      citation=citation, quote=QUOTE, file=FILE) |
                                 ({} if passage_mode is None else {"passageMode": passage_mode}) |
                                 ({} if member_password is None else {"memberPassword": member_password}) |
                                 ({} if keyword_fixture is None else {"keywordFixture": keyword_fixture})).encode(),
                stdout=subprocess.DEVNULL if passage_mode is None else subprocess.PIPE,
                stderr=subprocess.DEVNULL, check=True,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as failure:
            if passage_mode in ("owner", "docs-only", "recovery", "grant-recovery", "manual-actions", "keyword-owner", "keyword-mobile", "keyword-workspace"):
                allowed = {
                    "TLS_UNTRUSTED", "TLS_IMPORT", "TLS_NO_AUTH", "AUTH_BROWSER",
                    "AUTH_NAVIGATION", "LOGIN", "COOKIE", "FORM_MOUNT",
                    "ACTION_DRAFT_DISCARD", "ACTION_DRAFT_SAVE", "ACTION_EDIT_STATUS", "ACTION_FILTER_EXPORT", "ACTION_DELETE",
                    "ACTION_FILTER_SEARCH", "ACTION_FILTER_OPEN_SELECT", "ACTION_FILTER_OPEN_EMPTY", "ACTION_FILTER_EMPTY_ASSERT",
                    "ACTION_FILTER_DONE_SELECT", "ACTION_FILTER_DONE_VISIBLE", "ACTION_EXPORT_CLICK", "ACTION_EXPORT_EVENT",
                    "ACTION_EXPORT_FILENAME", "ACTION_EXPORT_STREAM", "ACTION_EXPORT_BYTES", "ACTION_EXPORT_STATUS", "ACTION_EXPORT_RECEIPT",
                    "GRANT_OWNER_LOGIN", "GRANT_MEMBER_LOGIN", "GRANT_INITIAL_SOURCE", "GRANT_REVOKE", "GRANT_STALE_SOURCE",
                    "GRANT_DENY_READS", "GRANT_MEMBERSHIP_DISABLE", "GRANT_MEMBERSHIP_RESTORE",
                    "RECOVERY_ASK", "RECOVERY_NAVIGATE", "RECOVERY_BUSY_GATE", "RECOVERY_ENABLED", "RECOVERY_FOCUS", "RECOVERY_LITERAL", "RECOVERY_SOURCE", "RECOVERY_RETURN",
                    "QUESTION_EXAMPLES", "QUESTION_EXAMPLES_ABSTENTION",
                    "KEYWORD_EXPLICIT", "KEYWORD_INVALID", "KEYWORD_LATE_LITERAL", "KEYWORD_SCOPE_LIMIT", "KEYWORD_SCOPE_RECOVER", "KEYWORD_TAB_CLEAR",
                    "KEYWORD_WORKSPACE_LOGIN", "KEYWORD_WORKSPACE_HOLD", "KEYWORD_WORKSPACE_SWITCH", "KEYWORD_WORKSPACE_NEW", "KEYWORD_WORKSPACE_RELEASE",
                    "TYPE_NO_AUTO", "FIRST_SUBMIT", "FIRST_RESULT_COUNT", "FIRST_RESULT_METADATA",
                    "SCOPE_SELECT", "SCOPE_EMPTY", "SCOPE_FILTERED", "SCOPE_CLEAR",
                    "MULTI_LITERAL", "MULTI_LITERAL_EMPTY", "MULTI_LITERAL_CLEAR",
                    "LITERAL_ALTERNATIVE", "LITERAL_ALTERNATIVE_SOURCE", "LITERAL_ALTERNATIVE_RESET",
                    "SOURCE_EXPLICIT", "SOURCE_CLOSE", "SOURCE_LATE", "SOURCE_DENIAL", "SOURCE_MISMATCH", "SOURCE_MUTATION_CLEAR",
                    "FIRST_RESULT_QUOTE", "VIEWER_ROLE", "VIEWER_QA_DENIED", "VIEWER_RETURN",
                    "EMPTY_RESULT", "CAP_SEARCH", "CAP_RESULTS", "LATE_ROUTE_SETUP",
                    "LATE_REQUEST", "LATE_EDIT", "LATE_NEW_RESULT", "LATE_RELEASE",
                    "LATE_ASSERT", "LATE_TERMINAL", "LATE_UNROUTE", "LATE_SETTLED",
                    "LATE_ASSERT_STALE_ABSENT", "LATE_ASSERT_EMPTY_RETAINED",
                    "MALFORMED_SETUP", "MALFORMED_ASSERT", "CSRF_SETUP",
                    "CSRF_ASSERT", "FOCUS_CLEAR", "VISIBILITY_CLEAR", "UPLOAD_START",
                    "UPLOAD_INVALIDATION", "UPLOAD_RESULT", "DELETE_START", "DELETE_INVALIDATION",
                    "DELETE_EMPTY", "TAB_CLEAR", "TAB_FINAL_SEARCH", "LOGOUT_CLEAR",
                    "NO_SIDE_EFFECT_REQUESTS", "ROUTE_ALLOWLIST",
                }
                last = "NO_MARKER"
                categories = {
                    b"TARGET_CLOSED", b"CONTEXT_DESTROYED", b"REFERENCE_ERROR",
                    b"TYPE_ERROR", b"TIMEOUT", b"ASSERTION", b"PROTOCOL_ERROR",
                    b"ROUTE_ERROR", b"OTHER",
                }
                origins = (b"EVAL", b"UNCAUGHT", b"REJECTION")
                terminals = {b"UNKNOWN", b"FAILED", b"FINISHED"}
                errors = {}
                blocked_route_kinds = set()
                for line in (failure.stdout or b"").splitlines():
                    if line.startswith(b"OPSROVE_STAGE43_PHASE:"):
                        value = line[len(b"OPSROVE_STAGE43_PHASE:"):].decode("ascii", errors="replace")
                        if value in allowed:
                            last = value
                    elif passage_mode == "manual-actions" and line.startswith(b"OPSROVE_STAGE56_BLOCKED_ROUTE:"):
                        kind = line[len(b"OPSROVE_STAGE56_BLOCKED_ROUTE:"):]
                        if kind in {b"SAME_ORIGIN_BLOB", b"OTHER"}:
                            blocked_route_kinds.add(kind)
                    elif line.startswith(b"OPSROVE_STAGE43_ERROR:"):
                        parts = line[len(b"OPSROVE_STAGE43_ERROR:"):].split(b":")
                        if (len(parts) == 3 and parts[0] in origins and
                                parts[1] in categories and parts[2] in terminals):
                            errors[parts[0]] = (parts[1], parts[2])
                # Fixed allowlisted markers only; never emit child output, error
                # messages, stack traces, browser credentials or fixture data.
                print(f"Stage 43 browser diagnostic: mode={passage_mode} phase={last}", flush=True)
                if passage_mode == "manual-actions":
                    for kind in sorted(blocked_route_kinds):
                        print(f"Stage 56 browser blocked-route class: {kind.decode('ascii')}", flush=True)
                    if not blocked_route_kinds:
                        print("Stage 56 browser blocked-route class: NONE_OBSERVED", flush=True)
                for origin in origins:
                    if origin in errors:
                        category, terminal = errors[origin]
                        print("Stage 43 browser error class: mode={} origin={} category={} old={}".format(
                            passage_mode, origin.decode("ascii"), category.decode("ascii"),
                            terminal.decode("ascii"),
                        ), flush=True)
            raise
    if passage_mode is None:
        print("Stage 37 CI: trusted Chromium reviewer navigation, exact citation, CSRF and tenant denial", flush=True)


def check_passage_search_browser(port, ca, reviewer, password, citation, main):
    """Run real UI discovery scenarios without changing the previous browser gate."""
    names = ("Fictional Browser Literal.md", "Fictional Browser Cap.md",
             "Fictional Search Lifecycle.md")
    literal_lines = ("  Check BROWSER_50% [tray].", "Check BROWSERx50a [tray].")
    cap_lines = tuple(f"Fictional stage43 cap marker {number:02d}." for number in range(1, 22))
    key = ("Cedar", "Mira")

    def scope(runtime):
        runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))

    def snapshot():
        with main.connect() as runtime:
            scope(runtime)
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            ops = ("ask", "citation", "save", "actions", "action", "drop")
            usage = runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s) order by operation",
                ("Cedar", list(ops)),
            ).fetchall()
            audit = runtime.execute(
                "select operation,count(*) n from audit where org=%s and operation=any(%s) group by operation order by operation",
                ("Cedar", list(ops)),
            ).fetchall()
            return counts, usage, audit

    def set_access(role, levels):
        with main.connect() as runtime:
            assert runtime.execute("update staff set role=%s where org=%s and person=%s",
                                   (role, *key)).rowcount == 1
            for area, level in levels.items():
                assert runtime.execute(
                    "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s",
                    (level, *key, area),
                ).rowcount == 1

    originals = None
    before = snapshot()
    try:
        with main.connect() as runtime:
            scope(runtime)
            assert runtime.execute("select count(*) n from documents where org=%s and name=any(%s)",
                                   ("Cedar", list(names))).fetchone()["n"] == 0
            for name, lines in zip(names, (literal_lines, cap_lines)):
                document = runtime.execute(
                    "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                    ("Cedar", name, "# Current\n" + "\n".join(lines) + "\n"),
                ).fetchone()["id"]
                for number, line in enumerate(lines, 2):
                    runtime.execute(
                        "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                        ("Cedar", document, "Current", number, number, line),
                    )
        check_trusted_browser(port, ca, reviewer, password, citation, "owner")
        assert snapshot() == before, "Discovery UI caused citation/action/ask side effects"
        with main.connect() as runtime:
            role = runtime.execute("select role from staff where org=%s and person=%s", key).fetchone()["role"]
            grants = {row["area"]: row["level"] for row in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge'", key,
            ).fetchall()}
            assert role == "owner" and grants == {"module": 3, "docs": 3, "qa": 3, "actions": 3}
            originals = role, grants
        # Synthetic viewer role and actual docs-only permissions; no second
        # credential or privileged connection is accessed.
        set_access("viewer", {"module": 1, "docs": 1, "qa": 0, "actions": 0})
        check_trusted_browser(port, ca, reviewer, password, citation, "docs-only")
        assert snapshot() == before, "Docs-only discovery caused citation/action/ask side effects"
    finally:
        if originals is not None:
            set_access(*originals)
        with main.connect() as runtime:
            scope(runtime)
            runtime.execute("delete from documents where org=%s and name=any(%s)", ("Cedar", list(names)))
    print("Stage 43 CI: explicit passage search, exact line display, cap/empty, stale/error/grant and lifecycle browser checks passed",
          flush=True)
    print("Stage 45 CI: explicit verified source, actual document and CSRF, stale source closure, mismatch denial and docs-only mobile browser passed", flush=True)
    print("Stage 46 CI: explicit browser scope selection, no auto-search, exact restricted matches, empty and reset on owner desktop and docs-only mobile passed", flush=True)
    print("Stage 57 CI: explicit two-phrase narrowing, exact source open, no auto-search, empty intersection and clear on owner desktop and docs-only mobile passed", flush=True)
    print("Stage 58 CI: explicit alternatives mode, exact distinct source lines, no auto-search, source clear, default reset on owner desktop and docs-only mobile passed", flush=True)
    print("Stage 63 CI: question examples absent for actual docs-only viewer without Q&A permission", flush=True)


def check_membership_grant_integrity(post, authorized, main, fixture_admin):
    """Existing synthetic incomplete membership cannot be implicitly provisioned."""
    assert fixture_admin.execute("select current_database() as db,current_user as role,current_schema() as schema").fetchone() == {
        "db": "opsrove_verify", "role": "opsrove_schema_admin", "schema": "opsrove_app",
    }
    key = ("Cedar", "Sam")
    assert fixture_admin.execute("select count(*) n from credentials where person=%s", ("Sam",)).fetchone()["n"] == 0
    assert fixture_admin.execute("select count(*) n from sessions where person=%s", ("Sam",)).fetchone()["n"] == 0

    def staff():
        return fixture_admin.execute("select role,active from staff where org=%s and person=%s", key).fetchone()

    def grants():
        return fixture_admin.execute(
            "select area,level from permissions where org=%s and person=%s and module='knowledge' order by area",
            key).fetchall()

    original_staff = staff()
    original_grants = grants()
    assert original_staff == {"role": "admin", "active": True}
    assert original_grants == [{"area": area, "level": 3} for area in ("actions", "docs", "module", "qa")]
    fixture_admin.commit()
    missing = next(row for row in original_grants if row["area"] == "docs")
    remaining = [row for row in original_grants if row["area"] != "docs"]

    def snapshot():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("documents", "passages", "citations", "actions"))
            ops = ["grant", "membership"]
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", ops)).fetchall()}
            audit = {r["operation"]: r["n"] for r in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", ops)).fetchall()}
            return counts, usage, audit

    before = snapshot()
    fixture_touched = False
    try:
        # ONLY the attested existing fictional member, no credentials or new
        # membership. Simulate an incompletely provisioned disabled account.
        fixture_touched = True
        assert fixture_admin.execute(
            "delete from permissions where org=%s and person=%s and module='knowledge' and area='docs'", key).rowcount == 1
        assert fixture_admin.execute(
            "update staff set active=false where org=%s and person=%s", key).rowcount == 1
        fixture_admin.commit()
        assert staff() == {"role": "admin", "active": False} and grants() == remaining
        fixture_admin.commit()

        grant = {"target": "Sam", "area": "docs", "level": 0}
        enable = {"target": "Sam", "role": "admin", "active": True}
        for op, payload in (("grant", grant), ("membership", enable)):
            status, _, body = post(f"/api/Cedar/{op}", payload, authorized)
            assert status == 409
            assert json.loads(body) == {"detail": "Membership permission is unavailable" if op == "grant"
                                        else "Membership permissions are incomplete"}
            assert post(f"/api/Delta/{op}", payload, authorized)[0] == 403
            no_csrf = {k: v for k, v in authorized.items() if k.lower() != "x-csrf-token"}
            assert post(f"/api/Cedar/{op}", payload, no_csrf)[0] == 403
        assert staff() == {"role": "admin", "active": False}
        assert grants() == remaining, "Denied provisioning inserted or changed a grant"
        fixture_admin.commit()
        assert snapshot() == before, "Denied provisioning changed content, audit or usage"

        # Fail-safe disable is still a valid operation with an incomplete
        # membership; no activation or grant broadening occurs.
        status, _, body = post("/api/Cedar/membership", {"target": "Sam", "role": "admin", "active": False}, authorized)
        assert status == 200 and json.loads(body) is True
        assert staff() == {"role": "admin", "active": False} and grants() == remaining
        fixture_admin.commit()
        after = snapshot()
        assert after[0] == before[0]
        for index in (1, 2):
            assert after[index].get("grant", 0) == before[index].get("grant", 0)
            assert after[index].get("membership", 0) == before[index].get("membership", 0) + 1
    finally:
        fixture_admin.rollback()
        if fixture_touched:
            # Restore only the precise original synthetic row and role, with
            # no credential creation or implicit access beyond the seed.
            current = grants()
            if missing not in current:
                assert current == remaining
                assert fixture_admin.execute(
                    "insert into permissions(org,person,module,area,level) values(%s,%s,'knowledge',%s,%s)",
                    (*key, missing["area"], missing["level"])).rowcount == 1
            else:
                assert current == original_grants
            assert fixture_admin.execute(
                "update staff set active=%s,role=%s where org=%s and person=%s",
                (original_staff["active"], original_staff["role"], *key)).rowcount == 1
            fixture_admin.commit()
        assert staff() == original_staff and grants() == original_grants
        assert fixture_admin.execute("select count(*) n from credentials where person=%s", ("Sam",)).fetchone()["n"] == 0
        assert fixture_admin.execute("select count(*) n from sessions where person=%s", ("Sam",)).fetchone()["n"] == 0
        fixture_admin.commit()
    print("Stage 67 CI: existing incomplete fictional membership denies missing grant and enable without implicit writes or accounting, foreign/CSRF denied, fail-safe disable and exact synthetic restoration passed", flush=True)


def check_keyword_passage_browser(port, ca, reviewer, password, citation, main, fixture_admin, get, post, caller):
    """Existing synthetic sessions only; actual keyboard, scope and workspace UX."""
    from backend.app.core import auth

    assert fixture_admin.execute("select current_database() as db,current_user as role,current_schema() as schema").fetchone() == {
        "db": "opsrove_verify", "role": "opsrove_schema_admin", "schema": "opsrove_app",
    }
    for actor in ("Sam", "Nila"):
        assert fixture_admin.execute("select count(*) n from credentials where person=%s", (actor,)).fetchone()["n"] == 0
        assert fixture_admin.execute("select count(*) n from sessions where person=%s", (actor,)).fetchone()["n"] == 0
    # The existing seed intentionally leaves Delta unsubscribed. The
    # member's authorized workspace switch needs a genuine active free plan.
    def plans():
        return fixture_admin.execute(
            """select s.org,s.module,s.plan,s.active,e.enabled,p.price
               from subscriptions s join entitlements e using(org,module)
               join plans p on (p.module,p.id)=(s.module,s.plan) order by s.org"""
        ).fetchall()

    def assert_delta_empty():
        for table in ("subscriptions", "entitlements"):
            assert fixture_admin.execute(f"select count(*) n from {table} where org=%s", ("Delta",)).fetchone()["n"] == 0

    original_plans = plans()
    assert original_plans == [{"org": "Cedar", "module": "knowledge", "plan": "free",
                               "active": True, "enabled": True, "price": 0}]
    assert_delta_empty()
    assert fixture_admin.execute(
        "select role,active from staff where org=%s and person=%s", ("Delta", "Nila"),
    ).fetchone() == {"role": "owner", "active": True}
    memberships = fixture_admin.execute(
        """select s.org,s.role,s.active,p.area,p.level from staff s join permissions p using(org,person)
            where s.person=%s and p.module='knowledge' order by s.org,p.area""", ("Sam",),
    ).fetchall()
    assert len(memberships) == 8
    assert all(row["active"] and (row["role"], row["level"]) ==
               (("admin", 3) if row["org"] == "Cedar" else ("member", 2)) for row in memberships)
    fixture_admin.commit()

    docs = []
    member_seeded = False
    owner_seeded = False
    activation_started = False
    original = None
    ops = ("passage-search", "passage-token-search", "document", "ask", "citation",
           "save", "drop", "action", "actions", "upload", "remove")

    def scope(runtime, org):
        runtime.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))

    def seed(org, name, quote, term):
        with main.connect() as runtime:
            scope(runtime, org)
            assert runtime.execute("select count(*) n from documents where org=%s and name=%s",
                                   (org, name)).fetchone()["n"] == 0
            doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                (org, name, "# Current\n" + quote + "\n")).fetchone()["id"]
            runtime.execute(
                "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                (org, doc, "Current", 2, 2, quote))
        docs.append((org, doc))
        return dict(docId=doc, name=name, quote=quote, term=term)

    def seed_scope_overflow():
        lines = [f"pad65 {n:04d}" for n in range(4097)]
        body = "\n".join(lines) + "\n"
        name = "Fictional Keyword Scope65.md"
        assert len(body.encode()) <= 65536
        with main.connect() as runtime:
            scope(runtime, "Cedar")
            assert runtime.execute("select count(*) n from documents where org=%s and name=%s",
                                   ("Cedar", name)).fetchone()["n"] == 0
            doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Cedar", name, body)).fetchone()["id"]
            assert runtime.execute(
                "insert into passages(org,doc,section,first_line,last_line,quote) "
                "select %s,%s,%s,ordinal::int,ordinal::int,quote "
                "from unnest(%s::text[]) with ordinality as fixture(quote,ordinal)",
                ("Cedar", doc, "Main", lines)).rowcount == 4097
            assert runtime.execute("select count(*) n from passages where org=%s and doc=%s",
                                   ("Cedar", doc)).fetchone()["n"] == 4097
        docs.append(("Cedar", doc))

    def snapshot():
        results = {}
        for org in ("Cedar", "Delta"):
            with main.connect() as runtime:
                scope(runtime, org)
                counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                               for table in ("documents", "passages", "citations", "actions"))
                usage = {r["operation"]: r["total"] for r in runtime.execute(
                    "select operation,total from usage where org=%s and operation=any(%s)",
                    (org, list(ops))).fetchall()}
                audit = {(r["actor"], r["operation"]): r["n"] for r in runtime.execute(
                    "select actor,operation,count(*) n from audit where org=%s and actor=any(%s) and operation=any(%s) group by actor,operation",
                    (org, ["Mira", "Sam"], list(ops))).fetchall()}
                results[org] = (counts, usage, audit)
        return results

    def verify_accounting(before, after, expected):
        for org in ("Cedar", "Delta"):
            assert after[org][0] == before[org][0], "Keyword UI changed documents, passages, citations or actions"
            for op in ops:
                assert after[org][1].get(op, 0) - before[org][1].get(op, 0) == sum(
                    expected.get((org, who, op), 0) for who in ("Mira", "Sam"))
                for who in ("Mira", "Sam"):
                    assert (after[org][2].get((who, op), 0) - before[org][2].get((who, op), 0)
                            == expected.get((org, who, op), 0))

    def set_access(role, levels):
        with main.connect() as runtime:
            key = ("Cedar", "Mira")
            assert runtime.execute("update staff set role=%s where org=%s and person=%s",
                                   (role, *key)).rowcount == 1
            for area, level in levels.items():
                assert runtime.execute(
                    "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s",
                    (level, *key, area)).rowcount == 1

    try:
        cedar = seed("Cedar", "Fictional Keyword Browser65.md",
                     "  BROWSER65, violet tray65! ", "browser65 tray65")
        delta = seed("Delta", "Fictional Delta Keyword65.md",
                     "  DeltaWord65, COBALT65. ", "deltaword65 cobalt65")
        seed_scope_overflow()
        fixture = dict(cedar=cedar, delta=delta)
        before = snapshot()
        check_trusted_browser(port, ca, reviewer, password, citation, "keyword-owner", keyword_fixture=fixture)
        after = snapshot()
        expected = {("Cedar", "Mira", "passage-token-search"): 3,
                    ("Cedar", "Mira", "passage-search"): 1,
                    ("Cedar", "Mira", "document"): 2}
        verify_accounting(before, after, expected)

        with main.connect() as runtime:
            key = ("Cedar", "Mira")
            role = runtime.execute("select role from staff where org=%s and person=%s", key).fetchone()["role"]
            grants = {r["area"]: r["level"] for r in runtime.execute(
                "select area,level from permissions where org=%s and person=%s and module='knowledge'", key).fetchall()}
            assert role == "owner" and grants == {"module": 3, "docs": 3, "qa": 3, "actions": 3}
            original = role, grants
        try:
            set_access("viewer", {"module": 1, "docs": 1, "qa": 0, "actions": 0})
            before_mobile = snapshot()
            check_trusted_browser(port, ca, reviewer, password, citation, "keyword-mobile", keyword_fixture=fixture)
            verify_accounting(before_mobile, snapshot(), expected)
        finally:
            set_access(*original)

        # Activate the existing fictional Delta organization's zero-price
        # plan via its preexisting owner and real HTTPS consent route, exactly
        # like Stage54. Sam's existing roles/grants remain unchanged.
        def activation_accounting():
            with main.connect() as runtime:
                usage = runtime.execute(
                    "select coalesce(sum(total),0) n from usage where org=%s and operation=%s",
                    ("Delta", "activate")).fetchone()["n"]
                audit = runtime.execute(
                    "select count(*) n from audit where org=%s and actor=%s and operation=%s",
                    ("Delta", "Nila", "activate")).fetchone()["n"]
                return usage, audit

        before_activation = activation_accounting()
        owner_password = token_urlsafe(24)
        owner_seeded = True
        auth.provision(fixture_admin, "Nila", owner_password)
        fixture_admin.commit()
        status, headers, _ = post("/api/login", {"username": "Nila", "password": owner_password}, caller)
        assert status == 200
        cookies = SimpleCookie()
        cookies.load(headers["Set-Cookie"])
        item = cookies[auth.COOKIE]
        assert item["secure"] and item["httponly"] and item["samesite"].lower() == "strict"
        signed = caller | {"Cookie": f"{auth.COOKIE}={item.value}"}
        status, _, body = get("/api/session", signed)
        assert status == 200
        profile = json.loads(body)
        assert (profile["name"], profile["orgs"], profile["operator"]) == ("Nila", ["Delta"], False)
        authorized_delta = signed | {"X-CSRF-Token": profile["csrf"]}
        activation_started = True
        status, _, body = post("/api/Delta/activate", {"consent": True}, authorized_delta)
        assert status == 200 and json.loads(body) is True
        assert plans() == original_plans + [{"org": "Delta", "module": "knowledge", "plan": "free",
                                              "active": True, "enabled": True, "price": 0}]
        fixture_admin.commit()
        status, _, body = post("/api/Delta/state", {}, authorized_delta)
        assert status == 200
        state = json.loads(body)
        assert state["live"] is True and state["subscribed"] is True and state["role"] == "owner"
        assert activation_accounting() == (before_activation[0] + 1, before_activation[1] + 1)
        assert post("/api/logout", {}, authorized_delta)[0] == 200

        member_password = token_urlsafe(24)
        member_seeded = True
        auth.provision(fixture_admin, "Sam", member_password)
        fixture_admin.commit()
        before_workspace = snapshot()
        check_trusted_browser(port, ca, reviewer, password, citation, "keyword-workspace",
                              member_password=member_password, keyword_fixture=fixture)
        verify_accounting(before_workspace, snapshot(), {
            ("Cedar", "Sam", "passage-token-search"): 1,
            ("Delta", "Sam", "passage-token-search"): 1,
            ("Delta", "Sam", "document"): 1,
        })
        after_memberships = fixture_admin.execute(
            """select s.org,s.role,s.active,p.area,p.level from staff s join permissions p using(org,person)
                where s.person=%s and p.module='knowledge' order by s.org,p.area""", ("Sam",),
        ).fetchall()
        assert after_memberships == memberships, "Existing synthetic dual memberships changed"
        fixture_admin.commit()
    finally:
        if original is not None:
            set_access(*original)
        fixture_admin.rollback()
        if activation_started:
            fixture_admin.execute("delete from entitlements where org=%s and module='knowledge'", ("Delta",))
            fixture_admin.execute("delete from subscriptions where org=%s and module='knowledge' and plan='free'", ("Delta",))
        for actor, seeded in (("Sam", member_seeded), ("Nila", owner_seeded)):
            if seeded:
                fixture_admin.execute("delete from sessions where person=%s", (actor,))
                fixture_admin.execute("delete from credentials where person=%s", (actor,))
        fixture_admin.commit()
        for org, doc in reversed(docs):
            with main.connect() as runtime:
                scope(runtime, org)
                assert runtime.execute("delete from documents where org=%s and id=%s", (org, doc)).rowcount == 1
        assert plans() == original_plans
        assert_delta_empty()
        for actor in ("Sam", "Nila"):
            assert fixture_admin.execute("select count(*) n from credentials where person=%s", (actor,)).fetchone()["n"] == 0
            assert fixture_admin.execute("select count(*) n from sessions where person=%s", (actor,)).fetchone()["n"] == 0
        fixture_admin.commit()
    print("Stage 65 CI: synthetic existing Delta owner free activation at price zero, exact activation accounting and original empty entitlement/credential/session cleanup passed", flush=True)
    print("Stage 65 CI: actual owner desktop and docs-only mobile explicit keyboard keyword mode, real scoped source, actual oversize scope denial and recovery, mode/tab late isolation, unchanged literal Q&A and exact usage/audit passed", flush=True)
    print("Stage 65 CI: existing synthetic member dual-workspace switch aborted held genuine old keyword response; new tenant exact source retained, no stale result, no auto-query or content side effects, exact accounting passed", flush=True)


def check_literal_recovery_browser(port, ca, reviewer, password, citation, main):
    name = "Fictional Amber Recovery.md"
    literal = "Place the amber parcel tray on the low shelf."
    doc = None
    ops = ("ask", "passage-search", "document", "citation", "save", "actions", "action", "drop")

    def snapshot():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", list(ops)),
            ).fetchall()}
            audit = {r["operation"]: r["n"] for r in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", list(ops)),
            ).fetchall()}
            return counts, usage, audit

    before = snapshot()
    try:
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Cedar", name, "# Current\n" + literal + "\n"),
            ).fetchone()["id"]
            runtime.execute(
                "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                ("Cedar", doc, "Current", 2, 2, literal),
            )
        check_trusted_browser(port, ca, reviewer, password, citation, "recovery")
        after = snapshot()
        assert after[0] == before[0]
        for op in ops:
            expected = int(op in ("ask", "passage-search", "document"))
            assert after[1].get(op, 0) == before[1].get(op, 0) + expected
            assert after[2].get(op, 0) == before[2].get(op, 0) + expected
    finally:
        if doc is not None:
            with main.connect() as runtime:
                runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
                assert runtime.execute("delete from documents where org=%s and id=%s", ("Cedar", doc)).rowcount == 1
    print("Stage 50 CI: unsupported question recovery, explicit blank focused literal search, scoped exact source, restored abstention without re-ask, audit and no answer/action side effects passed", flush=True)
    print("Stage 63 CI: mobile static wording examples visible and explicitly expanded, question/abstention unchanged, no auto-request or side effect", flush=True)


def check_grant_membership_recovery(port, ca, reviewer, owner_password, citation, main, fixture_admin):
    """Existing fictional Cedar admin and owner, real grant/membership changes."""
    from backend.app.core import auth

    assert fixture_admin.execute("select current_database() as db,current_user as role,current_schema() as schema").fetchone() == {
        "db": "opsrove_verify", "role": "opsrove_schema_admin", "schema": "opsrove_app",
    }
    assert fixture_admin.execute("select count(*) n from credentials where person=%s", ("Sam",)).fetchone()["n"] == 0
    assert fixture_admin.execute("select count(*) n from sessions where person=%s", ("Sam",)).fetchone()["n"] == 0

    def access():
        return fixture_admin.execute(
            """select s.org,s.role,s.active,p.area,p.level from staff s join permissions p using(org,person)
                where s.person=%s and p.module='knowledge' order by s.org,p.area""", ("Sam",),
        ).fetchall()

    original = access()
    assert len(original) == 8
    assert all(row["active"] and
               (row["role"], row["level"]) == (("admin", 3) if row["org"] == "Cedar" else ("member", 2))
               for row in original)
    fixture_admin.commit()
    name = "Fictional Grant Lifecycle.md"
    literal = "The amber shelf deadline is 06:35."
    doc = None
    ops = ("citation", "passage-search", "document", "ask", "grant", "membership", "save", "actions", "action", "drop")

    def snapshot():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("citations", "actions"))
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", list(ops)),
            ).fetchall()}
            audit = {(r["actor"], r["operation"]): r["n"] for r in runtime.execute(
                "select actor,operation,count(*) n from audit where org=%s and actor=any(%s) and operation=any(%s) group by actor,operation",
                ("Cedar", ["Mira", "Sam"], list(ops)),
            ).fetchall()}
            return counts, usage, audit

    before = snapshot()
    try:
        # Existing synthetic seed account only. Random ephemeral password
        # passed in the same suppressed stdin as the already-tested owner.
        member_password = token_urlsafe(24)
        auth.provision(fixture_admin, "Sam", member_password)
        fixture_admin.commit()
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            doc = runtime.execute(
                "insert into documents(org,name,body) values(%s,%s,%s) returning id",
                ("Cedar", name, "# Current\n" + literal + "\n"),
            ).fetchone()["id"]
            runtime.execute(
                "insert into passages(org,doc,section,first_line,last_line,quote) values(%s,%s,%s,%s,%s,%s)",
                ("Cedar", doc, "Current", 2, 2, literal),
            )
        check_trusted_browser(port, ca, reviewer, owner_password, citation, "grant-recovery", member_password)
        assert access() == original, "Synthetic membership/grants were not restored"
        fixture_admin.commit()
        after = snapshot()
        assert after[0] == before[0], "Grant lifecycle created citation or action rows"
        expected = {"citation": 1, "passage-search": 2, "document": 2, "grant": 2, "membership": 2}
        for op in ops:
            assert after[1].get(op, 0) == before[1].get(op, 0) + expected.get(op, 0)
            actor = "Mira" if op in ("grant", "membership") else "Sam"
            for who in ("Mira", "Sam"):
                assert after[2].get((who, op), 0) == before[2].get((who, op), 0) + (
                    expected.get(op, 0) if who == actor else 0)
    finally:
        # On an assertion failure restore only the original Cedar synthetic
        # membership/permissions, never broaden beyond attested seed state.
        fixture_admin.rollback()
        role = next(row for row in original if row["org"] == "Cedar")
        fixture_admin.execute("update staff set role=%s,active=%s where org=%s and person=%s",
                              (role["role"], role["active"], "Cedar", "Sam"))
        for row in original:
            if row["org"] == "Cedar":
                fixture_admin.execute(
                    "update permissions set level=%s where org=%s and person=%s and module='knowledge' and area=%s",
                    (row["level"], "Cedar", "Sam", row["area"]),
                )
        fixture_admin.execute("delete from sessions where person=%s", ("Sam",))
        fixture_admin.execute("delete from credentials where person=%s", ("Sam",))
        fixture_admin.commit()
        if doc is not None:
            with main.connect() as runtime:
                runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
                assert runtime.execute("delete from documents where org=%s and id=%s", ("Cedar", doc)).rowcount == 1
    print("Stage 52 CI: actual owner grant revocation cleared member stale source on fresh open, denied all document/evidence requests, membership disable/restore remained tenant-scoped, explicit source re-open and exact audit passed", flush=True)


def check_manual_action_lifecycle(port, ca, reviewer, password, citation, main):
    """Existing fictional citation; no synthetic file uploads or external action."""
    title = "Fictional manual action 56"
    tracked = ("ask", "save", "drop", "action", "upload", "remove")

    def snapshot():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("documents", "passages", "citations", "actions"))
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                ("Cedar", list(tracked)),
            ).fetchall()}
            audit = {r["operation"]: r["n"] for r in runtime.execute(
                "select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s) group by operation",
                ("Cedar", "Mira", list(tracked)),
            ).fetchall()}
            return counts, usage, audit

    before = snapshot()
    assert before[0][3] == 0, "Action qualification requires empty fictional action list"
    try:
        check_trusted_browser(port, ca, reviewer, password, citation, "manual-actions")
        after = snapshot()
        assert after[0] == before[0], "Manual lifecycle left unexpected evidence or action rows"
        expected = {"ask": 2, "save": 2, "drop": 1, "action": 2}
        for index in (1, 2):
            for op in tracked:
                assert after[index].get(op, 0) == before[index].get(op, 0) + expected.get(op, 0)
    finally:
        # Only the named fictional fixture can remain after a browser failure.
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            runtime.execute("delete from actions where org=%s and title=%s and citation=%s",
                            ("Cedar", title, citation))
    print("Stage 56 CI: explicit verified citation draft/discard without writes, manual save/edit, actual persisted action and tenant denial, filtered formula-safe local CSV download, confirmed delete and exact accounting passed", flush=True)
    print("Stage 63 CI: authorized owner desktop static examples visible, no automatic Q&A/search/action or question change", flush=True)


def check_direct_tls(env, synthetic_password, fixture_admin=None):
    from backend.app import main

    assert env["OPS_APP_ORIGIN"] == ORIGIN and env["OPS_DB_SSLMODE"] == "verify-full"
    tool_env = {"PATH": os.environ["PATH"], "LC_ALL": "C"}
    with tempfile.TemporaryDirectory(prefix="opsrove-reviewer-", dir=os.environ["RUNNER_TEMP"]) as scratch:
        ca, leaf, key = certificates(Path(scratch), tool_env)
        trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        trust.load_verify_locations(cafile=str(ca))
        reviewer, assertion = token_urlsafe(32), token_urlsafe(32)
        assert reviewer != assertion
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        child_env = tool_env | env | {
            "PYTHONPATH": str(ROOT),
            "OPS_PREVIEW": "reviewer",
            "OPS_PREVIEW_REVIEWER_SECRET": reviewer,
            "OPS_PREVIEW_EDGE_SECRET": assertion,
            "OPS_GATEWAY_MODE": "direct-tls",
            "OPS_GATEWAY_BIND_HOST": "127.0.0.1",
            "OPS_GATEWAY_PORT": str(port),
            "OPS_GATEWAY_TLS_CERT": str(leaf),
            "OPS_GATEWAY_TLS_KEY": str(key),
        }
        process = subprocess.Popen(
            [sys.executable, "-B", "-m", "backend.app.reviewer_gateway"],
            cwd=ROOT, env=child_env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            deadline = time.monotonic() + 12
            while True:
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Reviewer HTTPS launcher failed readiness")
                try:
                    assert_denied(request(port, trust, "GET", "/api/limits"), 401)
                    break
                except ConnectionRefusedError:
                    time.sleep(0.1)

            print("Reviewer CI: verified direct TLS and gateway denials", flush=True)
            for context, name in ((trust, "wrong.opsrove.test"), (ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), HOST)):
                try:
                    request(port, context, "GET", "/api/limits", dns_name=name)
                except ssl.SSLCertVerificationError:
                    pass
                else:
                    raise AssertionError("Untrusted reviewer TLS peer was accepted")
            credentials = {"Authorization": "Basic " + base64.b64encode(f"reviewer:{reviewer}".encode()).decode()}
            assert_denied(request(port, trust, "GET", "/api/limits", {"Authorization": "Basic d3Jvbmc="}), 401)
            for headers in (
                credentials | {"Host": "wrong.opsrove.test"},
                credentials | {"Origin": "https://wrong.opsrove.test"},
                credentials | {"X-OpsRove-Edge-Assertion": assertion},
            ):
                assert_denied(request(port, trust, "GET", "/api/limits", headers), 404)
            status, _, _ = request(port, trust, "GET", "/api/limits", credentials)
            assert status == 200
            if os.getenv("OPS_CI_STAGE36_ASSETS") == "1":
                check_built_frontend(port, trust, credentials, assertion)

            print("Reviewer CI: session, CSRF, workspace and exact citation", flush=True)
            caller = credentials | {"Origin": ORIGIN}

            def post(path, payload, headers=caller):
                return request(port, trust, "POST", path,
                               headers | {"Content-Type": "application/json"},
                               json.dumps(payload).encode())

            status, headers, _ = post("/api/login", {"username": "Mira", "password": synthetic_password})
            assert status == 200
            cookies = SimpleCookie()
            cookies.load(headers["Set-Cookie"])
            session = cookies["opsrove_sid"]
            assert session["secure"] and session["httponly"] and session["samesite"].lower() == "strict"
            signed_in = caller | {"Cookie": f"{session.key}={session.value}"}
            status, _, body = request(port, trust, "GET", "/api/session", signed_in)
            assert status == 200
            authorized = signed_in | {"X-CSRF-Token": json.loads(body)["csrf"]}
            assert post("/api/Cedar/state", {}, signed_in)[0] == 403
            assert post("/api/Delta/state", {}, authorized)[0] == 403
            status, _, _ = request(
                port, trust, "POST", "/api/Cedar/upload?name=Fictional%20Dock.md",
                authorized | {"Content-Type": "application/octet-stream"},
                f"# Current\n{QUOTE}\n".encode(),
            )
            assert status == 200
            status, _, body = post("/api/Cedar/ask", {
                "question": "What is the dock inventory deadline?",
            }, authorized)
            assert status == 200
            answer = json.loads(body)
            assert answer["answer"] == f"{QUOTE} [{answer['citation']}]"
            status, _, body = post("/api/Cedar/citation", {"id": answer["citation"]}, authorized)
            assert status == 200
            evidence = json.loads(body)
            assert (evidence["name"], evidence["quote"], evidence["first_line"], evidence["last_line"]) == (
                FILE, QUOTE, 2, 2,
            )
            with main.connect() as runtime:
                query = "select count(*) n from documents where name=%s"
                assert runtime.execute(query, (FILE,)).fetchone() == {"n": 0}
                for org, count in (("Cedar", 1), ("Delta", 0)):
                    runtime.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))
                    assert runtime.execute(query, (FILE,)).fetchone() == {"n": count}
            print("Reviewer CI: direct TLS acceptance passed", flush=True)
            if os.getenv("OPS_CI_STAGE29_DURATION") == "1":
                assert os.getenv("GITHUB_ACTIONS") == "true"

                def send(method, path, headers, body):
                    return request(port, trust, method, path, headers, body)

                check_narrative_duration(send, post, authorized)
                if os.getenv("OPS_CI_STAGE30_COUNT") == "1":
                    check_narrative_count(send, post, authorized)
                if os.getenv("OPS_CI_STAGE38_ROLE") == "1":
                    check_narrative_role(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE59_ROLE_PHRASE") == "1":
                    check_role_question_phrase(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE60_DUE_PHRASE") == "1":
                    check_deadline_due_question(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE61_CAPACITY_PHRASE") == "1":
                    check_capacity_hold_question(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE62_INTERVAL_PHRASE") == "1":
                    check_inspection_frequency_question(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE39_FORM") == "1":
                    check_required_form(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE41_ESCALATION") == "1":
                    check_escalation_fields(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE47_PREREQUISITE") == "1":
                    check_narrative_prerequisite(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE48_ACKNOWLEDGEMENT") == "1":
                    check_required_acknowledgement(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE49_HOLDOUT") == "1":
                    from qualify_mixed_sop_holdout import check_mixed_sop_holdout

                    check_mixed_sop_holdout(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE42_DISCOVERY") == "1":
                    check_passage_search(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE64_TOKEN_SEARCH") == "1":
                    check_passage_token_search(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE44_VALIDATOR") == "1":
                    check_passage_source_validation(send, post, authorized, main)
            if os.getenv("OPS_CI_STAGE37_BROWSER") == "1":
                check_trusted_browser(port, ca, reviewer, synthetic_password, answer["citation"])
                if os.getenv("OPS_CI_STAGE43_DISCOVERY_UI") == "1":
                    check_passage_search_browser(port, ca, reviewer, synthetic_password, answer["citation"], main)
                if os.getenv("OPS_CI_STAGE50_LITERAL_RECOVERY") == "1":
                    check_literal_recovery_browser(port, ca, reviewer, synthetic_password, answer["citation"], main)
            if os.getenv("OPS_CI_STAGE52_GRANT_RECOVERY") == "1":
                assert fixture_admin is not None
                check_grant_membership_recovery(port, ca, reviewer, synthetic_password, answer["citation"], main, fixture_admin)
            if os.getenv("OPS_CI_STAGE65_KEYWORD_UI") == "1":
                assert fixture_admin is not None
                def keyword_get(path, headers):
                    return request(port, trust, "GET", path, headers)

                check_keyword_passage_browser(port, ca, reviewer, synthetic_password, answer["citation"], main, fixture_admin, keyword_get, post, caller)
            if os.getenv("OPS_CI_STAGE67_MEMBERSHIP_INTEGRITY") == "1":
                assert fixture_admin is not None
                check_membership_grant_integrity(post, authorized, main, fixture_admin)
            if os.getenv("OPS_CI_STAGE53_FREE_QUOTA") == "1":
                from backend.app.core import auth
                from qualify_free_quota import check_free_quota

                assert fixture_admin is not None

                def get(path, headers):
                    return request(port, trust, "GET", path, headers)

                check_free_quota(get, send, post, caller, authorized, main, fixture_admin, auth)
            if os.getenv("OPS_CI_STAGE54_SUBSCRIPTION_LIFECYCLE") == "1":
                from backend.app.core import auth
                from qualify_subscription_lifecycle import check_subscription_lifecycle

                assert fixture_admin is not None

                def get(path, headers):
                    return request(port, trust, "GET", path, headers)

                check_subscription_lifecycle(get, send, post, caller, authorized, answer["citation"], main, fixture_admin, auth)
            if os.getenv("OPS_CI_STAGE56_MANUAL_ACTIONS") == "1":
                check_manual_action_lifecycle(port, ca, reviewer, synthetic_password, answer["citation"], main)
            if os.getenv("OPS_CI_STAGE51_SESSION_LIFECYCLE") == "1":
                from backend.app.core import auth
                from qualify_reviewer_session_lifecycle import check_reviewer_session_lifecycle

                def get(path, headers):
                    return request(port, trust, "GET", path, headers)

                assert fixture_admin is not None
                check_reviewer_session_lifecycle(get, post, caller, authorized, synthetic_password, main, auth, fixture_admin)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=4)
