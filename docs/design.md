# Design

The three apps are one product. They share the pages, order, wording and layout below, taken from the Windows app. [Differences on macOS](#differences-on-macos) lists where a Mac needs something else. Each is built from its own system's controls, icons, fonts, spacing and light and dark styles, so it feels like it came with the system.

| Part | Windows | macOS | Linux |
| :--- | :--- | :--- | :--- |
| Toolkit | WinUI 3 | SwiftUI | GTK, or Qt on Qt desktops. GTK is the default. |
| Icons | Segoe Fluent Icons | SF Symbols | The desktop's icon theme |
| Rows | `SettingsCard` | Grouped `Form` | Native list rows |
| Disk bar | Three proportional parts | Swift Charts bar | Native drawing |

Do not copy colors, radii or fonts from Windows. Copy what each page says and where things are.

## Wording

Text in this file is exact. `{System}` is the system whose space is used, for example Windows, macOS or Fedora. `{size}` is a whole number of GB, or one decimal if needed.

- Use short sentences and sentence case. Name the thing that happens.
- Name the system's own tools: Open Settings on Windows, Open System Settings on macOS.
- If something is unsupported or could not be checked, say so. Never show a check as passed without a real check.
- An error says what stopped, whether the disk changed, and what to do next.

## Window

- 860 × 680 by default, at least 560 × 480. The title is **FinnOS Installer**.
- Content scrolls. The footer with the buttons does not. The main button is on the right with the accent color, and a second one is to its left.
- On Windows, content is at most 1000 wide with 36 on both sides.
- Choose space and Review have a back button in the title bar. The choice is kept when going back, also to Check. If less space is available after the new check, the choice drops to the new maximum.
- The window cannot close while the disk changes. Closing during the download cancels it.

Pages follow this order: Check, Choose space, Review, Progress, Status. On start, the app shows Status instead if an earlier setup is not finished.

## Check

App icon, then **Install FinnOS next to {System}** and "{System}, your apps and your files stay where they are."

A summary comes next, then **PC requirements** with one row for each check. A row has an icon, a title, a detail line and its state. Failed checks come first. Some have a button that opens the right settings.

| State | Summary |
| :--- | :--- |
| Checking | **Checking this PC**, with a progress bar and no rows |
| Ready | **This PC is ready** Next, choose how much space FinnOS gets. |
| Not ready | **This PC is not ready yet** Fix the items below to continue. Nothing on this PC has changed. |
| Error | **This PC could not be checked**, with the reason |

| Check | Passed | Failed |
| :--- | :--- | :--- |
| Processor | 64-bit Intel or AMD | FinnOS needs a 64-bit Intel or AMD processor. |
| Memory | {size} | Installing FinnOS needs at least 4 GB of memory. |
| Startup mode | UEFI | This PC starts {System} in legacy BIOS mode. FinnOS needs UEFI. |
| Secure Boot | Off | FinnOS is not signed for Secure Boot yet. Turn Secure Boot off in the firmware settings. |
| Drive encryption | Off | Turn off BitLocker or device encryption and wait for it to finish. Otherwise Windows may ask for its recovery key. |
| Power | Plugged in | {System} does not report that this PC is plugged in. Plug it in before you continue. |
| {System} drive | No errors reported | {System} needs to check this drive for errors. Restart the PC, then try again. |
| Disk layout | Name of the disk | FinnOS needs a basic GPT disk. RAID, dynamic disks and Storage Spaces are not supported. |
| Boot partition | Ready | What is wrong, for example "FinnOS is already installed on this PC." |
| Free space | Up to {size} for FinnOS | FinnOS needs {size}. {System} can only release {size}. Free up space, then try again. |

Memory passes from 3.5 GiB, because some of it can be reserved. Each app replaces the drive encryption, disk layout and boot partition texts with what applies to its system.

Buttons: **Next**, and **Check again** if the PC is not ready.

## Choose space

**Choose space for FinnOS** and "The space comes from free space on the {System} drive."

- **Disk**: a card with the disk's name and size, and the disk bar.
- **Size**: a **Space for FinnOS (GB)** row with "From {size} to {size}", a slider and a number field that stay in step. Below it, a **{System} keeps** row with the size at the right and "{size} of it stays free. Setup also borrows 3 GB until FinnOS is installed."

Button: **Next**.

### Disk bar

The bar is 64 high and shows how the disk will look, in proportion, with a gap of 4 between parts:

1. {System}, neutral, with its icon, name and size.
2. FinnOS, in the accent color, with its icon, name and size.
3. Everything else, gray, without text. Its tooltip is "System partitions: {size}".

A part is never narrower than 8, and hides its text below a width of 100. The bar has one accessible name with all three sizes. Moving the slider updates it at once.

If the disk holds other systems, show each as its own neutral part with its name, in disk order. The Mac app does this. The Windows app counts them in the third part today.

### Limits

- FinnOS gets at least 20 GB. The step is 1 GB.
- The most is what {System} can release, less 10 GB that always stays free, 3 GB for setup, and 2 MB for alignment. The Windows app also leaves out what is still to be downloaded to that drive, plus 1 GB for other files written meanwhile. The check right before the disk changes uses the real free space.
- The suggestion is half of that, between 20 and 64 GB.

## Review

**Review the changes** and "You can undo everything until FinnOS is installed."

**What changes** has these rows:

- **{System}**: Shrinks from {size} to {size}. Setup also borrows 3 GB until FinnOS is installed.
- **FinnOS**: Version 0.0.3 is downloaded (2 GB) and installed in its own {size} partition.
- **Startup**: A menu lets you choose FinnOS or {System} each time the PC starts. FinnOS starts after 10 seconds.
- One row for each other setting the app changes. On Windows, **Fast Startup**: Turned off in Windows, so both systems can safely share the disk.

If {System} shrinks during the restart, which only happens with ext4 on Linux, there is one more row:

- **During the restart**: The PC restarts more than once and makes {System} smaller before it installs FinnOS. {System} cannot start until that is done.

The warning is then **Back up your files and keep the PC plugged in** Setup keeps {System} and your files, and continues by itself after a power cut. A failing drive can still cause data loss.

**Before you continue** otherwise has a warning: **Back up your files first** Setup keeps {System} and your files, but a power cut or a failing drive during a disk change can still cause data loss.

The footer has a **My important files are backed up** checkbox at the left. **Prepare FinnOS** is off until it is checked.

## Progress

**Preparing FinnOS**, a progress bar for the current step, and five rows with a waiting, running, done or failed icon:

1. Download and verify FinnOS
2. Make space next to {System}
3. Create the FinnOS partition
4. Copy setup files
5. Prepare the restart

Steps 2 and 3 are left out if {System} shrinks during the restart.

The line below the title is "Nothing on the disk layout changes until the download is verified." during the first step and "Keep the PC on. This can take several minutes." afterwards. The bar runs without a value when a step cannot report one.

**Cancel** works only during the download and returns to Review. After that the button is hidden.

If a step fails, the title becomes **FinnOS could not be prepared**, a **Setup stopped** message gives the reason, and **Start again** returns to Check. The app undoes its disk changes first and says whether that worked.

## Status

A large icon, a title, a line of text, and the buttons.

| State | Icon | Title and text | Buttons |
| :--- | :--- | :--- | :--- |
| Restart | Restart | **Restart to install FinnOS** Save your work, then restart. FinnOS installs by itself and the PC restarts again when it is done. If anything goes wrong, {System} starts as usual. | **Restart now**, Undo |
| Installed | Success | **FinnOS is installed** Choose FinnOS or {System} each time the PC starts. Finish removes the temporary setup files and gives 3 GB back to {System}. | **Finish** |
| Failed | Error | **FinnOS was not installed** {System} is still in place. Undo removes the FinnOS partitions and gives the space back to {System}. | **Undo** |
| No result | Caution | **Check whether FinnOS works** Setup did not report how it ended. Restart and choose FinnOS in the boot menu. If it starts, come back here and keep it. If it does not start, or there is no menu, remove it to give the space back to {System}. | **Keep FinnOS**, Remove FinnOS |
| Interrupted | Caution | **Setup was interrupted** Undo removes what was prepared and gives the space back to {System}. Then you can start again. | **Undo** |
| Finished | Success | **All done** Restart whenever you want to try FinnOS. | None |

- If {System} still has to shrink, the text for Restart is: Save your work, plug the PC in, then restart. The PC restarts more than once. It makes {System} smaller, then installs FinnOS by itself. {System} cannot start until it is smaller.
- Failed adds a **Setup stopped** message with the reason setup gave.
- Installed adds a **Check your other systems** warning if setup reported one.
- An **Installation log** row, "Details of what FinnOS setup did", opens the log if there is one.
- If a button's action fails, show **That did not work** with the reason and update the state. The user can try again.
- Remove FinnOS asks first: **Remove FinnOS?** FinnOS may be installed and working. Removing it deletes FinnOS and everything saved in it. {System} stays as it is. Buttons: Remove and Cancel, with Cancel as the default.

[handoff.md](handoff.md#result) says how the app picks the state after a restart.

## Differences on macOS

These follow from Apple hardware or from macOS conventions. Do not copy them to the other apps.

- **PC** becomes **Mac**. Buttons use title case, such as Check Again, and an ellipsis if a question follows.
- Check has its own rows: Processor, FinnOS release, Mac model, Memory, macOS version, Command Line Tools, FileVault, Power, macOS drive and Disk layout. Intel Macs with a T2 chip add Startup security. If no release has files for this Mac, the summary is **FinnOS cannot be installed on this Mac yet** and Next stays off.
- Choose space lists the other systems on the drive below Size.
- Review explains startup and the other systems, and warns that **FinnOS on a Mac is new**.
- Progress asks for an administrator password before the disk changes. A failure offers **Try Again** and **Back to Start**.
- An installed FinnOS can still be removed.

On an Intel Mac:

- Restart to install FinnOS shows how to choose setup with the Option key, because macOS does not let apps choose it. The main button is **Restart…**.
- Safety rule 9 works without `BootNext`: the app changes no startup setting, and a choice made with Option counts for one startup.
- On a T2 Mac that has an image but not No Security, Check shows the steps for macOS Recovery above the requirements. The app never changes that setting.

On Apple silicon:

- FinnOS gets at least 30 GB. No space is borrowed, because there is no setup partition.
- Review also explains startup security. Progress copies FinnOS itself instead of setup files.
- Restart to install FinnOS shows the steps for macOS Recovery, which only the owner can do. The main button is **Shut Down…**.
- macOS cannot see how Recovery ended, so the app asks the user to keep or remove FinnOS.
- Safety rules 9 and 10 below are for PCs and Intel Macs. On Apple silicon, macOS stays the startup disk until the owner finishes the steps in Recovery.

## Safety rules

1. Change only what the user chose: shrink one partition, or use free space they picked. Never format, delete or resize another partition.
2. Refuse a layout the app does not fully understand. Do not guess.
3. Identify disks and partitions by GUID, never by number or device name. Keep the numbers other systems start by, or refuse the disk.
4. Verify the whole download before the first disk change. Check the PC again right before it too.
5. Save what is needed to undo before each disk change, and flush it to the disk.
6. Read the partition table back after the changes and compare it with the plan. All other partitions must have the same GUID, type, position and size.
7. Undo removes a partition only if its GUID, type, position and size match what the app created.
8. Never undo a FinnOS that may work without asking.
9. Start setup once with `BootNext`. The usual startup order stays until FinnOS is installed. The only exception is the ext4 shrink, which is first in `BootOrder` until it is done, because Linux cannot start halfway. Every way out [restores the exact order](handoff.md#startup-order).
10. Setup backs up and verifies the boot files and startup entries of all other systems, and makes their partitions read-only while it runs.
11. Test disk changes only in disposable virtual machines or disk images.
