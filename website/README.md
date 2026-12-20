# Website

The project website: a landing page and the documentation, published to GitHub Pages by [.github/workflows/pages.yml](../.github/workflows/pages.yml) on every push to `main` that changes a markdown file or this folder.

The docs pages aren't a copy. `build.py` renders them from the markdown already in the repository (the README, `docs/ARCHITECTURE.md`, each role's README and so on), so `docs/` and `docs/plans/` stay where they are and GitHub shows the same text. Links between those files become links between pages; a link to any other file goes to it on GitHub.

| Path | What it is |
|---|---|
| `build.py` | The build. `SECTIONS` at the top lists every docs page: its markdown file, its URL and its place in the sidebar |
| `templates/index.html` | The landing page |
| `templates/base.html`, `templates/doc.html` | The header and footer, and the docs layout |
| `static/` | `style.css`, `site.js`, the logo and favicon |

## Building it

```bash
uv venv website/.venv
uv pip install --python website/.venv/bin/python -r website/requirements.txt
website/.venv/bin/python website/build.py --serve     # http://127.0.0.1:8000/
```

The output goes to `website/_site/`, which git ignores. `--strict` exits 1 on a link to a missing file or heading, as the workflow does, so a broken link in any published markdown file fails the pull request that adds it.

## Adding a page

Add a `Doc(...)` to `SECTIONS` in `build.py`, with the markdown file, a slug for its URL (`docs/<slug>/`) and its name in the sidebar. The file's first `#` heading becomes the page title.

## Publishing

Once, in the repository's **Settings → Pages**, set **Source** to **GitHub Actions**. The site is then at `https://<owner>.github.io/<repository>/`.
