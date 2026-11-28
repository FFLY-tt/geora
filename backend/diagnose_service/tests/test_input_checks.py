"""
Tests for shared/input_checks.py and how the diagnose API uses it: a bad website address, company name
or email gets a 422 with one plain sentence; good input is accepted exactly as typed; the allowed front end
origins come from the settings. No engine runs and no network is used.
"""

import sys
import unittest
from dataclasses import replace
from pathlib import Path

_SERVICE_DIR = Path(__file__).resolve().parent.parent
_BACKEND_DIR = _SERVICE_DIR.parent
sys.path.insert(0, str(_BACKEND_DIR))
sys.path.insert(0, str(_SERVICE_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import server  # noqa: E402
from _asgi import call  # noqa: E402
from models import DiagnosisRequest, LeadCaptureRequest  # noqa: E402
from shared import input_checks  # noqa: E402
from shared.config import settings  # noqa: E402


class DomainTests(unittest.TestCase):
    def test_normal_addresses_are_accepted_exactly_as_typed(self):
        for value in ("example.com", "close.com", "https://www.Example.com/", "http://sub.example.co.uk/path?x=1",
                      "  example.com  ", "my-site.io", "xn--bcher-kva.example", "a.b.c.example.org", "example.com."):
            with self.subTest(value=value):
                self.assertEqual(input_checks.check_domain(value), value)

    def test_bad_addresses_get_the_plain_sentence(self):
        for value in ("", "   ", "localhost", "example", "http://", "exa mple.com", "example..com", "-bad.com", "bad-.com",
                      "1.2.3.4", "example.c", "example.123", "user@example.com", "example.com:8080", "ftp://example.com",
                      "javascript:alert(1)", "a" * 64 + ".com", "x." * 130 + "com", "exa\x00mple.com",
                      "http://" + "a" * 300 + ".com", "https://[::1]/", "münchen.de"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as caught:
                    input_checks.check_domain(value)
                self.assertEqual(str(caught.exception), input_checks.DOMAIN_MESSAGE)

    def test_a_non_text_value_is_refused(self):
        with self.assertRaises(ValueError):
            input_checks.check_domain(None)  # type: ignore[arg-type]


class CompanyNameTests(unittest.TestCase):
    def test_normal_names_are_accepted_as_typed(self):
        for value in ("Acme", "Acme, Inc.", "Close (CRM)", "Müller & Söhne", "A" * 100):
            with self.subTest(value=value):
                self.assertEqual(input_checks.check_company_name(value), value)

    def test_empty_long_or_control_character_names_are_refused(self):
        for value in ("", "   ", "A" * 101, "Acme\nInc", "Acme\x00"):
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError) as caught:
                    input_checks.check_company_name(value)
                self.assertEqual(str(caught.exception), input_checks.COMPANY_NAME_MESSAGE)


class EmailTests(unittest.TestCase):
    def test_normal_addresses_are_accepted(self):
        for value in ("a@example.com", "first.last+tag@sub.example.co.uk", "x@y.io"):
            with self.subTest(value=value):
                self.assertEqual(input_checks.check_email(value), value)

    def test_bad_addresses_are_refused(self):
        for value in ("", "plain", "a@", "@example.com", "a@example", "a b@example.com", "a@@example.com",
                      "a@example..com", "a@-example.com", "a@example.c", "a" * 65 + "@example.com",
                      "a@" + "b" * 250 + ".com", "a@exa\nmple.com"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as caught:
                    input_checks.check_email(value)
                self.assertEqual(str(caught.exception), input_checks.EMAIL_MESSAGE)


class MessageTextTests(unittest.TestCase):
    def test_the_sentences_follow_the_customer_text_rules(self):
        forbidden = "()[]{}|/–—-"
        internal = ("reliance", "presence", "gap", "coverage", "citation", "unknown", "layer", "method",
                    "version", "cache", "engine", "judgment", "beta", "confidence interval", "wilson")
        for message in (input_checks.DOMAIN_MESSAGE, input_checks.COMPANY_NAME_MESSAGE, input_checks.EMAIL_MESSAGE,
                        input_checks.GENERIC_MESSAGE):
            with self.subTest(message=message):
                self.assertFalse(any(character in message for character in forbidden))
                self.assertFalse(any(word in message.lower() for word in internal))


class ModelTests(unittest.TestCase):
    def test_a_good_request_is_kept_exactly_as_typed(self):
        request = DiagnosisRequest(domain="https://www.Close.com/", company_name="Close")
        self.assertEqual((request.domain, request.company_name), ("https://www.Close.com/", "Close"))

    def test_a_lead_needs_a_good_email_domain_and_name(self):
        good = dict(email="a@example.com", company_name="Acme", domain="acme.com", dimensions=[])
        self.assertEqual(LeadCaptureRequest(**good).email, "a@example.com")
        for field, bad in (("email", "nope"), ("domain", "localhost"), ("company_name", "")):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    LeadCaptureRequest(**{**good, field: bad})


class ApiTests(unittest.TestCase):
    def post(self, path: str, body: dict):
        return call(server.app, "POST", path, body)

    def test_a_bad_domain_gets_422_and_one_plain_sentence(self):
        status, _headers, body = self.post("/api/diagnose", {"domain": "localhost", "company_name": "Acme"})
        self.assertEqual(status, 422)
        self.assertEqual(body, {"detail": input_checks.DOMAIN_MESSAGE})

    def test_a_bad_company_name_gets_422(self):
        status, _headers, body = self.post("/api/diagnose", {"domain": "acme.com", "company_name": "x" * 101})
        self.assertEqual((status, body), (422, {"detail": input_checks.COMPANY_NAME_MESSAGE}))

    def test_a_missing_field_gets_422_with_a_general_sentence(self):
        status, _headers, body = self.post("/api/diagnose", {"domain": "acme.com"})
        self.assertEqual((status, body), (422, {"detail": input_checks.GENERIC_MESSAGE}))

    def test_a_bad_email_gets_422_and_nothing_is_stored(self):
        status, _headers, body = self.post(
            "/api/capture-lead", {"email": "nope", "company_name": "Acme", "domain": "acme.com", "dimensions": []})
        self.assertEqual((status, body), (422, {"detail": input_checks.EMAIL_MESSAGE}))


class CorsTests(unittest.TestCase):
    def test_the_origins_come_from_the_settings_and_fall_back_to_the_local_defaults(self):
        defaults = ("http://localhost:5173",)
        self.assertEqual(replace(settings, allowed_origins=None).cors_origins(defaults), ["http://localhost:5173"])
        self.assertEqual(replace(settings, allowed_origins=("https://app.example.com",)).cors_origins(defaults),
                         ["https://app.example.com"])

    def test_the_local_front_end_may_call_the_api_by_default(self):
        headers = {"origin": "http://localhost:5173", "access-control-request-method": "POST"}
        _status, response_headers, _body = call(server.app, "OPTIONS", "/api/diagnose", headers=headers)
        if settings.allowed_origins is None:
            self.assertEqual(response_headers.get("access-control-allow-origin"), "http://localhost:5173")

    def test_an_unknown_origin_is_not_allowed(self):
        headers = {"origin": "https://evil.example", "access-control-request-method": "POST"}
        _status, response_headers, _body = call(server.app, "OPTIONS", "/api/diagnose", headers=headers)
        self.assertNotIn("access-control-allow-origin", response_headers)


if __name__ == "__main__":
    unittest.main()
