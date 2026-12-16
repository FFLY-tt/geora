"""
Move the setup data of the free diagnosis from one database to another: the locked buyer questions (the active version of each
category) and the approved competitor lists with their aliases. Nothing else: no customers, no results, no test data.

    venv/bin/python scripts/config_data.py export FILE      read the database of this machine, write FILE
    venv/bin/python scripts/config_data.py import FILE      read FILE, write to the database of this machine

Safe to run again. A question version or a list that is already there and the same is skipped. One that is there and different is
never changed: it is reported, and a person decides. The output shows counts and category ids only.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from shared.db.models import CategoryCompetitors, QuestionSet  # noqa: E402
from shared.db.repositories import question_sets  # noqa: E402
from shared.db.session import session_scope  # noqa: E402

FORMAT = 1
COMPETITOR_FIELDS = ("candidates", "selected", "aliases", "category_terms", "method_version", "reviewed_by")


class FileError(Exception):
    pass


def export_data() -> dict:
    """The active locked version of every category, and the approved competitor list of the same categories."""
    categories, competitors = [], []
    for item in question_sets.list_categories():
        category_id = item["category_id"]
        category = question_sets.get_category(category_id)
        current = category["current_version"] if category else None
        record = next((v for v in (category or {}).get("versions", []) if v["version"] == current), None)
        if record is None or record.get("status") != "frozen":
            continue  # a category with no locked active version is not ready for visitors
        categories.append({
            "category_id": category_id, "category_name": category["category_name"],
            "category_description": category["category_description"], "version_record": record,
        })
    ready = {c["category_id"] for c in categories}
    with session_scope() as session:
        for row in session.scalars(select(CategoryCompetitors).order_by(CategoryCompetitors.category_id)):
            if row.category_id in ready and row.status == "approved":
                competitors.append({"category_id": row.category_id, **{name: getattr(row, name) for name in COMPETITOR_FIELDS}})
    return {"format": FORMAT, "categories": categories, "competitors": competitors}


def import_data(data: dict) -> dict:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise FileError(f"The file is not in format {FORMAT}")
    counts = {"questions_added": 0, "questions_same": 0, "questions_different": [], "competitors_added": 0,
              "competitors_same": 0, "competitors_different": []}
    for item in data.get("categories", []):
        outcome = question_sets.import_version(
            item["category_id"], item["category_name"], item["category_description"], item["version_record"], active=True)
        if outcome == "added":
            counts["questions_added"] += 1
        elif outcome == "already_there":
            counts["questions_same"] += 1
        else:
            counts["questions_different"].append(item["category_id"])
    with session_scope() as session:
        for item in data.get("competitors", []):
            values = {name: item[name] for name in COMPETITOR_FIELDS}
            row = session.get(CategoryCompetitors, item["category_id"])
            if row is None:
                session.add(CategoryCompetitors(category_id=item["category_id"], status="approved", **values))
                counts["competitors_added"] += 1
            elif row.status == "approved" and all(getattr(row, name) == value for name, value in values.items()):
                counts["competitors_same"] += 1
            else:
                counts["competitors_different"].append(item["category_id"])
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Export or import the locked questions and approved competitor lists.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("export").add_argument("file")
    sub.add_parser("import").add_argument("file")
    args = parser.parse_args()
    path = Path(args.file)
    try:
        if args.command == "export":
            data = export_data()
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
            print(f"Wrote {path}: {len(data['categories'])} categories with locked questions, {len(data['competitors'])} competitor lists.")
            print("Categories:", ", ".join(c["category_id"] for c in data["categories"]))
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise FileError(f"The file cannot be read as JSON: {error}") from None
        counts = import_data(data)
        print(json.dumps(counts, indent=2))
        return 1 if counts["questions_different"] or counts["competitors_different"] else 0
    except FileError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
