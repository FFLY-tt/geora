"""Pydantic request/response models for the agent routes."""

from pydantic import BaseModel, Field, field_validator

from shared.input_checks import check_company_name, check_domain


class _CheckedSiteRequest(BaseModel):
    """A request that names a company and its website. Both are checked before any request leaves our servers."""

    @field_validator("domain", check_fields=False)
    @classmethod
    def _domain_is_a_website_address(cls, value: str) -> str:
        return check_domain(value)

    @field_validator("company_name", check_fields=False)
    @classmethod
    def _company_name_is_usable(cls, value: str) -> str:
        return check_company_name(value)


class TechnicalPackageRequest(_CheckedSiteRequest):
    """Incoming request body for POST /api/technical-package."""

    domain: str = Field(..., description="Target company domain, e.g. 'example.com'.")
    company_name: str = Field(..., description="Target company name, e.g. 'Example Inc.'.")


class TechnicalPackageResponse(BaseModel):
    """Full response body for POST /api/technical-package."""

    domain: str = Field(..., description="Target company domain, echoed back from the request.")
    company_name: str = Field(..., description="Target company name, echoed back from the request.")
    json_ld: dict = Field(..., description="Generated Organization/SoftwareApplication JSON-LD, or an insufficient_data status.")
    llms_txt: dict = Field(..., description="Generated llms.txt content and metadata, or an insufficient_data status.")
    robots_txt: dict = Field(..., description="robots.txt suggestions for AI crawlers, or an insufficient_data status.")
    cached_at: str = Field(..., description="ISO 8601 timestamp of when this result was computed. Reused as-is for 24 hours per domain.")


class AnswerCapsuleRequest(_CheckedSiteRequest):
    """Incoming request body for POST /api/answer-capsules."""

    domain: str = Field(..., description="Target company domain, e.g. 'example.com'.")
    company_name: str = Field(..., description="Target company name, e.g. 'Example Inc.'.")
    questions: list[str] | None = Field(
        None,
        description="Optional brand-free customer questions already generated elsewhere (e.g. by a prior diagnosis run). If omitted, a fresh set is generated here.",
    )


class AnswerCapsuleResponse(BaseModel):
    """Full response body for POST /api/answer-capsules."""

    domain: str = Field(..., description="Target company domain, echoed back from the request.")
    company_name: str = Field(..., description="Target company name, echoed back from the request.")
    status: str = Field(..., description="'ok' if capsule generation ran, 'insufficient_data' if it could not start at all (e.g. homepage unreachable).")
    reason: str | None = Field(None, description="Present when status is 'insufficient_data'.")
    capsules: list[dict] = Field(default_factory=list, description="One capsule per question. A per-question failure is marked generation_failed rather than dropped.")
    cached_at: str = Field(..., description="ISO 8601 timestamp of when this result was computed. Reused as-is for 24 hours per domain.")
