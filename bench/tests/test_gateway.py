import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from gateway import Gateway, Grant, Price, stream_usage

D = Decimal
CATALOG_MODEL = {
    "provider": "test-provider",
    "id": "test-model",
    "name": "Test Model",
    "maxTokens": 4096,
    "cost": {"input": 1, "cacheWrite": 2, "cacheRead": 0.25, "output": 5},
}
# A second priced model the grants in these tests do not approve.
OTHER_MODEL = {**CATALOG_MODEL, "id": "other-model", "name": "Other Model"}
UNPRICED = {"provider": "test-provider", "id": "unpriced", "maxTokens": 1024}
GRANTED = {"test-provider/test-model"}


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=3)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.price = Price.of(CATALOG_MODEL)

    def test_unpriced_model_is_refused(self):
        for model in (
            {"id": "no-pricing", "maxTokens": 1024},
            {**CATALOG_MODEL, "cost": {"input": 1}},
            {**CATALOG_MODEL, "cost": {"input": -1, "output": 0}},
            {**CATALOG_MODEL, "cost": {"input": 1, "output": "NaN"}},
        ):
            with self.subTest(model=model):
                self.assertIsNone(Price.of(model))

    def test_zero_cap_grant_refuses_even_free_models(self):
        free = Price.of(
            {**CATALOG_MODEL, "cost": {"input": 0, "output": 0, "cacheWrite": 0}}
        )
        self.assertIsNotNone(free)
        self.assertIsNone(Grant(D(0)).reserve(free, 100, 2048))

    def test_reservation_lowers_max_tokens_to_room(self):
        grant = Grant(D("0.0082"))
        self.assertEqual(grant.reserve(self.price, 100, 4096), (D("0.0082"), 1600))
        self.assertIsNone(grant.reserve(self.price, 100, 4096))

    def test_reservation_never_rounds_up_the_available_budget(self):
        grant = Grant(D("0.005319999999999999999999999999999999"))
        self.assertIsNone(grant.reserve(self.price, 100, 1024))

    def test_cache_reads_cannot_exceed_the_reserved_input_cost(self):
        rates = {"input": 1, "cacheWrite": 2, "cacheRead": 10, "output": 0}
        price = Price.of(CATALOG_MODEL | {"cost": rates})
        self.assertEqual(Grant(D("1")).reserve(price, 100, 1024), (D(".001"), 1024))
        self.assertIsNone(Grant(D(".0003")).reserve(price, 100, 1024))

    def test_charged_error_over_hold_closes_the_grant(self):
        grant = Grant(D("1"))
        held, _ = grant.reserve(self.price, 100, 1024)
        cost, counts = stream_usage(
            'data: {"type":"error","error":{"usage":{"cost":{"total":0.01}}}}\n\n'
        )
        self.assertIsNone(counts)
        grant.settle(held, cost)
        self.assertIsNone(grant.reserve(self.price, 100, 1024))
        self.assertEqual(grant.revoke(), D(".01"))

    def test_concurrent_reservations_never_pass_cap(self):
        grant = Grant(D("0.01596"))
        count = 8
        ready = threading.Barrier(count)

        def reserve():
            ready.wait(timeout=3)
            return grant.reserve(self.price, 100, 1024)

        with ThreadPoolExecutor(max_workers=count) as pool:
            holds = [pool.submit(reserve) for _ in range(count)]
            reserved = [
                amount for hold in holds if (amount := hold.result()) is not None
            ]
        self.assertEqual(reserved, [(D("0.00532"), 1024)] * 3)

    def test_missing_reported_cost_spends_whole_hold(self):
        grant = Grant(D("1"))
        held, _ = grant.reserve(self.price, 100, 4096)
        reported, counts = stream_usage(
            'data: {"type":"done","message":{"usage":{"input":10}}}\n\n'
        )
        self.assertIsNone(counts)
        grant.settle(held, reported)
        self.assertEqual(grant.spent, D("0.02068"))
        self.assertIsNone(grant.reserve(self.price, 100, 4096))

    def test_reservation_ignores_prior_cache_hit(self):
        grant = Grant(D("0.016"))
        held, _ = grant.reserve(self.price, 2000, 1024)
        prior = 'data: {"type":"done","message":{"usage":{"input":0,"cacheRead":900,"cacheWrite":0,"cost":{"total":0.001}}}}\n\n'
        reported, _ = stream_usage(prior)
        grant.settle(held, reported)
        self.assertEqual(grant.reserve(self.price, 2000, 4096), (D("0.015"), 2200))

    def test_stream_usage_reads_only_final_events(self):
        delta = (
            'data: {"type":"text_delta","message":{"usage":{"cost":{"total":1}}}}\n\n'
        )
        self.assertEqual(stream_usage(delta), (None, None))
        sse = (
            delta
            + 'data: {"type":"done","message":{"usage":{"input":2,"cacheRead":3,"cacheWrite":4,"cost":{"total":0.0001234567890123456789}}}}\n\n'
            "data: [DONE]\n\n"
        )
        self.assertEqual(
            stream_usage(sse),
            (
                D("0.0001234567890123456789"),
                {"input": 2, "cacheRead": 3, "cacheWrite": 4},
            ),
        )

    @contextmanager
    def local_gateway(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            endpoint = root / "gateway.sock"
            omp = root / "omp"
            # This local process implements the stdio boundary; it cannot reach providers.
            omp.write_text(
                f"#!{sys.executable}\n"
                "import json, sys\n"
                "print(json.dumps({'ready': True, 'version': 'test'}), flush=True)\n"
                "for line in sys.stdin:\n"
                "    request = json.loads(line)\n"
                "    if request['path'] == '/v1/pi/models':\n"
                f"        body = {{'models': [{CATALOG_MODEL!r}, {OTHER_MODEL!r}, {UNPRICED!r}]}}\n"
                "    elif request['path'] == '/v1/pi/stream' and request['body']['model'] == 'test-provider/test-model':\n"
                "        event = {'type':'done','message':{'options':request['body']['options'],'usage':{'cost':{'total':0.001}}}}\n"
                "        body = 'data: ' + json.dumps(event) + '\\n\\n'\n"
                "    else:\n"
                "        raise SystemExit('unexpected provider call')\n"
                "    print(json.dumps({'id': request['id'], 'status': 200, 'body': body}), flush=True)\n",
                encoding="utf-8",
            )
            omp.chmod(0o700)
            with (
                patch.dict(os.environ, {"PATH": str(root)}),
                Gateway(endpoint, root / "gateway.log") as gateway,
            ):
                yield endpoint, gateway
            self.assertFalse(endpoint.exists())

    def test_gateway_requires_bearer_and_blocks_unapproved_models(self):
        with self.local_gateway() as (endpoint, gateway):
            token = gateway.issue(D("1"), GRANTED)
            headers = {"Authorization": f"Bearer {token}"}
            self.assertEqual(self.request(endpoint, "GET", "/v1/pi/models")[0], 401)
            self.assertEqual(
                self.request(endpoint, "GET", "/v1/pi/models", headers),
                (200, {"models": [CATALOG_MODEL]}),
            )
            for model in ("test-provider/unknown", "test-provider/other-model"):
                with self.subTest(model=model):
                    status, _ = self.request(
                        endpoint, "POST", "/v1/pi/stream", headers, {"modelId": model}
                    )
                    self.assertEqual(status, 403)
            self.assertEqual(gateway.revoke(token), D(0))
            self.assertEqual(
                self.request(endpoint, "GET", "/v1/pi/models", headers)[0], 401
            )

    def test_approval_without_a_price_cannot_authorize_spend(self):
        with self.local_gateway() as (endpoint, gateway):
            model = "test-provider/unpriced"
            token = gateway.issue(D(1), {model})
            status, _ = self.request(
                endpoint,
                "POST",
                "/v1/pi/stream",
                {"Authorization": f"Bearer {token}"},
                {"modelId": model},
            )
            self.assertEqual(status, 403)
            self.assertEqual(gateway.revoke(token), D(0))

    def test_premium_pricing_options_are_refused_before_the_host_gateway(self):
        # The catalog prices only base rates, so a premium tier or 1h cache writes
        # could bill past the reservation; the fake provider would charge 0.001.
        refused = [
            {"serviceTier": "priority"},
            {"serviceTier": "flex"},
            {"serviceTier": "auto"},
            {"cacheRetention": "long"},
            {"cacheRetention": "auto"},
        ]
        with self.local_gateway() as (endpoint, gateway):
            token = gateway.issue(D("1"), GRANTED)
            headers = {"Authorization": f"Bearer {token}"}
            for options in refused:
                with self.subTest(options=options):
                    status, _ = self.request(
                        endpoint,
                        "POST",
                        "/v1/pi/stream",
                        headers,
                        {"modelId": "test-provider/test-model", "options": options},
                    )
                    self.assertEqual(status, 403)
            self.assertEqual(gateway.revoke(token), D(0))

    def test_gateway_meters_and_clamps_stream_at_base_rates(self):
        with self.local_gateway() as (endpoint, gateway):
            token = gateway.issue(D("0.008"), GRANTED)
            previous = 4096
            for options in (
                {
                    "maxTokens": 4096,
                    "serviceTier": "default",
                    "cacheRetention": "short",
                },
                {},
            ):
                status, body = self.request(
                    endpoint,
                    "POST",
                    "/v1/pi/stream",
                    {"Authorization": f"Bearer {token}"},
                    {"modelId": "test-provider/test-model", "options": options},
                )
                self.assertEqual(status, 200)
                message = json.loads(body.removeprefix("data: "))["message"]
                forwarded = message["options"]
                limit = forwarded["maxTokens"]
                self.assertEqual(forwarded, options | {"maxTokens": limit})
                self.assertGreaterEqual(limit, 1024)
                self.assertLess(limit, previous)
                previous = limit
            self.assertEqual(gateway.revoke(token), D("0.002"))

    def test_gateway_rejects_undecodable_request_without_charging(self):
        with self.local_gateway() as (endpoint, gateway):
            token = gateway.issue(D("1"), GRANTED)
            depth = sys.getrecursionlimit() + 1
            bodies = ["[" * depth + "]" * depth]
            if digits := sys.get_int_max_str_digits():
                bodies.append('{"value":' + "9" * (digits + 1) + "}")
            for body in bodies:
                with self.subTest(prefix=body[:10]):
                    conn = UnixHTTPConnection(endpoint)
                    self.addCleanup(conn.close)
                    conn.request(
                        "POST",
                        "/v1/pi/stream",
                        body=body,
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(conn.getresponse().status, 400)
            self.assertEqual(gateway.revoke(token), D(0))

    def test_gateway_rejects_excessive_content_length(self):
        with self.local_gateway() as (endpoint, gateway):
            token = gateway.issue(D("1"), GRANTED)
            status, _ = self.request(
                endpoint,
                "POST",
                "/v1/pi/stream",
                {"Authorization": f"Bearer {token}", "Content-Length": str(1 << 66)},
            )
            self.assertEqual(status, 413)
            self.assertEqual(gateway.revoke(token), D(0))

    @staticmethod
    def request(endpoint, method, path, headers=None, body=None):
        conn = UnixHTTPConnection(endpoint)
        try:
            conn.request(
                method,
                path,
                body=None if body is None else json.dumps(body),
                headers=headers or {},
            )
            result = conn.getresponse()
            data = result.read()
            value = (
                data.decode()
                if result.headers.get_content_type() == "text/event-stream"
                else json.loads(data)
            )
            return result.status, value
        finally:
            conn.close()
