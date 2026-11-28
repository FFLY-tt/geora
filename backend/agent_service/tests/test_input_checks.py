"""Tests that agent_service refuses a bad website address or company name before any request leaves the server."""

import sys
import unittest
from pathlib import Path

_SERVICE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_SERVICE_DIR.parent))
sys.path.insert(0, str(_SERVICE_DIR))

import server  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from models import AnswerCapsuleRequest, TechnicalPackageRequest  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from shared import input_checks  # noqa: E402


class AgentInputTests(unittest.TestCase):
    def test_good_input_is_kept_as_typed(self):
        request = TechnicalPackageRequest(domain="https://www.Acme.com/", company_name="Acme")
        self.assertEqual((request.domain, request.company_name), ("https://www.Acme.com/", "Acme"))
        self.assertEqual(AnswerCapsuleRequest(domain="acme.com", company_name="Acme").questions, None)

    def test_a_bad_domain_or_name_is_refused_by_both_requests(self):
        for model in (TechnicalPackageRequest, AnswerCapsuleRequest):
            for values in ({"domain": "localhost", "company_name": "Acme"}, {"domain": "10.0.0.1", "company_name": "Acme"},
                           {"domain": "acme.com", "company_name": ""}, {"domain": "acme.com", "company_name": "x" * 101}):
                with self.subTest(model=model.__name__, values=values):
                    with self.assertRaises(ValidationError):
                        model(**values)

    def test_the_server_answers_422_with_one_plain_sentence(self):
        self.assertIn(RequestValidationError, server.app.exception_handlers)
        try:
            TechnicalPackageRequest(domain="localhost", company_name="Acme")
        except ValidationError as error:
            wrapped = RequestValidationError(error.errors())
            self.assertEqual(input_checks.plain_message(wrapped), input_checks.DOMAIN_MESSAGE)

    def test_the_origins_come_from_the_settings(self):
        origins = [m.kwargs["allow_origins"] for m in server.app.user_middleware if "allow_origins" in m.kwargs]
        self.assertEqual(len(origins), 1)
        self.assertTrue(all(origin.startswith("http") for origin in origins[0]))


if __name__ == "__main__":
    unittest.main()
