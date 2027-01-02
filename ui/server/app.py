"""The web app: the API under /api and the built front end at /."""

import asyncio
import contextlib
import json
import os
import pathlib
import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import check_proxmox, check_sites, check_storage, editor, move, rebase
from .access import ADMIN_ACTIONS, Access, Logins, Sessions, has_role, step_up_needed
from .checks import Scheduler, Store as CheckStore, enabled as checks_enabled
from .locks import Locks
from .networks import NAME_RE, InvalidNetworks, LiveSettings, Networks, selected_dir
from .openbao import OpenBaoHealth, UnsealError
from .backup import Backup
from .remote import RemoteError, Remotes
from .secrets import HostSecrets, SecretsError
from .proxmox import Proxmox
from .releases import ReleaseError, Releases, Selection
from .repo import GitError, Repo
from .runs import RunError, Runs
from .sshcert import CertError, Certificates
from .newtemplate import NewTemplates, TemplateFormError
from .site import SiteError, SiteSettings
from .freshness import Freshness
from .pindrafts import PinDrafts
from .template import Template
from . import totp
from .users import ROLES, AccountError, Accounts

ROOT = pathlib.Path(__file__).resolve().parents[2]
# The built front end: ui/web/dist, or the image's copy in Docker.
WEB_DIST = pathlib.Path(os.environ.get("NIXLAB_UI_WEB") or ROOT / "ui" / "web" / "dist")


class SuggestRequest(BaseModel):
    text: str | None = None  # the page's draft, when there is one


class CheckItemRequest(BaseModel):
    check: str
    id: str


class CheckSettingsRequest(BaseModel):
    check: str
    enabled: bool | None = None
    interval: int | None = None  # seconds, at least 60


class LoginRequest(BaseModel):
    name: str
    password: str
    code: str


class AccountRequest(BaseModel):
    name: str
    role: str
    password: str
    secret: str      # from /api/accounts/enrol
    app_code: str    # from the new account's authenticator app, proving it's enrolled
    code: str = ""   # a fresh code of the admin's own (asking again)


class RoleRequest(BaseModel):
    role: str
    code: str = ""


class StepUpRequest(BaseModel):
    code: str = ""


class SecretsRequest(BaseModel):
    code: str = ""
    values: dict[str, str] = {}


class RemoteRequest(BaseModel):
    code: str = ""
    kind: str  # "gitea", "url" or "none"
    host: str = ""
    repo: str = "networks"
    url: str = ""


class ValidateRequest(BaseModel):
    name: str
    text: str


class NewNetworkRequest(BaseModel):
    name: str
    type: str = "isolated"
    bridge: str = ""
    cidr: str = ""
    gateway: str = ""
    nameserver: str = ""
    upstream: str = ""  # isolated
    dhcp_start: str = ""  # isolated: required; home: the home router's pool, optional
    dhcp_end: str = ""
    router_vm_id: int | None = None  # isolated
    wan_ip: str = ""  # isolated: the router's address on the upstream network
    dmz_bridge: str = ""  # isolated, optional: a DMZ (docs/plans/NETWORK-FEATURES-UI.md, N5.2)
    dmz_cidr: str = ""
    dmz_gateway: str = ""
    dry_run: bool = False


class DeleteNetworkRequest(BaseModel):
    confirm: str
    code: str | None = None
    remove_bridge: bool = False


class LayoutRequest(BaseModel):
    positions: dict[str, dict[str, float]]  # diagram node id -> {"x", "y"}


class AppSettingsDraft(BaseModel):
    """A draft of one host's application settings file: its text (else the
    file on disk, or nothing), changes made to that, or deleted."""
    text: str | None = None
    changes: list[dict] = []
    delete: bool = False


class RebaseRequest(BaseModel):
    # The files as the draft was started on them, and its steps, oldest
    # first: [{commands, before: {text, apps}}] (DRAFT-DIFF-AND-COMMANDS.md C4.1).
    base_text: str
    base_apps: dict[str, str | None] = {}
    steps: list[dict] = []


class PreviewRequest(BaseModel):
    text: str | None = None
    changes: list[dict] = []
    # Hosts' application settings, by host name (docs/plans/completed/APP-SETTINGS.md).
    app_settings: dict[str, AppSettingsDraft] = {}


class AppSettingsSave(BaseModel):
    base_hash: str = ""  # "" for a file that doesn't exist yet
    text: str | None = None  # None deletes it


class SaveRequest(BaseModel):
    base_hash: str
    text: str
    app_settings: dict[str, AppSettingsSave] = {}


class MoveRequest(BaseModel):
    """A host's move to another network (docs/plans/completed/MOVE-HOST.md, section 4)."""
    host: str
    network: str
    ip: str | None = None
    zone: str = "lan"
    gitea: str | None = None
    declined: list[str] = []
    # For the save: the preview's hashes of every file it changes, by path
    # under the networks folder ("" for a file that doesn't exist yet).
    hashes: dict[str, str] = {}


class SignRequest(BaseModel):
    instance: str
    user: str
    password: str
    totp: str = ""
    roles: list[str]
    public_key: str
    ttl: str = ""


class ReleaseRequest(BaseModel):
    code_name: str = ""
    notes: str = ""


class RunRequest(BaseModel):
    action: str
    network: str | None = None
    host: str | None = None
    confirm: str | None = None
    template: str | None = None  # template-build and template-check
    snapshot: str | None = None  # snapshot-remove and snapshot-rollback
    iso: str | None = None  # iso-upload, and template-build from an ISO in build/
    options: dict[str, bool | int] = {}
    code: str = ""  # a fresh TOTP code, for actions that ask again
    source: str | None = None  # move-host: the network the host comes from


class WebFiles(StaticFiles):
    """The built front end. The page is checked with the server on every
    load (no-cache), so a browser picks up a new build after a redeploy
    rather than its cached copy, which would load the old bundle and call
    endpoints the new server may not have. Vite names each asset after its
    contents, so those never change and are kept."""

    def file_response(self, full_path, *args, **kwargs):
        response = super().file_response(full_path, *args, **kwargs)
        assets = pathlib.PurePath(full_path).parent.name == "assets"
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if assets else "no-cache"
        return response


