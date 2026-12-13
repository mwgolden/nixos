"""The narrower admin token (docs/plans/HOME-CORE.md, 4.3; roadmap
S10.1): what deploys do with an OpenBao host's root token today, in one
policy, nixlab-admin, for a token its own deploy makes and renews.

CALLS lists every request the deploys make with the root token or the
admin token, from the tasks themselves (tests/test_openbao_admin.py reads
them and requires the list, and the token each uses, to match), and says
which the admin token makes:

  admin  in the policy
  root   kept for the root token, which is then needed only to recover:
         - making an authority's own keys or mounts (the PKI root, the
           SSH CA keys, enabling userpass), done on the host's first
           deploy, when the root token has just been made; making them
           again would replace what every device and host trusts
         - removing intermediates (-e openbao_pki_prune=true) and
           restoring a snapshot
         - checking the root token itself (openbao-check.yaml)

The policy names exact mounts, roles and policies, from the same facts
the deploy uses, so adding a network or a host means deploying the
OpenBao host first, as it already does for their intermediates and
tokens.

What it can't narrow: making tokens (auth/token/create-orphan) needs
sudo, which lets a token give the tokens it makes any policy, and the
policies it writes can say anything. So whoever has it can, in the end,
reach what the policies it manages reach. For the same reason it may
write its own policy, which each deploy brings up to date (roadmap
S10.2): that adds nothing to it, and keeps the root token out of
deploys after a host's first. What it gains: the root token
leaves everyday use and goes offline, the audit log names nixlab-admin,
and the admin token can be revoked and remade without a new root.
"""

ADMIN_TOKEN = "nixlab-admin"

