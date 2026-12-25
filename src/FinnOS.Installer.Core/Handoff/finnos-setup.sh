#!/bin/bash
# Runs once from the temporary setup partition, inside the FinnOS live system
# copied to RAM. Windows has already created the FinnOS partition, so nothing
# here edits the partition table. It formats exactly one partition, identified
# by GUID, and only after the disk matches what Windows recorded.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PLAN="$HERE/plan.conf"
WORK=/run/finnos-setup
LOG="$WORK/install.log"
INSTALLER="${FINNOS_INSTALLER:-/usr/local/bin/finn-install}"
SCREEN="${FINNOS_SCREEN:-/dev/tty1}"

declare -A PLAN_VALUE=()
RECORDED=()
DISK=""
ESP=""
ROOT=""
BOOT_ORDER=""
OLD_ENTRIES=""
ESP_MNT="$WORK/esp"
ESP_COPY="$WORK/esp-backup"

screen() { printf '%s\n' "$*" >"$SCREEN" 2>/dev/null || true; }
log() { printf '%s\n' "$*" >>"$LOG"; }

read_plan() {
    local key value
    while IFS='=' read -r key value; do
        value="${value%$'\r'}"
        case "$key" in
            ''|'#'*) ;;
            partition) RECORDED+=("$value") ;;
            version|disk|esp|root|setup) PLAN_VALUE[$key]="${value,,}" ;;
            *) fail "The setup plan contains an unknown field: $key" ;;
        esac
    done <"$PLAN"
    [ "${PLAN_VALUE[version]:-}" = 1 ] || fail "The setup plan has an unsupported version."
    for key in disk esp root setup; do
        [[ "${PLAN_VALUE[$key]:-}" =~ ^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$ ]] ||
            fail "The setup plan has no valid $key identifier."
    done
    [ "${#RECORDED[@]}" -ge 4 ] || fail "The setup plan does not list the Windows partitions."
}

# "<partuuid> <first byte> <size in bytes>" for every partition on the disk.
# The kernel reports START in 512-byte units on every disk.
current_layout() {
    lsblk -bnrpo TYPE,PARTUUID,START,SIZE "$DISK" |
        awk '$1 == "part" { printf "%s %.0f %.0f\n", tolower($2), $3 * 512, $4 }' | LC_ALL=C sort
}

recorded_layout() {
    printf '%s\n' "${RECORDED[@],,}" | LC_ALL=C sort
}

by_partuuid() {
    local -a found=()
    mapfile -t found < <(lsblk -nrpo PATH,PARTUUID | awk -v id="$1" 'tolower($2) == id { print $1 }')
    [ "${#found[@]}" = 1 ] || return 1
    printf '%s\n' "${found[0]}"
}

find_target() {
    local -a disks=()
    mapfile -t disks < <(lsblk -dnrpo PATH,PTUUID | awk -v id="${PLAN_VALUE[disk]}" 'tolower($2) == id { print $1 }')
    [ "${#disks[@]}" = 1 ] || fail "The disk chosen in Windows was not found."
    DISK="${disks[0]}"
    ESP="$(by_partuuid "${PLAN_VALUE[esp]}")" || fail "The Windows boot partition was not found."
    ROOT="$(by_partuuid "${PLAN_VALUE[root]}")" || fail "The partition made for FinnOS was not found."
    local part
    for part in "$ESP" "$ROOT"; do
        [ "$(lsblk -dnro PKNAME "$part")" = "$(basename "$DISK")" ] ||
            fail "$part is not on the disk chosen in Windows."
    done
    [ "$(recorded_layout)" = "$(current_layout)" ] ||
        fail "The disk changed after Windows prepared it. Nothing was written."
    # Windows leaves this partition unformatted. Any filesystem means it is
    # not the empty partition we were promised.
    local kind
    kind="$(blkid -p -s TYPE -o value "$ROOT" 2>/dev/null)"
    [ -z "$kind" ] || fail "The FinnOS partition already contains a $kind filesystem. Nothing was written."
}

