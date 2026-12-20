#!/usr/bin/env python3
"""Builds the project website from the repository's own markdown.

The landing page is website/templates/index.html. Every documentation page is
rendered from a markdown file that already lives in the repository (the
README, docs/ARCHITECTURE.md, each role's README and so on), so the website
never holds a second copy of the docs. Nothing is moved: docs/ and
docs/plans/ stay where they are.

Links between those files become links between pages. A link to any other
file or folder in the repository goes to it on GitHub.

    python website/build.py                # writes website/_site/
    python website/build.py --out _site    # somewhere else
    python website/build.py --strict       # fail on broken links (CI)
    python website/build.py --serve        # build, then serve on :8000

Needs markdown-it-py, mdit-py-plugins and pygments (website/requirements.txt).
"""

from __future__ import annotations

import argparse
import html
import os
import posixpath
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from markdown_it import MarkdownIt
from mdit_py_plugins.anchors import anchors_plugin
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TEMPLATES = HERE / "templates"
STATIC = HERE / "static"

# On GitHub Actions this is set to "owner/name" for the repository being built.
REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "mwgolden/nixos")
BRANCH = os.environ.get("SITE_BRANCH", "main")
REPO_URL = f"https://github.com/{REPOSITORY}"

SITE_NAME = "nixlab"
SITE_TAGLINE = "NixOS on Proxmox"


# --------------------------------------------------------------------------
# The documentation pages: which markdown file each one comes from, where it
# is written, and where it sits in the sidebar. Add a page here to publish it.
# --------------------------------------------------------------------------

@dataclass
class Doc:
    source: str          # markdown file, relative to the repository root
    slug: str            # written to docs/<slug>/index.html
    nav: str             # its name in the sidebar
    blurb: str = ""      # one line for the docs index
    title: str = ""      # filled from the file's first heading
    html: str = ""
    toc: list = field(default_factory=list)
    ids: set = field(default_factory=set)

    @property
    def out(self) -> str:
        return f"docs/{self.slug}/index.html"


SECTIONS: list[tuple[str, list[Doc]]] = [
    ("Get started", [
        Doc("README.md", "guide", "Guide",
            "Install the home core, or deploy a throwaway network from a workstation, step by step."),
        Doc("docs/MIGRATING-TO-HOME-CORE.md", "migrating-to-home-core", "Migrating to the home core",
            "Move an install made from a workstation onto the UI machine."),
        Doc("docs/MOVING-HOSTS.md", "moving-hosts", "Moving hosts",
            "Move a VM between networks, or between a LAN and its DMZ."),
    ]),
    ("Reference", [
        Doc("networks/README.md", "network-files", "Network files",
            "Every setting in a network file: subnet, hosts, DMZ, dependencies and security."),
        Doc("ui/README.md", "web-ui", "Web UI",
            "Topology, releases, runs, secrets and accounts in the browser."),
        Doc("secrets/README.md", "secrets", "Secrets",
            "Where hosts' passwords and keys are made and kept."),
        Doc("roles/network_verify/README.md", "network-checks", "Network checks",
            "What every deploy tests once the network is up."),
    ]),
    ("Design", [
        Doc("docs/ARCHITECTURE.md", "architecture", "Architecture",
            "The design, its principles and the decisions behind it."),
    ]),
    ("Host types", [
        Doc("roles/README.md", "host-types", "Writing host types",
            "Add a host, or a whole new host type with its own role."),
        Doc("roles/router/README.md", "router", "Router"),
        Doc("roles/proxy/README.md", "proxy", "Reverse proxy"),
        Doc("roles/openbao/README.md", "openbao", "OpenBao"),
        Doc("roles/postgres/README.md", "postgres", "PostgreSQL"),
        Doc("roles/postgres/USERS.md", "postgres-users", "PostgreSQL users"),
        Doc("roles/gitea/README.md", "gitea", "Gitea"),
        Doc("roles/gitea_runner/README.md", "gitea-runner", "Gitea runner"),
        Doc("roles/garage/README.md", "garage", "Garage (S3)"),
        Doc("roles/ldap/README.md", "ldap", "LDAP"),
        Doc("roles/nats/README.md", "nats", "NATS"),
        Doc("roles/monitoring/README.md", "monitoring", "Monitoring"),
        Doc("roles/webserver/README.md", "webserver", "Webserver"),
        Doc("roles/workstation/README.md", "workstation", "Workstation"),
    ]),
]

