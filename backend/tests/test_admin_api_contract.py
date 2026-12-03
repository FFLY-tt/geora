"""
The admin page and the api must agree on every request. Each call in frontend/diagnose/src/admin/api.js
(method and path template) must match a route of the real FastAPI app. A call with no route fails the test.
"""

import re
import unittest
from pathlib import Path

from api import main as api_main

API_JS = Path(__file__).resolve().parents[2] / "frontend" / "diagnose" / "src" / "admin" / "api.js"
# The path ends where something other than text or a plain `${name}` starts (the one case is a query built with a condition).
CALL = re.compile(r"call\(\s*token\s*,\s*'(GET|POST|PUT|PATCH|DELETE)'\s*,\s*[`']((?:[^`'$]|\$\{[^}`]*\})*)")


def _shape(path: str) -> str:
    """One comparable form: no query string, every parameter (`{name}` or `${...}`) as `{}`."""
    path = path.split("?", 1)[0]
    path = re.sub(r"\$\{[^}]*\}", "{}", path)
    return re.sub(r"\{[^}]*\}", "{}", path)


def frontend_calls() -> set[tuple[str, str]]:
    source = API_JS.read_text(encoding="utf-8")
    return {(method, _shape("/api/admin" + path)) for method, path in CALL.findall(source)}


def backend_routes() -> set[tuple[str, str]]:
    found = set()
    for route in api_main.app.routes:
        for method in getattr(route, "methods", None) or ():
            found.add((method, _shape(route.path)))
    return found


class AdminApiContractTest(unittest.TestCase):
    def test_the_page_makes_calls(self):
        # Guards the extraction itself: an empty set would make the real test pass for nothing.
        self.assertGreater(len(frontend_calls()), 30)

    def test_every_call_of_the_admin_page_has_a_route(self):
        routes = backend_routes()
        missing = sorted(call for call in frontend_calls() if call not in routes)
        self.assertEqual(missing, [], "The admin page calls these, but the api has no such route")

    def test_the_old_fact_path_is_gone(self):
        self.assertNotIn(("GET", "/api/workspaces/{}/facts"), backend_routes())
        self.assertIn(("GET", "/api/admin/workspaces/{}/facts"), backend_routes())


if __name__ == "__main__":
    unittest.main()
