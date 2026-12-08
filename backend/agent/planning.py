"""
Task planning: turns one saved diagnosis into a list of proposed tasks. Plain rules, no model call, so the same diagnosis
always gives the same list and planning costs nothing (R4).

Each task has a type that is the name of the skill that will do it (the skills are written later), a title, the reason
with the numbers and addresses from the diagnosis, the expected effect in one sentence, a cost estimate and a priority.
A gap for which no task type exists makes no task and is listed under `unhandled` with the reason.

Rules, first version:
  Your own website  AI used fewer than OWN_SITE_MIN_PAGES pages of it, or one readiness check is below READINESS_OK
                    -> one "pages-for-ai" task, and up to 3 "comparison-page" tasks, one for each competitor that
                    appears in the answers (the competitors the person named first, then the other companies whose
                    product pages AI cited most).
  Best tools lists  each page AI cited that does not mention the company, most cited first, at most 5 -> "list-inclusion".
  Guides and articles  the same, at most 3 -> "article-inclusion".
  Review sites and news / Community discussions  the same, at most 3 each -> "review-site-profile" / "community-answer-draft".
  Easy for AI to read below READINESS_OK -> "ai-readability-fix".

Priority = round(BASE_PRIORITY[type] * (0.5 + 0.5 * strength)), a whole number from BASE/2 to BASE, where `strength` is
between 0 and 1: for a page or a competitor min(1, citations / 5), for a readiness task (READINESS_OK - score) / READINESS_OK.
Tasks are sorted by priority, highest first, then by type and title, so the order never changes.
"""

from dataclasses import dataclass, field

from diagnosis.source_layers import normalize_citation_url
from shared.config import settings

METHOD_VERSION = "v1"
READINESS_OK = 70
OWN_SITE_MIN_PAGES = 3
MAX_PER_TYPE = {"list-inclusion": 5, "article-inclusion": 3, "review-site-profile": 3, "community-answer-draft": 3, "comparison-page": 3}

BASE_PRIORITY = {
    "list-inclusion": 90, "pages-for-ai": 85, "ai-readability-fix": 80, "article-inclusion": 75,
    "review-site-profile": 70, "comparison-page": 65, "community-answer-draft": 50,
}
# The line of work each task type belongs to. A line is open to customers when it is in ENABLED_WORK_LINES (shared/config.py).
LINE_OF = {
    "pages-for-ai": "content", "comparison-page": "content", "ai-readability-fix": "technical",
    "list-inclusion": "links", "article-inclusion": "links", "review-site-profile": "links", "community-answer-draft": "links",
}


def line_is_open(kind: str) -> bool:
    """True when the line of work of this task type is open. A type with no line is treated as not open."""
    return LINE_OF.get(kind) in settings.enabled_work_lines


# Estimates in US dollars of the model cost to do one task of the type. They are guesses until real task costs are
# recorded in api_call_log, and every task says so.
COST_ESTIMATE_USD = {
    "list-inclusion": 0.40, "article-inclusion": 0.40, "review-site-profile": 0.25, "community-answer-draft": 0.10,
    "pages-for-ai": 0.30, "comparison-page": 0.30, "ai-readability-fix": 0.05,
}
EXPECTED_EFFECT = {
    "list-inclusion": "A best tools list that AI already cites would name you, so AI has a source that mentions you.",
    "article-inclusion": "A guide that AI already cites would name you, so AI has a source that mentions you.",
    "review-site-profile": "A complete profile on a review site that AI cites gives AI facts about you to quote.",
    "community-answer-draft": "A helpful answer in a discussion that AI reads puts your name next to the question buyers ask.",
    "pages-for-ai": "Pages that answer the buyer questions with real numbers give AI something of yours to quote.",
    "comparison-page": "A fair comparison page gives AI your side when a buyer asks about you and this competitor.",
    "ai-readability-fix": "A site AI can read without trouble is more likely to be quoted.",
}
PRIORITY_FORMULA = "priority = round(BASE[type] * (0.5 + 0.5 * strength)); strength = min(1, citations / 5) for a page or a competitor, (70 - score) / 70 for a readiness check"

# The kinds of page of the diagnosis and the task type each one leads to.
PAGE_RULES = (
    ("lists", "list-inclusion", "Best tools lists", "a list"),
    ("guides", "article-inclusion", "Guides and articles", "a guide"),
    ("review_media", "review-site-profile", "Review sites and news", "a review or news page"),
    ("community", "community-answer-draft", "Community discussions", "a discussion"),
)


