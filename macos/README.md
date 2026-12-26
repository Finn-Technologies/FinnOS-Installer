# FinnOS Installer for macOS

A native SwiftUI app that installs FinnOS next to macOS.

| Mac | Status |
| :--- | :--- |
| Intel without a T2 chip | Works in tests on disk images and in a virtual machine. Never tested on a physical Mac. |
| Intel with a T2 chip | Blocked. FinnOS 0.0.3 has no T2 image, and the generic one has no drivers for the built-in keyboard and trackpad. |
| Apple silicon | Blocked. FinnOS 0.0.3 has no files for Apple silicon. |

The app stops at the first page on a blocked Mac and says why. T2 Macs need a release with `finnos-<version>-x86_64-t2.iso` and its `.sha256`. Apple silicon needs `SHA256SUMS`, `finnos-apple-silicon-<board>-rootfs.img.zst` and `m1n1-bundle-<board>.tar.zst`, for the Mac's own board or `generic`. Neither path has been tested with real files.

## How it works

### Intel

1. **Check, choose space, prepare.** The app downloads and verifies the FinnOS image, asks for administrator permission, shrinks macOS, and creates the FinnOS partition and a 3 GB setup partition.
2. **Restart.** Hold Option at startup and choose **EFI Boot**. Setup installs FinnOS and restarts the Mac. It follows the same [hand-off](../docs/handoff.md) as on a PC.
3. **Finish.** Hold Option again, choose macOS and open the app. It removes the setup partition and gives its space back. If setup failed, Undo removes everything.

The app never changes what the Mac starts. macOS [does not allow](https://developer.apple.com/library/archive/documentation/Security/Conceptual/System_Integrity_Protection_Guide/ConfiguringSystemIntegrityProtection/ConfiguringSystemIntegrityProtection.html) other apps to do that while System Integrity Protection is on, and a choice made with Option counts for one startup. So if setup does not start or fails, the Mac starts macOS again.

**Undo leaves one thing behind.** FinnOS adds a startup entry named `FinnOS` to the Mac's firmware. After you remove a FinnOS that was installed, that entry can stay, because macOS does not let apps change it while System Integrity Protection is on. It points to a file that is gone, so it cannot start anything. The app says so after Undo. If the Mac does not start macOS by itself, hold Option, choose macOS, then select it in System Settings > General > Startup Disk. This has not been tested on a real Mac. A setup that failed removes its own entry.

After Finish, FinnOS is called **EFI Boot** on the Option screen. The FinnOS boot menu has no macOS entry, because its boot loader cannot start macOS from APFS.

The app asks macOS whether the Mac has a T2 chip. If it gets no clear answer, it stops. The setup tool asks again right before the first disk change and refuses a FinnOS image that does not fit the Mac.

On a T2 Mac the owner must first choose **No Security** in Startup Security Utility. The app shows the steps and never changes this setting. Allowing external media is not needed, because setup starts from the internal drive. For Wi-Fi and Bluetooth the app links to the [FinnOS T2 guide](https://github.com/Finn-Technologies/FinnOS/blob/main/docs/apple-t2.md). It does not export the firmware itself.

### Apple silicon

1. **Check.** The app checks the Mac and looks for FinnOS files that fit it.
2. **Choose space.** You pick how much of the macOS drive FinnOS gets.
3. **Prepare.** The app downloads and verifies FinnOS, asks for administrator permission, shrinks macOS and creates the FinnOS partitions.
4. **Allow FinnOS in Recovery.** Apple silicon starts another system only after the owner allows it in macOS Recovery. The app shows the steps. It cannot do them for you.
5. **Confirm.** macOS cannot see how the Recovery step ended. Open the app again and keep FinnOS or remove it.

Partitioning on Apple silicon is done by [`finn-mac-install`](https://github.com/Finn-Technologies/FinnOS/blob/main/tools/finn-mac-install) from the FinnOS repository. The app pins one commit of it in `Engine/engine.sha256`.

## How other systems are protected

- On an Intel Mac, `Engine/finn_intel_setup.py` makes the partitions. It reads the partition table itself and compares it with what macOS reports before the first change and after the last one.
- These Intel layouts are refused: a hybrid MBR, which older Boot Camp setups use, CoreStorage and Fusion drives, more or fewer than one EFI partition, less than 20 MB free on it, free space right after macOS, FileVault while it encrypts or decrypts, and Linux after macOS on the drive. macOS renumbers partitions by position, and that could stop such a Linux from starting.
- Only the macOS that is running can shrink. Other macOS volumes, Boot Camp, Linux and Apple's own partitions are shown and left alone.
- A drive with an unknown partition type, a Fusion drive, an external startup drive or existing FinnOS partitions is refused.
- The disk is compared with the reviewed layout right before the first change, and every other partition is compared again afterwards.
- Undo removes only partitions that are new since setup started, have the types FinnOS uses and lie in the space macOS gave up. If anything else changed, it removes nothing.
- The tools that run as an administrator are first copied to a folder only root can write and compared with the app.

Back up important files first. A power cut or a failing drive during a disk change can still cause data loss.

## Requirements

- macOS 13.5 or later. Some Apple silicon models need a newer version.
- Intel: about 38 GB free, for FinnOS (22 GB), setup, the download and 10 GB that stays free
- Apple silicon: a model the engine knows, and about 75 GB free: 30 GB for FinnOS, 43 GB that stays free, and room for the download
- Apple's Command Line Tools, for Python
- Power adapter connected

Intel Macs that cannot run macOS 13 need the FinnOS USB installer:

| Mac | Newest model left out |
| :--- | :--- |
| MacBook | 2016 |
| MacBook Air | 2017 |
| MacBook Pro | 2016 |
| iMac | 2015 |
| Mac mini | 2014 |
| Mac Pro | 2013 |

Supporting macOS 12 would mean replacing the system's grouped forms and disk chart with custom ones, and there is no Mac to test it on.

## Build

Needs Xcode 26.

```sh
scripts/build.sh                                      # artifacts/FinnOS Installer.app
swift test                                            # after scripts/fetch-engine.sh
python3 -B Tests/engine/test_engine.py                # engine on made-up Macs
sudo python3 -B Tests/engine/test_disk_image.py       # Apple silicon: installs and removes on a disk image, needs zstd
sudo python3 -B Tests/engine/test_intel_disk.py       # Intel: prepares, finishes and undoes on a disk image
scripts/build.sh debug .build/debug-app && scripts/screenshots.sh
```

The build is signed for local use. Set `CODESIGN_IDENTITY` for a Developer ID. Distribution also needs notarization, which is not set up.

| Path | Role |
| :--- | :--- |
| `Sources/FinnOSInstaller` | SwiftUI pages |
| `Sources/InstallerCore` | Checks, release lookup, download, administrator prompt |
| `Engine/finn_mac_setup.py` | Reads the disk, runs the engine, compares the disk, undo |
| `Engine/finn_intel_setup.py` | Prepares an Intel Mac for the shared setup script, finish, undo |
| `Engine/run_engine.py` | Two corrections the pinned engine needs on current macOS |