# file, method, URL as written in the task (after {{ openbao_local_url }}
# or the endpoint's {{ ... .url }}), and who may make it.
CALLS = [
    # admins.yml: logins, their policies and TOTP
    ("admins.yml", "GET", "/v1/sys/auth", "admin"),
    ("admins.yml", "POST", "/v1/sys/auth/{{ openbao_userpass_mount }}", "root"),
    ("admins.yml", "GET", "/v1/sys/auth", "admin"),
    ("admins.yml", "PUT", "/v1/sys/policies/acl/ssh-admin-{{ item.name }}", "admin"),
    ("admins.yml", "GET", "/v1/auth/{{ openbao_userpass_mount }}/users?list=true", "admin"),
    ("admins.yml", "POST", "/v1/auth/{{ openbao_userpass_mount }}/users/{{ item.name }}", "admin"),
    ("admins.yml", "POST", "/v1/auth/{{ openbao_userpass_mount }}/users/{{ item }}", "admin"),
    ("admins.yml", "GET", "/v1/identity/entity/name/admin-{{ item.name }}", "admin"),
    ("admins.yml", "POST", "/v1/identity/entity", "admin"),
    ("admins.yml", "GET", "/v1/identity/entity/name/admin-{{ item.name }}", "admin"),
    ("admins.yml", "POST", "/v1/identity/entity-alias", "admin"),
    ("admins.yml", "GET", "/v1/identity/mfa/method/totp?list=true", "admin"),
    ("admins.yml", "POST", "/v1/identity/mfa/method/totp", "admin"),
    ("admins.yml", "POST", "/v1/identity/mfa/login-enforcement/{{ openbao_mfa_method_name }}", "admin"),
    ("admins.yml", "DELETE", "/v1/identity/mfa/login-enforcement/{{ openbao_mfa_method_name }}", "admin"),
    # SSH CAs and their roles
    ("ssh-host-roles.yml", "POST", "/v1/{{ openbao_ssh_host_mount }}/roles/{{ item.name }}", "admin"),
    ("ssh-user-roles.yml", "POST", "/v1/{{ openbao_ssh_user_mount }}/roles/{{ item }}", "admin"),
    ("ssh-user-roles.yml", "GET", "/v1/{{ openbao_ssh_user_mount }}/roles?list=true", "admin"),
    ("ssh-ca.yml", "POST", "/v1/sys/mounts/{{ openbao_ca_mount }}", "root"),
    ("ssh-ca.yml", "GET", "/v1/{{ openbao_ca_mount }}/config/ca", "admin"),
    ("ssh-ca.yml", "POST", "/v1/{{ openbao_ca_mount }}/config/ca", "root"),
    ("ssh-ca.yml", "GET", "/v1/{{ openbao_ca_mount }}/config/ca", "admin"),
    # The PKI
    ("pki.yml", "GET", "/v1/sys/mounts", "admin"),
    ("pki.yml", "POST", "/v1/sys/mounts/{{ openbao_pki_root_mount }}", "root"),
    ("pki.yml", "POST", "/v1/{{ openbao_pki_root_mount }}/root/generate/internal", "root"),
    ("pki.yml", "POST", "/v1/{{ openbao_pki_root_mount }}/issuer/default", "admin"),
    ("pki.yml", "POST", "/v1/sys/mounts/{{ item.mount }}", "admin"),
    ("pki.yml", "POST", "/v1/{{ item.mount }}/intermediate/generate/internal", "admin"),
    ("pki.yml", "POST", "/v1/{{ openbao_pki_root_mount }}/root/sign-intermediate", "admin"),
    ("pki.yml", "POST", "/v1/{{ item.item.item.mount }}/intermediate/set-signed", "admin"),
    ("pki.yml", "POST", "/v1/{{ item.item.item.item.mount }}/config/issuers", "admin"),
    ("pki.yml", "POST", "/v1/{{ item.mount }}/roles/{{ item.role | default('hosts') }}", "admin"),
    ("pki.yml", "DELETE", "/v1/sys/mounts/{{ item }}", "root"),
    # KV mounts and tokens
    ("configure.yml", "GET", "/v1/sys/mounts", "admin"),
    ("configure.yml", "POST", "/v1/sys/mounts/{{ item }}", "admin"),
    ("tokens.yml", "PUT", "/v1/sys/policies/acl/{{ item.name }}", "admin"),
    ("tokens.yml", "POST", "/v1/auth/token/lookup", "admin"),
    ("tokens.yml", "POST", "/v1/auth/token/renew", "admin"),
    ("tokens.yml", "POST", "/v1/auth/token/revoke", "admin"),
    ("tokens.yml", "POST", "/v1/auth/token/create-orphan", "admin"),
    # Snapshots (bao CLI, with BAO_TOKEN)
    ("backup.yml", "BAO", "operator raft snapshot save", "admin"),
    ("restore.yml", "BAO", "operator raft snapshot restore", "root"),
    # Other hosts' deploys: their certificates
    ("host-cert.yml", "POST", "{{ nixos_base_host_ca.url }}/v1/ssh-host-signer/sign/hosts-{{ vm.network.name }}", "admin"),
    ("tls-cert.yml", "POST", "{{ nixos_base_tls_ca.url }}/v1/{{ nixos_base_pki.mount }}/sign/hosts", "admin"),
    # Which token a deploy uses (S10.2): the admin token checking itself
    ("token.yml", "GET", "/v1/auth/token/lookup-self", "admin"),
    ("admin-token.yml", "POST", "/v1/sys/capabilities-self", "admin"),
    # Checking the root token itself, before migration
    ("openbao-check.yaml", "GET", "{{ check_endpoint.url }}/v1/auth/token/lookup-self", "root"),
]


def _path(name, capabilities):
    caps = ", ".join(f'"{c}"' for c in capabilities)
    return f'path "{name}" {{\n  capabilities = [{caps}]\n}}\n'


