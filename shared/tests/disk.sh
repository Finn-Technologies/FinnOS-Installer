#!/bin/bash
# Runs finnos-setup.sh on a disk image that holds stand-ins for Windows and
# three Linux systems. The FinnOS installer is replaced by one that damages the
# other systems' startup files. Needs root, and only touches its own image.
set -uo pipefail
[ "$(id -u)" = 0 ] || { echo "Run this test as root." >&2; exit 1; }
TESTS="$(cd "$(dirname "$0")" && pwd)"
TEMP="$(mktemp -d)"
LOOP=""
clean_up() {
    umount -R "$TEMP"/*/* 2>/dev/null
    [ -z "$LOOP" ] || losetup -d "$LOOP"
    rm -rf --one-file-system "$TEMP"
}
trap clean_up EXIT
die() { echo "FAILED $1: $2"; cat "$TEMP/work/install.log" 2>/dev/null; exit 1; }

# Partition devices appear a moment after the disk does.
settle() {
    local number
    udevadm settle 2>/dev/null
    for number in $(sgdisk -p "$LOOP" | awk '$1 ~ /^[0-9]+$/ { print $1 }'); do
        for _ in {1..50}; do [ -b "${LOOP}p$number" ] && break; sleep 0.1; done
        [ -b "${LOOP}p$number" ] || die disk "${LOOP}p$number did not appear"
    done
}
guid() { sgdisk -i "$1" "$LOOP" | sed -n 's/^Partition unique GUID: //p'; }

EFI="$TEMP/mnt/EFI"
make_disk() {
    umount "$TEMP/work/esp-backup" 2>/dev/null
    [ -z "$LOOP" ] || losetup -d "$LOOP"
    rm -rf --one-file-system "${TEMP:?}"/*
    mkdir -p "$TEMP/mnt" "$TEMP/vars" "$TEMP/tool" "$TEMP/bin"
    truncate -s 800M "$TEMP/disk.img"
    sgdisk -n1:0:+64M -t1:ef00 -n2:0:+16M -t2:0c01 -n3:0:+100M -t3:0700 -n4:0:+1M -t4:ef02 \
        -n5:0:+100M -t5:8300 -n6:0:+100M -t6:8300 -n7:0:+64M -t7:0700 -n8:0:+200M -t8:8300 \
        -n9:0:+50M -t9:8300 "$TEMP/disk.img" >/dev/null
    LOOP="$(losetup -fP --show "$TEMP/disk.img")"
    settle
    mkfs.vfat -F32 "${LOOP}p1" >/dev/null 2>&1
    mkfs.vfat "${LOOP}p7" >/dev/null 2>&1
    for part in p2 p3 p4; do dd if=/dev/urandom of="$LOOP$part" bs=1M count=1 status=none; done
    mkfs.ext4 -q "${LOOP}p5"
    mkfs.ext4 -q "${LOOP}p6"
    mkfs.ext4 -q "${LOOP}p9"
    dd if=/dev/urandom of="$LOOP" bs=440 count=1 conv=notrunc status=none
    settle

    mount "${LOOP}p1" "$TEMP/mnt" || die disk "the boot partition could not be mounted"
    mkdir -p "$EFI/Microsoft/Boot" "$EFI/Boot" "$EFI/fedora" "$EFI/arch" "$EFI/vendor" "$TEMP/mnt/loader"
    printf 'windows b\0o\0o\0t\0m\0g\0' | tee "$EFI/Microsoft/Boot/bootmgfw.efi" >"$EFI/Boot/bootx64.efi"
    echo shim >"$EFI/fedora/shimx64.efi"
    echo "search --fs-uuid $(blkid -p -s UUID -o value "${LOOP}p5")" >"$EFI/fedora/grub.cfg"
    printf 'grub\0(,gpt6)/boot/grub\0' >"$EFI/arch/grubx64.efi"
    echo tool >"$EFI/vendor/update.efi"
    echo kernel >"$TEMP/mnt/vmlinuz"
    umount "$TEMP/mnt"
    mount "${LOOP}p7" "$TEMP/mnt" || die disk "the setup partition could not be mounted"
    mkdir "$TEMP/mnt/finnos-setup"
    umount "$TEMP/mnt"
    settle

    EFIVARS="$TEMP/vars"
    source "$TESTS/efibootmgr.sh"
    local s='\'
    add_entry 0000 "Windows Boot Manager" "HD(1,GPT,$(guid 1),0x800,0x20000)/${s}EFI${s}Microsoft${s}Boot${s}bootmgfw.efi"
    add_entry 0001 "Fedora" "HD(1,GPT,$(guid 1),0x800,0x20000)/${s}EFI${s}fedora${s}shimx64.efi"
    add_entry 0002 "Gone" "HD(1,GPT,$(guid 1),0x800,0x20000)/${s}EFI${s}gone${s}grubx64.efi"
    echo 0000,0001,0002 >"$EFIVARS/order"

    cp "$TESTS/../finnos-setup.sh" "$TEMP/tool/"
    {
        printf 'version=1\ndisk=%s\n' "$(sgdisk -p "$LOOP" | sed -n 's/^Disk identifier (GUID): //p')"
        printf 'esp=%s\nroot=%s\nsetup=%s\n' "$(guid 1)" "$(guid 8)" "$(guid 7)"
        lsblk -bnrpo TYPE,PARTUUID,START,SIZE "$LOOP" | awk '$1 == "part" { printf "partition=%s %.0f %.0f\n", $2, $3 * 512, $4 }'
    } >"$TEMP/tool/plan.conf"

    # Commands the script finds in the FinnOS live system.
    cat >"$TEMP/bin/efibootmgr" <<END
#!/bin/bash
EFIVARS="$EFIVARS"
source "$TESTS/efibootmgr.sh"
efibootmgr "\$@"
END
    cat >"$TEMP/bin/arch-chroot" <<END
#!/bin/bash
case "\$2" in
    os-prober) printf '%s\n' "${LOOP}p1@/EFI/Microsoft/Boot/bootmgfw.efi:Windows Boot Manager:Windows:efi" \
        "${LOOP}p5:Fedora Linux:Fedora:linux" "${LOOP}p6:Arch Linux:Arch:linux" "${LOOP}p9:Old Linux:Old:linux" ;;
    linux-boot-prober) echo "\$3:\$3::/boot/vmlinuz:/boot/initrd:ro" ;;
    grub-mkimage) cat "\$1\$6" >"\$1\${10}" ;;
    grub-mkconfig)
        echo 'menuentry "Windows Boot Manager" {'
        bash "\$1/etc/grub.d/41_finnos_systems" ;;
esac >\$([ "\$2" = grub-mkconfig ] && echo "\$1\$4" || echo /dev/stdout)
END
    cp "$TESTS/finn-install.sh" "$TEMP/bin/finn-install"
    cp "$TESTS/efibootmgr.sh" "$TEMP/bin/efibootmgr.lib"
    # Setup protects every disk it sees. Here that has to leave the host's alone.
    cat >"$TEMP/bin/blockdev" <<END
#!/bin/bash
case "\$2" in "$LOOP"*) exec "$(command -v blockdev)" "\$@" ;; esac
END
    chmod +x "$TEMP/bin"/*
}

# Everything setup must not change, in one checksum list.
fingerprint() {
    sync
    for part in p2 p3 p4 p5 p6 p9; do [ ! -b "$LOOP$part" ] || sha256sum "$LOOP$part"; done
    head -c 440 "$LOOP" | sha256sum
    sgdisk -p "$LOOP"
    mount -o ro "${LOOP}p1" "$TEMP/mnt"
    (cd "$TEMP/mnt" && find . -not -ipath './EFI/FinnOS*' | LC_ALL=C sort && find . -type f -not -ipath './EFI/FinnOS*' -exec sha256sum {} + | LC_ALL=C sort)
    umount "$TEMP/mnt"
}

run_setup() { # <damage done by the installer>
    PATH="$TEMP/bin:$PATH" DAMAGE="$1" FINNOS_EFIVARS="$EFIVARS" FINNOS_WORK="$TEMP/work" \
        FINNOS_INSTALLER="$TEMP/bin/finn-install" FINNOS_SCREEN=/dev/null FINNOS_REBOOT_DELAY=0 FINNOS_NO_REBOOT=1 \
        bash "$TEMP/tool/finnos-setup.sh"
}

result() {
    mount -o ro "${LOOP}p7" "$TEMP/mnt"
    cat "$TEMP/mnt/finnos-setup/result.txt"
    umount "$TEMP/mnt"
}

on_esp() {
    local rc
    mount "${LOOP}p1" "$TEMP/mnt" || return 1
    (cd "$TEMP/mnt/EFI" && "$@")
    rc=$?
    umount "$TEMP/mnt"
    return "$rc"
}

for damage in none all; do
    make_disk
    before="$(fingerprint)"
    run_setup "$damage" || die "$damage" "setup stopped"
    [ "$(result)" = $'status=success\nmessage=FinnOS is installed.' ] || die "$damage" "$(result)"
    [ "$(fingerprint)" = "$before" ] || die "$damage" "another system changed: $(diff <(echo "$before") <(fingerprint))"
    [ "$(cat "$EFIVARS/order")" = 0003,0000,0001,0002 ] || die "$damage" "startup order $(cat "$EFIVARS/order")"
    mount -o ro "${LOOP}p8" "$TEMP/mnt"
    menu="$(sed -n 's/^menuentry "\(.*\)" {/\1/p' "$TEMP/mnt/boot/grub/grub.cfg" | paste -sd,)"
    skip="$(sed -n 's/^GRUB_OS_PROBER_SKIP_LIST=//p' "$TEMP/mnt/etc/default/grub")"
    umount "$TEMP/mnt"
    on_esp grep -qF "search.fs_uuid $(blkid -p -s UUID -o value "${LOOP}p8") root" FinnOS/grubx64.efi ||
        die "$damage" "the loader does not find FinnOS by its file system"
    [ "$menu" = "Windows Boot Manager,Fedora,arch" ] || die "$damage" "boot menu $menu"
    expected="\"$(blkid -p -s UUID -o value "${LOOP}p1")@/EFI/Microsoft/Boot/bootmgfw.efi $(blkid -p -s UUID -o value "${LOOP}p5") $(blkid -p -s UUID -o value "${LOOP}p6") \""
    [ "$skip" = "$expected" ] || die "$damage" "os-prober leaves out $skip instead of $expected"
    echo "Installs next to other systems, damage: $damage"
done

make_disk
before="$(fingerprint)"
if run_setup stop; then die stop "a failed installer was not noticed"; fi
[ "$(result)" = $'status=failed
message=The FinnOS installer stopped before it finished.' ] || die stop "$(result)"
[ "$(fingerprint)" = "$before" ] || die stop "another system changed: $(diff <(echo "$before") <(fingerprint))"
[ "$(cat "$EFIVARS/order")" = 0000,0001,0002 ] || die stop "startup order $(cat "$EFIVARS/order")"
echo "Puts everything back when the installer stops"

# macOS does not need startup files on this partition, and a Mac owner can start setup twice.
make_disk
on_esp sh -c 'rm -r ../EFI'
sgdisk -t2:af0a "$LOOP" >/dev/null
partprobe "$LOOP"
settle
before="$(fingerprint)"
run_setup none || die mac "setup stopped"
expected=$'status=success\nmessage=FinnOS is installed.\nwarning=macOS is not in the FinnOS boot menu. Hold Option while the Mac starts to choose it.'
[ "$(result)" = "$expected" ] || die mac "$(result)"
[ "$(fingerprint | grep -vxF ./EFI)" = "$before" ] ||
    die mac "another system changed: $(diff <(echo "$before") <(fingerprint))"
before="$(fingerprint)"
installed="$(sha256sum "${LOOP}p8")"
order="$(cat "$EFIVARS/order")"
result >"$TEMP/tool/result.txt"
run_setup all || die again "setup did not stop quietly"
[ "$(result)" = "$expected" ] || die again "the first result was replaced: $(result)"
[ "$(fingerprint; sha256sum "${LOOP}p8"; cat "$EFIVARS/order")" = "$before"$'\n'"$installed"$'\n'"$order" ] ||
    die again "something was written"
echo "Installs next to macOS, and only once"

# Each of these has to stop setup before it writes anything.
refuses() { # <what> <command that changes the disk or plan> <words in the message>
    make_disk
    eval "$2" >/dev/null
    settle
    local before
    before="$(fingerprint; sha256sum "${LOOP}p8")"
    if run_setup all; then die "$1" "setup went ahead"; fi
    [ "$(fingerprint; sha256sum "${LOOP}p8")" = "$before" ] || die "$1" "something was written"
    result | grep -q "^message=.*$3" || die "$1" "$(result)"
    echo "Refuses $1: $(result | sed -n 's/^message=//p')"
}

refuses "a partition that is not empty" 'mkfs.ext4 -q "${LOOP}p8"' "is not empty"
refuses "a partition of another type" 'sgdisk -t8:0700 "$LOOP" && partprobe "$LOOP"' "expected type"
refuses "a changed layout" 'sgdisk -d2 "$LOOP" && partprobe "$LOOP"' "disk changed"
refuses "an earlier FinnOS" 'on_esp mkdir FinnOS' "already exist"
refuses "a boot partition without startup files" 'on_esp find . -iname "*.efi" -delete' "no startup files"
refuses "an empty startup order" ': >"$EFIVARS/order"' "startup order"
echo "Disk checks passed"
