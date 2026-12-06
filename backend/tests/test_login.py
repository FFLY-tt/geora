"""
Sign in with Google and the separation of workspaces. The check of the id_token runs for real: the test makes its own signing
key and signs tokens with it, and only the download of Google's keys and the token request are replaced.
"""

import datetime
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from google.auth import crypt, jwt
from sqlalchemy import func, select

from api import auth_routes
from api import main as api_main
from shared import google_login
from shared.config import Settings
from shared.db.models import LoginSession, OAuthLogin, User, Workspace
from shared.db.repositories import facts, tasks, users
from shared.db.session import session_scope
from tests._asgi import call
from tests._db import DatabaseTestCase

CLIENT_ID = "client-1.apps.googleusercontent.com"
REDIRECT = "http://localhost:5173/api/auth/callback"
OWNER = "founder@geora.test"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _pem_cert(key) -> str:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
    cert = cert.not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=1)).sign(key, hashes.SHA256())
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def _signer(key) -> crypt.RSASigner:
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return crypt.RSASigner.from_string(pem, key_id="k1")


CERTS = {"k1": _pem_cert(KEY)}


def id_token(nonce: str, email: str = OWNER, sub: str = "sub-1", key=KEY, **over) -> str:
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com", "aud": CLIENT_ID, "sub": sub, "email": email, "email_verified": True,
        "name": "A Person", "nonce": nonce, "iat": now, "exp": now + 600,
    }
    claims.update(over)
    return jwt.encode(_signer(key), claims, key_id="k1").decode()


def configured(**over) -> Settings:
    values = dict(
        perplexity_api_key=None, deepseek_api_key=None, admin_token="secret", google_oauth_client_id=CLIENT_ID,
        google_oauth_client_secret="client-secret", oauth_redirect_url=REDIRECT, owner_emails=(OWNER,), session_days=14,
    )
    values.update(over)
    return Settings(**values)


