"""Who may use the server: only a browser on this machine that was given
the startup token. See docs/plans/WEB-UI.md, "Access".

- The token is made at startup and printed in the URL. Visiting any page
  with ?token=<token> swaps it for a cookie and redirects to the same page
  without it.
- Every other request needs the cookie.
- The Host header must be this server's own (127.0.0.1 or localhost with
  its port), which stops DNS rebinding.
- Requests that can change something (anything but GET and HEAD) need an
  Origin header that is this server's own, which stops cross-site requests.
"""

import hmac
import secrets
from urllib.parse import parse_qsl, urlencode

from starlette.responses import PlainTextResponse, RedirectResponse

SAFE_METHODS = {"GET", "HEAD"}


def new_token():
    return secrets.token_urlsafe(32)


def local_hosts(port):
    return {f"127.0.0.1:{port}", f"localhost:{port}"}


class Access:
    """ASGI middleware enforcing the rules above."""

    def __init__(self, app, token, hosts):
        self.app = app
        self.token = token
        self.hosts = set(hosts)
        self.origins = {f"http://{h}" for h in self.hosts}
        # Cookies aren't kept apart by port, so the name carries it.
        port = next(iter(self.hosts)).rpartition(":")[2] or "0"
        self.cookie = f"nixlab_ui_{port}"

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        response = self.check(scope)
        if response is not None:
            return await response(scope, receive, send)
        return await self.app(scope, receive, send)

    def _ok(self, value):
        return bool(value) and hmac.compare_digest(value.encode(), self.token.encode())

    def check(self, scope):
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if headers.get("host", "") not in self.hosts:
            return PlainTextResponse("Unknown host.\n", status_code=421)

        method = scope.get("method", "GET")
        if method not in SAFE_METHODS and headers.get("origin") not in self.origins:
            return PlainTextResponse("Cross-origin request refused.\n", status_code=403)

        query = dict(parse_qsl(scope.get("query_string", b"").decode("latin-1")))
        if "token" in query and method in SAFE_METHODS:
            if not self._ok(query.pop("token")):
                return PlainTextResponse("Wrong token. Use the URL ui.sh printed.\n", status_code=401)
            location = scope.get("path", "/") + (f"?{urlencode(query)}" if query else "")
            response = RedirectResponse(location, status_code=303)
            response.set_cookie(self.cookie, self.token, httponly=True, samesite="strict", path="/")
            return response

        if not self._ok(self._cookie(headers.get("cookie", ""))):
            return PlainTextResponse(
                "Not signed in. Open the URL ui.sh printed, with its token.\n", status_code=401)
        return None

    def _cookie(self, header):
        for part in header.split(";"):
            name, _, value = part.strip().partition("=")
            if name == self.cookie:
                return value
        return ""
