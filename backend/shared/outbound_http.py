"""
The one place where our servers make requests to the outside: web pages, Perplexity, DeepSeek.

Every engine calls `get` or `post` from this module instead of `requests` directly, so the rules
below are written, tested and changed in one place (docs/01_architecture.md section 8, G13 to G15).

What every request gets:

- Timeouts: one for opening the connection, one for waiting on the next piece of the answer, and a
  total limit for one attempt including redirects and reading the body.
- Retries: only after a timeout, a connection error, a 429 or a 5xx answer. Waits grow (backoff) with
  some randomness (jitter) so many callers do not retry in step. A Retry-After header is respected,
  up to a cap. Any other 4xx answer is returned at once and never retried.
- Limits on requests in flight: one per provider, and for web pages one per host.
- Address safety (server side request forgery): only http and https; the host name is resolved by us
  and every address must be a public one (no loopback, private, link local, multicast, reserved or
  unspecified address, and no IPv6 form that wraps one of those). The connection then goes to the
  address we checked, not to a second lookup, so a name that changes its answer between the check and
  the connection (DNS rebinding) cannot reach a private address. Every redirect is checked again.
- Body limit: the body is read in pieces and cut off at a maximum number of bytes (after decoding, so
  a compressed bomb is limited as well).
- A log line per request with the run id, provider, host, status, time and retries. Never the full
  address (a query string can hold a secret), never a header, never a key.

The answer is a normal `requests.Response`. Every failure is a `requests.RequestException`, so the
`except requests.RequestException` blocks in the engines keep working.

Not covered here, on purpose: the proxy variables of the environment are ignored (a proxy would
receive the request before our address check), and a redirect of a POST is not followed.
"""

import contextvars
import ipaddress
import logging
import random
import socket
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import ConnectTimeoutError, DecodeError, NewConnectionError, ProtocolError, ReadTimeoutError
from urllib3.util import connection as urllib3_connection

from shared.config import OutboundSettings, settings

logger = logging.getLogger("outbound")

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CHUNK_BYTES = 64 * 1024

# --- run id ---------------------------------------------------------------------------------

_run_id: contextvars.ContextVar[str] = contextvars.ContextVar("outbound_run_id", default="-")


def set_run_id(value: str | None = None) -> str:
    """Set the run id for the current request or task (made up when not given) and return it. It appears in every outbound log line."""
    run_id = value or str(uuid.uuid4())
    _run_id.set(run_id)
    return run_id


def get_run_id() -> str:
    """The current run id, or '-' when none was set."""
    return _run_id.get()


def run_in_context(function: Callable) -> Callable:
    """
    `function` wrapped so that it runs with a copy of the caller's context. A ThreadPoolExecutor does
    not carry the run id into its threads by itself; wrap what you submit, in the thread that has the id.
    """
    parent = contextvars.copy_context()

    def wrapper(*args, **kwargs):
        return parent.copy().run(function, *args, **kwargs)

    return wrapper


# --- errors ---------------------------------------------------------------------------------


# -- what a run is doing: the watchdogs of the workers read this (worker/watchdog.py) -------------------------------------------------

_activity_lock = threading.Lock()
_last_activity: dict[str, tuple[float, str]] = {}
_in_flight: dict[str, int] = {}


def touch(run_id: str | None = None, what: str = "") -> None:
    """Note that something finished for this run (a call, an answer). A run that stops touching is stalled."""
    with _activity_lock:
        _last_activity[run_id or get_run_id()] = (time.monotonic(), what)


def last_activity(run_id: str) -> tuple[float | None, str, int]:
    """(when something last finished for the run, what it was, how many calls are in flight now). None for the time when nothing was seen."""
    with _activity_lock:
        when, what = _last_activity.get(run_id, (None, ""))
        return when, what, _in_flight.get(run_id, 0)


def forget(run_id: str) -> None:
    with _activity_lock:
        _last_activity.pop(run_id, None)
        _in_flight.pop(run_id, None)


