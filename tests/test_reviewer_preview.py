"""Synthetic ASGI boundary checks for GitHub Actions only."""

import base64
import unittest
from unittest.mock import patch

from backend.app.reviewer_preview import ReviewerPreview, create_app

HOST = b"preview.opsrove.test"
ORIGIN = b"https://" + HOST
EDGE = (b"x-opsrove-edge-assertion", b"E" * 43)
BASIC = (b"authorization", b"Basic " + base64.b64encode(b"reviewer:" + b"R" * 43))


class PreviewBoundary(unittest.IsolatedAsyncioTestCase):
    async def request(self, headers, scheme="https", method="POST"):
        calls, response = [], []

        async def send(message):
            response.append(message)

        async def app(scope, receive, send):
            calls.append(scope["headers"])
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"cache-control", b"public")]})

        bound = ReviewerPreview(app, HOST.decode(), ORIGIN.decode(), "E" * 43, "R" * 43)
        await bound({"type": "http", "scheme": scheme, "method": method,
                     "headers": headers, "path": "/api/Cedar/ask"}, None, send)
        self.assertIn((b"cache-control", b"no-store"), response[0]["headers"])
        return response, calls

    async def test_passes_only_authenticated_requests_and_strips_credentials(self):
        headers = [(b"host", HOST), (b"origin", ORIGIN), (b"x-csrf-token", b"synthetic")]
        response, calls = await self.request(headers + [EDGE, BASIC, (b"x-forwarded-proto", b"https")])
        self.assertEqual(response[0]["status"], 200)
        self.assertNotIn((b"cache-control", b"public"), response[0]["headers"])
        self.assertEqual(calls, [headers])

    async def test_rejects_missing_or_duplicate_edge_assertion(self):
        base = [(b"host", HOST), (b"origin", ORIGIN), BASIC]
        for extra in ([], [EDGE, EDGE], [(EDGE[0], b"X" * 43)]):
            response, calls = await self.request(base + extra)
            self.assertEqual(response[0]["status"], 404)
            self.assertEqual(response[-1]["body"], b"")
            self.assertEqual(calls, [])

    async def test_no_forwarded_header_bypass_and_exact_host_and_origin(self):
        for host, origin, scheme in (
            (HOST, ORIGIN, "http"), (b"other.opsrove.test", ORIGIN, "https"),
            (HOST, b"https://other.opsrove.test", "https"), (HOST, None, "https"),
        ):
            headers = [(b"host", host), EDGE, BASIC, (b"x-forwarded-proto", b"https")]
            if origin is not None:
                headers.append((b"origin", origin))
            response, calls = await self.request(headers, scheme)
            self.assertEqual(response[0]["status"], 404)
            self.assertFalse(calls)

    async def test_edge_without_reviewer_gets_empty_challenge(self):
        for credentials in ([], [(b"authorization", b"Basic bad")], [BASIC, BASIC]):
            response, calls = await self.request([(b"host", HOST), EDGE, *credentials], method="GET")
            self.assertEqual(response[0]["status"], 401)
            self.assertEqual(response[-1]["body"], b"")
            self.assertFalse(calls)

    def test_factory_refuses_missing_mode_or_reused_secret(self):
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(ValueError):
            create_app()
        with patch.dict("os.environ", {
            "OPS_MODE": "hosted", "OPS_PREVIEW": "reviewer",
            "OPS_PREVIEW_EDGE_SECRET": "E" * 43, "OPS_PREVIEW_REVIEWER_SECRET": "E" * 43,
        }, clear=True), self.assertRaises(ValueError):
            create_app()
