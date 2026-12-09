"""
Fix tickets applied through the geora WordPress plugin, against a fake site that answers like the plugin routes (a small HTTP server
on this machine). Checked: the approval queues the apply, the plugin is checked for presence and version first, a missing plugin turns
the ticket into a manual one with a plain note, the same ticket sent twice sets the same value, robots.txt is never sent, the live
check follows, only an approved ticket is applied, and the zip download. The PHP side is tested in CI (wordpress-plugin/geora-connector/tests).
"""

import io
import json
import re
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlsplit

from agent import fix_tickets
from agent.connectors import wordpress
from agent.fix_tickets import FAQ, LLMS, META, ORGANIZATION, ROBOTS, make_tickets
from api import customer_routes
from shared import secret_box, task_states
from shared.config import Settings
from shared.db.models import AgentJob, Task
from shared.db.repositories import agent_jobs, tasks, wordpress as connections
from sqlalchemy import select
from shared.db.session import session_scope
from tests.test_fix_ticket_flow import FlowCase, count
from tests.test_fix_tickets import FakeSite, Reply
from tests.test_wordpress import KEY, PASSWORD, USER

PLUGIN = Path(__file__).resolve().parents[2] / "wordpress-plugin" / "geora-connector"


class FakePlugin:
    """A site with (or without) the plugin. `store` is what the plugin saved, by route."""

    def __init__(self, version="1.0.0", installed=True):
        self.version, self.installed = version, installed
        self.requests: list[dict] = []
        self.saved: list[tuple[str, dict]] = []
        self.fail_with: list[int] = []
        self.seo, self.refuse = "yoast", None
        self.permalinks: str | None = "/%postname%/"  # None: a plugin that does not report them
        import base64

        expected = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def handle_any(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                path = self.path.split("?")[0]
                site.requests.append({"method": method, "path": path, "body": body})
                if self.headers.get("Authorization") != expected:
                    return self.send(401, {"code": "rest_forbidden"})
                if site.fail_with:
                    return self.send(site.fail_with.pop(0), {"code": "oops"})
                if site.permalinks == "":  # a server with plain links has no /wp-json and answers only on ?rest_route=
                    path = unquote(parse_qs(urlsplit(self.path).query).get("rest_route", [""])[0])
                    path = f"/wp-json{path}" if path else ""
                if not site.installed or not path.startswith("/wp-json/geora/v1/"):
                    return self.send(404, {"code": "rest_no_route"})
                route = path.rsplit("/", 1)[1]
                if route == "status" and method == "GET":
                    extra = {} if site.permalinks is None else {"permalink_structure": site.permalinks}
                    return self.send(200, {"plugin": "geora-connector", "version": site.version, "seo_plugin": site.seo, "llms_file": False, **extra})
                if method == "POST" and site.refuse:
                    return self.send(site.refuse[0], {"code": site.refuse[1]})
                if method == "POST" and route in ("jsonld", "meta-description", "llms"):
                    site.saved.append((route, body))
                    return self.send(200, {"saved": True})
                return self.send(404, {"code": "rest_no_route"})

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class PluginCase(FlowCase):
    def setUp(self):
        super().setUp()
        self.plugin = FakePlugin()
        self.addCleanup(self.plugin.close)
        self.local = Settings(perplexity_api_key=None, deepseek_api_key=None, secrets_key=KEY, wordpress_allow_local=True)
        for target in (wordpress, secret_box):
            patcher = patch.object(target, "settings", self.local)
            patcher.start()
            self.addCleanup(patcher.stop)
        wordpress._client = None
        self.addCleanup(setattr, wordpress, "_client", None)

    def connect(self):
        connections.put(self.one, self.plugin.url, USER, PASSWORD, "draft")

    def item(self, kind):
        return next(t for t in self.made["tickets"] if t["type"] == kind)

    def approved(self, kind=ORGANIZATION) -> str:
        task_id = self.add(self.item(kind))
        self.assertEqual(self.approve(task_id)[0], 200)
        return task_id

    def drain(self):
        """Run every waiting job, as the worker does. The live check runs against a fake site that has nothing."""
        with FakeSite():
            while self.work() is not None:
                pass

    def jobs(self, kind):
        with session_scope() as session:
            return session.scalars(select(AgentJob).where(AgentJob.kind == kind)).all()


class ApprovalQueuesTheApplyTests(PluginCase):
    def test_with_a_connected_site_the_approval_queues_the_apply_and_the_customer_has_nothing_to_press(self):
        self.connect()
        task_id = self.approved()
        self.assertEqual(len(self.jobs("apply_ticket")), 1)
        _, _, detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")
        self.assertFalse(detail["ticket"]["can_mark_done"])
        self.assertEqual(detail["ticket"]["auto"], "queued")
        status, _, body = self.done(task_id)
        self.assertEqual(status, 409)
        self.assertIn("changing your WordPress page", body["detail"])

    def test_without_a_connection_the_ticket_waits_for_the_customer_as_before(self):
        task_id = self.approved()
        self.assertEqual(self.jobs("apply_ticket"), [])
        self.assertTrue(self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]["ticket"]["can_mark_done"])

    def test_robots_is_never_applied_by_the_plugin(self):
        self.connect()
        self.approved(ROBOTS)
        self.assertEqual(self.jobs("apply_ticket"), [])

    def test_approving_twice_queues_one_job(self):
        self.connect()
        task_id = self.approved()
        self.approve(task_id)
        self.assertEqual(len(self.jobs("apply_ticket")), 1)


