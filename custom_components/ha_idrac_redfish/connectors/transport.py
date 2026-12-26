"""Thread-safe HTTP transport enforcing the single Redfish Session invariant."""
from __future__ import annotations

import logging
import threading
from typing import Any

import redfish
from redfish.rest.v1 import (
    HttpClient,
    InvalidCredentialsError,
    JsonDecodingError,
    RestResponse,
    RetriesExhaustedError,
)

from .models import RedfishCommandError

_LOGGER = logging.getLogger(__name__)

# iDRAC7's embedded Redfish/FastCGI service can take 12-20s to cold-start after idle.
DEFAULT_TIMEOUT = 25
DEFAULT_MAX_RETRY = 3

# Steady-state per-request HTTP socket timeouts (connect_timeout, read_timeout)
DEFAULT_REQUEST_TIMEOUT: float | tuple[float, float] = (5.0, 20.0)
DEFAULT_REQUEST_MAX_RETRY = 1
FAST_STATUS_TIMEOUT: float | tuple[float, float] = (4.0, 12.0)
FAST_STATUS_LOCK_TIMEOUT = 5.0
DEFAULT_LOCK_TIMEOUT = 30.0


def normalize_base_url(host: str) -> str:
    """Normalize a host/IP or URL into a clean HTTPS/HTTP base URL for Redfish."""
    cleaned = host.strip().rstrip("/")
    if not cleaned:
        raise ValueError("iDRAC host/IP cannot be empty")
    if not cleaned.startswith(("http://", "https://")):
        cleaned = f"https://{cleaned}"
    return cleaned


