"""Check browser write origins before a local API handler changes state."""

import secrets
from ipaddress import ip_address
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from reefvision.config import Settings


def _local_authority(value: str) -> bool:
    try:
        parsed = urlsplit("//" + value)
        if (
            parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.port == 0
        ):
            return False
        host = parsed.hostname
        return host == "localhost" or (host is not None and ip_address(host).is_loopback)
    except ValueError:
        return False


class DesktopHostMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            hosts = Headers(scope=scope).getlist("host")
            if len(hosts) != 1 or not _local_authority(hosts[0]):
                response = JSONResponse(
                    {"detail": "Expected a local desktop host."}, status_code=400
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class DesktopSessionMiddleware(DesktopHostMiddleware):
    """Authorize the WebView's private sidecar on every launch, including reads."""

    def __init__(self, app: ASGIApp, *, secret: str) -> None:
        if len(secret) != 64 or any(c not in "0123456789abcdef" for c in secret):
            raise ValueError("Missing or invalid desktop session")
        super().__init__(app)
        self._secret = secret.encode("ascii")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            origins = headers.getlist("origin")
            preflight = (
                scope["method"] == "OPTIONS"
                and bool(origins)
                and "access-control-request-method" in headers
            )
            probe = scope["method"] == "GET" and scope["path"] == "/api/v1/health"
            keys = headers.getlist("x-reefvision-session")
            allowed = len(keys) == 1 and secrets.compare_digest(
                keys[0].encode("latin-1"), self._secret
            )
            if not (allowed or preflight or probe) or (
                origins
                and origins
                not in (
                    ["http://tauri.localhost"],
                    ["https://tauri.localhost"],
                    ["tauri://localhost"],
                    ["http://127.0.0.1:5173"],
                    ["http://localhost:5173"],
                )
            ):
                await JSONResponse({"detail": "Desktop authorization required."}, status_code=403)(
                    scope, receive, send
                )
                return
            scope = dict(
                scope,
                headers=[
                    (name, value)
                    for name, value in scope["headers"]
                    if name.lower() != b"x-reefvision-session"
                ],
            )
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await super().__call__(scope, receive, send)


class BrowserWriteOriginMiddleware:
    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in {"GET", "HEAD", "OPTIONS"}:
            origins = Headers(scope=scope).getlist("origin")
            if origins and (
                len(origins) != 1 or not self.settings.permits_browser_origin(origins[0])
            ):
                response = JSONResponse(
                    {"detail": "Unrecognized browser origin for a local write."}, status_code=403
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
