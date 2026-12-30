"""One-time setup and safe retry for an empty fictional reviewer database."""

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
from pathlib import Path


DATABASE = "opsrove_review_preview"
ADMIN = "opsrove_schema_admin"
RUNTIME = "opsrove_runtime"
SCHEMA = "opsrove_app"
PURPOSE = "opsrove fictional reviewer preview v1"
MARKER = PURPOSE + ":"
MIGRATIONS = {
    "001.sql": "8702b728558b974f20586737b24438670cd449a8cb2b3a12c9e2743172bbf524",
    "002_credentials.sql": "54cc2a29f4be2b8e8408446fcf8cdf94a8c731b394ba1078b37293d798506b69",
    "003_runtime_grants.sql": "a2fcce4e551e66593aec9e120b59fa487295dcf24a23897126a86f4d497e4878",
    "004_knowledge_rls.sql": "3b8e6c4a355dbaffe6145c7a6ed53abb94c08711a0f5a8fa97aebf3b736ab458",
    "005_subscription_rls.sql": "c735fbdb7e10bf5c797885f500f495a891dbd15732e07cd008a4df81bd342bbc",
}
STAFF = {
    ("Cedar", "Mira", "owner"), ("Cedar", "Sam", "admin"),
    ("Cedar", "Leo", "viewer"), ("Cedar", "Tara", "member"),
    ("Delta", "Nila", "owner"), ("Delta", "Sam", "member"),
    ("Delta", "Tara", "viewer"),
}
AREAS = ("module", "docs", "qa", "actions")
LEVELS = {"owner": 3, "admin": 3, "member": 2, "viewer": 1}
ACCOUNTS = ("Mira", "Nila")


class Refused(ValueError):
    """A refusal whose message is safe to print."""


def require(condition, message):
    if not condition:
        raise Refused(message)


def validate_options(env):
    def value(name):
        return env.get("OPS_PREVIEW_PROVISION_" + name, "")

    require(value("ENABLE") == "fictional-only", "Fictional-only opt-in required")
    require(value("DB_NAME") == DATABASE and value("DB_USER") == ADMIN,
            "Dedicated database and schema admin required")
    require(not any(key.upper().startswith("PG") for key in env),
            "Remove ambient libpq environment settings")
    host, port, ca = value("DB_HOST"), value("DB_PORT"), Path(value("DB_CA"))
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    require(
        len(host) <= 253 and re.fullmatch(rf"(?:{label}\.)+[a-z][a-z0-9-]{{0,62}}", host)
        and not host.endswith((".localhost", ".local")) and not host.endswith("-"),
        "An explicit DNS hostname is required",
    )
    require(re.fullmatch(r"[1-9][0-9]{0,4}", port) and int(port) <= 65535,
            "An explicit valid database port is required")
    require(value("DB_TLS") == "verify-full" and ca.is_absolute() and ca.is_file(),
            "Verify-full TLS and an absolute CA file are required")
    passwords = tuple(value(name) for name in ("DB_PASSWORD", "MIRA_PASSWORD", "NILA_PASSWORD"))
    require(all(re.fullmatch(r"[A-Za-z0-9_-]{43,128}", password) for password in passwords)
            and len(set(passwords)) == 3, "Three independent generated secrets are required")
    return host, int(port), ca, passwords


def migration_sources(directory):
    files = sorted(directory.glob("*.sql"))
    require([path.name for path in files] == list(MIGRATIONS), "Unknown migration inventory")
    result = []
    for path in files:
        source = path.read_text(encoding="utf-8-sig")
        require(hashlib.sha256(source.encode()).hexdigest() == MIGRATIONS[path.name],
                "Migration content mismatch")
        result.append((path.name, source))
    return result


