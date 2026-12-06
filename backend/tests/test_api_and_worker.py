"""One api and one worker: the routes, the free diagnosis without the fact check, the agent cache in the database, the worker loop."""

import asyncio
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from agent import cache_store
from api import diagnose_routes
from api import main as api_main
from diagnosis import pipeline, result_cache
from diagnosis.models import DiagnosisResponse, DimensionScore
from shared.db.repositories import agent_results
from tests import _jobs
from tests._asgi import call
from tests._db import DatabaseTestCase
from worker import __main__ as worker_main

_BACKEND_DIR = Path(__file__).resolve().parent.parent
DOMAIN = "acme.com"


class RouteTests(unittest.TestCase):
    def test_the_one_app_has_every_route_and_no_decide_route(self):
        paths = {route.path for route in api_main.app.routes}
        self.assertTrue({"/api/diagnoses", "/api/diagnoses/{diagnosis_id}", "/api/capture-lead", "/api/technical-package", "/api/answer-capsules", "/api/health", "/api/health/queue"} <= paths)
        self.assertNotIn("/api/diagnose", paths)
        self.assertNotIn("/api/decide", paths)

    def test_health_answers_without_the_database(self):
        status, _, body = call(api_main.app, "GET", "/api/health")
        self.assertEqual((status, body), (200, {"status": "ok"}))

    def test_both_front_ends_may_call_the_api_in_development(self):
        for origin in ("http://localhost:5173", "http://localhost:5174"):
            _, headers, _ = call(api_main.app, "OPTIONS", "/api/diagnoses", headers={"Origin": origin, "Access-Control-Request-Method": "POST"})
            self.assertEqual(headers.get("access-control-allow-origin"), origin)

    def test_the_services_start_from_another_folder(self):
        code = "import api.main, worker.__main__; print('ok')"
        output = subprocess.run([sys.executable, "-c", code], cwd="/", env={"PYTHONPATH": str(_BACKEND_DIR), "PATH": "/usr/bin"}, capture_output=True, text=True, timeout=60)
        self.assertEqual(output.stdout.strip(), "ok", output.stderr[-300:])


def _score(name: str, answered: int | None = None) -> DimensionScore:
    details = {"per_query_results": [{"successful_runs": answered}]} if answered is not None else {}
    return DimensionScore(dimension=name, score=50, details=details)


class FreeDiagnosisWithoutFactCheckTests(DatabaseTestCase):
    def _run(self):
        def other(name):
            return lambda *args, **kwargs: _score(name)

        with patch.object(pipeline, "check_citation_visibility", lambda *a, **k: _score("citation_visibility", answered=15)), \
             patch.dict(pipeline.OWN_SITE_CHECKS, {"evidence": other("evidence_density"), "recency": other("content_recency"), "technical": other("technical_readability")}), \
             patch.object(pipeline, "check_topic_relevance", other("topic_relevance")), \
             patch.object(pipeline, "build_source_layers", lambda *a, **k: None):
            return DiagnosisResponse(**_jobs.diagnose({"company_name": "Acme", "domain": DOMAIN})["result"])

    def test_the_result_has_five_dimensions_and_no_fact_consistency(self):
        response = self._run()
        names = [d.dimension for d in response.dimensions]
        self.assertEqual(sorted(names), ["citation_visibility", "content_recency", "evidence_density", "technical_readability", "topic_relevance"])
        self.assertNotIn("fact_consistency", response.provenance["method_versions"])

    def test_the_free_diagnosis_does_not_import_the_fact_engine(self):
        for path in (("api", "diagnose_routes.py"), ("diagnosis", "pipeline.py")):
            source = _BACKEND_DIR.joinpath(*path).read_text(encoding="utf-8")
            self.assertNotIn("fact_engine", source)
            self.assertNotIn("check_fact_consistency", source)

    def test_an_older_stored_result_is_served_without_the_retired_dimension(self):
        old = {
            "company_name": "Acme", "domain": DOMAIN,
            "dimensions": [{"dimension": "fact_consistency", "score": 70}, {"dimension": "content_recency", "score": 60}],
            "provenance": {"method_versions": {"fact_consistency": "v4", "content_recency": "v1"}, "pages": {"fact_consistency": [{"url": "x"}]}},
        }
        result_cache.save_result(DOMAIN, old)

        cached = result_cache.get_cached_result(DOMAIN)
        self.assertEqual([d["dimension"] for d in cached["dimensions"]], ["content_recency"])
        self.assertEqual(cached["provenance"]["method_versions"], {"content_recency": "v1"})
        self.assertEqual(cached["provenance"]["pages"], {})
        self.assertEqual(result_cache.get_previous_scores(DOMAIN), {"content_recency": 60})


