"""
The WordPress connector: puts the approved draft of a task on the customer's site through the WordPress REST api, with an
Application Password (Basic Auth). It is an external action, so the tool registry refuses to run it unless the task is approved.

- The text that is published is the copy the person approved (the approval keeps it), not a later edit.
- One task makes one post. The post gets a slug made from the task id. Before it creates anything it looks for the id it stored,
  then for a post with that slug, and updates the post it finds. A crash between "created" and "saved" is therefore harmless.
- The password is decrypted only here, only for the request, and every message is scrubbed of it. It is never logged.
- The site address must be https on the public internet (outbound_http checks the address). The setting WORDPRESS_ALLOW_LOCAL lets a
  site on this machine over http through, for tests on a laptop.
- The structured data (JSON-LD) is sent as the custom field geora_schema_jsonld, not put in the page, because many sites remove
  script tags. A site keeps the field only when it has registered it, so the result says whether it was saved.
"""

import base64
import dataclasses
import logging
from urllib.parse import quote, urlsplit

import requests

from agent.connectors.markdown_html import to_html
from agent.runtime import EXTERNAL_ACTION, Tool
from shared import outbound_http
from shared.config import settings
from shared.db.repositories import tasks, wordpress as connections

logger = logging.getLogger(__name__)

TOOL_NAME = "wordpress_publish"
PROVIDER = "wordpress"
SCHEMA_FIELD = "geora_schema_jsonld"
KEY_FIELD = "geora_idempotency_key"
SCHEMA_NOTE = "The site needs an SEO plugin or a theme that shows the schema, and it must keep the field geora_schema_jsonld."


class WordPressError(Exception):
    """A plain sentence for the person. `permanent` is True when trying again will not help (a wrong password, a bad address)."""

    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


def normalize_site_url(value: str) -> str:
    """The address of the site without a trailing slash. Raises WordPressError when it is not allowed."""
    text = (value or "").strip()
    parts = urlsplit(text)
    local = settings.wordpress_allow_local and parts.hostname in ("localhost", "127.0.0.1", "::1")
    if parts.scheme != "https" and not (local and parts.scheme == "http"):
        raise WordPressError("The site address must start with https.", permanent=True)
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise WordPressError("Please give the plain address of the site, like https://example.com.", permanent=True)
    return f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"


_client: outbound_http.OutboundClient | None = None


def _http() -> outbound_http.OutboundClient:
    """A client for this connector. It does not retry by itself: a retry of a create could make a second post, the job retries instead."""
    global _client
    if _client is None:
        policy = outbound_http.AddressPolicy(allow_addresses=frozenset({"127.0.0.1", "::1"}) if settings.wordpress_allow_local else frozenset())
        _client = outbound_http.OutboundClient(dataclasses.replace(settings.outbound, max_retries=0), policy)
    return _client


class _Site:
    """One site with its credentials. Every request is scrubbed of the password."""

    def __init__(self, site_url: str, username: str, password: str):
        self.site, self._password = site_url, password
        self._headers = {"Authorization": "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()}
        self._pretty = True

    def _scrub(self, text: str) -> str:
        return text.replace(self._password, "***").replace(self._headers["Authorization"], "***")

    def _url(self, route: str, query: str = "") -> str:
        if self._pretty:
            return f"{self.site}/wp-json{route}" + (f"?{query}" if query else "")
        return f"{self.site}/?rest_route={quote(route)}" + (f"&{query}" if query else "")

    def call(self, method: str, route: str, query: str = "", body: dict | None = None) -> requests.Response:
        for _ in range(2):
            try:
                response = _http().request(method, self._url(route, query), provider=PROVIDER, headers=self._headers, json=body)
            except outbound_http.BlockedAddressError:
                raise WordPressError("This site address is not allowed.", permanent=True) from None
            except requests.RequestException as error:
                raise WordPressError(self._scrub(f"We could not reach the site ({type(error).__name__}). We will try again.")) from None
            if response.status_code == 404 and self._pretty and method == "GET":
                self._pretty = False  # a site without pretty links answers on ?rest_route= instead
                continue
            break
        if response.status_code in (401, 403):
            raise WordPressError("The site did not accept the user name or the application password.", permanent=True)
        if response.status_code == 404:
            raise WordPressError("We could not find the WordPress api at this address.", permanent=True)
        if response.status_code in (301, 302, 307, 308):
            raise WordPressError("The site sends visitors to another address. Use the final address of the site.", permanent=True)
        if response.status_code >= 500 or response.status_code == 429:
            raise WordPressError(f"The site had a problem (code {response.status_code}). We will try again.")
        if response.status_code >= 400:
            raise WordPressError(f"The site refused the post (code {response.status_code}).", permanent=True)
        return response

    def json(self, response: requests.Response):
        try:
            return response.json()
        except ValueError:
            raise WordPressError("The site did not answer like WordPress. Check the address.", permanent=True) from None


def publish(idempotency_key: str, for_task: str, **_) -> dict:
    """
    Create the post of an approved task, or update the one that already exists. Returns
    {post_id, link, status, schema_saved, schema_note, site}. Raises WordPressError (plain) or secret_box errors.
    """
    task_id = for_task
    task = tasks.get(task_id)
    approval = tasks.get_approval(task_id)
    draft = ((approval.content_seen if approval else None) or {}).get("draft") or {}
    if not draft.get("body"):
        raise WordPressError("There is no approved draft to publish.", permanent=True)
    found = connections.credentials(task.workspace_id)
    if found is None:
        raise WordPressError("Connect a WordPress site to this company first.", permanent=True)
    connection, password = found
    site = _Site(normalize_site_url(connection.site_url), connection.username, password)

    slug = f"geora-{task_id[:8]}"
    post_id = ((task.content or {}).get("published") or {}).get("post_id")
    existing_status = None
    if not post_id:
        listed = site.json(site.call("GET", "/wp/v2/posts", f"slug={slug}&status=any&context=edit"))
        if isinstance(listed, list) and listed:
            post_id, existing_status = listed[0].get("id"), listed[0].get("status")
            logger.info("Task %s: the post %s already exists on %s, it is updated", task_id, post_id, urlsplit(site.site).hostname)
    meta = {KEY_FIELD: idempotency_key}
    if draft.get("schema"):
        meta[SCHEMA_FIELD] = draft["schema"]
    payload = {"title": draft.get("title") or task.title, "content": to_html(draft["body"]), "excerpt": draft.get("description") or "", "slug": slug, "meta": meta}
    if not post_id:
        payload["status"] = connection.publish_status  # an existing post keeps the state the customer gave it
    response = site.call("POST", f"/wp/v2/posts/{post_id}" if post_id else "/wp/v2/posts", body=payload)
    post = site.json(response)
    if not isinstance(post, dict) or "id" not in post:
        raise WordPressError("The site did not answer like WordPress. Check the address.", permanent=True)
    saved = isinstance(post.get("meta"), dict) and SCHEMA_FIELD in post["meta"] and bool(draft.get("schema"))
    result = {
        "post_id": post["id"], "link": post.get("link") or "", "status": post.get("status") or existing_status or connection.publish_status,
        "schema_saved": saved, "schema_note": None if saved or not draft.get("schema") else SCHEMA_NOTE, "site": site.site,
    }
    logger.info("Task %s: post %s %s on %s", task_id, result["post_id"], "updated" if post_id else "created", urlsplit(site.site).hostname)
    return result


def register(registry) -> None:
    """Add the tool to a registry. It is an external action: the registry refuses it for a task that is not approved."""
    registry.register(Tool(TOOL_NAME, EXTERNAL_ACTION, publish))
