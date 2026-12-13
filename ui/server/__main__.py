"""Starts the web app, on 127.0.0.1 unless told otherwise. Run from the
repository root:

    .venv/bin/python -m ui.server [--port 8470]
    .venv/bin/python -m ui.server --listen 192.168.1.2 --port 443 --name nixlab.home.arpa \\
        --tls-cert cert.pem --tls-key key.pem [--local-port 8470]

./ui.sh does the first, after building the front end. The second is the
UI machine's: HTTPS on its address, and with --local-port plain HTTP on
127.0.0.1 as well, for the SSH tunnel. Until the certificate's files
exist, only the local port is served; once they do, HTTPS starts, and
when they change (ui.server.tlscert renews them) new connections get the
new certificate, without a restart.
"""

import argparse
import asyncio
import contextlib
import os
import signal
import ssl
import sys

import uvicorn

from .access import local_hosts
from .app import ROOT, create_app
from .users import Accounts, default_path, user_command

# How often the certificate's files are looked at.
CERT_CHECK_SECONDS = 30
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def options(argv=None, environ=os.environ):
    """The command line, with defaults from the environment:
    NIXLAB_UI_PORT, NIXLAB_UI_LISTEN, NIXLAB_UI_NAMES (comma-separated),
    NIXLAB_UI_TLS_CERT, NIXLAB_UI_TLS_KEY and NIXLAB_UI_LOCAL_PORT."""
    parser = argparse.ArgumentParser(prog="python -m ui.server")
    parser.add_argument("--port", type=int, default=int(environ.get("NIXLAB_UI_PORT", 8470)))
    parser.add_argument("--listen", default=environ.get("NIXLAB_UI_LISTEN", "127.0.0.1"),
                        help="address to listen on (127.0.0.1; its own address on the UI machine)")
    parser.add_argument("--name", action="append", dest="names",
                        default=[n.strip() for n in environ.get("NIXLAB_UI_NAMES", "").split(",") if n.strip()],
                        help="another name or address browsers use, such as nixlab.home.arpa (repeatable)")
    parser.add_argument("--tls-cert", default=environ.get("NIXLAB_UI_TLS_CERT"))
    parser.add_argument("--tls-key", default=environ.get("NIXLAB_UI_TLS_KEY"))
    parser.add_argument("--local-port", type=int,
                        default=int(environ["NIXLAB_UI_LOCAL_PORT"]) if environ.get("NIXLAB_UI_LOCAL_PORT") else None,
                        help="with TLS, plain HTTP on 127.0.0.1 on this port too (for an SSH tunnel)")
    args = parser.parse_args(argv)
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert and --tls-key go together")
    if args.listen not in LOOPBACK and not args.tls_cert:
        parser.error("listening beyond this machine needs --tls-cert and --tls-key: passwords cross the network")
    if args.local_port and not args.tls_cert:
        parser.error("--local-port goes with --tls-cert: without TLS, --port is already local")
    if args.local_port and args.local_port == args.port and args.listen in LOOPBACK:
        parser.error("--local-port and --port are the same")
    return args


def cert_signature(cert, key):
    """What changes when either file is replaced, or None while one is missing."""
    try:
        return tuple((s.st_mtime_ns, s.st_size, s.st_ino) for s in (os.stat(cert), os.stat(key)))
    except FileNotFoundError:
        return None


class Server(uvicorn.Server):
    """uvicorn's server, leaving signals to serve() below, which stops
    every listener together."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


class Https:
    """The HTTPS listener: starts once the certificate's files exist, and
    loads them again into its SSL context when they change."""

    def __init__(self, app, args, lifespan, say):
        self.app, self.args, self.lifespan, self.say = app, args, lifespan, say
        self.server = None
        self.loaded = None
        self.waiting_said = False

    def config(self):
        return uvicorn.Config(self.app, host=self.args.listen, port=self.args.port, log_level="warning",
                              lifespan=self.lifespan, ssl_certfile=self.args.tls_cert, ssl_keyfile=self.args.tls_key)

    def try_start(self):
        """A Server ready to serve, or None while there's no usable certificate."""
        signature = cert_signature(self.args.tls_cert, self.args.tls_key)
        if signature is None:
            if not self.waiting_said:
                self.say(f"No TLS certificate yet ({self.args.tls_cert}); HTTPS starts once there is one.")
                self.waiting_said = True
            return None
        config = self.config()
        try:
            config.load()
        except (OSError, ssl.SSLError) as err:
            if signature != self.loaded:
                self.say(f"The TLS certificate can't be used yet ({err}); trying again.")
                self.loaded = signature
            return None
        self.loaded = signature
        self.server = Server(config)
        return self.server

    def reload(self):
        """Loads the files again when they changed. True when it did."""
        signature = cert_signature(self.args.tls_cert, self.args.tls_key)
        if signature is None or signature == self.loaded:
            return False
        try:
            self.server.config.ssl.load_cert_chain(self.args.tls_cert, self.args.tls_key)
        except (OSError, ssl.SSLError) as err:
            # Such as between the key's and the certificate's renames: next time.
            self.say(f"The new TLS certificate can't be loaded yet ({err}); keeping the old one.")
            self.loaded = signature
            return False
        self.loaded = signature
        self.say("Loaded the renewed TLS certificate.")
        return True


async def serve(app, args, say, check_seconds=CERT_CHECK_SECONDS, stop=None):
    """Runs the HTTPS listener and, with args.local_port, the local one,
    until SIGTERM or SIGINT (or stop is set). The local listener, when there
    is one, runs the app's startup and shutdown (stopping runs)."""
    stop = stop or asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(sig, stop.set)

    servers, tasks = [], []
    if args.local_port:
        local = Server(uvicorn.Config(app, host="127.0.0.1", port=args.local_port, log_level="warning",
                                      lifespan="on"))
        servers.append(local)
        tasks.append(asyncio.create_task(local.serve()))
    https = Https(app, args, "off" if args.local_port else "on", say)

    try:
        while not stop.is_set():
            if any(t.done() for t in tasks):
                break  # a listener ended on its own, such as a port in use
            if https.server is None:
                started = https.try_start()
                if started is not None:
                    servers.append(started)
                    tasks.append(asyncio.create_task(started.serve()))
            else:
                https.reload()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), check_seconds)
    finally:
        for server in servers:
            server.should_exit = True
        results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    if any(not s.started for s in servers):
        raise SystemExit(1)


def main(argv=None):
    args = options(argv)
    # The playbooks rely on ansible.cfg, which is read from the working
    # directory; runs start from here too.
    os.chdir(ROOT)

    def say(message):
        print(message, file=sys.stderr, flush=True)

    secure = bool(args.tls_cert)
    accounts = Accounts(default_path(ROOT))
    plain = local_hosts(args.local_port) if args.local_port else ()
    app = create_app(accounts, local_hosts(args.port, args.names), secure=secure, plain_hosts=plain)
    if secure:
        port = "" if args.port == 443 else f":{args.port}"
        for name in args.names or [args.listen]:
            say(f"nixlab UI: https://{name}{port}/")
    else:
        for name in ["127.0.0.1"] + args.names:
            say(f"nixlab UI: http://{name}:{args.port}/")
    if args.local_port:
        say(f"nixlab UI: http://127.0.0.1:{args.local_port}/ (this machine only)")
    if not accounts.names():
        say(f"There are no accounts yet: make one with {user_command()} add <name>")
    if not secure:
        uvicorn.run(app, host=args.listen, port=args.port, log_level="warning")
        return
    asyncio.run(serve(app, args, say))


if __name__ == "__main__":
    main()