class ApplyTests(PluginCase):
    def run_apply(self, kind=ORGANIZATION, site_pages=None):
        self.connect()
        task_id = self.approved(kind)
        self.assertEqual(self.work(), "done")
        return task_id

    def test_a_json_ld_ticket_is_sent_with_its_key_and_data_then_executed_and_checked(self):
        task_id = self.run_apply()
        route, body = self.plugin.saved[0]
        self.assertEqual((route, body["key"], body["url"]), ("jsonld", ORGANIZATION, "https://acme.example/"))
        self.assertEqual(body["data"]["@type"], "Organization")
        self.assertEqual(body["data"]["name"], "Acme Demo")
        task = tasks.get(task_id)
        self.assertEqual(task.status, task_states.EXECUTED)
        self.assertEqual((task.content["ticket"]["apply_method"], task.content["ticket"]["auto"]), ("wordpress_plugin", "done"))
        self.assertEqual(len(self.jobs("verify_ticket")), 1)
        with self.site_with_the_change():
            self.assertEqual(self.work(), "done")
        self.assertEqual(tasks.get(task_id).status, task_states.VERIFIED)
        self.assertEqual(self.home()["delivered"]["fixes"]["count"], 1)

    def test_the_other_kinds_go_to_their_own_routes(self):
        self.connect()
        for kind, route in ((META, "meta-description"), (LLMS, "llms"), (FAQ, "jsonld")):
            self.plugin.saved.clear()
            self.approve(self.add(self.item(kind)))  # a kind that is not made fails here, it is not skipped
            self.drain()
            self.assertEqual([r for r, _ in self.plugin.saved], [route], kind)

    def test_the_description_and_the_text_sent_are_the_ones_the_customer_saw(self):
        self.connect()
        meta = self.item(META)
        self.approve(self.add(meta))
        self.drain()
        self.assertEqual(self.plugin.saved[0][1], {"url": "https://acme.example/", "description": meta["content"]["ticket"]["expected"]["description"]})
        self.plugin.saved.clear()
        llms = self.item(LLMS)
        self.approve(self.add(llms))
        self.drain()
        self.assertEqual(self.plugin.saved[0][1], {"url": "https://acme.example/", "content": llms["content"]["ticket"]["expected"]["content"]})

    def test_a_missing_plugin_turns_the_ticket_into_a_manual_one_with_a_plain_note(self):
        self.plugin.installed = False
        task_id = self.run_apply()
        task = tasks.get(task_id)
        self.assertEqual(task.status, task_states.APPROVED)
        self.assertEqual(task.content["ticket"]["plugin_note"], wordpress.NOTE_NOT_INSTALLED)
        self.assertEqual(self.plugin.saved, [])
        detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]["ticket"]
        self.assertTrue(detail["can_mark_done"])
        self.assertEqual(detail["note"], wordpress.NOTE_NOT_INSTALLED)
        self.assertEqual(self.jobs("verify_ticket"), [])
        self.assertEqual(self.done(task_id)[0], 200, "the customer can still do it by hand")

    def test_an_old_plugin_is_refused_with_its_own_note(self):
        self.plugin.version = "0.9.0"
        task_id = self.run_apply()
        self.assertEqual(tasks.get(task_id).content["ticket"]["plugin_note"], wordpress.NOTE_OLD)
        self.assertEqual(self.plugin.saved, [])

    def test_a_refused_login_has_its_note_and_the_password_is_never_in_it(self):
        self.connect()
        connections.put(self.one, self.plugin.url, USER, "wrong password here", "draft")
        task_id = self.approved()
        self.work()
        note = tasks.get(task_id).content["ticket"]["plugin_note"]
        self.assertEqual(note, wordpress.NOTE_LOGIN)
        self.assertNotIn("wrong password", json.dumps(tasks.get(task_id).content))

    def test_a_site_error_is_tried_again_and_does_not_change_the_ticket_to_manual(self):
        self.connect()
        task_id = self.approved()
        self.plugin.fail_with = [503]
        self.assertEqual(self.work(), "retry")
        self.assertEqual(tasks.get(task_id).content["ticket"]["auto"], "queued")
        self.assertEqual(tasks.get(task_id).status, task_states.APPROVED)

    def test_when_the_tries_run_out_the_customer_gets_the_manual_steps_back(self):
        self.connect()
        task_id = self.approved()
        self.assertEqual([w["id"] for w in self.home()["with_us"]], [task_id], "nothing to do for the customer while we work")
        self.assertEqual(self.home()["waiting"], [])
        with session_scope() as session:
            session.query(AgentJob).filter(AgentJob.kind == "apply_ticket").update({"status": "failed"})
        detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]["ticket"]
        self.assertEqual((detail["auto"], detail["can_mark_done"], detail["note"]), ("failed", True, wordpress.NOTE_OTHER))
        self.assertEqual([w["id"] for w in self.home()["waiting"]], [task_id])
        self.assertEqual(self.done(task_id)[0], 200)

    def test_approving_again_after_a_failure_does_not_hide_the_manual_steps(self):
        self.plugin.installed = False
        task_id = self.run_apply()
        self.approve(task_id)
        self.assertEqual(tasks.get(task_id).content["ticket"]["auto"], "failed")
        self.assertEqual(len(self.jobs("apply_ticket")), 1)

    def test_a_worker_that_stopped_before_asking_for_the_check_asks_when_the_job_runs_again(self):
        task_id = self.run_apply()
        with session_scope() as session:
            session.query(AgentJob).delete()
        agent_jobs.enqueue("apply_ticket", self.one, f"apply_ticket:{task_id}", {"task_id": task_id})
        self.assertEqual(self.work(), "done")
        self.assertEqual(len(self.jobs("verify_ticket")), 1)

    def test_a_second_description_is_not_added_next_to_one_the_page_has(self):
        self.plugin.seo = ""
        item = json.loads(json.dumps(self.item(META)))
        item["content"]["ticket"]["expected"]["replaces"] = True
        self.connect()
        task_id = self.add(item)
        self.approve(task_id)
        self.assertEqual(self.work(), "done")
        self.assertEqual(self.plugin.saved, [])
        self.assertEqual(tasks.get(task_id).content["ticket"]["plugin_note"], wordpress.NOTE_HAS_DESCRIPTION)

    def test_the_reason_of_a_refusal_reaches_the_customer(self):
        self.connect()
        for status, code, note in ((409, "geora_llms_file", wordpress.PLUGIN_NOTES["geora_llms_file"]), (403, "rest_forbidden", wordpress.NOTE_PERMISSION)):
            self.plugin.refuse = (status, code)
            with session_scope() as session:
                session.query(Task).delete()
            task_id = self.add(self.item(LLMS))
            self.approve(task_id)
            self.drain()
            self.assertEqual(tasks.get(task_id).content["ticket"]["plugin_note"], note, code)

    def test_plain_links_make_the_llms_ticket_a_manual_one_with_the_reason_and_two_ways_out(self):
        self.plugin.permalinks = ""
        task_id = self.run_apply(LLMS)
        task = tasks.get(task_id)
        self.assertEqual((task.status, task.content["ticket"]["auto"]), (task_states.APPROVED, "failed"))
        note = task.content["ticket"]["plugin_note"]
        self.assertEqual(note, wordpress.NOTE_PLAIN_LINKS)
        for words in ("plain links", "two ways", "Post name", "top level of your website"):
            self.assertIn(words, note)
        self.assertEqual([route for route, _ in self.plugin.saved], ["llms"], "the text is there for when the setting is changed")
        self.assertEqual(self.jobs("verify_ticket"), [])
        detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]["ticket"]
        self.assertEqual((detail["can_mark_done"], detail["note"]), (True, note))

    def test_plain_links_do_not_stop_the_other_kinds_and_an_old_report_changes_nothing(self):
        self.plugin.permalinks = ""
        task_id = self.run_apply(ORGANIZATION)
        self.assertEqual(tasks.get(task_id).status, task_states.EXECUTED)
        self.plugin.permalinks = None
        self.approve(self.add(self.item(LLMS)))
        self.drain()
        self.assertEqual(self.plugin.saved[-1][0], "llms")
        self.assertNotIn(wordpress.NOTE_PLAIN_LINKS, json.dumps([t.content for t in tasks.list_for_workspace(self.one)]))

    def test_the_note_about_plain_links_follows_the_text_rules(self):
        for sentence in re.split(r"(?<=\.) ", wordpress.NOTE_PLAIN_LINKS):
            self.assertEqual(fix_tickets.plain_problems(sentence), [], sentence)

    def test_the_plugin_reports_how_the_site_writes_its_links(self):
        self.assertIn("'permalink_structure' => (string) get_option( 'permalink_structure' )", (PLUGIN / "geora-connector.php").read_text())

    def test_a_fix_ticket_cannot_be_published_as_a_post(self):
        self.connect()
        task_id = self.approved()
        status, _, _ = self.send(self.founder, "POST", f"/api/admin/tasks/{task_id}/publish")
        self.assertEqual(status, 409)
        self.assertEqual(self.jobs("publish_wordpress"), [])

    def test_the_same_ticket_applied_twice_sets_the_same_value_and_runs_one_check(self):
        task_id = self.run_apply()
        agent_jobs.enqueue("apply_ticket", self.one, f"apply_ticket:{task_id}:again", {"task_id": task_id})
        self.assertEqual(self.work(), "done")
        self.assertEqual(len(self.plugin.saved), 1, "an executed ticket is not sent again")
        self.assertEqual(len(self.jobs("verify_ticket")), 1)

    def test_a_ticket_that_is_not_approved_is_not_sent(self):
        self.connect()
        task_id = self.add()
        agent_jobs.enqueue("apply_ticket", self.one, f"apply_ticket:{task_id}", {"task_id": task_id})
        self.assertEqual(self.work(), "failed")
        self.assertEqual(self.plugin.saved, [])
        self.assertEqual(self.plugin.requests, [], "the site was not even asked")

    def test_a_ticket_of_another_workspace_is_not_applied(self):
        self.connect()
        task_id = self.approved()
        with session_scope() as session:
            session.query(AgentJob).delete()
        agent_jobs.enqueue("apply_ticket", self.two, f"apply_ticket:{task_id}:x", {"task_id": task_id})
        self.assertEqual(self.work(), "failed")
        self.assertEqual(self.plugin.saved, [])

    def test_only_a_public_https_site_is_used_in_production(self):
        self.connect()
        closed = Settings(perplexity_api_key=None, deepseek_api_key=None, secrets_key=KEY, wordpress_allow_local=False)
        task_id = self.approved()
        with patch.object(wordpress, "settings", closed):
            self.assertEqual(self.work(), "done")
        self.assertEqual(self.plugin.requests, [])
        self.assertIn("by hand", tasks.get(task_id).content["ticket"]["plugin_note"])


