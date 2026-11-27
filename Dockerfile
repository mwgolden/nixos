# One image for building the installer ISO (bootstrap.sh) and for running
# the project: Ansible and the web UI (./ui.sh --docker). Stages:
#   nix    Nix and nixos-rebuild. The Nix store volume is tied to this
#          stage, so later stages can change without losing it.
#   web    builds the web UI's front end
#   final  nix, plus Python with Ansible and the UI's server, and the
#          built front end
# See docs/plans/WEB-UI.md, "In Docker".

FROM debian:bookworm AS nix

ARG UID=1000
ARG GID=1000

RUN apt-get update \
    && apt-get install -y \
        curl \
        git \
        ca-certificates \
        xz-utils \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid ${GID} nixuser \
    && useradd --uid ${UID} --gid ${GID} --create-home --shell /bin/bash nixuser \
    && mkdir -m 0755 /nix \
    && chown nixuser:nixuser /nix

# Nix's settings live here rather than in the user's ~/.config, because
# ./ui.sh --docker runs with HOME set to the workstation's home directory.
RUN mkdir -p /etc/nix \
    && printf '%s\n' 'experimental-features = nix-command flakes' > /etc/nix/nix.conf

USER nixuser

ENV USER=nixuser
ENV PATH=/home/nixuser/.nix-profile/bin:$PATH

# Install Nix at image build time so containers start ready to use.
RUN curl -fsSL https://nixos.org/nix/install -o /tmp/nix-install \
    && sh /tmp/nix-install --no-daemon \
    && rm /tmp/nix-install \
    && nix profile install nixpkgs#nixos-rebuild

COPY --chmod=0755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

WORKDIR /workspace

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["bash"]


FROM node:22.23.5-bookworm-slim AS web

WORKDIR /web
COPY ui/web/package.json ui/web/package-lock.json ./
RUN npm ci --ignore-scripts --no-fund --no-audit
COPY ui/web/index.html ui/web/tsconfig.json ui/web/vite.config.ts ./
COPY ui/web/src ./src
RUN npm run build


FROM nix AS final

USER root

# ssh for Ansible's connections, through the routers' ProxyCommand too.
RUN apt-get update \
    && apt-get install -y openssh-client \
    && rm -rf /var/lib/apt/lists/*

# Python 3.13 from uv (Debian 12's 3.11 is older than ansible-core
# supports), in /opt so it doesn't depend on the checkout's .venv.
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/python
COPY requirements.txt /tmp/requirements.txt
RUN uv venv --python 3.13 /opt/venv \
    && uv pip install --python /opt/venv/bin/python --no-cache -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && chmod -R a+rX /opt/python /opt/venv

COPY --from=web /web/dist /opt/nixlab-ui/web

ENV PATH=/opt/venv/bin:$PATH \
    NIXLAB_IN_CONTAINER=1 \
    NIXLAB_UI_WEB=/opt/nixlab-ui/web

USER nixuser
