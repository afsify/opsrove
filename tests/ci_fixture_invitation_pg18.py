"""Real transactions over isolated fixture tables in the attested hosted CI cluster."""

import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

import psycopg
from psycopg import errors, sql
from psycopg.rows import dict_row

from fixture_invitation_policy import (
    Denied, Grants, Invitation, Issuer, TargetState, accept_invitation, issue_invitation,
)


ORG = "fixture-stage70"
OWNER = "fixture-owner"
AREAS = ("module", "docs", "qa", "actions")
MATRIX = Grants(module=2, docs=1, qa=0, actions=2)
NOW = 150


class InjectedFailure(RuntimeError):
    pass


def execute(connection, schema, statement, params=None, **identifiers):
    return connection.execute(sql.SQL(statement).format(ns=sql.Identifier(schema), **identifiers), params)


def fixture_ddl(admin, schema, writer):
    # FOR SHARE requires an UPDATE grant. The only granted columns on the
    # authority rows are inert guards constrained to false.
    execute(admin, schema, """
        create schema {ns};
        create table {ns}.owners (
            org text, principal text, role text not null, active boolean not null,
            live boolean not null, generation bigint not null,
            module integer not null, docs integer not null, qa integer not null, actions integer not null,
            lock_guard boolean not null default false check (not lock_guard),
            primary key (org, principal)
        );
        create table {ns}.principals (
            org text, principal text, active boolean not null, generation bigint not null,
            lock_guard boolean not null default false check (not lock_guard),
            primary key (org, principal)
        );
        create table {ns}.invitations (
            org text, target text, issuer text not null, role text not null,
            module integer not null, docs integer not null, qa integer not null, actions integer not null,
            generation bigint not null, owner_generation bigint not null, principal_generation bigint not null,
            issued_at bigint not null, expires_at bigint not null,
            state text not null check (state in ('pending', 'consumed', 'revoked')),
            primary key (org, target),
            foreign key (org, target) references {ns}.principals (org, principal),
            foreign key (org, issuer) references {ns}.owners (org, principal)
        );
        create table {ns}.memberships (
            org text, principal text, role text not null check (role in ('member', 'viewer')),
            primary key (org, principal),
            foreign key (org, principal) references {ns}.principals (org, principal)
        );
        create table {ns}.permissions (
            org text, principal text, area text check (area in ('module', 'docs', 'qa', 'actions')),
            level integer not null check (level between 0 and 2),
            primary key (org, principal, area),
            foreign key (org, principal) references {ns}.memberships (org, principal)
        );
        revoke all on schema {ns} from public;
        grant usage on schema {ns} to {writer};
        grant select on {ns}.owners, {ns}.principals, {ns}.invitations, {ns}.memberships to {writer};
        grant update (lock_guard) on {ns}.owners, {ns}.principals to {writer};
        grant update (state) on {ns}.invitations to {writer};
        grant insert (org, principal, role) on {ns}.memberships to {writer};
        grant insert (org, principal, area, level) on {ns}.permissions to {writer};
    """, writer=sql.Identifier(writer))


def redeem(connection, schema, target, generation, *, fail_after=None, now=NOW):
    def checkpoint(step):
        if fail_after == step:
            raise InjectedFailure("Synthetic transaction failure")

    params = (ORG, target)
    with connection.transaction():
        row = execute(connection, schema,
                      "select * from {ns}.invitations where org=%s and target=%s for update", params).fetchone()
        if row is None:
            raise Denied("Fixture invitation is unavailable")
        owner = execute(connection, schema, "select * from {ns}.owners where org=%s and principal=%s for share",
                        (ORG, row["issuer"])).fetchone()
        principal = execute(connection, schema, "select * from {ns}.principals where org=%s and principal=%s for share",
                            params).fetchone()
        if (not owner or not principal or owner["generation"] != row["owner_generation"]
                or principal["generation"] != row["principal_generation"]):
            raise Denied("Fixture authority or principal generation changed")
        member = execute(connection, schema, "select 1 from {ns}.memberships where org=%s and principal=%s",
                         params).fetchone()
        invitation = Invitation(
            **{name: row[name] for name in ("org", "target", "issuer", "role", "generation",
                                            "issued_at", "expires_at", "state")},
            grants=Grants(**{area: row[area] for area in AREAS}),
        )
        issuer = Issuer(org=owner["org"], principal=owner["principal"], role=owner["role"],
                        active=owner["active"], live=owner["live"], grants=Grants(**{area: owner[area] for area in AREAS}))
        accepted = accept_invitation(
            invitation, issuer, TargetState(org=principal["org"], principal=principal["principal"],
                                            active=principal["active"], has_membership=member is not None),
            org=ORG, principal=target, generation=generation, now=now,
        )
        execute(connection, schema, "insert into {ns}.memberships(org,principal,role) values (%s,%s,%s)",
                params + (accepted.role,))
        checkpoint("membership")
        for area, level in zip(AREAS, accepted.grants.values(), strict=True):
            execute(connection, schema,
                    "insert into {ns}.permissions(org,principal,area,level) values (%s,%s,%s,%s)",
                    params + (area, level))
            checkpoint(area)
        updated = execute(connection, schema,
                          "update {ns}.invitations set state=%s where org=%s and target=%s "
                          "and generation=%s and state='pending'",
                          (accepted.state, ORG, target, generation))
        if updated.rowcount != 1:
            raise Denied("Fixture invitation state changed")
        checkpoint("consume")
    return accepted.state


