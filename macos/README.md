# FinnOS Installer for macOS

A native SwiftUI app that installs FinnOS next to macOS on Apple silicon.

> [!IMPORTANT]
> Installing is not possible yet. FinnOS 0.0.3 has no files for Apple silicon, so the app explains this and stops at the first page. It starts working when a release contains `SHA256SUMS`, `finnos-apple-silicon-<board>-rootfs.img.zst` and `m1n1-bundle-<board>.tar.zst`, for the Mac's own board or `generic`. A complete installation on a physical Mac has never been tested.

## How it works

1. **Check.** The app checks the Mac and looks for FinnOS files that fit it.
2. **Choose space.** You pick how much of the macOS drive FinnOS gets.
3. **Prepare.** The app downloads and verifies FinnOS, asks for administrator permission, shrinks macOS and creates the FinnOS partitions.
4. **Allow FinnOS in Recovery.** Apple silicon starts another system only after the owner allows it in macOS Recovery. The app shows the steps. It cannot do them for you.
5. **Confirm.** macOS cannot see how the Recovery step ended. Open the app again and keep FinnOS or remove it.

Partitioning is done by [`finn-mac-install`](https://github.com/Finn-Technologies/FinnOS/blob/main/tools/finn-mac-install) from the FinnOS repository. The app pins one commit of it in `Engine/engine.sha256`.

## How other systems are protected

- Only the macOS that is running can shrink. Other macOS volumes, Boot Camp, Linux and Apple's own partitions are shown and left alone.
- A drive with an unknown partition type, a Fusion drive, an external startup drive or existing FinnOS partitions is refused.
- The disk is compared with the reviewed layout right before the first change, and every other partition is compared again afterwards.
- Undo removes only partitions that are new since setup started, have the types FinnOS uses and lie in the space macOS gave up. If anything else changed, it removes nothing.
- The tools that run as an administrator are first copied to a folder only root can write and compared with the app.

Back up important files first. A power cut or a failing drive during a disk change can still cause data loss.

## Requirements

- A Mac with Apple silicon that the engine knows, on macOS 13.5 or later. Some models need a newer version.
- About 75 GB free: 30 GB for FinnOS, 43 GB that stays free, and room for the download
- Apple's Command Line Tools, for Python and for converting this Mac's own firmware
- Power adapter connected

Intel Macs cannot use this app. Use the FinnOS USB installer. FinnOS does not publish an image for Intel Macs with a T2 chip yet.

## Build

Needs Xcode 26.

```sh
scripts/build.sh                                      # artifacts/FinnOS Installer.app
swift test                                            # after scripts/fetch-engine.sh
python3 -B Tests/engine/test_engine.py                # engine on made-up Macs
sudo python3 -B Tests/engine/test_disk_image.py       # installs and removes on a disk image, needs zstd
scripts/build.sh debug .build/debug-app && scripts/screenshots.sh
```

The build is signed for local use. Set `CODESIGN_IDENTITY` for a Developer ID. Distribution also needs notarization, which is not set up.

| Path | Role |
| :--- | :--- |
| `Sources/FinnOSInstaller` | SwiftUI pages |
| `Sources/InstallerCore` | Checks, release lookup, download, administrator prompt |
| `Engine/finn_mac_setup.py` | Reads the disk, runs the engine, compares the disk, undo |
| `Engine/run_engine.py` | Two corrections the pinned engine needs on current macOS |
