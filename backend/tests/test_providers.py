"""
The providers module with a fake provider: no real API is called. Every call is recorded with its cost, a
workspace over its monthly cap is refused (and the refusal is recorded), a failing record never fails the call,
and nothing outside shared/providers talks to a model API.
"""

import json
import logging
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import requests

_THIS_DIR = Path(__file__).resolve().parent
_BACKEND_DIR = _THIS_DIR.parent

from tests import _db  # noqa: E402
from shared import outbound_http, providers  # noqa: E402
from shared.config import Settings  # noqa: E402
from shared.db import session as db_session  # noqa: E402
from shared.db.models import ApiCallLog, Workspace  # noqa: E402
from shared.db.repositories import api_calls  # noqa: E402
from shared.providers import core, prices  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

TEST_PRICES = {
    "perplexity/sonar": {"input_per_million_usd": 1.0, "output_per_million_usd": 1.0, "per_request_usd": 0.005},
    "deepseek/deepseek-chat": {"input_per_million_usd": 0.5, "output_per_million_usd": 2.0},
    "anthropic/claude-test": {"input_per_million_usd": 3.0, "output_per_million_usd": 15.0},
}
_SETTINGS = Settings(perplexity_api_key="p-key", deepseek_api_key="d-key", anthropic_api_key="a-key")


def _reply(body: dict, status: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def _chat(tokens_in: int, tokens_out: int) -> dict:
    return {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out}}


