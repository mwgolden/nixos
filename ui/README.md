# Web UI

A web front end over this repository. It's being built in steps; the plan, and what each step adds, is in [docs/plans/WEB-UI.md](../docs/plans/WEB-UI.md).

So far (step 1) it lists the network files and checks them, with the same code as `playbooks/validate-network.yaml`. It doesn't change any file, run any playbook or talk to Proxmox.

## Running it

```bash
uv pip install --python .venv/bin/python fastapi uvicorn httpx   # once
./ui.sh                                                          # or ./ui.sh --port 8480
```

It prints a URL such as `http://127.0.0.1:8470/?token=…`. Open that one: the token is swapped for a cookie, and without it every request is refused. A new token is made each time the server starts.

`ui.sh` builds the front end first when `ui/web/dist/` is missing or older than its sources: with npm if it's installed, otherwise in a `node` container. The server runs from `.venv`, from the repository root.

## Access

The server will be able to run playbooks with the Proxmox token, so it only accepts:

- connections to `127.0.0.1`;
- requests whose `Host` is `127.0.0.1:<port>` or `localhost:<port>`, so a website can't reach it by pointing its own name at your machine (DNS rebinding);
- requests carrying the session cookie;
- for anything but `GET` and `HEAD`, an `Origin` that is the server's own, so another site's page can't send it requests (CSRF).

## Layout

| Path | What |
|---|---|
| `server/` | Python: the FastAPI app (`app.py`), the access rules (`access.py`) and the network files (`networks.py`, which imports `plugins/filter/network_config.py`) |
| `web/` | React and TypeScript, built with Vite into `web/dist/` |
| `../ui.sh` | Builds the front end if needed and starts the server |
| `../tests/test_ui_server.py` | The server's tests, run with the others: `.venv/bin/python -m unittest discover -s tests` |

## Working on the front end

With the server running (`./ui.sh`), start Vite's dev server, which reloads on every change and passes `/api` to the server:

```bash
cd ui/web
npm install
npm run dev            # http://127.0.0.1:5173/
```

To sign in through it, open `http://127.0.0.1:5173/api/networks?token=<token>` once, with the token `ui.sh` printed; the cookie it sets is then sent to the dev server too. Without npm installed, run the same commands in the `node:22` image, as `ui.sh` does.

`npm run typecheck` checks the TypeScript; `npm run build` checks and builds.
