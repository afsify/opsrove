"""Validate configuration values without reading the process environment or files.

The runtime does not call this module. Selecting hosted mode here only validates
a proposed configuration. It does not activate hosting.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal, TypeVar


DATABASE_CONNECT_TIMEOUT = 4
DATABASE_NAME_PATTERN = r"[A-Za-z_][A-Za-z0-9_-]{0,62}"
LOCAL_APP_HOST = "127.0.0.1"
Connection = TypeVar("Connection")


@dataclass(frozen=True)
class LocalConfig:
    app_origin: str
    secure_cookie: bool
    session_seconds: int
    operator: str
    mode: Literal["local"] = "local"
    app_host: str = LOCAL_APP_HOST
    database_host: str = "127.0.0.1"
    database_port: int = 55489
    database_name: str = "postgres"
    database_user: str = "opsrove_runtime"
    database_sslmode: str = "disable"
    database_schema: str = "opsrove_app"
    database_connect_timeout: int = DATABASE_CONNECT_TIMEOUT
    database_password_file: str = ".password.runtime"
    admin_password_file: str = ".password.schema_admin"
    bootstrap_password_file: str = ".password"


@dataclass(frozen=True)
class HostedConfig:
    app_host: str
    app_origin: str
    database_host: str
    database_port: int
    database_name: str
    database_user: Literal["opsrove_runtime"]
    session_seconds: int
    mode: Literal["hosted"] = "hosted"
    database_sslmode: Literal["verify-full"] = "verify-full"
    secure_cookie: Literal[True] = True


@dataclass(frozen=True)
class IngressSettings:
    allowed_hosts: tuple[str, ...]
    origin: str
    secure_cookie: bool


def _hostname(key: str, value: str) -> str:
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if (
        len(value) > 253
        or not re.fullmatch(rf"{label}(?:\.{label})+", value)
        or not value.rsplit(".", 1)[-1][0].isalpha()
        or value.endswith(".localhost")
    ):
        raise ValueError(f"{key} must be a lowercase DNS hostname")
    return value


def _local_origin(secure_cookie: bool) -> str:
    scheme = "https" if secure_cookie else "http"
    return f"{scheme}://{LOCAL_APP_HOST}:8765"


def _validate_hosted_origin(host: str, origin: str) -> None:
    _hostname("OPS_APP_HOST", host)
    if origin != f"https://{host}":
        raise ValueError("OPS_APP_ORIGIN must be the exact HTTPS origin for OPS_APP_HOST")


def _valid_database_password(password: str) -> bool:
    return (
        isinstance(password, str)
        and bool(password.strip())
        and not any(char in password for char in "\x00\r\n")
    )


def validate_config(
    mode: str, values: Mapping[str, str]
) -> LocalConfig | HostedConfig:
    """Validate an explicit mode and caller-supplied values.

    Hosted mode checks OPS_DB_PASSWORD without retaining it. A future connector
    must obtain the credential separately from its secret source.
    """
    if mode not in ("local", "hosted"):
        raise ValueError("Configuration mode must be local or hosted")
    try:
        session_seconds = int(values.get("OPS_SESSION_SECONDS", "14400"))
    except ValueError:
        raise ValueError("OPS_SESSION_SECONDS must be an integer") from None
    if not 60 <= session_seconds <= 86400:
        raise ValueError("OPS_SESSION_SECONDS must be between 60 and 86400")

    local_http = values.get("OPS_LOCAL_HTTP") == "1"
    if mode == "local":
        return LocalConfig(
            app_origin=_local_origin(secure_cookie=not local_http),
            secure_cookie=not local_http,
            session_seconds=session_seconds,
            operator=values.get("OPS_OPERATOR", "Control"),
        )

    app_host = values.get("OPS_APP_HOST", "")
    app_origin = values.get("OPS_APP_ORIGIN", "")
    _validate_hosted_origin(app_host, app_origin)
    if local_http or values.get("OPS_COOKIE_SECURE") != "1":
        raise ValueError("Hosted mode requires OPS_COOKIE_SECURE=1 and local HTTP off")

    database_host = _hostname("OPS_DB_HOST", values.get("OPS_DB_HOST", ""))
    port = values.get("OPS_DB_PORT", "")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise ValueError("OPS_DB_PORT must be a TCP port from 1 to 65535")
    database_name = values.get("OPS_DB_NAME", "")
    if not re.fullmatch(DATABASE_NAME_PATTERN, database_name):
        raise ValueError("OPS_DB_NAME must be a valid database name")
    if values.get("OPS_DB_USER") != "opsrove_runtime":
        raise ValueError("OPS_DB_USER must name the restricted runtime role")
    password = values.get("OPS_DB_PASSWORD", "")
    if not _valid_database_password(password):
        raise ValueError("OPS_DB_PASSWORD must be a nonblank, single-line secret")
    if values.get("OPS_DB_SSLMODE") != "verify-full":
        raise ValueError("OPS_DB_SSLMODE must be verify-full")

    return HostedConfig(
        app_host=app_host,
        app_origin=app_origin,
        database_host=database_host,
        database_port=int(port),
        database_name=database_name,
        database_user="opsrove_runtime",
        session_seconds=session_seconds,
    )


def ingress_settings(config: LocalConfig | HostedConfig) -> IngressSettings:
    """Return the trusted-host sequence, exact origin, and cookie Secure flag."""
    if isinstance(config, HostedConfig):
        if config.mode != "hosted" or config.secure_cookie is not True:
            raise ValueError("Hosted ingress requires hosted mode and Secure cookies")
        _validate_hosted_origin(config.app_host, config.app_origin)
    elif isinstance(config, LocalConfig):
        if (
            config.mode != "local"
            or config.app_host != LOCAL_APP_HOST
            or not isinstance(config.secure_cookie, bool)
            or config.app_origin != _local_origin(config.secure_cookie)
        ):
            raise ValueError("Local ingress requires the configured loopback origin")
    else:
        raise TypeError("Expected a local or hosted configuration")
    return IngressSettings((config.app_host,), config.app_origin, config.secure_cookie)


def runtime_connection_settings(
    config: LocalConfig | HostedConfig,
) -> dict[str, str | int]:
    """Return non-secret Psycopg keywords for the runtime role.

    These are partial connection settings. The caller must pass an explicit
    password from its authorized source before connecting.
    """
    if not isinstance(config, (LocalConfig, HostedConfig)):
        raise TypeError("Expected a local or hosted configuration")
    if config.database_user != "opsrove_runtime":
        raise ValueError("Database settings require the restricted runtime role")

    if isinstance(config, HostedConfig):
        if config.mode != "hosted" or config.database_sslmode != "verify-full":
            raise ValueError("Hosted database settings require verify-full TLS")
        _hostname("OPS_DB_HOST", config.database_host)
        if type(config.database_port) is not int or not 1 <= config.database_port <= 65535:
            raise ValueError("OPS_DB_PORT must be a TCP port from 1 to 65535")
        if not re.fullmatch(DATABASE_NAME_PATTERN, config.database_name):
            raise ValueError("OPS_DB_NAME must be a valid database name")
        connect_timeout = DATABASE_CONNECT_TIMEOUT
    else:
        if config.mode != "local" or config.database_host != "127.0.0.1":
            raise ValueError("Local database settings require a loopback host")
        connect_timeout = config.database_connect_timeout

    return {
        "host": config.database_host,
        "port": config.database_port,
        "dbname": config.database_name,
        "user": config.database_user,
        "sslmode": config.database_sslmode,
        "connect_timeout": connect_timeout,
    }


def invoke_hosted_connection(
    config: HostedConfig, password: str, connect: Callable[..., Connection]
) -> Connection:
    """Pass an explicit secret to a trusted connector without retaining it."""
    try:
        if not isinstance(config, HostedConfig):
            raise TypeError("Expected a hosted configuration")
        settings = runtime_connection_settings(config)
        if not _valid_database_password(password):
            raise ValueError("Database password must be a nonblank, single-line secret")
        try:
            return connect(**settings, password=password)
        except Exception:
            # Leave the handler before raising so the original error is not chained.
            pass
    finally:
        del password
    raise ConnectionError("Hosted database connection failed") from None


def hosted_connection_factory(
    config: HostedConfig,
    supply_password: Callable[[], str],
    connect: Callable[..., Connection],
) -> Callable[[], Connection]:
    """Build a connector that asks for a password on every call."""

    def open_connection() -> Connection:
        try:
            password = supply_password()
        except Exception:
            # Leave the handler so the supplier's exception is not chained.
            pass
        else:
            try:
                return invoke_hosted_connection(config, password, connect)
            finally:
                del password
        raise ConnectionError("Hosted database credential acquisition failed") from None

    return open_connection