class AgentCacheTests(DatabaseTestCase):
    def test_an_answer_is_stored_in_the_database_and_served_while_fresh(self):
        saved = cache_store.save_cached("technical_package", DOMAIN, {"domain": DOMAIN, "json_ld": {}})
        self.assertEqual(cache_store.get_cached("technical_package", DOMAIN), saved)
        self.assertIsNone(cache_store.get_cached("answer_capsules", DOMAIN))  # another name, another cache
        self.assertIsNone(cache_store.get_cached("technical_package", "other.com"))

    def test_an_expired_answer_is_not_served_but_not_deleted(self):
        old = datetime.now(timezone.utc) - timedelta(hours=30)
        agent_results.add("technical_package", DOMAIN, {"x": 1}, timedelta(hours=24), created_at=old)
        self.assertIsNone(cache_store.get_cached("technical_package", DOMAIN))
        from tests.test_database import _count
        self.assertEqual(_count("agent_results"), 1)

    def test_the_newest_answer_wins(self):
        now = datetime.now(timezone.utc)
        agent_results.add("technical_package", DOMAIN, {"v": "old"}, timedelta(hours=24), created_at=now - timedelta(hours=2))
        agent_results.add("technical_package", DOMAIN, {"v": "new"}, timedelta(hours=24), created_at=now - timedelta(hours=1))
        self.assertEqual(cache_store.get_cached("technical_package", DOMAIN)["v"], "new")

    def test_the_route_serves_the_stored_answer_without_running_the_engine(self):
        from agent.models import TechnicalPackageRequest
        from api import agent_routes

        cache_store.save_cached("technical_package", DOMAIN, {"domain": DOMAIN, "company_name": "Acme", "json_ld": {}, "llms_txt": {}, "robots_txt": {}})
        with patch.object(agent_routes, "generate_technical_package", side_effect=AssertionError("must not run")), patch.object(agent_routes, "_workspace_exists", return_value=True):
            response = asyncio.run(agent_routes.technical_package(TechnicalPackageRequest(domain=DOMAIN, company_name="Acme"), workspace_id=1))
        self.assertEqual(response.domain, DOMAIN)

    def test_a_database_that_is_down_answers_503(self):
        from shared.db import session as db_session
        from tests._db import test_database_url

        self.addCleanup(db_session.set_database_url, test_database_url())
        db_session.set_database_url("postgresql+psycopg://u:p@127.0.0.1:1/geora_test")
        status, _, body = call(api_main.app, "POST", "/api/technical-package", {"domain": DOMAIN, "company_name": "Acme"})
        self.assertEqual(status, 503)


class WorkerTests(unittest.TestCase):
    def test_the_loop_runs_and_stops_when_asked(self):
        stop = threading.Event()
        rounds = []
        thread = threading.Thread(target=lambda: rounds.append(worker_main.run(stop, poll_seconds=0.01)))
        thread.start()
        time.sleep(0.1)
        stop.set()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertGreaterEqual(rounds[0], 2)

    def test_the_worker_process_exits_cleanly_on_sigterm(self):
        process = subprocess.Popen([sys.executable, "-m", "worker"], cwd=_BACKEND_DIR, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(1.5)
            self.assertIsNone(process.poll(), "the worker stopped by itself")
            process.terminate()
            self.assertEqual(process.wait(timeout=10), 0)
        finally:
            if process.poll() is None:
                process.kill()


if __name__ == "__main__":
    unittest.main()
