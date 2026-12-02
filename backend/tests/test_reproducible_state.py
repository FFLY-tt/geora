"""
Tests for the shared, committed state (question sets, company
categories, judgment cache) that makes a diagnosis reproducible on any
machine: frozen per-category question sets, their automatic quality
check, and that deleting every local cache changes nothing as long as
state/ is present.

Every DeepSeek, Perplexity, and page fetch call is mocked; the state
directory and the local data directory are redirected to temp dirs.
"""

import json
import shutil
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_THIS_DIR = Path(__file__).resolve().parent
_SERVICE_DIR = _THIS_DIR.parent  # backend/diagnosis
_BACKEND_DIR = _SERVICE_DIR.parent  # backend/


import diagnosis.engines._question_sets as question_sets  # noqa: E402
import diagnosis.engines.citation_engine as citation_engine  # noqa: E402
import diagnosis.engines.evidence_engine as evidence_engine  # noqa: E402
import diagnosis.engines.recency_engine as recency_engine  # noqa: E402
import diagnosis.engines.relevance_engine as relevance_engine  # noqa: E402
import diagnosis.engines.technical_engine as technical_engine  # noqa: E402
from diagnosis.engines import tiered_questions  # noqa: E402
from diagnosis import provenance  # noqa: E402
from diagnosis import result_cache  # noqa: E402
from tests._db import DatabaseTestCase  # noqa: E402
from shared.db import session as db_session  # noqa: E402
from shared.db.repositories import question_sets as question_set_repo  # noqa: E402
from sqlalchemy import text  # noqa: E402
from shared.config import Settings  # noqa: E402
from tests._question_fixtures import QUESTIONS_15, distinct_questions  # noqa: E402

_FAKE_SETTINGS = Settings(perplexity_api_key="test-key", deepseek_api_key="test-key")
_FAKE_PLAIN_FINDING = ({"what_we_found": "stub", "what_it_costs_you": "", "fix_it_today": ""}, [])

QUESTIONS = list(QUESTIONS_15)
CATEGORY = {"name": "Client side web security", "description": "Tools that monitor scripts running in visitors' browsers."}
ALL_PASS = [{"passes": True, "reason": "A real buyer would ask this."}] * 15


class _StateDirTestCase(DatabaseTestCase):
    """Question sets, company categories, judgments and results all live in the test database."""


def _citation_patches(stack: ExitStack, *, queries_side_effect=None, match=None, review=ALL_PASS, homepage="Homepage text"):
    """Mock every external call citation_engine makes; returns the mocks that matter."""
    stack.enter_context(patch.object(citation_engine, "settings", _FAKE_SETTINGS))
    stack.enter_context(patch.object(citation_engine, "make_plain_finding", return_value=_FAKE_PLAIN_FINDING))
    stack.enter_context(
        patch.object(
            citation_engine,
            "_call_perplexity",
            return_value={"choices": [{"message": {"content": "Some other vendor."}}], "citations": []},
        )
    )
    mocks = SimpleNamespace(
        fetch=stack.enter_context(patch.object(citation_engine, "fetch_page_text", return_value=homepage)),
        category=stack.enter_context(patch.object(citation_engine, "_call_deepseek_for_category", return_value=dict(CATEGORY))),
        match=stack.enter_context(
            patch.object(
                citation_engine,
                "_call_deepseek_for_category_match",
                return_value=match or {"matched_category_id": None, "reason": "Different product."},
            )
        ),
        # A new category is made in three tiers: one ask and one review for each tier, 5 questions each.
        queries=stack.enter_context(
            patch.object(
                tiered_questions,
                "_ask",
                side_effect=queries_side_effect or (lambda tier, description, allowed, feedback=(): QUESTIONS[(tier - 1) * 5 : tier * 5]),
            )
        ),
        review=stack.enter_context(
            patch.object(
                citation_engine,
                "_call_deepseek_for_question_review",
                side_effect=review if callable(review) else (lambda description, questions, existing=(), system_prompt=None: list(review[: len(questions)])),
            )
        ),
    )
    return mocks


def _wait_and_approve(company, domain, **patch_kwargs):
    """
    The first diagnosis of a new kind of product makes a draft and waits (NewCategoryWaiting). Approve the draft, as the founder
    does. Returns (the mocks of the first run, the category id). The caller then runs the diagnosis again on the approved set.
    """
    with ExitStack() as stack:
        mocks = _citation_patches(stack, **patch_kwargs)
        try:
            citation_engine.check_citation_visibility(company, domain)
        except citation_engine.NewCategoryWaiting as waiting:
            category_id = waiting.category_id
        else:
            raise AssertionError("a new kind of product must wait for approval")
    draft = question_set_repo.get_draft(category_id)
    question_set_repo.approve_draft(category_id, draft["revision"], "tester")
    return mocks, category_id