DOCS = [d for _, docs in SECTIONS for d in docs]
BY_SOURCE = {d.source: d for d in DOCS}


# --------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------

def github_slug(text: str) -> str:
    """The anchor GitHub gives a heading, so links written for GitHub work."""
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


FORMATTER = HtmlFormatter(nowrap=True)


def highlight_code(code: str, lang: str, _attrs: str) -> str:
    lang = (lang or "").strip().split()[0] if lang else ""
    aliases = {"sh": "bash", "shell": "bash", "console": "bash", "yml": "yaml", "j2": "jinja"}
    lang = aliases.get(lang, lang)
    if not lang or lang == "text":
        return ""  # markdown-it escapes it
    try:
        lexer = get_lexer_by_name(lang)
    except ClassNotFound:
        return ""
    return highlight(code, lexer, FORMATTER)


def make_markdown() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": True, "linkify": False, "typographer": False,
                                   "highlight": highlight_code})
    md.enable(["table", "strikethrough"])
    md.use(anchors_plugin, min_level=1, max_level=4, slug_func=github_slug,
           permalink=True, permalinkSymbol="#", permalinkBefore=False)

    def table_open(self, tokens, idx, options, env):
        return '<div class="table-wrap">' + self.renderToken(tokens, idx, options, env)

    def table_close(self, tokens, idx, options, env):
        return self.renderToken(tokens, idx, options, env) + "</div>"

    md.add_render_rule("table_open", table_open)
    md.add_render_rule("table_close", table_close)
    return md


@dataclass
class Link:
    page: Doc | None     # the page it's on (None: the landing page)
    target: Doc | None   # the page it goes to, if it goes to one
    fragment: str
    raw: str


LINKS: list[Link] = []
MISSING_FILES: list[tuple[str, str]] = []


