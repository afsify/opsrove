"""Execute-only invitation boundary in a disposable, attested CI schema."""

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from secrets import token_urlsafe

from psycopg import errors, sql

from ci_fixture_invitation_broker import digest
from ci_fixture_invitation_pg18 import AREAS, MATRIX, ORG, OWNER, InjectedFailure, execute, fixture_ddl, seed, snapshot
from fixture_invitation_policy import Denied, Grants, Invitation, Issuer, TargetState, accept_invitation


AUDIENCE = "fixture-sealed-redemption"
TARGET = "fixture-sealed-actor"
OTHER = "fixture-sealed-other"


def setup(admin, schema, roles, owner):
    with admin.transaction():
        fixture_ddl(admin, schema, owner)
        seed(admin, schema, (TARGET, OTHER))
        execute(admin, schema, """
            update {ns}.invitations
               set issued_at=floor(extract(epoch from clock_timestamp()))::bigint-1,
                   expires_at=floor(extract(epoch from clock_timestamp()))::bigint+300
        """)
        definition = Path(__file__).with_name("fixture_sealed_redemption.sql").read_text(encoding="utf-8")
        execute(admin, schema, definition, owner=sql.Identifier(owner),
                broker=sql.Identifier(roles["broker"]), broker_label=sql.Literal(roles["broker"]),
                actor=sql.Identifier(roles["actor"]), other=sql.Identifier(roles["other"]))
        for role, principal in (("actor", TARGET), ("other", OTHER)):
            execute(admin, schema, "insert into {ns}.actors(login,org,principal) values (%s,%s,%s)",
                    (roles[role], ORG, principal))


def mint(connection, schema, target=TARGET):
    proof = token_urlsafe(32)
    execute(connection, schema, "select {ns}.seal_proof(%s,%s,%s,%s)", (digest(proof), ORG, target, 1))
    return proof


def redeem(connection, schema, proof, *, org=ORG, target=TARGET, audience=AUDIENCE, generation=1):
    return execute(connection, schema, "select {ns}.redeem_proof(%s,%s,%s,%s,%s) as state",
                   (proof, org, target, audience, generation)).fetchone()["state"]


def require_denial(operation, error=errors.InsufficientPrivilege):
    try:
        operation()
    except error:
        return
    raise AssertionError("Unexpected sealed fixture operation")


def state(admin, schema, proof):
    proof_state = execute(admin, schema,
                          "select actor,org,target,audience,terms,issued_at,expires_at,consumed "
                          "from {ns}.sealed_proofs where digest=%s", (digest(proof),)).fetchone()
    return snapshot(admin, schema, TARGET), proof_state


def policy_decision(admin, schema):
    row, member, _ = snapshot(admin, schema, TARGET)
    invite = Invitation(
        **{name: row[name] for name in ("org", "target", "issuer", "role", "generation", "issued_at", "expires_at", "state")},
        grants=Grants(**{area: row[area] for area in AREAS}),
    )
    owner = execute(admin, schema, "select * from {ns}.owners where org=%s and principal=%s",
                    (ORG, OWNER)).fetchone()
    principal = execute(admin, schema, "select active from {ns}.principals where org=%s and principal=%s",
                        (ORG, TARGET)).fetchone()
    now = admin.execute("select floor(extract(epoch from clock_timestamp()))::bigint as tick").fetchone()["tick"]
    return accept_invitation(
        invite, Issuer(org=ORG, principal=OWNER, role=owner["role"], active=owner["active"], live=owner["live"],
                       grants=Grants(**{area: owner[area] for area in AREAS})),
        TargetState(org=ORG, principal=TARGET, active=principal["active"], has_membership=member is not None),
        org=ORG, principal=TARGET, generation=1, now=now,
    )


