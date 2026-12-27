# Setup hand-off

An installer app prepares the disk, then starts the FinnOS live system once. There, [`shared/finnos-setup.sh`](../shared/finnos-setup.sh) installs FinnOS and leaves a result for the app. This page is the contract between the two. It covers PCs that start with UEFI and FinnOS 0.0.3 for x86_64. Intel Macs use it too, with the [differences below](#intel-macs). Apple silicon does not: it has its own [way to start another system](../macos/README.md#how-it-works).

## What the app prepares

| Partition | Type | Contents |
| :--- | :--- | :--- |
| FinnOS | Linux filesystem, `0fc63daf-8483-4772-8e79-3d69d8477de4` | Empty, with no signature that `blkid -p` recognizes. At least 20 GiB. |
| Setup | Basic data, `ebd0a0a2-b9e5-4433-87c0-68b6b72699c7` | FAT32, 3 GiB, label `FINNSETUP` |

Both are on the GPT disk that holds the EFI system partition FinnOS will share. The space comes only from the partition or free space the user chose.

The setup partition holds:

```
EFI/BOOT/BOOTX64.EFI                   from the FinnOS image
finn/boot/x86_64/vmlinuz-linux         from the FinnOS image
finn/boot/x86_64/initramfs-linux.img   from the FinnOS image
finn/x86_64/airootfs.sfs               from the FinnOS image
finn/x86_64/airootfs.sha512            from the FinnOS image
loader/loader.conf
loader/entries/finnos-setup.conf
finnos-setup/finnos-setup.sh           the shared script, with LF line endings
finnos-setup/plan.conf
```

In the FinnOS 0.0.3 image the first file is named `EFI/BOOT/BOOTx64.EFI`. That matters on systems where file names are case-sensitive.

The firmware entry can name another place for the first file. The Linux app uses `EFI/finnos-setup/BOOTX64.EFI`. Some systems have no firmware entry of their own, so the firmware starts the first `EFI/BOOT/BOOTX64.EFI` it finds on the drive. That can be the one on the setup partition, and then a setup that fails starts again each time instead of the system the user had.

The image is the pinned FinnOS release. Check its SHA-256 before the disk changes, and check each copied file against its source.

`loader.conf`:

```
default finnos-setup.conf
timeout 0
editor no
console-mode max
```

`finnos-setup.conf`, with `SETUP` as the setup partition's GUID in lower case. `options` is one line:

```
title   Install FinnOS next to Windows
linux   /finn/boot/x86_64/vmlinuz-linux
initrd  /finn/boot/x86_64/initramfs-linux.img
options archisobasedir=finn archisodevice=/dev/disk/by-partuuid/SETUP copytoram=y checksum=y cow_spacesize=25% console=tty0 systemd.firstboot=off systemd.show_status=no quiet loglevel=1 vt.global_cursor_default=0 systemd.run_success_action=none systemd.run_failure_action=none "systemd.run=/bin/bash -c 'mkdir -p /run/finnos-setup/media && mount -o ro /dev/disk/by-partuuid/SETUP /run/finnos-setup/media && cp -r /run/finnos-setup/media/finnos-setup /run/finnos-setup/tool && umount /run/finnos-setup/media && exec bash /run/finnos-setup/tool/finnos-setup.sh'"
```

The title can name the system the app runs on. `HandoffFiles.cs` in the Windows app is the reference for these files.

## plan.conf

UTF-8 text with one `key=value` per line. Empty lines and lines that start with `#` are ignored. Upper and lower case do not matter, and CRLF is accepted.

```
version=1
disk=<disk GUID>
esp=<GUID of the EFI system partition to share>
root=<GUID of the FinnOS partition>
setup=<GUID of the setup partition>
partition=<GUID> <first byte> <size in bytes>
partition=...
```

- All keys are required. An unknown key or another version stops setup.
- `partition` lists every partition on the disk, read back after the app's last change. Setup stops if one was added, removed, moved or resized since.
- The list includes `esp`, `root` and `setup`, which are three different partitions.
- Raise `version` when the meaning of a key changes. Each app ships its own copy of the script, so the two always match.

### Partition numbers

Windows renumbers all partitions by position when one is added or removed. Many GRUB loaders, such as Debian's and Arch's, find their system by number and stop at a GRUB prompt after that. The Windows app refuses such a disk when the number would change. It can only read the EFI system partition, so it does not see a Linux system that names `/dev/sda5` in its own files.

An app on another system must keep the number of every existing partition. Give new partitions unused numbers and never sort the table.

## Starting setup

1. Add a firmware entry named exactly `FinnOS Setup` for the loader on the setup partition, `\EFI\BOOT\BOOTX64.EFI` or the place chosen above. Do not add it to `BootOrder`.
2. Save the entry number, so the app can find it again.
3. Set `BootNext` to it.
4. Restart when the user says so.

`BootNext` works for one startup, and `BootOrder` stays as it is. The only exception is [shrinking ext4](#shrinking-ext4-during-the-restart). If setup does not start or finish, the PC starts the same system as before. Before removing the entry, check that it still has that name, because another tool can reuse the number.

On Linux, `efibootmgr --create` also adds the entry to `BootOrder`. Use `--create-only`, then `--bootnext`.

## What setup does

1. Checks the plan against the disk. It stops unless the disk is GPT, `esp` is an EFI system partition, and `root` is an empty Linux partition.
2. Backs up all firmware entries and `BootOrder`, every file on the EFI system partition, and any BIOS boot code on the disk.
3. Makes every other partition on every disk read-only until the restart.
4. Formats `root`, installs FinnOS into it, and adds `EFI/FinnOS` to the EFI system partition.
5. Builds the boot menu. See below. The FinnOS loader finds its system by file system UUID, so it still starts when partition numbers change.
6. Compares the backups. It restores what changed and stops if that fails.
7. Puts the new FinnOS entry first in `BootOrder`. The other entries keep their numbers, contents and order.
8. Writes the result and restarts.

If a step fails, setup removes its firmware entry and puts back everything outside the FinnOS partition except `EFI/FinnOS`. The app removes that folder with Undo.

The backup is kept in memory. Setup stops before writing if the EFI system partition is too large for that: it needs 1.25 times the size of its files plus 768 MiB of available memory. Some Linux systems keep their kernels there, so an app should check this first.

### Boot menu

The menu is shown for 10 seconds, then FinnOS starts. It contains:

- FinnOS and its recovery.
- Windows Boot Manager, if it is on the shared EFI system partition.
- Each system with a firmware entry whose boot loader exists on a connected GPT disk, under the name the firmware uses. Its own boot loader starts it, so kernel updates and encryption keep working.
- Boot loaders on the shared EFI system partition that have no firmware entry: shim, GRUB, systemd-boot, rEFInd and Limine.
- Linux systems `os-prober` finds that none of the boot loaders above mentions.

Not in the menu:

- macOS. GRUB cannot start it from APFS. Setup reports this as a warning, and the user holds Option at startup instead.
- Firmware entries for network startup, removable devices and MBR disks. They stay in the firmware's own menu.
- Linux systems without a boot loader on an EFI system partition that `os-prober` cannot read, such as encrypted ones.

## Intel Macs

- The app adds no firmware entry and does not set `BootNext`. System Integrity Protection stops other apps from choosing what starts. The user holds Option and chooses **EFI Boot**, which is `EFI/BOOT/BOOTX64.EFI` on the setup partition. That choice counts for one startup.
- Because the user starts setup by hand, it can be started twice. Setup keeps a `result.txt` that already has a valid `status`, changes nothing and restarts.
- The EFI system partition may hold no startup files, because the Mac starts macOS from its APFS container. Setup accepts that only if the disk has an APFS partition.
- `diskutil` numbers partitions by position and adds a 128 MiB `Apple_Boot` partition after the FinnOS partition. The app refuses a disk where a Linux partition would get a new number, and Undo removes the extra partition too.
- Finish copies `EFI/FinnOS/grubx64.efi` to `EFI/BOOT/BOOTX64.EFI` if that name is free, so the Option screen lists FinnOS. Undo removes the copy if it is unchanged.
- The `FinnOS` firmware entry can stay after Undo, because System Integrity Protection stops the app from removing it. Undo reports this with `entry_left`, and the app tells the user.
- The privileged tool detects the T2 chip itself right before the first disk change. A T2 image is one whose `loader/entries` have the options below. Setup stops if the image does not fit the Mac or the Mac gives no clear answer.
- A disk with a T2 image needs `intel_iommu=on iommu=pt pm_async=off brcmfmac.feature_disable=0x82000` in `options`.

## Shrinking ext4 during the restart

Only the Linux app does this. It happens before the live system starts, and it does not change `plan.conf` or the script. When it is done, the disk looks as if the app had prepared it while Linux was running.

The app keeps the FinnOS image in `/.finnos-setup-image` and adds two files to the EFI system partition. No partition changes yet.

| File | Contents |
| :--- | :--- |
| `EFI/finnos-setup/shrink.efi` | Kernel and tools of the FinnOS image, the engine of the app, and the plan with the exact layout, `BootOrder` and `BootNext` from before |
| `EFI/finnos-setup/shrink.state` | Two slots with a checksum and a counter. Each change overwrites the older one, so a power cut leaves the other. |

It then adds a `FinnOS Setup` entry for `shrink.efi`, sets `BootNext` and lets the user restart.

| Phase saved | What the next start of `shrink.efi` does | After a power cut |
| :--- | :--- | :--- |
| `armed` | Checks the disk and ext4, puts its entry first in `BootOrder`, restarts | Linux starts |
| `proven` | Stops unless it is first in `BootOrder`. Reserves a file for the changes, shrinks a snapshot, checks it, then commits | Setup starts again with a new snapshot. It never uses an old one. |
| `committed` | Copies the changes to the partition with `snapshot-merge`, checks the result, unlocks ext4 | Setup starts by itself and continues. Linux cannot start. |
| `shrunk` | Reads the size again, runs `e2fsck -fn`, then writes the new partition table at once | Setup repeats the step. If Linux has grown ext4 again, it goes back to `proven`. |
| `partitioned` | Fills the setup partition as described above | Setup repeats the step |
| `ready` | Restores `BootOrder`, adds the usual entry and sets `BootNext` | Linux starts, and the app offers the restart |
| `failed` | Nothing. `BootOrder` and `BootNext` are restored first, and the app shows the reason. | Linux starts |

- **Commit:** the snapshot is flushed. Then ext4 gets a feature bit that no program knows, so nothing can mount it, and that is flushed. Then `committed` is saved. If ext4 is locked without that phase, setup removes the lock, because nothing else has changed.
- **Half a lock:** the feature bit and the checksum of the superblock are in different 512-byte sectors, so a power cut can leave only one of them. Nothing can mount ext4 then. Setup treats a wrong checksum that is right with the other value of the bit as locked. It does not repair any other wrong checksum.
- **Lock during the copy:** the snapshot holds a locked superblock too. So ext4 stays locked in whatever order the kernel copies. The good first block is in the state file, and is written after `e2fsck` has checked the copy together with it.
- **Changes:** before the commit, setup checks that the snapshot is valid and has room, that no change belongs to the reserved file, and that the file has not moved.
- **Partition table:** `sfdisk` writes the backup table first, then the primary one. If a power cut leaves only the backup, setup and the app write the primary one again before the next change.
- **Reserved file:** `/.finnos-setup-space` stays until Finish or Undo, because each time setup mounts ext4 for writing the kernel writes its superblock.
- **No progress:** if the copy stands still for ten minutes, setup restarts the PC and continues.
- **Attempts:** every phase except `committed` starts at most twice. After that setup restores the order and starts Linux.

### Startup order

This is the only time setup is first in `BootOrder`. `BootNext` is used up by one startup, so after a power cut during the copy the PC would try to start a Linux that cannot be mounted.

Setup restores the exact `BootOrder` and `BootNext` after a success, a refusal or an error, and the app does so for Undo and Finish. If another tool changed the order meanwhile, only the entry of setup is removed. If another tool chose a `BootNext`, that one stays.

### Undo

Undo restores the startup order, deletes the partitions, grows the partition and then grows ext4, all while Linux runs. It also deletes the two files, the image and `/.finnos-setup-space`, which holds the changes.

## Result

Setup writes two files into `finnos-setup` on the setup partition. `install.log` has the details, with the generated FinnOS password removed. `result.txt` has one `key=value` per line:

```
status=success
message=FinnOS is installed.
warning=macOS is not in the FinnOS boot menu. Hold Option while the Mac starts to choose it.
```

| Key | Value |
| :--- | :--- |
| `status` | `success` or `failed` |
| `message` | One or more sentences to show the user |
| `warning` | Only with `success`, and only if a system could not be added to the menu |

Ignore unknown keys. A file without a valid `status` counts as no result.

| Setup partition | `result.txt` | `EFI/FinnOS` | State in the app |
| :--- | :--- | :--- | :--- |
| Present | `success` | Any | Installed |
| Present | `failed` | Any | Failed |
| Present | None | Missing | Restart to install |
| Present | None | Present | Check whether FinnOS works |
| Missing | None | Present | Installed |
| Missing | None | Missing | Interrupted |

This applies once the app has finished preparing. Before that, the state is always Interrupted.

## Cleaning up

**Finish**, after a success: delete the download, remove the `FinnOS Setup` entry, delete the setup partition, then grow the chosen partition into the space next to it.

**Undo**, after anything else: remove the `FinnOS Setup` entry and `EFI/FinnOS`, delete the FinnOS and setup partitions, then return the space. Before deleting a partition, check that its GUID, type, position and size are the ones the app created. If one differs, delete nothing. If setup left no result but `EFI/FinnOS` exists, ask the user first, because FinnOS may work.

On its first start, FinnOS 0.0.3 grows its own partition if that is the last one on the disk and more than 64 MiB after it is free. Its size then no longer matches what the app created, so Undo refuses. To keep the size the user chose, do not leave free space behind the FinnOS partition at the end of the disk.