def rewrite_href(href: str, doc: Doc) -> tuple[str, Doc | None, str]:
    """Where a link in `doc`'s markdown should point on the website."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", href, re.I) or href.startswith("//"):
        return href, None, ""
    path, _, fragment = href.partition("#")
    if not path:
        return href, doc, fragment
    source_dir = posixpath.dirname(doc.source)
    target = posixpath.normpath(posixpath.join(source_dir, path))
    if target in BY_SOURCE:
        to = BY_SOURCE[target]
        url = relative(doc.out, to.out.removesuffix("index.html"))
        return url + (f"#{fragment}" if fragment else ""), to, fragment
    full = ROOT / target
    if not full.exists():
        MISSING_FILES.append((doc.source, href))
    kind = "tree" if full.is_dir() else "blob"
    url = f"{REPO_URL}/{kind}/{BRANCH}/{target}"
    return url + (f"#{fragment}" if fragment else ""), None, fragment


def relative(from_file: str, to: str) -> str:
    """A relative URL from one output file to another file or folder."""
    rel = posixpath.relpath(to or ".", posixpath.dirname(from_file) or ".")
    if to.endswith("/") and not rel.endswith("/"):
        rel += "/"
    return "./" if rel in (".", "./") else rel


def render_doc(md: MarkdownIt, doc: Doc) -> None:
    text = (ROOT / doc.source).read_text(encoding="utf-8")
    tokens = md.parse(text)

    # The first heading is the page title, shown in the page header instead.
    if tokens and tokens[0].type == "heading_open" and tokens[0].tag == "h1":
        doc.title = tokens[1].content.strip()
        tokens = tokens[3:]
    else:
        doc.title = doc.nav

    for i, tok in enumerate(tokens):
        if tok.type == "heading_open":
            hid = tok.attrGet("id")
            if hid:
                doc.ids.add(hid)
            if tok.tag in ("h2", "h3") and hid:
                label = "".join(c.content for c in (tokens[i + 1].children or [])
                                if c.type in ("text", "code_inline"))
                doc.toc.append((tok.tag, hid, label.strip()))
        if tok.type == "inline":
            for child in tok.children or []:
                if child.type == "link_open":
                    href = child.attrGet("href") or ""
                    new, target, fragment = rewrite_href(href, doc)
                    child.attrSet("href", new)
                    if new.startswith("http"):
                        if not new.startswith(REPO_URL):
                            child.attrSet("rel", "noopener")
                    if target is not None:
                        LINKS.append(Link(doc, target, fragment, href))
                elif child.type == "image":
                    src = child.attrGet("src") or ""
                    if not re.match(r"^[a-z]+:", src):
                        target = posixpath.normpath(posixpath.join(posixpath.dirname(doc.source), src))
                        child.attrSet("src", f"https://raw.githubusercontent.com/{REPOSITORY}/{BRANCH}/{target}")

    # Markdown inside raw HTML blocks isn't touched; nothing in the docs uses any.
    doc.html = md.renderer.render(tokens, md.options, {})


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------

def fill(template: str, values: dict[str, str]) -> str:
    def sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            raise KeyError(f"template value {key!r} isn't set")
        return values[key]
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", sub, template)


def sidebar(current: str) -> str:
    parts = []
    for name, docs in SECTIONS:
        items = []
        for d in docs:
            here = ' aria-current="page" class="active"' if d.out == current else ""
            items.append(f'<li><a href="{relative(current, d.out.removesuffix("index.html"))}"{here}>'
                         f"{html.escape(d.nav)}</a></li>")
        parts.append(f'<div class="nav-group"><h4>{html.escape(name)}</h4><ul>{"".join(items)}</ul></div>')
    return "\n".join(parts)


def toc_html(doc: Doc) -> str:
    if len(doc.toc) < 2:
        return ""
    items = "".join(
        f'<li class="toc-{tag}"><a href="#{hid}">{html.escape(label)}</a></li>'
        for tag, hid, label in doc.toc
    )
    return f'<nav class="toc" aria-label="On this page"><h4>On this page</h4><ul>{items}</ul></nav>'


def section_of(doc: Doc) -> str:
    for name, docs in SECTIONS:
        if doc in docs:
            return name
    return ""


def neighbours(doc: Doc) -> str:
    i = DOCS.index(doc)
    out = []
    if i > 0:
        p = DOCS[i - 1]
        out.append(f'<a class="pager prev" href="{relative(doc.out, p.out.removesuffix("index.html"))}">'
                   f'<span>Previous</span>{html.escape(p.nav)}</a>')
    else:
        out.append("<span></span>")
    if i < len(DOCS) - 1:
        n = DOCS[i + 1]
        out.append(f'<a class="pager next" href="{relative(doc.out, n.out.removesuffix("index.html"))}">'
                   f'<span>Next</span>{html.escape(n.nav)}</a>')
    return f'<nav class="pagers">{"".join(out)}</nav>'


def common(out_path: str) -> dict[str, str]:
    root = relative(out_path, "")
    return {
        "root": root,
        "static": relative(out_path, "static/"),
        "docs": relative(out_path, "docs/"),
        "repo": REPO_URL,
        "site_name": SITE_NAME,
        "tagline": SITE_TAGLINE,
        "docs_active": "",
    }


def write(out_dir: Path, rel_path: str, content: str) -> None:
    path = out_dir / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def build(out_dir: Path, strict: bool) -> int:
    md = make_markdown()
    for doc in DOCS:
        render_doc(md, doc)

    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    doc_tpl = (TEMPLATES / "doc.html").read_text(encoding="utf-8")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    shutil.copytree(STATIC, out_dir / "static")
    (out_dir / "static" / "pygments.css").write_text(pygments_css(), encoding="utf-8")
    (out_dir / ".nojekyll").write_text("")

    # Landing page
    values = common("index.html")
    body = fill((TEMPLATES / "index.html").read_text(encoding="utf-8"), values)
    write(out_dir, "index.html", fill(base, {
        **values, "title": f"{SITE_NAME}: {SITE_TAGLINE}", "body_class": "home",
        "description": "Build whole lab networks on Proxmox from one NixOS base image and one YAML file per network.",
        "content": body,
    }))

    # Docs index
    out = "docs/index.html"
    values = {**common(out), "docs_active": ' aria-current="page"'}
    cards = []
    for name, docs in SECTIONS:
        items = "".join(
            f'<a class="doc-card" href="{relative(out, d.out.removesuffix("index.html"))}">'
            f'<strong>{html.escape(d.nav)}</strong>'
            f'{f"<span>{html.escape(d.blurb)}</span>" if d.blurb else ""}</a>'
            for d in docs
        )
        cards.append(f'<section class="doc-section"><h2>{html.escape(name)}</h2>'
                     f'<div class="doc-cards">{items}</div></section>')
    index_body = fill(doc_tpl, {
        **values,
        "sidebar": sidebar(out),
        "section": "Documentation",
        "page_title": "Documentation",
        "lede": "<p class=\"lede\">Everything here is rendered from the markdown in the "
                f"<a href=\"{REPO_URL}\">repository</a>, so it matches the code on <code>{BRANCH}</code>.</p>",
        "article": "\n".join(cards),
        "toc": "",
        "source_link": "",
        "pagers": "",
    })
    write(out_dir, out, fill(base, {
        **values, "title": f"Documentation · {SITE_NAME}", "body_class": "docs",
        "description": f"{SITE_NAME} documentation", "content": index_body,
    }))

    # Doc pages
    for doc in DOCS:
        values = {**common(doc.out), "docs_active": ' aria-current="page"'}
        page = fill(doc_tpl, {
            **values,
            "sidebar": sidebar(doc.out),
            "section": html.escape(section_of(doc)),
            "page_title": html.escape(doc.title),
            "lede": "",
            "article": doc.html,
            "toc": toc_html(doc),
            "source_link": (f'<a class="source-link" href="{REPO_URL}/blob/{BRANCH}/{doc.source}">'
                            f'View <code>{html.escape(doc.source)}</code> on GitHub</a>'),
            "pagers": neighbours(doc),
        })
        write(out_dir, doc.out, fill(base, {
            **values, "title": f"{html.escape(doc.title)} · {SITE_NAME}", "body_class": "docs",
            "description": html.escape(doc.blurb or f"{doc.title}: {SITE_NAME} documentation"),
            "content": page,
        }))

    # 404
    values = common("404.html")
    # GitHub serves 404.html at any depth, so its links must be absolute to the site.
    site_root = f"/{REPOSITORY.split('/')[1]}/" if os.environ.get("GITHUB_ACTIONS") else "/"
    values.update({"root": site_root, "static": site_root + "static/", "docs": site_root + "docs/"})
    write(out_dir, "404.html", fill(base, {
        **values, "title": f"Not found · {SITE_NAME}", "body_class": "notfound",
        "description": "Page not found",
        "content": f'<main class="notfound-main"><div class="wrap"><p class="eyebrow">404</p>'
                   f'<h1>That page isn\'t here.</h1><p>It may have moved when the docs changed.</p>'
                   f'<p><a class="btn btn-primary" href="{site_root}docs/">Browse the docs</a></p></div></main>',
    }))

    return check_links(strict)


def check_links(strict: bool) -> int:
    problems = []
    for link in LINKS:
        if link.fragment and link.fragment not in link.target.ids:
            problems.append(f"{link.page.source}: {link.raw}: no heading #{link.fragment} "
                            f"in {link.target.source}")
    for source, href in MISSING_FILES:
        problems.append(f"{source}: {href}: no such file in the repository")
    for p in problems:
        print(f"warning: {p}", file=sys.stderr)
    print(f"built {len(DOCS)} doc pages; {len(problems)} link warning(s)", file=sys.stderr)
    return 1 if (strict and problems) else 0


def pygments_css() -> str:
    return HtmlFormatter(style="github-dark").get_style_defs(".prose pre code")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default=str(HERE / "_site"), help="output folder (default website/_site)")
    ap.add_argument("--strict", action="store_true", help="exit 1 on any broken link")
    ap.add_argument("--serve", action="store_true", help="serve the output on http://127.0.0.1:8000/")
    args = ap.parse_args()
    out_dir = Path(args.out).resolve()
    status = build(out_dir, args.strict)
    if args.serve:
        import functools
        import http.server
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
        print("serving on http://127.0.0.1:8000/", file=sys.stderr)
        http.server.ThreadingHTTPServer(("127.0.0.1", 8000), handler).serve_forever()
    return status


if __name__ == "__main__":
    sys.exit(main())