def assert_privileges(connect, admin, schema, owner):
    metadata = admin.execute("""
        select p.proname, p.prosecdef, p.proconfig, r.rolcanlogin, r.rolsuper, r.rolbypassrls
          from pg_proc p join pg_namespace n on n.oid=p.pronamespace join pg_roles r on r.oid=p.proowner
         where n.nspname=%s and r.rolname=%s order by p.proname
    """, (schema, owner)).fetchall()
    assert [row["proname"] for row in metadata] == ["redeem_proof", "seal_proof"]
    assert all(row["prosecdef"] and row["proconfig"] == ["search_path=pg_catalog, pg_temp"]
               and not (row["rolcanlogin"] or row["rolsuper"] or row["rolbypassrls"]) for row in metadata)
    for role, statement in (
        ("actor", "select digest from {ns}.sealed_proofs"),
        ("actor", "insert into {ns}.memberships(org,principal,role) values "
                  "('fixture-stage70','fixture-sealed-actor','viewer')"),
        ("actor", "update {ns}.sealed_proofs set consumed=true"),
        ("proof_writer", "update {ns}.invitations set state='consumed'"),
        ("broker", "insert into {ns}.sealed_proofs default values"),
        ("broker", "update {ns}.invitations set state='consumed'"),
        ("outsider", "select {ns}.redeem_proof(null,null,null,null,null)"),
    ):
        with connect(role) as connection:
            require_denial(lambda: execute(connection, schema, statement))
    for role in ("actor", "broker", "proof_writer"):
        with connect(role) as connection:
            require_denial(lambda: connection.execute(sql.SQL("set role {}").format(sql.Identifier(owner))))
    with connect("actor") as actor, connect("broker") as broker, connect("proof_writer") as writer:
        require_denial(lambda: mint(actor, schema))
        require_denial(lambda: redeem(broker, schema, token_urlsafe(32)))
        require_denial(lambda: redeem(writer, schema, token_urlsafe(32)))


def check_denials_and_rollback(connect, admin, schema):
    with connect("broker") as broker, connect("actor") as actor, connect("other") as other:
        proof = mint(broker, schema)
        before = state(admin, schema, proof)
        for connection, value, override in (
            (other, proof, {}), (actor, proof, {"org": "fixture-foreign"}),
            (actor, proof, {"target": OTHER}), (actor, proof, {"audience": "fixture-other"}),
            (actor, proof, {"generation": 2}), (actor, token_urlsafe(32), {}),
        ):
            require_denial(lambda: redeem(connection, schema, value, **override))
            assert state(admin, schema, proof) == before
        execute(admin, schema, "update {ns}.sealed_proofs set issued_at=clock_timestamp()-interval '10 seconds', "
                "expires_at=clock_timestamp()-interval '1 second' where digest=%s", (digest(proof),))
        before = state(admin, schema, proof)
        require_denial(lambda: redeem(actor, schema, proof))
        assert state(admin, schema, proof) == before
        proof = mint(broker, schema)
        execute(admin, schema, "update {ns}.invitations set state='revoked' where org=%s and target=%s", (ORG, TARGET))
        before = state(admin, schema, proof)
        require_denial(lambda: redeem(actor, schema, proof))
        assert state(admin, schema, proof) == before
        execute(admin, schema, "update {ns}.invitations set state='pending' where org=%s and target=%s", (ORG, TARGET))

        proof = mint(broker, schema)
        execute(admin, schema, "update {ns}.invitations set docs=0 where org=%s and target=%s", (ORG, TARGET))
        before = state(admin, schema, proof)
        require_denial(lambda: redeem(actor, schema, proof))
        assert state(admin, schema, proof) == before
        execute(admin, schema, "update {ns}.invitations set docs=3 where org=%s and target=%s", (ORG, TARGET))
        proof = mint(broker, schema)
        before = state(admin, schema, proof)
        require_denial(lambda: policy_decision(admin, schema), Denied)
        require_denial(lambda: redeem(actor, schema, proof))
        assert state(admin, schema, proof) == before
        execute(admin, schema, "update {ns}.invitations set docs=1 where org=%s and target=%s", (ORG, TARGET))
        proof = mint(broker, schema)
        execute(admin, schema, "update {ns}.owners set active=false where org=%s and principal=%s", (ORG, OWNER))
        before = state(admin, schema, proof)
        require_denial(lambda: policy_decision(admin, schema), Denied)
        require_denial(lambda: redeem(actor, schema, proof))
        assert state(admin, schema, proof) == before
        execute(admin, schema, "update {ns}.owners set active=true where org=%s and principal=%s", (ORG, OWNER))
        execute(admin, schema, "update {ns}.principals set generation=6 where org=%s and principal=%s", (ORG, TARGET))
        require_denial(lambda: redeem(actor, schema, proof))
        assert state(admin, schema, proof) == before
        execute(admin, schema, "update {ns}.principals set generation=5 where org=%s and principal=%s", (ORG, TARGET))

        # Matching malformed revisions must not be treated as fresh authority.
        for revision in (0, -1):
            execute(admin, schema, "update {ns}.owners set generation=%s where org=%s and principal=%s",
                    (revision, ORG, OWNER))
            execute(admin, schema, "update {ns}.invitations set owner_generation=%s where org=%s and target=%s",
                    (revision, ORG, TARGET))
            try:
                invalid = mint(broker, schema)
                before = state(admin, schema, invalid)
                require_denial(lambda: redeem(actor, schema, invalid))
                assert state(admin, schema, invalid) == before
            finally:
                execute(admin, schema, "update {ns}.owners set generation=3 where org=%s and principal=%s",
                        (ORG, OWNER))
                execute(admin, schema, "update {ns}.invitations set owner_generation=3 where org=%s and target=%s",
                        (ORG, TARGET))

            execute(admin, schema, "update {ns}.principals set generation=%s where org=%s and principal=%s",
                    (revision, ORG, TARGET))
            execute(admin, schema, "update {ns}.invitations set principal_generation=%s where org=%s and target=%s",
                    (revision, ORG, TARGET))
            try:
                invalid = mint(broker, schema)
                before = state(admin, schema, invalid)
                require_denial(lambda: redeem(actor, schema, invalid))
                assert state(admin, schema, invalid) == before
            finally:
                execute(admin, schema, "update {ns}.principals set generation=5 where org=%s and principal=%s",
                        (ORG, TARGET))
                execute(admin, schema, "update {ns}.invitations set principal_generation=5 where org=%s and target=%s",
                        (ORG, TARGET))

        proof = mint(broker, schema)
        before = state(admin, schema, proof)
        execute(admin, schema, "alter table {ns}.permissions add constraint fixture_injected_failure check (area <> 'actions')")
        try:
            require_denial(lambda: redeem(actor, schema, proof), errors.CheckViolation)
        finally:
            execute(admin, schema, "alter table {ns}.permissions drop constraint fixture_injected_failure")
        assert state(admin, schema, proof) == before
        try:
            with actor.transaction():
                assert redeem(actor, schema, proof) == "consumed"
                raise InjectedFailure("Synthetic outer rollback")
        except InjectedFailure:
            pass
        assert state(admin, schema, proof) == before


