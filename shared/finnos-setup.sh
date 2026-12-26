#!/bin/bash
# Runs once from the temporary setup partition, inside the FinnOS live system
# copied to RAM. An installer app has already created the FinnOS partition, so
# nothing here edits the partition table. It formats exactly one partition,
# identified by GUID, and only after the disk matches what the app recorded.
# The contract with the apps is described in docs/handoff.md.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
PLAN="$HERE/plan.conf"
WORK="${FINNOS_WORK:-/run/finnos-setup}"
LOG="$WORK/install.log"
INSTALLER="${FINNOS_INSTALLER:-/usr/local/bin/finn-install}"
SCREEN="${FINNOS_SCREEN:-/dev/tty1}"
EFIVARS="${FINNOS_EFIVARS:-/sys/firmware/efi/efivars}"
EFI_GLOBAL=8be4df61-93ca-11d2-aa0d-00e098032b8c

ESP_TYPE=c12a7328-f81f-11d2-ba4b-00a0c93ec93b
LINUX_TYPE=0fc63daf-8483-4772-8e79-3d69d8477de4
BIOS_BOOT_TYPE=21686148-6449-6e6f-744e-656564454649
APFS_TYPE=7c3457ef-0000-11aa-aa11-00306543ecac

declare -A PLAN_VALUE=()
RECORDED=()
DISK=""
ESP=""
ROOT=""
BOOT_ORDER=""
WARNING=""
HAS_WINDOWS=0
# One "<title><tab><filesystem UUID><tab><loader path><tab><partition GUID>" per
# system that is started through its own boot loader.
SYSTEMS=()
BIOS_PARTS=()
ESP_MNT="$WORK/esp"
ESP_COPY="$WORK/esp-backup"
VARS_COPY="$WORK/firmware-backup"
BIOS_COPY="$WORK/bios-backup"
KNOWN_UUIDS="$WORK/known-uuids"

screen() { printf '%s\n' "$*" >"$SCREEN" 2>/dev/null || true; }
log() { printf '%s\n' "$*" >>"$LOG"; }

read_plan() {
    local key value id
    while IFS='=' read -r key value; do
        value="${value%$'\r'}"
        case "$key" in
            ''|'#'*) ;;
            partition) RECORDED+=("${value,,}") ;;
            version|disk|esp|root|setup) PLAN_VALUE[$key]="${value,,}" ;;
            *) fail "The setup plan contains an unknown field: $key" ;;
        esac
    done <"$PLAN"
    [ "${PLAN_VALUE[version]:-}" = 1 ] || fail "The setup plan has an unsupported version."
    for key in disk esp root setup; do
        [[ "${PLAN_VALUE[$key]:-}" =~ ^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$ ]] ||
            fail "The setup plan has no valid $key identifier."
    done
    for key in esp root setup; do
        id="${PLAN_VALUE[$key]}"
        [ "$(printf '%s\n' "${RECORDED[@]}" | grep -c "^$id ")" = 1 ] ||
            fail "The setup plan does not list the $key partition exactly once."
    done
    [ "$(printf '%s\n' "${PLAN_VALUE[esp]}" "${PLAN_VALUE[root]}" "${PLAN_VALUE[setup]}" | sort -u | wc -l)" = 3 ] ||
        fail "The setup plan uses one partition for two purposes."
}

# "<partuuid> <first byte> <size in bytes>" for every partition on the disk.
# The kernel reports START in 512-byte units on every disk.
current_layout() {
    lsblk -bnrpo TYPE,PARTUUID,START,SIZE "$DISK" |
        awk '$1 == "part" { printf "%s %.0f %.0f\n", tolower($2), $3 * 512, $4 }' | LC_ALL=C sort
}

recorded_layout() {
    printf '%s\n' "${RECORDED[@]}" | LC_ALL=C sort
}

by_partuuid() {
    local -a found=()
    mapfile -t found < <(lsblk -nrpo PATH,PARTUUID | awk -v id="$1" 'tolower($2) == id { print $1 }' | sort -u)
    [ "${#found[@]}" = 1 ] || return 1
    printf '%s\n' "${found[0]}"
}

