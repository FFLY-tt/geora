"""
The draft writer with fake providers only: the writer, the fact check and the web are all fakes, so nothing leaves the
machine. It checks that only the skill of the task type is given, that claims without a fact are listed, that a retry
makes one draft and pays once, that the cost is recorded, and how a brand name is taken from a page.
"""

import copy
import json
import os
import unittest
from decimal import Decimal
from unittest.mock import patch

import requests

from agent import draft_writer
from agent.runtime import SkillLibrary, StepFailed
from shared import promise_phrases, config, task_states
from shared.config import Settings
from shared.db.repositories import api_calls, facts, tasks
from shared.providers import core, prices
from tests.test_fact_library import _deepseek
from tests.test_providers import TEST_PRICES, FakeProviders, _reply

SETTINGS = Settings(
    perplexity_api_key=None, deepseek_api_key="d-key", vertex_project_id="proj", vertex_location="global",
    vertex_model="gemini-3.5-flash", draft_writer="vertex_gemini", draft_thinking_level="low", draft_max_output_tokens=9000,
)
PRICES = {**TEST_PRICES, "vertex_gemini/gemini-3.5-flash": {"input_per_million_usd": 1.5, "output_per_million_usd": 9.0},
          "deepseek/deepseek-flash": {"input_per_million_usd": 0.3, "output_per_million_usd": 1.2}}

DRAFT_DATA = {
    "title": "How to check if AI recommends your SaaS",
    "description": "A plain way to see if AI assistants name you.",
    "body_markdown": "# How can a B2B SaaS check whether AI assistants recommend it?\n\ngeora asks AI 15 realistic buyer questions. It costs 99 dollars a month for every team. [FACT NEEDED: the number of customers]\n\nLast updated: November 30, 2026",
    "faq": [{"question": "Is it free?", "answer": "Yes, the first check is free."}],
    "schema_jsonld": '{"@type": "FAQPage"}',
    "internal_links": ["/pricing", "/about"],
    "facts_used": ["how_it_works"],
    "facts_needed": ["the number of customers", "SOC 2 status"],
    "competitor_sources": [],
}
DRAFT_TEXT = json.dumps(DRAFT_DATA)
CLAIMS = {"claims": [
    {"claim": "It costs 99 dollars a month", "kind": "price", "quote": "It costs 99 dollars a month for every team."},
    {"claim": "It asks 15 buyer questions", "kind": "feature", "quote": "geora asks AI 15 realistic buyer questions."},
]}
VERDICTS = {"verdicts": [
    {"id": 0, "verdict": "not_found", "fact_field": None, "reason": "No fact about the price."},
    {"id": 1, "verdict": "supported", "fact_field": "how_it_works", "reason": "The fact says 15 questions."},
]}


def _gemini(text: str, finish: str = "STOP", tokens_in: int = 4000, tokens_out: int = 2000) -> requests.Response:
    return _reply({
        "candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": text}]}, "finishReason": finish}],
        "usageMetadata": {"promptTokenCount": tokens_in, "candidatesTokenCount": tokens_out, "thoughtsTokenCount": 0},
    })


def _page(html: str) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response.encoding = "utf-8"
    response._content = html.encode()
    return response


