"""
The WordPress connector against a fake WordPress server on this machine (a small HTTP server that behaves like the REST api).
It checks: nothing goes out unless the task is approved, one task makes one post even when a request is repeated or the answer
is lost, the password is stored encrypted and never shown, and the draft and publish settings. No real site is called.
"""

import base64
import json
import logging
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import Fernet
from sqlalchemy import select

from agent.connectors import markdown_html, wordpress
from agent.runtime import ToolRefused, ToolRegistry
from api import main as api_main
from shared import secret_box, task_states
from shared.config import Settings
from shared.db import session as db_session
from shared.db.models import WordpressConnection
from shared.db.repositories import agent_jobs, tasks, wordpress as connections
from tests._asgi import call
from tests._db import DatabaseTestCase
from worker import agent_runner

KEY = Fernet.generate_key().decode()
PASSWORD = "abcd EFGH 1234 ijkl MNOP 5678"
USER = "editor"
DRAFT = {
    "title": "How to check if AI recommends you", "description": "A plain way to see it.",
    "body": "# Heading\n\nA **bold** claim and a [link](https://example.com/x).\n\n* one\n* two\n\n<script>alert(1)</script>",
    "schema": '{"@type": "FAQPage"}',
}


class FakeWordPress:
    """A site that answers like the WordPress REST api. `posts` is what the site holds. `requests` is every call it got."""

    def __init__(self):
        self.posts: dict[int, dict] = {}
        self.requests: list[dict] = []
        self.register_meta = False
        self.fail_with: list[int] = []
        self.lose_answer_after_create = False
        self.expected = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method):
                parts = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                site.requests.append({"method": method, "path": parts.path, "query": parse_qs(parts.query), "body": body, "auth": self.headers.get("Authorization")})
                if self.headers.get("Authorization") != site.expected:
                    return self._send(401, {"code": "rest_forbidden"})
                if site.fail_with:
                    return self._send(site.fail_with.pop(0), {"code": "oops"})
                if parts.path == "/wp-json/wp/v2/posts" and method == "GET":
                    slug = parse_qs(parts.query).get("slug", [""])[0]
                    return self._send(200, [p for p in site.posts.values() if p["slug"] == slug])
                if parts.path == "/wp-json/wp/v2/posts" and method == "POST":
                    post_id = 100 + len(site.posts) + 1
                    site.posts[post_id] = site._make(post_id, body, body.get("status", "draft"))
                    if site.lose_answer_after_create:
                        site.lose_answer_after_create = False
                        return self._send(502, {"code": "gateway"})
                    return self._send(201, site.posts[post_id])
                if parts.path.startswith("/wp-json/wp/v2/posts/") and method == "POST":
                    post_id = int(parts.path.rsplit("/", 1)[1])
                    if post_id not in site.posts:
                        return self._send(404, {"code": "rest_post_invalid_id"})
                    site.posts[post_id] = site._make(post_id, body, site.posts[post_id]["status"])
                    return self._send(200, site.posts[post_id])
                return self._send(404, {"code": "rest_no_route"})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def _make(self, post_id, body, status):
        meta = {k: v for k, v in (body.get("meta") or {}).items() if self.register_meta and k.startswith("geora_")}
        return {"id": post_id, "link": f"{self.url}/?p={post_id}", "status": status, "slug": body["slug"], "title": {"raw": body["title"]},
                "content": {"raw": body["content"]}, "excerpt": {"raw": body["excerpt"]}, "meta": meta}

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def writes(self):
        return [r for r in self.requests if r["method"] == "POST"]


