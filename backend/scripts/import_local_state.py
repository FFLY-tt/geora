"""
One time import of the old local files into the database.

Reads (and never changes or deletes):
- diagnose_service/state/question_sets.json        -> question_sets (current version active, older ones retired)
- diagnose_service/state/company_categories.json  -> company_categories
- diagnose_service/state/judgments/*.json          -> judgments
- diagnose_service/data/result_cache.json          -> diagnosis_results
- diagnose_service/data/leads.json                 -> leads

It is safe to run again: every row has a unique key, so a row that is already in the database is
skipped. The output only shows counts, never emails or other content.

Usage (from backend/diagnose_service, with the database migrated):
    ../venv/bin/python ../scripts/import_local_state.py
    ../venv/bin/python ../scripts/import_local_state.py --state-dir PATH --data-dir PATH
"""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_SERVICE_DIR = _BACKEND_DIR / "diagnose_service"
sys.path.insert(0, str(_BACKEND_DIR))

from sqlalchemy.exc import IntegrityError  # noqa: E402

from shared.db import DatabaseUnavailable  # noqa: E402
from shared.db.repositories import categories, judgments, leads, question_sets, results  # noqa: E402

RESULT_TTL_HOURS = 24


def _load(path: Path):
    """The parsed JSON of `path`, or None when the file is not there."""
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_time(raw) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _count(counts: dict, name: str, added: bool) -> None:
    counts[name]["added" if added else "already_there"] += 1


def import_local_state(state_dir: Path, data_dir: Path) -> dict:
    """Import every file that exists. Returns {table: {added, already_there, skipped}} counts."""
    counts = {name: {"added": 0, "already_there": 0, "skipped": 0} for name in ("question_sets", "company_categories", "judgments", "diagnosis_results", "leads")}
    counts["question_sets"]["different"] = 0

    for category_id, record in (_load(state_dir / "question_sets.json") or {}).items():
        for version_record in record.get("versions", []):
            outcome = question_sets.import_version(
                category_id, record.get("category_name", ""), record.get("category_description", ""),
                version_record, active=version_record.get("version") == record.get("current_version"),
            )
            counts["question_sets"][{"added": "added", "already_there": "already_there", "different": "different"}[outcome]] += 1

    assignments = _load(state_dir / "company_categories.json") or {}
    for domain, assignment in assignments.items():
        if not isinstance(assignment, dict):
            counts["company_categories"]["skipped"] += 1
            continue
        _count(counts, "company_categories", categories.add_assignment(domain, assignment))

    for path in sorted((state_dir / "judgments").glob("*.json")):
        namespace = path.stem
        for cache_key, entry in (_load(path) or {}).items():
            if not isinstance(entry, dict) or "result" not in entry:
                counts["judgments"]["skipped"] += 1
                continue
            added = judgments.add_judgment(namespace, cache_key, entry["result"], created_at=_parse_time(entry.get("cached_at")))
            _count(counts, "judgments", added)

    for domain, entry in (_load(data_dir / "result_cache.json") or {}).items():
        created = _parse_time(entry.get("cached_at")) if isinstance(entry, dict) else None
        if created is None:
            counts["diagnosis_results"]["skipped"] += 1
            continue
        result = {key: value for key, value in entry.items() if key != "cached_at"}
        run_id = f"import:{domain}:{entry['cached_at']}"
        before = results.has_diagnosis(run_id)
        results.add_result(domain, result, timedelta(hours=RESULT_TTL_HOURS), diagnosis_id=run_id, created_at=created)
        _count(counts, "diagnosis_results", not before)

    for lead in _load(data_dir / "leads.json") or []:
        try:
            added = leads.add_lead(
                lead["email"], lead.get("company_name", ""), lead.get("domain", ""),
                lead.get("dimensions") or [], captured_at=_parse_time(lead.get("captured_at")),
            )
        except (KeyError, TypeError, IntegrityError):
            counts["leads"]["skipped"] += 1
            continue
        _count(counts, "leads", added)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Import the old state and data files into the database. Safe to run again.")
    parser.add_argument("--state-dir", type=Path, default=_SERVICE_DIR / "state")
    parser.add_argument("--data-dir", type=Path, default=_SERVICE_DIR / "data")
    args = parser.parse_args()
    try:
        counts = import_local_state(args.state_dir, args.data_dir)
    except DatabaseUnavailable as error:
        print(f"Cannot reach the database: {error.reason}. Is it running and migrated?", file=sys.stderr)
        return 1
    for table, numbers in counts.items():
        extra = f", different from the file {numbers['different']}" if numbers.get("different") else ""
        print(f"{table}: added {numbers['added']}, already there {numbers['already_there']}, skipped {numbers['skipped']}{extra}")
    print("The original files were not changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