class FakeProviders(_db.DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.sent = []
        self.replies = []

        def fake_post(url, *, provider, headers=None, json=None):
            self.sent.append({"url": url, "provider": provider, "headers": headers, "json": json})
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

        for patcher in (
            patch.object(outbound_http, "post", side_effect=fake_post),
            patch.object(core, "settings", _SETTINGS),
            patch.object(prices, "load_prices", return_value=TEST_PRICES),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        outbound_http.set_run_id("run-" + self.id()[-12:])
        self.addCleanup(providers.set_workspace, None)
        self.addCleanup(outbound_http.set_run_id, "-")

    def rows(self):
        with db_session.session_scope() as session:
            return list(session.scalars(select(ApiCallLog).order_by(ApiCallLog.id)))

    _workspaces = 0

    def make_workspace(self, cap: str | None) -> int:
        self._workspaces += 1
        with db_session.session_scope() as session:
            workspace = Workspace(name="Acme", domain=f"acme{self._workspaces}.com", monthly_cost_cap_usd=Decimal(cap) if cap else None)
            session.add(workspace)
            session.flush()
            return workspace.id


class CostRecordTests(FakeProviders):
    def test_the_cost_of_a_fake_diagnosis_is_the_sum_of_its_calls(self):
        run_id = outbound_http.get_run_id()
        self.replies = [_reply(_chat(1000, 500)), _reply(_chat(2000, 100)), _reply(_chat(10, 10))]

        providers.perplexity_chat({"model": "sonar", "messages": []}, purpose="answer")
        providers.deepseek_chat({"model": "deepseek-chat", "messages": []}, purpose="judgment")
        providers.deepseek_chat({"model": "deepseek-chat", "messages": []}, purpose="draft")

        # perplexity: 1000*1/1e6 + 500*1/1e6 + 0.005 = 0.0065; deepseek: 0.0010+0.0002 = 0.0012 and 0.000025
        expected = Decimal("0.0065") + Decimal("0.0012") + Decimal("0.000025")
        with db_session.get_engine().connect() as connection:
            total = connection.execute(text("SELECT sum(cost_usd) FROM api_call_log WHERE diagnosis_id = :id"), {"id": run_id}).scalar_one()
        self.assertEqual(total, expected)
        rows = self.rows()
        self.assertEqual([r.purpose for r in rows], ["answer", "judgment", "draft"])
        self.assertEqual([(r.provider, r.model, r.status, r.tokens_in, r.tokens_out) for r in rows][0], ("perplexity", "sonar", "ok", 1000, 500))
        self.assertTrue(all(r.diagnosis_id == run_id and r.workspace_id is None and r.duration_ms is not None for r in rows))

    def test_the_url_and_the_key_are_built_in_one_place(self):
        self.replies = [_reply(_chat(1, 1)), _reply(_chat(1, 1)), _reply({"content": [], "usage": {"input_tokens": 100, "output_tokens": 50}})]
        providers.perplexity_chat({"model": "sonar"}, purpose="answer")
        providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")
        providers.anthropic_message({"model": "claude-test", "max_tokens": 10}, purpose="draft")

        perplexity, deepseek, anthropic = self.sent
        self.assertTrue(perplexity["url"].endswith("/chat/completions") and perplexity["headers"]["Authorization"] == "Bearer p-key")
        self.assertTrue(deepseek["url"].endswith("/v1/chat/completions") and deepseek["headers"]["Authorization"] == "Bearer d-key")
        self.assertTrue(anthropic["url"].endswith("/v1/messages") and anthropic["headers"]["x-api-key"] == "a-key")
        self.assertEqual([p["provider"] for p in self.sent], ["perplexity", "deepseek", "anthropic"])
        self.assertEqual(self.rows()[2].cost_usd, Decimal("0.00105"))

    def test_an_unknown_price_stores_an_empty_cost(self):
        self.replies = [_reply(_chat(1000, 1000))]
        providers.deepseek_chat({"model": "model-not-in-the-table"}, purpose="judgment")
        [row] = self.rows()
        self.assertIsNone(row.cost_usd)
        self.assertEqual((row.tokens_in, row.tokens_out), (1000, 1000))

    def test_an_answer_without_token_counts_stores_an_empty_cost(self):
        self.replies = [_reply({"choices": []})]
        providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")
        self.assertIsNone(self.rows()[0].cost_usd)

    def test_a_failed_call_is_recorded_and_the_error_still_reaches_the_caller(self):
        self.replies = [requests.ConnectionError("down"), _reply({}, status=500)]
        with self.assertRaises(requests.ConnectionError):
            providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")
        response = providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")

        self.assertEqual(response.status_code, 500)
        self.assertEqual([(r.status, r.cost_usd) for r in self.rows()], [("error", None), ("http_500", None)])

    def test_a_failing_record_does_not_fail_the_call_but_is_logged_with_the_diagnosis_id(self):
        self.replies = [_reply(_chat(1, 1))]
        run_id = outbound_http.get_run_id()
        with patch.object(api_calls, "add_call", side_effect=RuntimeError("password=hunter2")), self.assertLogs("shared.providers.core", level=logging.ERROR) as logs:
            response = providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")

        self.assertEqual(response.status_code, 200)
        self.assertIn(run_id, logs.output[0])
        self.assertNotIn("hunter2", logs.output[0])

    def test_the_database_being_down_does_not_fail_the_call(self):
        self.replies = [_reply(_chat(1, 1))]
        db_session.set_database_url("postgresql+psycopg://u:p@127.0.0.1:1/geora_test")
        self.addCleanup(db_session.set_database_url, _db.test_database_url())
        with self.assertLogs("shared.providers.core", level=logging.ERROR):
            self.assertEqual(providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment").status_code, 200)


class WorkspaceCapTests(FakeProviders):
    def _call(self):
        # With no tokens used, one call costs only the per request fee of 0.005.
        return providers.perplexity_chat({"model": "sonar"}, purpose="answer")

    def test_a_workspace_over_its_cap_is_refused_and_the_refusal_is_recorded(self):
        workspace_id = self.make_workspace("0.01")
        providers.set_workspace(workspace_id)
        self.replies = [_reply(_chat(0, 0)), _reply(_chat(0, 0)), _reply(_chat(0, 0))]  # each call costs 0.005

        self._call()
        self._call()  # spent 0.005 before this one: still under the cap of 0.01
        with self.assertRaises(providers.WorkspaceCapExceeded) as caught:
            self._call()  # spent 0.01: at the cap

        self.assertEqual(len(self.sent), 2)  # the third call never left
        self.assertEqual(caught.exception.workspace_id, workspace_id)
        self.assertEqual([r.status for r in self.rows()], ["ok", "ok", "refused_cap"])
        self.assertTrue(all(r.workspace_id == workspace_id for r in self.rows()))
        self.assertIsNone(self.rows()[2].cost_usd)

    def test_last_months_spending_does_not_count(self):
        workspace_id = self.make_workspace("0.01")
        providers.set_workspace(workspace_id)
        with db_session.session_scope() as session:
            session.add(ApiCallLog(provider="perplexity", status="ok", workspace_id=workspace_id, cost_usd=Decimal("5"),
                                   created_at=api_calls.month_start(datetime.now(timezone.utc)) - timedelta(days=1)))
        self.replies = [_reply(_chat(0, 0))]
        self._call()
        self.assertEqual(self.rows()[-1].status, "ok")

    def test_a_workspace_without_a_cap_is_never_refused(self):
        providers.set_workspace(self.make_workspace(None))
        self.replies = [_reply(_chat(0, 0)) for _ in range(3)]
        for _ in range(3):
            self._call()
        self.assertEqual(len(self.sent), 3)

    def test_the_free_diagnosis_has_no_workspace_and_no_check(self):
        with patch.object(api_calls, "cap_status", side_effect=AssertionError("must not be called")):
            self.replies = [_reply(_chat(0, 0))]
            self._call()

    def test_the_cap_is_per_workspace(self):
        small, big = self.make_workspace("0.01"), self.make_workspace("100")
        # The first call costs 0.005 + 10000 tokens * 1 / 1e6 = 0.015, over the small cap of 0.01.
        self.replies = [_reply(_chat(10000, 0)), _reply(_chat(0, 0))]
        with providers.workspace_scope(small):
            self._call()
            with self.assertRaises(providers.WorkspaceCapExceeded):
                self._call()
        with providers.workspace_scope(big):
            self._call()


class ReservedPartsTests(FakeProviders):
    def test_the_customers_own_key_is_reserved_and_not_built(self):
        providers.set_workspace(self.make_workspace(None))
        with patch.object(core, "settings", Settings(perplexity_api_key="p", deepseek_api_key="d", workspace_own_keys_enabled=True)):
            with self.assertRaises(NotImplementedError):
                providers.deepseek_chat({"model": "deepseek-chat"}, purpose="judgment")
        self.assertEqual(self.sent, [])

    def test_the_batch_api_is_only_an_interface(self):
        with self.assertRaises(NotImplementedError):
            providers.anthropic_batch([], purpose="draft")


REAL_TABLE = json.loads(prices.PRICE_FILE.read_text(encoding="utf-8"))["models"]
PEAK = datetime(2026, 11, 30, 2, 0, tzinfo=timezone.utc)  # a Monday, 02:00 UTC
OFF_PEAK = datetime(2026, 11, 30, 5, 0, tzinfo=timezone.utc)


class PriceTableTests(unittest.TestCase):
    def test_the_price_file_says_where_prices_come_from_and_that_they_need_checking(self):
        data = json.loads(prices.PRICE_FILE.read_text(encoding="utf-8"))
        self.assertRegex(data["updated"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertIn("Check", data["needs_regular_check"])
        for provider in ("perplexity", "deepseek", "anthropic", "vertex_gemini"):
            self.assertTrue(data["official_pages"][provider].startswith("https://"))
        for name, entry in data["models"].items():
            self.assertIn(name.split("/")[0], data["official_pages"])
            self.assertRegex(entry["source_date"], r"^\d{4}-\d{2}-\d{2}$")
            if entry["source"] is None:
                # A price nobody could confirm is all null and says so. It is never filled in from a guess.
                self.assertTrue(entry["note"].startswith("UNKNOWN"), name)
                self.assertTrue(all(v is None for k, v in entry.items() if k.endswith("_usd")), name)
                continue
            self.assertTrue(entry["source"].startswith("https://"), name)
            self.assertTrue(entry["note"].startswith("Official page") or "Third party summary" in entry["note"], name)
            for key, value in entry.items():
                if key.endswith("_usd") or key.endswith("_million_usd"):
                    self.assertTrue(value is None or value >= 0, name)

    def test_every_model_the_code_uses_is_in_the_table(self):
        settings = Settings(perplexity_api_key=None, deepseek_api_key=None)
        names = set(prices.load_prices())
        for provider, model in (("perplexity", settings.perplexity_model), ("deepseek", settings.deepseek_model), ("anthropic", settings.anthropic_model)):
            self.assertIn(f"{provider}/{model}", names)
        self.assertNotIn("deepseek/deepseek-chat", names)  # the old name is gone from the provider

    def test_cost_is_empty_when_any_needed_price_is_unknown(self):
        table = {"p/m": {"input_per_million_usd": 1.0, "output_per_million_usd": None}, "p/n": {"input_per_million_usd": 1.0, "output_per_million_usd": 1.0, "per_request_usd": None},
                 "p/o": {"input_per_million_usd": 1.0, "output_per_million_usd": 1.0, "cache_hit_input_per_million_usd": None}}
        self.assertIsNone(prices.estimate_cost_usd("p", "m", 10, 10, table))
        self.assertIsNone(prices.estimate_cost_usd("p", "n", 10, 10, table))
        self.assertIsNone(prices.estimate_cost_usd("p", "o", 10, 10, table, cache_hit_tokens=5))
        self.assertIsNone(prices.estimate_cost_usd("p", "missing", 10, 10, table))
        self.assertIsNone(prices.estimate_cost_usd("p", "m", None, 10, table))

    def test_perplexity_charges_tokens_plus_the_search_fee(self):
        # (1000 * 0.25 + 500 * 2.5) / 1e6 + 0.0025
        self.assertEqual(prices.estimate_cost_usd("perplexity", "sonar", 1000, 500, REAL_TABLE), Decimal("0.004"))

    def test_perplexity_cache_hits_cost_less_than_misses(self):
        # (600 * 0.25 + 400 * 0.0625 + 500 * 2.5) / 1e6 + 0.0025
        self.assertEqual(prices.estimate_cost_usd("perplexity", "sonar", 1000, 500, REAL_TABLE, cache_hit_tokens=400), Decimal("0.003925"))

    def test_deepseek_peak_price_with_cache_hits_and_misses_apart(self):
        # (400 * 0.30 + 600 * 0.006 + 100 * 1.20) / 1e6
        cost = prices.estimate_cost_usd("deepseek", "deepseek-flash", 1000, 100, REAL_TABLE, cache_hit_tokens=600, at=PEAK)
        self.assertEqual(cost, Decimal("0.0002436"))

    def test_deepseek_off_peak_is_half(self):
        cost = prices.estimate_cost_usd("deepseek", "deepseek-flash", 1000, 100, REAL_TABLE, cache_hit_tokens=600, at=OFF_PEAK)
        self.assertEqual(cost, Decimal("0.0001218"))

    def test_deepseek_peak_windows_in_utc(self):
        entry = REAL_TABLE["deepseek/deepseek-flash"]
        at = lambda day, hour, minute=0, tz=timezone.utc: datetime(2026, 11, day, hour, minute, tzinfo=tz)  # 30 is a Monday, 28 a Saturday
        self.assertTrue(prices.is_peak(entry, at(30, 1)))
        self.assertTrue(prices.is_peak(entry, at(30, 3, 59)))
        self.assertFalse(prices.is_peak(entry, at(30, 4)))
        self.assertFalse(prices.is_peak(entry, at(30, 5, 59)))
        self.assertTrue(prices.is_peak(entry, at(30, 6)))
        self.assertTrue(prices.is_peak(entry, at(30, 9, 59)))
        self.assertFalse(prices.is_peak(entry, at(30, 10)))
        self.assertFalse(prices.is_peak(entry, at(28, 2)))  # a Saturday
        self.assertTrue(prices.is_peak(entry, datetime(2026, 11, 29, 21, 0, tzinfo=timezone(timedelta(hours=-5)))))  # Sunday 21:00 at -05:00 is Monday 02:00 UTC

    def test_anthropic_cache_reads_are_priced_apart(self):
        # (600 * 2 + 400 * 0.2 + 200 * 10) / 1e6
        self.assertEqual(prices.estimate_cost_usd("anthropic", "claude-sonnet-5-5", 1000, 200, REAL_TABLE, cache_hit_tokens=400), Decimal("0.00328"))

    def test_more_cache_hits_than_prompt_tokens_is_nonsense_and_gives_an_empty_cost(self):
        self.assertIsNone(prices.estimate_cost_usd("deepseek", "deepseek-flash", 10, 10, REAL_TABLE, cache_hit_tokens=20))


class RecordedPricingTests(FakeProviders):
    """The same prices, seen through a recorded call."""

    def setUp(self):
        super().setUp()
        patcher = patch.object(prices, "load_prices", return_value=REAL_TABLE)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _call_at(self, moment, fn, payload, reply):
        class Fixed(datetime):
            @classmethod
            def now(cls, tz=None):
                return moment

        self.replies = [reply]
        with patch.object(core, "datetime", Fixed):
            return fn(payload, purpose="judgment")

    def test_deepseek_cache_tokens_are_recorded_and_priced_by_the_time_of_the_call(self):
        usage = {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_cache_hit_tokens": 600, "prompt_cache_miss_tokens": 400}
        self._call_at(PEAK, providers.deepseek_chat, {"model": "deepseek-flash"}, _reply({"usage": usage}))
        self._call_at(OFF_PEAK, providers.deepseek_chat, {"model": "deepseek-flash"}, _reply({"usage": usage}))

        peak, off_peak = self.rows()
        self.assertEqual((peak.tokens_cache_hit, peak.cost_usd, peak.estimated_cost_usd, peak.cost_source), (600, Decimal("0.000244"), Decimal("0.000244"), "price_table"))
        self.assertEqual(off_peak.cost_usd, Decimal("0.000122"))

    def test_a_cost_the_provider_reports_is_recorded_and_our_estimate_is_kept_beside_it(self):
        usage = {"prompt_tokens": 1000, "completion_tokens": 500, "cost": {"input_tokens_cost": 0.0003, "total_cost": 0.0123}}
        self._call_at(PEAK, providers.perplexity_chat, {"model": "sonar"}, _reply({"usage": usage}))

        [row] = self.rows()
        self.assertEqual((row.cost_usd, row.estimated_cost_usd, row.cost_source), (Decimal("0.0123"), Decimal("0.004"), "provider"))

    def test_perplexity_cached_tokens_in_the_details_are_used(self):
        usage = {"prompt_tokens": 1000, "completion_tokens": 500, "prompt_tokens_details": {"cached_tokens": 400}}
        self._call_at(PEAK, providers.perplexity_chat, {"model": "sonar"}, _reply({"usage": usage}))
        [row] = self.rows()
        self.assertEqual((row.tokens_cache_hit, row.cost_usd), (400, Decimal("0.003925")))

    def test_anthropic_cache_reads_count_as_prompt_tokens(self):
        usage = {"input_tokens": 600, "cache_read_input_tokens": 400, "output_tokens": 200}
        self._call_at(PEAK, providers.anthropic_message, {"model": "claude-sonnet-5-5", "max_tokens": 5}, _reply({"usage": usage}))
        [row] = self.rows()
        self.assertEqual((row.tokens_in, row.tokens_cache_hit, row.cost_usd), (1000, 400, Decimal("0.00328")))

    def test_a_model_not_in_the_table_and_no_reported_cost_stores_an_empty_cost_and_no_source(self):
        self._call_at(PEAK, providers.deepseek_chat, {"model": "unlisted"}, _reply({"usage": {"prompt_tokens": 1, "completion_tokens": 1}}))
        [row] = self.rows()
        self.assertEqual((row.cost_usd, row.estimated_cost_usd, row.cost_source), (None, None, None))


class NoDirectModelCallsTests(unittest.TestCase):
    """Nothing outside shared/providers makes a model request."""

    def _code_files(self):
        roots = tuple(_BACKEND_DIR / name for name in ("api", "agent", "diagnosis", "worker", "shared", "scripts"))
        for root in roots:
            for path in root.rglob("*.py"):
                if "tests" in path.parts or "venv" in path.parts or "providers" in path.parts or path.name == "outbound_http.py":
                    continue
                yield path

    def test_only_providers_posts_to_a_model_api(self):
        offenders = []
        for path in self._code_files():
            code = re.sub(r'(""".*?"""|#[^\n]*)', "", path.read_text(encoding="utf-8"), flags=re.S)
            if re.search(r'outbound_http\.post\(|provider="(perplexity|deepseek|anthropic)"|_api_base_url|chat/completions|/v1/messages|api\.(openai|anthropic|perplexity)\.com|api\.deepseek\.com', code):
                offenders.append(str(path.relative_to(_BACKEND_DIR)))
        # config.py holds the base urls as settings. Nothing else may name them.
        # api/abuse.py posts to Cloudflare Turnstile and shared/google_login.py to the token address of Google. Neither is a model API.
        self.assertEqual([o for o in offenders if o not in ("shared/config.py", "api/abuse.py", "shared/google_login.py")], [])

    def test_only_providers_reads_a_model_key(self):
        offenders = []
        for path in self._code_files():
            code = re.sub(r'(""".*?"""|#[^\n]*)', "", path.read_text(encoding="utf-8"), flags=re.S)
            if re.search(r"\.(perplexity|deepseek|anthropic)_key\(\)", code):
                offenders.append(str(path.relative_to(_BACKEND_DIR)))
        self.assertEqual([o for o in offenders if o != "shared/config.py"], [])


if __name__ == "__main__":
    unittest.main()
