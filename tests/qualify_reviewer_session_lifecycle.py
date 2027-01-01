"""Synthetic real reviewer HTTPS login-window and session lifecycle qualification."""
from http.cookies import SimpleCookie
from secrets import token_urlsafe

from psycopg.errors import InsufficientPrivilege


def check_reviewer_session_lifecycle(get, post, caller, original, password, main, auth, fixture_admin):
    """Use only the existing disposable Mira account; no user/role creation."""
    assert fixture_admin.execute("select current_database() as db,current_user as role,current_schema() as schema").fetchone() == {
        "db": "opsrove_verify", "role": "opsrove_schema_admin", "schema": "opsrove_app",
    }
    state_calls = 0

    def state(headers, expected=200):
        nonlocal state_calls
        status, _, _ = post("/api/Cedar/state", {}, headers)
        assert status == expected
        state_calls += int(status == 200)

    def session(headers, expected=200):
        status, _, body = get("/api/session", headers)
        assert status == expected
        if expected == 200:
            import json
            profile = json.loads(body)
            assert profile["name"] == "Mira" and profile["operator"] is False
            assert profile["orgs"] == ["Cedar"]
            return profile["csrf"]

    def signin():
        status, headers, _ = post("/api/login", {"username": "Mira", "password": password}, caller)
        assert status == 200
        cookies = SimpleCookie()
        cookies.load(headers["Set-Cookie"])
        item = cookies[auth.COOKIE]
        assert item["secure"] and item["httponly"] and item["samesite"].lower() == "strict"
        assert item["path"] == "/api" and int(item["max-age"]) == auth.TTL
        token = item.value
        signed = caller | {"Cookie": f"{auth.COOKIE}={token}"}
        csrf = session(signed)
        assert csrf == auth.csrf(token)
        return token, signed | {"X-CSRF-Token": csrf}

    def failed_login(name, candidate):
        import json
        status, headers, body = post("/api/login", {"username": name, "password": candidate}, caller)
        assert status == 401 and json.loads(body) == {"detail": auth.FAILURE}
        assert headers.get("Set-Cookie") is None

    def counts():
        with main.connect() as runtime:
            return runtime.execute(
                "select count(*) as total, count(*) filter (where revoked is null and expires>clock_timestamp()) as valid "
                "from sessions where person=%s", ("Mira",),
            ).fetchone()

    def failures():
        with main.connect() as runtime:
            return runtime.execute("select failures from login_window").fetchone()["failures"]

    def age_window():
        # Advance only this disposable test database's old login-window timestamp;
        # never change the server policy, accepted clock or configured threshold.
        with main.connect() as runtime:
            assert runtime.execute("update login_window set started=clock_timestamp()-interval '2 minutes'").rowcount == 1

    def meters():
        with main.connect() as runtime:
            runtime.execute("select set_config('opsrove.tenant_id', %s, true)", ("Cedar",))
            usage = runtime.execute(
                "select coalesce(sum(total),0) n from usage where org=%s and operation='state'",
                ("Cedar",),
            ).fetchone()["n"]
            audit = runtime.execute(
                "select count(*) n from audit where org=%s and actor=%s and operation='state'",
                ("Cedar", "Mira"),
            ).fetchone()["n"]
            rows = tuple(runtime.execute(f"select count(*) n from {table}").fetchone()["n"]
                         for table in ("documents", "citations", "actions"))
            return usage, audit, rows

    def assert_clear(headers):
        cookies = SimpleCookie()
        cookies.load(headers["Set-Cookie"])
        item = cookies[auth.COOKIE]
        assert item.value == "" and item["path"] == "/api"
        assert item["secure"] and item["httponly"] and item["samesite"].lower() == "strict"
        assert item["max-age"] == "0"

    before = meters()
    try:
        age_window()
        first_token, first = signin()
        assert failures() == 0
        start = counts()
        # Real wrong-password and unknown-account responses share one bounded
        # global budget and never mint another session or disclose existence.
        for i in range(8):
            candidate = token_urlsafe(32)
            assert candidate != password
            failed_login("Mira" if i % 2 else "FictionalUnknown51", candidate)
            assert failures() == i + 1
        assert counts() == start
        failed_login("Mira", password)
        assert failures() == 8 and counts() == start
        # The temporary sign-in throttle must not revoke a valid prior session.
        session(first)
        state(first)
        age_window()
        second_token, second = signin()
        assert failures() == 0 and second_token != first_token
        assert counts()["valid"] == start["valid"] + 1

        # A valid cookie paired with another session's valid CSRF token must
        # fail; a correct token in its own session still works.
        assert first["X-CSRF-Token"] != second["X-CSRF-Token"]
        mismatched = first | {"X-CSRF-Token": second["X-CSRF-Token"]}
        state(mismatched, 403)
        assert post("/api/logout", {}, mismatched)[0] == 403
        missing = {k: v for k, v in second.items() if k.lower() != "x-csrf-token"}
        assert post("/api/logout-all", {}, missing)[0] == 403
        session(first)
        session(second)
        state(second)
        status, headers, _ = post("/api/logout", {}, first)
        assert status == 200
        assert_clear(headers)
        session(first, 401)
        state(first, 401)
        session(second)
        state(second)

        # Expire just a newly issued synthetic session, not the auth clock or
        # policy. Its old cookie and CSRF must fail every later request.
        third_token, third = signin()
        assert len({first_token, second_token, third_token}) == 3
        expiry = "update sessions set expires=clock_timestamp()-interval '1 second' where person=%s and token_hash=%s"
        identity = ("Mira", auth.digest(third_token))
        # 003_runtime_grants permits INSERT(expires), UPDATE(revoked) only.
        # Explicitly prove runtime cannot rewrite expiry, then use the already
        # open, attested disposable migration-owner fixture connection.
        try:
            with main.connect() as runtime:
                assert runtime.execute(
                    "select has_column_privilege(current_user,'sessions','expires','UPDATE') as allowed",
                ).fetchone() == {"allowed": False}
                runtime.execute(expiry, identity)
        except InsufficientPrivilege:
            pass
        else:
            raise AssertionError("Runtime unexpectedly rewrote a session expiry")
        print("Stage 51 fixture: runtime expiry mutation denied", flush=True)
        with fixture_admin.transaction():
            assert fixture_admin.execute(expiry, identity).rowcount == 1
        fixture_admin.commit()
        print("Stage 51 fixture: attested synthetic migration-owner expiry committed", flush=True)
        session(third, 401)
        state(third, 401)
        session(second)
        state(second)

        # Original gateway session plus independently valid second session are
        # both revoked by explicit all-session logout, unlike single logout.
        session(original)
        status, headers, _ = post("/api/logout-all", {}, second)
        assert status == 200
        assert_clear(headers)
        for headers in (first, second, third, original):
            session(headers, 401)
            state(headers, 401)
        assert counts()["valid"] == 0
        # Fresh login works after revocation; old cookies remain revoked.
        fourth_token, fourth = signin()
        assert fourth_token not in {first_token, second_token, third_token}
        session(original, 401)
        state(fourth)
        status, headers, _ = post("/api/logout", {}, fourth)
        assert status == 200
        assert_clear(headers)
        session(fourth, 401)
        assert counts()["valid"] == 0
        after = meters()
        assert after[:2] == (before[0] + state_calls, before[1] + state_calls)
        assert after[2] == before[2]
        print("Stage 51 CI: real HTTPS global eight-failure budget, generic denial/no session, window reset, CSRF binding, single/logout-all revocation, expiry, fresh login and audit passed", flush=True)
    finally:
        # Last test on the disposable reviewer instance. Ensure no synthetic
        # session remains usable if any assertion fails; no live data involved.
        with main.connect() as runtime:
            runtime.execute("update sessions set revoked=clock_timestamp() where person=%s and revoked is null", ("Mira",))
            runtime.execute("update login_window set started=clock_timestamp()-interval '2 minutes',failures=0")
