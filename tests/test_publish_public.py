"""Public outputs into the network repository (scripts/publish-public,
roles/openbao/tasks/publish.yml; roadmap S11.1).

    .venv/bin/python -m unittest tests.test_publish_public

Each test makes a temporary network repository, and a temporary secrets
folder with an OpenBao host's files, secret and public, so neither the
real secrets/ nor a real network repository is touched (the Ansible test
uses secrets/publishtest/, removed afterwards).
"""

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "publish-public"
ANSIBLE_PLAYBOOK = ROOT / ".venv" / "bin" / "ansible-playbook"

loader = importlib.machinery.SourceFileLoader("publish_public", str(SCRIPT))
spec = importlib.util.spec_from_loader("publish_public", loader)
publish_public = importlib.util.module_from_spec(spec)
loader.exec_module(publish_public)

PUBLIC = ["openbao-identity.json", "openbao-pki-home.crt", "openbao-pki-root.crt", "openbao-ssh-host-ca.pub",
          "openbao-ssh-user-ca.pub", "openbao-tls.crt"]
SECRET = ["openbao-init.json", "openbao-admin-token", "openbao-deploy-token", "openbao-nixlab-ui-pki-token",
          "nats.env", "web-read-token", "other-tls.crt"]


def git(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.secrets = self.dir / "secrets" / "home"
        self.secrets.mkdir(parents=True)
        for name in PUBLIC + SECRET:
            (self.secrets / name).write_text(f"{name}\n")
        (self.secrets / "backups").mkdir()
        self.repo = self.dir / "networks"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "home.yaml").write_text("network: {name: home}\n")
        git(self.repo, "add", "home.yaml")
        git(self.repo, "commit", "-q", "-m", "first")

    def publish(self, networks_dir=None):
        return publish_public.publish(networks_dir or self.repo, "home", "openbao", self.secrets)

    def committed(self, ref="HEAD"):
        return git(self.repo, "show", "--name-only", "--format=", ref).split("\n")


class TestFiles(Case):
    def test_only_public_outputs(self):
        self.assertEqual([f.name for f in publish_public.public_files(self.secrets, "openbao")], PUBLIC)

    def test_none(self):
        self.assertEqual(publish_public.public_files(self.dir / "missing", "openbao"), [])
        result = publish_public.publish(self.repo, "home", "nats", self.secrets)
        self.assertEqual(result["status"], "skipped")
        self.assertIn("no public outputs for nats", result["reason"])


