"""
The AI suggestions for the competitor list: one fixed call for the new names, shown as a pre selected list that nothing saves, and
a review log that keeps what the AI suggested and what the person decided as two lines. The model is a fake.
"""

from unittest.mock import patch

import requests

from diagnosis import competitor_candidates as candidates
from diagnosis.engines import citation_engine
from shared.db.repositories import competitor_lists, question_sets
from tests.test_question_review import CATEGORY_ID, ReviewCase


def model(products, hints):
    """A fake DeepSeek: the first kind of call lists products, the second one gives a hint for each name of its list."""
    calls = {"products": 0, "suggest": 0, "asked": []}

    def reply(system_prompt, user):
        if system_prompt.startswith("You help a founder"):
            calls["suggest"] += 1
            asked = [line.split(". ", 1)[1] for line in user.split("NAMES\n", 1)[1].splitlines()]
            calls["asked"].append(asked)
            return {"names": [{"name": n, **hints.get(n, {"direct_competitor": False, "same_as": None, "reason": "不是这个行业的产品"})} for n in asked]}
        calls["products"] += 1
        return {"products": list(products)}

    return reply, calls


HINTS = {
    "Jscrambler": {"direct_competitor": True, "same_as": None, "reason": ""},
    "Reflectiz": {"direct_competitor": True, "same_as": None, "reason": ""},
    "Source Defense": {"direct_competitor": True, "same_as": None, "reason": ""},
    "Cookiebot": {"direct_competitor": False, "same_as": None, "reason": "这是同意管理工具，不是脚本监控"},
    "Acme Guard": {"direct_competitor": True, "same_as": "Jscrambler", "reason": ""},
}
PRODUCTS = ("Jscrambler", "Reflectiz", "Source Defense", "Acme Guard")


