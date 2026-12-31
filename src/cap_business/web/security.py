"""Who may do what. Everything is refused unless listed here (R-SEC-02)."""

import hashlib
import hmac
import secrets
import time
from collections.abc import Callable, Iterable
from http.cookies import CookieError, SimpleCookie

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

COOKIE = "cap_session"
SESSION_SECONDS = 30 * 24 * 3600
MAX_FAILURES = 5
WAIT_SECONDS = 60
MAX_BODY = 64 * 1024

# The only requests answered without a session. The login form cannot ask for one.
PUBLIC = {("GET", "/health"), ("POST", "/login")}
MCP_PATH = "/mcp"  # the token opens this and nothing else, a session does not open it (R-MCP-01)


class Sessions:
    """Signed cookies: nothing to store, and they survive a new container.

    The key depends on both secrets: changing the password closes every session.
    """

    def __init__(self, password: str, token: str, now: Callable[[], float] = time.time) -> None:
        self._password = hashlib.sha256(password.encode()).digest()
        self._token = hashlib.sha256(token.encode()).digest()
        self._key = hmac.digest(token.encode(), b"session:" + password.encode(), "sha256")
        self._now = now
        self._failures = 0
        self._locked_until = 0.0

    def login(self, password: str) -> str | None:
        """The cookie value, or None. Five wrong passwords: one minute of waiting (R-SEC-03)."""
        if self.wait_seconds():
            return None
        given = hashlib.sha256(password.encode("utf-8", "replace")).digest()
        if not hmac.compare_digest(given, self._password):
            self._failures += 1
            if self._failures >= MAX_FAILURES:
                self._failures = 0
                self._locked_until = self._now() + WAIT_SECONDS
            return None
        self._failures = 0
        expiry = str(int(self._now()) + SESSION_SECONDS)
        return f"{expiry}.{self._sign(expiry)}"

    def wait_seconds(self) -> int:
        return max(0, int(self._locked_until - self._now() + 0.999))

    def token_valid(self, authorization: str) -> bool:
        scheme, _, given = authorization.partition(" ")
        digest = hashlib.sha256(given.strip().encode("utf-8", "replace")).digest()
        return scheme.lower() == "bearer" and hmac.compare_digest(digest, self._token)

    def valid(self, cookie: str) -> bool:
        expiry, _, signature = cookie.partition(".")
        if not (expiry.isascii() and expiry.isdigit() and len(expiry) < 12):
            return False
        expected = self._sign(expiry)
        same = hmac.compare_digest(signature.encode("utf-8", "replace"), expected.encode())
        return same and int(expiry) > self._now()

    def _sign(self, text: str) -> str:
        return hmac.new(self._key, text.encode(), "sha256").hexdigest()


def session_cookie(headers: Headers) -> str:
    try:
        found = SimpleCookie(headers.get("cookie", "")).get(COOKIE)
    except CookieError:
        return ""
    return found.value if found else ""


# --- Policies ----------------------------------------------------------------------------------

SHELL_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; manifest-src 'self'; form-action 'self'; base-uri 'none'; "
    # Also applies when a page tries to leave its own frame (R-PAGE-03).
    "frame-src 'self'; frame-ancestors 'none'"
)


def frame_policy(script_hashes: Iterable[str]) -> str:
    """R-PAGE-02, R-PAGE-03. Only the page's own scripts run, even in a frame it would create."""
    return (
        f"sandbox allow-scripts; default-src 'none'; script-src {' '.join(script_hashes)}; "
        "style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; "
        "frame-src 'none'; child-src 'none'; worker-src 'none'; form-action 'none'; "
        "base-uri 'none'; frame-ancestors 'self'"
    )


def login_policy(nonce: str) -> str:
    return (
        f"default-src 'none'; style-src 'nonce-{nonce}'; img-src data:; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )


def new_nonce() -> str:
    return secrets.token_urlsafe(16)


COMMON_HEADERS = {
    "Content-Security-Policy": SHELL_POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    # Gives the frame its own process: a page stuck in a loop does not freeze the shell.
    "Origin-Agent-Cluster": "?1",
    "X-DNS-Prefetch-Control": "off",
    "Cache-Control": "no-store",
}


class Guard:
    """Wraps the whole app, so that a new route is protected without having to think of it."""

    def __init__(self, app: ASGIApp, sessions: Sessions, refuse: Callable[..., ASGIApp]) -> None:
        self.app = app
        self.sessions = sessions
        self.refuse = refuse

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            return  # no WebSocket in this app: the connection is closed

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in COMMON_HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        target = self._check(scope) or self.app
        await target(scope, receive, send_with_headers)

    def _check(self, scope: Scope) -> ASGIApp | None:
        """The answer to give instead of the app's, or None when the request may go through."""
        headers = Headers(scope=scope)
        method, path = scope["method"], scope["path"]
        if path == MCP_PATH:
            if self.sessions.token_valid(headers.get("authorization", "")):
                return None  # the size of the body is checked by the MCP server
            return self.refuse(401, "access.token", path)
        writes = method not in {"GET", "HEAD"}
        if writes and not _small_body(headers):
            return self.refuse(413, "request.too_big", path)
        if (method, path) in PUBLIC:
            return None
        if not self.sessions.valid(session_cookie(headers)):
            return self.refuse(401, "access.session", path)
        # Another site cannot add this header: its forms and links are refused.
        if writes and headers.get("x-cap") != "1":
            return self.refuse(403, "access.origin", path)
        return None


def _small_body(headers: Headers) -> bool:
    if "transfer-encoding" in headers:
        return False
    length = headers.get("content-length", "0")
    return length.isascii() and length.isdigit() and int(length) <= MAX_BODY
