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
import json
import logging
import re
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

    def __init__(self, message: str, permanent: bool = False, status: int | None = None, code: str = ""):
        super().__init__(message)
        self.permanent, self.status, self.code = permanent, status, code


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


def _error_code(response: requests.Response) -> str:
    """The short name WordPress or our plugin gives an error, or an empty text."""
    try:
        return str(response.json().get("code") or "")
    except (ValueError, AttributeError):
        return ""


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

    def call(self, method: str, route: str, query: str = "", body: dict | None = None, missing_ok: bool = False) -> requests.Response:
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
            raise WordPressError("The site did not accept the user name or the application password.", permanent=True, status=response.status_code, code=_error_code(response))
        if response.status_code == 404 and missing_ok:
            return response
        if response.status_code == 404:
            raise WordPressError("We could not find the WordPress api at this address.", permanent=True, status=404, code=_error_code(response))
        if response.status_code in (301, 302, 307, 308):
            raise WordPressError("The site sends visitors to another address. Use the final address of the site.", permanent=True)
        if response.status_code >= 500 or response.status_code == 429:
            raise WordPressError(f"The site had a problem (code {response.status_code}). We will try again.")
        if response.status_code >= 400:
            raise WordPressError(f"The site refused the post (code {response.status_code}).", permanent=True, status=response.status_code, code=_error_code(response))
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


# -- the geora connector plugin: fix tickets that the site applies for the customer --

APPLY_TOOL = "wordpress_apply_ticket"
PLUGIN_ROUTE = "/geora/v1"
# The oldest plugin that has every route used below. The plugin file says its own version (wordpress-plugin/geora-connector).
MIN_PLUGIN_VERSION = (1, 0, 0)
NOTE_NOT_INSTALLED = "Our WordPress plugin is not installed on your site yet. You can download it in the settings section of this page. Until then, please make this change by hand."
NOTE_OLD = "The plugin on your site is out of date. Please install the newest one from the settings section of this page. Until then, please make this change by hand."
NOTE_LOGIN = "WordPress did not accept our login. Please ask us to check the connection. Until then, please make this change by hand."
NOTE_OTHER = "We could not change the page by ourselves. Please make this change by hand."
NOTE_PERMISSION = "The WordPress user we use may not make this change. It needs an administrator. Until then, please make this change by hand."
NOTE_PLAIN_LINKS = (
    "Your WordPress site uses plain links, so the llms.txt file may not open. You can fix this in two ways. "
    "In WordPress, open Settings, then Permalinks, choose Post name and save. We have already given the text to our plugin. "
    "Or put a file called llms.txt with the text below at the top level of your website. Then press the button below."
)
NOTE_HAS_DESCRIPTION = "Your page already has a description from your theme or another plugin. We did not add a second one. Please change it by hand."
# What our plugin says when it will not make a change, as a sentence for the customer.
PLUGIN_NOTES = {
    "geora_llms_file": "Your website already has its own llms.txt file. We did not replace it. Please change the file by hand.",
    "geora_home_seo": "Please set the description of your home page in your SEO plugin. We cannot set it for you.",
    "geora_no_page": "WordPress does not know this address as one of its pages. Please make this change by hand.",
}
_JSON_LD = re.compile(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', re.S)


class PluginProblem(WordPressError):
    """The plugin or the settings of the site stop the change. `note` is the plain text for the customer. Trying again will not help."""

    def __init__(self, message: str, note: str):
        super().__init__(message, permanent=True)
        self.note = note


def note_for(error: Exception) -> str:
    """The sentence a customer reads when a ticket falls back to doing it by hand."""
    if isinstance(error, PluginProblem):
        return error.note
    status, code = getattr(error, "status", None), getattr(error, "code", "")
    if code in PLUGIN_NOTES:
        return PLUGIN_NOTES[code]
    if status == 403:
        return NOTE_PERMISSION
    if status == 401:
        return NOTE_LOGIN
    return NOTE_OTHER


def _version(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in str(text).split(".")[:3])
    except ValueError:
        return (0,)


def plugin_status(site: _Site) -> dict:
    """What the plugin says about itself. Raises PluginProblem when it is not installed or older than MIN_PLUGIN_VERSION."""
    response = site.call("GET", f"{PLUGIN_ROUTE}/status", missing_ok=True)
    if response.status_code == 404:
        raise PluginProblem("The geora connector plugin is not installed.", NOTE_NOT_INSTALLED)
    status = site.json(response)
    if not isinstance(status, dict) or status.get("plugin") != "geora-connector":
        raise PluginProblem("The answer is not from the geora connector plugin.", NOTE_NOT_INSTALLED)
    if _version(status.get("version")) < MIN_PLUGIN_VERSION:
        raise PluginProblem("The geora connector plugin is too old.", NOTE_OLD)
    return status


def ticket_jsonld(code: str) -> dict:
    """The JSON-LD object inside the code of a ticket. Raises WordPressError when the code holds none."""
    found = _JSON_LD.search(code or "")
    try:
        data = json.loads(found.group(1).replace("<\\/", "</")) if found else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise WordPressError("The ticket holds no data we can send.", permanent=True)
    return data


def apply_ticket(idempotency_key: str, for_task: str, **_) -> dict:
    """
    Put an approved fix ticket on the site through the plugin. Sending the same ticket again sets the same value, so a repeat is harmless.
    Returns {kind, plugin_version, seo_plugin}. Raises PluginProblem, WordPressError (plain) or secret_box errors. robots.txt is
    never changed: that ticket stays a suggestion.
    """
    task = tasks.get(for_task)
    ticket = (task.content or {}).get("ticket") or {}
    expected = ticket.get("expected") or {}
    kind = expected.get("kind")
    if kind not in ("json_ld", "faq", "meta", "llms"):
        raise WordPressError("This kind of change is not made by the plugin.", permanent=True)
    found = connections.credentials(task.workspace_id)
    if found is None:
        raise WordPressError("Connect a WordPress site to this company first.", permanent=True)
    connection, password = found
    site = _Site(normalize_site_url(connection.site_url), connection.username, password)
    status = plugin_status(site)
    base = f"{PLUGIN_ROUTE}"
    if kind in ("json_ld", "faq"):
        site.call("POST", f"{base}/jsonld", body={"url": ticket["page_url"], "key": ticket["type"], "data": ticket_jsonld(ticket.get("code") or "")})
    elif kind == "meta":
        if expected.get("replaces") and not status.get("seo_plugin"):
            raise PluginProblem("The page has a description that we would not replace.", NOTE_HAS_DESCRIPTION)
        site.call("POST", f"{base}/meta-description", body={"url": ticket["page_url"], "description": expected["description"]})
    else:
        site.call("POST", f"{base}/llms", body={"url": ticket["page_url"], "content": expected["content"]})
        # An empty structure means plain links: many servers then answer /llms.txt themselves, before WordPress can. The text is
        # saved first, so it appears by itself once the customer changes the setting. A plugin that does not report it says nothing.
        if status.get("permalink_structure") == "":
            raise PluginProblem("The site uses plain permalinks, so llms.txt may not reach the plugin.", NOTE_PLAIN_LINKS)
    logger.info("Task %s: %s applied on %s through the plugin %s", for_task, kind, urlsplit(site.site).hostname, status.get("version"))
    return {"kind": kind, "plugin_version": status.get("version"), "seo_plugin": status.get("seo_plugin") or ""}


def register_apply(registry) -> None:
    """Add the apply tool. It is an external action: the registry refuses it for a task that is not approved."""
    registry.register(Tool(APPLY_TOOL, EXTERNAL_ACTION, apply_ticket))
