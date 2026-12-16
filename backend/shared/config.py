"""
Centralized application configuration.

All environment variables are read exactly once, here, via python-dotenv.
Every other module must import the shared `settings` object instead of
calling `os.getenv` / `os.environ` directly.
"""

import os
from dataclasses import dataclass, field, fields
from pathlib import Path

from dotenv import dotenv_values, load_dotenv
from pydantic import SecretStr

# Load variables from backend/.env (shared by every service under
# backend/, one API-key set for all of them) rather than a cwd-relative
# .env, so every process finds it whatever its working directory. No-op in production, where the
# variables are already injected by the platform.
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
# In a test run only the address of the database is taken from the file, so a value that a person set for development (the
# answer engine, a key, the admin token) can never change what a test does. CI has no file at all, so this makes both the same.
TEST_ENV_NAMES = ("DATABASE_URL", "TEST_DATABASE_URL")


def _load_env_file() -> None:
    if os.getenv("GEORA_ENV", "").strip().lower() == "test":
        for name, value in dotenv_values(_ENV_FILE).items():
            if name in TEST_ENV_NAMES and value and name not in os.environ:
                os.environ[name] = value
    else:
        load_dotenv(_ENV_FILE)


_load_env_file()


@dataclass(frozen=True)
class OutboundSettings:
    """
    Limits for every request that leaves our servers (shared/outbound_http.py).

    These are starting points chosen by us, not measured values. Each can be
    changed with the environment variable named OUTBOUND_<FIELD_NAME_UPPER>
    without a code change, for example OUTBOUND_MAX_RETRIES=3.
    """

    # Time to open the connection, time to wait for the next piece of the
    # answer, and the most time one attempt may take in total (redirects and
    # reading the body included).
    connect_timeout_seconds: float = 10.0
    read_timeout_seconds: float = 20.0
    total_timeout_seconds: float = 60.0

    # Gemini on Vertex AI thinks before it answers, so one answer can take longer than the normal limits (one took 61 seconds).
    vertex_gemini_read_timeout_seconds: float = 90.0
    vertex_gemini_total_timeout_seconds: float = 120.0

    # DeepSeek reasons before it answers, so reading a whole draft can take longer than the normal limits (one took 37 seconds).
    deepseek_read_timeout_seconds: float = 120.0
    deepseek_total_timeout_seconds: float = 150.0

    # Retries after the first try, only for timeouts, connection errors, 429 and 5xx.
    max_retries: int = 2
    backoff_base_seconds: float = 0.5
    backoff_max_seconds: float = 8.0
    # A Retry-After longer than this is not waited for: the answer is returned as it is.
    retry_after_cap_seconds: float = 30.0

    max_redirects: int = 10
    # A body longer than this is cut off after this many (decoded) bytes.
    max_response_bytes: int = 5 * 1024 * 1024

    # How many requests may be in flight at once, per provider and per web host.
    perplexity_concurrency: int = 5
    deepseek_concurrency: int = 5
    # Vertex answers 429 when too many requests come in one minute, so fewer at once than the others.
    vertex_gemini_concurrency: int = 3
    web_concurrency: int = 12
    other_concurrency: int = 5
    # Applies to the provider "web" only: at most this many at once to one third party host.
    per_host_concurrency: int = 2
    # How long a request may wait for a free slot before it gives up.
    queue_wait_seconds: float = 300.0

    # The most time ONE CALL may take in all: waiting for a place, every try, every wait between tries, and reading. A call over this
    # is given up and counts as not answered. (The limits above are per try, so three tries used to be able to take three times as long.)
    vertex_gemini_call_limit_seconds: float = 240.0
    deepseek_call_limit_seconds: float = 300.0
    call_limit_seconds: float = 150.0
    # Finding the address of a host may take no longer than this. The system call has no limit of its own and can hang.
    dns_timeout_seconds: float = 5.0

    def timeouts_for(self, provider: str) -> tuple[float, float]:
        """(time to wait for the next piece of the answer, the most time one attempt may take) for `provider`."""
        if provider == "vertex_gemini":
            return self.vertex_gemini_read_timeout_seconds, self.vertex_gemini_total_timeout_seconds
        if provider == "deepseek":
            return self.deepseek_read_timeout_seconds, self.deepseek_total_timeout_seconds
        return self.read_timeout_seconds, self.total_timeout_seconds

    def call_limit_for(self, provider: str) -> float:
        """The most time one call to `provider` may take in total, tries and waits included."""
        if provider == "vertex_gemini":
            return self.vertex_gemini_call_limit_seconds
        if provider == "deepseek":
            return self.deepseek_call_limit_seconds
        return self.call_limit_seconds

    def concurrency_for(self, provider: str) -> int:
        """The most requests in flight at once for `provider`."""
        return {
            "perplexity": self.perplexity_concurrency,
            "deepseek": self.deepseek_concurrency,
            "vertex_gemini": self.vertex_gemini_concurrency,
            "web": self.web_concurrency,
        }.get(provider, self.other_concurrency)


