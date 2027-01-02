"""CI-only broker proof gate in a separate schema on the attested fixture cluster."""

import hashlib
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

from psycopg import errors, sql

from ci_fixture_invitation_pg18 import ORG, InjectedFailure, execute, fixture_ddl, redeem, seed, snapshot
from fixture_invitation_policy import Denied


TARGET = "fixture-broker-reviewer"
OTHER = "fixture-other-reviewer"
AUDIENCE = "fixture-invitation-redemption"
TTL = 15
TERMS = (
    "org", "target", "issuer", "role", "module", "docs", "qa", "actions",
    "generation", "owner_generation", "principal_generation", "issued_at", "expires_at",
)


def digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
        raise Denied("Fixture proof unavailable")
    return hashlib.sha256(value.encode("ascii")).digest()


def fingerprint(row):
    return hashlib.sha256(json.dumps([row[key] for key in TERMS], separators=(",", ":")).encode()).digest()


class FixtureBroker:
    def __init__(self, schema, database, roles):
        self.schema = schema
        self.database = database
        self.roles = roles

    def attested_role(self, connection):
        row = connection.execute(
            "select current_database() as db, current_user as actor, session_user as login"
        ).fetchone()
        if (row["db"] != self.database or row["actor"] != row["login"]
                or not connection.pgconn.ssl_in_use or not connection.pgconn.used_password):
            raise Denied("Fixture connection identity unavailable")
        return row["actor"]

    def principal(self, actor):
        role = self.attested_role(actor)
        principal = {self.roles["actor"]: TARGET, self.roles["other"]: OTHER}.get(role)
        if principal is None:
            raise Denied("Fixture recipient identity unavailable")
        return principal

    def issue(self, broker, actor, *, generation, now):
        if self.attested_role(broker) != self.roles["broker"]:
            raise Denied("Fixture broker identity required")
        target = self.principal(actor)
        with broker.transaction():
            row = execute(broker, self.schema,
                          "select * from {ns}.invitations where org=%s and target=%s", (ORG, target)).fetchone()
            if (not row or row["state"] != "pending" or type(generation) is not int
                    or row["generation"] != generation or type(now) is not int
                    or not row["issued_at"] <= now < row["expires_at"]):
                raise Denied("Fixture invitation unavailable")
            proof = secrets.token_urlsafe(32)
            execute(broker, self.schema, """
                insert into {ns}.proofs(digest,org,actor,target,audience,generation,terms,issued_at,expires_at)
                values (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (digest(proof), ORG, target, target, AUDIENCE, generation, fingerprint(row),
                  now, min(now + TTL, row["expires_at"])))
        return proof

    def redeem(self, writer, actor, proof, *, org, target, audience, generation, now, fail=False):
        if self.attested_role(writer) != self.roles["proof_writer"]:
            raise Denied("Fixture redemption writer identity required")
        principal = self.principal(actor)
        key = digest(proof)
        with writer.transaction():
            record = execute(writer, self.schema, "select * from {ns}.proofs where digest=%s for update",
                             (key,)).fetchone()
            if (not record or record["consumed"] or type(generation) is not int or type(now) is not int
                    or (org, principal, target, audience, generation) !=
                    (record["org"], record["actor"], record["target"], record["audience"], record["generation"])
                    or org != ORG or audience != AUDIENCE or not record["issued_at"] <= now < record["expires_at"]):
                raise Denied("Fixture proof unavailable")
            row = execute(writer, self.schema,
                          "select * from {ns}.invitations where org=%s and target=%s for update",
                          (org, target)).fetchone()
            if not row or fingerprint(row) != record["terms"]:
                raise Denied("Fixture invitation terms changed")
            # The existing adapter uses a savepoint on this connection and
            # rechecks Stage 68 authority. Only the outer transaction commits.
            result = redeem(writer, self.schema, target, generation, now=now)
            updated = execute(writer, self.schema,
                              "update {ns}.proofs set consumed=true where digest=%s and not consumed", (key,))
            if updated.rowcount != 1:
                raise Denied("Fixture proof unavailable")
            if fail:
                raise InjectedFailure("Synthetic proof commit failure")
        return result


def setup(admin, schema, roles):
    with admin.transaction():
        fixture_ddl(admin, schema, roles["proof_writer"])
        seed(admin, schema, (TARGET,))
        execute(admin, schema, """
            create table {ns}.proofs (
                digest bytea primary key check (octet_length(digest)=32),
                org text not null, actor text not null, target text not null, audience text not null,
                generation bigint not null, terms bytea not null check (octet_length(terms)=32),
                issued_at bigint not null, expires_at bigint not null check (expires_at > issued_at),
                consumed boolean not null default false,
                foreign key (org,target) references {ns}.invitations(org,target)
            );
            grant usage on schema {ns} to {broker};
            grant select on {ns}.invitations to {broker};
            grant insert (digest,org,actor,target,audience,generation,terms,issued_at,expires_at)
              on {ns}.proofs to {broker};
            grant select on {ns}.proofs to {writer};
            grant update (consumed) on {ns}.proofs to {writer};
        """, broker=sql.Identifier(roles["broker"]), writer=sql.Identifier(roles["proof_writer"]))


def check_broker_boundary(connect, admin, schema, database, roles):
    setup(admin, schema, roles)
    broker = FixtureBroker(schema, database, roles)
    for role, operation in (
        ("broker", "insert into {ns}.memberships(org,principal,role) values "
                   "('fixture-stage70','fixture-broker-reviewer','viewer')"),
        ("proof_writer", "insert into {ns}.proofs default values"),
        ("proof_writer", "update {ns}.proofs set audience='fixture-other'"),
        ("actor", "select * from {ns}.proofs"),
    ):
        with connect(role) as session:
            try:
                execute(session, schema, operation)
            except errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("Unexpected broker fixture privilege")

    def state(proof):
        consumed = execute(admin, schema, "select consumed from {ns}.proofs where digest=%s",
                           (digest(proof),)).fetchone()
        return snapshot(admin, schema, TARGET), consumed

    defaults = dict(org=ORG, target=TARGET, audience=AUDIENCE, generation=1, now=151)
    with connect("broker") as issuer, connect("actor") as actor, connect("other") as other, connect("proof_writer") as writer:
        try:
            broker.issue(writer, actor, generation=1, now=150)
        except Denied:
            pass
        else:
            raise AssertionError("Fixture writer was accepted as a broker")
        proof = broker.issue(issuer, actor, generation=1, now=150)

        def deny(session=actor, value=proof, **overrides):
            before = state(proof)
            try:
                broker.redeem(writer, session, value, **(defaults | overrides))
            except Denied:
                pass
            else:
                raise AssertionError("Invalid fixture proof accepted")
            assert state(proof) == before

        deny(session=other)
        deny(org="fixture-foreign")
        deny(target=OTHER)
        deny(audience="fixture-other-audience")
        deny(generation=2)
        deny(now=165)
        deny(value=secrets.token_urlsafe(32))
        execute(admin, schema, "update {ns}.invitations set docs=0 where org=%s and target=%s", (ORG, TARGET))
        deny()
        execute(admin, schema, "update {ns}.invitations set docs=1,generation=2 where org=%s and target=%s",
                (ORG, TARGET))
        deny()
        execute(admin, schema, "update {ns}.invitations set docs=0 where org=%s and target=%s", (ORG, TARGET))
        fresh = broker.issue(issuer, actor, generation=2, now=150)
        defaults["generation"] = 2
        before = state(fresh)
        try:
            broker.redeem(writer, actor, fresh, fail=True, **defaults)
        except InjectedFailure:
            pass
        else:
            raise AssertionError("Injected broker commit should fail")
        assert state(fresh) == before

    queued = Queue()

    def contend():
        with connect("proof_writer") as writer, connect("actor") as actor:
            queued.put(writer.info.backend_pid)
            try:
                return broker.redeem(writer, actor, fresh, **defaults)
            except Denied:
                return "denied"

    with ThreadPoolExecutor(max_workers=1) as executor:
        with connect("proof_writer") as writer, connect("actor") as actor, writer.transaction():
            execute(writer, schema, "select 1 from {ns}.proofs where digest=%s for update", (digest(fresh),))
            attempt = executor.submit(contend)
            second_pid = queued.get(timeout=5)
            deadline = time.monotonic() + 3
            while not admin.execute("select %s=any(pg_blocking_pids(%s)) as blocked",
                                    (writer.info.backend_pid, second_pid)).fetchone()["blocked"]:
                if time.monotonic() >= deadline:
                    raise AssertionError("Fixture proof row was not contended")
                time.sleep(0.02)
            assert broker.redeem(writer, actor, fresh, **defaults) == "consumed"
        assert attempt.result(timeout=8) == "denied"
    (invitation, membership, grants), consumed = state(fresh)
    assert invitation["state"] == "consumed" and membership == {"role": "member"}
    assert {row["area"]: row["level"] for row in grants} == {"module": 2, "docs": 0, "qa": 0, "actions": 2}
    assert consumed == {"consumed": True}
    assert state(proof)[1] == {"consumed": False}
    before = state(fresh)
    with connect("proof_writer") as writer, connect("actor") as actor:
        try:
            broker.redeem(writer, actor, fresh, **defaults)
        except Denied:
            pass
        else:
            raise AssertionError("Consumed fixture proof replayed")
    assert state(fresh) == before
    print("Stage 71 CI: attested broker, scoped proof, rollback and contention passed", flush=True)
