"""Starts the web app, on 127.0.0.1 unless told otherwise. Run from the
repository root:

    .venv/bin/python -m ui.server [--port 8470]
    .venv/bin/python -m ui.server --listen 0.0.0.0 --port 443 --name nixlab.home.arpa \\
        --tls-cert cert.pem --tls-key key.pem

./ui.sh does this, after building the front end.
"""

import argparse
import os
import sys

import uvicorn

from .access import local_hosts
from .app import ROOT, create_app
from .users import Accounts, default_path, user_command


def options(argv=None, environ=os.environ):
    """The command line, with defaults from the environment:
    NIXLAB_UI_PORT, NIXLAB_UI_LISTEN, NIXLAB_UI_NAMES (comma-separated),
    NIXLAB_UI_TLS_CERT and NIXLAB_UI_TLS_KEY."""
    parser = argparse.ArgumentParser(prog="python -m ui.server")
    parser.add_argument("--port", type=int, default=int(environ.get("NIXLAB_UI_PORT", 8470)))
    parser.add_argument("--listen", default=environ.get("NIXLAB_UI_LISTEN", "127.0.0.1"),
                        help="address to listen on (127.0.0.1; 0.0.0.0 on the UI machine)")
    parser.add_argument("--name", action="append", dest="names",
                        default=[n.strip() for n in environ.get("NIXLAB_UI_NAMES", "").split(",") if n.strip()],
                        help="another name or address browsers use, such as nixlab.home.arpa (repeatable)")
    parser.add_argument("--tls-cert", default=environ.get("NIXLAB_UI_TLS_CERT"))
    parser.add_argument("--tls-key", default=environ.get("NIXLAB_UI_TLS_KEY"))
    args = parser.parse_args(argv)
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert and --tls-key go together")
    if args.listen not in ("127.0.0.1", "localhost", "::1") and not args.tls_cert:
        parser.error("listening beyond this machine needs --tls-cert and --tls-key: passwords cross the network")
    return args


def main(argv=None):
    args = options(argv)
    # The playbooks rely on ansible.cfg, which is read from the working
    # directory; runs start from here too.
    os.chdir(ROOT)

    secure = bool(args.tls_cert)
    accounts = Accounts(default_path(ROOT))
    app = create_app(accounts, local_hosts(args.port, args.names), secure=secure)
    scheme = "https" if secure else "http"
    for name in ["127.0.0.1"] + args.names:
        port = "" if (secure and args.port == 443) else f":{args.port}"
        print(f"nixlab UI: {scheme}://{name}{port}/", file=sys.stderr, flush=True)
    if not accounts.names():
        print(f"There are no accounts yet: make one with {user_command()} add <name>", file=sys.stderr, flush=True)
    tls = {"ssl_certfile": args.tls_cert, "ssl_keyfile": args.tls_key} if secure else {}
    uvicorn.run(app, host=args.listen, port=args.port, log_level="warning", **tls)


if __name__ == "__main__":
    main()