backup_windows_boot() {
    mkdir -p "$ESP_MNT" "$ESP_COPY"
    mount -t vfat -o ro "$ESP" "$ESP_MNT" || fail "The Windows boot partition cannot be read."
    [ -s "$ESP_MNT/EFI/Microsoft/Boot/bootmgfw.efi" ] ||
        fail "Windows Boot Manager is missing from the boot partition."
    [ ! -e "$ESP_MNT/EFI/FinnOS" ] || fail "FinnOS boot files already exist on this PC."
    cp -r "$ESP_MNT/EFI/Microsoft" "$ESP_COPY/Microsoft" || fail "Windows boot files could not be backed up."
    [ ! -d "$ESP_MNT/EFI/Boot" ] || cp -r "$ESP_MNT/EFI/Boot" "$ESP_COPY/Boot" ||
        fail "Windows boot files could not be backed up."
    umount "$ESP_MNT" || fail "The Windows boot partition is busy."
}

# The bootloader step may only add EFI/FinnOS. Put back anything else it touched.
restore_windows_boot() {
    local name rc=0
    [ -d "$ESP_COPY/Microsoft" ] || return 0
    mount -t vfat "$ESP" "$ESP_MNT" || return 1
    for name in Microsoft Boot; do
        [ -d "$ESP_COPY/$name" ] || continue
        if ! diff -rq "$ESP_COPY/$name" "$ESP_MNT/EFI/$name" >>"$LOG" 2>&1; then
            log "restoring EFI/$name"
            cp -r "$ESP_COPY/$name/." "$ESP_MNT/EFI/$name/" &&
                diff -rq "$ESP_COPY/$name" "$ESP_MNT/EFI/$name" >>"$LOG" 2>&1 || rc=1
        fi
    done
    sync
    umount "$ESP_MNT" || rc=1
    return "$rc"
}

boot_order() { efibootmgr | sed -n 's/^BootOrder: //p'; }
# The one-time "FinnOS Setup" entry belongs to the Windows app, which removes it.
finnos_entries() {
    efibootmgr | grep -v ' FinnOS Setup' | sed -nE 's/^Boot([0-9A-Fa-f]{4})\*? FinnOS([[:space:]].*)?$/\1/p'
}

# A half-finished FinnOS must never come before Windows at startup.
restore_boot_order() {
    [ -n "$BOOT_ORDER" ] || return 0
    local entry
    for entry in $(finnos_entries); do
        case " $OLD_ENTRIES " in *" $entry "*) continue ;; esac
        efibootmgr -q -b "$entry" -B >>"$LOG" 2>&1
    done
    [ "$(boot_order)" = "$BOOT_ORDER" ] || efibootmgr -q -o "$BOOT_ORDER" >>"$LOG" 2>&1
}

# FinnOS hides its boot menu for one second. With two systems it has to be seen.
# FinnOS writes its own Windows entry, so the detected duplicates are turned off.
show_boot_menu() {
    local mnt="$WORK/root" rc=0
    mkdir -p "$mnt"
    mount "$ROOT" "$mnt" && mount -t vfat "$ESP" "$mnt/boot/efi" || return 1
    sed -i -e 's/^GRUB_TIMEOUT=.*/GRUB_TIMEOUT=10/' \
           -e 's/^GRUB_TIMEOUT_STYLE=.*/GRUB_TIMEOUT_STYLE=menu/' "$mnt/etc/default/grub" &&
        printf '\n%s\n' 'GRUB_DISABLE_OS_PROBER=true' 'export GRUB_DISABLE_BOOTNEXT=true' >>"$mnt/etc/default/grub" &&
        arch-chroot "$mnt" grub-mkconfig -o /boot/grub/grub.cfg >>"$LOG" 2>&1 &&
        grep -q 'menuentry "Windows Boot Manager"' "$mnt/boot/grub/grub.cfg" &&
        [ -s "$mnt/boot/efi/EFI/FinnOS/grubx64.efi" ] || rc=1
    umount "$mnt/boot/efi" && umount "$mnt" || rc=1
    return "$rc"
}