def create_app(accounts, hosts, root=ROOT, web_dist=WEB_DIST, proxmox=None, runs=None, template=None,
               bao_session=None, secure=False, sessions=None, logins=None, plain_hosts=(), gitea_session=None,
               home=None, pin_drafts=None, checks=None, run_checks=None):
    """accounts: ui.server.users.Accounts. hosts: the Host headers served
    (access.local_hosts). secure: served over HTTPS, so cookies are too.
    plain_hosts: with secure, Host headers also served over plain HTTP
    (127.0.0.1, for the SSH tunnel), whose cookies aren't marked Secure."""
    sessions = sessions or Sessions()
    logins = logins or Logins(pathlib.Path(root) / "ui-state" / "logins.log")
    networks = Networks(root)
    # What acts on Proxmox uses the selected release's site settings, as
    # the runs do (docs/plans/completed/NIXOS-TEMPLATES.md, 3.1), read again when
    # another release is selected.
    settings = LiveSettings(root, lambda: selected_dir(root))
    if proxmox is None:
        proxmox = Proxmox(root, settings)
    locks = Locks(root)
    if template is None:
        template = Template(root, settings, proxmox, locks,
                            network_configs=lambda: Networks(root, directory=selected_dir(root))._configs(),
                            freshness=Freshness(root))
    if runs is None:
        runs = Runs(root, networks, locks, templates=template.declared)
    new_templates = NewTemplates(root, networks, proxmox)
    # The daily check's drafts (ui/server/pindrafts.py), against the branch's
    # pins, as Update pin... is.
    if pin_drafts is None:
        pin_drafts = PinDrafts(root, templates=lambda: (networks.vars.loaded.get("templates") or {}).get("templates")
                               or {})
    site_settings = SiteSettings(root, networks, proxmox)
    certificates = Certificates(root, networks, session=bao_session)
    openbao = OpenBaoHealth(pathlib.Path(root), networks, session=bao_session)
    host_secrets = HostSecrets(pathlib.Path(root), networks, session=bao_session)
    backup = Backup(pathlib.Path(root), networks, host_secrets, users_file=getattr(accounts, "path", None))
    remotes = Remotes(pathlib.Path(root), networks, host_secrets, session=gitea_session, home=home)

    # The checks it runs by itself (checks.py; docs/plans/SCHEDULED-CHECKS.md),
    # only with NIXLAB_CHECKS=on. Each epic adds its checks to the list.
    check_store = CheckStore(root)
    if checks is None:
        release_files = lambda: Networks(root, directory=selected_dir(root))  # noqa: E731
        checks = [check_proxmox.check(root, proxmox, release_files),
                  check_storage.check(proxmox, settings, release_files, template),
                  check_sites.check(root, release_files)]
    scheduler = Scheduler(check_store, list(checks))
    if run_checks is None:
        run_checks = checks_enabled()

    @contextlib.asynccontextmanager
    async def lifespan(_):
        loop = asyncio.create_task(scheduler.loop()) if run_checks else None
        yield
        if loop:
            loop.cancel()
        # Runs end with the server, as they would with a terminal closed.
        await asyncio.to_thread(runs.stop_all)

    api = FastAPI(title="nixlab", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    # Signing in

    cookie_name = Access(None, sessions, hosts, secure, plain_hosts).cookie

    @api.get("/api/session")
    def session_state(request: Request):
        """Who is signed in, or whether there are any accounts at all."""
        session = request.scope.get("state", {}).get("session")
        if session is None:
            return {"signed_in": False, "accounts": bool(accounts.names())}
        return {"signed_in": True, "user": session["user"], "role": session["role"],
                "idle_seconds": sessions.idle, "ends": session["created"] + sessions.longest,
                # The login's code counts for the session: the page doesn't ask for another.
                "asks_code": not session.get("login_stepped_up", False)}

    @api.post("/api/login")
    def login(request: LoginRequest, raw: Request):
        address = raw.client.host if raw.client else "unknown"
        name = request.name.strip()
        wait = logins.wait(name, address)
        if wait:
            return JSONResponse({"detail": f"Too many failed logins. Try again in {wait} seconds."},
                                status_code=429, headers={"Retry-After": str(wait)})
        # The password check costs the same for unknown names (users.check_login), and
        # the answer doesn't say which part was wrong. A code is only spent once the
        # password is right.
        password_ok = accounts.check_login(name, request.password)
        code_ok = password_ok and accounts.use_code(name, request.code)
        if not (password_ok and code_ok):
            logins.failed(name, address, "password" if not password_ok else "code")
            return JSONResponse({"detail": "Wrong name, password or code."}, status_code=401)
        logins.succeeded(name, address)
        user = accounts.get(name)
        sid = sessions.create(name, user["role"])
        response = JSONResponse({"signed_in": True, "user": name, "role": user["role"]})
        response.set_cookie(cookie_name, sid, httponly=True, samesite="strict", secure=raw.url.scheme == "https", path="/",
                            max_age=sessions.longest)
        return response

    @api.post("/api/logout")
    def logout(request: Request):
        session = request.scope.get("state", {}).get("session")
        if session:
            sessions.end(session["id"])
        response = JSONResponse({"signed_in": False})
        response.delete_cookie(cookie_name, path="/", httponly=True, samesite="strict",
                               secure=request.url.scheme == "https")
        return response

    def step_up(raw, code):
        """None when the session may go ahead with a destructive action (it
        gave a fresh code within the window, or gives one now), else the
        refusal."""
        session = raw.scope["state"]["session"]
        if sessions.stepped_up(session["id"]):
            return None
        address = raw.client.host if raw.client else "unknown"
        wait = logins.wait(session["user"], address)
        if wait:
            return JSONResponse({"detail": f"Too many wrong codes. Try again in {wait} seconds.", "step_up": True},
                                status_code=429)
        if code and accounts.use_code(session["user"], code):
            sessions.update(session["id"], stepped_up=sessions.clock())
            return None
        if code:
            logins.failed(session["user"], address, "step-up code")
        return JSONResponse({"detail": "Enter a fresh code from your authenticator app to do this."
                                       if not code else "That code is wrong or was already used.",
                             "step_up": True}, status_code=403)

    def who(raw):
        """The signed-in account, and the identity its git commits and tags use."""
        name = raw.scope["state"]["session"]["user"]
        return name, (name, f"{name}@nixlab-ui")

    # The checks it runs by itself (checks.py; docs/plans/SCHEDULED-CHECKS.md).
    # Reading them is for viewers, Check now and dismissing for operators,
    # their settings and restoring a dismissed item for admins (access.ADMIN_PATHS).

    def checks_view():
        with scheduler.lock:
            running = set(scheduler.running)
        return check_store.view(scheduler.checks.values(), running_since=scheduler.started, running=running)

    def known_check(name):
        if name not in scheduler.checks:
            raise HTTPException(404, f"There is no check called {name}.")
        return scheduler.checks[name]

    @api.get("/api/checks")
    def checks_state():
        """Each check's last run and what needs attention, dismissals applied."""
        return checks_view()

    @api.get("/api/checks/sites")
    def checks_sites():
        """Each proxy site's last result from the sites check (check_sites.py), by name."""
        return {"sites": check_store.state("sites").get("sites") or {},
                "ran_at": check_store.record().get("sites", {}).get("ran_at")}

    @api.post("/api/checks/{name}/run")
    def checks_run(name: str):
        """Check now: starts the check in the background; GET /api/checks shows it running, then its result."""
        check = known_check(name)
        if not check.enabled_here():
            raise HTTPException(409, f"The {check.title} check can't run on this machine: {check.description}")
        if not scheduler.run_now(name):
            raise HTTPException(409, f"The {check.title} check is running already.")
        return checks_view()

    @api.post("/api/checks/dismiss")
    def checks_dismiss(request: CheckItemRequest, raw: Request):
        """Hides an item while its text stays the same, until its check stops reporting it."""
        known_check(request.check)
        if not check_store.dismiss(request.check, request.id, who(raw)[0]):
            raise HTTPException(404, "That item isn't reported any more.")
        return checks_view()

    @api.post("/api/checks/restore")
    def checks_restore(request: CheckItemRequest):
        """Shows a dismissed item again (admins)."""
        known_check(request.check)
        if not check_store.restore(request.check, request.id):
            raise HTTPException(404, "That item isn't dismissed.")
        return checks_view()

    @api.get("/api/checks/settings")
    def checks_settings():
        """Each check's on/off and interval, with its default (admins)."""
        return {"checks": [{"name": c.name, "title": c.title, "default_interval": c.interval, **check_store.check_settings(c)}
                           for c in scheduler.checks.values()]}

    @api.put("/api/checks/settings")
    def checks_settings_put(request: CheckSettingsRequest):
        """Turns a check on or off, or changes how often it runs (admins)."""
        known_check(request.check)
        if request.interval is not None and request.interval < 60:
            raise HTTPException(422, "A check runs at most once a minute: interval must be 60 seconds or more.")
        check_store.set_check(request.check, enabled=request.enabled, interval=request.interval)
        return checks_settings()

    # Accounts (admins only: access.ADMIN_PATHS)

    def admins():
        return [u for u in accounts.summary() if u["role"] == "admin"]

    @api.get("/api/accounts")
    def list_accounts():
        return {"accounts": accounts.summary(), "sessions": sessions.of(), "roles": list(ROLES)}

    @api.post("/api/accounts/enrol")
    def enrol():
        """A new TOTP secret for an account about to be made, with its QR
        code when qrencode is installed. Nothing is saved yet."""
        secret = totp.new_secret()
        return {"secret": secret, "uri": totp.uri(secret, "new account"), "qr_svg": totp.qr(
            totp.uri(secret, "new account"), "SVG")}

    @api.post("/api/accounts")
    def add_account(request: AccountRequest, raw: Request):
        refused = step_up(raw, request.code)
        if refused:
            return refused
        if totp.verify(request.secret, request.app_code) is None:
            return JSONResponse({"detail": "The code from the new account's app doesn't match: scan the QR code "
                                           "again, check the phone's clock, and use the next code."}, status_code=400)
        try:
            accounts.add(request.name.strip(), request.password, request.role, request.secret)
        except AccountError as err:
            return JSONResponse({"detail": str(err)}, status_code=400)
        return list_accounts()

    @api.post("/api/accounts/{name}/remove")
    def remove_account(name: str, request: StepUpRequest, raw: Request):
        refused = step_up(raw, request.code)
        if refused:
            return refused
        if [a["name"] for a in admins()] == [name]:
            return JSONResponse({"detail": f"{name} is the only admin: make another admin first."}, status_code=409)
        try:
            accounts.remove(name)
        except AccountError as err:
            return JSONResponse({"detail": str(err)}, status_code=404)
        sessions.end_user(name)
        return list_accounts()

    @api.post("/api/accounts/{name}/role")
    def change_role(name: str, request: RoleRequest, raw: Request):
        refused = step_up(raw, request.code)
        if refused:
            return refused
        if request.role != "admin" and [a["name"] for a in admins()] == [name]:
            return JSONResponse({"detail": f"{name} is the only admin: make another admin first."}, status_code=409)
        try:
            accounts.set_role(name, request.role)
        except AccountError as err:
            return JSONResponse({"detail": str(err)}, status_code=400)
        sessions.end_user(name)  # its sessions carry the old role
        return list_accounts()

    @api.post("/api/accounts/sessions/{short}/end")
    def end_session(short: str):
        if not sessions.end_short(short):
            return JSONResponse({"detail": "No such session."}, status_code=404)
        return list_accounts()

    def require_name(name):
        if networks.path(name) is None:
            raise HTTPException(400, "A network name is lowercase letters, digits and '-', "
                                     "starting with a letter.")

    @api.get("/api/networks")
    def list_networks():
        return networks.overview()

    @api.get("/api/networks/{name}")
    def read_network(name: str):
        require_name(name)
        text = networks.read_text(name)
        if text is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        return {"name": name, "file": networks.label(name), "text": text, "hash": editor.text_hash(text),
                "data": editor.data(text), "app_settings": app_settings_files(name, {}),
                "hosts_yaml": editor.hosts_yaml(text), "blocks_yaml": editor.blocks_yaml(text), **networks.validate(name, text)}

    def app_settings_files(name, drafts):
        """Each host's application settings file on disk with its draft
        (drafts: {host: text, or None for deleted}): {host: {file, text,
        hash (on disk, "" when it isn't), exists, changed, diff, values}}."""
        disk = networks.app_texts(name)
        out = {}
        for host in sorted(set(disk) | set(drafts)):
            before = disk.get(host)
            after = drafts[host] if host in drafts else before
            label = networks.app_rel(name, host)
            out[host] = {"file": label, "text": after or "", "hash": editor.text_hash(before) if before is not None else "",
                         "exists": after is not None, "changed": after != before,
                         "diff": editor.diff(before or "", after or "", name, label) if after != before else "",
                         "values": (editor.data(after) or {}) if after else {}}
        return out

    def app_settings_drafts(name, requested):
        """The texts of a preview's drafts: {host: text, or None}. Raises
        HTTPException for a bad name or change."""
        disk = networks.app_texts(name)
        drafts = {}
        for host, draft in requested.items():
            if networks.app_path(name, host) is None:
                raise HTTPException(400, f"'{host}' isn't a host name.")
            if draft.delete:
                drafts[host] = None
                continue
            text = draft.text if draft.text is not None else disk.get(host, "")
            if draft.changes:
                try:
                    text = editor.prune_empty(editor.apply(text, draft.changes))
                except editor.EditError as err:
                    raise HTTPException(400, f"{networks.app_rel(name, host)}: {err}")
            drafts[host] = text
        return drafts

    @api.get("/api/repo")
    def repo_state():
        """The network folder's git state: branch, last commit, changed
        files, remote, ahead and behind (against the last fetch)."""
        try:
            return Repo(networks.dir).state()
        except GitError as err:
            return JSONResponse({"detail": str(err)}, status_code=500)

    @api.post("/api/repo/sync")
    def repo_sync():
        """Fetch, fast-forward if only the remote moved, push if only this
        copy did; never a merge."""
        try:
            return Repo(networks.dir).sync()
        except GitError as err:
            return JSONResponse({"detail": str(err)}, status_code=500)

    def releases():
        return Releases(Repo(networks.dir), networks, Repo(root))

    @api.get("/api/releases")
    def list_releases(fetch: bool = True):
        """Every release, newest first, with whether its tag moved since it
        was first seen; fetches new tags first unless fetch=false."""
        return releases().listing(fetch=fetch)

    @api.post("/api/releases")
    def make_release(request: ReleaseRequest, raw: Request):
        """Tags the branch's head as a release, when every file as
        committed passes the checks, and pushes the tag."""
        try:
            return releases().make(request.code_name, request.notes, author=who(raw)[1])
        except (ReleaseError, GitError) as err:
            return JSONResponse({"detail": str(err)}, status_code=409)

    @api.get("/api/releases/selected")
    def selected_release():
        return Selection(releases()).status()

    @api.get("/api/releases/{tag}/preview")
    def preview_release(tag: str):
        """What selecting it would do: checks, diff, rollback, dropped hosts."""
        try:
            return Selection(releases()).preview(tag)
        except (ReleaseError, GitError) as err:
            return JSONResponse({"detail": str(err)}, status_code=409)

    @api.post("/api/releases/{tag}/select")
    def select_release(tag: str, raw: Request):
        try:
            return Selection(releases()).select(tag, by=who(raw)[0])
        except (ReleaseError, GitError) as err:
            return JSONResponse({"detail": str(err)}, status_code=409)

    @api.get("/api/openbao")
    def openbao_state(refresh: bool = False):
        """Each OpenBao's health: active, sealed, not initialized, unreachable."""
        try:
            return openbao.state(refresh)
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors}, status_code=409)

    @api.post("/api/openbao/{host_id}/unseal")
    def unseal_openbao(host_id: str, request: StepUpRequest, raw: Request):
        """Unseals it with its init file's keys. Admins only, asking again."""
        refused = step_up(raw, request.code)
        if refused:
            return refused
        try:
            return openbao.unseal(host_id)
        except UnsealError as err:
            return JSONResponse({"detail": str(err)}, status_code=err.status)
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors}, status_code=409)

    # Hosts' secrets (admins only: access.ADMIN_PATHS). Seeing or changing
    # values asks again for a fresh code.

    @api.get("/api/secrets")
    def secrets_listing():
        """Where each host's secrets are and which keys are set, no values."""
        try:
            return host_secrets.listing()
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors}, status_code=409)

    @api.post("/api/secrets/backup")
    def secrets_backup(request: StepUpRequest, raw: Request):
        """Everything that can't be made again, as a .tar.gz (backup.py)."""
        refused = step_up(raw, request.code)
        if refused:
            return refused
        try:
            name, data = backup.make(who(raw)[0])
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors}, status_code=409)
        return StreamingResponse(iter([data]), media_type="application/gzip",
                                 headers={"Content-Disposition": f'attachment; filename="{name}"',
                                          "Cache-Control": "no-store"})

    @api.post("/api/secrets/{host_id}/read")
    def secrets_read(host_id: str, request: StepUpRequest, raw: Request):
        refused = step_up(raw, request.code)
        if refused:
            return refused
        try:
            return host_secrets.read(host_id, who(raw)[0])
        except SecretsError as err:
            return JSONResponse({"detail": str(err)}, status_code=err.status)
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors}, status_code=409)

    @api.post("/api/secrets/{host_id}")
    def secrets_write(host_id: str, request: SecretsRequest, raw: Request):
        refused = step_up(raw, request.code)
        if refused:
            return refused
        try:
            return host_secrets.write(host_id, request.values, who(raw)[0])
        except SecretsError as err:
            return JSONResponse({"detail": str(err)}, status_code=err.status)
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors}, status_code=409)

    # The network repository's remote (admins only: access.ADMIN_PATHS).
    # Changing it asks again for a fresh code: it decides where the network
    # files go.

    @api.get("/api/remote")
    def remote_status():
        return remotes.status()

    @api.post("/api/remote")
    def remote_change(request: RemoteRequest, raw: Request):
        refused = step_up(raw, request.code)
        if refused:
            return refused
        user = who(raw)[0]
        try:
            if request.kind == "gitea":
                return remotes.use_gitea(request.host, request.repo, user)
            if request.kind == "url":
                return remotes.use_url(request.url, user)
            if request.kind == "none":
                return remotes.remove(user)
        except (RemoteError, GitError) as err:
            return JSONResponse({"detail": str(err)}, status_code=409)
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors}, status_code=409)
        return JSONResponse({"detail": "kind is gitea, url or none."}, status_code=422)

    @api.get("/api/schema")
    def schema():
        """Each host type's settings, for the editor's forms."""
        return {"host_types": networks.nc.HOST_TYPES, "data_disk_types": networks.nc.DATA_DISK_TYPES,
                # Data disks' mounts (docs/plans/completed/DATA-DISK.md): each type's
                # path for its first disk, the default for other types, and
                # how many a host may have.
                "data_disk_mounts": networks.nc.DATA_DISK_MOUNTS,
                "data_disk_default_mount": networks.nc.GENERIC_DATA_DISK_MOUNT,
                "data_disks_max": networks.nc.DATA_DISKS_MAX,
                # The types that can't have swap: (docs/plans/completed/SWAP.md).
                "swap_refused_types": sorted(networks.nc.SWAP_REFUSED_TYPES),
                "settings": {kind: networks.nc.settings_schema(kind) for kind in networks.nc.HOST_TYPES},
                # What a new host of each type must name to pass the checks, for
                # the add dialog (docs/plans/DRAFT-DIFF-AND-COMMANDS.md, D0.4).
                "required_refs": networks.nc.required_host_refs(),
                # Blocks of the network: mapping the forms edit, such as the DMZ
                # (docs/plans/NETWORK-FEATURES-UI.md).
                "network": {block: networks.nc.network_block_schema(block) for block in ("dmz", "security")},
                # How each type takes application settings, with its
                # catalogue of known keys; types without them are left out.
                "app_settings": {kind: spec for kind in networks.nc.HOST_TYPES
                                 if (spec := networks.nc.app_settings_spec(kind)) is not None},
                # Extension names for postgres's x-suggest fields, per release and version.
                "postgres_extensions": networks.nc.pg_extensions_suggestions(),
                "next_vm_id": networks.next_vm_id(),
                # The branch's declared templates, for the template: fields.
                **networks.template_choices()}

    @api.post("/api/networks/{name}/preview")
    def preview(name: str, request: PreviewRequest):
        """The file with changes made (to the given text, or to the file
        as it is), its diff from the file on disk, and its checks. Nothing
        is written."""
        require_name(name)
        disk = networks.read_text(name)
        if disk is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        text = disk if request.text is None else request.text
        try:
            if request.changes:
                text = editor.apply(text, request.changes)
        except editor.EditError as err:
            raise HTTPException(400, str(err))
        found = editor.hosts_changed(disk, text)
        network_changed, changes = found if found else (False, [])
        drafts = app_settings_drafts(name, request.app_settings)
        files = app_settings_files(name, drafts)
        changed_apps = sorted(h for h, f in files.items() if f["changed"])
        app_disk = networks.app_texts(name)
        result = {"name": name, "text": text, "data": editor.data(text), "hosts_yaml": editor.hosts_yaml(text),
                  "blocks_yaml": editor.blocks_yaml(text), "hash": editor.text_hash(disk),
                  "diff": editor.diff(disk, text, name),
                  # What saving would commit, and as what.
                  "summary": save_message(name, disk, text, changed_apps) if text != disk or changed_apps else None,
                  "changes": {"network": network_changed, "hosts": {verb: names for verb, names in changes if names},
                              "app_settings": changed_apps,
                              # Path by path (DRAFT-DIFF-AND-COMMANDS.md S1.2).
                              "structure": editor.structure_changes(disk, text, {
                                  h: (app_disk.get(h), drafts[h]) for h in changed_apps if h in drafts})},
                  "app_settings": files,
                  **networks.validate(name, text, drafts)}
        # The whole commit message a save would make: the summary, then the structure's labels.
        result["message"] = editor.commit_message(result["summary"], result["changes"]["structure"]) \
            if result["summary"] else None
        return result

    @api.post("/api/networks/{name}/rebase")
    def rebase_draft(name: str, request: RebaseRequest):
        """A draft's steps replayed on the file as it is on disk now, with
        what conflicts and what changed on disk since (rebase.py). Nothing
        is written; the answer's text and apps become the draft."""
        require_name(name)
        disk = networks.read_text(name)
        if disk is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        on_disk = networks.app_texts(name)
        for host in set(request.base_apps) | {c.get("host") for s in request.steps for c in s.get("commands") or []
                                              if isinstance(c, dict) and c.get("host")}:
            if networks.app_path(name, host) is None:
                raise HTTPException(400, f"'{host}' isn't a host name.")
        try:
            result = rebase.rebase(disk, on_disk, request.base_text,
                                   {h: t for h, t in request.base_apps.items() if t is not None}, request.steps)
        except editor.EditError as err:
            raise HTTPException(400, str(err))
        # The files on disk: the new draft's base, for saving it and for a later rebase.
        return {**result, "hash": editor.text_hash(disk), "base_text": disk, "base_apps": on_disk,
                "app_hashes": {h: editor.text_hash(t) for h, t in on_disk.items()}}

    def save_message(name, old, new, app_hosts):
        """The commit message's first line for a save of the network file
        and the named hosts' application settings."""
        apps = f"application settings of {', '.join(app_hosts)}" if app_hosts else ""
        if old == new:
            return f"{name}: change {apps}"
        line = editor.change_summary(name, old, new)
        return f"{line}; {apps}" if apps else line

    @api.put("/api/networks/{name}")
    def save(name: str, request: SaveRequest, raw: Request):
        require_name(name)
        disk = networks.read_text(name)
        if disk is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        if editor.text_hash(disk) != request.base_hash:
            return JSONResponse({"detail": f"{networks.label(name)} changed on disk since you opened it. "
                                           "Replay your changes on it, or reload it and make them again.",
                                 "reason": "changed_on_disk"}, status_code=409)
        on_disk = networks.app_texts(name)
        drafts = {}
        for host, app in request.app_settings.items():
            if networks.app_path(name, host) is None:
                raise HTTPException(400, f"'{host}' isn't a host name.")
            before = on_disk.get(host)
            if (editor.text_hash(before) if before is not None else "") != app.base_hash:
                return JSONResponse({"detail": f"{networks.app_rel(name, host)} changed on disk since you opened it. "
                                               "Replay your changes on it, or reload and make them again.",
                                     "reason": "changed_on_disk"}, status_code=409)
            if app.text != before:
                drafts[host] = app.text
        busy = locks.busy("network", name)
        if busy:
            return JSONResponse({"detail": f"Not saved while a run uses the network. {busy}"}, status_code=409)
        checks = networks.validate(name, request.text, drafts)
        if not checks["valid"]:
            return JSONResponse({"detail": "Not saved: the files would have problems, and every deploy checks "
                                           "all the network files.",
                                 "errors": checks["errors"] + checks["other_errors"]}, status_code=422)
        # Its first line, then what changed path by path (DRAFT-DIFF-AND-COMMANDS.md S1.3).
        message = editor.commit_message(save_message(name, disk, request.text, sorted(drafts)),
                                        editor.structure_changes(disk, request.text,
                                                                 {h: (on_disk.get(h), t) for h, t in drafts.items()}))
        networks.write_text(name, request.text)
        for host, text in drafts.items():
            networks.write_app_text(name, host, text)
        files = app_settings_files(name, {})
        result = {"name": name, "hash": editor.text_hash(request.text), "text": request.text,
                  "app_settings": files, "commit": None, "commit_error": None, "push_error": None}
        repo = Repo(networks.dir)
        if repo.why_not() is None:
            try:
                result["commit"] = repo.commit_files(
                    [f"{name}.yaml"] + [networks.app_rel(name, h) for h in sorted(drafts)], message,
                    author=who(raw)[1])
            except GitError as err:
                result["commit_error"] = f"Saved, but not committed: {err}"
            if result["commit"]:
                result["push_error"] = repo.push()
        return result

    # Moving a host to another network (docs/plans/completed/MOVE-HOST.md, section 4):
    # both files, the host's application settings and its diagram position
    # in one commit. The run (move-host) is started on its own, afterwards.

    def move_result(src, request):
        require_name(src)
        require_name(request.network)
        if not NAME_RE.match(request.host or ""):
            raise HTTPException(400, f"'{request.host}' isn't a host name.")
        if networks.read_text(src) is None:
            raise HTTPException(404, f"There is no {networks.label(src)}.")
        try:
            return move.move_texts(networks, f"{src}.{request.host}", request.network, request.ip,
                                   request.zone, request.gitea, request.declined)
        except move.MoveError as err:
            raise HTTPException(409, str(err)) from None

    def move_files(result):
        """{path under the networks folder: (text on disk or None, text after)}."""
        files = {f"{n}.yaml": (old, new) for n, (old, new) in result["texts"].items()}
        app = result["app_settings"]
        if app:
            folder = networks.nc.APP_SETTINGS_DIR
            files[f"{folder}/{app['from']}"] = (app["text"], None)
            target = networks.dir / folder / app["to"]
            files[f"{folder}/{app['to']}"] = (target.read_text() if target.is_file() else None, app["text"])
        layout = result["layout"]
        if layout:
            files[f"{layout['network']}.layout.json"] = (layout["old"], layout["new"])
        return files

    def move_vm(plan):
        """What Proxmox says of the host's VM: {available, exists, networks}.
        Without a VM the move is only a change to the files (no Move now)."""
        state = proxmox.vms()
        if not state["available"]:
            return {"available": False, "exists": None, "networks": [], "error": state["error"]}
        _, entry = next(((i, h) for i, h in enumerate((editor.data(networks.read_text(plan["src"])) or {})
                                                        .get("hosts") or [])
                         if isinstance(h, dict) and h.get("name") == plan["name"]), (None, {}))
        vm = next((v for v in state["vms"] if int(v["vmid"]) == int(entry.get("vm_id") or -1)), None)
        tags = [t for t in re.split(r"[;, ]+", (vm or {}).get("tags") or "") if t]
        return {"available": True, "exists": vm is not None and vm.get("name") == plan["name"],
                "networks": [t[4:] for t in tags if t.startswith("net-")], "error": None}

    @api.post("/api/networks/{src}/move/preview")
    def move_preview(src: str, request: MoveRequest):
        """What moving a host to another network changes, with each file's
        diff and hash, and its checks as a whole. Nothing is written."""
        result = move_result(src, request)
        files = move_files(result)
        plan = result["plan"]
        return {"plan": plan, "valid": result["valid"], "errors": result["errors"], "warnings": result["warnings"],
                "message": result["message"], "followups": result["followups"],
                "files": {path: {"diff": editor.diff(old or "", new or "", path, path) if path.endswith(".yaml") else "",
                                 "deleted": new is None, "created": old is None}
                          for path, (old, new) in files.items()},
                "hashes": {path: editor.text_hash(old) if old is not None else "" for path, (old, _) in files.items()},
                "vm": move_vm(plan) if not plan["refused"] else None,
                "busy": [b for b in (locks.busy("network", n) for n in sorted({src, request.network})) if b]}

    @api.post("/api/networks/{src}/move")
    def move_save(src: str, request: MoveRequest, raw: Request):
        """Saves a move made with move/preview: refused if any file it
        changes differs from the preview's, if either network is busy, or
        if the result has problems. One commit, then a push."""
        result = move_result(src, request)
        plan = result["plan"]
        if plan["refused"]:
            return JSONResponse({"detail": "The move is refused.", "errors": plan["refused"]}, status_code=422)
        files = move_files(result)
        for path, (old, _) in files.items():
            if request.hashes.get(path) != (editor.text_hash(old) if old is not None else ""):
                return JSONResponse({"detail": f"{path} changed since the move was previewed. "
                                               "Preview it again."}, status_code=409)
        for name in sorted({src, request.network}):
            busy = locks.busy("network", name)
            if busy:
                return JSONResponse({"detail": f"Not saved while a run uses {name}. {busy}"}, status_code=409)
        if not result["valid"]:
            return JSONResponse({"detail": "Not saved: the move is blocked, or the files would have problems.",
                                 "errors": plan["blockers"] + result["errors"]}, status_code=422)
        paths = move.write(networks, result)
        out = {"plan": plan, "paths": paths, "commit": None, "commit_error": None, "push_error": None}
        repo = Repo(networks.dir)
        if repo.why_not() is None:
            try:
                out["commit"] = repo.commit_files(paths, result["message"], author=who(raw)[1])
            except GitError as err:
                out["commit_error"] = f"Saved, but not committed: {err}"
            if out["commit"]:
                out["push_error"] = repo.push()
        return out

    @api.get("/api/networks/{name}/history")
    def history(name: str):
        """The network file's newest commits, each with the hosts it added,
        removed or changed, for a host's History tab. Empty when the
        folder isn't a repository."""
        require_name(name)
        if networks.read_text(name) is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        repo = Repo(networks.dir)
        if repo.why_not() is not None:
            return {"commits": [], "repository": False}
        commits = {}
        for c in repo.file_log(f"{name}.yaml"):
            found = editor.hosts_changed(c.pop("parent_text") or "{}", c.pop("text") or "{}")
            network_changed, changes = found if found else (False, [])
            c["network"] = network_changed
            c["hosts"] = {verb: names for verb, names in changes if names}
            c["app_settings"] = []
            commits[c["commit"]] = c
        # Commits to the hosts' application settings, whose History shows
        # them too (docs/plans/completed/APP-SETTINGS.md).
        folder = f"{networks.nc.APP_SETTINGS_DIR}/{name}/"
        out = repo.git("log", "-30", "--format=%x01%H%x00%h%x00%s%x00%an%x00%aI", "--name-only", "--", folder,
                       check=False) or ""
        for chunk in out.split("\x01")[1:]:
            head, _, paths = chunk.partition("\n")
            commit, short, subject, author, date = head.split("\0")
            hosts = sorted(pathlib.PurePosixPath(p).stem for p in paths.split() if p.startswith(folder))
            c = commits.setdefault(commit, {"commit": commit, "short": short, "subject": subject, "author": author,
                                            "date": date, "network": False, "hosts": {}, "app_settings": []})
            c["app_settings"] = hosts
        # git's own order: commits in the same second keep it.
        order = (repo.git("log", "-30", "--format=%H", "--", f"{name}.yaml", folder, check=False) or "").split()
        return {"commits": [commits[h] for h in order if h in commits], "repository": True}

    # New networks, and deleting one with its VMs.

    @api.get("/api/new-network/suggest")
    def suggest_network(type: str = "isolated", upstream: str | None = None):
        return networks.suggest_new(type, upstream)

    @api.post("/api/networks/{name}/dmz/suggest")
    def suggest_dmz(name: str, request: SuggestRequest):
        """Values for a new DMZ (docs/plans/NETWORK-FEATURES-UI.md): only suggestions."""
        require_name(name)
        out = networks.suggest_dmz(name, request.text)
        if out is None:
            raise HTTPException(404, f"{networks.label(name)} isn't an isolated network.")
        return out

    @api.post("/api/networks/{name}/vpn/suggest")
    def suggest_vpn(name: str, request: SuggestRequest):
        """Values for a VPN, or its next peer: only suggestions."""
        require_name(name)
        out = networks.suggest_vpn(name, request.text)
        if out is None:
            raise HTTPException(404, f"{networks.label(name)} isn't an isolated network.")
        return out

    @api.post("/api/networks/{name}/vpn/peers/{peer}/client")
    def vpn_client(name: str, peer: str, request: StepUpRequest, raw: Request):
        """A VPN peer's client file, as the router's last deploy here wrote it
        (docs/plans/NETWORK-FEATURES-UI.md, section 4). A peer that brought its
        own key has a file with a placeholder for it, nothing secret: to
        operators. A key the deploy made is in its file: to admins, with a
        fresh code, and logged in ui-state/secrets.log without the file."""
        require_name(name)
        found = networks._isolated(name)
        if found is None:
            raise HTTPException(404, f"{networks.label(name)} isn't an isolated network.")
        _, _, router = found
        vpn = ((router or {}).get("settings") or {}).get("vpn")
        peers = vpn.get("peers") if isinstance(vpn, dict) and isinstance(vpn.get("peers"), list) else []
        entry = next((p for p in peers if isinstance(p, dict) and p.get("name") == peer), None)
        if entry is None or not re.fullmatch(r"[a-z0-9-]+", peer):
            raise HTTPException(404, f"{networks.label(name)}'s VPN has no peer {peer}.")
        own_key = bool(entry.get("public_key"))
        session = raw.scope["state"]["session"]
        if not own_key:
            if not has_role(session["role"], "admin"):
                raise HTTPException(403, f"{peer}'s client file holds its private key: showing it needs the admin role.")
            refused = step_up(raw, request.code)
            if refused:
                return refused
        folder = pathlib.Path(root) / "secrets" / name / "vpn"
        path = folder / f"{peer}.conf"
        if not path.is_file():
            raise HTTPException(404, f"There's no {peer}.conf in secrets/{name}/vpn/ here: the router's deploy writes it, on the "
                                     "machine that runs the deploy. Deploy the router from here, or copy it from where it ran.")
        text = path.read_text()
        if not own_key:
            host_secrets._log(who(raw)[0], f"{name}.{(router or {}).get('name', '')}", "show VPN client file", [f"vpn/{peer}.conf"])
        # For the WireGuard apps: made now, kept nowhere (None without qrencode).
        return JSONResponse({"peer": peer, "own_key": own_key, "file": f"secrets/{name}/vpn/{peer}.conf", "text": text,
                             "qr_svg": totp.qr(text, "SVG")}, headers={"Cache-Control": "no-store"})

    def new_network_text(r):
        """The file for a new network, made with the editor (no YAML is built by hand)."""
        net = {"name": r.name, "type": r.type, "bridge": r.bridge, "cidr": r.cidr, "gateway": r.gateway,
               "nameserver": r.nameserver}
        if r.type == "isolated":
            net["upstream"] = r.upstream
        if r.dhcp_start or r.dhcp_end or r.type == "isolated":
            net["dhcp"] = {"start": r.dhcp_start, "end": r.dhcp_end, "lease_time": "12h"}
        if r.type == "isolated" and (r.dmz_bridge or r.dmz_cidr or r.dmz_gateway):
            net["dmz"] = {"bridge": r.dmz_bridge, "cidr": r.dmz_cidr, "gateway": r.dmz_gateway}
        hosts = []
        if r.type == "isolated":
            hosts.append({"name": "router", "type": "router", "vm_id": r.router_vm_id, "ip": r.gateway, "wan_ip": r.wan_ip})
        text = editor.apply("", [{"op": "set", "path": ["network"], "value": net},
                                 {"op": "set", "path": ["hosts"], "value": hosts}])
        return (f"# The {r.name} network, made in the web UI. Settings: networks/README.md.\n\n" + text)

    @api.post("/api/new-network")
    def new_network(request: NewNetworkRequest, raw: Request):
        """Checks (dry_run) or makes networks/<name>.yaml, with its router
        when it's isolated. Refused when the file exists or has problems;
        committed when the folder is a repository."""
        require_name(request.name)
        if request.type not in ("isolated", "home"):
            raise HTTPException(400, "type is isolated or home.")
        exists = networks.read_text(request.name) is not None
        text = new_network_text(request)
        checks = networks.validate(request.name, text)
        if exists:
            checks = {**checks, "valid": False, "errors": [f"{networks.label(request.name)} already exists."] + checks["errors"]}
        if request.dry_run:
            return {"text": text, **checks}
        if not has_role(raw.scope["state"]["session"]["role"], "operator"):
            return JSONResponse({"detail": "Making a network needs the operator role."}, status_code=403)
        if not checks["valid"]:
            return JSONResponse({"detail": "Not made: the file would have problems.",
                                 "errors": checks["errors"] + checks["other_errors"]}, status_code=422)
        networks.write_text(request.name, text)
        result = {"name": request.name, "file": networks.label(request.name), "commit": None, "commit_error": None}
        repo = Repo(networks.dir)
        if repo.why_not() is None:
            try:
                result["commit"] = repo.commit_file(f"{request.name}.yaml", editor.change_summary(request.name, None, text),
                                                    author=who(raw)[1])
            except GitError as err:
                result["commit_error"] = f"Made, but not committed: {err}"
            if result["commit"]:
                repo.push()
        return result

    def remove_network_file(name, author):
        """Deletes networks/<name>.yaml and its layout, committing that. Returns a message."""
        # With the hosts' application settings (docs/plans/completed/APP-SETTINGS.md).
        apps = [networks.app_rel(name, host) for host in networks.app_texts(name)]
        files = [f"{name}.yaml", f"{name}.layout.json"] + apps
        for f in files:
            (networks.dir / f).unlink(missing_ok=True)
        try:
            (networks.dir / networks.nc.APP_SETTINGS_DIR / name).rmdir()
        except OSError:
            pass
        repo = Repo(networks.dir)
        if repo.why_not() is not None:
            return f"Deleted {networks.label(name)}."
        commit = repo.commit_files(files, f"Delete network {name}", author=author)
        push = repo.push() if commit else None
        return f"Deleted {networks.label(name)}" + (f", committed as {commit}." if commit else ".") + (f" {push}" if push else "")

    @api.post("/api/networks/{name}/delete")
    def delete_network(name: str, request: DeleteNetworkRequest, raw: Request):
        """Deletes a network: destroys its VMs first (the destroy-network run)
        when any exist, then deletes its file. Admins only, with the typed
        name and a fresh code, like any destroy."""
        require_name(name)
        if networks.read_text(name) is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        if request.confirm != name:
            return JSONResponse({"detail": f"Type '{name}' to confirm."}, status_code=400)
        refused = step_up(raw, request.code)
        if refused:
            return refused
        core = networks.core_hosts(name)
        if core:
            return JSONResponse({"detail": f"{name} has core hosts ({', '.join(core)}), which are never deleted "
                                           "with their network."}, status_code=409)
        users = networks.upstream_of(name)
        if users:
            return JSONResponse({"detail": f"{', '.join(users)} use{'s' if len(users) == 1 else ''} {name} as "
                                           "upstream. Delete or move them first."}, status_code=409)
        busy = locks.busy("network", name)
        if busy:
            return JSONResponse({"detail": busy}, status_code=409)
        state = proxmox.vms(refresh=True)
        if not state["available"]:
            return JSONResponse({"detail": f"Proxmox can't be read ({state['error']}), so whether {name}'s VMs "
                                           "exist isn't known. Nothing was deleted."}, status_code=409)
        try:
            data = networks.diagram(name, state["vms"])
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors}, status_code=409)
        deployed = [h["name"] for h in data["hosts"] if h["deployed"]]
        user, author = who(raw)
        if not deployed:
            return {"run": None, "deleted": True, "message": remove_network_file(name, author)}
        try:
            run = runs.start("destroy-network", name, None, name, {"remove_bridge": request.remove_bridge}, user=user,
                             then=(f"delete {networks.label(name)}", lambda: remove_network_file(name, author)))
        except RunError as err:
            if str(err).startswith("There is no network"):
                return JSONResponse({"detail": f"{name}'s VMs exist ({', '.join(deployed)}), but the release deploys use "
                                               f"doesn't have {name}, so they can't be destroyed from it. Select a release "
                                               "that has it, then delete it again. Nothing was deleted."}, status_code=409)
            return run_error(err)
        return {"run": run, "deleted": False, "destroying": deployed}

    # Where hosts were dragged to on a network's diagram, in
    # <name>.layout.json beside its file, committed like a save.

    def layout_path(name):
        return networks.dir / f"{name}.layout.json"

    @api.get("/api/networks/{name}/layout")
    def get_layout(name: str):
        require_name(name)
        if networks.read_text(name) is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        try:
            data = json.loads(layout_path(name).read_text())
        except (OSError, ValueError):
            data = {}
        positions = data.get("positions") if isinstance(data, dict) else None
        return {"positions": positions if isinstance(positions, dict) else {}}

    @api.put("/api/networks/{name}/layout")
    def put_layout(name: str, request: LayoutRequest, raw: Request):
        require_name(name)
        if networks.read_text(name) is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        positions = {k: {"x": round(v.get("x", 0)), "y": round(v.get("y", 0))}
                     for k, v in sorted(request.positions.items()) if re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", k)}
        path = layout_path(name)
        if positions:
            path.write_text(json.dumps({"positions": positions}, indent=2) + "\n")
        elif path.exists():
            path.unlink()
        result = {"positions": positions, "commit": None, "commit_error": None}
        repo = Repo(networks.dir)
        if repo.why_not() is None:
            try:
                result["commit"] = repo.commit_file(path.name, f"{name}: {'arrange' if positions else 'reset'} the diagram",
                                                    author=who(raw)[1])
            except GitError as err:
                result["commit_error"] = f"Saved, but not committed: {err}"
            if result["commit"]:
                repo.push()
        return result

    @api.get("/api/networks/{name}/transit/lookup")
    def transit_lookup(name: str, src: str, dst: str):
        """Where a transit network's gateway sends a connection from host
        src to dst (a host ID or address) and its replies, from its route
        tables. Only routing: the routers' reach: rules still decide."""
        require_name(name)
        try:
            data = networks.transit_lookup(name, src, dst)
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first: the route tables are read "
                                           "the way the playbooks see them.", "errors": err.errors},
                                status_code=409)
        except ValueError as err:
            raise HTTPException(400, str(err)) from None
        if data is None:
            raise HTTPException(404, f"There is no transit network {name}.")
        return data

    @api.post("/api/networks/{name}/diagram/preview")
    def diagram_preview(name: str, request: PreviewRequest):
        """The diagram of an unsaved draft of the file, with the hosts'
        state as last read. Drawn with its problems when it can be
        (Networks.draft_diagram); 409 when it can't be drawn at all."""
        require_name(name)
        state = proxmox.vms()
        vms = state["vms"] if state["available"] else None
        try:
            if request.text is None:
                data = networks.diagram(name, vms)
            else:
                data = networks.draft_diagram(name, vms, request.text)
        except InvalidNetworks as err:
            return JSONResponse({"detail": "The draft has problems that stop its diagram being drawn.",
                                 "errors": err.errors}, status_code=409)
        if data is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        return {**data, "proxmox": {k: state[k] for k in ("available", "error", "age")}}

    @api.get("/api/networks/{name}/diagram")
    def diagram(name: str, refresh: bool = False):
        require_name(name)
        state = proxmox.vms(refresh=refresh)
        try:
            data = networks.diagram(name, state["vms"] if state["available"] else None)
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first: the diagram is built "
                                           "the way the playbooks see them.", "errors": err.errors},
                                status_code=409)
        if data is None:
            raise HTTPException(404, f"There is no {networks.label(name)}.")
        return {**data, "proxmox": {k: state[k] for k in ("available", "error", "age")}, **app_settings_state(name)}

    def app_settings_state(name):
        """app_settings_pending: hosts whose saved application settings
        differ from what the newest run that deployed them without failing
        installed; app_settings_applied: {host: {run, finished, lines}},
        that run and what it changed. Hosts no kept run deployed are left
        out of both: what they have isn't known."""
        try:
            saved = {h["name"]: h.get("app_settings") or {} for h in networks.inventory()["hosts"].values()
                     if h["network"]["name"] == name and h.get("app_settings_option")}
        except InvalidNetworks:
            return {"app_settings_pending": [], "app_settings_applied": {}}
        applied = runs.applied_app_settings([f"{name}.{h}" for h in saved])
        found = {h: applied[f"{name}.{h}"] for h in saved if f"{name}.{h}" in applied}
        return {"app_settings_pending": sorted(h for h, a in found.items() if a["values"] != saved[h]),
                "app_settings_applied": {h: {k: a[k] for k in ("run", "finished", "lines")} for h, a in found.items()}}

    @api.get("/api/proxmox")
    def proxmox_state(refresh: bool = False):
        """Whether Proxmox can be read, and how many VMs it has. The VM
        list itself is only used for host state."""
        state = proxmox.vms(refresh=refresh)
        return {k: state[k] for k in ("available", "error", "age")} | {"vm_count": len(state["vms"])}

    def run_error(err):
        return JSONResponse({"detail": str(err)}, status_code=err.status)

    @api.get("/api/locks")
    def lock_status():
        return locks.status(networks.names())

    @api.get("/api/runs")
    def list_runs(network: str | None = None):
        items = runs.list()
        return {"runs": [r for r in items if network is None or r.get("network") == network]}

    @api.post("/api/runs")
    def start_run(request: RunRequest, raw: Request):
        session = raw.scope["state"]["session"]
        if request.action in ADMIN_ACTIONS and not has_role(session["role"], "admin"):
            return JSONResponse({"detail": f"{request.action} needs the admin role; {session['user']} is "
                                           f"{session['role']}."}, status_code=403)
        if step_up_needed(request.action, request.options):
            refused = step_up(raw, request.code)
            if refused:
                return refused
        try:
            if request.action == "template-update":
                runs.check(request.action, request.network, request.host, request.confirm, request.options,
                           template=request.template)
                problem = template.update_guard(runs.files_for(request.action), request.network, request.template)
                if problem:
                    raise RunError(problem, 409)
            if request.action in ("template-move", "snapshot-rollback"):
                runs.check(request.action, request.network, request.host, request.confirm, request.options,
                           snapshot=request.snapshot)
                files = runs.files_for(request.action)
                problem = template.move_guard(files, request.network, request.host) \
                    if request.action == "template-move" else \
                    template.rollback_guard(files, request.network, request.host, request.snapshot)
                if problem:
                    raise RunError(problem, 409)
            if request.action in ("template-build", "template-check"):
                # Arguments first, so a wrong name doesn't read Proxmox.
                runs.check(request.action, request.network, request.host, request.confirm, request.options,
                           template=request.template, iso=request.iso)
                problem = template.check_guard(request.template) if request.action == "template-check" else \
                    template.guard(request.template, bool(request.options.get("force")),
                                   bool(request.options.get("rebuild")))
                if problem:
                    raise RunError(problem, 409)
            return runs.start(request.action, request.network, request.host, request.confirm, request.options,
                              user=session["user"], template=request.template, snapshot=request.snapshot,
                              iso=request.iso, source=request.source)
        except RunError as err:
            return run_error(err)

    @api.get("/api/templates")
    def template_status(refresh: bool = False):
        """The Templates page, with each card's pin draft from the daily
        check (pin_draft: {from, to, compare_url, found, checked, ahead_by},
        or None)."""
        result = template.status(refresh)
        try:
            drafts, error = pin_drafts.drafts(), None
        except OSError as err:
            drafts, error = {}, f"The daily check's pin drafts couldn't be read: {err}"
        for card in result.get("templates") or []:
            draft = drafts.get(card.get("name"))
            card["pin_draft"] = {k: draft.get(k) for k in ("from", "to", "compare_url", "found", "checked", "ahead_by")} \
                if draft else None
        result["pin_draft_error"] = error
        return result

    # New template... (ui/server/newtemplate.py). Admin only, even to read.

    def form_error(err):
        return JSONResponse({"detail": str(err), "errors": err.errors}, status_code=err.status)

    @api.get("/api/templates/new")
    def new_template_form():
        return new_templates.form()

    @api.post("/api/templates/new")
    def new_template_check(request: dict, raw: Request):
        """Checks the form, writes its draft, and starts the run that pins
        the branch and runs the evaluation check against the draft."""
        try:
            name = new_templates.prepare(request)
            run = runs.start("template-declare", template=name, user=raw.scope["state"]["session"]["user"])
        except TemplateFormError as err:
            return form_error(err)
        except RunError as err:
            return run_error(err)
        return {"name": name, "run": run}

    @api.get("/api/templates/new/{name}")
    def new_template_draft(name: str):
        found = new_templates.draft(name)
        if found is None:
            raise HTTPException(404, f"There's no draft of {name}.")
        return found

    @api.delete("/api/templates/new/{name}")
    def new_template_discard(name: str):
        new_templates.discard(name)
        return {"discarded": name}

    @api.put("/api/templates/new/{name}")
    def new_template_save(name: str, raw: Request):
        """Declares the drafted template: site/templates.yaml with it, checked
        with every network file, written and committed."""
        busy = locks.busy("template")
        if busy:
            return JSONResponse({"detail": f"Not saved while the template lock is held. {busy}"}, status_code=409)
        try:
            path, old, new = new_templates.saved_text(name)
        except TemplateFormError as err:
            return form_error(err)
        release = new_templates.draft(name)["request"]["entry"]["release"]
        result = save_site_templates(path, new, f"site: declare template {name} (NixOS {release})", raw)
        if isinstance(result, dict):
            new_templates.discard(name)
            result["name"] = name
        return result

    def save_site_templates(path, new, message, raw):
        """Writes site/templates.yaml after checking every network file with
        it, and commits it: the result, or the refusal."""
        problems = new_templates.check_saved(new)
        if problems:
            return JSONResponse({"detail": "Not saved: the network files would have problems with it.",
                                 "errors": problems}, status_code=422)
        path.parent.mkdir(exist_ok=True)
        path.write_text(new)
        result = {"commit": None, "commit_error": None, "push_error": None}
        repo = Repo(networks.dir)
        if repo.why_not() is None:
            try:
                result["commit"] = repo.commit_files(["site/templates.yaml"], message, author=who(raw)[1])
            except GitError as err:
                result["commit_error"] = f"Saved, but not committed: {err}"
            if result["commit"]:
                result["push_error"] = repo.push()
        return result

    @api.post("/api/templates/{name}/pin")
    def pin_template(name: str):
        """Update pin...: pins the head of the template's branch, to show
        before it's saved. Needs Nix; it can take a minute."""
        try:
            return new_templates.new_pin(name)
        except TemplateFormError as err:
            return form_error(err)

    @api.put("/api/templates/{name}/pin")
    def save_pin(name: str, raw: Request):
        """Saves the pin Update pin... made: site/templates.yaml, checked
        with every network file, committed. Hosts are unchanged."""
        busy = locks.busy("template")
        if busy:
            return JSONResponse({"detail": f"Not saved while the template lock is held. {busy}"}, status_code=409)
        try:
            path, old, new, block = new_templates.pin_text(name)
        except TemplateFormError as err:
            return form_error(err)
        result = save_site_templates(path, new, f"site: pin template {name} to {block['rev'][:12]} ({block['date']})",
                                     raw)
        if isinstance(result, dict):
            new_templates.pending_pins.pop(name, None)
            result.update(name=name, pin=block)
            # Saving removes the template's draft, whichever pin was saved.
            try:
                pin_drafts.remove(name)
            except (OSError, ValueError):
                pass
        return result

    @api.post("/api/templates/{name}/pin-draft")
    def review_pin_draft(name: str):
        """Review: the daily check's draft, in Update pin...'s shape, ready
        for PUT /api/templates/{name}/pin. No Nix: the check pinned it."""
        try:
            drafts = pin_drafts.drafts()
        except OSError as err:
            return JSONResponse({"detail": f"The daily check's pin drafts couldn't be read: {err}"}, status_code=500)
        try:
            return new_templates.draft_pin(name, drafts.get(name))
        except TemplateFormError as err:
            return form_error(err)

    @api.delete("/api/templates/{name}/pin-draft")
    def dismiss_pin_draft(name: str):
        """Dismiss: removes the template's draft. The next daily check makes
        it again while the pin is still behind."""
        try:
            removed = pin_drafts.remove(name)
        except ValueError as err:
            return JSONResponse({"detail": str(err)}, status_code=400)
        return {"name": name, "removed": removed}

    @api.put("/api/templates/{name}/settings")
    def edit_template(name: str, request: dict, raw: Request):
        """Changes a declared template's build settings in the branch's
        site/templates.yaml. They apply to its next build."""
        busy = locks.busy("template")
        if busy:
            return JSONResponse({"detail": f"Not saved while the template lock is held. {busy}"}, status_code=409)
        try:
            path, old, new = new_templates.edit_text(name, request.get("build") or {})
        except TemplateFormError as err:
            return form_error(err)
        if new == old:
            return {"name": name, "commit": None, "commit_error": None, "push_error": None, "unchanged": True}
        keys = ", ".join(sorted(request.get("build") or {}))
        result = save_site_templates(path, new, f"site: change template {name}'s {keys}", raw)
        if isinstance(result, dict):
            result["name"] = name
        return result

    # The Site settings page (ui/server/site.py). Admin only, even to read.

    def site_error(err):
        return JSONResponse({"detail": str(err), "errors": err.errors}, status_code=err.status)

    @api.get("/api/site")
    def site_state():
        return site_settings.state()

    @api.post("/api/site/preview")
    def site_preview(request: dict):
        try:
            return site_settings.preview(request)
        except SiteError as err:
            return site_error(err)

    @api.put("/api/site")
    def site_save(request: dict, raw: Request):
        """Saves the site settings (and, for Pin current hosts, the network
        files it pins) in one commit, after checking every network file."""
        texts = site_settings.texts()
        for name, digest in (request.get("hashes") or {}).items():
            if name in texts and editor.text_hash(texts[name]) != digest:
                return JSONResponse({"detail": f"site/{name} changed since you opened it. Reload it, then make your "
                                               "changes again."}, status_code=409)
        try:
            # Proxmox read again: a host deployed since the preview needs its pin.
            preview = site_settings.preview(request, refresh=True)
            got = site_settings.changed(request)
        except SiteError as err:
            return site_error(err)
        if request.get("pin_hosts") and sorted(request.get("pinned") or []) != got["pinned"]:
            return JSONResponse({"detail": "Not saved: the hosts to pin changed since the preview. Check the new "
                                           "preview, then save again.", "preview": preview}, status_code=409)
        if preview["errors"]:
            return JSONResponse({"detail": "Not saved: the network files would have problems with these settings.",
                                 "errors": preview["errors"]}, status_code=422)
        if not preview["changed"]:
            return {"commit": None, "commit_error": None, "push_error": None, "unchanged": True}
        for name in got["networks"]:
            busy = locks.busy("network", name)
            if busy:
                return JSONResponse({"detail": f"Not saved while a run uses {name}. {busy}"}, status_code=409)
        site_dir = networks.dir / "site"
        site_dir.mkdir(exist_ok=True)
        for file, text in got["texts"].items():
            (site_dir / file).write_text(text)
        for name, text in got["networks"].items():
            networks.write_text(name, text)
        result = {"commit": None, "commit_error": None, "push_error": None, "pinned": got["pinned"]}
        repo = Repo(networks.dir)
        if repo.why_not() is None:
            try:
                result["commit"] = repo.commit_files(
                    [f"site/{f}" for f in sorted(got["texts"])] + [f"{n}.yaml" for n in sorted(got["networks"])],
                    site_settings.message(request, got), author=who(raw)[1])
            except GitError as err:
                result["commit_error"] = f"Saved, but not committed: {err}"
            if result["commit"]:
                result["push_error"] = repo.push()
        return result

    @api.post("/api/site/host-templates/preview")
    def host_templates_preview(request: dict):
        """What setting template: on the chosen hosts would change (Move hosts)."""
        try:
            return site_settings.preview_host_templates(request)
        except SiteError as err:
            return site_error(err)

    @api.put("/api/site/host-templates")
    def host_templates_save(request: dict, raw: Request):
        """Sets template: on the chosen hosts, after the checks, in one commit."""
        try:
            preview = site_settings.preview_host_templates(request)
            got = site_settings.host_templates(request)
        except SiteError as err:
            return site_error(err)
        for name, digest in (request.get("hashes") or {}).items():
            if preview["hashes"].get(name, digest) != digest:
                return JSONResponse({"detail": f"{name}.yaml changed since the preview. Check the new preview, then "
                                               "save again.", "preview": preview}, status_code=409)
        if preview["errors"]:
            return JSONResponse({"detail": "Not saved: the network files would have problems.",
                                 "errors": preview["errors"]}, status_code=422)
        if not preview["changed"]:
            return {"commit": None, "commit_error": None, "push_error": None, "unchanged": True, "hosts": got["hosts"]}
        for name in got["networks"]:
            busy = locks.busy("network", name)
            if busy:
                return JSONResponse({"detail": f"Not saved while a run uses {name}. {busy}"}, status_code=409)
        for name, text in got["networks"].items():
            networks.write_text(name, text)
        result = {"commit": None, "commit_error": None, "push_error": None, "hosts": got["hosts"]}
        repo = Repo(networks.dir)
        if repo.why_not() is None:
            try:
                result["commit"] = repo.commit_files([f"{n}.yaml" for n in sorted(got["networks"])],
                                                     site_settings.host_templates_message(got), author=who(raw)[1])
            except GitError as err:
                result["commit_error"] = f"Saved, but not committed: {err}"
            if result["commit"]:
                result["push_error"] = repo.push()
        return result

    @api.get("/api/templates-move-order")
    def templates_move_order():
        """Each network's hosts in the order to move them, from the selected release."""
        try:
            return template.move_order(runs.files_for("template-move"))
        except RunError as err:
            return run_error(err)

    @api.get("/api/templates/{name}/update-plan")
    def update_plan(name: str):
        """What Update all hosts on <name> would do, network by network."""
        try:
            return template.update_plan(runs.files_for("template-update"), name)
        except RunError as err:
            return run_error(err)

    @api.get("/api/templates-attention")
    def templates_attention():
        """The templates that need attention, for the navigation's badge."""
        return template.attention()

    @api.get("/api/snapshots")
    def move_snapshots():
        """The template moves' snapshots on the project's VMs."""
        return template.snapshots()

    @api.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        run = runs.get(run_id)
        if run is None:
            raise HTTPException(404, "No such run.")
        return run

    @api.post("/api/runs/{run_id}/cancel")
    def cancel_run(run_id: str):
        try:
            return runs.cancel(run_id)
        except RunError as err:
            return run_error(err)

    @api.get("/api/runs/{run_id}/stream")
    async def stream_run(run_id: str):
        """Server-Sent Events: "update" with new output and events as the
        run goes, then "end" once it has finished and everything is sent."""
        if runs.path(run_id) is None:
            raise HTTPException(404, "No such run.")

        async def updates():
            output_pos = events_pos = 0
            while True:
                data = await asyncio.to_thread(runs.read_from, run_id, output_pos, events_pos)
                if data is None:
                    return
                finished = data["run"] and data["run"].get("finished")
                moved = data["output_pos"] != output_pos or data["events_pos"] != events_pos
                output_pos, events_pos = data["output_pos"], data["events_pos"]
                if moved or finished:
                    yield f"event: update\ndata: {json.dumps(data)}\n\n"
                if finished and not moved:
                    yield "event: end\ndata: {}\n\n"
                    return
                await asyncio.sleep(0.4)

        return StreamingResponse(updates(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @api.get("/api/ssh")
    def ssh_authorities():
        """The SSH user CAs in the network files: their roles, who may ask,
        and the ~/.ssh/config and known_hosts lines for their networks."""
        try:
            return {"authorities": certificates.authorities(), "directory": "~/.ssh/nixlab"}
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors},
                                status_code=409)

    @api.post("/api/ssh/sign")
    def ssh_sign(request: SignRequest):
        """Signs a public key once per role. The password and TOTP code go
        to OpenBao only; see sshcert.py."""
        try:
            result = certificates.sign(request.instance, request.user, request.password, request.totp,
                                       request.roles, request.public_key, request.ttl)
        except CertError as err:
            return JSONResponse({"detail": str(err)}, status_code=err.status,
                                headers={"Cache-Control": "no-store"})
        except InvalidNetworks as err:
            return JSONResponse({"detail": "Fix the network files first.", "errors": err.errors},
                                status_code=409)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @api.post("/api/validate")
    def validate(request: ValidateRequest):
        require_name(request.name)
        return networks.validate(request.name, request.text)

    @api.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"])
    def unknown(rest: str):
        raise HTTPException(404, "No such API endpoint.")

    if (web_dist / "index.html").is_file():
        api.mount("/", WebFiles(directory=web_dist, html=True), name="web")
    else:
        @api.get("/")
        def no_front_end():
            return PlainTextResponse(
                "The front end isn't built. Run ./ui.sh, which builds it, "
                "or build it in ui/web with npm run build.\n", status_code=503)

    return Access(api, sessions, hosts, secure, plain_hosts)
