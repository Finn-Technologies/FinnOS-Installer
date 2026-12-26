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
| ext4, the default on Debian | Cannot shrink while the system runs. The app explains how to make unallocated space with GParted from a live system. |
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
- The firmware starts setup once through `BootNext`. `BootOrder` stays as it is until FinnOS is installed.
- FinnOS goes to the end of the space it comes from. If there is unallocated space behind a system that shrinks, FinnOS uses that first. It would grow into it anyway on its first start.
- Undo also removes the startup entry FinnOS made for itself, if it points into the `EFI/FinnOS` folder that Undo deletes.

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
