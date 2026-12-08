"""
Shared Pydantic data models used across the API layer and the engines.

Keeping these in one place ensures every engine returns a result shaped
exactly the way the API contract expects.
"""

from pydantic import BaseModel, Field, field_validator

from shared.input_checks import check_company_name, check_domain, check_email


class DiagnosisRequest(BaseModel):
    """Incoming request body for POST /api/diagnose."""

    domain: str = Field(..., description="Target company domain, e.g. 'example.com'.")
    company_name: str = Field(..., description="Target company name, e.g. 'Example Inc.'.")
    competitors: str | None = Field(
        None,
        description="Optional. Up to 5 competitors, comma separated, each 'Name' or 'Name (domain.com)'. Counted in the answers already collected; no extra AI calls.",
    )

    turnstile_token: str | None = Field(None, max_length=2048, description="The token the page got from Cloudflare Turnstile.")

    @field_validator("domain")
    @classmethod
    def _domain_is_a_website_address(cls, value: str) -> str:
        return check_domain(value)

    @field_validator("company_name")
    @classmethod
    def _company_name_is_usable(cls, value: str) -> str:
        return check_company_name(value)


class DimensionScore(BaseModel):
    """
    Result of a single diagnostic dimension (one engine).

    `score` must be an integer from 0 to 100, or -1 when the engine could
    not obtain enough real data to compute a meaningful score. In that
    case `details` must explain why (see each engine's docstring) instead
    of a fabricated number.
    """

    dimension: str = Field(..., description="Name of the diagnostic dimension, e.g. 'citation_visibility'.")
    score: int = Field(..., description="Score from 0 to 100, or -1 if the score could not be determined.")
    details: dict = Field(default_factory=dict, description="Raw evidence and reasoning backing the score.")


class DiagnosisResponse(BaseModel):
    """The result of one diagnosis: the body of GET /api/diagnoses/{id} once it is done."""

    company_name: str = Field(..., description="Target company name, echoed back from the request.")
    domain: str = Field(..., description="Target company domain, echoed back from the request.")
    dimensions: list[DimensionScore] = Field(..., description="One DimensionScore per diagnostic engine.")
    cached_at: str = Field(
        ...,
        description="ISO 8601 timestamp of when this result was computed. Results for a domain are reused as-is for FREE_RESULT_TTL_DAYS days (7); there is no way to force a recompute.",
    )
    fresh_until: str | None = Field(
        None,
        description="ISO 8601 timestamp from which a fresh check of this domain runs again. Until then the same result is returned.",
    )
    normal_range: dict | None = Field(
        None,
        description="The normal range of the mention count: {low, high, total}, whole counts out of total answers, from a bootstrap by question (diagnosis/normal_range.py). Null when there are no answers to count.",
    )
    answer_engine: str = Field(
        "perplexity",
        description="Which AI answered the buyer questions: perplexity or vertex_gemini. A result is only ever reused for the same engine. Results stored before this field existed were all made with perplexity.",
    )
    answer_engine_method: str = Field(
        "v1",
        description="The version of how the answer engine was asked (ANSWER_ENGINE_METHODS). A stored result is only reused for the same version.",
    )
    previous_scores: dict[str, int] | None = Field(
        None,
        description="Map of dimension name to score from the last time this domain was checked, before this run. Only populated when this response is a fresh recompute (not a cache hit) and a prior result exists; null otherwise.",
    )
    source_layers: dict | None = Field(
        None,
        description="Layered diagnosis: for each kind of website AI cited (reference, review_media, community, own_site, other_companies), how much AI relied on it, how often the company showed up there, and the gap. Null when AI cited no sources at all.",
    )
    source_bars: dict | None = Field(
        None,
        description="The bars of 'Where AI looked for answers': per kind of website its name, the pages we opened, how many of them mention the company, and how many pages could not be opened or were not tried; plus the longest bar and the kind where the most is missing. Counted by page. Null when AI used no sources.",
    )
    first_steps: list[str] = Field(
        default_factory=list,
        description="'What we would do first': up to three one sentence tasks from the planning rules, made from this result alone. Empty when the rules give none.",
    )
    contact_url: str = Field("", description="Where the button 'Talk to us about weekly tracking' goes. Empty means no button.")
    site_readiness: dict | None = Field(
        None,
        description="'Is your website ready for AI?': the four checks with score and level, the total (average), its level, the closing sentence and the checks to fix first.",
    )
    provenance: dict | None = Field(
        None,
        description="What this result was computed from: run_date, method_versions per dimension, question_set (category_id, version, status), and pages read per dimension with text hashes.",
    )
    previous_citation_interval: dict | None = Field(
        None,
        description="The previous result's citation mention count and Wilson 95% interval {mentions, total, ci_low, ci_high}, or null. Overlapping intervals mean a change is within the margin of error.",
    )
    competitors: list[dict] | None = Field(
        None,
        description="The competitors this result was counted for, [{name, domain}], or null when none were given.",
    )
    competitor_comparison: dict | None = Field(
        None,
        description="Null when no competitors were given. Otherwise {competitors, entries}: entries holds the company and each competitor with mentions, total (answers counted) and the answer sentence of every mention, sorted by mentions, highest first.",
    )
    previous_provenance: dict | None = Field(
        None,
        description="The provenance of the previous result whose scores are in previous_scores, or null if unknown. Scores are only comparable when method and question set versions match.",
    )


class NotifyRequest(BaseModel):
    """Incoming request body for POST /api/diagnoses/{id}/notify: where to send the result of a diagnosis that waits."""

    email: str = Field(..., description="Email address to send the result to.")

    @field_validator("email")
    @classmethod
    def _email_looks_right(cls, value: str) -> str:
        return check_email(value)


class LeadCaptureRequest(BaseModel):
    """Incoming request body for POST /api/capture-lead."""

    email: str = Field(..., description="Email address left by the user to receive the full report.")
    company_name: str = Field(..., description="Target company name from the diagnosis the user viewed.")
    domain: str = Field(..., description="Target company domain from the diagnosis the user viewed.")
    dimensions: list[DimensionScore] = Field(..., description="Diagnosis dimensions the user was viewing when they left their email.")

    @field_validator("email")
    @classmethod
    def _email_looks_right(cls, value: str) -> str:
        return check_email(value)

    @field_validator("domain")
    @classmethod
    def _domain_is_a_website_address(cls, value: str) -> str:
        return check_domain(value)

    @field_validator("company_name")
    @classmethod
    def _company_name_is_usable(cls, value: str) -> str:
        return check_company_name(value)
