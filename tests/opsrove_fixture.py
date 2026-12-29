"""Disposable schemas in the verified test database, with separate real role logins."""

from contextlib import contextmanager
from secrets import token_hex

from psycopg import sql

from backend.app.core.db import (
    ADMIN,
    ROLE_FILES,
    RUNTIME,
    TEST_DB,
    _open,
    _role_connection,
    migrate,
)

_EXISTING = object()


@contextmanager
def fixture(*, isolated=_EXISTING):
    if isolated is _EXISTING:
        admin_connection = _open(ADMIN, ROLE_FILES[ADMIN], TEST_DB)
    else:
        from opsrove_isolation import IsolatedTarget, isolated_admin, isolated_runtime

        if not isinstance(isolated, IsolatedTarget):
            raise ValueError("An explicit isolated fixture needs a validated target")
        admin_connection = isolated_admin(isolated)

    with admin_connection as admin:
        owned = admin.execute(
            "select pg_get_userbyid(datdba) = current_user owned from pg_database where datname=current_database()"
        ).fetchone()
        if not owned["owned"]:
            raise RuntimeError(
                "Verification database must belong to the schema administrator"
            )
        name = "opsrove_check_" + token_hex(8)
        schema = sql.Identifier(name)
        admin.execute(sql.SQL("create schema {}").format(schema))
        admin.execute(sql.SQL("set search_path to {}, pg_temp").format(schema))
        admin.execute(
            sql.SQL("grant usage on schema {} to opsrove_runtime").format(schema)
        )
        migrate(admin)
        admin.commit()

        def runtime():
            if isolated is _EXISTING:
                return _role_connection(RUNTIME, TEST_DB, name)
            return _role_connection(
                RUNTIME,
                isolated.database,
                name,
                connection_factory=lambda: isolated_runtime(isolated),
            )

        try:
            yield admin, runtime, name
        finally:
            admin.rollback()
            admin.execute(sql.SQL("drop schema {} cascade").format(schema))
            admin.commit()
