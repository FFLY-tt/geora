"""
The review of question sets before they are locked: the candidate competitors, the review of the list, the draft, its edits and
the approval. Every model call is replaced. Nothing leaves the machine.
"""

import unittest
from datetime import timedelta
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import diagnosis.engines._question_sets as question_sets
from api import main as api_main
from diagnosis import competitor_candidates as candidates
from diagnosis import question_review as review_module
from diagnosis.engines import citation_engine
from diagnosis.engines import tiered_questions as tq
from shared.config import Settings
from shared.db.repositories import categories, competitor_lists, results
from shared.db.repositories import question_sets as repo
from shared.db.session import session_scope
from tests._asgi import call
from tests._db import DatabaseTestCase
from worker import question_runner
from tests.test_tiered_questions import ALL, COMPETITORS, TIER1, TIER2, TIER3, TIERS, _asker, _one, _pass, hooks

CATEGORY_ID = "web-script-and-tracker-compliance-monitoring"
CATEGORY_WORDS = ["tool", "software", "platform", "monitoring", "scanner"]
DESCRIPTION = "browser side security and privacy compliance monitoring"
OLD = {"questions": [f"Best tool number {i} for zone{2 * i} and zone{2 * i + 1} teams?" for i in range(15)], "status": "frozen", "generation_method_version": "v4"}
ANSWERS = [
    "Good options are Jscrambler, Reflectiz and Feroot. Reflectiz is popular.",
    "Teams often pick Reflectiz or Source Defense. Cookiebot handles consent.",
    "Jscrambler again, and Acme Guard for small shops.",
]


