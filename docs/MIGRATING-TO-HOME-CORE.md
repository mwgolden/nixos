# Migrating an existing install to the UI machine

An install made before [HOME-CORE.md](plans/HOME-CORE.md) keeps the template, `home.openbao` and `secrets/` on a workstation, and deploys from there. This guide moves deploying to the UI machine, following the plan's section 6.3. It was written while migrating the first install (roadmap E12), and each step says what to check before going on.

Nothing here makes a new OpenBao or touches the networks themselves: the UI machine adopts what exists. Run every command from the root of the code checkout on the workstation unless a step says otherwise.

## Before you start

- The UI machine is set up: `playbooks/ui-host.yaml` has run with your settings in `ui-host/settings.yaml`, and the UI answers ([ui/README.md](../ui/README.md), On the UI machine). Its address is in home's `reserved:`.
- `home.openbao` has been deployed with this code at least once, so it has the UI's intermediate (`pki-nixlab/`) and the admin token.
- The workstation's checkout is committed: `ui-host.yaml` installs the committed code.

## 1. Stop deploying from the workstation

From here until the last step, deploy nothing from the workstation, so the copies made below stay current. Reading is fine.

## 2. Clear anything the UI machine was tried out with

The install step copies the network files and the bootstrap set only the first time, and never replaces them. If the UI machine was tried out with test data, remove it first. As `admin` on the UI machine:

```bash
sudo -u nixlab bash -ec 'cd /var/lib/nixlab
  rm -rf networks keys/* nixos/secrets/*/ nixos/proxmox/.env
  ls nixos/releases nixos/ui-state/selected.json 2>/dev/null || true'
```

This keeps the accounts (`ui/users.json`), the code, the virtualenv and the UI's certificate. `nixos/secrets/README.md` is part of the code and stays. If the last command lists releases, the test repository had some: remove `nixos/releases/` and `nixos/ui-state/selected.json` too, or deploys would read the test files.

## 3. Copy the bootstrap set and the network files

Make a folder with `proxmox/.env` and `secrets/`, leaving out OpenBao snapshots, which belong off both machines (HOME-CORE.md 4.4):

```bash
B=$(mktemp -d); chmod 700 $B; mkdir $B/proxmox
cp -p proxmox/.env $B/proxmox/
rsync -a --exclude 'backups/' --exclude '*.snap' secrets/ $B/secrets/
ansible-playbook playbooks/ui-host.yaml -e ui_host_networks_from=$PWD/networks -e ui_host_bootstrap_from=$B
```

The key files `proxmox/.env` names (as `~/…`, `$HOME/…` or a path) are copied to `/var/lib/nixlab/keys/`, and the UI machine's `.env` names them there. The network files become the first commit of the network repository, `/var/lib/nixlab/networks`.

**Check** that every copy is byte for byte the workstation's. On the workstation:

```bash
(cd $B && find secrets -type f | sort | xargs sha256sum) > /tmp/here.sum
(cd networks && sha256sum *.yaml) >> /tmp/here.sum
```

and as `admin` on the UI machine:

```bash
sudo -u nixlab bash -c 'cd /var/lib/nixlab/nixos && find secrets -type f ! -name README.md | sort | xargs sha256sum;
  cd ../networks && sha256sum *.yaml'
```

The two lists must be the same, every network file included: `agent-developer.yaml` above all, which this migration must not change. Then remove `$B`.

**Public key files the network files name.** Some settings name a file on the machine that deploys, such as a workstation's `settings.ssh_key_files: [~/.ssh/ws_lab.pub]`. On the UI machine `~` is `/var/lib/nixlab`, so copy each such file there, under the same name:

```bash
grep -rhoE '~/[^ "]*\.pub' networks/*.yaml | sort -u      # the files named
ssh admin@<ui machine> "sudo -u nixlab bash -c 'mkdir -p ~/.ssh && cat > ~/.ssh/ws_lab.pub'" < ~/.ssh/ws_lab.pub
```

## 4. Check OpenBao from the UI machine

Before anything is deployed from the UI machine, `openbao-check.yaml` confirms the copied root token works and that the OpenBao it reaches is the recorded one, with the TLS root and SSH CAs in `secrets/`. As `admin` on the UI machine, with the service's environment:

```bash
sudo -u nixlab env HOME=/var/lib/nixlab NIXLAB_NETWORKS_DIR=/var/lib/nixlab/networks NIXLAB_NATIVE_NIX=1 \
  LD_LIBRARY_PATH="$(systemctl show nixlab-ui -p Environment --value | tr ' ' '\n' | sed -n 's/^LD_LIBRARY_PATH=//p')" \
  bash -c 'cd /var/lib/nixlab/nixos && set -a && . proxmox/.env && set +a &&
           ../venv/bin/ansible-playbook playbooks/openbao-check.yaml -e openbao=home.openbao'
```

Every line of its report must say it works or matches. If it doesn't, stop here: the UI machine reaches something other than what the workstation deployed.

## 5. The first account and the first release

<!-- To be written: steps 5 to 8 (first account and release, checks from the UI machine, home's secrets into OpenBao, removing the workstation's copies). -->

## What was found migrating the first install

- `proxmox/.env` named its keys as `$HOME/.ssh/…`, which the install step didn't read until fixed (it took only `~/`).
- `home.ws` named its SSH key as `~/.ssh/ws_lab.pub`, which existed only on the workstation; its deploy from the UI machine stopped until the file was copied (above).
- The UI machine's virtualenv had been made in another folder and moved, so its `ansible-playbook` named the old folder and no run could start. The install step now makes it in place, and remakes one whose `ansible-playbook` doesn't run.