@dataclass(frozen=True)
class Settings:
    """Immutable snapshot of the application configuration."""

    # Secrets are SecretStr: printing, repr, logs and error texts show only '**********'.
    # A plain str given to the constructor (tests) is wrapped. Read a value with the methods below.
    perplexity_api_key: SecretStr | None
    deepseek_api_key: SecretStr | None
    anthropic_api_key: SecretStr | None = None
    contact_email: str | None = None

    # --- Perplexity API ---------------------------------------------------
    perplexity_api_base_url: str = "https://api.perplexity.ai"
    perplexity_model: str = "sonar"

    # --- DeepSeek API -------------------------------------------------------
    deepseek_api_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-flash"

    # --- Google Vertex AI (Gemini with Google Search grounding) -------------
    # Development engine for the owner's Mac only: it signs in with the Application Default Credentials of
    # `gcloud auth application-default login`, so there is no key. Which engine runs on the VPS is decided later.
    # The project and the region are not secrets. The model is chosen in the environment, never in code.
    vertex_project_id: str = ""
    vertex_location: str = "global"
    # Checked on 2026-11-29 with one small grounded call: gemini-3.5-flash answered with search results. The newer
    # gemini-3.8-flash answered without any (three tries), gemini-3.7-flash timed out and gemini-3.6-flash was not found.
    vertex_model: str = "gemini-3.5-flash"
    # How much the model thinks before it answers (thinkingLevel). Thinking tokens are billed as output, so the lowest
    # level that works is the default. Empty means the model's own default. Changing it changes the answers.
    vertex_thinking_level: str = "minimal"

    # Which model writes drafts for tasks: one of DRAFT_WRITERS. Vertex is the development writer (Google credit).
    # "anthropic" is only a place held for the Batch API (D15): choosing it makes a draft refuse to start.
    draft_writer: str = "vertex_gemini"
    # Writing needs a little more thinking than answering a question, so this is apart from vertex_thinking_level.
    draft_thinking_level: str = "low"
    # The most tokens one draft may write (thinking included). It is the cap of the cost of one draft.
    draft_max_output_tokens: int = 12000

    # The most diagnoses per UTC day that may start with the vertex_gemini engine. Over it, new ones are refused.
    gemini_max_diagnoses_per_day: int = 10

    # Which AI answers the customer questions: one of ANSWER_ENGINES. Part of every result and every cache key.
    answer_engine: str = "perplexity"

    # --- Anthropic API ------------------------------------------------------
    anthropic_api_base_url: str = "https://api.anthropic.com"
    anthropic_model: str = "claude-sonnet-5-5"

    # Reserved (decision D14): a key of the customer's own per workspace. Not built and not offered.
    # While it is False every call uses our keys. Turning it on does nothing yet but stop the call.
    workspace_own_keys_enabled: bool = False

    # --- HTTP client tuning -------------------------------------------------
    http_user_agent: str = "Geora-Diagnostic-Bot/1.0 (+https://github.com/FFLY-tt/geora)"
    outbound: OutboundSettings = OutboundSettings()

    # Front end origins allowed to call the API (CORS). None means the
    # service uses its own local development defaults. Set ALLOWED_ORIGINS
    # to a comma separated list of full origins in any real deployment.
    allowed_origins: tuple[str, ...] | None = None

    # Free diagnosis limits (decision D20). Only stored here for now; the
    # limit logic is built in T4.2.
    free_diagnosis_daily_budget_usd: float = 5.0
    free_diagnosis_per_ip_per_day: int = 3
    # The technical package and the answer capsules (signed in owners only): new runs a day for one workspace, and for all workspaces together.
    agent_tool_per_workspace_per_day: int = 10
    agent_tool_total_per_day: int = 60
    # Reports prepared for a company that was not asked (api/prospect_routes.py): the most they may spend together in one UTC day,
    # how many days a share link works, and where the button "Talk to us about weekly tracking" goes (CONTACT_URL, a booking link later;
    # empty means a mail to the first of OWNER_EMAILS).
    prospect_daily_budget_usd: float = 20.0
    prospect_link_days: int = 30
    contact_url: str = ""
    # The lines of work that are open to customers. "What we would do first" lists only tasks of these lines, so a prospect is never told about work
    # that does not exist yet. content: pages and comparison pages. technical: fixes for how AI reads the site. links: lists, guides, reviews and
    # discussions on other sites (after the launch). ENABLED_WORK_LINES="content,technical,links".
    enabled_work_lines: tuple[str, ...] = ("content", "technical")
    # Emails left and new kinds of product put up for review, per IP per day (the same counters as the free checks).
    lead_per_ip_per_day: int = 10
    # The most calls a provider may get in one UTC day, as {provider: number}. The last guard after every other limit. A provider that
    # is not listed has no limit. PROVIDER_DAILY_CALL_LIMITS="perplexity:3000,deepseek:6000,vertex_gemini:4000".
    provider_daily_call_limits: dict = field(default_factory=lambda: {"perplexity": 1500, "deepseek": 3000, "vertex_gemini": 1000})
    # Cloudflare Turnstile. The site key goes to the page, the secret key checks the token. With no secret key the check is skipped,
    # and that is refused when GEORA_ENV=production (the start stops). Cloudflare publishes test keys that always pass, see .env.example.
    turnstile_site_key: str = ""
    turnstile_secret_key: SecretStr | None = None
    # IPs are kept only as a salted hash. The salt must be set in production.
    ip_hash_salt: SecretStr | None = None
    # Behind a proxy the address of the visitor is the last one in X-Forwarded-For. Only turn this on when a proxy we run is in front.
    trust_forwarded_for: bool = False
    # The health check says "backup is too old" when the newest good backup is older than this (production only).
    backup_max_age_hours: float = 36.0

    # How many days the free result of one domain is kept and returned again for the same domain (docs/08, 3.6).
    free_result_ttl_days: int = 7

    # Paid tracking (docs/08, sections 3.2 and 3.3): the days between the two rounds of a baseline, and the smallest share of the
    # expected answers that must come back for a round to count.
    tracking_baseline_gap_days: float = 2
    tracking_min_answer_share: float = 0.9
    # A diagnosis or a round with no call or answer finished for this long is stalled: it is put back in the queue (worker/watchdog.py).
    diagnosis_stall_seconds: float = 600.0
    tracking_round_stall_seconds: float = 1800.0
    # The rolling rate looks at this many rounds. A baseline under this rate is the state "not yet mentioned".
    tracking_trend_window: int = 4
    tracking_not_mentioned_below: float = 0.05

    # The fewest answers (out of 15) that must come back for a diagnosis to go on. Under it the diagnosis fails and
    # no more paid calls are made.
    min_successful_answers: int = 10

    # PostgreSQL connection string. Read only from DATABASE_URL, never logged.
    database_url: SecretStr | None = None
    # The token of the founder's own tools (fact library routes). Until login exists (T4.1) those routes only work with it.
    admin_token: SecretStr | None = None
    # Sign in with Google (OAuth 2.0 and OpenID Connect). All three are needed; without them the login page says it is not set up.
    google_oauth_client_id: str = ""
    google_oauth_client_secret: SecretStr | None = None
    # The one address Google sends the person back to. It is fixed here, never taken from a request.
    oauth_redirect_url: str = ""
    # Emails (lower case) of the founder and the team. The first login of one of them makes an owner.
    owner_emails: tuple[str, ...] = ()
    # How long a login lasts, in days.
    session_days: int = 14
    # The key that encrypts the secrets kept for a workspace (the application password of a WordPress site). A Fernet key, made by the
    # owner (see shared/secret_box.py). Without it nothing is stored and the connectors refuse to work.
    secrets_key: SecretStr | None = None
    # Lets the WordPress connector reach a site on this machine over http. For tests on a laptop only, never on a server.
    wordpress_allow_local: bool = False

    def __post_init__(self):
        for name in ("perplexity_api_key", "deepseek_api_key", "anthropic_api_key", "database_url", "admin_token", "secrets_key", "google_oauth_client_secret"):
            value = getattr(self, name)
            if isinstance(value, str):
                object.__setattr__(self, name, SecretStr(value))

    def perplexity_key(self) -> str:
        """The Perplexity key as plain text, for the one place that builds the request header. Empty when not set."""
        return self.perplexity_api_key.get_secret_value() if self.perplexity_api_key else ""

    def deepseek_key(self) -> str:
        """The DeepSeek key as plain text, for the one place that builds the request header. Empty when not set."""
        return self.deepseek_api_key.get_secret_value() if self.deepseek_api_key else ""

    def anthropic_key(self) -> str:
        """The Anthropic key as plain text, for the one place that builds the request header. Empty when not set."""
        return self.anthropic_api_key.get_secret_value() if self.anthropic_api_key else ""

    def has_answer_engine_key(self) -> bool:
        """True when the chosen answer engine can be called: a key for Perplexity, a project and a model for Vertex."""
        if self.answer_engine == "vertex_gemini":
            return bool(self.vertex_project_id) and bool(self.vertex_model)
        return bool(self.perplexity_api_key)

    def secrets_key_value(self) -> str:
        """The key as plain text, only to build the cipher. Empty when not set."""
        return self.secrets_key.get_secret_value() if self.secrets_key else ""

    def turnstile_secret_value(self) -> str:
        return self.turnstile_secret_key.get_secret_value() if self.turnstile_secret_key else ""

    def ip_salt_value(self) -> str:
        """The salt of the IP hashes. A fixed development value when none is set (production refuses to start without one)."""
        return self.ip_hash_salt.get_secret_value() if self.ip_hash_salt else "development-salt"

    def admin_token_value(self) -> str:
        """The admin token as plain text, only to compare with the one sent. Empty when not set."""
        return self.admin_token.get_secret_value() if self.admin_token else ""

    def google_secret_value(self) -> str:
        """The Google client secret as plain text, only for the token request. Empty when not set."""
        return self.google_oauth_client_secret.get_secret_value() if self.google_oauth_client_secret else ""

    def google_login_ready(self) -> bool:
        """True when the three Google settings are all there."""
        return bool(self.google_oauth_client_id and self.google_secret_value() and self.oauth_redirect_url)

    def database_url_value(self) -> str | None:
        """The connection string as plain text, only for creating the engine. Never log it."""
        return self.database_url.get_secret_value() if self.database_url else None

    def contact_target(self) -> str:
        """Where the contact button goes: CONTACT_URL, else a mail to the first owner, else nothing (the page then shows no button)."""
        if self.contact_url:
            return self.contact_url
        return f"mailto:{self.owner_emails[0]}" if self.owner_emails else ""

    def cors_origins(self, defaults: tuple[str, ...]) -> list[str]:
        """The front end origins allowed to call the API: ALLOWED_ORIGINS when it is set, else the service's local development `defaults`."""
        return list(self.allowed_origins if self.allowed_origins is not None else defaults)

    def has_perplexity_key(self) -> bool:
        """Return True if a Perplexity API key is configured."""
        return bool(self.perplexity_api_key)

    def has_deepseek_key(self) -> bool:
        """Return True if a DeepSeek API key is configured."""
        return bool(self.deepseek_api_key)


