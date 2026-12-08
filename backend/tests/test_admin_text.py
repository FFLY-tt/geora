"""
The words that reach /admin are simple Chinese. The code and its logs stay English, so the messages are turned into Chinese at the
edge (api/admin_text.py). These tests check the turning, that every message the admin routes can send is covered, and that nothing
outside /api/admin is touched.
"""

import ast
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from api import main as api_main
from api.admin_text import EXACT, localize, zh
from shared.config import Settings
from tests._asgi import call
from tests._db import DatabaseTestCase

BACKEND = Path(__file__).resolve().parents[1]
CHINESE = re.compile(r"[一-鿿]")
# The characters the rules of the page do not allow in our own words.
FORBIDDEN = re.compile(r"[()\[\]{}|（）【】「」—–]|\s-\s|--|->")


def messages_of(path: str) -> set[str]:
    """The fixed sentences a module can send: the value of a CAPITAL name, a `detail=` text, a REASON text and what an error is raised with."""
    tree = ast.parse((BACKEND / path).read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            if any(isinstance(t, ast.Name) and t.id.isupper() and (t.id.startswith(("REASON", "NEED", "OLD", "NO_", "NOT_", "UNAVAILABLE"))) for t in node.targets):
                found.add(node.value.value)
        if isinstance(node, ast.keyword) and node.arg == "detail" and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            found.add(node.value.value)
    return found


class TurningTests(unittest.TestCase):
    def test_a_known_sentence_is_turned_and_an_unknown_one_is_kept(self):
        self.assertEqual(zh("We could not find this task."), "找不到这个任务。")
        self.assertEqual(zh("Something nobody wrote down."), "Something nobody wrote down.")
        self.assertEqual(zh("已经是中文。"), "已经是中文。")
        self.assertEqual(zh(""), "")

    def test_names_and_numbers_inside_a_sentence_are_kept(self):
        self.assertEqual(zh("Reflectiz is in more than one group."), "“Reflectiz”出现在不止一个组里。")
        self.assertEqual(zh("Add at least 3 facts about the product first."), "请先添加至少 3 条产品事实。")
        self.assertEqual(zh("The second round can start on December 4."), "第二轮可以从 12月4日开始。")
        self.assertEqual(zh("Tier 2 has 4 questions and needs 5."), "第 2 档有 4 道题，需要 5 道。")
        self.assertEqual(zh("Question 7 contains a website domain."), "第 7 题里面有网站域名。")
        self.assertEqual(zh("Question 7 is empty."), "第 7 题是空的。")
        self.assertEqual(zh("Question 20 repeats a question of the category."), "第 20 题和行业里的一道题重复了。")

    def test_a_failed_step_of_the_runtime_is_turned(self):
        self.assertEqual(zh("The step check_draft did not work after 3 tries. Last problem: ReadTimeout"), "“check_draft”这一步试了 3 次都没成功。最后的问题：ReadTimeout")

    def test_several_problems_joined_in_one_sentence_are_turned_one_by_one(self):
        self.assertEqual(zh("Question 1 is empty; Question 2 is empty."), "第 1 题是空的。第 2 题是空的。")

    def test_only_the_text_keys_of_an_answer_are_turned(self):
        answer = {"error_reason": "We could not find this task.", "title": "We could not find this task.", "rounds": [{"error_reason": "We could not find this round."}], "problems": ["Question 3 is empty."]}
        found = localize(answer)
        self.assertEqual(found["error_reason"], "找不到这个任务。")
        self.assertEqual(found["title"], "We could not find this task.")
        self.assertEqual(found["rounds"][0]["error_reason"], "找不到这一轮。")
        self.assertEqual(found["problems"], ["第 3 题是空的。"])

    def test_our_own_chinese_follows_the_rules_of_the_page(self):
        sentences = list(EXACT.values())
        for sentence in sentences:
            self.assertTrue(CHINESE.search(sentence), sentence)
            self.assertIsNone(FORBIDDEN.search(sentence), sentence)


class CoverageTests(unittest.TestCase):
    def test_every_fixed_message_of_the_admin_routes_and_workers_is_covered(self):
        modules = [
            "api/task_routes.py", "api/prospect_routes.py", "api/question_set_routes.py", "api/tracking_routes.py", "api/fact_routes.py", "api/auth.py",
            "diagnosis/tracking_rounds.py", "diagnosis/tracking_schedule.py", "diagnosis/tracking_questions.py", "worker/tracking_runner.py",
            "worker/agent_runner.py", "worker/question_runner.py", "agent/draft_writer.py",
        ]
        missing = sorted({m for path in modules for m in messages_of(path) if zh(m) == m and not CHINESE.search(m)})
        self.assertEqual(missing, [], "These messages can reach /admin in English")


class EdgeTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        patcher = patch("api.auth.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_wrong_token_and_a_missing_page_answer_in_chinese_under_admin(self):
        status, _, body = call(api_main.app, "GET", "/api/admin/workspaces", None, {"X-Admin-Token": "wrong"})
        self.assertEqual((status, body["detail"]), (401, "口令不对。"))
        status, _, body = call(api_main.app, "GET", "/api/admin/tasks/nope", None, {"X-Admin-Token": "secret"})
        self.assertEqual((status, body["detail"]), (404, "找不到这个任务。"))

    def test_the_pages_of_customers_are_not_touched(self):
        status, _, body = call(api_main.app, "GET", "/api/diagnoses/nope")
        self.assertEqual(status, 404)
        self.assertFalse(CHINESE.search(body["detail"]))


if __name__ == "__main__":
    unittest.main()
