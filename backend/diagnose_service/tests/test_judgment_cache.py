"""
Tests for engines._judgment_cache.

Database-backed cache logic (the judgments table in the test database): no network and no mocking.
"""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

_THIS_DIR = Path(__file__).resolve().parent
_SERVICE_DIR = _THIS_DIR.parent  # backend/diagnose_service
_BACKEND_DIR = _SERVICE_DIR.parent  # backend/

sys.path.insert(0, str(_BACKEND_DIR))
sys.path.insert(0, str(_SERVICE_DIR))

import engines._judgment_cache as judgment_cache  # noqa: E402
from _db import DatabaseTestCase  # noqa: E402
from shared.db import DatabaseUnavailable  # noqa: E402
from shared.db.repositories import judgments as judgments_repo  # noqa: E402


class JudgmentCacheTests(DatabaseTestCase):
    def test_miss_on_empty_cache(self):
        key = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some text")
        self.assertIsNone(judgment_cache.get_cached_judgment("evidence_density", key))

    def test_round_trip_save_and_get(self):
        key = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some text")
        judgment_cache.save_judgment("evidence_density", key, {"score": 55, "items": []})

        cached = judgment_cache.get_cached_judgment("evidence_density", key)

        self.assertEqual(cached, {"score": 55, "items": []})

    def test_same_namespace_version_model_and_input_produces_same_key(self):
        key1 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some text")
        key2 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some text")

        self.assertEqual(key1, key2)

    def test_different_input_produces_different_key(self):
        key1 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some text")
        key2 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some textX")

        self.assertNotEqual(key1, key2)

    def test_different_prompt_version_produces_different_key(self):
        key1 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some text")
        key2 = judgment_cache.make_judgment_cache_key("evidence_density", "v2", "deepseek-chat", "some text")

        self.assertNotEqual(key1, key2)

    def test_different_namespace_produces_different_key(self):
        key1 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some text")
        key2 = judgment_cache.make_judgment_cache_key("topic_relevance", "v1", "deepseek-chat", "some text")

        self.assertNotEqual(key1, key2)

    def test_different_model_produces_different_key(self):
        key1 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some text")
        key2 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-v2", "some text")

        self.assertNotEqual(key1, key2)

    def test_namespaces_do_not_see_each_other(self):
        key_a = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "x")
        key_b = judgment_cache.make_judgment_cache_key("topic_relevance", "v1", "deepseek-chat", "x")
        judgment_cache.save_judgment("evidence_density", key_a, {"score": 1})
        judgment_cache.save_judgment("topic_relevance", key_b, {"classification": "missing"})

        self.assertEqual(judgment_cache.get_cached_judgment("evidence_density", key_a), {"score": 1})
        self.assertIsNone(judgment_cache.get_cached_judgment("topic_relevance", key_a))

    def test_database_down_is_a_miss_and_a_skipped_save_not_a_crash(self):
        with patch.object(judgments_repo, "session_scope", side_effect=DatabaseUnavailable()):
            self.assertIsNone(judgment_cache.get_cached_judgment("evidence_density", "k"))
            judgment_cache.save_judgment("evidence_density", "k", {"score": 1})

    def test_unique_constraint_keeps_the_first_when_two_saves_race(self):
        self.assertTrue(judgments_repo.add_judgment("evidence_density", "k", {"score": 1}))
        self.assertFalse(judgments_repo.add_judgment("evidence_density", "k", {"score": 2}))
        self.assertEqual(judgment_cache.get_cached_judgment("evidence_density", "k"), {"score": 1})

    def test_expired_judgment_is_not_served(self):
        past = datetime.now(timezone.utc) - timedelta(hours=2)
        judgments_repo.add_judgment("evidence_density", "old", {"score": 1}, created_at=past - timedelta(hours=1), expires_at=past)
        judgments_repo.add_judgment("evidence_density", "new", {"score": 2}, expires_at=datetime.now(timezone.utc) + timedelta(hours=1))

        self.assertIsNone(judgment_cache.get_cached_judgment("evidence_density", "old"))
        self.assertEqual(judgment_cache.get_cached_judgment("evidence_density", "new"), {"score": 2})

    def test_existing_judgment_is_never_overwritten(self):
        key = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "some text")
        judgment_cache.save_judgment("evidence_density", key, {"score": 10})
        judgment_cache.save_judgment("evidence_density", key, {"score": 99})

        self.assertEqual(judgment_cache.get_cached_judgment("evidence_density", key), {"score": 10})

    def test_multiple_entries_coexist(self):
        key1 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "page A")
        key2 = judgment_cache.make_judgment_cache_key("evidence_density", "v1", "deepseek-chat", "page B")
        judgment_cache.save_judgment("evidence_density", key1, {"score": 10})
        judgment_cache.save_judgment("evidence_density", key2, {"score": 90})

        self.assertEqual(judgment_cache.get_cached_judgment("evidence_density", key1), {"score": 10})
        self.assertEqual(judgment_cache.get_cached_judgment("evidence_density", key2), {"score": 90})


if __name__ == "__main__":
    unittest.main()
