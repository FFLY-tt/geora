"""
Inspect the frozen buyer question sets in
the database, and create a NEW version of one
category's set when explicitly asked to.

Question sets never expire and are never regenerated implicitly (see
diagnosis/engines/_question_sets.py). This script is the only
way to replace one: `regenerate` generates and auto-checks a new set
from the category's stored description, appends it as the next version,
and makes it current. Every older version stays in the database. Companies
in the category are measured with the new version from their next
diagnosis on, and the frontend will not compare those scores against
results from the old version.

Usage:
    python backend/scripts/question_sets.py list
    python backend/scripts/question_sets.py show <category_id>
    python backend/scripts/question_sets.py regenerate <category_id>
    python backend/scripts/question_sets.py extend <category_id>
    python backend/scripts/question_sets.py extend-all
    python backend/scripts/question_sets.py refresh <category_id>
    python backend/scripts/question_sets.py refresh-all
    python backend/scripts/question_sets.py tier <category_id>
    python backend/scripts/question_sets.py tier-all

`extend` grows a category's current set to the required number of questions
(15) by keeping its questions as they are and generating only the missing
ones, which are checked like any new question and must not repeat or reword
the kept ones. It adds a new version; the older, smaller version is kept.
`extend-all` does that for every category whose current set is too small.

`refresh` re-checks every question of a category's current set against the
buying-question rule (each question must ask which product to choose: "best X
for Y", "X tools for Z", "alternatives to", "A vs B"; how-to and definition
questions fail), keeps the ones that pass exactly as they are, and replaces only
the others, with the same checks as a new set. It adds a new version, and writes
nothing unless the whole new set passes. `refresh-all` does it for every category.

`tier` makes a new version in three tiers of 5 questions (see diagnosis/engines/tiered_questions.py) and locks it. Tier 3 may
name the competitors that AI answers of the category mention most; they are counted from the stored diagnoses of the companies in
the category. A category whose current version is already in tiers is left alone. `tier-all` does it for every category.

After `regenerate`, `extend`, `refresh` or `tier`, the new version is stored in the database (question_sets table).
Nothing is written to state/ any more.
"""

import argparse
import json
import sys
from pathlib import Path

_THIS_DIR = Path(__file__).resolve().parent
_BACKEND_DIR = _THIS_DIR.parent
_SERVICE_DIR = _BACKEND_DIR / "diagnosis"

sys.path.insert(0, str(_BACKEND_DIR))

from diagnosis.engines import _question_sets  # noqa: E402
from diagnosis.engines import citation_engine  # noqa: E402
from diagnosis.engines import tiered_questions  # noqa: E402
from shared.config import settings  # noqa: E402


def _list() -> int:
    for category in _question_sets.list_categories():
        current = _question_sets.get_current_question_set(category["category_id"])
        companies = _question_sets.get_companies_in_category(category["category_id"])
        status = f'v{current["version"]} {current["status"]}' if current else "no current version"
        domains = ", ".join(c["domain"] for c in companies) or "-"
        print(f'{category["category_id"]}  [{status}]  {category["category_name"]}  companies: {domains}')
    return 0


def _show(category_id: str) -> int:
    record = _question_sets.get_category(category_id)
    if record is None:
        print(f"Unknown category: {category_id}", file=sys.stderr)
        return 1
    print(json.dumps(record, indent=2, ensure_ascii=False))
    return 0


