#!/bin/sh
# The VM's swap, for roles/nixos_base/tasks/swap-before.yml and
# swap-after.yml, read by the swap_state filter (plugins/filter/swap.py;
# docs/plans/completed/SWAP.md). Changes nothing.
echo '[swapon]'; swapon --show=NAME,SIZE,USED --bytes --noheadings --raw || true
echo '[file]'; stat -c %s /swapfile 2>/dev/null || true
echo '[meminfo]'; grep -E '^(MemTotal|MemAvailable):' /proc/meminfo
echo '[root]'; df -B1 --output=avail / | tail -n 1
echo '[swappiness]'; cat /proc/sys/vm/swappiness
