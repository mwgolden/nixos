"""Who may use the server: someone signed in with one of the UI's accounts
(ui/server/users.py; docs/plans/HOME-CORE.md, 2.2).

- The Host header must be one of this server's own names, which stops DNS
  rebinding.
- Requests that can change something (anything but GET and HEAD) need an
  Origin header that is this server's own, which stops cross-site requests.
- Everything under /api/ needs a session, except /api/login and
  /api/session. The front end's files are served to anyone who passes the
  Host check: they hold no data, and the login page is one of them.

Sessions are kept in memory, so restarting the server signs everyone out,
and nothing about them is written to disk. A session ends after IDLE
without a request, after LONGEST in any case, or on logout.
"""

import json
import math
import re
import secrets
import threading
import time

from starlette.responses import JSONResponse, PlainTextResponse

SAFE_METHODS = {"GET", "HEAD"}
# On every response: the pages can't be framed by another site, types
# aren't guessed, and no URL leaks in a Referer.
HEADERS = [(b"x-frame-options", b"DENY"), (b"content-security-policy", b"frame-ancestors 'none'"),
           (b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")]
PUBLIC_API = {"/api/login", "/api/session"}

# Roles, least first (docs/plans/HOME-CORE.md, 2.2). Reading needs a
# viewer; anything that changes something needs an operator, except the
# requests below, which only send a body. Some changes need an admin: the
# routes here, and the run actions in ADMIN_ACTIONS, checked where the
# action is known (app.py).
ROLES = ("viewer", "operator", "admin")
VIEWER_CHANGES = [re.compile(p) for p in (r"^/api/logout$", r"^/api/validate$", r"^/api/networks/[^/]+/preview$",
                                           r"^/api/networks/[^/]+/rebase$",
                                           r"^/api/networks/[^/]+/move/preview$",
                                           r"^/api/networks/[^/]+/diagram/preview$", r"^/api/ssh/sign$",
                                           # With dry_run it only checks; app.py refuses a real one below operator.
                                           r"^/api/new-network$")]
# Admin only, even to read.
ADMIN_PATHS = [re.compile(p) for p in (r"^/api/templates/new(/.*)?$", r"^/api/site(/.*)?$", r"^/api/templates/[^/]+/settings$", r"^/api/templates/[^/]+/pin$", r"^/api/templates/[^/]+/pin-draft$", r"^/api/accounts(/.*)?$", r"^/api/openbao/[^/]+/unseal$",
                                       r"^/api/secrets(/.*)?$", r"^/api/remote$",
                                       r"^/api/checks/settings$", r"^/api/checks/restore$",
                                       r"^/api/networks/[^/]+/delete$")]
ADMIN_ACTIONS = {"destroy-host", "destroy-network", "remove-data-disk", "template-build", "template-check", "template-move",
                 "snapshot-remove", "snapshot-remove-old", "snapshot-rollback", "template-update",
                 "template-declare"}


# Asking again: a fresh code from the authenticator app before a destroy, a
# template rebuild, unsealing or an account change, good for this long.
STEP_UP_WINDOW = 300
# The code given at login counts for the whole session, so a session doesn't
# ask again. The typed name and the Allow destroy switch still guard destroys.
LOGIN_STEPS_UP = True


def step_up_needed(action, options):
    return action in ("destroy-host", "destroy-network", "remove-data-disk", "template-move", "snapshot-rollback", "template-update") or \
        (action == "template-build" and bool(options.get("force") or options.get("rebuild")))


def has_role(role, needed):
    return role in ROLES and ROLES.index(role) >= ROLES.index(needed)


def needed_role(method, path):
    if any(p.match(path) for p in ADMIN_PATHS):
        return "admin"
    if method in SAFE_METHODS:
        return "viewer"
    if any(p.match(path) for p in VIEWER_CHANGES):
        return "viewer"
    return "operator"
IDLE = 12 * 3600
LONGEST = 7 * 24 * 3600


def local_hosts(port, names=()):
    """The Host headers this server answers to: 127.0.0.1 and localhost on
    its port, and any other names given (such as nixlab.home.arpa)."""
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    for name in names:
        hosts.add(name)
        hosts.add(f"{name}:{port}")
    return hosts


class Sessions:
    def __init__(self, idle=IDLE, longest=LONGEST, clock=time.time, login_steps_up=None):
        self.idle, self.longest, self.clock = idle, longest, clock
        self.login_steps_up = login_steps_up  # None: LOGIN_STEPS_UP
        self.lock = threading.Lock()
        self.items = {}

    def create(self, user, role):
        sid = secrets.token_urlsafe(32)
        now = self.clock()
        with self.lock:
            self.items[sid] = {"user": user, "role": role, "created": now, "seen": now, "stepped_up": 0,
                               "login_stepped_up": LOGIN_STEPS_UP if self.login_steps_up is None else self.login_steps_up}
        return sid

    def get(self, sid, touch=True):
        """The session, or None when there's none or it has expired."""
        if not sid:
            return None
        now = self.clock()
        with self.lock:
            session = self.items.get(sid)
            if session is None:
                return None
            if now - session["seen"] > self.idle or now - session["created"] > self.longest:
                del self.items[sid]
                return None
            if touch:
                session["seen"] = now
            return dict(session, id=sid)

    def stepped_up(self, sid):
        """Whether the session's login code counts (LOGIN_STEPS_UP), or it
        gave a fresh code within STEP_UP_WINDOW."""
        session = self.get(sid, touch=False)
        return bool(session) and (session.get("login_stepped_up", False)
                                  or self.clock() - session["stepped_up"] <= STEP_UP_WINDOW)

    def update(self, sid, **changes):
        with self.lock:
            if sid in self.items:
                self.items[sid].update(changes)

    def end(self, sid):
        with self.lock:
            self.items.pop(sid, None)

    def end_user(self, user):
        with self.lock:
            for sid in [s for s, v in self.items.items() if v["user"] == user]:
                del self.items[sid]

    def end_short(self, short):
        """Ends the session whose ID starts with short (as of() shows them).
        True when there was one."""
        with self.lock:
            matches = [sid for sid in self.items if sid.startswith(short)] if len(short) >= 8 else []
            for sid in matches:
                del self.items[sid]
        return bool(matches)

    def of(self, user=None):
        """Live sessions (all, or one user's), newest first, IDs shortened."""
        now = self.clock()
        with self.lock:
            live = [(sid, s) for sid, s in self.items.items()
                    if now - s["seen"] <= self.idle and now - s["created"] <= self.longest
                    and (user is None or s["user"] == user)]
        return [{"id": sid[:8], "user": s["user"], "role": s["role"], "created": s["created"], "seen": s["seen"]}
                for sid, s in sorted(live, key=lambda item: -item[1]["created"])]


class Logins:
    """Growing delays after failed logins, per account name and per address,
    and a log of every attempt (never the password or code)."""

    FREE = 3          # failures before any delay
    LONGEST_WAIT = 900

    def __init__(self, log_path=None, clock=time.time):
        self.log_path, self.clock = log_path, clock
        self.lock = threading.Lock()
        self.failures = {}  # key -> (count, time of the last)

    def _wait(self, key):
        count, last = self.failures.get(key, (0, 0))
        if count < self.FREE:
            return 0
        until = last + min(2 ** (count - self.FREE), self.LONGEST_WAIT)
        left = until - self.clock()
        return math.ceil(left) if left > 0 else 0

    def wait(self, name, address):
        """Seconds before another try is allowed, or 0."""
        with self.lock:
            return max(self._wait(("name", name)), self._wait(("address", address)))

    def failed(self, name, address, why):
        with self.lock:
            for key in (("name", name), ("address", address)):
                count, _ = self.failures.get(key, (0, 0))
                self.failures[key] = (count + 1, self.clock())
        self._log(name, address, False, why)

    def succeeded(self, name, address):
        with self.lock:
            self.failures.pop(("name", name), None)
            self.failures.pop(("address", address), None)
        self._log(name, address, True, "")

    def _log(self, name, address, ok, why):
        if not self.log_path:
            return
        entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(self.clock())), "address": address,
                 "name": str(name)[:64], "ok": ok, "why": why}
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a") as log:
            log.write(json.dumps(entry) + "\n")


