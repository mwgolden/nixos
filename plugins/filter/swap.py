"""What a deploy does about a host's swap (docs/plans/completed/SWAP.md, 3.3 and 3.4).

Used by roles/nixos_base/tasks/swap-before.yml and swap-after.yml, which read
the VM's state with roles/nixos_base/files/swap-state.sh, and by
tests/test_swap.py.

NixOS's mkswap-swapfile unit makes /swapfile at its size only when the file
is missing or a different size, never turns off a file in use, and isn't
restarted by a switch (restartIfChanged = false). zram-generator sets a
device's size when it starts. So a resize is the deploy's: turn the old
swap off before the switch, when what it holds fits in memory, and make or
reset it after.
"""

MIB = 1024 * 1024
# Left on the root disk beside a new or larger file, for the Nix store.
ROOT_SPARE_BYTES = 2 * 1024 * MIB
# Left in memory after swapoff has moved a device's pages back.
MEMORY_SPARE_BYTES = 256 * MIB
SWAP_FILE = "/swapfile"
ZRAM_DEVICE = "/dev/zram0"

def swap_state(text):
    """The VM's swap state from swap-state.sh's output: {active: {name:
    {size, used}} in bytes, file_bytes (None without /swapfile), mem_total,
    mem_available, root_avail (bytes), swappiness}."""
    sections, current = {}, None
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1], [])
        elif line and current is not None:
            current.append(line)
    active = {}
    for line in sections.get("swapon", []):
        parts = line.split()
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            active[parts[0]] = {"size": int(parts[1]), "used": int(parts[2])}
    meminfo = {}
    for line in sections.get("meminfo", []):
        key, _, rest = line.partition(":")
        value = rest.split()
        if value and value[0].isdigit():
            meminfo[key.strip()] = int(value[0]) * 1024
    file_lines = sections.get("file", [])
    root = sections.get("root", [])
    swappiness = sections.get("swappiness", [])
    return {"active": active,
            "file_bytes": int(file_lines[0]) if file_lines and file_lines[0].isdigit() else None,
            "mem_total": meminfo.get("MemTotal", 0), "mem_available": meminfo.get("MemAvailable", 0),
            "root_avail": int(root[0]) if root and root[0].isdigit() else 0,
            "swappiness": int(swappiness[0]) if swappiness and swappiness[0].isdigit() else None}


def _mib(n):
    return f"{n // MIB} MB"


def _zram_wanted_bytes(state, swap):
    """zram0's size as zram-generator makes it: size_mb, or the VM's memory
    when that is smaller (memoryPercent = 100)."""
    return min(swap["size_mb"] * MIB, (state["mem_total"] // MIB) * MIB)


def _zram_size_differs(state, swap):
    actual = state["active"][ZRAM_DEVICE]["size"]
    return abs(actual - _zram_wanted_bytes(state, swap)) > MIB


def swap_before(state, swap):
    """What to do before the switch: {problem ("" when it may go ahead),
    swapoff: [devices to turn off]}. swap is vm.swap ({} for none)."""
    kind = (swap or {}).get("kind")
    active = state["active"]
    off = []
    if SWAP_FILE in active and (kind != "file" or state["file_bytes"] != swap["size_mb"] * MIB):
        off.append(SWAP_FILE)
    if ZRAM_DEVICE in active and (kind != "zram" or _zram_size_differs(state, swap)):
        off.append(ZRAM_DEVICE)
    used = sum(active[d]["used"] for d in off)
    if off and used + MEMORY_SPARE_BYTES > state["mem_available"]:
        return {"problem": (f"turning off {', '.join(off)} would move {_mib(used)} back into memory, and only "
                            f"{_mib(state['mem_available'])} is available (with {_mib(MEMORY_SPARE_BYTES)} to "
                            "spare). The host wasn't switched, and its swap is as it was. Deploy again "
                            "when the host is quieter, or keep its swap: as it was."),
                "swapoff": []}
    if kind == "file":
        wanted = swap["size_mb"] * MIB
        current = state["file_bytes"] or 0
        if wanted != current and wanted - current + ROOT_SPARE_BYTES > state["root_avail"]:
            return {"problem": (f"a {_mib(wanted)} swap file needs {_mib(max(wanted - current, 0))} more on the "
                                f"root disk, with {_mib(ROOT_SPARE_BYTES)} to spare, and it has "
                                f"{_mib(state['root_avail'])} free. The host wasn't switched, and its swap "
                                "is as it was. Use a smaller size_mb, kind: zram, or a larger OS disk."),
                    "swapoff": []}
    return {"problem": "", "swapoff": off}


def swap_after(state, swap):
    """What to do after the switch: {commands: [argv, ...] to run in order,
    remove_file: delete /swapfile}. Makes the file when it is missing or a
    different size (mkswap-swapfile, a oneshot, runs again on start), resets
    zram0 when it is off or a different size, and turns each on."""
    kind = (swap or {}).get("kind")
    active = state["active"]
    commands = []
    if kind == "file":
        if state["file_bytes"] != swap["size_mb"] * MIB:
            commands += [["systemctl", "stop", "swapfile.swap"], ["systemctl", "start", "mkswap-swapfile.service"]]
        if commands or SWAP_FILE not in active:
            commands.append(["systemctl", "start", "swapfile.swap"])
    if kind == "zram" and (ZRAM_DEVICE not in active or _zram_size_differs(state, swap)):
        commands += [["systemctl", "stop", "dev-zram0.swap"],
                     ["systemctl", "restart", "systemd-zram-setup@zram0.service"],
                     ["systemctl", "start", "dev-zram0.swap"]]
    return {"commands": commands,
            "remove_file": kind != "file" and state["file_bytes"] is not None and SWAP_FILE not in active}


def swap_problems(state, swap):
    """What is wrong with the VM's swap after the deploy, as vm.swap says:
    [] when it is right."""
    kind = (swap or {}).get("kind")
    active = state["active"]
    problems = []
    if kind == "file":
        if state["file_bytes"] != swap["size_mb"] * MIB:
            problems.append(f"{SWAP_FILE} is {_mib(state['file_bytes'] or 0)}, not {swap['size_mb']} MB")
        if SWAP_FILE not in active:
            problems.append(f"{SWAP_FILE} isn't on (systemctl status swapfile.swap)")
    elif SWAP_FILE in active or state["file_bytes"] is not None:
        problems.append(f"{SWAP_FILE} is still there")
    if kind == "zram":
        if ZRAM_DEVICE not in active:
            problems.append(f"{ZRAM_DEVICE} isn't on (systemctl status systemd-zram-setup@zram0)")
        elif _zram_size_differs(state, swap):
            problems.append(f"{ZRAM_DEVICE} is {_mib(active[ZRAM_DEVICE]['size'])}, "
                            f"not {_mib(_zram_wanted_bytes(state, swap))}")
    elif ZRAM_DEVICE in active:
        problems.append(f"{ZRAM_DEVICE} is still on")
    wanted = (swap or {}).get("swappiness")
    if wanted is not None and state["swappiness"] != wanted:
        problems.append(f"vm.swappiness is {state['swappiness']}, not {wanted}")
    return problems


class FilterModule:
    def filters(self):
        return {"swap_state": swap_state, "swap_before": swap_before, "swap_after": swap_after,
                "swap_problems": swap_problems}
