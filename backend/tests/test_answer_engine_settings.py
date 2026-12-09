"""The answer engine settings: which engines exist, what each needs, and the daily limit."""

import unittest
from unittest.mock import patch

from shared.config import Settings, _load_answer_engine


class AnswerEngineSettingTests(unittest.TestCase):
    def test_the_default_is_perplexity(self):
        with patch.dict("os.environ", {}, clear=False) as env:
            env.pop("ANSWER_ENGINE", None)
            self.assertEqual(_load_answer_engine(), "perplexity")

    def test_vertex_gemini_is_accepted_and_anything_else_is_refused(self):
        with patch.dict("os.environ", {"ANSWER_ENGINE": " Vertex_Gemini "}):
            self.assertEqual(_load_answer_engine(), "vertex_gemini")
        with patch.dict("os.environ", {"ANSWER_ENGINE": "gemini"}):  # the key based engine was never built
            with self.assertRaises(ValueError):
                _load_answer_engine()
        with patch.dict("os.environ", {"ANSWER_ENGINE": "bing"}):
            with self.assertRaises(ValueError):
                _load_answer_engine()

    def test_vertex_gemini_needs_a_project_and_a_model_and_no_key(self):
        base = dict(perplexity_api_key=None, deepseek_api_key=None, answer_engine="vertex_gemini")
        self.assertFalse(Settings(**base, vertex_model="").has_answer_engine_key())
        self.assertFalse(Settings(**base, vertex_project_id="p", vertex_model="").has_answer_engine_key())
        self.assertTrue(Settings(**base, vertex_project_id="p", vertex_model="m").has_answer_engine_key())

    def test_the_daily_limit_defaults_to_ten_and_is_read_from_the_environment(self):
        from shared.config import _load_settings

        with patch.dict("os.environ", {"GEMINI_MAX_DIAGNOSES_PER_DAY": "4"}):
            self.assertEqual(_load_settings().gemini_max_diagnoses_per_day, 4)
        env = {k: v for k, v in __import__("os").environ.items() if k != "GEMINI_MAX_DIAGNOSES_PER_DAY"}
        with patch.dict("os.environ", env, clear=True):
            self.assertEqual(_load_settings().gemini_max_diagnoses_per_day, 10)


if __name__ == "__main__":
    unittest.main()


class ProductionEngineTests(unittest.TestCase):
    """Gemini is the engine in production too. The service account file is checked at the start."""

    def test_gemini_is_allowed_in_production(self):
        from unittest.mock import patch

        from shared import config

        with patch.dict("os.environ", {"GEORA_ENV": "production", "ANSWER_ENGINE": "vertex_gemini"}):
            self.assertEqual(config._load_settings().answer_engine, "vertex_gemini")

    def test_gemini_in_production_needs_a_project_and_a_service_account_file_that_exists(self):
        import tempfile

        from shared import config

        base = dict(perplexity_api_key=None, deepseek_api_key=None, answer_engine="vertex_gemini")
        problems = " ".join(config.production_problems(config.Settings(**base), {}))
        self.assertIn("VERTEX_PROJECT_ID", problems)
        self.assertIn("GOOGLE_APPLICATION_CREDENTIALS", problems)
        self.assertNotIn("PERPLEXITY_API_KEY", problems)  # Perplexity is only needed when it is the engine
        gone = " ".join(config.production_problems(config.Settings(vertex_project_id="p", **base), {"GOOGLE_APPLICATION_CREDENTIALS": "/nope/sa.json"}))
        self.assertIn("does not exist", gone)
        with tempfile.NamedTemporaryFile() as handle:
            ready = " ".join(config.production_problems(config.Settings(vertex_project_id="p", **base), {"GOOGLE_APPLICATION_CREDENTIALS": handle.name}))
        self.assertNotIn("GOOGLE_APPLICATION_CREDENTIALS", ready)
        self.assertNotIn("VERTEX_PROJECT_ID", ready)

    def test_perplexity_is_allowed_in_production(self):
        from unittest.mock import patch

        from shared import config

        with patch.dict("os.environ", {"GEORA_ENV": "production", "ANSWER_ENGINE": "perplexity"}):
            self.assertEqual(config._load_settings().answer_engine, "perplexity")
