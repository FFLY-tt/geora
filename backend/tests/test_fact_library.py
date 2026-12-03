"""
The fact library and the brand voice: storing, editing and reading back facts, loading them from a file, and the check that
flags claims of a draft that no fact supports. Every model call is a fake reply; nothing leaves the machine.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from agent import fact_check
from api import main as api_main
from shared import providers
from shared.config import Settings
from shared.db.repositories import facts
from shared.db.session import session_scope
from tests._asgi import call
from tests.test_providers import FakeProviders, _reply

EXAMPLE = Path(__file__).resolve().parents[1] / "scripts" / "examples" / "geora_facts.json"


def _deepseek(content: dict, status: int = 200):
    return _reply({"choices": [{"message": {"content": json.dumps(content)}}], "usage": {"prompt_tokens": 10, "completion_tokens": 10}}, status)


DRAFT = (
    "geora asks AI 15 realistic buyer questions. It costs 99 dollars a month for every team. "
    "It also connects to HubSpot. Everyone loves a clear page."
)


class FactCase(FakeProviders):
    def setUp(self):
        super().setUp()
        self.workspace = self.make_workspace(None)


class FactStorageTests(FactCase):
    def test_a_fact_can_be_added_read_back_edited_and_removed(self):
        fact, created = facts.put_fact(self.workspace, "Pricing", "Free diagnosis, paid plans later", "founder note", "founder")
        self.assertTrue(created)
        self.assertEqual((fact.field, fact.value, fact.source, fact.added_by), ("pricing", "Free diagnosis, paid plans later", "founder note", "founder"))
        self.assertEqual(facts.get_fact(self.workspace, "PRICING").value, "Free diagnosis, paid plans later")

        edited, created = facts.put_fact(self.workspace, "pricing", "Free diagnosis", "founder note 2", "other person")
        self.assertFalse(created)
        self.assertEqual((edited.value, edited.source, edited.added_by), ("Free diagnosis", "founder note 2", "other person"))
        self.assertGreaterEqual(edited.checked_at, fact.checked_at)
        self.assertEqual(len(facts.list_facts(self.workspace)), 1)  # replaced, not added

        self.assertTrue(facts.delete_fact(self.workspace, "pricing"))
        self.assertFalse(facts.delete_fact(self.workspace, "pricing"))
        self.assertIsNone(facts.get_fact(self.workspace, "pricing"))

    def test_the_same_write_twice_leaves_one_row_and_facts_are_listed_by_field(self):
        for _ in range(2):
            facts.put_fact(self.workspace, "b_field", "v", "s", "me")
        facts.put_fact(self.workspace, "a_field", "v", "s", "me")
        self.assertEqual([f.field for f in facts.list_facts(self.workspace)], ["a_field", "b_field"])

    def test_a_fact_needs_a_value_a_source_and_a_name_of_who_added_it(self):
        for args in (("", "v", "s", "me"), ("f", "  ", "s", "me"), ("f", "v", "", "me"), ("f", "v", "s", ""), ("f", None, "s", "me")):
            with self.subTest(args=args), self.assertRaises(facts.FactInvalid):
                facts.put_fact(self.workspace, *args)
        self.assertEqual(facts.list_facts(self.workspace), [])

    def test_the_database_itself_refuses_a_blank_source(self):
        with self.assertRaises(IntegrityError), session_scope() as session:
            session.execute(text("INSERT INTO workspace_facts (workspace_id, field, value, source, added_by) VALUES (:w, 'f', 'v', '  ', 'me')"), {"w": self.workspace})

    def test_facts_of_one_workspace_are_not_seen_by_another(self):
        other = self.make_workspace(None)
        facts.put_fact(self.workspace, "price", "10", "note", "me")
        self.assertEqual(facts.list_facts(other), [])
        self.assertIsNone(facts.get_fact(other, "price"))

    def test_the_brand_voice_is_one_per_workspace_and_is_replaced(self):
        self.assertIsNone(facts.get_voice(self.workspace))
        facts.put_voice(self.workspace, "Plain", ["source"], ["guaranteed"], "An example.")
        voice = facts.put_voice(self.workspace, "Warm", ["proof"], [], "")
        self.assertEqual((voice.tone, voice.use_words, voice.avoid_words), ("Warm", ["proof"], []))
        self.assertEqual(facts.get_voice(self.workspace).tone, "Warm")

    def test_a_voice_that_is_empty_or_uses_and_avoids_one_word_is_refused(self):
        with self.assertRaises(facts.FactInvalid):
            facts.put_voice(self.workspace, "", [], [], "")
        with self.assertRaises(facts.FactInvalid):
            facts.put_voice(self.workspace, "Plain", ["Proof"], ["proof"], "")
        with self.assertRaises(facts.FactInvalid):
            facts.put_voice(self.workspace, "Plain", "not a list", [], "")


class FactFileTests(FactCase):
    def setUp(self):
        super().setUp()
        from scripts import facts_file

        self.script = facts_file

    def test_the_example_file_holds_only_sourced_facts_with_no_guesses(self):
        data = json.loads(EXAMPLE.read_text())
        self.assertGreaterEqual(len(data["facts"]), 8)
        for entry in data["facts"]:
            self.assertTrue(entry["source"].strip(), entry["field"])
            self.assertNotIn("ASSUMPTION", entry["value"])
            self.assertNotRegex(entry["value"], r"\$\s?\d")  # the price direction is a guess, so no price is stored

    def test_import_creates_the_workspace_loads_the_facts_and_is_safe_to_repeat(self):
        first = self.script.import_file(EXAMPLE, "founder", create=True)
        again = self.script.import_file(EXAMPLE, "founder", create=True)
        self.assertEqual((first["facts_changed"], again["facts_added"]), (0, 0))
        self.assertEqual(first["facts_added"], again["facts_changed"])
        workspace_id = first["workspace_id"]
        self.assertEqual(again["workspace_id"], workspace_id)
        self.assertEqual(len(facts.list_facts(workspace_id)), first["facts_added"])
        self.assertIsNotNone(facts.get_voice(workspace_id))
        exported = self.script.export_workspace("geora")
        self.assertEqual(len(exported["facts"]), first["facts_added"])

    def test_a_missing_workspace_is_not_created_unless_asked(self):
        with self.assertRaises(self.script.FileError):
            self.script.import_file(EXAMPLE, "founder")

    def test_a_bad_file_changes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.json"
            path.write_text(json.dumps({"workspace": {"name": "geora"}, "facts": [{"field": "a", "value": "b", "source": "c"}, {"field": "x", "value": "y"}]}))
            with self.assertRaises(self.script.FileError):
                self.script.import_file(path, "founder", create=True)
            path.write_text("not json")
            with self.assertRaises(self.script.FileError):
                self.script.import_file(path, "founder", create=True)
        with session_scope() as session:
            self.assertEqual(session.execute(text("SELECT count(*) FROM workspace_facts")).scalar_one(), 0)
            self.assertEqual(session.execute(text("SELECT count(*) FROM workspaces WHERE name = 'geora'")).scalar_one(), 0)


class FactCheckTests(FactCase):
    def setUp(self):
        super().setUp()
        facts.put_fact(self.workspace, "buyer_questions", "The diagnosis asks AI 15 realistic buyer questions.", "docs", "me")
        facts.put_fact(self.workspace, "pricing", "The diagnosis is free. Paid plans are not priced yet.", "docs", "me")

    EXTRACTED = {"claims": [
        {"claim": "geora asks AI 15 buyer questions", "kind": "feature", "quote": "geora asks AI 15 realistic buyer questions"},
        {"claim": "It costs 99 dollars a month", "kind": "price", "quote": "It costs 99 dollars a month for every team"},
        {"claim": "It connects to HubSpot", "kind": "integration", "quote": "It also connects to HubSpot"},
        {"claim": "A made up claim", "kind": "feature", "quote": "words that are not in the draft"},
    ]}
    JUDGED = {"verdicts": [
        {"id": 0, "verdict": "supported", "fact_field": "buyer_questions", "reason": "The fact says 15 questions."},
        {"id": 1, "verdict": "conflicts", "fact_field": "pricing", "reason": "The fact says paid plans are not priced."},
        {"id": 2, "verdict": "supported", "fact_field": "integrations", "reason": "Trust me."},  # no such field in the library
    ]}

    def test_a_claim_without_a_fact_behind_it_is_flagged(self):
        self.replies = [_deepseek(self.EXTRACTED), _deepseek(self.JUDGED)]
        result = fact_check.check_claims(self.workspace, DRAFT)

        by_claim = {c["claim"]: c for c in result["claims"]}
        self.assertEqual(by_claim["geora asks AI 15 buyer questions"]["verdict"], "supported")
        self.assertEqual(by_claim["geora asks AI 15 buyer questions"]["fact_field"], "buyer_questions")
        self.assertEqual(by_claim["It costs 99 dollars a month"]["verdict"], "conflicts")
        # The model said "supported" with a field that is not in the library: that is not a pass.
        self.assertEqual(by_claim["It connects to HubSpot"]["verdict"], "not_found")
        self.assertEqual(sorted(c["claim"] for c in result["flagged"]), ["It connects to HubSpot", "It costs 99 dollars a month"])
        self.assertEqual((result["dropped_claims"], result["facts_used"], result["method_version"]), (1, 2, fact_check.METHOD_VERSION))
        # a claim whose quote is not in the text was dropped, not judged
        self.assertNotIn("A made up claim", by_claim)

    def test_the_calls_are_fixed_and_the_same_text_with_the_same_facts_is_answered_from_the_stored_judgment(self):
        self.replies = [_deepseek(self.EXTRACTED), _deepseek(self.JUDGED)]
        first = fact_check.check_claims(self.workspace, DRAFT)
        self.assertEqual(len(self.sent), 2)
        for sent in self.sent:
            self.assertEqual(sent["json"]["temperature"], 0)
            self.assertEqual(sent["json"]["thinking"], {"type": "disabled"})  # reading a draft needs no long reasoning
        self.assertEqual(self.sent[0]["json"]["messages"][0]["content"], fact_check._EXTRACT_PROMPT)
        self.assertEqual(self.sent[1]["json"]["messages"][0]["content"], fact_check._JUDGE_PROMPT)
        self.assertIn("buyer_questions: The diagnosis asks AI 15", self.sent[1]["json"]["messages"][1]["content"])

        self.assertEqual(fact_check.check_claims(self.workspace, DRAFT), first)
        self.assertEqual(len(self.sent), 2)  # no new call

        facts.put_fact(self.workspace, "pricing", "A new price text.", "docs", "me")  # the facts changed
        self.replies = [_deepseek(self.EXTRACTED), _deepseek(self.JUDGED)]
        fact_check.check_claims(self.workspace, DRAFT)
        self.assertEqual(len(self.sent), 4)

    def test_with_no_facts_every_claim_is_flagged_and_the_judge_is_not_asked(self):
        empty = self.make_workspace(None)
        self.replies = [_deepseek(self.EXTRACTED)]
        result = fact_check.check_claims(empty, DRAFT)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(result["flagged"]), len(result["claims"]))
        self.assertTrue(all(c["verdict"] == "not_found" for c in result["claims"]))

    def test_a_text_with_no_claim_has_nothing_flagged(self):
        self.replies = [_deepseek({"claims": []})]
        result = fact_check.check_claims(self.workspace, "Everyone loves a clear page.")
        self.assertEqual((result["claims"], result["flagged"]), ([], []))
        self.assertEqual(len(self.sent), 1)

    def test_a_failed_call_is_an_error_never_a_pass(self):
        self.replies = [_reply({}, 500), _reply({}, 500), _reply({}, 500)]
        with patch.object(providers.core.outbound_http, "post", side_effect=lambda *a, **k: self.replies[0]):
            with self.assertRaises(Exception):
                fact_check.check_claims(self.workspace, DRAFT)

    def test_a_reply_that_is_not_json_is_an_error(self):
        self.replies = [_reply({"choices": [{"message": {"content": "I think all is fine."}}]})]
        with self.assertRaises(ValueError):
            fact_check.check_claims(self.workspace, DRAFT)

    def test_a_workspace_over_its_cap_cannot_run_the_check(self):
        capped = self.make_workspace("0")
        with self.assertRaises(providers.WorkspaceCapExceeded):
            fact_check.check_claims(capped, DRAFT)
        self.assertEqual(self.sent, [])

    def test_bad_text_is_refused_before_any_call(self):
        for bad in ("", "   ", "x" * (fact_check.MAX_TEXT_CHARS + 1)):
            with self.assertRaises(ValueError):
                fact_check.check_claims(self.workspace, bad)
        self.assertEqual(self.sent, [])


class FactRoutesTests(FactCase):
    def _call(self, method, path, body=None, token="secret"):
        headers = {"X-Admin-Token": token} if token is not None else None
        return call(api_main.app, method, path, body, headers)

    def setUp(self):
        super().setUp()
        patcher = patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_routes_are_closed_without_a_token_and_with_a_wrong_one(self):
        base = f"/api/admin/workspaces/{self.workspace}/facts"
        self.assertEqual(self._call("GET", base, token=None)[0], 401)
        self.assertEqual(self._call("GET", base, token="wrong")[0], 401)
        with patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None)):
            self.assertEqual(self._call("GET", base)[0], 503)  # not turned on at all
        self.assertEqual(self._call("GET", base)[0], 200)

    def test_a_fact_is_added_read_edited_and_removed_through_the_api(self):
        base = f"/api/admin/workspaces/{self.workspace}"
        status, _, body = self._call("PUT", f"{base}/facts/pricing", {"value": "Free", "source": "founder", "added_by": "me"})
        self.assertEqual((status, body["field"], body["value"]), (200, "pricing", "Free"))
        self._call("PUT", f"{base}/facts/pricing", {"value": "Free for now", "source": "founder", "added_by": "me"})
        _, _, listed = self._call("GET", f"{base}/facts")
        self.assertEqual([f["value"] for f in listed["facts"]], ["Free for now"])
        self.assertEqual(self._call("DELETE", f"{base}/facts/pricing")[0], 200)
        self.assertEqual(self._call("DELETE", f"{base}/facts/pricing")[0], 404)

    def test_a_fact_without_a_source_and_an_unknown_workspace_are_refused_in_plain_words(self):
        base = f"/api/admin/workspaces/{self.workspace}"
        status, _, body = self._call("PUT", f"{base}/facts/pricing", {"value": "Free", "source": "  ", "added_by": "me"})
        self.assertEqual(status, 422)
        self.assertIn("source", str(body))
        status, _, body = self._call("GET", "/api/admin/workspaces/999999/facts")
        self.assertEqual((status, body["detail"]), (404, "We could not find this workspace."))

    def test_the_brand_voice_and_the_check_work_through_the_api(self):
        base = f"/api/admin/workspaces/{self.workspace}"
        self.assertEqual(self._call("GET", f"{base}/brand-voice")[0], 404)
        status, _, voice = self._call("PUT", f"{base}/brand-voice", {"tone": "Plain", "use_words": ["proof"], "avoid_words": ["guaranteed"]})
        self.assertEqual((status, voice["tone"]), (200, "Plain"))
        self.assertEqual(self._call("PUT", f"{base}/brand-voice", {"tone": "", "use_words": ["a"], "avoid_words": ["a"]})[0], 422)

        facts.put_fact(self.workspace, "pricing", "The diagnosis is free.", "docs", "me")
        self.replies = [_deepseek({"claims": [{"claim": "It costs 99 dollars", "kind": "price", "quote": "It costs 99 dollars a month"}]}), _deepseek({"verdicts": [{"id": 0, "verdict": "conflicts", "fact_field": "pricing", "reason": "Free."}]})]
        status, _, result = self._call("POST", f"{base}/fact-check", {"text": "It costs 99 dollars a month."})
        self.assertEqual(status, 200)
        self.assertEqual([c["claim"] for c in result["flagged"]], ["It costs 99 dollars"])
        self.assertEqual(self._call("POST", f"{base}/fact-check", {"text": "   "})[0], 422)


if __name__ == "__main__":
    unittest.main()