def _flight(run_id: str, change: int) -> None:
    with _activity_lock:
        _in_flight[run_id] = max(0, _in_flight.get(run_id, 0) + change)


class BlockedAddressError(requests.RequestException):
    """The address is not allowed (wrong scheme, no host, or it points to a private or reserved address). Never retried."""


class ResponseLimitError(requests.RequestException):
    """A limit of this module was hit that is not a plain timeout (a slot did not become free in time)."""


# --- address safety -------------------------------------------------------------------------


def _embedded_ipv4(address: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """IPv4 addresses hidden inside an IPv6 address (mapped, 6to4, Teredo, NAT64). The checks must apply to them too."""
    found = []
    if address.ipv4_mapped is not None:
        found.append(address.ipv4_mapped)
    if address.sixtofour is not None:
        found.append(address.sixtofour)
    if address.teredo is not None:
        found.extend(address.teredo)
    if address in ipaddress.ip_network("64:ff9b::/96"):
        found.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    return found


def is_public_address(value: str) -> bool:
    """True only for an address on the public internet."""
    try:
        address = ipaddress.ip_address(value.split("%")[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if any(not is_public_address(str(inner)) for inner in _embedded_ipv4(address)):
            return False
        if address.is_site_local:
            return False
    return not (
        address.is_loopback or address.is_private or address.is_link_local or address.is_multicast
        or address.is_reserved or address.is_unspecified or not address.is_global
    )


def _system_resolver(host: str, port: int) -> list[str]:
    """
    Every address the system gives for `host`. The system call has no time limit of its own and can hang, so it runs on its own
    thread and is given up after `dns_timeout_seconds` (the thread is left to end by itself).
    """
    box: dict = {}

    def look() -> None:
        try:
            box["infos"] = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except BaseException as error:  # noqa: BLE001 - handed to the caller below
            box["error"] = error

    thread = threading.Thread(target=look, name="dns-lookup", daemon=True)
    thread.start()
    thread.join(settings.outbound.dns_timeout_seconds)
    if thread.is_alive():
        raise socket.timeout(f"The address of {host} was not found in time")
    if "error" in box:
        raise box["error"]
    return list(dict.fromkeys(info[4][0] for info in box["infos"]))


@dataclass(frozen=True)
class AddressPolicy:
    """
    Which addresses may be connected to. `allow_addresses` is for tests only: addresses that are
    allowed although they are not public (a fake server on 127.0.0.1). It is empty in production
    and has no environment variable on purpose.
    """

    resolver: Callable[[str, int], list[str]] = _system_resolver
    allow_addresses: frozenset[str] = frozenset()

    def resolve(self, host: str, port: int) -> list[str]:
        """The addresses to connect to for `host`, all checked. Raises BlockedAddressError when any of them is not allowed."""
        try:
            addresses = self.resolver(host, port)
        except OSError as error:
            raise NewConnectionError(None, f"Could not resolve {host}: {error}") from error
        if not addresses:
            raise NewConnectionError(None, f"Could not resolve {host}")
        for address in addresses:
            if address not in self.allow_addresses and not is_public_address(address):
                raise BlockedAddressError(f"{host} points to an address that is not allowed")
        return addresses


class _PinnedConnectionMixin:
    """
    Connects to an address that was resolved and checked right here, once. The host name is still used
    for the Host header, the TLS name and the certificate check; only the place we connect to is fixed.
    """

    _policy: AddressPolicy

    def _new_conn(self) -> socket.socket:
        host = self._dns_host
        addresses = self._policy.resolve(host, self.port)
        last_error: Exception | None = None
        for address in addresses:
            try:
                return urllib3_connection.create_connection(
                    (address, self.port), self.timeout,
                    source_address=self.source_address, socket_options=self.socket_options,
                )
            except socket.timeout as error:
                last_error = ConnectTimeoutError(self, f"Connection to {host} timed out. (connect timeout={self.timeout})")
                last_error.__cause__ = error
            except OSError as error:
                last_error = NewConnectionError(self, f"Failed to establish a new connection to {host}: {error}")
                last_error.__cause__ = error
        raise last_error  # type: ignore[misc]


def _pool_classes(policy: AddressPolicy):
    """urllib3 pool classes whose connections follow `policy`."""

    class PinnedHTTPConnection(_PinnedConnectionMixin, HTTPConnection):
        _policy = policy

    class PinnedHTTPSConnection(_PinnedConnectionMixin, HTTPSConnection):
        _policy = policy

    class PinnedHTTPPool(HTTPConnectionPool):
        ConnectionCls = PinnedHTTPConnection

    class PinnedHTTPSPool(HTTPSConnectionPool):
        ConnectionCls = PinnedHTTPSConnection

    return PinnedHTTPPool, PinnedHTTPSPool


class _PinnedAdapter(HTTPAdapter):
    """A requests adapter with no retries of its own (we retry) whose connections follow the address policy."""

    def __init__(self, policy: AddressPolicy):
        self._pinned_policy = policy
        super().__init__(max_retries=0)

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        http_pool, https_pool = _pool_classes(self._pinned_policy)
        self.poolmanager.pool_classes_by_scheme = {"http": http_pool, "https": https_pool}


def _pieces(response: requests.Response):
    """
    The decoded body in pieces. Each piece is what one read from the network gave, so the caller can
    check its clock after every piece even when the server sends one byte at a time. (`iter_content`
    waits until a whole piece is full, which would let a slow server hold a thread for a very long time.)
    Falls back to `iter_content` where urllib3 has no `read1`.
    """
    raw = response.raw
    if not hasattr(raw, "read1"):
        yield from response.iter_content(chunk_size=_CHUNK_BYTES)
        return
    try:
        while True:
            piece = raw.read1(_CHUNK_BYTES, decode_content=True)
            if not piece:
                return
            yield piece
    except ReadTimeoutError as error:
        raise requests.ReadTimeout(str(error)) from error
    except ProtocolError as error:
        raise requests.exceptions.ChunkedEncodingError(str(error)) from error
    except DecodeError as error:
        raise requests.exceptions.ContentDecodingError(str(error)) from error


def _blocked_address_error(error: BaseException | None) -> BlockedAddressError | None:
    """
    A BlockedAddressError hidden inside `error`. urllib3 treats any OSError raised while connecting as a
    connection problem and wraps it, and a requests error is an OSError, so the refusal arrives wrapped.
    """
    seen: set[int] = set()
    pending = [error]
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, BlockedAddressError):
            return current
        linked = [current.__cause__, current.__context__, getattr(current, "reason", None), *current.args]
        pending.extend(item for item in linked if isinstance(item, BaseException))
    return None


class FormBody(dict):
    """Pass one as `json` to send it as a form (application/x-www-form-urlencoded), as the token address of Google wants."""


# --- the client -----------------------------------------------------------------------------


class OutboundClient:
    """
    Sends requests under the rules in this module's docstring. One instance holds the in flight
    limits, so the engines share the module level one (`get` and `post` below). Tests build their own
    with their own settings, address policy, sleep and random source.
    """

    def __init__(
        self,
        outbound: OutboundSettings | None = None,
        policy: AddressPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
    ):
        self.settings = outbound or settings.outbound
        self.policy = policy or AddressPolicy()
        self._sleep = sleep
        self._jitter = jitter
        self._lock = threading.Lock()
        self._provider_slots: dict[str, threading.BoundedSemaphore] = {}
        self._host_slots: dict[str, threading.BoundedSemaphore] = {}

    # -- public --

    def get(self, url: str, *, provider: str = "web", headers: dict | None = None) -> requests.Response:
        """GET `url`. `provider` is "web" for any page, or "perplexity" or "deepseek"."""
        return self.request("GET", url, provider=provider, headers=headers)

    def post(
        self, url: str, *, provider: str, headers: dict | None = None, json: object = None, retry_429: bool = True
    ) -> requests.Response:
        """POST `json` to `url` for `provider`. `retry_429=False` returns a 429 at once (a used up quota will not clear in seconds)."""
        return self.request("POST", url, provider=provider, headers=headers, json=json, retry_429=retry_429)

    def redirect_target(self, url: str, *, provider: str) -> str | None:
        """
        Where `url` redirects to, read from the first answer only: the page behind it is not fetched. None when the
        answer is not a redirect. One try, no retries: a link that cannot be resolved is left out by the caller.
        Raises a requests.RequestException when no answer could be had.
        """
        host = (urlsplit(url).hostname or "").lower()
        started = time.monotonic()
        self._check_url(url)
        with self._acquired(self._slot(self._provider_slots, provider, self.settings.concurrency_for(provider)), provider, self.settings.connect_timeout_seconds + self.settings.read_timeout_seconds):
            session = requests.Session()
            session.trust_env = False
            adapter = _PinnedAdapter(self.policy)
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            try:
                response = session.get(
                    url, allow_redirects=False, stream=True,
                    timeout=(self.settings.connect_timeout_seconds, self.settings.read_timeout_seconds),
                )
                location = response.headers.get("Location")
                response.close()
            except requests.RequestException as error:
                self._log(provider, host, "GET", f"error:{type(error).__name__}", started, 0)
                raise self._without_url(error, host) from None
            finally:
                session.close()
        self._log(provider, host, "GET", response.status_code, started, 0)
        if response.status_code in _REDIRECT_STATUSES and location:
            target = urljoin(url, location)
            self._check_url(target)
            return target
        return None

    def request(
        self, method: str, url: str, *, provider: str = "web", headers: dict | None = None, json: object = None,
        retry_429: bool = True,
    ) -> requests.Response:
        """
        Send the request with timeouts, retries, limits and the address checks. Returns the final answer,
        which may still be a 4xx or, after the last retry, a 429 or 5xx: the caller decides what that
        means (`raise_for_status`), as it did with plain `requests`. Raises a requests.RequestException
        when no answer could be had.
        """
        started = time.monotonic()
        host = (urlsplit(url).hostname or "").lower()
        run_id = get_run_id()
        _flight(run_id, 1)
        try:
            return self._request(method, url, provider, host, headers, json, retry_429, started, started + self.settings.call_limit_for(provider))
        finally:
            _flight(run_id, -1)

    def _out_of_time(self, provider: str, host: str, method: str, started: float, retries: int) -> requests.Timeout:
        self._log(provider, host, method, "error:CallTimeLimit", started, retries)
        return requests.Timeout(f"The call to {host} took longer than {self.settings.call_limit_for(provider):g} seconds in all, so it was given up")

    def _request(self, method, url, provider, host, headers, json, retry_429, started, overall) -> requests.Response:
        retries = 0
        while True:
            if time.monotonic() >= overall:
                raise self._out_of_time(provider, host, method, started, retries)
            try:
                response = self._attempt(method, url, provider, host, headers, json, overall)
            except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError) as error:
                blocked = _blocked_address_error(error)
                if blocked is not None:
                    # A refusal is final. It is never retried.
                    self._log(provider, host, method, f"error:{type(blocked).__name__}", started, retries)
                    raise BlockedAddressError(str(blocked)) from None
                # A bad certificate will not get better with a second try.
                if retries >= self.settings.max_retries or isinstance(error, requests.exceptions.SSLError):
                    self._log(provider, host, method, f"error:{type(error).__name__}", started, retries)
                    raise self._without_url(error, host) from None
                wait = self._backoff(retries, None)
                if time.monotonic() + wait >= overall:
                    raise self._out_of_time(provider, host, method, started, retries) from None
                self._sleep(wait)
                retries += 1
                continue
            except requests.RequestException as error:
                self._log(provider, host, method, f"error:{type(error).__name__}", started, retries)
                raise

            if ((response.status_code == 429 and retry_429) or response.status_code >= 500) and retries < self.settings.max_retries:
                retry_after = self._retry_after(response)
                if retry_after is None or retry_after <= self.settings.retry_after_cap_seconds:
                    wait = self._backoff(retries, retry_after)
                    if time.monotonic() + wait < overall:
                        self._sleep(wait)
                        retries += 1
                        continue
            self._log(provider, host, method, response.status_code, started, retries)
            return response

    # -- one attempt --

    def _attempt(self, method, url, provider, host, headers, json, overall: float) -> requests.Response:
        host_slot = self._slot(self._host_slots, host, self.settings.per_host_concurrency) if provider == "web" else None
        provider_slot = self._slot(self._provider_slots, provider, self.settings.concurrency_for(provider))
        # Host first, then provider: always the same order, so two requests cannot wait on each other.
        left = max(0.0, overall - time.monotonic())
        with self._acquired(host_slot, host, left), self._acquired(provider_slot, provider, left):
            # The clock of the try starts when the place is won, and it never runs past the limit of the whole call.
            read_timeout, total_timeout = self.settings.timeouts_for(provider)
            deadline = min(time.monotonic() + total_timeout, overall)
            read_timeout = max(0.5, min(read_timeout, deadline - time.monotonic()))
            return self._send_following_redirects(method, url, headers, json, deadline, read_timeout)

    def _send_following_redirects(self, method, url, headers, json, deadline, read_timeout) -> requests.Response:
        session = requests.Session()
        session.trust_env = False
        adapter = _PinnedAdapter(self.policy)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        history: list[requests.Response] = []
        current_url = url
        current_headers = dict(headers or {})
        current_method = method
        current_json = json
        try:
            for _hop in range(self.settings.max_redirects + 1):
                self._check_url(current_url)
                body = {"data": dict(current_json)} if isinstance(current_json, FormBody) else {"json": current_json}
                response = session.request(
                    current_method, current_url, headers=current_headers, **body,
                    timeout=(self.settings.connect_timeout_seconds, read_timeout),
                    allow_redirects=False, stream=True,
                )
                location = response.headers.get("Location")
                if response.status_code in _REDIRECT_STATUSES and location and current_method == "GET":
                    response.close()
                    next_url = urljoin(current_url, location)
                    if urlsplit(next_url).hostname != urlsplit(current_url).hostname:
                        current_headers = {k: v for k, v in current_headers.items() if k.lower() not in ("authorization", "cookie")}
                    history.append(response)
                    current_url = next_url
                    continue
                self._read_body(response, deadline)
                response.history = history
                return response
            raise requests.TooManyRedirects(f"More than {self.settings.max_redirects} redirects from {urlsplit(url).hostname}")
        finally:
            session.close()

    def _read_body(self, response: requests.Response, deadline: float) -> None:
        """Read the body in pieces, up to the byte limit and the time limit, and leave it on the response as if it was read normally."""
        limit = self.settings.max_response_bytes
        chunks: list[bytes] = []
        size = 0
        truncated = False
        try:
            for chunk in _pieces(response):
                if time.monotonic() > deadline:
                    raise requests.Timeout(f"Total time limit exceeded while reading from {urlsplit(response.url).hostname}")
                if size + len(chunk) > limit:
                    chunks.append(chunk[: limit - size])
                    size = limit
                    truncated = True
                    break
                chunks.append(chunk)
                size += len(chunk)
        finally:
            response.close()
        response._content = b"".join(chunks)
        response._content_consumed = True
        response.truncated = truncated  # type: ignore[attr-defined]
        if truncated:
            logger.warning("outbound run=%s host=%s body cut off at %d bytes", get_run_id(), urlsplit(response.url).hostname, limit)

    # -- helpers --

    @staticmethod
    def _check_url(url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise BlockedAddressError("Only http and https addresses are allowed")
        if not parts.hostname:
            raise BlockedAddressError("The address has no host")
        if parts.username or parts.password:
            raise BlockedAddressError("Addresses with a user name or password are not allowed")

    def _slot(self, table: dict, key: str, size: int) -> threading.BoundedSemaphore:
        with self._lock:
            if key not in table:
                table[key] = threading.BoundedSemaphore(max(1, size))
            return table[key]

    def _acquired(self, slot: threading.BoundedSemaphore | None, name: str, left: float | None = None):
        wait = self.settings.queue_wait_seconds if left is None else min(self.settings.queue_wait_seconds, left)
        return _Slot(slot, name, wait)

    def _backoff(self, retries_done: int, retry_after: float | None) -> float:
        """Seconds to wait before the next try: the server's Retry-After if given, else growing and randomized."""
        if retry_after is not None:
            return max(0.0, retry_after)
        ceiling = min(self.settings.backoff_max_seconds, self.settings.backoff_base_seconds * (2 ** retries_done))
        return ceiling / 2 + (ceiling / 2) * self._jitter()

    @staticmethod
    def _retry_after(response: requests.Response) -> float | None:
        value = response.headers.get("Retry-After")
        if value is None:
            return None
        try:
            return max(0.0, float(value))
        except ValueError:
            return None  # an HTTP date: not used, the normal backoff applies

    @staticmethod
    def _without_url(error: requests.RequestException, host: str) -> requests.RequestException:
        """The same kind of error with a message that names the host only (the original message can hold the full address)."""
        try:
            return type(error)(f"{type(error).__name__} while contacting {host}")
        except TypeError:
            return requests.ConnectionError(f"{type(error).__name__} while contacting {host}")

    @staticmethod
    def _log(provider: str, host: str, method: str, outcome, started: float, retries: int) -> None:
        touch(None, f"{provider} {host}")
        logger.info(
            "outbound run=%s provider=%s host=%s method=%s outcome=%s duration_ms=%d retries=%d",
            get_run_id(), provider, host, method, outcome, int((time.monotonic() - started) * 1000), retries,
        )


class _Slot:
    """Context manager for one place in an in flight limit; a no-op when there is none."""

    def __init__(self, semaphore: threading.BoundedSemaphore | None, name: str, wait_seconds: float):
        self._semaphore = semaphore
        self._name = name
        self._wait = wait_seconds

    def __enter__(self):
        if self._semaphore is not None and not self._semaphore.acquire(timeout=self._wait):
            raise ResponseLimitError(f"Too many requests in flight for {self._name}; no free place after {self._wait} seconds")
        return self

    def __exit__(self, *exc_info):
        if self._semaphore is not None:
            self._semaphore.release()
        return False


# --- the shared client ----------------------------------------------------------------------

_shared_client: OutboundClient | None = None
_shared_lock = threading.Lock()


def shared_client() -> OutboundClient:
    """The one client the engines share, made on first use from the settings."""
    global _shared_client
    with _shared_lock:
        if _shared_client is None:
            _shared_client = OutboundClient()
        return _shared_client


def get(url: str, *, provider: str = "web", headers: dict | None = None) -> requests.Response:
    """GET `url` with the shared client. See OutboundClient.get."""
    return shared_client().get(url, provider=provider, headers=headers)


def redirect_target(url: str, *, provider: str) -> str | None:
    """Where `url` redirects to, from its first answer only. See OutboundClient.redirect_target."""
    return shared_client().redirect_target(url, provider=provider)


def post(url: str, *, provider: str, headers: dict | None = None, json: object = None, retry_429: bool = True) -> requests.Response:
    """POST `json` to `url` with the shared client. See OutboundClient.post."""
    return shared_client().post(url, provider=provider, headers=headers, json=json, retry_429=retry_429)
