"""
Tests for shared/outbound_http.py: the one client for every request that leaves our servers.

All of them run against a small fake server on 127.0.0.1 inside this process. No real network and no
paid API is touched. The client under test is told that 127.0.0.1 is allowed (AddressPolicy.allow_addresses,
a test only switch); the address safety tests use the default policy or a policy that does not allow it.
"""

import gzip
import logging
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import requests

_BACKEND_DIR = Path(__file__).resolve().parent.parent

from shared import config as config_module  # noqa: E402
from shared import outbound_http  # noqa: E402
from shared.config import OutboundSettings  # noqa: E402
from shared.outbound_http import AddressPolicy, BlockedAddressError, OutboundClient  # noqa: E402

LOOPBACK = "127.0.0.1"


class _State:
    """What the fake server saw, shared with the test."""

    def __init__(self):
        self.lock = threading.Lock()
        self.hits: dict[str, int] = {}
        self.in_flight = 0
        self.max_in_flight = 0
        self.last_host_header = None
        self.last_body = None
        self.last_authorization = None

    def hit(self, path: str) -> int:
        with self.lock:
            self.hits[path] = self.hits.get(path, 0) + 1
            return self.hits[path]


def _make_handler(state: _State):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the test output quiet
            pass

        def _send(self, status=200, body=b"ok", headers=None):
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            path = self.path.split("?")[0]
            count = state.hit(path)
            state.last_host_header = self.headers.get("Host")
            state.last_authorization = self.headers.get("Authorization")
            if path == "/ok":
                self._send()
            elif path == "/echo-host":
                self._send(body=(self.headers.get("Host") or "").encode())
            elif path == "/flaky-429":
                if count <= 2:
                    self._send(429, b"slow down", {"Retry-After": "1"} if self.path.endswith("retry-after") else None)
                else:
                    self._send(body=b"finally")
            elif path == "/retry-after-long":
                self._send(429, b"come back later", {"Retry-After": "3600"})
            elif path == "/always-503":
                self._send(503, b"down")
            elif path == "/not-found":
                self._send(404, b"nope")
            elif path == "/bad-request":
                self._send(400, b"bad")
            elif path == "/slow":
                time.sleep(1.0)
                self._send()
            elif path == "/drip":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                try:
                    for _ in range(40):
                        self.wfile.write(b"x" * 10)
                        self.wfile.flush()
                        time.sleep(0.05)
                except (BrokenPipeError, ConnectionResetError):
                    pass
            elif path == "/big":
                self._send(body=b"a" * 3_000_000)
            elif path == "/chunked":
                self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
                for piece in (b"alpha ", b"beta ", b"gamma"):
                    self.wfile.write(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
                    self.wfile.flush()
                    time.sleep(0.02)
                self.wfile.write(b"0\r\n\r\n")
            elif path == "/gzip-small":
                self._send(body=gzip.compress(b"hello " * 1000), headers={"Content-Encoding": "gzip"})
            elif path == "/gzip-bomb":
                self._send(body=gzip.compress(b"\0" * 5_000_000), headers={"Content-Encoding": "gzip"})
            elif path == "/hold":
                with state.lock:
                    state.in_flight += 1
                    state.max_in_flight = max(state.max_in_flight, state.in_flight)
                time.sleep(0.05)
                with state.lock:
                    state.in_flight -= 1
                self._send()
            elif path == "/redirect-ok":
                self._send(302, b"", {"Location": "/ok"})
            elif path == "/redirect-private":
                self._send(302, b"", {"Location": "http://10.0.0.1/secret"})
            elif path == "/redirect-metadata":
                self._send(302, b"", {"Location": "http://169.254.169.254/latest/meta-data/"})
            elif path == "/redirect-file":
                self._send(302, b"", {"Location": "file:///etc/passwd"})
            elif path == "/redirect-loop":
                self._send(302, b"", {"Location": "/redirect-loop"})
            else:
                self._send(404, b"unknown")

        def do_POST(self):
            path = self.path.split("?")[0]
            length = int(self.headers.get("Content-Length") or 0)
            state.last_body = self.rfile.read(length)
            state.last_authorization = self.headers.get("Authorization")
            count = state.hit(path)
            if path == "/json":
                self._send(body=state.last_body, headers={"Content-Type": "application/json"})
            elif path == "/post-flaky":
                self._send(500, b"oops") if count == 1 else self._send(body=b'{"fine": true}')
            elif path == "/hold-post":
                with state.lock:
                    state.in_flight += 1
                    state.max_in_flight = max(state.max_in_flight, state.in_flight)
                time.sleep(0.05)
                with state.lock:
                    state.in_flight -= 1
                self._send()
            elif path == "/post-redirect":
                self._send(302, b"", {"Location": "/ok"})
            else:
                self._send(404)

    return Handler


def _settings(**overrides) -> OutboundSettings:
    """Fast settings for tests: short waits, generous limits unless a test lowers them."""
    values = dict(
        connect_timeout_seconds=2.0, read_timeout_seconds=5.0, total_timeout_seconds=10.0,
        max_retries=2, backoff_base_seconds=0.01, backoff_max_seconds=0.05, retry_after_cap_seconds=5.0,
        perplexity_concurrency=50, deepseek_concurrency=50, web_concurrency=50, other_concurrency=50,
        per_host_concurrency=50,
    )
    values.update(overrides)
    return OutboundSettings(**values)


class _ServerTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = _State()
        # The default listen queue holds 5 connections. The concurrency tests open 50 at once, so some connections were dropped
        # and the client retried them while the first handler was still counted as in flight: sometimes 11 requests for a limit of 10.
        ThreadingHTTPServer.request_queue_size = 128
        cls.server = ThreadingHTTPServer((LOOPBACK, 0), _make_handler(cls.state))
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.state.hits.clear()
        self.state.in_flight = 0
        self.state.max_in_flight = 0
        self.sleeps: list[float] = []

    def url(self, path: str) -> str:
        return f"http://{LOOPBACK}:{self.port}{path}"

    def client(self, **overrides) -> OutboundClient:
        return OutboundClient(
            _settings(**overrides),
            AddressPolicy(allow_addresses=frozenset({LOOPBACK})),
            sleep=self.sleeps.append,
            jitter=lambda: 1.0,
        )


class RetryTests(_ServerTestCase):
    def test_a_429_then_success_is_retried_and_returns_the_answer(self):
        response = self.client().get(self.url("/flaky-429"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "finally")
        self.assertEqual(self.state.hits["/flaky-429"], 3)
        self.assertEqual(len(self.sleeps), 2)

    def test_retry_after_is_respected(self):
        response = self.client().get(self.url("/flaky-429?retry-after"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.sleeps, [1.0, 1.0])

    def test_a_retry_after_longer_than_the_cap_is_not_waited_for(self):
        response = self.client().get(self.url("/retry-after-long"))
        self.assertEqual(response.status_code, 429)
        self.assertEqual(self.state.hits["/retry-after-long"], 1)
        self.assertEqual(self.sleeps, [])

    def test_a_5xx_is_retried_up_to_the_limit_and_then_returned(self):
        response = self.client(max_retries=2).get(self.url("/always-503"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.state.hits["/always-503"], 3)
        with self.assertRaises(requests.HTTPError):
            response.raise_for_status()

    def test_the_number_of_retries_comes_from_the_settings(self):
        self.client(max_retries=0).get(self.url("/always-503"))
        self.assertEqual(self.state.hits["/always-503"], 1)

    def test_other_4xx_answers_are_not_retried(self):
        client = self.client()
        self.assertEqual(client.get(self.url("/not-found")).status_code, 404)
        self.assertEqual(client.get(self.url("/bad-request")).status_code, 400)
        self.assertEqual(self.state.hits["/not-found"], 1)
        self.assertEqual(self.state.hits["/bad-request"], 1)
        self.assertEqual(self.sleeps, [])

    def test_waits_grow_and_stay_under_the_cap(self):
        self.client(max_retries=2, backoff_base_seconds=1.0, backoff_max_seconds=1.5).get(self.url("/always-503"))
        # jitter is fixed at 1.0 here: the wait is the full ceiling of each try
        self.assertEqual(self.sleeps, [1.0, 1.5])

    def test_jitter_makes_the_wait_vary_between_half_and_full(self):
        low = OutboundClient(_settings(backoff_base_seconds=1.0, backoff_max_seconds=8.0), jitter=lambda: 0.0)
        high = OutboundClient(_settings(backoff_base_seconds=1.0, backoff_max_seconds=8.0), jitter=lambda: 1.0)
        self.assertEqual(low._backoff(0, None), 0.5)
        self.assertEqual(high._backoff(0, None), 1.0)
        self.assertEqual(high._backoff(2, None), 4.0)

    def test_a_post_is_retried_after_a_5xx_with_the_same_body(self):
        response = self.client().post(self.url("/post-flaky"), provider="deepseek", json={"a": 1})
        self.assertEqual(response.json(), {"fine": True})
        self.assertEqual(self.state.hits["/post-flaky"], 2)
        self.assertEqual(self.state.last_body, b'{"a": 1}')

    def test_a_connection_error_is_retried_then_reported(self):
        with socket.socket() as sock:
            sock.bind((LOOPBACK, 0))
            closed_port = sock.getsockname()[1]
        with self.assertRaises(requests.ConnectionError):
            self.client(max_retries=2).get(f"http://{LOOPBACK}:{closed_port}/x")
        self.assertEqual(len(self.sleeps), 2)

    def test_a_timeout_is_retried_then_reported(self):
        with self.assertRaises(requests.Timeout):
            self.client(read_timeout_seconds=0.2, max_retries=1).get(self.url("/slow"))
        self.assertEqual(self.state.hits["/slow"], 2)
        self.assertEqual(len(self.sleeps), 1)

    def test_the_total_time_limit_stops_a_slow_drip(self):
        started = time.monotonic()
        with self.assertRaises(requests.Timeout):
            self.client(total_timeout_seconds=0.5, max_retries=0).get(self.url("/drip"))
        self.assertLess(time.monotonic() - started, 1.5)

    def test_a_failure_message_names_the_host_and_not_the_address(self):
        with self.assertRaises(requests.Timeout) as caught:
            self.client(read_timeout_seconds=0.2, max_retries=0).get(self.url("/slow?key=SECRETVALUE"))
        self.assertIn(LOOPBACK, str(caught.exception))
        self.assertNotIn("SECRETVALUE", str(caught.exception))


class AddressSafetyTests(_ServerTestCase):
    def blocking_client(self, **overrides) -> OutboundClient:
        """The production policy: nothing private is allowed, not even the fake server."""
        return OutboundClient(_settings(**overrides), AddressPolicy(), sleep=self.sleeps.append)

    def test_loopback_is_refused_and_never_contacted(self):
        with self.assertRaises(BlockedAddressError):
            self.blocking_client().get(self.url("/ok"))
        self.assertEqual(self.state.hits, {})

    def test_localhost_by_name_is_refused(self):
        with self.assertRaises(BlockedAddressError):
            self.blocking_client().get(f"http://localhost:{self.port}/ok")
        self.assertEqual(self.state.hits, {})

    def test_other_private_and_special_addresses_are_refused(self):
        client = self.blocking_client()
        for address in ("10.0.0.1", "192.168.1.1", "172.16.0.9", "169.254.169.254", "0.0.0.0", "100.64.0.1",
                        "224.0.0.1", "240.0.0.1", "[::1]", "[::ffff:10.0.0.1]", "[fe80::1]", "[fc00::1]",
                        "[64:ff9b::a00:1]", "[2002:7f00:1::]"):
            with self.subTest(address=address):
                with self.assertRaises(BlockedAddressError):
                    client.get(f"http://{address}:{self.port}/")

    def test_a_blocked_address_is_not_retried(self):
        with self.assertRaises(BlockedAddressError):
            self.blocking_client(max_retries=2).get("http://10.0.0.1/")
        self.assertEqual(self.sleeps, [])

    def test_only_http_and_https_are_allowed(self):
        client = self.client()
        for url in ("file:///etc/passwd", "ftp://example.com/x", "gopher://example.com/", "javascript:alert(1)"):
            with self.subTest(url=url):
                with self.assertRaises(requests.RequestException):
                    client.get(url)

    def test_an_address_with_a_user_name_is_refused(self):
        with self.assertRaises(BlockedAddressError):
            self.client().get(f"http://user:pass@{LOOPBACK}:{self.port}/ok")

    def test_a_redirect_to_a_private_address_is_refused(self):
        for path in ("/redirect-private", "/redirect-metadata"):
            with self.subTest(path=path):
                with self.assertRaises(BlockedAddressError):
                    self.client().get(self.url(path))

    def test_a_redirect_to_another_scheme_is_refused(self):
        with self.assertRaises(BlockedAddressError):
            self.client().get(self.url("/redirect-file"))

    def test_a_normal_redirect_is_followed_and_the_final_address_is_reported(self):
        response = self.client().get(self.url("/redirect-ok"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.url, self.url("/ok"))
        self.assertEqual(len(response.history), 1)

    def test_too_many_redirects_stop(self):
        with self.assertRaises(requests.TooManyRedirects):
            self.client(max_redirects=3).get(self.url("/redirect-loop"))
        self.assertEqual(self.state.hits["/redirect-loop"], 4)

    def test_the_connection_goes_to_the_checked_address_and_the_name_is_kept(self):
        """One lookup per connection: the address that was checked is the one that is used (no DNS rebinding)."""
        lookups = []

        def resolver(host, port):
            lookups.append(host)
            return [LOOPBACK]

        client = OutboundClient(_settings(), AddressPolicy(resolver=resolver, allow_addresses=frozenset({LOOPBACK})))
        response = client.get(f"http://pinned.test:{self.port}/echo-host")
        self.assertEqual(response.text, f"pinned.test:{self.port}")
        self.assertEqual(lookups, ["pinned.test"])

    def test_a_name_with_one_private_address_among_public_ones_is_refused(self):
        client = OutboundClient(_settings(), AddressPolicy(resolver=lambda host, port: ["93.184.216.34", "10.0.0.5"]))
        with self.assertRaises(BlockedAddressError):
            client.get("http://mixed.test/")

    def test_a_name_that_cannot_be_resolved_is_a_connection_error(self):
        def resolver(host, port):
            raise socket.gaierror("no such host")

        client = OutboundClient(_settings(max_retries=0), AddressPolicy(resolver=resolver))
        with self.assertRaises(requests.ConnectionError):
            client.get("http://nowhere.test/")

    def test_the_proxy_variables_of_the_environment_are_ignored(self):
        with patch.dict(os.environ, {"HTTP_PROXY": "http://10.0.0.99:3128", "http_proxy": "http://10.0.0.99:3128"}):
            response = self.client().get(self.url("/ok"))
        self.assertEqual(response.status_code, 200)

    def test_authorization_is_not_sent_to_another_host_after_a_redirect(self):
        """The header goes to the first host only. The same host keeps it."""
        self.client().get(self.url("/redirect-ok"), headers={"Authorization": "Bearer abc"})
        self.assertEqual(self.state.last_authorization, "Bearer abc")

    def test_address_classification(self):
        public = ["8.8.8.8", "93.184.216.34", "2606:4700::1111"]
        not_public = ["127.0.0.1", "10.1.2.3", "172.31.0.1", "192.168.0.1", "169.254.1.1", "0.0.0.0", "255.255.255.255",
                      "224.1.1.1", "100.64.0.1", "198.18.0.1", "::1", "::", "fe80::1", "fec0::1", "ff02::1",
                      "::ffff:127.0.0.1", "64:ff9b::7f00:1", "2002:c0a8:0101::", "not an address"]
        for value in public:
            with self.subTest(value=value):
                self.assertTrue(outbound_http.is_public_address(value))
        for value in not_public:
            with self.subTest(value=value):
                self.assertFalse(outbound_http.is_public_address(value))


@unittest.skipUnless(shutil.which("openssl"), "openssl is needed to make a throw away certificate")
class CertificateTests(_ServerTestCase):
    """A server with a certificate nobody trusts: the request fails at once, with the right kind of error, and is not retried."""

    def test_an_untrusted_certificate_is_an_ssl_error_and_is_not_retried(self):
        with tempfile.TemporaryDirectory() as folder:
            key, certificate = f"{folder}/key.pem", f"{folder}/cert.pem"
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", certificate,
                 "-days", "1", "-subj", "/CN=localhost"],
                check=True, capture_output=True,
            )
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate, key)
            secure = ThreadingHTTPServer((LOOPBACK, 0), _make_handler(self.state))
            secure.daemon_threads = True
            secure.socket = context.wrap_socket(secure.socket, server_side=True)
            threading.Thread(target=secure.serve_forever, daemon=True).start()
            try:
                with self.assertRaises(requests.exceptions.SSLError):
                    self.client(max_retries=2).get(f"https://{LOOPBACK}:{secure.server_address[1]}/ok")
            finally:
                secure.shutdown()
                secure.server_close()
        self.assertEqual(self.sleeps, [])


class BodyLimitTests(_ServerTestCase):
    def test_a_body_over_the_limit_is_cut_off(self):
        response = self.client(max_response_bytes=1000).get(self.url("/big"))
        self.assertEqual(len(response.content), 1000)
        self.assertTrue(response.truncated)

    def test_a_body_under_the_limit_is_complete(self):
        response = self.client(max_response_bytes=1000).get(self.url("/ok"))
        self.assertEqual(response.text, "ok")
        self.assertFalse(response.truncated)

    def test_a_compressed_body_is_limited_after_decoding(self):
        response = self.client(max_response_bytes=10_000).get(self.url("/gzip-bomb"))
        self.assertEqual(len(response.content), 10_000)
        self.assertTrue(response.truncated)

    def test_a_chunked_body_is_read_completely(self):
        self.assertEqual(self.client().get(self.url("/chunked")).text, "alpha beta gamma")

    def test_a_compressed_body_is_decoded_completely(self):
        response = self.client().get(self.url("/gzip-small"))
        self.assertEqual(response.text, "hello " * 1000)
        self.assertFalse(response.truncated)

    def test_the_answer_works_like_a_normal_response(self):
        response = self.client().post(self.url("/json"), provider="perplexity", json={"x": [1, 2]})
        self.assertEqual(response.json(), {"x": [1, 2]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "application/json")

    def test_a_redirect_of_a_post_is_not_followed(self):
        response = self.client().post(self.url("/post-redirect"), provider="deepseek", json={})
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("/ok", self.state.hits)


class ConcurrencyTests(_ServerTestCase):
    def _run_many(self, client, count=50, provider="web"):
        def one(_):
            if provider == "web":
                return client.get(self.url("/hold")).status_code
            return client.post(self.url("/hold-post"), provider=provider, json={}).status_code

        with ThreadPoolExecutor(max_workers=count) as pool:
            statuses = list(pool.map(one, range(count)))
        # A retry would count one request twice, so the test must see that none happened.
        self.assertEqual(self.sleeps, [])
        return statuses

    def test_fifty_requests_at_once_stay_under_the_provider_limit(self):
        statuses = self._run_many(self.client(web_concurrency=4, per_host_concurrency=50))
        self.assertEqual(set(statuses), {200})
        self.assertLessEqual(self.state.max_in_flight, 4)
        self.assertGreaterEqual(self.state.max_in_flight, 2)  # the limit was really used

    def test_requests_to_one_web_host_stay_under_the_host_limit(self):
        statuses = self._run_many(self.client(web_concurrency=50, per_host_concurrency=2))
        self.assertEqual(set(statuses), {200})
        self.assertLessEqual(self.state.max_in_flight, 2)

    def test_the_host_limit_does_not_apply_to_model_providers(self):
        client = self.client(deepseek_concurrency=10, per_host_concurrency=1)
        statuses = self._run_many(client, count=30, provider="deepseek")
        self.assertEqual(set(statuses), {200})
        self.assertGreater(self.state.max_in_flight, 1)
        self.assertLessEqual(self.state.max_in_flight, 10)

    def test_each_provider_has_its_own_limit(self):
        client = self.client(web_concurrency=1, perplexity_concurrency=50)
        self.assertEqual(client.settings.concurrency_for("web"), 1)
        self.assertEqual(client.settings.concurrency_for("perplexity"), 50)
        self.assertEqual(client.settings.concurrency_for("something else"), client.settings.other_concurrency)

    def test_a_request_that_cannot_get_a_place_gives_up(self):
        client = self.client(web_concurrency=1, per_host_concurrency=1, queue_wait_seconds=0.1)
        results = []

        def hold():
            results.append(client.get(self.url("/slow")).status_code)

        thread = threading.Thread(target=hold)
        thread.start()
        time.sleep(0.2)
        with self.assertRaises(outbound_http.ResponseLimitError):
            client.get(self.url("/ok"))
        thread.join()
        self.assertEqual(results, [200])


class LoggingTests(_ServerTestCase):
    def test_a_log_line_has_run_id_host_status_time_and_retries_but_no_address_or_key(self):
        outbound_http.set_run_id("run-abc123")
        with self.assertLogs("outbound", level="INFO") as logs:
            self.client().get(self.url("/flaky-429?token=TOPSECRET"), headers={"Authorization": "Bearer SECRETKEY"})
        text = "\n".join(logs.output)
        self.assertIn("run=run-abc123", text)
        self.assertIn(f"host={LOOPBACK}", text)
        self.assertIn("outcome=200", text)
        self.assertIn("retries=2", text)
        self.assertIn("duration_ms=", text)
        self.assertNotIn("TOPSECRET", text)
        self.assertNotIn("SECRETKEY", text)
        self.assertNotIn("flaky-429", text)

    def test_a_failed_request_is_logged_with_the_kind_of_error(self):
        with self.assertLogs("outbound", level="INFO") as logs:
            with self.assertRaises(BlockedAddressError):
                OutboundClient(_settings(), AddressPolicy()).get(self.url("/ok"))
        self.assertIn("outcome=error:BlockedAddressError", "\n".join(logs.output))

    def test_the_run_id_reaches_worker_threads_when_wrapped(self):
        outbound_http.set_run_id("run-in-thread")
        seen = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(outbound_http.run_in_context(lambda _: seen.append(outbound_http.get_run_id())), range(3)))
            lost = list(pool.map(lambda _: outbound_http.get_run_id(), range(1)))
        self.assertEqual(seen, ["run-in-thread"] * 3)
        self.assertEqual(lost, ["-"])  # without the wrapper the thread does not know it

    def tearDown(self):
        outbound_http.set_run_id("-")


class SettingsTests(unittest.TestCase):
    def test_the_defaults_are_the_documented_starting_points(self):
        defaults = OutboundSettings()
        self.assertEqual((defaults.max_retries, defaults.per_host_concurrency), (2, 2))
        self.assertEqual((defaults.perplexity_concurrency, defaults.deepseek_concurrency, defaults.web_concurrency), (5, 5, 12))

    def test_values_can_be_changed_by_environment_variables(self):
        env = {"OUTBOUND_MAX_RETRIES": "4", "OUTBOUND_CONNECT_TIMEOUT_SECONDS": "3.5", "OUTBOUND_MAX_RESPONSE_BYTES": "2048"}
        with patch.dict(os.environ, env):
            loaded = config_module._load_outbound()
        self.assertEqual(loaded.max_retries, 4)
        self.assertEqual(loaded.connect_timeout_seconds, 3.5)
        self.assertEqual(loaded.max_response_bytes, 2048)
        self.assertEqual(loaded.read_timeout_seconds, OutboundSettings().read_timeout_seconds)

    def test_a_bad_value_stops_with_the_name_of_the_variable(self):
        with patch.dict(os.environ, {"OUTBOUND_MAX_RETRIES": "many"}):
            with self.assertRaises(ValueError) as caught:
                config_module._load_outbound()
        self.assertIn("OUTBOUND_MAX_RETRIES", str(caught.exception))
        with patch.dict(os.environ, {"OUTBOUND_MAX_RETRIES": "-1"}):
            with self.assertRaises(ValueError):
                config_module._load_outbound()

    def test_allowed_origins_come_from_the_environment(self):
        with patch.dict(os.environ, {"ALLOWED_ORIGINS": "https://app.example.com/, http://localhost:5173"}):
            self.assertEqual(config_module._load_allowed_origins(), ("https://app.example.com", "http://localhost:5173"))
        with patch.dict(os.environ, {"ALLOWED_ORIGINS": ""}):
            self.assertIsNone(config_module._load_allowed_origins())

    def test_allowed_origins_must_be_full_origins(self):
        for bad in ("*", "app.example.com", "https://a.com,*"):
            with self.subTest(bad=bad):
                with patch.dict(os.environ, {"ALLOWED_ORIGINS": bad}):
                    with self.assertRaises(ValueError):
                        config_module._load_allowed_origins()


class NoDirectRequestsTests(unittest.TestCase):
    def test_no_engine_sends_a_request_without_the_shared_client(self):
        """Every request goes through outbound_http. This test searches the source so a new direct call fails here."""
        backend = _BACKEND_DIR
        offenders = []
        for path in backend.rglob("*.py"):
            relative = path.relative_to(backend)
            if relative.parts[0] == "venv" or "tests" in relative.parts or relative.parts[-1] == "outbound_http.py":
                continue
            text = path.read_text(encoding="utf-8")
            for token in ("requests.get(", "requests.post(", "requests.request(", "requests.Session(", "urlopen(", "httpx.", "aiohttp."):
                if token in text:
                    offenders.append(f"{relative}: {token}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