class Access:
    """ASGI middleware enforcing the rules above. Puts the session, when
    there is one, in scope["state"]["session"]."""

    def __init__(self, app, sessions, hosts, secure=False, plain_hosts=()):
        """hosts: the Host headers served, over HTTPS when secure. plain_hosts:
        with secure, the ones also served over plain HTTP (127.0.0.1 on the
        UI machine, for the SSH tunnel). Each request is checked against
        those of its own scheme."""
        self.app = app
        self.sessions = sessions
        self.hosts = set(hosts)
        self.secure = secure
        self.sites = {"https": set(), "http": set()}
        self.sites["https" if secure else "http"] |= self.hosts
        if secure:
            self.sites["http"] |= set(plain_hosts)
        self.origins = {scheme: {f"{scheme}://{h}" for h in hosts} for scheme, hosts in self.sites.items()}
        # A browser omits the default port from Origin.
        self.origins["https"] |= {f"https://{h.rsplit(':', 1)[0]}" for h in self.sites["https"] if h.endswith(":443")}
        port = sorted(self.hosts)[0].rpartition(":")[2] or "0"
        self.cookie = f"nixlab_session_{port}"

    @staticmethod
    def scheme(scope):
        return "https" if scope.get("scheme") in ("https", "wss") else "http"

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        https = self.scheme(scope) == "https"
        extra = HEADERS + ([(b"strict-transport-security", b"max-age=31536000")] if https else [])

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": list(message.get("headers", [])) + extra}
            await send(message)

        response = self.check(scope)
        if response is not None:
            return await response(scope, receive, send_with_headers)
        return await self.app(scope, receive, send_with_headers)

    def check(self, scope):
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        scheme = self.scheme(scope)
        if headers.get("host", "") not in self.sites[scheme]:
            return PlainTextResponse("Unknown host.\n", status_code=421)

        method = scope.get("method", "GET")
        if method not in SAFE_METHODS and headers.get("origin") not in self.origins[scheme]:
            return PlainTextResponse("Cross-origin request refused.\n", status_code=403)

        session = self.sessions.get(self.session_id(headers.get("cookie", "")))
        scope.setdefault("state", {})["session"] = session
        path = scope.get("path", "/")
        if path.startswith("/api/") and path not in PUBLIC_API:
            if session is None:
                return JSONResponse({"detail": "Not signed in."}, status_code=401)
            needed = needed_role(method, path)
            if not has_role(session["role"], needed):
                return JSONResponse({"detail": f"That needs the {needed} role; {session['user']} is "
                                               f"{session['role']}."}, status_code=403)
        return None

    def session_id(self, header):
        for part in header.split(";"):
            name, _, value = part.strip().partition("=")
            if name == self.cookie:
                return value
        return ""