part_type() { lsblk -dnro PARTTYPE "$1" | tr '[:upper:]' '[:lower:]'; }

find_target() {
    local -a disks=()
    mapfile -t disks < <(lsblk -dnrpo PATH,PTUUID | awk -v id="${PLAN_VALUE[disk]}" 'tolower($2) == id { print $1 }')
    [ "${#disks[@]}" = 1 ] || fail "The disk chosen for FinnOS was not found."
    DISK="${disks[0]}"
    [ "$(lsblk -dnro PTTYPE "$DISK")" = gpt ] || fail "The disk chosen for FinnOS does not use GPT."
    ESP="$(by_partuuid "${PLAN_VALUE[esp]}")" || fail "The boot partition was not found."
    ROOT="$(by_partuuid "${PLAN_VALUE[root]}")" || fail "The partition made for FinnOS was not found."
    local part kind rc
    for part in "$ESP" "$ROOT"; do
        [ "$(lsblk -dnro PKNAME "$part")" = "$(basename "$DISK")" ] ||
            fail "$part is not on the disk chosen for FinnOS."
    done
    [ "$(part_type "$ESP")" = "$ESP_TYPE" ] || fail "$ESP is not an EFI system partition. Nothing was written."
    [ "$(part_type "$ROOT")" = "$LINUX_TYPE" ] ||
        fail "The FinnOS partition does not have the expected type. Nothing was written."
    [ "$(recorded_layout)" = "$(current_layout)" ] ||
        fail "The disk changed after it was prepared. Nothing was written."
    # The app leaves this partition empty. Any signature means it is not the
    # partition we were promised, and an unclear answer counts as one.
    kind="$(blkid -p -s TYPE -s PTTYPE -o value "$ROOT" 2>/dev/null)"
    rc=$?
    [ "$rc" != 8 ] || kind=unknown
    [ -z "$kind" ] || fail "The FinnOS partition is not empty (${kind//$'\n'/, }). Nothing was written."
}

# Everything except the partitions setup needs becomes read-only for the kernel,
# so not even a journal replay can change another system.
protect_partitions() {
    local part setup keep
    setup="$(by_partuuid "${PLAN_VALUE[setup]}")" || fail "The setup partition was not found."
    keep=" $ESP $ROOT $setup ${BIOS_PARTS[*]} "
    while read -r part; do
        case "$keep" in *" $part "*) continue ;; esac
        blockdev --setro "$part" || fail "$part could not be protected."
        log "read-only: $part"
    done < <(lsblk -nrpo TYPE,PATH | awk '$1 == "part" { print $2 }' | sort -u)
}

# --- Boot files -------------------------------------------------------------

backup_boot_files() {
    local need free
    mkdir -p "$ESP_MNT" "$ESP_COPY"
    mount -t vfat -o ro "$ESP" "$ESP_MNT" || fail "The boot partition cannot be read."
    # A Mac starts macOS from its APFS container and can leave this partition empty.
    [ -n "$(find "$ESP_MNT/EFI" -iname '*.efi' -print -quit 2>/dev/null)" ] ||
        grep -qixF "$APFS_TYPE" <(lsblk -nro PARTTYPE "$DISK") ||
        fail "The boot partition has no startup files of another system. Nothing was written."
    [ ! -e "$ESP_MNT/EFI/FinnOS" ] || fail "FinnOS boot files already exist on this PC."
    # Some Linux systems keep their kernels here, so this can be hundreds of megabytes.
    need="$(du -sm --apparent-size "$ESP_MNT" | cut -f1)"
    free="$(awk '/^MemAvailable:/ { print int($2 / 1024) }' /proc/meminfo)"
    [ "$free" -ge $((need + need / 4 + 768)) ] ||
        fail "This PC does not have enough memory to back up its $need MB of startup files. Nothing was written."
    mount -t tmpfs -o "size=$((need + need / 4 + 64))M,mode=0700" tmpfs "$ESP_COPY" ||
        fail "The boot partition could not be backed up. Nothing was written."
    cp -r --preserve=timestamps "$ESP_MNT/." "$ESP_COPY/" && boot_files_match ||
        fail "The boot partition could not be backed up. Nothing was written."
    # On a Mac this folder can be missing. FinnOS adds it for its own files.
    [ -e "$ESP_MNT/EFI" ] || mkdir "$ESP_COPY/EFI"
    log "backed up the boot partition: $(find "$ESP_COPY" -type f | wc -l) files, $need MB"
    find_systems
    umount "$ESP_MNT" || fail "The boot partition is busy."
}

