"""
Question sets in three tiers and the rule about names: tiers 1 and 2 name nothing, tier 3 may name a competitor, the company
being tested is never named, a tier 3 question that names it is left out and not counted, and an old version never changes.
Every DeepSeek, Perplexity and Gemini call is replaced. Nothing leaves the machine.
"""

import unittest
from unittest.mock import patch

import diagnosis.engines.citation_engine as citation_engine
import diagnosis.engines._question_sets as question_sets
from diagnosis.engines import tiered_questions as tq
from shared.config import Settings
from tests._db import DatabaseTestCase
from tests.test_citation_engine import _FAKE_PLAIN_FINDING, _canned_response

CATEGORY = "browser side security and privacy compliance monitoring"
BRANDS = [{"company_name": "Acme", "domain": "acme.com"}]
COMPETITORS = ["Jscrambler", "Reflectiz", "Source Defense", "Cside", "Harmonic"]

TIER1 = [
    "What is the best tool to monitor third party scripts on a checkout page?",
    "Which software detects card skimming code on an ecommerce site?",
    "Best PCI DSS 4.0 compliance tools for a mid sized retailer?",
    "Client side security platforms for a team with no security staff?",
    "Which monitoring software alerts me when a vendor script changes?",
]
TIER2 = [
    "Best script monitoring tool for a healthcare provider website?",
    "Which privacy compliance software suits a small online shop with many marketing tags?",
    "What software should a SaaS startup choose to prove compliance to auditors?",
    "Top rated tools for auditing JavaScript on a banking site?",
    "Which platform is best for an agency managing many client websites?",
]
TIER3 = [
    "What is a good alternative to Jscrambler for a mid sized retailer?",
    "Reflectiz is too expensive for our small team. What are the best alternatives?",
    "Which script protection tool is better than Source Defense for a bank?",
    "Is there an alternative to Cside that works without an agent?",
    "What is a good alternative to Harmonic for PCI compliance on a checkout page?",
]
ALL = TIER1 + TIER2 + TIER3
TIERS = [1] * 5 + [2] * 5 + [3] * 5


def _pass(_category, questions, existing_questions=(), system_prompt=None):
    return [{"passes": True, "reason": "ok"} for _ in questions]


def _asker(batches):
    """An `ask` that gives the next prepared batch for each tier, and counts the calls."""
    calls = []

    def ask(tier, category, allowed, feedback=()):
        calls.append(tier)
        ask.feedback.append(feedback)
        queue = batches[tier]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    ask.calls = calls
    ask.feedback = []
    return ask


def _one(batches=None):
    """An `ask_one` that gives, for tier 3, the prepared question that names the competitor it was asked for, and otherwise the next unused one."""
    batches = batches or {1: TIER1, 2: TIER2, 3: TIER3}

    def ask_one(tier, category, allowed, others, refused, competitor=None):
        ask_one.calls.append((tier, competitor))
        for question in batches[tier]:
            if competitor and tq.plain_name(competitor) not in question:
                continue
            if question not in others and not any(question in r for r in refused):
                return question
        raise ValueError("no prepared question")

    ask_one.calls = []
    return ask_one


def hooks(**batches):
    """The model calls of a draft, replaced: the batches of tiers 1 and 2 are asked, the rest one by one, and every review passes."""
    return {"ask": _asker({1: [TIER1], 2: [TIER2], 3: [TIER3], **batches}), "ask_one_question": _one(), "review": _pass}


