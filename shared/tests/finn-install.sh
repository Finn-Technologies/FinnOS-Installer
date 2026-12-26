#!/bin/bash
# Stands in for /usr/local/bin/finn-install. Like FinnOS 0.0.3 it formats the
# root partition and installs GRUB, but it also breaks what it can reach.
set -euo pipefail
while [ $# -gt 0 ]; do
    case "$1" in
        --disk) disk="$2"; shift ;;
        --root-part) root="$2"; shift ;;
        --esp-part) esp="$2"; shift ;;
    esac
    shift
done
EFIVARS="$FINNOS_EFIVARS"
source "$(dirname "${BASH_SOURCE[0]}")/efibootmgr.lib"
mnt="$FINNOS_WORK/installer"
mkfs.ext4 -q "$root"
mkdir -p "$mnt"
mount "$root" "$mnt"
mkdir -p "$mnt/boot/efi" "$mnt/boot/grub" "$mnt/etc/default" "$mnt/etc/grub.d"
printf 'GRUB_TIMEOUT=1\nGRUB_TIMEOUT_STYLE=hidden\nGRUB_DISABLE_OS_PROBER=false\n' >"$mnt/etc/default/grub"
mount "$esp" "$mnt/boot/efi"
mkdir -p "$mnt/boot/efi/EFI/FinnOS"
echo grub >"$mnt/boot/efi/EFI/FinnOS/grubx64.efi"
add_entry 0003 FinnOS "HD(1,GPT,x)/FinnOS"
echo "0003,$(cat "$EFIVARS/order")" >"$EFIVARS/order"
if [ "$DAMAGE" != none ]; then
    echo overwritten >"$mnt/boot/efi/EFI/BOOT/BOOTX64.EFI"
    echo overwritten >"$mnt/boot/efi/vmlinuz"
    rm "$mnt/boot/efi/EFI/fedora/grub.cfg"
    mkdir "$mnt/boot/efi/EFI/extra"
    echo extra >"$mnt/boot/efi/EFI/extra/file"
    efibootmgr -q -b 0001 -B
    bios="$(lsblk -nrpo PATH,PARTTYPE "$disk" | awk 'tolower($2) ~ /^21686148/ { print $1 }')"
    dd if=/dev/zero of="$bios" bs=1k count=8 conv=notrunc,fsync status=none
    dd if=/dev/zero of="$disk" bs=440 count=1 conv=notrunc,fsync status=none
fi
umount -R "$mnt"
[ "$DAMAGE" != stop ] || exit 1
echo FINN_INSTALL_COMPLETE