@dataclass(frozen=True)
class PlannedTask:
    kind: str
    title: str
    reason: str
    expected_effect: str
    cost_estimate_usd: float
    priority: int
    strength: float
    key: str
    evidence: dict = field(default_factory=dict)
    # What the writer needs to write a page that is not generic (all plain facts from the saved diagnosis).
    main_question: str = ""
    pages: tuple[str, ...] = ()
    page_titles: dict = field(default_factory=dict)
    buyer_questions: tuple[str, ...] = ()

    def content(self) -> dict:
        extra = {}
        if self.main_question:
            extra["main_question"] = self.main_question
        if self.pages:
            extra["pages"] = list(self.pages)
            extra["page_titles"] = dict(self.page_titles)
        if self.buyer_questions:
            extra["buyer_questions"] = list(self.buyer_questions)
        return {
            **extra,
            "reason": self.reason, "expected_effect": self.expected_effect,
            "cost_estimate_usd": self.cost_estimate_usd, "cost_is_estimate": True,
            "priority": self.priority, "priority_formula": PRIORITY_FORMULA, "strength": self.strength,
            "evidence": self.evidence, "planning_method": METHOD_VERSION,
        }


@dataclass(frozen=True)
class Plan:
    tasks: list[PlannedTask]
    unhandled: list[dict]


def _priority(kind: str, strength: float) -> int:
    return round(BASE_PRIORITY[kind] * (0.5 + 0.5 * strength))


def _task(diagnosis_id: str, kind: str, target: str, title: str, reason: str, strength: float, evidence: dict, **extra) -> PlannedTask:
    strength = round(min(1.0, max(0.0, strength)), 4)
    return PlannedTask(
        kind=kind, title=title, reason=reason, expected_effect=EXPECTED_EFFECT[kind], cost_estimate_usd=COST_ESTIMATE_USD[kind],
        priority=_priority(kind, strength), strength=strength, key=f"{diagnosis_id}:{kind}:{target}", evidence=evidence, **extra,
    )


def _layer(result: dict, name: str) -> dict:
    return next((l for l in (result.get("source_layers") or {}).get("layers") or [] if l.get("layer") == name), {})


def _missing_pages(layer: dict) -> list[dict]:
    """Pages we opened that do not mention the company, one per address with their uses added up, most used first."""
    merged: dict[str, dict] = {}
    for page in layer.get("pages") or []:
        if page.get("status") != "checked" or page.get("mentions_you") is not False:
            continue
        url = page.get("url") or ""
        key = normalize_citation_url(url) or url
        if key in merged:
            merged[key]["citations"] += page.get("citations") or 0
        else:
            merged[key] = {"url": url, "title": page.get("title") or "", "citations": page.get("citations") or 0}
    return sorted(merged.values(), key=lambda p: (-p["citations"], p["url"]))


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _competitors(result: dict, own_domain: str) -> list[dict]:
    """Competitors that appear in the answers: the ones the person named, then the other companies AI cited most."""
    found, seen = [], set()
    for entry in (result.get("competitor_comparison") or {}).get("entries") or []:
        if entry.get("is_you") or not entry.get("mentions"):
            continue
        name = entry["name"]
        found.append({"name": name, "uses": entry["mentions"], "evidence": f"named in {_plural(entry['mentions'], 'answer')}", "source": "named", "domain": (entry.get("domain") or "").lower()})
        seen.add(name.lower())
        if entry.get("domain"):
            seen.add(entry["domain"].lower())
    for item in sorted(_layer(result, "product_pages").get("domains") or [], key=lambda d: (-d.get("citations", 0), d.get("domain", ""))):
        domain = (item.get("domain") or "").lower()
        if not domain or domain == own_domain or domain in seen:
            continue
        seen.add(domain)
        found.append({"name": domain, "uses": item["citations"], "evidence": f"its product pages were cited {_plural(item['citations'], 'time')}", "source": "cited", "domain": domain})
    return found[: MAX_PER_TYPE["comparison-page"]]


def _readiness(result: dict) -> dict[str, dict]:
    return {i["key"]: i for i in (result.get("site_readiness") or {}).get("items") or [] if i.get("score") is not None}


def _answer_citations(result: dict) -> list[dict]:
    """
    What the saved answers cited: one entry per question that was asked, {question, mention_rate, urls}. `urls` has every
    cited address of every successful answer to the question (full address, in the order found), repeats kept.
    """
    details = next((d.get("details") or {} for d in result.get("dimensions") or [] if d.get("dimension") == "citation_visibility"), {})
    found = []
    for entry in details.get("per_query_results") or []:
        question = " ".join(str(entry.get("query") or "").split())
        if not question:
            continue
        urls = [u for run in entry.get("runs") or [] if run.get("status") == "ok" for u in run.get("all_citations") or [] if isinstance(u, str)]
        found.append({"question": question, "mention_rate": entry.get("mention_rate") or 0.0, "urls": urls})
    return found