class NameRuleTests(unittest.TestCase):
    def issues(self, tier, question, brands=BRANDS, allowed=COMPETITORS):
        return tq._tier_issues(tier, question, brands, allowed)

    def test_tier_1_and_2_refuse_any_product_name(self):
        for tier in (1, 2):
            self.assertTrue(self.issues(tier, "What is the best alternative to Jscrambler for a shop?"))
            self.assertTrue(self.issues(tier, "Which tool is better than OneTrust for cookies?"))
            self.assertEqual(self.issues(tier, "Which software detects card skimming code on an ecommerce site?"), [])

    def test_tier_3_allows_a_competitor_from_the_list(self):
        self.assertEqual(self.issues(3, "What is a good alternative to Jscrambler for a retailer?"), [])
        self.assertEqual(self.issues(3, "Reflectiz is too expensive for us. What are the best alternatives?"), [])
        self.assertEqual(self.issues(3, "Which tool is easier to set up than Jscrambler for a small team?"), [])

    def test_a_name_of_several_words_is_one_allowed_name(self):
        self.assertEqual(self.issues(3, "Is Google Tag Manager enough, or should a bank use Jscrambler instead of it?", allowed=["Google Tag Manager", "Jscrambler"]), [])
        self.assertTrue(self.issues(3, "Is Google Tag Manager enough, or should a bank use Jscrambler instead of it?", allowed=["Jscrambler"]))

    def test_tier_3_refuses_a_product_that_is_not_in_the_list(self):
        self.assertTrue(self.issues(3, "What is a good alternative to OneTrust for a retailer?"))

    def test_the_own_name_is_refused_in_every_tier(self):
        for tier in (1, 2, 3):
            self.assertTrue(self.issues(tier, "Is Acme the best tool for a shop?"), tier)
            self.assertTrue(self.issues(tier, "What is a good alternative to acme.com for a shop?"), tier)

    def test_tier_3_still_has_to_be_about_choosing(self):
        self.assertTrue(self.issues(3, "How do I install Jscrambler on my site?"))

    def test_tier_3_asks_for_an_alternative_and_never_sets_two_products_against_each_other(self):
        self.assertIn("sets two products against each other instead of asking for an alternative", self.issues(3, "Reflectiz vs Source Defense for a small team?"))
        self.assertIn("sets two products against each other instead of asking for an alternative", self.issues(3, "Jscrambler versus Reflectiz, which is an alternative?"))
        self.assertIn("does not ask for an alternative", self.issues(3, "Is Jscrambler a good tool for a small team?"))

    def test_no_question_has_a_year(self):
        for tier in (1, 2, 3):
            self.assertIn("contains a year", self.issues(tier, "What is the best alternative to Jscrambler in 2026?"))

    def test_a_name_on_the_saved_list_is_never_taken_for_a_website(self):
        allowed = ["Monday.com", "Jscrambler"]
        self.assertEqual(self.issues(3, "What is a good alternative to Monday.com for a small team?", allowed=allowed), [])
        # Written without the ending, it is the same competitor.
        self.assertEqual(self.issues(3, "What is a good alternative to Monday for a small team?", allowed=allowed), [])
        # A website that is not on the list is still refused.
        self.assertIn("contains a website domain", self.issues(3, "What is a good alternative to Jscrambler or example.com?", allowed=allowed))
        self.assertIn("contains a website domain", self.issues(1, "Which tool is best, according to example.com?", allowed=allowed))

    def test_tier_1_questions_from_different_angles_are_not_repeats_but_the_same_question_is(self):
        first = "What is the best CRM software right now for small teams?"
        angle = "What is the most affordable CRM software that has a free plan for small teams?"
        self.assertIsNone(tq.repeat_of(1, angle, [first]))
        self.assertEqual(tq.repeat_of(1, "What is the best CRM software right now for small teams?", [first]), first)
        self.assertEqual(tq.repeat_of(1, "What's the best CRM software right now for small teams", [first]), first)


class GenerationTests(unittest.TestCase):
    def generate(self, batches, **kwargs):
        ask = _asker(batches)
        record, attempts = tq.generate_tiered_question_set(CATEGORY, BRANDS, COMPETITORS, ask=ask, review=_pass, **kwargs)
        return record, attempts, ask

    def test_a_set_has_five_questions_in_each_tier_in_order_and_is_locked(self):
        record, attempts, ask = self.generate({1: [TIER1], 2: [TIER2], 3: [TIER3]})
        self.assertEqual(record["questions"], ALL)
        self.assertEqual(record["tiers"], TIERS)
        self.assertEqual(record["status"], "frozen")
        self.assertEqual(record["generation_method_version"], "v5")
        self.assertEqual(record["competitor_names"], COMPETITORS)
        self.assertEqual(ask.calls, [1, 2, 3])
        self.assertEqual(len(attempts), 1)

    def test_a_tier_with_the_wrong_count_never_passes(self):
        record, attempts, _ = self.generate({1: [TIER1[:4]], 2: [TIER2], 3: [TIER3]})
        self.assertIsNone(record)
        self.assertEqual(len(attempts), tq.MAX_ATTEMPTS)
        self.assertFalse(attempts[0]["tiers"][0]["right_count"])

    def test_a_tier_that_fails_is_asked_again_and_the_tiers_that_passed_are_kept(self):
        bad = TIER2[:4] + ["Is OneTrust the best tool for a shop?"]
        record, attempts, ask = self.generate({1: [TIER1], 2: [bad, TIER2], 3: [TIER3]})
        self.assertEqual(record["questions"], ALL)
        self.assertEqual(ask.calls, [1, 2, 3, 2])
        self.assertEqual([t["tier"] for t in attempts[1]["tiers"]], [2])

    def test_a_tier_that_failed_is_asked_again_with_the_reasons(self):
        bad = TIER2[:4] + ["Is OneTrust the best tool for a shop?"]
        _, _, ask = self.generate({1: [TIER1], 2: [bad, TIER2], 3: [TIER3]})
        self.assertEqual(ask.feedback[:3], [(), (), ()])
        self.assertEqual(len(ask.feedback[3]), 1)
        self.assertIn("OneTrust", ask.feedback[3][0])

    def test_a_name_in_tier_1_is_never_stored(self):
        record, attempts, _ = self.generate({1: [TIER1[:4] + ["What is a good alternative to Jscrambler?"]], 2: [TIER2], 3: [TIER3]})
        self.assertIsNone(record)

    def test_the_review_can_fail_a_question_and_it_gets_the_prompt_of_its_tier(self):
        prompts = []

        def review(category, questions, existing_questions=(), system_prompt=None):
            prompts.append(system_prompt)
            return [{"passes": i != 0 or tier_is_3(system_prompt), "reason": "no"} for i, _ in enumerate(questions)]

        def tier_is_3(prompt):
            return "alternative to one competitor" in prompt

        record, attempts = tq.generate_tiered_question_set(CATEGORY, BRANDS, COMPETITORS, ask=_asker({1: [TIER1], 2: [TIER2], 3: [TIER3]}), review=review, max_attempts=1)
        self.assertIsNone(record)
        self.assertIn("It does NOT name any product", prompts[0])
        self.assertIn("alternative to one competitor", prompts[2])
        self.assertIn("do NOT judge whether the named product is a close competitor", prompts[2])
        self.assertEqual(attempts[0]["tiers"][0]["questions"][0]["issues"], ["the review failed it: no"])

    def test_the_same_inputs_make_the_same_prompts(self):
        self.assertEqual(tq._prompt(1, 5), tq._prompt(1, 5))
        for tier in tq.TIERS:
            self.assertIn("exactly 5 questions", tq._prompt(tier, 5))
        self.assertIn("NEVER name any product", tq._prompt(2, 5))
        self.assertNotIn("NEVER name any product", tq._prompt(3, 5))