class LoginCase(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.settings = configured()
        for target in ("api.auth.settings", "api.auth_routes.settings", "shared.google_login.settings"):
            patcher = patch(target, self.settings)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(google_login, "_google_keys", lambda refresh=False: CERTS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def new_workspace(self, name: str, domain: str) -> int:
        with session_scope() as session:
            workspace = Workspace(name=name, domain=domain)
            session.add(workspace)
            session.flush()
            return workspace.id

    def start(self):
        """Press the sign in button. Returns (state, nonce of the login, the state cookie)."""
        headers: list = []
        status, _, _ = call(api_main.app, "GET", "/api/auth/login", all_headers=headers)
        self.assertEqual(status, 303)
        location = dict(headers)["location"]
        query = parse_qs(urlsplit(location).query)
        cookie = next(v for k, v in headers if k == "set-cookie").split(";")[0].split("=", 1)[1]
        with session_scope() as session:
            nonce = session.scalar(select(OAuthLogin.nonce))
        return query["state"][0], nonce, cookie

    def finish(self, email: str = OWNER, sub: str = "sub-1", state=None, cookie=None, token=None, nonce=None):
        """Come back from Google. Returns (location, the cookies that were set)."""
        started_state, started_nonce, started_cookie = self.start()
        token = token or id_token(nonce or started_nonce, email, sub)
        reply = Mock(status_code=200)
        reply.json.return_value = {"id_token": token}
        headers: list = []
        with patch.object(google_login.outbound_http, "post", return_value=reply):
            status, _, _ = call(
                api_main.app, "GET", f"/api/auth/callback?code=abc&state={state or started_state}",
                headers={"cookie": f"geora_login_state={cookie if cookie is not None else started_cookie}"}, all_headers=headers,
            )
        self.assertEqual(status, 303)
        cookies = [v for k, v in headers if k == "set-cookie"]
        return dict(headers)["location"], cookies

    def session_cookie(self, cookies) -> str:
        found = [c for c in cookies if c.startswith("geora_session=") and "Max-Age=0" not in c]
        return found[0].split(";")[0] if found else ""

    def sign_in(self, email: str, workspace_ids=(), sub=None) -> str:
        """A signed in browser: the invitations, the login and the cookie."""
        for workspace_id in workspace_ids:
            users.add_member(workspace_id, email, "test")
        _, cookies = self.finish(email, sub or f"sub-{email}")
        cookie = self.session_cookie(cookies)
        self.assertTrue(cookie, f"{email} could not sign in")
        return cookie


class IdTokenTests(LoginCase):
    def test_a_good_token_passes(self):
        claims = google_login.verify_id_token(id_token("n1"), "n1")
        self.assertEqual(claims["email"], OWNER)

    def test_every_check_refuses_a_bad_token(self):
        now = int(time.time())
        bad = {
            "signed by another key": id_token("n1", key=OTHER_KEY),
            "another audience": id_token("n1", aud="someone-else"),
            "another issuer": id_token("n1", iss="https://evil.example"),
            "expired": id_token("n1", iat=now - 7200, exp=now - 3600),
            "another nonce": id_token("n2"),
            "email not verified": id_token("n1", email_verified=False),
            "garbage": "not.a.token",
        }
        for name, token in bad.items():
            with self.assertRaises(google_login.LoginRefused, msg=name):
                google_login.verify_id_token(token, "n1")

    def test_the_pkce_challenge_is_the_hash_of_the_verifier(self):
        import base64
        import hashlib

        values = google_login.new_login()
        digest = base64.urlsafe_b64encode(hashlib.sha256(values["verifier"].encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(values["challenge"], digest)


class FlowTests(LoginCase):
    def test_without_settings_the_login_says_so_and_does_not_crash(self):
        with patch("api.auth_routes.settings", configured(google_oauth_client_id="")):
            status, _, body = call(api_main.app, "GET", "/api/auth/login")
            self.assertEqual(status, 503)
            self.assertEqual(body["detail"], "Sign in is not set up yet.")
            self.assertFalse(call(api_main.app, "GET", "/api/auth/status")[2]["configured"])

    def test_the_login_address_has_state_pkce_and_the_fixed_return_address(self):
        headers: list = []
        status, _, _ = call(api_main.app, "GET", "/api/auth/login", all_headers=headers)
        self.assertEqual(status, 303)
        location = dict(headers)["location"]
        query = parse_qs(urlsplit(location).query)
        self.assertTrue(location.startswith("https://accounts.google.com/"))
        self.assertEqual(query["redirect_uri"], [REDIRECT])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["client_id"], [CLIENT_ID])
        self.assertTrue(query["state"][0] and query["nonce"][0] and query["code_challenge"][0])
        cookie = next(v for k, v in headers if k == "set-cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=lax", cookie)

    def test_the_founder_signs_in_with_a_safe_cookie_and_opens_the_admin_routes(self):
        location, cookies = self.finish()
        self.assertEqual(location, "/admin")
        session_cookie = next(c for c in cookies if c.startswith("geora_session="))
        self.assertIn("HttpOnly", session_cookie)
        self.assertIn("SameSite=lax", session_cookie)
        self.assertIn("Max-Age=1209", session_cookie)  # 14 days
        with session_scope() as session:
            user = session.scalar(select(User))
            self.assertEqual((user.email, user.role), (OWNER, "owner"))
            stored = session.scalar(select(LoginSession.token_hash))
        self.assertNotIn(session_cookie.split(";")[0].split("=", 1)[1], stored)
        status, _, body = call(api_main.app, "GET", "/api/admin/workspaces", headers={"cookie": self.session_cookie(cookies)})
        self.assertEqual(status, 200)

    def test_the_secure_flag_is_set_on_https(self):
        with patch("api.auth_routes.settings", configured(oauth_redirect_url="https://app.example.com/api/auth/callback")):
            headers: list = []
            call(api_main.app, "GET", "/api/auth/login", all_headers=headers)
            self.assertIn("Secure", next(v for k, v in headers if k == "set-cookie"))

    def test_an_email_that_was_not_invited_cannot_sign_in(self):
        location, cookies = self.finish("stranger@example.com")
        self.assertEqual(location, "/admin#login=not_invited")
        self.assertEqual(self.session_cookie(cookies), "")
        with session_scope() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(User)), 0)

    def test_a_login_that_does_not_belong_to_this_browser_is_refused(self):
        location, cookies = self.finish(cookie="some-other-state")
        self.assertEqual(location, "/admin#login=again")
        self.assertEqual(self.session_cookie(cookies), "")

    def test_a_state_that_was_never_started_is_refused(self):
        state, _, _ = self.start()
        location, _ = self.finish(state="invented", cookie="invented")
        self.assertEqual(location, "/admin#login=again")

    def test_a_login_works_once(self):
        state, nonce, cookie = self.start()
        reply = Mock(status_code=200)
        reply.json.return_value = {"id_token": id_token(nonce)}
        results = []
        for _ in range(2):
            headers: list = []
            with patch.object(google_login.outbound_http, "post", return_value=reply):
                call(api_main.app, "GET", f"/api/auth/callback?code=abc&state={state}", headers={"cookie": f"geora_login_state={cookie}"}, all_headers=headers)
            results.append(dict(headers)["location"])
        self.assertEqual(results, ["/admin", "/admin#login=again"])

    def test_a_token_for_another_login_is_refused(self):
        location, cookies = self.finish(nonce="the-nonce-of-another-login")
        self.assertEqual(location, "/admin#login=again")
        self.assertEqual(self.session_cookie(cookies), "")

    def test_google_saying_no_or_being_down_is_a_plain_refusal(self):
        state, nonce, cookie = self.start()
        headers: list = []
        with patch.object(google_login.outbound_http, "post", return_value=Mock(status_code=400)):
            call(api_main.app, "GET", f"/api/auth/callback?code=abc&state={state}", headers={"cookie": f"geora_login_state={cookie}"}, all_headers=headers)
        self.assertEqual(dict(headers)["location"], "/admin#login=again")
        state, nonce, cookie = self.start()
        headers = []
        with patch.object(google_login.outbound_http, "post", side_effect=google_login.requests.ConnectionError("down")):
            call(api_main.app, "GET", f"/api/auth/callback?code=abc&state={state}", headers={"cookie": f"geora_login_state={cookie}"}, all_headers=headers)
        self.assertEqual(dict(headers)["location"], "/admin#login=again")

    def test_one_email_cannot_be_taken_over_by_another_google_account(self):
        self.finish(OWNER, "sub-1")
        location, cookies = self.finish(OWNER, "sub-2")
        self.assertEqual(location, "/admin#login=not_invited")

    def test_two_first_logins_at_the_same_time_make_one_user(self):
        outcomes = []

        def go(sub):
            outcomes.append(users.sign_in_user(OWNER, sub, "A", (OWNER,)))

        threads = [threading.Thread(target=go, args=("sub-1",)) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        with session_scope() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(User)), 1)
        self.assertEqual(len([o for o in outcomes if o]), 4)


