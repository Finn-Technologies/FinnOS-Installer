# FinnOS Installer for Windows

A native WinUI 3 app that installs FinnOS next to Windows without a USB stick. It is one of the [FinnOS Installer](../README.md) apps.

## How it works

1. **Check.** The app checks the PC and explains anything that has to change first.
2. **Choose space.** You pick how much of the Windows drive FinnOS gets.
3. **Prepare.** The app downloads FinnOS and verifies it, shrinks Windows, and creates a FinnOS partition and a temporary 3 GB setup partition.
4. **Restart.** The PC starts FinnOS setup once. Setup installs into the FinnOS partition, adds a boot menu and restarts.
5. **Finish.** Open the app in Windows again to remove the setup partition and return its space.

The boot menu then offers FinnOS, Windows and any other system on the PC each time it starts.

## How Windows is protected

- Setup formats only the partitions it created, which it finds by GUID.
- Before writing, FinnOS setup compares every partition with the list Windows recorded. It stops if anything differs.
- Everything on the boot partition and all firmware startup entries are backed up before the installation, compared afterwards, and put back if anything changed.
- Setup is selected for one startup only. If it does not finish, Windows starts as usual.
- Undo removes the new partitions and returns the space until FinnOS is installed. If setup could not report its result, the app asks whether FinnOS works before it removes anything.

Back up important files first. A power cut or a failing drive during a disk change can still cause data loss.

## Requirements

- 64-bit Intel or AMD PC with UEFI and at least 4 GB of memory
- No other system after the Windows partition whose boot loader finds it by partition number, as GRUB on Debian and Arch often does. Windows changes these numbers, so the app refuses such a disk.
- One basic GPT disk with Windows. RAID, dynamic disks and Storage Spaces are not supported.
- At least 34 GB free on the Windows drive: 20 GB for FinnOS, 3 GB for setup, 10 GB that stays free, and room for alignment
- A Windows partition that can shrink by at least 24 GB. Files that Windows cannot move can lower this limit.
- Secure Boot off, because FinnOS 0.0.3 is not signed for it
- BitLocker and device encryption off

## Build

Needs Windows and the .NET 10 SDK. Run these in the `windows` folder.

```powershell
dotnet test tests/FinnOS.Installer.Core.Tests
dotnet publish src/FinnOS.Installer -c Release -o artifacts/app
```

The tests for the protected setup folder need an administrator terminal and are skipped without one.

Run `artifacts/app/FinnOS Installer.exe`. It changes partitions, so try it in a virtual machine first.

| Path | Role |
| :--- | :--- |
| `src/FinnOS.Installer` | WinUI 3 app |
| `src/FinnOS.Installer.Core` | Checks, disk changes, undo, firmware startup entry |
| `../shared/finnos-setup.sh` | Runs in FinnOS after the restart. The app embeds it. |