def openbao_admin_policy(kv_mounts, intermediates, token_policies, admins, ssh_user_ca=False, ssh_host_ca=False,
                         pki=False, userpass_mount="userpass", mfa_method="admins-totp",
                         ssh_user_mount="ssh-client-signer", ssh_host_mount="ssh-host-signer", pki_root_mount="pki"):
    """The nixlab-admin policy for one OpenBao host, from its deploy's facts:
    kv_mounts (its KV mounts), intermediates ([{mount, role}], openbao_pki_all;
    role defaults to hosts), token_policies (the names of the tokens it
    makes), admins (settings.admins: [{name}]) and which of its parts are
    on."""
    out = [f"# {ADMIN_TOKEN}: what deploys do with this OpenBao after its first deploy.\n"
           "# Written by roles/openbao (plugins/filter/openbao_admin.py); the root token\n"
           "# keeps the rest, for recovery.\n"]
    add = lambda name, caps: out.append(_path(name, caps))  # noqa: E731

    add("sys/mounts", ["read"])
    for mount in kv_mounts:
        add(f"sys/mounts/{mount}", ["create", "update"])

    # Tokens: the deploys' and hosts' (tokens.yml), and the admin token
    # renewing itself (default policy: auth/token/renew-self).
    # Its own as well, so each deploy can bring it up to date without the
    # root token; it adds nothing to what the sudo below already allows.
    for name in sorted(set(token_policies) | {ADMIN_TOKEN}):
        add(f"sys/policies/acl/{name}", ["create", "update"])
    add("auth/token/create-orphan", ["create", "update", "sudo"])
    for action in ("lookup", "renew", "revoke"):
        add(f"auth/token/{action}", ["update"])

    # Snapshots before destroying or restoring (backup.yml).
    add("sys/storage/raft/snapshot", ["read", "sudo"])

    if pki:
        add(f"{pki_root_mount}/issuer/default", ["read", "update"])
        add(f"{pki_root_mount}/root/sign-intermediate", ["update"])
        for item in intermediates:
            mount, role = item["mount"], item.get("role") or "hosts"
            add(f"sys/mounts/{mount}", ["create", "update"])
            add(f"{mount}/intermediate/generate/internal", ["update"])
            add(f"{mount}/intermediate/set-signed", ["update"])
            add(f"{mount}/config/issuers", ["create", "update"])
            add(f"{mount}/roles/{role}", ["create", "update"])
            if role == "hosts":
                # tls-cert.yml signs each host's certificate.
                add(f"{mount}/sign/hosts", ["update"])

    if ssh_user_ca:
        add(f"{ssh_user_mount}/config/ca", ["read"])
        add(f"{ssh_user_mount}/roles", ["list"])
        add(f"{ssh_user_mount}/roles/*", ["create", "update"])
        # Administrators: their logins, policies and TOTP (admins.yml).
        add("sys/auth", ["read"])
        add(f"auth/{userpass_mount}/users", ["list"])
        add(f"auth/{userpass_mount}/users/*", ["create", "update"])
        for admin in admins:
            add(f"sys/policies/acl/ssh-admin-{admin['name']}", ["create", "update"])
            add(f"identity/entity/name/admin-{admin['name']}", ["read"])
        add("identity/entity", ["create", "update"])
        add("identity/entity-alias", ["create", "update"])
        add("identity/mfa/method/totp", ["create", "update", "list"])
        add(f"identity/mfa/login-enforcement/{mfa_method}", ["create", "update", "delete"])

    if ssh_host_ca:
        add(f"{ssh_host_mount}/config/ca", ["read"])
        add(f"{ssh_host_mount}/roles/*", ["create", "update"])
        # host-cert.yml signs each host's key.
        add(f"{ssh_host_mount}/sign/hosts-*", ["update"])

    return "".join(out)


def openbao_admin_token(network, openbao_name):
    """The admin token's entry for tokens.yml: {name, file}; the policy is
    added by the deploy."""
    return {"name": ADMIN_TOKEN, "file": f"secrets/{network}/{openbao_name}-admin-token"}


class FilterModule:
    def filters(self):
        return {"openbao_admin_policy": openbao_admin_policy, "openbao_admin_token": openbao_admin_token}