# Setup may only add EFI/FinnOS. Everything else has to stay byte for byte.
boot_files_match() {
    local changes rc
    changes="$(LC_ALL=C diff -rq "$ESP_COPY" "$ESP_MNT" 2>&1)"
    rc=$?
    changes="$(grep -vxiF "Only in $ESP_MNT/EFI: FinnOS" <<<"$changes")"
    if [ -n "$(find "$ESP_COPY/EFI" -maxdepth 0 -empty 2>/dev/null)" ]; then
        changes="$(grep -vxF "Only in $ESP_COPY: EFI" <<<"$changes")"
    fi
    [ -z "$changes" ] || log "$changes"
    [ "$rc" -le 1 ] && [ -z "$changes" ]
}

restore_boot_files() {
    local path rc=0
    mountpoint -q "$ESP_COPY" || return 0
    mount -t vfat "$ESP" "$ESP_MNT" || return 1
    if ! boot_files_match; then
        log "restoring the boot partition"
        # Added files go first. FAT ignores case, so a later pass could mistake a restored file for one.
        while IFS= read -r -d '' path; do
            [ -e "$ESP_COPY/$path" ] || rm -df -- "$ESP_MNT/$path" || rc=1
        done < <(cd "$ESP_MNT" && find . -mindepth 1 -depth -not -ipath './EFI/FinnOS' -not -ipath './EFI/FinnOS/*' -print0)
        while IFS= read -r -d '' path; do
            cmp -s "$ESP_COPY/$path" "$ESP_MNT/$path" && continue
            mkdir -p "$(dirname "$ESP_MNT/$path")" &&
                cp --preserve=timestamps "$ESP_COPY/$path" "$ESP_MNT/$path" || rc=1
        done < <(cd "$ESP_COPY" && find . -type f -print0)
        sync
        boot_files_match || rc=1
    fi
    umount "$ESP_MNT" || rc=1
    return "$rc"
}

# FinnOS 0.0.3 also tries to install BIOS boot code. A Linux system on this disk
# may rely on what is there, although this PC starts with UEFI.
backup_bios_boot() {
    local part
    mkdir -p "$BIOS_COPY"
    dd if="$DISK" of="$BIOS_COPY/mbr" bs=440 count=1 status=none || fail "The disk could not be read."
    mapfile -t BIOS_PARTS < <(lsblk -nrpo PATH,PARTTYPE "$DISK" | awk -v t="$BIOS_BOOT_TYPE" 'tolower($2) == t { print $1 }')
    for part in "${BIOS_PARTS[@]}"; do
        cp "$part" "$BIOS_COPY/$(basename "$part")" || fail "$part could not be backed up. Nothing was written."
    done
}

restore_bios_boot() {
    local part rc=0
    [ -s "$BIOS_COPY/mbr" ] || return 0
    if ! cmp -s -n 440 "$BIOS_COPY/mbr" "$DISK"; then
        log "restoring the BIOS boot code"
        dd if="$BIOS_COPY/mbr" of="$DISK" bs=440 count=1 conv=notrunc,fsync status=none &&
            cmp -s -n 440 "$BIOS_COPY/mbr" "$DISK" || rc=1
    fi
    for part in "${BIOS_PARTS[@]}"; do
        cmp -s "$BIOS_COPY/$(basename "$part")" "$part" && continue
        log "restoring $part"
        dd if="$BIOS_COPY/$(basename "$part")" of="$part" bs=1M conv=notrunc,fsync status=none &&
            cmp -s "$BIOS_COPY/$(basename "$part")" "$part" || rc=1
    done
    # Writing to the disk makes udev read it again. Its partitions can be gone until then.
    udevadm settle --timeout=30 >>"$LOG" 2>&1
    return "$rc"
}

