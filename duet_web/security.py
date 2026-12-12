"""Local authentication for every route.

- A random launch token is printed once, in the URL the launcher shows. Exchanging it (single use) sets an
  HttpOnly, SameSite=Strict session cookie. The cookie is required by every /api route, including the SSE
  stream. There is no unauthenticated data route.
- Host must be 127.0.0.1 or localhost on the served port (DNS rebinding). Origin, when a browser sends one,
  must be the app's own; writes must carry one.
- Writes also need the CSRF token (X-CSRF-Token), which the page gets from /api/auth/session after logging in.

Limits, stated plainly: this is single-user local protection, not multi-user authentication. Anything that
runs as the same OS user can read the launch token's URL from the terminal or the session files, and the
connection is plain HTTP on the loopback interface.
"""
from __future__ import annotations

import secrets
import threading
import time

from starlette.requests import Request

from duet_web.settings import Settings

COOKIE = "duet_session"
CSRF_HEADER = "x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class Auth:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._launch_token: str | None = settings.launch_token
        self._sessions: dict[str, tuple[str, float]] = {}  # cookie -> (csrf token, expiry)
        self._lock = threading.Lock()

    def exchange(self, token: str) -> tuple[str, str] | None:
        """Single use: the launch token stops working after one successful exchange."""
        with self._lock:
            if self._launch_token is None or not secrets.compare_digest(token, self._launch_token):
                return None
            self._launch_token = None
            cookie, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self._sessions[cookie] = (csrf, time.time() + self.settings.cookie_ttl_s)
            return cookie, csrf

    def csrf_for(self, cookie: str | None) -> str | None:
        if not cookie:
            return None
        with self._lock:
            found = self._sessions.get(cookie)
            if found is None:
                return None
            if found[1] < time.time():
                del self._sessions[cookie]
                return None
            return found[0]

    def logout(self, cookie: str | None) -> None:
        with self._lock:
            self._sessions.pop(cookie or "", None)


def deny(status: int, message: str) -> tuple[int, str]:
    return status, message


def check(request: Request, auth: Auth, public: bool = False) -> tuple[int, str] | None:
    """None when the request may proceed, otherwise (status, message)."""
    settings = auth.settings
    if request.headers.get("host", "") not in settings.allowed_hosts:
        return deny(403, "bad Host header")
    origin = request.headers.get("origin")
    if origin is not None and origin not in settings.allowed_origins:
        return deny(403, "bad Origin")
    if public:
        return None
    csrf = auth.csrf_for(request.cookies.get(COOKIE))
    if csrf is None:
        return deny(401, "sign in with the link the launcher printed")
    if request.method not in SAFE_METHODS:
        if origin is None:
            return deny(403, "writes need an Origin header")
        if not secrets.compare_digest(request.headers.get(CSRF_HEADER, ""), csrf):
            return deny(403, "bad CSRF token")
    return None


HEADERS = [(b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff"),
           (b"referrer-policy", b"no-referrer"), (b"x-frame-options", b"DENY"),
           (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")]


class SecurityHeaders:
    """Pure ASGI middleware, so streaming responses are not buffered."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def wrapped(message):
            if message["type"] == "http.response.start":
                present = {k.lower() for k, _ in message["headers"]}
                message["headers"] = [*message["headers"], *[h for h in HEADERS if h[0] not in present]]
            await send(message)
        return await self.app(scope, receive, wrapped)
