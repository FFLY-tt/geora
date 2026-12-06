"""
Every question is sent to the AI alone, so it must say what kind of product it is about. A question with none of the words of the
category, or one that points at the category with "this kind of tool", is refused. The example questions of the prompt pass.
"""

import unittest

from api.admin_text import zh
from diagnosis import question_review
from diagnosis.engines import tiered_questions as tq

CRM_TERMS = ["CRM", "customer relationship management", "leads", "sales pipeline"]
GROUPS = {"HubSpot": [], "Salesforce": [], "Zoho CRM": [], "Pipedrive": [], "Freshsales": []}
ALLOWED = [n for main, aliases in GROUPS.items() for n in (main, *aliases)]


def issues(tier, question, terms=CRM_TERMS):
    return tq._tier_issues(tier, question, [], ALLOWED, [], terms)


class CategoryWordTests(unittest.TestCase):
    def test_a_question_without_a_word_of_the_category_is_refused(self):
        found = issues(1, "How much do these software tools usually cost?")
        self.assertIn("does not say what kind of product it asks about", found)

    def test_a_word_of_the_category_passes_in_any_case_and_as_a_whole_word_only(self):
        self.assertEqual(issues(1, "What is the best crm for a small team?"), [])
        self.assertIn("does not say what kind of product it asks about", issues(1, "Which scrm platform is best for a small team?"))

    def test_a_category_with_no_words_is_not_judged(self):
        self.assertEqual(issues(1, "What is the best software for a small team?", terms=[]), [])

    def test_a_tier_3_question_may_name_a_competitor_instead(self):
        self.assertEqual(issues(3, "What is a good alternative to HubSpot for a small sales team that finds it too expensive?"), [])

    def test_a_tier_2_question_cannot_use_a_name_in_place_of_the_category(self):
        self.assertIn("does not say what kind of product it asks about", issues(2, "What should a remote team of 10 people use to follow up?"))


class ValidQuestionTests(unittest.TestCase):
    def test_a_plural_of_a_category_word_counts(self):
        self.assertEqual(issues(1, "Which CRMs are best for a small team?"), [])

    def test_valid_questions_near_the_vague_phrases_pass(self):
        for question in (
            "What CRM is best for a team that product managers can set up fast?",
            "Which one-person friendly CRM is the easiest to learn?",
            "What CRM do teams that software developers run use?",
        ):
            with self.subTest(question):
                self.assertEqual(issues(1, question), [])


class VaguePhraseTests(unittest.TestCase):
    PHRASES = [
        "Which one is the easiest to learn for a CRM beginner?",
        "How much does this kind of tool cost for a CRM user?",
        "Are these tools worth it for CRM beginners?",
        "Which tool in this category is best for CRM users?",
        "I need a tool like this for my CRM leads. What do you suggest?",
        "What type of software is this CRM? Which of these is cheapest?",
    ]

    def test_a_phrase_that_points_at_a_category_is_refused_even_when_a_category_word_is_there(self):
        for question in self.PHRASES:
            with self.subTest(question):
                self.assertTrue(any(i.startswith("points at the product with a vague phrase") for i in issues(1, question)), issues(1, question))

    def test_a_vague_phrase_is_refused_when_the_category_has_no_words(self):
        self.assertTrue(issues(1, "Which one should I pick?", terms=[]))


class ExampleTests(unittest.TestCase):
    def test_every_example_of_the_prompt_passes_the_rules(self):
        for tier, examples in tq.EXAMPLE_QUESTIONS.items():
            self.assertEqual(len(examples), tq.PER_TIER)
            for question in examples:
                with self.subTest(question):
                    self.assertEqual(issues(tier, question), [])

    def test_the_prompts_carry_the_examples_and_the_rule(self):
        for tier in tq.TIERS:
            prompt = tq._prompt(tier, tq.PER_TIER)
            self.assertIn(tq.EXAMPLE_QUESTIONS[tier][0], prompt)
            self.assertIn("this kind of tool", prompt)
            self.assertIn("sent to the AI on its own", prompt)

    def test_the_review_prompts_ask_for_questions_that_stand_alone(self):
        for tier in tq.TIERS:
            self.assertIn("this kind of tool", tq._review_prompt(tier))

    def test_tier_1_asks_for_a_product_when_it_looks_at_a_problem(self):
        prompt = tq._prompt(1, tq.PER_TIER)
        self.assertIn("How can a small business stop losing track of leads and follow-ups in spreadsheets?", prompt)
        self.assertNotIn("the main pain", prompt)


class SetCheckTests(unittest.TestCase):
    def test_a_set_with_a_question_without_the_category_cannot_be_ready(self):
        questions = list(tq.EXAMPLE_QUESTIONS[1] + tq.EXAMPLE_QUESTIONS[2] + tq.EXAMPLE_QUESTIONS[3])
        questions[9] = "Which software is the easiest for a solo founder to learn?"
        result = question_review.check_set(questions, [1] * 5 + [2] * 5 + [3] * 5, [], ALLOWED, [], GROUPS, CRM_TERMS)
        self.assertFalse(result["ready"])
        self.assertEqual(result["by_question"][9], ["does not say what kind of product it asks about"])

    def test_the_example_set_is_ready(self):
        questions = list(tq.EXAMPLE_QUESTIONS[1] + tq.EXAMPLE_QUESTIONS[2] + tq.EXAMPLE_QUESTIONS[3])
        result = question_review.check_set(questions, [1] * 5 + [2] * 5 + [3] * 5, [], ALLOWED, [], GROUPS, CRM_TERMS)
        self.assertEqual(result["problems"], [])
        self.assertTrue(result["ready"])


class AdminTextTests(unittest.TestCase):
    def test_the_founder_reads_the_reason_in_chinese(self):
        self.assertEqual(zh("does not say what kind of product it asks about"), "这道题没写清楚是什么产品，单独问 AI 时它看不懂")
        self.assertEqual(zh("points at the product with a vague phrase: 'this kind of tool'"), "这道题没写清楚是什么产品，单独问 AI 时它看不懂")
        self.assertEqual(zh("Question 4 does not say what kind of product it asks about."), "第 4 题没写清楚是什么产品，单独问 AI 时它看不懂。")


if __name__ == "__main__":
    unittest.main()