# --- Firmware startup entries -----------------------------------------------

boot_order() { efibootmgr | sed -n 's/^BootOrder: //p'; }
# The one-time "FinnOS Setup" entry belongs to the installer app, which removes it.
finnos_entries() {
    efibootmgr | grep -v ' FinnOS Setup' | sed -nE 's/^Boot([0-9A-Fa-f]{4})\*? FinnOS([[:space:]].*)?$/\1/p'
}

var_path() { printf '%s/Boot%s-%s\n' "$EFIVARS" "$1" "$EFI_GLOBAL"; }
entry_unchanged() { cmp -s "$VARS_COPY/$1" "$(var_path "$1")"; }
# The firmware takes a variable only as one single write.
write_entry() { dd if="$1" of="$(var_path "$2")" bs=1M conv=notrunc status=none 2>>"$LOG"; }

backup_firmware() {
    local file number
    BOOT_ORDER="$(boot_order)"
    [ -n "$BOOT_ORDER" ] || fail "The firmware startup order cannot be read. Nothing was written."
    mkdir -p "$VARS_COPY"
    for file in "$EFIVARS"/Boot[0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f][0-9A-Fa-f]-"$EFI_GLOBAL"; do
        [ -e "$file" ] || continue
        number="$(basename "$file")"
        number="${number:4:4}"
        cat "$file" >"$VARS_COPY/$number" && entry_unchanged "$number" ||
            fail "The firmware startup entries could not be backed up. Nothing was written."
    done
    [ -n "$(ls "$VARS_COPY")" ] || fail "The firmware startup entries could not be read. Nothing was written."
    log "startup order before: $BOOT_ORDER"
}

