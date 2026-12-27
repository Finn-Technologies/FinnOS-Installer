# FinnOS Installer for Linux

Installs FinnOS next to the running Linux system without a USB stick. It is made for Fedora, Arch and Debian.

The app has two front ends over one engine. On KDE Plasma, LXQt and other desktops built with Qt it uses Qt 6 and Kirigami. Everywhere else, and when the desktop is unknown, it uses GTK 4 and libadwaita. If one of them is not installed, the app starts with the other one.

## Requirements

- A 64-bit Intel or AMD PC that starts with UEFI, with Secure Boot off and 4 GB of memory.
- A GPT disk with the running system and one EFI system partition.
- Python 3.12, and GTK 4 with libadwaita 1.6 or Qt 6 with PySide6, Kirigami and Kirigami Addons. Debian 13 or newer has them.
- 23 GB of space, of which 3 GB are only borrowed:

| Where the space comes from | What the app does |
| :--- | :--- |
| Unallocated space | Uses it. This is the first choice, because no partition changes. |
| Btrfs, the default on Fedora | Shrinks it while the system runs. |
| ext4, the default on Debian | Shrinks it during the restart, see [below](#shrinking-ext4). The EFI system partition needs 55 MB of free space for this. |
| XFS and others | Cannot shrink here. The app asks for unallocated space. |

The app refuses a disk that has LUKS, BitLocker, LVM, RAID or ZFS on it, a hybrid partition table, or contents it cannot tell apart. It also refuses Btrfs file systems on several drives, and live or image-based systems such as Fedora Silverblue.

## Install

Build the package on the system it is for, then install it:

```sh
linux/packaging/build.sh deb && sudo apt install ./linux/artifacts/finnos-installer_*.deb
linux/packaging/build.sh rpm && sudo dnf install ./linux/artifacts/finnos-installer-*.rpm
linux/packaging/build.sh arch && sudo pacman -U linux/artifacts/finnos-installer-*.pkg.tar.zst
```

On Debian, also install `finnos-installer-qt` for the Qt app. On Arch, install the optional dependencies. Fedora adds them on its own if Plasma or LXQt is installed.

Choose the toolkit by hand with `finnos-installer --toolkit gtk`, `--toolkit qt` or `FINNOS_INSTALLER_TOOLKIT=qt`.

## How it works

1. The app runs as the user. It never gets root itself.
2. `finnos-installer-helper check status` reads the disk layout, startup files and the result of setup. polkit starts it as root without a password for the user at the PC, because it changes nothing.
3. The app downloads FinnOS as the user.
4. `finnos-installer-helper change …` does everything that changes the PC, after polkit has asked for a password. It copies the download to where only root can write, and verifies that copy.
5. The disk is prepared as [docs/handoff.md](../docs/handoff.md) describes, and [`shared/finnos-setup.sh`](../shared/finnos-setup.sh) installs FinnOS after the restart.

### Safety

- Each change to the partition table reads it again first, and stops if anything differs from the plan. Afterwards it is read back and compared.
- Partitions are found by GUID and checked by type, number, position and size. Existing ones keep their numbers, because many boot loaders depend on them.
- What is needed to undo is saved in `/var/lib/finnos-installer` before each change. A copy of the old partition table is there too, in `partition-table.txt`.
- **Finish** and **Undo** can run again if they were interrupted.
- The firmware starts setup once through `BootNext`. `BootOrder` stays as it is until FinnOS is installed, except while ext4 shrinks.
- FinnOS goes to the end of the space it comes from. If there is unallocated space behind a system that shrinks, FinnOS uses that first. It would grow into it anyway on its first start.
- Undo also removes the startup entry FinnOS made for itself, if it points into the `EFI/FinnOS` folder that Undo deletes.

### Shrinking ext4

ext4 cannot shrink while its system runs, and `resize2fs` can damage files if the power goes out while it works. So the app puts a small recovery system on the EFI system partition. It starts without Linux and shrinks a snapshot. The real file system only changes once the result has passed `e2fsck`. After a power cut the recovery system starts by itself and continues. [docs/handoff.md](../docs/handoff.md#shrinking-ext4-during-the-restart) describes each step.

The PC restarts more than once, and Linux cannot start while the changes are copied. The app refuses ext4 file systems with errors, with features it does not know, or without enough free space for FinnOS and the changes.

Some things cannot be made safe. Have a backup, because these can cost data or leave a PC that needs help to start:

- A drive that fails during the shrink.
- A drive that reports data as saved when it is not, and then loses power.
- Firmware that loses its startup entries while the changes are copied. Linux then cannot start, and setup does not start by itself. Start `EFI/finnos-setup/shrink.efi` on the EFI system partition from the firmware or a UEFI shell, and it finishes the copy.
- A drive with 512-byte sectors that loses power while the kernel writes the ext4 superblock. That can happen each time any Linux mounts ext4, and setup mounts it once for writing before it changes anything. `e2fsck` then has to use a backup superblock, and setup does not do that by itself.

#### If the check after the copy keeps failing

The screen says `Setup has a problem: The copied file system did not pass its check.` and `It tries again in 60 seconds.` The PC then restarts and setup repeats the copy and the check, without a limit. Linux cannot start until the check passes. The usual cause is a drive that does not return what was written to it.

1. Let setup try two or three times. If the message stays, switch the PC off while it waits.
2. Start a live system from a USB stick. It needs e2fsprogs 1.47 or newer; `e2fsck -V` shows the version.
3. Copy the whole drive to another one before you change anything, for example with `ddrescue`. Do the next steps on the copy if the drive reports errors.
4. Run `sudo e2fsck -f -b 32768 -B 4096 /dev/PARTITION` with the ext4 partition of Linux. It uses a backup superblock, repairs the file system and makes it possible to mount it again. Check your files, or copy them off.
5. Start the PC without the USB stick. Setup sees that ext4 can be used again, checks it and continues. If it finds errors, it stops and starts Linux.

Do this only for that message. With any other message the copy may not be complete, and `e2fsck` would then damage the file system. Copy the whole drive to a healthy one of exactly the same size, replace the drive with the copy, and start the PC. Setup then continues on the copy.

## Code

| Path | Contents |
| :--- | :--- |
| `finnos_installer/content.py`, `flow.py` | Wording and page order for both front ends |
| `finnos_installer/gtk_app.py` | GTK front end |
| `finnos_installer/qt_app.py`, `qml/` | Qt front end |
| `finnos_installer/toolkit.py` | Picks the front end |
| `finnos_installer/client.py`, `download.py` | The part of the engine that runs as the user |
| `finnos_installer/engine/` | The part that runs as root |
| `packaging/` | Debian, Fedora and Arch packages |

See a page with made-up data, without root or changes to the disk:

```sh
cd linux && python3 -m finnos_installer --preview several
```

## Test

```sh
cd linux
make check            # no root
sudo make disk-test   # changes only its own disk image, needs xorriso
```

Try the whole installation only in a virtual machine whose data you can lose.
