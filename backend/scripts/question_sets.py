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
    python backend/scripts/question_sets.py candidates <category_id>
    python backend/scripts/question_sets.py tier <category_id>
    python backend/scripts/question_sets.py terms <category_id> [word ...]

`candidates` reads the stored AI answers of a category and lists the products they name. A person keeps the right ones on the
/admin page. `tier` then makes a draft set in three tiers of 5 questions (see diagnosis/engines/tiered_questions.py) and stops there:
the draft is not used by the diagnosis until a person reviews and approves it on the /admin page, which locks it. Tier 3 names only
the competitors that the person kept.

After `regenerate`, the new version is stored in the database (question_sets table).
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
from diagnosis.engines import citation_engine, tiered_questions  # noqa: E402
from diagnosis import competitor_candidates, question_review  # noqa: E402
from shared.db.repositories import competitor_lists  # noqa: E402
from shared.db.repositories import question_sets as question_set_repo  # noqa: E402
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


def _candidates(category_id: str) -> int:
    if not settings.has_deepseek_key():
        print("DEEPSEEK_API_KEY is not configured.", file=sys.stderr)
        return 1
    try:
        found = competitor_candidates.extract(category_id)
    except KeyError:
        print(f"Unknown category: {category_id}", file=sys.stderr)
        return 1
    print(f"{category_id}: {len(found['candidates'])} candidate competitors from {found['answers_read']} stored answers (status: {found['status']})")
    for candidate in found["candidates"]:
        print(f"  - {candidate['name']} ({candidate['mentions']} answers, {candidate['source']})")
    print("A person keeps the right ones on the /admin page before a set can be made.")
    return 0


def _tier(category_id: str) -> int:
    """Make a draft in three tiers. It is not used by the diagnosis until a person approves it on the /admin page."""
    if not settings.has_deepseek_key():
        print("DEEPSEEK_API_KEY is not configured.", file=sys.stderr)
        return 1
    try:
        draft = question_review.create_draft(category_id, "script")
    except KeyError:
        print(f"Unknown category: {category_id}", file=sys.stderr)
        return 1
    except competitor_lists.NotApproved:
        print(f"{category_id}: the list of competitors was not reviewed yet; nothing was made", file=sys.stderr)
        return 1
    except question_set_repo.DraftExists:
        print(f"{category_id}: there is a draft already; nothing to do")
        return 0
    except tiered_questions.NothingMade as error:
        print(f"{category_id}: no usable question; nothing was written. {error}", file=sys.stderr)
        return 1
    print(f"{category_id}: draft version {draft['version']} waits for review. Competitor names: {', '.join(draft['competitors']) or 'none'}")
    for item in draft["questions"]:
        print(f"  tier {item['tier']}: {item['question']}")
    return 0


def _terms(category_id: str, words: list[str]) -> int:
    """Show the words of a category, or set them. Every question of the category must have one of them."""
    if _question_sets.get_category(category_id) is None:
        print(f"Unknown category: {category_id}", file=sys.stderr)
        return 1
    if words:
        competitor_lists.set_category_terms(category_id, words)
    print(f"{category_id}: {', '.join(competitor_lists.category_terms(category_id)) or 'no words set'}")
    return 0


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
    candidates_parser = subparsers.add_parser("candidates", help="List the competitors that the stored answers of a category name.")
    candidates_parser.add_argument("category_id")
    tier_parser = subparsers.add_parser("tier", help="Make a draft set in three tiers for a person to review.")
    tier_parser.add_argument("category_id")
    terms_parser = subparsers.add_parser("terms", help="Show or set the words of a category (like CRM) that every question must have one of.")
    terms_parser.add_argument("category_id")
    terms_parser.add_argument("words", nargs="*")
    args = parser.parse_args()

    if args.command == "list":
        return _list()
    if args.command == "show":
        return _show(args.category_id)
    if args.command == "candidates":
        return _candidates(args.category_id)
    if args.command == "terms":
        return _terms(args.category_id, args.words)
    if args.command == "tier":
        return _tier(args.category_id)
    return _regenerate(args.category_id)


if __name__ == "__main__":
    sys.exit(main())