# grub-install deletes every entry with FinnOS in its name, and may give a freed
# number to its own. With "keep" the new FinnOS entry stays, in front of the old
# order. Otherwise it goes, so a half-finished FinnOS never starts first.
restore_firmware() {
    local entry file number new="" order rc=0
    [ -n "$BOOT_ORDER" ] || return 0
    for entry in $(finnos_entries); do
        entry_unchanged "$entry" && continue
        cat "$(var_path "$entry")" >"$WORK/new-entry" 2>/dev/null
        new="$entry"
        [ "$1" = keep ] && [ ! -e "$VARS_COPY/$entry" ] || efibootmgr -q -b "$entry" -B >>"$LOG" 2>&1
    done
    for file in "$VARS_COPY"/*; do
        number="$(basename "$file")"
        entry_unchanged "$number" && continue
        log "restoring startup entry $number"
        write_entry "$file" "$number" && entry_unchanged "$number" || rc=1
    done
    order="$BOOT_ORDER"
    if [ "$1" = keep ]; then
        [ -n "$new" ] || return 1
        if [ -e "$VARS_COPY/$new" ]; then
            for number in {0..255}; do
                new="$(printf '%04X' "$number")"
                [ -e "$(var_path "$new")" ] || break
            done
            write_entry "$WORK/new-entry" "$new" && cmp -s "$WORK/new-entry" "$(var_path "$new")" || return 1
        fi
        order="$new$(tr ',' '\n' <<<"$BOOT_ORDER" | awk -v new="$new" 'toupper($1) != toupper(new) { printf ",%s", $1 }')"
    fi
    [ "$(boot_order)" = "$order" ] || efibootmgr -q -o "$order" >>"$LOG" 2>&1
    [ "$(boot_order)" = "$order" ] || rc=1
    log "startup order now: $(boot_order)"
    return "$rc"
}

# --- Other systems ----------------------------------------------------------

# "<number><tab><name><tab><partition GUID><tab><loader path>" for each startup
# entry that names a file on a GPT partition, in startup order.
startup_entries() {
    efibootmgr | tr '\\' '/' |
        sed -nE 's/^Boot([0-9A-Fa-f]{4})\*? ([^\t]*)\tHD\([0-9]+,GPT,([0-9A-Fa-f-]{36}),[^)]*\)\/(File\()?(\/.*)$/\1\t\2\t\3\t\5/p' |
        awk -F '\t' -v OFS='\t' -v order="$BOOT_ORDER" '
            # Optional data can follow the path without a separator.
            (end = index(tolower($4), ".efi")) {
                line[toupper($1)] = $1 OFS $2 OFS tolower($3) OFS substr($4, 1, end + 3)
                seen[++count] = toupper($1)
            }
            END {
                n = split(toupper(order), first, ",")
                for (i = 1; i <= n; i++) if (first[i] in line) { print line[first[i]]; delete line[first[i]] }
                for (i = 1; i <= count; i++) if (seen[i] in line) print line[seen[i]]
            }'
}

has_system() { # <partition GUID> <folder>
    local title uuid path id
    for title in "${SYSTEMS[@]}"; do
        IFS=$'\t' read -r title uuid path id <<<"$title"
        [ "$id" = "$1" ] && [ "$(dirname "${path,,}")" = "${2,,}" ] && return 0
    done
    return 1
}

add_system() { # <title> <device> <mount point> <partition GUID> <loader path>
    local title uuid
    title="$(printf '%s' "$1" | LC_ALL=C tr -cd 'A-Za-z0-9 ._()+/-')"
    [ -n "$title" ] || title="Other system"
    if [[ "$5" =~ [^A-Za-z0-9\ ._()+/-] ]]; then
        log "not added, unsupported loader path: $title $5"
        warn "$title is not in the FinnOS boot menu. Use the boot menu of this PC to start it."
        return
    fi
    if [ "$title" = "Windows Boot Manager" ] || printf '%s\n' "${SYSTEMS[@]%%$'\t'*}" | grep -qxF "$title"; then
        title="$title ($(basename "$2"))"
    fi
    uuid="$(blkid -p -s UUID -o value "$2")"
    if [ -z "$uuid" ] || [ "$(lsblk -nro PATH,UUID | sort -u | awk -v id="$uuid" '$2 == id' | wc -l)" != 1 ]; then
        log "not added, no unique identifier: $title on $2"
        warn "$title is not in the FinnOS boot menu. Use the boot menu of this PC to start it."
        return
    fi
    SYSTEMS+=("$title"$'\t'"$uuid"$'\t'"$5"$'\t'"$4")
    log "found $title: $2 $5"
    # These identify the systems this loader starts, so os-prober does not add them again.
    # GRUB names a partition on its own disk by number instead, as (,gpt5).
    local number part disk
    local -a places=("$3$(dirname "$5")")
    case "${5,,}" in *systemd-boot*|*/boot/bootx64.efi) places+=("$3/loader" "$3/EFI/Linux") ;; esac
    grep -rhoaiE '[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}' "${places[@]}" 2>/dev/null |
        tr '[:upper:]' '[:lower:]' | sort -u >>"$KNOWN_UUIDS"
    disk="$(lsblk -dnro PKNAME "$2")"
    for number in $(grep -rhoaE '\(,gpt[0-9]+\)' "${places[0]}" 2>/dev/null | tr -cd '0-9\n' | sort -u); do
        for part in "/sys/class/block/$disk/$disk"*/partition; do
            [ "$(cat "$part" 2>/dev/null)" != "$number" ] ||
                lsblk -dnro PARTUUID "/dev/$(basename "$(dirname "$part")")" >>"$KNOWN_UUIDS"
        done
    done
}

warn() { WARNING="${WARNING:+$WARNING }$1"; }

is_windows_loader() { LC_ALL=C grep -qaP 'b\x00o\x00o\x00t\x00m\x00g' "$1"; }

# The removable-media path usually holds a copy of a loader that is listed already.
add_fallback() { # <title> <device> <mount point> <partition GUID>
    local entry title uuid path id file
    file="$(find "$3" -mindepth 3 -maxdepth 3 -ipath "$3/EFI/BOOT/BOOTX64.EFI" -size +0 -print -quit 2>/dev/null)"
    [ -n "$file" ] || return 0
    is_windows_loader "$file" && return 0
    for entry in "${SYSTEMS[@]}"; do
        IFS=$'\t' read -r title uuid path id <<<"$entry"
        [ "$id" = "$4" ] && cmp -s "$3$path" "$file" && return 0
    done
    add_system "$1" "$2" "$3" "$4" "${file#"$3"}"
}

