"""
The Vertex AI Gemini engine, with fake responses only (CI has no Google login and no real call may be made):
the access token, a login that fails at once, the links behind Google's redirects, the daily limit, and the
engine name in the cache keys and in the result.
"""

import logging
import unittest
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import google.auth.exceptions
import requests

from diagnosis import pipeline, result_cache
from diagnosis.engines import citation_engine
from diagnosis.models import DiagnosisResponse
from shared import providers
from shared.config import ANSWER_ENGINE_METHODS, Settings
from shared.db.repositories import jobs, results
from shared.providers import core, prices
from tests import _jobs
from tests._db import DatabaseTestCase
from tests._question_fixtures import QUESTIONS_15

SECRET_TOKEN = "ya29.fake-secret-token"
VERTEX = Settings(
    perplexity_api_key=None, deepseek_api_key=None, answer_engine="vertex_gemini",
    vertex_project_id="my-project", vertex_location="global", vertex_model="gemini-3.5-flash",
)
REDIRECT = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/"


def _to_column(value: Decimal) -> Decimal:
    """The column keeps 6 decimals."""
    return value.quantize(Decimal("0.000001"))


def _response(status: int, body: dict | None = None) -> requests.Response:
    import json

    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body if body is not None else {}).encode()
    return response


def _credentials(valid: bool = False):
    """A stand in for the Application Default Credentials: refresh() gives it a token."""
    credentials = MagicMock()
    credentials.valid = valid
    credentials.token = SECRET_TOKEN

    def refresh(_request):
        credentials.valid = True

    credentials.refresh.side_effect = refresh
    return credentials


def _answer(text="HubSpot is a common pick.", links=()):
    return {
        "candidates": [{
            "content": {"parts": [{"text": "thinking...", "thought": True}, {"text": text}]},
            "groundingMetadata": {"groundingChunks": [{"web": {"uri": uri}} for uri in links]},
        }],
        "usageMetadata": {"promptTokenCount": 41, "candidatesTokenCount": 65, "thoughtsTokenCount": 373},
    }


class VertexCallTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        core._vertex_credentials = None
        self.addCleanup(setattr, core, "_vertex_credentials", None)

    def _generate(self, post_result, credentials=None):
        credentials = credentials or _credentials()
        with patch.object(core, "settings", VERTEX), \
             patch("google.auth.default", return_value=(credentials, "my-project")), \
             patch.object(core.outbound_http, "post", return_value=post_result) as post:
            try:
                return providers.vertex_gemini_generate({"contents": []}, purpose="answer"), post, credentials
            except providers.ProviderAuthError as error:
                return error, post, credentials

    def test_the_token_comes_from_the_login_and_goes_in_a_header_not_the_address(self):
        response, post, credentials = self._generate(_response(200, _answer()))
        self.assertEqual(response.status_code, 200)
        url = post.call_args.args[0]
        self.assertEqual(url, "https://aiplatform.googleapis.com/v1/projects/my-project/locations/global/publishers/google/models/gemini-3.5-flash:generateContent")
        self.assertNotIn(SECRET_TOKEN, url)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], f"Bearer {SECRET_TOKEN}")
        self.assertEqual(post.call_args.kwargs["provider"], "vertex_gemini")
        credentials.refresh.assert_called_once()

    def test_a_region_other_than_global_has_its_own_host(self):
        regional = Settings(**{**VERTEX.__dict__, "vertex_location": "us-central1"})
        with patch.object(core, "settings", regional), \
             patch("google.auth.default", return_value=(_credentials(), "p")), \
             patch.object(core.outbound_http, "post", return_value=_response(200, _answer())) as post:
            providers.vertex_gemini_generate({}, purpose="answer")
        self.assertTrue(post.call_args.args[0].startswith("https://us-central1-aiplatform.googleapis.com/v1/projects/my-project/locations/us-central1/"))

    def test_a_valid_token_is_reused_and_an_old_one_is_refreshed(self):
        credentials = _credentials(valid=True)
        self._generate(_response(200, _answer()), credentials)
        credentials.refresh.assert_not_called()
        credentials.valid = False
        with patch.object(core, "settings", VERTEX), patch.object(core.outbound_http, "post", return_value=_response(200, _answer())):
            providers.vertex_gemini_generate({}, purpose="answer")
        credentials.refresh.assert_called_once()  # the same credentials object was kept and refreshed

    def test_no_login_fails_at_once_with_a_plain_hint_and_calls_nothing(self):
        with patch.object(core, "settings", VERTEX), \
             patch("google.auth.default", side_effect=google.auth.exceptions.DefaultCredentialsError("file /Users/me/.config/gcloud/x missing")), \
             patch.object(core.outbound_http, "post") as post, \
             self.assertLogs("shared.providers.core", level=logging.ERROR) as logs:
            with self.assertRaises(providers.ProviderAuthError) as caught:
                providers.vertex_gemini_generate({}, purpose="answer")
        post.assert_not_called()
        self.assertIn("gcloud auth application-default login", str(caught.exception))
        self.assertNotIn(".config", str(caught.exception) + "\n".join(logs.output))  # no file name of the login

    def test_a_login_that_cannot_refresh_fails_at_once(self):
        credentials = _credentials()
        credentials.refresh.side_effect = google.auth.exceptions.RefreshError("invalid_grant")
        error, post, _ = self._generate(_response(200, _answer()), credentials)
        self.assertIsInstance(error, providers.ProviderAuthError)
        post.assert_not_called()
        self.assertIn("gcloud auth application-default login", str(error))

    def test_a_403_is_not_retried_names_the_login_and_never_prints_the_token(self):
        with self.assertLogs("shared.providers.core", level=logging.ERROR) as logs:
            error, post, _ = self._generate(_response(403, {"error": {"message": "denied"}}))
        self.assertIsInstance(error, providers.ProviderAuthError)
        self.assertEqual(post.call_count, 1)
        self.assertIn("Google Cloud login is not valid or has no permission", str(error))
        self.assertIn("gcloud auth application-default login", str(error))
        self.assertNotIn(SECRET_TOKEN, str(error) + "\n".join(logs.output))

    def test_a_401_is_handled_the_same_way(self):
        error, post, _ = self._generate(_response(401))
        self.assertIsInstance(error, providers.ProviderAuthError)
        self.assertEqual(post.call_count, 1)

    def test_a_429_is_a_pause_and_a_retry_not_the_end_of_the_diagnosis(self):
        response, post, _ = self._generate(_response(429))
        self.assertEqual(response.status_code, 429)  # left to the caller as an error of that one answer
        self.assertTrue(post.call_args.kwargs.get("retry_429", True))  # the client keeps its pauses and retries
        with self.assertRaises(requests.HTTPError):
            response.raise_for_status()

    def test_tokens_include_thinking_and_the_searches_are_counted_from_the_answer(self):
        body = _answer()
        body["candidates"][0]["groundingMetadata"]["webSearchQueries"] = ["a", "b"]
        usage = core._usage("vertex_gemini", body)
        self.assertEqual((usage["tokens_in"], usage["tokens_out"], usage["search_queries"]), (41, 65 + 373, 2))
        self.assertEqual(core._usage("vertex_gemini", _answer())["search_queries"], 0)  # no grounding, no search

    def _cost_of_one_call(self, searches, before=0):
        """Make one call that did `searches` web searches in a month that already had `before`. Returns the logged row."""
        from shared.db.models import ApiCallLog
        from shared.db.session import session_scope

        if before:
            with session_scope() as session:
                session.add(ApiCallLog(provider="vertex_gemini", model="other-model", status="ok", search_queries=before))
        body = _answer()
        body["candidates"][0]["groundingMetadata"]["webSearchQueries"] = [f"q{i}" for i in range(searches)]
        self._generate(_response(200, body))
        with session_scope() as session:
            from sqlalchemy import select

            rows = list(session.scalars(select(ApiCallLog).where(ApiCallLog.model == VERTEX.vertex_model).order_by(ApiCallLog.id)))
            return rows[-1]

    def test_the_cost_is_the_tokens_at_the_official_price_and_searches_inside_the_free_allowance_cost_nothing(self):
        row = self._cost_of_one_call(searches=2)
        self.assertEqual(row.search_queries, 2)
        self.assertEqual(row.cost_usd, row.estimated_cost_usd)
        # 41 prompt tokens at 1.5 and 438 output tokens at 9.0 dollars per million
        self.assertEqual(row.cost_usd, _to_column((Decimal("1.5") * 41 + Decimal("9.0") * 438) / 1_000_000))
        self.assertEqual(row.cost_source, "price_table")

    def test_searches_over_the_free_allowance_cost_14_dollars_per_1000(self):
        tokens = (Decimal("1.5") * 41 + Decimal("9.0") * 438) / 1_000_000
        crossing = self._cost_of_one_call(searches=3, before=4999)  # 4999 used, this call brings it to 5002: two are paid
        self.assertEqual(crossing.cost_usd, _to_column(tokens + Decimal("14.0") * 2 / 1000))

    def test_once_the_allowance_is_used_every_search_is_paid(self):
        tokens = (Decimal("1.5") * 41 + Decimal("9.0") * 438) / 1_000_000
        row = self._cost_of_one_call(searches=3, before=6000)
        self.assertEqual(row.cost_usd, _to_column(tokens + Decimal("14.0") * 3 / 1000))

    def test_last_months_searches_do_not_use_this_months_allowance(self):
        from datetime import datetime, timezone

        from shared.db.models import ApiCallLog
        from shared.db.repositories import api_calls
        from shared.db.session import session_scope

        with session_scope() as session:
            session.add(ApiCallLog(provider="vertex_gemini", status="ok", search_queries=9000,
                                   created_at=api_calls.month_start(datetime.now(timezone.utc)) - timedelta(days=1)))
        self.assertEqual(api_calls.search_queries_this_month("vertex_gemini"), 0)

    def test_when_the_count_of_earlier_searches_cannot_be_read_the_cost_is_empty_not_a_guess(self):
        from shared.db.repositories import api_calls

        with patch.object(api_calls, "search_queries_this_month", side_effect=RuntimeError("db")):
            row = self._cost_of_one_call(searches=2)
        self.assertIsNone(row.cost_usd)
        self.assertEqual(row.search_queries, 2)

    def test_a_search_price_without_a_count_gives_no_cost(self):
        self.assertIsNone(prices.estimate_cost_usd("vertex_gemini", "gemini-3.5-flash", 41, 438))

    def test_no_project_or_model_refuses_to_call(self):
        with patch.object(core, "settings", Settings(perplexity_api_key=None, deepseek_api_key=None)):
            with self.assertRaises(RuntimeError):
                providers.vertex_gemini_generate({}, purpose="answer")


