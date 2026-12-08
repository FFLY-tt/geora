"""
Reports for companies that did not ask for them (the page "Prospects" of /admin) and the share link that opens one.

The team pastes websites and picks the kind of product of each one. Nothing is spent before the person has seen the cost and said yes.
Every site is then diagnosed exactly like a visitor of the free page is: the same worker, the same questions of the kind of product, the same
method. The only differences are who pays (the prospect budget, not the free budget and not the places of an IP) and the share link made for each result.

The link opens the one result page of the free diagnosis with a token added. A link works until it expires or the team closes it. Every open of a
working link is counted with its first and last time, and nothing about the person.

Admin routes: only owners (api/main.py adds the check). Public route: GET /api/reports/{token}.
"""

import asyncio
import logging
import re
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from api.admin_text import AdminRoute
from api.auth import ActingPerson, Person
from api.diagnose_routes import _shape
from diagnosis.competitors import MAX_COMPETITORS
from diagnosis.engines._question_sets import get_company_assignment, normalize_domain
from diagnosis.pipeline import job_key
from diagnosis.result_cache import get_cached_result_with_id, get_result_by_diagnosis_id
from shared.config import settings
from shared.db.repositories import categories, competitor_lists, jobs, prospects, question_sets, usage
from shared.db.session import session_scope
from shared.input_checks import check_domain

logger = logging.getLogger(__name__)

admin_router = APIRouter(prefix="/api/admin/prospects", route_class=AdminRoute)
public_router = APIRouter()

MAX_ROWS = 50
MAX_LIST_ROWS = 100
NOT_READY = "Some lines are not correct. Please check the list first."
NO_ROWS = "Please paste at least one website."
TOO_MANY = "Please paste at most 50 websites at a time."
COST_CHANGED = "The cost changed. Please look at it again before you start."
DAILY_BUDGET = "The limit for these reports for today is reached. Please try again tomorrow."
NO_REPORT = "We could not find this report."

# The words of a line that cannot be used. The page of /admin turns each code into Chinese, so no English sentence reaches the owner.
BAD_ADDRESS, UNKNOWN_KIND, REPEATED = "bad_address", "unknown_kind", "repeated"
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,100}$")
_DIAGNOSIS_ID = re.compile(r"^[0-9a-f-]{36}$")


class Row(BaseModel):
    # One line the person pasted: the website, and optionally the company name after a comma ("acme.com, Acme Inc").
    line: str = Field(..., max_length=300)
    category_id: str = Field(..., max_length=200)


class RowsBody(BaseModel):
    rows: list[Row] = Field(default_factory=list)


class StartBody(RowsBody):
    # The total the person saw and agreed to. The server counts again and refuses when the real cost is higher.
    confirmed_usd: float = Field(..., ge=0, le=1000)


def _company_from(domain: str) -> str:
    """"acme-tools.com" becomes "Acme Tools": the name used when the line gives none."""
    labels = [label for label in domain.split(".") if label]
    name = labels[-2] if len(labels) >= 2 else (labels[0] if labels else domain)
    return " ".join(part.capitalize() for part in name.replace("_", "-").split("-") if part) or domain


def _ready_categories() -> dict[str, str]:
    """{category_id: name} of the kinds of product that have an approved, locked set of questions."""
    found = {}
    for category in question_sets.list_categories():
        active, _draft = question_sets.has_active_or_draft(category["category_id"])
        if active:
            found[category["category_id"]] = category["category_name"]
    return found


def parse_rows(rows: list[Row], ready: dict[str, str]) -> list[dict]:
    """
    One entry per line: {line, domain, company_name, category_id, problem}. `problem` is a code, or None for a line that can be used. A
    website that is repeated in the list is only used the first time.
    """
    parsed, seen = [], set()
    for row in rows:
        address, _, name = row.line.partition(",")
        entry = {"line": row.line.strip(), "domain": "", "company_name": "", "category_id": row.category_id, "problem": None}
        try:
            entry["domain"] = normalize_domain(check_domain(address.strip()))
        except ValueError:  # the check raises with a sentence for visitors; here only the fact counts
            entry["problem"] = BAD_ADDRESS
            parsed.append(entry)
            continue
        entry["company_name"] = " ".join(name.split())[:100] or _company_from(entry["domain"])
        if row.category_id not in ready:
            entry["problem"] = UNKNOWN_KIND
        elif entry["domain"] in seen:
            entry["problem"] = REPEATED
        seen.add(entry["domain"])
        parsed.append(entry)
    return parsed


def _competitors_of(category_id: str) -> list[dict]:
    """The competitors a person approved for the kind of product, up to the number the page may show. None when the list was not approved."""
    try:
        names = competitor_lists.approved_names(category_id)
    except competitor_lists.NotApproved:
        return []
    return [{"name": name, "domain": ""} for name in names[:MAX_COMPETITORS]]


def _price_rows(parsed: list[dict]) -> list[dict]:
    """Add to each usable line whether its result is already stored (no cost) or a new diagnosis is needed."""
    for entry in parsed:
        entry["reused"] = False
        if entry["problem"] is None:
            entry["reused"] = get_cached_result_with_id(entry["domain"]) is not None
    return parsed