def running_in_test() -> bool:
    """True when GEORA_ENV=test. Read each time, so a test runner may set it late. The tests and CI set it."""
    return os.getenv("GEORA_ENV", "").strip().lower() == "test"


def running_in_production() -> bool:
    """True when GEORA_ENV=production."""
    return os.getenv("GEORA_ENV", "").strip().lower() == "production"


def _secret(name: str) -> SecretStr | None:
    value = os.getenv(name)
    return SecretStr(value) if value else None


def _load_outbound() -> OutboundSettings:
    """OutboundSettings with any OUTBOUND_<FIELD> environment overrides applied. A bad value stops the start with its name."""
    overrides = {}
    for field in fields(OutboundSettings):
        raw = os.getenv(f"OUTBOUND_{field.name.upper()}")
        if raw is None or raw.strip() == "":
            continue
        kind = type(getattr(OutboundSettings, field.name))
        try:
            value = kind(raw.strip())
        except ValueError:
            raise ValueError(f"OUTBOUND_{field.name.upper()} must be a {kind.__name__}, got {raw!r}") from None
        if value < 0:
            raise ValueError(f"OUTBOUND_{field.name.upper()} must not be negative")
        overrides[field.name] = value
    return OutboundSettings(**overrides)


def _load_allowed_origins() -> tuple[str, ...] | None:
    """ALLOWED_ORIGINS as a tuple of full origins, or None when it is not set."""
    raw = os.getenv("ALLOWED_ORIGINS")
    if raw is None or raw.strip() == "":
        return None
    origins = tuple(item.strip().rstrip("/") for item in raw.split(",") if item.strip())
    for origin in origins:
        if origin == "*" or not origin.startswith(("http://", "https://")):
            raise ValueError("ALLOWED_ORIGINS must be a comma separated list of full origins such as https://app.example.com")
    return origins


