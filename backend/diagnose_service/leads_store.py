"""
Storage for captured leads (emails left by users to receive their
diagnosis report), in the leads table (shared.db).

The same email for the same domain is stored once, so a double click or
a retry does not add a second row.
"""

from shared.db.repositories import leads


def _to_serializable(dimensions: list) -> list:
    """
    Convert a list of dimension entries into plain JSON-serializable
    dicts, whether each entry is already a dict or a Pydantic model
    (e.g. DimensionScore) with a `model_dump` method.
    """
    serialized = []
    for entry in dimensions:
        if hasattr(entry, "model_dump"):
            serialized.append(entry.model_dump())
        else:
            serialized.append(entry)
    return serialized


def save_lead(email: str, company_name: str, domain: str, dimensions: list) -> None:
    """Store one lead. Raises shared.db.DatabaseUnavailable when the database cannot be reached."""
    leads.add_lead(email, company_name, domain, _to_serializable(dimensions))