# Lists every system with its own boot loader: first the ones this PC's firmware
# knows, then folders on the boot partition that it does not.
find_systems() {
    local number name id path part dir folder file loader other="$WORK/other"
    mkdir -p "$other"
    : >"$KNOWN_UUIDS"
    [ ! -s "$ESP_MNT/EFI/Microsoft/Boot/bootmgfw.efi" ] || HAS_WINDOWS=1
    while IFS=$'\t' read -r number name id path; do
        if [ "$name" = "FinnOS Setup" ] || [ "$id" = "${PLAN_VALUE[setup]}" ]; then continue; fi
        # FinnOS adds this one itself.
        if [ "$id" = "${PLAN_VALUE[esp]}" ] && [ "${path,,}" = /efi/microsoft/boot/bootmgfw.efi ]; then continue; fi
        if ! part="$(by_partuuid "$id")"; then
            log "startup entry $number ($name) is for a partition that is not connected"
            continue
        fi
        dir="$ESP_MNT"
        if [ "$part" != "$ESP" ]; then
            dir="$other"
            mount -o ro "$part" "$other" 2>>"$LOG" || { log "startup entry $number ($name): $part cannot be read"; continue; }
        fi
        if [ ! -s "$dir$path" ]; then
            log "startup entry $number ($name) points to a missing file"
        elif [ "${path,,}" = /efi/boot/bootx64.efi ]; then
            [ "$part" = "$ESP" ] || add_fallback "$name" "$part" "$dir" "$id"
        elif ! has_system "$id" "$(dirname "$path")"; then
            add_system "$name" "$part" "$dir" "$id" "$path"
        fi
        [ "$part" = "$ESP" ] || umount "$other" || fail "$part is busy. Nothing was written."
    done < <(startup_entries)
    id="${PLAN_VALUE[esp]}"
    for folder in "$ESP_MNT"/EFI/*/; do
        [ -d "$folder" ] || continue
        folder="${folder%/}"
        name="$(basename "$folder")"
        case "${name,,}" in boot|microsoft|finnos) continue ;; esac
        has_system "$id" "${folder#"$ESP_MNT"}" && continue
        for loader in shimx64.efi grubx64.efi systemd-bootx64.efi refind_x64.efi limine_x64.efi limine.efi; do
            file="$(find "$folder" -maxdepth 1 -iname "$loader" -size +0 -print -quit)"
            [ -z "$file" ] || break
        done
        if [ -n "$file" ]; then
            [ "${name,,}" != systemd ] || name="Linux Boot Manager"
            add_system "$name" "$ESP" "$ESP_MNT" "$id" "${file#"$ESP_MNT"}"
        else
            log "EFI/$name has no boot loader that setup knows"
        fi
    done
    add_fallback "Default startup file" "$ESP" "$ESP_MNT" "$id"
    if grep -qixF "$APFS_TYPE" <(lsblk -nro PARTTYPE); then
        warn "macOS is not in the FinnOS boot menu. Hold Option while the Mac starts to choose it."
    fi
}

custom_menu() {
    local entry title uuid path id
    printf '%s\n' '#!/bin/sh' 'exec tail -n +3 $0'
    for entry in "${SYSTEMS[@]}"; do
        IFS=$'\t' read -r title uuid path id <<<"$entry"
        printf 'menuentry "%s" {\n    insmod part_gpt\n    insmod fat\n    search --no-floppy --fs-uuid --set=root %s\n    chainloader "%s"\n}\n' \
            "$title" "$uuid" "$path"
    done
}

is_known() { # <device>...
    local device id
    for device in "$@"; do
        for id in $(blkid -p -s UUID -o value "$device") $(lsblk -dnro PARTUUID "$device"); do
            grep -qixF "$id" "$KNOWN_UUIDS" && return 0
        done
    done
    return 1
}

# Prints what os-prober should leave out because the menu has it already.
# Linux systems without their own entry stay in, so none is lost.
skip_list() { # <FinnOS root>
    local line device kind
    local -a boot found
    # os-prober has to end first. It cannot run twice at the same time.
    mapfile -t found < <(arch-chroot "$1" os-prober 2>>"$LOG")
    wait $!
    for line in "${found[@]}"; do
        log "os-prober: $line"
        device="${line%%:*}"
        kind="$(cut -d: -f4 <<<"$line")"
        case "$kind" in
            efi) printf '%s@%s ' "$(blkid -p -s UUID -o value "${device%%@*}")" "${device#*@}" ;;
            linux)
                mapfile -t boot < <(arch-chroot "$1" linux-boot-prober "$device" 2>>"$LOG" | cut -d: -f2 | grep '^/dev/' | sort -u)
                if is_known "$device" "${boot[@]}"; then printf '%s ' "$(blkid -p -s UUID -o value "$device")"; fi ;;
            # GRUB writes entries for macOS that cannot start it.
            chain|macosx) printf '%s ' "$(blkid -p -s UUID -o value "$device")" ;;
        esac
    done
}

# grub-install stores the partition number. That changes when the setup partition is
# removed in Windows, so the loader has to look for the file system instead.
find_finnos_by_uuid() { # <FinnOS root>
    local uuid loader="$1/boot/efi/EFI/FinnOS/grubx64.efi"
    uuid="$(blkid -p -s UUID -o value "$ROOT")"
    [ -n "$uuid" ] || return 1
    printf 'search.fs_uuid %s root\nset prefix=($root)/boot/grub\n' "$uuid" >"$1/boot/grub/finnos-loader.cfg" &&
        arch-chroot "$1" grub-mkimage -O x86_64-efi -c /boot/grub/finnos-loader.cfg -p /boot/grub \
            -o /boot/efi/EFI/FinnOS/grubx64.efi part_gpt ext2 fat search_fs_uuid >>"$LOG" 2>&1 &&
        grep -qaF "search.fs_uuid $uuid root" "$loader" && ! grep -qaE '\(,gpt[0-9]+\)' "$loader"
}

# FinnOS hides its boot menu for one second. With several systems it has to be seen.
show_boot_menu() {
    local mnt="$WORK/root" rc=0 skip entry
    mkdir -p "$mnt"
    mount "$ROOT" "$mnt" && mount -t vfat "$ESP" "$mnt/boot/efi" || return 1
    skip="$(skip_list "$mnt")"
    log "left out of os-prober: $skip"
    sed -i -e 's/^GRUB_TIMEOUT=.*/GRUB_TIMEOUT=10/' \
           -e 's/^GRUB_TIMEOUT_STYLE=.*/GRUB_TIMEOUT_STYLE=menu/' "$mnt/etc/default/grub" &&
        printf '\n%s\n' 'GRUB_DISABLE_OS_PROBER=false' "GRUB_OS_PROBER_SKIP_LIST=\"$skip\"" \
            'export GRUB_DISABLE_BOOTNEXT=true' >>"$mnt/etc/default/grub" &&
        custom_menu >"$mnt/etc/grub.d/41_finnos_systems" &&
        chmod 755 "$mnt/etc/grub.d/41_finnos_systems" &&
        arch-chroot "$mnt" grub-mkconfig -o /boot/grub/grub.cfg >>"$LOG" 2>&1 &&
        find_finnos_by_uuid "$mnt" || rc=1
    [ "$HAS_WINDOWS" = 0 ] || grep -q 'menuentry "Windows Boot Manager" ' "$mnt/boot/grub/grub.cfg" || rc=1
    for entry in "${SYSTEMS[@]%%$'\t'*}"; do
        grep -qF "menuentry \"$entry\" " "$mnt/boot/grub/grub.cfg" || rc=1
    done
    log "boot menu: $(sed -nE "s/^[[:space:]]*(menuentry|submenu) ['\"]([^'\"]*).*/[\2]/p" "$mnt/boot/grub/grub.cfg" | tr '\n' ' ')"
    umount "$mnt/boot/efi" && umount "$mnt" || rc=1
    return "$rc"
}

