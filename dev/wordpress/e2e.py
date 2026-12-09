"""
End to end against the local WordPress of scripts/wp-dev.sh: connect the site, publish a demo draft, make the fix tickets of the
site, approve them as the customer, let the worker apply them through the real plugin, check the live pages, and read the delivery
list. The api, the routes, the worker, the connector and the plugin are the real ones. The company is made up (Acme Demo).

Run it from the repository root, on a fresh WordPress:
    scripts/wp-dev.sh reset
    GEORA_ENV=test backend/venv/bin/python dev/wordpress/e2e.py

Options: --static-front makes the front page a fixed page, as many company sites do. --serve keeps the api running for the browser.

What is not like production, only inside this process:
- The database is geora_test, and it is emptied first. The development database is never touched.
- Pages on 127.0.0.1 may be opened. The service refuses that address (shared/outbound_http.py) and has no setting to allow it.
- No key is needed and no model is called, so no money is spent. The model is replaced by fixed sentences, and the fact check of
  those sentences by one that finds nothing wrong. The keys of the providers are emptied for this process.
- With --serve every request is signed in as the demo customer.
"""

import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = "http://127.0.0.1:8081"
API_PORT = 8010
WP_USER = "geora_admin"
CUSTOMER = "ana@acme.example"
OWNER = "founder@geora.test"
SERVE = "--serve" in sys.argv
STATIC_FRONT = "--static-front" in sys.argv

if os.getenv("GEORA_ENV") != "test":
    sys.exit("Set GEORA_ENV=test. This script empties its database.")

from cryptography.fernet import Fernet  # noqa: E402

os.environ.update(
    SECRETS_KEY=Fernet.generate_key().decode(), WORDPRESS_ALLOW_LOCAL="true", ADMIN_TOKEN=secrets.token_hex(16),
    OWNER_EMAILS=OWNER, ENABLED_WORK_LINES="content,technical", DEEPSEEK_API_KEY="", PERPLEXITY_API_KEY="", ANTHROPIC_API_KEY="",
)
sys.path.insert(0, str(ROOT / "backend"))

import requests  # noqa: E402
import uvicorn  # noqa: E402
from sqlalchemy import text  # noqa: E402

from agent import fix_tickets  # noqa: E402
from api.main import app  # noqa: E402
from shared import outbound_http, task_states  # noqa: E402
from shared.config import settings  # noqa: E402
from shared.db import session as db_session  # noqa: E402
from shared.db.models import Workspace  # noqa: E402
from shared.db.repositories import tasks, users  # noqa: E402
from tests import _db  # noqa: E402
from worker import agent_runner  # noqa: E402


DESCRIPTION = "Acme Demo helps small teams plan their work, share it and finish it on time."


def fixed_model() -> None:
    """The two places where a run of fix tickets would ask a model."""
    fix_tickets._ask = lambda system, user: {"reasons": {}, "description": DESCRIPTION}
    fix_tickets.fact_check.check_claims = lambda workspace_id, text: {"claims": [], "flagged": [], "method_version": "e2e"}


def step(title: str) -> None:
    print(f"\n== {title}", flush=True)


def expect(condition, message: str) -> None:
    if not condition:
        sys.exit(f"FAILED: {message}")
    print(f"ok: {message}", flush=True)


def wp(*args: str) -> str:
    compose = ["docker", "compose", "--progress", "quiet", "--env-file", str(ROOT / ".dev" / "wp.env"), "-f", str(ROOT / "dev" / "wordpress" / "docker-compose.yml")]
    return subprocess.run([*compose, "run", "--rm", "-T", "cli", "wp", *args], check=True, capture_output=True, text=True).stdout.strip()


def prepare_database() -> int:
    url = _db.test_database_url()
    _db.migrate(url)
    db_session.set_database_url(url)
    with db_session.get_engine().begin() as connection:
        connection.execute(text(f"TRUNCATE {_db.TABLES} RESTART IDENTITY CASCADE"))
    with db_session.session_scope() as session:
        workspace = Workspace(name="Acme Demo", domain=SITE)
        session.add(workspace)
        session.flush()
        return workspace.id