class TestPublish(Case):
    def test_committed_then_unchanged(self):
        result = self.publish()
        self.assertEqual(result["status"], "committed", result)
        self.assertEqual(result["branch"], "main")
        self.assertEqual(sorted(self.committed()), [f"public/home/{n}" for n in PUBLIC])
        self.assertEqual(result["commit"], git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(git(self.repo, "log", "-1", "--format=%an <%ae>"), "nixlab deploy <deploy@nixlab>")
        self.assertEqual((self.repo / "public" / "home" / "openbao-tls.crt").read_text(), "openbao-tls.crt\n")
        self.assertEqual(oct((self.repo / "public" / "home" / "openbao-tls.crt").stat().st_mode & 0o777), "0o644")
        for name in SECRET:
            self.assertFalse((self.repo / "public" / "home" / name).exists())

        head = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(self.publish()["status"], "unchanged")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), head)

        # A renewed intermediate: one more commit, with that file alone.
        (self.secrets / "openbao-pki-home.crt").write_text("renewed\n")
        result = self.publish()
        self.assertEqual(result["status"], "committed")
        self.assertEqual(self.committed(), ["public/home/openbao-pki-home.crt"])

    def test_other_changes_left_alone(self):
        # An edit in progress and a staged file stay as they are, uncommitted.
        (self.repo / "home.yaml").write_text("network: {name: home, edited: true}\n")
        (self.repo / "lab.yaml").write_text("network: {name: lab}\n")
        git(self.repo, "add", "lab.yaml")
        result = self.publish()
        self.assertEqual(result["status"], "committed", result)
        self.assertNotIn("home.yaml", self.committed())
        self.assertNotIn("lab.yaml", self.committed())
        self.assertEqual(git(self.repo, "diff", "--name-only"), "home.yaml")
        self.assertEqual(git(self.repo, "diff", "--cached", "--name-only"), "lab.yaml")

    def test_from_a_release_checkout(self):
        # Deploys run from a release's worktree; the branch gets the files.
        git(self.repo, "tag", "-a", "2026-12-13.1", "-m", "Code name: test")
        release = self.dir / "code" / "releases" / "2026-12-13.1"
        release.parent.mkdir(parents=True)
        git(self.repo, "worktree", "add", "-q", "--detach", str(release), "2026-12-13.1")
        result = self.publish(release)
        self.assertEqual(result["status"], "committed", result)
        self.assertEqual(pathlib.Path(result["repository"]), self.repo.resolve())
        self.assertTrue((self.repo / "public" / "home" / "openbao-tls.crt").is_file())
        self.assertFalse((release / "public").exists())
        self.assertEqual(git(release, "rev-parse", "HEAD"), git(self.repo, "rev-parse", "2026-12-13.1^{commit}"))
        self.assertEqual(git(release, "status", "--porcelain"), "")

    def test_skipped(self):
        inside = self.repo / "sub"
        inside.mkdir()
        self.assertEqual(self.publish(inside)["reason"], "the network folder isn't a repository of its own")
        plain = self.dir / "plain"
        plain.mkdir()
        self.assertEqual(self.publish(plain)["reason"], "the network folder isn't a git repository")
        git(self.repo, "checkout", "-q", "--detach")
        result = self.publish()
        self.assertEqual((result["status"], result["reason"]),
                         ("skipped", "the network repository has no branch checked out"))
        self.assertFalse((self.repo / "public").exists())

    def test_failed_when_locked(self):
        (self.repo / ".git" / "index.lock").write_text("")
        result = self.publish()
        self.assertEqual(result["status"], "failed")
        self.assertIn("index.lock", result["reason"])

    def test_command_line(self):
        out = subprocess.run([str(SCRIPT), "--networks-dir", str(self.repo), "--network", "home", "--host", "openbao",
                              "--secrets-dir", str(self.secrets)], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(out.stdout)["status"], "committed")


NETWORK = "publishtest"
SECRETS = ROOT / "secrets" / NETWORK


@unittest.skipUnless(ANSIBLE_PLAYBOOK.exists(), "needs .venv with Ansible")
@unittest.skipIf(SECRETS.exists(), f"{SECRETS} exists; not touching it")
class TestTask(Case):
    """roles/openbao/tasks/publish.yml, as configure.yml runs it."""

    def test_task(self):
        SECRETS.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, SECRETS)
        for name in PUBLIC + SECRET:
            (SECRETS / name).write_text(f"{name}\n")
        play = self.dir / "play.yaml"
        play.write_text(f"""
- hosts: localhost
  gather_facts: false
  vars:
    vm: {{name: openbao, network: {{name: {NETWORK}}}}}
  tasks:
    - {{ansible.builtin.include_role: {{name: openbao, tasks_from: publish}}}}
""")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ANSIBLE_", "NIXLAB_"))}
        env.update(ANSIBLE_NOCOLOR="1", ANSIBLE_CONFIG=str(ROOT / "ansible.cfg"))

        def run():
            return subprocess.run([str(ANSIBLE_PLAYBOOK), str(play), "-e",
                                   json.dumps({"network_config_dir_used": str(self.repo)})],
                                  cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)

        result = run()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertIn(f"Committed public/{NETWORK}/openbao-identity.json", result.stdout)
        self.assertEqual(sorted(self.committed()), [f"public/{NETWORK}/{n}" for n in PUBLIC])
        result = run()
        self.assertEqual(result.returncode, 0, result.stdout[-3000:])
        self.assertIn("are up to date", result.stdout)


if __name__ == "__main__":
    unittest.main()
