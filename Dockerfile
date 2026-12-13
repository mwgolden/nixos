# The image bootstrap.sh builds the installer ISO in, on a workstation
# without Nix: Nix and nixos-rebuild, nothing else. The Nix store is kept in
# a volume tied to this image's ID. The web UI doesn't run in Docker: on its
# machine it's a NixOS service (docs/plans/HOME-CORE.md, 2.5), and on a
# workstation ./ui.sh runs it from .venv.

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

# Nix's settings live here rather than in the user's ~/.config, so they
# don't depend on HOME.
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
