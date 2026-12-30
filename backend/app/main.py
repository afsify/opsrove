import os

from fastapi import Body, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .core import auth
from .core.db import check, connect, root
from .modules.knowledge.service import (
    COUNT,
    FILE,
    TOTAL,
    knowledge,
    suggestions,
    upload,
)
from .platform.access import Access, Input, control

mode = os.getenv("OPS_MODE", "local")
if mode == "local":
    allowed_hosts = ["127.0.0.1"]
    app_origin = auth.ORIGIN
    secure_cookie = not auth.LOCAL
elif mode == "hosted":
    from .core.preview import hosted_runtime

    ingress, connect = hosted_runtime(os.environ)
    allowed_hosts = ingress.allowed_hosts
    app_origin = ingress.origin
    secure_cookie = ingress.secure_cookie
else:
    raise ValueError("OPS_MODE must be local or hosted")

app = FastAPI()


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "Invalid request fields"}, 422)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)


@app.middleware("http")
async def local(req: Request, call_next):
    origin = req.headers.get("origin")
    if (
        str(req.base_url).rstrip("/") != app_origin
        or (origin and origin != app_origin)
        or (req.method == "POST" and origin != app_origin)
    ):
        return JSONResponse({"detail": "Invalid origin"}, 403)
    if req.method == "POST":
        length = req.headers.get("content-length", "")
        if (
            not length.isdigit()
            or len(length) > 9
            or int(length) > (FILE if req.url.path.endswith("/upload") else 16384)
            or "transfer-encoding" in req.headers
        ):
            return JSONResponse({"detail": "Request too large"}, 413)
    response = await call_next(req)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/limits")
def limits():
    return dict(file=FILE, count=COUNT, total=TOTAL)


@app.post("/api/login")
def login(b: auth.Credentials, response: Response):
    with connect() as c:
        token = auth.issue(c, b)
    # Commit failed attempts before returning the generic failure.
    check(token, 401, auth.FAILURE)
    response.set_cookie(
        auth.COOKIE,
        token,
        httponly=True,
        secure=secure_cookie,
        samesite="strict",
        path="/api",
        max_age=auth.TTL,
    )
    return {"ok": True}


@app.get("/api/session")
def current(request: Request):
    with connect() as c:
        return auth.profile(c, *auth.identify(c, request))


@app.post("/api/logout")
@app.post("/api/logout-all")
def logout(request: Request, response: Response):
    with connect() as c:
        person, token, _ = auth.identify(c, request)
        c.execute(
            "update sessions set revoked=clock_timestamp() where person=%s and revoked is null and (%s or token_hash=%s)",
            (person, request.url.path == "/api/logout-all", auth.digest(token)),
        )
    response.delete_cookie(
        auth.COOKIE,
        path="/api",
        secure=secure_cookie,
        httponly=True,
        samesite="strict",
    )
    return {"ok": True}


def execute(request, org, op, b, raw=None):
    with connect() as c:
        u, _, _ = auth.identify(c, request)
        if org == "_":
            result = control(c, u, op, b)
            org = None
        else:
            a = Access(c, u, org)
            if op == "suggestions" and raw is None:
                a.bind_knowledge_tenant()
                return suggestions(a, b.id if "id" in b.model_fields_set else None)
            if raw is None and op in (
                "state",
                "activate",
                "staff",
                "grant",
                "membership",
            ):
                result = a.platform(op, b)
            else:
                a.bind_knowledge_tenant()
                result = (
                    upload(a, b.target, raw) if raw is not None else knowledge(a, op, b)
                )
            c.execute(
                "insert into usage(org,operation) values(%s,%s) on conflict(org,operation) do update set total=usage.total+1",
                (org, op),
            )
        c.execute(
            "insert into audit(actor,org,operation) values(%s,%s,%s)", (u, org, op)
        )
        return result


@app.post("/api/{org}/upload")
def add(
    request: Request,
    org: str,
    name: str,
    raw: bytes = Body(media_type="application/octet-stream"),
):
    check(len(name) <= 80, 422, "Invalid name")
    return execute(request, org, "upload", Input(target=name), raw)


@app.post("/api/{org}/{op}")
def dispatch(org: str, op: str, b: Input, request: Request):
    return execute(request, org, op, b)


if (root / "frontend/dist").exists():
    app.mount("/", StaticFiles(directory=root / "frontend/dist", html=True))
