"""
The fix tickets of the technical line (agent/fix_tickets.py). The website is a fake: a table of address to page, served in place of
outbound_http.get, so no request leaves this machine. The model is replaced where it is used. What is checked:
every value in a ticket comes from the page or the fact library, nothing is made when the page is already right, a model text that
breaks the rules is replaced, the number of pages opened is limited, and the live check passes only when the change is really there.
"""

import contextlib
import json
import unittest
from unittest.mock import patch

import requests

from agent import fix_tickets
from agent.fix_tickets import (
    FAQ, LLMS, META, ORGANIZATION, PRODUCT, ROBOTS, TYPES, SiteUnreachable, extract_questions, json_ld_blocks, make_tickets, plain_problems,
    price_offer, verify,
)
from shared.db.repositories import facts as facts_repo
from tests._db import DatabaseTestCase

HOME_URL = "https://acme.example/"
LONG = "Acme Demo helps small teams plan their work, share it and finish it on time without long meetings. " * 3


class Reply:
    def __init__(self, text: str, status: int = 200, url: str = ""):
        self.text, self.status_code, self.url, self.headers = text, status, url, {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


def page(head: str = "", body: str = "") -> str:
    return f"<!doctype html><html><head><title>Acme Demo | Plan work</title>{head}</head><body>{body}</body></html>"


NAV = '<nav><a href="/pricing">Pricing</a> <a href="/faq">FAQ</a> <a href="https://x.com/acmedemo?ref=1">X</a> <a href="https://linkedin.com/company/acme">LinkedIn</a></nav>'
FAQ_BODY = (
    "<h2>How much does it cost?</h2><p>The first plan is free for small teams, and paid plans are listed on the pricing page.</p>"
    "<h2>Can I cancel at any time?</h2><p>Yes. You can cancel from the settings page and you keep your data for thirty days.</p>"
    "<h2>Our story</h2><p>This heading is not a question.</p>"
)


WRITTEN = "Acme Demo is a planning tool that helps small teams share their work and finish it on time."


@contextlib.contextmanager
def fake_model(description=WRITTEN, flagged=()):
    """A model that writes the same description and no reasons, and a fact check that finds what it is told to find."""
    check = {"claims": [], "flagged": list(flagged), "method_version": "v1", "facts_used": 0}
    with patch("agent.fix_tickets._ask", lambda system, user: {"reasons": {}, "description": description}), \
            patch("agent.fix_tickets.fact_check.check_claims", return_value=check):
        yield


class FakeSite:
    """The pages of a site. A page that is not in the table answers 404. A page set to an exception raises it."""

    def __init__(self, pages: dict | None = None):
        self.pages = {
            "https://acme.example/": Reply(page(NAV + "<h1>Acme Demo</h1><p>" + LONG + "</p>" + FAQ_BODY)),
            "https://acme.example/pricing": Reply(page('<meta name="description" content="Plans and prices of Acme Demo for small teams.">', "<h1>Pricing</h1><p>" + LONG + "</p>")),
            "https://acme.example/faq": Reply(page("", "<h1>Questions</h1>" + FAQ_BODY)),
            "https://acme.example/robots.txt": Reply("User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n", 200),
        }
        self.pages.update(pages or {})
        self.opened: list[str] = []

    def get(self, url, *, provider="web", headers=None):
        url = url + "/" if url.count("/") == 2 else url  # the address of a site with no path is its root, as requests writes it
        self.opened.append(url)
        found = self.pages.get(url)
        if isinstance(found, Exception):
            raise found
        if found is None:
            return Reply("Not found", 404, url)
        found.url = found.url or url
        return found

    def __enter__(self):
        self.patch = patch("shared.outbound_http.get", self.get)
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()


def by_type(made: dict) -> dict:
    found: dict[str, list] = {}
    for item in made["tickets"]:
        found.setdefault(item["type"], []).append(item)
    return found


class MakeTicketsTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.workspace_id = self.new_workspace()

    def new_workspace(self) -> int:
        from shared.db.models import Workspace
        from shared.db.session import session_scope

        with session_scope() as session:
            workspace = Workspace(name="Acme Demo", domain="acme.example")
            session.add(workspace)
            session.flush()
            return workspace.id

    def make(self, site: FakeSite | None = None, use_model: bool = False) -> dict:
        with (site or FakeSite()):
            return make_tickets("acme.example", "Acme Demo", self.workspace_id, use_model=use_model)

    def test_a_site_with_every_problem_gets_one_ticket_of_each_kind_without_a_model(self):
        made = self.make()
        found = by_type(made)
        self.assertEqual(set(found), {ORGANIZATION, PRODUCT, FAQ, LLMS, ROBOTS}, "no page description is written without a model")
        self.assertEqual(made["model"], "not used")
        self.assertEqual({(s["type"], s["why"]) for s in made["skipped"]}, {(META, "no_model")})
        self.assertEqual([s["page_url"] for s in made["skipped"]], ["https://acme.example/", "https://acme.example/pricing"])
        keys = [t["source_key"] for t in made["tickets"]]
        self.assertEqual(len(keys), len(set(keys)), "one ticket for one type and one page")
        for item in made["tickets"]:
            ticket = item["content"]["ticket"]
            self.assertEqual(ticket["apply_method"], "manual")
            self.assertTrue(ticket["code"] and ticket["why"] and ticket["what_changes"] and ticket["before"]["summary"] and ticket["before"]["checked_at"])
            self.assertEqual(ticket["why_by"], "rule")
            self.assertEqual(item["content"]["draft"]["body"], ticket["code"], "the approval pages read the code as the body of the draft")
            self.assertEqual(item["content"]["draft"]["unsupported_claims"], [])

    def test_the_organization_data_holds_only_what_the_page_has(self):
        ticket = by_type(self.make())[ORGANIZATION][0]["content"]["ticket"]
        data = json.loads(ticket["code"].split("\n", 1)[1].rsplit("\n", 1)[0].replace("<\\/", "</"))
        self.assertEqual(data["@type"], "Organization")
        self.assertEqual(data["name"], "Acme Demo")
        self.assertEqual(data["sameAs"], ["https://linkedin.com/company/acme", "https://x.com/acmedemo"], "only profile links found on the page, without their tracking")
        for invented in ("aggregateRating", "review", "telephone", "address", "foundingDate"):
            self.assertNotIn(invented, data)

    def test_no_price_without_a_fact_and_a_price_only_from_a_clear_fact(self):
        self.assertNotIn("offers", self.product_ticket()["expected"]["fields"])
        facts_repo.put_fact(self.workspace_id, "price", "$29 a month", "https://acme.example/pricing", "founder")
        ticket = self.product_ticket()
        self.assertNotIn("offers", ticket["expected"]["fields"], "a dollar sign alone does not say which dollar")
        self.assertTrue(any("currency" in line for line in ticket["left_out"]))
        facts_repo.put_fact(self.workspace_id, "price", "29 USD per month", "https://acme.example/pricing", "founder")
        ticket = self.product_ticket()
        self.assertEqual(ticket["expected"]["fields"]["offers"], {"price": "29", "priceCurrency": "USD"})
        self.assertIn('"price": "29"', ticket["code"])

    def product_ticket(self) -> dict:
        return by_type(self.make())[PRODUCT][0]["content"]["ticket"]

    def test_questions_are_copied_word_for_word_and_a_heading_that_is_no_question_is_left_out(self):
        tickets = by_type(self.make())[FAQ]
        self.assertEqual({t["content"]["ticket"]["page_url"] for t in tickets}, {"https://acme.example/", "https://acme.example/faq"})
        pairs = tickets[0]["content"]["ticket"]["expected"]["pairs"]
        self.assertEqual([p["question"] for p in pairs], ["How much does it cost?", "Can I cancel at any time?"])
        self.assertEqual(pairs[0]["answer"], "The first plan is free for small teams, and paid plans are listed on the pricing page.")

    def test_a_page_with_one_question_or_with_questions_marked_already_gets_no_faq_ticket(self):
        one = page("", "<h2>Is it free?</h2><p>The first plan is free for small teams of up to five people.</p>")
        marked = page('<script type="application/ld+json">{"@type": "FAQPage", "mainEntity": []}</script>' + "", FAQ_BODY)
        site = FakeSite({"https://acme.example/": Reply(one), "https://acme.example/faq": Reply(marked)})
        self.assertNotIn(FAQ, by_type(self.make(site)))

    def test_nothing_is_made_for_what_is_already_right(self):
        home = page(
            NAV + '<meta name="description" content="Acme Demo helps small teams plan, share and finish their work on time, without long meetings.">'
            '<script type="application/ld+json">{"@graph": [{"@type": "Organization", "name": "Acme Demo"}, {"@type": ["WebSite"]}]}</script>',
            "<h1>Acme</h1><p>" + LONG + "</p>",
        )
        pricing = page(
            '<meta name="description" content="Plans and prices of Acme Demo for small teams, from the free plan to the team plan.">'
            '<script type="application/ld+json">{"@type": "SoftwareApplication", "name": "Acme Demo"}</script>', "<p>" + LONG + "</p>")
        site = FakeSite({
            "https://acme.example/": Reply(home), "https://acme.example/pricing": Reply(pricing), "https://acme.example/faq": Reply(page("", "<p>Nothing.</p>")),
            "https://acme.example/llms.txt": Reply("# Acme Demo\n\n- a page", 200), "https://acme.example/robots.txt": Reply("User-agent: *\nAllow: /\n", 200),
        })
        self.assertEqual(self.make(site)["tickets"], [])

    def test_a_missing_robots_file_blocks_nothing_and_makes_no_ticket(self):
        site = FakeSite()
        del site.pages["https://acme.example/robots.txt"]
        self.assertNotIn(ROBOTS, by_type(self.make(site)))

    def test_the_robots_ticket_names_the_blocked_crawlers_and_leaves_the_decision_to_the_customer(self):
        ticket = by_type(self.make())[ROBOTS][0]["content"]["ticket"]
        self.assertEqual(ticket["expected"]["agents"], ["GPTBot"])
        self.assertIn("If you did this on purpose, please reject this ticket", ticket["what_changes"])
        self.assertEqual(ticket["code"], "User-agent: GPTBot\nAllow: /")

    def test_a_site_error_on_llms_makes_no_ticket_but_a_missing_file_does(self):
        broken = FakeSite({"https://acme.example/llms.txt": Reply("Bad gateway", 502)})
        self.assertNotIn(LLMS, by_type(self.make(broken)))
        soft = FakeSite({"https://acme.example/llms.txt": Reply(page("", "<p>Page not found</p>"), 200)})
        self.assertIn(LLMS, by_type(self.make(soft)))

    def test_the_home_page_must_open(self):
        for site in (FakeSite({"https://acme.example/": requests.ConnectionError("down")}), FakeSite({"https://acme.example/": Reply("Error", 503)}), FakeSite({"https://acme.example/": Reply("plain text", 200)})):
            with self.assertRaises(SiteUnreachable):
                self.make(site)

    def test_a_run_opens_a_limited_number_of_pages(self):
        site = FakeSite()
        self.make(site)
        pages = [u for u in site.opened if u != "https://acme.example/robots.txt"]
        self.assertLessEqual(len(pages), fix_tickets.MAX_FETCHES + 6 * 2, "the five pages of the run, and the pages the llms.txt builder reads")
        self.assertLessEqual(len([u for u in site.opened if u in ("https://acme.example/", "https://acme.example/pricing", "https://acme.example/faq")]), 3 + 6)

    def test_the_fetch_limit_stops_the_fifth_extra_page(self):
        fetcher = fix_tickets._Fetcher(2)
        with FakeSite():
            self.assertIsNotNone(fetcher.get(HOME_URL))
            self.assertIsNotNone(fetcher.get("https://acme.example/pricing"))
            self.assertIsNone(fetcher.get("https://acme.example/faq"))

    def test_every_fixed_sentence_follows_the_text_rules_of_the_customer_pages(self):
        sentences = list(fix_tickets.DEFAULT_WHY.values()) + list(fix_tickets.TITLES.values()) + [fix_tickets.HOW_TO_APPLY_HEAD, fix_tickets.HOW_TO_APPLY_ROBOTS, fix_tickets.HOW_TO_APPLY_LLMS]
        for item in self.make()["tickets"]:
            ticket = item["content"]["ticket"]
            sentences += [ticket["what_changes"], ticket["why"], ticket["before"]["summary"], *ticket["left_out"]]
        facts_repo.put_fact(self.workspace_id, "price", "$29 a month", "https://acme.example/pricing", "founder")
        sentences += [t for item in self.make()["tickets"] for t in item["content"]["ticket"]["left_out"]]
        for sentence in sentences:
            self.assertEqual(plain_problems(sentence), [], sentence)

    def test_the_rules_catch_what_the_customer_pages_do_not_allow(self):
        for bad in ("It helps (a lot).", "It helps - a lot.", "This will lift your rank.", "AI will recommend you.", "The cache is full.", "Fast / cheap."):
            self.assertNotEqual(plain_problems(bad), [], bad)


class ModelTests(MakeTicketsTests):
    REASONS = {t: f"AI tools can read the {t.replace('_', ' ')} on this page." for t in TYPES}

    def ask(self, reasons=None, description=""):
        def fake(system, user):
            if "Write the page description now" in user:
                if isinstance(description, Exception):
                    raise description
                return {"reasons": {}, "description": description}
            return {"reasons": reasons if reasons is not None else self.REASONS, "description": ""}
        return fake

    def make_with(self, ask, flagged=None):
        check = {"claims": [], "flagged": flagged or [], "method_version": "v1", "facts_used": 3}
        with patch("agent.fix_tickets._ask", ask), patch("agent.fix_tickets.fact_check.check_claims", return_value=check) as checked, FakeSite():
            made = make_tickets("acme.example", "Acme Demo", self.workspace_id, use_model=True)
        return made, checked

    def test_the_model_writes_the_reasons_and_the_description_and_the_description_is_fact_checked(self):
        written = "Acme Demo is a planning tool that helps small teams share their work and finish it on time."
        made, checked = self.make_with(self.ask(description=written))
        found = by_type(made)
        self.assertEqual(made["model"], "used")
        self.assertTrue(all(t["content"]["ticket"]["why_by"] == "model" for t in made["tickets"]))
        meta = found[META][0]["content"]["ticket"]
        self.assertEqual(meta["proposal"], written)
        self.assertIn(f'content="{written}"', meta["code"])
        self.assertEqual(found[META][0]["content"]["draft"]["claims_checked"], 0)
        checked.assert_called_with(self.workspace_id, written)

    def test_a_description_with_a_claim_that_has_no_fact_makes_no_ticket(self):
        written = "Acme Demo has forty thousand happy customers and plans for small teams of every size."
        made, _ = self.make_with(self.ask(description=written), flagged=[{"claim": "forty thousand customers", "quote": "forty thousand happy customers", "verdict": "not_found", "reason": "No fact."}])
        self.assertNotIn(META, by_type(made))
        self.assertEqual({s["why"] for s in made["skipped"]}, {"not_usable"})

    def test_a_model_that_fails_or_gives_nonsense_gives_every_other_ticket_and_no_description(self):
        for description, why in ((RuntimeError("down"), "no_model"), ("too short", "not_usable"), ("x" * 400, "not_usable"),
                                 ("AI tools will recommend this page to every small team that asks about planning work.", "not_usable")):
            made, _ = self.make_with(self.ask(description=description))
            self.assertEqual(set(by_type(made)), {ORGANIZATION, PRODUCT, FAQ, LLMS, ROBOTS})
            self.assertEqual({s["why"] for s in made["skipped"]}, {why}, str(description)[:30])

    def test_a_missing_key_counts_as_no_model(self):
        from shared import providers

        def no_key(system, user):
            raise providers.ProviderAuthError("no key")
        made, _ = self.make_with(no_key)
        self.assertNotIn(META, by_type(made))
        self.assertEqual({s["why"] for s in made["skipped"]}, {"no_model"})

    def test_a_page_with_almost_no_text_is_not_given_to_the_model(self):
        asked = []

        def keep(system, user):
            asked.append(user)
            return {"reasons": {}, "description": WRITTEN}
        empty = page("", NAV + '<div id="app"></div>')
        with patch("agent.fix_tickets._ask", keep), patch("agent.fix_tickets.fact_check.check_claims", return_value={"claims": [], "flagged": [], "method_version": "v1"}), \
                FakeSite({"https://acme.example/": Reply(empty)}):
            made = make_tickets("acme.example", "Acme Demo", self.workspace_id, use_model=True)
        self.assertIn(("https://acme.example/", "no_text"), {(s["page_url"], s["why"]) for s in made["skipped"]})
        self.assertFalse([u for u in asked if "Address: https://acme.example/\n" in u])

    def test_the_model_reads_the_page_without_its_menus_and_skip_link(self):
        asked = []

        def keep(system, user):
            asked.append(user)
            return {"reasons": {}, "description": WRITTEN}
        home = page("", '<a href="#main">Skip to content</a>' + NAV + '<main id="main"><h1>Acme Demo</h1><p>' + LONG + "</p></main><footer>All rights reserved</footer>")
        with patch("agent.fix_tickets._ask", keep), patch("agent.fix_tickets.fact_check.check_claims", return_value={"claims": [], "flagged": [], "method_version": "v1"}), \
                FakeSite({"https://acme.example/": Reply(home)}):
            make_tickets("acme.example", "Acme Demo", self.workspace_id, use_model=True)
        text = next(u for u in asked if "Address: https://acme.example/\n" in u)
        self.assertIn("helps small teams", text)
        for boilerplate in ("Skip to content", "LinkedIn", "All rights reserved"):
            self.assertNotIn(boilerplate, text)

    def test_a_reason_that_breaks_the_rules_is_replaced_by_the_fixed_sentence(self):
        reasons = {**self.REASONS, ORGANIZATION: "This (important) change will lift your rank.", PRODUCT: "AI tools can read your product - fast.", FAQ: ""}
        made, _ = self.make_with(self.ask(reasons=reasons))
        found = by_type(made)
        self.assertEqual(found[ORGANIZATION][0]["content"]["ticket"]["why"], fix_tickets.DEFAULT_WHY[ORGANIZATION])
        self.assertEqual(found[PRODUCT][0]["content"]["ticket"]["why"], fix_tickets.DEFAULT_WHY[PRODUCT])
        self.assertEqual(found[FAQ][0]["content"]["ticket"]["why_by"], "rule")
        self.assertEqual(found[LLMS][0]["content"]["ticket"]["why_by"], "model")

    def test_a_model_that_is_down_for_the_reasons_keeps_the_fixed_sentences(self):
        def down(system, user):
            raise RuntimeError("down")
        made, _ = self.make_with(down)
        self.assertEqual(made["model"], "not used")
        self.assertTrue(all(t["content"]["ticket"]["why_by"] == "rule" for t in made["tickets"]))

    def test_the_skill_that_was_read_is_recorded_with_its_hash(self):
        made, _ = self.make_with(self.ask())
        record = made["tickets"][0]["content"]["ticket"]["skill"]
        self.assertEqual(record["name"], "ai-readability-fix")
        self.assertEqual(len(record["hash"]), 64)


class LlmsQualityTests(MakeTicketsTests):
    def thin(self, **extra) -> FakeSite:
        empty = page("", "<p>Hi.</p>")
        return FakeSite({"https://acme.example/": Reply(page("", NAV + "<p>" + LONG + "</p>")), "https://acme.example/pricing": Reply(empty), **extra})

    def test_a_site_that_says_too_little_gets_no_llms_ticket_and_the_team_is_told(self):
        made = self.make(self.thin())
        self.assertNotIn(LLMS, by_type(made))
        self.assertIn((LLMS, "thin"), {(s["type"], s["why"]) for s in made["skipped"]})

    def test_the_same_words_on_every_page_count_once(self):
        same = Reply(page('<meta name="description" content="Acme Demo helps small teams plan and finish their work.">', "<p>x</p>"))
        site = FakeSite({"https://acme.example/": Reply(page('<meta name="description" content="Acme Demo helps small teams plan and finish their work.">' , NAV)), "https://acme.example/pricing": same})
        self.assertNotIn(LLMS, by_type(self.make(site)))

    def test_the_llms_text_has_no_menu_words_and_does_not_repeat_the_name_of_the_site(self):
        body = '<a href="#c">Aller au contenu</a><p class="site-title">Acme Demo</p>' + NAV + '<main id="c"><h1>Pricing</h1><p>The team plan of Acme Demo has shared lists and one owner for each job. ' + LONG + "</p></main>"
        pricing = Reply('<!doctype html><html><head><title>Pricing | Acme Demo</title></head><body>' + body + "</body></html>")
        content = by_type(self.make(FakeSite({"https://acme.example/pricing": pricing})))[LLMS][0]["content"]["ticket"]["code"]
        line = next(l for l in content.splitlines() if "/pricing)" in l)
        self.assertTrue(line.startswith("- [Pricing](https://acme.example/pricing): The team plan of Acme Demo has"), line)
        self.assertNotIn("Aller au contenu", content)


class PartsTests(unittest.TestCase):
    def test_json_ld_reads_graphs_and_skips_a_broken_block(self):
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(
            '<script type="application/ld+json">{"@graph": [{"@type": "Organization"}]}</script><script type="application/ld+json">{broken</script>', "html.parser")
        blocks = json_ld_blocks(soup)
        self.assertTrue(fix_tickets.has_type(blocks, {"Organization"}))
        self.assertFalse(fix_tickets.has_type(blocks, {"FAQPage"}))

    def test_questions_in_details_and_lists_are_found(self):
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(
            "<details><summary>Is there a free plan?</summary>Yes, the free plan is for teams of up to five people.</details>"
            "<dl><dt>Where is my data kept?</dt><dd>Your data is kept in data centres in Canada and the United States.</dd></dl>", "html.parser")
        self.assertEqual([p["question"] for p in extract_questions(soup)], ["Is there a free plan?", "Where is my data kept?"])
        self.assertEqual(extract_questions(soup)[0]["answer"], "Yes, the free plan is for teams of up to five people.")

    def test_a_very_long_or_very_short_answer_is_left_out(self):
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(f"<h2>Why?</h2><p>Because.</p><h2>Is it long?</h2><p>{'word ' * 400}</p>", "html.parser")
        self.assertEqual(extract_questions(soup), [])

    def test_the_price_needs_a_clear_currency(self):
        fact = lambda value, field="price": facts_repo.Fact(1, field, value, "src", None, "x")  # noqa: E731
        self.assertEqual(price_offer([fact("USD 49")])[0], {"price": "49", "priceCurrency": "USD"})
        self.assertEqual(price_offer([fact("£9.50 per user")])[0], {"price": "9.50", "priceCurrency": "GBP"})
        self.assertEqual(price_offer([fact("1,200 EUR")])[0], {"price": "1200", "priceCurrency": "EUR"})
        self.assertIsNone(price_offer([fact("$49")])[0])
        self.assertIsNone(price_offer([fact("contact us")])[0])
        self.assertEqual(price_offer([fact("USD 49", "founded")]), (None, None), "only a fact called price is read")

    def test_a_meta_description_is_wrong_when_missing_short_long_placeholder_or_the_title(self):
        from bs4 import BeautifulSoup

        def problem(head):
            return fix_tickets.meta_problem(BeautifulSoup(f"<html><head><title>Plan work</title>{head}</head></html>", "html.parser"))

        self.assertEqual(problem(""), "The page has no description.")
        self.assertIn("only 5 characters", problem('<meta name="description" content="Plans">'))
        self.assertIn("same as the title", problem('<meta name="description" content="Plan work">'))
        self.assertIn("placeholder", problem('<meta name="description" content="Just another WordPress site with a long enough line to pass the length check">'))
        self.assertIn("250 characters", problem(f'<meta name="description" content="{"a" * 250}">'))
        self.assertIsNone(problem('<meta name="description" content="Acme Demo helps small teams plan, share and finish their work on time, without meetings.">'))


class VerifyTests(unittest.TestCase):
    def ticket_of(self, kind: str, expected: dict, page_url="https://acme.example/") -> dict:
        return {"type": kind, "page_url": page_url, "expected": expected}

    def run_verify(self, ticket: dict, pages: dict):
        with FakeSite(pages):
            return verify(ticket)

    def test_organization_data_that_is_on_the_page_passes_and_missing_or_different_data_fails(self):
        expected = {"kind": "json_ld", "ld_types": ["Organization"], "fields": {"name": "Acme Demo", "url": "https://acme.example/", "sameAs": ["https://x.com/acmedemo"]}}
        ticket = self.ticket_of(ORGANIZATION, expected)
        good = page('<script type="application/ld+json">{"@type": "Organization", "name": "Acme Demo", "url": "https://acme.example/", "sameAs": ["https://x.com/acmedemo", "https://other.example"]}</script>')
        self.assertTrue(self.run_verify(ticket, {"https://acme.example/": Reply(good)}).passed)
        for bad in (page(""), page('<script type="application/ld+json">{"@type": "Organization", "name": "Acme Renamed", "url": "https://acme.example/"}</script>'),
                    page('<script type="application/ld+json">{"@type": "Organization", "name": "Acme Demo", "url": "https://acme.example/"}</script>')):
            verdict = self.run_verify(ticket, {"https://acme.example/": Reply(bad)})
            self.assertFalse(verdict.passed)
            self.assertTrue(verdict.reason)

    def test_a_price_must_match_in_value_and_currency(self):
        offer = {"price": "29", "priceCurrency": "USD"}
        ticket = self.ticket_of(PRODUCT, {"kind": "json_ld", "ld_types": ["SoftwareApplication"], "fields": {"name": "Acme Demo", "offers": offer}})
        make = lambda price, currency: Reply(page(f'<script type="application/ld+json">{{"@type": "SoftwareApplication", "name": "Acme Demo", "offers": {{"@type": "Offer", "price": {price}, "priceCurrency": "{currency}"}}}}</script>'))  # noqa: E731
        self.assertTrue(self.run_verify(ticket, {"https://acme.example/": make(29, "USD")}).passed)
        self.assertFalse(self.run_verify(ticket, {"https://acme.example/": make(39, "USD")}).passed)
        self.assertFalse(self.run_verify(ticket, {"https://acme.example/": make(29, "CAD")}).passed)

    def test_every_question_must_be_in_the_data(self):
        pairs = [{"question": "Is it free?", "answer": "The first plan is free for small teams."}, {"question": "Can I cancel?", "answer": "Yes, at any time from the settings page."}]
        ticket = self.ticket_of(FAQ, {"kind": "faq", "pairs": pairs})
        entity = lambda p: {"@type": "Question", "name": p["question"], "acceptedAnswer": {"@type": "Answer", "text": p["answer"]}}  # noqa: E731
        both = page(f'<script type="application/ld+json">{json.dumps({"@type": "FAQPage", "mainEntity": [entity(p) for p in pairs]})}</script>')
        one = page(f'<script type="application/ld+json">{json.dumps({"@type": "FAQPage", "mainEntity": [entity(pairs[0])]})}</script>')
        self.assertTrue(self.run_verify(ticket, {"https://acme.example/": Reply(both)}).passed)
        self.assertFalse(self.run_verify(ticket, {"https://acme.example/": Reply(one)}).passed)

    def test_the_description_must_be_the_new_one(self):
        ticket = self.ticket_of(META, {"kind": "meta", "description": "A clear new description of the page."})
        self.assertTrue(self.run_verify(ticket, {"https://acme.example/": Reply(page('<meta name="description" content="A clear  new description of the page.">'))}).passed)
        self.assertFalse(self.run_verify(ticket, {"https://acme.example/": Reply(page('<meta name="description" content="The old one.">'))}).passed)

    def test_the_llms_file_must_open_with_the_text_that_was_given(self):
        content = "# Acme Demo\n\n> A tool.\n\n## Pages\n\n- [Pricing](https://acme.example/pricing)"
        ticket = self.ticket_of(LLMS, {"kind": "llms", "address": "https://acme.example/llms.txt", "content": content})
        address = "https://acme.example/llms.txt"
        self.assertTrue(self.run_verify(ticket, {address: Reply(content + "\n", 200)}).passed)
        self.assertFalse(self.run_verify(ticket, {address: Reply("# Other\n", 200)}).passed)
        self.assertFalse(self.run_verify(ticket, {}).passed, "a 404 is not a pass")
        self.assertFalse(self.run_verify(ticket, {address: Reply(page("", "<p>Page not found</p>"), 200)}).passed, "an html page that answers 200 is not the file")

    def test_the_robots_file_must_let_the_crawlers_in(self):
        ticket = self.ticket_of(ROBOTS, {"kind": "robots", "agents": ["GPTBot"], "address": "https://acme.example/robots.txt"})
        self.assertTrue(self.run_verify(ticket, {"https://acme.example/robots.txt": Reply("User-agent: GPTBot\nAllow: /\n")}).passed)
        verdict = self.run_verify(ticket, {"https://acme.example/robots.txt": Reply("Not found", 404)})
        self.assertTrue(verdict.passed, "no robots file means nothing is blocked")
        verdict = self.run_verify(ticket, {"https://acme.example/robots.txt": Reply("User-agent: GPTBot\nDisallow: /\n")})
        self.assertFalse(verdict.passed)
        self.assertIn("GPTBot", verdict.reason)

    def test_a_page_that_cannot_be_opened_is_a_failed_check_with_a_plain_reason(self):
        ticket = self.ticket_of(META, {"kind": "meta", "description": "x"})
        for pages in ({"https://acme.example/": requests.ConnectionError("down")}, {"https://acme.example/": Reply("Error", 503)}):
            verdict = self.run_verify(ticket, pages)
            self.assertFalse(verdict.passed)
            self.assertIn("could not open the page", verdict.reason)

    def test_a_check_opens_at_most_two_pages(self):
        site = FakeSite()
        with site:
            verify(self.ticket_of(META, {"kind": "meta", "description": "x"}))
        self.assertLessEqual(len(site.opened), fix_tickets.VERIFY_MAX_FETCHES)

    def test_every_reason_of_a_failed_check_follows_the_text_rules(self):
        for reason in ("We could not open the page. Please check that it is online, then check again.", "We could not find the data on the page yet, or it does not match what we gave you.",
                       "We could not find all the questions and answers in the data of the page yet.", "The description of the page is not the one we gave you yet.",
                       "We could not find the llms.txt file at its address yet.", "The llms.txt file is there, but its text is not the text we gave you.", "We could not check this change."):
            self.assertEqual(plain_problems(reason), [], reason)


class EvidenceTests(DatabaseTestCase):
    """The fingerprint changes when the problem changes, and not when other things on the site change."""

    def evidence(self, kind: str, pages: dict | None = None) -> str:
        with FakeSite(pages):
            made = make_tickets("acme.example", "Acme Demo", 1, use_model=False)
        return next(t for t in made["tickets"] if t["type"] == kind)["content"]["ticket"]["before"]["evidence"]

    def test_robots_follows_the_blocked_crawlers_only(self):
        def robots(text):
            return {"https://acme.example/robots.txt": Reply(text)}

        first = self.evidence(ROBOTS)
        self.assertEqual(self.evidence(ROBOTS, robots("User-agent: GPTBot\nDisallow: /\n\nSitemap: https://acme.example/sitemap.xml\n")), first)
        self.assertNotEqual(self.evidence(ROBOTS, robots("User-agent: GPTBot\nDisallow: /\n\nUser-agent: ClaudeBot\nDisallow: /\n")), first)

    def test_other_data_and_another_description_leave_a_ticket_as_it_was(self):
        def pricing(head):
            return {"https://acme.example/pricing": Reply(page(head, "<h1>Pricing</h1><p>" + LONG + "</p>"))}

        old = '<meta name="description" content="Plans and prices of Acme Demo for small teams.">'
        new = '<meta name="description" content="A new text about the plans of Acme Demo."><script type="application/ld+json">{"@type": "FAQPage"}</script>'
        self.assertEqual(self.evidence(PRODUCT, pricing(old)), self.evidence(PRODUCT, pricing(new)))

    def test_a_date_inside_the_data_of_a_page_changes_nothing(self):
        def home(date):
            block = f'<script type="application/ld+json">{{"@type": "WebPage", "dateModified": "{date}"}}</script>'
            return {"https://acme.example/": Reply(page(block + NAV + "<h1>Acme Demo</h1><p>" + LONG + "</p>"))}

        self.assertEqual(self.evidence(ORGANIZATION, home("2026-12-01")), self.evidence(ORGANIZATION, home("2026-12-09")))


if __name__ == "__main__":
    unittest.main()
