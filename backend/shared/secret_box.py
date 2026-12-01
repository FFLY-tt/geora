"""
Encryption of the secrets kept for a workspace, for example the application password of a WordPress site. A symmetric Fernet
key from SECRETS_KEY is used. The owner makes the key once and puts it in backend/.env:

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Without a valid key `encrypt` and `decrypt` raise SecretsKeyMissing with a plain message, so nothing is stored in clear text and no
connector works. A value that was encrypted with another key cannot be read (SecretsUnreadable). The key and the clear text never
appear in a message or a log.
"""

from cryptography.fernet import Fernet, InvalidToken

from shared.config import settings


class SecretsKeyMissing(Exception):
    """SECRETS_KEY is not set or is not a valid key. The message is plain."""


class SecretsUnreadable(Exception):
    """A stored secret cannot be read with the current key."""


def _cipher() -> Fernet:
    key = settings.secrets_key_value()
    if not key:
        raise SecretsKeyMissing("SECRETS_KEY is not set, so no secret can be stored or used.")
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError):
        raise SecretsKeyMissing("SECRETS_KEY is not a valid key.") from None


def encrypt(value: str) -> str:
    return _cipher().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _cipher().decrypt(token.encode()).decode()
    except InvalidToken:
        raise SecretsUnreadable("A stored secret cannot be read with the current SECRETS_KEY.") from None