def check_database(connection):
    identity = connection.execute("""
        select current_database() as db, current_user as actor, session_user as login,
               pg_get_userbyid(datdba) as owner, shobj_description(oid, 'pg_database') as purpose,
               (select ssl from pg_stat_ssl where pid = pg_backend_pid()) as tls
          from pg_database where datname = current_database()
    """).fetchone()
    require(identity == dict(db=DATABASE, actor=ADMIN, login=ADMIN, owner=ADMIN,
                             purpose=PURPOSE, tls=True)
            and connection.pgconn.used_password
            and 180000 <= connection.info.server_version < 190000,
            "Unexpected database identity, purpose, version or TLS session")
    roles = connection.execute("""
        select rolname from pg_roles r
         where rolname in (%s, %s) and rolcanlogin
           and not (rolsuper or rolcreaterole or rolcreatedb or rolreplication or rolbypassrls)
           and not exists (select 1 from pg_auth_members m where r.oid in (m.member, m.roleid))
    """, (ADMIN, RUNTIME)).fetchall()
    require({row["rolname"] for row in roles} == {ADMIN, RUNTIME}, "Unexpected role capabilities")
    grants = connection.execute("""
        select pg_get_userbyid(a.grantee) as role, a.privilege_type as privilege, a.is_grantable
          from pg_database d, lateral aclexplode(coalesce(d.datacl, acldefault('d', d.datdba))) a
         where d.datname = current_database() and a.grantee <> d.datdba
    """).fetchall()
    require(grants == [{"role": RUNTIME, "privilege": "CONNECT", "is_grantable": False}],
            "Unexpected database grants")
    clean = connection.execute("""
        select not exists (select 1 from pg_namespace
                            where nspname not in ('pg_catalog', 'pg_toast', 'information_schema',
                                                 'public', 'opsrove_app'))
           and exists (select 1 from pg_namespace where nspname = 'public'
                        and pg_get_userbyid(nspowner) in ('pg_database_owner', %s))
           and not exists (
               select 1 from pg_namespace n,
                      lateral aclexplode(coalesce(n.nspacl, acldefault('n', n.nspowner))) a
                where n.nspname = 'public' and a.grantee <> n.nspowner
                  and (a.grantee <> 0 or a.privilege_type <> 'USAGE' or a.is_grantable)
           )
           and not exists (select 1 from pg_depend
                            where refclassid = 'pg_namespace'::regclass
                              and refobjid = to_regnamespace('public'))
           and not exists (select 1 from pg_extension where extname <> 'plpgsql')
           and not exists (select 1 from pg_event_trigger)
           and not exists (select 1 from pg_default_acl)
           and not exists (select 1 from pg_largeobject_metadata)
           and not exists (select 1 from pg_foreign_server)
           and not exists (select 1 from pg_publication)
           and not exists (select 1 from pg_subscription_rel)
           and not exists (select 1 from pg_db_role_setting
                            where setdatabase = (select oid from pg_database where datname = current_database())
                               or setrole in (select oid from pg_roles where rolname in (%s, %s)))
           and has_schema_privilege(%s, 'public', 'CREATE') is false as ok
    """, (ADMIN, ADMIN, RUNTIME, RUNTIME)).fetchone()
    require(clean["ok"], "Unexpected objects, defaults or public schema privileges")


def schema_fingerprint(connection):
    # Capture schema/security definitions, without table contents or statistics.
    entries = connection.execute("""
        with ns as (select oid, nspowner, nspacl from pg_namespace where nspname = %s),
        rel as (select c.* from pg_class c join ns on c.relnamespace = ns.oid),
        items as (
            select 'schema' as kind, to_jsonb(ns) as definition from ns
            union all select 'relation', jsonb_build_array(oid, relname, relowner, relkind,
                relacl, relrowsecurity, relforcerowsecurity, reloptions, relpersistence) from rel
            union all select 'attribute', to_jsonb(a) from pg_attribute a join rel on rel.oid = a.attrelid
            union all select 'default', to_jsonb(a) from pg_attrdef a join rel on rel.oid = a.adrelid
            union all select 'constraint', to_jsonb(c) from pg_constraint c join ns on ns.oid = c.connamespace
            union all select 'index', to_jsonb(i) from pg_index i join rel on rel.oid = i.indrelid
            union all select 'policy', to_jsonb(p) from pg_policy p join rel on rel.oid = p.polrelid
            union all select 'trigger', to_jsonb(t) from pg_trigger t join rel on rel.oid = t.tgrelid
            union all select 'rewrite', to_jsonb(r) from pg_rewrite r join rel on rel.oid = r.ev_class
            union all select 'routine', to_jsonb(p) from pg_proc p join ns on ns.oid = p.pronamespace
            union all select 'type', to_jsonb(t) from pg_type t join ns on ns.oid = t.typnamespace
            union all select 'namespace dependency', to_jsonb(d) from pg_depend d
              join ns on d.refobjid = ns.oid where d.refclassid = 'pg_namespace'::regclass
        )
        select kind, definition::text as definition from items order by kind collate "C", definition::text collate "C"
    """, (SCHEMA,)).fetchall()
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()


