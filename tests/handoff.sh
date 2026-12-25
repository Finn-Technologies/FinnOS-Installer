#!/bin/bash
# Checks how finnos-setup.sh cleans up firmware startup entries, without touching firmware.
set -uo pipefail
source "$(dirname "$0")/../src/FinnOS.Installer.Core/Handoff/finnos-setup.sh"

LOG=/dev/null
DELETED="$(mktemp)"
trap 'rm -f "$DELETED"' EXIT
ENTRIES=$'BootCurrent: 1FFF\nBootOrder: 0000,0003\nBoot0000* Windows Boot Manager\tHD(1)\nBoot0003* FinnOS\tHD(1)\nBoot1FFF* FinnOS Setup\tHD(5)'

efibootmgr() {
    case "$*" in
        '') printf '%s\n' "$ENTRIES" ;;
        '-q -b '*' -B') printf '%s\n' "$3" >>"$DELETED" ;;
        '-q -o '*) ORDER="$3" ;;
    esac
}

expect() { [ "$2" = "$3" ] || { printf 'FAILED %s: expected "%s", got "%s"\n' "$1" "$2" "$3"; exit 1; }; }

expect "entries" 0003 "$(finnos_entries)"
OLD_ENTRIES="$(finnos_entries | tr '\n' ' ')"
BOOT_ORDER=0000,0003
ENTRIES="${ENTRIES/0000,0003/0004,0000,0003}"$'\nBoot0004* FinnOS\tHD(1)'
restore_boot_order
expect "only the new entry is removed" 0004 "$(cat "$DELETED")"
expect "startup order" 0000,0003 "$ORDER"

ENTRIES=$'BootOrder: 0000\nBoot0000* Windows Boot Manager\nBoot1FFF* FinnOS Setup'
expect "the setup entry does not count as installed" "" "$(finnos_entries)"

by_partuuid() { return 1; }
if report success done; then echo "FAILED a lost result was not noticed"; exit 1; fi
echo "Handoff checks passed"