class PluginFilesTests(unittest.TestCase):
    def test_the_zip_holds_the_plugin_without_its_tests_and_is_the_same_every_time(self):
        first, second = customer_routes.plugin_zip(), customer_routes.plugin_zip()
        self.assertEqual(first, second)
        names = zipfile.ZipFile(io.BytesIO(first)).namelist()
        self.assertIn("geora-connector/geora-connector.php", names)
        self.assertIn("geora-connector/uninstall.php", names)
        self.assertIn("geora-connector/README.md", names)
        self.assertFalse([n for n in names if "/tests/" in n])
        self.assertTrue(all(n.startswith("geora-connector/") for n in names))

    def test_the_version_of_the_plugin_is_the_one_the_backend_asks_for_at_least(self):
        header = re.search(r"^\s*\*\s*Version:\s*([\d.]+)", (PLUGIN / "geora-connector.php").read_text(), re.M).group(1)
        constant = re.search(r"GEORA_CONNECTOR_VERSION',\s*'([\d.]+)'", (PLUGIN / "includes" / "functions.php").read_text()).group(1)
        self.assertEqual(header, constant)
        self.assertGreaterEqual(tuple(int(p) for p in header.split(".")), wordpress.MIN_PLUGIN_VERSION)

    def test_the_plugin_has_no_key_and_no_address_of_ours(self):
        text = "".join(p.read_text() for p in PLUGIN.rglob("*") if p.is_file())
        for forbidden in ("password", "secret", "api_key", "geora.ai", "http://", "https://"):
            self.assertNotIn(forbidden, text.replace("https://schema.org", "").replace("Application password", "").replace("application password", ""), forbidden)

    def test_the_routes_the_backend_calls_exist_in_the_plugin_and_robots_is_not_one_of_them(self):
        php = (PLUGIN / "geora-connector.php").read_text()
        for route in ("/status", "/jsonld", "/meta-description", "/llms"):
            self.assertIn(f"'{route}'", php)
        self.assertNotIn("robots", php.replace("robots.txt", "").replace("X-Robots-Tag", ""))
        self.assertIn("current_user_can( 'edit_post'", php)
        self.assertIn("manage_options", php)


class DownloadTests(PluginCase):
    def test_a_member_downloads_the_zip_and_a_stranger_does_not(self):
        import asyncio

        answer = asyncio.run(customer_routes.download_plugin(self.one))
        self.assertEqual((answer.media_type, answer.body[:2]), ("application/zip", b"PK"))
        self.assertIn("geora-connector.zip", answer.headers["content-disposition"])
        self.assertEqual(self.send(self.ben, "GET", f"/api/workspaces/{self.one}/wordpress-plugin.zip")[0], 404)
        self.assertEqual(self.send(None, "GET", f"/api/workspaces/{self.one}/wordpress-plugin.zip")[0], 401)

    def test_the_home_points_to_the_download(self):
        self.assertEqual(self.home()["plugin_url"], f"/api/workspaces/{self.one}/wordpress-plugin.zip")


if __name__ == "__main__":
    unittest.main()
