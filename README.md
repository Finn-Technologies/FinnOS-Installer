# FinnOS Installer

Native apps that install [FinnOS](https://github.com/Finn-Technologies/FinnOS) next to the systems already on a PC, without a USB stick.

| App | Made with | Status |
| :--- | :--- | :--- |
| [Windows](windows/README.md) | WinUI 3 | Works |
| macOS | SwiftUI | In progress |
| Linux (Fedora, Arch, Debian) | GTK or Qt, depending on the desktop | In progress |

All three have the same pages, wording and layout, built from each system's own controls.

## How it works

1. **Check** that the PC can run FinnOS.
2. **Choose space** for FinnOS.
3. **Review** the changes.
4. **Prepare.** The app downloads and verifies FinnOS, makes space, and creates a FinnOS partition and a temporary setup partition.
5. **Restart.** The PC starts FinnOS setup once. Setup installs into the FinnOS partition and adds a boot menu with every system it finds.
6. **Finish.** The app removes the setup partition and returns its space.

Setup only formats the partition made for FinnOS. The boot files and startup entries of the other systems are backed up first, then compared and put back if anything changed. [docs/design.md](docs/design.md#safety-rules) has the full list of safety rules.

Back up important files anyway. A power cut or a failing drive during a disk change can still cause data loss.

## Repository

| Path | Contents |
| :--- | :--- |
| [`windows/`](windows/README.md) | Windows app and its tests |
| `macos/` | macOS app, in progress |
| `linux/` | Linux app, in progress |
| `shared/finnos-setup.sh` | Installs FinnOS after the restart. The apps embed it. |
| `shared/tests/` | Tests for that script |
| [`docs/design.md`](docs/design.md) | Pages, wording, states and safety rules for all apps |
| [`docs/handoff.md`](docs/handoff.md) | How an app starts setup and reads its result |

Test the setup script on Linux with `shellcheck`, `gdisk`, `parted` and `dosfstools` installed:

```sh
bash shared/tests/handoff.sh
sudo bash shared/tests/disk.sh   # uses its own disk image
```