def _load_number(name: str, kind: type, default):
    """A non negative number from the environment variable `name`, or `default` when it is not set."""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = kind(raw.strip())
    except ValueError:
        raise ValueError(f"{name} must be a {kind.__name__}") from None
    if value < 0:
        raise ValueError(f"{name} must not be negative")
    return value


ANSWER_ENGINES = ("perplexity", "vertex_gemini")
DRAFT_WRITERS = ("vertex_gemini", "anthropic")

# How the answers of each engine are asked. A change in how an engine is asked changes its answers, so it gets a new
# version here. It is part of the job key, of the provenance and of the stored result, and a stored result is only served
# for the version that made it. Results stored before this existed count as v1.
#   vertex_gemini v1: the model's own thinking level. v2: the thinking level of VERTEX_GEMINI_THINKING_LEVEL (minimal).
ANSWER_ENGINE_METHODS = {"perplexity": "v1", "vertex_gemini": "v2"}


def _load_answer_engine() -> str:
    """ANSWER_ENGINE, perplexity when it is not set. Anything else stops the start with a plain message."""
    value = (os.getenv("ANSWER_ENGINE") or "perplexity").strip().lower()
    if value not in ANSWER_ENGINES:
        raise ValueError(f"ANSWER_ENGINE must be one of {', '.join(ANSWER_ENGINES)}")
    # Production uses vertex_gemini too, so the free diagnosis and the weekly tracking use the same yardstick as the baselines. In production
    # the service account file it needs is checked at the start (production_problems).
    return value


