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


def check_trusted_browser(port, ca, reviewer, password, citation):
    assert os.getenv("GITHUB_ACTIONS") == "true"
    with tempfile.TemporaryDirectory(prefix="opsrove-browser-home-", dir=os.environ["RUNNER_TEMP"]) as home:
        browser_env = {
            "PATH": os.environ["PATH"], "HOME": home, "XDG_CONFIG_HOME": home, "XDG_CACHE_HOME": home,
            "XDG_DATA_HOME": str(Path(home) / ".local" / "share"), "LC_ALL": "C",
            "PLAYWRIGHT_BROWSERS_PATH": os.environ["PLAYWRIGHT_BROWSERS_PATH"],
        }
        subprocess.run(
            ["node", "tests/ci_trusted_reviewer_browser.mjs"], cwd=ROOT, env=browser_env, timeout=100,
            input=json.dumps(dict(port=port, ca=str(ca), reviewer=reviewer, password=password,
                                  citation=citation, quote=QUOTE, file=FILE)).encode(),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
        )
    print("Stage 37 CI: trusted Chromium reviewer navigation, exact citation, CSRF and tenant denial", flush=True)


def check_direct_tls(env, synthetic_password):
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
                if os.getenv("OPS_CI_STAGE39_FORM") == "1":
                    check_required_form(send, post, authorized, main)
                if os.getenv("OPS_CI_STAGE41_ESCALATION") == "1":
                    check_escalation_fields(send, post, authorized, main)
            if os.getenv("OPS_CI_STAGE37_BROWSER") == "1":
                check_trusted_browser(port, ca, reviewer, synthetic_password, answer["citation"])
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=4)