# --- Result -----------------------------------------------------------------

report() {
    local setup mnt="$WORK/setup" rc=0
    setup="$(by_partuuid "${PLAN_VALUE[setup]:-none}")" || return 1
    mkdir -p "$mnt"
    mount -t vfat "$setup" "$mnt" || return 1
    cp "$LOG" "$mnt/finnos-setup/install.log"
    {
        printf 'status=%s\nmessage=%s\n' "$1" "$2"
        [ -z "$WARNING" ] || [ "$1" != success ] || printf 'warning=%s\n' "$WARNING"
    } >"$mnt/finnos-setup/result.txt" || rc=1
    sync
    umount "$mnt" || rc=1
    return "$rc"
}

finish() {
    sleep "${FINNOS_REBOOT_DELAY:-$1}"
    [ "${FINNOS_NO_REBOOT:-0}" = 1 ] || systemctl reboot --force
}

# Puts back everything outside the FinnOS partition except EFI/FinnOS, which the
# app removes with Undo.
put_back() {
    umount -R /mnt 2>/dev/null
    umount -R "$WORK/root" 2>/dev/null
    umount "$WORK/other" 2>/dev/null
    umount "$ESP_MNT" 2>/dev/null
    restore_firmware drop || log "The firmware startup entries could not be verified"
    restore_boot_files || log "The boot partition could not be verified"
    restore_bios_boot || log "The BIOS boot code could not be verified"
}