class GroundingLinkTests(unittest.TestCase):
    def _call(self, body, redirects):
        def target(uri, provider):
            result = redirects[uri]
            if isinstance(result, Exception):
                raise result
            return result

        with patch.object(citation_engine, "settings", VERTEX), \
             patch.object(citation_engine.providers, "vertex_gemini_generate", return_value=_response(200, body)), \
             patch.object(citation_engine.outbound_http, "redirect_target", side_effect=target):
            return citation_engine._call_vertex_gemini("a question")

    def test_links_through_google_become_the_real_pages_and_the_answer_leaves_out_thinking(self):
        links = [REDIRECT + "a", REDIRECT + "b", "https://direct.example/page", REDIRECT + "c"]
        redirects = {
            REDIRECT + "a": "https://www.example.com/best-tools",
            REDIRECT + "b": requests.ConnectionError("down"),
            REDIRECT + "c": "https://www.example.com/best-tools",  # the same page twice
        }
        with self.assertLogs("diagnosis.engines.citation_engine", level=logging.INFO) as logs:
            raw = self._call(_answer(links=links), redirects)
        self.assertEqual(raw["citations"], ["https://www.example.com/best-tools", "https://direct.example/page"])
        self.assertEqual((raw["links_found"], raw["links_unresolved"]), (4, 1))
        self.assertEqual(raw["choices"][0]["message"]["content"], "HubSpot is a common pick.")
        self.assertIn("1 of 4 grounding links could not be resolved", "\n".join(logs.output))

    def test_a_redirect_that_leads_back_to_google_or_nowhere_is_dropped(self):
        raw = self._call(_answer(links=[REDIRECT + "a", REDIRECT + "b"]), {REDIRECT + "a": None, REDIRECT + "b": REDIRECT + "x"})
        self.assertEqual((raw["citations"], raw["links_unresolved"]), ([], 2))

    def test_the_thinking_level_of_the_settings_is_sent_and_empty_means_the_model_default(self):
        for level, expected in (("minimal", {"thinkingConfig": {"thinkingLevel": "minimal"}}), ("", None)):
            settings = Settings(**{**VERTEX.__dict__, "vertex_thinking_level": level})
            with patch.object(citation_engine, "settings", settings), \
                 patch.object(citation_engine.providers, "vertex_gemini_generate", return_value=_response(200, _answer())) as generate:
                citation_engine._call_vertex_gemini("q")
            self.assertEqual(generate.call_args.args[0].get("generationConfig"), expected)

    def test_vertex_waits_longer_for_an_answer_than_other_services(self):
        self.assertEqual(Settings(perplexity_api_key=None, deepseek_api_key=None).vertex_thinking_level, "minimal")
        outbound = VERTEX.outbound
        self.assertEqual(outbound.timeouts_for("vertex_gemini"), (90.0, 120.0))
        self.assertEqual(outbound.timeouts_for("deepseek"), (120.0, 150.0))
        self.assertEqual(outbound.timeouts_for("perplexity"), (outbound.read_timeout_seconds, outbound.total_timeout_seconds))
        self.assertLess(outbound.read_timeout_seconds, 90.0)

    def test_the_engine_method_is_part_of_the_job_key(self):
        with patch.object(pipeline, "settings", VERTEX):
            key = pipeline.job_key("ExampleCo", "exampleco.com")
            with patch.dict(ANSWER_ENGINE_METHODS, {"vertex_gemini": "v99"}):
                self.assertNotEqual(key, pipeline.job_key("ExampleCo", "exampleco.com"))

    def test_an_answer_with_no_search_has_no_citations_and_is_still_an_answer(self):
        raw = self._call({"candidates": [{"content": {"parts": [{"text": "Plain answer."}]}}]}, {})
        self.assertEqual((raw["citations"], raw["links_found"]), ([], 0))

    def test_no_text_is_not_an_answer(self):
        with self.assertRaises(requests.RequestException):
            self._call({"candidates": [{"finishReason": "SAFETY"}]}, {})
        with self.assertRaises(requests.RequestException):
            self._call({}, {})

    def test_the_engine_in_the_settings_decides_who_is_asked(self):
        with patch.object(citation_engine, "settings", VERTEX), \
             patch.object(citation_engine, "_call_vertex_gemini", return_value={"x": 1}) as vertex, \
             patch.object(citation_engine, "_call_perplexity") as perplexity:
            self.assertEqual(citation_engine._call_answer_engine("q"), {"x": 1})
        vertex.assert_called_once_with("q")
        perplexity.assert_not_called()
        with patch.object(citation_engine, "settings", Settings(perplexity_api_key="k", deepseek_api_key=None)), \
             patch.object(citation_engine, "_call_vertex_gemini") as vertex, \
             patch.object(citation_engine, "_call_perplexity", return_value={"y": 2}):
            self.assertEqual(citation_engine._call_answer_engine("q"), {"y": 2})
        vertex.assert_not_called()

    def test_a_run_keeps_the_link_counts_next_to_the_answer(self):
        raw = {"choices": [{"message": {"content": "ExampleCo is good."}}], "citations": ["https://a.example/x"], "links_found": 3, "links_unresolved": 2}
        with patch.object(citation_engine, "_call_answer_engine", return_value=raw):
            run = citation_engine._execute_single_run("q", "exampleco.com", "ExampleCo", "CRM", False)
        self.assertEqual((run["status"], run["links_found"], run["links_unresolved"], run["is_hit"]), ("ok", 3, 2, True))


