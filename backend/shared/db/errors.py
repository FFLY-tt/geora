"""Errors raised by the database layer. Their text never contains the connection string."""


class DatabaseUnavailable(Exception):
    """The database cannot be reached or is not configured. The API answers 503 with `PUBLIC_MESSAGE`."""

    PUBLIC_MESSAGE = "The service is busy right now. Please try again in a minute."

    def __init__(self, reason: str = "database unavailable"):
        # `reason` is a short fixed phrase written by us, never the text of the driver error.
        super().__init__(reason)
        self.reason = reason