def _load_draft_writer() -> str:
    """DRAFT_WRITER, vertex_gemini when it is not set. Anything else stops the start with a plain message."""
    value = (os.getenv("DRAFT_WRITER") or "vertex_gemini").strip().lower()
    if value not in DRAFT_WRITERS:
        raise ValueError(f"DRAFT_WRITER must be one of {', '.join(DRAFT_WRITERS)}")
    return value


WORK_LINES = ("content", "technical", "links")


def _load_work_lines() -> tuple[str, ...]:
    """ENABLED_WORK_LINES as a tuple of known lines. A name that is not a line stops the start with a plain message."""
    raw = os.getenv("ENABLED_WORK_LINES")
    if raw is None:
        return ("content", "technical")
    names = tuple(n.strip().lower() for n in raw.split(",") if n.strip())
    unknown = [n for n in names if n not in WORK_LINES]
    if unknown:
        raise ValueError("ENABLED_WORK_LINES must be a list of: " + ", ".join(WORK_LINES))
    return names


def _load_provider_limits() -> dict:
    """PROVIDER_DAILY_CALL_LIMITS as {provider: number}. A bad value stops the start with a plain message."""
    raw = (os.getenv("PROVIDER_DAILY_CALL_LIMITS") or "").strip()
    limits = {"perplexity": 1500, "deepseek": 3000, "vertex_gemini": 1000}
    for part in [p for p in raw.split(",") if p.strip()]:
        name, _, number = part.partition(":")
        try:
            limits[name.strip()] = int(number)
        except ValueError:
            raise ValueError("PROVIDER_DAILY_CALL_LIMITS must look like perplexity:3000,deepseek:6000") from None
        if limits[name.strip()] < 0:
            raise ValueError("PROVIDER_DAILY_CALL_LIMITS must not be negative")
    return limits


# Cloudflare's published test keys: the secret keys that start with these always pass or always fail. Never right for a real server.
_TURNSTILE_TEST_SECRET_PREFIXES = ("1x0000", "2x0000", "3x0000")