class WordPressCase(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.site = FakeWordPress()
        self.addCleanup(self.site.close)
        self.settings = Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret", secrets_key=KEY, wordpress_allow_local=True)
        for target in (wordpress, secret_box):
            patcher = patch.object(target, "settings", self.settings)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("api.fact_routes.settings", self.settings)
        patcher.start()
        self.addCleanup(patcher.stop)
        wordpress._client = None
        self.addCleanup(setattr, wordpress, "_client", None)
        with db_session.session_scope() as session:
            from shared.db.models import Workspace

            workspace = Workspace(name="Acme", domain="acme.example")
            session.add(workspace)
            session.flush()
            self.workspace = workspace.id

    def connect(self, status="draft", password=PASSWORD):
        return connections.put(self.workspace, self.site.url, USER, password, status)

    def approved_task(self, draft=None):
        task = tasks.create("pages-for-ai", self.workspace, "Write a page", {"draft": draft or dict(DRAFT)})
        tasks.move(task.id, task_states.DRAFTED)
        tasks.move(task.id, task_states.AWAITING_APPROVAL)
        tasks.decide(task.id, "founder", "approved")
        return task

    def api(self, method, path, body=None, token="secret"):
        return call(api_main.app, method, f"/api/admin{path}", body, {"X-Admin-Token": token} if token is not None else None)

    def work(self):
        return agent_runner.run_once("worker-test", heartbeat_seconds=60)

    def publish(self, task):
        status, _, body = self.api("POST", f"/tasks/{task.id}/publish")
        return status, body



class ApprovalGuardTests(WordPressCase):
    def test_a_task_that_is_not_approved_is_refused_by_the_tool_and_nothing_is_sent(self):
        self.connect()
        task = tasks.create("pages-for-ai", self.workspace, "Write a page", {"draft": dict(DRAFT)})
        registry = ToolRegistry()
        wordpress.register(registry)
        for status in (task_states.PROPOSED, task_states.DRAFTED, task_states.AWAITING_APPROVAL):
            if tasks.get(task.id).status != status:
                tasks.move(task.id, status)
            with self.assertRaises(ToolRefused):
                registry.call(wordpress.TOOL_NAME, task.id, "key")
        tasks.decide(task.id, "founder", "rejected", "No.")
        with self.assertRaises(ToolRefused):
            registry.call(wordpress.TOOL_NAME, task.id, "key")
        self.assertEqual(self.site.requests, [])

    def test_the_route_and_the_worker_refuse_a_task_that_is_not_approved(self):
        self.connect()
        task = tasks.create("pages-for-ai", self.workspace, "Write a page", {"draft": dict(DRAFT)})
        self.assertEqual(self.publish(task)[0], 409)
        agent_jobs.enqueue("publish_wordpress", self.workspace, f"publish_wordpress:{task.id}", {"task_id": task.id})  # a job made by another way
        self.assertEqual(self.work(), "failed")
        self.assertEqual(agent_jobs.latest_for_key(f"publish_wordpress:{task.id}").error_reason, "This task is not approved, so nothing was published.")
        self.assertEqual(self.site.requests, [])

    def test_the_new_routes_need_the_admin_token(self):
        for method, path in (("GET", "/workspaces/1/wordpress"), ("PUT", "/workspaces/1/wordpress"), ("DELETE", "/workspaces/1/wordpress"), ("POST", "/tasks/x/publish")):
            self.assertEqual(self.api(method, path, {}, token=None)[0], 401, path)
            self.assertEqual(self.api(method, path, {}, token="wrong")[0], 401, path)


class PublishTests(WordPressCase):
    def test_an_approved_task_is_published_once_and_the_task_is_executed(self):
        self.connect()
        task = self.approved_task()
        status, body = self.publish(task)
        self.assertEqual((status, body["publish_job"]["status"]), (202, "queued"))
        self.assertEqual(self.publish(task)[1]["publish_job"]["id"], body["publish_job"]["id"])  # a double click shares the job
        self.assertEqual(self.work(), "done")
        self.assertEqual(len(self.site.posts), 1)
        post = next(iter(self.site.posts.values()))
        self.assertEqual((post["status"], post["title"]["raw"], post["excerpt"]["raw"]), ("draft", DRAFT["title"], DRAFT["description"]))
        self.assertIn("<h1>Heading</h1>", post["content"]["raw"])
        self.assertIn("<strong>bold</strong>", post["content"]["raw"])
        self.assertNotIn("<script>", post["content"]["raw"])
        self.assertNotIn("FAQPage", post["content"]["raw"])  # the schema is not put in the page
        detail = self.api("GET", f"/tasks/{task.id}")[2]
        self.assertEqual(detail["task"]["status"], task_states.EXECUTED)
        self.assertEqual((detail["published"]["post_id"], detail["published"]["link"]), (post["id"], post["link"]))
        self.assertEqual([line["event"] for line in detail["log"]].count("published"), 1)

    def test_publishing_again_makes_no_second_post(self):
        self.connect()
        task = self.approved_task()
        self.publish(task)
        self.work()
        writes = len(self.site.writes())
        status, body = self.publish(task)  # the task is executed: the stored answer comes back
        self.assertEqual((status, body["task"]["status"]), (202, task_states.EXECUTED))
        agent_jobs.enqueue("publish_wordpress", self.workspace, f"publish_wordpress:{task.id}:again", {"task_id": task.id})
        self.assertEqual(self.work(), "done")
        self.assertEqual((len(self.site.posts), len(self.site.writes())), (1, writes))

    def test_a_lost_answer_after_the_post_was_made_is_found_again_and_updated_not_duplicated(self):
        self.connect()
        task = self.approved_task()
        self.site.lose_answer_after_create = True
        self.publish(task)
        self.assertEqual(self.work(), "retry")  # the site made the post, the answer never came
        self.assertEqual(len(self.site.posts), 1)
        self.assertEqual(tasks.get(task.id).status, task_states.APPROVED)
        job = agent_jobs.latest_for_key(f"publish_wordpress:{task.id}")
        from tests.test_approval_routes import WritingTests

        WritingTests.make_due(self, job.id)
        self.assertEqual(self.work(), "done")
        self.assertEqual(len(self.site.posts), 1)
        self.assertEqual(tasks.get(task.id).status, task_states.EXECUTED)
        self.assertEqual([r["method"] for r in self.site.requests if r["path"].endswith("/posts") and r["method"] == "GET"], ["GET", "GET"])

    def test_a_stored_post_id_is_updated_and_not_searched_for(self):
        self.connect()
        task = self.approved_task()
        first = wordpress.publish("k", task.id)
        current = tasks.get(task.id)
        tasks.update_content(task.id, {**current.content, "published": first})
        before = len(self.site.requests)
        wordpress.publish("k", task.id)
        later = self.site.requests[before:]
        self.assertEqual([(r["method"], r["path"]) for r in later], [("POST", f"/wp-json/wp/v2/posts/{first['post_id']}")])
        self.assertEqual(len(self.site.posts), 1)

    def test_a_post_that_is_live_stays_live_when_it_is_updated(self):
        self.connect("draft")
        task = self.approved_task()
        first = wordpress.publish("k", task.id)
        self.site.posts[first["post_id"]]["status"] = "publish"  # the customer published it in WordPress
        again = wordpress.publish("k", task.id)
        self.assertEqual((again["status"], len(self.site.posts)), ("publish", 1))

    def test_the_setting_decides_between_a_draft_and_a_post_that_is_live(self):
        for mode in ("draft", "publish"):
            self.site.posts.clear()
            self.connect(mode)
            self.assertEqual(wordpress.publish("k", self.approved_task().id)["status"], mode)

    def test_the_schema_goes_in_a_custom_field_and_the_result_says_whether_the_site_kept_it(self):
        self.connect()
        task = self.approved_task()
        result = wordpress.publish("k", task.id)
        sent = next(r for r in self.site.writes())["body"]
        self.assertEqual(sent["meta"]["geora_schema_jsonld"], DRAFT["schema"])
        self.assertEqual(sent["meta"]["geora_idempotency_key"], "k")
        self.assertFalse(result["schema_saved"])
        self.assertIn("SEO plugin", result["schema_note"])
        self.site.posts.clear()
        self.site.register_meta = True
        result = wordpress.publish("k", self.approved_task().id)
        self.assertEqual((result["schema_saved"], result["schema_note"]), (True, None))

    def test_the_approved_copy_is_published_and_not_a_later_change(self):
        self.connect()
        task = self.approved_task()
        current = tasks.get(task.id)
        tasks.update_content(task.id, {**current.content, "draft": {**DRAFT, "title": "Changed after approval"}})
        wordpress.publish("k", task.id)
        self.assertEqual(next(iter(self.site.posts.values()))["title"]["raw"], DRAFT["title"])

    def test_a_failing_site_is_tried_again_and_then_works(self):
        self.connect()
        task = self.approved_task()
        self.site.fail_with = [503]
        self.publish(task)
        self.assertEqual(self.work(), "retry")
        self.assertEqual(tasks.get(task.id).status, task_states.APPROVED)
        from tests.test_approval_routes import WritingTests

        WritingTests.make_due(self, agent_jobs.latest_for_key(f"publish_wordpress:{task.id}").id)
        self.assertEqual(self.work(), "done")
        self.assertEqual(len(self.site.posts), 1)

    def test_a_site_that_keeps_failing_ends_the_job_after_three_tries_and_the_task_stays_approved(self):
        self.connect()
        task = self.approved_task()
        self.site.fail_with = [500] * 9
        self.publish(task)
        from tests.test_approval_routes import WritingTests

        outcomes = []
        for _ in range(agent_runner.MAX_ATTEMPTS):
            WritingTests.make_due(self, agent_jobs.latest_for_key(f"publish_wordpress:{task.id}").id)
            outcomes.append(self.work())
        self.assertEqual(outcomes, ["retry", "retry", "failed"])
        self.assertEqual(tasks.get(task.id).status, task_states.APPROVED)
        self.site.fail_with = []
        self.publish(task)  # the person presses the button again
        self.assertEqual(self.work(), "done")
        self.assertEqual(tasks.get(task.id).status, task_states.EXECUTED)

    def test_a_wrong_password_ends_at_once_with_a_plain_sentence(self):
        self.connect(password="wrong password here")
        task = self.approved_task()
        self.publish(task)
        self.assertEqual(self.work(), "failed")
        job = agent_jobs.latest_for_key(f"publish_wordpress:{task.id}")
        self.assertEqual(job.error_reason, "The site did not accept the user name or the application password.")
        self.assertEqual(len(self.site.writes()), 0)
        self.assertEqual(tasks.get(task.id).status, task_states.APPROVED)


class SecretTests(WordPressCase):
    def test_the_password_is_stored_encrypted_and_never_shown_or_logged(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger().info("start")
            status, _, shown = self.api("PUT", f"/workspaces/{self.workspace}/wordpress", {"site_url": self.site.url, "username": USER, "app_password": PASSWORD})
            self.assertEqual(status, 200)
            task = self.approved_task()
            self.publish(task)
            self.work()
            read = self.api("GET", f"/workspaces/{self.workspace}/wordpress")[2]
            detail = self.api("GET", f"/tasks/{task.id}")[2]
        self.assertEqual(shown["wordpress"], {"site_url": self.site.url, "username": USER, "publish_status": "draft", "has_password": True})
        for text in (json.dumps(shown), json.dumps(read), json.dumps(detail), "\n".join(logs.output), json.dumps(tasks.log_lines(task.id))):
            self.assertNotIn(PASSWORD, text)
            self.assertNotIn("abcd", text)
            self.assertNotIn(base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode(), text)
        with db_session.session_scope() as session:
            stored = session.scalars(select(WordpressConnection.password_encrypted)).one()
        self.assertNotIn("abcd", stored)
        self.assertEqual(secret_box.decrypt(stored), " ".join(PASSWORD.split()))

    def test_without_a_secrets_key_nothing_is_stored_and_publishing_says_why(self):
        self.connect()
        task = self.approved_task()
        no_key = Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret", wordpress_allow_local=True)
        with patch.object(secret_box, "settings", no_key):
            status, _, body = self.api("PUT", f"/workspaces/{self.workspace}/wordpress", {"site_url": self.site.url, "username": USER, "app_password": "x y"})
            self.assertEqual((status, body["detail"]), (503, "SECRETS_KEY is not set, so no secret can be stored or used."))
            self.publish(task)
            self.assertEqual(self.work(), "failed")
            self.assertEqual(agent_jobs.latest_for_key(f"publish_wordpress:{task.id}").error_reason, "SECRETS_KEY is not set, so no secret can be stored or used.")
        self.assertEqual(self.site.requests, [])
        with db_session.session_scope() as session:  # the first connection is untouched by the refused one
            self.assertEqual(secret_box.decrypt(session.scalars(select(WordpressConnection.password_encrypted)).one()), " ".join(PASSWORD.split()))

    def test_a_key_that_is_not_valid_or_changed_is_refused_with_a_plain_message(self):
        self.connect()
        for key, error in (("not-a-key", secret_box.SecretsKeyMissing), (Fernet.generate_key().decode(), secret_box.SecretsUnreadable)):
            with patch.object(secret_box, "settings", Settings(perplexity_api_key=None, deepseek_api_key=None, secrets_key=key)):
                with self.assertRaises(error):
                    connections.credentials(self.workspace)

    def test_the_password_stays_when_only_the_other_fields_change(self):
        self.connect()
        status, _, body = self.api("PUT", f"/workspaces/{self.workspace}/wordpress", {"site_url": self.site.url, "username": "other", "publish_status": "publish"})
        self.assertEqual((status, body["wordpress"]["username"], body["wordpress"]["publish_status"]), (200, "other", "publish"))
        self.assertEqual(connections.credentials(self.workspace)[1], " ".join(PASSWORD.split()))
        self.assertEqual(self.api("PUT", "/workspaces/99999/wordpress", {"site_url": self.site.url, "username": "x", "app_password": "y"})[0], 404)
        fresh = self.api("DELETE", f"/workspaces/{self.workspace}/wordpress")
        self.assertEqual(fresh[0], 200)
        self.assertEqual(self.api("PUT", f"/workspaces/{self.workspace}/wordpress", {"site_url": self.site.url, "username": "x"})[0], 422)  # a new connection needs a password
        self.assertEqual(self.api("DELETE", f"/workspaces/{self.workspace}/wordpress")[0], 404)

    def test_no_connection_means_no_job(self):
        task = self.approved_task()
        status, body = self.publish(task)
        self.assertEqual((status, body["detail"]), (422, "Connect a WordPress site to this company first."))
        self.assertEqual(agent_jobs.list_for_workspace(self.workspace), [])


class AddressTests(WordPressCase):
    def test_the_site_address_rules(self):
        for bad in ("http://example.com", "ftp://example.com", "example.com", "https://user:pw@example.com", "https://example.com/?a=1", ""):
            status, _, body = self.api("PUT", f"/workspaces/{self.workspace}/wordpress", {"site_url": bad, "username": "u", "app_password": "p q"})
            self.assertEqual(status, 422, bad)
        with patch.object(wordpress, "settings", Settings(perplexity_api_key=None, deepseek_api_key=None, wordpress_allow_local=False)):
            with self.assertRaises(wordpress.WordPressError):
                wordpress.normalize_site_url("http://127.0.0.1:8080")  # a local site needs the explicit setting
        self.assertEqual(wordpress.normalize_site_url("https://Example.com/blog/"), "https://Example.com/blog")
        self.assertEqual(wordpress.normalize_site_url("http://127.0.0.1:9400"), "http://127.0.0.1:9400")  # allowed by the setting in these tests

    def test_a_site_on_a_private_address_is_not_reached_without_the_setting(self):
        self.connect()
        task = self.approved_task()
        closed = Settings(perplexity_api_key=None, deepseek_api_key=None, secrets_key=KEY, wordpress_allow_local=False)
        with patch.object(wordpress, "settings", closed), patch.object(connections.secret_box, "settings", closed):
            wordpress._client = None
            with self.assertRaises(wordpress.WordPressError):
                wordpress.publish("k", task.id)  # the stored http address is refused before any request
        self.assertEqual(self.site.requests, [])


class HtmlTests(unittest.TestCase):
    def test_text_is_escaped_and_only_safe_links_are_kept(self):
        html = markdown_html.to_html("# T\n\n<b>x</b> & [a](https://x.com/y?a=1&b=2) [bad](javascript:alert(1)) `<i>`\n\n1. one\n2. two\n\n```\n<script>\n```")
        self.assertIn("<h1>T</h1>", html)
        self.assertIn("&lt;b&gt;x&lt;/b&gt; &amp;", html)
        self.assertIn('<a href="https://x.com/y?a=1&amp;b=2">a</a>', html)
        self.assertNotIn("javascript:", html)
        self.assertIn("<code>&lt;i&gt;</code>", html)
        self.assertIn("<ol><li>one</li><li>two</li></ol>", html)
        self.assertIn("<pre><code>&lt;script&gt;</code></pre>", html)
        self.assertNotIn("<script", html)
        self.assertEqual(markdown_html.to_html(""), "")


if __name__ == "__main__":
    unittest.main()