def race(connect, admin, schema):
    expected = policy_decision(admin, schema)
    with connect("broker") as broker:
        proof = mint(broker, schema)
    queue = Queue()

    def contender():
        with connect("actor") as actor:
            queue.put(actor.info.backend_pid)
            try:
                return redeem(actor, schema, proof)
            except errors.InsufficientPrivilege:
                return "denied"

    with ThreadPoolExecutor(max_workers=1) as executor:
        with connect("actor") as actor, actor.transaction():
            actor.execute("set local search_path to pg_temp")
            assert redeem(actor, schema, proof) == expected.state
            second = executor.submit(contender)
            pid = queue.get(timeout=5)
            deadline = time.monotonic() + 3
            while not admin.execute("select %s=any(pg_blocking_pids(%s)) as blocked",
                                    (actor.info.backend_pid, pid)).fetchone()["blocked"]:
                if time.monotonic() >= deadline:
                    raise AssertionError("Second sealed call did not wait on the proof row")
                time.sleep(0.02)
        assert second.result(timeout=8) == "denied"
    before_replay = state(admin, schema, proof)
    (invitation, membership, grants), proof_state = before_replay
    assert invitation["state"] == expected.state and membership == {"role": expected.role}
    assert {row["area"]: row["level"] for row in grants} == dict(zip(AREAS, MATRIX.values(), strict=True))
    assert proof_state["consumed"] is True
    with connect("actor") as actor:
        require_denial(lambda: redeem(actor, schema, proof))
    assert state(admin, schema, proof) == before_replay


def check_sealed_redemption(connect, admin, schema, roles, owner):
    setup(admin, schema, roles, owner)
    assert_privileges(connect, admin, schema, owner)
    check_denials_and_rollback(connect, admin, schema)
    race(connect, admin, schema)
    print("Stage 72 CI: sealed fixture execution, database clock, proof rollback and contention", flush=True)
