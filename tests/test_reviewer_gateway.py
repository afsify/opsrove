"""Synthetic ASGI qualification source for GitHub Actions only."""

import base64
import os
import unittest
from unittest.mock import patch

from backend.app import reviewer_gateway
from backend.app.reviewer_preview import ReviewerPreview

HOST = b"preview.opsrove.test"
ORIGIN = b"https://" + HOST
EDGE = b"E" * 43
REVIEWER = b"R" * 43
TRUSTED = "192.0.2.10"
AUTH = (b"authorization", b"Basic " + base64.b64encode(b"reviewer:" + REVIEWER))
PROTO = (b"x-forwarded-proto", b"https")
BASE = [(b"host", HOST), (b"origin", ORIGIN), AUTH]


class GatewayBoundary(unittest.IsolatedAsyncioTestCase):
    async def request(self, headers, *, peer=TRUSTED, scheme="http", mode="trusted-proxy"):
        calls, output = [], []

        async def app(scope, receive, send):
            calls.append(scope)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def send(message):
            output.append(message)

        reviewer = ReviewerPreview(app, HOST.decode(), ORIGIN.decode(), EDGE.decode(), REVIEWER.decode())
        gateway = reviewer_gateway.ReviewerGateway(
            reviewer, HOST.decode(), ORIGIN.decode(), EDGE.decode(),
            mode, TRUSTED if mode == "trusted-proxy" else "",
        )
        await gateway(
            {"type": "http", "scheme": scheme, "method": "POST", "path": "/api/Cedar/ask",
             "client": (peer, 12345) if peer else None, "headers": headers},
            None, send,
        )
        self.assertIn((b"cache-control", b"no-store"), output[0]["headers"])
        return output, calls

    async def test_trusted_proxy_and_reviewer_pass_without_forwarding_credentials(self):
        output, calls = await self.request(BASE + [
            PROTO, (b"x-forwarded-for", b"198.51.100.20"), (b"x-csrf-token", b"synthetic"),
        ])
        self.assertEqual(output[0]["status"], 200)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["scheme"], "https")
        self.assertEqual(calls[0]["headers"], BASE[:2] + [(b"x-csrf-token", b"synthetic")])

    async def test_untrusted_peer_inbound_assertion_and_bad_provenance_are_denied(self):
        cases = (
            (BASE + [PROTO], {"peer": "192.0.2.11"}),
            (BASE + [PROTO], {"peer": None}),
            (BASE + [PROTO, (b"x-opsrove-edge-assertion", EDGE)], {}),
            (BASE + [PROTO, (b"x_opsrove_edge_assertion", EDGE)], {}),
            (BASE, {}),
            (BASE + [(b"x-forwarded-proto", b"http")], {}),
            (BASE + [(b"x-forwarded-proto", b"https,http")], {}),
            (BASE + [PROTO, PROTO], {}),
            (BASE + [PROTO, (b"x-extra", b"bad\nvalue")], {}),
            (BASE + [PROTO, (b"host", HOST)], {}),
            (BASE + [PROTO, (b"origin", ORIGIN)], {}),
            ([(b"host", b"wrong.opsrove.test"), BASE[1], AUTH, PROTO], {}),
            ([BASE[0], (b"origin", b"https://wrong.opsrove.test"), AUTH, PROTO], {}),
            ([BASE[0], AUTH, PROTO], {}),
        )
        for headers, overrides in cases:
            with self.subTest(headers=headers, overrides=overrides):
                output, calls = await self.request(headers, **overrides)
                self.assertEqual(output[0]["status"], 404)
                self.assertEqual(output[-1]["body"], b"")
                self.assertFalse(calls)

    async def test_trusted_peer_does_not_replace_reviewer_basic_gate(self):
        for auth in ([], [(b"authorization", b"Basic wrong")]):
            output, calls = await self.request(BASE[:2] + [PROTO, *auth])
            self.assertEqual(output[0]["status"], 401)
            self.assertEqual(output[-1]["body"], b"")
            self.assertFalse(calls)

    async def test_direct_tls_rejects_cleartext_and_forwarded_https_claim(self):
        for headers, scheme, status in (
            (BASE, "https", 200), (BASE, "http", 404),
            (BASE + [PROTO], "http", 404), (BASE + [PROTO], "https", 404),
        ):
            output, calls = await self.request(headers, scheme=scheme, mode="direct-tls")
            self.assertEqual(output[0]["status"], status)
            self.assertEqual(len(calls), int(status == 200))

    def test_launcher_disables_proxy_rewriting_and_access_logs(self):
        env = {
            "OPS_GATEWAY_MODE": "trusted-proxy", "OPS_GATEWAY_TRUSTED_PEERS": TRUSTED,
            "OPS_GATEWAY_BIND_HOST": "127.0.0.1", "OPS_GATEWAY_PORT": "8765",
            "OPS_APP_HOST": HOST.decode(), "OPS_APP_ORIGIN": ORIGIN.decode(),
            "OPS_PREVIEW_EDGE_SECRET": EDGE.decode(),
        }
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(reviewer_gateway, "create_reviewer_app"),
            patch("uvicorn.run") as run,
        ):
            reviewer_gateway.main()
        self.assertIsInstance(run.call_args.args[0], reviewer_gateway.ReviewerGateway)
        self.assertEqual(run.call_args.kwargs, {
            "host": "127.0.0.1", "port": 8765, "proxy_headers": False,
            "forwarded_allow_ips": "", "access_log": False,
        })

    def test_proxy_needs_exact_peers_and_direct_mode_needs_tls_files(self):
        for peers in ("", "*", "192.0.2.0/24", "0.0.0.0", TRUSTED + "," + TRUSTED):
            with self.subTest(peers=peers), self.assertRaises(ValueError):
                reviewer_gateway._trusted_peers("trusted-proxy", peers)
        with self.assertRaises(ValueError):
            reviewer_gateway._tls_options("direct-tls", {})
