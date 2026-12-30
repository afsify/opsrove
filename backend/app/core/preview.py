"""Explicit hosted runtime wiring. Configuration validation opens no connection."""

from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .config import hosted_connection_factory, ingress_settings, validate_config
from .db import ADMIN, RUNTIME, _role_connection


def hosted_runtime(values):
    if any(values.get(key) for key in ("PGSERVICE", "PGSERVICEFILE", "PGHOSTADDR", "PGOPTIONS")):
        raise ValueError("Hosted preview requires explicit OpsRove connection settings")
    config = validate_config("hosted", values)
    ca = Path(values.get("OPS_DB_SSLROOTCERT", ""))
    if not ca.is_absolute() or not ca.is_file():
        raise ValueError("OPS_DB_SSLROOTCERT must name an absolute CA file")

    def connect_tls(**settings):
        connection = psycopg.connect(
            **settings,
            sslrootcert=str(ca),
            sslcertmode="disable",
            gssencmode="disable",
            require_auth="scram-sha-256",
            row_factory=dict_row,
        )
        if not connection.pgconn.ssl_in_use:
            connection.close()
            raise ConnectionError("Hosted database requires TLS")
        return connection

    factory = hosted_connection_factory(
        config, lambda: values.get("OPS_DB_PASSWORD", ""), connect_tls
    )

    def connect():
        connection = _role_connection(RUNTIME, config.database_name, connection_factory=factory)
        try:
            identity = connection.execute(
                """select current_database() db, session_user login, current_user role,
                          not (rolsuper or rolcreaterole or rolcreatedb or rolreplication
                               or rolbypassrls)
                          and not pg_has_role(%s, 'MEMBER')
                          and not has_schema_privilege(current_schema(), 'CREATE')
                          and not exists (select 1 from pg_auth_members where member=r.oid)
                          as restricted
                   from pg_roles r where r.rolname=current_user""",
                (ADMIN,),
            ).fetchone()
            if identity != {
                "db": config.database_name,
                "login": RUNTIME,
                "role": RUNTIME,
                "restricted": True,
            }:
                raise ConnectionError("Unexpected hosted database identity or grants")
            return connection
        except BaseException:
            connection.close()
            raise

    return ingress_settings(config), connect
