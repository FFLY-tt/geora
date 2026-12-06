"""
The competitors of a category that tier 3 questions may name. The names found are candidates. A person keeps some of them,
adds others, removes others, joins different ways of writing one product into one competitor (a main name and its aliases),
and then approves the list. A list that is not approved is never used to write questions.

Questions use the main name. A mention of any alias counts as a mention of the competitor (`mentions_total`).
"""

from datetime import datetime, timezone

from sqlalchemy import select

from shared.db.models import CategoryCompetitors, QuestionSetReview
from shared.db.session import session_scope


class NotApproved(Exception):
    """The competitor list of this category was not reviewed yet."""


class NameUnknown(ValueError):
    """A chosen name is not in the candidates."""


class BadMerge(ValueError):
    """The names joined into one competitor do not make sense. The message is safe to show."""


def clean_names(names) -> list[str]:
    return [" ".join(n.split()) for n in names if isinstance(n, str) and n.strip()]


def counted_mentions(entries: list[dict]) -> int:
    """
    The number of answers that name any of `entries` (a main name and its aliases). Each entry carries `answer_ids`, the answers
    that name it, so an answer that names two of them counts once. An entry stored before the ids existed gives only its count,
    and then the largest count is the most that can be said.
    """
    if any("answer_ids" not in e for e in entries):
        return max((e.get("mentions", 0) for e in entries), default=0)
    return len({i for e in entries for i in e["answer_ids"]})


def with_totals(candidates: list[dict], aliases: dict) -> list[dict]:
    """The candidates with `mentions_total`: for a main name the answers that name it or any alias, for the others their own count."""
    by_lower = {c["name"].lower(): c for c in candidates}
    totals = {}
    for main, names in aliases.items():
        group = [by_lower[n.lower()] for n in [main, *names] if n.lower() in by_lower]
        totals[main.lower()] = counted_mentions(group)
    return [{**c, "mentions_total": totals.get(c["name"].lower(), c.get("mentions", 0))} for c in candidates]


def flat_aliases(aliases: dict) -> list[str]:
    return [alias for names in aliases.values() for alias in names]


def _view(row: CategoryCompetitors) -> dict:
    aliases = {main: list(names) for main, names in (row.aliases or {}).items()}
    return {
        "category_id": row.category_id, "candidates": with_totals(list(row.candidates), aliases), "selected": list(row.selected),
        "aliases": aliases, "status": row.status,
        "method_version": row.method_version, "reviewed_by": row.reviewed_by,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
    }


def get(category_id: str) -> dict | None:
    with session_scope() as session:
        row = session.get(CategoryCompetitors, category_id)
        return _view(row) if row else None


def category_terms(category_id: str) -> list[str]:
    """The words of the category that every question must have one of. Empty when none were set: the rule is then not applied."""
    with session_scope() as session:
        row = session.get(CategoryCompetitors, category_id)
        return list(row.category_terms or []) if row else []


def set_category_terms(category_id: str, terms: list[str]) -> list[str]:
    """Store the words of the category (a row is made when the category has none yet) and return them."""
    terms = clean_names(terms)
    with session_scope() as session:
        row = session.get(CategoryCompetitors, category_id, with_for_update=True)
        if row is None:
            row = CategoryCompetitors(category_id=category_id, candidates=[], selected=[], aliases={}, status="candidates", category_terms=terms)
            session.add(row)
        else:
            row.category_terms, row.updated_at = terms, datetime.now(timezone.utc)
        session.flush()
    return terms


def _kept_groups(aliases: dict, candidates: list[dict]) -> dict:
    """The groups whose names are all still candidates: a main name that is gone ends its group, an alias that is gone leaves it."""
    have = {c["name"].lower(): c["name"] for c in candidates}
    kept = {}
    for main, names in (aliases or {}).items():
        if main.lower() in have:
            left = [have[n.lower()] for n in names if n.lower() in have]
            if left:
                kept[have[main.lower()]] = left
    return kept


def _log(session, category_id: str, actor: str, action: str, detail: dict) -> None:
    """The review log keeps what the AI suggested and what the person decided as two different lines (version 0: it is not about a draft)."""
    session.add(QuestionSetReview(category_id=category_id, version=0, actor=actor, action=action, detail=detail))