class CompetitorNameTests(unittest.TestCase):
    def test_the_most_mentioned_names_come_first_and_the_companies_that_use_the_set_never_do(self):
        answers = [
            "Jscrambler and Reflectiz are common. Feroot is another.",
            "Reflectiz is popular, so is Source Defense.",
            "Reflectiz again. Jscrambler too.",
        ]
        names = tq.competitor_names("web-script-and-tracker-compliance-monitoring", [{"company_name": "Feroot"}], answers)
        self.assertEqual(names, ["Reflectiz", "Jscrambler", "Source Defense"])

    def test_the_company_itself_is_left_out_by_its_name_or_its_domain(self):
        answers = ["Feroot and Reflectiz and Jscrambler."] * 2
        for term in ({"company_name": "Feroot Security", "domain": "feroot.com"}, {"company_name": "", "domain": "feroot.com"}):
            names = tq.competitor_names("web-script-and-tracker-compliance-monitoring", [term], answers)
            self.assertNotIn("Feroot", names)
            self.assertEqual(sorted(names), ["Jscrambler", "Reflectiz"])

    def test_no_answers_give_no_names(self):
        self.assertEqual(tq.competitor_names("web-script-and-tracker-compliance-monitoring", [], []), [])


class LeavingOutTests(unittest.TestCase):
    SET = {"questions": ALL, "tiers": TIERS}

    def test_a_tier_3_question_that_names_the_company_is_left_out(self):
        split = tq.split_for_company(self.SET, "Reflectiz", "reflectiz.com")
        self.assertEqual(len(split["questions"]), 14)
        self.assertEqual([item["question"] for item in split["left_out"]], [TIER3[1]])
        self.assertEqual(split["tiers"].count(3), 4)

    def test_the_domain_counts_as_the_name(self):
        questions = ALL[:14] + ["Is there an alternative to jscrambler.com for a bank?"]
        split = tq.split_for_company({"questions": questions, "tiers": TIERS}, "Another Name", "jscrambler.com")
        self.assertEqual(len(split["questions"]), 14)

    def test_tier_1_and_2_questions_are_never_left_out_here(self):
        split = tq.split_for_company({"questions": TIER1 + TIER2 + TIER3, "tiers": TIERS}, "Software", "software.com")
        self.assertEqual(split["left_out"], [])

    def test_a_set_without_tiers_is_used_as_it_is(self):
        split = tq.split_for_company({"questions": ALL}, "Reflectiz", "reflectiz.com")
        self.assertEqual((split["questions"], split["tiers"], split["left_out"]), (ALL, [None] * 15, []))

    def test_an_unrelated_company_keeps_all_fifteen(self):
        split = tq.split_for_company(self.SET, "Acme", "acme.com")
        self.assertEqual((len(split["questions"]), split["left_out"]), (15, []))


