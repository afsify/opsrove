"""One-process reviewer gateway. Launch with python -m backend.app.reviewer_gateway."""

import ipaddress
import os
import re
from pathlib import Path

from .reviewer_preview import EDGE, NO_STORE, create_app as create_reviewer_app

HEADER = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
CONTROL = re.compile(rb"[\x00-\x08\x0a-\x1f\x7f]")
PROTO = b"x-forwarded-proto"


def _address(value):
    if not isinstance(value, str) or "%" in value:
        raise ValueError("Expected one unscoped IP address")
    address = ipaddress.ip_address(value)
    if address.is_unspecified or address.is_multicast:
        raise ValueError("Trusted ingress peer must be a specific unicast IP")
    return address


def _trusted_peers(mode, value):
    if mode == "direct-tls" and not value:
        return frozenset()
    if mode != "trusted-proxy" or not value:
        raise ValueError("Choose direct-tls or trusted-proxy with exact peer IPs")
    peers = [_address(address) for address in value.split(",")]
    if len(peers) != len(set(peers)):
        raise ValueError("Duplicate ingress peer")
    return frozenset(peers)


async def _deny(send):
    await send({"type": "http.response.start", "status": 404,
                "headers": [NO_STORE, (b"content-length", b"0")]})
    await send({"type": "http.response.body", "body": b""})


class ReviewerGateway:
    def __init__(self, reviewer, host, origin, edge_secret, mode, trusted_peers=""):
        self.reviewer = reviewer
        self.host = host.encode("ascii")
        self.origin = origin.encode("ascii")
        self.edge_secret = edge_secret.encode("ascii")
        self.mode = mode
        self.peers = _trusted_peers(mode, trusted_peers)

    def _accepted(self, scope, headers):
        if headers.get(b"host") != self.host or any(
            name.replace(b"_", b"-") == EDGE for name in headers
        ):
            return False
        requires_origin = scope["method"] == "POST" or b"origin" in headers
        if requires_origin and headers.get(b"origin") != self.origin:
            return False
        if self.mode == "direct-tls":
            return scope.get("scheme") == "https" and PROTO not in headers
        client = scope.get("client")
        if not client or scope.get("scheme") != "http" or headers.get(PROTO) != b"https":
            return False
        try:
            return _address(client[0]) in self.peers
        except ValueError:
            return False

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.reviewer(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        if scope["type"] != "http":
            raise RuntimeError("Unsupported gateway protocol")
        headers = {}
        for key, value in scope.get("headers", ()):
            if not isinstance(key, bytes) or not isinstance(value, bytes):
                return await _deny(send)
            name = key.lower()
            if not HEADER.fullmatch(key) or CONTROL.search(value) or name in headers:
                return await _deny(send)
            headers[name] = value
        if not self._accepted(scope, headers):
            return await _deny(send)

        filtered = [
            (key, value) for key, value in headers.items()
            if key != b"forwarded" and not key.replace(b"_", b"-").startswith(b"x-forwarded-")
        ]
        await self.reviewer(
            {**scope, "scheme": "https", "headers": [*filtered, (EDGE, self.edge_secret)]},
            receive,
            send,
        )


def _tls_options(mode, values):
    cert, key = (values.get(name, "") for name in ("OPS_GATEWAY_TLS_CERT", "OPS_GATEWAY_TLS_KEY"))
    if mode == "trusted-proxy":
        if cert or key:
            raise ValueError("Trusted-proxy mode uses a separate, verified TLS edge")
        return {}
    paths = tuple(Path(path) for path in (cert, key))
    if not all(p.is_absolute() and p.is_file() for p in paths):
        raise ValueError("Direct TLS requires absolute certificate and key files")
    return {"ssl_certfile": cert, "ssl_keyfile": key}


def main():
    values = os.environ
    mode = values.get("OPS_GATEWAY_MODE", "")
    peers = values.get("OPS_GATEWAY_TRUSTED_PEERS", "")
    _trusted_peers(mode, peers)
    tls = _tls_options(mode, values)
    bind = values.get("OPS_GATEWAY_BIND_HOST")
    port = values.get("OPS_GATEWAY_PORT", "")
    if (
        bind not in ("127.0.0.1", "0.0.0.0")
        or not re.fullmatch(r"[0-9]{1,5}", port)
        or not 1 <= int(port) <= 65535
    ):
        raise ValueError("Set the gateway bind address and port explicitly")
    reviewer = create_reviewer_app()
    gateway = ReviewerGateway(
        reviewer, values["OPS_APP_HOST"], values["OPS_APP_ORIGIN"],
        values["OPS_PREVIEW_EDGE_SECRET"], mode, peers,
    )
    import uvicorn

    uvicorn.run(
        gateway, host=bind, port=int(port), proxy_headers=False,
        forwarded_allow_ips="", access_log=False, **tls,
    )


if __name__ == "__main__":
    main()