class QuestionSetPerCategoryTests(_StateDirTestCase):
    def test_second_diagnosis_of_same_company_never_calls_llm_for_questions(self):
        first, _category_id = _wait_and_approve("Feroot Security", "feroot.com")
        self.assertEqual(first.queries.call_count, 3)  # one for each tier
        with ExitStack() as stack:
            _citation_patches(stack)
            result1 = citation_engine.check_citation_visibility("Feroot Security", "feroot.com")

        with ExitStack() as stack:
            second = _citation_patches(stack)
            result2 = citation_engine.check_citation_visibility("Feroot Security", "https://www.feroot.com/")

        second.fetch.assert_not_called()
        second.category.assert_not_called()
        second.match.assert_not_called()
        second.queries.assert_not_called()
        second.review.assert_not_called()
        self.assertEqual(result2.details["queries_total"], 15)
        self.assertEqual(result1.details["question_set"]["category_id"], result2.details["question_set"]["category_id"])
        self.assertEqual(result2.details["question_set"]["source"], "existing_company_assignment")
        self.assertEqual([e["query"] for e in result2.details["per_query_results"]], QUESTIONS)

    def test_second_company_in_same_category_reuses_the_question_set(self):
        _first, category_id = _wait_and_approve("Feroot Security", "feroot.com")

        with ExitStack() as stack:
            second = _citation_patches(
                stack, match={"matched_category_id": category_id, "reason": "Both monitor browser scripts."}
            )
            result2 = citation_engine.check_citation_visibility("OtherCo", "otherco.com")

        second.match.assert_called_once()
        second.queries.assert_not_called()
        second.review.assert_not_called()
        self.assertEqual(result2.details["question_set"]["category_id"], category_id)
        self.assertEqual(result2.details["question_set"]["source"], "matched_existing_category")
        self.assertEqual([e["query"] for e in result2.details["per_query_results"]], QUESTIONS)

        assignment = question_sets.get_company_assignment("otherco.com")
        self.assertEqual(assignment["category_id"], category_id)
        self.assertEqual(assignment["match_decision"], {"matched_existing": True, "reason": "Both monitor browser scripts."})
        self.assertEqual(len(question_sets.list_categories()), 1)

    def test_new_category_record_has_every_required_field(self):
        _wait_and_approve("Feroot Security", "feroot.com")

        [category] = question_sets.list_categories()
        record = question_sets.get_category(category["category_id"])
        self.assertEqual(record["category_name"], CATEGORY["name"])
        self.assertEqual(record["category_description"], CATEGORY["description"])
        self.assertEqual(record["current_version"], 1)
        version = record["versions"][0]
        self.assertEqual(version["version"], 1)
        self.assertEqual(version["questions"], QUESTIONS)
        self.assertEqual(version["status"], "frozen")
        self.assertRegex(version["generated_on"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(version["tiers"], [1] * 5 + [2] * 5 + [3] * 5)
        reviewed = [q for tier in version["auto_check"]["attempts"][0]["tiers"] for q in tier["questions"]]
        self.assertEqual(len(reviewed), 15)
        self.assertTrue(all(q["review"]["passes"] and q["review"]["reason"] for q in reviewed))

    def test_question_set_never_expires(self):
        _wait_and_approve("Feroot Security", "feroot.com")

        # Pretend the set was generated years ago: nothing may regenerate it.
        # The guard trigger refuses to change a stored version, so it is switched off for this one edit.
        with db_session.get_engine().begin() as connection:
            connection.execute(text("ALTER TABLE question_sets DISABLE TRIGGER question_sets_guard"))
            connection.execute(text("UPDATE question_sets SET details = jsonb_set(details, '{generated_on}', '\"2001-01-01\"')"))
            connection.execute(text("ALTER TABLE question_sets ENABLE TRIGGER question_sets_guard"))

        with ExitStack() as stack:
            later = _citation_patches(stack)
            citation_engine.check_citation_visibility("Feroot Security", "feroot.com")
        later.queries.assert_not_called()

    def test_explicit_new_version_keeps_old_version(self):
        _wait_and_approve("Feroot Security", "feroot.com")
        [category] = question_sets.list_categories()
        category_id = category["category_id"]

        new_record = {"questions": [q + " Now?" for q in QUESTIONS], "status": "frozen", "generated_on": "2026-10-12"}
        self.assertEqual(question_sets.add_question_set_version(category_id, new_record), 2)

        record = question_sets.get_category(category_id)
        self.assertEqual([v["version"] for v in record["versions"]], [1, 2])
        self.assertEqual(record["versions"][0]["questions"], QUESTIONS)
        self.assertEqual(question_sets.get_current_question_set(category_id)["version"], 2)


class QuestionSetAutoCheckTests(_StateDirTestCase):
    def test_failed_auto_check_is_retried_then_frozen(self):
        pass5 = [{"passes": True, "reason": "A real buyer would ask this."}] * 5
        reviews = iter([[{"passes": False, "reason": "Sounds like a vendor wrote it."}] + pass5[1:], list(pass5), list(pass5), list(pass5)])
        mocks, _category_id = _wait_and_approve(
            "Feroot Security", "feroot.com", review=lambda description, questions, existing=(), system_prompt=None: next(reviews)
        )
        with ExitStack() as stack:
            _citation_patches(stack)
            result = citation_engine.check_citation_visibility("Feroot Security", "feroot.com")

        self.assertEqual(mocks.queries.call_count, 4)  # the three tiers, and tier 1 again
        self.assertEqual(result.details["question_set"]["status"], "frozen")
        self.assertNotIn("note", result.details["question_set"])

    def test_a_tier_that_never_passes_stores_nothing_and_the_diagnosis_says_it_could_not_run(self):
        def review(description, questions, existing=(), system_prompt=None):
            second_tier = "- It is about one specific situation" in (system_prompt or "")
            return [{"passes": not second_tier, "reason": "ok" if not second_tier else "Not a real buyer question."} for _ in questions]

        with ExitStack() as stack:
            mocks = _citation_patches(stack, review=review)
            result = citation_engine.check_citation_visibility("Feroot Security", "feroot.com")

        self.assertEqual(mocks.queries.call_count, 3 + 2)  # all tiers once, then only tier 2 twice more
        self.assertEqual(result.score, -1)
        self.assertEqual(question_sets.list_categories(), [])

    def test_brand_or_wrong_count_batches_are_never_stored(self):
        tier_1 = iter([["Is Feroot Security good?"] + QUESTIONS[1:5], QUESTIONS[:4], ["Should I buy from feroot.com?"] + QUESTIONS[1:5]])

        def ask(tier, description, allowed, feedback=()):
            return next(tier_1) if tier == 1 else QUESTIONS[(tier - 1) * 5 : tier * 5]

        with ExitStack() as stack:
            _citation_patches(stack, queries_side_effect=ask)
            result = citation_engine.check_citation_visibility("Feroot Security", "feroot.com")

        self.assertEqual(result.score, -1)
        self.assertEqual(question_sets.list_categories(), [])
        self.assertIsNone(question_sets.get_company_assignment("feroot.com"))


# ---------------------------------------------------------------------------
# Deleting every local cache must not change the five reason scores.
# ---------------------------------------------------------------------------

DOMAIN = "feroot.com"
HOMEPAGE_HTML = (
    "<html><head><title>Acme</title></head><body><h1>Acme</h1><h2>A</h2><h2>B</h2>"
    "<p>We cut checkout fraud by 42% for 1,200 customers. SOC 2 certified.</p>"
    '<a href="/pricing">Pricing</a></body></html>'
)
PAGE_TEXT = "We cut checkout fraud by 42% for 1,200 customers. SOC 2 certified."


def _fake_response():
    return SimpleNamespace(
        url=f"https://{DOMAIN}/",
        text=HOMEPAGE_HTML,
        headers={"Last-Modified": "Mon, 05 Oct 2026 00:00:00 GMT"},
    )


class _Judges:
    """Stand-ins for every LLM judgment call behind the five reason dimensions; counts calls."""

    def __init__(self, seed: int):
        self.seed = seed
        self.calls = 0
        self._lock = threading.Lock()

    def _count(self):
        with self._lock:
            self.calls += 1

    def evidence(self, page_text):
        self._count()
        return [{"category": "number_or_statistic", "quote": "42%"}] * (1 + self.seed % 2)

    def relevance(self, question, pages_text):
        self._count()
        return {"classification": ["answered", "partial", "missing"][self.seed % 3], "evidence_sentence": "", "source_url": ""}


def _run_four_reasons(judges: _Judges) -> dict:
    """Run citation (for its questions) plus the other reason engines of the free diagnosis with every outside call mocked."""
    if question_sets.get_company_assignment(DOMAIN) is None:
        _wait_and_approve("Acme", DOMAIN, homepage=PAGE_TEXT)
    with ExitStack() as stack:
        _citation_patches(stack, homepage=PAGE_TEXT)
        for engine in (relevance_engine, recency_engine, technical_engine):
            stack.enter_context(patch.object(engine, "settings", _FAKE_SETTINGS))
            stack.enter_context(patch.object(engine, "make_plain_finding", return_value=_FAKE_PLAIN_FINDING))
        # evidence_engine is rule-based: only its page fetch is mocked.
        stack.enter_context(
            patch.object(evidence_engine, "_fetch_html", side_effect=lambda url: (f"https://{DOMAIN}/", HOMEPAGE_HTML))
        )
        stack.enter_context(patch.object(relevance_engine, "_fetch_homepage_response", return_value=_fake_response()))
        stack.enter_context(patch.object(relevance_engine, "fetch_page_text", return_value=PAGE_TEXT))
        stack.enter_context(
            patch.object(relevance_engine, "_call_deepseek_for_relevance_judgment", side_effect=judges.relevance)
        )
        stack.enter_context(patch.object(recency_engine, "_fetch_homepage", return_value=_fake_response()))
        stack.enter_context(patch.object(technical_engine, "fetch_page_html", return_value=HOMEPAGE_HTML))
        stack.enter_context(
            patch.object(
                technical_engine,
                "_check_crawler_access",
                return_value={"points": 30, "allowed_crawlers": ["GPTBot"], "blocked_crawlers": []},
            )
        )

        citation = citation_engine.check_citation_visibility("Acme", DOMAIN)
        results = [
            relevance_engine.check_topic_relevance(DOMAIN, citation),
            evidence_engine.check_evidence_density(DOMAIN),
            recency_engine.check_recency(DOMAIN),
            technical_engine.check_technical_readability(DOMAIN),
        ]
    dimensions = [citation.model_dump()] + [r.model_dump() for r in results]
    result_cache.save_result(DOMAIN, {"company_name": "Acme", "domain": DOMAIN, "dimensions": dimensions})
    return {"scores": {r.dimension: r.score for r in results}, "provenance": provenance.build_provenance(dimensions)}


class DeletingLocalCachesTests(_StateDirTestCase):
    def test_five_reason_scores_unchanged_and_no_llm_judgment_after_deleting_local_caches(self):
        first_judges = _Judges(seed=1)
        first = _run_four_reasons(first_judges)
        self.assertGreater(first_judges.calls, 0)
        self.assertTrue(all(score != -1 for score in first["scores"].values()), first["scores"])
        self.assertIsNotNone(result_cache.get_cached_result(DOMAIN))

        # "Another machine": the stored results are gone, only the judgments and the question sets remain.
        with db_session.get_engine().begin() as connection:
            connection.execute(text("DELETE FROM diagnosis_results"))

        # Different seed: any judgment that is NOT served from state/ would change a score.
        second_judges = _Judges(seed=2)
        second = _run_four_reasons(second_judges)

        self.assertEqual(second["scores"], first["scores"])
        self.assertEqual(second_judges.calls, 0)
        self.assertEqual(second["provenance"]["method_versions"], first["provenance"]["method_versions"])
        self.assertEqual(second["provenance"]["question_set"], first["provenance"]["question_set"])
        # citation_visibility only reads the homepage the first time a company is classified.
        first_pages = {k: v for k, v in first["provenance"]["pages"].items() if k != "citation_visibility"}
        self.assertEqual(second["provenance"]["pages"], first_pages)

    def test_provenance_records_versions_question_set_pages_and_date(self):
        result = _run_four_reasons(_Judges(seed=0))
        prov = result["provenance"]
        self.assertEqual(set(prov["method_versions"]), {
            "citation_visibility", "topic_relevance", "evidence_density",
            "content_recency", "technical_readability", "source_layers", "answer_engine",
        })
        self.assertEqual(prov["question_set"]["version"], 1)
        self.assertRegex(prov["run_date"], r"^\d{4}-\d{2}-\d{2}$")
        for dimension in ("topic_relevance", "evidence_density", "content_recency", "technical_readability"):
            self.assertTrue(prov["pages"][dimension], dimension)
            for page in prov["pages"][dimension]:
                self.assertRegex(page["text_sha256"], r"^[0-9a-f]{64}$")


class ConcurrentQuestionSetTests(_StateDirTestCase):
    def test_two_new_versions_at_once_get_two_numbers_and_one_stays_active(self):
        category_id = question_sets.create_category(CATEGORY["name"], CATEGORY["description"], {"questions": QUESTIONS, "status": "frozen"})
        numbers = []

        def add():
            numbers.append(question_sets.add_question_set_version(category_id, {"questions": QUESTIONS, "status": "frozen"}))

        threads = [threading.Thread(target=add) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(sorted(numbers), [2, 3, 4, 5])
        record = question_sets.get_category(category_id)
        self.assertEqual(record["current_version"], 5)
        self.assertEqual([v["version"] for v in record["versions"]], [1, 2, 3, 4, 5])


if __name__ == "__main__":
    unittest.main()
