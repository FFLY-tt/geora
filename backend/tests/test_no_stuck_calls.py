"""
No call may stand still. A call has a hard limit for all of it (waiting for a place, every try, every wait, the reading), looking up
an address and getting the Google token have limits too, and a run that still makes no progress is given up by a watchdog and put back
in the queue without paying twice. The server that never answers is a real socket that accepts and stays silent.
"""

import socket
import threading
import time
import unittest
from datetime import timedelta
from unittest.mock import patch

import requests

from shared import outbound_http
from shared.config import OutboundSettings, Settings
from shared.outbound_http import AddressPolicy, OutboundClient
from tests import _jobs
from tests import test_tracking as tt
from tests._db import DatabaseTestCase
from tests.test_job_queue import BODY, FakeEngines
from tests.test_outbound_http import LOOPBACK, _settings
from worker import runner, tracking_runner, watchdog
from shared.db.repositories import tracking as repo


class SilentServer:
    """Accepts connections and never answers. Counts the connections."""

    def __enter__(self):
        self.socket = socket.socket()
        self.socket.bind((LOOPBACK, 0))
        self.socket.listen(50)
        self.port = self.socket.getsockname()[1]
        self.accepted: list[socket.socket] = []
        self._stop = False
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        return self

    def _loop(self):
        self.socket.settimeout(0.1)
        while not self._stop:
            try:
                connection, _ = self.socket.accept()
                self.accepted.append(connection)
            except OSError:
                continue

    def __exit__(self, *exc_info):
        self._stop = True
        self.thread.join(1)
        for connection in self.accepted:
            connection.close()
        self.socket.close()

    def url(self, path="/") -> str:
        return f"http://{LOOPBACK}:{self.port}{path}"


def client(**overrides) -> OutboundClient:
    return OutboundClient(_settings(**overrides), AddressPolicy(allow_addresses=frozenset({LOOPBACK})), jitter=lambda: 1.0)


class CallLimitTests(unittest.TestCase):
    def test_a_server_that_never_answers_is_given_up_inside_the_limit_of_the_whole_call(self):
        # Every try may take 5 seconds and there are 10 retries: without a limit for the whole call this would take a minute.
        with SilentServer() as server:
            started = time.monotonic()
            with self.assertRaises(requests.Timeout):
                client(read_timeout_seconds=5.0, total_timeout_seconds=5.0, max_retries=10, call_limit_seconds=1.5).post(server.url(), provider="web", json={})
            took = time.monotonic() - started
        self.assertLess(took, 3.0)
        self.assertGreaterEqual(took, 1.0)

    def test_the_limit_is_for_the_provider_and_counts_the_waits_between_tries(self):
        with SilentServer() as server:
            started = time.monotonic()
            with self.assertRaises(requests.Timeout):
                client(
                    read_timeout_seconds=0.3, total_timeout_seconds=0.3, max_retries=50, backoff_base_seconds=0.2, backoff_max_seconds=0.2,
                    deepseek_call_limit_seconds=1.2,
                ).post(server.url(), provider="deepseek", json={})
            self.assertLess(time.monotonic() - started, 2.5)

    def test_a_call_that_waits_for_a_place_does_not_wait_longer_than_its_limit(self):
        c = client(vertex_gemini_concurrency=1, vertex_gemini_call_limit_seconds=0.8, queue_wait_seconds=60.0)
        with SilentServer() as server:
            holder = threading.Thread(target=lambda: self._quiet(c, server), daemon=True)
            holder.start()
            time.sleep(0.2)
            started = time.monotonic()
            with self.assertRaises(requests.RequestException):
                c.post(server.url(), provider="vertex_gemini", json={})
            self.assertLess(time.monotonic() - started, 2.0)

    @staticmethod
    def _quiet(c, server):
        try:
            c.post(server.url(), provider="vertex_gemini", json={})
        except requests.RequestException:
            pass

    def test_a_looking_up_of_an_address_that_hangs_is_given_up(self):
        def hang(*args, **kwargs):
            time.sleep(3)
            return []

        with patch.object(outbound_http.socket, "getaddrinfo", hang), patch.object(
            outbound_http, "settings", Settings(perplexity_api_key=None, deepseek_api_key=None, outbound=OutboundSettings(dns_timeout_seconds=0.3))
        ):
            started = time.monotonic()
            with self.assertRaises(OSError):
                outbound_http._system_resolver("example.com", 443)
            self.assertLess(time.monotonic() - started, 1.5)

    def test_a_hanging_address_lookup_ends_the_call_as_a_connection_error(self):
        def resolver(host, port):
            raise OSError("The address was not found in time")

        c = OutboundClient(_settings(max_retries=1), AddressPolicy(resolver=resolver), jitter=lambda: 1.0)
        with self.assertRaises(requests.ConnectionError):
            c.get("http://example.invalid/")


