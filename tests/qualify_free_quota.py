"""Actual disposable reviewer HTTPS free-quota boundary and concurrent accounting."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from http.cookies import SimpleCookie
from secrets import token_urlsafe
from threading import Barrier
import json


def check_free_quota(get, send, post, caller, owner, main, fixture_admin, auth):
    assert fixture_admin.execute(
        "select current_database() as db,current_user as role,current_schema() as schema"
    ).fetchone() == {"db": "opsrove_verify", "role": "opsrove_schema_admin", "schema": "opsrove_app"}
    status, _, body = get("/api/limits", caller)
    assert status == 200
    limits = json.loads(body)
    assert limits == {"file": 65536, "count": 20, "total": 524288}
    file_limit, count_limit, total_limit = limits["file"], limits["count"], limits["total"]

    def plans():
        return fixture_admin.execute(
            """select s.org,s.module,s.plan,s.active,e.enabled,p.price
               from subscriptions s join entitlements e using(org,module)
               join plans p on (p.module,p.id)=(s.module,s.plan) order by s.org"""
        ).fetchall()

    original_plans = plans()
    assert original_plans == [{"org": "Cedar", "module": "knowledge", "plan": "free",
                               "active": True, "enabled": True, "price": 0}]
    assert fixture_admin.execute("select count(*) n from subscriptions where org=%s", ("Delta",)).fetchone()["n"] == 0
    assert fixture_admin.execute("select count(*) n from entitlements where org=%s", ("Delta",)).fetchone()["n"] == 0
    assert fixture_admin.execute("select count(*) n from credentials where person=%s", ("Nila",)).fetchone()["n"] == 0
    assert fixture_admin.execute("select count(*) n from sessions where person=%s", ("Nila",)).fetchone()["n"] == 0
    fixture_admin.commit()

    docs = {"Cedar": [], "Delta": []}
    calls = {"Cedar": Counter(), "Delta": Counter()}
    owners = {"Cedar": owner}
    actors = {"Cedar": "Mira", "Delta": "Nila"}
    tracked_ops = ("upload", "remove", "activate", "ask", "citation", "save", "actions")

    def snapshot(org):
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", (org,))
            documents = runtime.execute(
                "select count(*) n, coalesce(sum(octet_length(body)),0) bytes from documents"
            ).fetchone()
            dependent = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                              for table in ("passages", "citations", "actions"))
            usage = {r["operation"]: r["total"] for r in runtime.execute(
                "select operation,total from usage where org=%s and operation=any(%s)",
                (org, list(tracked_ops)),
            ).fetchall()}
            audit = {r["operation"]: r["n"] for r in runtime.execute(
                """select operation,count(*) n from audit where org=%s and actor=%s and operation=any(%s)
                   group by operation""", (org, actors[org], list(tracked_ops)),
            ).fetchall()}
            return documents, dependent, usage, audit

    before = {org: snapshot(org) for org in docs}

    def request_upload(org, filename, payload):
        return send("POST", f"/api/{org}/upload?name={filename.replace(' ', '%20')}",
                    owners[org] | {"Content-Type": "application/octet-stream"}, payload)

    def remember(org, result):
        status, _, body = result
        assert status == 200, "Expected a synthetic quota upload to succeed"
        doc = json.loads(body)["id"]
        assert type(doc) is int and doc > 0
        docs[org].append(doc)
        calls[org]["upload"] += 1
        return doc

    def upload(org, filename, payload):
        return remember(org, request_upload(org, filename, payload))

    def deny_upload(org, filename, payload):
        prior = snapshot(org)
        assert request_upload(org, filename, payload)[0] == 413
        assert snapshot(org) == prior, "Denied upload wrote quota rows or accounting"

    def remove(org, doc):
        status, _, _ = post(f"/api/{org}/remove", {"id": doc}, owners[org])
        assert status == 200
        docs[org].remove(doc)
        calls[org]["remove"] += 1

    def clear(org):
        for doc in reversed(docs[org][:]):
            remove(org, doc)

    def race_last(org, label, payload, target_documents, target_bytes):
        prior = snapshot(org)
        barrier = Barrier(2)
        def attempt(number):
            barrier.wait(timeout=10)
            return request_upload(org, f"Fictional Quota {label} Race {number}.md", payload)
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(attempt, (1, 2)))
        # Record the actual accepted IDs before assertions so cleanup can
        # remove even an unexpectedly admitted second document.
        winners = [remember(org, result) for result in results if result[0] == 200]
        assert sorted(result[0] for result in results) == [200, 413]
        assert len(winners) == 1
        after = snapshot(org)
        assert after[0] == {"n": target_documents, "bytes": target_bytes}
        assert after[1] == (prior[1][0] + 1, prior[1][1], prior[1][2])
        for index in (2, 3):
            assert after[index].get("upload", 0) == prior[index].get("upload", 0) + 1
            assert all(after[index].get(op, 0) == prior[index].get(op, 0)
                       for op in tracked_ops if op != "upload")
        return winners[0]

    try:
        # Only the existing fictional Delta owner is provisioned in this
        # disposable schema. No user created, payment or plan change.
        password = token_urlsafe(24)
        auth.provision(fixture_admin, "Nila", password)
        fixture_admin.commit()
        status, headers, _ = post("/api/login", {"username": "Nila", "password": password}, caller)
        assert status == 200
        cookies = SimpleCookie()
        cookies.load(headers["Set-Cookie"])
        item = cookies[auth.COOKIE]
        assert item["secure"] and item["httponly"] and item["samesite"].lower() == "strict"
        signed = caller | {"Cookie": f"{auth.COOKIE}={item.value}"}
        status, _, body = get("/api/session", signed)
        assert status == 200
        profile = json.loads(body)
        assert profile["name"] == "Nila" and profile["orgs"] == ["Delta"] and not profile["operator"]
        owners["Delta"] = signed | {"X-CSRF-Token": profile["csrf"]}
        assert post("/api/Delta/activate", {"consent": True}, owner)[0] == 403
        assert post("/api/Delta/activate", {"consent": False}, owners["Delta"])[0] == 403
        status, _, body = post("/api/Delta/activate", {"consent": True}, owners["Delta"])
        assert status == 200 and json.loads(body) is True
        calls["Delta"]["activate"] += 1
        assert plans() == original_plans + [{"org": "Delta", "module": "knowledge", "plan": "free",
                                            "active": True, "enabled": True, "price": 0}]
        fixture_admin.commit()

        # Per-file bound is enforced by the actual HTTP gateway/application.
        deny_upload("Cedar", "Fictional Quota Above File.md", b"X" * (file_limit + 1))
        assert 0 < before["Cedar"][0]["n"] < count_limit - 1
        assert 0 < before["Cedar"][0]["bytes"] < total_limit - file_limit

        # Fill to exactly one spare document, then race two ordinary HTTPS
        # uploads. Existing tenant row lock must admit exactly one.
        filler = b"Fictional quota filler."
        for number in range(count_limit - 1 - before["Cedar"][0]["n"]):
            upload("Cedar", f"Fictional Quota Count {number}.md", filler)
        pre_count = snapshot("Cedar")[0]
        assert pre_count["n"] == count_limit - 1
        winner = race_last("Cedar", "Count", filler, count_limit, pre_count["bytes"] + len(filler))
        deny_upload("Cedar", "Fictional Quota Beyond Count.md", filler)

        # Other free tenant is unaffected by the full Cedar quota and cannot
        # read that winning Cedar document using its own tenant route.
        delta_doc = upload("Delta", "Fictional Quota Delta.md", b"Fictional independent tenant quota.")
        assert post("/api/Delta/document", {"id": winner}, owners["Delta"])[0] == 404
        assert post("/api/Cedar/document", {"id": winner}, owners["Delta"])[0] == 403
        assert post("/api/Cedar/document", {"id": delta_doc}, owner)[0] == 404
        clear("Cedar")
        assert snapshot("Cedar")[:2] == before["Cedar"][:2]

        # Fill bytes through ordinary HTTP, including exact file-size files.
        # The last two requests both fit individually, not jointly.
        remaining = total_limit - snapshot("Cedar")[0]["bytes"]
        number = 0
        while remaining > file_limit:
            upload("Cedar", f"Fictional Quota Bytes {number}.md", b"Q" * file_limit)
            remaining -= file_limit
            number += 1
        pre_bytes = snapshot("Cedar")[0]
        assert 0 < remaining <= file_limit and pre_bytes["bytes"] + remaining == total_limit
        assert pre_bytes["n"] + 1 < count_limit
        race_last("Cedar", "Bytes", b"R" * remaining, pre_bytes["n"] + 1, total_limit)
        deny_upload("Cedar", "Fictional Quota Beyond Bytes.md", b"X")
        # Deleting fixture files frees normal quota; a new authorized upload succeeds.
        clear("Cedar")
        upload("Cedar", "Fictional Quota Recovered.md", filler)
        clear("Cedar")
        clear("Delta")
        for org in docs:
            final = snapshot(org)
            assert final[:2] == before[org][:2], "Quota fixture leaked document or passage rows"
            for index in (2, 3):
                for op in tracked_ops:
                    assert final[index].get(op, 0) == before[org][index].get(op, 0) + calls[org][op]
        assert post("/api/logout", {}, owners["Delta"])[0] == 200
        print("Stage 53 CI: actual free file/count/byte quota, concurrent last-slot and last-byte admission, denied no rows/accounting, free tenant isolation and delete/recovery passed", flush=True)
    finally:
        # Remove only synthetic uploads recorded during this qualification; the
        # original Cedar fixture, plan and data are left untouched.
        for org in docs:
            if org in owners:
                clear(org)
        fixture_admin.rollback()
        fixture_admin.execute("delete from sessions where person=%s", ("Nila",))
        fixture_admin.execute("delete from credentials where person=%s", ("Nila",))
        fixture_admin.execute("delete from entitlements where org=%s and module='knowledge'", ("Delta",))
        fixture_admin.execute("delete from subscriptions where org=%s and module='knowledge' and plan='free'", ("Delta",))
        fixture_admin.commit()
    assert plans() == original_plans
    fixture_admin.commit()