def _estimate(parsed: list[dict]) -> dict:
    """What the new diagnoses of the list cost: the average real cost of the last diagnoses (0.20 dollars when there are none) times the new ones."""
    average = usage.average_diagnosis_cost()
    new = [e for e in parsed if e["problem"] is None and not e["reused"]]
    total = (average * len(new)).quantize(Decimal("0.01"))
    return {"new": len(new), "reused": sum(1 for e in parsed if e["problem"] is None and e["reused"]), "each_usd": float(average.quantize(Decimal("0.01"))), "total_usd": float(total)}


@admin_router.get("/kinds")
async def kinds() -> dict:
    """The kinds of product the team may pick: only those with an approved, locked set of questions."""
    ready = await asyncio.to_thread(_ready_categories)
    return {"kinds": [{"category_id": cid, "name": name} for cid, name in sorted(ready.items(), key=lambda item: item[1].lower())]}


@admin_router.post("/estimate")
async def estimate(body: RowsBody) -> dict:
    """Check the list and say what it would cost. Nothing is queued and nothing is spent."""
    if len(body.rows) > MAX_ROWS:
        raise HTTPException(status_code=422, detail=TOO_MANY)
    ready = await asyncio.to_thread(_ready_categories)
    parsed = await asyncio.to_thread(lambda: _price_rows(parse_rows(body.rows, ready)))
    return {
        "rows": [{"line": e["line"], "domain": e["domain"], "company_name": e["company_name"], "problem": e["problem"], "reused": e["reused"]} for e in parsed],
        **await asyncio.to_thread(_estimate, parsed),
    }


def _start_one(entry: dict, person: Person, ready: dict[str, str]) -> dict:
    """Queue one site (or reuse its stored result) and make its report. Safe to repeat: the same site gives the same report and link."""
    domain, name = entry["domain"], entry["company_name"]
    # The kind of product is the one the person picked, unless the site was sorted before: a sorting is never changed (the same ruler for everyone).
    if get_company_assignment(domain) is None:
        categories.add_assignment(domain, {"category_id": entry["category_id"], "company_name": name, "source": "prospect_page", "assigned_on": datetime.now(timezone.utc).date().isoformat()})
    assignment = get_company_assignment(domain) or {}
    category_id = assignment.get("category_id") or entry["category_id"]
    found = get_cached_result_with_id(domain)
    if found is not None:
        diagnosis_id = found[0]
    else:
        engine = settings.answer_engine
        limit = settings.gemini_max_diagnoses_per_day if engine == "vertex_gemini" else None
        try:
            job, created = jobs.enqueue(job_key(name, domain), name, domain, _competitors_of(category_id), engine, limit, source="prospect")
        except jobs.DailyLimitReached as error:
            logger.warning("Prospect %s refused: %s", domain, error)
            return {"domain": domain, "company_name": name, "problem": "limit_today"}
        diagnosis_id = job.id
        logger.info("Diagnosis %s: %s for the prospect %s", job.id, "queued" if created else "joined", domain)
    report, created = prospects.create_or_get(name, domain, category_id, diagnosis_id, person.name, settings.prospect_link_days)
    logger.info("Diagnosis %s: report %s %s for %s by %s", diagnosis_id, report["id"], "made" if created else "kept", domain, person.name)
    return {"domain": domain, "company_name": name, "problem": None, "report_id": report["id"]}


def _start(body: StartBody, person: Person) -> dict:
    # One lock for the whole check and queue, held by this connection until the end: two starts at the same moment cannot both pass the budget.
    with session_scope() as session:
        session.execute(text("SELECT pg_advisory_xact_lock(hashtext('prospect_budget'))"))
        return _start_locked(body, person)


def _start_locked(body: StartBody, person: Person) -> dict:
    ready = _ready_categories()
    if len(body.rows) > MAX_ROWS:
        raise HTTPException(status_code=422, detail=TOO_MANY)
    parsed = _price_rows(parse_rows(body.rows, ready))
    if not parsed:
        raise HTTPException(status_code=422, detail=NO_ROWS)
    if any(e["problem"] in (BAD_ADDRESS, UNKNOWN_KIND) for e in parsed):
        raise HTTPException(status_code=422, detail=NOT_READY)
    usable = [e for e in parsed if e["problem"] is None]
    cost = _estimate(parsed)
    if cost["total_usd"] > body.confirmed_usd + 0.005:
        raise HTTPException(status_code=409, detail=COST_CHANGED)
    spent = usage.free_spend_today(source="prospect") + usage.in_flight_estimate("prospect")
    if spent + Decimal(str(cost["total_usd"])) > Decimal(str(settings.prospect_daily_budget_usd)):
        logger.warning("Prospect batch refused: %s dollars today and %s more would pass the limit of %s", spent, cost["total_usd"], settings.prospect_daily_budget_usd)
        raise HTTPException(status_code=429, detail=DAILY_BUDGET)
    results = [_start_one(entry, person, ready) for entry in usable]
    return {"rows": results, **cost}


