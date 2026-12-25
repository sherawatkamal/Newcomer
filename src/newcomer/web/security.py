"""Decides which requests are answered at all. Everything a browser sends is untrusted.

Listening only on this computer is not enough: any website that the user visits can send requests to
127.0.0.1, and with DNS rebinding it could even read the answers. Other users of the computer can too.

The key is never a cookie. Browsers send cookies to every port of a host, so any other local web server that
the user opens would get it. The page sends it in a header instead, and keeps it in storage that belongs to
its own port.
"""

import json
import secrets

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
        self.key = secrets.token_urlsafe(32)
        # Browsers never send what comes after # to a server. The page reads it, and removes it.
        self.link = f"http://127.0.0.1:{port}/#key={self.key}"
        self.hosts = frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})
        self.origins = frozenset(f"http://{host}" for host in self.hosts)

    def allows(self, headers: Headers) -> bool:
        given = headers.getlist("authorization")
        return len(given) == 1 and secrets.compare_digest(given[0].encode(), f"Bearer {self.key}".encode())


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
        api = scope["path"].startswith("/api")
        # Following a link to a page is fine: without the key, it shows nothing.
        follows_link = not api and headers.get("sec-fetch-mode") == "navigate"
        if headers.get("sec-fetch-site", "none") not in ("same-origin", "none") and not follows_link:
            return 403, "Requests from other websites are not allowed."
        reads = scope["method"] in ("GET", "HEAD")
        # Browsers send it with every POST. A page of another website can't change it.
        if (origin := headers.get("origin")) is None:
            if not reads:
                return 403, "The request doesn't say which page it comes from."
        elif origin not in self.access.origins:
            return 403, "Requests from other websites are not allowed."
        # The pages are the same for everyone and hold no data, so only the API needs the key.
        if api and not self.access.allows(headers):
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
