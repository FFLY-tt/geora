"""
The question checks that a person sees on /admin and the 15 questions written for one customer:
  - a competitor that a person ticked counts when a question names it, also when it is an ordinary word (Sage, Wave);
  - only real customers count as "a company that uses the set", and a tier 3 question that names one is a reminder, not a failure;
  - a kind of product with no category words cannot be approved until they are written;
  - the customer questions come from the customer profile, use only the competitors of the workspace and follow the same rules.
Every model call is replaced. Nothing leaves the machine.
"""

import unittest
from datetime import timedelta
from unittest.mock import patch

from api import main as api_main
from diagnosis import question_review, tracking_questions
from diagnosis.engines import _question_sets as category_sets
from diagnosis.engines import tiered_questions as tq
from shared.config import Settings
from shared.db.models import DiagnosisJob
from shared.db.repositories import categories, competitor_lists, facts, results
from shared.db.session import session_scope
from tests._asgi import call
from tests.test_tiered_questions import TIER1, TIER2, TIER3, TIERS
from tests.test_tracking import C1, C2, C3, CATEGORY_WORDS, NAMES, PROFILE, TrackingCase
from tests._db import DatabaseTestCase

ACCOUNTING = {"Sage": [], "QuickBooks": ["QBO"], "Wave": [], "Xero": [], "FreshBooks": []}
ALLOWED = [n for main, aliases in ACCOUNTING.items() for n in (main, *aliases)]
TERMS = ["accounting software", "accounting"]


class OrdinaryWordCompetitorTests(unittest.TestCase):
    def test_a_ticked_competitor_that_is_an_ordinary_word_counts_also_at_the_start(self):
        question = "Sage is too complicated for my small business. What accounting software should I switch to?"
        self.assertEqual(tq.named_competitors(question, ACCOUNTING), ["Sage"])
        self.assertEqual(tq.question_issues(3, question, [], [], ACCOUNTING, [], (), TERMS), [])
        wave = "Which accounting software is easier to use than Wave for a freelancer?"
        self.assertEqual(tq.named_competitors(wave, ACCOUNTING), ["Wave"])
        self.assertEqual(tq.question_issues(3, wave, [], [], ACCOUNTING, [], (), TERMS), [])

    def test_the_word_alone_is_not_the_product(self):
        self.assertEqual(tq.named_competitors("How do I ride the wave of new customers with accounting software?", ACCOUNTING), [])
        issues = tq.question_issues(3, "What is a good alternative for a sage advisor who needs accounting software?", [], [], ACCOUNTING, [], (), TERMS)
        self.assertIn("does not name a competitor of the list", issues)

    def test_the_whole_set_check_accepts_them(self):
        questions = [f"What is the best accounting software number {i} for a shop?" for i in range(10)] + [
            "Sage is too complicated for my small business. What accounting software should I switch to?",
            "Which accounting software is easier to use than Wave for a freelancer?",
            "What is a good alternative to QuickBooks for a small accounting team?",
            "Which accounting software is cheaper than Xero for a sole proprietor?",
            "What is a good alternative to FreshBooks for an agency that needs accounting software?",
        ]
        result = question_review.check_set(questions, [1] * 5 + [2] * 5 + [3] * 5, [], ALLOWED, [], ACCOUNTING, TERMS)
        tier3 = {i: v for i, v in result["by_question"].items() if i >= 10}
        self.assertEqual(tier3, {})


class RealCompanyTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.category_id = category_sets.create_category("Accounting", "accounting software", {"questions": [f"q{i}" for i in range(15)], "tiers": TIERS, "status": "frozen"})
        for domain, name in (("submitted.com", "Submitted"), ("answered.com", "Answered"), ("old-file.com", "Old File"), ("freshbooks.com", "FreshBooks")):
            categories.add_assignment(domain, {"category_id": self.category_id, "company_name": name})
        with session_scope() as session:
            session.add(DiagnosisJob(id="job-1", job_key="k", company_name="Submitted", domain="submitted.com"))
        results.add_result("answered.com", {"company_name": "Answered", "domain": "answered.com", "dimensions": []}, timedelta(hours=1), "d-1")

    def test_only_a_submitted_diagnosis_a_stored_result_or_a_workspace_makes_a_company_real(self):
        found = {c["domain"] for c in categories.list_real_assignments_in_category(self.category_id)}
        self.assertEqual(found, {"submitted.com", "answered.com"})
        from shared.db.models import Workspace

        with session_scope() as session:
            session.add(Workspace(name="Old File", domain="old-file.com"))
        found = {c["domain"] for c in categories.list_real_assignments_in_category(self.category_id)}
        self.assertEqual(found, {"submitted.com", "answered.com", "old-file.com"})
        # The plain list still has every row: only the checks use the real ones.
        self.assertEqual(len(categories.list_assignments_in_category(self.category_id)), 4)

    def test_the_list_for_the_free_diagnosis_leaves_out_the_old_imported_names(self):
        from diagnosis.engines import _question_sets
        from diagnosis.engines.citation_engine import _brand_terms_for_category

        domains = {c["domain"] for c in _question_sets.get_companies_in_category(self.category_id)}
        self.assertNotIn("freshbooks.com", domains)
        self.assertNotIn("old-file.com", domains)
        self.assertIn("submitted.com", domains)
        terms = {t["domain"] for t in _brand_terms_for_category(self.category_id, "New Co", "newco.com")}
        self.assertEqual(terms, {"newco.com", "submitted.com", "answered.com"})

    def test_the_competitor_search_does_not_count_the_old_imported_names_as_customers(self):
        from diagnosis import competitor_candidates

        seen = []
        with patch.object(competitor_candidates.tiered_questions, "category_answers", side_effect=lambda domains: seen.append(sorted(domains)) or []):
            competitor_candidates.extract(self.category_id)
        self.assertEqual(seen, [["answered.com", "submitted.com"]])

    def test_the_review_checks_use_real_companies_only(self):
        domains = {c["domain"] for c in question_review._companies(self.category_id)}
        self.assertNotIn("freshbooks.com", domains)
        self.assertIn("submitted.com", domains)


class CompanyReminderTests(unittest.TestCase):
    BRANDS = [{"company_name": "Vidyard", "domain": "vidyard.com"}]
    GROUPS = {"Loom": [], "Vidyard": [], "Dubb": [], "BombBomb": [], "Hippo Video": []}
    ALLOWED = list(GROUPS)
    WORDS = ["video tool", "video"]

    def test_a_tier_3_question_that_names_a_customer_is_a_reminder_and_not_a_problem(self):
        question = "Which video tool is easier to use than Vidyard for a startup sales team?"
        self.assertEqual(tq.question_issues(3, question, [], self.BRANDS, self.GROUPS, [], (), self.WORDS), [])
        self.assertEqual(tq.company_notes(3, question, self.BRANDS), ["Vidyard"])
        questions = [f"Which video tool number {i} is best for a sales team?" for i in range(10)] + [
            question, "What is a good alternative to Loom for a video tool?", "What is a good alternative to Dubb for video?",
            "What is a good alternative to BombBomb for video?", "What is a good alternative to Hippo Video for a team?",
        ]
        checked = question_review.check_set(questions, [1] * 5 + [2] * 5 + [3] * 5, self.BRANDS, self.ALLOWED, [], self.GROUPS, self.WORDS)
        self.assertNotIn(10, checked["by_question"])
        self.assertIn(10, checked["notes"])
        self.assertIn("Vidyard", checked["notes"][10][0])

    def test_tier_1_and_2_still_refuse_the_name_of_a_customer(self):
        for tier in (1, 2):
            issues = tq.question_issues(tier, "Which video tool is better than Vidyard for sales?", [], self.BRANDS, self.GROUPS, [], (), self.WORDS)
            self.assertTrue(any("company that uses the set" in i for i in issues), tier)


class CategoryWordsTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        patcher = patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.category_id = category_sets.create_category("Accounting", "accounting software", {"questions": [f"Old question {i}?" for i in range(15)], "tiers": TIERS, "status": "frozen"})
        competitor_lists.save_candidates(self.category_id, [{"name": "Xero", "mentions": 3, "answer_ids": []}], "v1")
        competitor_lists.review(self.category_id, ["Xero"], [], [], "founder")
        from shared.db.repositories import question_sets as repo

        version = {
            "questions": TIER1 + TIER2 + TIER3, "tiers": TIERS, "competitor_names": ["Xero"], "status": "draft", "generated_on": "2026-12-06",
            "generation_method_version": "v", "model": "m", "kept_questions_from_earlier_version": 0, "auto_check": {},
        }
        repo.add_draft(self.category_id, version, "founder")

    def test_a_kind_of_product_with_no_words_cannot_be_approved_and_says_so(self):
        shown = question_review.view(self.category_id)
        self.assertTrue(shown["needs_category_terms"])
        self.assertFalse(shown["ready"])
        self.assertNotIn(question_review.NO_TERMS, shown["problems"])  # it is not a question that failed
        with self.assertRaises(question_review.ChecksFailed) as refused:
            question_review.approve(self.category_id, shown["revision"], "founder")
        self.assertIn(question_review.NO_TERMS, refused.exception.problems)

    def test_the_words_are_saved_from_a_comma_list_and_a_bad_list_is_refused(self):
        self.assertEqual(question_review.set_category_terms(self.category_id, " accounting software, bookkeeping ,, accounting "), ["accounting software", "bookkeeping", "accounting"])
        self.assertFalse(question_review.view(self.category_id)["needs_category_terms"])
        for bad in ("", " , ,", ",".join(f"w{i}" for i in range(13)), "x" * 61):
            with self.assertRaises(question_review.BadQuestion):
                question_review.set_category_terms(self.category_id, bad)
        with self.assertRaises(question_review.NoCategory):
            question_review.set_category_terms("nope", "a")

    def test_the_route_saves_the_words_in_chinese_errors_and_needs_the_token(self):
        path = f"/api/admin/question-sets/categories/{self.category_id}/terms"
        self.assertEqual(call(api_main.app, "PUT", path, {"text": "accounting"}, None)[0], 401)
        status, _, body = call(api_main.app, "PUT", path, {"text": "accounting, bookkeeping"}, {"X-Admin-Token": "secret"})
        self.assertEqual((status, body["category_terms"], body["draft"]["needs_category_terms"]), (200, ["accounting", "bookkeeping"], False))
        status, _, body = call(api_main.app, "PUT", path, {"text": " , "}, {"X-Admin-Token": "secret"})
        self.assertEqual((status, body["detail"]), (422, "请至少写一个品类词。"))
        status, _, body = call(api_main.app, "PUT", "/api/admin/question-sets/categories/nope/terms", {"text": "a"}, {"X-Admin-Token": "secret"})
        self.assertEqual(status, 404)


class Recorder:
    """An `ask` that records what the writer was given, and gives the prepared questions."""

    def __init__(self, batches, one):
        self.batches, self.one, self.seen = batches, one, []

    def ask(self, tier, description, allowed, feedback=(), **_):
        self.seen.append((tier, description))
        return self.batches[tier]

    def ask_one(self, tier, description, allowed, others, refused, competitor=None, **_):
        self.seen.append((tier, description))
        return self.one(tier, description, allowed, others, refused, competitor)