report() {
    local setup mnt="$WORK/setup" rc=0
    setup="$(by_partuuid "${PLAN_VALUE[setup]:-none}")" || return 1
    mkdir -p "$mnt"
    mount -t vfat "$setup" "$mnt" || return 1
    cp "$LOG" "$mnt/finnos-setup/install.log"
    printf 'status=%s\nmessage=%s\n' "$1" "$2" >"$mnt/finnos-setup/result.txt" || rc=1
    sync
    umount "$mnt" || rc=1
    return "$rc"
}

finish() {
    sleep "${FINNOS_REBOOT_DELAY:-$1}"
    [ "${FINNOS_NO_REBOOT:-0}" = 1 ] || systemctl reboot --force
}

fail() {
    log "FAILED: $1"
    restore_boot_order
    restore_windows_boot || log "Windows boot files could not be verified"
    report failed "$1"
    screen ""
    screen "  FinnOS was not installed."
    screen "  $1"
    screen ""
    screen "  Restarting into Windows in 30 seconds. Open FinnOS Installer there"
    screen "  to see what happened or to give the disk space back to Windows."
    finish 30
    exit 1
}

run_installer() {
    local line
    local -a args=(--disk "$DISK" --mode partition --root-part "$ROOT"
                   --esp-part "$ESP" --esp-action share-boot-efi
                   --firmware uefi --offline-only --yes)
    log "running: $INSTALLER ${args[*]}"
    "$INSTALLER" "${args[@]}" 2>&1 | while IFS= read -r line; do
        # The log is kept in Windows, where a FinnOS password does not belong.
        [[ "$line" =~ ^[[:space:]]*user[[:space:]].*password ]] && line="    user  finn   password  (removed)"
        log "$line"
        case "$line" in
            *'[0/8]'*) screen "  Checking the FinnOS image" ;;
            *'[3/8]'*) screen "  Preparing the FinnOS partition" ;;
            *'[5/8]'*) screen "  Copying FinnOS. This takes several minutes." ;;
            *'[7/8]'*) screen "  Setting up FinnOS and the boot menu" ;;
            *'[8/8]'*) screen "  Checking the installation" ;;
        esac
    done
    [ "${PIPESTATUS[0]}" = 0 ] && grep -q '^FINN_INSTALL_COMPLETE' "$LOG"
}

main() {
    mkdir -p "$WORK"
    : >"$LOG"
    [ "${FINNOS_SCREEN:-}" ] || chvt 1 2>/dev/null
    printf '\033[2J\033[H' >"$SCREEN" 2>/dev/null
    screen ""
    screen "  Installing FinnOS next to Windows"
    screen "  Keep the PC plugged in and switched on."
    screen ""
    read_plan
    find_target
    backup_windows_boot
    BOOT_ORDER="$(boot_order)"
    [ -n "$BOOT_ORDER" ] || fail "The firmware startup order cannot be read."
    OLD_ENTRIES="$(finnos_entries | tr '\n' ' ')"
    run_installer || fail "The FinnOS installer stopped before it finished."
    show_boot_menu || fail "The boot menu could not be set up."
    [ -n "$(finnos_entries)" ] || fail "The firmware did not accept the FinnOS startup entry."
    restore_windows_boot || fail "Windows boot files could not be verified."
    [ "$(recorded_layout)" = "$(current_layout)" ] || fail "The partition table changed unexpectedly."
    log "Windows boot files and partition table verified"
    screen ""
    if report success "FinnOS is installed."; then
        screen "  FinnOS is installed. Restarting."
        finish 5
    else
        screen "  FinnOS is installed, but this could not be saved for Windows."
        screen "  Restarting in 30 seconds. If FinnOS starts, open FinnOS Installer in"
        screen "  Windows and choose Keep FinnOS."
        finish 30
    fi
}

[ "${BASH_SOURCE[0]}" != "$0" ] || main