class TokenTests(unittest.TestCase):
    def test_a_login_that_does_not_answer_gives_up_as_a_timeout_and_not_as_a_refused_login(self):
        from shared.providers import core

        class Slow:
            valid = False
            token = "x"

            def refresh(self, request):
                time.sleep(3)

        with patch.object(core, "_VERTEX_TOKEN_TOTAL_SECONDS", 0.3), patch.object(core, "_vertex_credentials", Slow()):
            started = time.monotonic()
            with self.assertRaises(requests.Timeout):
                core._vertex_token()
            self.assertLess(time.monotonic() - started, 1.5)

    def test_a_network_that_is_down_is_a_connection_error_and_a_refused_login_stays_a_refusal(self):
        import google.auth.exceptions as google_errors

        from shared.providers import core

        class Down:
            valid = False

            def refresh(self, request):
                raise google_errors.TransportError("no network")

        class Refused:
            valid = False

            def refresh(self, request):
                raise google_errors.RefreshError("bad grant")

        with patch.object(core, "_vertex_credentials", Down()):
            with self.assertRaises(requests.ConnectionError):
                core._vertex_token()
        with patch.object(core, "_vertex_credentials", Refused()):
            with self.assertRaises(core.ProviderAuthError):
                core._vertex_token()

    def test_a_good_token_is_returned(self):
        from shared.providers import core

        class Fine:
            valid = True
            token = "abc"

        with patch.object(core, "_vertex_credentials", Fine()):
            self.assertEqual(core._vertex_token(), "abc")


class WatchdogTests(unittest.TestCase):
    def test_a_run_that_finishes_is_returned_and_a_failure_is_raised_as_it_is(self):
        self.assertEqual(watchdog.run_watched(lambda: 7, "r-ok", 5.0), 7)
        with self.assertRaises(ZeroDivisionError):
            watchdog.run_watched(lambda: 1 / 0, "r-bad", 5.0)

    def test_a_run_with_no_progress_is_called_stalled_and_says_what_it_was_waiting_for(self):
        release = threading.Event()

        def work():
            outbound_http.touch("r-stuck", "vertex_gemini aiplatform.googleapis.com")
            release.wait(10)

        try:
            with self.assertRaises(watchdog.Stalled) as caught:
                watchdog.run_watched(work, "r-stuck", 0.4)
        finally:
            release.set()
        self.assertIn("vertex_gemini", str(caught.exception))
        self.assertIn("r-stuck", str(caught.exception))

    def test_a_slow_run_that_keeps_finishing_things_is_not_stalled(self):
        def work():
            for _ in range(8):
                time.sleep(0.1)
                outbound_http.touch("r-slow", "answer")
            return "done"

        self.assertEqual(watchdog.run_watched(work, "r-slow", 0.4), "done")

    def test_calls_in_flight_are_counted_for_the_message(self):
        release = threading.Event()

        def work():
            outbound_http._flight("r-open", 2)
            release.wait(10)

        try:
            with self.assertRaises(watchdog.Stalled) as caught:
                watchdog.run_watched(work, "r-open", 0.3)
        finally:
            release.set()
        self.assertEqual(caught.exception.in_flight, 2)