class CustomerQuestionTests(TrackingCase):
    def make(self, **over):
        from tests.test_tiered_questions import _one, _pass

        recorder = Recorder({1: C1, 2: C2, 3: C3}, _one({1: C1, 2: C2, 3: C3}))
        hooks = {"ask": recorder.ask, "ask_one_question": recorder.ask_one, "review": _pass, **over}
        return recorder, tracking_questions.create_draft(self.workspace_id, "founder", **hooks)

    def test_without_a_customer_profile_it_stops_with_a_plain_sentence(self):
        self.confirm_competitors()
        facts.delete_fact(self.workspace_id, "who_it_is_for")
        facts.put_fact(self.workspace_id, "price", "price of the product", "https://feroot.com", "founder")
        facts.put_fact(self.workspace_id, "extra", "one more fact", "https://feroot.com", "founder")
        with self.assertRaises(tracking_questions.NotReady) as stopped:
            self.make()
        self.assertEqual(str(stopped.exception), "Write the customer profile in the fact library first.")
        self.assertIsNone(tracking_questions.view(self.workspace_id))
        from api.admin_text import zh

        self.assertEqual(zh(str(stopped.exception)), "先在事实库里写上客户画像。")

    def test_a_blank_profile_does_not_count_and_any_of_the_profile_fields_does(self):
        self.confirm_competitors()
        facts.delete_fact(self.workspace_id, "who_it_is_for")
        self.assertEqual(tracking_questions.customer_profile(self.workspace_id), "")
        facts.put_fact(self.workspace_id, "target_customer", "Mid size banks", "https://feroot.com", "founder")
        self.assertEqual(tracking_questions.customer_profile(self.workspace_id), "Mid size banks")

    def test_the_profile_is_given_to_the_writer_for_tier_2_only(self):
        self.confirm_competitors()
        recorder, _ = self.make()
        by_tier = {}
        for tier, description in recorder.seen:
            by_tier.setdefault(tier, []).append("WHO BUYS THE PRODUCT" in description and PROFILE in description)
        self.assertTrue(by_tier[2] and all(by_tier[2]))
        self.assertFalse(any(by_tier[1]) or any(by_tier[3]))

    def test_tier_3_uses_only_the_competitors_of_this_workspace_one_for_each_and_five_different(self):
        # The category has more names than the customer confirmed: only the five of the workspace may be used.
        competitor_lists.save_candidates(self.category_id, [{"name": "Cookiebot", "mentions": 9, "answer_ids": []}, {"name": "Jscrambler", "mentions": 1, "answer_ids": []}], "v1")
        competitor_lists.review(self.category_id, ["Cookiebot", "Jscrambler"], [], [], "founder")
        self.confirm_competitors()
        recorder, shown = self.make()
        tier3 = [q["question"] for q in shown["questions"][25:]]
        named = [tq.named_competitors(q, {n: [] for n in NAMES}) for q in tier3]
        self.assertTrue(all(len(n) == 1 for n in named), named)
        self.assertEqual(len({n[0] for n in named}), 5)
        self.assertFalse(any("Cookiebot" in q for q in tier3))
        self.assertTrue(shown["ready"], shown["problems"])
        # The competitor of every call of tier 3 comes from the workspace list.
        self.assertTrue(set(shown["competitors"]) == set(NAMES))

    def test_a_question_about_a_competitor_the_customer_did_not_confirm_is_refused_even_when_the_category_has_it(self):
        competitor_lists.save_candidates(self.category_id, [{"name": "Cookiebot", "mentions": 9, "answer_ids": []}], "v1")
        competitor_lists.review(self.category_id, ["Cookiebot"], [], [], "founder")
        self.confirm_competitors(NAMES[:4])
        _, shown = self.make()
        self.assertEqual(len(shown["competitors"]), 4)
        # Four competitors can only make four tier 3 questions. The fifth place stays empty and blocks the approval.
        tier3 = [q["question"] for q in shown["questions"][25:]]
        self.assertEqual(sum(1 for q in tier3 if q), 4)
        self.assertFalse(shown["ready"])
        edited = tracking_questions.edit_question(self.workspace_id, 29, "What is a good alternative to Cookiebot for a retailer?", shown["revision"], "anna")
        self.assertTrue(any("not in the list of competitors" in i for i in edited["questions"][29]["issues"]))

    def test_the_rules_of_the_category_set_apply(self):
        self.confirm_competitors()
        _, shown = self.make()
        revision = shown["revision"]
        cases = {
            16: ("What does Feroot Security cost for a bank?", "company that uses the set"),
            17: ("Which software is best for a retailer in 2026?", "contains a year"),
            18: ("Which of these tools should a team use?", "vague phrase"),
            19: ("What should a retailer with a small team do about card skimming?", "does not say what kind of product"),
            27: ("Which tool is better than Cside and Harmonic for a bank?", "more than one competitor"),
            26: ("Which tool is better than Source Defense for a bank? Reflectiz vs Jscrambler", "against each other"),
        }
        for index, (text, expect) in cases.items():
            shown = tracking_questions.edit_question(self.workspace_id, index, text, revision, "anna")
            revision = shown["revision"]
            issues = shown["questions"][index + 15]["issues"] if index < 15 else shown["questions"][index]["issues"]
            self.assertTrue(any(expect in i for i in issues), (index, text, issues))
            self.assertFalse(shown["ready"])

    def test_a_tier_3_question_on_a_competitor_already_used_is_refused(self):
        self.confirm_competitors()
        _, shown = self.make()
        again = tracking_questions.edit_question(self.workspace_id, 26, C3[0].replace("Reflectiz", "Jscrambler"), shown["revision"], "anna")
        self.assertTrue(any("already uses" in i for q in again["questions"][25:] for i in q["issues"]))

    def test_two_how_to_questions_are_needed_in_tier_2(self):
        self.confirm_competitors()
        _, shown = self.make()
        self.assertEqual(tracking_questions.how_to_count([q["question"] for q in shown["questions"][15:]], [q["tier"] for q in shown["questions"][15:]]), 2)
        changed = tracking_questions.edit_question(self.workspace_id, 24, "Which monitoring tool should a school district use for its public website?", shown["revision"], "anna")
        self.assertFalse(changed["ready"])
        self.assertIn("Tier 2 needs 2 questions that ask how to do something.", changed["problems"])
        from api.admin_text import zh

        self.assertEqual(zh("Tier 2 needs 2 questions that ask how to do something."), "第二档需要 2 道“怎么做”的题。")
        self.assertEqual(zh("No usable question came out. Please try again."), "没有生成出能用的题。请再试一次。")

    def test_a_saved_draft_and_a_new_question_need_the_profile_and_the_words_too(self):
        self.confirm_competitors()
        _, shown = self.make()
        facts.delete_fact(self.workspace_id, "who_it_is_for")
        self.assertIn(tracking_questions.NO_ICP, tracking_questions.view(self.workspace_id)["problems"])
        self.assertFalse(tracking_questions.view(self.workspace_id)["ready"])
        with self.assertRaises(tracking_questions.NotReady):
            tracking_questions.regenerate_question(self.workspace_id, 16, shown["revision"], "anna", ask_one=lambda *a: "x", review=lambda *a, **k: [])
        facts.put_fact(self.workspace_id, "who_it_is_for", PROFILE, "https://feroot.com", "founder")
        with session_scope() as session:
            from shared.db.models import CategoryCompetitors

            session.get(CategoryCompetitors, self.category_id).category_terms = []
        self.assertIn(tracking_questions.NO_CATEGORY_TERMS, tracking_questions.view(self.workspace_id)["problems"])
        with self.assertRaises(tracking_questions.NotReady):
            tracking_questions.regenerate_question(self.workspace_id, 16, shown["revision"], "anna", ask_one=lambda *a: "x", review=lambda *a, **k: [])

    def test_the_kind_of_product_needs_category_words(self):
        self.confirm_competitors()
        with session_scope() as session:
            from shared.db.models import CategoryCompetitors

            session.get(CategoryCompetitors, self.category_id).category_terms = []
        with self.assertRaises(tracking_questions.NotReady):
            self.make()

    def test_the_questions_the_model_cannot_write_stay_empty_and_the_set_cannot_be_approved(self):
        self.confirm_competitors()
        from tests.test_tiered_questions import _one

        def partial(tier, description, allowed, others, refused, competitor=None):
            if tier == 1:
                raise ValueError("no")
            return _one({1: C1, 2: C2, 3: C3})(tier, description, allowed, others, refused, competitor)

        _, shown = self.make(ask=lambda tier, description, allowed, feedback=(), **_: ([] if tier == 1 else {2: C2}[tier]), ask_one_question=partial)
        empty = [q for q in shown["questions"][15:] if not q["question"]]
        self.assertEqual(len(empty), 5)
        self.assertFalse(shown["ready"])

    def test_nothing_made_is_an_error_and_no_draft_is_stored(self):
        self.confirm_competitors()
        never = lambda description, questions, existing_questions=(), system_prompt=None: [{"passes": False, "reason": "No."} for _ in questions]  # noqa: E731
        with self.assertRaises(question_review.ChecksFailed):
            self.make(review=never)
        self.assertIsNone(tracking_questions.view(self.workspace_id))