class ReviewCase(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        # The AI suggestions have their own tests (test_competitor_suggestions.py): here they are off.
        self._quiet = patch.object(candidates, "suggest", return_value={})
        self._quiet.start()
        self.addCleanup(self._quiet.stop)
        # The name makes the id of the known list of this category.
        self.assertEqual(question_sets.create_category("Web Script and Tracker Compliance Monitoring", DESCRIPTION, dict(OLD)), CATEGORY_ID)
        categories.add_assignment("feroot.com", {"category_id": CATEGORY_ID, "company_name": "Feroot Security"})
        # A set cannot be approved without the words of its category. These are in the fixture questions.
        competitor_lists.set_category_terms(CATEGORY_ID, CATEGORY_WORDS)
        runs = [{"status": "ok", "answer_text": answer} for answer in ANSWERS]
        entry = {"company_name": "Feroot Security", "domain": "feroot.com", "dimensions": [{"dimension": "citation_visibility", "details": {"per_query_results": [{"runs": runs}]}}]}
        results.add_result("feroot.com", entry, timedelta(hours=1), "d-1")

    def find(self, products=("Jscrambler", "Reflectiz", "Source Defense", "Acme Guard", "Made Up Name")):
        with patch.object(citation_engine, "_post_deepseek_json", return_value={"products": list(products)}) as model:
            return candidates.extract(CATEGORY_ID), model

    def approve_names(self, names=tuple(COMPETITORS)):
        self.find()
        # Cside and Harmonic are not in the stored answers: they are added by hand, as a person does.
        return competitor_lists.review(CATEGORY_ID, list(names), [n for n in names if n in ("Cside", "Harmonic")], [], "founder")

    def draft(self, **batches):
        self.approve_names()
        return review_module.create_draft(CATEGORY_ID, "founder", **hooks(**batches))


class CandidateTests(ReviewCase):
    def test_names_are_counted_in_the_answers_and_a_name_that_no_answer_has_is_dropped(self):
        found, model = self.find()
        names = {c["name"]: c for c in found["candidates"]}
        self.assertEqual(names["Reflectiz"]["mentions"], 2)
        self.assertEqual(names["Jscrambler"]["mentions"], 2)
        self.assertNotIn("Made Up Name", names)
        self.assertEqual(found["answers_read"], 3)
        self.assertEqual(found["status"], "candidates")
        self.assertEqual(found["selected"], [])
        self.assertEqual([c["name"] for c in found["candidates"]][:2], ["Jscrambler", "Reflectiz"])

    def test_the_company_itself_is_never_a_candidate_even_from_the_known_list(self):
        found, _ = self.find(products=("Feroot", "Reflectiz"))
        self.assertNotIn("Feroot", [c["name"] for c in found["candidates"]])
        self.assertIn("Cookiebot", [c["name"] for c in found["candidates"]])  # from the known list, found in an answer
        sources = {c["name"]: c["source"] for c in found["candidates"]}
        self.assertEqual(sources["Reflectiz"], "answers+known list")
        self.assertEqual(sources["Acme Guard"] if "Acme Guard" in sources else "", "")

    def test_the_same_answers_call_the_model_once(self):
        _, first = self.find()
        _, second = self.find()
        self.assertEqual(first.call_count, 1)
        second.assert_not_called()

    def test_a_repeat_keeps_the_names_added_by_hand_and_what_was_kept(self):
        self.find()
        competitor_lists.review(CATEGORY_ID, ["Reflectiz", "Acme Guard"], ["Acme Guard"], [], "founder")
        again, _ = self.find(products=("Jscrambler",))
        self.assertIn("Acme Guard", [c["name"] for c in again["candidates"]])
        self.assertEqual(again["selected"], ["Reflectiz", "Acme Guard"])
        self.assertEqual(again["status"], "approved")

    def test_no_stored_answers_give_only_the_known_list_and_call_no_model(self):
        with session_scope() as session:
            session.execute(text("TRUNCATE diagnosis_results"))
        with patch.object(citation_engine, "_post_deepseek_json") as model:
            found = candidates.extract(CATEGORY_ID)
        model.assert_not_called()
        self.assertEqual(found["answers_read"], 0)
        self.assertTrue(found["candidates"])
        self.assertTrue(all(c["source"] == "known list" and c["mentions"] == 0 for c in found["candidates"]))


class CompetitorListTests(ReviewCase):
    def test_a_list_can_be_changed_by_hand_and_must_be_approved(self):
        self.find()
        self.assertEqual(competitor_lists.get(CATEGORY_ID)["status"], "candidates")
        with self.assertRaises(competitor_lists.NotApproved):
            competitor_lists.approved_names(CATEGORY_ID)
        done = competitor_lists.review(CATEGORY_ID, ["Reflectiz", "New Rival"], ["New Rival"], ["Source Defense"], "founder")
        self.assertEqual(done["selected"], ["Reflectiz", "New Rival"])
        self.assertNotIn("Source Defense", [c["name"] for c in done["candidates"]])
        self.assertEqual((done["status"], done["reviewed_by"]), ("approved", "founder"))
        self.assertTrue(done["reviewed_at"])
        self.assertEqual(competitor_lists.approved_names(CATEGORY_ID), ["Reflectiz", "New Rival"])

    def test_a_kept_name_must_be_a_candidate(self):
        self.find()
        with self.assertRaises(competitor_lists.NameUnknown):
            competitor_lists.review(CATEGORY_ID, ["Nobody"], [], [], "founder")
        self.assertEqual(competitor_lists.get(CATEGORY_ID)["status"], "candidates")

    def test_a_set_cannot_be_made_from_a_list_that_was_not_reviewed(self):
        self.find()
        with self.assertRaises(competitor_lists.NotApproved):
            review_module.create_draft(CATEGORY_ID, "founder", **hooks())
        self.assertIsNone(repo.get_draft(CATEGORY_ID))

    def test_an_approved_list_with_no_names_is_fine(self):
        self.find()
        competitor_lists.review(CATEGORY_ID, [], [], [], "founder")
        self.assertEqual(competitor_lists.approved_names(CATEGORY_ID), [])


class AliasTests(ReviewCase):
    """Different ways of writing one product are joined into one competitor with a main name and aliases."""

    ANSWERS_WITH_ALIASES = [
        "Try Jscrambler or Scrambler Labs.",  # both ways of writing it, one answer
        "Reflectiz is a good choice. Scrambler Labs too.",
        "Source Defense works for small shops.",
    ]

    def setUp(self):
        super().setUp()
        runs = [{"status": "ok", "answer_text": answer} for answer in self.ANSWERS_WITH_ALIASES]
        entry = {"company_name": "Feroot Security", "domain": "feroot.com", "dimensions": [{"dimension": "citation_visibility", "details": {"per_query_results": [{"runs": runs}]}}]}
        results.add_result("feroot.com", entry, timedelta(hours=2), "d-2", created_at=None)

    def found(self):
        found, _ = self.find(products=("Jscrambler", "Scrambler Labs", "Reflectiz", "Source Defense"))
        return {c["name"]: c for c in found["candidates"]}

    def test_an_alias_is_counted_with_its_main_name_once_per_answer(self):
        names = self.found()
        self.assertEqual(names["Jscrambler"]["answer_ids"], [0])
        self.assertEqual(names["Scrambler Labs"]["answer_ids"], [0, 1])
        done = competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Reflectiz"], [], [], "founder", merged=[{"name": "Jscrambler", "aliases": ["Scrambler Labs"]}])
        totals = {c["name"]: c["mentions_total"] for c in done["candidates"]}
        self.assertEqual(totals["Jscrambler"], 2)  # answers 0 and 1, and answer 0 counts once
        self.assertEqual(totals["Reflectiz"], 1)
        self.assertEqual(done["aliases"], {"Jscrambler": ["Scrambler Labs"]})

    def test_questions_use_the_main_name_and_an_alias_is_not_kept_on_its_own(self):
        self.found()
        done = competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Scrambler Labs", "Reflectiz", "Source Defense"], [], [], "founder", merged=[{"name": "Jscrambler", "aliases": ["Scrambler Labs"]}])
        self.assertEqual(done["selected"], ["Jscrambler", "Reflectiz", "Source Defense"])
        self.assertEqual(competitor_lists.approved_names(CATEGORY_ID), ["Jscrambler", "Reflectiz", "Source Defense"])
        self.assertEqual(competitor_lists.approved_names_with_aliases(CATEGORY_ID), ["Jscrambler", "Reflectiz", "Source Defense", "Scrambler Labs"])
        # Cside and Harmonic complete the five competitors that tier 3 needs.
        competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Scrambler Labs", "Reflectiz", "Source Defense", "Cside", "Harmonic"], ["Cside", "Harmonic"], [], "founder", merged=[{"name": "Jscrambler", "aliases": ["Scrambler Labs"]}])
        ask_one = _one()
        review_module.create_draft(CATEGORY_ID, "founder", ask=_asker({1: [TIER1], 2: [TIER2]}), ask_one_question=ask_one, review=_pass)
        # Each tier 3 question is written for the main name, never for an alias, and the most mentioned competitor comes first.
        self.assertEqual([c for tier, c in ask_one.calls if tier == 3], ["Jscrambler", "Reflectiz", "Source Defense", "Cside", "Harmonic"])

    def test_the_main_name_of_a_group_is_kept_even_when_it_was_not_ticked(self):
        self.found()
        done = competitor_lists.review(CATEGORY_ID, [], [], [], "founder", merged=[{"name": "Jscrambler", "aliases": ["Scrambler Labs"]}])
        self.assertEqual(done["selected"], ["Jscrambler"])

    def test_a_question_that_names_an_alias_of_a_kept_competitor_passes_the_checks_and_a_stranger_does_not(self):
        self.found()
        competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Reflectiz", "Source Defense", "Cside", "Harmonic"], ["Cside", "Harmonic"], [], "founder", merged=[{"name": "Jscrambler", "aliases": ["Scrambler Labs"]}])
        shown = review_module.create_draft(CATEGORY_ID, "founder", **hooks())
        edited = review_module.edit_question(CATEGORY_ID, 10, "What is a good alternative to Scrambler Labs for a bank?", shown["revision"], "founder")
        self.assertTrue(edited["ready"], edited["problems"])
        tier1 = review_module.edit_question(CATEGORY_ID, 0, "Is Scrambler Labs the best tool for a shop?", edited["revision"], "founder")
        self.assertFalse(tier1["ready"])  # names are for tier 3 only

    def test_wrong_groups_are_refused(self):
        self.found()
        review = competitor_lists.review
        with self.assertRaises(competitor_lists.NameUnknown):
            review(CATEGORY_ID, [], [], [], "founder", merged=[{"name": "Jscrambler", "aliases": ["Nobody"]}])
        with self.assertRaises(competitor_lists.BadMerge):  # one name in two groups
            review(CATEGORY_ID, [], [], [], "founder", merged=[{"name": "Jscrambler", "aliases": ["Reflectiz"]}, {"name": "Source Defense", "aliases": ["Reflectiz"]}])
        with self.assertRaises(competitor_lists.BadMerge):  # a name that is a main name and an alias
            review(CATEGORY_ID, [], [], [], "founder", merged=[{"name": "Jscrambler", "aliases": ["Reflectiz"]}, {"name": "Reflectiz", "aliases": ["Source Defense"]}])
        self.assertEqual(competitor_lists.get(CATEGORY_ID)["status"], "candidates")

    def test_a_group_is_replaced_by_the_next_review_and_kept_when_none_is_sent(self):
        self.found()
        group = [{"name": "Jscrambler", "aliases": ["Scrambler Labs"]}]
        competitor_lists.review(CATEGORY_ID, ["Reflectiz"], [], [], "founder", merged=group)
        kept = competitor_lists.review(CATEGORY_ID, ["Reflectiz"], [], [], "founder")
        self.assertEqual(kept["aliases"], {"Jscrambler": ["Scrambler Labs"]})
        undone = competitor_lists.review(CATEGORY_ID, ["Reflectiz", "Jscrambler", "Scrambler Labs"], [], [], "founder", merged=[])
        self.assertEqual(undone["aliases"], {})
        self.assertEqual(undone["selected"], ["Reflectiz", "Jscrambler", "Scrambler Labs"])
        self.assertEqual({c["name"]: c["mentions_total"] for c in undone["candidates"]}["Jscrambler"], 1)

    def test_removing_a_name_takes_it_out_of_its_group(self):
        self.found()
        competitor_lists.review(CATEGORY_ID, [], [], [], "founder", merged=[{"name": "Jscrambler", "aliases": ["Scrambler Labs"]}])
        again, _ = self.find(products=("Reflectiz",))  # a search again: the names that are still candidates stay joined
        self.assertEqual(again["aliases"], {"Jscrambler": ["Scrambler Labs"]})
        gone = competitor_lists.review(CATEGORY_ID, [], [], ["Scrambler Labs"], "founder")
        self.assertEqual(gone["aliases"], {})

    def test_a_list_saved_before_the_answer_numbers_were_kept_counts_the_largest_of_the_group(self):
        old = [{"name": "Aha", "mentions": 6}, {"name": "Aha!", "mentions": 6}, {"name": "Jira", "mentions": 12}]
        totals = {c["name"]: c["mentions_total"] for c in competitor_lists.with_totals(old, {"Aha": ["Aha!"]})}
        self.assertEqual(totals, {"Aha": 6, "Aha!": 6, "Jira": 12})

class DraftTests(ReviewCase):
    def test_a_draft_is_not_used_by_the_diagnosis_until_it_is_approved(self):
        shown = self.draft()
        self.assertEqual((shown["version"], shown["revision"], shown["ready"]), (2, 0, True))
        self.assertEqual([q["tier"] for q in shown["questions"]], TIERS)
        self.assertEqual(shown["counts"], {"1": 5, "2": 5, "3": 5})
        current = question_sets.get_current_question_set(CATEGORY_ID)
        self.assertEqual((current["version"], current["questions"]), (1, OLD["questions"]))
        self.assertEqual([v["version"] for v in question_sets.get_category(CATEGORY_ID)["versions"]], [1])
        self.assertEqual(question_sets.get_category(CATEGORY_ID)["current_version"], 1)

    def test_approving_locks_the_version_and_retires_the_old_one(self):
        self.draft()
        version = review_module.approve(CATEGORY_ID, 0, "founder")
        self.assertEqual(version, 2)
        current = question_sets.get_current_question_set(CATEGORY_ID)
        self.assertEqual((current["version"], current["questions"], current["tiers"], current["status"]), (2, ALL, TIERS, "frozen"))
        self.assertEqual(current["approved_by"], "founder")
        record = question_sets.get_category(CATEGORY_ID)
        self.assertEqual([v["version"] for v in record["versions"]], [1, 2])
        self.assertEqual(record["versions"][0]["questions"], OLD["questions"])
        with self.assertRaises(DBAPIError):
            with session_scope() as session:
                session.execute(text("UPDATE question_sets SET questions = '[]'::jsonb WHERE version = 2"))
        with self.assertRaises(repo.NoDraft):
            review_module.edit_question(CATEGORY_ID, 0, "Another question about tools?", 0, "founder")
        with self.assertRaises(repo.NoDraft):
            review_module.discard(CATEGORY_ID, "founder")

    def test_one_draft_at_a_time(self):
        self.draft()
        with self.assertRaises(repo.DraftExists):
            review_module.create_draft(CATEGORY_ID, "founder", **hooks())
        self.assertEqual(review_module.discard(CATEGORY_ID, "founder"), 2)
        self.assertIsNone(repo.get_draft(CATEGORY_ID))
        self.assertEqual(question_sets.get_current_question_set(CATEGORY_ID)["version"], 1)

    def test_a_new_draft_replaces_the_old_one_in_one_step_with_the_latest_names(self):
        self.draft()
        edited = review_module.edit_question(CATEGORY_ID, 0, "What is the best tool for finding every script on a site?", 0, "anna")
        # The list of competitors changed after the first draft: a name is added and kept.
        competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Reflectiz", "Acme Guard", "Cside", "Harmonic"], [], [], "founder")
        tier3 = [q.replace("Source Defense", "Acme Guard") for q in TIER3]
        shown = review_module.remake_draft(CATEGORY_ID, edited["revision"], "founder", ask=_asker({1: [TIER1], 2: [TIER2]}), ask_one_question=_one({1: TIER1, 2: TIER2, 3: tier3}), review=_pass)
        self.assertEqual((shown["revision"], shown["version"], shown["ready"]), (2, 2, True))
        self.assertEqual(shown["questions"][0]["question"], TIER1[0])  # the edit of the old draft is gone
        self.assertIn("Acme Guard", shown["competitors"])
        self.assertEqual(repo.get_draft(CATEGORY_ID)["questions"][10:], tier3)
        self.assertEqual([r["action"] for r in repo.list_reviews(CATEGORY_ID) if not r["action"].startswith("competitors_")], ["draft_created", "question_edited", "draft_replaced", "draft_created"])
        self.assertEqual(question_sets.get_current_question_set(CATEGORY_ID)["version"], 1)  # nothing was approved

    def test_the_old_draft_stays_when_the_new_one_cannot_be_made_or_the_page_is_old(self):
        self.draft()
        with self.assertRaises(repo.StaleDraft):
            review_module.remake_draft(CATEGORY_ID, 5, "founder", **hooks())
        never = lambda description, questions, existing_questions=(), system_prompt=None: [{"passes": False, "reason": "No."} for _ in questions]  # noqa: E731
        with self.assertRaises(tq.NothingMade):
            review_module.remake_draft(CATEGORY_ID, 0, "founder", ask=_asker({1: [TIER1] * 9, 2: [TIER2] * 9}), ask_one_question=_one(), review=never)
        self.assertEqual(repo.get_draft(CATEGORY_ID)["revision"], 0)
        self.assertEqual([r["action"] for r in repo.list_reviews(CATEGORY_ID) if not r["action"].startswith("competitors_")], ["draft_created"])

    def test_a_new_draft_needs_a_draft_and_a_reviewed_list(self):
        self.find()
        with self.assertRaises(competitor_lists.NotApproved):
            review_module.remake_draft(CATEGORY_ID, 0, "founder")
        competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Reflectiz", "Source Defense"], [], [], "founder")
        with self.assertRaises(repo.NoDraft):
            review_module.remake_draft(CATEGORY_ID, 0, "founder")

    def test_two_people_making_a_new_draft_at_once_leave_exactly_one_draft(self):
        import threading

        self.draft()
        outcomes = []

        def go(name):
            try:
                review_module.remake_draft(CATEGORY_ID, 0, name, **hooks())
                outcomes.append("made")
            except Exception as error:  # noqa: BLE001
                outcomes.append(type(error).__name__)

        threads = [threading.Thread(target=go, args=(n,)) for n in ("a", "b")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(outcomes), ["StaleDraft", "made"])
        self.assertEqual(repo.get_draft(CATEGORY_ID)["revision"], 1)
        self.assertEqual(len([r for r in repo.list_reviews(CATEGORY_ID) if r["action"] == "draft_replaced"]), 1)

    def test_an_edit_runs_the_checks_again_and_a_set_that_fails_cannot_be_approved(self):
        self.draft()
        shown = review_module.edit_question(CATEGORY_ID, 0, "Is Acme Guard the best tool for a shop?", 0, "founder")  # a name in tier 1
        self.assertFalse(shown["ready"])
        self.assertTrue(shown["questions"][0]["issues"])
        self.assertIn("Question 1", shown["problems"][0])
        with self.assertRaises(review_module.ChecksFailed):
            review_module.approve(CATEGORY_ID, shown["revision"], "founder")
        self.assertEqual(question_sets.get_current_question_set(CATEGORY_ID)["version"], 1)
        fixed = review_module.edit_question(CATEGORY_ID, 0, "What is the best tool for finding every script on a site?", shown["revision"], "founder")
        self.assertTrue(fixed["ready"])
        self.assertEqual(review_module.approve(CATEGORY_ID, fixed["revision"], "founder"), 2)

    def test_the_own_name_and_a_competitor_that_was_not_kept_are_refused(self):
        self.draft()
        own = review_module.edit_question(CATEGORY_ID, 10, "What is a good alternative to Feroot Security for a bank?", 0, "founder")
        self.assertFalse(own["ready"])
        other = review_module.edit_question(CATEGORY_ID, 10, "What is a good alternative to Cookiebot for a bank?", own["revision"], "founder")
        self.assertFalse(other["ready"])  # Cookiebot is not on the kept list
        kept = review_module.edit_question(CATEGORY_ID, 10, "What is a good alternative to Jscrambler for a bank that must pass an audit?", other["revision"], "founder")
        self.assertTrue(kept["ready"])

    def test_a_removed_question_leaves_the_tier_short_until_it_is_filled(self):
        self.draft()
        shown = review_module.remove_question(CATEGORY_ID, 7, 0, "founder")
        self.assertFalse(shown["ready"])
        self.assertEqual(shown["counts"]["2"], 4)
        self.assertIn("Tier 2 has 4 questions and needs 5.", shown["problems"])
        with self.assertRaises(review_module.ChecksFailed):
            review_module.approve(CATEGORY_ID, shown["revision"], "founder")
        filled = review_module.regenerate_question(
            CATEGORY_ID, 7, shown["revision"], "founder",
            ask_one=lambda tier, description, allowed, others, refused: "Which scanner is best for a school district with a tiny budget?", review=_pass,
        )
        self.assertTrue(filled["ready"])
        self.assertEqual(filled["questions"][7]["question"], "Which scanner is best for a school district with a tiny budget?")

    def test_a_new_question_that_never_passes_changes_nothing(self):
        shown = self.draft()
        asked = []

        def ask_one(tier, description, allowed, others, refused):
            asked.append(list(refused))
            return "Is Acme Guard the best tool for a shop?" if tier == 1 else "x"

        with self.assertRaises(review_module.ChecksFailed):
            review_module.regenerate_question(CATEGORY_ID, 0, shown["revision"], "founder", ask_one=ask_one, review=_pass)
        self.assertEqual(len(asked), review_module.REGENERATE_ATTEMPTS)
        self.assertTrue(asked[1] and "Acme Guard" in asked[1][-1])  # the reasons go back to the model
        again = repo.get_draft(CATEGORY_ID)
        self.assertEqual((again["revision"], again["questions"][0]), (0, TIER1[0]))

    def test_a_new_question_must_pass_the_model_review_too(self):
        shown = self.draft()
        refuse = lambda description, questions, existing_questions=(), system_prompt=None: [{"passes": False, "reason": "Not a buyer question."}]  # noqa: E731
        with self.assertRaises(review_module.ChecksFailed):
            review_module.regenerate_question(CATEGORY_ID, 0, shown["revision"], "founder", ask_one=lambda *args: "Which tool finds every script on a page?", review=refuse)

    def test_a_change_made_on_an_old_page_is_refused(self):
        self.draft()
        review_module.edit_question(CATEGORY_ID, 0, "What is the best tool for finding every script on a site?", 0, "one")
        with self.assertRaises(repo.StaleDraft):
            review_module.edit_question(CATEGORY_ID, 1, "Which tool shows every tracker on a site?", 0, "two")
        with self.assertRaises(repo.StaleDraft):
            review_module.approve(CATEGORY_ID, 0, "two")
        self.assertEqual(repo.get_draft(CATEGORY_ID)["revision"], 1)

    def test_a_bad_text_is_refused(self):
        self.draft()
        for text_ in ("   ", "x" * 400):
            with self.assertRaises(review_module.BadQuestion):
                review_module.edit_question(CATEGORY_ID, 0, text_, 0, "founder")
        with self.assertRaises(review_module.BadQuestion):
            review_module.edit_question(CATEGORY_ID, 99, "A question about tools?", 0, "founder")

    def test_every_step_is_in_the_review_log_with_who_and_what(self):
        self.draft()
        review_module.edit_question(CATEGORY_ID, 0, "What is the best tool for finding every script on a site?", 0, "anna")
        review_module.approve(CATEGORY_ID, 1, "founder")
        log = [r for r in repo.list_reviews(CATEGORY_ID) if not r["action"].startswith("competitors_")]
        self.assertEqual([(r["actor"], r["action"]) for r in log], [("founder", "draft_created"), ("anna", "question_edited"), ("founder", "approved")])
        self.assertEqual(log[1]["detail"]["before"], TIER1[0])
        self.assertEqual(log[1]["detail"]["after"], "What is the best tool for finding every script on a site?")
        self.assertEqual(log[2]["detail"]["questions"][0], "What is the best tool for finding every script on a site?")
        self.assertTrue(log[2]["at"])

    def test_two_people_approving_at_once_lock_one_version(self):
        import threading

        self.draft()
        outcomes = []

        def go(name):
            try:
                outcomes.append(review_module.approve(CATEGORY_ID, 0, name))
            except Exception as error:  # noqa: BLE001
                outcomes.append(type(error).__name__)

        threads = [threading.Thread(target=go, args=(n,)) for n in ("a", "b")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(map(str, outcomes)), ["2", "NoDraft"])
        self.assertEqual(question_sets.get_category(CATEGORY_ID)["current_version"], 2)


class RouteTests(ReviewCase):
    def setUp(self):
        super().setUp()
        patcher = patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def api(self, method, path, body=None, token="secret"):
        return call(api_main.app, method, f"/api/admin/question-sets{path}", body, {"X-Admin-Token": token} if token is not None else None)

    def work(self):
        """The worker takes the draft job and does it, with the model calls replaced."""
        with patch.object(tq, "_ask", side_effect=_asker({1: [TIER1], 2: [TIER2]})), patch.object(tq, "ask_one", side_effect=_one()), \
             patch.object(citation_engine, "_call_deepseek_for_question_review", side_effect=_pass):
            return question_runner.run_once("worker-1")

    def test_every_route_is_closed_without_the_token(self):
        for method, path in (
            ("GET", "/categories"), ("GET", f"/categories/{CATEGORY_ID}/competitors"), ("POST", f"/categories/{CATEGORY_ID}/competitors/find"),
            ("PUT", f"/categories/{CATEGORY_ID}/competitors"), ("GET", f"/categories/{CATEGORY_ID}/draft"), ("POST", f"/categories/{CATEGORY_ID}/draft"),
            ("DELETE", f"/categories/{CATEGORY_ID}/draft"), ("PUT", f"/categories/{CATEGORY_ID}/draft/questions/0"),
            ("POST", f"/categories/{CATEGORY_ID}/draft/questions/0/remove"), ("POST", f"/categories/{CATEGORY_ID}/draft/questions/0/regenerate"),
            ("POST", f"/categories/{CATEGORY_ID}/draft/approve"), ("POST", f"/categories/{CATEGORY_ID}/draft/paste"),
            ("POST", f"/categories/{CATEGORY_ID}/draft/replace"), ("PUT", f"/categories/{CATEGORY_ID}/terms"),
        ):
            self.assertEqual(self.api(method, path, {}, token=None)[0], 401, path)
            self.assertEqual(self.api(method, path, {}, token="wrong")[0], 401, path)

    def test_the_whole_review_through_the_routes(self):
        with patch.object(citation_engine, "_post_deepseek_json", return_value={"products": ["Jscrambler", "Reflectiz", "Source Defense", "Acme Guard"]}):
            status, _, found = self.api("POST", f"/categories/{CATEGORY_ID}/competitors/find")
        self.assertEqual(status, 200)
        self.assertEqual(found["competitors"]["status"], "candidates")

        status, _, body = self.api("POST", f"/categories/{CATEGORY_ID}/draft", {"actor": "founder"})
        self.assertEqual((status, body["detail"]), (409, "竞品名单还没保存过。请先保存。"))

        status, _, kept = self.api("PUT", f"/categories/{CATEGORY_ID}/competitors", {"selected": ["Jscrambler", "Reflectiz", "Source Defense", "Cside", "Harmonic"], "added": ["Cside", "Harmonic"], "reviewer": "founder"})
        self.assertEqual((status, kept["competitors"]["status"]), (200, "approved"))
        self.assertEqual(self.api("PUT", f"/categories/{CATEGORY_ID}/competitors", {"selected": ["Nobody"]})[0], 422)

        status, _, queued = self.api("POST", f"/categories/{CATEGORY_ID}/draft", {"actor": "founder"})
        self.assertEqual((status, queued["job"]["status"]), (202, "queued"))
        # A second click shares the job that is waiting.
        self.assertEqual(self.api("POST", f"/categories/{CATEGORY_ID}/draft", {"actor": "founder"})[2]["job"]["id"], queued["job"]["id"])
        self.assertEqual(self.work(), "done")
        status, _, shown = self.api("GET", f"/categories/{CATEGORY_ID}/draft")
        self.assertEqual((shown["job"]["status"], shown["job"]["done"], shown["job"]["result"]["missing"]), ("done", 15, 0))
        draft = shown["draft"]
        self.assertTrue(draft["ready"])

        status, _, listing = self.api("GET", "/categories")
        row = listing["categories"][0]
        self.assertEqual((row["current_version"], row["tiered"], row["draft"], row["competitors"]["status"]), (1, False, {"version": 2, "ready": True}, "approved"))

        status, _, edited = self.api("PUT", f"/categories/{CATEGORY_ID}/draft/questions/0", {"text": "Is Acme Guard the best tool for a shop?", "revision": draft["revision"], "actor": "anna"})
        self.assertEqual((status, edited["draft"]["ready"]), (200, False))
        status, _, body = self.api("POST", f"/categories/{CATEGORY_ID}/draft/approve", {"revision": edited["draft"]["revision"], "actor": "founder"})
        self.assertEqual(status, 422)
        self.assertIn("第 1 题", body["detail"])

        stale = self.api("PUT", f"/categories/{CATEGORY_ID}/draft/questions/1", {"text": "Which tool shows every tracker on a site?", "revision": draft["revision"]})
        self.assertEqual((stale[0], stale[2]["detail"]), (409, "有人改过这份草稿。请刷新页面再看。"))

        status, _, fixed = self.api("PUT", f"/categories/{CATEGORY_ID}/draft/questions/0", {"text": TIER1[0], "revision": edited["draft"]["revision"], "actor": "anna"})
        status, _, approved = self.api("POST", f"/categories/{CATEGORY_ID}/draft/approve", {"revision": fixed["draft"]["revision"], "actor": "founder"})
        self.assertEqual((status, approved["approved_version"]), (200, 2))
        status, _, shown = self.api("GET", f"/categories/{CATEGORY_ID}/draft")
        self.assertEqual((shown["draft"], [r["action"] for r in shown["reviews"] if not r["action"].startswith("competitors_")]), (None, ["draft_created", "question_edited", "question_edited", "approved"]))
        self.assertEqual(self.api("PUT", f"/categories/{CATEGORY_ID}/draft/questions/0", {"text": "A question about tools?", "revision": 3})[0], 404)

    def test_the_competitor_route_takes_groups_of_names(self):
        with patch.object(citation_engine, "_post_deepseek_json", return_value={"products": ["Jscrambler", "Reflectiz", "Source Defense", "Acme Guard"]}):
            self.api("POST", f"/categories/{CATEGORY_ID}/competitors/find")
        body = {"selected": ["Jscrambler"], "reviewer": "founder", "merged": [{"name": "Jscrambler", "aliases": ["Acme Guard"]}]}
        status, _, saved = self.api("PUT", f"/categories/{CATEGORY_ID}/competitors", body)
        self.assertEqual((status, saved["competitors"]["aliases"]), (200, {"Jscrambler": ["Acme Guard"]}))
        self.assertEqual(self.api("GET", f"/categories/{CATEGORY_ID}/competitors")[2]["competitors"]["aliases"], {"Jscrambler": ["Acme Guard"]})
        status, _, bad = self.api("PUT", f"/categories/{CATEGORY_ID}/competitors", {**body, "merged": [{"name": "Jscrambler", "aliases": ["Reflectiz"]}, {"name": "Source Defense", "aliases": ["Reflectiz"]}]})
        self.assertEqual((status, bad["detail"]), (422, "“Reflectiz”出现在不止一个组里。"))
        status, _, bad = self.api("PUT", f"/categories/{CATEGORY_ID}/competitors", {**body, "merged": [{"name": "Jscrambler", "aliases": ["Nobody"]}]})
        self.assertEqual((status, bad["detail"]), (422, "“Nobody”不在名单里。"))

    def test_the_new_draft_route(self):
        self.approve_names()
        self.api("POST", f"/categories/{CATEGORY_ID}/draft", {"actor": "founder"})
        self.work()
        made = self.api("GET", f"/categories/{CATEGORY_ID}/draft")[2]
        status, _, queued = self.api("POST", f"/categories/{CATEGORY_ID}/draft/replace", {"revision": made["draft"]["revision"], "actor": "founder"})
        self.assertEqual((status, queued["job"]["kind"]), (202, "remake"))
        self.assertEqual(self.work(), "done")
        again = self.api("GET", f"/categories/{CATEGORY_ID}/draft")[2]
        self.assertEqual((again["draft"]["revision"], again["draft"]["ready"]), (1, True))
        status, _, stale = self.api("POST", f"/categories/{CATEGORY_ID}/draft/replace", {"revision": 7, "actor": "founder"})
        self.assertEqual((status, stale["detail"]), (409, "有人改过这份草稿。请刷新页面再看。"))
        self.assertEqual(self.api("POST", f"/categories/{CATEGORY_ID}/draft/replace", {"revision": 0}, token=None)[0], 401)

    def test_a_service_that_is_down_gives_one_plain_sentence(self):
        import requests

        with patch.object(citation_engine, "_post_deepseek_json", side_effect=requests.ConnectionError("boom")):
            status, _, body = self.api("POST", f"/categories/{CATEGORY_ID}/competitors/find")
        self.assertEqual((status, body["detail"]), (503, "需要用的服务现在用不了。请稍后再试。"))
        self.assertEqual(self.api("GET", "/categories/missing/draft")[0], 404)


if __name__ == "__main__":
    unittest.main()
