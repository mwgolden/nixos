"""Starts the web app on 127.0.0.1. Run from the repository root:

    .venv/bin/python -m ui.server [--port 8470]

./ui.sh does this, after building the front end.
"""

import argparse
import os
import sys

import uvicorn

from .access import local_hosts
from .app import ROOT, create_app
from .users import Accounts, default_path


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m ui.server")
    parser.add_argument("--port", type=int, default=int(os.environ.get("NIXLAB_UI_PORT", 8470)))
    args = parser.parse_args(argv)

    # The playbooks rely on ansible.cfg, which is read from the working
    # directory; runs start from here too.
    os.chdir(ROOT)

    accounts = Accounts(default_path(ROOT))
    app = create_app(accounts, local_hosts(args.port))
    print(f"\nnixlab UI: http://127.0.0.1:{args.port}/\n", file=sys.stderr, flush=True)
    if not accounts.names():
        print("There are no accounts yet: make one with ./ui.sh user add <name>\n", file=sys.stderr, flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
