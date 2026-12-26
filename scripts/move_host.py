"""Moves a host to another network in the network files: run through
scripts/move-host, which says how. Nothing is written when the move is
refused, blocked or the result wouldn't validate, nor with --dry-run.
"""

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.server import editor, move  # noqa: E402
from ui.server.networks import Networks  # noqa: E402

GROUPS = (("kept", "Kept"), ("changed", "Changed"), ("dropped", "Dropped"), ("offered", "Offered (pass --decline <id> to leave one out)"),
          ("login", "Logins"), ("check", "Check by hand"))


def report(result, out=None):
    out = out or sys.stdout
    plan = result["plan"]
    print(f"Moving {plan['host']} to {plan['dst']} as {plan['new_id']}, at {plan['ip']} ({plan['zone']}).", file=out)
    for message in plan["refused"]:
        print(f"Refused: {message}", file=out)
    for group, title in GROUPS:
        items = [c for c in plan["changes"] if c["group"] == group]
        if items:
            print(f"\n{title}:", file=out)
            for c in items:
                print(f"  {c['where']}: {c['text']}", file=out)
    for o in plan["offers"]:
        print(f"  offer {o['id']}: {'ticked' if o['ticked'] else 'declined'}", file=out)
    if result["app_settings"]:
        app = result["app_settings"]
        print(f"\nMoved: app-settings/{app['from']} to app-settings/{app['to']}", file=out)
    if result["layout"]:
        print(f"Dropped: its position in {result['layout']['network']}.layout.json", file=out)
    for message in plan["blockers"]:
        print(f"\nBlocked: {message}", file=out)
    for message in result["errors"]:
        print(f"\nError: {message}", file=out)
    for message in result["warnings"]:
        print(f"Warning: {message}", file=out)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="scripts/move-host", description="Move a host to another network file.")
    parser.add_argument("host", help="the host's ID, <network>.<host>")
    parser.add_argument("network", help="the network to move it to")
    parser.add_argument("--ip", help="its address there (default: a free one)")
    parser.add_argument("--zone", default="lan", choices=("lan", "dmz"))
    parser.add_argument("--gitea", help="for a runner: the gitea on the target it registers with")
    parser.add_argument("--decline", action="append", default=[], help="an offered rule's id to leave out")
    parser.add_argument("--dry-run", action="store_true", help="print the changes and diffs, write nothing")
    parser.add_argument("--networks", help="the network files' folder (default: networks/, or NIXLAB_NETWORKS_DIR)")
    args = parser.parse_args(argv)

    networks = Networks(ROOT, args.networks)
    try:
        result = move.move_texts(networks, args.host, args.network, args.ip, args.zone, args.gitea, args.decline)
    except move.MoveError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    report(result)
    if result["plan"]["refused"]:
        return 1
    if args.dry_run:
        for name, (old, new) in result["texts"].items():
            print("\n" + editor.diff(old, new, name, networks.label(name)), end="")
        print(f"\nThe commit message would be:\n\n{result['message']}")
        return 0 if result["valid"] else 1
    if not result["valid"]:
        print("\nNothing was written.", file=sys.stderr)
        return 1
    paths = move.write(networks, result)
    print(f"\nWrote {', '.join(paths)} in {networks.folder}. Commit them with:\n\n{result['message']}")
    print(f"then move the VM: ansible-playbook playbooks/move-host.yaml -e from={result['plan']['src']} "
          f"-e network={result['plan']['dst']} -e host={result['plan']['name']} "
          f"-e nixlab_lock_also={result['plan']['src']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
