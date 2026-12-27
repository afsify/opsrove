import hashlib
import hmac
import os
import re
import secrets

from pydantic import BaseModel, ConfigDict, SecretStr

from .db import check, operator

LOCAL = os.getenv("OPS_LOCAL_HTTP") == "1"
ORIGIN = ("http" if LOCAL else "https") + "://127.0.0.1:8765"
TTL = int(os.getenv("OPS_SESSION_SECONDS", "14400"))
if not 60 <= TTL <= 86400:
    raise ValueError("Session lifetime outside 60..86400 seconds")
COOKIE = "opsrove_sid"
FAILURE = "Sign-in failed. Check your credentials or try again later."


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    username: str
    password: SecretStr


def derive(password, salt):
    return hashlib.scrypt(
        password.encode(),
        salt=salt,
        n=32768,
        r=8,
        p=3,
        dklen=32,
        maxmem=64 * 1024 * 1024,
    )


def provision(c, name, password):
    if not 12 <= len(password) <= 256:
        raise ValueError("Use 12–256 characters")
    if not c.execute("select id from users where id=%s for update", (name,)).fetchone():
        raise ValueError("Unknown synthetic account")
    salt = secrets.token_bytes(16)
    c.execute(
        """insert into credentials values(%s,%s,%s) on conflict(person)
 do update set salt=excluded.salt, verifier=excluded.verifier""",
        (name, salt, derive(password, salt)),
    )
    c.execute(
        "update sessions set revoked=clock_timestamp() where person=%s and revoked is null",
        (name,),
    )


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def csrf(token):
    return hmac.digest(token.encode(), b"opsrove-csrf-v1", "sha256").hex()


def issue(c, b):
    # One small local failure budget across all accounts, including unknown names.
    c.execute("select singleton from login_window for update")
    c.execute(
        "update login_window set started=clock_timestamp(),failures=0 where started<=clock_timestamp()-interval '60 seconds'"
    )
    if c.execute("select failures from login_window").fetchone()["failures"] >= 8:
        return None
    name = b.username
    password = b.password.get_secret_value()
    row = c.execute(
        """select id,active,salt,verifier from users left join credentials on person=id
 where id=%s for update of users""",
        (name if "\x00" not in name and len(name) <= 256 else "",),
    ).fetchone()
    valid = row and row["salt"] and row["active"] and 12 <= len(password) <= 256
    actual = derive(password[:256], row["salt"] if valid else bytes(16))
    if (
        not secrets.compare_digest(actual, row["verifier"] if valid else bytes(32))
        or not valid
    ):
        c.execute("update login_window set failures=failures+1")
        return None
    token = secrets.token_urlsafe(32)
    c.execute(
        "insert into sessions(token_hash,person,expires) values(%s,%s,clock_timestamp()+%s*interval '1 second')",
        (digest(token), row["id"], TTL),
    )
    return token


def identify(c, request):
    token = request.cookies.get(COOKIE, "")
    check(re.fullmatch("[a-zA-Z0-9_-]{43}", token), 401, "Sign in again")
    row = c.execute(
        """select person,expires from sessions join users on users.id=person
 where token_hash=%s and active and revoked is null and expires>clock_timestamp()""",
        (digest(token),),
    ).fetchone()
    check(row, 401, "Sign in again")
    if request.method == "POST":
        check(
            secrets.compare_digest(
                csrf(token).encode(), request.headers.get("x-csrf-token", "").encode()
            ),
            403,
            "Refresh this page and try again",
        )
    return row["person"], token, row["expires"]


def profile(c, person, token, expires):
    return dict(
        name=person,
        csrf=csrf(token),
        expires=expires,
        operator=person == operator,
        orgs=[
            r["org"]
            for r in c.execute(
                "select org from staff join orgs on org=id where person=%s and staff.active and orgs.active order by org",
                (person,),
            )
        ],
    )
