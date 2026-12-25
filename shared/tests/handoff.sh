#!/bin/bash
# Checks the plan and firmware startup entries in finnos-setup.sh without root,
# disks or real firmware.
set -uo pipefail
TESTS="$(cd "$(dirname "$0")" && pwd)"
TEMP="$(mktemp -d)"
trap 'rm -rf "$TEMP"' EXIT
export FINNOS_WORK="$TEMP/work" FINNOS_EFIVARS="$TEMP/vars"
mkdir -p "$FINNOS_WORK" "$FINNOS_EFIVARS"
source "$TESTS/../finnos-setup.sh"
source "$TESTS/efibootmgr.sh"

expect() { [ "$2" = "$3" ] || { printf 'FAILED %s: expected "%s", got "%s"\n' "$1" "$2" "$3"; exit 1; }; }
fail() { printf '%s\n' "$1"; exit 9; }

A=11111111-1111-1111-1111-111111111111
B=22222222-2222-2222-2222-222222222222
C=33333333-3333-3333-3333-333333333333
D=44444444-4444-4444-4444-444444444444

# --- plan.conf ---
PLAN="$TEMP/plan.conf"
plan() { printf 'version=1\ndisk=%s\nesp=%s\nroot=%s\nsetup=%s\n' "$D" "$A" "$B" "$C"; }
partitions() { printf 'partition=%s 1048576 1048576\n' "$A" "$B" "$C"; }
refused() { expect "$1 is refused" 9 "$( (read_plan >/dev/null); echo $?)"; }

{ plan; partitions; } | sed 's/=.*/\U&\r/' >"$PLAN"
expect "a plan with three partitions" "$B" "$(read_plan; printf '%s' "${PLAN_VALUE[root]}")"
{ plan; partitions; echo "format=everything"; } >"$PLAN"; refused "an unknown field"
{ plan; partitions; } | sed 's/version=1/version=2/' >"$PLAN"; refused "another version"
{ plan; partitions | head -2; } >"$PLAN"; refused "a plan that does not list the setup partition"
{ plan; partitions; partitions | head -1; } >"$PLAN"; refused "a partition listed twice"
{ plan | sed "s/^root=.*/root=$A/"; partitions; } >"$PLAN"; refused "one partition with two purposes"

# --- startup entries ---
S='\'
add_entry 0000 "Windows Boot Manager" "HD(1,GPT,$A,0x800,0x32000)/${S}EFI${S}Microsoft${S}Boot${S}bootmgfw.efi57494e444f5753000100"
add_entry 0001 "FinnOS Backup" "HD(1,GPT,$B,0x800,0x32000)/File(${S}EFI${S}FinnOS${S}grubx64.efi)"
add_entry 0002 "UEFI PXE Network" "PciRoot(0x0)/Pci(0x3,0x0)/MAC(525400123456,1)"
add_entry 0004 "Fedora" "HD(1,GPT,${A^^},0x800,0x32000)/${S}EFI${S}fedora${S}shimx64.efi"
add_entry 1FFF "FinnOS Setup" "HD(5,GPT,$C,0x800,0x600000)/${S}EFI${S}BOOT${S}BOOTX64.EFI"
echo 0004,0000,0002,0001 >"$EFIVARS/order"

expect "FinnOS entries" 0001 "$(finnos_entries)"
backup_firmware
expect "entries in startup order" "0004 Fedora $A /EFI/fedora/shimx64.efi
0000 Windows Boot Manager $A /EFI/Microsoft/Boot/bootmgfw.efi
0001 FinnOS Backup $B /EFI/FinnOS/grubx64.efi
1FFF FinnOS Setup $C /EFI/BOOT/BOOTX64.EFI" "$(startup_entries | tr '\t' ' ')"

all_vars() { (cd "$EFIVARS" && grep -r . . | LC_ALL=C sort); }
before="$(all_vars)"

# grub-install removes entries named FinnOS and gives a free number to its own.
install_grub() {
    efibootmgr -q -b 0001 -B
    efibootmgr -q -b 1FFF -B
    add_entry "$1" FinnOS "HD(1,GPT,$A,0x800,0x32000)/${S}EFI${S}FinnOS${S}grubx64.efi"
    echo "$1,0004,0000,0002" >"$EFIVARS/order"
}

install_grub 0001
restore_firmware drop
expect "a failed setup leaves the firmware as it was" "$before" "$(all_vars)"

for number in 0001 0003; do
    install_grub "$number"
    restore_firmware keep || { echo "FAILED to keep FinnOS as $number"; exit 1; }
    expect "FinnOS starts first, then the old order" 0003,0004,0000,0002,0001 "$(boot_order)"
    expect "the new entry is complete" FinnOS "$(cut -f1 "$(var_path 0003)")"
    for old in 0000 0001 0002 0004 1FFF; do
        entry_unchanged "$old" || { echo "FAILED entry $old was not preserved"; exit 1; }
    done
    restore_firmware drop
    expect "undone" "$before" "$(all_vars)"
done
if restore_firmware keep; then echo "FAILED a missing FinnOS entry was not noticed"; exit 1; fi

# --- result ---
by_partuuid() { return 1; }
if report success "done"; then echo "FAILED a lost result was not noticed"; exit 1; fi
echo "Handoff checks passed"