def _buyer_questions(answers: list[dict]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(a["question"] for a in answers))


def _best_question(answers: list[dict], keep) -> tuple[str, list[str]]:
    """
    The question whose answers cited the most addresses that `keep` accepts (a function of the normalized address), and
    those addresses, most cited first. Ties go to the question text, so the choice never changes. ("", []) when none.
    """
    best = ("", [], 0)
    for a in sorted(answers, key=lambda a: a["question"]):
        counts: dict[str, int] = {}
        shown: dict[str, str] = {}  # the same page written two ways is one page; the first way found is shown
        for url in a["urls"]:
            normalized = normalize_citation_url(url) or url
            if keep(normalized):
                counts[normalized] = counts.get(normalized, 0) + 1
                shown.setdefault(normalized, url)
        total = sum(counts.values())
        if total > best[2]:
            best = (a["question"], [shown[n] for n in sorted(counts, key=lambda n: (-counts[n], n))], total)
    return best[0], best[1]


def _titles(result: dict) -> dict[str, str]:
    """Page titles that the saved diagnosis has, by normalized address."""
    return {
        (normalize_citation_url(p.get("url") or "") or p.get("url") or ""): p["title"]
        for l in (result.get("source_layers") or {}).get("layers") or [] for p in l.get("pages") or [] if p.get("title")
    }


def _with_scheme(url: str) -> str:
    return url if "//" in url else f"https://{url}"


def _host_of(normalized: str) -> str:
    return normalized.split("/")[0]


def _on_site(normalized: str, domain: str) -> bool:
    host = _host_of(normalized)
    return bool(domain) and (host == domain or host.endswith("." + domain))


def _pages_for_ai_extras(answers: list[dict], questions: tuple[str, ...], titles: dict, own_domain: str) -> dict:
    """
    For the own website task: the question where the company is mentioned least (ties: the question that cited the most
    pages of other websites), and the pages of other websites that answered it, most cited first, at most 3.
    """
    others = lambda normalized: not _on_site(normalized, own_domain)
    ranked = sorted(answers, key=lambda a: (a["mention_rate"], a["question"]))
    question, pages = "", []
    if ranked:
        lowest = ranked[0]["mention_rate"]
        question, pages = _best_question([a for a in ranked if a["mention_rate"] == lowest], others)
        question = question or ranked[0]["question"]
    pages = pages[:3]
    return {"main_question": question, "pages": tuple(_with_scheme(u) for u in pages), "buyer_questions": questions,
            "page_titles": {_with_scheme(u): titles[normalize_citation_url(u) or u] for u in pages if titles.get(normalize_citation_url(u) or u)}}


def _competitor_extras(answers: list[dict], titles: dict, competitor: dict) -> dict:
    """For a comparison task: the question whose answers cited the competitor's pages most, and those pages (at most 3)."""
    domain = competitor.get("domain") or ""
    keep = lambda normalized: _on_site(normalized, domain)
    question, _ = _best_question(answers, keep) if domain else ("", [])
    # The pages come from all the answers, not only the main question: the whole picture of what AI read of the competitor.
    _, pages = _best_question([{"question": "", "urls": [u for a in answers for u in a["urls"]]}], keep) if domain else ("", [])
    pages = pages[:3]
    return {
        "fields": {"main_question": question, "pages": (), "page_titles": {}},
        "evidence": {"competitor_pages": [_with_scheme(u) for u in pages], "competitor_domain": domain} if pages or domain else {},
    }


def _cited_page_extras(answers: list[dict], titles: dict, page: dict) -> dict:
    """For a task about one cited page: the question whose answers cited it most, and the page itself."""
    target = normalize_citation_url(page["url"]) or page["url"]
    question, urls = _best_question(answers, lambda normalized: normalized == target)
    shown = _with_scheme(urls[0] if urls else page["url"])
    return {"main_question": question, "pages": (shown,), "page_titles": {shown: page["title"]} if page.get("title") else {}}