def seed(admin, schema, targets):
    issuer = Issuer(org=ORG, principal=OWNER, role="owner", active=True, live=True,
                    grants=Grants(module=3, docs=3, qa=3, actions=3))
    execute(admin, schema, """
        insert into {ns}.owners(org,principal,role,active,live,generation,module,docs,qa,actions)
        values (%s,%s,'owner',true,true,3,3,3,3,3)
    """, (ORG, OWNER))
    for target in targets:
        record = issue_invitation(
            issuer, TargetState(org=ORG, principal=target, active=True, has_membership=False),
            role="member", grants=MATRIX, now=100, expires_at=200, current=None,
        )
        execute(admin, schema, "insert into {ns}.principals(org,principal,active,generation) values (%s,%s,true,5)",
                (ORG, target))
        execute(admin, schema, """
            insert into {ns}.invitations(org,target,issuer,role,module,docs,qa,actions,generation,
                                         owner_generation,principal_generation,issued_at,expires_at,state)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,3,5,%s,%s,%s)
        """, (record.org, record.target, record.issuer, record.role, *record.grants.values(),
              record.generation, record.issued_at, record.expires_at, record.state))


def snapshot(admin, schema, target):
    params = (ORG, target)
    invitation = execute(admin, schema, "select * from {ns}.invitations where org=%s and target=%s", params).fetchone()
    member = execute(admin, schema, "select role from {ns}.memberships where org=%s and principal=%s", params).fetchone()
    grants = execute(admin, schema,
                     "select area,level from {ns}.permissions where org=%s and principal=%s order by area",
                     params).fetchall()
    return invitation, member, grants


def require_denied(connect, admin, schema, target):
    before = snapshot(admin, schema, target)
    with connect("writer") as connection:
        try:
            redeem(connection, schema, target, 1)
        except Denied:
            pass
        else:
            raise AssertionError("Unexpected invitation acceptance")
    assert snapshot(admin, schema, target) == before


def race(connect, admin, schema):
    target = "fixture-race"
    waiting = Queue()

    def contend():
        with connect("writer") as second:
            waiting.put(second.info.backend_pid)
            try:
                return redeem(second, schema, target, 1)
            except Denied:
                return "denied"

    with ThreadPoolExecutor(max_workers=1) as executor:
        with connect("writer") as first, first.transaction():
            execute(first, schema, "select 1 from {ns}.invitations where org=%s and target=%s for update",
                    (ORG, target))
            attempt = executor.submit(contend)
            second_pid = waiting.get(timeout=5)
            deadline = time.monotonic() + 3
            while not admin.execute("select %s = any(pg_blocking_pids(%s)) as blocked",
                                    (first.info.backend_pid, second_pid)).fetchone()["blocked"]:
                if time.monotonic() >= deadline:
                    raise AssertionError("Second fixture connection did not wait on the invitation row")
                time.sleep(0.02)
            assert redeem(first, schema, target, 1) == "consumed"
        assert attempt.result(timeout=8) == "denied"
    invitation, member, grants = snapshot(admin, schema, target)
    assert invitation["state"] == "consumed" and member == {"role": "member"}
    assert {row["area"]: row["level"] for row in grants} == dict(zip(AREAS, MATRIX.values(), strict=True))
    require_denied(connect, admin, schema, target)


def exercise(connect, admin, schema):
    targets = ("fixture-race", "fixture-rollback", "fixture-duplicate", "fixture-revoked",
               "fixture-replaced", "fixture-stale-principal", "fixture-stale-owner")
    with admin.transaction():
        seed(admin, schema, targets)
    for actor, statement in (
        ("outsider", "select * from {ns}.invitations"),
        ("outsider", "insert into {ns}.memberships(org,principal,role) values ('fixture-stage70','fixture-race','viewer')"),
        ("writer", "update {ns}.owners set generation=99"),
        ("writer", "update {ns}.invitations set target='fixture-other'"),
    ):
        with connect(actor) as connection:
            try:
                execute(connection, schema, statement)
            except errors.InsufficientPrivilege:
                pass
            else:
                raise AssertionError("Unexpected fixture privileges")
    race(connect, admin, schema)
    target = "fixture-rollback"
    before = snapshot(admin, schema, target)
    with connect("writer") as writer:
        for checkpoint in ("membership", "docs", "consume"):
            try:
                redeem(writer, schema, target, 1, fail_after=checkpoint)
            except InjectedFailure:
                pass
            else:
                raise AssertionError("Injected transaction should fail")
            assert snapshot(admin, schema, target) == before
        assert redeem(writer, schema, target, 1) == "consumed"
    for target, change in (
        ("fixture-duplicate", "insert into {ns}.memberships(org,principal,role) values (%s,%s,'viewer')"),
        ("fixture-revoked", "update {ns}.invitations set state='revoked' where org=%s and target=%s"),
        ("fixture-replaced", "update {ns}.invitations set generation=2 where org=%s and target=%s"),
        ("fixture-stale-principal", "update {ns}.principals set generation=6,active=false where org=%s and principal=%s"),
    ):
        execute(admin, schema, change, (ORG, target))
        require_denied(connect, admin, schema, target)
    execute(admin, schema, "update {ns}.owners set generation=4,live=false where org=%s and principal=%s", (ORG, OWNER))
    require_denied(connect, admin, schema, "fixture-stale-owner")


