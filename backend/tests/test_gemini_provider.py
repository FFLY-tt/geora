"""The Gemini provider: the key stays in a header, a used up quota stops the call at once, and the settings are read plainly."""

import logging
import unittest
from unittest.mock import patch

import requests

from shared import providers
from shared.config import Settings, _load_answer_engine
from tests._db import DatabaseTestCase


def _response(status: int, body: bytes = b"{}") -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = body
    return response


SETTINGS = Settings(perplexity_api_key="p", deepseek_api_key="d", gemini_api_key="g-secret-key", gemini_model="gemini-test")


class GeminiCallTests(DatabaseTestCase):
    def test_the_key_is_in_a_header_and_never_in_the_address(self):
        with patch.object(providers.core, "settings", SETTINGS), \
             patch.object(providers.core.outbound_http, "post", return_value=_response(200)) as post:
            providers.gemini_generate({"contents": []}, purpose="answer")
        url = post.call_args.args[0]
        self.assertTrue(url.endswith("/v1beta/models/gemini-test:generateContent"))
        self.assertNotIn("g-secret-key", url)
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "g-secret-key")

    def test_a_used_up_quota_is_not_retried_and_stops_the_diagnosis(self):
        with patch.object(providers.core, "settings", SETTINGS), \
             patch.object(providers.core.outbound_http, "post", return_value=_response(429)) as post, \
             self.assertLogs("shared.providers.core", level=logging.ERROR) as logs:
            providers.core.outbound_http.set_run_id("run-q")
            with self.assertRaises(providers.ProviderQuotaError) as caught:
                providers.gemini_generate({"contents": []}, purpose="answer")
        self.assertEqual(post.call_args.kwargs["retry_429"], False)
        self.assertEqual(post.call_count, 1)
        self.assertIsInstance(caught.exception, providers.ProviderAuthError)  # the job runner fails it at once
        self.assertIn("gemini", "\n".join(logs.output))
        self.assertNotIn("g-secret-key", "\n".join(logs.output) + str(caught.exception))
        self.assertIsNotNone(providers.take_auth_failure("run-q"))

    def test_a_429_from_another_provider_is_still_retried_by_the_client(self):
        with patch.object(providers.core, "settings", SETTINGS), \
             patch.object(providers.core.outbound_http, "post", return_value=_response(429)) as post:
            response = providers.deepseek_chat({"model": "m"}, purpose="judgment")
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("retry_429", post.call_args.kwargs)  # the client keeps its normal retries

    def test_no_model_chosen_refuses_to_call(self):
        with patch.object(providers.core, "settings", Settings(perplexity_api_key="p", deepseek_api_key="d", gemini_api_key="g")):
            with self.assertRaises(RuntimeError):
                providers.gemini_generate({"contents": []}, purpose="answer")


class AnswerEngineSettingTests(unittest.TestCase):
    def test_the_default_is_perplexity(self):
        with patch.dict("os.environ", {}, clear=False) as env:
            env.pop("ANSWER_ENGINE", None)
            self.assertEqual(_load_answer_engine(), "perplexity")

    def test_gemini_is_accepted_and_anything_else_is_refused(self):
        with patch.dict("os.environ", {"ANSWER_ENGINE": " Gemini "}):
            self.assertEqual(_load_answer_engine(), "gemini")
        with patch.dict("os.environ", {"ANSWER_ENGINE": "bing"}):
            with self.assertRaises(ValueError):
                _load_answer_engine()

    def test_gemini_needs_a_key_and_a_model(self):
        self.assertFalse(Settings(perplexity_api_key=None, deepseek_api_key=None, answer_engine="gemini", gemini_api_key="g").has_answer_engine_key())
        self.assertTrue(Settings(perplexity_api_key=None, deepseek_api_key=None, answer_engine="gemini", gemini_api_key="g", gemini_model="m").has_answer_engine_key())


if __name__ == "__main__":
    unittest.main()