def _regenerate(category_id: str) -> int:
    record = _question_sets.get_category(category_id)
    if record is None:
        print(f"Unknown category: {category_id}", file=sys.stderr)
        return 1
    if not settings.has_deepseek_key():
        print("DEEPSEEK_API_KEY is not configured.", file=sys.stderr)
        return 1

    brand_terms = _question_sets.get_companies_in_category(category_id)
    version_record, attempts = citation_engine.generate_checked_question_set(
        record["category_description"], brand_terms
    )
    if version_record is None:
        print(
            f"No usable question set after {len(attempts)} attempts; nothing was written.\n"
            + json.dumps(attempts, indent=2, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1

    new_version = _question_sets.add_question_set_version(category_id, version_record)
    print(f"{category_id}: created version {new_version} ({version_record['status']})")
    for question in version_record["questions"]:
        print(f"  - {question}")
    print("Stored in the database. Every process sees it now.")
    return 0


def _extend(category_id: str) -> int:
    record = _question_sets.get_category(category_id)
    if record is None:
        print(f"Unknown category: {category_id}", file=sys.stderr)
        return 1
    if not settings.has_deepseek_key():
        print("DEEPSEEK_API_KEY is not configured.", file=sys.stderr)
        return 1
    current = _question_sets.get_current_question_set(category_id)
    kept = list(current["questions"])
    required = citation_engine.REQUIRED_QUERY_COUNT
    if len(kept) >= required:
        print(f"{category_id}: already has {len(kept)} questions, nothing to do")
        return 0

    brand_terms = _question_sets.get_companies_in_category(category_id)
    version_record, attempts = citation_engine.generate_checked_question_set(
        record["category_description"], brand_terms, existing_questions=kept
    )
    if version_record is None:
        print(
            f"{category_id}: no usable batch after {len(attempts)} attempts; nothing was written.\n"
            + json.dumps(attempts, indent=2, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1

    version_record["extends_version"] = current["version"]
    new_version = _question_sets.add_question_set_version(category_id, version_record)
    print(f"{category_id}: version {current['version']} ({len(kept)} questions) -> version {new_version} "
          f"({len(version_record['questions'])} questions, {version_record['status']})")
    for question in version_record["questions"][len(kept):]:
        print(f"  + {question}")
    return 0


def _extend_all() -> int:
    status = 0
    for category in _question_sets.list_categories():
        status |= _extend(category["category_id"])
    print("Stored in the database. Every process sees it now.")
    return status


def _refresh(category_id: str) -> int:
    record = _question_sets.get_category(category_id)
    if record is None:
        print(f"Unknown category: {category_id}", file=sys.stderr)
        return 1
    if not settings.has_deepseek_key():
        print("DEEPSEEK_API_KEY is not configured.", file=sys.stderr)
        return 1
    current = _question_sets.get_current_question_set(category_id)
    brand_terms = _question_sets.get_companies_in_category(category_id)
    version_record, attempts, review = citation_engine.refresh_question_set(
        record["category_description"], brand_terms, list(current["questions"])
    )

    print(f"{category_id}: version {current['version']} review")
    for entry in review:
        print(f"  {'keep   ' if entry['keep'] else 'replace'} {entry['question']}")
        for reason in entry["reasons"]:
            print(f"            - {reason}")

    if version_record is None or version_record["status"] != "frozen":
        print(
            f"{category_id}: the new set did not pass every check after {len(attempts)} attempts; nothing was written.",
            file=sys.stderr,
        )
        return 1

    version_record["extends_version"] = current["version"]
    new_version = _question_sets.add_question_set_version(category_id, version_record)
    kept = version_record["kept_questions_from_earlier_version"]
    print(f"{category_id}: version {current['version']} -> version {new_version} ({kept} kept, "
          f"{len(version_record['questions']) - kept} new, {version_record['status']})")
    for index, question in enumerate(version_record["questions"], start=1):
        print(f"  {index:2d} {'[kept]' if index <= kept else '[new] '} {question}")
    return 0


def _refresh_all() -> int:
    status = 0
    for category in _question_sets.list_categories():
        status |= _refresh(category["category_id"])
    print("Stored in the database. Every process sees it now.")
    return status


def _tier(category_id: str) -> int:
    record = _question_sets.get_category(category_id)
    if record is None:
        print(f"Unknown category: {category_id}", file=sys.stderr)
        return 1
    if not settings.has_deepseek_key():
        print("DEEPSEEK_API_KEY is not configured.", file=sys.stderr)
        return 1
    current = _question_sets.get_current_question_set(category_id) or {}
    if current.get("tiers"):
        print(f"{category_id}: version {current['version']} is already in tiers; nothing to do")
        return 0
    companies = _question_sets.get_companies_in_category(category_id)
    names = tiered_questions.competitor_names(category_id, companies, tiered_questions.category_answers([c["domain"] for c in companies]))
    version_record, attempts = tiered_questions.generate_tiered_question_set(record["category_description"], companies, names)
    if version_record is None:
        print(f"{category_id}: no usable set after {len(attempts)} attempts; nothing was written.\n" + json.dumps(attempts, indent=2, ensure_ascii=False), file=sys.stderr)
        return 1
    new_version = _question_sets.add_question_set_version(category_id, version_record)
    print(f"{category_id}: created version {new_version} ({version_record['status']}), competitor names: {', '.join(names) or 'none'}")
    for tier, question in zip(version_record["tiers"], version_record["questions"]):
        print(f"  tier {tier}: {question}")
    return 0


def _tier_all() -> int:
    status = 0
    for category in _question_sets.list_categories():
        status |= _tier(category["category_id"])
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect or explicitly regenerate frozen buyer question sets.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("list", help="List every category with its current version and companies.")
    show_parser = subparsers.add_parser("show", help="Print a category's full record, all versions.")
    show_parser.add_argument("category_id")
    regenerate_parser = subparsers.add_parser(
        "regenerate", help="Generate a new version of a category's question set; old versions are kept."
    )
    regenerate_parser.add_argument("category_id")
    extend_parser = subparsers.add_parser(
        "extend", help="Grow a category's set to the required size, keeping its existing questions."
    )
    extend_parser.add_argument("category_id")
    subparsers.add_parser("extend-all", help="Extend every category whose current set is too small.")
    refresh_parser = subparsers.add_parser(
        "refresh", help="Re-check a category's set against the buying-question rule and replace the questions that fail."
    )
    refresh_parser.add_argument("category_id")
    subparsers.add_parser("refresh-all", help="Refresh every category.")
    tier_parser = subparsers.add_parser("tier", help="Make a new version of a category's set in three tiers and lock it.")
    tier_parser.add_argument("category_id")
    subparsers.add_parser("tier-all", help="Make the tiered version for every category that has none.")
    args = parser.parse_args()

    if args.command == "list":
        return _list()
    if args.command == "show":
        return _show(args.category_id)
    if args.command == "extend":
        return _extend(args.category_id)
    if args.command == "extend-all":
        return _extend_all()
    if args.command == "refresh":
        return _refresh(args.category_id)
    if args.command == "refresh-all":
        return _refresh_all()
    if args.command == "tier":
        return _tier(args.category_id)
    if args.command == "tier-all":
        return _tier_all()
    return _regenerate(args.category_id)


if __name__ == "__main__":
    sys.exit(main())