def save_candidates(category_id: str, candidates: list[dict], method_version: str, suggestion_log: dict | None = None) -> dict:
    """
    Store the names that were found. Names added by hand stay. A list that was approved stays approved with the same names kept:
    new candidates only show up as not kept, so a repeat of the search never changes what the person decided. The names joined
    into one competitor stay joined. A name that is already known keeps its suggestion and its `decided` mark: only a new name
    carries a new suggestion. `suggestion_log` is what the AI suggested this time, written to the review log as the AI's line.
    """
    with session_scope() as session:
        row = session.get(CategoryCompetitors, category_id)
        now = datetime.now(timezone.utc)
        if row is not None:
            old = {c["name"].lower(): c for c in row.candidates}
            candidates = [
                {**c, **{k: old[c["name"].lower()][k] for k in ("suggestion", "decided") if k in old[c["name"].lower()]}} if c["name"].lower() in old else c
                for c in candidates
            ]
        if suggestion_log:
            _log(session, category_id, "AI", "competitors_suggested", suggestion_log)
        if row is None:
            row = CategoryCompetitors(category_id=category_id, candidates=candidates, selected=[], aliases={}, status="candidates", method_version=method_version)
            session.add(row)
        else:
            manual = [c for c in row.candidates if c.get("source") == "manual"]
            known = {c["name"].lower() for c in candidates}
            row.candidates = candidates + [c for c in manual if c["name"].lower() not in known]
            row.aliases = _kept_groups(row.aliases, row.candidates)
            row.method_version, row.updated_at = method_version, now
        session.flush()
        return _view(row)


def _groups(merged: list[dict], by_lower: dict[str, str]) -> dict[str, list[str]]:
    """The checked groups {main: [aliases]} from what the person sent. Every name must be a candidate."""
    groups: dict[str, list[str]] = {}
    used: dict[str, str] = {}
    for group in merged or []:
        main = " ".join(str(group.get("name", "")).split())
        names = clean_names(group.get("aliases") or [])
        if not main or not names:
            continue
        if main.lower() not in by_lower:
            raise NameUnknown(main)
        main = by_lower[main.lower()]
        aliases: list[str] = []
        for name in names:
            if name.lower() not in by_lower:
                raise NameUnknown(name)
            alias = by_lower[name.lower()]
            if alias.lower() == main.lower():
                continue
            if alias not in aliases:
                aliases.append(alias)
        for name in [main, *aliases]:
            if name.lower() in used and used[name.lower()] != main.lower():
                raise BadMerge(f"{name} is in more than one group.")
            used[name.lower()] = main.lower()
        if main in groups:
            raise BadMerge(f"{main} is the main name of two groups.")
        if aliases:
            groups[main] = aliases
    return groups


def review(category_id: str, selected: list[str], added: list[str], removed: list[str], reviewer: str, merged: list[dict] | None = None) -> dict:
    """
    Remove names, add names by hand, keep some names, join names into one competitor, and approve the list. A kept name must be a
    candidate. `merged` is the whole set of groups, [{name, aliases}]: it replaces the groups of the last review. The main name
    of a group is kept, and its aliases are not kept on their own.
    """
    with session_scope() as session:
        row = session.get(CategoryCompetitors, category_id, with_for_update=True)
        if row is None:
            raise KeyError(category_id)
        drop = {n.lower() for n in clean_names(removed)}
        candidates = [c for c in row.candidates if c["name"].lower() not in drop]
        have = {c["name"].lower() for c in candidates}
        for name in clean_names(added):
            if name.lower() not in have:
                candidates.append({"name": name, "source": "manual", "mentions": 0, "answer_ids": []})
                have.add(name.lower())
        by_lower = {c["name"].lower(): c["name"] for c in candidates}
        groups = _groups(merged if merged is not None else [{"name": m, "aliases": a} for m, a in _kept_groups(row.aliases, candidates).items()], by_lower)
        alias_set = {a.lower() for a in flat_aliases(groups)}
        chosen: list[str] = []
        for name in clean_names(selected):
            if name.lower() not in by_lower:
                raise NameUnknown(name)
            real = by_lower[name.lower()]
            if real.lower() not in alias_set and real not in chosen:
                chosen.append(real)
        for main in groups:  # the main name of a group is always kept
            if main not in chosen:
                chosen.append(main)
        now = datetime.now(timezone.utc)
        differs = []
        for c in candidates:
            hint = c.get("suggestion")
            if not hint:
                continue
            is_alias = c["name"].lower() in alias_set
            if bool(hint.get("same_as")) != is_alias or (not is_alias and (c["name"] in chosen) != bool(hint.get("direct", True))):
                differs.append(c["name"])
        differs.sort()
        candidates = [{**c, "decided": True} for c in candidates]
        _log(session, category_id, reviewer, "competitors_decided", {
            "kept": chosen, "removed": sorted(clean_names(removed)), "added": clean_names(added), "groups": groups, "differs_from_suggestion": differs,
        })
        row.candidates, row.selected, row.aliases, row.status = candidates, chosen, groups, "approved"
        row.reviewed_by, row.reviewed_at, row.updated_at = reviewer, now, now
        session.flush()
        return _view(row)


def approved_names(category_id: str) -> list[str]:
    """The names a person kept (main names only). Raises NotApproved when the list was not reviewed."""
    found = get(category_id)
    if found is None or found["status"] != "approved":
        raise NotApproved(category_id)
    return found["selected"]


def approved_names_with_aliases(category_id: str) -> list[str]:
    """The kept names and the aliases of the kept names: every way of writing a kept competitor."""
    found = get(category_id)
    if found is None or found["status"] != "approved":
        raise NotApproved(category_id)
    return [*found["selected"], *[a for main in found["selected"] for a in found["aliases"].get(main, [])]]