@admin_router.post("")
async def start(body: StartBody, person: Person = ActingPerson) -> dict:
    """Queue the list. The person saw the cost and confirmed it: a higher real cost is refused, and so is a list that passes the day's budget."""
    return await asyncio.to_thread(_start, body, person)


def _headline(result: dict | None) -> dict:
    """The numbers of one sentence: how often AI mentioned the company, and how many of the competitors it mentioned. Counted from the stored result."""
    citation = next((d for d in (result or {}).get("dimensions") or [] if isinstance(d, dict) and d.get("dimension") == "citation_visibility"), None)
    details = (citation or {}).get("details") or {}
    mentions, total = details.get("mentions"), details.get("total")
    out = {"mentions": mentions, "total": total, "competitors": None, "competitors_mentioned": None}
    entries = ((result or {}).get("competitor_comparison") or {}).get("entries") or []
    others = [e for e in entries if not e.get("is_you")]
    if others:
        out["competitors"] = len(others)
        out["competitors_mentioned"] = sum(1 for e in others if (e.get("mentions") or 0) > 0)
    return out


def _state(report: dict) -> dict:
    """Where the diagnosis behind a report is: done (with the numbers), still running, or failed."""
    result = get_result_by_diagnosis_id(report["diagnosis_id"])
    if result is not None:
        return {"status": "done", **_headline(result)}
    job = jobs.get(report["diagnosis_id"])
    if job is None:
        return {"status": "failed"}
    return {"status": job.status}


def _row_of(report: dict) -> dict:
    working = prospects.is_working(report)
    state = _state(report)
    return {
        "id": report["id"], "company_name": report["company_name"], "domain": report["domain"], "category_id": report["category_id"],
        **state,
        # Only the part after the origin: the page of /admin adds its own address in front, so the link opens on the same site.
        "link": f"/?d={report['diagnosis_id']}&t={report['token']}",
        # A link to a diagnosis that failed shows nothing to the visitor, so it is not called working.
        "link_status": "failed" if state["status"] == "failed" else ("working" if working else ("closed" if report["closed_at"] is not None else "expired")),
        "created_at": report["created_at"].isoformat(), "expires_at": report["expires_at"].isoformat(),
        "open_count": report["open_count"],
        "first_opened_at": report["first_opened_at"].isoformat() if report["first_opened_at"] else None,
        "last_opened_at": report["last_opened_at"].isoformat() if report["last_opened_at"] else None,
    }


@admin_router.get("")
async def list_reports() -> dict:
    reports = await asyncio.to_thread(prospects.list_reports, MAX_LIST_ROWS)
    rows = await asyncio.to_thread(lambda: [_row_of(r) for r in reports])
    spent = await asyncio.to_thread(lambda: usage.free_spend_today(source="prospect") + usage.in_flight_estimate("prospect"))
    return {"rows": rows, "spent_today_usd": float(spent.quantize(Decimal("0.01"))), "daily_budget_usd": settings.prospect_daily_budget_usd}


@admin_router.post("/{report_id}/close")
async def close_report(report_id: int) -> dict:
    """Close a link at once. Closing twice changes nothing."""
    report = await asyncio.to_thread(prospects.close, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail=NO_REPORT)
    logger.info("Diagnosis %s: the link of report %s was closed", report["diagnosis_id"], report_id)
    return await asyncio.to_thread(_row_of, report)


@public_router.get("/api/reports/{token}")
async def read_report(token: str, d: str = "") -> dict:
    """
    The result page of a share link. A link that is closed, expired, wrong or unknown all answer the same "expired", so nobody learns which
    tokens exist. A working link whose diagnosis is not finished answers "preparing" and is not counted. A working link with a finished
    diagnosis is counted as one open and answers with the result: the same body of the free result page, with the name the report is for.
    """
    gone = {"status": "expired", "contact_url": settings.contact_target()}
    if not _TOKEN.match(token) or not _DIAGNOSIS_ID.match(d):
        return gone
    report = await asyncio.to_thread(prospects.get_by_token, token)
    if report is None or report["diagnosis_id"] != d or not prospects.is_working(report):
        return gone
    entry = await asyncio.to_thread(get_result_by_diagnosis_id, d)
    if entry is None:
        job = await asyncio.to_thread(jobs.get, d)
        if job is not None and job.status in ("queued", "running", "waiting_review"):
            return {"status": "preparing", "company_name": report["company_name"], "contact_url": settings.contact_target()}
        return gone
    counted = await asyncio.to_thread(prospects.record_open, token)
    if counted is None:  # closed between the two reads
        return gone
    # The stored result is shown as it is, with the competitors it was made with. A prospect has no form to run a fresh check from.
    shaped = await asyncio.to_thread(lambda: _shape({**entry, "fresh_until": None}, d))
    logger.info("Diagnosis %s: report %s opened, %s times so far", d, counted["id"], counted["open_count"])
    return {"status": "ready", "company_name": report["company_name"], "contact_url": settings.contact_target(), "result": shaped}
