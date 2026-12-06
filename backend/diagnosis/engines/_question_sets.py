"""
Frozen buyer question sets, one per PRODUCT CATEGORY, plus which
category each company (domain) belongs to. Both live in the database
(shared.db): the question_sets table holds every version of every
category, and the company_categories table holds each company's
category: {category_id, company_name, assigned_on, classified_as,
match_decision, homepage_text_sha256}.

Why per category and not per domain: two companies selling the same
kind of product are measured against the exact same buyer questions,
so their citation_visibility / topic_relevance scores are directly
comparable. Why frozen: a question set never expires and is never
regenerated implicitly (not by time, not by switching machines). A new
version is only ever added explicitly, via
backend/scripts/question_sets.py, or when a diagnosis meets a category
for the first time. Older versions stay, and a stored version is never
changed (a database trigger refuses it). The version in use is the
active one, and a category has at most one.

state/question_sets.json is the seed: backend/scripts/import_local_state.py
copies it into the table once. The service never reads or writes it.
"""

import re

from shared.db.repositories import categories, question_sets


def normalize_domain(domain: str) -> str:
    """'https://www.Example.com/' -> 'example.com', so one company never gets two assignments."""
    value = domain.strip().lower()
    value = re.sub(r"^[a-z]+://", "", value)
    value = value.split("/")[0]
    if value.startswith("www."):
        value = value[len("www."):]
    return value


def slugify_category_name(name: str) -> str:
    """A stable, file-friendly category id derived from the category name."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "category"


def get_company_assignment(domain: str) -> dict | None:
    """The stored category assignment for `domain`, or None if this company has never been classified."""
    return categories.get_assignment(normalize_domain(domain))


def list_categories() -> list[dict]:
    """Every known category as {category_id, category_name, category_description}, sorted by id."""
    return question_sets.list_categories()


def get_category(category_id: str) -> dict | None:
    """The full stored record for `category_id` (all versions), or None."""
    return question_sets.get_category(category_id)


def get_current_question_set(category_id: str) -> dict | None:
    """
    The category's current version merged with its name/description:
    {category_id, category_name, category_description, version,
    questions, status, generated_on, ...}. None if the category or its
    current version is missing.
    """
    record = get_category(category_id)
    if record is None:
        return None
    current = record.get("current_version")
    version = next((v for v in record.get("versions", []) if v.get("version") == current), None)
    if version is None:
        return None
    return {
        "category_id": category_id,
        "category_name": record.get("category_name", ""),
        "category_description": record.get("category_description", ""),
        **version,
    }


def get_companies_in_category(category_id: str) -> list[dict]:
    """[{domain, company_name}] for the real companies of `category_id` (customers and free diagnosis sites), sorted by domain."""
    return categories.list_real_assignments_in_category(category_id)


def save_company_assignment(domain: str, assignment: dict) -> None:
    """Store `domain`'s category assignment. An existing assignment is never overwritten."""
    categories.add_assignment(normalize_domain(domain), assignment)


def create_category(category_name: str, category_description: str, version_record: dict) -> str:
    """
    Store a brand-new category with `version_record` as its version 1,
    and return the category id actually used. If a category with the
    exact same description already exists (e.g. a concurrent diagnosis
    of a similar company got there first), that one is reused and
    nothing is written. Otherwise an id collision on the slug gets a
    numeric suffix.
    """
    return question_sets.create_category(category_name, category_description, version_record)


def add_question_set_version(category_id: str, version_record: dict) -> int:
    """
    Append `version_record` as the next version of `category_id` and make
    it the active one. Older versions are kept. Returns the new version
    number. Raises KeyError if the category doesn't exist.
    """
    return question_sets.add_version(category_id, version_record)
