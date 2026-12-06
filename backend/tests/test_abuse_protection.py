"""
Protection against abuse and runaway cost (T4.2): Turnstile, the budget of the day, the places per IP (kept as a hash), the limit for
emails, and the daily number of calls of a provider. Cloudflare and the model services are fakes. Needs the test database.
"""

import json
import os
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch

import requests
from pydantic import SecretStr
from sqlalchemy import select, text

from api import abuse
from api import main as api_main
from shared import outbound_http, providers
from shared import config as config_module
from shared._text_format import find_banned_formatting
from shared.config import Settings
from shared.db.models import ApiCallLog, DiagnosisJob, UsageCounter
from shared.db.repositories import usage
from shared.db.session import session_scope
from tests import _jobs
from tests._asgi import call
from tests._db import DatabaseTestCase
from tests.test_job_queue import BODY, FakeEngines
from tests.test_providers import FakeProviders, _chat, _reply


def settings_with(**over) -> Settings:
    return replace(abuse.settings, **over)


class Cloudflare:
    """A fake Turnstile: `answers` are the replies in order, or exceptions to raise."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def __call__(self, url, *, provider, headers=None, json=None, retry_429=True):
        self.sent.append({"url": url, "provider": provider, "json": json})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def verdict(success, status=200, codes=()):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps({"success": success, "error-codes": list(codes)}).encode()
    return response


def jobs_count() -> int:
    with session_scope() as session:
        return len(session.scalars(select(DiagnosisJob)).all())


def post(body, ip="203.0.113.7", headers=None):
    """POST /api/diagnoses as the visitor with this IP (the fake test client has one fixed address, so it is replaced)."""
    with patch.object(abuse, "client_ip", return_value=ip):
        status, _, payload = call(api_main.app, "POST", "/api/diagnoses", body, headers)
    return status, payload


class TurnstileTests(DatabaseTestCase):
    def keyed(self, cloudflare):
        patches = [
            patch.object(abuse, "settings", settings_with(turnstile_secret_key=SecretStr("real-secret"), turnstile_site_key="site")),
            patch.object(outbound_http, "post", cloudflare),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_a_good_token_lets_the_request_through_and_cloudflare_gets_the_secret_the_token_and_the_ip(self):
        cloudflare = Cloudflare(verdict(True))
        self.keyed(cloudflare)
        with FakeEngines():
            status, body = post({**BODY, "turnstile_token": "good"})
        self.assertEqual(status, 202)
        sent = cloudflare.sent[0]
        self.assertEqual((sent["provider"], sent["url"]), ("turnstile", abuse.TURNSTILE_URL))
        self.assertEqual(sent["json"], {"secret": "real-secret", "response": "good", "remoteip": "203.0.113.7"})

    def test_a_missing_or_refused_token_is_refused_with_no_job(self):
        cloudflare = Cloudflare(verdict(False, codes=["invalid-input-response"]))
        self.keyed(cloudflare)
        status, body = post(BODY)  # no token: Cloudflare is not even asked
        self.assertEqual((status, body["detail"]), (403, abuse.NO_TOKEN_MESSAGE))
        self.assertEqual(cloudflare.sent, [])
        status, body = post({**BODY, "turnstile_token": "bad"})
        self.assertEqual((status, body["detail"]), (403, abuse.NO_TOKEN_MESSAGE))
        self.assertEqual(jobs_count(), 0)
        self.assertEqual(usage.used(abuse.SCOPE_FREE, abuse.ip_key("203.0.113.7")), 0)

    def test_cloudflare_being_down_refuses_the_request_and_never_lets_it_through(self):
        for failure in (requests.ConnectionError("down"), requests.Timeout("slow"), verdict(True, status=500)):
            self.keyed(Cloudflare(failure))
            status, body = post({**BODY, "turnstile_token": "t"})
            self.assertEqual((status, body["detail"]), (503, abuse.CHECK_DOWN_MESSAGE))
        self.assertEqual(jobs_count(), 0)

    def test_no_secret_key_skips_the_check_in_development(self):
        with FakeEngines():
            status, _ = post(BODY)
        self.assertEqual(status, 202)

    def test_a_stored_result_is_returned_without_any_token(self):
        with FakeEngines():
            _jobs.diagnose(BODY)
        cloudflare = Cloudflare()
        self.keyed(cloudflare)
        status, body = post(BODY)
        self.assertEqual((status, body["status"]), (200, "done"))
        self.assertEqual(cloudflare.sent, [])


class BudgetTests(DatabaseTestCase):
    def spend(self, diagnosis_id, dollars, at=None):
        with session_scope() as session:
            row = ApiCallLog(diagnosis_id=diagnosis_id, provider="perplexity", status="ok", cost_usd=Decimal(dollars))
            if at:
                row.created_at = at
            session.add(row)

    def a_job(self):
        with FakeEngines():
            _, started = _jobs.start(BODY)
        return started["id"]

    def test_the_spend_of_free_diagnoses_today_is_read_from_the_call_records(self):
        job_id = self.a_job()
        self.spend(job_id, "1.25")
        self.spend(job_id, "0.75")
        self.spend("not-a-free-diagnosis", "9")  # a call of something else (a round, a draft) is not counted
        self.spend(job_id, "4", at=datetime(2020, 1, 1, tzinfo=timezone.utc))  # another day
        self.assertEqual(usage.free_spend_today(), Decimal("2.0"))

    def test_running_diagnoses_count_at_the_average_cost_of_the_last_finished_ones(self):
        # No finished diagnosis yet: 0.20 dollars for each one that is queued or running.
        first = self.a_job()
        self.assertEqual(usage.in_flight_estimate(), Decimal("0.20"))
        # What a running diagnosis has spent already is not counted twice.
        self.spend(first, "0.15")
        self.assertEqual(usage.in_flight_estimate(), Decimal("0.05"))
        self.spend(first, "0.50")
        self.assertEqual(usage.in_flight_estimate(), Decimal("0"))
        # With finished diagnoses the estimate is their average cost.
        from shared.db.models import DiagnosisJob
        with session_scope() as session:
            session.get(DiagnosisJob, first).status = "done"
        self.assertEqual(usage.in_flight_estimate(), Decimal("0"))
        self.assertEqual(usage.average_diagnosis_cost(), Decimal("0.65"))
        with FakeEngines():
            _jobs.start({"company_name": "Next", "domain": "next.com"})
        self.assertEqual(usage.in_flight_estimate(), Decimal("0.65"))

    def test_the_estimate_of_running_diagnoses_can_close_the_budget(self):
        with patch.object(usage, "free_spend_today", return_value=Decimal("4.90")), patch.object(usage, "in_flight_estimate", return_value=Decimal("0.20")):
            status, body = post({"company_name": "Other", "domain": "other.com"})
        self.assertEqual(status, 429)

    def test_at_the_limit_nothing_new_is_queued_and_the_visitor_is_told_why(self):
        job_id = self.a_job()
        self.spend(job_id, "5.00")
        before = jobs_count()
        status, body = post({"company_name": "Other", "domain": "other.com"})
        self.assertEqual((status, body["detail"]), (429, abuse.BUDGET_MESSAGE))
        self.assertEqual(jobs_count(), before)
        self.assertEqual(usage.used(abuse.SCOPE_FREE, abuse.ip_key("203.0.113.7")), 0)  # a refusal for the budget costs no place

    def test_a_stored_result_still_comes_back_at_the_limit(self):
        with FakeEngines():
            done = _jobs.diagnose(BODY)
        self.spend(done["id"], "5.00")
        status, body = post(BODY)
        self.assertEqual((status, body["status"], body["id"]), (200, "done", done["id"]))

    def test_just_under_the_limit_is_still_allowed(self):
        self.spend(self.a_job(), "4.99")
        with FakeEngines():
            status, _ = post({"company_name": "Other", "domain": "other.com"})
        self.assertEqual(status, 202)

    def test_the_limit_is_a_setting(self):
        self.spend(self.a_job(), "1.00")
        with patch.object(abuse, "settings", settings_with(free_diagnosis_daily_budget_usd=1.0)):
            status, _ = post({"company_name": "Other", "domain": "other.com"})
        self.assertEqual(status, 429)


class IpTests(DatabaseTestCase):
    def test_the_fourth_new_diagnosis_of_one_ip_in_a_day_is_refused_and_another_ip_is_not(self):
        with FakeEngines():
            for n in range(3):
                self.assertEqual(post({"company_name": f"Co{n}", "domain": f"co{n}.com"})[0], 202)
            status, body = post({"company_name": "Co4", "domain": "co4.com"})
            self.assertEqual((status, body["detail"]), (429, abuse.IP_MESSAGE))
            self.assertEqual(post({"company_name": "Co4", "domain": "co4.com"}, ip="198.51.100.9")[0], 202)
        self.assertEqual(jobs_count(), 4)

    def test_joining_a_diagnosis_that_exists_does_not_use_a_place(self):
        with FakeEngines():
            for _ in range(6):
                self.assertEqual(post(BODY)[0], 202)  # the same company again and again: one job
        self.assertEqual(jobs_count(), 1)
        self.assertEqual(usage.used(abuse.SCOPE_FREE, abuse.ip_key("203.0.113.7")), 1)

    def test_the_address_is_never_stored_only_a_salted_hash(self):
        with FakeEngines():
            post(BODY, ip="203.0.113.77")
        with session_scope() as session:
            rows = session.scalars(select(UsageCounter)).all()
            dump = " ".join(f"{r.scope} {r.key}" for r in rows)
            everything = session.execute(text("SELECT string_agg(t::text, ' ') FROM usage_counters t")).scalar()
        self.assertNotIn("203.0.113.77", dump)
        self.assertNotIn("203.0.113.77", everything or "")
        key = abuse.ip_key("203.0.113.77")
        self.assertEqual(len(key), 64)
        self.assertEqual(rows[0].key, key)
        with patch.object(abuse, "settings", settings_with(ip_hash_salt=SecretStr("another salt"))):
            self.assertNotEqual(abuse.ip_key("203.0.113.77"), key)

    def test_the_visitor_address_comes_from_the_proxy_only_when_that_is_trusted(self):
        class Fake:
            headers = {"x-forwarded-for": "6.6.6.6, 203.0.113.5"}
            client = type("C", (), {"host": "10.0.0.1"})()

        self.assertEqual(abuse.client_ip(Fake), "10.0.0.1")
        with patch.object(abuse, "settings", settings_with(trust_forwarded_for=True)):
            self.assertEqual(abuse.client_ip(Fake), "203.0.113.5")  # the last one: the one our proxy saw, not what the visitor wrote

    def test_ten_requests_at_once_take_exactly_the_places_there_are(self):
        results = []
        barrier = threading.Barrier(10)

        def take():
            barrier.wait()
            results.append(usage.consume("test", "k", 3))

        threads = [threading.Thread(target=take) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(True), 3)
        self.assertEqual(usage.used("test", "k"), 3)

    def test_a_place_can_be_given_back_but_never_below_zero(self):
        usage.consume("test", "k", 3)
        usage.release("test", "k")
        usage.release("test", "k")
        self.assertEqual(usage.used("test", "k"), 0)

    def test_a_limit_of_zero_refuses_everything(self):
        self.assertFalse(usage.consume("test", "k", 0))

    def test_places_come_again_the_next_day(self):
        yesterday = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
        self.assertTrue(usage.consume("test", "k", 1, now=yesterday))
        self.assertFalse(usage.consume("test", "k", 1, now=yesterday))
        self.assertTrue(usage.consume("test", "k", 1, now=datetime(2026, 12, 4, 0, 1, tzinfo=timezone.utc)))


class LeadTests(DatabaseTestCase):
    def test_emails_and_review_requests_are_limited_per_ip(self):
        with patch.object(abuse, "settings", settings_with(lead_per_ip_per_day=2)), patch.object(abuse, "client_ip", return_value="203.0.113.7"):
            body = {"email": "a@example.com", "company_name": "Acme", "domain": "acme.com", "dimensions": []}
            statuses = [call(api_main.app, "POST", "/api/capture-lead", {**body, "email": f"a{n}@example.com"})[0] for n in range(3)]
            with FakeEngines():
                _, started = _jobs.start(BODY)
            notify = call(api_main.app, "POST", f"/api/diagnoses/{started['id']}/notify", {"email": "b@example.com"})
        self.assertEqual(statuses[2], 429)
        self.assertNotEqual(statuses[0], 429)
        self.assertEqual(notify[0], 429)
        self.assertEqual(notify[2]["detail"], abuse.LEAD_MESSAGE)


class ProviderDailyLimitTests(FakeProviders):
    def test_a_call_over_the_limit_of_the_day_is_not_made_and_is_logged_as_an_alert(self):
        self.replies = [_reply(_chat(1, 1)), _reply(_chat(1, 1)), _reply(_chat(1, 1))]
        limited = replace(providers.core.settings, provider_daily_call_limits={"deepseek": 2})
        with patch.object(providers.core, "settings", limited), self.assertLogs("shared.providers.core", level="ERROR") as logs:
            providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")
            providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")
            with self.assertRaises(providers.core.ProviderDailyLimitReached):
                providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")
        self.assertEqual(len(self.sent), 2)  # nothing was sent for the third
        self.assertTrue(any("ALERT" in line for line in logs.output))
        self.assertEqual([r.status for r in self.rows()], ["ok", "ok", "refused_daily_limit"])

    def test_another_provider_and_a_provider_with_no_limit_are_not_affected(self):
        self.replies = [_reply(_chat(1, 1)) for _ in range(4)]
        limited = replace(providers.core.settings, provider_daily_call_limits={"deepseek": 1})
        with patch.object(providers.core, "settings", limited):
            providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")
            for _ in range(3):
                providers.perplexity_chat({"model": "sonar"}, purpose="answer")
        self.assertEqual(len(self.sent), 4)

    def test_a_refused_provider_call_stops_a_job_at_once_like_a_used_up_quota(self):
        self.assertTrue(issubclass(providers.core.ProviderDailyLimitReached, providers.ProviderAuthError))


class ProductionTests(unittest.TestCase):
    def check(self, env, site="", secret=None, salt=None):
        with patch.dict(os.environ, env, clear=False):
            config_module._check_abuse_settings(site, SecretStr(secret) if secret else None, SecretStr(salt) if salt else None)

    def test_development_needs_no_keys(self):
        self.check({"GEORA_ENV": "development"})

    def test_production_needs_real_turnstile_keys_and_a_salt(self):
        prod = {"GEORA_ENV": "production"}
        for args in (dict(), dict(site="s"), dict(secret="x"), dict(site="s", secret="real"), dict(site="1x00000000000000000000AA", secret="real-secret", salt="s"),
                     dict(site="real-site", secret="1x0000000000000000000000000000000AA", salt="s")):
            with self.assertRaises(ValueError, msg=str(args)):
                self.check(prod, **args)
        self.check(prod, site="0x4AAAAAAAreal", secret="0x4AAAAAAAsecret", salt="a long random salt")

    def test_the_provider_limits_come_from_the_environment_and_a_bad_value_stops_the_start(self):
        with patch.dict(os.environ, {"PROVIDER_DAILY_CALL_LIMITS": "deepseek:10, perplexity:20"}):
            limits = config_module._load_provider_limits()
        self.assertEqual((limits["deepseek"], limits["perplexity"], limits["vertex_gemini"]), (10, 20, 1000))
        for bad in ("deepseek:ten", "deepseek:-1"):
            with patch.dict(os.environ, {"PROVIDER_DAILY_CALL_LIMITS": bad}), self.assertRaises(ValueError):
                config_module._load_provider_limits()


class VisitorWordsTests(unittest.TestCase):
    def test_the_sentences_for_visitors_follow_the_rules_of_the_pages(self):
        for sentence in (abuse.BUDGET_MESSAGE, abuse.IP_MESSAGE, abuse.LEAD_MESSAGE, abuse.NO_TOKEN_MESSAGE, abuse.CHECK_DOWN_MESSAGE):
            self.assertEqual(find_banned_formatting(sentence), [], sentence)
            self.assertNotIn("(", sentence)
        self.assertEqual(abuse.BUDGET_MESSAGE, "We have reached today's limit for free checks. Please try again tomorrow.")
        self.assertEqual(abuse.IP_MESSAGE, "You have used your free checks for today. Please try again tomorrow.")


if __name__ == "__main__":
    unittest.main()
