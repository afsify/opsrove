"""Real HTTPS qualification of fictional operator/free subscription separation."""
from collections import Counter
from http.cookies import SimpleCookie
from secrets import token_urlsafe
import json


def check_subscription_lifecycle(get, send, post, caller, cedar, known_citation, main, fixture_admin, auth):
    from backend.app.core.db import operator

    assert operator == "Control"
    assert fixture_admin.execute(
        "select current_database() as db,current_user as role,current_schema() as schema"
    ).fetchone() == {"db": "opsrove_verify", "role": "opsrove_schema_admin", "schema": "opsrove_app"}
    assert fixture_admin.execute("select count(*) n from staff where person=%s", (operator,)).fetchone()["n"] == 0
    for actor in (operator, "Nila"):
        assert fixture_admin.execute("select count(*) n from credentials where person=%s", (actor,)).fetchone()["n"] == 0
        assert fixture_admin.execute("select count(*) n from sessions where person=%s", (actor,)).fetchone()["n"] == 0

    def plans():
        return fixture_admin.execute(
            """select s.org,s.module,s.plan,s.active,e.enabled,p.price
               from subscriptions s join entitlements e using(org,module)
               join plans p on (p.module,p.id)=(s.module,s.plan) order by s.org"""
        ).fetchall()

    original = plans()
    assert original == [{"org": "Cedar", "module": "knowledge", "plan": "free",
                         "active": True, "enabled": True, "price": 0}]
    assert fixture_admin.execute("select count(*) n from subscriptions where org=%s", ("Delta",)).fetchone()["n"] == 0
    assert fixture_admin.execute("select count(*) n from entitlements where org=%s", ("Delta",)).fetchone()["n"] == 0
    fixture_admin.commit()

    tracked = ("state", "documents", "document", "passage-search", "ask", "citation", "suggestions",
               "activate", "staff", "actions", "save", "upload", "remove", "overview", "subscriptions")
    successful = Counter()
    delta_doc = None
    delta = control = None

    def snapshot(org):
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))
            counts = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                           for table in ("documents", "passages", "citations", "actions"))
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                (org, list(tracked)),
            ).fetchall()}
            audit = {(r["actor"], r["operation"]): r["n"] for r in runtime.execute(
                "select actor,operation,count(*) n from audit where org=%s and operation=any(%s) group by actor,operation",
                (org, list(tracked)),
            ).fetchall()}
            return counts, usage, audit

    def operator_audit():
        with main.connect() as runtime:
            return {row["operation"]: row["n"] for row in runtime.execute(
                "select operation,count(*) n from audit where actor=%s and org is null and operation=any(%s) group by operation",
                (operator, list(tracked)),
            ).fetchall()}

    baseline = {org: snapshot(org) for org in ("Cedar", "Delta")}
    baseline_control = operator_audit()

    def profile(headers, actor, orgs, platform=False):
        status, _, body = get("/api/session", headers)
        assert status == 200
        info = json.loads(body)
        assert (info["name"], info["orgs"], info["operator"]) == (actor, orgs, platform)
        return info["csrf"]

    def login(actor, orgs, platform=False):
        password = token_urlsafe(24)
        auth.provision(fixture_admin, actor, password)
        fixture_admin.commit()
        status, headers, _ = post("/api/login", {"username": actor, "password": password}, caller)
        assert status == 200
        cookies = SimpleCookie()
        cookies.load(headers["Set-Cookie"])
        item = cookies[auth.COOKIE]
        assert item["secure"] and item["httponly"] and item["samesite"].lower() == "strict"
        signed = caller | {"Cookie": f"{auth.COOKIE}={item.value}"}
        return signed | {"X-CSRF-Token": profile(signed, actor, orgs, platform)}

    def invoke(actor, org, headers, op, payload=None, expected=200):
        status, _, body = post(f"/api/{org}/{op}", payload or {}, headers)
        assert status == expected, "Unexpected subscription lifecycle HTTP status"
        if status == 200 and op != "suggestions":
            successful[(actor, org, op)] += 1
        return json.loads(body)

    def raw_upload(actor, org, headers, filename, text, expected=200):
        status, _, body = send("POST", f"/api/{org}/upload?name={filename.replace(' ', '%20')}",
            headers | {"Content-Type": "application/octet-stream"}, text.encode())
        assert status == expected
        if status == 200:
            successful[(actor, org, "upload")] += 1
            return json.loads(body)["id"]
        return None

    def check_rls():
        # The existing RLS policies separate tenant read/activation and
        # privileged overview/target scopes. Every probe is read-only or a
        # deliberately denied no-op, inside the disposable runtime.
        with main.connect() as runtime:
            assert runtime.execute("select count(*) n from subscriptions").fetchone()["n"] == 0
            assert runtime.execute("select count(*) n from entitlements").fetchone()["n"] == 0
            runtime.execute("select set_config('opsrove.subscription_tenant', %s, true)", ("Cedar",))
            assert runtime.execute("select org from subscriptions").fetchall() == [{"org": "Cedar"}]
            assert runtime.execute("select org from entitlements").fetchall() == [{"org": "Cedar"}]
            assert runtime.execute("update subscriptions set active=active where org=%s", ("Cedar",)).rowcount == 0
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.subscription_operator', %s, true)", ("overview",))
            assert runtime.execute("select org from subscriptions order by org").fetchall() == [
                {"org": "Cedar"}, {"org": "Delta"}]
            assert runtime.execute("select count(*) n from entitlements").fetchone()["n"] == 0
            assert runtime.execute("update subscriptions set active=active where org=%s", ("Cedar",)).rowcount == 0
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.subscription_operator', %s, true),"
                            "set_config('opsrove.subscription_target', %s, true)", ("target", "Cedar"))
            assert runtime.execute("select org from subscriptions").fetchall() == [{"org": "Cedar"}]
            assert runtime.execute("update subscriptions set active=active where org=%s", ("Delta",)).rowcount == 0

    def overview():
        result = invoke(operator, "_", control, "overview")
        assert set(result) == {"users", "orgs", "modules", "subscriptions", "audit"}
        assert all(set(row) == {"id", "active"} for row in result["subscriptions"])
        return {row["id"]: row["active"] for row in result["subscriptions"]}

    def operator_set(org, active, expected=200):
        return invoke(operator, "_", control, "subscriptions", {"target": org, "active": active}, expected)

    def member(op, payload=None, expected=200):
        return invoke("Mira", "Cedar", cedar, op, payload, expected)

    def other(op, payload=None, expected=200):
        return invoke("Nila", "Delta", delta, op, payload, expected)

    try:
        delta = login("Nila", ["Delta"])
        control = login(operator, [], True)
        assert other("activate", {"consent": True}) is True
        assert plans() == original + [{"org": "Delta", "module": "knowledge", "plan": "free",
                                       "active": True, "enabled": True, "price": 0}]
        fixture_admin.commit()
        delta_doc = raw_upload("Nila", "Delta", delta, "Fictional Entitlement Delta.md",
                               "# Current\nThe indigo shelf deadline is 15:25.\n")
        assert check_rls() is None
        assert overview() == {"Cedar": True, "Delta": True}
        assert invoke("Mira", "_", cedar, "overview", expected=403)
        invoke("Mira", "_", cedar, "subscriptions", {"target": "Cedar", "active": False}, 403)
        invoke("Nila", "_", delta, "subscriptions", {"target": "Cedar", "active": False}, 403)
        for org in ("Cedar", "Delta"):
            for op, payload in (
                ("state", {}), ("documents", {}), ("document", {"id": delta_doc}),
                ("ask", {"question": "What is the dock inventory deadline?"}),
                ("citation", {"id": known_citation}),
                ("passage-search", {"target": "deadline"}),
                ("activate", {"consent": True}),
            ):
                invoke(operator, org, control, op, payload, 403)
        assert member("state")["live"] is True
        cedar_citation = member("citation", {"id": known_citation})
        cedar_doc = cedar_citation["doc"]
        assert cedar_citation["quote"] == "The dock inventory deadline is 18:40."
        assert other("document", {"id": delta_doc})["org"] == "Delta"
        profile(cedar, "Mira", ["Cedar"])
        profile(delta, "Nila", ["Delta"])
        operator_set("FictionalUnknown54", False, 404)
        assert operator_set("Cedar", False) is True
        assert overview() == {"Cedar": False, "Delta": True}
        assert member("state")["live"] is False and member("state")["subscribed"] is True
        # Existing valid session remains signed in, but all protected tenant
        # reads/writes fail on actual operator free-subscription suspension.
        profile(cedar, "Mira", ["Cedar"])
        for op, payload in (
            ("documents", {}), ("document", {"id": cedar_doc}),
            ("ask", {"question": "What is the dock inventory deadline?"}),
            ("citation", {"id": known_citation}), ("suggestions", {"id": cedar_doc}),
            ("passage-search", {"target": "dock inventory", "id": cedar_doc}),
            ("activate", {"consent": True}), ("staff", {}), ("actions", {}),
        ):
            member(op, payload, 403)
        raw_upload("Mira", "Cedar", cedar, "Fictional Suspended Upload.md", "Fictional", 403)
        assert other("state")["live"] is True
        assert other("document", {"id": delta_doc})["body"] == "# Current\nThe indigo shelf deadline is 15:25.\n"
        matches = other("passage-search", {"target": "indigo shelf", "id": delta_doc})
        assert matches["truncated"] is False and len(matches["matches"]) == 1
        assert matches["matches"][0]["quote"] == "The indigo shelf deadline is 15:25."
        assert operator_set("Cedar", True) is True
        assert overview() == {"Cedar": True, "Delta": True}
        profile(cedar, "Mira", ["Cedar"])
        assert member("state")["live"] is True
        assert member("document", {"id": cedar_doc})["org"] == "Cedar"
        assert member("citation", {"id": known_citation}) == cedar_citation
        assert member("passage-search", {"target": "dock inventory", "id": cedar_doc})["matches"][0]["quote"] == cedar_citation["quote"]
        assert other("remove", {"id": delta_doc}) == {"id": delta_doc}
        delta_doc = None
        for org, actor in (("Cedar", "Mira"), ("Delta", "Nila")):
            after = snapshot(org)
            assert after[0] == baseline[org][0], "Unexpected evidence/data rows"
            for op in tracked:
                count = successful[(actor, org, op)]
                assert after[1].get(op, 0) == baseline[org][1].get(op, 0) + count
                assert after[2].get((actor, op), 0) == baseline[org][2].get((actor, op), 0) + count
                assert after[2].get((operator, op), 0) == baseline[org][2].get((operator, op), 0)
        actual = operator_audit()
        assert successful[(operator, "_", "subscriptions")] == 2
        assert successful[(operator, "_", "overview")] == 3
        for op in tracked:
            assert actual.get(op, 0) == baseline_control.get(op, 0) + successful[(operator, "_", op)]
        assert post("/api/logout", {}, delta)[0] == 200
        assert post("/api/logout", {}, control)[0] == 200
        print("Stage 54 CI: actual operator separation, subscription RLS scope, free tenant targeted suspend/restore, live-session access denial, unaffected other tenant and exact accounting passed", flush=True)
    finally:
        # Restore only original Cedar free activation and remove this test's
        # disposable Delta fixture, plan and synthetic credentials/sessions.
        fixture_admin.rollback()
        if delta_doc is not None:
            fixture_admin.execute("delete from documents where org=%s and id=%s", ("Delta", delta_doc))
        fixture_admin.execute("update subscriptions set active=%s where org=%s and module='knowledge' and plan='free'",
                              (original[0]["active"], "Cedar"))
        fixture_admin.execute("delete from entitlements where org=%s and module='knowledge'", ("Delta",))
        fixture_admin.execute("delete from subscriptions where org=%s and module='knowledge' and plan='free'", ("Delta",))
        for actor in (operator, "Nila"):
            fixture_admin.execute("delete from sessions where person=%s", (actor,))
            fixture_admin.execute("delete from credentials where person=%s", (actor,))
        fixture_admin.commit()
    assert plans() == original
    fixture_admin.commit()