def plan_tasks(result: dict, diagnosis_id: str) -> Plan:
    """The proposed tasks for one saved diagnosis result, and the gaps that no task type covers."""
    company = result.get("company_name") or "the company"
    domain = (result.get("domain") or "").lower()
    tasks: list[PlannedTask] = []
    unhandled: list[dict] = []
    answers = _answer_citations(result)
    all_questions = _buyer_questions(answers)
    titles = _titles(result)
    answer_count = (result.get("source_layers") or {}).get("total_answers") or 0

    # Your own website
    own = _layer(result, "own_site")
    own_pages = len({normalize_citation_url(p.get("url") or "") or p.get("url") for p in own.get("pages") or []})
    items = _readiness(result)
    low = sorted(((i["name"], i["score"]) for i in items.values() if i["score"] < READINESS_OK), key=lambda x: (x[1], x[0]))
    few_pages = own_pages < OWN_SITE_MIN_PAGES
    if few_pages or low:
        parts = []
        if few_pages:
            parts.append(f"AI used {_plural(own_pages, 'page')} of your website in {answer_count} answers")
        if low:
            parts.append("these checks are below " + str(READINESS_OK) + ": " + ", ".join(f"{name} {score}" for name, score in low))
        strength = max([(READINESS_OK - s) / READINESS_OK for _, s in low] + [1.0 if own_pages == 0 else (OWN_SITE_MIN_PAGES - own_pages) / OWN_SITE_MIN_PAGES if few_pages else 0.0])
        tasks.append(_task(diagnosis_id, "pages-for-ai", "own-site", f"Write pages for AI to read on {domain or company}",
                           f"{company}: " + ". ".join(parts) + ".", strength, {"own_site_pages": own_pages, "low_checks": dict(low), "answers": answer_count},
                           **_pages_for_ai_extras(answers, all_questions, titles, domain)))
        for competitor in _competitors(result, domain):
            tasks.append(_task(diagnosis_id, "comparison-page", competitor["name"].lower(), f"Write a comparison page: {company} and {competitor['name']}",
                               f"{competitor['name']} appears in the answers: {competitor['evidence']}. A buyer who asks about them should also find your side.",
                               competitor["uses"] / 5, {"competitor": competitor["name"], "uses": competitor["uses"], "source": competitor["source"],
                                                        **_competitor_extras(answers, titles, competitor)["evidence"]},
                               **_competitor_extras(answers, titles, competitor)["fields"], buyer_questions=all_questions))

    # Pages AI cites that do not mention the company
    for layer_name, kind, label, noun in PAGE_RULES:
        layer = _layer(result, layer_name)
        for page in _missing_pages(layer)[: MAX_PER_TYPE[kind]]:
            site = page["url"].split("/")[0]
            tasks.append(_task(diagnosis_id, kind, normalize_citation_url(page["url"]) or page["url"], f"Get {company} into {noun} on {site}",
                               f"{label}: AI cited {page['url']} {_plural(page['citations'], 'time')} in {answer_count} answers, and it does not mention {company}.",
                               page["citations"] / 5, {"url": page["url"], "page_title": page["title"], "citations": page["citations"], "layer": layer_name},
                               **_cited_page_extras(answers, titles, page)))

    # Easy for AI to read
    readable = items.get("technical_readability")
    if readable and readable["score"] < READINESS_OK:
        tasks.append(_task(diagnosis_id, "ai-readability-fix", "readability", f"Fix what stops AI from reading {domain or company}",
                           f"Easy for AI to read is {readable['score']} out of 100, below {READINESS_OK}.", (READINESS_OK - readable["score"]) / READINESS_OK,
                           {"score": readable["score"]}))

    # Gaps without a task type
    for layer_name, label, why in (
        ("product_pages", "Other companies' product pages", "AI reads them, but a company cannot get itself mentioned on a competitor's own page. There is no task type for this."),
        ("reference", "Reference sites", "These are rarely the source of an answer and a company cannot add itself there. There is no task type for this."),
    ):
        layer = _layer(result, layer_name)
        count = len({normalize_citation_url(p.get("url") or "") or p.get("url") for p in layer.get("pages") or []})
        if count:
            unhandled.append({"gap": label, "detail": f"AI cited {_plural(count, 'page')} here, {_plural(layer.get('citations') or 0, 'time')} in all.", "reason": why})
    for layer_name, _, label, _ in PAGE_RULES:
        layer = _layer(result, layer_name)
        waiting = (layer.get("pages_not_checked") or 0) + len(layer.get("unknown_pages") or [])
        if waiting:
            unhandled.append({"gap": f"{label}: pages we could not check", "detail": f"Pages not opened, or that could not be opened: {waiting}.",
                              "reason": "We do not know if these pages mention you, so no task is made for them. Run the diagnosis again later or check them by hand."})

    tasks.sort(key=lambda t: (-t.priority, t.kind, t.title))
    return Plan(tasks, unhandled)


def save_plan(workspace_id: int, plan: Plan) -> tuple[list, int]:
    """Write the tasks of a plan for a workspace as proposed tasks. Safe to repeat: returns (added tasks, how many existed)."""
    from shared.db.repositories import tasks

    return tasks.create_planned(
        workspace_id,
        [{"kind": t.kind, "title": t.title, "content": t.content(), "source_key": t.key} for t in plan.tasks],
    )
