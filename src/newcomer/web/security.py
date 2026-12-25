"""Decides which requests are answered at all. Everything a browser sends is untrusted.

Listening only on this computer is not enough: any website that the user visits can send requests to
127.0.0.1, and with DNS rebinding it could even read the answers. Other users of the computer can too.
"""

import json
import secrets
from http.cookies import CookieError, SimpleCookie

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY_BYTES = 512 * 1024

_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


class Access:
    """The key of one server process. It is in the link that `newcomer serve` prints."""

    def __init__(self, port: int) -> None:
        self.token = secrets.token_urlsafe(32)
        self.cookie = f"newcomer_{port}"  # cookies are shared between the ports of a host
        self.hosts = frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})
        self.origins = frozenset(f"http://{host}" for host in self.hosts)

    def fits(self, token: str) -> bool:
        return secrets.compare_digest(token.encode(), self.token.encode())

    def has_cookie(self, headers: Headers) -> bool:
        try:
            found = SimpleCookie(headers.get("cookie", "")).get(self.cookie)
        except CookieError:
            return False
        return found is not None and self.fits(found.value)


class Guard:
    """Plain ASGI, so that streams pass through it untouched."""

    def __init__(self, app: ASGIApp, access: Access) -> None:
        self.app, self.access = app, access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return  # no websockets
        api = scope["path"].startswith("/api/")

        async def guarded_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _HEADERS.items():
                    headers[name] = value
                if api or "cache-control" not in headers:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        if problem := self._problem(scope):
            status, text = problem
            return await _refuse(guarded_send, status, text, as_json=api)
        await self.app(scope, _limited(receive), guarded_send)

    def _problem(self, scope: Scope) -> tuple[int, str] | None:
        headers = Headers(scope=scope)
        if len(headers.getlist("host")) != 1 or headers["host"].lower() not in self.access.hosts:
            return 421, "This address is not the dashboard's."
        if headers.get("sec-fetch-site", "none") not in ("same-origin", "none") and scope["path"] != "/open":
            return 403, "Requests from other websites are not allowed."
        reads = scope["method"] in ("GET", "HEAD")
        # Browsers send it with every POST. A page of another website can't change it.
        if (origin := headers.get("origin")) is None:
            if not reads:
                return 403, "The request doesn't say which page it comes from."
        elif origin not in self.access.origins:
            return 403, "Requests from other websites are not allowed."
        if scope["path"] != "/open" and not self.access.has_cookie(headers):
            return 401, "Open the link that newcomer serve printed in the terminal."
        length = headers.get("content-length", "0")
        if not length.isdecimal() or int(length) > MAX_BODY_BYTES:
            return 413, "The request is too large."
        return None


def _limited(receive: Receive) -> Receive:
    """A body without a length could otherwise grow without end."""
    read = 0

    async def limited() -> Message:
        nonlocal read
        message = await receive()
        read += len(message.get("body", b""))
        return message if read <= MAX_BODY_BYTES else {"type": "http.disconnect"}

    return limited


async def _refuse(send: Send, status: int, text: str, *, as_json: bool) -> None:
    kind, body = (b"application/json", json.dumps({"error": text})) if as_json else (b"text/plain", text)
    headers = [(b"content-type", kind), (b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body.encode()})
