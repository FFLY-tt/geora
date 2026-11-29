"""
Read the fact library and the brand voice of a workspace from a JSON file, or write them to one.

    venv/bin/python scripts/facts_file.py import FILE --by "founder" [--create]
    venv/bin/python scripts/facts_file.py export NAME [--out FILE]

The file looks like scripts/examples/geora_facts.json: {"workspace": {"name", "domain"}, "facts": [{"field", "value",
"source"}], "brand_voice": {...}}. `import` finds the workspace by name and stops when it is not there, unless --create is given.
It is safe to run again: a fact is replaced by field, so nothing is added twice. The output shows counts only.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from shared.db.models import Workspace  # noqa: E402
from shared.db.repositories import facts  # noqa: E402
from shared.db.session import session_scope  # noqa: E402


class FileError(Exception):
    pass


def find_or_create_workspace(name: str, domain: str | None, create: bool) -> int:
    with session_scope() as session:
        row = session.scalars(select(Workspace).where(Workspace.name == name)).first()
        if row is not None:
            return row.id
        if not create:
            raise FileError(f'There is no workspace called "{name}". Add --create to make it.')
        row = Workspace(name=name, domain=domain)
        session.add(row)
        session.flush()
        return row.id


def import_file(path: Path, added_by: str, create: bool = False) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise FileError(f"The file cannot be read as JSON: {error}") from None
    workspace = data.get("workspace") if isinstance(data, dict) else None
    if not isinstance(workspace, dict) or not workspace.get("name"):
        raise FileError('The file needs a "workspace" with a "name"')
    entries = data.get("facts") or []
    if not isinstance(entries, list):
        raise FileError('"facts" must be a list')
    # Check everything before writing anything, so a bad file changes nothing.
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) and entry[k].strip() for k in ("field", "value", "source")):
            raise FileError(f"Fact {index} needs a field, a value and a source")
    voice = data.get("brand_voice")
    workspace_id = find_or_create_workspace(workspace["name"], workspace.get("domain"), create)
    added = changed = 0
    for entry in entries:
        _, created = facts.put_fact(workspace_id, entry["field"], entry["value"], entry["source"], added_by)
        added, changed = added + created, changed + (not created)
    if voice:
        facts.put_voice(workspace_id, voice.get("tone", ""), voice.get("use_words"), voice.get("avoid_words"), voice.get("example", ""))
    return {"workspace_id": workspace_id, "facts_added": added, "facts_changed": changed, "brand_voice": bool(voice)}


def export_workspace(name: str) -> dict:
    workspace_id = find_or_create_workspace(name, None, create=False)
    voice = facts.get_voice(workspace_id)
    return {
        "workspace": {"name": name, "domain": None},
        "facts": [{"field": f.field, "value": f.value, "source": f.source} for f in facts.list_facts(workspace_id)],
        "brand_voice": None if voice is None else {"tone": voice.tone, "use_words": voice.use_words, "avoid_words": voice.avoid_words, "example": voice.example},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    load = sub.add_parser("import")
    load.add_argument("file", type=Path)
    load.add_argument("--by", required=True, help="who adds these facts")
    load.add_argument("--create", action="store_true", help="create the workspace when it is missing")
    out = sub.add_parser("export")
    out.add_argument("name")
    out.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "import":
            print(json.dumps(import_file(args.file, args.by, args.create)))
        else:
            text = json.dumps(export_workspace(args.name), indent=2, ensure_ascii=False)
            args.out.write_text(text + "\n", encoding="utf-8") if args.out else print(text)
    except FileError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
