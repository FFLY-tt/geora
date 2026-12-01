"""A test run must not be changed by the .env file of the developer: only the database address is taken from it."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from shared import config

FILE = "ANSWER_ENGINE=vertex_gemini\nADMIN_TOKEN=from-file\nDEEPSEEK_API_KEY=k\nDATABASE_URL=postgresql://file/db\n"


class EnvFileTests(unittest.TestCase):
    def _load(self, env: dict) -> dict:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text(FILE)
            with patch.object(config, "_ENV_FILE", path), patch.dict(os.environ, env, clear=True):
                config._load_env_file()
                return dict(os.environ)

    def test_in_a_test_run_only_the_database_address_comes_from_the_file(self):
        after = self._load({"GEORA_ENV": "test"})
        self.assertEqual(after["DATABASE_URL"], "postgresql://file/db")
        for name in ("ANSWER_ENGINE", "ADMIN_TOKEN", "DEEPSEEK_API_KEY"):
            self.assertNotIn(name, after)

    def test_a_value_already_in_the_environment_wins_in_a_test_run(self):
        self.assertEqual(self._load({"GEORA_ENV": "test", "DATABASE_URL": "postgresql://ci/db"})["DATABASE_URL"], "postgresql://ci/db")

    def test_outside_a_test_run_the_whole_file_is_read(self):
        after = self._load({})
        self.assertEqual((after["ANSWER_ENGINE"], after["ADMIN_TOKEN"]), ("vertex_gemini", "from-file"))

    def test_the_settings_of_this_run_have_the_defaults(self):
        self.assertEqual(config.settings.answer_engine, "perplexity")
        self.assertFalse(config.settings.admin_token_value())


if __name__ == "__main__":
    unittest.main()