def check_fixture_pg_invitation(bootstrap, attest, port, ca):
    if not __debug__ or os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Expected hosted synthetic CI with assertions enabled")
    observation = None
    suffix = secrets.token_hex(8)
    database = "opsrove_invite_fixture_" + suffix
    schema = "invite_fixture_" + suffix
    roles = {actor: f"invite_{actor}_{suffix}" for actor in ("writer", "outsider")}
    broker_gate = os.getenv("OPS_CI_STAGE71_FIXTURE_BROKER") == "1"
    sealed_gate = os.getenv("OPS_CI_STAGE72_SEALED_REDEMPTION") == "1"
    if sealed_gate and not broker_gate:
        raise RuntimeError("Sealed fixture requires the prior broker gate")
    sealed_owner = "invite_sealed_owner_" + suffix
    if broker_gate:
        for actor in ("broker", "proof_writer", "actor", "other"):
            roles[actor] = f"invite_{actor}_{suffix}"
    passwords = {actor: secrets.token_urlsafe(48) for actor in roles}
    with bootstrap("postgres") as admin:
        attest(admin, "postgres", "opsrove")
        admin.execute(sql.SQL("create database {} owner opsrove template template0").format(sql.Identifier(database)))
        admin.execute(sql.SQL("revoke all on database {} from public").format(sql.Identifier(database)))
        if sealed_gate:
            admin.execute(sql.SQL(
                "create role {} nologin noinherit nosuperuser nocreaterole nocreatedb noreplication nobypassrls"
            ).format(sql.Identifier(sealed_owner)))
        for actor, role in roles.items():
            verifier = admin.pgconn.encrypt_password(passwords[actor].encode(), role.encode(), b"scram-sha-256")
            admin.execute(sql.SQL(
                "create role {} login noinherit nosuperuser nocreaterole nocreatedb noreplication nobypassrls password {}"
            ).format(sql.Identifier(role), sql.Literal(verifier.decode())))
            admin.execute(sql.SQL("grant connect on database {} to {}").format(sql.Identifier(database), sql.Identifier(role)))

    def connect(actor):
        connection = psycopg.connect(
            host="127.0.0.1", hostaddr="127.0.0.1", port=port, dbname=database, user=roles[actor],
            password=passwords[actor], sslmode="verify-full", sslrootcert=str(ca), require_auth="scram-sha-256",
            gssencmode="disable", sslcertmode="disable", connect_timeout=4, row_factory=dict_row,
            autocommit=True, options="-c search_path=pg_catalog -c lock_timeout=5000 -c statement_timeout=9000",
        )
        try:
            identity = connection.execute("""
                select current_database() as db, current_user as actor, session_user as login,
                       current_setting('transaction_isolation') as isolation
            """).fetchone()
            assert identity == dict(db=database, actor=roles[actor], login=roles[actor], isolation="read committed")
            assert connection.pgconn.ssl_in_use and connection.pgconn.used_password
            return connection
        except BaseException:
            connection.close()
            raise

    with bootstrap(database) as admin:
        attest(admin, database, "opsrove")
        with admin.transaction():
            admin.execute("revoke all on schema public from public")
            fixture_ddl(admin, schema, roles["writer"])
        exercise(connect, admin, schema)
        if broker_gate:
            from ci_fixture_invitation_broker import check_broker_boundary
            check_broker_boundary(connect, admin, "broker_fixture_" + suffix, database, roles)
        if sealed_gate:
            from ci_fixture_sealed_redemption import check_sealed_redemption
            sealed_schema = "sealed_fixture_" + suffix
            check_sealed_redemption(connect, admin, sealed_schema, roles, sealed_owner)
            if os.getenv("OPS_CI_STAGE73_ADMISSION_BOUNDARY") == "1":
                from ci_application_admission_boundary import observe_sealed_fixture
                observation = observe_sealed_fixture(admin, database, sealed_schema)
    print("Stage 70 CI: fixture PostgreSQL grants, two-connection contention, rollback and stale denial passed",
          flush=True)
    return observation
