import secrets
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from opsrove_fixture import fixture

from backend.app import main
from backend.app.core import auth
from backend.app.core.db import operator, root
from backend.app.modules.knowledge import service


class Integration(unittest.TestCase):
    def setUp(self):
        self.db, runtime, _ = self.enterContext(fixture())
        self.enterContext(patch.object(main, "connect", runtime))
        self.client = self.enterContext(
            TestClient(main.app, base_url=auth.ORIGIN, headers={"origin": auth.ORIGIN})
        )
        self.tokens = {}
        self.password = secrets.token_urlsafe(24)

    def signin(self, name):
        r = self.client.post(
            "/api/login", json={"username": name, "password": self.password}
        )
        self.assertEqual(r.status_code, 200)
        return r.cookies[auth.COOKIE], self.client.get("/api/session").json()["csrf"]

    def headers(self, name):
        if name not in self.tokens and name != "fake":
            auth.provision(self.db, name, self.password)
            self.db.commit()
            self.tokens[name] = self.signin(name)
        token, csrf = self.tokens.get(name, ("fake", "fake"))
        return {"cookie": auth.COOKIE + "=" + token, "x-csrf-token": csrf}

    def call(
        self, op, user="Mira", org="Cedar", code=200, raw=None, name="guide.md", **body
    ):
        headers = self.headers(user)
        path = f"/api/{org}/{op}"
        if raw is not None:
            headers["content-type"] = "application/octet-stream"
            r = self.client.post(
                path, params={"name": name}, headers=headers, content=raw
            )
        else:
            r = self.client.post(path, headers=headers, json=body)
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def live(self):
        self.call("activate", consent=True)
        self.call("activate", "Nila", "Delta", consent=True)

    def seed(self):
        self.live()
        return self.call("upload", raw=(root / "samples/Cedar.md").read_bytes())["id"]

    def ask(self, **kw):
        return self.call("ask", question="What is the dispatch deadline?", **kw)

    def test_activation(self):
        self.call("documents", code=403)
        self.call("activate", "Sam", consent=True, code=403)
        self.call("activate", code=403)
        self.live()
        self.live()
        self.assertTrue(self.call("state")["live"])
        self.db.execute("update entitlements set enabled=false")
        self.db.commit()
        self.call("documents", code=403)

    def test_roles(self):
        self.live()
        self.call("upload", "Leo", raw=b"x", code=403)
        self.call("grant", "Sam", target="Sam", level=3, code=403)
        self.call("grant", "Sam", target="Mira", code=403)
        self.call("membership", "Sam", target="Leo", role="admin", code=403)
        self.call("membership", target="Leo", role="owner", code=422)
        self.call("grant", target="Tara", area="qa", level=0)
        self.call("documents", "Tara")
        self.ask(user="Tara", code=403)
        self.call("membership", target="Leo", role="viewer", active=False)
        self.call("state", "Leo", code=403)
        self.call("documents", "Leo", code=403)
        self.db.execute("delete from permissions where person='Tara' and area='module'")
        self.db.commit()
        self.call("actions", "Tara", code=403)

    def test_operator(self):
        self.live()
        self.assertEqual(
            self.client.post("/api/login", json={"target": operator}).status_code, 422
        )
        self.call("overview", "Mira", "_", 403)
        for op in ["documents", "ask", "citation", "actions", "grant"]:
            self.call(op, operator, code=403)
        for op, target in [
            ("users", "Sam"),
            ("orgs", "Delta"),
            ("modules", "knowledge"),
            ("subscriptions", "Cedar"),
        ]:
            self.call(op, operator, "_", target=target, active=False)
        self.call("documents", code=403)
        self.assertTrue(self.call("overview", operator, "_")["audit"])

    def test_isolation(self):
        d = self.seed()
        x = self.ask()["citation"]
        args = {
            "title": "Check",
            "description": "Verify",
            "assignee": "Leo",
            "citation": x,
        }
        i = self.call("save", **args)["id"]
        self.call("save", id=i, **args, status="done")
        self.assertEqual(self.call("action", id=i)["status"], "done")
        self.call("documents", "Nila", code=403)
        self.call("documents", "fake", code=401)
        for op, k in [
            ("document", d),
            ("remove", d),
            ("citation", x),
            ("action", i),
            ("drop", i),
            ("save", i),
        ]:
            self.call(op, "Nila", "Delta", 404, id=k, title="a", description="b")
        for link in [{"assignee": "Leo"}, {"citation": x}]:
            self.call("save", "Nila", "Delta", 403, title="a", description="b", **link)
        self.assertEqual(self.call("documents", "Tara", "Delta"), [])
        self.call(
            "upload", "Nila", "Delta", raw=(root / "samples/Delta.txt").read_bytes()
        )
        self.assertIn("11:00", self.ask(user="Nila", org="Delta")["answer"])
        self.call("remove", id=d)
        self.call("citation", id=x, code=404)
        self.assertIsNone(self.call("action", id=i)["citation"])
        self.assertIsNone(self.ask()["answer"])
        self.call("drop", id=i)
        self.call("action", id=i, code=404)

    def test_evidence(self):
        self.seed()
        x = self.ask()["citation"]
        r = self.call("citation", id=x)
        self.assertEqual(
            (r["quote"], r["first_line"], r["last_line"], r["section"]),
            ("Dispatch deadline: 16:00 IST.", 2, 2, "Dispatch"),
        )
        for q in [
            "Dispatch?",
            "What is the delivery deadline?",
            "What is the dispatch deadline on Fridays?",
        ]:
            self.assertIsNone(self.call("ask", question=q)["answer"])
        self.call("upload", raw=b"Dispatch deadline: 12:00 IST")
        self.assertIsNone(self.ask()["answer"])

    def test_time_value_boundaries_and_exact_evidence(self):
        self.call("activate", consent=True)
        question = "What is the dispatch deadline?"
        cases = [
            ("00:00", True),
            ("12:00", True),
            ("23:59", True),
            ("1:05 AM", True),
            ("01:05 am.", True),
            ("12:00 AM", True),
            ("12:00 pM", True),
            ("23:59 IST.", True),
            ("3 hours.", True),
            ("24:00", False),
            ("23:60", False),
            ("1:60 AM", False),
            ("00:00 AM", False),
            ("13:05 am", False),
            ("20:45 PM", False),
            ("07:35 TBD", False),
            ("07:35 UTC", False),
            ("07:35 local time", False),
            ("07:35 IST on Fridays", False),
            ("07:35 AM.", True),
            ("07:35 AM..", False),
            ("07:35AM", False),
            ("07:35  AM", False),
            ("7:35", False),
            ("07:3", False),
        ]
        for value, valid in cases:
            with self.subTest(value=value):
                quote = f"Dispatch deadline: {value}"
                doc = self.call("upload", raw=f"# Dispatch\n{quote}\n".encode())["id"]
                answer = self.ask()
                suggestions = self.call("suggestions")
                if valid:
                    citation = answer["citation"]
                    self.assertEqual(answer["answer"], f"{quote} [{citation}]")
                    self.assertEqual(suggestions, [question])
                    source = self.call("citation", id=citation, include_context=True)
                    self.assertEqual(
                        (
                            source["doc"],
                            source["quote"],
                            source["first_line"],
                            source["last_line"],
                        ),
                        (doc, quote, 2, 2),
                    )
                else:
                    self.assertIsNone(answer["answer"])
                    self.assertNotIn("citation", answer)
                    self.assertEqual(suggestions, [])
                self.call("remove", id=doc)

    def test_time_values_preserve_conflict_and_tenant_isolation(self):
        self.live()
        self.assertIsNone(self.ask()["answer"])
        doc = self.call("upload", raw=b"Dispatch deadline: 00:00.")["id"]
        delta = {"user": "Nila", "org": "Delta"}
        self.call("upload", raw=b"Dispatch deadline: 12:00 pM.", **delta)
        cedar_citation = self.ask()["citation"]
        delta_answer = self.ask(**delta)
        self.assertEqual(
            delta_answer["answer"],
            f"Dispatch deadline: 12:00 pM. [{delta_answer['citation']}]",
        )
        self.call("document", id=doc, code=404, **delta)
        self.call("citation", id=cedar_citation, code=404, **delta)
        self.call("citation", id=delta_answer["citation"], code=404)
        self.ask(user="Nila", code=403)

        self.call("upload", raw=b"Dispatch deadline: 1:05 AM.")
        conflict = self.ask()
        self.assertIsNone(conflict["answer"])
        self.assertNotIn("citation", conflict)
        self.assertEqual(self.call("suggestions"), [])
        self.assertEqual(self.ask(**delta), delta_answer)

    def test_area_boundaries(self):
        self.seed()
        x = self.ask()["citation"]
        self.call("grant", target="Tara", area="docs", level=0)
        self.call("citation", "Tara", id=x, code=403)
        self.ask(user="Tara", code=403)
        self.call("grant", target="Tara", area="actions", level=0)
        self.call("save", title="a", description="b", assignee="Tara", code=403)
        self.call("actions", "Tara", code=403)
        self.call("grant", target="Sam", area="qa", level=1)
        self.call("grant", "Sam", area="qa", target="Tara", level=2, code=403)
        self.call("citation", "Sam", id=x)
        self.ask(user="Sam", code=403)
        self.call("subscriptions", operator, "_", target="Cedar", active=False)
        self.call("activate", consent=True, code=403)
        self.call("actions", code=403)
        self.call("subscriptions", operator, "_", target="Cedar", active=True)
        self.call("actions")

    def test_conflicting_prose(self):
        self.seed()
        self.call("upload", raw=b"The dispatch deadline is 09:00 IST today.")
        self.assertIsNone(self.ask()["answer"])
        self.call("ask", question="a\x00", code=422)
        self.call("upload", raw=b"x", name="a" * 2100, code=422)

    def test_limits(self):
        self.live()
        for name, data in [
            ("a.exe", b"a"),
            ("../a.txt", b"a"),
            ("a.md", b"\x00"),
            ("a.txt", b"\xff"),
        ]:
            self.call("upload", name=name, raw=data, code=422)
        self.call("upload", raw=b"a" * (service.FILE + 1), code=413)
        self.call("upload", raw=b"abc")
        for limit, n in [("TOTAL", 3), ("COUNT", 1)]:
            with patch.object(service, limit, n):
                self.call("upload", raw=b"x", code=413)

    def test_credentials(self):
        h = self.headers("Mira")
        self.headers("Tara")
        rows = self.db.execute("select salt,verifier from credentials").fetchall()
        self.assertEqual(len({r["salt"] for r in rows}), 2)
        self.assertEqual(len({r["verifier"] for r in rows}), 2)
        self.assertTrue(all(r["verifier"] != self.password.encode() for r in rows))
        stored = self.db.execute(
            "select token_hash from sessions where person='Mira'"
        ).fetchone()["token_hash"]
        self.assertTrue(stored == auth.digest(self.tokens["Mira"][0]))
        self.assertEqual(self.client.get("/api/demo").status_code, 404)
        self.assertEqual(
            self.client.get("/api/session", headers=h).json()["name"], "Mira"
        )
        self.assertEqual(
            self.client.post(
                "/api/login",
                json={"username": "Mira", "password": self.password, "user": "Leo"},
            ).status_code,
            422,
        )
        r = self.client.post(
            "/api/login", json={"username": "Mira", "password": self.password}
        )
        flags = r.headers["set-cookie"].lower()
        self.assertTrue(
            all(k in flags for k in ["httponly", "samesite=strict", "path=/api"])
        )
        self.assertEqual("secure" in flags, not auth.LOCAL)
        self.assertEqual(r.json(), {"ok": True})

    def test_throttle(self):
        self.headers("Mira")
        for i in range(8):
            r = self.client.post(
                "/api/login",
                json={
                    "username": "Mira" if i % 2 else "Unknown",
                    "password": secrets.token_hex(),
                },
            )
            self.assertEqual((r.status_code, r.json()["detail"]), (401, auth.FAILURE))
        self.assertEqual(
            self.client.post(
                "/api/login", json={"username": "Mira", "password": self.password}
            ).status_code,
            401,
        )
        self.db.execute("update login_window set started=now()-interval '2 minutes'")
        self.db.commit()
        self.signin("Mira")

    def test_revocation(self):
        first = self.headers("Mira")
        self.tokens["Mira"] = self.signin("Mira")
        second = self.headers("Mira")
        self.assertEqual(
            self.client.post("/api/logout", headers=first).status_code, 200
        )
        self.assertEqual(
            self.client.get("/api/session", headers=first).status_code, 401
        )
        self.assertEqual(
            self.client.get("/api/session", headers=second).status_code, 200
        )
        self.tokens["Mira"] = self.signin("Mira")
        third = self.headers("Mira")
        self.assertEqual(
            self.client.post("/api/logout-all", headers=third).status_code, 200
        )
        for h in [second, third]:
            self.assertEqual(
                self.client.get("/api/session", headers=h).status_code, 401
            )

    def test_deactivation(self):
        h = self.headers("Tara")
        self.call("users", operator, "_", target="Tara", active=False)
        r = self.client.post(
            "/api/login", json={"username": "Tara", "password": self.password}
        )
        self.assertEqual((r.status_code, r.json()["detail"]), (401, auth.FAILURE))
        self.call("users", operator, "_", target="Tara", active=True)
        self.assertEqual(self.client.get("/api/session", headers=h).status_code, 401)

    def test_csrf_and_expiry(self):
        h = self.headers("Mira")
        for headers in [
            {"cookie": h["cookie"]},
            {**h, "x-csrf-token": "wrong"},
            {**h, "origin": "http://localhost:8765"},
            {**h, "origin": ""},
        ]:
            self.assertEqual(
                self.client.post(
                    "/api/Cedar/activate", headers=headers, json={"consent": True}
                ).status_code,
                403,
            )
        self.assertFalse(self.call("state")["live"])
        self.client.cookies.clear()
        for headers in [
            {},
            {"authorization": self.tokens["Mira"][0]},
            {"cookie": auth.COOKIE + "=bad"},
            {"cookie": auth.COOKIE + "=" + secrets.token_urlsafe(32)},
        ]:
            self.assertEqual(
                self.client.post(
                    "/api/Cedar/activate", headers=headers, json={"consent": True}
                ).status_code,
                401,
            )
        self.db.execute("update sessions set expires=now()-interval '1 second'")
        self.db.commit()
        self.call("state", code=401)

    def test_subscription_activation_and_operator_scope(self):
        self.call("activate", "Mira", code=403)
        self.call("activate", "Sam", consent=True, code=403)
        self.call("activate", "Tara", consent=True, code=403)
        self.call("subscriptions", "Mira", "_", target="Delta", active=False, code=403)
        self.call("activate", consent=True)
        self.call("activate", consent=True)
        self.call("activate", "Nila", "Delta", consent=True)
        self.assertEqual(
            self.db.execute("select count(*) n from subscriptions").fetchone()["n"], 2
        )
        self.assertEqual(
            self.db.execute("select count(*) n from entitlements").fetchone()["n"], 2
        )
        profile = self.client.get("/api/session", headers=self.headers("Sam"))
        self.assertEqual(set(profile.json()["orgs"]), {"Cedar", "Delta"})
        self.assertTrue(self.call("state", "Sam")["live"])
        self.assertTrue(self.call("state", "Sam", "Delta")["live"])

        self.call("subscriptions", operator, "_", target="Cedar", active=False)
        overview = self.call("overview", operator, "_")
        self.assertEqual(
            {r["id"]: r["active"] for r in overview["subscriptions"]},
            {"Cedar": False, "Delta": True},
        )
        self.assertFalse(self.call("state")["live"])
        self.assertTrue(self.call("state")["subscribed"])
        self.call("activate", consent=True, code=403)
        self.call("documents", code=403)
        self.call("documents", operator, code=403)
        self.call("documents", "Sam", "Delta")
        self.call(
            "subscriptions", operator, "_", target="Unknown", active=True, code=404
        )
        self.call("subscriptions", operator, "_", target="Cedar", active=True)
        self.call("documents")

        # Explicit membership is a separate authorization path from platform control.
        self.db.execute(
            "insert into staff(org,person,role) values ('Cedar',%s,'viewer')",
            (operator,),
        )
        self.db.commit()
        self.call("documents", operator, code=403)
        self.db.execute(
            """insert into permissions(org,person,module,area,level)
               select 'Cedar',%s,'knowledge',area,1 from unnest(array['module','docs']) area""",
            (operator,),
        )
        self.db.commit()
        self.call("upload", raw=b"Authorized Cedar fixture")
        self.assertEqual(len(self.call("documents", operator)), 1)
        self.call("documents", operator, "Delta", 403)

    def test_document_suggestions_use_selected_exact_evidence(self):
        self.live()
        selected = self.call(
            "upload",
            raw=(
                b"# Guest desk\r\n"
                b"  - Dispatch deadline: 7:35 AM.\r\n"
                b"Check-in time: 13:00.\r\n"
                b"Shuttle arrival time: 23:00 TBD.\r\n"
            ),
        )["id"]
        self.call(
            "upload",
            raw=b"Check-in time: 15:00.\nCheck-out time: 10:00.",
        )
        question = "What is the dispatch deadline?"
        self.assertEqual(self.call("suggestions", id=selected), [question])
        self.assertEqual(
            self.call("suggestions"), [question, "What is the check-out time?"]
        )
        self.assertIsNone(self.db.execute("select 1 from citations").fetchone())
        for table in ("usage", "audit"):
            self.assertIsNone(
                self.db.execute(
                    f"select 1 from {table} where operation in ('ask', 'suggestions')"
                ).fetchone()
            )
        answer = self.call("ask", question=question)
        citation = self.call("citation", id=answer["citation"], include_context=True)
        self.assertEqual(
            (
                citation["doc"],
                citation["quote"],
                citation["first_line"],
                citation["last_line"],
            ),
            (selected, "  - Dispatch deadline: 7:35 AM.", 2, 2),
        )
        self.assertEqual(
            answer["answer"], f"{citation['quote']} [{answer['citation']}]"
        )

        self.call("remove", id=selected)
        self.call("suggestions", id=selected, code=404)
        replacement = self.call(
            "upload", raw=b"# Overview\nGuests should consult the desk."
        )["id"]
        self.assertNotEqual(replacement, selected)
        self.assertEqual(self.call("suggestions", id=replacement), [])
        self.assertEqual(
            self.call("suggestions"),
            ["What is the check-in time?", "What is the check-out time?"],
        )

    def test_document_suggestions_permissions_and_cap(self):
        self.live()
        doc = self.call(
            "upload",
            raw="\n".join(f"Shift {i} start time: 01:00." for i in range(8)).encode(),
        )["id"]
        self.assertEqual(
            self.call("suggestions", id=doc),
            [f"What is the shift {i} start time?" for i in range(6)],
        )
        self.call("suggestions", id=0, code=404)
        self.call("suggestions", "fake", id=doc, code=401)
        self.call("suggestions", "Leo", id=doc, code=403)
        self.call("suggestions", operator, id=doc, code=403)
        self.call("suggestions", "Nila", "Delta", 404, id=doc)
        self.call("grant", target="Tara", area="docs", level=0)
        self.call("suggestions", "Tara", id=doc, code=403)
        self.call("subscriptions", operator, "_", target="Cedar", active=False)
        self.call("suggestions", id=doc, code=403)

    def test_suggestions_evidence_and_no_accounting(self):
        self.live()
        self.assertEqual(self.call("suggestions"), [])
        quote = "1. Bag collection window: 3 hours."
        doc = self.call(
            "upload",
            raw=(
                "# Desk\n"
                + quote
                + "\n"
                + "Conflicting duration: 4 hours.\nConflicting duration: 5 hours.\n"
                + "Front desk: staffed continuously.\n"
                + "Repeated duration: 8 hours.\nRepeated duration: 8 hours.\n"
                + "# Draft\nDraft duration: 2 hours."
            ).encode(),
        )["id"]

        def counts():
            return [
                self.db.execute("select count(*) as n from " + name).fetchone()["n"]
                for name in ("citations", "audit")
            ]

        before = counts()
        self.assertEqual(
            self.call("suggestions"), ["What is the bag collection window?"]
        )
        self.assertEqual(
            self.call("suggestions"), ["What is the bag collection window?"]
        )
        self.assertEqual(counts(), before)
        self.assertIsNone(
            self.db.execute(
                "select 1 from usage where operation in ('ask','suggestions')"
            ).fetchone()
        )

        self.call("upload", "Nila", "Delta", raw=b"Remote collection time: 7 hours.")
        self.assertEqual(
            self.call("suggestions", "Nila", "Delta"),
            ["What is the remote collection time?"],
        )
        self.call("suggestions", "Mira", "Delta", 403)
        for question in self.call("suggestions"):
            answer = self.call("ask", question=question)
            citation = self.call("citation", id=answer["citation"])
            self.assertEqual(
                (
                    citation["doc"],
                    citation["quote"],
                    citation["first_line"],
                    citation["last_line"],
                ),
                (doc, quote, 2, 2),
            )

        self.call("remove", id=doc)
        self.assertEqual(self.call("suggestions"), [])
        self.assertIsNone(
            self.call("ask", question="What is the bag collection window?")["answer"]
        )
        self.call("upload", raw=b"Replacement window: 6 hours.")
        self.assertEqual(self.call("suggestions"), ["What is the replacement window?"])
        self.assertIn(
            "6 hours",
            self.call("ask", question="What is the replacement window?")["answer"],
        )

    def test_suggestions_permissions_and_limits(self):
        self.live()
        self.call(
            "upload",
            raw="\n".join(f"Window {i}: {i + 1} hours." for i in range(8)).encode(),
        )
        expected = [f"What is the window {i}?" for i in range(6)]
        self.assertEqual(self.call("suggestions"), expected)
        with patch.object(service, "SUGGESTION_PASSAGE_LIMIT", 7):
            self.assertEqual(self.call("suggestions"), [])
        with patch.object(service, "SUGGESTION_CANDIDATE_LIMIT", 2):
            self.assertEqual(self.call("suggestions"), expected[:2])
        self.call("suggestions", "Leo", code=403)
        self.call("grant", target="Tara", area="docs", level=0)
        self.call("suggestions", "Tara", code=403)
        self.call("suggestions", operator, code=403)
        self.db.execute("update entitlements set enabled=false where org='Cedar'")
        self.db.commit()
        self.call("suggestions", code=403)

    def test_citation_context_exact_lines_and_independent_references(self):
        self.live()
        lines = [
            "# Evidence",
            "above",
            "",
            "  Desk opening: 08:15 IST.",
            "below <script>plain text</script>",
            "",
            "tail",
            "Spare key window: 2 hours.",
        ]
        first = self.call("upload", raw="\r\n".join(lines).encode())["id"]
        a = self.call("ask", question="What is the desk opening?")["citation"]
        b = self.call("ask", question="What is the spare key window?")["citation"]
        self.assertNotEqual(a, b)
        normal = self.call("citation", id=a)
        self.assertNotIn("body", normal)
        self.assertNotIn("context", normal)
        for cid, line, low, high in ((a, 4, 1, 7), (b, 8, 5, 8), (a, 4, 1, 7)):
            evidence = self.call("citation", id=cid, include_context=True)
            self.assertEqual(evidence["doc"], first)
            self.assertEqual(evidence["name"], "guide.md")
            self.assertEqual(evidence["version"], 1)
            self.assertEqual(evidence["section"], "Evidence")
            self.assertEqual(
                (evidence["quote"], evidence["first_line"], evidence["last_line"]),
                (lines[line - 1], line, line),
            )
            self.assertEqual(
                evidence["context"],
                [
                    {"line": number, "text": lines[number - 1]}
                    for number in range(low, high + 1)
                ],
            )
            self.assertNotIn("body", evidence)

    def test_citation_context_permissions_and_lifecycle(self):
        self.live()
        first = self.call("upload", raw=b"Desk opening: 08:15 IST.")["id"]
        question = {"question": "What is the desk opening?"}
        old = self.call("ask", **question)["citation"]
        self.call("citation", id=0, include_context=True, code=404)
        self.call("citation", "Nila", "Delta", 404, id=old, include_context=True)
        self.call("citation", "Nila", "Cedar", 403, id=old, include_context=True)
        self.call("citation", "Leo", id=old, include_context=True)
        self.call("grant", target="Leo", area="docs", level=0)
        self.call("citation", "Leo", id=old, include_context=True, code=403)
        self.call("grant", target="Tara", area="qa", level=0)
        self.call("citation", "Tara", id=old, include_context=True, code=403)
        self.call("remove", id=first)
        self.call("citation", id=old, include_context=True, code=404)
        self.assertIsNone(self.call("ask", **question)["answer"])
        new_doc = self.call("upload", raw=b"# New\nDesk opening: 09:30 IST.")["id"]
        new = self.call("ask", **question)["citation"]
        self.assertNotEqual(new, old)
        self.assertNotEqual(new_doc, first)
        self.call("citation", id=old, include_context=True, code=404)
        evidence = self.call("citation", id=new, include_context=True)
        self.assertEqual(
            (evidence["doc"], evidence["quote"], evidence["first_line"]),
            (new_doc, "Desk opening: 09:30 IST.", 2),
        )
        self.db.execute("update entitlements set enabled=false where org='Cedar'")
        self.db.commit()
        self.call("citation", id=new, include_context=True, code=403)
