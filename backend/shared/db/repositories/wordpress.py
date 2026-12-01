"""
The WordPress connection of a workspace. The application password is encrypted before it is written (shared/secret_box.py) and
only `credentials` gives it back in clear text, for the connector. `public` is what the api may show: never the password.
"""

from dataclasses import dataclass

from shared import secret_box
from shared.db.models import WordpressConnection
from shared.db.session import session_scope

PUBLISH_STATUSES = ("draft", "publish")


@dataclass(frozen=True)
class PublicConnection:
    workspace_id: int
    site_url: str
    username: str
    publish_status: str
    has_password: bool = True

    def as_dict(self) -> dict:
        return {"site_url": self.site_url, "username": self.username, "publish_status": self.publish_status, "has_password": self.has_password}


def _public(row: WordpressConnection) -> PublicConnection:
    return PublicConnection(row.workspace_id, row.site_url, row.username, row.publish_status)


def put(workspace_id: int, site_url: str, username: str, password: str | None, publish_status: str) -> PublicConnection:
    """
    Save the connection. `password` None keeps the one already stored (the page never has it to send again). Raises
    secret_box.SecretsKeyMissing before anything is written when there is no key, and ValueError for a bad value.
    """
    if publish_status not in PUBLISH_STATUSES:
        raise ValueError("The post can be saved as a draft or published at once.")
    if not site_url.strip() or not username.strip():
        raise ValueError("Please give the site address and the user name.")
    with session_scope() as session:
        row = session.get(WordpressConnection, workspace_id)
        if password is None or not password.strip():
            if row is None:
                raise ValueError("Please give the application password.")
            secret_box.encrypt("check")  # the key must exist even when only the other fields change
            row.site_url, row.username, row.publish_status = site_url.strip(), username.strip(), publish_status
        else:
            encrypted = secret_box.encrypt(" ".join(password.split()))  # WordPress shows the password in groups of four letters
            if row is None:
                row = WordpressConnection(workspace_id=workspace_id, site_url=site_url.strip(), username=username.strip(), password_encrypted=encrypted, publish_status=publish_status)
                session.add(row)
            else:
                row.site_url, row.username, row.password_encrypted, row.publish_status = site_url.strip(), username.strip(), encrypted, publish_status
        session.flush()
        return _public(row)


def get_public(workspace_id: int) -> PublicConnection | None:
    with session_scope() as session:
        row = session.get(WordpressConnection, workspace_id)
        return _public(row) if row else None


def credentials(workspace_id: int) -> tuple[PublicConnection, str] | None:
    """(the connection, the application password in clear text), or None. Only the connector calls this."""
    with session_scope() as session:
        row = session.get(WordpressConnection, workspace_id)
        if row is None:
            return None
        return _public(row), secret_box.decrypt(row.password_encrypted)


def delete(workspace_id: int) -> bool:
    with session_scope() as session:
        row = session.get(WordpressConnection, workspace_id)
        if row is None:
            return False
        session.delete(row)
        return True