class RoundWatchdogTests(tt.TrackingCase):
    def setUp(self):
        super().setUp()
        self.set = self.approved()
        self.stop = threading.Event()
        patcher = patch.object(
            tracking_runner, "settings", Settings(perplexity_api_key=None, deepseek_api_key=None, tracking_round_stall_seconds=0.5)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        patch_delay = patch.object(tracking_runner, "RETRY_DELAY", timedelta(0))
        patch_delay.start()
        self.addCleanup(patch_delay.stop)

    def test_a_round_that_stands_still_goes_back_in_the_queue_and_the_next_try_asks_only_for_what_is_missing(self):
        repo.start_round(self.workspace_id, self.set["id"], "baseline", 1, "vertex_gemini")
        row = repo.claim_next("w1")
        release = threading.Event()
        first = tt.FakeAnswers(hit=lambda q: False)

        def sometimes_stuck(query, company, category):
            # Ten questions never come back. The others answer.
            if query in stuck:
                release.wait(20)
                return {"status": "error"}
            return first(query, company, category)

        stuck = {q["text"] for q in self.set["questions"][20:] if q["text"].strip()}
        try:
            self.assertEqual(tracking_runner.process(row, "w1", self.stop, 60, ask=sometimes_stuck), "retry")
        finally:
            release.set()
        found = repo.get_round(row["id"])
        self.assertEqual((found["status"], found["attempts"]), ("queued", 1))
        stored = len(repo.answers_of(row["id"]))
        self.assertGreater(stored, 0)
        # The next try. Only the missing answers are asked, and the ones that are stored are not asked (nor paid) again.
        second = tt.FakeAnswers(hit=lambda q: False)
        row2 = repo.claim_next("w1")
        self.assertEqual(tracking_runner.process(row2, "w1", self.stop, 60, ask=second), "done")
        self.assertEqual(len(second.calls), 87 - stored)
        self.assertEqual(len(repo.answers_of(row["id"])), 87)

    def test_a_round_that_stands_still_every_time_ends_as_failed_after_its_tries(self):
        repo.start_round(self.workspace_id, self.set["id"], "baseline", 1, "vertex_gemini")
        release = threading.Event()
        outcomes = []
        try:
            for _ in range(3):
                row = repo.claim_next("w1")
                outcomes.append(tracking_runner.process(row, "w1", self.stop, 60, ask=lambda q, c, k: release.wait(20)))
        finally:
            release.set()
        self.assertEqual(outcomes, ["retry", "retry", "failed"])
        self.assertEqual(repo.get_round(row["id"])["status"], "failed")


class DiagnosisWatchdogTests(DatabaseTestCase):
    def test_a_diagnosis_that_stands_still_goes_back_in_the_queue_and_is_not_paid_for_twice(self):
        release = threading.Event()
        quick = Settings(perplexity_api_key=None, deepseek_api_key=None, diagnosis_stall_seconds=0.5)
        with FakeEngines() as fake, patch.object(runner, "settings", quick):
            fake.hooks["technical"] = lambda: release.wait(20)
            _, started = _jobs.start(BODY)
            try:
                outcome = runner.run_once("w", _jobs.NO_STOP, heartbeat_seconds=60)
            finally:
                release.set()
            self.assertEqual(outcome, "retry")
            self.assertEqual(fake.calls["answers"], 1)
            # The second try finishes with the stored steps: the paid answers are not asked again.
            fake.hooks.pop("technical")
            body = _jobs.work_until_finished(started["id"])
        self.assertEqual(body["status"], "done")
        self.assertEqual(fake.calls["answers"], 1)


if __name__ == "__main__":
    unittest.main()