fail() {
    log "FAILED: $1"
    put_back
    report failed "$1"
    screen ""
    screen "  FinnOS was not installed."
    screen "  $1"
    screen ""
    screen "  Restarting in 30 seconds. Open FinnOS Installer in the system you"
    screen "  started from to see what happened or to give the disk space back."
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
        # The log is kept for the installer app, where a FinnOS password does not belong.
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

# On a Mac the user starts setup by hand, so it can be started again by mistake.
# The first result stands. A second run would report a working FinnOS as failed.
already_ran() {
    grep -qE '^status=(success|failed)' "$HERE/result.txt" 2>/dev/null
}

main() {
    mkdir -p "$WORK"
    : >"$LOG"
    if [ -z "${FINNOS_SCREEN:-}" ]; then
        chvt 1 2>/dev/null
        # systemd would write its own status messages over ours.
        kill -s RTMIN+21 1 2>/dev/null
    fi
    printf '\033[2J\033[H' >"$SCREEN" 2>/dev/null
    screen ""
    if already_ran; then
        screen "  Setup has already run. Open FinnOS Installer in the system you"
        screen "  started from to continue. Restarting."
        finish 10
        exit 0
    fi
    screen "  Installing FinnOS next to your other systems"
    screen "  Keep the computer plugged in and switched on."
    screen ""
    read_plan
    find_target
    backup_firmware
    backup_boot_files
    backup_bios_boot
    protect_partitions
    run_installer || fail "The FinnOS installer stopped before it finished."
    restore_bios_boot || fail "The BIOS boot code could not be restored."
    # Reading the disk again also made its partitions writable.
    protect_partitions
    show_boot_menu || fail "The boot menu could not be set up."
    restore_boot_files || fail "The boot files of the other systems could not be verified."
    [ "$(recorded_layout)" = "$(current_layout)" ] || fail "The partition table changed unexpectedly."
    restore_firmware keep || fail "The firmware did not accept the FinnOS startup entry."
    log "boot files, startup entries and partition table verified"
    screen ""
    if report success "FinnOS is installed."; then
        screen "  FinnOS is installed. Restarting."
        finish 5
    else
        screen "  FinnOS is installed, but this could not be saved for the installer app."
        screen "  Restarting in 30 seconds. If FinnOS starts, open FinnOS Installer in the"
        screen "  system you started from and choose Keep FinnOS."
        finish 30
    fi
}

[ "${BASH_SOURCE[0]}" != "$0" ] || main