def _check_abuse_settings(site_key: str, secret: SecretStr | None, salt: SecretStr | None) -> None:
    """In production the checks against abuse must be real: a Turnstile key pair that is not a test pair, and a salt."""
    if not running_in_production():
        return
    secret_text = secret.get_secret_value() if secret else ""
    if not secret_text or not site_key:
        raise ValueError("TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY must be set when GEORA_ENV=production")
    if secret_text.startswith(_TURNSTILE_TEST_SECRET_PREFIXES) or site_key.startswith(("1x0000", "2x0000", "3x0000")):
        raise ValueError("The Turnstile test keys are refused when GEORA_ENV=production")
    if not salt or not salt.get_secret_value():
        raise ValueError("IP_HASH_SALT must be set when GEORA_ENV=production")


def production_problems(config: "Settings", environ=None) -> list[str]:
    """
    What a production server is missing, one plain line for each, so the owner can fix them all in one go. Empty when nothing is missing.
    `environ` is only for the names that must be written on purpose, not left to a default (ENABLED_WORK_LINES, TRUST_FORWARDED_FOR).
    """
    environ = os.environ if environ is None else environ
    problems = []

    def need(name: str, present: bool, why: str = "") -> None:
        if not present:
            problems.append(f"{name} is not set" + (f": {why}" if why else ""))

    need("DATABASE_URL", bool(config.database_url))
    need("SECRETS_KEY", bool(config.secrets_key), "the keys of customers could not be stored")
    need("GOOGLE_OAUTH_CLIENT_ID", bool(config.google_oauth_client_id), "nobody could sign in")
    need("GOOGLE_OAUTH_CLIENT_SECRET", bool(config.google_oauth_client_secret), "nobody could sign in")
    need("OAUTH_REDIRECT_URL", bool(config.oauth_redirect_url), "the sign in could not come back")
    need("OWNER_EMAILS", bool(config.owner_emails), "nobody could open /admin")
    need("CONTACT_URL", bool(config.contact_url), "the result page sends it to every visitor, so use a shared address or a booking link")
    need("ENABLED_WORK_LINES", bool((environ.get("ENABLED_WORK_LINES") or "").strip()), "write the open lines of work on purpose")
    need("TRUST_FORWARDED_FOR", (environ.get("TRUST_FORWARDED_FOR") or "").strip() != "", "behind the proxy every visitor would look like one IP")
    if config.answer_engine == "perplexity":
        need("PERPLEXITY_API_KEY", bool(config.perplexity_api_key), "the free diagnosis could not ask questions")
    if "vertex_gemini" in (config.answer_engine, config.draft_writer):
        need("VERTEX_PROJECT_ID", bool(config.vertex_project_id), "Gemini needs the Google Cloud project")
        path = (environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
        need("GOOGLE_APPLICATION_CREDENTIALS", bool(path), "Gemini on a server signs in with a service account file, not with a person")
        if path and not os.path.isfile(path):
            problems.append("GOOGLE_APPLICATION_CREDENTIALS names a file that does not exist in this container")
        elif path and not os.access(path, os.R_OK):
            problems.append("GOOGLE_APPLICATION_CREDENTIALS names a file that this user cannot read: on the server, chown it to 10001:10001")
    need("DEEPSEEK_API_KEY", bool(config.deepseek_api_key), "the free diagnosis could not judge pages")
    return problems


def _check_production_settings(config: "Settings") -> None:
    """In production the start stops, and says every missing setting at once. The turnstile and salt checks have their own messages."""
    if not running_in_production():
        return
    problems = production_problems(config)
    try:  # the Turnstile pair and the salt, so the owner sees every missing thing in one message
        _check_abuse_settings(config.turnstile_site_key, config.turnstile_secret_key, config.ip_hash_salt)
    except ValueError as error:
        problems.append(str(error))
    if problems:
        raise ValueError("The production settings are not complete. " + "; ".join(problems))


def _load_settings() -> Settings:
    """Build a Settings instance from the current process environment."""
    return Settings(
        perplexity_api_key=_secret("PERPLEXITY_API_KEY"),
        deepseek_api_key=_secret("DEEPSEEK_API_KEY"),
        contact_email=os.getenv("CONTACT_EMAIL") or None,
        outbound=_load_outbound(),
        allowed_origins=_load_allowed_origins(),
        free_diagnosis_daily_budget_usd=_load_number("FREE_DIAGNOSIS_DAILY_BUDGET_USD", float, 5.0),
        free_diagnosis_per_ip_per_day=_load_number("FREE_DIAGNOSIS_PER_IP_PER_DAY", int, 3),
        prospect_daily_budget_usd=_load_number("PROSPECT_DAILY_BUDGET_USD", float, 20.0),
        prospect_link_days=_load_number("PROSPECT_LINK_DAYS", int, 30),
        contact_url=(os.getenv("CONTACT_URL") or "").strip(),
        enabled_work_lines=_load_work_lines(),
        agent_tool_per_workspace_per_day=_load_number("AGENT_TOOL_PER_WORKSPACE_PER_DAY", int, 10),
        agent_tool_total_per_day=_load_number("AGENT_TOOL_TOTAL_PER_DAY", int, 60),
        anthropic_api_key=_secret("ANTHROPIC_API_KEY"),
        vertex_project_id=(os.getenv("VERTEX_PROJECT_ID") or "").strip(),
        vertex_location=(os.getenv("VERTEX_LOCATION") or "global").strip(),
        vertex_model=(os.getenv("VERTEX_GEMINI_MODEL") or "gemini-3.5-flash").strip(),
        vertex_thinking_level=(os.getenv("VERTEX_GEMINI_THINKING_LEVEL") or "minimal").strip().lower(),
        gemini_max_diagnoses_per_day=_load_number("GEMINI_MAX_DIAGNOSES_PER_DAY", int, 10),
        answer_engine=_load_answer_engine(),
        draft_writer=_load_draft_writer(),
        draft_thinking_level=(os.getenv("DRAFT_THINKING_LEVEL") or "low").strip().lower(),
        draft_max_output_tokens=_load_number("DRAFT_MAX_OUTPUT_TOKENS", int, 12000),
        min_successful_answers=_load_number("MIN_SUCCESSFUL_ANSWERS", int, 10),
        free_result_ttl_days=_load_number("FREE_RESULT_TTL_DAYS", int, 7),
        tracking_baseline_gap_days=_load_number("TRACKING_BASELINE_GAP_DAYS", float, 2),
        tracking_min_answer_share=_load_number("TRACKING_MIN_ANSWER_SHARE", float, 0.9),
        diagnosis_stall_seconds=_load_number("DIAGNOSIS_STALL_SECONDS", float, 600.0),
        tracking_round_stall_seconds=_load_number("TRACKING_ROUND_STALL_SECONDS", float, 1800.0),
        tracking_trend_window=_load_number("TRACKING_TREND_WINDOW", int, 4),
        tracking_not_mentioned_below=_load_number("TRACKING_NOT_MENTIONED_BELOW", float, 0.05),
        database_url=_secret("DATABASE_URL"),
        admin_token=_secret("ADMIN_TOKEN"),
        secrets_key=_secret("SECRETS_KEY"),
        google_oauth_client_id=(os.getenv("GOOGLE_OAUTH_CLIENT_ID") or "").strip(),
        google_oauth_client_secret=_secret("GOOGLE_OAUTH_CLIENT_SECRET"),
        oauth_redirect_url=(os.getenv("OAUTH_REDIRECT_URL") or "").strip(),
        owner_emails=tuple(e.strip().lower() for e in (os.getenv("OWNER_EMAILS") or "").split(",") if e.strip()),
        session_days=_load_number("SESSION_DAYS", int, 14),
        wordpress_allow_local=(os.getenv("WORDPRESS_ALLOW_LOCAL") or "").strip().lower() in ("1", "true", "yes"),
        lead_per_ip_per_day=_load_number("LEAD_PER_IP_PER_DAY", int, 10),
        provider_daily_call_limits=_load_provider_limits(),
        turnstile_site_key=(os.getenv("TURNSTILE_SITE_KEY") or "").strip(),
        turnstile_secret_key=_secret("TURNSTILE_SECRET_KEY"),
        ip_hash_salt=_secret("IP_HASH_SALT"),
        backup_max_age_hours=_load_number("BACKUP_MAX_AGE_HOURS", float, 36.0),
        trust_forwarded_for=(os.getenv("TRUST_FORWARDED_FOR") or "").strip().lower() in ("1", "true", "yes"),
    )


# Single shared instance imported by every other module.
settings = _load_settings()
_check_production_settings(settings)  # in production this also runs _check_abuse_settings
_check_abuse_settings(settings.turnstile_site_key, settings.turnstile_secret_key, settings.ip_hash_salt)