class ExampleTests(TrackingCase):
    def test_without_an_approved_product_management_set_the_crm_examples_are_used(self):
        examples, label = tracking_questions.example_questions()
        self.assertEqual((examples, label), (None, "CRM"))
        self.assertIn("written for the CRM category", tq._prompt(1, 5))

    def test_the_approved_product_management_questions_are_the_examples(self):
        questions = [f"Which product management tool question {i} suits a team?" for i in range(15)]
        category_sets.create_category("Product management software", "tools for product teams", {"questions": questions, "tiers": TIERS, "status": "frozen"})
        examples, label = tracking_questions.example_questions()
        self.assertEqual(label, "Product management software")
        self.assertEqual(examples[2], questions[5:10])
        prompt = tq._prompt(2, 5, examples, label)
        self.assertIn(questions[5], prompt)
        self.assertIn("written for the Product management software category", prompt)
        self.assertNotIn("CRM", prompt.split("EXAMPLES")[1].split("\n")[0].replace("never \"CRM\"", ""))

    def test_the_default_writer_gets_the_examples(self):
        seen = {}

        def fake(prompt, user, *args, **kwargs):
            seen["prompt"] = prompt
            return {"queries": ["q"] * 5}

        from diagnosis.engines import citation_engine

        questions = [f"Which product management tool question {i} suits a team?" for i in range(15)]
        category_sets.create_category("Product management software", "tools for product teams", {"questions": questions, "tiers": TIERS, "status": "frozen"})
        write, _ = tracking_questions._writers(self.workspace_id)
        with patch.object(citation_engine, "_post_deepseek_json", side_effect=fake):
            write(2, "description", [])
        self.assertIn(questions[5], seen["prompt"])


if __name__ == "__main__":
    unittest.main()
