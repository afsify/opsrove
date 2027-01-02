"""Test-only app boundary after a real sealed redemption in a different DB.

The observation is for CI assertions. There is deliberately no application
admission adapter, trusted fixture-to-app principal mapping or new route.
"""

import os
from dataclasses import dataclass
from unittest.mock import patch

from fastapi.testclient import TestClient


@dataclass(frozen=True)
class FixtureObservation:
    database: str
    org: str
    principal: str
    state: str
    generation: int


def observe_sealed_fixture(admin, database, schema):
    # Caller has already attested this disposable database and completed
    # Stage 72. Verify the committed outcome without reading any proof.
    from ci_fixture_invitation_pg18 import ORG, execute
    from ci_fixture_sealed_redemption import TARGET

    assert admin.info.dbname == database and database.startswith("opsrove_invite_fixture_")
    assert schema.startswith("sealed_fixture_")
    row = execute(admin, schema, """
        select i.org, i.target as principal, i.state, i.generation
          from {ns}.invitations i join {ns}.memberships m
            on (m.org,m.principal)=(i.org,i.target)
         where i.org=%s and i.target=%s and m.role=i.role and i.state='consumed'
           and exists (select 1 from {ns}.sealed_proofs p
                        where (p.org,p.target)=(i.org,i.target) and p.consumed)
    """, (ORG, TARGET)).fetchone()
    assert row == {"org": ORG, "principal": TARGET, "state": "consumed", "generation": 1}
    return FixtureObservation(database=database, **row)


def begin_admission_probe(main, env, cookie_name, password):
    assert os.getenv("GITHUB_ACTIONS") == "true"
    origin = env["OPS_APP_ORIGIN"]

    def read_scope(client):
        session = client.get("/api/session")
        assert session.status_code == 200
        profile = session.json()
        assert profile["name"] == "Mira" and profile["orgs"] == ["Cedar"] and profile["operator"] is False
        headers = {"Origin": origin, "X-CSRF-Token": profile["csrf"]}
        response = client.post("/api/Cedar/state", headers=headers, json={})
        assert response.status_code == 200
        access = response.json()
        assert access["role"] == "owner" and access["live"] is True
        return (profile["name"], profile["orgs"], profile["expires"], access), headers

    # The preceding session-lifecycle gate revokes earlier fixture sessions.
    # Mint one ordinary synthetic session and reuse it on both sides of redemption.
    with TestClient(main.app, base_url=origin) as client:
        login = client.post("/api/login", headers={"Origin": origin},
                            json={"username": "Mira", "password": password})
        assert login.status_code == 200
        cookie = client.cookies[cookie_name]
        before, _ = read_scope(client)

    def after_sealed_redemption(observation):
        assert type(observation) is FixtureObservation and observation.state == "consumed"
        assert observation.database != env["OPS_DB_NAME"]
        assert observation.org not in before[1] and observation.principal != before[0]
        with patch.dict(os.environ, env):
            with main.connect() as connection:
                privileges = connection.execute("""
                    select current_database() as db, session_user as login,
                           has_any_column_privilege('opsrove_app.staff','INSERT') as staff_insert,
                           has_any_column_privilege('opsrove_app.permissions','INSERT') as grants_insert
                """).fetchone()
                assert privileges == dict(db=env["OPS_DB_NAME"], login=env["OPS_DB_USER"],
                                          staff_insert=False, grants_insert=False)
                assert connection.pgconn.ssl_in_use and connection.pgconn.used_password
            with TestClient(main.app, base_url=origin, cookies={cookie_name: cookie}) as client:
                after, headers = read_scope(client)
                assert after == before
                # These are deliberately untrusted attempts. A bare fixture
                # outcome, provided IDs and headers cannot stand in for app authority.
                pretend = headers | {
                    "X-Fixture-Admission-State": observation.state,
                    "X-Fixture-Principal": observation.principal,
                    "X-Fixture-Organization": observation.org,
                }
                assert client.post("/api/Delta/state", headers=pretend, json={"target": "Nila"}).status_code == 403
                assert client.post("/api/Cedar/state", headers=pretend, json={"receipt": observation.state}).status_code == 422
                assert client.post("/api/Cedar/invitation-redeem", headers=pretend, json={}).status_code == 404
                assert client.post("/api/Cedar/state", headers={"Origin": origin}, json={}).status_code == 403
                assert read_scope(client)[0] == before
            with TestClient(main.app, base_url=origin) as anonymous:
                assert anonymous.post("/api/Cedar/state", headers=pretend, json={}).status_code == 401
        print("Stage 73 CI: sealed fixture outcome left real app session and membership unchanged", flush=True)

    return after_sealed_redemption