def customer_cookie(workspace_id: int) -> str:
    users.add_member(workspace_id, CUSTOMER, "e2e")
    user = users.sign_in_user(CUSTOMER, "sub-e2e", "Ana", settings.owner_emails)
    token, _ = users.create_session(user.id, 1)
    return token


def start_api(cookie: str) -> str:
    async def signed_in(scope, receive, send):
        if scope["type"] == "http" and SERVE and not any(name == b"cookie" for name, _ in scope["headers"]):
            scope = {**scope, "headers": [*scope["headers"], (b"cookie", f"geora_session={cookie}".encode())]}
        await app(scope, receive, send)

    server = uvicorn.Server(uvicorn.Config(signed_in, host="127.0.0.1", port=API_PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            return f"http://127.0.0.1:{API_PORT}"
        time.sleep(0.1)
    sys.exit(f"The api did not start. Is port {API_PORT} free?")


def drain() -> None:
    """Run every waiting job, as the worker does."""
    while (outcome := agent_runner.run_once("worker-e2e")) is not None:
        print(f"   worker: one job {outcome}", flush=True)


def site_pages(password: str) -> None:
    """The pages a small company would have, so more than one kind of fix has something to find."""
    answers = (
        "<h2>How long does a launch week take to plan?</h2><p>Most \"small\" teams plan a launch week in two working days with a shared list &amp; one owner, kept in C:\\plans.</p>"
        "<h2>Can a team cancel at any time?</h2><p>Yes. A team can cancel from the settings page and keeps its data for thirty days.</p>"
    )
    about = "<p>Acme Demo helps small teams plan their work, share it and finish it on time without long meetings.</p>" * 3
    for title, content in (("Pricing", about), ("FAQ", answers)):
        reply = requests.post(f"{SITE}/wp-json/wp/v2/pages", auth=(WP_USER, password), json={"title": title, "content": content, "status": "publish"}, timeout=30)
        expect(reply.status_code == 201, f"the demo page {title} was made on the site")
    if STATIC_FRONT:
        front = requests.post(f"{SITE}/wp-json/wp/v2/pages", auth=(WP_USER, password), json={"title": "Welcome", "content": about, "status": "publish"}, timeout=30).json()
        wp("option", "update", "show_on_front", "page")
        wp("option", "update", "page_on_front", str(front["id"]))
        print("ok: the front page of the site is now a fixed page")


def main() -> None:
    expect(requests.get(SITE, timeout=30).status_code == 200, f"WordPress answers at {SITE}")
    # The default connection of the service, with this one address allowed for this process only.
    outbound_http._shared_client = outbound_http.OutboundClient(settings.outbound, outbound_http.AddressPolicy(allow_addresses=frozenset({"127.0.0.1"})))
    fixed_model()
    workspace = prepare_database()
    cookie = customer_cookie(workspace)
    api = start_api(cookie)
    admin = {"X-Admin-Token": settings.admin_token_value()}
    customer = {"Cookie": f"geora_session={cookie}"}

    def home() -> dict:
        return requests.get(f"{api}/api/workspaces/{workspace}/home", headers=customer, timeout=30).json()

    password = wp("user", "application-password", "create", WP_USER, f"e2e-{secrets.token_hex(3)}", "--porcelain")
    site_pages(password)

    step("1. Connect the site")
    reply = requests.put(f"{api}/api/admin/workspaces/{workspace}/wordpress", headers=admin, timeout=30,
                         json={"site_url": SITE, "username": WP_USER, "app_password": password, "publish_status": "publish"})
    expect(reply.status_code == 200, f"the connection was saved (answer {reply.status_code})")
    status = requests.get(f"{SITE}/wp-json/geora/v1/status", auth=(WP_USER, password), timeout=30).json()
    expect(status.get("plugin") == "geora-connector", f"the plugin answers: version {status.get('version')}")
    expect(status.get("permalink_structure") == "/%postname%/", "the plugin says how the site writes its links")

    step("2. Publish a demo draft")
    draft = {"title": "Plan a launch week with Acme Demo", "description": "A short plan.", "body": "Acme Demo helps a team plan a launch week.",
             "schema": "", "claims_checked": 1, "unsupported_claims": [], "check_stale": False}
    task = tasks.create("pages-for-ai", workspace, draft["title"], {"draft": draft})
    tasks.move(task.id, task_states.DRAFTED)
    tasks.move(task.id, task_states.AWAITING_APPROVAL)
    reply = requests.post(f"{api}/api/workspaces/{workspace}/drafts/{task.id}/approve", headers=customer, json={"version": 1}, timeout=30)
    expect(reply.status_code == 200, "the customer approved the draft")
    reply = requests.post(f"{api}/api/admin/tasks/{task.id}/publish", headers=admin, timeout=30)
    expect(reply.status_code == 202, f"publishing was asked for (answer {reply.status_code})")
    drain()
    published = tasks.get(task.id).content.get("published") or {}
    expect(published.get("status") == "publish" and requests.get(published["link"], timeout=30).status_code == 200, f"the page is live at {published.get('link')}")

    step("3. Make the fix tickets of the site")
    reply = requests.post(f"{api}/api/admin/workspaces/{workspace}/fix-tickets", headers=admin, timeout=30)
    expect(reply.status_code == 202, f"the run was asked for (answer {reply.status_code})")
    drain()
    tickets = {item["id"]: tasks.get(item["id"]).content["ticket"] for item in home()["waiting"]}
    for ticket in tickets.values():
        print(f"   {ticket['type']:20} {ticket['page_url']}")
    organization = next((i for i, t in tickets.items() if t["type"] == "organization_schema"), None)
    expect(organization, "there is an organization_schema ticket")
    kinds = {t["type"] for t in tickets.values()}
    expect({"organization_schema", "faq_schema", "meta_description", "llms_txt"} <= kinds, "there are tickets for the four kinds the plugin applies")
    listing = next(t["code"] for t in tickets.values() if t["type"] == "llms_txt")
    print("\n".join(f"   | {line}" for line in listing.splitlines()))
    expect("Skip to content" not in listing and "– Acme Demo" not in listing, "llms.txt has no skip link and no repeated site name")
    expect("ld+json" not in requests.get(f"{SITE}/", timeout=30).text or "Organization" not in requests.get(f"{SITE}/", timeout=30).text, "before: the home page has no company data")

    step("4. Approve every ticket as the customer, then let the worker apply and check")
    for task_id, ticket in tickets.items():
        reply = requests.post(f"{api}/api/workspaces/{workspace}/drafts/{task_id}/approve", headers=customer, json={"version": 1}, timeout=30)
        expect(reply.status_code == 200, f"approved: {ticket['type']}")
    drain()
    for task_id, ticket in tickets.items():
        now = tasks.get(task_id)
        after = now.content["ticket"]
        verdict = after.get("verification") or {}
        print(f"   {after['type']:20} status={now.status:9} auto={after.get('auto', '-'):7} {verdict.get('after') or verdict.get('reason') or after.get('plugin_note') or ''}")
    for task_id, ticket in tickets.items():
        expect(tasks.get(task_id).status == task_states.VERIFIED, f"verified on the live page: {ticket['type']} {ticket['page_url']}")

    step("5. The delivery list")
    delivered = home()["delivered"]
    print(f"   pages: {delivered['count']}, fixes: {delivered['fixes']['count']}")
    for fix in delivered["fixes"]["items"]:
        print(f"   {fix['title']}: before '{fix['before']}' after '{fix['after']}' checked {fix['verified_at']}")
    expect(delivered["count"] == 1, "the published page is in Delivered")
    expect(organization in [f["id"] for f in delivered["fixes"]["items"]], "the organization_schema fix is in Delivered")

    step("6. A site with plain links")
    wp("option", "update", "permalink_structure", "")
    try:
        plain = requests.get(f"{SITE}/?rest_route=/geora/v1/status", auth=(WP_USER, password), timeout=30).json()
        expect(plain.get("permalink_structure") == "", "the plugin reports plain links")
    finally:
        wp("option", "update", "permalink_structure", "/%postname%/")

    print("\nEnd to end passed.", flush=True)
    if SERVE:
        print(f"The api keeps running on {api}. Start the page with: DEV_API_TARGET={api} npm run dev -- --port 5174", flush=True)
        while True:
            time.sleep(1)
            agent_runner.run_once("worker-e2e")


if __name__ == "__main__":
    main()