def check_fixture(connection):
    from psycopg import sql

    expected_tables = (
        ("users", ("id", "active"),
         [(name, True) for name in ("Control", "Mira", "Sam", "Tara", "Leo", "Nila")]),
        ("orgs", ("id", "active"), [("Cedar", True), ("Delta", True)]),
        ("staff", ("org", "person", "role", "active"), [(*staff, True) for staff in STAFF]),
        ("modules", ("id", "active"), [("knowledge", True)]),
        ("plans", ("module", "id", "price"), [("knowledge", "free", 0)]),
        ("login_window", ("singleton", "failures"), [(True, 0)]),
        ("permissions", ("org", "person", "module", "area", "level"),
         [(org, person, "knowledge", area, LEVELS[role]) for org, person, role in STAFF for area in AREAS]),
        ("migrations", ("id",), [(name,) for name in MIGRATIONS]),
    )
    for table, columns, expected in expected_tables:
        # Catalog-verified tables have unique keys. Compare inside PostgreSQL;
        # the client never receives unexpected names, documents, or sessions.
        query = sql.SQL("""
            select count(*) = %s
                   and coalesce(bool_and(%s::jsonb @> jsonb_build_array(to_jsonb(fixture_row))), false) as ok
              from (select {} from {}) as fixture_row
        """).format(sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier(table))
        expected_json = json.dumps([dict(zip(columns, row, strict=True)) for row in expected])
        require(connection.execute(query, (len(expected), expected_json)).fetchone()["ok"],
                "Unexpected fixture roster, permissions or migration ledger")
    idle = connection.execute("""
        select not exists (select 1 from documents)
           and not exists (select 1 from passages)
           and not exists (select 1 from citations)
           and not exists (select 1 from actions)
           and not exists (select 1 from usage)
           and not exists (select 1 from audit)
           and not exists (select 1 from subscriptions)
           and not exists (select 1 from entitlements)
           and not exists (select 1 from sessions where person not in (%s, %s)) as ok
    """, ACCOUNTS).fetchone()
    require(idle["ok"], "Only a pristine fictional fixture can be provisioned")


def seed_credentials(connection, passwords, derive, new_salt=secrets.token_bytes):
    foreign = connection.execute(
        "select exists (select 1 from credentials where person not in (%s, %s)) as found", ACCOUNTS
    ).fetchone()
    require(not foreign["found"], "Unexpected credential owner")
    missing = []
    for person, password in zip(ACCOUNTS, passwords, strict=True):
        row = connection.execute(
            "select salt, verifier from credentials where person = %s for update", (person,)
        ).fetchone()
        if row is None:
            missing.append((person, password))
        else:
            require(hmac.compare_digest(derive(password, row["salt"]), row["verifier"]),
                    "Existing fictional credential does not match")
    for person, password in missing:
        salt = new_salt(16)
        connection.execute("insert into credentials (person, salt, verifier) values (%s, %s, %s)",
                           (person, salt, derive(password, salt)))
    return len(missing)


def provision(connection, sources, passwords, derive):
    from psycopg import sql

    connection.execute("set transaction isolation level serializable")
    check_database(connection)
    lock = connection.execute("select pg_try_advisory_xact_lock(%s::bigint) as ok", (4819427027469,)).fetchone()
    require(lock["ok"], "Another preview provisioner is active")
    schema = connection.execute("""
        select pg_get_userbyid(nspowner) as owner, obj_description(oid, 'pg_namespace') as marker
          from pg_namespace where nspname = %s
    """, (SCHEMA,)).fetchone()
    if schema is None:
        connection.execute("create schema opsrove_app authorization opsrove_schema_admin")
        connection.execute("revoke all on schema opsrove_app from public")
        connection.execute("grant usage on schema opsrove_app to opsrove_runtime")
    else:
        marker = schema["marker"] or ""
        require(schema["owner"] == ADMIN and marker.startswith(MARKER)
                and re.fullmatch(r"[0-9a-f]{64}", marker[len(MARKER):])
                and hmac.compare_digest(marker, MARKER + schema_fingerprint(connection)),
                "Existing schema is outside the provisioned fixture contract")
    connection.execute("set local search_path to opsrove_app, pg_catalog, pg_temp")
    if schema is None:
        # Execute the same approved migrations and ledger in the caller's transaction.
        connection.execute("create table migrations(id text primary key)")
        for name, source in sources:
            connection.execute("insert into migrations(id) values (%s)", (name,))
            connection.execute(source)
        connection.execute("insert into users(id) values ('Control')")
        marker = MARKER + schema_fingerprint(connection)
        connection.execute(sql.SQL("comment on schema opsrove_app is {}").format(sql.Literal(marker)))
    check_fixture(connection)
    return seed_credentials(connection, passwords, derive)


def run(env):
    host, port, ca, (admin_password, mira, nila) = validate_options(env)
    sources = migration_sources(Path(__file__).resolve().parents[1] / "migrations")
    import psycopg
    from psycopg.rows import dict_row

    from .core.auth import derive

    with psycopg.connect(
        host=host, port=port, dbname=DATABASE, user=ADMIN, password=admin_password,
        sslmode="verify-full", sslrootcert=str(ca), require_auth="scram-sha-256",
        gssencmode="disable", sslcertmode="disable", connect_timeout=4, row_factory=dict_row,
        options="-csearch_path=pg_catalog,pg_temp -clock_timeout=4000 -cstatement_timeout=10000",
    ) as connection:
        return provision(connection, sources, (mira, nila), derive)


def main():
    try:
        require(len(sys.argv) == 1, "Pass configuration through the dedicated environment only")
        inserted = run(os.environ)
    except Refused as error:
        print(f"Preview provisioning refused. {error}", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt):
        print("Preview provisioning did not complete. Verify the dedicated database before retrying.",
              file=sys.stderr)
        return 1
    print(f"Fictional preview fixture verified. Credentials created: {inserted}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
