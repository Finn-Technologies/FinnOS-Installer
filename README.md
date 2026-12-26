# FinnOS Installer

Native apps that install [FinnOS](https://github.com/Finn-Technologies/FinnOS) next to the systems already on a computer, without a USB stick.

| App | Made with | Status |
| :--- | :--- | :--- |
| [Windows](windows/README.md) | WinUI 3 | Works |
| [macOS](macos/README.md) | SwiftUI | Intel Macs without a T2 chip: tested in a virtual machine, not on a physical Mac. T2 and Apple silicon: waiting for FinnOS files. |
| [Linux](linux/README.md) (Fedora, Arch, Debian) | GTK or Qt, depending on the desktop | Works in virtual machines. Not tested on a real PC. |

All three have the same pages, wording and layout, built from each system's own controls.

## How it works

On Windows and Linux:

1. **Check** that the PC can run FinnOS.
2. **Choose space** for FinnOS.
3. **Review** the changes.
4. **Prepare.** The app downloads and verifies FinnOS, makes space, and creates a FinnOS partition and a temporary setup partition.
5. **Restart.** The PC starts FinnOS setup once. Setup installs into the FinnOS partition and adds a boot menu with every system it finds.
6. **Finish.** The app removes the setup partition and returns its space.

On an Intel Mac you choose setup yourself at startup, by holding Option. A Mac with Apple silicon starts another system only after its owner allows it in macOS Recovery, so the Mac app replaces steps 5 and 6. [Its README](macos/README.md#how-it-works) explains how.

Setup only formats the partitions made for FinnOS. On a PC, the boot files and startup entries of the other systems are backed up first, then compared and put back if anything changed. [docs/design.md](docs/design.md#safety-rules) has the full list of safety rules.

Back up important files anyway. A power cut or a failing drive during a disk change can still cause data loss.

## Repository

| Path | Contents |
| :--- | :--- |
| [`windows/`](windows/README.md) | Windows app and its tests |
| [`macos/`](macos/README.md) | macOS app and its tests |
| [`linux/`](linux/README.md) | Linux app and its tests |
| `shared/finnos-setup.sh` | Installs FinnOS after the restart. The PC apps embed it. |
| `shared/tests/` | Tests for that script |
| [`docs/design.md`](docs/design.md) | Pages, wording, states and safety rules for all apps |
| [`docs/handoff.md`](docs/handoff.md) | How the PC apps start setup and read its result |

Test the setup script on Linux with `shellcheck`, `gdisk`, `parted` and `dosfstools` installed:

```sh
bash shared/tests/handoff.sh
sudo bash shared/tests/disk.sh   # uses its own disk image
```
