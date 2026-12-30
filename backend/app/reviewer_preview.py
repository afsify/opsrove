"""Explicit reviewer preview entry point. The default app is unchanged."""

import base64
import hashlib
import hmac
import os
import re

EDGE = b"x-opsrove-edge-assertion"
AUTH = b"authorization"
NO_STORE = (b"cache-control", b"no-store")


def _digest(value):
    return hashlib.sha256(value).digest()


class ReviewerPreview:
    def __init__(self, app, host, origin, edge_secret, reviewer_secret):
        self.app = app
        self.host = host.encode("ascii")
        self.origin = origin.encode("ascii")
        self.edge = _digest(edge_secret.encode("ascii"))
        self.reviewer = _digest(base64.b64encode(b"reviewer:" + reviewer_secret.encode("ascii")))

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        if scope["type"] != "http":
            raise RuntimeError("Unsupported preview protocol")

        headers = scope.get("headers", ())
        hosts, origins, edges, auth = (
            [value for key, value in headers if key.lower() == name]
            for name in (b"host", b"origin", EDGE, AUTH)
        )
        if (
            scope.get("scheme") != "https"
            or hosts != [self.host]
            or ((scope["method"] == "POST" or origins) and origins != [self.origin])
            or len(edges) != 1
            or len(edges[0]) != 43
            or not hmac.compare_digest(_digest(edges[0]), self.edge)
        ):
            return await self._deny(send, 404)
        scheme, _, token = auth[0].partition(b" ") if len(auth) == 1 else (b"", b"", b"")
        if scheme.lower() != b"basic" or len(token) != 72 or not hmac.compare_digest(
            _digest(token), self.reviewer
        ):
            return await self._deny(send, 401)

        forwarded = [
            (key, value) for key, value in headers
            if key.lower() not in (EDGE, AUTH, b"forwarded")
            and not key.lower().startswith(b"x-forwarded-")
        ]

        async def uncached(message):
            if message["type"] == "http.response.start":
                response_headers = [
                    (key, value) for key, value in message.get("headers", ())
                    if key.lower() != b"cache-control"
                ]
                message = {**message, "headers": [*response_headers, NO_STORE]}
            await send(message)

        await self.app({**scope, "headers": forwarded}, receive, uncached)

    @staticmethod
    async def _deny(send, status):
        headers = [NO_STORE, (b"content-length", b"0")]
        if status == 401:
            headers.append((b"www-authenticate", b'Basic realm="OpsRove preview"'))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": b""})


def create_app():
    """Use with a trusted ingress and an ASGI server factory option."""
    if os.getenv("OPS_MODE") != "hosted" or os.getenv("OPS_PREVIEW") != "reviewer":
        raise ValueError("Reviewer preview requires explicit hosted and reviewer modes")
    edge = os.getenv("OPS_PREVIEW_EDGE_SECRET", "")
    reviewer = os.getenv("OPS_PREVIEW_REVIEWER_SECRET", "")
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{43}", value) for value in (edge, reviewer)):
        raise ValueError("Reviewer preview requires two 32-byte token_urlsafe secrets")
    if hmac.compare_digest(edge, reviewer):
        raise ValueError("Reviewer and edge secrets must be independent")

    from . import main

    host = os.environ["OPS_APP_HOST"]
    if (
        main.mode != "hosted"
        or tuple(main.allowed_hosts) != (host,)
        or main.app_origin != f"https://{host}"
        or not main.secure_cookie
    ):
        raise ValueError("Unexpected hosted preview application settings")
    return ReviewerPreview(main.app, host, main.app_origin, edge, reviewer)
