"""Connection gate for a separately provisioned, synthetic OpsRove cluster."""

import re
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from backend.app.core.db import ADMIN, RUNTIME, TEST_DB, dict_row, root


@dataclass(frozen=True)
class IsolatedTarget:
    port: int
    data_directory: Path
    system_identifier: int
    database: str
    admin_role: str
    runtime_role: str
    supply_password: Callable[[str], str] = field(repr=False)

    def __post_init__(self):
        if (
            type(self.port) is not int
            or not 1024 <= self.port <= 65535
            or self.port == 55489
        ):
            raise ValueError("Isolation requires an explicit non-demo loopback port")
        directory = self.data_directory
        if (
            not isinstance(directory, Path)
            or directory.name != "data"
            or directory.parent.parent != root
            or not re.fullmatch(
                r"\.opsrove-qualification-[0-9a-f]{16}", directory.parent.name
            )
            or directory.resolve() != directory
        ):
            raise ValueError("Isolation requires a dedicated project qualification data directory")
        if type(self.system_identifier) is not int or not 0 < self.system_identifier < 2**63:
            raise ValueError("Isolation requires the system identifier from the new cluster")
        if (self.database, self.admin_role, self.runtime_role) != (TEST_DB, ADMIN, RUNTIME):
            raise ValueError("Isolation requires the migration contract's database and roles")
        if not callable(self.supply_password):
            raise ValueError("Isolation requires an explicit credential supplier")


# The synthetic bootstrap must provide this parameterless, read-only attestation
# function in a bootstrap-owned schema. It reports data_directory and the bigint
# from pg_control_system(), using a pinned pg_catalog search path. Revoke PUBLIC
# access and grant schema USAGE and function EXECUTE only to the two fixture
# roles. Neither role needs access to privileged catalogs.
IDENTITY_SQL = """
select current_database() as database_name, current_user as role_name,
       session_user as login_name, host(inet_server_addr()) as host,
       inet_server_port() as port, pg_get_userbyid(d.datdba) as owner,
       i.data_directory, i.system_identifier
from pg_catalog.pg_database d
join pg_catalog.pg_roles r on r.rolname=current_user
cross join opsrove_fixture_identity.describe() i
where d.datname=current_database() and r.rolcanlogin
  and not (r.rolsuper or r.rolinherit or r.rolcreaterole or r.rolcreatedb
           or r.rolreplication or r.rolbypassrls)
  and not exists (select 1 from pg_catalog.pg_auth_members m where m.member=r.oid)
"""


def _password(target, role):
    try:
        password = target.supply_password(role)
    except Exception:
        pass
    else:
        try:
            if (
                not isinstance(password, str)
                or len(password.strip()) < 32
                or any(char in password for char in "\x00\r\n")
            ):
                raise ValueError("Expected a fresh synthetic fixture password")
            return password
        finally:
            del password
    raise RuntimeError("Synthetic fixture credential acquisition failed") from None


def _verified_connection(target, role, password):
    try:
        connection = psycopg.connect(
            host="127.0.0.1",
            hostaddr="127.0.0.1",
            port=target.port,
            dbname=target.database,
            user=role,
            password=password,
            passfile=str(target.data_directory.parent / "unused-passfile"),
            sslmode="verify-full",
            sslrootcert=str(target.data_directory.parent / "ca.crt"),
            sslcertmode="disable",
            gssencmode="disable",
            require_auth="scram-sha-256",
            options="-c search_path=pg_catalog",
            row_factory=dict_row,
            connect_timeout=4,
        )
    except Exception:
        pass
    else:
        try:
            if (
                connection.autocommit
                or not connection.pgconn.used_password
                or not connection.pgconn.ssl_in_use
            ):
                raise RuntimeError("Synthetic fixture requires TLS and password authentication")
            with connection.cursor() as cursor:
                cursor.execute(IDENTITY_SQL)
                rows = cursor.fetchmany(2)
            if len(rows) != 1:
                raise RuntimeError("Synthetic fixture identity is missing or ambiguous")
            identity = rows[0]
            directory = identity.get("data_directory")
            expected = {
                "system_identifier": target.system_identifier,
                "database_name": target.database,
                "owner": target.admin_role,
                "role_name": role,
                "login_name": role,
                "host": "127.0.0.1",
                "port": target.port,
            }
            if (
                not isinstance(directory, str)
                or Path(directory) != target.data_directory
                or any(identity.get(key) != value for key, value in expected.items())
            ):
                raise RuntimeError("Synthetic fixture target identity did not match")
            return connection
        except BaseException:
            connection.close()
            raise
        finally:
            del password
    del password
    raise RuntimeError("Synthetic fixture connection failed") from None


def isolated_admin(target):
    """Verify both logins before returning an admin connection for fixture writes."""
    passwords = {}
    try:
        for role in (target.admin_role, target.runtime_role):
            passwords[role] = _password(target, role)
        if passwords[target.admin_role] == passwords[target.runtime_role]:
            raise ValueError("Synthetic fixture roles require independent passwords")
        admin = _verified_connection(
            target, target.admin_role, passwords[target.admin_role]
        )
        try:
            with closing(
                _verified_connection(
                    target, target.runtime_role, passwords[target.runtime_role]
                )
            ):
                return admin
        except BaseException:
            admin.close()
            raise
    finally:
        passwords.clear()


def isolated_runtime(target):
    role = target.runtime_role
    return _verified_connection(target, role, _password(target, role))
