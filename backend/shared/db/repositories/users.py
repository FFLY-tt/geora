"""People who can sign in, their invitations to workspaces, their sessions, and the logins that are on their way."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, exists, func, select
from sqlalchemy.dialects.postgresql import insert

from shared.db.models import LoginSession, OAuthLogin, User, Workspace, WorkspaceMember
from shared.db.session import session_scope

LOGIN_MINUTES = 10
# The most logins that may be on their way at once. The login page is public, so the table needs a limit.
MAX_PENDING_LOGINS = 2000


class TooManyLogins(Exception):
    pass


@dataclass(frozen=True)
class UserView:
    id: int
    email: str
    name: str
    role: str

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


def clean_email(email: str) -> str:
    return (email or "").strip().lower()


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _view(user: User) -> UserView:
    return UserView(id=user.id, email=user.email, name=user.name, role=user.role)


# --- logins on their way ---


def begin_login(state: str, code_verifier: str, nonce: str) -> None:
    """Remember a login that has started. Old ones that never came back are removed here."""
    now = datetime.now(timezone.utc)
    with session_scope() as session:
        session.execute(delete(OAuthLogin).where(OAuthLogin.expires_at < now))
        if session.scalar(select(func.count()).select_from(OAuthLogin)) >= MAX_PENDING_LOGINS:
            raise TooManyLogins()
        session.add(OAuthLogin(state_hash=_hash(state), code_verifier=code_verifier, nonce=nonce, expires_at=now + timedelta(minutes=LOGIN_MINUTES)))


def take_login(state: str) -> tuple[str, str] | None:
    """(code_verifier, nonce) of a login that is still valid, and forget it so it works once. None when unknown or old."""
    with session_scope() as session:
        row = session.execute(
            delete(OAuthLogin).where(OAuthLogin.state_hash == _hash(state), OAuthLogin.expires_at > func.now())
            .returning(OAuthLogin.code_verifier, OAuthLogin.nonce)
        ).first()
        return (row[0], row[1]) if row else None


# --- who may sign in ---


def add_member(workspace_id: int, email: str, invited_by: str = "") -> bool:
    """Invite an email to a workspace. Doing it twice changes nothing. Returns True when a new row was added."""
    with session_scope() as session:
        added = session.execute(
            insert(WorkspaceMember).values(workspace_id=workspace_id, email=clean_email(email), invited_by=invited_by)
            .on_conflict_do_nothing(constraint="uq_workspace_members_workspace_id_email").returning(WorkspaceMember.id)
        )
        return added.first() is not None


def remove_member(workspace_id: int, email: str) -> bool:
    with session_scope() as session:
        gone = session.execute(delete(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.email == clean_email(email)))
        return gone.rowcount > 0


def may_sign_in(email: str, owner_emails: tuple[str, ...]) -> bool:
    email = clean_email(email)
    if email in owner_emails:
        return True
    with session_scope() as session:
        return bool(session.scalar(select(exists().where(WorkspaceMember.email == email))))


def sign_in_user(email: str, google_sub: str, name: str, owner_emails: tuple[str, ...]) -> UserView | None:
    """
    The user for a verified Google account, made at the first login. None when this email was not invited, or when the email
    already belongs to another Google account. The owner role follows OWNER_EMAILS at every login.
    """
    email = clean_email(email)
    if not email or not google_sub or not may_sign_in(email, owner_emails):
        return None
    role = "owner" if email in owner_emails else "member"
    now = datetime.now(timezone.utc)
    with session_scope() as session:
        # Two first logins at the same time: the unique email decides, and both then read the one row.
        session.execute(insert(User).values(email=email, name=(name or "")[:200], google_sub=google_sub, role=role).on_conflict_do_nothing(index_elements=["email"]))
        user = session.execute(select(User).where(User.email == email).with_for_update()).scalar_one()
        if user.google_sub not in (None, google_sub):
            return None
        other = session.scalar(select(User.id).where(User.google_sub == google_sub, User.id != user.id))
        if other is not None:
            return None
        user.google_sub = google_sub
        user.role = role
        user.last_login_at = now
        if name and not user.name:
            user.name = name[:200]
        session.flush()
        return _view(user)


# --- sessions ---


def create_session(user_id: int, days: int) -> tuple[str, datetime]:
    """A new session. Returns the token for the cookie (never stored) and when it ends."""
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    ends = now + timedelta(days=days)
    with session_scope() as session:
        session.execute(delete(LoginSession).where(LoginSession.expires_at < now))
        session.add(LoginSession(token_hash=_hash(token), user_id=user_id, expires_at=ends))
    return token, ends


def user_of_session(token: str) -> UserView | None:
    if not token:
        return None
    with session_scope() as session:
        user = session.scalar(
            select(User).join(LoginSession, LoginSession.user_id == User.id).where(LoginSession.token_hash == _hash(token), LoginSession.expires_at > func.now())
        )
        return _view(user) if user else None


def end_session(token: str) -> None:
    if token:
        with session_scope() as session:
            session.execute(delete(LoginSession).where(LoginSession.token_hash == _hash(token)))


# --- who may see a workspace ---


def is_member(user: UserView, workspace_id: int) -> bool:
    """True for an owner (every workspace that exists) and for a member of this workspace."""
    with session_scope() as session:
        if not session.scalar(select(exists().where(Workspace.id == workspace_id))):
            return False
        if user.is_owner:
            return True
        return bool(session.scalar(select(exists().where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.email == user.email))))


def workspace_ids(user: UserView) -> list[int]:
    with session_scope() as session:
        if user.is_owner:
            return list(session.scalars(select(Workspace.id).order_by(Workspace.id)))
        return list(session.scalars(select(WorkspaceMember.workspace_id).where(WorkspaceMember.email == user.email).order_by(WorkspaceMember.workspace_id)))