class RedfishTransport:
    """Thread-safe Redfish HTTP session manager shared by generation adapters.

    Invariants:
    - At most ONE active Redfish Session exists per RedfishTransport instance.
    - All HTTP calls and session mutations are serialized under a re-entrant lock.
    - Transient network errors, timeouts, and HTTP 403 responses keep the active
      session handle intact and never trigger a re-login (avoiding duplicate BMC
      sessions and duplicate non-idempotent POST commands).
    - Automatic re-authentication occurs ONLY on HTTP 401 when an existing session
      has ceased to exist on the iDRAC Controller.
    """

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        *,
        timeout: int = DEFAULT_TIMEOUT,
        max_retry: int = DEFAULT_MAX_RETRY,
    ) -> None:
        self.host: str = host
        self.base_url: str = normalize_base_url(host)
        self.username: str = username
        self.password: str = password
        self._timeout: int = timeout
        self._max_retry: int = max_retry

        self._lock = threading.RLock()
        self._closed: bool = False
        self._client: HttpClient | None = None
        self._cached_root: dict[str, Any] | None = None

    @property
    def is_closed(self) -> bool:
        """Return True if this transport has been permanently closed."""
        return self._closed

    @property
    def has_active_session(self) -> bool:
        """Return True if an authenticated client session is currently held."""
        with self._lock:
            return self._client is not None and not self._closed

    @staticmethod
    def _close_client_session(client: HttpClient | None, *, perform_logout: bool) -> None:
        """Optionally send Redfish session DELETE logout, and always close requests.Session."""
        if client is None:
            return

        if perform_logout:
            try:
                _LOGGER.debug("Logging out of Redfish session")
                client.logout()
                _LOGGER.debug("Successfully logged out of Redfish session")
            except Exception as err:
                # redfish.HttpClient.logout() raises BadRequestError before closing
                # _session when the server returns 401/404 for an expired session.
                _LOGGER.debug("Error during Redfish logout: %s", err)

        session = getattr(client, "_session", None)
        if session is not None:
            try:
                session.close()
            except Exception as err:
                _LOGGER.debug("Error closing underlying HTTP session: %s", err)

    def _reset_session_unlocked(self, *, perform_logout: bool) -> None:
        """Clear and close the current client session. Caller MUST hold self._lock."""
        client = self._client
        self._client = None
        self._cached_root = None
        self._close_client_session(client, perform_logout=perform_logout)

    def _ensure_session_unlocked(self) -> HttpClient:
        """Return the single active authenticated client, creating one only if none exists."""
        if self._closed:
            raise RuntimeError("RedfishTransport is closed")

        if self._client is not None:
            return self._client

        _LOGGER.debug("Creating new Redfish session for %s", self.base_url)
        try:
            client = redfish.redfish_client(
                base_url=self.base_url,
                max_retry=self._max_retry,
                timeout=self._timeout,
            )
        except RetriesExhaustedError as err:
            _LOGGER.error(
                "Redfish initial connection to %s exhausted retries (underlying cause: %r)",
                self.base_url,
                err.__cause__,
            )
            raise

        try:
            client.login(username=self.username, password=self.password)
        except Exception as login_err:
            _LOGGER.error(
                "Failed to authenticate with iDRAC (%s): %s (cause: %r)",
                self.base_url,
                login_err,
                login_err.__cause__,
            )
            self._close_client_session(client, perform_logout=False)
            raise

        # Reuse the /redfish/v1/ document already fetched by HttpClient.get_root_object()
        root_resp = getattr(client, "root_resp", None)
        if root_resp is not None:
            try:
                root_dict = root_resp.dict
                if isinstance(root_dict, dict):
                    self._cached_root = root_dict
            except Exception:
                self._cached_root = None

        self._client = client
        _LOGGER.debug("Redfish session created successfully for %s", self.base_url)
        return client

    @staticmethod
    def _call_client_method(
        fn: Any,
        *,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | tuple[float, float] | None = None,
        max_retry: int | None = None,
    ) -> RestResponse | None:
        """Invoke an HttpClient HTTP verb passing per-request timeout/max_retry when supported."""
        kwargs: dict[str, Any] = {"path": path, "headers": headers}
        if body is not None:
            kwargs["body"] = body
        if timeout is not None:
            kwargs["timeout"] = timeout
        if max_retry is not None:
            kwargs["max_retry"] = max_retry

        try:
            return fn(**kwargs)
        except TypeError:
            # Compatibility with lightweight test doubles that do not accept timeout/max_retry
            kwargs.pop("timeout", None)
            kwargs.pop("max_retry", None)
            return fn(**kwargs)

    @classmethod
    def _execute_unlocked(
        cls,
        client: HttpClient,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | tuple[float, float] | None = None,
        max_retry: int | None = None,
    ) -> RestResponse:
        """Execute a single HTTP method on the Redfish client with bounded HTTP timeout."""
        upper = method.upper()
        if upper == "GET":
            resp = cls._call_client_method(
                client.get,
                path=path,
                headers=headers,
                timeout=timeout,
                max_retry=max_retry,
            )
        elif upper == "POST":
            resp = cls._call_client_method(
                client.post,
                path=path,
                body=body if body is not None else {},
                headers=headers,
                timeout=timeout,
                max_retry=0 if max_retry is None else max_retry,
            )
        elif upper == "PATCH":
            resp = cls._call_client_method(
                client.patch,
                path=path,
                body=body if body is not None else {},
                headers=headers,
                timeout=timeout,
                max_retry=0 if max_retry is None else max_retry,
            )
        elif upper == "DELETE":
            resp = cls._call_client_method(
                client.delete,
                path=path,
                headers=headers,
                timeout=timeout,
                max_retry=max_retry,
            )
        else:
            raise ValueError(f"Unsupported HTTP method: {method}")

        # python-redfish-library returns None instead of raising RetriesExhaustedError
        # when per-request max_retry < client._max_retry and all attempts fail/time out.
        if resp is None:
            raise RetriesExhaustedError(
                f"Redfish {upper} {path} timed out or failed after {1 + (max_retry or 0)} attempt(s)"
            )
        return resp

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | tuple[float, float] | None = DEFAULT_REQUEST_TIMEOUT,
        max_retry: int | None = DEFAULT_REQUEST_MAX_RETRY,
        lock_timeout: float | None = DEFAULT_LOCK_TIMEOUT,
    ) -> RestResponse:
        """Execute a thread-safe Redfish HTTP request with HTTP-level socket & lock timeouts.

        Re-authenticates ONLY when an existing session receives HTTP 401 (meaning
        the previous Redfish Session has ceased to exist on the controller).
        Transient network failures and HTTP 403 keep the existing session intact.
        """
        acquired = (
            self._lock.acquire(timeout=lock_timeout)
            if lock_timeout is not None
            else self._lock.acquire()
        )
        if not acquired:
            raise TimeoutError(
                f"Redfish session lock busy on {self.base_url} for >{lock_timeout}s ({method} {path})"
            )

        try:
            reused_existing_session = self._client is not None
            client = self._ensure_session_unlocked()

            try:
                resp = self._execute_unlocked(
                    client,
                    method,
                    path,
                    body=body,
                    headers=headers,
                    timeout=timeout,
                    max_retry=max_retry,
                )
            except InvalidCredentialsError:
                self._reset_session_unlocked(perform_logout=reused_existing_session)
                raise
            except RetriesExhaustedError as err:
                _LOGGER.error(
                    "Redfish %s %s on %s exhausted retries (underlying cause: %r)",
                    method,
                    path,
                    self.base_url,
                    err.__cause__,
                )
                raise

            if resp.status == 401 and reused_existing_session:
                _LOGGER.debug(
                    "Previous Redfish session expired (HTTP 401 on %s %s), creating replacement session",
                    method,
                    path,
                )
                # Previous session ceased to exist on the iDRAC: close local socket
                # without network DELETE and establish the single new session.
                self._reset_session_unlocked(perform_logout=False)
                client = self._ensure_session_unlocked()
                try:
                    resp = self._execute_unlocked(
                        client,
                        method,
                        path,
                        body=body,
                        headers=headers,
                        timeout=timeout,
                        max_retry=max_retry,
                    )
                except InvalidCredentialsError:
                    self._reset_session_unlocked(perform_logout=True)
                    raise
                except RetriesExhaustedError as err:
                    _LOGGER.error(
                        "Redfish %s %s on %s exhausted retries after re-login (underlying cause: %r)",
                        method,
                        path,
                        self.base_url,
                        err.__cause__,
                    )
                    raise

                if resp.status == 401:
                    self._reset_session_unlocked(perform_logout=True)
                    raise InvalidCredentialsError(
                        f"HTTP 401 Unauthorized returned for {method} {path} after re-login"
                    )

            if resp.status == 401:
                self._reset_session_unlocked(perform_logout=False)
                raise InvalidCredentialsError(
                    f"HTTP 401 Unauthorized returned for {method} {path}"
                )

            return resp
        finally:
            self._lock.release()

    def get_json(
        self,
        path: str,
        *,
        timeout: float | tuple[float, float] | None = DEFAULT_REQUEST_TIMEOUT,
        max_retry: int | None = DEFAULT_REQUEST_MAX_RETRY,
        lock_timeout: float | None = DEFAULT_LOCK_TIMEOUT,
    ) -> dict[str, Any]:
        """Perform a thread-safe GET and return the parsed JSON dict (or {} on HTTP >= 400)."""
        if path in ("/redfish/v1/", "/redfish/v1"):
            acquired = (
                self._lock.acquire(timeout=lock_timeout)
                if lock_timeout is not None
                else self._lock.acquire()
            )
            if not acquired:
                raise TimeoutError(
                    f"Redfish session lock busy on {self.base_url} for >{lock_timeout}s (GET {path})"
                )
            try:
                self._ensure_session_unlocked()
                if self._cached_root is not None:
                    return dict(self._cached_root)
            finally:
                self._lock.release()

        resp = self.request(
            "GET",
            path,
            timeout=timeout,
            max_retry=max_retry,
            lock_timeout=lock_timeout,
        )
        if resp.status is None or resp.status >= 400:
            _LOGGER.debug("Redfish GET %s returned HTTP %s", path, resp.status)
            return {}

        try:
            data = resp.dict
        except (JsonDecodingError, ValueError) as err:
            _LOGGER.debug("Invalid or empty JSON from Redfish GET %s: %s", path, err)
            return {}

        if isinstance(data, dict):
            if path in ("/redfish/v1/", "/redfish/v1"):
                with self._lock:
                    self._cached_root = dict(data)
            return data
        return {}

    def get_json_with_etag(self, path: str) -> tuple[dict[str, Any], str | None]:
        """Perform a thread-safe GET and return (json_dict, etag_header_or_odata_etag)."""
        resp = self.request("GET", path)
        if resp.status is None or resp.status >= 400:
            return {}, None

        try:
            data = resp.dict
        except (JsonDecodingError, ValueError):
            data = {}

        if not isinstance(data, dict):
            data = {}

        etag = None
        if hasattr(resp, "getheader"):
            etag = resp.getheader("etag")
        if not etag:
            etag = data.get("@odata.etag")
        return data, etag

    def post_action(self, path: str, body: dict[str, Any]) -> RestResponse:
        """Execute a thread-safe non-idempotent POST command (0 retries) and check HTTP >= 400."""
        resp = self.request("POST", path, body=body, max_retry=0)
        if resp.status is not None and resp.status >= 400:
            raise RedfishCommandError(
                f"Redfish POST {path} failed with HTTP {resp.status}: {resp.text}",
                status=resp.status,
                body=resp.text,
            )
        return resp

    def patch_resource(
        self,
        path: str,
        body: dict[str, Any],
        *,
        etag: str | None = None,
    ) -> RestResponse:
        """Execute a thread-safe PATCH request (with optional If-Match ETag, 0 retries) and check errors."""
        headers = {"If-Match": etag} if etag else None
        resp = self.request("PATCH", path, body=body, headers=headers, max_retry=0)
        if resp.status is not None and resp.status >= 400:
            raise RedfishCommandError(
                f"Redfish PATCH {path} failed with HTTP {resp.status}: {resp.text}",
                status=resp.status,
                body=resp.text,
            )
        return resp

    def close(self) -> None:
        """Thread-safely send DELETE logout, close sockets, and prevent further use."""
        with self._lock:
            self._closed = True
            self._reset_session_unlocked(perform_logout=True)

    def __del__(self) -> None:
        """Best-effort local socket cleanup during garbage collection (no blocking network I/O)."""
        acquired = self._lock.acquire(timeout=0.5)
        if not acquired:
            return
        try:
            if self._client is not None:
                self._reset_session_unlocked(perform_logout=False)
        finally:
            self._lock.release()
