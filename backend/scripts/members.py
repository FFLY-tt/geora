"""
Invite people to a workspace, or take the invitation away. Only an invited email (or one in OWNER_EMAILS) can sign in.
Safe to run again: inviting the same email twice changes nothing.

Usage (from backend, with the database migrated):
    venv/bin/python scripts/members.py add WORKSPACE_ID someone@example.com
    venv/bin/python scripts/members.py remove WORKSPACE_ID someone@example.com
    venv/bin/python scripts/members.py list WORKSPACE_ID
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from shared.db.models import Workspace, WorkspaceMember  # noqa: E402
from shared.db.repositories import users  # noqa: E402
from shared.db.session import session_scope  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("add", "remove", "list"))
    parser.add_argument("workspace_id", type=int)
    parser.add_argument("email", nargs="?")
    args = parser.parse_args(argv)
    with session_scope() as session:
        if session.get(Workspace, args.workspace_id) is None:
            print(f"There is no workspace {args.workspace_id}.")
            return 1
    if args.action == "list":
        with session_scope() as session:
            for email in session.scalars(select(WorkspaceMember.email).where(WorkspaceMember.workspace_id == args.workspace_id).order_by(WorkspaceMember.email)):
                print(email)
        return 0
    if not args.email or "@" not in args.email:
        print("Please give an email address.")
        return 1
    if args.action == "add":
        print("Invited." if users.add_member(args.workspace_id, args.email, "script") else "Already invited.")
    else:
        print("Removed." if users.remove_member(args.workspace_id, args.email) else "This email was not invited.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