class SuggestionTests(ReviewCase):
    def setUp(self):
        super().setUp()
        self._quiet.stop()  # these tests use the real suggestions with a fake model

    def find(self, hints=HINTS, products=PRODUCTS, **kwargs):
        reply, calls = model(products, hints)
        with patch.object(citation_engine, "_post_deepseek_json", side_effect=reply):
            return candidates.extract(CATEGORY_ID), calls

    def test_each_name_gets_a_suggestion_and_nothing_is_saved(self):
        found, calls = self.find()
        by_name = {c["name"]: c.get("suggestion") for c in found["candidates"]}
        self.assertEqual(by_name["Jscrambler"]["direct"], True)
        self.assertEqual(by_name["Cookiebot"], {"direct": False, "same_as": None, "reason": "这是同意管理工具，不是脚本监控", "method_version": "s1"})
        self.assertEqual(by_name["Acme Guard"]["same_as"], "Jscrambler")
        self.assertEqual((found["status"], found["selected"], found["aliases"]), ("candidates", [], {}))
        self.assertEqual(calls["suggest"], 1)
        self.assertNotIn("decided", found["candidates"][0])

    def test_a_name_the_model_made_up_or_a_pointer_to_itself_is_dropped(self):
        hints = {**HINTS, "Reflectiz": {"direct_competitor": True, "same_as": "Reflectiz", "reason": ""},
                 "Source Defense": {"direct_competitor": True, "same_as": "Not In The List", "reason": ""}}
        found, _ = self.find(hints)
        by_name = {c["name"]: c.get("suggestion") for c in found["candidates"]}
        self.assertIsNone(by_name["Reflectiz"]["same_as"])
        self.assertIsNone(by_name["Source Defense"]["same_as"])

    def test_two_names_that_point_at_each_other_keep_one_pointer(self):
        hints = {**HINTS, "Jscrambler": {"direct_competitor": True, "same_as": "Acme Guard", "reason": ""}}
        found, _ = self.find(hints)
        pointers = {c["name"]: c["suggestion"]["same_as"] for c in found["candidates"] if c.get("suggestion") and c["suggestion"]["same_as"]}
        self.assertEqual(len(pointers), 1)

    def test_the_reason_is_short_and_a_missing_reason_gets_a_plain_one(self):
        hints = {**HINTS, "Cookiebot": {"direct_competitor": False, "same_as": None, "reason": "很" * 100}, "Reflectiz": {"direct_competitor": False, "reason": ""}}
        found, _ = self.find(hints)
        by_name = {c["name"]: c["suggestion"] for c in found["candidates"] if c.get("suggestion")}
        self.assertEqual(len(by_name["Cookiebot"]["reason"]), candidates.MAX_REASON_CHARS)
        self.assertTrue(by_name["Reflectiz"]["reason"])

    def test_a_model_that_is_down_gives_no_suggestion_and_the_search_still_works(self):
        def reply(system_prompt, user):
            if system_prompt.startswith("You help a founder"):
                raise requests.ConnectionError("down")
            return {"products": list(PRODUCTS)}

        with patch.object(citation_engine, "_post_deepseek_json", side_effect=reply):
            found = candidates.extract(CATEGORY_ID)
        self.assertGreater(len(found["candidates"]), 0)
        self.assertTrue(all("suggestion" not in c for c in found["candidates"]))

    def test_the_same_search_again_calls_no_model_for_suggestions(self):
        self.find()
        _, calls = self.find()
        self.assertEqual(calls["suggest"], 0)

    def test_a_saved_list_keeps_the_decisions_and_only_new_names_get_suggestions(self):
        self.find()
        competitor_lists.review(CATEGORY_ID, ["Reflectiz"], [], [], "founder")
        before = competitor_lists.get(CATEGORY_ID)
        reply, calls = model((*PRODUCTS, "Brand New Tool"), {**HINTS, "Brand New Tool": {"direct_competitor": True, "same_as": None, "reason": ""}})
        # A new answer brings a new name.
        with patch.object(citation_engine, "_post_deepseek_json", side_effect=reply), patch.object(
            candidates.tiered_questions, "category_answers", return_value=[*self.answers(), "Another good one is Brand New Tool."]
        ):
            after = candidates.extract(CATEGORY_ID)
        self.assertEqual(after["selected"], before["selected"])
        self.assertEqual(after["status"], "approved")
        old = {c["name"]: c for c in before["candidates"]}
        new = {c["name"]: c for c in after["candidates"]}
        for name in old:
            self.assertEqual(new[name].get("suggestion"), old[name].get("suggestion"))
            self.assertTrue(new[name]["decided"])
        self.assertEqual(calls["asked"], [["Brand New Tool"]])
        self.assertNotIn("decided", new["Brand New Tool"])
        self.assertTrue(new["Brand New Tool"]["suggestion"]["direct"])

    def answers(self):
        from tests.test_question_review import ANSWERS

        return list(ANSWERS)

    def test_the_review_log_keeps_the_suggestion_and_the_decision_apart(self):
        self.find()
        competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Cookiebot"], [], [], "anna", [{"name": "Jscrambler", "aliases": ["Acme Guard"]}])
        lines = [r for r in question_sets.list_reviews(CATEGORY_ID) if r["action"].startswith("competitors_")]
        self.assertEqual([(r["actor"], r["action"]) for r in lines], [("AI", "competitors_suggested"), ("anna", "competitors_decided")])
        self.assertIn("Cookiebot", lines[0]["detail"]["not_direct"])
        self.assertEqual(lines[0]["detail"]["same_as"], {"Acme Guard": "Jscrambler"})
        decided = lines[1]["detail"]
        self.assertIn("Jscrambler", decided["kept"])
        # She kept Cookiebot, which the AI did not suggest, and dropped Reflectiz and Source Defense, which it did.
        self.assertEqual(decided["differs_from_suggestion"], ["Cookiebot", "Reflectiz", "Source Defense"])

    def test_a_decision_that_follows_the_suggestion_has_no_difference(self):
        self.find()
        competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Reflectiz", "Source Defense"], [], [], "anna", [{"name": "Jscrambler", "aliases": ["Acme Guard"]}])
        last = [r for r in question_sets.list_reviews(CATEGORY_ID) if r["action"] == "competitors_decided"][-1]
        self.assertEqual(last["detail"]["differs_from_suggestion"], [])