class EngineInTheKeysTests(DatabaseTestCase):
    DOMAIN = "exampleco.com"

    def _store(self, engine, score, method="current", **extra):
        result = {"company_name": "ExampleCo", "domain": self.DOMAIN, "dimensions": [{"dimension": "citation_visibility", "score": score, "details": {}}], **extra}
        if engine is not None:
            result["answer_engine"] = engine
            if method == "current":
                method = ANSWER_ENGINE_METHODS[engine]
            if method is not None:
                result["answer_engine_method"] = method
        return results.add_result(self.DOMAIN, result, timedelta(hours=24))

    def _with_engine(self, engine):
        return patch.object(result_cache, "settings", Settings(perplexity_api_key=None, deepseek_api_key=None, answer_engine=engine))

    def test_the_job_key_differs_by_engine(self):
        with patch.object(pipeline, "settings", VERTEX):
            vertex_key = pipeline.job_key("ExampleCo", self.DOMAIN)
        with patch.object(pipeline, "settings", Settings(perplexity_api_key=None, deepseek_api_key=None)):
            perplexity_key = pipeline.job_key("ExampleCo", self.DOMAIN)
        self.assertNotEqual(vertex_key, perplexity_key)

    def test_a_fresh_result_is_only_given_to_the_engine_that_made_it(self):
        self._store("perplexity", 40)
        with self._with_engine("vertex_gemini"):
            self.assertIsNone(result_cache.get_cached_result(self.DOMAIN))
            self.assertIsNone(result_cache.get_cached_result_with_id(self.DOMAIN))
            self.assertIsNone(result_cache.get_previous_scores(self.DOMAIN))
        self._store("vertex_gemini", 70)
        with self._with_engine("vertex_gemini"):
            self.assertEqual(result_cache.get_cached_result(self.DOMAIN)["dimensions"][0]["score"], 70)
            self.assertEqual(result_cache.get_previous_scores(self.DOMAIN), {"citation_visibility": 70})
        with self._with_engine("perplexity"):
            self.assertEqual(result_cache.get_cached_result(self.DOMAIN)["dimensions"][0]["score"], 40)

    def test_a_result_made_with_an_older_way_of_asking_is_not_served_again(self):
        self._store("vertex_gemini", 30, method="v1")  # made before the thinking level was set
        self._store("vertex_gemini", 31, method=None)  # stored before the version was recorded: counts as v1
        with self._with_engine("vertex_gemini"):
            self.assertIsNone(result_cache.get_cached_result(self.DOMAIN))
            self.assertIsNone(result_cache.get_cached_result_with_id(self.DOMAIN))
            # but it is still the previous result for a comparison, the provenance tells the page it is not comparable
            self.assertEqual(result_cache.get_previous_scores(self.DOMAIN), {"citation_visibility": 31})
        self._store("vertex_gemini", 72)
        with self._with_engine("vertex_gemini"):
            self.assertEqual(result_cache.get_cached_result(self.DOMAIN)["dimensions"][0]["score"], 72)

    def test_raising_the_method_version_stops_serving_the_stored_result(self):
        self._store("vertex_gemini", 72)
        with self._with_engine("vertex_gemini"):
            self.assertIsNotNone(result_cache.get_cached_result(self.DOMAIN))
            with patch.dict(ANSWER_ENGINE_METHODS, {"vertex_gemini": "v3"}):
                self.assertIsNone(result_cache.get_cached_result(self.DOMAIN))

    def test_a_result_stored_before_the_engine_was_recorded_belongs_to_perplexity(self):
        self._store(None, 55)
        with self._with_engine("perplexity"):
            self.assertEqual(result_cache.get_cached_result(self.DOMAIN)["dimensions"][0]["score"], 55)
        with self._with_engine("vertex_gemini"):
            self.assertIsNone(result_cache.get_cached_result(self.DOMAIN))

    def test_a_stored_result_without_an_engine_answers_with_perplexity(self):
        response = DiagnosisResponse(company_name="A", domain="a.com", dimensions=[], cached_at="2026-11-29T00:00:00")
        self.assertEqual(response.answer_engine, "perplexity")