class SessionTests(LoginCase):
    def test_a_person_taken_off_the_owner_list_loses_the_role_at_once(self):
        cookie = self.sign_in(OWNER)
        self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces", headers={"cookie": cookie})[0], 200)
        with patch("api.auth.settings", configured(owner_emails=())):
            self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces", headers={"cookie": cookie})[0], 403)

    def test_too_many_logins_on_their_way_are_refused_with_a_plain_message(self):
        with patch.object(users, "MAX_PENDING_LOGINS", 1):
            self.assertEqual(call(api_main.app, "GET", "/api/auth/login")[0], 303)
            status, _, body = call(api_main.app, "GET", "/api/auth/login")
        self.assertEqual(status, 503)
        self.assertIn("Too many", body["detail"])

    def test_the_status_says_whether_the_page_may_show_the_token_field(self):
        self.assertTrue(call(api_main.app, "GET", "/api/auth/status")[2]["token_login"])
        with patch("api.auth_routes.running_in_production", return_value=True):
            self.assertFalse(call(api_main.app, "GET", "/api/auth/status")[2]["token_login"])

    def test_a_request_without_a_login_is_refused(self):
        self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces")[0], 401)

    def test_an_old_session_stops_working_and_a_logout_ends_it(self):
        cookie = self.sign_in(OWNER)
        self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces", headers={"cookie": cookie})[0], 200)
        with session_scope() as session:
            row = session.scalar(select(LoginSession))
            row.expires_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=1)
        self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces", headers={"cookie": cookie})[0], 401)
        cookie = self.sign_in(OWNER)
        self.assertEqual(call(api_main.app, "POST", "/api/auth/logout", headers={"cookie": cookie})[0], 200)
        self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces", headers={"cookie": cookie})[0], 401)

    def test_the_admin_token_works_outside_production_and_is_off_in_production(self):
        self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces", headers={"x-admin-token": "secret"})[0], 200)
        self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces", headers={"x-admin-token": "wrong"})[0], 401)
        with patch("api.auth.running_in_production", return_value=True):
            self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces", headers={"x-admin-token": "secret"})[0], 401)

    def test_a_customer_cannot_open_the_pages_of_the_team(self):
        workspace = self.new_workspace("One", "one.example")
        cookie = self.sign_in("a@one.example", [workspace])
        self.assertEqual(call(api_main.app, "GET", "/api/admin/workspaces", headers={"cookie": cookie})[0], 403)
        self.assertEqual(call(api_main.app, "GET", "/api/admin/question-sets/categories", headers={"cookie": cookie})[0], 403)

    def test_a_change_from_another_website_is_refused(self):
        cookie = self.sign_in(OWNER)
        workspace = self.new_workspace("One", "one.example")
        body = {"value": "x", "source": "y", "added_by": "z"}
        status, _, _ = call(api_main.app, "PUT", f"/api/admin/workspaces/{workspace}/facts/pricing", body, headers={"cookie": cookie, "origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, _, _ = call(api_main.app, "PUT", f"/api/admin/workspaces/{workspace}/facts/pricing", body, headers={"cookie": cookie, "origin": "http://localhost:5173"})
        self.assertEqual(status, 200)


class MembersScriptTests(LoginCase):
    def test_inviting_twice_changes_nothing_and_an_invited_email_can_sign_in(self):
        import io
        from contextlib import redirect_stdout
        from scripts import members

        workspace = self.new_workspace("One", "one.example")
        outputs = []
        for argv in (["add", str(workspace), "Ana@One.example"], ["add", str(workspace), "ana@one.example"], ["list", str(workspace)], ["remove", str(workspace), "ana@one.example"]):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(members.main(argv), 0)
            outputs.append(out.getvalue().strip())
        self.assertEqual(outputs, ["Invited.", "Already invited.", "ana@one.example", "Removed."])
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(members.main(["list", "999"]), 1)


class IsolationTests(LoginCase):
    def setUp(self):
        super().setUp()
        self.one = self.new_workspace("One", "one.example")
        self.two = self.new_workspace("Two", "two.example")
        self.task_one = tasks.create("blog_post", self.one, "Task of one").id
        self.task_two = tasks.create("blog_post", self.two, "Task of two").id
        facts.put_fact(self.one, "pricing", "Free", "https://one.example", "t")
        facts.put_fact(self.two, "pricing", "Paid", "https://two.example", "t")
        self.ana = self.sign_in("ana@one.example", [self.one])
        self.ben = self.sign_in("ben@two.example", [self.two])

    def get(self, cookie, path):
        return call(api_main.app, "GET", path, headers={"cookie": cookie})

    def test_each_sees_their_own_workspace(self):
        for path in (f"/api/admin/workspaces/{self.one}/facts", f"/api/admin/workspaces/{self.one}/tasks", f"/api/admin/tasks/{self.task_one}",
                     f"/api/admin/workspaces/{self.one}/tracking/brand-checks", f"/api/admin/workspaces/{self.one}/tracking"):
            self.assertIn(self.get(self.ana, path)[0], (200,), path)

    def test_nobody_sees_the_workspace_of_the_other_and_the_answer_is_404(self):
        for path in (f"/api/admin/workspaces/{self.two}/facts", f"/api/admin/workspaces/{self.two}/brand-voice", f"/api/admin/workspaces/{self.two}/tasks",
                     f"/api/admin/tasks/{self.task_two}", f"/api/admin/workspaces/{self.two}/tracking", f"/api/admin/workspaces/{self.two}/tracking/brand-checks",
                     f"/api/admin/workspaces/{self.two}/wordpress", f"/api/admin/workspaces/{9999}/facts"):
            status, _, body = self.get(self.ana, path)
            self.assertEqual(status, 404, path)
        self.assertEqual(self.get(self.ben, f"/api/admin/workspaces/{self.one}/facts")[0], 404)
        self.assertEqual(self.get(self.ben, f"/api/admin/tasks/{self.task_one}")[0], 404)

    def test_the_answer_for_a_workspace_of_another_is_the_same_as_for_one_that_does_not_exist(self):
        other = self.get(self.ana, f"/api/admin/workspaces/{self.two}/facts")
        missing = self.get(self.ana, "/api/admin/workspaces/9999/facts")
        self.assertEqual((other[0], other[2]), (missing[0], missing[2]))

    def test_nobody_changes_the_workspace_of_the_other(self):
        body = {"value": "Hacked", "source": "x", "added_by": "ana"}
        self.assertEqual(call(api_main.app, "PUT", f"/api/admin/workspaces/{self.two}/facts/pricing", body, headers={"cookie": self.ana})[0], 404)
        self.assertEqual(call(api_main.app, "DELETE", f"/api/admin/workspaces/{self.two}/facts/pricing", headers={"cookie": self.ana})[0], 404)
        self.assertEqual(call(api_main.app, "POST", f"/api/admin/workspaces/{self.two}/tracking/brand-check", {"actor": "ana"}, headers={"cookie": self.ana})[0], 404)
        self.assertEqual(call(api_main.app, "POST", f"/api/admin/tasks/{self.task_two}/approve", {"approved_by": "ana"}, headers={"cookie": self.ana})[0], 404)
        self.assertEqual(call(api_main.app, "POST", f"/api/admin/tasks/{self.task_two}/reject", {"reason": "no", "rejected_by": "ana"}, headers={"cookie": self.ana})[0], 404)
        self.assertEqual(facts.get_fact(self.two, "pricing").value, "Paid")
        self.assertEqual(tasks.get(self.task_two).status, "proposed")

    def test_a_member_of_two_workspaces_sees_both_and_the_founder_sees_all(self):
        users.add_member(self.two, "ana@one.example", "test")
        self.assertEqual(self.get(self.ana, f"/api/admin/workspaces/{self.two}/facts")[0], 200)
        founder = self.sign_in(OWNER)
        for workspace in (self.one, self.two):
            self.assertEqual(self.get(founder, f"/api/admin/workspaces/{workspace}/facts")[0], 200)

    def test_a_removed_member_loses_the_workspace_at_once(self):
        users.remove_member(self.one, "ana@one.example")
        self.assertEqual(self.get(self.ana, f"/api/admin/workspaces/{self.one}/facts")[0], 404)

    def test_planning_is_for_the_team_only(self):
        status, _, _ = call(api_main.app, "POST", f"/api/admin/workspaces/{self.one}/plan", {"diagnosis_id": "x"}, headers={"cookie": self.ana})
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
