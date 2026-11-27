"""The web app: the API under /api and the built front end at /."""

import pathlib

import yaml
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .access import Access
from .networks import InvalidNetworks, Networks
from .proxmox import Proxmox

ROOT = pathlib.Path(__file__).resolve().parents[2]
WEB_DIST = ROOT / "ui" / "web" / "dist"


class ValidateRequest(BaseModel):
    name: str
    text: str


def create_app(token, hosts, root=ROOT, web_dist=WEB_DIST, proxmox=None):
    api = FastAPI(title="nixlab", docs_url=None, redoc_url=None, openapi_url=None)
    networks = Networks(root)
    if proxmox is None:
        settings = yaml.safe_load((pathlib.Path(root) / "proxmox" / "vars.yaml").read_text()) or {}
        proxmox = Proxmox(root, settings)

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
            raise HTTPException(404, f"There is no networks/{name}.yaml.")
        return {"name": name, "file": f"networks/{name}.yaml", "text": text,
                **networks.validate(name, text)}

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
            raise HTTPException(404, f"There is no networks/{name}.yaml.")
        return {**data, "proxmox": {k: state[k] for k in ("available", "error", "age")}}

    @api.get("/api/proxmox")
    def proxmox_state(refresh: bool = False):
        """Whether Proxmox can be read, and how many VMs it has. The VM
        list itself is only used for host state."""
        state = proxmox.vms(refresh=refresh)
        return {k: state[k] for k in ("available", "error", "age")} | {"vm_count": len(state["vms"])}

    @api.post("/api/validate")
    def validate(request: ValidateRequest):
        require_name(request.name)
        return networks.validate(request.name, request.text)

    @api.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"])
    def unknown(rest: str):
        raise HTTPException(404, "No such API endpoint.")

    if (web_dist / "index.html").is_file():
        api.mount("/", StaticFiles(directory=web_dist, html=True), name="web")
    else:
        @api.get("/")
        def no_front_end():
            return PlainTextResponse(
                "The front end isn't built. Run ./ui.sh, which builds it, "
                "or build it in ui/web with npm run build.\n", status_code=503)

    return Access(api, token, hosts)