class DailyLimitTests(DatabaseTestCase):
    def _enqueue(self, name, engine="vertex_gemini", limit=2):
        return jobs.enqueue(f"key-{name}", name, f"{name}.com", [], engine, limit)

    def test_over_the_limit_a_new_diagnosis_is_refused_and_nothing_is_added(self):
        self._enqueue("a")
        self._enqueue("b")
        with self.assertRaises(jobs.DailyLimitReached):
            self._enqueue("c")
        self.assertEqual(jobs.queue_stats()["queued"], 2)

    def test_joining_a_running_job_does_not_use_a_place_and_is_allowed_over_the_limit(self):
        first, created = self._enqueue("a")
        self._enqueue("b")
        again, created_again = self._enqueue("a")
        self.assertEqual((again.id, created, created_again), (first.id, True, False))

    def test_another_engine_has_its_own_count_and_no_limit_means_no_check(self):
        self._enqueue("a")
        self._enqueue("b")
        jobs.enqueue("key-p", "P", "p.com", [], "perplexity", None)
        jobs.enqueue("key-q", "Q", "q.com", [], "perplexity", None)
        self.assertEqual(jobs.queue_stats()["queued"], 4)

    def test_two_requests_at_once_cannot_both_take_the_last_place(self):
        from concurrent.futures import ThreadPoolExecutor

        self._enqueue("a")

        def attempt(name):
            try:
                self._enqueue(name)
                return "ok"
            except jobs.DailyLimitReached:
                return "refused"

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(attempt, [f"n{i}" for i in range(6)]))
        self.assertEqual(sorted(outcomes), ["ok"] + ["refused"] * 5)

    def test_the_route_says_why_in_plain_words_and_still_serves_a_stored_result(self):
        body = lambda name: {"domain": f"{name}.com", "company_name": name}
        one_a_day = Settings(perplexity_api_key=None, deepseek_api_key=None, answer_engine="vertex_gemini", gemini_max_diagnoses_per_day=1)
        with patch("api.diagnose_routes.settings", one_a_day), patch("diagnosis.pipeline.settings", VERTEX):
            first, _ = _jobs.start(body("alpha"))
            status, refused = _jobs.start(body("beta"))
        self.assertEqual(first, 202)
        self.assertEqual(status, 429)
        self.assertIn("come back tomorrow", refused["detail"])
        self.assertNotRegex(refused["detail"], r"[()\[\]{}|—–]")


if __name__ == "__main__":
    unittest.main()
