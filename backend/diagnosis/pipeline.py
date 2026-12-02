"""
The steps of one free diagnosis, run by the worker (worker/runner.py).

A job runs these steps in order. The output of each finished step is stored in diagnosis_job_steps before
the next one starts, so a job that starts again after a crash skips them and does not pay for them twice:

  answers      ask AI the customer questions            (the paid answers; 0 to 40 percent)
  cited_pages  read the pages AI pointed to             (40 to 85 percent)
  own_site     four checks of the company's own website (85 to 99 percent), each stored on its own
  save         put the result together and store it     (100 percent)

This module holds no scoring logic. That stays in diagnosis/engines/. It only orders the steps, stores their
output and reports progress.
"""

import hashlib
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from diagnosis import normal_range, progress, source_layers
from diagnosis.competitors import compare_competitors
from diagnosis.engines import citation_engine
from diagnosis.engines._question_sets import normalize_domain
from diagnosis.engines.citation_engine import check_citation_visibility
from diagnosis.engines.evidence_engine import check_evidence_density
from diagnosis.engines.recency_engine import check_recency
from diagnosis.engines.relevance_engine import check_topic_relevance
from diagnosis.engines.technical_engine import check_technical_readability
from diagnosis.models import DimensionScore
from diagnosis.provenance import METHOD_VERSIONS, build_provenance
from diagnosis.result_cache import (
    get_previous_citation_interval,
    get_previous_provenance,
    get_previous_scores,
    save_result,
)
from diagnosis.site_readiness import build_site_readiness
from diagnosis.source_bars import build_source_bars
from diagnosis.source_layers import build_source_layers
from shared import outbound_http, providers
from shared.config import ANSWER_ENGINE_METHODS, settings
from shared.db.repositories import jobs, results

logger = logging.getLogger(__name__)

# Sentences shown to the person waiting. They follow the customer text rules in CLAUDE.md.
REASON_NOT_ENOUGH_ANSWERS = "AI search tools did not answer enough of our questions this time. Please try again in a few minutes."
REASON_NO_QUESTIONS = "We could not get the questions ready for this website. Please try again in a few minutes."
REASON_SERVICE_REFUSED = "One of the services we rely on is not available right now. Please try again later."
REASON_WAITING_FOR_REVIEW = (
    "We are preparing questions for your kind of product. Leave your email and we will send your result within 2 working days."
)
REASON_TOO_MANY_TRIES = "The check did not finish. Please try again in a few minutes."

OWN_SITE_CHECKS = {
    "evidence": check_evidence_density,
    "recency": check_recency,
    "technical": check_technical_readability,
}


class JobFailed(Exception):
    """The job cannot succeed and must not be tried again. `reason` is one plain sentence for the customer."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Stopping(Exception):
    """The worker was asked to stop. The job goes back to the queue with its stored steps."""


def job_key(company_name: str, domain: str) -> str:
    """
    One key for the same request: the same company and domain under the same method versions. A change in any
    method version makes a new key, so an old result is never handed to a new method. Competitors are not part
    of it (see competitors.py). The version of the question set is only known after the company is sorted into a
    category, so the method version of the question sets stands in for it.
    """
    material = {
        "company": " ".join(company_name.lower().split()),
        "domain": normalize_domain(domain),
        "methods": METHOD_VERSIONS,
        "question_set_method": citation_engine.QUESTION_SET_METHOD_VERSION,
        # Answers of different engines are never mixed.
        "answer_engine": settings.answer_engine,
        "answer_engine_method": ANSWER_ENGINE_METHODS[settings.answer_engine],
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def comparison(company_name: str, domain: str, competitors: list[dict], result: dict) -> dict | None:
    """The competitor comparison for `result`'s stored answers. It never takes the diagnosis down."""
    if not competitors:
        return None
    citation = next((d for d in result.get("dimensions") or [] if d.get("dimension") == "citation_visibility"), None)
    if not citation:
        return None
    try:
        return compare_competitors(company_name, domain, competitors, citation.get("details") or {})
    except Exception:
        logger.exception("Competitor comparison failed for %s", domain)
        return None


def answered_count(citation: dict) -> int | None:
    """How many of the questions asked got an answer. None when no questions were asked at all."""
    runs = (citation.get("details") or {}).get("per_query_results")
    if not runs:
        return None
    return sum(entry.get("successful_runs", 0) for entry in runs)