class DraftCase(FakeProviders):
    kind = "pages-for-ai"
    content: dict = {}
    known_pages: list = []

    def setUp(self):
        super().setUp()
        for patcher in (
            patch.object(core, "settings", SETTINGS), patch.object(draft_writer, "settings", SETTINGS),
            patch.object(prices, "load_prices", return_value=PRICES),
            patch.object(core, "_vertex_token", return_value="fake-token"),
            patch.object(draft_writer, "fetch_known_pages", side_effect=lambda **kw: {"domain": kw["domain"], "pages": list(self.known_pages)}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.workspace = self.make_workspace(None)
        facts.put_fact(self.workspace, "how_it_works", "geora asks AI 15 buyer questions and reports who is named.", "site", "founder")
        for index in range(4):
            facts.put_fact(self.workspace, f"extra_{index}", f"A fact about the product, number {index}.", "site", "founder")
        self.task = tasks.create(self.kind, self.workspace, "Write a page", dict(self.content or {"main_question": "How can a B2B SaaS check whether AI assistants recommend it?", "reason": "AI used 1 page of the site."}))

    def run_ok(self, replies=None):
        self.replies = replies or [_gemini(DRAFT_TEXT), _deepseek(CLAIMS), _deepseek(VERDICTS)]
        return draft_writer.write_draft(self.task.id)

    def vertex_calls(self):
        return [s for s in self.sent if s["provider"] == "vertex_gemini"]


class WriteTests(DraftCase):
    def test_only_the_skill_of_the_task_type_is_given_and_recorded_with_its_hash(self):
        self.run_ok()
        system = self.vertex_calls()[0]["json"]["systemInstruction"]["parts"][0]["text"]
        self.assertIn("Pages that AI can quote", system)
        self.assertNotIn("customer vs one competitor", system)
        self.assertNotIn("comparison", system.lower().split("rules of this run")[0])
        loaded = SkillLibrary().load("pages-for-ai")
        self.assertEqual(tasks.get_step(self.task.id, "write_draft").skills, [{"name": "pages-for-ai", "hash": loaded.content_hash}])
        self.assertEqual(tasks.get(self.task.id).content["draft"]["skills"], [{"name": "pages-for-ai", "hash": loaded.content_hash}])

    def test_the_input_holds_the_task_the_facts_and_a_default_voice(self):
        self.run_ok()
        sent = self.vertex_calls()[0]["json"]
        user = sent["contents"][0]["parts"][0]["text"]
        self.assertIn("How can a B2B SaaS check whether AI assistants recommend it?", user)
        self.assertIn("how_it_works: geora asks AI 15 buyer questions", user)
        self.assertIn("Tone: plain, direct, no hype", user)
        self.assertEqual(sent["generationConfig"], {
            "maxOutputTokens": 9000, "thinkingConfig": {"thinkingLevel": "low"}, "responseMimeType": "application/json", "responseSchema": draft_writer.RESPONSE_SCHEMA})
        self.assertNotIn("tools", sent)  # the writer does not search the web

    def test_a_brand_voice_of_the_workspace_replaces_the_default(self):
        facts.put_voice(self.workspace, "warm and calm", ["clear"], ["revolutionary"], "We keep it simple.")
        self.run_ok()
        user = self.vertex_calls()[0]["json"]["contents"][0]["parts"][0]["text"]
        self.assertIn("Tone: warm and calm", user)
        self.assertIn("Words to avoid: revolutionary", user)
        self.assertNotIn("no hype", user)

    def test_claims_without_a_fact_and_the_facts_needed_are_stored_and_the_task_is_drafted(self):
        draft = self.run_ok()
        task = tasks.get(self.task.id)
        self.assertEqual(task.status, task_states.DRAFTED)
        self.assertEqual(task.content["draft"], draft)
        self.assertEqual([c["claim"] for c in draft["unsupported_claims"]], ["It costs 99 dollars a month"])
        self.assertEqual(draft["unsupported_claims"][0]["verdict"], "not_found")
        self.assertEqual(draft["claims_checked"], 2)
        self.assertEqual(draft["facts_needed"], ["the number of customers", "SOC 2 status"])  # the marker in the text is the same item
        self.assertEqual(draft["facts_used"], ["how_it_works"])
        self.assertEqual((draft["title"], draft["internal_links"]), ("How to check if AI recommends your SaaS", []))  # no known pages, so no links
        self.assertIn("FAQPage", draft["schema"])
        self.assertNotIn("FAQPage", draft["body"])
        self.assertIn("### Is it free?\n\nYes, the first check is free.", draft["body"])  # the FAQ is part of the page text
        self.assertEqual(task.content["reason"], "AI used 1 page of the site.")  # the plan is kept

    def test_the_fact_check_gets_the_page_text_and_not_the_schema(self):
        self.run_ok()
        extract = next(s for s in self.sent if s["provider"] == "deepseek")["json"]["messages"][1]["content"]
        self.assertIn("It costs 99 dollars a month", extract)
        self.assertIn("Yes, the first check is free.", extract)
        self.assertNotIn("FAQPage", extract)
        self.assertNotIn("Last updated", extract)  # the date of the day is not a fact about the product

    def test_the_cost_of_each_call_is_recorded_under_the_task_and_added_to_the_draft(self):
        draft = self.run_ok()
        writer_cost = Decimal("4000") * Decimal("1.5") / 1_000_000 + Decimal("2000") * Decimal("9") / 1_000_000
        spent, calls = api_calls.run_cost(self.task.id, "draft")
        self.assertEqual((spent, calls), (writer_cost, 1))
        total, all_calls = api_calls.run_cost(self.task.id)
        self.assertEqual(all_calls, 3)  # the draft and the two checks
        self.assertEqual(Decimal(draft["cost_usd"]), total)
        self.assertGreater(total, writer_cost)
        self.assertTrue(all(r.workspace_id == self.workspace for r in self.rows()))


class RetryTests(DraftCase):
    def test_a_second_call_writes_no_second_draft_and_asks_nobody(self):
        first = self.run_ok()
        sent_before = len(self.sent)
        self.replies = []
        self.assertEqual(draft_writer.write_draft(self.task.id), first)
        self.assertEqual(len(self.sent), sent_before)
        self.assertEqual(len(self.vertex_calls()), 1)
        self.assertEqual(api_calls.run_cost(self.task.id)[1], 3)

    def test_a_failed_check_is_retried_without_paying_the_writer_again(self):
        self.replies = [_gemini(DRAFT_TEXT), _deepseek({}, 500)]
        with self.assertRaises(StepFailed) as raised:
            draft_writer.write_draft(self.task.id)
        self.assertFalse(raised.exception.final)
        self.assertEqual(tasks.get(self.task.id).status, task_states.PROPOSED)
        draft = self.run_ok([_deepseek(CLAIMS), _deepseek(VERDICTS)])
        self.assertEqual(len(self.vertex_calls()), 1)
        self.assertEqual(tasks.get(self.task.id).status, task_states.DRAFTED)
        self.assertEqual(draft["claims_checked"], 2)

    def test_a_draft_that_was_cut_off_is_no_draft(self):
        self.replies = [_gemini('{"title": "Half', finish="MAX_TOKENS")]
        with self.assertRaises(StepFailed):
            draft_writer.write_draft(self.task.id)
        self.assertEqual(tasks.get(self.task.id).status, task_states.PROPOSED)
        self.assertNotIn("draft", tasks.get(self.task.id).content)

    def test_two_workers_at_once_make_one_draft(self):
        import threading

        results, errors = [], []
        self.replies = [_gemini(DRAFT_TEXT), _deepseek(CLAIMS), _deepseek(VERDICTS)] * 2

        def work():
            try:
                results.append(draft_writer.write_draft(self.task.id))
            except Exception as error:  # the second worker may find the step busy
                errors.append(type(error).__name__)

        threads = [threading.Thread(target=work) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.vertex_calls()), 1)
        self.assertEqual(tasks.get(self.task.id).status, task_states.DRAFTED)
        self.assertTrue(results)


class RefusalTests(DraftCase):
    def test_the_anthropic_writer_is_not_built_and_changes_nothing(self):
        anthropic = Settings(**{**SETTINGS.__dict__, "draft_writer": "anthropic"})
        with patch.object(draft_writer, "settings", anthropic), self.assertRaises(draft_writer.DraftNotSupported):
            draft_writer.write_draft(self.task.id)
        self.assertEqual(self.sent, [])
        self.assertEqual(tasks.get(self.task.id).status, task_states.PROPOSED)
        self.assertIsNone(tasks.get_step(self.task.id, "write_draft"))

    def test_internal_links_are_kept_only_when_they_are_in_the_known_pages_list(self):
        self.known_pages = ["https://acme1.com/pricing", "https://acme1.com/blog/x"]
        draft = self.run_ok([_gemini(json.dumps({**DRAFT_DATA, "internal_links": ["/pricing", "/about", "https://acme1.com/blog/x"]})), _deepseek(CLAIMS), _deepseek(VERDICTS)])
        self.assertEqual(draft["internal_links"], ["https://acme1.com/pricing", "https://acme1.com/blog/x"])
        user = self.vertex_calls()[0]["json"]["contents"][0]["parts"][0]["text"]
        self.assertIn("the only pages internal_links may use): https://acme1.com/pricing", user)

    def test_with_no_known_pages_the_writer_is_told_to_leave_the_links_out(self):
        self.run_ok()
        self.assertIn("Known pages list of the customer's website: empty. Leave the internal_links part out.", self.vertex_calls()[0]["json"]["contents"][0]["parts"][0]["text"])

    def test_the_buyer_questions_and_the_cited_pages_of_the_task_reach_the_writer(self):
        self.task = tasks.create(self.kind, self.workspace, "Another page", {
            "main_question": "Which tool fits a bank?", "buyer_questions": ["Which tool fits a bank?", "What is cheapest?"],
            "pages": ["https://example.org/best"], "reason": "r"})
        with patch.object(draft_writer.outbound_http, "get", return_value=_page("<html><head><title>Best tools</title></head><body><p>A list.</p></body></html>")):
            self.run_ok()
        user = self.vertex_calls()[0]["json"]["contents"][0]["parts"][0]["text"]
        for text in ("Main buyer question: Which tool fits a bank?", "Buyer questions: Which tool fits a bank? | What is cheapest?", "URL: https://example.org/best"):
            self.assertIn(text, user)

    def test_a_task_type_without_a_skill_is_refused(self):
        other = tasks.create("list-inclusion", self.workspace, "Get into a list", {})
        with self.assertRaises(draft_writer.DraftNotSupported):
            draft_writer.write_draft(other.id)
        self.assertEqual(self.sent, [])

    def test_a_missing_writer_setting_stops_the_start(self):
        with patch.dict(os.environ, {"DRAFT_WRITER": "gpt"}), self.assertRaises(ValueError):
            config._load_draft_writer()
        with patch.dict(os.environ, {"DRAFT_WRITER": ""}):
            self.assertEqual(config._load_draft_writer(), "vertex_gemini")


class ComparisonTests(DraftCase):
    kind = "comparison-page"
    content = {"reason": "Cookiebot appears in the answers.", "evidence": {"competitor": "cookiebot.com", "uses": 2, "source": "cited"}}

    def test_the_brand_comes_from_the_competitor_page_and_only_this_skill_is_given(self):
        html = '<html><head><title>Cookiebot CMP | Cookie consent made easy for everyone</title></head><body><p>Consent tool for websites.</p></body></html>'
        with patch.object(draft_writer.outbound_http, "get", return_value=_page(html)) as get:
            draft = self.run_ok([_gemini(json.dumps({**DRAFT_DATA, "competitor_sources": ["https://cookiebot.com", "https://elsewhere.example/x"]})), _deepseek(CLAIMS), _deepseek(VERDICTS)])
        self.assertEqual(get.call_args.args[0], "https://cookiebot.com")
        self.assertEqual(draft["competitor_brand"], "Cookiebot CMP")
        sent = self.vertex_calls()[0]["json"]
        self.assertIn("Competitor brand name to use: Cookiebot CMP", sent["contents"][0]["parts"][0]["text"])
        self.assertIn("Consent tool for websites.", sent["contents"][0]["parts"][0]["text"])
        self.assertIn("customer vs one competitor", sent["systemInstruction"]["parts"][0]["text"])
        self.assertNotIn("Pages that AI can quote", sent["systemInstruction"]["parts"][0]["text"])
        self.assertEqual(draft["competitor_sources_not_given"], ["https://elsewhere.example/x"])

    def test_a_page_that_cannot_be_read_leaves_the_domain_as_the_brand(self):
        with patch.object(draft_writer.outbound_http, "get", side_effect=requests.ConnectionError("down")):
            draft = self.run_ok()
        self.assertEqual(draft["competitor_brand"], "cookiebot.com")
        self.assertEqual(draft["pages"], [])
        self.assertEqual(tasks.get(self.task.id).status, task_states.DRAFTED)


class KnownPagesTests(unittest.TestCase):
    SITEMAP = ('<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
               '<url><loc>https://www.example.com/pricing</loc></url><url><loc>https://blog.example.com/a</loc></url>'
               '<url><loc>https://other.org/x</loc></url><url><loc>ftp://example.com/y</loc></url></urlset>')

    def setUp(self):
        for patcher in (patch.object(draft_writer.cache_store, "get_cached", return_value=None), patch.object(draft_writer.cache_store, "save_cached")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_pages_of_the_site_only_are_listed(self):
        with patch.object(draft_writer.outbound_http, "get", return_value=_page(self.SITEMAP)):
            result = draft_writer.fetch_known_pages("https://www.Example.com/")
        self.assertEqual(result, {"domain": "example.com", "pages": ["https://www.example.com/pricing", "https://blog.example.com/a"]})

    def test_a_sitemap_index_is_followed_and_the_list_is_capped(self):
        index = '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap><loc>https://example.com/s1.xml</loc></sitemap></sitemapindex>'
        many = "<urlset>" + "".join(f"<url><loc>https://example.com/p{i}</loc></url>" for i in range(150)) + "</urlset>"
        with patch.object(draft_writer.outbound_http, "get", side_effect=[_page(index), _page(many)]) as get:
            result = draft_writer.fetch_known_pages("example.com")
        self.assertEqual(len(result["pages"]), draft_writer.MAX_KNOWN_PAGES)
        self.assertEqual([c.args[0] for c in get.call_args_list], ["https://example.com/sitemap.xml", "https://example.com/s1.xml"])

    def test_no_sitemap_a_broken_sitemap_or_no_domain_gives_an_empty_list(self):
        with patch.object(draft_writer.outbound_http, "get", side_effect=requests.ConnectionError("down")):
            self.assertEqual(draft_writer.fetch_known_pages("example.com")["pages"], [])
        with patch.object(draft_writer.outbound_http, "get", return_value=_page("<html>not a sitemap")):
            self.assertEqual(draft_writer.fetch_known_pages("example.com")["pages"], [])
        with patch.object(draft_writer.outbound_http, "get") as get:
            self.assertEqual(draft_writer.fetch_known_pages("")["pages"], [])
        get.assert_not_called()


class PageTests(DraftCase):
    def test_a_page_is_read_once_in_a_day_and_the_page_text_is_cut(self):
        long_text = "word " * 2000
        html = f'<html><head><title>A guide</title><meta property="og:site_name" content="Example"></head><body><p>{long_text}</p></body></html>'
        with patch.object(draft_writer.outbound_http, "get", return_value=_page(html)) as get:
            first = draft_writer.fetch_page_excerpt("https://example.com/guide")
            again = draft_writer.fetch_page_excerpt("https://example.com/guide")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(first, again)
        self.assertEqual((first["title"], first["site_name"]), ("A guide", "Example"))
        self.assertLessEqual(len(first["excerpt"]), draft_writer.EXCERPT_CHARS)

    def test_only_web_addresses_are_read(self):
        with patch.object(draft_writer.outbound_http, "get", side_effect=AssertionError("a call was made")):
            with self.assertRaises(ValueError):
                draft_writer.fetch_page_excerpt("file:///etc/passwd")


class BrandNameTests(unittest.TestCase):
    def test_the_rules(self):
        cases = [
            (("Cookiebot", "x", "cookiebot.com"), "Cookiebot"),                                  # og:site_name wins
            (("", "Cookiebot CMP | Cookie consent", "cookiebot.com"), "Cookiebot CMP"),
            (("", "Best cookie scanner - Script Monitoring", "www.scriptmonitoring.com"), "Script Monitoring"),
            (("", "Home", "captaincompliance.com"), "captaincompliance.com"),                    # nothing in the title
            (("", "The Cookiebot guide to privacy and consent for every team", "cookiebot.com"), "cookiebot.com"),  # too long
            (("", "", "https://www.example.co.uk/page"), "example.co.uk"),
            (("", "Acme Ltd: Tools", "acme.co.uk"), "Acme Ltd"),
        ]
        for (site, title, domain), expected in cases:
            with self.subTest(title=title, domain=domain):
                self.assertEqual(draft_writer.brand_name(site, title, domain), expected)


class ParseTests(unittest.TestCase):
    def test_the_fields_are_read_and_a_missing_one_is_empty(self):
        parsed = draft_writer.parse_draft(json.dumps({"body_markdown": "# H1\nText [FACT NEEDED: price]", "facts_used": ["a", "b"]}))
        self.assertEqual((parsed["title"], parsed["facts_used"], parsed["facts_needed"], parsed["schema"], parsed["faq"]), ("", ["a", "b"], ["price"], "", []))
        self.assertEqual(parsed["body"], "# H1\nText [FACT NEEDED: price]")

    def test_the_shape_of_a_real_draft(self):
        raw = json.dumps({
            "title": "T", "description": "D", "body_markdown": "# H1\nSetup: [FACT NEEDED: How long does setup take, in days?]",
            "faq": [{"question": "Q one?", "answer": "A one."}, {"question": "", "answer": "dropped"}, "junk"],
            "schema_jsonld": '{"a":1}', "internal_links": ["/pricing"], "facts_needed": ["FACT NEEDED: How long does setup take, in days?", "What standards apply?", "none"],
        })
        parsed = draft_writer.parse_draft("```json\n" + raw + "\n```")  # a fence around the JSON is tolerated
        self.assertEqual(parsed["facts_needed"], ["How long does setup take, in days?", "What standards apply?"])  # no prefix, no copy, commas kept
        self.assertEqual(parsed["schema"], '{\n  "a": 1\n}')
        self.assertEqual(parsed["faq"], [{"question": "Q one?", "answer": "A one."}])
        self.assertTrue(parsed["body"].endswith("## Frequently asked questions\n\n### Q one?\n\nA one."))

    def test_text_that_is_not_the_agreed_json_is_refused_with_a_plain_message(self):
        for bad in ("title: A\n# H1", "[1, 2]", '{"title": "x"}', '{"body_markdown": "  "}', ""):
            with self.assertRaises(ValueError):
                draft_writer.parse_draft(bad)

    def test_a_schema_that_is_not_json_is_kept_as_it_is(self):
        self.assertEqual(draft_writer.parse_draft(json.dumps({"body_markdown": "x", "schema_jsonld": " {oops "}))["schema"], "{oops")


class StructuredOutputTests(DraftCase):
    def test_the_writer_is_asked_for_json_in_the_agreed_shape(self):
        self.run_ok()
        config = self.vertex_calls()[0]["json"]["generationConfig"]
        self.assertEqual(config["responseMimeType"], "application/json")
        self.assertEqual(config["responseSchema"], draft_writer.RESPONSE_SCHEMA)
        fields = set(draft_writer.RESPONSE_SCHEMA["properties"])
        self.assertEqual(fields, {"title", "description", "body_markdown", "faq", "schema_jsonld", "internal_links", "facts_used", "facts_needed", "competitor_sources"})
        for kind in draft_writer.SUPPORTED_KINDS:
            skill = SkillLibrary().load(kind).body
            for name in fields:
                self.assertIn(f"`{name}`", skill, f"{kind}: {name}")

    def test_an_answer_that_is_not_json_is_a_failed_step_and_is_tried_again(self):
        self.replies = [_gemini("title: A\n# not json")]
        with self.assertRaises(StepFailed):
            draft_writer.write_draft(self.task.id)
        self.assertEqual(tasks.get(self.task.id).status, task_states.PROPOSED)
        self.assertEqual(self.run_ok()["title"], "How to check if AI recommends your SaaS")


class EnoughFactsTests(DraftCase):
    def test_fewer_than_five_facts_stop_the_writing_before_any_call(self):
        facts.delete_fact(self.workspace, "extra_0")
        with self.assertRaises(draft_writer.NotEnoughFacts) as stopped:
            draft_writer.write_draft(self.task.id)
        self.assertEqual(str(stopped.exception), "Add at least 5 facts about the product before writing a draft.")
        self.assertEqual(self.sent, [])
        self.assertEqual(tasks.get(self.task.id).status, task_states.PROPOSED)
        facts.put_fact(self.workspace, "extra_0", "Back again.", "site", "founder")
        self.assertEqual(self.run_ok()["claims_checked"], 2)


if __name__ == "__main__":
    unittest.main()


class SkillRuleTests(unittest.TestCase):
    NO_INVENTED_NUMBERS = (
        "Do not state setup time, number of steps, install method, pricing, plans, limits or any number "
        "unless it is in the fact library. Write [FACT NEEDED: ...] instead."
    )

    def test_both_writing_skills_forbid_numbers_that_are_not_in_the_fact_library(self):
        from pathlib import Path

        for name in ("pages-for-ai", "comparison-page"):
            text = (Path(draft_writer.__file__).parent / "skills" / name / "SKILL.md").read_text()
            do_not = text.split("## Do not", 1)[1]
            self.assertIn(self.NO_INVENTED_NUMBERS, do_not, name)


class PromiseTests(DraftCase):
    """The words we never use are shared with the page text tests (shared/promise_phrases.json) and block approval like a missing fact."""

    PROMISING = {**DRAFT_DATA, "body_markdown": "geora asks AI 15 realistic buyer questions.\n\nWe guarantee that AI will recommend you.\n\nYou will rank on Google."}

    def test_the_writer_is_told_not_to_promise(self):
        self.run_ok()
        system = self.vertex_calls()[0]["json"]["systemInstruction"]["parts"][0]["text"]
        self.assertIn(promise_phrases.PROMPT_TEXT, system)

    def test_a_promise_is_flagged_like_a_claim_without_a_fact(self):
        draft = self.run_ok([_gemini(json.dumps(self.PROMISING)), _deepseek({"claims": []}), _deepseek({"verdicts": []})])
        promises = [c for c in draft["unsupported_claims"] if c["verdict"] == "promise"]
        self.assertEqual([c["quote"] for c in promises], ["We guarantee that AI will recommend you.", "You will rank on Google."])
        self.assertTrue(all(c["reason"] == promise_phrases.REASON for c in promises))

    def test_a_draft_with_no_promise_gets_no_flag_from_this_check(self):
        draft = self.run_ok()
        self.assertEqual([c for c in draft["unsupported_claims"] if c["verdict"] == "promise"], [])

    def test_a_promise_typed_in_by_a_person_is_found_again_at_the_recheck(self):
        self.run_ok()
        version = tasks.edit_draft(self.task.id, "founder@example.com", {"body": "Our team is the top spot for sure.\n\nAcme will rank #1 on ChatGPT."}, tasks.current_version(self.task.id))
        self.replies = [_deepseek({"claims": []}), _deepseek({"verdicts": []})]
        checked = draft_writer.recheck_draft(self.task.id, tasks.current_version(self.task.id))
        self.assertEqual([c["quote"] for c in checked["unsupported"]], ["Acme will rank #1 on ChatGPT."])

    def test_ordinary_sentences_are_not_stopped(self):
        for line in ("We offer a 30-day money-back guarantee.", "You can rank tasks by size.", "Customer care is our number one priority.",
                     "Our frank talk and a grant.", "Ranking factors are many."):
            self.assertEqual(promise_phrases.find_in(line), [], line)

    def test_promises_about_ai_or_search_visibility_are_stopped(self):
        for line in ("We guarantee you will rank #1 on ChatGPT", "AI assistants will recommend Acme", "It is guaranteed ranking on Google.",
                     "We guarantee citations.", "Acme will be recommended by ChatGPT.", "ChatGPT will always mention you.", "Get #1 on Google."):
            self.assertEqual(len(promise_phrases.find_in(line)), 1, line)

    def test_the_ui_list_keeps_the_whole_table(self):
        self.assertIn("exactly what", promise_phrases.UI_PATTERNS)
        self.assertTrue(promise_phrases.UI_PATTERN.search("We guarantee it."))

    def test_a_promise_in_the_schema_is_found_too(self):
        draft = self.run_ok([_gemini(json.dumps({**DRAFT_DATA, "schema_jsonld": '{"description": "We guarantee citations."}'})), _deepseek(CLAIMS), _deepseek(VERDICTS)])
        self.assertTrue([c for c in draft["unsupported_claims"] if c["verdict"] == "promise"])