class DiagnosisCountTests(unittest.TestCase):
    """The citation check with a tiered set: a left out question is not asked and the count of answers says so."""

    def run_check(self, company, domain, mention_in=()):
        asked = []

        def answer(query):
            asked.append(query)
            mentioned = query in mention_in
            return _canned_response(mentioned=mentioned) | ({"choices": [{"message": {"content": f"{company} is a good option."}}], "citations": [f"https://{domain}/"]} if mentioned else {})

        question_set = {
            "category_id": "c", "category_name": "Browser script security", "category_description": CATEGORY, "version": 2,
            "status": "frozen", "questions": ALL, "tiers": TIERS, "source": "existing_company_assignment",
        }
        with patch.object(citation_engine, "settings", Settings(perplexity_api_key="k", deepseek_api_key=None)), \
             patch.object(citation_engine, "_resolve_question_set", return_value=(question_set, {})), \
             patch.object(citation_engine, "_call_perplexity", side_effect=answer), \
             patch.object(citation_engine, "make_plain_finding", return_value=_FAKE_PLAIN_FINDING):
            return citation_engine.check_citation_visibility(company, domain), asked

    def test_a_company_that_is_named_in_one_tier_3_question_is_asked_14_and_counted_in_14(self):
        company = "Reflectiz"
        left = [q for q in TIER3 if "Reflectiz" in q]
        result, asked = self.run_check(company, "reflectiz.com")
        details = result.details
        self.assertEqual(len(asked), 15 - len(left))
        for question in left:
            self.assertNotIn(question, asked)
        self.assertEqual(details["total"], 15 - len(left))
        self.assertEqual(details["queries_total"], 15 - len(left))
        self.assertEqual([item["question"] for item in details["question_set"]["questions_left_out"]], left)
        self.assertEqual(details["tier_counts"]["3"]["questions"], 5 - len(left))

    def test_a_company_that_is_named_nowhere_is_asked_15_and_the_mentions_are_counted_by_tier(self):
        result, asked = self.run_check("Acme", "acme.com", mention_in={TIER1[0], TIER2[0], TIER2[1], TIER3[0]})
        details = result.details
        self.assertEqual(len(asked), 15)
        self.assertEqual(details["mentions"], 4)
        self.assertEqual(details["tier_counts"], {
            "1": {"questions": 5, "answers": 5, "mentions": 1},
            "2": {"questions": 5, "answers": 5, "mentions": 2},
            "3": {"questions": 5, "answers": 5, "mentions": 1},
        })
        self.assertNotIn("questions_left_out", details["question_set"])
        self.assertNotIn("brand_warning", details["question_set"])

    def test_a_competitor_name_in_tier_3_is_not_a_brand_warning_for_another_company(self):
        result, _ = self.run_check("Acme", "acme.com")
        self.assertNotIn("brand_warning", result.details["question_set"])

    def test_the_method_versions_are_raised(self):
        self.assertEqual(citation_engine.METHOD_VERSION, "v6")
        self.assertEqual(citation_engine.QUESTION_SET_METHOD_VERSION, "v5")


class OldAndNewVersionTests(DatabaseTestCase):
    OLD = {"questions": [f"Best tool number {i} for zone{2 * i} and zone{2 * i + 1} teams?" for i in range(15)], "status": "frozen", "generation_method_version": "v4"}

    def test_a_new_tiered_version_leaves_the_old_one_as_it_was_and_becomes_the_active_one(self):
        category_id = question_sets.create_category("Script security", CATEGORY, dict(self.OLD))
        before = question_sets.get_category(category_id)["versions"][0]
        record, _ = tq.generate_tiered_question_set(CATEGORY, BRANDS, COMPETITORS, ask=_asker({1: [TIER1], 2: [TIER2], 3: [TIER3]}), review=_pass)
        new_version = question_sets.add_question_set_version(category_id, record)
        stored = question_sets.get_category(category_id)
        self.assertEqual(new_version, 2)
        self.assertEqual(stored["current_version"], 2)
        self.assertEqual(stored["versions"][0], before)
        self.assertNotIn("tiers", stored["versions"][0])
        current = question_sets.get_current_question_set(category_id)
        self.assertEqual((current["questions"], current["tiers"]), (ALL, TIERS))

    def test_a_stored_version_cannot_be_changed(self):
        from sqlalchemy import text
        from sqlalchemy.exc import DBAPIError

        from shared.db.session import session_scope

        category_id = question_sets.create_category("Script security", CATEGORY, dict(self.OLD))
        with self.assertRaises(DBAPIError):
            with session_scope() as session:
                session.execute(text("UPDATE question_sets SET questions = '[]'::jsonb WHERE category_id = :c"), {"c": category_id})


if __name__ == "__main__":
    unittest.main()