def run(job: jobs.Job, worker_id: str, stop: threading.Event) -> None:
    """
    Run `job` from its first step that has no stored output, to the end. Raises JobFailed for a job that cannot
    succeed, providers.ProviderAuthError when a provider refused our key, Stopping when `stop` is set between
    steps, and jobs.LostJob when this worker no longer owns the job. Any other error is a step that may be tried again.
    """
    run_id = outbound_http.set_run_id(job.id)
    stored = jobs.load_steps(job.id)
    logger.info("Diagnosis %s: started for %s, %s steps already stored", job.id, job.domain, len(stored))

    def move(step: str, done: int, total: int) -> None:
        jobs.set_progress(job.id, worker_id, step, progress.STEP_TEXT[step], progress.percent(step, done, total))

    def after_step(name: str, output: dict | None = None) -> None:
        """Stop the job when a provider refused our key, store the output, and give way to a stop request."""
        refused = providers.take_auth_failure(run_id)
        if refused is not None:
            logger.error("Diagnosis %s: stopped, the %s key was refused (HTTP %s)", job.id, refused.provider, refused.status_code)
            raise refused
        if output is not None:
            jobs.save_step(job.id, name, output)
            stored[name] = output
        logger.info("Diagnosis %s: step %s finished", job.id, name)

    def give_way() -> None:
        if stop.is_set():
            raise Stopping()

    # 1. The answers.
    if "answers" not in stored:
        move("answers", 0, 1)
        with progress.reporting(lambda done, total: move("answers", done, total)):
            citation = check_citation_visibility(job.company_name, job.domain).model_dump()
        after_step("answers")
        answered = answered_count(citation)
        if answered is None:
            raise JobFailed(REASON_NO_QUESTIONS)
        if answered < settings.min_successful_answers:
            # No more paid calls, nothing is stored for the customer and nothing is cached.
            logger.error("Diagnosis %s: only %s answers came back, at least %s needed", job.id, answered, settings.min_successful_answers)
            raise JobFailed(REASON_NOT_ENOUGH_ANSWERS)
        after_step("answers", citation)
    citation = stored["answers"]
    give_way()

    # 2. The pages AI pointed to.
    if "cited_pages" not in stored:
        move("cited_pages", 0, 1)
        with progress.reporting(lambda done, total: move("cited_pages", done, total)):
            try:
                layers = build_source_layers(job.company_name, job.domain, citation["details"])
            except providers.ProviderAuthError:
                raise
            except Exception:
                # The layered view must never take the diagnosis down, so a failure just leaves it out.
                logger.exception("Diagnosis %s: source layer analysis failed", job.id)
                layers = None
        after_step("cited_pages", {"layers": layers})
    layers = stored["cited_pages"]["layers"]
    give_way()

    # 3. The company's own website, four checks that are independent of each other.
    names = [*OWN_SITE_CHECKS, "relevance"]
    pending = [name for name in names if name not in stored]
    if pending:
        done = len(names) - len(pending)
        move("own_site", done, len(names))
        checks = {
            **{name: (lambda f=function: f(job.domain)) for name, function in OWN_SITE_CHECKS.items()},
            "relevance": lambda: check_topic_relevance(job.domain, DimensionScore(**citation)),
        }
        with ThreadPoolExecutor(max_workers=len(pending)) as executor:
            futures = {executor.submit(outbound_http.run_in_context(checks[name])): name for name in pending}
            failure = None
            for future in as_completed(futures):
                name = futures[future]
                try:
                    output = future.result().model_dump()
                except Exception as error:
                    # The others still finish and are stored, so a retry only repeats what failed.
                    failure = failure or error
                    logger.error("Diagnosis %s: step %s failed (%s)", job.id, name, type(error).__name__)
                    continue
                after_step(name, output)
                done += 1
                move("own_site", done, len(names))
            if failure is not None:
                raise failure

    give_way()

    # 4. Put the result together and store it. Storing is safe to repeat: the diagnosis id is the job id.
    jobs.set_progress(job.id, worker_id, "saving", progress.STEP_TEXT["saving"], 99)
    if not results.has_diagnosis(job.id):
        dimensions = [citation, stored["relevance"], stored["evidence"], stored["recency"], stored["technical"]]
        competitors = job.competitors
        result = {
            "company_name": job.company_name,
            "domain": job.domain,
            "dimensions": dimensions,
            "answer_engine": settings.answer_engine,
            "answer_engine_method": ANSWER_ENGINE_METHODS[settings.answer_engine],
            "source_layers": layers,
            "source_bars": build_source_bars(layers),
            "site_readiness": build_site_readiness(dimensions, job.domain),
            "competitors": competitors or None,
            "competitor_comparison": comparison(job.company_name, job.domain, competitors, {"dimensions": dimensions}),
            "normal_range": normal_range.for_citation(citation),
            "provenance": build_provenance(dimensions),
            # What this domain scored last time, taken before the new result is stored.
            "previous_scores": get_previous_scores(job.domain),
            "previous_provenance": get_previous_provenance(job.domain),
            "previous_citation_interval": get_previous_citation_interval(job.domain),
        }
        save_result(job.domain, result, job.id)
    jobs.finish(job.id, worker_id)
    logger.info("Diagnosis %s: done", job.id)
